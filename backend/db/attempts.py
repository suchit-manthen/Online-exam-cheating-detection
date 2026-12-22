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


def create_attempt(user_id, exam_id, account_id=None, return_record=False):
    with db_cursor(commit=True) as cur:
        cur.execute(
            """
            INSERT INTO exam_attempts (user_id, account_id, exam_id, status, last_heartbeat_at)
            VALUES (%s, %s, %s, 'ONGOING', NOW())
            RETURNING id, started_at
            """,
            (user_id, account_id, exam_id),
        )
        row = cur.fetchone()
        if return_record:
            return {"id": row[0], "started_at": row[1]}
        return row[0]


def attempt_exists(attempt_id):
    with db_cursor() as cur:
        cur.execute("SELECT 1 FROM exam_attempts WHERE id = %s", (attempt_id,))
        return cur.fetchone() is not None


def get_attempt_owner(attempt_id):
    """Return attempt ownership & lifecycle context, or None if not found."""
    with db_cursor() as cur:
        cur.execute(
            """
            SELECT user_id, account_id, exam_id, status, cheating_score,
                   face_embedding IS NOT NULL, started_at, frames_analyzed
            FROM exam_attempts
            WHERE id = %s
            """,
            (attempt_id,),
        )
        row = cur.fetchone()
        if not row:
            return None
        return {
            "user_id": row[0],
            "account_id": row[1],
            "exam_id": row[2],
            "status": row[3],
            "cheating_score": row[4],
            "face_registered": bool(row[5]),
            "started_at": row[6],
            "frames_analyzed": int(row[7] or 0),
        }


def save_draft_answers(attempt_id, answers):
    """Persist in-progress exam answers without closing or grading the attempt."""
    safe_answers = answers if isinstance(answers, dict) else {}
    with db_cursor(commit=True) as cur:
        cur.execute(
            """
            UPDATE exam_attempts
            SET draft_answers = %s,
                last_heartbeat_at = NOW()
            WHERE id = %s AND status = 'ONGOING'
            """,
            (json.dumps(safe_answers), attempt_id),
        )
        return cur.rowcount > 0


def get_active_attempt_for_user(user_id, account_id=None):
    """Return the latest ONGOING attempt for a user (with draft answers), or None."""
    with db_cursor() as cur:
        if account_id is not None:
            cur.execute(
                """
                SELECT id, exam_id, started_at, face_embedding IS NOT NULL, draft_answers
                FROM exam_attempts
                WHERE (account_id = %s OR user_id = %s) AND status = 'ONGOING'
                ORDER BY started_at DESC
                LIMIT 1
                """,
                (account_id, user_id),
            )
        else:
            cur.execute(
                """
                SELECT id, exam_id, started_at, face_embedding IS NOT NULL, draft_answers
                FROM exam_attempts
                WHERE user_id = %s AND status = 'ONGOING'
                ORDER BY started_at DESC
                LIMIT 1
                """,
                (user_id,),
            )
        row = cur.fetchone()
        if not row:
            return None
        draft = row[4]
        if isinstance(draft, str):
            try:
                draft = json.loads(draft)
            except Exception:
                draft = {}
        return {
            "attempt_id": row[0],
            "exam_id": row[1],
            "started_at": row[2],
            "face_registered": bool(row[3]),
            "draft_answers": draft if isinstance(draft, dict) else {},
        }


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
        (attempt_id,),
    )
    return {row[0]: int(row[1]) for row in cur.fetchall()}


def end_attempt(attempt_id, threshold=None, force_flag=False, flag_reason=None):
    limit = threshold if threshold is not None else Config.TERMINATION_SCORE_THRESHOLD
    with db_cursor(commit=True) as cur:
        cur.execute(
            """
            SELECT cheating_score, status
            FROM exam_attempts
            WHERE id = %s
            FOR UPDATE
            """,
            (attempt_id,),
        )
        row = cur.fetchone()
        if not row:
            return None

        score, current_status = row
        event_counts = _fetch_event_counts(cur, attempt_id)

        if current_status == "TERMINATED":
            status = "TERMINATED"
            reason = summarize_attempt_reason(status, score, event_counts, threshold=limit)
        elif current_status in ("COMPLETED", "FLAGGED"):
            status = current_status
            reason = summarize_attempt_reason(status, score, event_counts, threshold=limit)
        else:
            status, _ = compute_final_status(score, event_counts, threshold=limit)
            if status == "COMPLETED" and force_flag:
                status = "FLAGGED"
                reason = flag_reason or summarize_attempt_reason(status, score, event_counts, threshold=limit)
            else:
                reason = summarize_attempt_reason(status, score, event_counts, threshold=limit)
            cur.execute(
                """
                UPDATE exam_attempts
                SET status = %s,
                    ended_at = NOW(),
                    last_heartbeat_at = NOW()
                WHERE id = %s
                """,
                (status, attempt_id),
            )
        return {"status": status, "score": score, "reason": reason}


def increment_frames_analyzed(attempt_id):
    with db_cursor(commit=True) as cur:
        cur.execute(
            """
            UPDATE exam_attempts
            SET frames_analyzed = frames_analyzed + 1
            WHERE id = %s AND status = 'ONGOING'
            """,
            (attempt_id,),
        )


