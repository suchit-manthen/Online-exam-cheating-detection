import logging
import os
import uuid
import warnings

from flask import Flask, g, jsonify, request
from flask_cors import CORS
from werkzeug.middleware.proxy_fix import ProxyFix

from config import Config
from db.connection import check_db_health, init_db_pool
from db.migrate import init_db_schema
from db.users import ensure_demo_users
from routes.admin import admin_bp
from routes.auth import auth_bp
from routes.exam import exam_bp
from routes.face_auth import bp as face_auth_bp
from routes.frontend_events import frontend_bp
from routes.lti import lti_bp
from routes.partner import partner_bp
from routes.proctoring import proctoring_bp
from routes.tenant import tenant_bp
from schemas import ValidationError
from services.demo_service import ensure_demo_showcase_data
from services.proctoring_service import get_ml_capabilities, get_store_stats

warnings.simplefilter("ignore", FutureWarning)


def _configure_logging(level_name):
    logging.basicConfig(
        level=getattr(logging, level_name, logging.INFO),
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )


def _error_response(status_code, code, message):
    return jsonify({
        "error": {
            "code": code,
            "message": message,
            "request_id": getattr(g, "request_id", None),
        }
    }), status_code


def _register_error_handlers(app):
    logger = logging.getLogger(__name__)

    @app.errorhandler(ValidationError)
    def handle_validation_error(exc):
        return _error_response(400, "BAD_REQUEST", str(exc))

    @app.errorhandler(400)
    def handle_bad_request(exc):
        return _error_response(400, "BAD_REQUEST", "Invalid request")

    @app.errorhandler(401)
    def handle_unauthorized(exc):
        return _error_response(401, "UNAUTHORIZED", "Authentication required")

    @app.errorhandler(403)
    def handle_forbidden(exc):
        return _error_response(403, "FORBIDDEN", "Access denied")

    @app.errorhandler(404)
    def handle_not_found(exc):
        return _error_response(404, "NOT_FOUND", "Resource not found")

    @app.errorhandler(405)
    def handle_method_not_allowed(exc):
        return _error_response(405, "METHOD_NOT_ALLOWED", "HTTP method not allowed for this endpoint")

    @app.errorhandler(413)
    def handle_payload_too_large(exc):
        return _error_response(413, "PAYLOAD_TOO_LARGE", "Request payload exceeds limit")

    @app.errorhandler(429)
    def handle_rate_limited(exc):
        return _error_response(429, "RATE_LIMITED", "Too many requests")

    @app.errorhandler(Exception)
    def handle_unexpected_error(exc):
        logger.exception("Unhandled error on %s %s", request.method, request.path)
        return _error_response(500, "INTERNAL_ERROR", "An unexpected server error occurred")


def create_app(config_class=Config):
    app = Flask(__name__)
    app.config.from_object(config_class)

    _configure_logging(app.config["LOG_LEVEL"])
    logger = logging.getLogger(__name__)

    trust_proxies = app.config.get("TRUST_PROXY_COUNT", 0)
    if trust_proxies > 0:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=trust_proxies, x_proto=trust_proxies, x_host=trust_proxies)

    CORS(
        app,
        resources={
            r"/*": {
                "origins": app.config["CORS_ORIGINS"],
                "methods": ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
                "allow_headers": ["Content-Type", "Authorization", "X-Request-ID", "X-Partner-API-Key"],
                "expose_headers": ["X-Request-ID", "Retry-After", "X-Total-Count"],
                "max_age": 600,
            }
        },
    )

    @app.before_request
    def attach_request_id():
        g.request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:12]

    @app.after_request
    def add_security_and_trace_headers(response):
        response.headers["X-Request-ID"] = getattr(g, "request_id", "")
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"

        if app.config.get("IS_PRODUCTION"):
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"

        if request.path.startswith(("/auth", "/admin", "/exams", "/start-exam", "/end-exam", "/attempts", "/api/v1/partner", "/lti/login", "/lti/launch")):
            response.headers["Cache-Control"] = "no-store"

        return response

    _register_error_handlers(app)

    if app.config.get("DATABASE_URL"):
        init_db_pool(
            database_url=app.config["DATABASE_URL"],
            minconn=app.config["DB_POOL_MIN"],
            maxconn=app.config["DB_POOL_MAX"],
        )
        if app.config.get("AUTO_INIT_SCHEMA"):
            try:
                init_db_schema()
            except Exception as exc:
                logger.error("Automatic database schema initialization failed: %s", exc)
        if app.config.get("SEED_DEMO_USERS"):
            ensure_demo_users()
        if app.config.get("ENABLE_DEMO_MODE"):
            try:
                ensure_demo_showcase_data()
            except Exception as exc:
                logger.warning("Automatic demo showcase seeding skipped: %s", exc)

    @app.route("/", methods=["GET"])
    def index():
        return jsonify({
            "service": "SecureExam Proctoring API",
            "status": "ok",
            "environment": app.config.get("ENVIRONMENT", "development"),
            "health": "/health",
            "ready": "/ready",
        })

    @app.route("/health", methods=["GET"])
    def health():
        return jsonify({
            "status": "ok",
            "service": "secureexam-api",
            "environment": app.config.get("ENVIRONMENT", "development"),
            "state_store": get_store_stats(),
            "capabilities": get_ml_capabilities(),
        })

    @app.route("/ready", methods=["GET"])
    def ready():
        if check_db_health():
            return jsonify({"status": "ready", "database": "up"})
        return jsonify({"status": "not_ready", "database": "down"}), 503

    app.register_blueprint(auth_bp)
    app.register_blueprint(exam_bp)
    app.register_blueprint(proctoring_bp)
    app.register_blueprint(frontend_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(face_auth_bp)
    app.register_blueprint(partner_bp)
    app.register_blueprint(lti_bp)
    app.register_blueprint(tenant_bp)

    return app


app = None if os.environ.get("SKIP_APP_FACTORY_ON_IMPORT") == "1" else create_app()

if __name__ == "__main__":
    if app is None:
        app = create_app()
    port = int(os.environ.get("PORT", "5000"))
    host = os.environ.get("HOST", "0.0.0.0" if os.environ.get("PORT") else "127.0.0.1")
    app.run(host=host, port=port, debug=app.config["DEBUG"])
