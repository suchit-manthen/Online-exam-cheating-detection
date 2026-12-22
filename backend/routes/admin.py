import csv
import io
import logging

from flask import Blueprint, Response, jsonify

from db.attempts import (
    auto_flag_abandoned_attempts,
    get_attempt_details,
    list_attempt_events,
    list_attempts,
)
from services.auth_service import require_auth, require_role

logger = logging.getLogger(__name__)

admin_bp = Blueprint("admin", __name__, url_prefix="/admin")


@admin_bp.route("/attempts", methods=["GET"])
@require_auth
@require_role("admin")
def admin_attempts():
    return jsonify(list_attempts())


@admin_bp.route("/attempts/export", methods=["GET"])
@require_auth
@require_role("admin")
def export_attempts_csv():
    attempts = list_attempts()
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "attempt_id",
        "user_id",
        "exam_id",
        "status",
        "cheating_score",
        "event_count",
        "flag_reason",
        "started_at",
        "ended_at",
    ])
    for a in attempts:
        writer.writerow([
            a["id"],
            a["user_id"],
            a["exam_id"],
            a["status"],
            a["cheating_score"],
            a["event_count"],
            a["flag_reason"],
            a["started_at"],
            a["ended_at"] or "",
        ])

    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=exam_attempts.csv"},
    )


@admin_bp.route("/attempts/flag-abandoned", methods=["POST"])
@require_auth
@require_role("admin")
def flag_abandoned():
    flagged_count = auto_flag_abandoned_attempts()
    logger.info("Flagged %s abandoned exam attempts", flagged_count)
    return jsonify({"flagged": flagged_count})


@admin_bp.route("/attempt/<int:attempt_id>", methods=["GET"])
@require_auth
@require_role("admin")
def admin_attempt_events(attempt_id):
    return jsonify(list_attempt_events(attempt_id))


@admin_bp.route("/attempt/<int:attempt_id>/details", methods=["GET"])
@require_auth
@require_role("admin")
def admin_attempt_details(attempt_id):
    details = get_attempt_details(attempt_id)
    if details is None:
        return jsonify({"error": {"code": "NOT_FOUND", "message": "Attempt not found"}}), 404
    return jsonify(details)
