from flask import Blueprint, jsonify, request

from db.attempts import get_attempt_owner
from routes import api_error
from schemas import decode_base64_image, parse_analyze_frame
from services.auth_service import require_auth, user_owns_attempt
from services.proctoring_service import process_edge_heartbeat, process_frame
from services.rate_limiter import rate_limit

proctoring_bp = Blueprint("proctoring", __name__)


@proctoring_bp.route("/analyze-frame", methods=["POST"])
@require_auth
@rate_limit(limit=60, window_seconds=30, scope="analyze_frame")
def analyze_frame():
    payload = parse_analyze_frame(request.get_json(silent=True))

    owner = get_attempt_owner(payload.attempt_id)
    if owner is None:
        return api_error(404, "NOT_FOUND", "Attempt not found")
    if not user_owns_attempt(owner["user_id"], owner["account_id"]):
        return api_error(403, "FORBIDDEN", "Access denied")

    # Avoid wasting ML inference CPU on attempts that have already closed or been flagged
    if owner["status"] in ("TERMINATED", "COMPLETED", "FLAGGED"):
        return jsonify({
            "faces_detected": 0,
            "direction": "NONE",
            "pitch": "NONE",
            "gaze": "NONE",
            "phone_detected": False,
            "active_event": None,
            "confirmed_event": None,
            "cheating_score": owner["cheating_score"],
            "status": owner["status"],
            "warning": None,
            "termination_reason": (
                "Exam session has already been terminated."
                if owner["status"] == "TERMINATED"
                else None
            ),
        })

    if payload.mode == "edge_heartbeat":
        response = process_edge_heartbeat(
            payload.attempt_id,
            edge_hint=payload.edge_hint,
            ui_active=payload.ui_active,
        )
        return jsonify(response)

    frame = decode_base64_image(payload.image)
    try:
        response = process_frame(payload.attempt_id, frame, ui_active=payload.ui_active)
    except TypeError:
        response = process_frame(payload.attempt_id, frame)
    return jsonify(response)
