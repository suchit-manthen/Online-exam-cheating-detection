import logging
import time
from threading import Lock

from config import Config
from db.attempts import (
    evaluate_attempt,
    get_face_embedding,
    has_identity_warning,
    increment_frames_analyzed,
    terminate_attempt,
    touch_heartbeat,
)
try:
    from db.attempts import flush_attempt_telemetry
except ImportError:
    flush_attempt_telemetry = None
from db.events import log_event_and_evaluate
from proctoring.face import (
    BASELINE_PITCH_DEG_CLAMP,
    BASELINE_PITCH_RATIO_DEFAULT,
    BASELINE_PITCH_RATIO_MAX,
    BASELINE_PITCH_RATIO_MIN,
    BASELINE_YAW_CLAMP,
    analyze_face,
    get_face_detector_status,
)
from proctoring.face_auth import (
    evaluate_face_match,
    get_face_embedding as extract_embedding,
    get_identity_status,
    is_valid_biometric_embedding,
)
from proctoring.phone import detect_phone, get_phone_detector_status
from services.state_store import create_state_store
from services.storage_service import get_storage_service

logger = logging.getLogger(__name__)

# =================================================
# PROFILE-DRIVEN THRESHOLDS & COOLDOWNS
# =================================================
# Module-level names kept as default aliases for backwards compatibility with
# callers/tests; live processing reads Config.PROCTORING_SETTINGS via _setting().
_S = Config.PROCTORING_SETTINGS

NO_FACE_THRESHOLD = _S["no_face_consecutive"]
NO_FACE_MIN_DWELL = _S["no_face_min_dwell_seconds"]
NO_FACE_COOLDOWN = _S["no_face_cooldown"]

MULTIPLE_FACES_CONSECUTIVE = _S["multiple_faces_consecutive"]
MULTIPLE_FACES_COOLDOWN = _S["multiple_faces_cooldown"]

PHONE_CONSECUTIVE = _S["phone_consecutive"]
PHONE_COOLDOWN = _S["phone_cooldown"]

HEAD_CONSECUTIVE = _S["head_consecutive"]
HEAD_MIN_DWELL = _S["head_min_dwell_seconds"]
HEAD_COOLDOWN = _S["head_cooldown"]

GAZE_CONSECUTIVE = _S["gaze_consecutive"]
GAZE_MIN_DWELL = _S["gaze_min_dwell_seconds"]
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
    "NO_FACE",
    "LOOKING_LEFT",
    "LOOKING_RIGHT",
    "LOOKING_DOWN",
    "GAZE_LEFT",
    "GAZE_RIGHT",
})

# Bounded TTL StateStore (automatically uses RedisStateStore when REDIS_URL is set)
state_store = create_state_store(
    redis_url=Config.REDIS_URL,
    ttl_seconds=Config.STATE_TTL_SECONDS,
    max_entries=Config.MAX_TRACKED_ATTEMPTS,
)

_telemetry_lock = Lock()


def _setting(key, default=None):
    return Config.PROCTORING_SETTINGS.get(key, default)


def cache_face_embedding(attempt_id, embedding):
    state_store.set_cached_embedding(attempt_id, embedding)


def set_attempt_baseline(attempt_id, baseline):
    """Store personal neutral pose & optional screen-edge gaze bounds for an attempt."""
    if not isinstance(baseline, dict):
        return
    state_store.update_state(attempt_id, {"pose_baseline": dict(baseline)})


def get_attempt_baseline(attempt_id):
    base = state_store.get_state(attempt_id).get("pose_baseline")
    return dict(base) if isinstance(base, dict) else None


def _clamp_val(value, lo, hi):
    return max(lo, min(hi, float(value)))


