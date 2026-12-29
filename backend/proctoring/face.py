import importlib.util
import logging
import math
import os
import threading
from threading import Lock

import cv2
import numpy as np

from config import Config

logger = logging.getLogger(__name__)

# --------------------------------------------------
# Lazy Thread-Local MediaPipe / OpenCV Face Setup
# --------------------------------------------------
# _mp_init_lock guards only the one-time import/availability probe.
# Each worker thread owns its own FaceMesh, FaceDetection, and CascadeClassifier
# via threading.local() so concurrent Gunicorn threads run in true parallel.
_mp_init_lock = Lock()
_mp_module = None
_mediapipe_available = None
_thread_local = threading.local()

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HAAR_PATH = os.path.join(BASE_DIR, "haarcascade_frontalface_default.xml")

# MediaPipe 6-point eye landmark indices (Soukupova & Cech EAR convention)
# [outer/inner corner, upper1, upper2, opposite corner, lower2, lower1]
_RIGHT_EYE_EAR_IDX = (33, 160, 158, 133, 153, 144)
_LEFT_EYE_EAR_IDX = (362, 385, 387, 263, 373, 380)

# Anti-spoofing / quality thresholds
LIVENESS_MIN_MAD = 0.8
LIVENESS_MIN_LANDMARK_SHIFT = 0.012
LIVENESS_MIN_EAR_RANGE = 0.05
BLUR_LAPLACIAN_THRESHOLD = 25.0


class _MediaPipeHolder:
    """Owns per-thread MediaPipe graphs and closes them when the thread exits."""

    def __init__(self, mesh, detection):
        self.mesh = mesh
        self.detection = detection

    def close(self):
        for attr in ("mesh", "detection"):
            graph = getattr(self, attr, None)
            if graph is not None:
                try:
                    graph.close()
                except Exception:
                    pass
                setattr(self, attr, None)

    def __del__(self):
        self.close()


def _to_rgb(frame):
    if frame.ndim == 2:
        return cv2.cvtColor(frame, cv2.COLOR_GRAY2RGB)
    if frame.ndim == 3 and frame.shape[2] == 1:
        return cv2.cvtColor(frame[:, :, 0], cv2.COLOR_GRAY2RGB)
    if frame.ndim == 3 and frame.shape[2] == 4:
        return cv2.cvtColor(frame, cv2.COLOR_BGRA2RGB)
    return cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)


def _to_gray(frame):
    if frame.ndim == 2:
        return frame
    if frame.ndim == 3 and frame.shape[2] == 1:
        return frame[:, :, 0]
    if frame.ndim == 3 and frame.shape[2] == 4:
        return cv2.cvtColor(frame, cv2.COLOR_BGRA2GRAY)
    return cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)


def _ensure_mediapipe_available():
    global _mp_module, _mediapipe_available
    if not Config.ENABLE_FACE_ANALYSIS:
        return False
    if _mediapipe_available is not None:
        return _mediapipe_available

    with _mp_init_lock:
        if _mediapipe_available is not None:
            return _mediapipe_available
        mesh = None
        detection = None
        try:
            import mediapipe as mp

            if not hasattr(mp, "solutions") or not hasattr(mp.solutions, "face_mesh"):
                raise RuntimeError("mediapipe.solutions.face_mesh not available")

            # Warm-validate construction on the initializing thread so broken
            # model assets trigger immediate fallback instead of failing later.
            mesh = mp.solutions.face_mesh.FaceMesh(
                static_image_mode=True,
                max_num_faces=2,
                refine_landmarks=True,
                min_detection_confidence=0.45,
            )
            detection = mp.solutions.face_detection.FaceDetection(
                model_selection=0,
                min_detection_confidence=0.4,
            )
            _thread_local.mp_holder = _MediaPipeHolder(mesh, detection)
            _mp_module = mp
            _mediapipe_available = True
            logger.info("MediaPipe FaceMesh & FaceDetection initialized (per-thread instances)")
        except Exception as exc:
            for graph in (mesh, detection):
                if graph is not None:
                    try:
                        graph.close()
                    except Exception:
                        pass
            _mediapipe_available = False
            logger.warning("MediaPipe unavailable (%s); falling back to OpenCV Haar Cascade", exc)

    return _mediapipe_available


