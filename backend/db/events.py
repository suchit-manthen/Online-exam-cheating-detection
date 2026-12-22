import logging

from config import Config
from db.connection import db_cursor
from services.scoring_service import compute_warning_level

logger = logging.getLogger(__name__)


def get_event_weight(cur, event_type):
    cur.execute(
        "SELECT weight FROM event_weights WHERE event_type = %s",
        (event_type,)
    )
    row = cur.fetchone()
    return row[0] if row else 1


def log_event_and_evaluate(event_type, attempt_id, threshold=None):
    """
    Atomically validate the attempt, insert the cheating event, increment score,
    update last_heartbeat_at, and terminate the attempt if the threshold is reached.
    Uses SELECT ... FOR UPDATE to avoid score/status race conditions.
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
            return {"found": False, "status": None, "warning": None, "cheating_score": None, "weight": 0}

        current_score, current_status = row

        if current_status in ("TERMINATED", "COMPLETED"):
            logger.debug("Skipped %s for attempt %s (already %s)", event_type, attempt_id, current_status)
            return {
                "found": True,
                "status": None,
                "warning": compute_warning_level(current_score, limit),
                "cheating_score": current_score,
                "weight": 0,
            }

        weight = get_event_weight(cur, event_type)

        cur.execute(
            """
            INSERT INTO cheating_events (attempt_id, event_type, weight, created_at)
            VALUES (%s, %s, %s, NOW())
            """,
            (attempt_id, event_type, weight)
        )

        new_score = current_score + weight
        new_status = None

        if new_score >= limit and current_status == "ONGOING":
            new_status = "TERMINATED"
            cur.execute(
                """
                UPDATE exam_attempts
                SET cheating_score = %s,
                    status = %s,
                    ended_at = NOW(),
                    last_heartbeat_at = NOW()
                WHERE id = %s
                """,
                (new_score, new_status, attempt_id)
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

        logger.info("Logged %s (+%s) for attempt %s (score=%s, status=%s)",
                    event_type, weight, attempt_id, new_score, new_status or current_status)

        return {
            "found": True,
            "status": new_status,
            "warning": compute_warning_level(new_score, limit),
            "cheating_score": new_score,
            "weight": weight,
        }


def log_event(event_type, attempt_id):
    """Backwards-compatible wrapper around atomic log_event_and_evaluate()."""
    return log_event_and_evaluate(event_type, attempt_id)
