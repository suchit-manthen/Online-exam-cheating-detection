"""Phase 5: LTI 1.3 OIDC Login, RS256/JWKS Verification, Tool JWKS & AGS Grade Passback."""

import base64
import hashlib
import hmac
import json
import logging
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import UTC, datetime
from threading import Lock

import jwt
from config import Config
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from db.attempts import create_attempt_guarded
from db.connection import db_cursor
from db.users import create_user, get_user_by_email
from flask import current_app, has_app_context
from psycopg2 import errors as pg_errors
from services import proctoring_service
from services.auth_service import create_access_token, hash_password
from services.exam_service import exam_exists

logger = logging.getLogger(__name__)

LTI_STATE_TTL_SECONDS = 300
JWKS_CACHE_TTL_SECONDS = 300
HTTP_TIMEOUT_SECONDS = 5

LTI_MESSAGE_TYPE_CLAIM = "https://purl.imsglobal.org/spec/lti/claim/message_type"
LTI_VERSION_CLAIM = "https://purl.imsglobal.org/spec/lti/claim/version"
LTI_DEPLOYMENT_ID_CLAIM = "https://purl.imsglobal.org/spec/lti/claim/deployment_id"
LTI_ROLES_CLAIM = "https://purl.imsglobal.org/spec/lti/claim/roles"
LTI_RESOURCE_LINK_CLAIM = "https://purl.imsglobal.org/spec/lti/claim/resource_link"
LTI_CUSTOM_CLAIM = "https://purl.imsglobal.org/spec/lti/claim/custom"
LTI_AGS_ENDPOINT_CLAIM = "https://purl.imsglobal.org/spec/lti-ags/claim/endpoint"
LTI_AGS_SCORE_SCOPE = "https://purl.imsglobal.org/spec/lti-ags/scope/score"
OAUTH_CLIENT_ASSERTION_TYPE = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"

_keypair_lock = Lock()
_cached_keypair = None  # tuple: (cache_key, private_key, kid, jwk_dict)

_state_lock = Lock()
_jwks_lock = Lock()
_jwks_cache = {}  # jwks_url -> {"fetched_at": float, "keys": list}


class LtiError(Exception):
    """Base error for LTI 1.3 flows."""


class LtiStateError(LtiError):
    """Raised when OIDC state is missing, expired, or replayed."""


class LtiTokenError(LtiError):
    """Raised when LTI id_token or nonce verification fails."""


class LtiPlatformNotFoundError(LtiError):
    """Raised when no active matching LTI platform registration exists."""


class LtiExamNotFoundError(LtiError):
    """Raised when the target exam_id does not exist."""


class LtiAttemptError(LtiError):
    """Raised when an exam attempt cannot be started/resumed for the user."""


def _get_config_value(key: str, default=None):
    if has_app_context():
        return current_app.config.get(key, default)
    return getattr(Config, key, default)


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _get_state_store():
    return proctoring_service.state_store


def clear_jwks_cache() -> None:
    """Clear the cached platform JWKS entries (useful in tests or key rotation)."""
    with _jwks_lock:
        _jwks_cache.clear()


def _reset_ephemeral_keypair() -> None:
    """Clear the cached tool keypair (primarily for tests)."""
    global _cached_keypair
    with _keypair_lock:
        _cached_keypair = None


def validate_http_url(url, field_name: str, required: bool = True):
    """Validate and normalize an http:// or https:// URL."""
    if url is None or (isinstance(url, str) and not url.strip()):
        if required:
            raise ValueError(f"{field_name} is required")
        return None
    if not isinstance(url, str):
        raise ValueError(f"{field_name} must be a string")
    cleaned = url.strip()
    if len(cleaned) > 2048:
        raise ValueError(f"{field_name} must not exceed 2048 characters")
    parsed = urllib.parse.urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"{field_name} must be a valid http:// or https:// URL")
    return cleaned


# =============================================================================
# Tool RS256 Keypair & Public JWKS (RFC 7517)
# =============================================================================


def _normalize_pem(raw_pem: str) -> str:
    text = raw_pem.strip()
    if "\\n" in text and "\n" not in text:
        text = text.replace("\\n", "\n")
    return text