def _get_thread_mediapipe():
    if not _ensure_mediapipe_available():
        return None, None

    holder = getattr(_thread_local, "mp_holder", None)
    if holder is None or holder.mesh is None or holder.detection is None:
        mesh = None
        detection = None
        try:
            mesh = _mp_module.solutions.face_mesh.FaceMesh(
                static_image_mode=True,
                max_num_faces=2,
                refine_landmarks=True,
                min_detection_confidence=0.45,
            )
            detection = _mp_module.solutions.face_detection.FaceDetection(
                model_selection=0,
                min_detection_confidence=0.4,
            )
            holder = _MediaPipeHolder(mesh, detection)
            _thread_local.mp_holder = holder
        except Exception as exc:
            for graph in (mesh, detection):
                if graph is not None:
                    try:
                        graph.close()
                    except Exception:
                        pass
            logger.warning("Worker-thread MediaPipe init failed (%s); falling back to Haar", exc)
            return None, None
    return holder.mesh, holder.detection


def _get_thread_haar():
    cascade = getattr(_thread_local, "haar_cascade", None)
    if cascade is not None:
        return cascade

    if not hasattr(cv2, "CascadeClassifier"):
        logger.warning("OpenCV build lacks CascadeClassifier; Haar face fallback unavailable")
        return None

    haar_dir = getattr(getattr(cv2, "data", None), "haarcascades", None)
    cascade_file = HAAR_PATH if os.path.exists(HAAR_PATH) else (
        os.path.join(haar_dir, "haarcascade_frontalface_default.xml") if haar_dir else ""
    )
    if not cascade_file or not os.path.exists(cascade_file):
        logger.warning("Haar cascade file not found at %s", cascade_file)
        return None

    cascade = cv2.CascadeClassifier(cascade_file)
    if cascade.empty():
        logger.warning("Failed to load Haar cascade from %s", cascade_file)
        return None
    _thread_local.haar_cascade = cascade
    return cascade


def get_face_detector_status():
    if not Config.ENABLE_FACE_ANALYSIS:
        return "disabled"
    if _mediapipe_available is True:
        return "mediapipe"
    if _mediapipe_available is False:
        return "opencv_haar_fallback"
    if importlib.util.find_spec("mediapipe") is None:
        return "opencv_haar_fallback"
    return "lazy_ready"


# --------------------------------------------------
# POSE & GAZE METRIC EXTRACTION + PERSONAL BASELINE CALIBRATION
# --------------------------------------------------
BASELINE_YAW_CLAMP = 0.12
BASELINE_PITCH_RATIO_MIN = 0.38
BASELINE_PITCH_RATIO_MAX = 0.56
BASELINE_PITCH_RATIO_DEFAULT = 0.48
BASELINE_PITCH_DEG_CLAMP = 10.0


def _clamp(value, lo, hi):
    return max(lo, min(hi, float(value)))


def extract_pose_metrics(landmarks, frame_shape=None):
    """Extract raw normalized head yaw, pitch ratio, 3D pitch degrees, and bilateral iris ratio."""
    yaw_offset = None
    if landmarks is not None and len(landmarks) > 454:
        left_x = landmarks[234].x
        right_x = landmarks[454].x
        face_width = right_x - left_x
        if face_width > 1e-4:
            face_center_x = (left_x + right_x) / 2.0
            yaw_offset = float((landmarks[1].x - face_center_x) / face_width)

    pitch_ratio = None
    pitch_deg = None
    if landmarks is not None and len(landmarks) > 263:
        eye_mid_y = (landmarks[33].y + landmarks[263].y) / 2.0
        face_height = landmarks[152].y - eye_mid_y
        if face_height > 1e-4:
            pitch_ratio = float((landmarks[1].y - eye_mid_y) / face_height)
        pitch_deg = _estimate_pitch_degrees_pnp(landmarks, frame_shape)

    iris_ratio = None
    ratios = []
    if landmarks is not None and len(landmarks) > 468:
        r_left = _single_eye_ratio(landmarks, 33, 133, 468)
        if r_left is not None:
            ratios.append(r_left)
    if landmarks is not None and len(landmarks) > 473:
        r_right = _single_eye_ratio(landmarks, 362, 263, 473)
        if r_right is not None:
            ratios.append(r_right)
    if ratios:
        iris_ratio = float(sum(ratios) / len(ratios))

    return {
        "yaw_offset": yaw_offset,
        "pitch_ratio": pitch_ratio,
        "pitch_deg": pitch_deg,
        "iris_ratio": iris_ratio,
    }


