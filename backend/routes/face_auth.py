from flask import Blueprint, jsonify, request

from config import Config
from db.attempts import get_attempt_owner, save_face_embedding
from proctoring.face import extract_face
from proctoring.face_auth import average_embeddings, get_face_embedding
from routes import api_error
from schemas import decode_base64_image, parse_capture_face
from services.auth_service import require_auth, user_owns_attempt
from services.proctoring_service import cache_face_embedding
from services.rate_limiter import rate_limit

bp = Blueprint("face_auth", __name__)


@bp.route("/capture-face", methods=["POST"])
@require_auth
@rate_limit(limit=15, window_seconds=60, scope="capture_face")
def capture_face():
    raw_body = request.get_json(silent=True) or {}
    payload = parse_capture_face(raw_body)

    owner = get_attempt_owner(payload.attempt_id)
    if owner is None:
        return api_error(404, "NOT_FOUND", "Attempt not found")
    if not user_owns_attempt(owner["user_id"], owner["account_id"]):
        return api_error(403, "FORBIDDEN", "Access denied")
    if owner["status"] != "ONGOING":
        return api_error(409, "CONFLICT", "Cannot register face for a closed exam attempt")

    # Support optional multi-frame centroid capture (`frames: [...]`) alongside single `frame`
    raw_frames = raw_body.get("frames")
    frame_inputs = []
    if isinstance(raw_frames, list) and len(raw_frames) > 0:
        frame_inputs = [f for f in raw_frames[:3] if isinstance(f, str) and f.strip()]
    if not frame_inputs:
        frame_inputs = [payload.frame]

    valid_faces = []
    last_quality_hint = None
    saw_multiple = False

    for raw_frame in frame_inputs:
        image = decode_base64_image(raw_frame)
        face, face_count, quality_hint = extract_face(image)
        if face_count > 1:
            saw_multiple = True
            break
        if face_count == 1 and face is not None:
            valid_faces.append(face)
            if quality_hint:
                last_quality_hint = quality_hint

    if saw_multiple:
        return api_error(400, "MULTIPLE_FACES_DETECTED", "Multiple faces detected. Ensure only you are visible in the frame.")

    if not valid_faces:
        return api_error(
            400,
            "NO_FACE_DETECTED",
            "No face detected. Center your face in balanced lighting (if wearing glasses, tilt slightly to reduce glare) and try again.",
        )

    if not Config.ENABLE_FACE_IDENTITY:
        return jsonify({"status": "FACE_REGISTERED", "identity_tracking": "disabled"})

    embeddings = []
    for face in valid_faces:
        emb = get_face_embedding(face)
        if emb is not None:
            embeddings.append(emb)

    embedding = average_embeddings(embeddings) if len(embeddings) > 1 else (embeddings[0] if embeddings else None)
    if embedding is None:
        hint = last_quality_hint or "Please adjust lighting and look directly at the camera."
        return api_error(400, "FACE_EMBEDDING_FAILED", f"Unable to extract face features. {hint}")

    save_face_embedding(payload.attempt_id, embedding)
    cache_face_embedding(payload.attempt_id, embedding)
    return jsonify({
        "status": "FACE_REGISTERED",
        "identity_tracking": "enabled",
        "samples_used": len(embeddings),
        "quality_hint": last_quality_hint,
    })
