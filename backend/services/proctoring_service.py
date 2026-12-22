import logging
import time

from config import Config
from db.attempts import (
    evaluate_attempt,
    get_face_embedding,
    terminate_attempt,
    touch_heartbeat,
)
from db.events import log_event_and_evaluate
from proctoring.face import analyze_face, get_face_detector_status
from proctoring.face_auth import (
    cosine_distance,
    get_face_embedding as extract_embedding,
    get_identity_status,
)
from proctoring.phone import detect_phone, get_phone_detector_status
from services.state_store import InMemoryStateStore

logger = logging.getLogger(__name__)

# =================================================
# THRESHOLDS & COOLDOWNS
# =================================================
NO_FACE_THRESHOLD = 2
NO_FACE_COOLDOWN = 6

MULTIPLE_FACES_COOLDOWN = 6
PHONE_COOLDOWN = 6
HEAD_COOLDOWN = 5
GAZE_COOLDOWN = 5

FACE_MISMATCH_THRESHOLD = 0.35
FACE_MISMATCH_CONSECUTIVE = 3

# Throttles to avoid overloading CPU & PostgreSQL
IDENTITY_CHECK_INTERVAL_SECONDS = 5.0
HEARTBEAT_INTERVAL_SECONDS = 15.0

# Bounded TTL StateStore (drop-in seam for RedisStateStore later)
state_store = InMemoryStateStore(
    ttl_seconds=Config.STATE_TTL_SECONDS,
    max_entries=Config.MAX_TRACKED_ATTEMPTS,
)


def cache_face_embedding(attempt_id, embedding):
    state_store.set_cached_embedding(attempt_id, embedding)


def _get_cached_embedding(attempt_id):
    hit, cached = state_store.get_cached_embedding(attempt_id)
    if hit:
        return cached
    embedding = get_face_embedding(attempt_id)
    state_store.set_cached_embedding(attempt_id, embedding)
    return embedding


def clear_attempt_state(attempt_id):
    """Evict all cached tracking state when an attempt closes."""
    state_store.clear_attempt(attempt_id)


def get_store_stats():
    return state_store.stats()


def get_ml_capabilities():
    return {
        "face_analysis": get_face_detector_status(),
        "phone_detection": get_phone_detector_status(),
        "face_identity": get_identity_status(),
    }


def _merge_eval(response, eval_result):
    if eval_result.get("status"):
        response["status"] = eval_result["status"]
    if eval_result.get("termination_reason") and not response.get("termination_reason"):
        response["termination_reason"] = eval_result["termination_reason"]
    if eval_result.get("cheating_score") is not None:
        response["cheating_score"] = eval_result["cheating_score"]
    if response["warning"] is None and eval_result.get("warning"):
        response["warning"] = eval_result["warning"]


def _maybe_touch_heartbeat(attempt_id, now):
    if not state_store.try_acquire_cooldown(attempt_id, "__heartbeat__", HEARTBEAT_INTERVAL_SECONDS, now=now):
        return
    try:
        touch_heartbeat(attempt_id)
    except Exception as exc:
        logger.warning("Heartbeat update failed for attempt %s: %s", attempt_id, exc)


def _should_run_identity_check(attempt_id, now):
    return state_store.try_acquire_cooldown(attempt_id, "__identity_check__", IDENTITY_CHECK_INTERVAL_SECONDS, now=now)


def _resolve_eval(attempt_id, logged_eval):
    if logged_eval is not None:
        state_store.update_state(attempt_id, {"last_eval": logged_eval})
        return logged_eval

    cached = state_store.get_state(attempt_id).get("last_eval")
    if cached is not None:
        return cached

    evaluated = evaluate_attempt(attempt_id)
    state_store.update_state(attempt_id, {"last_eval": evaluated})
    return evaluated