def compute_enrollment_baseline(landmarks_list, frame_shape=None, gaze_calibration_landmarks=None):
    """
    Compute a clamped personal neutral pose baseline from enrollment frames, plus
    optional screen-edge gaze bounds when calibration frames are provided.
    """
    yaws, pitch_ratios, pitch_degs, iris_vals = [], [], [], []
    for lms in landmarks_list or []:
        if lms is None:
            continue
        m = extract_pose_metrics(lms, frame_shape=frame_shape)
        if m["yaw_offset"] is not None:
            yaws.append(m["yaw_offset"])
        if m["pitch_ratio"] is not None:
            pitch_ratios.append(m["pitch_ratio"])
        if m["pitch_deg"] is not None:
            pitch_degs.append(m["pitch_deg"])
        if m["iris_ratio"] is not None:
            iris_vals.append(m["iris_ratio"])

    if not yaws and not pitch_ratios and not iris_vals:
        return None

    baseline = {
        "yaw": round(_clamp(float(np.median(yaws)), -BASELINE_YAW_CLAMP, BASELINE_YAW_CLAMP), 4) if yaws else 0.0,
        "pitch_ratio": (
            round(_clamp(float(np.median(pitch_ratios)), BASELINE_PITCH_RATIO_MIN, BASELINE_PITCH_RATIO_MAX), 4)
            if pitch_ratios
            else BASELINE_PITCH_RATIO_DEFAULT
        ),
        "pitch_deg": (
            round(_clamp(float(np.median(pitch_degs)), -BASELINE_PITCH_DEG_CLAMP, BASELINE_PITCH_DEG_CLAMP), 2)
            if pitch_degs
            else 0.0
        ),
    }

    cal_iris = []
    for lms in gaze_calibration_landmarks or []:
        if lms is None:
            continue
        m = extract_pose_metrics(lms, frame_shape=frame_shape)
        if m["iris_ratio"] is not None:
            cal_iris.append(m["iris_ratio"])

    if len(cal_iris) >= 2:
        g_min = _clamp(min(cal_iris), 0.15, 0.45)
        g_max = _clamp(max(cal_iris), 0.55, 0.85)
        if g_max - g_min >= 0.08:
            baseline["gaze_bounds"] = {"min": round(g_min, 4), "max": round(g_max, 4)}

    return baseline


# --------------------------------------------------
# HEAD MOVEMENT ANALYSIS (Distance-normalized, baseline-calibrated)
# --------------------------------------------------
def analyze_head_direction(landmarks, yaw_threshold=None, baseline_yaw=0.0):
    threshold = yaw_threshold if yaw_threshold is not None else Config.PROCTORING_SETTINGS["head_yaw_threshold"]
    nose_x = landmarks[1].x
    left_x = landmarks[234].x
    right_x = landmarks[454].x

    face_width = right_x - left_x
    if face_width <= 1e-4:
        return "CENTER", None

    face_center_x = (left_x + right_x) / 2.0
    normalized_offset = (nose_x - face_center_x) / face_width
    adjusted_offset = normalized_offset - float(baseline_yaw or 0.0)

    if adjusted_offset > threshold:
        return "LEFT", "LOOKING_LEFT"
    if adjusted_offset < -threshold:
        return "RIGHT", "LOOKING_RIGHT"

    return "CENTER", None


# --------------------------------------------------
# VERTICAL HEAD PITCH ANALYSIS (Normalized ratio + 3D solvePnP)
# --------------------------------------------------
# Canonical 3D face landmarks in a right-handed OpenCV camera coordinate frame
# when facing straight at the camera (+X right, +Y down, +Z deeper from camera).
# Calibrated to anthropomorphic / MediaPipe neutral face proportions so a
# straight-ahead face yields ~0 deg pitch and tilting chin down yields positive pitch.
_MODEL_POINTS_3D = np.array(
    [
        (0.0, 0.0, 0.0),          # Nose tip (1)
        (0.0, 56.0, 14.0),        # Chin (152)
        (-44.0, -36.0, 26.0),     # Left eye outer corner (33)
        (44.0, -36.0, 26.0),      # Right eye outer corner (263)
        (-28.0, 25.0, 22.0),      # Left mouth corner (61)
        (28.0, 25.0, 22.0),       # Right mouth corner (291)
    ],
    dtype=np.float64,
)


def _estimate_pitch_degrees_pnp(landmarks, frame_shape):
    if frame_shape is None or len(landmarks) <= 291:
        return None
    h, w = frame_shape[:2]
    if h <= 0 or w <= 0:
        return None
    try:
        image_points = np.array(
            [
                (landmarks[1].x * w, landmarks[1].y * h),
                (landmarks[152].x * w, landmarks[152].y * h),
                (landmarks[33].x * w, landmarks[33].y * h),
                (landmarks[263].x * w, landmarks[263].y * h),
                (landmarks[61].x * w, landmarks[61].y * h),
                (landmarks[291].x * w, landmarks[291].y * h),
            ],
            dtype=np.float64,
        )
        focal = float(w)
        cam_matrix = np.array(
            [[focal, 0.0, w / 2.0], [0.0, focal, h / 2.0], [0.0, 0.0, 1.0]],
            dtype=np.float64,
        )
        dist_coeffs = np.zeros((4, 1), dtype=np.float64)

        # Initialize in front of the camera (+Z) so iterative PnP never flips
        # into the behind-the-camera mirror basin (tz < 0, roll ~ +/-180 deg).
        rvec_init = np.zeros((3, 1), dtype=np.float64)
        tvec_init = np.array([[0.0], [0.0], [500.0]], dtype=np.float64)
        ok, rvec, tvec = cv2.solvePnP(
            _MODEL_POINTS_3D,
            image_points,
            cam_matrix,
            dist_coeffs,
            rvec=rvec_init,
            tvec=tvec_init,
            useExtrinsicGuess=True,
            flags=cv2.SOLVEPNP_ITERATIVE,
        )
        if not ok or float(tvec[2, 0]) <= 0.0:
            return None

        rmat, _ = cv2.Rodrigues(rvec)
        if float(rmat[2, 2]) <= 0.0:
            return None
        pitch_deg = math.degrees(
            math.atan2(-float(rmat[1, 2]), math.hypot(float(rmat[0, 2]), float(rmat[2, 2])))
        )
        return pitch_deg if math.isfinite(pitch_deg) else None
    except Exception:
        return None


