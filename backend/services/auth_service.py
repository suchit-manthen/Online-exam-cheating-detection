import base64
import hashlib
import hmac
import json
import logging
import math
import time
import uuid
from functools import wraps
from threading import Lock

from flask import current_app, g, has_app_context, jsonify, request
from werkzeug.security import check_password_hash, generate_password_hash

from config import Config
from services.state_store import create_state_store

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

_revocation_lock = Lock()
_revocation_store = None


class AuthError(Exception):
    """Raised when JWT creation or verification fails."""


def _get_config_value(key: str, default=None):
    if has_app_context():
        return current_app.config.get(key, default)
    return getattr(Config, key, default)


def get_revocation_store():
    """Return the shared StateStore used for fast JWT jti revocation lookups."""
    global _revocation_store
    if _revocation_store is not None:
        return _revocation_store
    with _revocation_lock:
        if _revocation_store is None:
            _revocation_store = create_state_store(
                redis_url=_get_config_value("REDIS_URL"),
                ttl_seconds=_get_config_value("STATE_TTL_SECONDS", 5400),
                max_entries=_get_config_value("MAX_TRACKED_ATTEMPTS", 1000),
            )
    return _revocation_store


def set_revocation_store(store) -> None:
    """Replace the revocation StateStore (primarily for testing)."""
    global _revocation_store
    with _revocation_lock:
        _revocation_store = store


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def hash_password(password: str) -> str:
    return generate_password_hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    if not password or not password_hash:
        return False
    return check_password_hash(password_hash, password)


