import logging
import math
import os
from threading import Lock

import cv2
import numpy as np

from config import Config

logger = logging.getLogger(__name__)

# --------------------------------------------------
# Lazy Thread-Safe MediaPipe / OpenCV Face Setup
# --------------------------------------------------
_mp_lock = Lock()
_face_mesh = None
_face_detection = None
_mediapipe_available = None
_haar_cascade = None

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HAAR_PATH = os.path.join(BASE_DIR, "haarcascade_frontalface_default.xml")


def _ensure_mediapipe_locked():
    global _face_mesh, _face_detection, _mediapipe_available
    if _mediapipe_available is not None:
        return _mediapipe_available

    if not Config.ENABLE_FACE_ANALYSIS:
        _mediapipe_available = False
        return False

    try:
        import mediapipe as mp

        _face_mesh = mp.solutions.face_mesh.FaceMesh(
            static_image_mode=True,
            max_num_faces=2,
            refine_landmarks=True,
            min_detection_confidence=0.45,
        )
        _face_detection = mp.solutions.face_detection.FaceDetection(
            model_selection=0,
            min_detection_confidence=0.4,
        )
        _mediapipe_available = True
        logger.info("MediaPipe FaceMesh & FaceDetection initialized")
    except Exception as exc:
        _mediapipe_available = False
        logger.warning("MediaPipe unavailable (%s); falling back to OpenCV Haar Cascade", exc)

    return _mediapipe_available


def _ensure_haar_locked():
    global _haar_cascade
    if _haar_cascade is not None:
        return _haar_cascade

    cascade_file = HAAR_PATH if os.path.exists(HAAR_PATH) else (
        cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
    )
    cascade = cv2.CascadeClassifier(cascade_file)
    if cascade.empty():
        logger.warning("Failed to load Haar cascade from %s", cascade_file)
        return None
    _haar_cascade = cascade
    return _haar_cascade


def get_face_detector_status():
    if not Config.ENABLE_FACE_ANALYSIS:
        return "disabled"
    if _mediapipe_available is True:
        return "mediapipe"
    if _mediapipe_available is False:
        return "opencv_haar_fallback"
    return "lazy_ready"


# --------------------------------------------------
# HEAD MOVEMENT ANALYSIS (Distance-normalized, profile-tuned)
# --------------------------------------------------
def analyze_head_direction(landmarks, yaw_threshold=None):
    threshold = yaw_threshold if yaw_threshold is not None else Config.PROCTORING_SETTINGS["head_yaw_threshold"]
    nose_x = landmarks[1].x
    left_x = landmarks[234].x
    right_x = landmarks[454].x

    face_width = right_x - left_x
    if face_width <= 1e-4:
        return "CENTER", None

    face_center_x = (left_x + right_x) / 2.0
    normalized_offset = (nose_x - face_center_x) / face_width

    if normalized_offset > threshold:
        return "LEFT", "LOOKING_LEFT"
    if normalized_offset < -threshold:
        return "RIGHT", "LOOKING_RIGHT"

    return "CENTER", None