def analyze_head_pitch(
    landmarks,
    frame_shape=None,
    pitch_down_deg=None,
    ratio_threshold=None,
    baseline_pitch_ratio=None,
    baseline_pitch_deg=0.0,
):
    """
    Detect sustained downward head tilt (e.g., looking at a phone/notes on a desk).
    Combines a scale-invariant vertical nose ratio with 3D solvePnP when available,
    adjusted relative to the student's personal neutral baseline.
    Returns: (pitch_label: "CENTER"|"DOWN", event: None|"LOOKING_DOWN")
    """
    if len(landmarks) <= 263:
        return "CENTER", None

    max_deg = pitch_down_deg if pitch_down_deg is not None else Config.PROCTORING_SETTINGS["head_pitch_down_deg"]
    max_ratio = (
        ratio_threshold if ratio_threshold is not None else Config.PROCTORING_SETTINGS["head_pitch_ratio_threshold"]
    )
    if baseline_pitch_ratio is not None:
        ratio_shift = _clamp(float(baseline_pitch_ratio) - BASELINE_PITCH_RATIO_DEFAULT, -0.08, 0.08)
        max_ratio = max_ratio + ratio_shift

    eye_mid_y = (landmarks[33].y + landmarks[263].y) / 2.0
    chin_y = landmarks[152].y
    nose_y = landmarks[1].y
    face_height = chin_y - eye_mid_y
    if face_height <= 1e-4:
        return "CENTER", None

    vertical_ratio = (nose_y - eye_mid_y) / face_height
    if vertical_ratio >= max_ratio:
        return "DOWN", "LOOKING_DOWN"

    # Secondary check using 3D pose (+pitch_deg = chin down / forehead forward = LOOKING_DOWN)
    pitch_deg = _estimate_pitch_degrees_pnp(landmarks, frame_shape)
    if pitch_deg is not None and (pitch_deg - float(baseline_pitch_deg or 0.0)) >= abs(max_deg) and vertical_ratio >= 0.45:
        return "DOWN", "LOOKING_DOWN"

    return "CENTER", None


# --------------------------------------------------
# BILATERAL EYE GAZE ANALYSIS (Reduces glasses & normal reading false positives)
# --------------------------------------------------
def _single_eye_ratio(landmarks, outer_idx, inner_idx, iris_idx):
    p_a = landmarks[outer_idx].x
    p_b = landmarks[inner_idx].x
    left_x = min(p_a, p_b)
    right_x = max(p_a, p_b)
    eye_width = right_x - left_x
    if eye_width <= 1e-4:
        return None
    return (landmarks[iris_idx].x - left_x) / eye_width


def analyze_eye_gaze(landmarks, left_threshold=None, right_threshold=None, calibrated_bounds=None):
    g_left = left_threshold if left_threshold is not None else Config.PROCTORING_SETTINGS["gaze_left"]
    g_right = right_threshold if right_threshold is not None else Config.PROCTORING_SETTINGS["gaze_right"]

    if isinstance(calibrated_bounds, dict) and "min" in calibrated_bounds and "max" in calibrated_bounds:
        margin = float(getattr(Config, "GAZE_CALIBRATION_MARGIN", 0.08))
        g_left = max(0.05, min(g_left, float(calibrated_bounds["min"]) - margin))
        g_right = min(0.95, max(g_right, float(calibrated_bounds["max"]) + margin))

    ratios = []
    # Left iris (468 between 33 and 133) + Right iris (473 between 362 and 263)
    if len(landmarks) > 468:
        r_left = _single_eye_ratio(landmarks, 33, 133, 468)
        if r_left is not None:
            ratios.append(r_left)
    if len(landmarks) > 473:
        r_right = _single_eye_ratio(landmarks, 362, 263, 473)
        if r_right is not None:
            ratios.append(r_right)

    if not ratios:
        return "CENTER", None

    iris_position = sum(ratios) / len(ratios)
    if iris_position < g_left:
        return "LEFT", "GAZE_LEFT"
    if iris_position > g_right:
        return "RIGHT", "GAZE_RIGHT"

    return "CENTER", None


