import csv
import io
import logging

from db.attempts import (
    auto_flag_abandoned_attempts,
    count_ongoing_attempts_for_exam,
    get_attempt_details,
    grade_submission_manual,
    list_attempt_events,
    list_attempts_paginated,
    list_pending_grading,
    review_attempt,
)
from flask import Blueprint, Response, g, jsonify, request
from services.auth_service import require_auth, require_role
from services.exam_service import (
    ExamAlreadyExistsError,
    create_exam_with_questions,
    deactivate_exam,
    exam_exists,
    get_exam_detail,
    list_available_exams,
    update_exam_with_questions,
    validate_exam_id,
)
from services.proctoring_service import clear_attempt_state, flush_pending_frames

from routes import api_error

logger = logging.getLogger(__name__)

admin_bp = Blueprint("admin", __name__, url_prefix="/admin")

_VALID_STATUS_FILTERS = frozenset({"ONGOING", "COMPLETED", "FLAGGED", "TERMINATED"})
_VALID_GRADING_STATUS_FILTERS = frozenset({"graded", "pending_review"})
_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r", "\n")


def _sanitize_csv_cell(value):
    """Neutralize spreadsheet formula injection characters at the start of string cells."""
    if value is None:
        return ""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value
    text = str(value)
    if text.startswith(_CSV_FORMULA_PREFIXES) or text.lstrip().startswith(("=", "+", "-", "@")):
        return f"'{text}"
    return text


@admin_bp.route("/attempts", methods=["GET"])
@require_auth
@require_role("admin")
def admin_attempts():
    limit_raw = request.args.get("limit")
    offset_raw = request.args.get("offset")
    status_raw = (request.args.get("status") or "").strip().upper()
    search = (request.args.get("search") or "").strip() or None

    limit = None
    if limit_raw is not None and str(limit_raw).strip() != "":
        try:
            limit = int(limit_raw)
        except (TypeError, ValueError):
            return api_error(400, "BAD_REQUEST", "limit must be a positive integer")
        if limit < 1:
            return api_error(400, "BAD_REQUEST", "limit must be >= 1")
        limit = min(limit, 500)

    offset = 0
    if offset_raw is not None and str(offset_raw).strip() != "":
        try:
            offset = int(offset_raw)
        except (TypeError, ValueError):
            return api_error(400, "BAD_REQUEST", "offset must be a non-negative integer")
        if offset < 0:
            return api_error(400, "BAD_REQUEST", "offset must be >= 0")

    status = None
    if status_raw and status_raw != "ALL":
        if status_raw not in _VALID_STATUS_FILTERS:
            return api_error(400, "BAD_REQUEST", f"Invalid status filter: {status_raw}")
        status = status_raw

    grading_status_raw = (request.args.get("grading_status") or "").strip().lower()
    grading_status = None
    if grading_status_raw and grading_status_raw != "all":
        if grading_status_raw not in _VALID_GRADING_STATUS_FILTERS:
            return api_error(
                400,
                "BAD_REQUEST",
                f"Invalid grading_status filter: {grading_status_raw}",
            )
        grading_status = grading_status_raw

    kwargs = {
        "limit": limit,
        "offset": offset,
        "status": status,
        "search": search,
    }
    if grading_status is not None:
        kwargs["grading_status"] = grading_status

    items, total = list_attempts_paginated(**kwargs)
    resp = jsonify(items)
    resp.headers["X-Total-Count"] = str(total)
    return resp


