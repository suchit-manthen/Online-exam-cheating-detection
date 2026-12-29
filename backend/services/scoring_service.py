from collections import Counter

from config import Config

# Default score thresholds (scaled for 30-pt limit; overridable via Config)
WARNING_THRESHOLD = Config.WARNING_SCORE_THRESHOLD
FLAG_THRESHOLD = Config.FLAG_SCORE_THRESHOLD
FINAL_WARNING_THRESHOLD = Config.FINAL_WARNING_SCORE_THRESHOLD

# Repeat-violation auto-termination rules (event_type -> count that terminates immediately)
REPEAT_TERMINATION_RULES = {
    "PHONE_DETECTED": 2,
    "MULTIPLE_FACES": 2,
    "FULLSCREEN_TERMINATED": 1,
}

# Server-side cumulative fullscreen exit limit (defeats client F5 refresh strike resets)
FULLSCREEN_EXIT_STRIKE_LIMIT = 3

# Soft behavioral signals (posture / gaze / brief absence) can flag an attempt for human
# review with snapshot proof, but NEVER trigger automatic termination on their own.
SOFT_BEHAVIORAL_EVENTS = frozenset({
    "LOOKING_LEFT",
    "LOOKING_RIGHT",
    "LOOKING_DOWN",
    "GAZE_LEFT",
    "GAZE_RIGHT",
    "NO_FACE",
})


def compute_warning_level(score, threshold=None, hard_score=None):
    """Map a cumulative cheating score to a frontend warning banner level."""
    limit = threshold if threshold is not None else Config.TERMINATION_SCORE_THRESHOLD
    warn_at = getattr(Config, "WARNING_SCORE_THRESHOLD", WARNING_THRESHOLD)
    flag_at = getattr(Config, "FLAG_SCORE_THRESHOLD", FLAG_THRESHOLD)
    final_at = getattr(Config, "FINAL_WARNING_SCORE_THRESHOLD", FINAL_WARNING_THRESHOLD)
    effective_term_score = hard_score if hard_score is not None else score
    if effective_term_score >= limit:
        return None
    if score >= final_at:
        return "FINAL_WARNING"
    if flag_at <= score < final_at:
        return "WARNING_YELLOW"
    if warn_at <= score < flag_at:
        return "WARNING"
    return None


def check_termination_reason(score, event_counts, threshold=None, hard_score=None):
    """Return a human-readable termination reason if hard score or repeat rules are breached."""
    limit = threshold if threshold is not None else Config.TERMINATION_SCORE_THRESHOLD
    reasons = []

    repeat_rules = {
        "PHONE_DETECTED": getattr(Config, "PHONE_REPEAT_LIMIT", REPEAT_TERMINATION_RULES["PHONE_DETECTED"]),
        "MULTIPLE_FACES": getattr(
            Config, "MULTIPLE_FACES_REPEAT_LIMIT", REPEAT_TERMINATION_RULES["MULTIPLE_FACES"]
        ),
        "FULLSCREEN_TERMINATED": REPEAT_TERMINATION_RULES["FULLSCREEN_TERMINATED"],
    }

    for event_type, max_count in repeat_rules.items():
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

    # Soft behavioral events alone never trigger automatic score termination.
    if hard_score is not None:
        if hard_score >= limit:
            reasons.append(f"Hard risk score reached limit ({hard_score}/{limit} pts)")
    else:
        non_zero_events = [evt for evt, cnt in (event_counts or {}).items() if cnt > 0]
        only_soft = bool(non_zero_events) and all(evt in SOFT_BEHAVIORAL_EVENTS for evt in non_zero_events)
        if not only_soft and score >= limit:
            reasons.append(f"Risk score reached limit ({score}/{limit} pts)")

    if not reasons:
        return None
    return "Terminated: " + "; ".join(reasons)


def compute_final_status(score, event_counts, threshold=None, hard_score=None):
    """Determine final attempt status on submit/end."""
    term_reason = check_termination_reason(
        score, event_counts, threshold=threshold, hard_score=hard_score
    )
    if term_reason:
        return "TERMINATED", term_reason
    flag_at = getattr(Config, "FLAG_SCORE_THRESHOLD", FLAG_THRESHOLD)
    if score >= flag_at:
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

    warn_at = getattr(Config, "WARNING_SCORE_THRESHOLD", WARNING_THRESHOLD)
    flag_at = getattr(Config, "FLAG_SCORE_THRESHOLD", FLAG_THRESHOLD)

    if status == "FLAGGED":
        if score >= flag_at:
            detail = f" — {summary}" if summary else ""
            return f"Flagged: High risk score ({score}/{limit} pts){detail}"
        if summary:
            return f"Flagged: Suspicious activity detected — {summary}"
        return "Flagged: Session abandoned before completion"

    if status == "ONGOING":
        if score >= warn_at:
            detail = f" — {summary}" if summary else ""
            return f"In progress (Warning level, {score} pts){detail}"
        if summary:
            return f"In progress ({score} pts) — {summary}"
        return "In progress — no violations so far"

    # COMPLETED
    if score >= warn_at and summary:
        return f"Completed with warnings ({score} pts) — {summary}"
    if summary:
        return f"Completed — minor events: {summary}"
    return "Clean session — no violations recorded"
