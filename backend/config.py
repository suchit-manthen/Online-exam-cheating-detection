import logging
import os
import secrets
from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))

logger = logging.getLogger(__name__)


def _parse_bool(value, default=False):
    if value is None:
        return default
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _parse_origins(value):
    if not value:
        return ["http://localhost:5173", "http://127.0.0.1:5173"]
    origins = [origin.strip() for origin in value.split(",") if origin.strip()]
    return origins if origins else ["http://localhost:5173", "http://127.0.0.1:5173"]


def _resolve_jwt_secret():
    env_secret = os.environ.get("JWT_SECRET_KEY")
    if env_secret and len(env_secret.strip()) >= 16:
        return env_secret.strip()
    if env_secret:
        logger.warning("JWT_SECRET_KEY is too short (<16 chars); generating an ephemeral secret.")
    else:
        logger.warning("JWT_SECRET_KEY is not set; using an ephemeral secret (set it in backend/.env for persistent sessions).")
    return secrets.token_hex(32)


class Config:
    DATABASE_URL = os.environ.get("DATABASE_URL")
    DEBUG = _parse_bool(os.environ.get("FLASK_DEBUG"), default=False)
    LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO").upper()

    MAX_CONTENT_LENGTH_MB = int(os.environ.get("MAX_CONTENT_LENGTH_MB", "5"))
    MAX_CONTENT_LENGTH = MAX_CONTENT_LENGTH_MB * 1024 * 1024

    CORS_ORIGINS = _parse_origins(os.environ.get("CORS_ORIGINS"))

    DB_POOL_MIN = int(os.environ.get("DB_POOL_MIN", "1"))
    DB_POOL_MAX = int(os.environ.get("DB_POOL_MAX", "20"))

    # Auth / JWT (Phase 3)
    JWT_SECRET_KEY = _resolve_jwt_secret()
    JWT_EXPIRY_MINUTES = int(os.environ.get("JWT_EXPIRY_MINUTES", "120"))
    SEED_DEMO_USERS = _parse_bool(os.environ.get("SEED_DEMO_USERS"), default=True)

    # Proctoring & attempt thresholds
    TERMINATION_SCORE_THRESHOLD = int(os.environ.get("TERMINATION_SCORE_THRESHOLD", "15"))
    ABANDONED_TIMEOUT_MINUTES = int(os.environ.get("ABANDONED_TIMEOUT_MINUTES", "5"))

    # StateStore TTL / bounds (Phase 4)
    STATE_TTL_SECONDS = int(os.environ.get("STATE_TTL_SECONDS", "5400"))
    MAX_TRACKED_ATTEMPTS = int(os.environ.get("MAX_TRACKED_ATTEMPTS", "1000"))

    # Optional future Redis URL (unused until migrating to RedisStateStore)
    REDIS_URL = os.environ.get("REDIS_URL")


# Backwards-compatible module-level export
DATABASE_URL = Config.DATABASE_URL
