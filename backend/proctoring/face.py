import logging
import os
from threading import Lock

import cv2
import numpy as np

from config import Config

logger = logging.getLogger(__name__)

# --------------------------------------------------
# Lazy Thread-Safe MediaPipe / OpenCV Face Setup
# --------------------------------------------------
# Lazy initialization prevents slow cold starts and OOMs during Gunicorn boot.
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
            min_detection_confidence=0.5,
        )
        _face_detection = mp.solutions.face_detection.FaceDetection(
            model_selection=0,
            min_detection_confidence=0.5,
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
# HEAD MOVEMENT ANALYSIS (Distance-normalized)
# --------------------------------------------------
def analyze_head_direction(landmarks):
    nose_x = landmarks[1].x
    left_x = landmarks[234].x
    right_x = landmarks[454].x

    face_width = right_x - left_x
    if face_width <= 1e-4:
        return "CENTER", None

    face_center_x = (left_x + right_x) / 2.0
    normalized_offset = (nose_x - face_center_x) / face_width

    if normalized_offset > 0.16:
        return "LEFT", "LOOKING_LEFT"
    if normalized_offset < -0.16:
        return "RIGHT", "LOOKING_RIGHT"

    return "CENTER", None


# --------------------------------------------------
# EYE GAZE ANALYSIS
# --------------------------------------------------
def analyze_eye_gaze(landmarks):
    # Left eye landmarks + iris center (requires refine_landmarks=True)
    left_corner = landmarks[33]
    right_corner = landmarks[133]
    iris = landmarks[468]

    eye_width = right_corner.x - left_corner.x
    if eye_width <= 1e-4:
        return "CENTER", None

    iris_position = (iris.x - left_corner.x) / eye_width

    if iris_position < 0.35:
        return "LEFT", "GAZE_LEFT"
    if iris_position > 0.65:
        return "RIGHT", "GAZE_RIGHT"

    return "CENTER", None


def _crop_face_from_landmarks(frame, landmarks, padding=0.15):
    h, w, _ = frame.shape
    xs = [lm.x for lm in landmarks]
    ys = [lm.y for lm in landmarks]

    x1, x2 = min(xs) * w, max(xs) * w
    y1, y2 = min(ys) * h, max(ys) * h
    pad_x = (x2 - x1) * padding
    pad_y = (y2 - y1) * padding

    x1 = max(0, int(x1 - pad_x))
    y1 = max(0, int(y1 - pad_y))
    x2 = min(w, int(x2 + pad_x))
    y2 = min(h, int(y2 + pad_y))

    crop = frame[y1:y2, x1:x2]
    return crop if crop.size > 0 else None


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
# SINGLE-PASS FACE ANALYSIS (HEAD + GAZE + OPTIONAL CROP)
# --------------------------------------------------
def analyze_face(frame, return_crop=False):
    if not Config.ENABLE_FACE_ANALYSIS:
        return {
            "faces": 1,
            "direction": "CENTER",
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
                "event": "MULTIPLE_FACES",
                "gaze": "NONE",
                "gaze_event": None,
                "face_crop": None,
            }

        landmarks = multi_landmarks[0].landmark
        head_direction, head_event = analyze_head_direction(landmarks)
        gaze_direction, gaze_event = analyze_eye_gaze(landmarks)
        event = head_event if head_event else gaze_event
        face_crop = _crop_face_from_landmarks(frame, landmarks) if return_crop else None

        return {
            "faces": 1,
            "direction": head_direction,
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
    crop = frame[y:y + bh, x:x + bw] if return_crop else None
    return {
        "faces": 1,
        "direction": "CENTER",
        "gaze": "CENTER",
        "gaze_event": None,
        "event": None,
        "face_crop": crop if (crop is not None and crop.size > 0) else None,
    }


# --------------------------------------------------
# FACE EXTRACTION (Registration / /capture-face)
# --------------------------------------------------
def extract_face(frame):
    frame = normalize_frame(frame)
    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)

    with _mp_lock:
        if _ensure_mediapipe_locked():
            detection_results = _face_detection.process(rgb)
            detections = detection_results.detections
        else:
            detections = None
            haar_faces = _haar_detect_faces(frame)

    if _mediapipe_available:
        if not detections:
            return None, 0, None

        if len(detections) > 1:
            return None, len(detections), None

        h, w, _ = frame.shape
        bbox = detections[0].location_data.relative_bounding_box

        x1 = max(0, int(bbox.xmin * w))
        y1 = max(0, int(bbox.ymin * h))
        x2 = min(w, int((bbox.xmin + bbox.width) * w))
        y2 = min(h, int((bbox.ymin + bbox.height) * h))

        face_img = frame[y1:y2, x1:x2]
        if face_img.size == 0:
            return None, 0, None

        return face_img, 1, None

    if len(haar_faces) == 0:
        return None, 0, None
    if len(haar_faces) > 1:
        return None, len(haar_faces), None

    x, y, bw, bh = haar_faces[0]
    face_img = frame[y:y + bh, x:x + bw]
    if face_img.size == 0:
        return None, 0, None
    return face_img, 1, None