def _update_baseline_ema(attempt_id, metrics):
    """Slowly adapt the student's neutral pose baseline during clean centered frames."""
    if not isinstance(metrics, dict):
        return
    yaw = metrics.get("yaw_offset")
    pitch_ratio = metrics.get("pitch_ratio")
    pitch_deg = metrics.get("pitch_deg")
    if yaw is None and pitch_ratio is None and pitch_deg is None:
        return

    alpha = _clamp_val(getattr(Config, "BASELINE_EMA_ALPHA", 0.02), 0.001, 0.25)
    current = get_attempt_baseline(attempt_id)
    if current is None:
        seeded = {
            "yaw": round(_clamp_val(yaw, -BASELINE_YAW_CLAMP, BASELINE_YAW_CLAMP), 4) if yaw is not None else 0.0,
            "pitch_ratio": (
                round(_clamp_val(pitch_ratio, BASELINE_PITCH_RATIO_MIN, BASELINE_PITCH_RATIO_MAX), 4)
                if pitch_ratio is not None
                else BASELINE_PITCH_RATIO_DEFAULT
            ),
            "pitch_deg": (
                round(_clamp_val(pitch_deg, -BASELINE_PITCH_DEG_CLAMP, BASELINE_PITCH_DEG_CLAMP), 2)
                if pitch_deg is not None
                else 0.0
            ),
        }
        state_store.update_state(attempt_id, {"pose_baseline": seeded})
        return

    updated = dict(current)
    if yaw is not None:
        blended_yaw = (1.0 - alpha) * float(updated.get("yaw", 0.0)) + alpha * float(yaw)
        updated["yaw"] = round(_clamp_val(blended_yaw, -BASELINE_YAW_CLAMP, BASELINE_YAW_CLAMP), 4)
    if pitch_ratio is not None:
        prev_pr = float(updated.get("pitch_ratio", BASELINE_PITCH_RATIO_DEFAULT))
        blended_pr = (1.0 - alpha) * prev_pr + alpha * float(pitch_ratio)
        updated["pitch_ratio"] = round(
            _clamp_val(blended_pr, BASELINE_PITCH_RATIO_MIN, BASELINE_PITCH_RATIO_MAX), 4
        )
    if pitch_deg is not None:
        prev_pd = float(updated.get("pitch_deg", 0.0))
        blended_pd = (1.0 - alpha) * prev_pd + alpha * float(pitch_deg)
        updated["pitch_deg"] = round(
            _clamp_val(blended_pd, -BASELINE_PITCH_DEG_CLAMP, BASELINE_PITCH_DEG_CLAMP), 2
        )
    state_store.update_state(attempt_id, {"pose_baseline": updated})


def _track_dwell(attempt_id, key, now):
    """Track wall-clock elapsed seconds a continuous signal has persisted."""
    state_key = f"dwell_start:{key}"
    state = state_store.get_state(attempt_id)
    start_ts = state.get(state_key)
    if start_ts is None:
        state_store.update_state(attempt_id, {state_key: float(now)})
        return 0.0
    return max(0.0, float(now) - float(start_ts))


def _reset_dwell(attempt_id, key):
    state_key = f"dwell_start:{key}"
    state = state_store.get_state(attempt_id)
    if state.get(state_key) is not None:
        state_store.update_state(attempt_id, {state_key: None})


def _record_soft_window_event(attempt_id, now):
    """Record a soft behavioral event in the rolling time window and apply clean-streak decay."""
    window = max(30, int(getattr(Config, "SOFT_EVENT_WINDOW_SECONDS", 300)))
    decay = max(30, int(getattr(Config, "SOFT_EVENT_DECAY_SECONDS", 180)))
    state = state_store.get_state(attempt_id)
    raw_times = state.get("soft_event_times")
    times = [float(t) for t in raw_times] if isinstance(raw_times, list) else []

    # Prune timestamps outside the rolling window
    cutoff = float(now) - window
    times = [t for t in times if t >= cutoff]

    # Clean-streak decay: if the student stayed clean longer than decay seconds, drop oldest soft point
    if times and (float(now) - times[-1]) >= decay:
        times = times[1:]

    times.append(float(now))
    state_store.update_state(attempt_id, {"soft_event_times": times})
    return len(times), window


def _get_soft_window_count(attempt_id, now):
    window = max(30, int(getattr(Config, "SOFT_EVENT_WINDOW_SECONDS", 300)))
    state = state_store.get_state(attempt_id)
    raw_times = state.get("soft_event_times")
    if not isinstance(raw_times, list):
        return 0
    cutoff = float(now) - window
    return sum(1 for t in raw_times if float(t) >= cutoff)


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
        url = get_storage_service().save_snapshot(attempt_id, event_type, frame)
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


