from flask import Blueprint, jsonify, request

from db.attempts import get_attempt_owner
from schemas import decode_base64_image, parse_analyze_frame
from services.auth_service import require_auth, user_owns_attempt
from services.proctoring_service import process_frame
from services.rate_limiter import rate_limit

proctoring_bp = Blueprint("proctoring", __name__)


@proctoring_bp.route("/analyze-frame", methods=["POST"])
@require_auth
@rate_limit(limit=60, window_seconds=30, scope="analyze_frame")
def analyze_frame():
    payload = parse_analyze_frame(request.get_json(silent=True))

    owner = get_attempt_owner(payload.attempt_id)
    if owner is None:
        return jsonify({"error": {"code": "NOT_FOUND", "message": "Attempt not found"}}), 404
    if not user_owns_attempt(owner["user_id"]):
        return jsonify({"error": {"code": "FORBIDDEN", "message": "Access denied"}}), 403

    frame = decode_base64_image(payload.image)
    response = process_frame(payload.attempt_id, frame)
    return jsonify(response)
