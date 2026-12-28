import importlib.util
import logging
import os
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

# Clearly tagged sentinel persisted in lite deployments (no neural identity model)
# so face presence enrollment succeeds without ever faking biometric verification.
LITE_PRESENCE_SENTINEL = {"mode": "lite_presence_only"}

_backend_lock = Lock()
_backend_name = None          # None (unprobed) | "deepface" | "sface" | "none"
_deepface_module = None
_sface_recognizer = None
_sface_loaded_path = None


def _resolve_sface_model_path():
    path = os.environ.get("SFACE_MODEL_PATH") or getattr(Config, "SFACE_MODEL_PATH", None)
    if path and os.path.isfile(path):
        return path
    return None


def _ensure_identity_backend_locked():
    global _backend_name, _deepface_module, _sface_recognizer, _sface_loaded_path

    if not Config.ENABLE_FACE_IDENTITY:
        return "disabled"

    # Allow dynamically configured SFACE_MODEL_PATH even after an earlier "none" probe
    if _backend_name == "none":
        sface_path = _resolve_sface_model_path()
        if sface_path and hasattr(cv2, "FaceRecognizerSF"):
            try:
                _sface_recognizer = cv2.FaceRecognizerSF.create(sface_path, "")
                _sface_loaded_path = sface_path
                _backend_name = "sface"
                logger.info("OpenCV FaceRecognizerSF initialized from %s", sface_path)
            except Exception as exc:
                logger.warning("Failed to initialize OpenCV FaceRecognizerSF (%s): %s", sface_path, exc)
        return _backend_name

    if _backend_name is not None:
        return _backend_name

    # Primary backend: DeepFace (Facenet512)
    try:
        from deepface import DeepFace

        _deepface_module = DeepFace
        _backend_name = "deepface"
        logger.info("DeepFace (%s) initialized for identity verification", MODEL_NAME)
        return _backend_name
    except Exception as exc:
        logger.info("DeepFace unavailable (%s); checking secondary SFace backend", exc)

    # Secondary optional backend: OpenCV FaceRecognizerSF ONNX model
    sface_path = _resolve_sface_model_path()
    if sface_path and hasattr(cv2, "FaceRecognizerSF"):
        try:
            _sface_recognizer = cv2.FaceRecognizerSF.create(sface_path, "")
            _sface_loaded_path = sface_path
            _backend_name = "sface"
            logger.info("OpenCV FaceRecognizerSF initialized from %s", sface_path)
            return _backend_name
        except Exception as exc:
            logger.warning("OpenCV FaceRecognizerSF unavailable (%s): %s", sface_path, exc)

    _backend_name = "none"
    logger.warning(
        "No neural face-recognition backend available (install deepface or set SFACE_MODEL_PATH); "
        "running in unavailable_lite_mode (presence-only)"
    )
    return _backend_name


def is_identity_model_available():
    """Return True only when a real neural face-recognition model (DeepFace or SFace) is available."""
    if not Config.ENABLE_FACE_IDENTITY:
        return False
    with _backend_lock:
        backend = _ensure_identity_backend_locked()
    return backend in ("deepface", "sface")


def get_identity_status():
    if not Config.ENABLE_FACE_IDENTITY:
        return "disabled"
    if _backend_name == "deepface":
        return f"deepface:{MODEL_NAME}"
    if _backend_name == "sface":
        return "opencv:sface"
    if _backend_name == "none":
        if _resolve_sface_model_path() and hasattr(cv2, "FaceRecognizerSF"):
            return "lazy_ready"
        return "unavailable_lite_mode"
    # Before first probe, check cheaply without importing TensorFlow/DeepFace
    if importlib.util.find_spec("deepface") is not None:
        return "lazy_ready"
    if _resolve_sface_model_path() and hasattr(cv2, "FaceRecognizerSF"):
        return "lazy_ready"
    return "unavailable_lite_mode"


def is_presence_only_sentinel(embedding):
    """Return True if the stored value is the lite-mode presence-only sentinel."""
    return isinstance(embedding, dict) and embedding.get("mode") == "lite_presence_only"


def is_valid_biometric_embedding(embedding):
    """Return True only for a real numeric embedding vector (not None or a sentinel dict)."""
    if embedding is None or isinstance(embedding, dict):
        return False
    if isinstance(embedding, np.ndarray):
        return embedding.ndim == 1 and embedding.size > 0 and np.issubdtype(embedding.dtype, np.number)
    if isinstance(embedding, (list, tuple)) and len(embedding) > 0:
        first = embedding[0]
        return isinstance(first, (int, float, np.number)) and not isinstance(first, bool)
    return False


