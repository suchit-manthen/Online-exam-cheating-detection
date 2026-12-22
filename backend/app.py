import logging
import uuid
import warnings

warnings.simplefilter("ignore", FutureWarning)

from flask import Flask, g, jsonify, request
from flask_cors import CORS

from config import Config
from db.connection import check_db_health, init_db_pool
from db.users import ensure_demo_users
from routes.admin import admin_bp
from routes.auth import auth_bp
from routes.exam import exam_bp
from routes.face_auth import bp as face_auth_bp
from routes.frontend_events import frontend_bp
from routes.proctoring import proctoring_bp
from schemas import ValidationError
from services.proctoring_service import get_store_stats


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
    CORS(app, resources={r"/*": {"origins": app.config["CORS_ORIGINS"]}})

    @app.before_request
    def attach_request_id():
        g.request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:12]

    @app.after_request
    def add_request_id_header(response):
        response.headers["X-Request-ID"] = getattr(g, "request_id", "")
        return response

    _register_error_handlers(app)

    if app.config.get("DATABASE_URL"):
        init_db_pool(
            database_url=app.config["DATABASE_URL"],
            minconn=app.config["DB_POOL_MIN"],
            maxconn=app.config["DB_POOL_MAX"],
        )
        if app.config.get("SEED_DEMO_USERS"):
            ensure_demo_users()

    @app.route("/health", methods=["GET"])
    def health():
        return jsonify({"status": "ok", "state_store": get_store_stats()})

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

    return app


app = create_app()

if __name__ == "__main__":
    app.run(debug=app.config["DEBUG"])
