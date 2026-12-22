import uuid

from flask import Blueprint, jsonify, request

from db.attempts import create_attempt, end_attempt
from schemas import parse_end_exam, parse_start_exam
from services.proctoring_service import clear_attempt_state

exam_bp = Blueprint("exam", __name__)


@exam_bp.route("/start-exam", methods=["POST"])
def start_exam():
    payload = parse_start_exam(request.get_json(silent=True))
    student_id = f"student_{uuid.uuid4().hex[:6]}"
    attempt_id = create_attempt(student_id, payload.exam_id)

    return jsonify({
        "attempt_id": attempt_id,
        "student_id": student_id,
    }), 201


@exam_bp.route("/end-exam", methods=["POST"])
def end_exam():
    payload = parse_end_exam(request.get_json(silent=True))
    result = end_attempt(payload.attempt_id)

    if result is None:
        return jsonify({"error": {"code": "NOT_FOUND", "message": "Attempt not found"}}), 404

    clear_attempt_state(payload.attempt_id)
    return jsonify(result)
