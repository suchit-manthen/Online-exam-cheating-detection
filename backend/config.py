import os
from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))


def _parse_bool(value, default=False):
    if value is None:
        return default
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _parse_origins(value):
    if not value:
        return ["http://localhost:5173", "http://127.0.0.1:5173"]
    origins = [origin.strip() for origin in value.split(",") if origin.strip()]
    return origins if origins else ["http://localhost:5173", "http://127.0.0.1:5173"]


class Config:
    DATABASE_URL = os.environ.get("DATABASE_URL")
    DEBUG = _parse_bool(os.environ.get("FLASK_DEBUG"), default=False)
    LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO").upper()

    MAX_CONTENT_LENGTH_MB = int(os.environ.get("MAX_CONTENT_LENGTH_MB", "5"))
    MAX_CONTENT_LENGTH = MAX_CONTENT_LENGTH_MB * 1024 * 1024

    CORS_ORIGINS = _parse_origins(os.environ.get("CORS_ORIGINS"))

    DB_POOL_MIN = int(os.environ.get("DB_POOL_MIN", "1"))
    DB_POOL_MAX = int(os.environ.get("DB_POOL_MAX", "20"))

    TERMINATION_SCORE_THRESHOLD = int(os.environ.get("TERMINATION_SCORE_THRESHOLD", "15"))
    ABANDONED_TIMEOUT_MINUTES = int(os.environ.get("ABANDONED_TIMEOUT_MINUTES", "5"))


# Backwards-compatible module-level export
DATABASE_URL = Config.DATABASE_URL
