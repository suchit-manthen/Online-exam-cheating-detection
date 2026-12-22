import base64
import hashlib
import hmac
import json
import time
from functools import wraps

from flask import current_app, g, jsonify, request
from werkzeug.security import check_password_hash, generate_password_hash


class AuthError(Exception):
    """Raised when JWT creation or verification fails."""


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


def create_access_token(user_id, email, role, secret_key=None, expires_minutes=None) -> str:
    """Create a standards-compliant HS256 JWT without external dependencies."""
    secret = secret_key or current_app.config["JWT_SECRET_KEY"]
    expiry = expires_minutes if expires_minutes is not None else current_app.config["JWT_EXPIRY_MINUTES"]
    now = int(time.time())

    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "sub": str(user_id),
        "email": email,
        "role": role,
        "iat": now,
        "exp": now + int(expiry * 60),
    }

    header_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    payload_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")

    sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{header_b64}.{payload_b64}.{_b64url_encode(sig)}"


def decode_access_token(token: str, secret_key=None) -> dict:
    """Verify HS256 signature and expiration, returning the decoded payload."""
    secret = secret_key or current_app.config["JWT_SECRET_KEY"]
    parts = token.split(".")
    if len(parts) != 3:
        raise AuthError("Malformed token")

    header_b64, payload_b64, sig_b64 = parts
    try:
        header = json.loads(_b64url_decode(header_b64))
        if header.get("alg") != "HS256":
            raise AuthError("Unsupported token algorithm")

        signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
        expected_sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
        provided_sig = _b64url_decode(sig_b64)

        if not hmac.compare_digest(expected_sig, provided_sig):
            raise AuthError("Invalid token signature")

        payload = json.loads(_b64url_decode(payload_b64))
    except AuthError:
        raise
    except Exception as exc:
        raise AuthError("Invalid token") from exc

    exp = payload.get("exp")
    if not isinstance(exp, (int, float)) or time.time() >= exp:
        raise AuthError("Token has expired")

    if "sub" not in payload or "email" not in payload or "role" not in payload:
        raise AuthError("Incomplete token claims")

    return payload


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

        g.current_user = {
            "id": claims["sub"],
            "email": claims["email"],
            "role": claims["role"],
        }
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