def process_frame(attempt_id, frame):
    """Run AI checks on a frame, update StateStore, and log violations atomically."""
    now = time.time()
    _maybe_touch_heartbeat(attempt_id, now)

    stored_embedding = _get_cached_embedding(attempt_id)
    run_identity = stored_embedding is not None and _should_run_identity_check(attempt_id, now)

    phone_detected = detect_phone(frame)
    face_result = analyze_face(frame, return_crop=run_identity)

    live_embedding = None
    if run_identity and face_result["faces"] == 1 and face_result.get("face_crop") is not None:
        try:
            live_embedding = extract_embedding(face_result["face_crop"])
        except Exception as exc:
            logger.warning("Face embedding extraction failed for attempt %s: %s", attempt_id, exc)

    response = {
        "faces_detected": face_result["faces"],
        "direction": face_result["direction"],
        "gaze": face_result.get("gaze", "CENTER"),
        "phone_detected": phone_detected,
        "active_event": "PHONE_DETECTED" if phone_detected else face_result.get("event"),
        "cheating_score": None,
        "status": None,
        "warning": None,
        "termination_reason": None,
    }

    last_eval = None

    # ---------------- PHONE ----------------
    if phone_detected:
        if state_store.try_acquire_cooldown(attempt_id, "PHONE_DETECTED", PHONE_COOLDOWN, now=now):
            last_eval = log_event_and_evaluate("PHONE_DETECTED", attempt_id)

    event = face_result["event"]

    # ---------------- NO FACE ----------------
    if event == "NO_FACE":
        count = state_store.increment_counter(attempt_id, "no_face", now=now)
        if count >= NO_FACE_THRESHOLD and state_store.try_acquire_cooldown(attempt_id, "NO_FACE", NO_FACE_COOLDOWN, now=now):
            last_eval = log_event_and_evaluate("NO_FACE", attempt_id)
            state_store.reset_counter(attempt_id, "no_face")

        _merge_eval(response, _resolve_eval(attempt_id, last_eval))
        if response["status"] == "TERMINATED":
            clear_attempt_state(attempt_id)
        return response

    state_store.reset_counter(attempt_id, "no_face")

    # ---------------- MULTIPLE FACES ----------------
    if event == "MULTIPLE_FACES":
        if state_store.try_acquire_cooldown(attempt_id, "MULTIPLE_FACES", MULTIPLE_FACES_COOLDOWN, now=now):
            last_eval = log_event_and_evaluate("MULTIPLE_FACES", attempt_id)

        _merge_eval(response, _resolve_eval(attempt_id, last_eval))
        if response["status"] == "TERMINATED":
            clear_attempt_state(attempt_id)
        return response

    # ---------------- HEAD DIRECTION ----------------
    if event in ("LOOKING_LEFT", "LOOKING_RIGHT"):
        if state_store.try_acquire_cooldown(attempt_id, event, HEAD_COOLDOWN, now=now):
            last_eval = log_event_and_evaluate(event, attempt_id)

    # ---------------- GAZE DIRECTION ----------------
    gaze_event = face_result.get("gaze_event")
    if gaze_event in ("GAZE_LEFT", "GAZE_RIGHT"):
        if state_store.try_acquire_cooldown(attempt_id, gaze_event, GAZE_COOLDOWN, now=now):
            last_eval = log_event_and_evaluate(gaze_event, attempt_id)

    # ---------------- IDENTITY VERIFICATION ----------------
    if stored_embedding is not None and live_embedding is not None:
        distance = cosine_distance(stored_embedding, live_embedding)
        if distance > FACE_MISMATCH_THRESHOLD:
            mismatches = state_store.increment_counter(attempt_id, "face_mismatch", now=now)
        else:
            state_store.reset_counter(attempt_id, "face_mismatch")
            mismatches = 0

        if mismatches >= FACE_MISMATCH_CONSECUTIVE:
            warned = state_store.get_state(attempt_id).get("identity_warned", False)
            if not warned:
                last_eval = log_event_and_evaluate("IDENTITY_MISMATCH_WARNING", attempt_id)
                state_store.update_state(attempt_id, {"identity_warned": True})
                state_store.reset_counter(attempt_id, "face_mismatch")
                response["warning"] = "IDENTITY_MISMATCH"
            else:
                log_event_and_evaluate("FACE_MISMATCH", attempt_id)
                terminate_attempt(attempt_id)
                response["status"] = "TERMINATED"
                response["termination_reason"] = "Terminated: Repeated Identity Mismatch"
                clear_attempt_state(attempt_id)
                return response

    _merge_eval(response, _resolve_eval(attempt_id, last_eval))
    if response["status"] == "TERMINATED":
        clear_attempt_state(attempt_id)
    return response
