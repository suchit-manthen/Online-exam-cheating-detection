import os
from threading import Lock

from ultralytics import YOLO

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODEL_PATH = os.path.join(BASE_DIR, "yolo11n.pt")

PHONE_CLASS_ID = 67  # COCO class id for "cell phone"
PHONE_CONFIDENCE = float(os.environ.get("PHONE_CONFIDENCE", "0.30"))
PHONE_IMGSZ = int(os.environ.get("PHONE_IMGSZ", "416"))

_yolo_lock = Lock()
model = YOLO(MODEL_PATH if os.path.exists(MODEL_PATH) else "yolo11n.pt")


def detect_phone(frame):
    with _yolo_lock:
        results = model.predict(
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
