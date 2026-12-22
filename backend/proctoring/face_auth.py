import logging
from threading import Lock

import cv2
import numpy as np
from numpy.linalg import norm

from config import Config

logger = logging.getLogger(__name__)

# -----------------------------------
# MODEL CONFIG
# -----------------------------------
MODEL_NAME = "Facenet512"     # stable + accurate
DISTANCE_THRESHOLD = 0.35     # tuned for Facenet512 (strict)

_deepface_lock = Lock()
_deepface_module = None
_deepface_available = None


def _ensure_deepface_locked():
    global _deepface_module, _deepface_available
    if _deepface_available is not None:
        return _deepface_available

    if not Config.ENABLE_FACE_IDENTITY:
        _deepface_available = False
        return False

    try:
        from deepface import DeepFace

        _deepface_module = DeepFace
        _deepface_available = True
        logger.info("DeepFace (%s) initialized for identity verification", MODEL_NAME)
    except Exception as exc:
        _deepface_available = False
        logger.warning("DeepFace unavailable (%s); falling back to lightweight histogram embedding", exc)

    return _deepface_available


def get_identity_status():
    if not Config.ENABLE_FACE_IDENTITY:
        return "disabled"
    if _deepface_available is True:
        return f"deepface:{MODEL_NAME}"
    if _deepface_available is False:
        return "opencv_fallback"
    return "lazy_ready"


def _fallback_face_embedding(face_rgb):
    """Lightweight deterministic face descriptor used only when DeepFace is not installed."""
    resized = cv2.resize(face_rgb, (64, 64), interpolation=cv2.INTER_AREA)
    hsv = cv2.cvtColor(resized, cv2.COLOR_RGB2HSV)
    hist_h = cv2.calcHist([hsv], [0], None, [32], [0, 180]).flatten()
    hist_s = cv2.calcHist([hsv], [1], None, [32], [0, 256]).flatten()
    gray = cv2.cvtColor(resized, cv2.COLOR_RGB2GRAY)
    small = cv2.resize(gray, (8, 8), interpolation=cv2.INTER_AREA).flatten().astype(np.float32) / 255.0
    vec = np.concatenate([hist_h, hist_s, small]).astype(np.float32)
    vec_norm = norm(vec)
    if vec_norm > 0:
        vec = vec / vec_norm
    return vec.tolist()


# -----------------------------------
# FACE EMBEDDING
# -----------------------------------
def get_face_embedding(face_img):
    if face_img is None or getattr(face_img, "size", 0) == 0:
        return None
    if not Config.ENABLE_FACE_IDENTITY:
        return None

    try:
        face_rgb = cv2.cvtColor(face_img, cv2.COLOR_BGR2RGB)

        with _deepface_lock:
            if _ensure_deepface_locked():
                result = _deepface_module.represent(
                    img_path=face_rgb,
                    model_name=MODEL_NAME,
                    enforce_detection=False,
                )
                if not result or "embedding" not in result[0]:
                    return None
                return result[0]["embedding"]

        return _fallback_face_embedding(face_rgb)

    except Exception as exc:
        logger.warning("Face embedding extraction error: %s", exc)
        return None


# -----------------------------------
# DISTANCE METRICS
# -----------------------------------
def cosine_distance(vec1, vec2):
    v1 = np.array(vec1, dtype=np.float32)
    v2 = np.array(vec2, dtype=np.float32)

    if v1.shape != v2.shape or v1.size == 0:
        return 1.0

    denom = norm(v1) * norm(v2)
    if denom == 0 or not np.isfinite(denom):
        return 1.0

    dist = float(1 - np.dot(v1, v2) / denom)
    return dist if np.isfinite(dist) else 1.0


def is_face_match(ref_embedding, curr_embedding):
    """
    returns: (is_match: bool, distance: float)
    """
    distance = cosine_distance(ref_embedding, curr_embedding)
    return distance <= DISTANCE_THRESHOLD, distance
