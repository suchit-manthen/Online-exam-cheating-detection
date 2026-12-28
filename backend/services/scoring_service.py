from collections import Counter

from config import Config

# Score thresholds
WARNING_THRESHOLD = 5
FLAG_THRESHOLD = 8
FINAL_WARNING_THRESHOLD = 12

# Repeat-violation auto-termination rules (event_type -> count that terminates immediately)
REPEAT_TERMINATION_RULES = {
    "PHONE_DETECTED": 2,
    "MULTIPLE_FACES": 2,
    "FULLSCREEN_TERMINATED": 1,
}

# Server-side cumulative fullscreen exit limit (defeats client F5 refresh strike resets)
FULLSCREEN_EXIT_STRIKE_LIMIT = 3


def compute_warning_level(score, threshold=None):
    """Map a cumulative cheating score to a frontend warning banner level."""
    limit = threshold if threshold is not None else Config.TERMINATION_SCORE_THRESHOLD
    if score >= limit:
        return None
    if FINAL_WARNING_THRESHOLD <= score < limit:
        return "FINAL_WARNING"
    if FLAG_THRESHOLD <= score < FINAL_WARNING_THRESHOLD:
        return "WARNING_YELLOW"
    if WARNING_THRESHOLD <= score < FLAG_THRESHOLD:
        return "WARNING"
    return None


def check_termination_reason(score, event_counts, threshold=None):
    """Return a human-readable termination reason if score or repeat rules are breached."""
    limit = threshold if threshold is not None else Config.TERMINATION_SCORE_THRESHOLD
    reasons = []

    for event_type, max_count in REPEAT_TERMINATION_RULES.items():
        count = event_counts.get(event_type, 0)
        if count >= max_count:
            label = event_type.replace("_", " ").title()
            reasons.append(f"Repeated {label} ({count}x)")

    fullscreen_exits = (
        event_counts.get("FULLSCREEN_EXIT_WARNING", 0)
        + event_counts.get("FULLSCREEN_EXIT_REPEAT", 0)
    )
    if (
        fullscreen_exits >= FULLSCREEN_EXIT_STRIKE_LIMIT
        and event_counts.get("FULLSCREEN_TERMINATED", 0) < 1
    ):
        reasons.append(f"Repeated Fullscreen Exit ({fullscreen_exits}x)")

    if event_counts.get("FACE_MISMATCH", 0) >= 1:
        reasons.append("Repeated Identity Mismatch")

    if score >= limit:
        reasons.append(f"Risk score reached limit ({score}/{limit} pts)")

    if not reasons:
        return None
    return "Terminated: " + "; ".join(reasons)


def compute_final_status(score, event_counts, threshold=None):
    """Determine final attempt status on submit/end."""
    term_reason = check_termination_reason(score, event_counts, threshold=threshold)
    if term_reason:
        return "TERMINATED", term_reason
    if score >= FLAG_THRESHOLD:
        return "FLAGGED", None
    return "COMPLETED", None


def summarize_event_counts(event_counts, top_n=3):
    """Format top event counts like 'PHONE DETECTED (2x), LOOKING LEFT (1x)'."""
    if not event_counts:
        return ""
    most_common = Counter(event_counts).most_common(top_n)
    return ", ".join(f"{evt.replace('_', ' ')} ({cnt}x)" for evt, cnt in most_common)


def summarize_attempt_reason(status, score, event_counts, threshold=None):
    """Build a clear admin-facing explanation for why an attempt has its status."""
    limit = threshold if threshold is not None else Config.TERMINATION_SCORE_THRESHOLD
    summary = summarize_event_counts(event_counts)

    if status == "TERMINATED":
        reason = check_termination_reason(score, event_counts, threshold=limit)
        if reason:
            return reason
        return f"Terminated due to integrity breach (score {score}/{limit} pts)"

    if status == "FLAGGED":
        if score >= FLAG_THRESHOLD:
            detail = f" — {summary}" if summary else ""
            return f"Flagged: High risk score ({score}/{limit} pts){detail}"
        if summary:
            return f"Flagged: Suspicious activity detected — {summary}"
        return "Flagged: Session abandoned before completion"

    if status == "ONGOING":
        if score >= WARNING_THRESHOLD:
            detail = f" — {summary}" if summary else ""
            return f"In progress (Warning level, {score} pts){detail}"
        if summary:
            return f"In progress ({score} pts) — {summary}"
        return "In progress — no violations so far"

    # COMPLETED
    if score >= WARNING_THRESHOLD and summary:
        return f"Completed with warnings ({score} pts) — {summary}"
    if summary:
        return f"Completed — minor events: {summary}"
    return "Clean session — no violations recorded"