# --------------------------------------------------
# VERTICAL HEAD PITCH ANALYSIS (LOOKING_DOWN via normalized ratio + 3D solvePnP)
# --------------------------------------------------
_MODEL_POINTS_3D = np.array(
    [
        (0.0, 0.0, 0.0),          # Nose tip (1)
        (0.0, 63.6, 12.5),        # Chin (152)
        (-43.3, -32.7, 26.0),     # Left eye outer corner (33)
        (43.3, -32.7, 26.0),      # Right eye outer corner (263)
        (-28.9, 28.9, 24.1),      # Left mouth corner (61)
        (28.9, 28.9, 24.1),       # Right mouth corner (291)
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
        ok, rvec, _ = cv2.solvePnP(
            _MODEL_POINTS_3D,
            image_points,
            cam_matrix,
            dist_coeffs,
            flags=cv2.SOLVEPNP_ITERATIVE,
        )
        if not ok:
            return None
        rmat, _ = cv2.Rodrigues(rvec)
        angles, _, _, _, _, _ = cv2.RQDecomp3x3(rmat)
        pitch_deg = float(angles[0])
        # Wrap near +/-180 deg back around 0 so front-facing tilts stay small
        if pitch_deg > 90.0:
            pitch_deg -= 180.0
        elif pitch_deg < -90.0:
            pitch_deg += 180.0
        return pitch_deg
    except Exception:
        return None


def analyze_head_pitch(landmarks, frame_shape=None, pitch_down_deg=None, ratio_threshold=None):
    """
    Detect sustained downward head tilt (e.g., looking at a phone/notes on a desk).
    Combines a scale-invariant vertical nose ratio with 3D solvePnP when available.
    Returns: (pitch_label: "CENTER"|"DOWN", event: None|"LOOKING_DOWN")
    """
    if len(landmarks) <= 263:
        return "CENTER", None

    max_deg = pitch_down_deg if pitch_down_deg is not None else Config.PROCTORING_SETTINGS["head_pitch_down_deg"]
    max_ratio = (
        ratio_threshold if ratio_threshold is not None else Config.PROCTORING_SETTINGS["head_pitch_ratio_threshold"]
    )

    eye_mid_y = (landmarks[33].y + landmarks[263].y) / 2.0
    chin_y = landmarks[152].y
    nose_y = landmarks[1].y
    face_height = chin_y - eye_mid_y
    if face_height <= 1e-4:
        return "CENTER", None

    vertical_ratio = (nose_y - eye_mid_y) / face_height
    if vertical_ratio >= max_ratio:
        return "DOWN", "LOOKING_DOWN"

    # Secondary check using 3D pose (+pitch_deg = eyes closer / chin back = LOOKING_DOWN)
    pitch_deg = _estimate_pitch_degrees_pnp(landmarks, frame_shape)
    if pitch_deg is not None and pitch_deg >= abs(max_deg) and vertical_ratio >= 0.45:
        return "DOWN", "LOOKING_DOWN"

    return "CENTER", None


# --------------------------------------------------
# BILATERAL EYE GAZE ANALYSIS (Reduces glasses false positives)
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


def analyze_eye_gaze(landmarks, left_threshold=None, right_threshold=None):
    g_left = left_threshold if left_threshold is not None else Config.PROCTORING_SETTINGS["gaze_left"]
    g_right = right_threshold if right_threshold is not None else Config.PROCTORING_SETTINGS["gaze_right"]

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
# UNIFIED EYE-ALIGNED FACE CROP (Same framing for enrollment & live checks)
# --------------------------------------------------
def _align_and_crop_face(frame, landmarks, padding=0.15):
    h, w, _ = frame.shape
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
    gray = cv2.cvtColor(face_img, cv2.COLOR_BGR2GRAY)
    mean_brightness = float(np.mean(gray))
    if mean_brightness < 45.0:
        return "Lighting is too dark. Face a light source and try again."
    glare_ratio = float(np.mean(gray >= 245))
    if glare_ratio > 0.12:
        return "Strong glare detected (common with glasses). Tilt slightly away from the screen or lamp."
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
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    cascade = _ensure_haar_locked()
    if cascade is None:
        return []
    faces = cascade.detectMultiScale(gray, scaleFactor=1.15, minNeighbors=5, minSize=(48, 48))
    return faces if len(faces) else []


# --------------------------------------------------
# SINGLE-PASS FACE ANALYSIS (HEAD + BILATERAL GAZE + ALIGNED CROP)
# --------------------------------------------------
def analyze_face(frame, return_crop=False):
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
        }

    frame = normalize_frame(frame)
    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)

    with _mp_lock:
        if _ensure_mediapipe_locked():
            result = _face_mesh.process(rgb)
            multi_landmarks = result.multi_face_landmarks
        else:
            multi_landmarks = None
            haar_faces = _haar_detect_faces(frame)

    if _mediapipe_available:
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
            }

        landmarks = multi_landmarks[0].landmark
        head_direction, head_event = analyze_head_direction(landmarks)
        pitch_direction, pitch_event = analyze_head_pitch(landmarks, frame_shape=frame.shape)
        gaze_direction, gaze_event = analyze_eye_gaze(landmarks)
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
        }

    # OpenCV Haar Cascade fallback when MediaPipe is not installed
    num_faces = len(haar_faces)
    if num_faces == 0:
        return {
            "faces": 0,
            "direction": "NONE",
            "event": "NO_FACE",
            "gaze": "NONE",
            "gaze_event": None,
            "face_crop": None,
        }
    if num_faces > 1:
        return {
            "faces": num_faces,
            "direction": "MULTIPLE",
            "event": "MULTIPLE_FACES",
            "gaze": "NONE",
            "gaze_event": None,
            "face_crop": None,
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
    }


# --------------------------------------------------
# UNIFIED FACE EXTRACTION (Registration / /capture-face)
# Uses FaceMesh first (glasses-friendly, matches live monitoring) with FaceDetection fallback.
# --------------------------------------------------
def extract_face(frame):
    frame = normalize_frame(frame)
    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)

    with _mp_lock:
        if _ensure_mediapipe_locked():
            mesh_results = _face_mesh.process(rgb)
            multi_landmarks = mesh_results.multi_face_landmarks
            detections = None
            if not multi_landmarks:
                detection_results = _face_detection.process(rgb)
                detections = detection_results.detections
        else:
            multi_landmarks = None
            detections = None
            haar_faces = _haar_detect_faces(frame)

    if _mediapipe_available:
        if multi_landmarks:
            if len(multi_landmarks) > 1:
                return None, len(multi_landmarks), None
            face_img = _align_and_crop_face(frame, multi_landmarks[0].landmark, padding=0.15)
            if face_img is None or face_img.size == 0:
                return None, 0, None
            return face_img, 1, assess_face_quality(face_img)

        if not detections:
            return None, 0, None
        if len(detections) > 1:
            return None, len(detections), None

        h, w, _ = frame.shape
        bbox = detections[0].location_data.relative_bounding_box
        x1 = bbox.xmin * w
        y1 = bbox.ymin * h
        x2 = (bbox.xmin + bbox.width) * w
        y2 = (bbox.ymin + bbox.height) * h
        face_img = _crop_padded_bbox(frame, x1, y1, x2, y2, padding=0.15)
        if face_img is None or face_img.size == 0:
            return None, 0, None
        return face_img, 1, assess_face_quality(face_img)

    if len(haar_faces) == 0:
        return None, 0, None
    if len(haar_faces) > 1:
        return None, len(haar_faces), None

    x, y, bw, bh = haar_faces[0]
    face_img = _crop_padded_bbox(frame, x, y, x + bw, y + bh, padding=0.15)
    if face_img is None or face_img.size == 0:
        return None, 0, None
    return face_img, 1, assess_face_quality(face_img)