def _flush_telemetry_to_db(attempt_id, frame_delta=0, max_gap_seconds=None) -> bool:
    if flush_attempt_telemetry is not None:
        try:
            try:
                flush_attempt_telemetry(
                    attempt_id,
                    frame_delta=frame_delta,
                    max_gap_seconds=max_gap_seconds,
                )
            except TypeError:
                flush_attempt_telemetry(attempt_id, frame_delta=frame_delta)
            return True
        except Exception as exc:
            logger.warning("Telemetry flush failed for attempt %s: %s", attempt_id, exc)
            return False

    # Fallback when flush_attempt_telemetry is unavailable
    ok = True
    try:
        touch_heartbeat(attempt_id)
    except Exception as exc:
        ok = False
        logger.warning("Heartbeat update failed for attempt %s: %s", attempt_id, exc)
    if frame_delta > 0:
        try:
            try:
                increment_frames_analyzed(attempt_id, delta=frame_delta)
            except TypeError:
                increment_frames_analyzed(attempt_id)
        except Exception as exc:
            ok = False
            logger.warning("Failed to increment frames_analyzed for attempt %s: %s", attempt_id, exc)
    return ok


def _requeue_pending_frames(attempt_id, pending, now):
    if pending <= 0:
        return
    try:
        state_store.increment_counter(attempt_id, "pending_frames", now=now, delta=pending)
    except TypeError:
        for _ in range(pending):
            state_store.increment_counter(attempt_id, "pending_frames", now=now)


def _record_and_maybe_flush_telemetry(attempt_id, now):
    """
    Buffer frames_analyzed in state_store and flush together with last_heartbeat_at.
    Tracks max inter-frame gap to defeat blackout + burst-frame bypasses.
    Flushes immediately on the first analyzed frame (so frames_analyzed >= 1 right away),
    then batches subsequent frames every HEARTBEAT_INTERVAL_SECONDS in a single DB roundtrip.
    """
    delta_to_flush = None
    gap_to_flush = None
    with _telemetry_lock:
        state = state_store.get_state(attempt_id)
        first_frame = not bool(state.get("telemetry_started", False))
        prev_ts = state.get("last_frame_ts")
        prev_max_gap = float(state.get("max_gap_seconds") or 0.0)
        if prev_ts is not None:
            gap = max(0.0, float(now) - float(prev_ts))
            max_gap = max(prev_max_gap, gap)
        else:
            max_gap = prev_max_gap
        state_store.update_state(
            attempt_id,
            {"last_frame_ts": float(now), "max_gap_seconds": max_gap},
        )
        state_store.increment_counter(attempt_id, "pending_frames", now=now)
        heartbeat_due = state_store.try_acquire_cooldown(
            attempt_id, "__heartbeat__", HEARTBEAT_INTERVAL_SECONDS, now=now
        )
        if first_frame or heartbeat_due:
            delta_to_flush = state_store.drain_counter(attempt_id, "pending_frames")
            gap_to_flush = max_gap
            if delta_to_flush <= 0 and not first_frame:
                return

    if delta_to_flush is not None:
        if _flush_telemetry_to_db(attempt_id, frame_delta=delta_to_flush, max_gap_seconds=gap_to_flush):
            state_store.update_state(attempt_id, {"telemetry_started": True})
        elif delta_to_flush > 0:
            _requeue_pending_frames(attempt_id, delta_to_flush, now)


def flush_pending_frames(attempt_id):
    """Flush any buffered frames_analyzed count for an attempt to PostgreSQL."""
    pending = state_store.drain_counter(attempt_id, "pending_frames")
    if pending <= 0:
        return 0

    state = state_store.get_state(attempt_id)
    max_gap = float(state.get("max_gap_seconds") or 0.0)
    if not _flush_telemetry_to_db(attempt_id, frame_delta=pending, max_gap_seconds=max_gap):
        _requeue_pending_frames(attempt_id, pending, time.time())
        return 0
    state_store.update_state(attempt_id, {"telemetry_started": True})
    return pending


def clear_attempt_state(attempt_id):
    """Flush remaining buffered telemetry and evict all cached tracking state when an attempt closes."""
    try:
        flush_pending_frames(attempt_id)
    except Exception as exc:
        logger.warning("Pending frame flush during state clear failed for attempt %s: %s", attempt_id, exc)
    state_store.clear_attempt(attempt_id)


def get_store_stats():
    return state_store.stats()


def get_ml_capabilities():
    return {
        "profile": Config.PROCTORING_PROFILE,
        "face_analysis": get_face_detector_status(),
        "phone_detection": get_phone_detector_status(),
        "face_identity": get_identity_status(),
        "liveness_check": "enabled" if getattr(Config, "ENABLE_LIVENESS_CHECK", True) else "disabled",
    }


