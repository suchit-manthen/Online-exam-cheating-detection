import json
import math
from collections import defaultdict
from datetime import UTC, datetime

from config import Config
from services.scoring_service import (
    SOFT_BEHAVIORAL_EVENTS,
    check_termination_reason,
    compute_final_status,
    compute_warning_level,
    summarize_attempt_reason,
)
from services.storage_service import get_storage_service

from db.connection import db_cursor

REVIEWABLE_STATUSES = frozenset({"COMPLETED", "FLAGGED", "TERMINATED"})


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
                   face_embedding IS NOT NULL, started_at, frames_analyzed,
                   liveness_verified, last_frame_at, max_frame_gap_seconds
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
            "liveness_verified": bool(row[8]),
            "last_frame_at": row[9],
            "max_frame_gap_seconds": float(row[10] or 0.0),
        }


def _fetch_user_exam_attempt_summary(cur, user_id, exam_id, account_id=None):
    if account_id is not None:
        cur.execute(
            """
            SELECT id, status
            FROM exam_attempts
            WHERE (account_id = %s OR user_id = %s) AND exam_id = %s
            ORDER BY started_at DESC, id DESC
            """,
            (account_id, user_id, exam_id),
        )
    else:
        cur.execute(
            """
            SELECT id, status
            FROM exam_attempts
            WHERE user_id = %s AND exam_id = %s
            ORDER BY started_at DESC, id DESC
            """,
            (user_id, exam_id),
        )
    rows = cur.fetchall()

    ongoing_id = next((r[0] for r in rows if r[1] == "ONGOING"), None)
    has_terminated = any(r[1] == "TERMINATED" for r in rows)
    return {
        "total_attempts": len(rows),
        "ongoing_attempt_id": ongoing_id,
        "has_terminated": has_terminated,
    }


def get_user_exam_attempt_summary(user_id, exam_id, account_id=None):
    """Return attempt counts and active/terminated attempt state for a user on a given exam."""
    with db_cursor() as cur:
        return _fetch_user_exam_attempt_summary(cur, user_id, exam_id, account_id=account_id)


def create_attempt_guarded(user_id, exam_id, account_id=None, max_attempts=None):
    """Serialize attempt policy checks and creation with a transaction-scoped advisory lock."""
    limit = int(Config.MAX_ATTEMPTS_PER_EXAM if max_attempts is None else max_attempts)
    lock_key = f"start_exam:{user_id}:{exam_id}"
    with db_cursor(commit=True) as cur:
        cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (lock_key,))
        summary = _fetch_user_exam_attempt_summary(cur, user_id, exam_id, account_id=account_id)
        if summary["has_terminated"]:
            return {"created": False, "error": "EXAM_LOCKED", "summary": summary}
        if summary["ongoing_attempt_id"] is not None:
            return {
                "created": False,
                "error": "ACTIVE_ATTEMPT_EXISTS",
                "attempt_id": summary["ongoing_attempt_id"],
                "summary": summary,
            }
        if limit > 0 and summary["total_attempts"] >= limit:
            return {
                "created": False,
                "error": "ATTEMPT_LIMIT_REACHED",
                "max_attempts": limit,
                "summary": summary,
            }

        cur.execute(
            """
            INSERT INTO exam_attempts (user_id, account_id, exam_id, status, last_heartbeat_at)
            VALUES (%s, %s, %s, 'ONGOING', NOW())
            RETURNING id, started_at
            """,
            (user_id, account_id, exam_id),
        )
        row = cur.fetchone()
        return {"created": True, "id": row[0], "started_at": row[1]}


def count_ongoing_attempts_for_exam(exam_id):
    """Return count of currently ONGOING attempts for a given exam_id."""
    with db_cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) FROM exam_attempts WHERE exam_id = %s AND status = 'ONGOING'",
            (exam_id,),
        )
        row = cur.fetchone()
        return int(row[0]) if row else 0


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
            except (ValueError, TypeError):
                draft = {}
        return {
            "attempt_id": row[0],
            "exam_id": row[1],
            "started_at": row[2],
            "face_registered": bool(row[3]),
            "draft_answers": draft if isinstance(draft, dict) else {},
        }


