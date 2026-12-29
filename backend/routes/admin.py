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
from services.import_service import (
    get_import_template,
    parse_and_validate_import,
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

    sub = (updated.get("attempt") or {}).get("submission")
    if sub is not None:
        try:
            from services.lti_service import sync_lti_grade

            sync_lti_grade(
                attempt_id=attempt_id,
                score_given=sub.get("earned_points", sub.get("score", 0)),
                score_maximum=sub.get("max_points", sub.get("total_questions", 0)),
                proctoring_status=(updated.get("attempt") or {}).get("status", "COMPLETED"),
                grading_status=sub.get("grading_status", "graded"),
            )
        except Exception as exc:
            logger.warning(
                "LTI grade sync hook failed safely on manual grade for attempt %s: %s",
                attempt_id,
                exc,
            )

    return jsonify(updated)


@admin_bp.route("/exams", methods=["GET"])
@require_auth
@require_role("admin")
def admin_list_exams():
    return jsonify({"exams": list_available_exams(include_inactive=True)})


def _extract_import_request():
    """Extract (content, fmt, overrides, mode, force) from JSON or multipart form request."""
    if request.files and "file" in request.files:
        uploaded = request.files["file"]
        raw_bytes = uploaded.read()
        try:
            content = raw_bytes.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ValueError("Uploaded file must be UTF-8 encoded text") from exc
        data = request.form or {}
    else:
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            raise ValueError("Request body must be a JSON object or multipart file upload")
        content = data.get("content")
        if not isinstance(content, str):
            raise ValueError("'content' string or uploaded 'file' is required")

    fmt = str(data.get("format") or "auto").strip().lower() or "auto"
    mode = str(data.get("mode") or "create").strip().lower() or "create"
    force_raw = data.get("force", False)
    if isinstance(force_raw, str):
        force = force_raw.strip().lower() in ("true", "1", "yes")
    else:
        force = bool(force_raw)

    overrides = {}
    for key in ("exam_id", "title", "description", "duration_seconds", "pool_size"):
        val = data.get(key)
        if val is not None and str(val).strip() != "":
            if key in ("duration_seconds", "pool_size"):
                try:
                    overrides[key] = int(val)
                except (TypeError, ValueError) as exc:
                    raise ValueError(f"{key} must be an integer") from exc
            else:
                overrides[key] = val
    if "shuffle_options" in data and data.get("shuffle_options") is not None:
        so = data.get("shuffle_options")
        if isinstance(so, str):
            overrides["shuffle_options"] = so.strip().lower() in ("true", "1", "yes")
        else:
            overrides["shuffle_options"] = bool(so)

    return content, fmt, overrides, mode, force


@admin_bp.route("/exams/import/template", methods=["GET"])
@require_auth
@require_role("admin")
def admin_import_template():
    fmt = (request.args.get("format") or "csv").strip().lower()
    try:
        content, mimetype, filename = get_import_template(fmt)
    except ValueError as exc:
        return api_error(400, "VALIDATION_ERROR", str(exc))

    return Response(
        content,
        mimetype=mimetype,
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@admin_bp.route("/exams/import/preview", methods=["POST"])
@require_auth
@require_role("admin")
def admin_import_preview():
    try:
        content, fmt, overrides, _mode, _force = _extract_import_request()
        preview = parse_and_validate_import(content, fmt=fmt)
    except ValueError as exc:
        return api_error(400, "VALIDATION_ERROR", str(exc))

    merged_meta = dict(preview.get("exam_meta") or {})
    merged_meta.update(overrides)
    preview["exam_meta"] = merged_meta
    return jsonify(preview)


@admin_bp.route("/exams/import", methods=["POST"])
@require_auth
@require_role("admin")
def admin_import_commit():
    try:
        content, fmt, overrides, mode, force = _extract_import_request()
        if mode not in ("create", "append", "replace"):
            return api_error(
                400,
                "VALIDATION_ERROR",
                f"Invalid import mode '{mode}'. Expected 'create', 'append', or 'replace'.",
            )
        preview = parse_and_validate_import(content, fmt=fmt)
    except ValueError as exc:
        return api_error(400, "VALIDATION_ERROR", str(exc))

    if preview["error_count"] > 0 or preview["valid_count"] == 0:
        msg = (
            f"Import validation failed with {preview['error_count']} error(s)."
            if preview["error_count"] > 0
            else "No valid questions found to import."
        )
        return jsonify({
            "error": {
                "code": "VALIDATION_ERROR",
                "message": msg,
                "errors": preview["errors"],
            }
        }), 400

    merged_meta = dict(preview.get("exam_meta") or {})
    merged_meta.update(overrides)
    raw_exam_id = merged_meta.get("exam_id")
    try:
        cleaned_id = validate_exam_id(raw_exam_id)
    except ValueError as exc:
        return api_error(400, "VALIDATION_ERROR", str(exc))

    imported_questions = preview["questions"]

    if mode == "create":
        if exam_exists(cleaned_id, require_active=False):
            return api_error(
                409,
                "EXAM_ALREADY_EXISTS",
                f"Exam '{cleaned_id}' already exists. Use mode='append' or mode='replace' to modify it.",
            )
        try:
            created = create_exam_with_questions(
                exam_id=cleaned_id,
                title=merged_meta.get("title") or cleaned_id,
                description=merged_meta.get("description", ""),
                duration_seconds=merged_meta.get("duration_seconds", 1800),
                questions=imported_questions,
                pool_size=merged_meta.get("pool_size"),
                shuffle_options=bool(merged_meta.get("shuffle_options", False)),
            )
        except ExamAlreadyExistsError as exc:
            return api_error(409, "EXAM_ALREADY_EXISTS", str(exc))
        except ValueError as exc:
            return api_error(400, "VALIDATION_ERROR", str(exc))

        return jsonify({
            "exam": created,
            "imported_count": len(imported_questions),
            "format_detected": preview["format_detected"],
            "mode": "create",
        }), 201

    # append or replace mode
    existing = get_exam_detail(cleaned_id, include_answers=True)
    if existing is None:
        return api_error(404, "EXAM_NOT_FOUND", f"Exam '{cleaned_id}' not found")

    if mode == "replace" and not force:
        ongoing_count = count_ongoing_attempts_for_exam(cleaned_id)
        if ongoing_count > 0:
            return api_error(
                409,
                "ONGOING_ATTEMPTS",
                f"Cannot replace questions on exam '{cleaned_id}' while {ongoing_count} attempt(s) are in progress. Pass force=true to override.",
            )

    if mode == "append":
        combined_questions = list(existing.get("questions") or []) + imported_questions
    else:
        combined_questions = imported_questions

    try:
        updated = update_exam_with_questions(
            exam_id=cleaned_id,
            title=overrides.get("title", existing["title"]),
            description=overrides.get("description", existing.get("description", "")),
            duration_seconds=overrides.get("duration_seconds", existing["duration_seconds"]),
            questions=combined_questions,
            is_active=existing.get("is_active", True),
            pool_size=overrides.get("pool_size", existing.get("pool_size")),
            shuffle_options=bool(overrides.get("shuffle_options", existing.get("shuffle_options", False))),
        )
    except ValueError as exc:
        return api_error(400, "VALIDATION_ERROR", str(exc))
    except LookupError as exc:
        return api_error(404, "EXAM_NOT_FOUND", str(exc))

    return jsonify({
        "exam": updated,
        "imported_count": len(imported_questions),
        "format_detected": preview["format_detected"],
        "mode": mode,
    })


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
