import logging
import time
from collections import defaultdict
from threading import Lock

from db.attempts import (
    evaluate_attempt,
    get_face_embedding,
    terminate_attempt,
    touch_heartbeat,
)
from db.events import log_event_and_evaluate
from proctoring.face import analyze_face
from proctoring.face_auth import (
    cosine_distance,
    get_face_embedding as extract_embedding,
)
from proctoring.phone import detect_phone

logger = logging.getLogger(__name__)

# =================================================
# THRESHOLDS & COOLDOWNS
# =================================================
NO_FACE_THRESHOLD = 2
NO_FACE_TIME_WINDOW = 4

MULTIPLE_FACES_DURATION_THRESHOLD = 1.5
MULTIPLE_FACES_COOLDOWN = 5

PHONE_DURATION_THRESHOLD = 1.5
PHONE_COOLDOWN = 6

HEAD_DURATION_THRESHOLD = 1.5
HEAD_COOLDOWN = 4

GAZE_DURATION_THRESHOLD = 1.5
GAZE_COOLDOWN = 4

FACE_MISMATCH_THRESHOLD = 0.35
FACE_MISMATCH_CONSECUTIVE = 3

# Throttles to avoid overloading CPU & PostgreSQL on 1 Hz frames
IDENTITY_CHECK_INTERVAL_SECONDS = 5.0
HEARTBEAT_INTERVAL_SECONDS = 15.0

# =================================================
# IN-MEMORY STATE (Replace with StateStore / Redis later)
# =================================================
_state_lock = Lock()

_last_face_seen = {}
_no_face_counter = {}

_multi_face_start_time = {}
_last_multi_face_logged = {}

_phone_start_time = {}
_last_phone_logged = {}

_head_start_time = {}
_last_head_logged = {}

_gaze_start_time = {}
_last_gaze_logged = {}

_face_mismatch_counter = defaultdict(int)
_identity_warning_issued = set()

# Caches to eliminate redundant DB round-trips & heavy DeepFace calls
_embedding_cache = {}          # attempt_id -> embedding list (or False if confirmed None)
_last_identity_check = {}      # attempt_id -> timestamp
_last_heartbeat_sent = {}      # attempt_id -> timestamp
_last_eval_cache = {}          # attempt_id -> {"status": ..., "warning": ...}


def cache_face_embedding(attempt_id, embedding):
    with _state_lock:
        _embedding_cache[attempt_id] = embedding


def _get_cached_embedding(attempt_id):
    with _state_lock:
        if attempt_id in _embedding_cache:
            cached = _embedding_cache[attempt_id]
            return None if cached is False else cached

    embedding = get_face_embedding(attempt_id)
    with _state_lock:
        _embedding_cache[attempt_id] = embedding if embedding is not None else False
    return embedding


def clear_attempt_state(attempt_id):
    """Evict in-memory tracking state when an attempt closes."""
    with _state_lock:
        for mapping in (
            _last_face_seen,
            _no_face_counter,
            _multi_face_start_time,
            _last_multi_face_logged,
            _phone_start_time,
            _last_phone_logged,
            _head_start_time,
            _last_head_logged,
            _gaze_start_time,
            _last_gaze_logged,
            _face_mismatch_counter,
            _embedding_cache,
            _last_identity_check,
            _last_heartbeat_sent,
            _last_eval_cache,
        ):
            mapping.pop(attempt_id, None)
        _identity_warning_issued.discard(attempt_id)


def _merge_eval(response, eval_result):
    if eval_result.get("status"):
        response["status"] = eval_result["status"]
    if response["warning"] is None and eval_result.get("warning"):
        response["warning"] = eval_result["warning"]


def _maybe_touch_heartbeat(attempt_id, now):
    with _state_lock:
        last_sent = _last_heartbeat_sent.get(attempt_id, 0)
        if now - last_sent < HEARTBEAT_INTERVAL_SECONDS:
            return
        _last_heartbeat_sent[attempt_id] = now

    try:
        touch_heartbeat(attempt_id)
    except Exception as exc:
        logger.warning("Heartbeat update failed for attempt %s: %s", attempt_id, exc)