# --------------------------------------------------
# EYE ASPECT RATIO & MULTI-FRAME ANTI-SPOOFING / LIVENESS
# --------------------------------------------------
def _lm_distance(landmarks, idx_a, idx_b, scale_x=1.0, scale_y=1.0):
    dx = (landmarks[idx_a].x - landmarks[idx_b].x) * scale_x
    dy = (landmarks[idx_a].y - landmarks[idx_b].y) * scale_y
    return math.hypot(dx, dy)


def _single_eye_ear(landmarks, indices, scale_x=1.0, scale_y=1.0):
    p1, p2, p3, p4, p5, p6 = indices
    horiz = _lm_distance(landmarks, p1, p4, scale_x, scale_y)
    if horiz <= 1e-6:
        return None
    vert1 = _lm_distance(landmarks, p2, p6, scale_x, scale_y)
    vert2 = _lm_distance(landmarks, p3, p5, scale_x, scale_y)
    return (vert1 + vert2) / (2.0 * horiz)


def compute_eye_aspect_ratio(landmarks, frame_shape=None):
    """
    Compute mean Eye Aspect Ratio (EAR) across both eyes using MediaPipe's
    6-point eye landmarks. Open eyes typically yield ~0.25-0.35; blinks dip < 0.20.
    """
    if landmarks is None or len(landmarks) <= max(_LEFT_EYE_EAR_IDX):
        return None

    scale_x = 1.0
    scale_y = 1.0
    if frame_shape is not None and len(frame_shape) >= 2:
        h, w = frame_shape[:2]
        if w > 0 and h > 0:
            scale_x = float(w)
            scale_y = float(h)

    ears = []
    for eye_idx in (_RIGHT_EYE_EAR_IDX, _LEFT_EYE_EAR_IDX):
        ear = _single_eye_ear(landmarks, eye_idx, scale_x=scale_x, scale_y=scale_y)
        if ear is not None and math.isfinite(ear):
            ears.append(ear)

    if not ears:
        return None
    return float(sum(ears) / len(ears))


def _compute_landmark_motion(valid_landmarks):
    """Measure scale-normalized facial micro-movement (translation + 3D parallax) across frames."""
    poses = []
    for lms in valid_landmarks:
        iod = math.hypot(lms[263].x - lms[33].x, lms[263].y - lms[33].y)
        if iod <= 1e-4:
            continue
        eye_mid_x = (lms[33].x + lms[263].x) / 2.0
        eye_mid_y = (lms[33].y + lms[263].y) / 2.0
        nose_x, nose_y = lms[1].x, lms[1].y
        rel_nose_x = (nose_x - eye_mid_x) / iod
        rel_nose_y = (nose_y - eye_mid_y) / iod
        poses.append((nose_x, nose_y, rel_nose_x, rel_nose_y, iod))

    if len(poses) < 2:
        return 0.0

    shifts = []
    # Check both consecutive steps and start-to-end span so smooth gradual motion counts.
    pairs = [(i - 1, i) for i in range(1, len(poses))]
    if len(poses) > 2:
        pairs.append((0, len(poses) - 1))

    for i, j in pairs:
        nx1, ny1, rx1, ry1, iod1 = poses[i]
        nx2, ny2, rx2, ry2, iod2 = poses[j]
        mean_iod = max(1e-4, (iod1 + iod2) / 2.0)
        trans_shift = math.hypot(nx2 - nx1, ny2 - ny1) / mean_iod
        parallax_shift = math.hypot(rx2 - rx1, ry2 - ry1)
        shifts.append(max(trans_shift, parallax_shift))

    return float(max(shifts)) if shifts else 0.0


