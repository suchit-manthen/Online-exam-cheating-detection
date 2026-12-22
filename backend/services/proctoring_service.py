import logging
import time

from config import Config
from db.attempts import (
    evaluate_attempt,
    get_face_embedding,
    has_identity_warning,
    increment_frames_analyzed,
    terminate_attempt,
    touch_heartbeat,
)
from db.events import log_event_and_evaluate
from proctoring.face import analyze_face, get_face_detector_status
from proctoring.face_auth import (
    cosine_distance,
    evaluate_face_match,
    get_face_embedding as extract_embedding,
    get_identity_status,
)
from proctoring.phone import detect_phone, get_phone_detector_status
from services.state_store import create_state_store
from services.storage_service import get_storage_service

logger = logging.getLogger(__name__)

# =================================================
# PROFILE-DRIVEN THRESHOLDS & COOLDOWNS
# =================================================
_S = Config.PROCTORING_SETTINGS

NO_FACE_THRESHOLD = _S["no_face_consecutive"]
NO_FACE_COOLDOWN = _S["no_face_cooldown"]

MULTIPLE_FACES_CONSECUTIVE = _S["multiple_faces_consecutive"]
MULTIPLE_FACES_COOLDOWN = _S["multiple_faces_cooldown"]

PHONE_CONSECUTIVE = _S["phone_consecutive"]
PHONE_COOLDOWN = _S["phone_cooldown"]

HEAD_CONSECUTIVE = _S["head_consecutive"]
HEAD_COOLDOWN = _S["head_cooldown"]

GAZE_CONSECUTIVE = _S["gaze_consecutive"]
GAZE_COOLDOWN = _S["gaze_cooldown"]

FACE_MISMATCH_THRESHOLD = _S["identity_match_threshold"]
FACE_HARD_MISMATCH_THRESHOLD = _S["identity_hard_mismatch_threshold"]
FACE_MISMATCH_CONSECUTIVE = _S["identity_mismatch_consecutive"]
FACE_UNCERTAIN_CONSECUTIVE = _S["identity_uncertain_consecutive"]

# Throttles to avoid overloading CPU & PostgreSQL
IDENTITY_CHECK_INTERVAL_SECONDS = _S["identity_check_interval"]
IDENTITY_RECHECK_INTERVAL_SECONDS = _S["identity_recheck_interval"]
HEARTBEAT_INTERVAL_SECONDS = 15.0

HIGH_SEVERITY_EVIDENCE_EVENTS = frozenset({
    "PHONE_DETECTED",
    "MULTIPLE_FACES",
    "IDENTITY_MISMATCH_WARNING",
    "FACE_MISMATCH",
})

# Bounded TTL StateStore (automatically uses RedisStateStore when REDIS_URL is set)
state_store = create_state_store(
    redis_url=Config.REDIS_URL,
    ttl_seconds=Config.STATE_TTL_SECONDS,
    max_entries=Config.MAX_TRACKED_ATTEMPTS,
)

_storage = get_storage_service()


def cache_face_embedding(attempt_id, embedding):
    state_store.set_cached_embedding(attempt_id, embedding)


def _get_cached_embedding(attempt_id):
    hit, cached = state_store.get_cached_embedding(attempt_id)
    if hit:
        return cached
    embedding = get_face_embedding(attempt_id)
    state_store.set_cached_embedding(attempt_id, embedding)
    return embedding


def _get_identity_warned(attempt_id):
    state = state_store.get_state(attempt_id)
    if "identity_warned" in state:
        return bool(state["identity_warned"])
    try:
        warned = has_identity_warning(attempt_id)
    except Exception:
        warned = False
    state_store.update_state(attempt_id, {"identity_warned": warned})
    return warned


def _capture_evidence(attempt_id, event_type, frame, now):
    if event_type not in HIGH_SEVERITY_EVIDENCE_EVENTS or frame is None:
        return None
    state = state_store.get_state(attempt_id)
    used = int(state.get("evidence_count", 0))
    if used >= Config.MAX_EVIDENCE_SNAPSHOTS:
        return None
    try:
        url = _storage.save_snapshot(attempt_id, event_type, frame)
        if url:
            state_store.update_state(attempt_id, {"evidence_count": used + 1})
        return url
    except Exception as exc:
        logger.warning("Evidence snapshot capture failed for attempt %s: %s", attempt_id, exc)
        return None


def _log_violation(event_type, attempt_id, frame=None, now=None, details=None):
    evidence_url = _capture_evidence(attempt_id, event_type, frame, now or time.time())
    payload_details = {"profile": Config.PROCTORING_PROFILE}
    if details:
        payload_details.update(details)
    try:
        return log_event_and_evaluate(
            event_type,
            attempt_id,
            evidence_url=evidence_url,
            details=payload_details,
        )
    except TypeError:
        # Backwards compatibility for unit-test fakes accepting (event_type, attempt_id)
        return log_event_and_evaluate(event_type, attempt_id)


