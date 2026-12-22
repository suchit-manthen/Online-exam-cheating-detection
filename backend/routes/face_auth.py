from flask import Blueprint, jsonify, request

from config import Config
from db.attempts import get_attempt_owner, save_face_embedding
from proctoring.face import extract_face
from proctoring.face_auth import get_face_embedding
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
    payload = parse_capture_face(request.get_json(silent=True))

    owner = get_attempt_owner(payload.attempt_id)
    if owner is None:
        return api_error(404, "NOT_FOUND", "Attempt not found")
    if not user_owns_attempt(owner["user_id"]):
        return api_error(403, "FORBIDDEN", "Access denied")
    if owner["status"] != "ONGOING":
        return api_error(409, "CONFLICT", "Cannot register face for a closed exam attempt")

    image = decode_base64_image(payload.frame)
    face, face_count, _ = extract_face(image)

    if face_count == 0:
        return api_error(400, "NO_FACE_DETECTED", "No face detected. Center your face in good lighting and try again.")

    if face_count > 1:
        return api_error(400, "MULTIPLE_FACES_DETECTED", "Multiple faces detected. Ensure only you are visible in the frame.")

    if not Config.ENABLE_FACE_IDENTITY:
        return jsonify({"status": "FACE_REGISTERED", "identity_tracking": "disabled"})

    embedding = get_face_embedding(face)
    if embedding is None:
        return api_error(
            400,
            "FACE_EMBEDDING_FAILED",
            "Unable to extract face features. Please adjust lighting and look directly at the camera.",
        )

    save_face_embedding(payload.attempt_id, embedding)
    cache_face_embedding(payload.attempt_id, embedding)
    return jsonify({"status": "FACE_REGISTERED", "identity_tracking": "enabled"})