@admin_bp.route("/attempts/export", methods=["GET"])
@admin_bp.route("/attempts/export.csv", methods=["GET"])
@require_auth
@require_role("admin")
def export_attempts_csv():
    status_raw = (request.args.get("status") or "").strip().upper()
    status = status_raw if (status_raw and status_raw in _VALID_STATUS_FILTERS) else None
    search = (request.args.get("search") or "").strip() or None

    attempts, _ = list_attempts_paginated(status=status, search=search)
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "attempt_id",
        "user_id",
        "exam_id",
        "status",
        "cheating_score",
        "event_count",
        "frames_analyzed",
        "liveness_verified",
        "flag_reason",
        "reviewed_by",
        "review_note",
        "started_at",
        "ended_at",
    ])
    for a in attempts:
        writer.writerow([
            _sanitize_csv_cell(a["id"]),
            _sanitize_csv_cell(a["user_id"]),
            _sanitize_csv_cell(a["exam_id"]),
            _sanitize_csv_cell(a["status"]),
            _sanitize_csv_cell(a["cheating_score"]),
            _sanitize_csv_cell(a["event_count"]),
            _sanitize_csv_cell(a.get("frames_analyzed", 0)),
            _sanitize_csv_cell(a.get("liveness_verified", False)),
            _sanitize_csv_cell(a["flag_reason"]),
            _sanitize_csv_cell(a.get("reviewed_by") or ""),
            _sanitize_csv_cell(a.get("review_note") or ""),
            _sanitize_csv_cell(a["started_at"]),
            _sanitize_csv_cell(a["ended_at"] or ""),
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


@admin_bp.route("/attempts/<int:attempt_id>/review", methods=["POST"])
@admin_bp.route("/attempt/<int:attempt_id>/review", methods=["POST"])
@require_auth
@require_role("admin")
def admin_review_attempt(attempt_id):
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return api_error(400, "VALIDATION_ERROR", "Request body must be a JSON object")

    new_status = body.get("status")
    review_note = body.get("review_note", "")
    if review_note is not None and not isinstance(review_note, str):
        return api_error(400, "VALIDATION_ERROR", "review_note must be a string")

    reviewer_email = (g.current_user or {}).get("email") or "admin"
    if str(new_status or "").strip().upper() in ("COMPLETED", "FLAGGED", "TERMINATED"):
        try:
            flush_pending_frames(attempt_id)
        except Exception as exc:
            logger.warning("Pending frame flush before admin review failed for attempt %s: %s", attempt_id, exc)
    try:
        updated = review_attempt(
            attempt_id=attempt_id,
            new_status=new_status,
            reviewer_email=reviewer_email,
            review_note=review_note or "",
        )
    except ValueError as exc:
        return api_error(400, "VALIDATION_ERROR", str(exc))

    if updated is None:
        return api_error(404, "NOT_FOUND", "Attempt not found")

    clear_attempt_state(attempt_id)
    return jsonify(updated)


@admin_bp.route("/grading/pending", methods=["GET"])
@require_auth
@require_role("admin")
def admin_pending_grading():
    items = list_pending_grading()
    return jsonify({"pending": items, "total": len(items)})


@admin_bp.route("/attempts/<int:attempt_id>/grade", methods=["POST"])
@require_auth
@require_role("admin")
def admin_grade_attempt(attempt_id):
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return api_error(400, "VALIDATION_ERROR", "Request body must be a JSON object")

    grades = body.get("grades")
    if grades is None:
        grades = body.get("question_grades")

    grader_email = (g.current_user or {}).get("email") or "admin"
    try:
        updated = grade_submission_manual(attempt_id, grades, grader_email)
    except ValueError as exc:
        return api_error(400, "VALIDATION_ERROR", str(exc))

    if updated is None:
        return api_error(404, "NOT_FOUND", "Submission not found for this attempt")

    return jsonify(updated)


@admin_bp.route("/exams", methods=["GET"])
@require_auth
@require_role("admin")
def admin_list_exams():
    return jsonify({"exams": list_available_exams(include_inactive=True)})


@admin_bp.route("/exams/<exam_id>", methods=["GET"])
@require_auth
@require_role("admin")
def admin_get_exam(exam_id):
    exam = get_exam_detail(exam_id, include_answers=True)
    if exam is None:
        return api_error(404, "EXAM_NOT_FOUND", f"Exam '{exam_id}' not found")
    return jsonify({"exam": exam})


@admin_bp.route("/exams", methods=["POST"])
@require_auth
@require_role("admin")
def admin_create_exam():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return api_error(400, "VALIDATION_ERROR", "Request body must be a JSON object")

    try:
        cleaned_id = validate_exam_id(body.get("exam_id"))
    except ValueError as exc:
        return api_error(400, "VALIDATION_ERROR", str(exc))

    if exam_exists(cleaned_id, require_active=False):
        return api_error(
            409,
            "EXAM_ALREADY_EXISTS",
            f"Exam '{cleaned_id}' already exists. Use PUT /admin/exams/{cleaned_id} to update it.",
        )

    try:
        created = create_exam_with_questions(
            exam_id=cleaned_id,
            title=body.get("title"),
            description=body.get("description", ""),
            duration_seconds=body.get("duration_seconds", 1800),
            questions=body.get("questions"),
            pool_size=body.get("pool_size"),
            shuffle_options=bool(body.get("shuffle_options", False)),
        )
    except ExamAlreadyExistsError as exc:
        return api_error(409, "EXAM_ALREADY_EXISTS", str(exc))
    except ValueError as exc:
        return api_error(400, "VALIDATION_ERROR", str(exc))
    return jsonify({"exam": created}), 201


@admin_bp.route("/exams/<exam_id>", methods=["PUT"])
@require_auth
@require_role("admin")
def admin_update_exam(exam_id):
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return api_error(400, "VALIDATION_ERROR", "Request body must be a JSON object")

    try:
        cleaned_id = validate_exam_id(exam_id)
    except ValueError as exc:
        return api_error(400, "VALIDATION_ERROR", str(exc))

    if not exam_exists(cleaned_id, require_active=False):
        return api_error(404, "EXAM_NOT_FOUND", f"Exam '{cleaned_id}' not found")

    if not bool(body.get("force", False)):
        ongoing_count = count_ongoing_attempts_for_exam(cleaned_id)
        if ongoing_count > 0:
            return api_error(
                409,
                "ONGOING_ATTEMPTS",
                f"Cannot modify exam '{cleaned_id}' while {ongoing_count} attempt(s) are in progress. Pass force=true to override.",
            )

    try:
        updated = update_exam_with_questions(
            exam_id=cleaned_id,
            title=body.get("title"),
            description=body.get("description", ""),
            duration_seconds=body.get("duration_seconds", 1800),
            questions=body.get("questions"),
            is_active=body.get("is_active"),
            pool_size=body.get("pool_size"),
            shuffle_options=bool(body.get("shuffle_options", False)),
        )
    except ValueError as exc:
        return api_error(400, "VALIDATION_ERROR", str(exc))
    except LookupError as exc:
        return api_error(404, "EXAM_NOT_FOUND", str(exc))

    return jsonify({"exam": updated})


@admin_bp.route("/exams/<exam_id>", methods=["DELETE"])
@require_auth
@require_role("admin")
def admin_delete_exam(exam_id):
    deactivated = deactivate_exam(exam_id)
    if not deactivated:
        return api_error(404, "EXAM_NOT_FOUND", f"Exam '{exam_id}' not found")
    return jsonify({
        "status": "DEACTIVATED",
        "exam_id": exam_id,
        "is_active": False,
    })
