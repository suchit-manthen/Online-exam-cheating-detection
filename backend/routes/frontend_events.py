from db.attempts import get_attempt_owner
from db.events import log_event_and_evaluate
from flask import Blueprint, jsonify, request
from schemas import parse_log_event
from services.auth_service import require_auth, user_owns_attempt
from services.proctoring_service import clear_attempt_state, state_store
from services.rate_limiter import rate_limit

from routes import api_error

frontend_bp = Blueprint("frontend_events", __name__)

ALLOWED_FRONTEND_EVENTS = frozenset({
    "TAB_SWITCH",
    "WINDOW_BLUR",
    "COPY_ATTEMPT",
    "PASTE_ATTEMPT",
    "COPY_PASTE",
    "DEVTOOLS_OPEN",
    "PAGE_EXIT",
    "RIGHT_CLICK_ATTEMPT",
    "FULLSCREEN_EXIT_WARNING",
    "FULLSCREEN_EXIT_REPEAT",
    "FULLSCREEN_TERMINATED",
    "CAMERA_DISCONNECTED",
})

FRONTEND_EVENT_COOLDOWN_SECONDS = 3.0


@frontend_bp.route("/log-event", methods=["POST"])
@require_auth
@rate_limit(limit=30, window_seconds=60, scope="log_event")
def log_frontend_event():
    payload = parse_log_event(request.get_json(silent=True))

    if payload.event not in ALLOWED_FRONTEND_EVENTS:
        return api_error(400, "BAD_REQUEST", f"Unsupported event type: {payload.event}")

    owner = get_attempt_owner(payload.attempt_id)
    if owner is None:
        return api_error(404, "NOT_FOUND", "Attempt not found")
    if not user_owns_attempt(owner["user_id"], owner["account_id"]):
        return api_error(403, "FORBIDDEN", "Access denied")

    if owner["status"] != "ONGOING":
        return jsonify({
            "status": owner["status"],
            "warning": None,
            "termination_reason": (
                "Exam session has already been terminated."
                if owner["status"] == "TERMINATED"
                else None
            ),
            "cheating_score": owner["cheating_score"],
        })

    # Cooldown prevents duplicate browser-event storms (e.g., blur + visibilitychange)
    if payload.event != "FULLSCREEN_TERMINATED" and not state_store.try_acquire_cooldown(
        payload.attempt_id, f"fe:{payload.event}", FRONTEND_EVENT_COOLDOWN_SECONDS
    ):
        return jsonify({
            "status": None,
            "warning": None,
            "termination_reason": None,
            "cheating_score": owner["cheating_score"],
            "deduplicated": True,
        })

    result = log_event_and_evaluate(payload.event, payload.attempt_id)
    if not result["found"]:
        return api_error(404, "NOT_FOUND", "Attempt not found")

    if result["status"] == "TERMINATED":
        clear_attempt_state(payload.attempt_id)
    else:
        state_store.update_state(payload.attempt_id, {"last_eval": result})

    return jsonify({
        "status": result["status"],
        "warning": result["warning"],
        "termination_reason": result.get("termination_reason"),
        "cheating_score": result["cheating_score"],
    })