def save_submission(
    attempt_id,
    answers,
    score,
    total_questions,
    question_grades=None,
    earned_points=None,
    max_points=None,
    grading_status="graded",
):
    safe_grades = question_grades if isinstance(question_grades, dict) else {}
    safe_earned = float(score or 0) if earned_points is None else float(earned_points)
    safe_max = float(total_questions or 0) if max_points is None else float(max_points)
    safe_grading_status = (
        grading_status if grading_status in ("graded", "pending_review") else "graded"
    )

    with db_cursor(commit=True) as cur:
        cur.execute(
            "SELECT status FROM exam_attempts WHERE id = %s FOR UPDATE",
            (attempt_id,),
        )
        row = cur.fetchone()
        if not row or row[0] != "ONGOING":
            return False
        cur.execute(
            """
            INSERT INTO submissions (
                attempt_id, answers, score, total_questions,
                question_grades, earned_points, max_points, grading_status, submitted_at
            )
            SELECT %s, %s, %s, %s, %s, %s, %s, %s, NOW()
            WHERE EXISTS (
                SELECT 1 FROM exam_attempts WHERE id = %s AND status = 'ONGOING'
            )
            ON CONFLICT (attempt_id) DO UPDATE
                SET answers = EXCLUDED.answers,
                    score = EXCLUDED.score,
                    total_questions = EXCLUDED.total_questions,
                    question_grades = EXCLUDED.question_grades,
                    earned_points = EXCLUDED.earned_points,
                    max_points = EXCLUDED.max_points,
                    grading_status = EXCLUDED.grading_status,
                    submitted_at = NOW()
                WHERE EXISTS (
                    SELECT 1 FROM exam_attempts WHERE id = %s AND status = 'ONGOING'
                )
            """,
            (
                attempt_id,
                json.dumps(answers or {}),
                score,
                total_questions,
                json.dumps(safe_grades),
                safe_earned,
                safe_max,
                safe_grading_status,
                attempt_id,
                attempt_id,
            ),
        )
        return cur.rowcount > 0


def _fetch_event_counts(cur, attempt_id):
    counts, _ = _fetch_event_stats(cur, attempt_id)
    return counts


def _fetch_event_stats(cur, attempt_id):
    cur.execute(
        """
        SELECT event_type, COUNT(*), COALESCE(SUM(weight), 0)
        FROM cheating_events
        WHERE attempt_id = %s
        GROUP BY event_type
        """,
        (attempt_id,),
    )
    counts = {}
    hard_score = 0
    for event_type, cnt, total_weight in cur.fetchall():
        counts[event_type] = int(cnt)
        if event_type not in SOFT_BEHAVIORAL_EVENTS:
            hard_score += int(total_weight or 0)
    return counts, hard_score


def _emit_partner_webhook_safe(attempt_id, event_name, data):
    try:
        from services.partner_service import dispatch_partner_webhook

        dispatch_partner_webhook(attempt_id, event_name, data)
    except Exception:  # noqa: BLE001
        pass


def end_attempt(attempt_id, threshold=None, force_flag=False, flag_reason=None):
    limit = threshold if threshold is not None else Config.TERMINATION_SCORE_THRESHOLD
    transitioned = False
    with db_cursor(commit=True) as cur:
        cur.execute(
            """
            SELECT cheating_score, status, flag_reason
            FROM exam_attempts
            WHERE id = %s
            FOR UPDATE
            """,
            (attempt_id,),
        )
        row = cur.fetchone()
        if not row:
            return None

        score, current_status, persisted_reason = row
        event_counts, hard_score = _fetch_event_stats(cur, attempt_id)

        if current_status in ("TERMINATED", "COMPLETED", "FLAGGED"):
            status = current_status
            reason = persisted_reason or summarize_attempt_reason(
                status, score, event_counts, threshold=limit
            )
        else:
            transitioned = True
            status, computed_term_reason = compute_final_status(
                score, event_counts, threshold=limit, hard_score=hard_score
            )
            if status == "TERMINATED":
                reason = computed_term_reason or summarize_attempt_reason(
                    status, score, event_counts, threshold=limit
                )
            elif force_flag:
                status = "FLAGGED"
                reason = flag_reason or summarize_attempt_reason(
                    status, score, event_counts, threshold=limit
                )
            else:
                reason = summarize_attempt_reason(
                    status, score, event_counts, threshold=limit
                )

            cur.execute(
                """
                UPDATE exam_attempts
                SET status = %s,
                    flag_reason = %s,
                    ended_at = NOW(),
                    last_heartbeat_at = NOW()
                WHERE id = %s
                """,
                (status, reason, attempt_id),
            )
        result = {"status": status, "score": score, "reason": reason}

    if transitioned:
        webhook_data = {
            "status": result["status"],
            "cheating_score": result["score"],
            "flag_reason": result["reason"],
        }
        if result["status"] == "TERMINATED":
            _emit_partner_webhook_safe(attempt_id, "session.terminated", webhook_data)
        elif result["status"] == "FLAGGED":
            _emit_partner_webhook_safe(attempt_id, "session.flagged", webhook_data)
        _emit_partner_webhook_safe(attempt_id, "report.ready", webhook_data)

    return result


