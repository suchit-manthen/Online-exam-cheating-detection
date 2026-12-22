import logging
import os
from threading import Lock

from config import Config

logger = logging.getLogger(__name__)

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODEL_PATH = os.path.join(BASE_DIR, "yolo11n.pt")

PHONE_CLASS_ID = 67  # COCO class id for "cell phone"
PHONE_CONFIDENCE = float(Config.PROCTORING_SETTINGS["phone_confidence"])
PHONE_IMGSZ = int(os.environ.get("PHONE_IMGSZ", "416"))

_yolo_lock = Lock()
_model = None
_yolo_available = None


def _ensure_yolo_locked():
    global _model, _yolo_available
    if _yolo_available is not None:
        return _yolo_available

    if not Config.ENABLE_PHONE_DETECTION:
        _yolo_available = False
        return False

    try:
        from ultralytics import YOLO

        weights = MODEL_PATH if os.path.exists(MODEL_PATH) else "yolo11n.pt"
        _model = YOLO(weights)
        _yolo_available = True
        logger.info("YOLO phone detector loaded from %s", weights)
    except Exception as exc:
        _yolo_available = False
        logger.warning("YOLO phone detector unavailable (%s); phone detection disabled", exc)

    return _yolo_available


def get_phone_detector_status():
    if not Config.ENABLE_PHONE_DETECTION:
        return "disabled"
    if _yolo_available is True:
        return "yolo11n"
    if _yolo_available is False:
        return "unavailable"
    return "lazy_ready"


def detect_phone(frame):
    if not Config.ENABLE_PHONE_DETECTION:
        return False

    with _yolo_lock:
        if not _ensure_yolo_locked():
            return False
        results = _model.predict(
            frame,
            conf=PHONE_CONFIDENCE,
            imgsz=PHONE_IMGSZ,
            classes=[PHONE_CLASS_ID],
            verbose=False,
        )

    for r in results:
        if r.boxes is not None and len(r.boxes) > 0:
            return True
    return False