def check_enrollment_liveness(frames, face_crops, landmarks_list=None):
    """
    Evaluate multi-frame enrollment frames for anti-spoofing / replay resistance.

    Checks:
      1. Inter-frame normalized pixel Mean Absolute Difference (MAD) across cropped faces
         to reject static photos / frozen virtual camera replays (MAD < 0.8).
      2. When MediaPipe landmarks are available across >= 2 frames, checks for natural
         micro-movement (nose/eye shift) and/or EAR blink dips to score liveness in [0, 1].
    """
    valid_crops = [c for c in (face_crops or []) if c is not None and getattr(c, "size", 0) > 0]
    if len(valid_crops) < 2:
        return {
            "passed": False,
            "mode": "single_frame",
            "liveness_score": 0.0,
            "frames_checked": len(valid_crops),
            "mean_frame_diff": 0.0,
            "blink_detected": False,
            "motion_detected": False,
            "reason": "Single frame provided; multi-frame liveness not verified.",
        }

    # Normalize all cropped faces to a shared grayscale grid and compute pairwise MAD
    canonical_grays = []
    for crop in valid_crops:
        gray = _to_gray(crop)
        resized = cv2.resize(gray, (128, 128), interpolation=cv2.INTER_AREA).astype(np.float32)
        canonical_grays.append(resized)

    pair_mads = [
        float(np.mean(np.abs(canonical_grays[i] - canonical_grays[i - 1])))
        for i in range(1, len(canonical_grays))
    ]
    mean_mad = float(np.mean(pair_mads))

    if mean_mad < LIVENESS_MIN_MAD:
        score = round(max(0.0, min(0.25, mean_mad / 3.2)), 3)
        return {
            "passed": False,
            "mode": "multi_frame",
            "liveness_score": score,
            "frames_checked": len(valid_crops),
            "mean_frame_diff": round(mean_mad, 3),
            "blink_detected": False,
            "motion_detected": False,
            "reason": "Static or replayed image detected. Move slightly or blink naturally during verification.",
        }

    valid_lms = [
        lm for lm in (landmarks_list or [])
        if lm is not None and len(lm) > max(_LEFT_EYE_EAR_IDX)
    ]

    if len(valid_lms) >= 2:
        ref_shape = None
        if frames:
            for f in frames:
                if f is not None and getattr(f, "size", 0) > 0:
                    ref_shape = f.shape
                    break

        ears = [compute_eye_aspect_ratio(lm, frame_shape=ref_shape) for lm in valid_lms]
        ears = [e for e in ears if e is not None]
        ear_range = (max(ears) - min(ears)) if len(ears) >= 2 else 0.0
        ear_min = min(ears) if ears else 1.0
        ear_max = max(ears) if ears else 0.0
        blink_detected = bool(
            ear_range >= LIVENESS_MIN_EAR_RANGE or (ear_min < 0.21 and ear_max >= 0.24)
        )

        landmark_shift = _compute_landmark_motion(valid_lms)
        motion_detected = bool(landmark_shift >= LIVENESS_MIN_LANDMARK_SHIFT)

        pixel_comp = min(1.0, mean_mad / 6.0) * 0.45
        motion_comp = min(1.0, landmark_shift / 0.04) * 0.35
        blink_comp = 0.20 if blink_detected else min(1.0, ear_range / LIVENESS_MIN_EAR_RANGE) * 0.15
        liveness_score = round(min(1.0, pixel_comp + motion_comp + blink_comp), 3)

        if blink_detected or motion_detected or mean_mad >= 2.0:
            return {
                "passed": True,
                "mode": "multi_frame",
                "liveness_score": liveness_score,
                "frames_checked": len(valid_crops),
                "mean_frame_diff": round(mean_mad, 3),
                "blink_detected": blink_detected,
                "motion_detected": motion_detected,
                "reason": None,
            }

        return {
            "passed": False,
            "mode": "multi_frame",
            "liveness_score": liveness_score,
            "frames_checked": len(valid_crops),
            "mean_frame_diff": round(mean_mad, 3),
            "blink_detected": False,
            "motion_detected": False,
            "reason": "Insufficient facial motion detected. Blink or move slightly during verification.",
        }

    # Haar / FaceDetection fallback without dense MediaPipe landmarks
    liveness_score = round(min(1.0, 0.40 + 0.60 * min(1.0, (mean_mad - LIVENESS_MIN_MAD) / 7.2)), 3)
    return {
        "passed": True,
        "mode": "multi_frame",
        "liveness_score": liveness_score,
        "frames_checked": len(valid_crops),
        "mean_frame_diff": round(mean_mad, 3),
        "blink_detected": False,
        "motion_detected": True,
        "reason": None,
    }