def increment_frames_analyzed(attempt_id, delta=1):
    inc = int(delta or 0)
    if inc <= 0:
        return
    with db_cursor(commit=True) as cur:
        cur.execute(
            """
            UPDATE exam_attempts
            SET frames_analyzed = frames_analyzed + %s
            WHERE id = %s AND status = 'ONGOING'
            """,
            (inc, attempt_id),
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


def flush_attempt_telemetry(attempt_id, frame_delta=0, max_gap_seconds=None):
    """Update telemetry counters, frame gap watermark, and last_heartbeat_at in one SQL query."""
    delta = max(0, int(frame_delta or 0))
    gap_val = max(0.0, float(max_gap_seconds)) if max_gap_seconds is not None else 0.0
    with db_cursor(commit=True) as cur:
        if delta > 0:
            cur.execute(
                """
                UPDATE exam_attempts
                SET frames_analyzed = frames_analyzed + %s,
                    max_frame_gap_seconds = CASE
                        WHEN status = 'ONGOING' THEN GREATEST(
                            COALESCE(max_frame_gap_seconds, 0),
                            %s,
                            CASE
                                WHEN last_frame_at IS NOT NULL
                                    THEN GREATEST(0, EXTRACT(EPOCH FROM (NOW() - last_frame_at)))
                                WHEN started_at IS NOT NULL
                                    THEN GREATEST(0, EXTRACT(EPOCH FROM (NOW() - started_at)))
                                ELSE 0
                            END
                        )
                        ELSE max_frame_gap_seconds
                    END,
                    last_frame_at = CASE
                        WHEN status = 'ONGOING' THEN NOW()
                        ELSE last_frame_at
                    END,
                    last_heartbeat_at = CASE
                        WHEN status = 'ONGOING' THEN NOW()
                        ELSE last_heartbeat_at
                    END
                WHERE id = %s
                """,
                (delta, gap_val, attempt_id),
            )
        else:
            cur.execute(
                """
                UPDATE exam_attempts
                SET last_heartbeat_at = NOW()
                WHERE id = %s AND status = 'ONGOING'
                """,
                (attempt_id,),
            )


def save_face_embedding(attempt_id, embedding, liveness_verified=None):
    assignments = []
    params = []
    if embedding is not None:
        assignments.append("face_embedding = %s")
        params.append(json.dumps(embedding))
    if liveness_verified is not None:
        assignments.append("liveness_verified = %s")
        params.append(bool(liveness_verified))
    if not assignments:
        return False

    where_clauses = ["id = %s", "status = 'ONGOING'"]
    params.append(attempt_id)
    if embedding is not None:
        where_clauses.append("face_embedding IS NULL")

    with db_cursor(commit=True) as cur:
        cur.execute(
            f"""
            UPDATE exam_attempts
            SET {", ".join(assignments)}
            WHERE {" AND ".join(where_clauses)}
            """,
            tuple(params),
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
        hard_score = None

        if status == "ONGOING":
            event_counts, hard_score = _fetch_event_stats(cur, attempt_id)
            computed_reason = check_termination_reason(
                score, event_counts, threshold=limit, hard_score=hard_score
            )
            if computed_reason:
                admin_status = "TERMINATED"
                term_reason = computed_reason
                cur.execute(
                    """
                    UPDATE exam_attempts
                    SET status = %s,
                        flag_reason = %s,
                        ended_at = NOW(),
                        last_heartbeat_at = NOW()
                    WHERE id = %s
                    """,
                    (admin_status, term_reason, attempt_id),
                )

        eval_result = {
            "status": admin_status,
            "warning": compute_warning_level(score, limit, hard_score=hard_score),
            "termination_reason": term_reason,
            "cheating_score": score,
        }

    if eval_result["status"] == "TERMINATED":
        _emit_partner_webhook_safe(
            attempt_id,
            "session.terminated",
            {
                "status": "TERMINATED",
                "cheating_score": eval_result["cheating_score"],
                "termination_reason": eval_result["termination_reason"],
            },
        )

    return eval_result


def auto_flag_abandoned_attempts(timeout_minutes=None):
    """Flag ONGOING exams whose last_heartbeat_at exceeded timeout_minutes."""
    minutes = timeout_minutes if timeout_minutes is not None else Config.ABANDONED_TIMEOUT_MINUTES
    with db_cursor(commit=True) as cur:
        cur.execute(
            """
            UPDATE exam_attempts
            SET status = 'FLAGGED',
                flag_reason = COALESCE(flag_reason, 'Flagged: Session abandoned before completion')
            WHERE status = 'ONGOING'
              AND ended_at IS NULL
              AND last_heartbeat_at < NOW() - make_interval(mins => %s)
            """,
            (minutes,),
        )
        return cur.rowcount


def terminate_attempt(attempt_id):
    terminated = False
    with db_cursor(commit=True) as cur:
        now = datetime.now(UTC)
        cur.execute(
            """
            UPDATE exam_attempts
            SET status = 'TERMINATED',
                flag_reason = COALESCE(flag_reason, 'Terminated due to integrity breach'),
                ended_at = %s,
                last_heartbeat_at = %s
            WHERE id = %s AND status = 'ONGOING'
            """,
            (now, now, attempt_id),
        )
        terminated = cur.rowcount > 0

    if terminated:
        _emit_partner_webhook_safe(
            attempt_id,
            "session.terminated",
            {
                "status": "TERMINATED",
                "termination_reason": "Terminated due to integrity breach",
            },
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


def _parse_json_field(val, default):
    if val is None:
        return default
    if isinstance(val, type(default)):
        return val
    if isinstance(val, str):
        try:
            parsed = json.loads(val)
            return parsed if isinstance(parsed, type(default)) else default
        except (ValueError, TypeError):
            return default
    return default


def _compute_submission_percentage(exam_score, total_questions, earned_points, max_points):
    if max_points is not None and float(max_points) > 0 and earned_points is not None:
        return round((float(earned_points) / float(max_points)) * 100, 1)
    if total_questions:
        return round((exam_score / total_questions) * 100, 1)
    return 0.0


def list_attempts_paginated(limit=None, offset=0, status=None, search=None, grading_status=None):
    """List exam attempts with optional status/search/grading filters and pagination, returning (items, total)."""
    where_clauses = []
    params = []

    if status and str(status).strip().upper() not in ("", "ALL"):
        where_clauses.append("ea.status = %s")
        params.append(str(status).strip().upper())

    if grading_status and str(grading_status).strip().lower() in ("graded", "pending_review"):
        where_clauses.append("s.grading_status = %s")
        params.append(str(grading_status).strip().lower())

    if search and str(search).strip():
        pattern = f"%{str(search).strip()}%"
        where_clauses.append(
            "(ea.user_id ILIKE %s OR ea.exam_id ILIKE %s OR CAST(ea.id AS TEXT) ILIKE %s OR COALESCE(ea.flag_reason, '') ILIKE %s)"
        )
        params.extend([pattern, pattern, pattern, pattern])

    where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""

    with db_cursor() as cur:
        cur.execute(
            f"""
            SELECT COUNT(*)
            FROM exam_attempts ea
            LEFT JOIN submissions s ON s.attempt_id = ea.id
            {where_sql}
            """,
            tuple(params),
        )
        total_count = int(cur.fetchone()[0])

        pagination_sql = ""
        query_params = list(params)
        if limit is not None:
            pagination_sql = "LIMIT %s OFFSET %s"
            query_params.extend([int(limit), max(0, int(offset or 0))])
        elif offset:
            pagination_sql = "OFFSET %s"
            query_params.append(max(0, int(offset)))

        cur.execute(
            f"""
            SELECT
                ea.id,
                ea.user_id,
                ea.exam_id,
                ea.cheating_score,
                ea.status,
                ea.started_at,
                ea.ended_at,
                ea.face_embedding IS NOT NULL AS face_registered,
                ea.frames_analyzed,
                ea.liveness_verified,
                ea.flag_reason,
                ea.reviewed_by,
                ea.review_note,
                ea.reviewed_at,
                s.score AS exam_score,
                s.total_questions,
                s.submitted_at,
                s.earned_points,
                s.max_points,
                s.grading_status,
                s.graded_by,
                s.graded_at
            FROM exam_attempts ea
            LEFT JOIN submissions s ON s.attempt_id = ea.id
            {where_sql}
            ORDER BY ea.started_at DESC, ea.id DESC
            {pagination_sql}
            """,
            tuple(query_params),
        )
        rows = cur.fetchall()

        counts_by_attempt = defaultdict(dict)
        if rows:
            attempt_ids = [r[0] for r in rows]
            cur.execute(
                """
                SELECT attempt_id, event_type, COUNT(*)
                FROM cheating_events
                WHERE attempt_id = ANY(%s)
                GROUP BY attempt_id, event_type
                """,
                (attempt_ids,),
            )
            for aid, event_type, count in cur.fetchall():
                counts_by_attempt[aid][event_type] = int(count)

        results = []
        for r in rows:
            (
                attempt_id,
                user_id,
                exam_id,
                score,
                row_status,
                started_at,
                ended_at,
                face_registered,
                frames_analyzed,
                liveness_verified,
                persisted_flag_reason,
                reviewed_by,
                review_note,
                reviewed_at,
                exam_score,
                total_questions,
                submitted_at,
                earned_points,
                max_points,
                row_grading_status,
                graded_by,
                graded_at,
            ) = r
            event_counts = counts_by_attempt.get(attempt_id, {})
            total_events = sum(event_counts.values())
            submission = None
            if exam_score is not None and total_questions is not None:
                submission = {
                    "score": exam_score,
                    "total_questions": total_questions,
                    "percentage": _compute_submission_percentage(
                        exam_score, total_questions, earned_points, max_points
                    ),
                    "earned_points": float(earned_points) if earned_points is not None else float(exam_score),
                    "max_points": float(max_points) if max_points is not None else float(total_questions),
                    "grading_status": row_grading_status or "graded",
                    "graded_by": graded_by,
                    "graded_at": graded_at.isoformat() if graded_at else None,
                    "submitted_at": submitted_at.isoformat() if submitted_at else None,
                }
            results.append({
                "id": attempt_id,
                "user_id": user_id,
                "exam_id": exam_id,
                "cheating_score": score,
                "status": row_status,
                "started_at": started_at.isoformat() if started_at else None,
                "ended_at": ended_at.isoformat() if ended_at else None,
                "face_registered": bool(face_registered),
                "frames_analyzed": int(frames_analyzed or 0),
                "liveness_verified": bool(liveness_verified),
                "reviewed_by": reviewed_by,
                "review_note": review_note,
                "reviewed_at": reviewed_at.isoformat() if reviewed_at else None,
                "submission": submission,
                "event_count": total_events,
                "event_counts": event_counts,
                "flag_reason": persisted_flag_reason or summarize_attempt_reason(row_status, score, event_counts),
            })
        return results, total_count


def list_attempts():
    items, _ = list_attempts_paginated()
    return items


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
                ea.frames_analyzed,
                ea.liveness_verified,
                ea.flag_reason,
                ea.reviewed_by,
                ea.review_note,
                ea.reviewed_at,
                s.score AS exam_score,
                s.total_questions,
                s.submitted_at,
                ea.max_frame_gap_seconds,
                s.answers,
                s.question_grades,
                s.earned_points,
                s.max_points,
                s.grading_status,
                s.graded_by,
                s.graded_at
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
        persisted_flag_reason = attempt[9]
        submission = None
        if attempt[13] is not None and attempt[14] is not None:
            total_q = attempt[14]
            earned_pts = attempt[19]
            max_pts = attempt[20]
            submission = {
                "score": attempt[13],
                "total_questions": total_q,
                "percentage": _compute_submission_percentage(
                    attempt[13], total_q, earned_pts, max_pts
                ),
                "answers": _parse_json_field(attempt[17], {}),
                "question_grades": _parse_json_field(attempt[18], {}),
                "earned_points": float(earned_pts) if earned_pts is not None else float(attempt[13]),
                "max_points": float(max_pts) if max_pts is not None else float(total_q),
                "grading_status": attempt[21] or "graded",
                "graded_by": attempt[22],
                "graded_at": attempt[23].isoformat() if attempt[23] else None,
                "submitted_at": attempt[15].isoformat() if attempt[15] else None,
            }

        exam_questions = []
        if submission is not None:
            try:
                from services.exam_service import get_exam_questions

                exam_questions = (
                    get_exam_questions(attempt[1], include_answers=True, attempt_id=attempt_id)
                    or []
                )
            except Exception:  # noqa: BLE001
                exam_questions = []

        storage = get_storage_service()
        resolve_url = getattr(storage, "resolve_evidence_url", None)

        resolved_events = []
        for e in events:
            raw_url = e[2]
            evidence_url = (
                resolve_url(raw_url)
                if (raw_url and callable(resolve_url))
                else raw_url
            )
            resolved_events.append({
                "event_type": e[0],
                "weight": e[1],
                "evidence_url": evidence_url,
                "details": e[3],
                "time": e[4].isoformat() if e[4] else None,
            })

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
                "frames_analyzed": int(attempt[7] or 0),
                "max_frame_gap_seconds": round(float(attempt[16] or 0.0), 1),
                "liveness_verified": bool(attempt[8]),
                "reviewed_by": attempt[10],
                "review_note": attempt[11],
                "reviewed_at": attempt[12].isoformat() if attempt[12] else None,
                "submission": submission,
                "event_count": len(events),
                "event_counts": event_counts,
                "flag_reason": persisted_flag_reason or summarize_attempt_reason(status, score, event_counts),
            },
            "events": resolved_events,
            "questions": exam_questions,
        }


def list_pending_grading():
    """Return all submissions awaiting manual grading review."""
    with db_cursor() as cur:
        cur.execute(
            """
            SELECT
                s.attempt_id,
                ea.user_id,
                ea.exam_id,
                COALESCE(e.title, ea.exam_id) AS exam_title,
                ea.status,
                s.score,
                s.total_questions,
                s.earned_points,
                s.max_points,
                s.grading_status,
                s.question_grades,
                s.submitted_at
            FROM submissions s
            JOIN exam_attempts ea ON ea.id = s.attempt_id
            LEFT JOIN exams e ON e.id = ea.exam_id
            WHERE s.grading_status = 'pending_review'
            ORDER BY s.submitted_at ASC, s.id ASC
            """
        )
        rows = cur.fetchall()

    items = []
    for r in rows:
        q_grades = _parse_json_field(r[10], {})
        pending_count = sum(
            1
            for g in q_grades.values()
            if isinstance(g, dict) and g.get("status") == "pending_manual"
        )
        items.append({
            "attempt_id": r[0],
            "user_id": r[1],
            "exam_id": r[2],
            "exam_title": r[3],
            "status": r[4],
            "score": r[5],
            "total_questions": r[6],
            "earned_points": float(r[7]) if r[7] is not None else float(r[5] or 0),
            "max_points": float(r[8]) if r[8] is not None else float(r[6] or 0),
            "grading_status": r[9] or "pending_review",
            "pending_count": pending_count,
            "question_grades": q_grades,
            "submitted_at": r[11].isoformat() if r[11] else None,
        })
    return items


def grade_submission_manual(attempt_id, grades_input, grader_email):
    """Save admin manual grades & feedback for a submission, recalculate totals, and return updated details."""
    if not isinstance(grades_input, dict) or not grades_input:
        raise ValueError("grades must be a non-empty object mapping question keys to score & feedback")

    with db_cursor(commit=True) as cur:
        cur.execute(
            """
            SELECT s.id, s.question_grades, s.answers, ea.exam_id
            FROM submissions s
            JOIN exam_attempts ea ON ea.id = s.attempt_id
            WHERE s.attempt_id = %s
            FOR UPDATE OF s
            """,
            (attempt_id,),
        )
        row = cur.fetchone()
        if not row:
            return None

        question_grades = _parse_json_field(row[1], {})
        answers = _parse_json_field(row[2], {})
        exam_id = row[3]

        if not question_grades:
            try:
                from services.exam_service import grade_exam_answers

                baseline = grade_exam_answers(exam_id, answers, attempt_id=attempt_id)
                question_grades = baseline.get("question_grades") or {}
            except Exception:  # noqa: BLE001
                question_grades = {}

        updated_grades = dict(question_grades)
        for raw_key, entry in grades_input.items():
            q_key = str(raw_key)
            if q_key not in updated_grades:
                raise ValueError(f"Unknown question key '{q_key}' for this submission")
            if not isinstance(entry, dict):
                raise ValueError(f"Grade entry for question '{q_key}' must be an object")

            existing_entry = dict(updated_grades[q_key])
            max_pts = float(existing_entry.get("max_points", 1) or 0)
            raw_earned = entry.get("earned_points")
            if isinstance(raw_earned, bool) or raw_earned is None:
                raise ValueError(f"earned_points for question '{q_key}' must be a number")
            try:
                earned_val = float(raw_earned)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"earned_points for question '{q_key}' must be a number") from exc
            if not math.isfinite(earned_val) or earned_val < 0 or earned_val > max_pts:
                raise ValueError(
                    f"earned_points for question '{q_key}' must be between 0 and {max_pts:g}"
                )

            raw_feedback = entry.get("feedback", existing_entry.get("feedback", ""))
            if raw_feedback is not None and not isinstance(raw_feedback, str):
                raise ValueError(f"feedback for question '{q_key}' must be a string")
            feedback = str(raw_feedback or "").strip()
            if len(feedback) > 2000:
                raise ValueError(f"feedback for question '{q_key}' must not exceed 2000 characters")

            existing_entry["earned_points"] = round(earned_val, 2)
            existing_entry["feedback"] = feedback
            existing_entry["status"] = "manually_graded"
            updated_grades[q_key] = existing_entry

        total_earned = round(
            sum(float(g.get("earned_points", 0) or 0) for g in updated_grades.values()),
            2,
        )
        total_max = round(
            sum(float(g.get("max_points", 0) or 0) for g in updated_grades.values()),
            2,
        )
        still_pending = any(
            isinstance(g, dict) and g.get("status") == "pending_manual"
            for g in updated_grades.values()
        )
        new_grading_status = "pending_review" if still_pending else "graded"
        full_credit_count = sum(
            1
            for g in updated_grades.values()
            if isinstance(g, dict)
            and float(g.get("max_points", 0) or 0) > 0
            and float(g.get("earned_points", 0) or 0) >= float(g.get("max_points", 0) or 0)
        )

        cur.execute(
            """
            UPDATE submissions
            SET question_grades = %s,
                earned_points = %s,
                max_points = %s,
                score = %s,
                grading_status = %s,
                graded_by = %s,
                graded_at = NOW()
            WHERE attempt_id = %s
            """,
            (
                json.dumps(updated_grades),
                total_earned,
                total_max,
                full_credit_count,
                new_grading_status,
                grader_email,
                attempt_id,
            ),
        )

    return get_attempt_details(attempt_id)


