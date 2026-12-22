import csv
import io
import logging

from flask import Blueprint, Response, jsonify, request

from db.attempts import (
    auto_flag_abandoned_attempts,
    get_attempt_details,
    list_attempt_events,
    list_attempts,
)
from routes import api_error
from services.auth_service import require_auth, require_role
from services.exam_service import create_exam_with_questions, list_available_exams

logger = logging.getLogger(__name__)

admin_bp = Blueprint("admin", __name__, url_prefix="/admin")


@admin_bp.route("/attempts", methods=["GET"])
@require_auth
@require_role("admin")
def admin_attempts():
    return jsonify(list_attempts())


@admin_bp.route("/attempts/export", methods=["GET"])
@admin_bp.route("/attempts/export.csv", methods=["GET"])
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
        return api_error(404, "NOT_FOUND", "Attempt not found")
    return jsonify(details)


@admin_bp.route("/exams", methods=["GET"])
@require_auth
@require_role("admin")
def admin_list_exams():
    return jsonify({"exams": list_available_exams(include_inactive=True)})


@admin_bp.route("/exams", methods=["POST"])
@require_auth
@require_role("admin")
def admin_create_exam():
    body = request.get_json(silent=True) or {}
    try:
        created = create_exam_with_questions(
            exam_id=body.get("exam_id"),
            title=body.get("title"),
            description=body.get("description", ""),
            duration_seconds=body.get("duration_seconds", 1800),
            questions=body.get("questions"),
        )
    except ValueError as exc:
        return api_error(400, "VALIDATION_ERROR", str(exc))
    return jsonify({"exam": created}), 201
