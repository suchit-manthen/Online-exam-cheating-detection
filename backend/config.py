import logging
import os
import secrets
from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))

logger = logging.getLogger(__name__)


def _parse_bool(value, default=False):
    if value is None or str(value).strip() == "":
        return default
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _parse_int(value, default):
    if value is None or str(value).strip() == "":
        return default
    try:
        return int(value)
    except ValueError:
        logger.warning("Invalid integer config value %r; falling back to %s", value, default)
        return default


def _normalize_database_url(url):
    if not url:
        return None
    cleaned = url.strip()
    if cleaned.startswith("postgres://"):
        cleaned = "postgresql://" + cleaned[len("postgres://"):]
    return cleaned


def _parse_origins(value):
    defaults = ["http://localhost:5173", "http://127.0.0.1:5173"]
    if not value:
        return defaults
    origins = [origin.strip().rstrip("/") for origin in value.split(",") if origin.strip()]
    return origins if origins else defaults


def _is_production():
    env = (os.environ.get("ENVIRONMENT") or os.environ.get("FLASK_ENV") or "").strip().lower()
    return env == "production" or _parse_bool(os.environ.get("RENDER"), default=False)


def _resolve_jwt_secret(is_prod):
    env_secret = os.environ.get("JWT_SECRET_KEY")
    if env_secret and len(env_secret.strip()) >= 16:
        return env_secret.strip()
    if is_prod:
        logger.error(
            "JWT_SECRET_KEY is missing or shorter than 16 characters in production! "
            "Set a strong 32+ character JWT_SECRET_KEY in Render environment variables."
        )
    elif env_secret:
        logger.warning("JWT_SECRET_KEY is too short (<16 chars); generating an ephemeral secret.")
    else:
        logger.warning(
            "JWT_SECRET_KEY is not set; using an ephemeral secret "
            "(set it in backend/.env for persistent sessions)."
        )
    return secrets.token_hex(32)


IS_PRODUCTION = _is_production()


class Config:
    ENVIRONMENT = "production" if IS_PRODUCTION else "development"
    IS_PRODUCTION = IS_PRODUCTION

    DATABASE_URL = _normalize_database_url(os.environ.get("DATABASE_URL"))
    DEBUG = _parse_bool(os.environ.get("FLASK_DEBUG"), default=False)
    LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO").upper()

    MAX_CONTENT_LENGTH_MB = _parse_int(os.environ.get("MAX_CONTENT_LENGTH_MB"), 5)
    MAX_CONTENT_LENGTH = MAX_CONTENT_LENGTH_MB * 1024 * 1024

    CORS_ORIGINS = _parse_origins(os.environ.get("CORS_ORIGINS"))
    TRUST_PROXY_COUNT = _parse_int(os.environ.get("TRUST_PROXY_COUNT"), 1 if IS_PRODUCTION else 0)

    DB_POOL_MIN = _parse_int(os.environ.get("DB_POOL_MIN"), 1)
    DB_POOL_MAX = _parse_int(os.environ.get("DB_POOL_MAX"), 20)
    AUTO_INIT_SCHEMA = _parse_bool(os.environ.get("AUTO_INIT_SCHEMA"), default=True)

    # Auth / JWT
    JWT_SECRET_KEY = _resolve_jwt_secret(IS_PRODUCTION)
    JWT_EXPIRY_MINUTES = _parse_int(os.environ.get("JWT_EXPIRY_MINUTES"), 120)
    # Only seed default demo accounts automatically outside production unless explicitly enabled
    SEED_DEMO_USERS = _parse_bool(os.environ.get("SEED_DEMO_USERS"), default=not IS_PRODUCTION)

    # Proctoring & attempt thresholds
    TERMINATION_SCORE_THRESHOLD = _parse_int(os.environ.get("TERMINATION_SCORE_THRESHOLD"), 15)
    ABANDONED_TIMEOUT_MINUTES = _parse_int(os.environ.get("ABANDONED_TIMEOUT_MINUTES"), 5)

    # Optional ML feature toggles (allows running on memory-constrained Render tiers)
    ENABLE_FACE_ANALYSIS = _parse_bool(os.environ.get("ENABLE_FACE_ANALYSIS"), default=True)
    ENABLE_PHONE_DETECTION = _parse_bool(os.environ.get("ENABLE_PHONE_DETECTION"), default=True)
    ENABLE_FACE_IDENTITY = _parse_bool(os.environ.get("ENABLE_FACE_IDENTITY"), default=True)

    # StateStore TTL / bounds
    STATE_TTL_SECONDS = _parse_int(os.environ.get("STATE_TTL_SECONDS"), 5400)
    MAX_TRACKED_ATTEMPTS = _parse_int(os.environ.get("MAX_TRACKED_ATTEMPTS"), 1000)

    # Optional future Redis URL (unused until migrating to RedisStateStore)
    REDIS_URL = os.environ.get("REDIS_URL")


# Backwards-compatible module-level export
DATABASE_URL = Config.DATABASE_URL