def get_tool_private_key_and_kid():
    """
    Return (private_key, kid, public_jwk_dict) for the LTI 1.3 Tool.
    Loads Config.LTI_TOOL_PRIVATE_KEY_PEM if configured; otherwise caches an
    ephemeral 2048-bit RSA keypair for dev/testing.
    """
    global _cached_keypair
    raw_pem = _get_config_value("LTI_TOOL_PRIVATE_KEY_PEM")
    configured_kid = _get_config_value("LTI_TOOL_KEY_ID")
    norm_pem = _normalize_pem(raw_pem) if isinstance(raw_pem, str) and raw_pem.strip() else None
    cache_key = (norm_pem or "__ephemeral__", configured_kid or "")

    with _keypair_lock:
        if _cached_keypair is not None and _cached_keypair[0] == cache_key:
            return _cached_keypair[1], _cached_keypair[2], dict(_cached_keypair[3])

        if norm_pem is not None:
            private_key = serialization.load_pem_private_key(
                norm_pem.encode("utf-8"),
                password=None,
            )
            if not isinstance(private_key, rsa.RSAPrivateKey):
                raise ValueError("LTI_TOOL_PRIVATE_KEY_PEM must be an RSA private key")
        else:
            # Reuse existing ephemeral private key if only kid changed
            if _cached_keypair is not None and _cached_keypair[0][0] == "__ephemeral__":
                private_key = _cached_keypair[1]
            else:
                private_key = rsa.generate_private_key(
                    public_exponent=65537,
                    key_size=2048,
                )

        public_key = private_key.public_key()
        pub_der = public_key.public_bytes(
            encoding=serialization.Encoding.DER,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        kid = configured_kid or hashlib.sha256(pub_der).hexdigest()[:16]

        pub_numbers = public_key.public_numbers()
        n_bytes = pub_numbers.n.to_bytes((pub_numbers.n.bit_length() + 7) // 8, "big")
        e_bytes = pub_numbers.e.to_bytes((pub_numbers.e.bit_length() + 7) // 8, "big")
        jwk_dict = {
            "kty": "RSA",
            "use": "sig",
            "alg": "RS256",
            "kid": kid,
            "n": _b64url_encode(n_bytes),
            "e": _b64url_encode(e_bytes),
        }

        _cached_keypair = (cache_key, private_key, kid, jwk_dict)
        return private_key, kid, dict(jwk_dict)


def get_tool_jwks() -> dict:
    """Return the RFC 7517 public JWKS dictionary for GET /lti/jwks."""
    _, _, jwk_dict = get_tool_private_key_and_kid()
    return {"keys": [jwk_dict]}


# =============================================================================
# LTI Platform Registration & Queries
# =============================================================================


def _platform_row_to_dict(row) -> dict:
    return {
        "id": row[0],
        "name": row[1],
        "issuer": row[2],
        "client_id": row[3],
        "deployment_id": row[4],
        "auth_login_url": row[5],
        "auth_token_url": row[6],
        "jwks_url": row[7],
        "default_exam_id": row[8],
        "is_active": bool(row[9]),
        "created_at": row[10].isoformat() if row[10] else None,
    }


def create_lti_platform(
    name: str,
    issuer: str,
    client_id: str,
    deployment_id: str,
    auth_login_url: str,
    auth_token_url: str,
    jwks_url: str,
    default_exam_id=None,
    is_active: bool = True,
) -> dict:
    """Register an LTI 1.3 platform (Canvas, Moodle, Blackboard, etc.)."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("name is required")
    cleaned_name = name.strip()
    if len(cleaned_name) > 160:
        raise ValueError("name must not exceed 160 characters")

    if not isinstance(issuer, str) or not issuer.strip():
        raise ValueError("issuer is required")
    cleaned_issuer = issuer.strip()

    if not isinstance(client_id, str) or not client_id.strip():
        raise ValueError("client_id is required")
    cleaned_client_id = client_id.strip()

    if not isinstance(deployment_id, str) or not deployment_id.strip():
        raise ValueError("deployment_id is required")
    cleaned_deployment_id = deployment_id.strip()

    cleaned_login_url = validate_http_url(auth_login_url, "auth_login_url")
    cleaned_token_url = validate_http_url(auth_token_url, "auth_token_url")
    cleaned_jwks_url = validate_http_url(jwks_url, "jwks_url")

    cleaned_exam_id = None
    if default_exam_id is not None and str(default_exam_id).strip():
        cleaned_exam_id = str(default_exam_id).strip()
        if not exam_exists(cleaned_exam_id, require_active=False):
            raise ValueError(f"default_exam_id '{cleaned_exam_id}' does not exist")

    try:
        with db_cursor(commit=True) as cur:
            cur.execute(
                """
                INSERT INTO lti_platforms (
                    name, issuer, client_id, deployment_id,
                    auth_login_url, auth_token_url, jwks_url,
                    default_exam_id, is_active
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING
                    id, name, issuer, client_id, deployment_id,
                    auth_login_url, auth_token_url, jwks_url,
                    default_exam_id, is_active, created_at
                """,
                (
                    cleaned_name,
                    cleaned_issuer,
                    cleaned_client_id,
                    cleaned_deployment_id,
                    cleaned_login_url,
                    cleaned_token_url,
                    cleaned_jwks_url,
                    cleaned_exam_id,
                    bool(is_active),
                ),
            )
            row = cur.fetchone()
    except pg_errors.UniqueViolation as exc:
        raise ValueError(
            "An LTI platform with this (issuer, client_id, deployment_id) already exists"
        ) from exc

    return _platform_row_to_dict(row)


def list_lti_platforms() -> list:
    with db_cursor() as cur:
        cur.execute(
            """
            SELECT
                id, name, issuer, client_id, deployment_id,
                auth_login_url, auth_token_url, jwks_url,
                default_exam_id, is_active, created_at
            FROM lti_platforms
            ORDER BY created_at DESC, id DESC
            """
        )
        rows = cur.fetchall()
    return [_platform_row_to_dict(r) for r in rows]


def get_lti_platform_by_id(platform_id: int):
    with db_cursor() as cur:
        cur.execute(
            """
            SELECT
                id, name, issuer, client_id, deployment_id,
                auth_login_url, auth_token_url, jwks_url,
                default_exam_id, is_active, created_at
            FROM lti_platforms
            WHERE id = %s
            """,
            (int(platform_id),),
        )
        row = cur.fetchone()
    return _platform_row_to_dict(row) if row else None


def find_active_platform(issuer: str, client_id=None, deployment_id=None):
    """Look up an active registered LTI platform by issuer and optional client_id/deployment_id."""
    if not issuer:
        return None
    clauses = ["issuer = %s", "is_active = TRUE"]
    params = [issuer.strip()]

    if client_id is not None and str(client_id).strip():
        clauses.append("client_id = %s")
        params.append(str(client_id).strip())
    if deployment_id is not None and str(deployment_id).strip():
        clauses.append("deployment_id = %s")
        params.append(str(deployment_id).strip())

    with db_cursor() as cur:
        cur.execute(
            f"""
            SELECT
                id, name, issuer, client_id, deployment_id,
                auth_login_url, auth_token_url, jwks_url,
                default_exam_id, is_active, created_at
            FROM lti_platforms
            WHERE {" AND ".join(clauses)}
            ORDER BY id ASC
            LIMIT 1
            """,
            tuple(params),
        )
        row = cur.fetchone()
    return _platform_row_to_dict(row) if row else None


def delete_lti_platform(platform_id: int) -> bool:
    with db_cursor(commit=True) as cur:
        cur.execute(
            "DELETE FROM lti_platforms WHERE id = %s RETURNING id",
            (int(platform_id),),
        )
        return cur.fetchone() is not None


# =============================================================================
# Step 1: OIDC Login Initiation & Single-Use State/Nonce Store
# =============================================================================


def _create_oidc_state_and_nonce(platform: dict, target_link_uri: str, login_hint: str):
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    expires_at = time.time() + LTI_STATE_TTL_SECONDS
    store = _get_state_store()

    store.update_state(
        f"lti:state:{state}",
        {
            "platform_id": int(platform["id"]),
            "issuer": platform["issuer"],
            "client_id": platform["client_id"],
            "deployment_id": platform["deployment_id"],
            "nonce": nonce,
            "target_link_uri": target_link_uri,
            "login_hint": login_hint,
            "expires_at": expires_at,
        },
    )
    store.update_state(
        f"lti:nonce:{nonce}",
        {
            "state": state,
            "expires_at": expires_at,
        },
    )
    return state, nonce


def _consume_oidc_state(state: str) -> dict:
    if not isinstance(state, str) or not state.strip():
        raise LtiStateError("Missing LTI state parameter")
    cleaned = state.strip()
    key = f"lti:state:{cleaned}"
    store = _get_state_store()
    with _state_lock:
        data = store.get_state(key)
        store.clear_attempt(key)
    if not data or float(data.get("expires_at") or 0) < time.time():
        raise LtiStateError("Invalid, expired, or replayed LTI state")
    return data


def _consume_oidc_nonce(nonce: str, expected_nonce: str) -> None:
    if not isinstance(nonce, str) or not nonce.strip():
        raise LtiTokenError("ID token missing nonce claim")
    cleaned = nonce.strip()
    if not hmac.compare_digest(cleaned, str(expected_nonce)):
        raise LtiTokenError("ID token nonce does not match login state")

    key = f"lti:nonce:{cleaned}"
    store = _get_state_store()
    with _state_lock:
        data = store.get_state(key)
        store.clear_attempt(key)
    if not data or float(data.get("expires_at") or 0) < time.time():
        raise LtiTokenError("LTI nonce is expired or has already been used")


def initiate_oidc_login(
    iss: str,
    login_hint: str,
    target_link_uri: str,
    launch_redirect_uri: str,
    client_id=None,
    lti_deployment_id=None,
    lti_message_hint=None,
) -> dict:
    """Validate OIDC login request, store single-use state/nonce, and return auth redirect URL."""
    if not isinstance(iss, str) or not iss.strip():
        raise ValueError("iss is required")
    if not isinstance(login_hint, str) or not login_hint.strip():
        raise ValueError("login_hint is required")
    if not isinstance(target_link_uri, str) or not target_link_uri.strip():
        raise ValueError("target_link_uri is required")

    platform = find_active_platform(
        issuer=iss.strip(),
        client_id=client_id,
        deployment_id=lti_deployment_id,
    )
    if platform is None:
        raise LtiPlatformNotFoundError(
            "No active LTI 1.3 platform registration matches the provided issuer/client/deployment"
        )

    state, nonce = _create_oidc_state_and_nonce(
        platform=platform,
        target_link_uri=target_link_uri.strip(),
        login_hint=login_hint.strip(),
    )

    auth_params = {
        "scope": "openid",
        "response_type": "id_token",
        "response_mode": "form_post",
        "prompt": "none",
        "client_id": platform["client_id"],
        "redirect_uri": launch_redirect_uri,
        "login_hint": login_hint.strip(),
        "state": state,
        "nonce": nonce,
    }
    if lti_message_hint is not None and str(lti_message_hint).strip():
        auth_params["lti_message_hint"] = str(lti_message_hint).strip()

    parsed = urllib.parse.urlparse(platform["auth_login_url"])
    existing_query = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    merged_query = existing_query + list(auth_params.items())
    redirect_url = urllib.parse.urlunparse(
        parsed._replace(query=urllib.parse.urlencode(merged_query))
    )

    return {
        "redirect_url": redirect_url,
        "state": state,
        "nonce": nonce,
        "platform_id": platform["id"],
    }


# =============================================================================
# Step 2: Platform JWKS Fetch/Cache, RS256 Verification & Launch Callback
# =============================================================================


def fetch_platform_jwks(jwks_url: str, force_refresh: bool = False) -> list:
    """Fetch and cache the LMS platform's public JWKS keys."""
    now = time.time()
    if not force_refresh:
        with _jwks_lock:
            cached = _jwks_cache.get(jwks_url)
            if cached and (now - cached["fetched_at"]) < JWKS_CACHE_TTL_SECONDS:
                return list(cached["keys"])

    req = urllib.request.Request(
        jwks_url,
        method="GET",
        headers={"Accept": "application/json", "User-Agent": "SecureExam-LTI/1.3"},
    )
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_SECONDS) as resp:
            raw_body = resp.read().decode("utf-8")
        jwks_data = json.loads(raw_body)
    except Exception as exc:
        raise LtiTokenError(f"Failed to fetch platform JWKS: {exc}") from exc

    keys = jwks_data.get("keys") if isinstance(jwks_data, dict) else None
    if not isinstance(keys, list) or not keys:
        raise LtiTokenError("Platform JWKS response did not contain any keys")

    with _jwks_lock:
        _jwks_cache[jwks_url] = {"fetched_at": now, "keys": list(keys)}

    return list(keys)


def _match_rsa_jwk(keys: list, kid):
    rsa_keys = [k for k in keys if isinstance(k, dict) and k.get("kty") == "RSA"]
    if kid:
        for k in rsa_keys:
            if k.get("kid") == kid:
                return k
        return None
    if len(rsa_keys) == 1:
        return rsa_keys[0]
    return None


def _resolve_platform_public_key(jwks_url: str, unverified_header: dict):
    alg = unverified_header.get("alg")
    if alg != "RS256":
        raise LtiTokenError(f"Unsupported ID token algorithm: {alg!r}")

    kid = unverified_header.get("kid")
    keys = fetch_platform_jwks(jwks_url, force_refresh=False)
    matched = _match_rsa_jwk(keys, kid)
    if matched is None:
        keys = fetch_platform_jwks(jwks_url, force_refresh=True)
        matched = _match_rsa_jwk(keys, kid)

    if matched is None:
        raise LtiTokenError("No matching RSA signing key found in platform JWKS")

    try:
        return jwt.algorithms.RSAAlgorithm.from_jwk(json.dumps(matched))
    except Exception as exc:
        raise LtiTokenError(f"Invalid platform JWK: {exc}") from exc


def verify_lti_id_token(id_token: str, platform: dict, expected_nonce: str) -> dict:
    """Verify RS256 signature, issuer, audience, exp, single-use nonce, and LTI 1.3 claims."""
    if not isinstance(id_token, str) or not id_token.strip():
        raise LtiTokenError("Missing id_token")

    cleaned_token = id_token.strip()
    try:
        header = jwt.get_unverified_header(cleaned_token)
    except jwt.InvalidTokenError as exc:
        raise LtiTokenError(f"Malformed ID token header: {exc}") from exc

    public_key = _resolve_platform_public_key(platform["jwks_url"], header)

    try:
        claims = jwt.decode(
            cleaned_token,
            public_key,
            algorithms=["RS256"],
            issuer=platform["issuer"],
            audience=platform["client_id"],
            options={"require": ["exp", "sub", "iss", "aud", "nonce"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise LtiTokenError("LTI ID token has expired") from exc
    except jwt.InvalidIssuerError as exc:
        raise LtiTokenError("LTI ID token issuer mismatch") from exc
    except jwt.InvalidAudienceError as exc:
        raise LtiTokenError("LTI ID token audience mismatch") from exc
    except jwt.InvalidTokenError as exc:
        raise LtiTokenError(f"Invalid LTI ID token: {exc}") from exc

    if claims.get(LTI_MESSAGE_TYPE_CLAIM) != "LtiResourceLinkRequest":
        raise LtiTokenError("Unsupported or missing LTI message_type claim")
    if claims.get(LTI_VERSION_CLAIM) != "1.3.0":
        raise LtiTokenError("Unsupported or missing LTI version claim")
    if claims.get(LTI_DEPLOYMENT_ID_CLAIM) != platform["deployment_id"]:
        raise LtiTokenError("LTI deployment_id claim does not match platform configuration")

    _consume_oidc_nonce(claims.get("nonce"), expected_nonce)
    return claims


def map_lti_roles(roles) -> str:
    """Map LTI 1.3 role URIs/names to SecureExam roles ('admin' or 'student')."""
    if not isinstance(roles, list):
        return "student"
    for role in roles:
        role_text = str(role or "").lower()
        if "instructor" in role_text or "administrator" in role_text:
            return "admin"
    return "student"


def _synthesize_lti_email(platform_id: int, sub: str) -> str:
    safe_sub = re.sub(r"[^a-z0-9._-]", "_", str(sub).lower()).strip("_") or "user"
    digest = hashlib.sha256(str(sub).encode("utf-8")).hexdigest()[:8]
    return f"lti_{int(platform_id)}_{safe_sub[:40]}_{digest}@lti.local"


def complete_lti_launch(id_token: str, state: str) -> dict:
    """
    Validate state + RS256 id_token, provision/find local user, create/resume student
    attempt, persist lti_launches row, and mint a SecureExam session JWT.
    """
    state_data = _consume_oidc_state(state)
    platform = get_lti_platform_by_id(state_data["platform_id"])
    if not platform or not platform.get("is_active"):
        raise LtiPlatformNotFoundError("Registered LTI platform is missing or inactive")

    claims = verify_lti_id_token(id_token, platform, expected_nonce=state_data["nonce"])

    lms_roles = claims.get(LTI_ROLES_CLAIM)
    if not isinstance(lms_roles, list):
        lms_roles = [str(lms_roles)] if lms_roles else []
    mapped_role = map_lti_roles(lms_roles)

    lms_user_sub = str(claims["sub"]).strip()
    raw_email = claims.get("email")
    lms_user_email = (
        raw_email.strip().lower()
        if isinstance(raw_email, str) and raw_email.strip()
        else None
    )
    account_email = lms_user_email or _synthesize_lti_email(platform["id"], lms_user_sub)

    user = get_user_by_email(account_email)
    if user is None:
        # Random strong unguessable password hash for SSO-provisioned accounts
        sso_password_hash = hash_password(secrets.token_urlsafe(32))
        try:
            user = create_user(account_email, sso_password_hash, role=mapped_role)
        except pg_errors.UniqueViolation:
            user = get_user_by_email(account_email)
        if user is None:
            raise LtiAttemptError("Failed to provision local user account for LTI launch")

    effective_role = user["role"]

    custom_claims = claims.get(LTI_CUSTOM_CLAIM)
    custom_exam_id = (
        str(custom_claims.get("exam_id")).strip()
        if isinstance(custom_claims, dict) and custom_claims.get("exam_id")
        else None
    )
    exam_id = custom_exam_id or platform.get("default_exam_id") or "ai_exam_1"

    if not exam_exists(exam_id, require_active=False):
        raise LtiExamNotFoundError(f"Exam '{exam_id}' not found")

    attempt_id = None
    if effective_role == "student":
        record = create_attempt_guarded(
            user["email"],
            exam_id,
            account_id=user["id"],
        )
        if record.get("created"):
            attempt_id = record["id"]
        elif record.get("error") == "ACTIVE_ATTEMPT_EXISTS":
            attempt_id = record["attempt_id"]
        else:
            err_code = record.get("error")
            if err_code == "EXAM_LOCKED":
                raise LtiAttemptError(
                    "Your previous attempt was terminated. Contact an administrator."
                )
            raise LtiAttemptError("Maximum attempt limit reached for this exam.")

    resource_link = claims.get(LTI_RESOURCE_LINK_CLAIM)
    resource_link_id = (
        str(resource_link.get("id")).strip()
        if isinstance(resource_link, dict) and resource_link.get("id")
        else None
    )

    ags_claim = claims.get(LTI_AGS_ENDPOINT_CLAIM)
    ags_lineitem_url = (
        str(ags_claim.get("lineitem")).strip()
        if isinstance(ags_claim, dict) and ags_claim.get("lineitem")
        else None
    )
    ags_scope = (
        list(ags_claim.get("scope"))
        if isinstance(ags_claim, dict) and isinstance(ags_claim.get("scope"), list)
        else []
    )
    grade_sync_status = (
        "pending" if (ags_lineitem_url and attempt_id is not None) else "not_applicable"
    )

    with db_cursor(commit=True) as cur:
        cur.execute(
            """
            INSERT INTO lti_launches (
                platform_id, attempt_id, lms_user_sub, lms_user_email,
                lms_roles, resource_link_id, ags_lineitem_url, ags_scope,
                grade_sync_status
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id
            """,
            (
                platform["id"],
                attempt_id,
                lms_user_sub,
                lms_user_email,
                json.dumps(lms_roles),
                resource_link_id,
                ags_lineitem_url,
                json.dumps(ags_scope),
                grade_sync_status,
            ),
        )
        launch_id = cur.fetchone()[0]

    jwt_token = create_access_token(user["id"], user["email"], effective_role)

    return {
        "token": jwt_token,
        "attempt_id": attempt_id,
        "exam_id": exam_id,
        "role": effective_role,
        "email": user["email"],
        "launch_id": launch_id,
    }


def build_frontend_callback_url(launch_result: dict) -> str:
    """Build <FRONTEND_BASE_URL>/lti/callback#token=...&attempt_id=...&exam_id=...&role=...&email=..."""
    base = (_get_config_value("FRONTEND_BASE_URL", "http://localhost:5173") or "").strip().rstrip("/")
    if not base:
        base = "http://localhost:5173"

    params = {
        "token": launch_result["token"],
        "exam_id": launch_result["exam_id"],
        "role": launch_result["role"],
        "email": launch_result["email"],
    }
    if launch_result.get("attempt_id") is not None:
        params["attempt_id"] = str(launch_result["attempt_id"])

    return f"{base}/lti/callback#{urllib.parse.urlencode(params)}"


# =============================================================================
# Step 3: Assignment & Grade Services (AGS) Passback & Admin Launch Inspection
# =============================================================================


def _build_scores_url(lineitem_url: str) -> str:
    parsed = urllib.parse.urlparse(lineitem_url.strip())
    path = parsed.path.rstrip("/")
    if not path.endswith("/scores"):
        path = f"{path}/scores"
    return urllib.parse.urlunparse(parsed._replace(path=path))


def _update_launch_grade_status(launch_id: int, status: str, error_message=None) -> None:
    try:
        with db_cursor(commit=True) as cur:
            if status == "synced":
                cur.execute(
                    """
                    UPDATE lti_launches
                    SET grade_sync_status = 'synced',
                        grade_sync_error = NULL,
                        grade_synced_at = NOW()
                    WHERE id = %s
                    """,
                    (launch_id,),
                )
            else:
                cur.execute(
                    """
                    UPDATE lti_launches
                    SET grade_sync_status = 'failed',
                        grade_sync_error = %s
                    WHERE id = %s
                    """,
                    (str(error_message or "Grade sync failed")[:500], launch_id),
                )
    except Exception as exc:
        logger.warning("Failed to update lti_launches row %s: %s", launch_id, exc)


def sync_lti_grade(
    attempt_id: int,
    score_given,
    score_maximum,
    proctoring_status: str,
    grading_status: str = "graded",
    launch_id=None,
):
    """
    Send an LTI 1.3 AGS score passback for an attempt (or specific launch_id).
    Updates grade_sync_status cleanly and NEVER raises into exam/admin routes.
    """
    resolved_launch_id = None
    try:
        if not _get_config_value("DATABASE_URL"):
            return None

        with db_cursor() as cur:
            if launch_id is not None:
                cur.execute(
                    """
                    SELECT
                        l.id, l.attempt_id, l.lms_user_sub, l.ags_lineitem_url,
                        p.client_id, p.auth_token_url
                    FROM lti_launches l
                    JOIN lti_platforms p ON p.id = l.platform_id
                    WHERE l.id = %s
                    """,
                    (int(launch_id),),
                )
            else:
                cur.execute(
                    """
                    SELECT
                        l.id, l.attempt_id, l.lms_user_sub, l.ags_lineitem_url,
                        p.client_id, p.auth_token_url
                    FROM lti_launches l
                    JOIN lti_platforms p ON p.id = l.platform_id
                    WHERE l.attempt_id = %s
                      AND l.ags_lineitem_url IS NOT NULL
                      AND l.ags_lineitem_url <> ''
                    ORDER BY l.created_at DESC, l.id DESC
                    LIMIT 1
                    """,
                    (int(attempt_id),),
                )
            row = cur.fetchone()

        if not row:
            return None

        resolved_launch_id, row_attempt_id, lms_user_sub, ags_lineitem_url, client_id, auth_token_url = row
        if not ags_lineitem_url:
            return None

        private_key, kid, _ = get_tool_private_key_and_kid()
        now = int(time.time())
        assertion_claims = {
            "iss": client_id,
            "sub": client_id,
            "aud": auth_token_url,
            "jti": str(uuid.uuid4()),
            "iat": now,
            "exp": now + 300,
        }
        client_assertion = jwt.encode(
            assertion_claims,
            private_key,
            algorithm="RS256",
            headers={"kid": kid},
        )
        if isinstance(client_assertion, bytes):
            client_assertion = client_assertion.decode("utf-8")

        token_form = urllib.parse.urlencode({
            "grant_type": "client_credentials",
            "client_assertion_type": OAUTH_CLIENT_ASSERTION_TYPE,
            "client_assertion": client_assertion,
            "scope": LTI_AGS_SCORE_SCOPE,
        }).encode("utf-8")

        token_req = urllib.request.Request(
            auth_token_url,
            data=token_form,
            method="POST",
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json",
                "User-Agent": "SecureExam-LTI/1.3",
            },
        )
        with urllib.request.urlopen(token_req, timeout=HTTP_TIMEOUT_SECONDS) as token_resp:
            token_data = json.loads(token_resp.read().decode("utf-8"))

        access_token = token_data.get("access_token") if isinstance(token_data, dict) else None
        if not isinstance(access_token, str) or not access_token.strip():
            raise RuntimeError("OAuth2 token endpoint response did not include access_token")

        grading_progress = (
            "PendingManual" if grading_status == "pending_review" else "FullyGraded"
        )
        score_payload = {
            "userId": lms_user_sub,
            "scoreGiven": float(score_given if score_given is not None else 0.0),
            "scoreMaximum": float(score_maximum if score_maximum is not None else 0.0),
            "activityProgress": "Completed",
            "gradingProgress": grading_progress,
            "comment": f"SecureExam proctoring status: {proctoring_status}",
            "timestamp": datetime.now(UTC).isoformat(),
        }
        scores_url = _build_scores_url(ags_lineitem_url)
        score_req = urllib.request.Request(
            scores_url,
            data=json.dumps(score_payload).encode("utf-8"),
            method="POST",
            headers={
                "Authorization": f"Bearer {access_token.strip()}",
                "Content-Type": "application/vnd.ims.lis.v1.score+json",
                "User-Agent": "SecureExam-LTI/1.3",
            },
        )
        with urllib.request.urlopen(score_req, timeout=HTTP_TIMEOUT_SECONDS) as score_resp:
            status_code = getattr(score_resp, "status", None) or score_resp.getcode()
            if not (200 <= int(status_code) < 300):
                raise RuntimeError(f"AGS score passback returned HTTP {status_code}")

        _update_launch_grade_status(resolved_launch_id, "synced")
        return {
            "launch_id": resolved_launch_id,
            "attempt_id": row_attempt_id,
            "status": "synced",
            "error": None,
        }
    except urllib.error.HTTPError as exc:
        err_msg = f"HTTP {getattr(exc, 'code', 'error')}: {exc.reason}"
        if resolved_launch_id is not None:
            _update_launch_grade_status(resolved_launch_id, "failed", err_msg)
        logger.warning("LTI AGS grade sync failed for attempt %s: %s", attempt_id, err_msg)
        return {
            "launch_id": resolved_launch_id,
            "attempt_id": attempt_id,
            "status": "failed",
            "error": err_msg,
        }
    except Exception as exc:
        err_msg = str(exc) or exc.__class__.__name__
        if resolved_launch_id is not None:
            _update_launch_grade_status(resolved_launch_id, "failed", err_msg)
        logger.warning("LTI AGS grade sync failed for attempt %s: %s", attempt_id, err_msg)
        return {
            "launch_id": resolved_launch_id,
            "attempt_id": attempt_id,
            "status": "failed",
            "error": err_msg,
        }


def list_lti_launches(limit: int = 50) -> list:
    safe_limit = max(1, min(int(limit or 50), 200))
    with db_cursor() as cur:
        cur.execute(
            """
            SELECT
                l.id,
                l.platform_id,
                p.name AS platform_name,
                p.issuer,
                l.attempt_id,
                ea.exam_id,
                ea.status AS attempt_status,
                ea.cheating_score,
                l.lms_user_sub,
                l.lms_user_email,
                l.lms_roles,
                l.resource_link_id,
                l.ags_lineitem_url,
                l.ags_scope,
                l.grade_sync_status,
                l.grade_sync_error,
                l.grade_synced_at,
                l.created_at,
                s.earned_points,
                s.max_points,
                s.score,
                s.total_questions,
                s.grading_status
            FROM lti_launches l
            JOIN lti_platforms p ON p.id = l.platform_id
            LEFT JOIN exam_attempts ea ON ea.id = l.attempt_id
            LEFT JOIN submissions s ON s.attempt_id = l.attempt_id
            ORDER BY l.created_at DESC, l.id DESC
            LIMIT %s
            """,
            (safe_limit,),
        )
        rows = cur.fetchall()

    launches = []
    for r in rows:
        roles_val = r[10]
        if isinstance(roles_val, str):
            try:
                roles_val = json.loads(roles_val)
            except (ValueError, TypeError):
                roles_val = []
        scope_val = r[13]
        if isinstance(scope_val, str):
            try:
                scope_val = json.loads(scope_val)
            except (ValueError, TypeError):
                scope_val = []

        launches.append({
            "id": r[0],
            "platform_id": r[1],
            "platform_name": r[2],
            "issuer": r[3],
            "attempt_id": r[4],
            "exam_id": r[5],
            "attempt_status": r[6],
            "cheating_score": r[7],
            "lms_user_sub": r[8],
            "lms_user_email": r[9],
            "lms_roles": roles_val if isinstance(roles_val, list) else [],
            "resource_link_id": r[11],
            "ags_lineitem_url": r[12],
            "ags_scope": scope_val if isinstance(scope_val, list) else [],
            "grade_sync_status": r[14],
            "grade_sync_error": r[15],
            "grade_synced_at": r[16].isoformat() if r[16] else None,
            "created_at": r[17].isoformat() if r[17] else None,
            "earned_points": (
                float(r[18]) if r[18] is not None else (float(r[20]) if r[20] is not None else None)
            ),
            "max_points": (
                float(r[19]) if r[19] is not None else (float(r[21]) if r[21] is not None else None)
            ),
            "grading_status": r[22],
        })
    return launches


def get_lti_launch_for_sync(launch_id: int):
    with db_cursor() as cur:
        cur.execute(
            """
            SELECT
                l.id,
                l.attempt_id,
                l.ags_lineitem_url,
                ea.status AS attempt_status,
                s.earned_points,
                s.max_points,
                s.score,
                s.total_questions,
                s.grading_status
            FROM lti_launches l
            LEFT JOIN exam_attempts ea ON ea.id = l.attempt_id
            LEFT JOIN submissions s ON s.attempt_id = l.attempt_id
            WHERE l.id = %s
            """,
            (int(launch_id),),
        )
        row = cur.fetchone()
    if not row:
        return None
    return {
        "id": row[0],
        "attempt_id": row[1],
        "ags_lineitem_url": row[2],
        "attempt_status": row[3] or "COMPLETED",
        "score_given": (
            float(row[4]) if row[4] is not None else (float(row[6]) if row[6] is not None else None)
        ),
        "score_maximum": (
            float(row[5]) if row[5] is not None else (float(row[7]) if row[7] is not None else None)
        ),
        "grading_status": row[8] or "graded",
        "has_submission": row[6] is not None or row[4] is not None,
    }