def _should_run_identity_check(attempt_id, now):
    with _state_lock:
        last_checked = _last_identity_check.get(attempt_id, 0)
        return (now - last_checked) >= IDENTITY_CHECK_INTERVAL_SECONDS


def process_frame(attempt_id, frame):
    """Run AI checks on a frame, update proctoring state, log violations atomically."""
    now = time.time()
    _maybe_touch_heartbeat(attempt_id, now)

    stored_embedding = _get_cached_embedding(attempt_id)
    run_identity = stored_embedding is not None and _should_run_identity_check(attempt_id, now)

    # Heavy AI inference stays outside the state lock (each model has its own lock)
    phone_detected = detect_phone(frame)
    face_result = analyze_face(frame, return_crop=run_identity)

    live_embedding = None
    if run_identity and face_result["faces"] == 1 and face_result.get("face_crop") is not None:
        with _state_lock:
            _last_identity_check[attempt_id] = now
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
        "status": None,
        "warning": None,
    }

    last_eval = None
    logged_any = False

    with _state_lock:
        _last_face_seen.setdefault(attempt_id, now)
        _no_face_counter.setdefault(attempt_id, 0)

        # ---------------- PHONE ----------------
        if phone_detected:
            state = _phone_start_time.get(attempt_id)
            if not state:
                _phone_start_time[attempt_id] = {"start": now}
            else:
                duration = now - state["start"]
                last_logged = _last_phone_logged.get(attempt_id, 0)
                if duration >= PHONE_DURATION_THRESHOLD and (now - last_logged > PHONE_COOLDOWN):
                    last_eval = log_event_and_evaluate("PHONE_DETECTED", attempt_id)
                    _last_phone_logged[attempt_id] = now
                    logged_any = True
        else:
            _phone_start_time.pop(attempt_id, None)

        event = face_result["event"]

        # ---------------- NO FACE ----------------
        if event == "NO_FACE":
            _multi_face_start_time.pop(attempt_id, None)
            _no_face_counter[attempt_id] += 1
            if (
                _no_face_counter[attempt_id] >= NO_FACE_THRESHOLD
                and now - _last_face_seen[attempt_id] > NO_FACE_TIME_WINDOW
            ):
                last_eval = log_event_and_evaluate("NO_FACE", attempt_id)
                _no_face_counter[attempt_id] = 0
                logged_any = True

            if logged_any and last_eval is not None:
                _last_eval_cache[attempt_id] = last_eval
            eval_to_use = _last_eval_cache.get(attempt_id)
            if eval_to_use is None:
                eval_to_use = evaluate_attempt(attempt_id)
                _last_eval_cache[attempt_id] = eval_to_use
            _merge_eval(response, eval_to_use)
            should_clear = response["status"] == "TERMINATED"
        else:
            _last_face_seen[attempt_id] = now
            _no_face_counter[attempt_id] = 0

            # ---------------- MULTIPLE FACES ----------------
            if event == "MULTIPLE_FACES":
                state = _multi_face_start_time.get(attempt_id)
                if not state:
                    _multi_face_start_time[attempt_id] = {"start": now}
                else:
                    duration = now - state["start"]
                    last_logged = _last_multi_face_logged.get(attempt_id, 0)
                    if duration >= MULTIPLE_FACES_DURATION_THRESHOLD and (now - last_logged > MULTIPLE_FACES_COOLDOWN):
                        last_eval = log_event_and_evaluate("MULTIPLE_FACES", attempt_id)
                        _last_multi_face_logged[attempt_id] = now
                        logged_any = True

                _head_start_time.pop(attempt_id, None)
                _gaze_start_time.pop(attempt_id, None)
                if logged_any and last_eval is not None:
                    _last_eval_cache[attempt_id] = last_eval
                eval_to_use = _last_eval_cache.get(attempt_id)
                if eval_to_use is None:
                    eval_to_use = evaluate_attempt(attempt_id)
                    _last_eval_cache[attempt_id] = eval_to_use
                _merge_eval(response, eval_to_use)
                should_clear = response["status"] == "TERMINATED"
            else:
                _multi_face_start_time.pop(attempt_id, None)

                # ---------------- HEAD DIRECTION ----------------
                current_head = event if event in ("LOOKING_LEFT", "LOOKING_RIGHT") else "CENTER"
                head_state = _head_start_time.get(attempt_id)
                if current_head != "CENTER":
                    if not head_state or head_state["direction"] != current_head:
                        _head_start_time[attempt_id] = {"direction": current_head, "start": now}
                    else:
                        duration = now - head_state["start"]
                        last_logged = _last_head_logged.get(attempt_id, 0)
                        if duration >= HEAD_DURATION_THRESHOLD and (now - last_logged > HEAD_COOLDOWN):
                            last_eval = log_event_and_evaluate(current_head, attempt_id)
                            _last_head_logged[attempt_id] = now
                            logged_any = True
                else:
                    _head_start_time.pop(attempt_id, None)

                # ---------------- GAZE DIRECTION ----------------
                gaze_event = face_result.get("gaze_event")
                current_gaze = gaze_event if gaze_event in ("GAZE_LEFT", "GAZE_RIGHT") else "CENTER"
                gaze_state = _gaze_start_time.get(attempt_id)
                if current_gaze != "CENTER":
                    if not gaze_state or gaze_state["direction"] != current_gaze:
                        _gaze_start_time[attempt_id] = {"direction": current_gaze, "start": now}
                    else:
                        duration = now - gaze_state["start"]
                        last_logged = _last_gaze_logged.get(attempt_id, 0)
                        if duration >= GAZE_DURATION_THRESHOLD and (now - last_logged > GAZE_COOLDOWN):
                            last_eval = log_event_and_evaluate(current_gaze, attempt_id)
                            _last_gaze_logged[attempt_id] = now
                            logged_any = True
                else:
                    _gaze_start_time.pop(attempt_id, None)

                # ---------------- IDENTITY VERIFICATION ----------------
                terminated_by_identity = False
                if stored_embedding is not None and live_embedding is not None:
                    distance = cosine_distance(stored_embedding, live_embedding)
                    if distance > FACE_MISMATCH_THRESHOLD:
                        _face_mismatch_counter[attempt_id] += 1
                    else:
                        _face_mismatch_counter[attempt_id] = 0

                    if _face_mismatch_counter[attempt_id] >= FACE_MISMATCH_CONSECUTIVE:
                        if attempt_id not in _identity_warning_issued:
                            last_eval = log_event_and_evaluate("IDENTITY_MISMATCH_WARNING", attempt_id)
                            _identity_warning_issued.add(attempt_id)
                            response["warning"] = "IDENTITY_MISMATCH"
                            _face_mismatch_counter[attempt_id] = 0
                            logged_any = True
                        else:
                            log_event_and_evaluate("FACE_MISMATCH", attempt_id)
                            terminate_attempt(attempt_id)
                            response["status"] = "TERMINATED"
                            terminated_by_identity = True

                if not terminated_by_identity:
                    if logged_any and last_eval is not None:
                        _last_eval_cache[attempt_id] = last_eval
                    eval_to_use = _last_eval_cache.get(attempt_id)
                    if eval_to_use is None:
                        eval_to_use = evaluate_attempt(attempt_id)
                        _last_eval_cache[attempt_id] = eval_to_use
                    _merge_eval(response, eval_to_use)

                should_clear = response["status"] == "TERMINATED"

    if should_clear:
        clear_attempt_state(attempt_id)

    return response
