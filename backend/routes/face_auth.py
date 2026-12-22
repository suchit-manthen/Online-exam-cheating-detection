from flask import Blueprint, jsonify, request

from db.attempts import get_attempt_owner, save_face_embedding
from proctoring.face import extract_face
from proctoring.face_auth import get_face_embedding
from schemas import decode_base64_image, parse_capture_face
from services.auth_service import require_auth, user_owns_attempt
from services.proctoring_service import cache_face_embedding

bp = Blueprint("face_auth", __name__)


@bp.route("/capture-face", methods=["POST"])
@require_auth
def capture_face():
    payload = parse_capture_face(request.get_json(silent=True))

    owner = get_attempt_owner(payload.attempt_id)
    if owner is None:
        return jsonify({"error": {"code": "NOT_FOUND", "message": "Attempt not found"}}), 404
    if not user_owns_attempt(owner["user_id"]):
        return jsonify({"error": {"code": "FORBIDDEN", "message": "Access denied"}}), 403

    image = decode_base64_image(payload.frame)
    face, face_count, _ = extract_face(image)

    if face_count == 0:
        return jsonify({"error": "No face detected"}), 400

    if face_count > 1:
        return jsonify({"error": "Multiple faces detected"}), 400

    embedding = get_face_embedding(face)
    if embedding is None:
        return jsonify({
            "error": "FACE_EMBEDDING_FAILED",
            "message": "Unable to extract face features. Please adjust lighting and face the camera.",
        }), 400

    save_face_embedding(payload.attempt_id, embedding)
    cache_face_embedding(payload.attempt_id, embedding)
    return jsonify({"status": "FACE_REGISTERED"})
