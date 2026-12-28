"""Idempotent PostgreSQL schema initializer, default exam seeder, and CLI migration runner."""
import logging
import os

from db.connection import db_cursor, init_db_pool

logger = logging.getLogger(__name__)

SCHEMA_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "schema.sql")


SCHEMA_ADVISORY_LOCK_ID = 781234567


def init_db_schema():
    """Apply backend/db/schema.sql idempotently and seed default exam catalog."""
    with open(SCHEMA_PATH, "r", encoding="utf-8") as fh:
        sql = fh.read()

    with db_cursor(commit=True) as cur:
        cur.execute("SELECT pg_advisory_xact_lock(%s)", (SCHEMA_ADVISORY_LOCK_ID,))
        cur.execute(sql)

    try:
        from services.exam_service import seed_default_exams

        seed_default_exams()
    except Exception as exc:
        logger.warning("Default exam seeding skipped (%s)", exc)

    logger.info("Database schema verified from %s", os.path.basename(SCHEMA_PATH))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s [%(name)s] %(message)s")
    init_db_pool()
    init_db_schema()
    print("Database schema applied successfully.")
