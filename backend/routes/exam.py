from flask import Blueprint, g, jsonify, request

from db.attempts import create_attempt, end_attempt, get_attempt_owner, save_submission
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
    meta = get_exam_metadata(exam_id)
    return jsonify({
        **meta,
        "questions": get_exam_questions(exam_id, include_answers=False),
    })


@exam_bp.route("/start-exam", methods=["POST"])
@require_auth
@rate_limit(limit=20, window_seconds=60, scope="start_exam")
def start_exam():
    payload = parse_start_exam(request.get_json(silent=True))
    student_id = g.current_user["email"]
    attempt_id = create_attempt(student_id, payload.exam_id)
    meta = get_exam_metadata(payload.exam_id)

    return jsonify({
        "attempt_id": attempt_id,
        "student_id": student_id,
        "exam": meta,
    }), 201


@exam_bp.route("/end-exam", methods=["POST"])
@require_auth
def end_exam():
    payload = parse_end_exam(request.get_json(silent=True))
    owner = get_attempt_owner(payload.attempt_id)
    if owner is None:
        return api_error(404, "NOT_FOUND", "Attempt not found")
    if not user_owns_attempt(owner["user_id"]):
        return api_error(403, "FORBIDDEN", "Access denied")

    exam_result = None
    if owner["status"] == "ONGOING":
        exam_result = grade_exam_answers(owner["exam_id"], payload.answers)
        save_submission(
            payload.attempt_id,
            payload.answers,
            exam_result["correct"],
            exam_result["total"],
        )

    result = end_attempt(payload.attempt_id)
    if result is None:
        return api_error(404, "NOT_FOUND", "Attempt not found")

    clear_attempt_state(payload.attempt_id)
    if exam_result is not None:
        result["exam_result"] = exam_result
    return jsonify(result)
