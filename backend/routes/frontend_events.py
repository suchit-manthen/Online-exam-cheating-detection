from flask import Blueprint, jsonify, request

from db.events import log_event_and_evaluate
from schemas import parse_log_event
from services.proctoring_service import clear_attempt_state

frontend_bp = Blueprint("frontend_events", __name__)


@frontend_bp.route("/log-event", methods=["POST"])
def log_frontend_event():
    payload = parse_log_event(request.get_json(silent=True))
    result = log_event_and_evaluate(payload.event, payload.attempt_id)

    if not result["found"]:
        return jsonify({"error": {"code": "NOT_FOUND", "message": "Attempt not found"}}), 404

    if result["status"] == "TERMINATED":
        clear_attempt_state(payload.attempt_id)

    return jsonify({
        "status": result["status"],
        "warning": result["warning"],
        "termination_reason": result.get("termination_reason"),
        "cheating_score": result["cheating_score"],
    })