def create_access_token(
    user_id,
    email,
    role,
    secret_key=None,
    expires_minutes=None,
    issuer=None,
    jti=None,
    auth_time=None,
) -> str:
    """Create a standards-compliant HS256 JWT with jti, iss, iat, auth_time, and exp claims."""
    secret = secret_key or _get_config_value("JWT_SECRET_KEY")
    if not secret:
        raise AuthError("JWT secret key is not configured")
    expiry = expires_minutes if expires_minutes is not None else _get_config_value("JWT_EXPIRY_MINUTES", 120)
    iss = issuer if issuer is not None else _get_config_value("JWT_ISSUER", "secureexam-api")
    now = int(time.time())
    resolved_auth_time = int(auth_time) if auth_time is not None else now

    payload = {
        "sub": str(user_id),
        "email": email,
        "role": role,
        "iss": iss,
        "jti": jti or str(uuid.uuid4()),
        "iat": now,
        "auth_time": resolved_auth_time,
        "exp": now + int(expiry * 60),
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


def decode_access_token(token: str, secret_key=None, issuer=None) -> dict:
    """Verify HS256 signature, issuer, expiration, and required claims, returning the payload."""
    if not isinstance(token, str) or not token.strip():
        raise AuthError("Malformed token")

    secret = secret_key or _get_config_value("JWT_SECRET_KEY")
    if not secret:
        raise AuthError("JWT secret key is not configured")
    expected_iss = issuer if issuer is not None else _get_config_value("JWT_ISSUER", "secureexam-api")

    if _pyjwt is not None:
        try:
            payload = _pyjwt.decode(
                token,
                secret,
                algorithms=["HS256"],
                issuer=expected_iss,
                options={"require": ["exp", "iat", "sub", "iss", "jti"]},
            )
        except _pyjwt.ExpiredSignatureError as exc:
            raise AuthError("Token has expired") from exc
        except _pyjwt.InvalidIssuerError as exc:
            raise AuthError("Invalid token issuer") from exc
        except _pyjwt.InvalidTokenError as exc:
            raise AuthError("Invalid token") from exc
    else:
        parts = token.split(".")
        if len(parts) != 3:
            raise AuthError("Malformed token")

        header_b64, payload_b64, sig_b64 = parts
        try:
            header = json.loads(_b64url_decode(header_b64))
            if not isinstance(header, dict) or header.get("alg") != "HS256":
                raise AuthError("Unsupported token algorithm")

            signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
            expected_sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
            provided_sig = _b64url_decode(sig_b64)

            if not hmac.compare_digest(expected_sig, provided_sig):
                raise AuthError("Invalid token signature")

            payload = json.loads(_b64url_decode(payload_b64))
            if not isinstance(payload, dict):
                raise AuthError("Invalid token")
        except AuthError:
            raise
        except Exception as exc:
            raise AuthError("Invalid token") from exc

        exp = payload.get("exp")
        if isinstance(exp, bool) or not isinstance(exp, (int, float)) or time.time() >= exp:
            raise AuthError("Token has expired")

        iat = payload.get("iat")
        if isinstance(iat, bool) or not isinstance(iat, (int, float)):
            raise AuthError("Incomplete token claims")

        if payload.get("iss") != expected_iss:
            raise AuthError("Invalid token issuer")

    if (
        not payload.get("sub")
        or not payload.get("email")
        or not payload.get("role")
        or not isinstance(payload.get("jti"), str)
        or not payload["jti"].strip()
    ):
        raise AuthError("Incomplete token claims")

    return payload


def revoke_token(jti: str, exp=None) -> None:
    """Revoke a JWT by jti in the fast StateStore cache and PostgreSQL when configured."""
    if not jti:
        return

    now = time.time()
    if exp is not None:
        expires_at_ts = float(exp)
        ttl_seconds = max(1, int(math.ceil(expires_at_ts - now)))
    else:
        default_ttl = int(_get_config_value("JWT_EXPIRY_MINUTES", 120)) * 60
        ttl_seconds = max(1, default_ttl)
        expires_at_ts = now + ttl_seconds

    try:
        get_revocation_store().revoke_token(jti, ttl_seconds)
    except Exception as exc:
        logger.warning("Revocation store write failed for jti %s: %s", jti, exc)

    if _get_config_value("DATABASE_URL"):
        try:
            from db.users import revoke_token_db

            revoke_token_db(jti, expires_at_ts)
        except Exception as exc:
            logger.warning("Failed to persist revoked token %s to database: %s", jti, exc)


def is_token_revoked(jti: str, exp=None) -> bool:
    """Return True if a token jti has been revoked in StateStore or PostgreSQL."""
    if not jti:
        return False

    store = None
    redis_healthy = False
    try:
        store = get_revocation_store()
        try:
            is_redis_backend = (store.stats() or {}).get("backend") == "redis"
        except Exception:
            is_redis_backend = False

        strict_check = getattr(store, "is_token_revoked_strict", None)
        if is_redis_backend and callable(strict_check):
            if strict_check(jti):
                return True
            redis_healthy = True
        else:
            if store.is_token_revoked(jti):
                return True
            if is_redis_backend:
                redis_healthy = True
    except Exception as exc:
        logger.warning("Revocation store read failed for jti %s: %s", jti, exc)

    if redis_healthy:
        return False

    if _get_config_value("DATABASE_URL"):
        try:
            from db.users import is_token_revoked_db

            if is_token_revoked_db(jti):
                ttl = max(1, int(math.ceil(float(exp) - time.time()))) if exp is not None else 300
                if store is not None:
                    try:
                        store.revoke_token(jti, ttl)
                    except Exception as exc:
                        logger.warning("Revocation store backfill failed for jti %s: %s", jti, exc)
                return True
        except Exception as exc:
            logger.warning("Database revocation check failed for jti %s: %s", jti, exc)

    return False


def _unauthorized(message):
    return jsonify({
        "error": {
            "code": "UNAUTHORIZED",
            "message": message,
            "request_id": getattr(g, "request_id", None),
        }
    }), 401


def _forbidden(message):
    return jsonify({
        "error": {
            "code": "FORBIDDEN",
            "message": message,
            "request_id": getattr(g, "request_id", None),
        }
    }), 403


def require_auth(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        auth_header = request.headers.get("Authorization", "")
        if not auth_header.startswith("Bearer "):
            return _unauthorized("Missing or invalid Authorization header")
        token = auth_header[7:].strip()
        if not token:
            return _unauthorized("Empty bearer token")
        try:
            claims = decode_access_token(token)
        except AuthError as exc:
            return _unauthorized(str(exc))

        if is_token_revoked(claims.get("jti"), exp=claims.get("exp")):
            return _unauthorized("Token has been revoked")

        raw_auth_time = claims.get("auth_time", claims.get("iat"))
        try:
            auth_time = (
                int(raw_auth_time)
                if raw_auth_time is not None and not isinstance(raw_auth_time, bool)
                else int(claims["iat"])
            )
        except (TypeError, ValueError):
            auth_time = int(claims["iat"])

        g.current_user = {
            "id": claims["sub"],
            "email": claims["email"],
            "role": claims["role"],
            "auth_time": auth_time,
        }
        g.token_claims = claims
        return fn(*args, **kwargs)
    return wrapper


def require_role(required_role):
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            user = getattr(g, "current_user", None)
            if not user:
                return _unauthorized("Authentication required")
            if user.get("role") != required_role:
                return _forbidden(f"{required_role.title()} role required")
            return fn(*args, **kwargs)
        return wrapper
    return decorator


def user_owns_attempt(attempt_owner_user_id, attempt_owner_account_id=None) -> bool:
    """Allow if the current user is admin or owns the attempt (by account_id FK or legacy email)."""
    user = getattr(g, "current_user", None)
    if not user:
        return False
    if user.get("role") == "admin":
        return True
    if attempt_owner_account_id is not None and user.get("id") is not None:
        return str(attempt_owner_account_id) == str(user.get("id"))
    return str(attempt_owner_user_id) == str(user.get("email"))
