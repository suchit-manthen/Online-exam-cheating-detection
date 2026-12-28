import importlib.util
import logging
import os
import tempfile
import time
from contextlib import contextmanager
from threading import Lock

import cv2

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    fcntl = None

from config import Config
from proctoring.face import normalize_frame

logger = logging.getLogger(__name__)

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODEL_PATH = os.path.join(BASE_DIR, "yolo11n.pt")

PHONE_CLASS_ID = 67  # COCO class id for "cell phone"
PHONE_CONFIDENCE = float(Config.PROCTORING_SETTINGS["phone_confidence"])


def _parse_imgsz(value, default=416):
    try:
        parsed = int(value)
        return parsed if parsed > 0 else default
    except (TypeError, ValueError):
        logger.warning("Invalid PHONE_IMGSZ value %r; falling back to %s", value, default)
        return default


def _ensure_bgr_3ch(frame):
    if frame.ndim == 2:
        return cv2.cvtColor(frame, cv2.COLOR_GRAY2BGR)
    if frame.ndim == 3 and frame.shape[2] == 1:
        return cv2.cvtColor(frame[:, :, 0], cv2.COLOR_GRAY2BGR)
    if frame.ndim == 3 and frame.shape[2] == 4:
        return cv2.cvtColor(frame, cv2.COLOR_BGRA2BGR)
    return frame


PHONE_IMGSZ = _parse_imgsz(os.environ.get("PHONE_IMGSZ", "416"))
MAX_PHONE_FRAME_WIDTH = max(PHONE_IMGSZ, 640)
_YOLO_RETRY_COOLDOWN_SECONDS = 60.0
_YOLO_INIT_LOCK_PATH = os.path.join(tempfile.gettempdir(), "secureexam_yolo_init.lock")

_yolo_lock = Lock()
_model = None
_yolo_available = None
_yolo_retry_after = 0.0


@contextmanager
def _acquire_yolo_init_file_lock():
    """Serialize YOLO weight download/init across concurrent Gunicorn workers."""
    if fcntl is None:
        yield
        return
    fd = None
    try:
        fd = open(_YOLO_INIT_LOCK_PATH, "a+")
        fcntl.flock(fd.fileno(), fcntl.LOCK_EX)
    except OSError as exc:
        logger.warning("Could not acquire YOLO init lock file (%s); proceeding without file lock", exc)
        if fd is not None:
            fd.close()
            fd = None
    try:
        yield
    finally:
        if fd is not None:
            try:
                fcntl.flock(fd.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
            fd.close()


def _get_phone_confidence():
    try:
        return float(Config.PROCTORING_SETTINGS.get("phone_confidence", PHONE_CONFIDENCE))
    except (TypeError, ValueError):
        return PHONE_CONFIDENCE


def _get_prohibited_classes():
    raw = os.environ.get("PROHIBITED_CLASSES")
    if not raw or not raw.strip():
        return [PHONE_CLASS_ID]
    classes = []
    for part in raw.split(","):
        cleaned = part.strip()
        if not cleaned:
            continue
        try:
            classes.append(int(cleaned))
        except ValueError:
            logger.warning("Ignoring invalid PROHIBITED_CLASSES entry: %r", cleaned)
    return classes if classes else [PHONE_CLASS_ID]


def _ensure_yolo_locked():
    global _model, _yolo_available, _yolo_retry_after
    if not Config.ENABLE_PHONE_DETECTION:
        return False
    if _yolo_available is True:
        return True
    if _yolo_available is False:
        if _yolo_retry_after <= 0 or time.monotonic() < _yolo_retry_after:
            return False
        _yolo_available = None

    try:
        from ultralytics import YOLO

        with _acquire_yolo_init_file_lock():
            weights = MODEL_PATH if os.path.exists(MODEL_PATH) else "yolo11n.pt"
            _model = YOLO(weights)
        _yolo_available = True
        _yolo_retry_after = 0.0
        logger.info("YOLO phone detector loaded from %s", weights)
    except (ImportError, ModuleNotFoundError) as exc:
        _yolo_available = False
        _yolo_retry_after = 0.0
        logger.warning("YOLO phone detector unavailable (%s); phone detection disabled", exc)
    except Exception as exc:
        _yolo_available = False
        _yolo_retry_after = time.monotonic() + _YOLO_RETRY_COOLDOWN_SECONDS
        logger.warning(
            "YOLO phone detector temporarily unavailable (%s); retrying after %.0fs",
            exc,
            _YOLO_RETRY_COOLDOWN_SECONDS,
        )

    return bool(_yolo_available)


def get_phone_detector_status():
    if not Config.ENABLE_PHONE_DETECTION:
        return "disabled"
    if _yolo_available is True:
        return "yolo11n"
    if _yolo_available is False:
        return "unavailable"
    if importlib.util.find_spec("ultralytics") is None:
        return "unavailable"
    return "lazy_ready"


def detect_phone(frame):
    if not Config.ENABLE_PHONE_DETECTION:
        return False
    if frame is None or getattr(frame, "size", 0) == 0:
        return False

    prepared = _ensure_bgr_3ch(normalize_frame(frame, max_width=MAX_PHONE_FRAME_WIDTH))
    confidence = _get_phone_confidence()
    classes = _get_prohibited_classes()

    try:
        with _yolo_lock:
            if not _ensure_yolo_locked():
                return False
            results = _model.predict(
                prepared,
                conf=confidence,
                imgsz=PHONE_IMGSZ,
                classes=classes,
                verbose=False,
            )
    except Exception as exc:
        logger.warning("YOLO phone detection inference error: %s", exc)
        return False

    for r in results:
        if r.boxes is not None and len(r.boxes) > 0:
            return True
    return False
