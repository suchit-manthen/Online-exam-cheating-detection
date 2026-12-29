import inspect
import logging
from datetime import UTC, datetime, timedelta

from config import Config
from db.attempts import (
    create_attempt_guarded,
    end_attempt,
    get_active_attempt_for_user,
    get_attempt_owner,
    save_draft_answers,
    save_submission,
)
from db.events import log_event_and_evaluate
from flask import Blueprint, g, jsonify, request
from schemas import parse_end_exam, parse_start_exam
from services import proctoring_service
from services.auth_service import require_auth, user_owns_attempt
from services.code_runner import (
    MAX_CODE_BYTES,
    CodeRunnerUnavailableError,
    normalize_language,
    run_code_test_cases,
)
from services.exam_service import (
    exam_exists,
    get_exam_metadata,
    get_exam_questions,
    grade_exam_answers,
    list_available_exams,
    redact_hidden_test_results,
    validate_submission_attachments,
)
from services.rate_limiter import rate_limit

from routes import api_error

exam_bp = Blueprint("exam", __name__)


def _parse_account_id(user):
    raw_id = (user or {}).get("id")
    if raw_id is None:
        return None
    try:
        return int(raw_id)
    except (TypeError, ValueError):
        return None


@exam_bp.route("/exams", methods=["GET"])
@require_auth
def list_exams():
    return jsonify({"exams": list_available_exams()})


@exam_bp.route("/exams/<exam_id>/questions", methods=["GET"])
@require_auth
def exam_questions(exam_id):
    meta = get_exam_metadata(exam_id)
    if meta is None:
        return api_error(404, "EXAM_NOT_FOUND", f"Exam '{exam_id}' not found")

    role = (g.current_user or {}).get("role")
    attempt_id_raw = request.args.get("attempt_id")
    attempt_id = None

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
        if owner["exam_id"] != exam_id:
            return api_error(
                403,
                "EXAM_MISMATCH",
                "This attempt does not belong to the requested exam",
            )
        if owner["status"] != "ONGOING":
            return api_error(409, "CONFLICT", "Cannot load questions for a closed exam attempt")
        if Config.ENABLE_FACE_IDENTITY and not owner["face_registered"]:
            return api_error(
                403,
                "FACE_VERIFICATION_REQUIRED",
                "Complete identity verification before accessing exam questions.",
            )

    q_sig = inspect.signature(get_exam_questions).parameters
    if "attempt_id" in q_sig or any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in q_sig.values()
    ):
        questions = get_exam_questions(exam_id, include_answers=False, attempt_id=attempt_id)
    else:
        questions = get_exam_questions(exam_id, include_answers=False)
    if questions is None:
        return api_error(404, "EXAM_NOT_FOUND", f"Exam '{exam_id}' not found")

    return jsonify({
        **meta,
        "question_count": len(questions),
        "questions": questions,
    })


@exam_bp.route("/attempts/active", methods=["GET"])
@require_auth
def active_attempt():
    student_id = g.current_user["email"]
    account_id = _parse_account_id(g.current_user)
    active = get_active_attempt_for_user(student_id, account_id=account_id)
    if not active:
        return jsonify({"active_attempt": None})

    meta = get_exam_metadata(active["exam_id"])
    if meta is None:
        meta = {
            "exam_id": active["exam_id"],
            "title": active["exam_id"],
            "description": "",
            "duration_seconds": 1800,
            "is_active": False,
            "question_count": 0,
        }
    duration_seconds = int(meta["duration_seconds"])
    started_at = active["started_at"]
    if started_at.tzinfo is None:
        started_at = started_at.replace(tzinfo=UTC)
    expires_at = started_at + timedelta(seconds=duration_seconds)
    remaining_seconds = max(0, int((expires_at - datetime.now(UTC)).total_seconds()))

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

    try:
        validate_submission_attachments(owner["exam_id"], answers, attempt_id=attempt_id)
    except ValueError as exc:
        return api_error(400, "VALIDATION_ERROR", str(exc))

    save_draft_answers(attempt_id, answers)
    return jsonify({"status": "SAVED", "attempt_id": attempt_id, "saved_count": len(answers)})


