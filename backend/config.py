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


def _parse_float(value, default):
    if value is None or str(value).strip() == "":
        return default
    try:
        return float(value)
    except ValueError:
        logger.warning("Invalid float config value %r; falling back to %s", value, default)
        return default


PROCTORING_PROFILES = {
    "relaxed": {
        "no_face_consecutive": 4,
        "no_face_cooldown": 10,
        "multiple_faces_consecutive": 3,
        "multiple_faces_cooldown": 10,
        "phone_confidence": 0.55,
        "phone_consecutive": 2,
        "phone_cooldown": 10,
        "head_yaw_threshold": 0.26,
        "head_pitch_down_deg": 24.0,
        "head_pitch_ratio_threshold": 0.72,
        "head_consecutive": 3,
        "head_cooldown": 10,
        "gaze_left": 0.27,
        "gaze_right": 0.73,
        "gaze_consecutive": 4,
        "gaze_cooldown": 10,
        "identity_match_threshold": 0.46,
        "identity_hard_mismatch_threshold": 0.60,
        "identity_check_interval": 6.0,
        "identity_recheck_interval": 2.0,
        "identity_mismatch_consecutive": 2,
        "identity_uncertain_consecutive": 5,
    },
    "balanced": {
        "no_face_consecutive": 3,
        "no_face_cooldown": 8,
        "multiple_faces_consecutive": 2,
        "multiple_faces_cooldown": 8,
        "phone_confidence": 0.45,
        "phone_consecutive": 2,
        "phone_cooldown": 8,
        "head_yaw_threshold": 0.22,
        "head_pitch_down_deg": 20.0,
        "head_pitch_ratio_threshold": 0.67,
        "head_consecutive": 2,
        "head_cooldown": 8,
        "gaze_left": 0.30,
        "gaze_right": 0.70,
        "gaze_consecutive": 3,
        "gaze_cooldown": 8,
        "identity_match_threshold": 0.42,
        "identity_hard_mismatch_threshold": 0.56,
        "identity_check_interval": 5.0,
        "identity_recheck_interval": 1.5,
        "identity_mismatch_consecutive": 2,
        "identity_uncertain_consecutive": 4,
    },
    "strict": {
        "no_face_consecutive": 2,
        "no_face_cooldown": 6,
        "multiple_faces_consecutive": 1,
        "multiple_faces_cooldown": 6,
        "phone_confidence": 0.35,
        "phone_consecutive": 1,
        "phone_cooldown": 6,
        "head_yaw_threshold": 0.18,
        "head_pitch_down_deg": 16.0,
        "head_pitch_ratio_threshold": 0.62,
        "head_consecutive": 1,
        "head_cooldown": 6,
        "gaze_left": 0.33,
        "gaze_right": 0.67,
        "gaze_consecutive": 2,
        "gaze_cooldown": 6,
        "identity_match_threshold": 0.38,
        "identity_hard_mismatch_threshold": 0.50,
        "identity_check_interval": 4.0,
        "identity_recheck_interval": 1.0,
        "identity_mismatch_consecutive": 2,
        "identity_uncertain_consecutive": 3,
    },
}


def _resolve_profile(name):
    cleaned = (name or "balanced").strip().lower()
    if cleaned not in PROCTORING_PROFILES:
        logger.warning("Unknown PROCTORING_PROFILE %r; falling back to 'balanced'", name)
        return "balanced", dict(PROCTORING_PROFILES["balanced"])
    return cleaned, dict(PROCTORING_PROFILES[cleaned])


