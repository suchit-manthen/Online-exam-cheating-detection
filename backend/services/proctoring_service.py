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
from proctoring.face import analyze_face, extract_face
from proctoring.face_auth import (
    cosine_distance,
    get_face_embedding as extract_embedding,
)
from proctoring.phone import detect_phone

logger = logging.getLogger(__name__)

# =================================================
# THRESHOLDS & COOLDOWNS
# =================================================
NO_FACE_THRESHOLD = 3
NO_FACE_TIME_WINDOW = 8

MULTIPLE_FACES_DURATION_THRESHOLD = 2
MULTIPLE_FACES_COOLDOWN = 5

PHONE_DURATION_THRESHOLD = 3
PHONE_COOLDOWN = 8

HEAD_DURATION_THRESHOLD = 2
HEAD_COOLDOWN = 5

GAZE_DURATION_THRESHOLD = 2
GAZE_COOLDOWN = 5

FACE_MISMATCH_THRESHOLD = 0.35
FACE_MISMATCH_CONSECUTIVE = 3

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
        ):
            mapping.pop(attempt_id, None)
        _identity_warning_issued.discard(attempt_id)


def _merge_eval(response, eval_result):
    if eval_result.get("status"):
        response["status"] = eval_result["status"]
    if response["warning"] is None and eval_result.get("warning"):
        response["warning"] = eval_result["warning"]


def process_frame(attempt_id, frame):
    """Run AI checks on a frame, update proctoring state, log violations atomically."""
    now = time.time()
    touch_heartbeat(attempt_id)

    # Heavy AI inference stays outside the state lock
    phone_detected = detect_phone(frame)
    face_result = analyze_face(frame)

    live_embedding = None
    stored_embedding = get_face_embedding(attempt_id)
    if stored_embedding and face_result["faces"] == 1:
        face_img, face_count, _ = extract_face(frame)
        if face_count == 1 and face_img is not None:
            try:
                live_embedding = extract_embedding(face_img)
            except Exception as exc:
                logger.warning("Face embedding extraction failed for attempt %s: %s", attempt_id, exc)

    response = {
        "faces_detected": face_result["faces"],
        "direction": face_result["direction"],
        "gaze": face_result.get("gaze", "CENTER"),
        "phone_detected": phone_detected,
        "status": None,
        "warning": None,
    }

    last_eval = None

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

            _merge_eval(response, last_eval if last_eval is not None else evaluate_attempt(attempt_id))
            if response["status"] == "TERMINATED":
                clear_attempt_state(attempt_id)
            return response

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

            _head_start_time.pop(attempt_id, None)
            _gaze_start_time.pop(attempt_id, None)
            _merge_eval(response, last_eval if last_eval is not None else evaluate_attempt(attempt_id))
            if response["status"] == "TERMINATED":
                clear_attempt_state(attempt_id)
            return response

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
        else:
            _gaze_start_time.pop(attempt_id, None)

        # ---------------- IDENTITY VERIFICATION ----------------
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
                else:
                    log_event_and_evaluate("FACE_MISMATCH", attempt_id)
                    terminate_attempt(attempt_id)
                    response["status"] = "TERMINATED"
                break_return = response["status"] == "TERMINATED"
            else:
                break_return = False
        else:
            break_return = False

        if not break_return:
            _merge_eval(response, last_eval if last_eval is not None else evaluate_attempt(attempt_id))

    if response["status"] == "TERMINATED":
        clear_attempt_state(attempt_id)

    return response
