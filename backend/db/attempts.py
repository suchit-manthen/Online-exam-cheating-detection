from db.connection import get_db
from datetime import datetime, timezone
import json


def save_face_embedding(attempt_id, embedding):
    conn, cur = get_db()
    try:
        embedding_json = json.dumps(embedding)
        cur.execute("""
            UPDATE exam_attempts
            SET face_embedding = %s
            WHERE id = %s
        """, (embedding_json, attempt_id))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


def is_face_registered(attempt_id):
    conn, cur = get_db()
    try:
        cur.execute("""
            SELECT face_embedding
            FROM exam_attempts
            WHERE id = %s
        """, (attempt_id,))
        row = cur.fetchone()
        return row is not None and row[0] is not None
    finally:
        cur.close()
        conn.close()


def evaluate_attempt(attempt_id):
    conn, cur = get_db()
    try:
        cur.execute(
            "SELECT cheating_score, status FROM exam_attempts WHERE id = %s",
            (attempt_id,)
        )
        row = cur.fetchone()

        if not row:
            return {"status": None, "warning": None}

        score, status = row
        admin_status = None

        if score >= 15 and status == "ONGOING":
            admin_status = "TERMINATED"
            cur.execute(
                """
                UPDATE exam_attempts
                SET status = %s,
                    ended_at = NOW()
                WHERE id = %s
                """,
                (admin_status, attempt_id)
            )
            conn.commit()

        warning = None
        if 5 <= score < 8:
            warning = "WARNING"
        elif 8 <= score < 12:
            warning = "WARNING_YELLOW"
        elif 12 <= score < 15:
            warning = "FINAL_WARNING"

        return {
            "status": admin_status,
            "warning": warning
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


def auto_flag_abandoned_attempts():
    """
    Flag ONGOING exams with no ended_at that have exceeded the session timeout.
    Note: Replace started_at with last_heartbeat_at after running the Phase 2 migration.
    """
    conn, cur = get_db()
    try:
        cur.execute("""
            UPDATE exam_attempts
            SET status = 'FLAGGED'
            WHERE status = 'ONGOING'
              AND ended_at IS NULL
              AND started_at < NOW() - INTERVAL '60 minutes'
        """)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


def get_face_embedding(attempt_id):
    conn, cur = get_db()
    try:
        cur.execute("""
            SELECT face_embedding
            FROM exam_attempts
            WHERE id = %s
        """, (attempt_id,))
        row = cur.fetchone()
        if row and row[0]:
            return json.loads(row[0])
        return None
    finally:
        cur.close()
        conn.close()


def terminate_attempt(attempt_id):
    conn, cur = get_db()
    try:
        cur.execute("""
            UPDATE exam_attempts
            SET status = 'TERMINATED',
                ended_at = %s
            WHERE id = %s
        """, (datetime.now(timezone.utc), attempt_id))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()