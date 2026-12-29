from flask import Blueprint, jsonify, request

from config import Config
from db.attempts import get_attempt_owner, save_face_embedding
from proctoring.face import (
    check_enrollment_liveness,
    compute_enrollment_baseline,
    extract_face,
)
from proctoring.face_auth import (
    LITE_PRESENCE_SENTINEL,
    average_embeddings,
    get_face_embedding,
    get_identity_status,
    is_identity_model_available,
)
from routes import api_error
from schemas import decode_base64_image, parse_capture_face
from services.auth_service import require_auth, user_owns_attempt
from services.demo_service import is_demo_mode_enabled
from services.proctoring_service import cache_face_embedding, set_attempt_baseline
from services.rate_limiter import rate_limit

bp = Blueprint("face_auth", __name__)

MAX_ENROLLMENT_FRAMES = 5
DEMO_CAMERA_SENTINEL = {"mode": "demo_camera"}


def _persist_face_enrollment(attempt_id, embedding, liveness_verified=False):
    try:
        return save_face_embedding(attempt_id, embedding, liveness_verified=liveness_verified)
    except TypeError:
        return save_face_embedding(attempt_id, embedding)


@bp.route("/capture-face", methods=["POST"])
@require_auth
@rate_limit(limit=15, window_seconds=60, scope="capture_face")
def capture_face():
    raw_body = request.get_json(silent=True) or {}
    demo_camera_requested = isinstance(raw_body, dict) and raw_body.get("demo_camera") is True

    if demo_camera_requested and not is_demo_mode_enabled():
        return api_error(
            403,
            "DEMO_MODE_DISABLED",
            "Demo camera mode is disabled on this server.",
        )

    if demo_camera_requested and not raw_body.get("frame") and not raw_body.get("image") and not raw_body.get("frames"):
        payload = parse_capture_face({**raw_body, "frame": "demo_camera"})
    else:
        payload = parse_capture_face(raw_body)

    owner = get_attempt_owner(payload.attempt_id)
    if owner is None:
        return api_error(404, "NOT_FOUND", "Attempt not found")
    if not user_owns_attempt(owner["user_id"], owner["account_id"]):
        return api_error(403, "FORBIDDEN", "Access denied")
    if owner["status"] != "ONGOING":
        return api_error(409, "CONFLICT", "Cannot register face for a closed exam attempt")
    if owner["face_registered"]:
        return api_error(
            409,
            "FACE_ALREADY_REGISTERED",
            "Face identity is already registered for this attempt.",
        )

    if demo_camera_requested:
        persisted = _persist_face_enrollment(
            payload.attempt_id,
            DEMO_CAMERA_SENTINEL,
            liveness_verified=True,
        )
        if not persisted:
            return api_error(
                409,
                "FACE_ALREADY_REGISTERED",
                "Face identity is already registered for this attempt.",
            )
        cache_face_embedding(payload.attempt_id, DEMO_CAMERA_SENTINEL)
        return jsonify({
            "status": "FACE_REGISTERED",
            "identity_tracking": "demo_camera",
            "samples_used": 0,
            "quality_hint": None,
            "liveness": {
                "passed": True,
                "mode": "demo_camera",
                "liveness_score": 1.0,
                "frames_checked": 0,
                "mean_frame_diff": 0.0,
                "blink_detected": False,
                "motion_detected": False,
                "reason": "Demo camera fallback enabled for recruiter walkthrough.",
            },
            "baseline_calibrated": False,
            "demo_camera": True,
        })

    # Support multi-frame centroid & liveness capture (`frames: [...]`) alongside single `frame`
    raw_frames = raw_body.get("frames")
    frame_inputs = []
    if isinstance(raw_frames, list) and len(raw_frames) > 0:
        frame_inputs = [f for f in raw_frames[:MAX_ENROLLMENT_FRAMES] if isinstance(f, str) and f.strip()]
    if not frame_inputs:
        frame_inputs = [payload.frame]

    decoded_frames = []
    valid_faces = []
    landmarks_list = []
    last_quality_hint = None
    saw_multiple = False

    for raw_frame in frame_inputs:
        image = decode_base64_image(raw_frame)
        try:
            extracted = extract_face(image, return_landmarks=True)
        except TypeError:
            extracted = extract_face(image)

        if len(extracted) == 4:
            face, face_count, quality_hint, landmarks = extracted
        else:
            face, face_count, quality_hint = extracted
            landmarks = None

        if face_count > 1:
            saw_multiple = True
            break
        if face_count == 1 and face is not None:
            decoded_frames.append(image)
            valid_faces.append(face)
            landmarks_list.append(landmarks)
            if quality_hint:
                last_quality_hint = quality_hint

    if saw_multiple:
        return api_error(400, "MULTIPLE_FACES_DETECTED", "Multiple faces detected. Ensure only you are visible in the frame.")

    if not valid_faces:
        return api_error(
            400,
            "NO_FACE_DETECTED",
            "No face detected. Center your face in balanced lighting (if wearing glasses, tilt slightly to reduce glare) and try again.",
        )

    liveness_enabled = bool(getattr(Config, "ENABLE_LIVENESS_CHECK", True))
    if liveness_enabled:
        liveness = check_enrollment_liveness(decoded_frames, valid_faces, landmarks_list)
        if len(valid_faces) < 2:
            return api_error(
                400,
                "LIVENESS_FAILED",
                "Could not detect your face consistently across multiple frames for liveness verification. Keep your face centered and try again.",
            )
        if not liveness.get("passed"):
            return api_error(
                400,
                "LIVENESS_FAILED",
                liveness.get("reason")
                or "Liveness verification failed. Move slightly or blink naturally during verification.",
            )
    else:
        liveness = {
            "passed": False,
            "mode": "disabled",
            "liveness_score": 0.0,
            "frames_checked": len(valid_faces),
            "mean_frame_diff": 0.0,
            "blink_detected": False,
            "motion_detected": False,
            "reason": "Liveness check disabled by server configuration.",
        }

    liveness_verified = bool(liveness_enabled and liveness.get("passed"))

    # Optional screen-edge gaze calibration frames (`gaze_calibration_frames: [left, right]`)
    gaze_cal_landmarks = []
    raw_cal_frames = raw_body.get("gaze_calibration_frames")
    if isinstance(raw_cal_frames, list) and len(raw_cal_frames) > 0:
        for raw_cal in raw_cal_frames[:4]:
            if not isinstance(raw_cal, str) or not raw_cal.strip():
                continue
            try:
                cal_img = decode_base64_image(raw_cal)
                cal_extracted = extract_face(cal_img, return_landmarks=True)
                if len(cal_extracted) == 4 and cal_extracted[1] == 1 and cal_extracted[3] is not None:
                    gaze_cal_landmarks.append(cal_extracted[3])
            except Exception:
                continue

    ref_shape = decoded_frames[0].shape if decoded_frames else None
    enrollment_baseline = compute_enrollment_baseline(
        landmarks_list,
        frame_shape=ref_shape,
        gaze_calibration_landmarks=gaze_cal_landmarks or None,
    )
    if enrollment_baseline is not None:
        set_attempt_baseline(payload.attempt_id, enrollment_baseline)

    if not Config.ENABLE_FACE_IDENTITY:
        persisted = _persist_face_enrollment(
            payload.attempt_id,
            {"mode": "identity_disabled"},
            liveness_verified=liveness_verified,
        )
        if not persisted:
            return api_error(
                409,
                "FACE_ALREADY_REGISTERED",
                "Face identity is already registered for this attempt.",
            )
        return jsonify({
            "status": "FACE_REGISTERED",
            "identity_tracking": "disabled",
            "samples_used": len(valid_faces),
            "quality_hint": last_quality_hint,
            "liveness": liveness,
            "baseline_calibrated": enrollment_baseline is not None,
        })

    if not is_identity_model_available():
        persisted = _persist_face_enrollment(
            payload.attempt_id,
            LITE_PRESENCE_SENTINEL,
            liveness_verified=liveness_verified,
        )
        if not persisted:
            return api_error(
                409,
                "FACE_ALREADY_REGISTERED",
                "Face identity is already registered for this attempt.",
            )
        cache_face_embedding(payload.attempt_id, LITE_PRESENCE_SENTINEL)
        return jsonify({
            "status": "FACE_REGISTERED",
            "identity_tracking": "unavailable_lite_mode",
            "samples_used": len(valid_faces),
            "quality_hint": last_quality_hint,
            "liveness": liveness,
            "baseline_calibrated": enrollment_baseline is not None,
        })

    embeddings = []
    for face in valid_faces:
        emb = get_face_embedding(face)
        if emb is not None:
            embeddings.append(emb)

    embedding = average_embeddings(embeddings) if len(embeddings) > 1 else (embeddings[0] if embeddings else None)
    if embedding is None:
        hint = last_quality_hint or "Please adjust lighting and look directly at the camera."
        return api_error(400, "FACE_EMBEDDING_FAILED", f"Unable to extract face features. {hint}")

    persisted = _persist_face_enrollment(payload.attempt_id, embedding, liveness_verified=liveness_verified)
    if not persisted:
        return api_error(
            409,
            "FACE_ALREADY_REGISTERED",
            "Face identity is already registered for this attempt.",
        )
    cache_face_embedding(payload.attempt_id, embedding)
    return jsonify({
        "status": "FACE_REGISTERED",
        "identity_tracking": "enabled",
        "identity_backend": get_identity_status(),
        "samples_used": len(embeddings),
        "quality_hint": last_quality_hint,
        "liveness": liveness,
        "baseline_calibrated": enrollment_baseline is not None,
    })