def touch_heartbeat(attempt_id):
    with db_cursor(commit=True) as cur:
        cur.execute(
            """
            UPDATE exam_attempts
            SET last_heartbeat_at = NOW()
            WHERE id = %s AND status = 'ONGOING'
            """,
            (attempt_id,),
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
            (embedding_json, attempt_id),
        )
        return cur.rowcount > 0


def is_face_registered(attempt_id):
    with db_cursor() as cur:
        cur.execute(
            "SELECT face_embedding FROM exam_attempts WHERE id = %s",
            (attempt_id,),
        )
        row = cur.fetchone()
        return row is not None and row[0] is not None


def get_face_embedding(attempt_id):
    with db_cursor() as cur:
        cur.execute(
            "SELECT face_embedding FROM exam_attempts WHERE id = %s",
            (attempt_id,),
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
            (attempt_id,),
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
                (admin_status, attempt_id),
            )

        return {
            "status": admin_status,
            "warning": compute_warning_level(score, limit),
            "termination_reason": term_reason,
            "cheating_score": score,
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
            (minutes,),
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
            WHERE id = %s AND status = 'ONGOING'
            """,
            (now, now, attempt_id),
        )


def has_identity_warning(attempt_id):
    """Check PostgreSQL so an in-memory restart never resets an identity mismatch warning."""
    with db_cursor() as cur:
        cur.execute(
            """
            SELECT 1
            FROM cheating_events
            WHERE attempt_id = %s AND event_type = 'IDENTITY_MISMATCH_WARNING'
            LIMIT 1
            """,
            (attempt_id,),
        )
        return cur.fetchone() is not None


def list_attempts():
    with db_cursor() as cur:
        cur.execute(
            """
            SELECT
                ea.id,
                ea.user_id,
                ea.exam_id,
                ea.cheating_score,
                ea.status,
                ea.started_at,
                ea.ended_at,
                ea.face_embedding IS NOT NULL AS face_registered,
                s.score AS exam_score,
                s.total_questions,
                s.submitted_at
            FROM exam_attempts ea
            LEFT JOIN submissions s ON s.attempt_id = ea.id
            ORDER BY ea.started_at DESC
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
            (
                attempt_id,
                user_id,
                exam_id,
                score,
                status,
                started_at,
                ended_at,
                face_registered,
                exam_score,
                total_questions,
                submitted_at,
            ) = r
            event_counts = counts_by_attempt.get(attempt_id, {})
            total_events = sum(event_counts.values())
            submission = None
            if exam_score is not None and total_questions is not None:
                submission = {
                    "score": exam_score,
                    "total_questions": total_questions,
                    "percentage": round((exam_score / total_questions) * 100, 1) if total_questions else 0.0,
                    "submitted_at": submitted_at.isoformat() if submitted_at else None,
                }
            results.append({
                "id": attempt_id,
                "user_id": user_id,
                "exam_id": exam_id,
                "cheating_score": score,
                "status": status,
                "started_at": started_at.isoformat() if started_at else None,
                "ended_at": ended_at.isoformat() if ended_at else None,
                "face_registered": bool(face_registered),
                "submission": submission,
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
            (attempt_id,),
        )
        rows = cur.fetchall()
        return [
            {"event_type": r[0], "time": r[1].isoformat() if r[1] else None}
            for r in rows
        ]


def get_attempt_details(attempt_id):
    with db_cursor() as cur:
        cur.execute(
            """
            SELECT
                ea.user_id,
                ea.exam_id,
                ea.cheating_score,
                ea.status,
                ea.started_at,
                ea.ended_at,
                ea.face_embedding IS NOT NULL AS face_registered,
                s.score AS exam_score,
                s.total_questions,
                s.submitted_at
            FROM exam_attempts ea
            LEFT JOIN submissions s ON s.attempt_id = ea.id
            WHERE ea.id = %s
            """,
            (attempt_id,),
        )
        attempt = cur.fetchone()
        if not attempt:
            return None

        cur.execute(
            """
            SELECT event_type, weight, evidence_url, details, created_at
            FROM cheating_events
            WHERE attempt_id = %s
            ORDER BY created_at
            """,
            (attempt_id,),
        )
        events = cur.fetchall()

        event_counts = defaultdict(int)
        for e in events:
            event_counts[e[0]] += 1
        event_counts = dict(event_counts)

        score = attempt[2]
        status = attempt[3]
        submission = None
        if attempt[7] is not None and attempt[8] is not None:
            total_q = attempt[8]
            submission = {
                "score": attempt[7],
                "total_questions": total_q,
                "percentage": round((attempt[7] / total_q) * 100, 1) if total_q else 0.0,
                "submitted_at": attempt[9].isoformat() if attempt[9] else None,
            }

        return {
            "attempt": {
                "attempt_id": attempt_id,
                "user_id": attempt[0],
                "exam_id": attempt[1],
                "cheating_score": score,
                "status": status,
                "started_at": attempt[4].isoformat() if attempt[4] else None,
                "ended_at": attempt[5].isoformat() if attempt[5] else None,
                "face_registered": bool(attempt[6]),
                "submission": submission,
                "event_count": len(events),
                "event_counts": event_counts,
                "flag_reason": summarize_attempt_reason(status, score, event_counts),
            },
            "events": [
                {
                    "event_type": e[0],
                    "weight": e[1],
                    "evidence_url": e[2],
                    "details": e[3],
                    "time": e[4].isoformat() if e[4] else None,
                }
                for e in events
            ],
        }
