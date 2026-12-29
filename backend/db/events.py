import json
import logging

from config import Config
from services.scoring_service import (
    SOFT_BEHAVIORAL_EVENTS,
    check_termination_reason,
    compute_warning_level,
)

from db.connection import db_cursor

logger = logging.getLogger(__name__)


def get_event_weight(cur, event_type):
    cur.execute(
        "SELECT weight FROM event_weights WHERE event_type = %s",
        (event_type,)
    )
    row = cur.fetchone()
    return row[0] if row else 1


def _fetch_event_stats(cur, attempt_id):
    cur.execute(
        """
        SELECT event_type, COUNT(*), COALESCE(SUM(weight), 0)
        FROM cheating_events
        WHERE attempt_id = %s
        GROUP BY event_type
        """,
        (attempt_id,)
    )
    counts = {}
    hard_score = 0
    for event_type, cnt, total_weight in cur.fetchall():
        counts[event_type] = int(cnt)
        if event_type not in SOFT_BEHAVIORAL_EVENTS:
            hard_score += int(total_weight or 0)
    return counts, hard_score


def log_event_and_evaluate(event_type, attempt_id, threshold=None, evidence_url=None, details=None):
    """
    Atomically validate the attempt, insert the cheating event (with optional evidence
    thumbnail URL & structured JSONB details), increment score, check score &
    repeat-violation termination thresholds, update last_heartbeat_at, and terminate
    immediately if any threshold is breached.
    """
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
            logger.warning("Attempt %s not found when logging %s", attempt_id, event_type)
            return {
                "found": False,
                "status": None,
                "warning": None,
                "termination_reason": None,
                "cheating_score": None,
                "weight": 0,
            }

        current_score, current_status = row

        if current_status in ("TERMINATED", "COMPLETED", "FLAGGED"):
            logger.debug("Skipped %s for attempt %s (already %s)", event_type, attempt_id, current_status)
            return {
                "found": True,
                "status": current_status,
                "warning": compute_warning_level(current_score, limit),
                "termination_reason": (
                    "Exam session has already been terminated."
                    if current_status == "TERMINATED"
                    else None
                ),
                "cheating_score": current_score,
                "weight": 0,
            }

        weight = get_event_weight(cur, event_type)

        details_json = json.dumps(details) if details is not None else None
        cur.execute(
            """
            INSERT INTO cheating_events (attempt_id, event_type, weight, evidence_url, details, created_at)
            VALUES (%s, %s, %s, %s, %s, NOW())
            """,
            (attempt_id, event_type, weight, evidence_url, details_json)
        )

        new_score = current_score + weight
        event_counts, hard_score = _fetch_event_stats(cur, attempt_id)
        term_reason = check_termination_reason(
            new_score, event_counts, threshold=limit, hard_score=hard_score
        )
        new_status = None

        if term_reason and current_status == "ONGOING":
            new_status = "TERMINATED"
            cur.execute(
                """
                UPDATE exam_attempts
                SET cheating_score = %s,
                    status = %s,
                    flag_reason = %s,
                    ended_at = NOW(),
                    last_heartbeat_at = NOW()
                WHERE id = %s
                """,
                (new_score, new_status, term_reason, attempt_id)
            )
        else:
            cur.execute(
                """
                UPDATE exam_attempts
                SET cheating_score = %s,
                    last_heartbeat_at = NOW()
                WHERE id = %s
                """,
                (new_score, attempt_id)
            )

        logger.info(
            "Logged %s (+%s) for attempt %s (score=%s, hard_score=%s, status=%s)",
            event_type, weight, attempt_id, new_score, hard_score, new_status or current_status
        )

        result = {
            "found": True,
            "status": new_status,
            "warning": compute_warning_level(new_score, limit, hard_score=hard_score),
            "termination_reason": term_reason,
            "cheating_score": new_score,
            "hard_score": hard_score,
            "weight": weight,
        }

    if result["status"] == "TERMINATED":
        try:
            from services.partner_service import dispatch_partner_webhook

            dispatch_partner_webhook(
                attempt_id,
                "session.terminated",
                {
                    "status": "TERMINATED",
                    "cheating_score": result["cheating_score"],
                    "hard_score": result["hard_score"],
                    "termination_reason": result["termination_reason"],
                    "trigger_event": event_type,
                },
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to dispatch session.terminated webhook for attempt %s: %s", attempt_id, exc)

    return result


def log_event(event_type, attempt_id):
    """Backwards-compatible wrapper around atomic log_event_and_evaluate()."""
    return log_event_and_evaluate(event_type, attempt_id)