def clear_attempt_state(attempt_id):
    """Evict all cached tracking state when an attempt closes."""
    state_store.clear_attempt(attempt_id)


def get_store_stats():
    return state_store.stats()


def get_ml_capabilities():
    return {
        "profile": Config.PROCTORING_PROFILE,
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
    state = state_store.get_state(attempt_id)
    if state.get("force_identity_recheck"):
        state_store.update_state(attempt_id, {"force_identity_recheck": False})
        state_store.try_acquire_cooldown(attempt_id, "__identity_check__", 0, now=now)
        return True
    interval = (
        IDENTITY_RECHECK_INTERVAL_SECONDS
        if state.get("identity_fast_recheck")
        else IDENTITY_CHECK_INTERVAL_SECONDS
    )
    return state_store.try_acquire_cooldown(attempt_id, "__identity_check__", interval, now=now)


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
    """Run AI checks with hysteresis, anti-swap rechecks, and evidence capture."""
    now = time.time()
    _maybe_touch_heartbeat(attempt_id, now)
    try:
        increment_frames_analyzed(attempt_id)
    except Exception as exc:
        logger.warning("Failed to increment frames_analyzed for attempt %s: %s", attempt_id, exc)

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
        "pitch": face_result.get("pitch", "CENTER"),
        "gaze": face_result.get("gaze", "CENTER"),
        "phone_detected": phone_detected,
        "active_event": "PHONE_DETECTED" if phone_detected else face_result.get("event"),
        "confirmed_event": None,
        "cheating_score": None,
        "status": None,
        "warning": None,
        "termination_reason": None,
    }

    last_eval = None

    # ---------------- PHONE (with consecutive-frame hysteresis) ----------------
    if phone_detected:
        p_count = state_store.increment_counter(attempt_id, "phone", now=now)
        if p_count >= PHONE_CONSECUTIVE and state_store.try_acquire_cooldown(
            attempt_id, "PHONE_DETECTED", PHONE_COOLDOWN, now=now
        ):
            last_eval = _log_violation("PHONE_DETECTED", attempt_id, frame=frame, now=now)
            response["confirmed_event"] = "PHONE_DETECTED"
            state_store.reset_counter(attempt_id, "phone")
    else:
        state_store.reset_counter(attempt_id, "phone")

    event = face_result["event"]

    # ---------------- NO FACE ----------------
    if event == "NO_FACE":
        # Anti-swap: force immediate identity re-check once a single face returns
        state_store.update_state(attempt_id, {"force_identity_recheck": True})
        count = state_store.increment_counter(attempt_id, "no_face", now=now)
        if count >= NO_FACE_THRESHOLD and state_store.try_acquire_cooldown(
            attempt_id, "NO_FACE", NO_FACE_COOLDOWN, now=now
        ):
            last_eval = _log_violation("NO_FACE", attempt_id, frame=frame, now=now)
            response["confirmed_event"] = response["confirmed_event"] or "NO_FACE"
            state_store.reset_counter(attempt_id, "no_face")

        _merge_eval(response, _resolve_eval(attempt_id, last_eval))
        if response["status"] == "TERMINATED":
            clear_attempt_state(attempt_id)
        return response

    state_store.reset_counter(attempt_id, "no_face")

    # ---------------- MULTIPLE FACES ----------------
    if event == "MULTIPLE_FACES":
        # Anti-swap: force immediate identity re-check once a single face returns
        state_store.update_state(attempt_id, {"force_identity_recheck": True})
        mf_count = state_store.increment_counter(attempt_id, "multiple_faces", now=now)
        if mf_count >= MULTIPLE_FACES_CONSECUTIVE and state_store.try_acquire_cooldown(
            attempt_id, "MULTIPLE_FACES", MULTIPLE_FACES_COOLDOWN, now=now
        ):
            last_eval = _log_violation("MULTIPLE_FACES", attempt_id, frame=frame, now=now)
            response["confirmed_event"] = response["confirmed_event"] or "MULTIPLE_FACES"
            state_store.reset_counter(attempt_id, "multiple_faces")

        _merge_eval(response, _resolve_eval(attempt_id, last_eval))
        if response["status"] == "TERMINATED":
            clear_attempt_state(attempt_id)
        return response

    state_store.reset_counter(attempt_id, "multiple_faces")

    # ---------------- HEAD DIRECTION (yaw + pitch down, deduplicated with gaze) ----------------
    head_active = event in ("LOOKING_LEFT", "LOOKING_RIGHT", "LOOKING_DOWN")
    if head_active:
        h_count = state_store.increment_counter(attempt_id, f"head:{event}", now=now)
        for other in ("LOOKING_LEFT", "LOOKING_RIGHT", "LOOKING_DOWN"):
            if other != event:
                state_store.reset_counter(attempt_id, f"head:{other}")
        if h_count >= HEAD_CONSECUTIVE and state_store.try_acquire_cooldown(
            attempt_id, event, HEAD_COOLDOWN, now=now
        ):
            last_eval = _log_violation(event, attempt_id, frame=frame, now=now)
            response["confirmed_event"] = response["confirmed_event"] or event
            state_store.reset_counter(attempt_id, f"head:{event}")
    else:
        state_store.reset_counter(attempt_id, "head:LOOKING_LEFT")
        state_store.reset_counter(attempt_id, "head:LOOKING_RIGHT")
        state_store.reset_counter(attempt_id, "head:LOOKING_DOWN")

    # ---------------- GAZE DIRECTION (only when head isn't already turned) ----------------
    gaze_event = face_result.get("gaze_event")
    if not head_active and gaze_event in ("GAZE_LEFT", "GAZE_RIGHT"):
        g_count = state_store.increment_counter(attempt_id, f"gaze:{gaze_event}", now=now)
        other_gaze = "GAZE_RIGHT" if gaze_event == "GAZE_LEFT" else "GAZE_LEFT"
        state_store.reset_counter(attempt_id, f"gaze:{other_gaze}")
        if g_count >= GAZE_CONSECUTIVE and state_store.try_acquire_cooldown(
            attempt_id, gaze_event, GAZE_COOLDOWN, now=now
        ):
            last_eval = _log_violation(gaze_event, attempt_id, frame=frame, now=now)
            response["confirmed_event"] = response["confirmed_event"] or gaze_event
            state_store.reset_counter(attempt_id, f"gaze:{gaze_event}")
    else:
        state_store.reset_counter(attempt_id, "gaze:GAZE_LEFT")
        state_store.reset_counter(attempt_id, "gaze:GAZE_RIGHT")

    # ---------------- DUAL-BAND IDENTITY VERIFICATION (Anti-Swap) ----------------
    if stored_embedding is not None and live_embedding is not None:
        band, distance = evaluate_face_match(
            stored_embedding,
            live_embedding,
            match_threshold=FACE_MISMATCH_THRESHOLD,
            hard_mismatch_threshold=FACE_HARD_MISMATCH_THRESHOLD,
        )
        dist_details = {"distance": round(float(distance), 4), "band": band}

        if band == "MATCH":
            state_store.reset_counter(attempt_id, "face_mismatch")
            state_store.reset_counter(attempt_id, "identity_uncertain")
            state_store.update_state(attempt_id, {"identity_fast_recheck": False})
        else:
            state_store.update_state(attempt_id, {"identity_fast_recheck": True})
            triggered = False
            if band == "MISMATCH":
                mismatches = state_store.increment_counter(attempt_id, "face_mismatch", now=now)
                triggered = mismatches >= FACE_MISMATCH_CONSECUTIVE
            else:
                uncertain = state_store.increment_counter(attempt_id, "identity_uncertain", now=now)
                triggered = uncertain >= FACE_UNCERTAIN_CONSECUTIVE

            if triggered:
                warned = _get_identity_warned(attempt_id)
                if not warned:
                    last_eval = _log_violation(
                        "IDENTITY_MISMATCH_WARNING",
                        attempt_id,
                        frame=frame,
                        now=now,
                        details=dist_details,
                    )
                    state_store.update_state(attempt_id, {"identity_warned": True})
                    state_store.reset_counter(attempt_id, "face_mismatch")
                    state_store.reset_counter(attempt_id, "identity_uncertain")
                    response["warning"] = "IDENTITY_MISMATCH"
                    response["confirmed_event"] = "IDENTITY_MISMATCH_WARNING"
                else:
                    _log_violation(
                        "FACE_MISMATCH",
                        attempt_id,
                        frame=frame,
                        now=now,
                        details=dist_details,
                    )
                    terminate_attempt(attempt_id)
                    response["status"] = "TERMINATED"
                    response["termination_reason"] = "Terminated: Repeated Identity Mismatch"
                    response["confirmed_event"] = "FACE_MISMATCH"
                    clear_attempt_state(attempt_id)
                    return response

    _merge_eval(response, _resolve_eval(attempt_id, last_eval))
    if response["status"] == "TERMINATED":
        clear_attempt_state(attempt_id)
    return response
