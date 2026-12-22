from collections import defaultdict
from datetime import datetime, timezone
import json

from config import Config
from db.connection import db_cursor
from services.scoring_service import (
    compute_final_status,
    compute_warning_level,
    summarize_attempt_reason,
)


def create_attempt(user_id, exam_id):
    with db_cursor(commit=True) as cur:
        cur.execute(
            """
            INSERT INTO exam_attempts (user_id, exam_id, status, last_heartbeat_at)
            VALUES (%s, %s, 'ONGOING', NOW())
            RETURNING id
            """,
            (user_id, exam_id)
        )
        return cur.fetchone()[0]


def attempt_exists(attempt_id):
    with db_cursor() as cur:
        cur.execute("SELECT 1 FROM exam_attempts WHERE id = %s", (attempt_id,))
        return cur.fetchone() is not None


def get_attempt_owner(attempt_id):
    """Return (user_id, exam_id) for ownership checks, or None if not found."""
    with db_cursor() as cur:
        cur.execute(
            "SELECT user_id, exam_id FROM exam_attempts WHERE id = %s",
            (attempt_id,),
        )
        row = cur.fetchone()
        if not row:
            return None
        return {"user_id": row[0], "exam_id": row[1]}


def save_submission(attempt_id, answers, score, total_questions):
    with db_cursor(commit=True) as cur:
        cur.execute(
            """
            INSERT INTO submissions (attempt_id, answers, score, total_questions, submitted_at)
            VALUES (%s, %s, %s, %s, NOW())
            ON CONFLICT (attempt_id) DO UPDATE
                SET answers = EXCLUDED.answers,
                    score = EXCLUDED.score,
                    total_questions = EXCLUDED.total_questions,
                    submitted_at = NOW()
            """,
            (attempt_id, json.dumps(answers or {}), score, total_questions),
        )


def _fetch_event_counts(cur, attempt_id):
    cur.execute(
        """
        SELECT event_type, COUNT(*)
        FROM cheating_events
        WHERE attempt_id = %s
        GROUP BY event_type
        """,
        (attempt_id,)
    )
    return {row[0]: int(row[1]) for row in cur.fetchall()}


def end_attempt(attempt_id, threshold=None):
    limit = threshold if threshold is not None else Config.TERMINATION_SCORE_THRESHOLD
    with db_cursor(commit=True) as cur:
        cur.execute(
            """
            SELECT cheating_score, status
            FROM exam_attempts
            WHERE id = %s
            FOR UPDATE
            """,
            (attempt_id,)
        )
        row = cur.fetchone()
        if not row:
            return None

        score, current_status = row
        event_counts = _fetch_event_counts(cur, attempt_id)

        if current_status == "TERMINATED":
            status = "TERMINATED"
            reason = summarize_attempt_reason(status, score, event_counts, threshold=limit)
        else:
            status, _ = compute_final_status(score, event_counts, threshold=limit)
            reason = summarize_attempt_reason(status, score, event_counts, threshold=limit)
            cur.execute(
                """
                UPDATE exam_attempts
                SET status = %s,
                    ended_at = NOW(),
                    last_heartbeat_at = NOW()
                WHERE id = %s
                """,
                (status, attempt_id)
            )
        return {"status": status, "score": score, "reason": reason}


def touch_heartbeat(attempt_id):
    with db_cursor(commit=True) as cur:
        cur.execute(
            """
            UPDATE exam_attempts
            SET last_heartbeat_at = NOW()
            WHERE id = %s AND status = 'ONGOING'
            """,
            (attempt_id,)
        )


def save_face_embedding(attempt_id, embedding):
    embedding_json = json.dumps(embedding)
    with db_cursor(commit=True) as cur:
        cur.execute(
            """
            UPDATE exam_attempts
            SET face_embedding = %s
            WHERE id = %s
            """,
            (embedding_json, attempt_id)
        )
        return cur.rowcount > 0


def is_face_registered(attempt_id):
    with db_cursor() as cur:
        cur.execute(
            "SELECT face_embedding FROM exam_attempts WHERE id = %s",
            (attempt_id,)
        )
        row = cur.fetchone()
        return row is not None and row[0] is not None


def get_face_embedding(attempt_id):
    with db_cursor() as cur:
        cur.execute(
            "SELECT face_embedding FROM exam_attempts WHERE id = %s",
            (attempt_id,)
        )
        row = cur.fetchone()
        if row and row[0]:
            return json.loads(row[0])
        return None