# --------------------------------------------------
# UNIFIED EYE-ALIGNED FACE CROP (Same framing for enrollment & live checks)
# --------------------------------------------------
def _align_and_crop_face(frame, landmarks, padding=0.15):
    h, w = frame.shape[:2]
    xs = [lm.x * w for lm in landmarks]
    ys = [lm.y * h for lm in landmarks]

    # Mild roll alignment using outer eye corners (33, 263)
    aligned = frame
    try:
        lx, ly = landmarks[33].x * w, landmarks[33].y * h
        rx, ry = landmarks[263].x * w, landmarks[263].y * h
        angle = math.degrees(math.atan2(ry - ly, rx - lx))
        if 2.0 < abs(angle) < 25.0:
            center = ((lx + rx) / 2.0, (ly + ry) / 2.0)
            rot_mat = cv2.getRotationMatrix2D(center, angle, 1.0)
            aligned = cv2.warpAffine(
                frame,
                rot_mat,
                (w, h),
                flags=cv2.INTER_LINEAR,
                borderMode=cv2.BORDER_REPLICATE,
            )
            pts = np.array([[x, y, 1.0] for x, y in zip(xs, ys)], dtype=np.float32)
            transformed = pts @ rot_mat.T
            xs = transformed[:, 0].tolist()
            ys = transformed[:, 1].tolist()
    except Exception:
        aligned = frame

    x1, x2 = min(xs), max(xs)
    y1, y2 = min(ys), max(ys)
    pad_x = (x2 - x1) * padding
    pad_y = (y2 - y1) * padding

    x1 = max(0, int(x1 - pad_x))
    y1 = max(0, int(y1 - pad_y))
    x2 = min(w, int(x2 + pad_x))
    y2 = min(h, int(y2 + pad_y))

    crop = aligned[y1:y2, x1:x2]
    return crop if crop.size > 0 else None


def _crop_padded_bbox(frame, x1, y1, x2, y2, padding=0.15):
    h, w = frame.shape[:2]
    bw = x2 - x1
    bh = y2 - y1
    pad_x = bw * padding
    pad_y = bh * padding
    cx1 = max(0, int(x1 - pad_x))
    cy1 = max(0, int(y1 - pad_y))
    cx2 = min(w, int(x2 + pad_x))
    cy2 = min(h, int(y2 + pad_y))
    crop = frame[cy1:cy2, cx1:cx2]
    return crop if crop.size > 0 else None


def assess_face_quality(face_img):
    """Return a short actionable warning string if brightness/glare/blur may hurt verification."""
    if face_img is None or getattr(face_img, "size", 0) == 0:
        return "Unable to read face region."
    gray = _to_gray(face_img)
    mean_brightness = float(np.mean(gray))
    if mean_brightness < 45.0:
        return "Lighting is too dark. Face a light source and try again."
    glare_ratio = float(np.mean(gray >= 245))
    if glare_ratio > 0.12:
        return "Strong glare detected (common with glasses). Tilt slightly away from the screen or lamp."
    lap_var = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    if lap_var < BLUR_LAPLACIAN_THRESHOLD:
        return "Image is too blurry. Hold steady and ensure the camera is in focus."
    return None


# --------------------------------------------------
# FRAME RESIZING (Predictable CPU latency)
# --------------------------------------------------
MAX_FRAME_WIDTH = 640


def normalize_frame(frame, max_width=MAX_FRAME_WIDTH):
    if frame is None or frame.size == 0:
        return frame
    h, w = frame.shape[:2]
    if w > max_width:
        scale = max_width / float(w)
        return cv2.resize(frame, (max_width, int(h * scale)), interpolation=cv2.INTER_AREA)
    return frame


def _haar_detect_faces(frame):
    gray = _to_gray(frame)
    cascade = _get_thread_haar()
    if cascade is None:
        return []
    faces = cascade.detectMultiScale(gray, scaleFactor=1.15, minNeighbors=5, minSize=(48, 48))
    return faces if len(faces) else []


