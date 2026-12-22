import logging
from contextlib import contextmanager
from threading import Lock

import psycopg2
from psycopg2.pool import ThreadedConnectionPool

from config import Config

logger = logging.getLogger(__name__)

_pool = None
_pool_lock = Lock()


def init_db_pool(database_url=None, minconn=None, maxconn=None):
    """Initialize (or return) the shared ThreadedConnectionPool."""
    global _pool
    if _pool is not None:
        return _pool

    dsn = database_url or Config.DATABASE_URL
    if not dsn:
        raise RuntimeError(
            "DATABASE_URL is not configured. Set it in backend/.env or environment variables."
        )

    with _pool_lock:
        if _pool is None:
            _min = minconn if minconn is not None else Config.DB_POOL_MIN
            _max = maxconn if maxconn is not None else Config.DB_POOL_MAX
            _pool = ThreadedConnectionPool(_min, _max, dsn=dsn)
            logger.info("PostgreSQL connection pool initialized (min=%s, max=%s)", _min, _max)
    return _pool


def close_db_pool():
    """Close all pooled connections cleanly."""
    global _pool
    with _pool_lock:
        if _pool is not None:
            _pool.closeall()
            _pool = None
            logger.info("PostgreSQL connection pool closed")


@contextmanager
def db_cursor(commit=False):
    """Borrow a pooled connection and yield a cursor with automatic cleanup."""
    pool = init_db_pool()
    conn = pool.getconn()
    cur = conn.cursor()
    try:
        yield cur
        if commit:
            conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        pool.putconn(conn)


def check_db_health():
    """Lightweight connectivity probe for the /ready endpoint."""
    try:
        with db_cursor() as cur:
            cur.execute("SELECT 1")
            cur.fetchone()
        return True
    except Exception as exc:
        logger.warning("Database readiness check failed: %s", exc)
        return False


def get_db():
    """Legacy helper returning (conn, cur); prefer db_cursor() for new code."""
    if not Config.DATABASE_URL:
        raise RuntimeError(
            "DATABASE_URL is not configured. Set it in backend/.env or environment variables."
        )
    conn = psycopg2.connect(Config.DATABASE_URL)
    return conn, conn.cursor()
