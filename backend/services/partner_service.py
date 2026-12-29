"""Phase 4: Partner integrations, HMAC-SHA256 webhook engine, and shareable audit reports."""

import base64
import hashlib
import hmac
import json
import logging
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import UTC, datetime
from functools import wraps

from config import Config
from db.attempts import get_attempt_details
from db.connection import db_cursor
from flask import current_app, g, has_app_context, jsonify, request
from services.auth_service import create_access_token

try:
    import jwt as _pyjwt

    if not (
        hasattr(_pyjwt, "encode")
        and hasattr(_pyjwt, "decode")
        and hasattr(_pyjwt, "InvalidTokenError")
        and hasattr(_pyjwt, "ExpiredSignatureError")
    ):
        _pyjwt = None
except ImportError:
    _pyjwt = None

logger = logging.getLogger(__name__)

WEBHOOK_TIMEOUT_SECONDS = 5
DEFAULT_REPORT_EXPIRY_DAYS = 7
MAX_REPORT_EXPIRY_DAYS = 90
PARTNER_API_KEY_PREFIX = "sk_live_"
WEBHOOK_SECRET_PREFIX = "whsec_"


class PartnerAuthError(Exception):
    """Raised when partner API key or shared report token verification fails."""


def _get_config_value(key: str, default=None):
    if has_app_context():
        return current_app.config.get(key, default)
    return getattr(Config, key, default)


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def hash_api_key(raw_key: str) -> str:
    """Return the SHA-256 hex digest of a partner API key."""
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def generate_partner_api_key():
    """Return (plaintext_key, prefix, sha256_hash) for a new partner integration."""
    raw_key = f"{PARTNER_API_KEY_PREFIX}{secrets.token_urlsafe(32)}"
    prefix = raw_key[:16]
    return raw_key, prefix, hash_api_key(raw_key)


def generate_webhook_secret() -> str:
    """Return a high-entropy webhook signing secret."""
    return f"{WEBHOOK_SECRET_PREFIX}{secrets.token_hex(24)}"


def validate_webhook_url(webhook_url):
    """Validate and normalize an optional webhook URL (must be http/https)."""
    if webhook_url is None:
        return None
    if not isinstance(webhook_url, str):
        raise ValueError("webhook_url must be a string")
    cleaned = webhook_url.strip()
    if not cleaned:
        return None
    if len(cleaned) > 2048:
        raise ValueError("webhook_url must not exceed 2048 characters")
    parsed = urllib.parse.urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("webhook_url must be a valid http:// or https:// URL")
    return cleaned


# =============================================================================
# HMAC-SHA256 Webhook Signing & Verification
# =============================================================================


def sign_webhook_payload(secret: str, timestamp, body_bytes: bytes) -> str:
    """Produce a Stripe-style HMAC-SHA256 signature header: 't=<ts>,v1=<hex_hmac>'."""
    if not isinstance(secret, str):
        raise ValueError("secret must be a string")
    if isinstance(body_bytes, str):
        body_bytes = body_bytes.encode("utf-8")
    elif not isinstance(body_bytes, (bytes, bytearray)):
        raise ValueError("body_bytes must be bytes")

    ts_int = int(timestamp)
    signing_input = f"{ts_int}.".encode("utf-8") + bytes(body_bytes)
    digest = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).hexdigest()
    return f"t={ts_int},v1={digest}"


def verify_webhook_signature(
    secret: str,
    signature_header: str,
    body_bytes: bytes,
    tolerance_seconds: int = 300,
    now: float | None = None,
) -> bool:
    """Verify 't=<ts>,v1=<hex_hmac>' using constant-time hmac.compare_digest."""
    if not isinstance(secret, str) or not secret:
        return False
    if not isinstance(signature_header, str) or not signature_header.strip():
        return False
    if isinstance(body_bytes, str):
        body_bytes = body_bytes.encode("utf-8")
    elif not isinstance(body_bytes, (bytes, bytearray)):
        return False

    parts = {}
    for segment in signature_header.split(","):
        item = segment.strip()
        if "=" not in item:
            continue
        key, val = item.split("=", 1)
        parts[key.strip()] = val.strip()

    raw_ts = parts.get("t")
    provided_v1 = parts.get("v1")
    if not raw_ts or not provided_v1:
        return False

    try:
        ts_int = int(raw_ts)
    except (TypeError, ValueError):
        return False

    if tolerance_seconds is not None and tolerance_seconds >= 0:
        current_ts = time.time() if now is None else float(now)
        if abs(current_ts - ts_int) > tolerance_seconds:
            return False

    expected_header = sign_webhook_payload(secret, ts_int, bytes(body_bytes))
    expected_v1 = expected_header.split("v1=", 1)[1]
    return hmac.compare_digest(expected_v1, provided_v1)


