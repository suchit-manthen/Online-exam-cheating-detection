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
DISTANCE_THRESHOLD = float(Config.PROCTORING_SETTINGS["identity_match_threshold"])
HARD_MISMATCH_THRESHOLD = float(Config.PROCTORING_SETTINGS["identity_hard_mismatch_threshold"])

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


def average_embeddings(embeddings):
    """Combine multiple enrollment embeddings into a single L2-normalized centroid."""
    valid = [np.array(e, dtype=np.float32) for e in embeddings if e]
    if not valid:
        return None
    shape = valid[0].shape
    valid = [v for v in valid if v.shape == shape and v.size > 0]
    if not valid:
        return None
    avg = np.mean(valid, axis=0)
    avg_norm = norm(avg)
    if avg_norm > 0 and np.isfinite(avg_norm):
        avg = avg / avg_norm
    return avg.tolist()


# -----------------------------------
# DISTANCE METRICS & DUAL-BAND MATCHING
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


def evaluate_face_match(ref_embedding, curr_embedding, match_threshold=None, hard_mismatch_threshold=None):
    """
    Classify identity comparison into three real-world bands:
      - "MATCH":     distance <= match_threshold (genuine candidate)
      - "UNCERTAIN": match_threshold < distance <= hard_mismatch_threshold (glasses/lighting variance)
      - "MISMATCH":  distance > hard_mismatch_threshold (likely different person)

    returns: (band: str, distance: float)
    """
    match_t = match_threshold if match_threshold is not None else DISTANCE_THRESHOLD
    hard_t = hard_mismatch_threshold if hard_mismatch_threshold is not None else HARD_MISMATCH_THRESHOLD
    distance = cosine_distance(ref_embedding, curr_embedding)
    if distance <= match_t:
        return "MATCH", distance
    if distance <= hard_t:
        return "UNCERTAIN", distance
    return "MISMATCH", distance


def is_face_match(ref_embedding, curr_embedding):
    """
    returns: (is_match: bool, distance: float)
    """
    band, distance = evaluate_face_match(ref_embedding, curr_embedding)
    return band == "MATCH", distance