# --------------------------------------------------
# SINGLE-PASS FACE ANALYSIS (HEAD + BILATERAL GAZE + ALIGNED CROP)
# --------------------------------------------------
def analyze_face(frame, return_crop=False, baseline=None):
    if not Config.ENABLE_FACE_ANALYSIS:
        return {
            "faces": 1,
            "direction": "CENTER",
            "pitch": "CENTER",
            "pitch_event": None,
            "gaze": "CENTER",
            "gaze_event": None,
            "event": None,
            "face_crop": None,
            "metrics": None,
        }

    frame = normalize_frame(frame)
    mesh, _ = _get_thread_mediapipe()

    if mesh is not None:
        rgb = _to_rgb(frame)
        result = mesh.process(rgb)
        multi_landmarks = result.multi_face_landmarks

        if not multi_landmarks:
            return {
                "faces": 0,
                "direction": "NONE",
                "pitch": "NONE",
                "pitch_event": None,
                "event": "NO_FACE",
                "gaze": "NONE",
                "gaze_event": None,
                "face_crop": None,
                "metrics": None,
            }

        num_faces = len(multi_landmarks)
        if num_faces > 1:
            return {
                "faces": num_faces,
                "direction": "MULTIPLE",
                "pitch": "NONE",
                "pitch_event": None,
                "event": "MULTIPLE_FACES",
                "gaze": "NONE",
                "gaze_event": None,
                "face_crop": None,
                "metrics": None,
            }

        landmarks = multi_landmarks[0].landmark
        base = baseline if isinstance(baseline, dict) else {}
        metrics = extract_pose_metrics(landmarks, frame_shape=frame.shape)
        head_direction, head_event = analyze_head_direction(
            landmarks,
            baseline_yaw=base.get("yaw", 0.0),
        )
        pitch_direction, pitch_event = analyze_head_pitch(
            landmarks,
            frame_shape=frame.shape,
            baseline_pitch_ratio=base.get("pitch_ratio"),
            baseline_pitch_deg=base.get("pitch_deg", 0.0),
        )
        gaze_direction, gaze_event = analyze_eye_gaze(
            landmarks,
            calibrated_bounds=base.get("gaze_bounds"),
        )
        event = head_event or pitch_event or gaze_event
        face_crop = _align_and_crop_face(frame, landmarks) if return_crop else None

        return {
            "faces": 1,
            "direction": head_direction,
            "pitch": pitch_direction,
            "pitch_event": pitch_event,
            "gaze": gaze_direction,
            "gaze_event": gaze_event,
            "event": event,
            "face_crop": face_crop,
            "metrics": metrics,
        }

    # OpenCV Haar Cascade fallback when MediaPipe is not installed
    haar_faces = _haar_detect_faces(frame)
    num_faces = len(haar_faces)
    if num_faces == 0:
        return {
            "faces": 0,
            "direction": "NONE",
            "pitch": "NONE",
            "pitch_event": None,
            "event": "NO_FACE",
            "gaze": "NONE",
            "gaze_event": None,
            "face_crop": None,
            "metrics": None,
        }
    if num_faces > 1:
        return {
            "faces": num_faces,
            "direction": "MULTIPLE",
            "pitch": "NONE",
            "pitch_event": None,
            "event": "MULTIPLE_FACES",
            "gaze": "NONE",
            "gaze_event": None,
            "face_crop": None,
            "metrics": None,
        }

    x, y, bw, bh = haar_faces[0]
    crop = _crop_padded_bbox(frame, x, y, x + bw, y + bh) if return_crop else None
    return {
        "faces": 1,
        "direction": "CENTER",
        "pitch": "CENTER",
        "pitch_event": None,
        "gaze": "CENTER",
        "gaze_event": None,
        "event": None,
        "face_crop": crop,
        "metrics": None,
    }


# --------------------------------------------------
# UNIFIED FACE EXTRACTION (Registration / /capture-face)
# Uses FaceMesh first (glasses-friendly, matches live monitoring) with FaceDetection fallback.
# --------------------------------------------------
def extract_face(frame, return_landmarks=False):
    frame = normalize_frame(frame)
    mesh, detection = _get_thread_mediapipe()

    def _ret(face_img, count, quality_hint, landmarks=None):
        if return_landmarks:
            return face_img, count, quality_hint, landmarks
        return face_img, count, quality_hint

    if mesh is not None:
        rgb = _to_rgb(frame)
        mesh_results = mesh.process(rgb)
        multi_landmarks = mesh_results.multi_face_landmarks

        if multi_landmarks:
            if len(multi_landmarks) > 1:
                return _ret(None, len(multi_landmarks), None)
            landmarks = multi_landmarks[0].landmark
            face_img = _align_and_crop_face(frame, landmarks, padding=0.15)
            if face_img is None or face_img.size == 0:
                return _ret(None, 0, None)
            return _ret(face_img, 1, assess_face_quality(face_img), landmarks)

        detection_results = detection.process(rgb) if detection is not None else None
        detections = detection_results.detections if detection_results is not None else None
        if not detections:
            return _ret(None, 0, None)
        if len(detections) > 1:
            return _ret(None, len(detections), None)

        h, w = frame.shape[:2]
        bbox = detections[0].location_data.relative_bounding_box
        x1 = bbox.xmin * w
        y1 = bbox.ymin * h
        x2 = (bbox.xmin + bbox.width) * w
        y2 = (bbox.ymin + bbox.height) * h
        face_img = _crop_padded_bbox(frame, x1, y1, x2, y2, padding=0.15)
        if face_img is None or face_img.size == 0:
            return _ret(None, 0, None)
        return _ret(face_img, 1, assess_face_quality(face_img), None)

    haar_faces = _haar_detect_faces(frame)
    if len(haar_faces) == 0:
        return _ret(None, 0, None)
    if len(haar_faces) > 1:
        return _ret(None, len(haar_faces), None)

    x, y, bw, bh = haar_faces[0]
    face_img = _crop_padded_bbox(frame, x, y, x + bw, y + bh, padding=0.15)
    if face_img is None or face_img.size == 0:
        return _ret(None, 0, None)
    return _ret(face_img, 1, assess_face_quality(face_img), None)
