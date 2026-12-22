from config import Config


def compute_warning_level(score, threshold=None):
    """Map a cumulative cheating score to a frontend warning banner level."""
    limit = threshold if threshold is not None else Config.TERMINATION_SCORE_THRESHOLD
    if score >= limit:
        return None
    if 12 <= score < limit:
        return "FINAL_WARNING"
    if 8 <= score < 12:
        return "WARNING_YELLOW"
    if 5 <= score < 8:
        return "WARNING"
    return None