_ACTIVE_PROFILE_NAME, _ACTIVE_PROFILE = _resolve_profile(os.environ.get("PROCTORING_PROFILE", "balanced"))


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
    cleaned = env_secret.strip() if env_secret else ""
    if is_prod:
        if len(cleaned) < 32:
            raise RuntimeError(
                "JWT_SECRET_KEY must be set to at least 32 characters in production. "
                "Set a strong 32+ character JWT_SECRET_KEY in your environment variables."
            )
        return cleaned
    if len(cleaned) >= 16:
        if len(cleaned) < 32:
            logger.warning(
                "JWT_SECRET_KEY is shorter than 32 characters; use a 32+ character secret in production."
            )
        return cleaned
    if cleaned:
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
    JWT_ISSUER = (os.environ.get("JWT_ISSUER") or "secureexam-api").strip() or "secureexam-api"
    JWT_EXPIRY_MINUTES = _parse_int(os.environ.get("JWT_EXPIRY_MINUTES"), 120)
    JWT_MAX_SESSION_HOURS = _parse_int(os.environ.get("JWT_MAX_SESSION_HOURS"), 8)
    # Only seed default demo accounts automatically outside production unless explicitly enabled
    SEED_DEMO_USERS = _parse_bool(os.environ.get("SEED_DEMO_USERS"), default=not IS_PRODUCTION)

    # Proctoring & attempt thresholds
    PROCTORING_PROFILE = _ACTIVE_PROFILE_NAME
    PROCTORING_SETTINGS = {
        **_ACTIVE_PROFILE,
        "phone_confidence": _parse_float(os.environ.get("PHONE_CONFIDENCE"), _ACTIVE_PROFILE["phone_confidence"]),
        "identity_match_threshold": _parse_float(
            os.environ.get("FACE_MISMATCH_THRESHOLD"),
            _ACTIVE_PROFILE["identity_match_threshold"],
        ),
        "identity_hard_mismatch_threshold": _parse_float(
            os.environ.get("IDENTITY_HARD_MISMATCH_THRESHOLD"),
            _ACTIVE_PROFILE["identity_hard_mismatch_threshold"],
        ),
    }
    TERMINATION_SCORE_THRESHOLD = _parse_int(os.environ.get("TERMINATION_SCORE_THRESHOLD"), 15)
    ABANDONED_TIMEOUT_MINUTES = _parse_int(os.environ.get("ABANDONED_TIMEOUT_MINUTES"), 5)
    EXAM_DEADLINE_GRACE_SECONDS = _parse_int(os.environ.get("EXAM_DEADLINE_GRACE_SECONDS"), 60)
    MAX_ATTEMPTS_PER_EXAM = _parse_int(os.environ.get("MAX_ATTEMPTS_PER_EXAM"), 5)
    MIN_FRAME_COVERAGE_SECONDS_PER_FRAME = _parse_float(
        os.environ.get("MIN_FRAME_COVERAGE_SECONDS_PER_FRAME"), 15.0
    )
    MAX_TELEMETRY_GAP_SECONDS = _parse_float(os.environ.get("MAX_TELEMETRY_GAP_SECONDS"), 90.0)

    # Visual evidence snapshots (Phase 3)
    MAX_EVIDENCE_SNAPSHOTS = _parse_int(os.environ.get("MAX_EVIDENCE_SNAPSHOTS"), 5)
    S3_BUCKET = os.environ.get("S3_BUCKET")
    S3_REGION = os.environ.get("S3_REGION", "auto")
    S3_ENDPOINT_URL = os.environ.get("S3_ENDPOINT_URL")
    S3_PUBLIC_BASE_URL = (os.environ.get("S3_PUBLIC_BASE_URL") or "").rstrip("/")

    # Optional ML feature toggles (allows running on memory-constrained Render tiers)
    ENABLE_FACE_ANALYSIS = _parse_bool(os.environ.get("ENABLE_FACE_ANALYSIS"), default=True)
    ENABLE_PHONE_DETECTION = _parse_bool(os.environ.get("ENABLE_PHONE_DETECTION"), default=True)
    ENABLE_FACE_IDENTITY = _parse_bool(os.environ.get("ENABLE_FACE_IDENTITY"), default=True)
    ENABLE_LIVENESS_CHECK = _parse_bool(os.environ.get("ENABLE_LIVENESS_CHECK"), default=True)

    # StateStore TTL / bounds
    STATE_TTL_SECONDS = _parse_int(os.environ.get("STATE_TTL_SECONDS"), 5400)
    MAX_TRACKED_ATTEMPTS = _parse_int(os.environ.get("MAX_TRACKED_ATTEMPTS"), 1000)

    # Optional Redis URL (enables distributed RedisStateStore & RedisSlidingWindowRateLimiter)
    REDIS_URL = os.environ.get("REDIS_URL")


# Backwards-compatible module-level export
DATABASE_URL = Config.DATABASE_URL
