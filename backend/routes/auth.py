import os
import time

from flask import Blueprint, current_app, g, jsonify, request
from psycopg2 import errors as pg_errors

from config import Config
from db.users import create_user, ensure_demo_users, get_user_by_email, get_user_by_id
from routes import api_error
from schemas import parse_login, parse_register
from services.auth_service import (
    create_access_token,
    hash_password,
    require_auth,
    revoke_token,
    verify_password,
)
from services.demo_service import (
    ensure_demo_showcase_data,
    is_demo_mode_enabled,
    reset_student_demo_locks,
)
from services.partner_service import create_shared_report_token
from services.rate_limiter import rate_limit

auth_bp = Blueprint("auth", __name__)


@auth_bp.route("/auth/register", methods=["POST"])
@rate_limit(limit=10, window_seconds=60, scope="auth_register")
def register():
    payload = parse_register(request.get_json(silent=True))

    if get_user_by_email(payload.email):
        return api_error(409, "CONFLICT", "An account with this email already exists")

    try:
        user = create_user(payload.email, hash_password(payload.password), role="student")
    except pg_errors.UniqueViolation:
        return api_error(409, "CONFLICT", "An account with this email already exists")

    token = create_access_token(user["id"], user["email"], user["role"])
    return jsonify({
        "token": token,
        "user": {"id": user["id"], "email": user["email"], "role": user["role"]},
    }), 201


@auth_bp.route("/auth/login", methods=["POST"])
@rate_limit(limit=15, window_seconds=60, scope="auth_login")
def login():
    payload = parse_login(request.get_json(silent=True))
    user = get_user_by_email(payload.email)

    if not user or not verify_password(payload.password, user["password_hash"]):
        return api_error(401, "UNAUTHORIZED", "Invalid email or password")

    token = create_access_token(user["id"], user["email"], user["role"])
    return jsonify({
        "token": token,
        "user": {"id": user["id"], "email": user["email"], "role": user["role"]},
    })


@auth_bp.route("/auth/demo-login", methods=["POST"])
@rate_limit(limit=30, window_seconds=60, scope="auth_demo_login")
def demo_login():
    if not is_demo_mode_enabled():
        return api_error(403, "DEMO_MODE_DISABLED", "Demo mode is disabled on this server.")

    raw_body = request.get_json(silent=True)
    if raw_body is None:
        raw_body = {}
    if not isinstance(raw_body, dict):
        return api_error(400, "BAD_REQUEST", "Request body must be a JSON object")

    role = str(raw_body.get("role") or "student").strip().lower()
    if role not in ("student", "admin"):
        return api_error(400, "BAD_REQUEST", "role must be 'student' or 'admin'")

    ensure_demo_showcase_data()

    if role == "admin":
        demo_email = os.environ.get("DEMO_ADMIN_EMAIL", "admin@example.com").strip().lower()
    else:
        demo_email = os.environ.get("DEMO_STUDENT_EMAIL", "student@example.com").strip().lower()

    user = get_user_by_email(demo_email)
    if not user:
        ensure_demo_users()
        user = get_user_by_email(demo_email)
    if not user:
        return api_error(503, "SERVICE_UNAVAILABLE", "Demo account is currently unavailable.")

    if role == "student":
        reset_student_demo_locks(user["email"])

    expiry_minutes = int(current_app.config.get("JWT_EXPIRY_MINUTES", Config.JWT_EXPIRY_MINUTES))
    token = create_access_token(user["id"], user["email"], user["role"])
    return jsonify({
        "token": token,
        "access_token": token,
        "token_type": "Bearer",
        "expires_in": expiry_minutes * 60,
        "user": {"id": user["id"], "email": user["email"], "role": user["role"]},
        "demo_mode": True,
    })


@auth_bp.route("/public/demo-report-token", methods=["GET"])
@rate_limit(limit=30, window_seconds=60, scope="public_demo_report_token")
def public_demo_report_token():
    if not is_demo_mode_enabled():
        return api_error(403, "DEMO_MODE_DISABLED", "Demo mode is disabled on this server.")

    flagged_attempt_id = ensure_demo_showcase_data()
    if flagged_attempt_id is None:
        return api_error(503, "SERVICE_UNAVAILABLE", "Demo audit report is currently unavailable.")

    token = create_shared_report_token(attempt_id=flagged_attempt_id, partner_id=None)
    resp = jsonify({
        "token": token,
        "attempt_id": flagged_attempt_id,
        "report_path": f"/report/{token}",
    })
    resp.headers["Cache-Control"] = "no-store"
    return resp


@auth_bp.route("/auth/logout", methods=["POST"])
@require_auth
@rate_limit(limit=30, window_seconds=60, scope="auth_logout")
def logout():
    claims = getattr(g, "token_claims", None) or {}
    jti = claims.get("jti")
    if jti:
        revoke_token(jti, exp=claims.get("exp"))
    return jsonify({"status": "logged_out"})


@auth_bp.route("/auth/refresh", methods=["POST"])
@require_auth
@rate_limit(limit=20, window_seconds=60, scope="auth_refresh")
def refresh():
    user = g.current_user
    claims = getattr(g, "token_claims", None) or {}
    user_id, email, role = user["id"], user["email"], user["role"]

    now = int(time.time())
    raw_auth_time = user.get("auth_time", claims.get("auth_time", claims.get("iat")))
    try:
        auth_time = (
            int(raw_auth_time)
            if raw_auth_time is not None and not isinstance(raw_auth_time, bool)
            else now
        )
    except (TypeError, ValueError):
        auth_time = now

    max_session_hours = int(current_app.config.get("JWT_MAX_SESSION_HOURS", Config.JWT_MAX_SESSION_HOURS))
    if max_session_hours > 0 and (now - auth_time) >= max_session_hours * 3600:
        return api_error(401, "UNAUTHORIZED", "Session exceeded maximum lifetime. Please sign in again.")

    if current_app.config.get("DATABASE_URL"):
        try:
            db_user = get_user_by_id(user_id)
        except (ValueError, TypeError):
            db_user = None
        if not db_user:
            return api_error(401, "UNAUTHORIZED", "User account is no longer active")
        user_id, email, role = db_user["id"], db_user["email"], db_user["role"]

    token = create_access_token(user_id, email, role, auth_time=auth_time)
    return jsonify({
        "token": token,
        "user": {"id": user_id, "email": email, "role": role},
    })


@auth_bp.route("/auth/me", methods=["GET"])
@require_auth
def me():
    return jsonify({"user": g.current_user})
