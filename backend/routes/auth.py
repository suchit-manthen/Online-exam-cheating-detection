from flask import Blueprint, g, jsonify, request
from psycopg2 import errors as pg_errors

from db.users import create_user, get_user_by_email
from routes import api_error
from schemas import parse_login, parse_register
from services.auth_service import (
    create_access_token,
    hash_password,
    require_auth,
    verify_password,
)
from services.rate_limiter import rate_limit

auth_bp = Blueprint("auth", __name__, url_prefix="/auth")


@auth_bp.route("/register", methods=["POST"])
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


@auth_bp.route("/login", methods=["POST"])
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


@auth_bp.route("/me", methods=["GET"])
@require_auth
def me():
    return jsonify({"user": g.current_user})
