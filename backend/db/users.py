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
