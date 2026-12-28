import logging
import os
from contextlib import contextmanager
from threading import Lock

import psycopg2
from psycopg2.pool import ThreadedConnectionPool

from config import Config

logger = logging.getLogger(__name__)

_pool = None
_pool_pid = None
_pool_config = {}
_pool_lock = Lock()


def _reset_pool_after_fork():
    """Discard inherited parent pool in forked child processes without closing parent sockets."""
    global _pool, _pool_pid, _pool_lock
    _pool = None
    _pool_pid = None
    _pool_lock = Lock()


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_reset_pool_after_fork)


def init_db_pool(database_url=None, minconn=None, maxconn=None):
    """Initialize (or return) a fork-safe, process-local ThreadedConnectionPool."""
    global _pool, _pool_pid, _pool_config
    current_pid = os.getpid()
    if _pool is not None and _pool_pid == current_pid:
        return _pool

    with _pool_lock:
        if _pool is not None and _pool_pid == current_pid:
            return _pool

        if _pool is not None and _pool_pid != current_pid:
            # Inherited from parent before fork; discard reference without closing shared sockets
            logger.info(
                "Detected process fork (parent pid=%s, worker pid=%s); opening fresh DB pool",
                _pool_pid,
                current_pid,
            )
            _pool = None
            _pool_pid = None

        dsn = database_url or _pool_config.get("database_url") or Config.DATABASE_URL
        if not dsn:
            raise RuntimeError(
                "DATABASE_URL is not configured. Set it in backend/.env or environment variables."
            )
        if dsn.startswith("postgres://"):
            dsn = "postgresql://" + dsn[len("postgres://"):]

        _min = minconn if minconn is not None else _pool_config.get("minconn", Config.DB_POOL_MIN)
        _max = maxconn if maxconn is not None else _pool_config.get("maxconn", Config.DB_POOL_MAX)
        _pool_config = {"database_url": dsn, "minconn": _min, "maxconn": _max}
        _pool = ThreadedConnectionPool(_min, _max, dsn=dsn, connect_timeout=10)
        _pool_pid = current_pid
        logger.info(
            "PostgreSQL connection pool initialized (pid=%s, min=%s, max=%s)",
            current_pid,
            _min,
            _max,
        )
    return _pool


def close_db_pool():
    """Close all pooled connections cleanly for the current process."""
    global _pool, _pool_pid
    current_pid = os.getpid()
    with _pool_lock:
        if _pool is not None:
            if _pool_pid == current_pid:
                _pool.closeall()
                logger.info("PostgreSQL connection pool closed (pid=%s)", current_pid)
            else:
                logger.info(
                    "Discarding inherited DB pool without closing parent sockets (parent pid=%s, pid=%s)",
                    _pool_pid,
                    current_pid,
                )
            _pool = None
            _pool_pid = None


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