def evaluate_attempt(attempt_id, threshold=None):
    limit = threshold if threshold is not None else Config.TERMINATION_SCORE_THRESHOLD
    with db_cursor(commit=True) as cur:
        cur.execute(
            """
            SELECT cheating_score, status
            FROM exam_attempts
            WHERE id = %s
            FOR UPDATE
            """,
            (attempt_id,)
        )
        row = cur.fetchone()
        if not row:
            return {"status": None, "warning": None, "termination_reason": None}

        score, status = row
        admin_status = None
        term_reason = None

        if score >= limit and status == "ONGOING":
            admin_status = "TERMINATED"
            event_counts = _fetch_event_counts(cur, attempt_id)
            term_reason = summarize_attempt_reason(admin_status, score, event_counts, threshold=limit)
            cur.execute(
                """
                UPDATE exam_attempts
                SET status = %s,
                    ended_at = NOW(),
                    last_heartbeat_at = NOW()
                WHERE id = %s
                """,
                (admin_status, attempt_id)
            )

        return {
            "status": admin_status,
            "warning": compute_warning_level(score, limit),
            "termination_reason": term_reason,
        }


def auto_flag_abandoned_attempts(timeout_minutes=None):
    """Flag ONGOING exams whose last_heartbeat_at exceeded timeout_minutes."""
    minutes = timeout_minutes if timeout_minutes is not None else Config.ABANDONED_TIMEOUT_MINUTES
    with db_cursor(commit=True) as cur:
        cur.execute(
            """
            UPDATE exam_attempts
            SET status = 'FLAGGED'
            WHERE status = 'ONGOING'
              AND ended_at IS NULL
              AND last_heartbeat_at < NOW() - make_interval(mins => %s)
            """,
            (minutes,)
        )
        return cur.rowcount


def terminate_attempt(attempt_id):
    with db_cursor(commit=True) as cur:
        now = datetime.now(timezone.utc)
        cur.execute(
            """
            UPDATE exam_attempts
            SET status = 'TERMINATED',
                ended_at = %s,
                last_heartbeat_at = %s
            WHERE id = %s
            """,
            (now, now, attempt_id)
        )


def list_attempts():
    with db_cursor() as cur:
        cur.execute(
            """
            SELECT id, user_id, exam_id, cheating_score, status, started_at, ended_at
            FROM exam_attempts
            ORDER BY started_at DESC
            """
        )
        rows = cur.fetchall()

        cur.execute(
            """
            SELECT attempt_id, event_type, COUNT(*)
            FROM cheating_events
            GROUP BY attempt_id, event_type
            """
        )
        counts_by_attempt = defaultdict(dict)
        for attempt_id, event_type, count in cur.fetchall():
            counts_by_attempt[attempt_id][event_type] = int(count)

        results = []
        for r in rows:
            attempt_id, user_id, exam_id, score, status, started_at, ended_at = r
            event_counts = counts_by_attempt.get(attempt_id, {})
            total_events = sum(event_counts.values())
            results.append({
                "id": attempt_id,
                "user_id": user_id,
                "exam_id": exam_id,
                "cheating_score": score,
                "status": status,
                "started_at": str(started_at),
                "ended_at": str(ended_at) if ended_at else None,
                "event_count": total_events,
                "event_counts": event_counts,
                "flag_reason": summarize_attempt_reason(status, score, event_counts),
            })
        return results


def list_attempt_events(attempt_id):
    with db_cursor() as cur:
        cur.execute(
            """
            SELECT event_type, created_at
            FROM cheating_events
            WHERE attempt_id = %s
            ORDER BY created_at
            """,
            (attempt_id,)
        )
        rows = cur.fetchall()
        return [
            {"event_type": r[0], "time": str(r[1])}
            for r in rows
        ]


def get_attempt_details(attempt_id):
    with db_cursor() as cur:
        cur.execute(
            """
            SELECT user_id, exam_id, cheating_score, status, started_at, ended_at
            FROM exam_attempts
            WHERE id = %s
            """,
            (attempt_id,)
        )
        attempt = cur.fetchone()
        if not attempt:
            return None

        cur.execute(
            """
            SELECT event_type, weight, created_at
            FROM cheating_events
            WHERE attempt_id = %s
            ORDER BY created_at
            """,
            (attempt_id,)
        )
        events = cur.fetchall()

        event_counts = defaultdict(int)
        for e in events:
            event_counts[e[0]] += 1
        event_counts = dict(event_counts)

        score = attempt[2]
        status = attempt[3]

        return {
            "attempt": {
                "attempt_id": attempt_id,
                "user_id": attempt[0],
                "exam_id": attempt[1],
                "cheating_score": score,
                "status": status,
                "started_at": str(attempt[4]),
                "ended_at": str(attempt[5]) if attempt[5] else None,
                "event_count": len(events),
                "event_counts": event_counts,
                "flag_reason": summarize_attempt_reason(status, score, event_counts),
            },
            "events": [
                {
                    "event_type": e[0],
                    "weight": e[1],
                    "time": str(e[2]),
                }
                for e in events
            ],
        }
