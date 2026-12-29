import base64
import binascii
from dataclasses import dataclass

import cv2
import numpy as np


class ValidationError(ValueError):
    """Raised when an incoming API request payload is invalid."""


def _require_dict(data):
    if not isinstance(data, dict):
        raise ValidationError("Request body must be a JSON object")
    return data


def _parse_int(value, field_name):
    if isinstance(value, bool) or value is None:
        raise ValidationError(f"{field_name} must be an integer")
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"{field_name} must be an integer") from exc


def _parse_non_empty_str(value, field_name, max_length=128):
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{field_name} must be a non-empty string")
    cleaned = value.strip()
    if len(cleaned) > max_length:
        raise ValidationError(f"{field_name} exceeds maximum length of {max_length}")
    return cleaned


def decode_base64_image(data):
    """Decode a base64 image string (with or without data URI prefix) to a BGR ndarray."""
    if not isinstance(data, str) or not data.strip():
        raise ValidationError("image must be a non-empty base64 string")
    try:
        encoded = data.split(",", 1)[1] if "," in data else data
        image_bytes = base64.b64decode(encoded, validate=True)
        np_arr = np.frombuffer(image_bytes, np.uint8)
        frame = cv2.imdecode(np_arr, cv2.IMREAD_COLOR)
    except (ValueError, binascii.Error, IndexError, cv2.error) as exc:
        raise ValidationError("Invalid base64 image") from exc

    if frame is None:
        raise ValidationError("Failed to decode image")
    return frame


@dataclass(frozen=True)
class StartExamRequest:
    exam_id: str = "ai_exam_1"


@dataclass(frozen=True)
class LoginRequest:
    email: str
    password: str


@dataclass(frozen=True)
class RegisterRequest:
    email: str
    password: str


@dataclass(frozen=True)
class EndExamRequest:
    attempt_id: int
    answers: dict


@dataclass(frozen=True)
class LogEventRequest:
    attempt_id: int
    event: str


@dataclass(frozen=True)
class CaptureFaceRequest:
    attempt_id: int
    frame: str


@dataclass(frozen=True)
class AnalyzeFrameRequest:
    attempt_id: int
    image: str | None = None
    ui_active: bool = False
    mode: str = "full"
    edge_hint: dict | None = None


def parse_login(data):
    payload = _require_dict(data)
    email = _parse_non_empty_str(payload.get("email"), "email", max_length=254).lower()
    if "@" not in email or "." not in email.split("@")[-1]:
        raise ValidationError("email must be a valid email address")
    password = _parse_non_empty_str(payload.get("password"), "password", max_length=128)
    return LoginRequest(email=email, password=password)


def parse_register(data):
    payload = _require_dict(data)
    email = _parse_non_empty_str(payload.get("email"), "email", max_length=254).lower()
    if "@" not in email or "." not in email.split("@")[-1]:
        raise ValidationError("email must be a valid email address")
    password = _parse_non_empty_str(payload.get("password"), "password", max_length=128)
    if len(password) < 8:
        raise ValidationError("password must be at least 8 characters long")
    return RegisterRequest(email=email, password=password)


def parse_start_exam(data):
    payload = _require_dict(data if data is not None else {})
    exam_id = payload.get("exam_id", "ai_exam_1")
    return StartExamRequest(exam_id=_parse_non_empty_str(exam_id, "exam_id", max_length=64))


def parse_end_exam(data):
    payload = _require_dict(data)
    answers = payload.get("answers")
    if answers is not None and not isinstance(answers, dict):
        raise ValidationError("answers must be an object")
    return EndExamRequest(
        attempt_id=_parse_int(payload.get("attempt_id"), "attempt_id"),
        answers=answers or {},
    )


def parse_log_event(data):
    payload = _require_dict(data)
    return LogEventRequest(
        attempt_id=_parse_int(payload.get("attempt_id"), "attempt_id"),
        event=_parse_non_empty_str(payload.get("event"), "event", max_length=64),
    )


def parse_capture_face(data):
    payload = _require_dict(data)
    frame = payload.get("frame") or payload.get("image")
    if (not isinstance(frame, str) or not frame.strip()) and isinstance(payload.get("frames"), list):
        valid_frames = [f for f in payload["frames"] if isinstance(f, str) and f.strip()]
        if valid_frames:
            frame = valid_frames[0]
    if not isinstance(frame, str) or not frame.strip():
        raise ValidationError("frame is required and must be a base64 string")
    return CaptureFaceRequest(
        attempt_id=_parse_int(payload.get("attempt_id"), "attempt_id"),
        frame=frame,
    )


def parse_analyze_frame(data):
    payload = _require_dict(data)
    raw_mode = payload.get("mode", "full")
    if not isinstance(raw_mode, str) or raw_mode.strip().lower() not in ("full", "edge_heartbeat"):
        raise ValidationError("mode must be 'full' or 'edge_heartbeat'")
    mode = raw_mode.strip().lower()

    raw_hint = payload.get("edge_hint")
    edge_hint = None
    if raw_hint is not None:
        if not isinstance(raw_hint, dict):
            raise ValidationError("edge_hint must be an object")
        edge_hint = {}
        if "faces" in raw_hint and raw_hint["faces"] is not None:
            edge_hint["faces"] = _parse_int(raw_hint["faces"], "edge_hint.faces")
        if "suspicious" in raw_hint and raw_hint["suspicious"] is not None:
            edge_hint["suspicious"] = bool(raw_hint["suspicious"])

    image = payload.get("image")
    if mode == "full":
        if not isinstance(image, str) or not image.strip():
            raise ValidationError("image is required and must be a base64 string")
    elif image is not None and not isinstance(image, str):
        raise ValidationError("image must be a base64 string")

    return AnalyzeFrameRequest(
        attempt_id=_parse_int(payload.get("attempt_id"), "attempt_id"),
        image=image,
        ui_active=bool(payload.get("ui_active", False)),
        mode=mode,
        edge_hint=edge_hint,
    )