@exam_bp.route("/attempts/<int:attempt_id>/run-code", methods=["POST"])
@require_auth
@rate_limit(limit=20, window_seconds=60, scope="run_code")
def run_attempt_sample_code(attempt_id):
    owner = get_attempt_owner(attempt_id)
    if owner is None:
        return api_error(404, "NOT_FOUND", "Attempt not found")
    if not user_owns_attempt(owner["user_id"], owner["account_id"]):
        return api_error(403, "FORBIDDEN", "Access denied")
    if owner["status"] != "ONGOING":
        return api_error(409, "CONFLICT", "Cannot execute code for a closed exam attempt")
    if Config.ENABLE_FACE_IDENTITY and not owner["face_registered"]:
        return api_error(
            403,
            "FACE_VERIFICATION_REQUIRED",
            "Complete identity verification before running code.",
        )

    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return api_error(400, "VALIDATION_ERROR", "Request body must be a JSON object")

    code = body.get("code")
    if not isinstance(code, str):
        return api_error(400, "VALIDATION_ERROR", "code must be a string")
    if len(code.encode("utf-8")) > MAX_CODE_BYTES:
        return api_error(
            400,
            "VALIDATION_ERROR",
            f"code exceeds maximum allowed length of {MAX_CODE_BYTES // 1024} KB",
        )

    q_sig = inspect.signature(get_exam_questions).parameters
    if "attempt_id" in q_sig or any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in q_sig.values()
    ):
        questions = get_exam_questions(
            owner["exam_id"], include_answers=True, attempt_id=attempt_id
        )
    else:
        questions = get_exam_questions(owner["exam_id"], include_answers=True)

    if not questions:
        return api_error(404, "EXAM_NOT_FOUND", f"Exam '{owner['exam_id']}' not found")

    target_q = None
    raw_q_idx = body.get("question_index")
    raw_q_id = body.get("question_id")

    if raw_q_idx is not None and not isinstance(raw_q_idx, bool):
        try:
            q_idx = int(raw_q_idx)
        except (TypeError, ValueError):
            return api_error(400, "VALIDATION_ERROR", "question_index must be an integer")
        if 0 <= q_idx < len(questions):
            target_q = questions[q_idx]
        else:
            return api_error(404, "NOT_FOUND", "Question not found at question_index")
    elif raw_q_id is not None and not isinstance(raw_q_id, bool):
        try:
            q_id = int(raw_q_id)
        except (TypeError, ValueError):
            return api_error(400, "VALIDATION_ERROR", "question_id must be an integer")
        target_q = next((q for q in questions if q.get("id") == q_id), None)
        if target_q is None:
            return api_error(404, "NOT_FOUND", "Question not found for question_id")
    else:
        return api_error(
            400, "VALIDATION_ERROR", "question_index or question_id is required"
        )

    if (target_q.get("question_type") or "mcq_single") != "coding":
        return api_error(400, "VALIDATION_ERROR", "Target question is not a coding question")

    meta = target_q.get("metadata") or {}
    raw_lang = body.get("language") or meta.get("language") or "python"
    try:
        canonical_lang = normalize_language(raw_lang)
    except ValueError as exc:
        return api_error(400, "VALIDATION_ERROR", str(exc))

    raw_tcs = meta.get("test_cases") if isinstance(meta.get("test_cases"), list) else []
    sample_tcs = [
        tc
        for tc in raw_tcs
        if isinstance(tc, dict) and not tc.get("is_hidden") and not tc.get("hidden")
    ]
    hidden_count = sum(
        1
        for tc in raw_tcs
        if isinstance(tc, dict) and (tc.get("is_hidden") or tc.get("hidden"))
    )

    try:
        run_res = run_code_test_cases(
            language=canonical_lang,
            source_code=code,
            test_cases=sample_tcs,
            include_hidden=False,
        )
    except CodeRunnerUnavailableError as exc:
        return api_error(503, "CODE_RUNNER_UNAVAILABLE", str(exc))
    except ValueError as exc:
        return api_error(400, "VALIDATION_ERROR", str(exc))

    return jsonify({
        **run_res,
        "language": canonical_lang,
        "hidden_test_count": hidden_count,
    })


