from flask import Blueprint, jsonify, request

from db.attempts import get_attempt_owner
from db.events import log_event_and_evaluate
from schemas import parse_log_event
from services.auth_service import require_auth, user_owns_attempt
from services.proctoring_service import clear_attempt_state, state_store
from services.rate_limiter import rate_limit

frontend_bp = Blueprint("frontend_events", __name__)

ALLOWED_FRONTEND_EVENTS = frozenset({
    "TAB_SWITCH",
    "WINDOW_BLUR",
    "COPY_ATTEMPT",
    "PASTE_ATTEMPT",
    "COPY_PASTE",
    "DEVTOOLS_OPEN",
    "PAGE_EXIT",
    "FULLSCREEN_EXIT_WARNING",
    "FULLSCREEN_EXIT_REPEAT",
    "FULLSCREEN_TERMINATED",
})

FRONTEND_EVENT_COOLDOWN_SECONDS = 3.0


@frontend_bp.route("/log-event", methods=["POST"])
@require_auth
@rate_limit(limit=30, window_seconds=60, scope="log_event")
def log_frontend_event():
    payload = parse_log_event(request.get_json(silent=True))

    if payload.event not in ALLOWED_FRONTEND_EVENTS:
        return jsonify({
            "error": {
                "code": "BAD_REQUEST",
                "message": f"Unsupported event type: {payload.event}",
            }
        }), 400

    owner = get_attempt_owner(payload.attempt_id)
    if owner is None:
        return jsonify({"error": {"code": "NOT_FOUND", "message": "Attempt not found"}}), 404
    if not user_owns_attempt(owner["user_id"]):
        return jsonify({"error": {"code": "FORBIDDEN", "message": "Access denied"}}), 403

    # Cooldown prevents duplicate browser-event storms (e.g., blur + visibilitychange)
    if payload.event != "FULLSCREEN_TERMINATED":
        if not state_store.try_acquire_cooldown(payload.attempt_id, f"fe:{payload.event}", FRONTEND_EVENT_COOLDOWN_SECONDS):
            return jsonify({
                "status": None,
                "warning": None,
                "termination_reason": None,
                "cheating_score": None,
                "deduplicated": True,
            })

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