def _merge_eval(response, eval_result):
    if not eval_result:
        return
    if eval_result.get("status"):
        response["status"] = eval_result["status"]
    if eval_result.get("termination_reason") and not response.get("termination_reason"):
        response["termination_reason"] = eval_result["termination_reason"]
    if eval_result.get("cheating_score") is not None:
        response["cheating_score"] = eval_result["cheating_score"]
    if response["warning"] is None and eval_result.get("warning"):
        response["warning"] = eval_result["warning"]


def _should_run_identity_check(attempt_id, now):
    state = state_store.get_state(attempt_id)
    interval = (
        _setting("identity_recheck_interval", IDENTITY_RECHECK_INTERVAL_SECONDS)
        if state.get("identity_fast_recheck")
        else _setting("identity_check_interval", IDENTITY_CHECK_INTERVAL_SECONDS)
    )
    if state.get("force_identity_recheck"):
        state_store.update_state(attempt_id, {"force_identity_recheck": False})
        if hasattr(state_store, "reset_cooldown"):
            state_store.reset_cooldown(attempt_id, "__identity_check__")
        # Acquire a fresh normal/fast-recheck cooldown window so we run immediately now
        # without re-running on every subsequent frame.
        state_store.try_acquire_cooldown(attempt_id, "__identity_check__", interval, now=now)
        return True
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


def process_edge_heartbeat(attempt_id, edge_hint=None, ui_active=False):
    """Record telemetry for a clean client-edge cycle without invoking heavy server CV models."""
    now = time.time()
    _record_and_maybe_flush_telemetry(attempt_id, now)

    faces = 1
    if isinstance(edge_hint, dict):
        raw_faces = edge_hint.get("faces")
        if isinstance(raw_faces, int) and not isinstance(raw_faces, bool):
            faces = max(0, raw_faces)

    response = {
        "faces_detected": faces,
        "direction": "CENTER",
        "pitch": "CENTER",
        "gaze": "CENTER",
        "phone_detected": False,
        "active_event": None,
        "confirmed_event": None,
        "cheating_score": None,
        "status": None,
        "warning": None,
        "termination_reason": None,
        "ui_active": bool(ui_active),
        "soft_window_count": _get_soft_window_count(attempt_id, now),
        "inference_mode": "edge_heartbeat",
    }
    _merge_eval(response, _resolve_eval(attempt_id, None))
    if response["status"] == "TERMINATED":
        clear_attempt_state(attempt_id)
    return response