# =============================================================================
# Partner CRUD & API Key Lookup
# =============================================================================


def create_partner(name: str, webhook_url=None) -> dict:
    """Create a partner integration, persisting only the API key SHA-256 hash."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Partner name is required")
    cleaned_name = name.strip()
    if len(cleaned_name) > 120:
        raise ValueError("Partner name must not exceed 120 characters")

    cleaned_url = validate_webhook_url(webhook_url)
    raw_key, key_prefix, key_hash = generate_partner_api_key()
    webhook_secret = generate_webhook_secret()

    with db_cursor(commit=True) as cur:
        cur.execute(
            """
            INSERT INTO partner_integrations (
                name, api_key_prefix, api_key_hash, webhook_url, webhook_secret, is_active
            )
            VALUES (%s, %s, %s, %s, %s, TRUE)
            RETURNING id, name, api_key_prefix, webhook_url, is_active, created_at
            """,
            (cleaned_name, key_prefix, key_hash, cleaned_url, webhook_secret),
        )
        row = cur.fetchone()

    partner = {
        "id": row[0],
        "name": row[1],
        "api_key_prefix": row[2],
        "webhook_url": row[3],
        "has_webhook_secret": True,
        "is_active": bool(row[4]),
        "created_at": row[5].isoformat() if row[5] else None,
        "deliveries_total": 0,
        "deliveries_delivered": 0,
        "deliveries_failed": 0,
        "deliveries_pending": 0,
        "sessions_count": 0,
    }
    return {
        "partner": partner,
        "api_key": raw_key,
        "webhook_secret": webhook_secret,
    }


def list_partners() -> list:
    """List all partners without exposing api_key_hash or raw webhook_secret."""
    with db_cursor() as cur:
        cur.execute(
            """
            SELECT
                p.id,
                p.name,
                p.api_key_prefix,
                p.webhook_url,
                (p.webhook_secret IS NOT NULL AND p.webhook_secret <> '') AS has_webhook_secret,
                p.is_active,
                p.created_at,
                COALESCE(wd.total_cnt, 0) AS deliveries_total,
                COALESCE(wd.delivered_cnt, 0) AS deliveries_delivered,
                COALESCE(wd.failed_cnt, 0) AS deliveries_failed,
                COALESCE(wd.pending_cnt, 0) AS deliveries_pending,
                COALESCE(ea.sessions_cnt, 0) AS sessions_count
            FROM partner_integrations p
            LEFT JOIN (
                SELECT
                    partner_id,
                    COUNT(*) AS total_cnt,
                    COUNT(*) FILTER (WHERE status = 'delivered') AS delivered_cnt,
                    COUNT(*) FILTER (WHERE status = 'failed') AS failed_cnt,
                    COUNT(*) FILTER (WHERE status = 'pending') AS pending_cnt
                FROM webhook_deliveries
                GROUP BY partner_id
            ) wd ON wd.partner_id = p.id
            LEFT JOIN (
                SELECT partner_id, COUNT(*) AS sessions_cnt
                FROM exam_attempts
                WHERE partner_id IS NOT NULL
                GROUP BY partner_id
            ) ea ON ea.partner_id = p.id
            ORDER BY p.created_at DESC, p.id DESC
            """
        )
        rows = cur.fetchall()

    return [
        {
            "id": r[0],
            "name": r[1],
            "api_key_prefix": r[2],
            "webhook_url": r[3],
            "has_webhook_secret": bool(r[4]),
            "is_active": bool(r[5]),
            "created_at": r[6].isoformat() if r[6] else None,
            "deliveries_total": int(r[7] or 0),
            "deliveries_delivered": int(r[8] or 0),
            "deliveries_failed": int(r[9] or 0),
            "deliveries_pending": int(r[10] or 0),
            "sessions_count": int(r[11] or 0),
        }
        for r in rows
    ]


def partner_exists(partner_id: int) -> bool:
    with db_cursor() as cur:
        cur.execute("SELECT 1 FROM partner_integrations WHERE id = %s", (partner_id,))
        return cur.fetchone() is not None


def deactivate_partner(partner_id: int) -> bool:
    """Deactivate a partner integration so its API key and webhooks are immediately revoked."""
    with db_cursor(commit=True) as cur:
        cur.execute(
            """
            UPDATE partner_integrations
            SET is_active = FALSE
            WHERE id = %s
            RETURNING id
            """,
            (partner_id,),
        )
        return cur.fetchone() is not None


def get_partner_by_api_key(raw_key: str):
    """Look up an active partner by plaintext API key via SHA-256 hash."""
    if not isinstance(raw_key, str) or not raw_key.strip():
        return None
    cleaned = raw_key.strip()
    key_hash = hash_api_key(cleaned)

    with db_cursor() as cur:
        cur.execute(
            """
            SELECT id, name, api_key_prefix, api_key_hash, webhook_url, is_active, created_at
            FROM partner_integrations
            WHERE api_key_hash = %s AND is_active = TRUE
            """,
            (key_hash,),
        )
        row = cur.fetchone()

    if not row:
        return None
    if not hmac.compare_digest(str(row[3]), key_hash):
        return None

    return {
        "id": row[0],
        "name": row[1],
        "api_key_prefix": row[2],
        "webhook_url": row[4],
        "is_active": bool(row[5]),
        "created_at": row[6].isoformat() if row[6] else None,
    }


def list_partner_deliveries(partner_id: int, limit: int = 50):
    """Return recent webhook delivery rows for a partner, or None if partner not found."""
    safe_limit = max(1, min(int(limit or 50), 200))
    with db_cursor() as cur:
        cur.execute("SELECT 1 FROM partner_integrations WHERE id = %s", (partner_id,))
        if cur.fetchone() is None:
            return None

        cur.execute(
            """
            SELECT
                id,
                partner_id,
                attempt_id,
                event_name,
                payload,
                signature,
                status,
                http_status,
                attempts,
                last_error,
                created_at,
                delivered_at
            FROM webhook_deliveries
            WHERE partner_id = %s
            ORDER BY created_at DESC, id DESC
            LIMIT %s
            """,
            (partner_id, safe_limit),
        )
        rows = cur.fetchall()

    deliveries = []
    for r in rows:
        payload_val = r[4]
        if isinstance(payload_val, str):
            try:
                payload_val = json.loads(payload_val)
            except (ValueError, TypeError):
                payload_val = {}
        deliveries.append({
            "id": r[0],
            "partner_id": r[1],
            "attempt_id": r[2],
            "event_name": r[3],
            "payload": payload_val,
            "signature": r[5],
            "status": r[6],
            "http_status": r[7],
            "attempts": int(r[8] or 0),
            "last_error": r[9],
            "created_at": r[10].isoformat() if r[10] else None,
            "delivered_at": r[11].isoformat() if r[11] else None,
        })
    return deliveries


# =============================================================================
# Partner Auth Decorator
# =============================================================================


def require_partner_key(fn):
    """Authenticate Partner REST API endpoints via the X-Partner-API-Key header."""
    @wraps(fn)
    def wrapper(*args, **kwargs):
        api_key = request.headers.get("X-Partner-API-Key", "").strip()
        if not api_key:
            return jsonify({
                "error": {
                    "code": "UNAUTHORIZED",
                    "message": "Missing X-Partner-API-Key header",
                    "request_id": getattr(g, "request_id", None),
                }
            }), 401

        try:
            partner = get_partner_by_api_key(api_key)
        except Exception as exc:
            logger.warning("Partner API key lookup failed: %s", exc)
            partner = None

        if not partner:
            return jsonify({
                "error": {
                    "code": "UNAUTHORIZED",
                    "message": "Invalid or inactive partner API key",
                    "request_id": getattr(g, "request_id", None),
                }
            }), 401

        g.current_partner = partner
        return fn(*args, **kwargs)

    return wrapper


# =============================================================================
# Partner Sessions & Shareable Report Tokens
# =============================================================================


def create_shared_report_token(
    attempt_id: int,
    partner_id=None,
    expires_days: int = DEFAULT_REPORT_EXPIRY_DAYS,
    secret_key=None,
    issuer=None,
) -> str:
    """Mint a signed, time-limited JWT scoped strictly to purpose='shared_report'."""
    secret = secret_key or _get_config_value("JWT_SECRET_KEY")
    if not secret:
        raise PartnerAuthError("JWT secret key is not configured")
    iss = issuer if issuer is not None else _get_config_value("JWT_ISSUER", "secureexam-api")

    now = int(time.time())
    ttl_seconds = int(float(expires_days) * 86400)
    payload = {
        "purpose": "shared_report",
        "attempt_id": int(attempt_id),
        "partner_id": int(partner_id) if partner_id is not None else None,
        "iss": iss,
        "jti": str(uuid.uuid4()),
        "iat": now,
        "exp": now + ttl_seconds,
    }

    if _pyjwt is not None:
        token = _pyjwt.encode(payload, secret, algorithm="HS256")
        return token.decode("utf-8") if isinstance(token, bytes) else token

    header = {"alg": "HS256", "typ": "JWT"}
    header_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    payload_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{header_b64}.{payload_b64}.{_b64url_encode(sig)}"


def verify_shared_report_token(token: str, secret_key=None, issuer=None) -> dict:
    """Verify a signed shared_report JWT, returning its claims or raising PartnerAuthError."""
    if not isinstance(token, str) or not token.strip():
        raise PartnerAuthError("Invalid report token")

    secret = secret_key or _get_config_value("JWT_SECRET_KEY")
    if not secret:
        raise PartnerAuthError("JWT secret key is not configured")
    expected_iss = issuer if issuer is not None else _get_config_value("JWT_ISSUER", "secureexam-api")

    if _pyjwt is not None:
        try:
            payload = _pyjwt.decode(
                token,
                secret,
                algorithms=["HS256"],
                issuer=expected_iss,
                options={"require": ["exp", "iat", "iss", "purpose", "attempt_id"]},
            )
        except _pyjwt.ExpiredSignatureError as exc:
            raise PartnerAuthError("Report link has expired") from exc
        except _pyjwt.InvalidTokenError as exc:
            raise PartnerAuthError("Invalid report token") from exc
    else:
        parts = token.split(".")
        if len(parts) != 3:
            raise PartnerAuthError("Invalid report token")
        header_b64, payload_b64, sig_b64 = parts
        try:
            header = json.loads(_b64url_decode(header_b64))
            if not isinstance(header, dict) or header.get("alg") != "HS256":
                raise PartnerAuthError("Invalid report token")
            signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
            expected_sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
            provided_sig = _b64url_decode(sig_b64)
            if not hmac.compare_digest(expected_sig, provided_sig):
                raise PartnerAuthError("Invalid report token")
            payload = json.loads(_b64url_decode(payload_b64))
            if not isinstance(payload, dict):
                raise PartnerAuthError("Invalid report token")
        except PartnerAuthError:
            raise
        except Exception as exc:
            raise PartnerAuthError("Invalid report token") from exc

        exp = payload.get("exp")
        if isinstance(exp, bool) or not isinstance(exp, (int, float)) or time.time() >= exp:
            raise PartnerAuthError("Report link has expired")
        if payload.get("iss") != expected_iss:
            raise PartnerAuthError("Invalid report token")

    if payload.get("purpose") != "shared_report":
        raise PartnerAuthError("Invalid report token purpose")

    attempt_id = payload.get("attempt_id")
    if isinstance(attempt_id, bool) or not isinstance(attempt_id, int) or attempt_id <= 0:
        raise PartnerAuthError("Invalid report token claims")

    partner_id = payload.get("partner_id")
    if partner_id is not None and (isinstance(partner_id, bool) or not isinstance(partner_id, int)):
        raise PartnerAuthError("Invalid report token claims")

    return payload


def create_partner_session(
    partner: dict,
    external_candidate_id: str,
    external_session_id=None,
    exam_id: str = "ai_exam_1",
    candidate_email=None,
) -> dict:
    """Create a partner-linked ONGOING attempt and mint a student JWT + shareable report link."""
    if not isinstance(external_candidate_id, str) or not external_candidate_id.strip():
        raise ValueError("external_candidate_id is required")
    cleaned_candidate_id = external_candidate_id.strip()
    if len(cleaned_candidate_id) > 200:
        raise ValueError("external_candidate_id must not exceed 200 characters")

    cleaned_session_id = None
    if external_session_id is not None:
        if not isinstance(external_session_id, str):
            raise ValueError("external_session_id must be a string")
        cleaned_session_id = external_session_id.strip() or None
        if cleaned_session_id and len(cleaned_session_id) > 200:
            raise ValueError("external_session_id must not exceed 200 characters")

    cleaned_exam_id = (exam_id or "ai_exam_1").strip() if isinstance(exam_id, str) else "ai_exam_1"
    if not cleaned_exam_id:
        cleaned_exam_id = "ai_exam_1"

    cleaned_email = None
    if candidate_email is not None:
        if not isinstance(candidate_email, str):
            raise ValueError("candidate_email must be a string")
        cleaned_email = candidate_email.strip() or None
        if cleaned_email and len(cleaned_email) > 254:
            raise ValueError("candidate_email must not exceed 254 characters")

    partner_id = int(partner["id"])
    # Scope user_id to partner_id so two partners never collide on attempt ownership
    display_identity = cleaned_email or cleaned_candidate_id
    scoped_user_id = f"partner:{partner_id}:{display_identity}"

    with db_cursor(commit=True) as cur:
        cur.execute(
            """
            INSERT INTO exam_attempts (
                user_id, account_id, exam_id, status,
                partner_id, external_session_id, external_candidate_id, last_heartbeat_at
            )
            VALUES (%s, NULL, %s, 'ONGOING', %s, %s, %s, NOW())
            RETURNING id, started_at
            """,
            (
                scoped_user_id,
                cleaned_exam_id,
                partner_id,
                cleaned_session_id,
                cleaned_candidate_id,
            ),
        )
        row = cur.fetchone()
        attempt_id, started_at = row[0], row[1]

    session_token = create_access_token(
        user_id=f"partner:{partner_id}:{cleaned_candidate_id}",
        email=scoped_user_id,
        role="student",
    )
    report_token = create_shared_report_token(
        attempt_id=attempt_id,
        partner_id=partner_id,
        expires_days=DEFAULT_REPORT_EXPIRY_DAYS,
    )

    return {
        "attempt_id": attempt_id,
        "session_token": session_token,
        "exam_id": cleaned_exam_id,
        "external_candidate_id": cleaned_candidate_id,
        "external_session_id": cleaned_session_id,
        "started_at": started_at.isoformat() if started_at else None,
        "sdk_url": "/sdk/secureexam-proctor.js",
        "report_token": report_token,
        "report_path": f"/report/{report_token}",
    }


def get_attempt_partner_context(attempt_id: int):
    """Return partner ownership metadata for an attempt, or None if attempt does not exist."""
    with db_cursor() as cur:
        cur.execute(
            """
            SELECT
                ea.id,
                ea.partner_id,
                ea.external_session_id,
                ea.external_candidate_id,
                p.name AS partner_name
            FROM exam_attempts ea
            LEFT JOIN partner_integrations p ON p.id = ea.partner_id
            WHERE ea.id = %s
            """,
            (attempt_id,),
        )
        row = cur.fetchone()
        if not row:
            return None
        return {
            "attempt_id": row[0],
            "partner_id": row[1],
            "external_session_id": row[2],
            "external_candidate_id": row[3],
            "partner_name": row[4],
        }


def _format_candidate_label(user_id, external_candidate_id=None) -> str:
    if external_candidate_id:
        return str(external_candidate_id)
    text = str(user_id or "")
    if text.startswith("partner:"):
        parts = text.split(":", 2)
        if len(parts) == 3 and parts[2]:
            return parts[2]
    return text or "Candidate"


def build_sanitized_report(attempt_id: int, expected_partner_id=None):
    """
    Build a sanitized, read-only integrity report dict for an attempt.
    Returns (report_dict, None) on success, or (None, 'NOT_FOUND'|'FORBIDDEN') on error.
    """
    ctx = get_attempt_partner_context(attempt_id)
    if ctx is None:
        return None, "NOT_FOUND"

    if expected_partner_id is not None and ctx["partner_id"] != int(expected_partner_id):
        return None, "FORBIDDEN"

    details = get_attempt_details(attempt_id)
    if details is None:
        return None, "NOT_FOUND"

    attempt = details["attempt"]
    events = details.get("events") or []

    sanitized_submission = None
    raw_sub = attempt.get("submission")
    if isinstance(raw_sub, dict):
        sanitized_submission = {
            "score": raw_sub.get("score"),
            "total_questions": raw_sub.get("total_questions"),
            "percentage": raw_sub.get("percentage"),
            "earned_points": raw_sub.get("earned_points"),
            "max_points": raw_sub.get("max_points"),
            "grading_status": raw_sub.get("grading_status"),
            "submitted_at": raw_sub.get("submitted_at"),
        }

    sanitized_events = [
        {
            "event_type": ev.get("event_type"),
            "weight": ev.get("weight", 0),
            "evidence_url": ev.get("evidence_url"),
            "details": ev.get("details"),
            "time": ev.get("time"),
        }
        for ev in events
    ]

    report = {
        "attempt_id": attempt["attempt_id"],
        "exam_id": attempt["exam_id"],
        "candidate_label": _format_candidate_label(
            attempt.get("user_id"), ctx.get("external_candidate_id")
        ),
        "external_candidate_id": ctx.get("external_candidate_id"),
        "external_session_id": ctx.get("external_session_id"),
        "partner_name": ctx.get("partner_name"),
        "status": attempt["status"],
        "cheating_score": attempt["cheating_score"],
        "flag_reason": attempt.get("flag_reason"),
        "started_at": attempt.get("started_at"),
        "ended_at": attempt.get("ended_at"),
        "face_registered": bool(attempt.get("face_registered")),
        "liveness_verified": bool(attempt.get("liveness_verified")),
        "frames_analyzed": int(attempt.get("frames_analyzed") or 0),
        "max_frame_gap_seconds": attempt.get("max_frame_gap_seconds", 0.0),
        "event_count": int(attempt.get("event_count") or len(sanitized_events)),
        "event_counts": attempt.get("event_counts") or {},
        "review": {
            "reviewed": bool(attempt.get("reviewed_at") or attempt.get("reviewed_by")),
            "review_note": attempt.get("review_note"),
            "reviewed_at": attempt.get("reviewed_at"),
        },
        "submission": sanitized_submission,
        "events": sanitized_events,
        "generated_at": datetime.now(UTC).isoformat(),
    }
    return report, None


# =============================================================================
# Webhook Dispatcher (Non-blocking, Signed, DB-audited, Failure-safe)
# =============================================================================


def _record_delivery_result(delivery_id: int, status: str, http_status=None, last_error=None):
    try:
        with db_cursor(commit=True) as cur:
            if status == "delivered":
                cur.execute(
                    """
                    UPDATE webhook_deliveries
                    SET status = 'delivered',
                        http_status = %s,
                        attempts = attempts + 1,
                        last_error = NULL,
                        delivered_at = NOW()
                    WHERE id = %s
                    """,
                    (http_status, delivery_id),
                )
            else:
                cur.execute(
                    """
                    UPDATE webhook_deliveries
                    SET status = 'failed',
                        http_status = %s,
                        attempts = attempts + 1,
                        last_error = %s
                    WHERE id = %s
                    """,
                    (http_status, (str(last_error)[:500] if last_error else "Delivery failed"), delivery_id),
                )
    except Exception as exc:
        logger.warning("Failed to update webhook_deliveries row %s: %s", delivery_id, exc)


def _send_webhook_http(delivery_id: int, webhook_url: str, event_name: str, signature: str, body_bytes: bytes):
    """Send the signed HTTP POST and update webhook_deliveries. Never raises."""
    req = urllib.request.Request(
        webhook_url,
        data=body_bytes,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "User-Agent": "SecureExam-Webhooks/1.0",
            "X-SecureExam-Signature": signature,
            "X-SecureExam-Event": event_name,
            "X-SecureExam-Delivery-ID": str(delivery_id),
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=WEBHOOK_TIMEOUT_SECONDS) as resp:
            status_code = getattr(resp, "status", None) or resp.getcode()
            if 200 <= int(status_code) < 300:
                _record_delivery_result(delivery_id, "delivered", http_status=int(status_code))
                return {
                    "delivery_id": delivery_id,
                    "status": "delivered",
                    "http_status": int(status_code),
                    "last_error": None,
                }
            err_msg = f"Unexpected HTTP status {status_code}"
            _record_delivery_result(delivery_id, "failed", http_status=int(status_code), last_error=err_msg)
            return {
                "delivery_id": delivery_id,
                "status": "failed",
                "http_status": int(status_code),
                "last_error": err_msg,
            }
    except urllib.error.HTTPError as exc:
        code = getattr(exc, "code", None)
        err_msg = f"HTTP {code}: {exc.reason}"
        _record_delivery_result(delivery_id, "failed", http_status=code, last_error=err_msg)
        return {
            "delivery_id": delivery_id,
            "status": "failed",
            "http_status": code,
            "last_error": err_msg,
        }
    except Exception as exc:
        err_msg = str(exc) or exc.__class__.__name__
        _record_delivery_result(delivery_id, "failed", http_status=None, last_error=err_msg)
        return {
            "delivery_id": delivery_id,
            "status": "failed",
            "http_status": None,
            "last_error": err_msg,
        }


def dispatch_partner_webhook(attempt_id: int, event_name: str, data=None, async_send: bool = True):
    """
    Look up attempt's partner & active webhook config, sign payload with HMAC-SHA256,
    record row in webhook_deliveries, and POST asynchronously (or synchronously).
    Guaranteed never to raise into exam routes.
    """
    try:
        if not _get_config_value("DATABASE_URL"):
            return None

        with db_cursor() as cur:
            cur.execute(
                """
                SELECT
                    p.id,
                    p.webhook_url,
                    p.webhook_secret,
                    p.is_active,
                    ea.external_session_id,
                    ea.external_candidate_id,
                    ea.exam_id
                FROM exam_attempts ea
                JOIN partner_integrations p ON p.id = ea.partner_id
                WHERE ea.id = %s
                """,
                (attempt_id,),
            )
            row = cur.fetchone()

        if not row:
            return None

        partner_id, webhook_url, webhook_secret, is_active, ext_session_id, ext_candidate_id, exam_id = row
        if not is_active or not webhook_url:
            return None

        payload = {
            "event": event_name,
            "attempt_id": int(attempt_id),
            "exam_id": exam_id,
            "external_session_id": ext_session_id,
            "external_candidate_id": ext_candidate_id,
            "timestamp": datetime.now(UTC).isoformat(),
            "data": data if isinstance(data, dict) else {},
        }
        body_bytes = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        signature = sign_webhook_payload(webhook_secret or "", int(time.time()), body_bytes)

        with db_cursor(commit=True) as cur:
            cur.execute(
                """
                INSERT INTO webhook_deliveries (
                    partner_id, attempt_id, event_name, payload, signature, status, attempts
                )
                VALUES (%s, %s, %s, %s, %s, 'pending', 0)
                RETURNING id
                """,
                (partner_id, attempt_id, event_name, json.dumps(payload), signature),
            )
            delivery_id = cur.fetchone()[0]

        if async_send:
            worker = threading.Thread(
                target=_send_webhook_http,
                args=(delivery_id, webhook_url, event_name, signature, body_bytes),
                daemon=True,
                name=f"webhook-delivery-{delivery_id}",
            )
            worker.start()
            return {"delivery_id": delivery_id, "status": "pending", "async": True}

        return _send_webhook_http(delivery_id, webhook_url, event_name, signature, body_bytes)
    except Exception as exc:
        logger.warning(
            "Partner webhook dispatch failed safely for attempt %s (%s): %s",
            attempt_id,
            event_name,
            exc,
        )
        return None