def _ensure_bgr_uint8(face_img):
    if face_img.ndim == 2:
        bgr = cv2.cvtColor(face_img, cv2.COLOR_GRAY2BGR)
    elif face_img.ndim == 3 and face_img.shape[2] == 4:
        bgr = cv2.cvtColor(face_img, cv2.COLOR_BGRA2BGR)
    else:
        bgr = face_img
    if bgr.dtype != np.uint8:
        bgr = np.clip(bgr, 0, 255).astype(np.uint8)
    return np.ascontiguousarray(bgr)


# -----------------------------------
# FACE EMBEDDING
# -----------------------------------
def get_face_embedding(face_img):
    """
    Extract a real neural biometric embedding from an OpenCV BGR face crop.
    Returns None cleanly when identity tracking is disabled or no neural model is available.
    """
    if face_img is None or getattr(face_img, "size", 0) == 0:
        return None
    if not Config.ENABLE_FACE_IDENTITY:
        return None

    try:
        bgr_img = _ensure_bgr_uint8(face_img)

        with _backend_lock:
            backend = _ensure_identity_backend_locked()

            if backend == "deepface":
                # DeepFace.represent expects OpenCV BGR ndarrays (matching cv2.imread).
                result = _deepface_module.represent(
                    img_path=bgr_img,
                    model_name=MODEL_NAME,
                    detector_backend="skip",
                    enforce_detection=False,
                )
                if not result or "embedding" not in result[0]:
                    return None
                emb = result[0]["embedding"]
                if not is_valid_biometric_embedding(emb):
                    return None
                return [float(x) for x in emb]

            if backend == "sface" and _sface_recognizer is not None:
                resized = cv2.resize(bgr_img, (112, 112), interpolation=cv2.INTER_AREA)
                feat = _sface_recognizer.feature(resized)
                if feat is None or feat.size == 0:
                    return None
                vec = feat.flatten().astype(np.float32)
                vec_norm = norm(vec)
                if vec_norm > 0 and np.isfinite(vec_norm):
                    vec = vec / vec_norm
                return vec.tolist()

        return None

    except Exception as exc:
        logger.warning("Face embedding extraction error: %s", exc)
        return None


def average_embeddings(embeddings):
    """Combine multiple enrollment embeddings into a single L2-normalized centroid."""
    valid = [np.array(e, dtype=np.float32) for e in (embeddings or []) if is_valid_biometric_embedding(e)]
    if not valid:
        return None
    shape = valid[0].shape
    valid = [v for v in valid if v.shape == shape and v.size > 0 and np.all(np.isfinite(v))]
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
    if not is_valid_biometric_embedding(vec1) or not is_valid_biometric_embedding(vec2):
        return 1.0

    v1 = np.array(vec1, dtype=np.float32)
    v2 = np.array(vec2, dtype=np.float32)

    if v1.shape != v2.shape or v1.size == 0:
        return 1.0

    denom = norm(v1) * norm(v2)
    if denom == 0 or not np.isfinite(denom):
        return 1.0

    dist = float(1.0 - np.dot(v1, v2) / denom)
    if not np.isfinite(dist):
        return 1.0
    return max(0.0, min(2.0, dist))


def evaluate_face_match(ref_embedding, curr_embedding, match_threshold=None, hard_mismatch_threshold=None):
    """
    Classify identity comparison into three real-world bands:
      - "MATCH":     distance <= match_threshold (genuine candidate)
      - "UNCERTAIN": match_threshold < distance <= hard_mismatch_threshold (glasses/lighting variance)
      - "MISMATCH":  distance > hard_mismatch_threshold (likely different person)

    returns: (band: str, distance: float)
    """
    match_t = (
        match_threshold
        if match_threshold is not None
        else float(Config.PROCTORING_SETTINGS.get("identity_match_threshold", DISTANCE_THRESHOLD))
    )
    hard_t = (
        hard_mismatch_threshold
        if hard_mismatch_threshold is not None
        else float(Config.PROCTORING_SETTINGS.get("identity_hard_mismatch_threshold", HARD_MISMATCH_THRESHOLD))
    )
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