@exam_bp.route("/start-exam", methods=["POST"])
@require_auth
@rate_limit(limit=20, window_seconds=60, scope="start_exam")
def start_exam():
    payload = parse_start_exam(request.get_json(silent=True))
    if not exam_exists(payload.exam_id, require_active=True):
        return api_error(
            404,
            "EXAM_NOT_FOUND",
            f"Exam '{payload.exam_id}' not found or is currently inactive",
        )

    meta = get_exam_metadata(payload.exam_id)
    if meta is None:
        return api_error(404, "EXAM_NOT_FOUND", f"Exam '{payload.exam_id}' not found")

    student_id = g.current_user["email"]
    account_id = _parse_account_id(g.current_user)
    max_attempts = int(getattr(Config, "MAX_ATTEMPTS_PER_EXAM", 5))
    record = create_attempt_guarded(
        student_id,
        payload.exam_id,
        account_id=account_id,
        max_attempts=max_attempts,
    )

    if not record["created"]:
        err_code = record["error"]
        if err_code == "EXAM_LOCKED":
            return api_error(
                403,
                "EXAM_LOCKED",
                "Your previous attempt was terminated. Contact an administrator.",
            )
        if err_code == "ACTIVE_ATTEMPT_EXISTS":
            return jsonify({
                "error": {
                    "code": "ACTIVE_ATTEMPT_EXISTS",
                    "message": "An active attempt already exists for this exam.",
                    "attempt_id": record["attempt_id"],
                    "request_id": getattr(g, "request_id", None),
                },
                "attempt_id": record["attempt_id"],
            }), 409
        return api_error(
            403,
            "ATTEMPT_LIMIT_REACHED",
            f"Maximum attempt limit ({max_attempts}) reached for this exam.",
        )

    started_at = record["started_at"]
    if started_at.tzinfo is None:
        started_at = started_at.replace(tzinfo=UTC)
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
        flush_fn = getattr(proctoring_service, "flush_pending_frames", None)
        if callable(flush_fn):
            flush_fn(payload.attempt_id)
            owner = get_attempt_owner(payload.attempt_id) or owner

        if owner["status"] == "ONGOING":
            meta = get_exam_metadata(owner["exam_id"])
            duration_seconds = int(meta["duration_seconds"]) if meta else 1800
            started_at = owner["started_at"]
            elapsed_seconds = 0.0
            if started_at is not None:
                if started_at.tzinfo is None:
                    started_at = started_at.replace(tzinfo=UTC)
                elapsed_seconds = max(0.0, (datetime.now(UTC) - started_at).total_seconds())
                if elapsed_seconds > duration_seconds + Config.EXAM_DEADLINE_GRACE_SECONDS:
                    log_event_and_evaluate("TIME_LIMIT_EXCEEDED", payload.attempt_id)
                    force_flag = True
                    flag_reason = "Flagged: Late submission past server deadline"

            if Config.ENABLE_FACE_ANALYSIS:
                frames_analyzed = owner["frames_analyzed"]
                sec_per_frame = float(getattr(Config, "MIN_FRAME_COVERAGE_SECONDS_PER_FRAME", 15.0) or 15.0)
                min_expected = max(2, int(elapsed_seconds / sec_per_frame)) if elapsed_seconds >= 30 else 1
                telemetry_flagged = False

                if frames_analyzed == 0:
                    if elapsed_seconds >= 30:
                        log_event_and_evaluate(
                            "LOW_TELEMETRY_COVERAGE",
                            payload.attempt_id,
                            details={
                                "frames_analyzed": 0,
                                "expected_min": min_expected,
                                "elapsed_seconds": round(elapsed_seconds, 1),
                            },
                        )
                        telemetry_flagged = True
                    force_flag = True
                    no_cam_msg = "No webcam telemetry received during session"
                    flag_reason = f"{flag_reason}; {no_cam_msg}" if flag_reason else f"Flagged: {no_cam_msg}"
                elif elapsed_seconds >= 30 and frames_analyzed < min_expected:
                    log_event_and_evaluate(
                        "LOW_TELEMETRY_COVERAGE",
                        payload.attempt_id,
                        details={
                            "frames_analyzed": frames_analyzed,
                            "expected_min": min_expected,
                            "elapsed_seconds": round(elapsed_seconds, 1),
                        },
                    )
                    telemetry_flagged = True
                    force_flag = True
                    cov_msg = f"Insufficient webcam telemetry coverage ({frames_analyzed}/{min_expected} frames)"
                    flag_reason = f"{flag_reason}; {cov_msg}" if flag_reason else f"Flagged: {cov_msg}"

                if elapsed_seconds >= 30 and not telemetry_flagged:
                    worst_gap = float(owner.get("max_frame_gap_seconds") or 0.0)
                    last_frame_at = owner.get("last_frame_at")
                    if last_frame_at is not None:
                        if last_frame_at.tzinfo is None:
                            last_frame_at = last_frame_at.replace(tzinfo=UTC)
                        tail_gap = max(0.0, (datetime.now(UTC) - last_frame_at).total_seconds())
                        worst_gap = max(worst_gap, tail_gap)
                    max_allowed_gap = float(getattr(Config, "MAX_TELEMETRY_GAP_SECONDS", 90.0))
                    if worst_gap >= max_allowed_gap:
                        log_event_and_evaluate(
                            "LOW_TELEMETRY_COVERAGE",
                            payload.attempt_id,
                            details={
                                "max_gap_seconds": round(worst_gap, 1),
                                "max_allowed_gap_seconds": max_allowed_gap,
                                "frames_analyzed": frames_analyzed,
                            },
                        )
                        force_flag = True
                        gap_msg = (
                            f"Webcam telemetry blackout gap ({int(worst_gap)}s exceeded "
                            f"{int(max_allowed_gap)}s limit)"
                        )
                        flag_reason = f"{flag_reason}; {gap_msg}" if flag_reason else f"Flagged: {gap_msg}"

            try:
                validate_submission_attachments(
                    owner["exam_id"], payload.answers, attempt_id=payload.attempt_id
                )
            except ValueError as exc:
                return api_error(400, "VALIDATION_ERROR", str(exc))

            try:
                grade_sig = inspect.signature(grade_exam_answers).parameters
                if "attempt_id" in grade_sig or any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in grade_sig.values()
                ):
                    exam_result = grade_exam_answers(
                        owner["exam_id"], payload.answers, attempt_id=payload.attempt_id
                    )
                else:
                    exam_result = grade_exam_answers(owner["exam_id"], payload.answers)
            except LookupError:
                exam_result = {
                    "correct": 0,
                    "answered": 0,
                    "total": 0,
                    "percentage": 0.0,
                    "earned_points": 0.0,
                    "max_points": 0.0,
                    "grading_status": "graded",
                    "question_grades": {},
                }

            save_sig = inspect.signature(save_submission).parameters
            if "question_grades" in save_sig or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in save_sig.values()
            ):
                saved = save_submission(
                    payload.attempt_id,
                    payload.answers,
                    exam_result["correct"],
                    exam_result["total"],
                    question_grades=exam_result.get("question_grades", {}),
                    earned_points=exam_result.get("earned_points"),
                    max_points=exam_result.get("max_points"),
                    grading_status=exam_result.get("grading_status", "graded"),
                )
            else:
                saved = save_submission(
                    payload.attempt_id,
                    payload.answers,
                    exam_result["correct"],
                    exam_result["total"],
                )
            if not saved:
                exam_result = None

    result = end_attempt(
        payload.attempt_id,
        force_flag=force_flag,
        flag_reason=flag_reason,
    )
    if result is None:
        return api_error(404, "NOT_FOUND", "Attempt not found")

    proctoring_service.clear_attempt_state(payload.attempt_id)
    if exam_result is not None:
        result["exam_result"] = redact_hidden_test_results(exam_result)
        try:
            from services.lti_service import sync_lti_grade

            sync_lti_grade(
                attempt_id=payload.attempt_id,
                score_given=exam_result.get("earned_points", exam_result.get("correct", 0)),
                score_maximum=exam_result.get("max_points", exam_result.get("total", 0)),
                proctoring_status=result.get("status", "COMPLETED"),
                grading_status=exam_result.get("grading_status", "graded"),
            )
        except Exception as exc:
            logging.getLogger(__name__).warning(
                "LTI grade sync hook failed safely on /end-exam for attempt %s: %s",
                payload.attempt_id,
                exc,
            )
    return jsonify(result)
