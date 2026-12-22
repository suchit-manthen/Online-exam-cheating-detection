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
    if dsn.startswith("postgres://"):
        dsn = "postgresql://" + dsn[len("postgres://"):]

    with _pool_lock:
        if _pool is None:
            _min = minconn if minconn is not None else Config.DB_POOL_MIN
            _max = maxconn if maxconn is not None else Config.DB_POOL_MAX
            _pool = ThreadedConnectionPool(_min, _max, dsn=dsn, connect_timeout=10)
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
    """Borrow a pooled connection and yield a cursor with automatic cleanup and stale-socket eviction."""
    pool = init_db_pool()
    conn = pool.getconn()

    # Discard stale/closed connections before executing queries (important on managed cloud PostgreSQL)
    if conn.closed:
        pool.putconn(conn, close=True)
        conn = pool.getconn()

    cur = conn.cursor()
    broken = False
    try:
        yield cur
        if commit:
            conn.commit()
    except (psycopg2.OperationalError, psycopg2.InterfaceError):
        broken = True
        try:
            if not conn.closed:
                conn.rollback()
        except Exception:
            pass
        raise
    except Exception:
        try:
            if not conn.closed:
                conn.rollback()
        except Exception:
            broken = True
        raise
    finally:
        try:
            cur.close()
        except Exception:
            pass
        pool.putconn(conn, close=broken or bool(conn.closed))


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
    conn = psycopg2.connect(Config.DATABASE_URL, connect_timeout=10)
    return conn, conn.cursor()
