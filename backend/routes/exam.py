from datetime import datetime, timedelta, timezone

from flask import Blueprint, g, jsonify, request

from config import Config
from db.attempts import (
    create_attempt,
    end_attempt,
    get_active_attempt_for_user,
    get_attempt_owner,
    save_draft_answers,
    save_submission,
)
from db.events import log_event_and_evaluate
from routes import api_error
from schemas import parse_end_exam, parse_start_exam
from services.auth_service import require_auth, user_owns_attempt
from services.exam_service import (
    get_exam_metadata,
    get_exam_questions,
    grade_exam_answers,
    list_available_exams,
)
from services.proctoring_service import clear_attempt_state
from services.rate_limiter import rate_limit

exam_bp = Blueprint("exam", __name__)


@exam_bp.route("/exams", methods=["GET"])
@require_auth
def list_exams():
    return jsonify({"exams": list_available_exams()})


@exam_bp.route("/exams/<exam_id>/questions", methods=["GET"])
@require_auth
def exam_questions(exam_id):
    role = (g.current_user or {}).get("role")
    attempt_id_raw = request.args.get("attempt_id")

    if role != "admin" or attempt_id_raw is not None:
        if attempt_id_raw is None or not str(attempt_id_raw).strip():
            return api_error(400, "ATTEMPT_REQUIRED", "Query parameter attempt_id is required")
        try:
            attempt_id = int(attempt_id_raw)
        except (TypeError, ValueError):
            return api_error(400, "BAD_REQUEST", "attempt_id must be a positive integer")

        owner = get_attempt_owner(attempt_id)
        if owner is None:
            return api_error(404, "NOT_FOUND", "Attempt not found")
        if not user_owns_attempt(owner["user_id"], owner["account_id"]):
            return api_error(403, "FORBIDDEN", "Access denied")
        if owner["status"] != "ONGOING":
            return api_error(409, "CONFLICT", "Cannot load questions for a closed exam attempt")
        if Config.ENABLE_FACE_IDENTITY and not owner["face_registered"]:
            return api_error(
                403,
                "FACE_VERIFICATION_REQUIRED",
                "Complete identity verification before accessing exam questions.",
            )

    meta = get_exam_metadata(exam_id)
    return jsonify({
        **meta,
        "questions": get_exam_questions(exam_id, include_answers=False),
    })


@exam_bp.route("/attempts/active", methods=["GET"])
@require_auth
def active_attempt():
    student_id = g.current_user["email"]
    account_id = int(g.current_user["id"]) if g.current_user.get("id") is not None else None
    active = get_active_attempt_for_user(student_id, account_id=account_id)
    if not active:
        return jsonify({"active_attempt": None})

    meta = get_exam_metadata(active["exam_id"])
    duration_seconds = int(meta["duration_seconds"])
    started_at = active["started_at"]
    if started_at.tzinfo is None:
        started_at = started_at.replace(tzinfo=timezone.utc)
    expires_at = started_at + timedelta(seconds=duration_seconds)
    remaining_seconds = max(0, int((expires_at - datetime.now(timezone.utc)).total_seconds()))

    return jsonify({
        "active_attempt": {
            "attempt_id": active["attempt_id"],
            "exam_id": active["exam_id"],
            "exam": meta,
            "started_at": started_at.isoformat(),
            "duration_seconds": duration_seconds,
            "expires_at": expires_at.isoformat(),
            "remaining_seconds": remaining_seconds,
            "face_registered": active["face_registered"],
            "draft_answers": active["draft_answers"],
        }
    })


@exam_bp.route("/attempts/<int:attempt_id>/answers", methods=["PUT"])
@require_auth
@rate_limit(limit=60, window_seconds=60, scope="draft_answers")
def save_attempt_draft_answers(attempt_id):
    owner = get_attempt_owner(attempt_id)
    if owner is None:
        return api_error(404, "NOT_FOUND", "Attempt not found")
    if not user_owns_attempt(owner["user_id"], owner["account_id"]):
        return api_error(403, "FORBIDDEN", "Access denied")
    if owner["status"] != "ONGOING":
        return api_error(409, "CONFLICT", "Cannot save draft answers for a closed exam attempt")

    body = request.get_json(silent=True) or {}
    answers = body.get("answers", {})
    if not isinstance(answers, dict):
        return api_error(400, "BAD_REQUEST", "answers must be a JSON object")

    save_draft_answers(attempt_id, answers)
    return jsonify({"status": "SAVED", "attempt_id": attempt_id, "saved_count": len(answers)})


@exam_bp.route("/start-exam", methods=["POST"])
@require_auth
@rate_limit(limit=20, window_seconds=60, scope="start_exam")
def start_exam():
    payload = parse_start_exam(request.get_json(silent=True))
    student_id = g.current_user["email"]
    account_id = int(g.current_user["id"]) if g.current_user.get("id") is not None else None
    record = create_attempt(student_id, payload.exam_id, account_id=account_id, return_record=True)
    meta = get_exam_metadata(payload.exam_id)

    started_at = record["started_at"]
    if started_at.tzinfo is None:
        started_at = started_at.replace(tzinfo=timezone.utc)
    duration_seconds = int(meta["duration_seconds"])
    expires_at = started_at + timedelta(seconds=duration_seconds)

    return jsonify({
        "attempt_id": record["id"],
        "student_id": student_id,
        "exam": meta,
        "started_at": started_at.isoformat(),
        "duration_seconds": duration_seconds,
        "expires_at": expires_at.isoformat(),
    }), 201


@exam_bp.route("/end-exam", methods=["POST"])
@require_auth
def end_exam():
    payload = parse_end_exam(request.get_json(silent=True))
    owner = get_attempt_owner(payload.attempt_id)
    if owner is None:
        return api_error(404, "NOT_FOUND", "Attempt not found")
    if not user_owns_attempt(owner["user_id"], owner["account_id"]):
        return api_error(403, "FORBIDDEN", "Access denied")

    exam_result = None
    force_flag = False
    flag_reason = None

    if owner["status"] == "ONGOING":
        meta = get_exam_metadata(owner["exam_id"])
        duration_seconds = int(meta["duration_seconds"])
        started_at = owner["started_at"]
        if started_at is not None:
            if started_at.tzinfo is None:
                started_at = started_at.replace(tzinfo=timezone.utc)
            elapsed_seconds = (datetime.now(timezone.utc) - started_at).total_seconds()
            if elapsed_seconds > duration_seconds + Config.EXAM_DEADLINE_GRACE_SECONDS:
                log_event_and_evaluate("TIME_LIMIT_EXCEEDED", payload.attempt_id)
                force_flag = True
                flag_reason = "Flagged: Late submission past server deadline"

        if Config.ENABLE_FACE_ANALYSIS and owner["frames_analyzed"] == 0:
            force_flag = True
            flag_reason = flag_reason or "Flagged: No webcam telemetry received during session"

        exam_result = grade_exam_answers(owner["exam_id"], payload.answers)
        save_submission(
            payload.attempt_id,
            payload.answers,
            exam_result["correct"],
            exam_result["total"],
        )

    result = end_attempt(
        payload.attempt_id,
        force_flag=force_flag,
        flag_reason=flag_reason,
    )
    if result is None:
        return api_error(404, "NOT_FOUND", "Attempt not found")

    clear_attempt_state(payload.attempt_id)
    if exam_result is not None:
        result["exam_result"] = exam_result
    return jsonify(result)