def process_frame(attempt_id, frame, ui_active=False):
    """Run AI checks with dwell filtering, baseline EMA, anti-swap rechecks, and evidence capture."""
    now = time.time()
    _record_and_maybe_flush_telemetry(attempt_id, now)

    stored_embedding = _get_cached_embedding(attempt_id)
    has_biometric_ref = is_valid_biometric_embedding(stored_embedding)
    run_identity = has_biometric_ref and _should_run_identity_check(attempt_id, now)

    phone_detected = detect_phone(frame)
    baseline = get_attempt_baseline(attempt_id)
    try:
        face_result = analyze_face(frame, return_crop=run_identity, baseline=baseline)
    except TypeError:
        face_result = analyze_face(frame, return_crop=run_identity)

    live_embedding = None
    if run_identity and face_result["faces"] == 1:
        if face_result.get("face_crop") is not None:
            try:
                live_embedding = extract_embedding(face_result["face_crop"])
            except Exception as exc:
                logger.warning("Face embedding extraction failed for attempt %s: %s", attempt_id, exc)
        if live_embedding is None:
            state_store.update_state(attempt_id, {"force_identity_recheck": True})

    metrics = face_result.get("metrics") if isinstance(face_result, dict) else None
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
        "ui_active": bool(ui_active),
        "soft_window_count": _get_soft_window_count(attempt_id, now),
        "inference_mode": "full",
    }

    last_eval = None

    # ---------------- PHONE (with consecutive-frame hysteresis) ----------------
    phone_consecutive = _setting("phone_consecutive", PHONE_CONSECUTIVE)
    phone_cooldown = _setting("phone_cooldown", PHONE_COOLDOWN)
    if phone_detected:
        p_count = state_store.increment_counter(attempt_id, "phone", now=now)
        if p_count >= phone_consecutive and state_store.try_acquire_cooldown(
            attempt_id, "PHONE_DETECTED", phone_cooldown, now=now
        ):
            last_eval = _log_violation("PHONE_DETECTED", attempt_id, frame=frame, now=now)
            response["confirmed_event"] = "PHONE_DETECTED"
            state_store.reset_counter(attempt_id, "phone")
    else:
        state_store.reset_counter(attempt_id, "phone")

    event = face_result["event"]

    # ---------------- NO FACE (wall-clock dwell filters brief hand-scratch/eye-rub occlusions) ----------------
    if event == "NO_FACE":
        # Anti-swap: force immediate identity re-check once a single face returns
        state_store.update_state(attempt_id, {"force_identity_recheck": True})
        count = state_store.increment_counter(attempt_id, "no_face", now=now)
        dwell = _track_dwell(attempt_id, "no_face", now)
        no_face_threshold = _setting("no_face_consecutive", NO_FACE_THRESHOLD)
        no_face_min_dwell = _setting("no_face_min_dwell_seconds", NO_FACE_MIN_DWELL)
        no_face_cooldown = _setting("no_face_cooldown", NO_FACE_COOLDOWN)
        if (
            count >= no_face_threshold
            and dwell >= no_face_min_dwell
            and state_store.try_acquire_cooldown(attempt_id, "NO_FACE", no_face_cooldown, now=now)
        ):
            win_count, win_secs = _record_soft_window_event(attempt_id, now)
            last_eval = _log_violation(
                "NO_FACE",
                attempt_id,
                frame=frame,
                now=now,
                details={
                    "dwell_seconds": round(dwell, 1),
                    "soft_window_count": win_count,
                    "window_seconds": win_secs,
                },
            )
            response["confirmed_event"] = response["confirmed_event"] or "NO_FACE"
            response["soft_window_count"] = win_count
            state_store.reset_counter(attempt_id, "no_face")
            _reset_dwell(attempt_id, "no_face")

        _merge_eval(response, _resolve_eval(attempt_id, last_eval))
        if response["status"] == "TERMINATED":
            clear_attempt_state(attempt_id)
        return response

    state_store.reset_counter(attempt_id, "no_face")
    _reset_dwell(attempt_id, "no_face")

    # ---------------- MULTIPLE FACES ----------------
    if event == "MULTIPLE_FACES":
        # Anti-swap: force immediate identity re-check once a single face returns
        state_store.update_state(attempt_id, {"force_identity_recheck": True})
        mf_count = state_store.increment_counter(attempt_id, "multiple_faces", now=now)
        mf_consecutive = _setting("multiple_faces_consecutive", MULTIPLE_FACES_CONSECUTIVE)
        mf_cooldown = _setting("multiple_faces_cooldown", MULTIPLE_FACES_COOLDOWN)
        if mf_count >= mf_consecutive and state_store.try_acquire_cooldown(
            attempt_id, "MULTIPLE_FACES", mf_cooldown, now=now
        ):
            last_eval = _log_violation("MULTIPLE_FACES", attempt_id, frame=frame, now=now)
            response["confirmed_event"] = response["confirmed_event"] or "MULTIPLE_FACES"
            state_store.reset_counter(attempt_id, "multiple_faces")

        _merge_eval(response, _resolve_eval(attempt_id, last_eval))
        if response["status"] == "TERMINATED":
            clear_attempt_state(attempt_id)
        return response

    state_store.reset_counter(attempt_id, "multiple_faces")

    # ---------------- HEAD DIRECTION (wall-clock dwell + baseline-calibrated, deduplicated with gaze) ----------------
    head_active = event in ("LOOKING_LEFT", "LOOKING_RIGHT", "LOOKING_DOWN")
    head_consecutive = _setting("head_consecutive", HEAD_CONSECUTIVE)
    head_min_dwell = _setting("head_min_dwell_seconds", HEAD_MIN_DWELL)
    head_cooldown = _setting("head_cooldown", HEAD_COOLDOWN)
    if head_active:
        h_count = state_store.increment_counter(attempt_id, f"head:{event}", now=now)
        h_dwell = _track_dwell(attempt_id, f"head:{event}", now)
        for other in ("LOOKING_LEFT", "LOOKING_RIGHT", "LOOKING_DOWN"):
            if other != event:
                state_store.reset_counter(attempt_id, f"head:{other}")
                _reset_dwell(attempt_id, f"head:{other}")
        if (
            h_count >= head_consecutive
            and h_dwell >= head_min_dwell
            and state_store.try_acquire_cooldown(attempt_id, event, head_cooldown, now=now)
        ):
            win_count, win_secs = _record_soft_window_event(attempt_id, now)
            head_details = {
                "dwell_seconds": round(h_dwell, 1),
                "soft_window_count": win_count,
                "window_seconds": win_secs,
            }
            if isinstance(metrics, dict) and metrics.get("pitch_deg") is not None:
                head_details["pitch_deg"] = round(float(metrics["pitch_deg"]), 1)
            last_eval = _log_violation(event, attempt_id, frame=frame, now=now, details=head_details)
            response["confirmed_event"] = response["confirmed_event"] or event
            response["soft_window_count"] = win_count
            state_store.reset_counter(attempt_id, f"head:{event}")
            _reset_dwell(attempt_id, f"head:{event}")
    else:
        for other in ("LOOKING_LEFT", "LOOKING_RIGHT", "LOOKING_DOWN"):
            state_store.reset_counter(attempt_id, f"head:{other}")
            _reset_dwell(attempt_id, f"head:{other}")

    # ---------------- GAZE DIRECTION (sustained off-screen fixation; suppressed while actively using UI) ----------------
    gaze_event = face_result.get("gaze_event")
    gaze_consecutive = _setting("gaze_consecutive", GAZE_CONSECUTIVE)
    gaze_min_dwell = _setting("gaze_min_dwell_seconds", GAZE_MIN_DWELL)
    gaze_cooldown = _setting("gaze_cooldown", GAZE_COOLDOWN)
    if not head_active and not ui_active and gaze_event in ("GAZE_LEFT", "GAZE_RIGHT"):
        g_count = state_store.increment_counter(attempt_id, f"gaze:{gaze_event}", now=now)
        g_dwell = _track_dwell(attempt_id, f"gaze:{gaze_event}", now)
        other_gaze = "GAZE_RIGHT" if gaze_event == "GAZE_LEFT" else "GAZE_LEFT"
        state_store.reset_counter(attempt_id, f"gaze:{other_gaze}")
        _reset_dwell(attempt_id, f"gaze:{other_gaze}")
        if (
            g_count >= gaze_consecutive
            and g_dwell >= gaze_min_dwell
            and state_store.try_acquire_cooldown(attempt_id, gaze_event, gaze_cooldown, now=now)
        ):
            win_count, win_secs = _record_soft_window_event(attempt_id, now)
            last_eval = _log_violation(
                gaze_event,
                attempt_id,
                frame=frame,
                now=now,
                details={
                    "dwell_seconds": round(g_dwell, 1),
                    "soft_window_count": win_count,
                    "window_seconds": win_secs,
                },
            )
            response["confirmed_event"] = response["confirmed_event"] or gaze_event
            response["soft_window_count"] = win_count
            state_store.reset_counter(attempt_id, f"gaze:{gaze_event}")
            _reset_dwell(attempt_id, f"gaze:{gaze_event}")
    else:
        state_store.reset_counter(attempt_id, "gaze:GAZE_LEFT")
        state_store.reset_counter(attempt_id, "gaze:GAZE_RIGHT")
        _reset_dwell(attempt_id, "gaze:GAZE_LEFT")
        _reset_dwell(attempt_id, "gaze:GAZE_RIGHT")

    # Slowly adapt personal neutral pose baseline during clean centered frames
    if not head_active and event is None and metrics is not None:
        _update_baseline_ema(attempt_id, metrics)

    # ---------------- DUAL-BAND IDENTITY VERIFICATION (Anti-Swap) ----------------
    if has_biometric_ref and is_valid_biometric_embedding(live_embedding):
        match_threshold = _setting("identity_match_threshold", FACE_MISMATCH_THRESHOLD)
        hard_mismatch_threshold = _setting("identity_hard_mismatch_threshold", FACE_HARD_MISMATCH_THRESHOLD)
        mismatch_consecutive = _setting("identity_mismatch_consecutive", FACE_MISMATCH_CONSECUTIVE)
        uncertain_consecutive = _setting("identity_uncertain_consecutive", FACE_UNCERTAIN_CONSECUTIVE)

        band, distance = evaluate_face_match(
            stored_embedding,
            live_embedding,
            match_threshold=match_threshold,
            hard_mismatch_threshold=hard_mismatch_threshold,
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
                triggered = mismatches >= mismatch_consecutive
            else:
                uncertain = state_store.increment_counter(attempt_id, "identity_uncertain", now=now)
                triggered = uncertain >= uncertain_consecutive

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
                    eval_res = _log_violation(
                        "FACE_MISMATCH",
                        attempt_id,
                        frame=frame,
                        now=now,
                        details=dist_details,
                    )
                    _merge_eval(response, _resolve_eval(attempt_id, eval_res))
                    if response["status"] != "TERMINATED":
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
