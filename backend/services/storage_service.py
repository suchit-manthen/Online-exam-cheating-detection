"""
Evidence snapshot storage abstraction for high-severity proctoring events.

Uses S3-compatible object storage (Cloudflare R2 / AWS S3 / Supabase Storage)
when S3_BUCKET is configured; otherwise falls back to compact 320x240 WebP
data-URI thumbnails that work cleanly on ephemeral container filesystems.
"""
import base64
from datetime import datetime, timezone
import logging
from threading import Lock
import uuid

import cv2

from config import Config

logger = logging.getLogger(__name__)


def render_evidence_thumbnail(frame, event_type, width=320, height=240, quality=55):
    """Resize a BGR frame, overlay event label + UTC timestamp, and encode as WebP bytes."""
    if frame is None or getattr(frame, "size", 0) == 0:
        return None

    thumb = cv2.resize(frame, (width, height), interpolation=cv2.INTER_AREA)
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    label = f"{event_type.replace('_', ' ')} | {ts}"

    # Semi-transparent dark banner at the top for readability
    overlay = thumb.copy()
    cv2.rectangle(overlay, (0, 0), (width, 24), (15, 23, 42), -1)
    cv2.addWeighted(overlay, 0.72, thumb, 0.28, 0, thumb)
    cv2.putText(
        thumb,
        label[:42],
        (6, 16),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.38,
        (248, 250, 252),
        1,
        cv2.LINE_AA,
    )

    ok, buf = cv2.imencode(".webp", thumb, [int(cv2.IMWRITE_WEBP_QUALITY), int(quality)])
    if not ok:
        ok, buf = cv2.imencode(".jpg", thumb, [int(cv2.IMWRITE_JPEG_QUALITY), 65])
        if not ok:
            return None
        return ("image/jpeg", buf.tobytes())
    return ("image/webp", buf.tobytes())


class StorageService:
    def save_snapshot(self, attempt_id, event_type, frame) -> str | None:
        raise NotImplementedError

    def resolve_evidence_url(self, stored_url: str | None, expires_in: int = 900) -> str | None:
        return stored_url

    def delete_snapshot(self, stored_url: str | None) -> bool:
        return False


class DataUriThumbnailStorage(StorageService):
    """Zero-infra fallback storing compact WebP thumbnails inline (~8-12 KB each)."""

    def save_snapshot(self, attempt_id, event_type, frame) -> str | None:
        rendered = render_evidence_thumbnail(frame, event_type)
        if rendered is None:
            return None
        mime, raw = rendered
        return f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"

    def resolve_evidence_url(self, stored_url: str | None, expires_in: int = 900) -> str | None:
        return stored_url

    def delete_snapshot(self, stored_url: str | None) -> bool:
        return False


class S3CompatibleStorage(StorageService):
    """Uploads evidence thumbnails to AWS S3 / Cloudflare R2 / Supabase Storage."""

    S3_KEY_PREFIX = "s3key:"
    DEFAULT_PRESIGN_SECONDS = 900  # 15 minutes

    def __init__(self, bucket, endpoint_url=None, region="auto", public_base_url=""):
        self.bucket = bucket
        self.endpoint_url = endpoint_url
        self.region = region
        self.public_base_url = public_base_url.rstrip("/")
        self._client = None

    def _get_client(self):
        if self._client is None:
            import boto3

            self._client = boto3.client(
                "s3",
                endpoint_url=self.endpoint_url or None,
                region_name=self.region or None,
            )
        return self._client

    def save_snapshot(self, attempt_id, event_type, frame) -> str | None:
        rendered = render_evidence_thumbnail(frame, event_type)
        if rendered is None:
            return None
        mime, raw = rendered
        ext = "webp" if mime == "image/webp" else "jpg"
        key = f"evidence/{attempt_id}/{event_type.lower()}_{uuid.uuid4().hex[:10]}.{ext}"
        try:
            client = self._get_client()
            client.put_object(
                Bucket=self.bucket,
                Key=key,
                Body=raw,
                ContentType=mime,
            )
            if self.public_base_url:
                return f"{self.public_base_url}/{key}"
            return f"{self.S3_KEY_PREFIX}{key}"
        except Exception as exc:
            logger.warning("S3 evidence upload failed (%s); falling back to data URI", exc)
            return f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"

    def resolve_evidence_url(self, stored_url: str | None, expires_in: int = DEFAULT_PRESIGN_SECONDS) -> str | None:
        if not stored_url or not isinstance(stored_url, str):
            return stored_url
        if not stored_url.startswith(self.S3_KEY_PREFIX):
            return stored_url
        key = stored_url[len(self.S3_KEY_PREFIX):].lstrip("/")
        if not key:
            return None
        if self.public_base_url:
            return f"{self.public_base_url}/{key}"
        try:
            client = self._get_client()
            return client.generate_presigned_url(
                "get_object",
                Params={"Bucket": self.bucket, "Key": key},
                ExpiresIn=max(60, int(expires_in)),
            )
        except Exception as exc:
            logger.warning("S3 evidence presign failed for key %r (%s)", key, exc)
            return None

    def delete_snapshot(self, stored_url: str | None) -> bool:
        if not stored_url or not isinstance(stored_url, str):
            return False
        if not stored_url.startswith(self.S3_KEY_PREFIX):
            return False
        key = stored_url[len(self.S3_KEY_PREFIX):].lstrip("/")
        if not key:
            return False
        try:
            client = self._get_client()
            client.delete_object(Bucket=self.bucket, Key=key)
            return True
        except Exception as exc:
            logger.warning("S3 evidence delete failed for key %r (%s)", key, exc)
            return False


_storage_lock = Lock()
_storage_instance = None
_storage_config_key = None


def get_storage_service() -> StorageService:
    global _storage_instance, _storage_config_key
    config_key = (
        Config.S3_BUCKET,
        Config.S3_ENDPOINT_URL,
        Config.S3_REGION,
        Config.S3_PUBLIC_BASE_URL,
    )
    with _storage_lock:
        if _storage_instance is not None and _storage_config_key == config_key:
            return _storage_instance
        if Config.S3_BUCKET:
            _storage_instance = S3CompatibleStorage(
                bucket=Config.S3_BUCKET,
                endpoint_url=Config.S3_ENDPOINT_URL,
                region=Config.S3_REGION,
                public_base_url=Config.S3_PUBLIC_BASE_URL,
            )
        else:
            _storage_instance = DataUriThumbnailStorage()
        _storage_config_key = config_key
        return _storage_instance