def review_attempt(attempt_id, new_status, reviewer_email, review_note=""):
    """Record an admin/proctor review decision and override status + flag_reason."""
    cleaned_status = str(new_status or "").strip().upper()
    if cleaned_status not in REVIEWABLE_STATUSES:
        raise ValueError("status must be one of: COMPLETED, FLAGGED, TERMINATED")

    cleaned_note = str(review_note or "").strip()
    if len(cleaned_note) > 1000:
        raise ValueError("review_note must not exceed 1000 characters")

    if cleaned_status == "COMPLETED":
        reason_prefix = "Reviewed & cleared by admin"
    elif cleaned_status == "TERMINATED":
        reason_prefix = "Reviewed & confirmed violation by admin"
    else:
        reason_prefix = "Reviewed & kept flagged by admin"

    reason = f"{reason_prefix}: {cleaned_note}" if cleaned_note else reason_prefix

    with db_cursor(commit=True) as cur:
        cur.execute(
            """
            UPDATE exam_attempts
            SET status = %s,
                reviewed_by = %s,
                review_note = %s,
                reviewed_at = NOW(),
                flag_reason = %s,
                ended_at = COALESCE(ended_at, NOW())
            WHERE id = %s
            RETURNING id
            """,
            (cleaned_status, reviewer_email, cleaned_note or None, reason, attempt_id),
        )
        if cur.fetchone() is None:
            return None

    return get_attempt_details(attempt_id)
