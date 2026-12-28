from datetime import datetime, timezone
import logging
import os

from db.connection import db_cursor
from services.auth_service import hash_password

logger = logging.getLogger(__name__)


def create_user(email, password_hash, role="student"):
    with db_cursor(commit=True) as cur:
        cur.execute(
            """
            INSERT INTO users (email, password_hash, role)
            VALUES (%s, %s, %s)
            RETURNING id, email, role, created_at
            """,
            (email.lower().strip(), password_hash, role),
        )
        row = cur.fetchone()
        return {
            "id": row[0],
            "email": row[1],
            "role": row[2],
            "created_at": str(row[3]),
        }


def get_user_by_email(email):
    with db_cursor() as cur:
        cur.execute(
            """
            SELECT id, email, password_hash, role
            FROM users
            WHERE email = %s
            """,
            (email.lower().strip(),),
        )
        row = cur.fetchone()
        if not row:
            return None
        return {
            "id": row[0],
            "email": row[1],
            "password_hash": row[2],
            "role": row[3],
        }


def get_user_by_id(user_id):
    with db_cursor() as cur:
        cur.execute(
            """
            SELECT id, email, role
            FROM users
            WHERE id = %s
            """,
            (int(user_id),),
        )
        row = cur.fetchone()
        if not row:
            return None
        return {"id": row[0], "email": row[1], "role": row[2]}


def revoke_token_db(jti, expires_at_ts):
    """Persist a revoked JWT jti until its natural expiry and prune already-expired rows."""
    expires_at = datetime.fromtimestamp(float(expires_at_ts), tz=timezone.utc)
    with db_cursor(commit=True) as cur:
        cur.execute(
            """
            INSERT INTO revoked_tokens (jti, expires_at)
            VALUES (%s, %s)
            ON CONFLICT (jti) DO UPDATE
                SET expires_at = GREATEST(revoked_tokens.expires_at, EXCLUDED.expires_at)
            """,
            (jti, expires_at),
        )
        cur.execute("DELETE FROM revoked_tokens WHERE expires_at <= NOW()")


def is_token_revoked_db(jti):
    """Return True if jti is present in revoked_tokens and has not yet expired."""
    with db_cursor() as cur:
        cur.execute(
            """
            SELECT 1
            FROM revoked_tokens
            WHERE jti = %s AND expires_at > NOW()
            """,
            (jti,),
        )
        return cur.fetchone() is not None


def prune_expired_revoked_tokens():
    """Delete expired revoked token rows and return the number removed."""
    with db_cursor(commit=True) as cur:
        cur.execute("DELETE FROM revoked_tokens WHERE expires_at <= NOW()")
        return cur.rowcount


def ensure_demo_users():
    """Idempotently seed demo student & admin accounts for local dev if absent."""
    demo_accounts = [
        (
            os.environ.get("DEMO_STUDENT_EMAIL", "student@example.com"),
            os.environ.get("DEMO_STUDENT_PASSWORD", "exam123"),
            "student",
        ),
        (
            os.environ.get("DEMO_ADMIN_EMAIL", "admin@example.com"),
            os.environ.get("DEMO_ADMIN_PASSWORD", "admin123"),
            "admin",
        ),
    ]
    for email, password, role in demo_accounts:
        try:
            existing = get_user_by_email(email)
            if not existing:
                create_user(email, hash_password(password), role=role)
                logger.info("Seeded demo %s account: %s", role, email)
        except Exception as exc:
            logger.warning("Could not seed demo account %s: %s", email, exc)
