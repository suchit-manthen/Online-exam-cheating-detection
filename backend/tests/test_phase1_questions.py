"""Phase 1 tests: Multi-type question engine, answer-key stripping, deterministic pooling, and admin grading queue."""

import base64
import os
import sys
from datetime import UTC, datetime
from unittest.mock import MagicMock

import pytest

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from app import create_app
from config import Config
from db.attempts import (
    create_attempt,
    grade_submission_manual,
    list_pending_grading,
    save_submission,
)
from db.connection import db_cursor, init_db_pool
from db.migrate import init_db_schema
from routes import admin as admin_routes
from routes import exam as exam_routes
from services import auth_service, exam_service
from services import proctoring_service as ps
from services.rate_limiter import limiter
from services.state_store import InMemoryStateStore


@pytest.fixture
def client_env(monkeypatch):
    limiter.reset()
    mem_store = InMemoryStateStore(ttl_seconds=300, max_entries=100)
    rev_store = InMemoryStateStore(ttl_seconds=300, max_entries=100)
    old_rev = auth_service._revocation_store
    auth_service.set_revocation_store(rev_store)
    monkeypatch.setattr(ps, "state_store", mem_store)
    monkeypatch.setattr(Config, "DATABASE_URL", None)

    class _Cfg(Config):
        TESTING = True
        DATABASE_URL = None
        JWT_SECRET_KEY = "phase1-test-jwt-secret-key-at-least-32-chars!"
        JWT_ISSUER = "secureexam-api"
        SEED_DEMO_USERS = False

    app = create_app(_Cfg)
    client = app.test_client()

    def _headers(user_id="1", email="student@example.com", role="student"):
        tok = auth_service.create_access_token(
            user_id,
            email,
            role,
            secret_key=_Cfg.JWT_SECRET_KEY,
            expires_minutes=30,
            issuer=_Cfg.JWT_ISSUER,
        )
        return {"Authorization": f"Bearer {tok}"}

    try:
        yield {"app": app, "client": client, "headers": _headers}
    finally:
        auth_service.set_revocation_store(old_rev)
        limiter.reset()


def _sample_mixed_exam():
    return {
        "exam_id": "mixed_unit_exam",
        "title": "Mixed Type Unit Exam",
        "description": "Covers all question types",
        "duration_seconds": 1800,
        "is_active": True,
        "pool_size": None,
        "shuffle_options": False,
        "questions": [
            {
                "id": 101,
                "question": "Pick one",
                "question_type": "mcq_single",
                "points": 2,
                "options": ["A", "B", "C"],
                "correct_index": 1,
                "metadata": {},
            },
            {
                "id": 102,
                "question": "Pick two",
                "question_type": "mcq_multi",
                "points": 4,
                "options": ["Red", "Green", "Blue", "Yellow"],
                "metadata": {"correct_indices": [0, 2]},
            },
            {
                "id": 103,
                "question": "Explain REST idempotency",
                "question_type": "short_answer",
                "points": 4,
                "options": [],
                "metadata": {
                    "expected_keywords": ["idempotent", "PUT"],
                    "case_sensitive": False,
                    "max_length": 500,
                },
            },
            {
                "id": 104,
                "question": "Describe your architecture",
                "question_type": "short_answer",
                "points": 5,
                "options": [],
                "metadata": {"expected_keywords": [], "rubric": "Must explain scaling"},
            },
            {
                "id": 105,
                "question": "Upload diagram",
                "question_type": "exercise_upload",
                "points": 5,
                "options": [],
                "metadata": {
                    "instructions": "Attach PDF or TXT",
                    "allowed_extensions": [".pdf", ".txt"],
                    "max_file_mb": 1,
                },
            },
            {
                "id": 106,
                "question": "Implement two_sum",
                "question_type": "coding",
                "points": 5,
                "options": [],
                "metadata": {
                    "language": "python",
                    "starter_code": "def two_sum(nums, target):\n    pass",
                    "test_cases": [
                        {"input": "[2,7], 9", "expected_output": "[0,1]", "is_hidden": False},
                        {"input": "[3,3], 6", "expected_output": "[0,1]", "is_hidden": True},
                    ],
                },
            },
        ],
    }


class TestMultiTypeGradingAndStripping:
    def test_answer_keys_and_hidden_test_cases_are_stripped(self, monkeypatch):
        exam = _sample_mixed_exam()
        monkeypatch.setattr(exam_service, "_resolve_exam", lambda eid: exam if eid == exam["exam_id"] else None)

        public_qs = exam_service.get_exam_questions(exam["exam_id"], include_answers=False)
        assert len(public_qs) == 6
        assert "correct_index" not in public_qs[0]
        assert "correct_indices" not in public_qs[1]["metadata"]
        assert "expected_keywords" not in public_qs[2]["metadata"]
        assert public_qs[2]["metadata"]["max_length"] == 500
        assert public_qs[4]["metadata"]["instructions"] == "Attach PDF or TXT"
        # Visible test case kept, hidden test case stripped
        assert len(public_qs[5]["metadata"]["test_cases"]) == 1
        assert public_qs[5]["metadata"]["test_cases"][0]["is_hidden"] is False

    def test_grade_all_question_types_and_partial_credit(self, monkeypatch):
        exam = _sample_mixed_exam()
        monkeypatch.setattr(exam_service, "_resolve_exam", lambda eid: exam if eid == exam["exam_id"] else None)

        # Partial credit on mcq_multi: {0} out of {0, 2} -> 2.0/4.0;
        # Keyword short_answer: 1 of 2 keywords -> 2.0/4.0;
        # Manual short_answer + exercise_upload + coding -> pending_manual
        res = exam_service.grade_exam_answers(
            exam["exam_id"],
            {
                "0": 1,
                "1": [0],
                "2": "An idempotent operation can be retried safely.",
                "3": "Use horizontal scaling with load balancers.",
                "4": {"notes": "Attached design doc", "file_name": "arch.pdf"},
                "5": {"code": "def two_sum(nums, target): return [0, 1]"},
            },
        )
        assert res["correct"] == 1
        assert res["answered"] == 6
        assert res["total"] == 6
        assert res["earned_points"] == 6.0  # 2 (q0) + 2 (q1) + 2 (q2)
        assert res["max_points"] == 25.0
        assert res["grading_status"] == "pending_review"
        assert res["question_grades"]["0"]["status"] == "auto_graded"
        assert res["question_grades"]["1"]["earned_points"] == 2.0
        assert res["question_grades"]["2"]["status"] == "auto_graded"
        assert res["question_grades"]["3"]["status"] == "pending_manual"
        assert res["question_grades"]["4"]["status"] == "pending_manual"
        # Phase 3 auto-grades coding questions that define test_cases
        assert res["question_grades"]["5"]["status"] == "auto_graded"

        # Over-selecting wrong options never yields a negative score
        neg_clamp = exam_service.grade_exam_answers(
            exam["exam_id"],
            {"1": [1, 3]},
        )
        assert neg_clamp["question_grades"]["1"]["earned_points"] == 0.0

    def test_deterministic_pool_selection_and_option_shuffle(self, monkeypatch):
        exam = {
            "exam_id": "pool_exam",
            "title": "Pool Exam",
            "description": "",
            "duration_seconds": 600,
            "is_active": True,
            "pool_size": 3,
            "shuffle_options": True,
            "questions": [
                {
                    "id": i + 1,
                    "question": f"Question {i + 1}",
                    "question_type": "mcq_single",
                    "points": 1,
                    "options": [f"OptA-{i}", f"OptB-{i}", f"OptC-{i}"],
                    "correct_index": 0,
                    "metadata": {},
                }
                for i in range(6)
            ],
        }
        monkeypatch.setattr(exam_service, "_resolve_exam", lambda eid: exam if eid == "pool_exam" else None)

        draw1_a = exam_service.get_exam_questions("pool_exam", include_answers=False, attempt_id=101)
        draw1_b = exam_service.get_exam_questions("pool_exam", include_answers=False, attempt_id=101)
        assert len(draw1_a) == 3
        assert draw1_a == draw1_b

        # Different attempt_id produces a different deterministic draw/order across 6 items
        draw2 = exam_service.get_exam_questions("pool_exam", include_answers=False, attempt_id=202)
        assert len(draw2) == 3
        assert [q["id"] for q in draw1_a] != [q["id"] for q in draw2] or [
            q["options"] for q in draw1_a
        ] != [q["options"] for q in draw2]

        # Grading with attempt_id aligns with the shuffled correct_index
        full_draw1 = exam_service.get_exam_questions("pool_exam", include_answers=True, attempt_id=101)
        perfect_ans = {str(i): q["correct_index"] for i, q in enumerate(full_draw1)}
        graded = exam_service.grade_exam_answers("pool_exam", perfect_ans, attempt_id=101)
        assert graded["correct"] == 3
        assert graded["total"] == 3
        assert graded["percentage"] == 100.0

    def test_validate_submission_attachments_enforces_size_and_extension(self, monkeypatch):
        exam = _sample_mixed_exam()
        monkeypatch.setattr(exam_service, "_resolve_exam", lambda eid: exam if eid == exam["exam_id"] else None)

        small_b64 = base64.b64encode(b"hello world").decode("ascii")
        exam_service.validate_submission_attachments(
            exam["exam_id"],
            {"4": {"file_name": "solution.pdf", "data_uri": f"data:application/pdf;base64,{small_b64}"}},
        )

        # Bad extension
        with pytest.raises(ValueError, match="extension not allowed"):
            exam_service.validate_submission_attachments(
                exam["exam_id"],
                {"4": {"file_name": "malware.exe", "data_uri": f"data:application/octet-stream;base64,{small_b64}"}},
            )

        # Missing file_name when data_uri is attached and allowed_extensions is configured
        with pytest.raises(ValueError, match="file_name is required"):
            exam_service.validate_submission_attachments(
                exam["exam_id"],
                {"4": {"file_name": "", "data_uri": f"data:application/octet-stream;base64,{small_b64}"}},
            )

        # Exceeds 1 MB limit
        big_b64 = base64.b64encode(b"x" * (1200 * 1024)).decode("ascii")
        with pytest.raises(ValueError, match="exceeds 1 MB limit"):
            exam_service.validate_submission_attachments(
                exam["exam_id"],
                {"4": {"file_name": "huge.pdf", "data_uri": f"data:application/pdf;base64,{big_b64}"}},
            )

    def test_validate_exam_payload_supports_all_types_and_rejects_bad_inputs(self):
        with pytest.raises(ValueError, match="invalid question_type"):
            exam_service._validate_exam_payload(
                "bad_type_exam",
                "Bad",
                "",
                600,
                [{"question": "Q", "question_type": "essay_magic"}],
            )

        with pytest.raises(ValueError, match="correct_indices"):
            exam_service._validate_exam_payload(
                "bad_multi_exam",
                "Bad Multi",
                "",
                600,
                [{"question": "Q", "question_type": "mcq_multi", "options": ["A", "B"], "correct_indices": []}],
            )

        validated = exam_service._validate_exam_payload(
            "valid_mixed",
            "Valid Mixed",
            "Desc",
            900,
            [
                {"question": "Q1", "question_type": "mcq_single", "points": 2, "options": ["A", "B"], "correct_index": 0},
                {"question": "Q2", "question_type": "mcq_multi", "points": 3, "options": ["A", "B", "C"], "metadata": {"correct_indices": [0, 2]}},
                {"question": "Q3", "question_type": "short_answer", "points": 5, "metadata": {"expected_keywords": ["foo", "bar"]}},
                {"question": "Q4", "question_type": "exercise_upload", "points": 5, "metadata": {"instructions": "Upload", "allowed_extensions": ["pdf"], "max_file_mb": 2}},
                {"question": "Q5", "question_type": "coding", "points": 5, "metadata": {"language": "python", "starter_code": "pass"}},
            ],
            pool_size=3,
            shuffle_options=True,
        )
        assert validated[5] == 3
        assert validated[6] is True
        assert len(validated[4]) == 5


class TestPhase1Routes:
    def test_questions_endpoint_passes_attempt_id_and_strips_keys(self, client_env, monkeypatch):
        client = client_env["client"]
        headers = client_env["headers"](role="student")
        exam = _sample_mixed_exam()
        monkeypatch.setattr(exam_service, "_resolve_exam", lambda eid: exam if eid == exam["exam_id"] else None)
        monkeypatch.setattr(
            exam_routes,
            "get_attempt_owner",
            lambda aid: {
                "user_id": "student@example.com",
                "account_id": 1,
                "exam_id": exam["exam_id"],
                "status": "ONGOING",
                "face_registered": True,
                "started_at": datetime.now(UTC),
                "frames_analyzed": 2,
                "liveness_verified": True,
                "last_frame_at": None,
                "max_frame_gap_seconds": 0.0,
            },
        )
        resp = client.get(f"/exams/{exam['exam_id']}/questions?attempt_id=55", headers=headers)
        assert resp.status_code == 200
        data = resp.get_json()
        assert len(data["questions"]) == 6
        assert "correct_index" not in data["questions"][0]
        assert "correct_indices" not in data["questions"][1]["metadata"]
        assert "expected_keywords" not in data["questions"][2]["metadata"]

    def test_admin_grading_queue_endpoints_rbac_and_validation(self, client_env, monkeypatch):
        client = client_env["client"]
        student_headers = client_env["headers"](role="student")
        admin_headers = client_env["headers"](user_id="99", email="admin@example.com", role="admin")

        # Student forbidden
        assert client.get("/admin/grading/pending", headers=student_headers).status_code == 403
        assert (
            client.post("/admin/attempts/10/grade", json={"grades": {}}, headers=student_headers).status_code
            == 403
        )

        # Admin lists pending grading
        monkeypatch.setattr(
            admin_routes,
            "list_pending_grading",
            lambda: [{"attempt_id": 10, "grading_status": "pending_review", "pending_count": 1}],
        )
        r_pending = client.get("/admin/grading/pending", headers=admin_headers)
        assert r_pending.status_code == 200
        assert r_pending.get_json()["total"] == 1
        assert r_pending.get_json()["pending"][0]["attempt_id"] == 10

        # Validation error propagated as 400
        monkeypatch.setattr(
            admin_routes,
            "grade_submission_manual",
            MagicMock(side_effect=ValueError("earned_points for question '1' must be between 0 and 5")),
        )
        r_bad = client.post(
            "/admin/attempts/10/grade",
            json={"grades": {"1": {"earned_points": 99, "feedback": "Too high"}}},
            headers=admin_headers,
        )
        assert r_bad.status_code == 400
        assert r_bad.get_json()["error"]["code"] == "VALIDATION_ERROR"

        # Missing submission -> 404
        monkeypatch.setattr(admin_routes, "grade_submission_manual", MagicMock(return_value=None))
        r_missing = client.post(
            "/admin/attempts/999/grade",
            json={"grades": {"1": {"earned_points": 3, "feedback": "Ok"}}},
            headers=admin_headers,
        )
        assert r_missing.status_code == 404

        # Success -> 200 with updated attempt details
        monkeypatch.setattr(
            admin_routes,
            "grade_submission_manual",
            MagicMock(
                return_value={
                    "attempt": {
                        "attempt_id": 10,
                        "submission": {
                            "earned_points": 8.0,
                            "max_points": 10.0,
                            "grading_status": "graded",
                            "graded_by": "admin@example.com",
                        },
                    },
                    "events": [],
                }
            ),
        )
        r_ok = client.post(
            "/admin/attempts/10/grade",
            json={"grades": {"1": {"earned_points": 4, "feedback": "Well argued"}}},
            headers=admin_headers,
        )
        assert r_ok.status_code == 200
        assert r_ok.get_json()["attempt"]["submission"]["grading_status"] == "graded"


class TestPhase1PostgresRoundTrip:
    def test_postgres_migration_pool_and_manual_grading_roundtrip(self):
        if not Config.DATABASE_URL:
            pytest.skip("DATABASE_URL not configured")

        init_db_pool()
        init_db_schema()

        exam_id = "phase1_pg_roundtrip_test"
        attempt_id = None
        try:
            # Clean any leftover test exam
            with db_cursor(commit=True) as cur:
                cur.execute("DELETE FROM exams WHERE id = %s", (exam_id,))

            created = exam_service.create_exam_with_questions(
                exam_id=exam_id,
                title="Phase 1 PG Roundtrip",
                description="DB verification",
                duration_seconds=900,
                pool_size=2,
                shuffle_options=False,
                questions=[
                    {
                        "question": "Q1 MCQ",
                        "question_type": "mcq_single",
                        "points": 2,
                        "options": ["Wrong", "Right"],
                        "correct_index": 1,
                    },
                    {
                        "question": "Q2 Short Answer",
                        "question_type": "short_answer",
                        "points": 5,
                        "metadata": {"expected_keywords": [], "rubric": "Explain clearly"},
                    },
                    {
                        "question": "Q3 Multi",
                        "question_type": "mcq_multi",
                        "points": 3,
                        "options": ["A", "B", "C"],
                        "metadata": {"correct_indices": [0, 2]},
                    },
                ],
            )
            assert created["pool_size"] == 2

            # Disable pool for deterministic 3-question check, or test with pool=2 first
            attempt_id = create_attempt("pg_student@example.com", exam_id)
            qs_a = exam_service.get_exam_questions(exam_id, include_answers=False, attempt_id=attempt_id)
            qs_b = exam_service.get_exam_questions(exam_id, include_answers=False, attempt_id=attempt_id)
            assert len(qs_a) == 2
            assert qs_a == qs_b

            # Update exam to include all 3 questions without pool_size so Q2 manual item is guaranteed
            exam_service.update_exam_with_questions(
                exam_id=exam_id,
                title="Phase 1 PG Roundtrip Full",
                description="DB verification",
                duration_seconds=900,
                pool_size=None,
                questions=[
                    {
                        "question": "Q1 MCQ",
                        "question_type": "mcq_single",
                        "points": 2,
                        "options": ["Wrong", "Right"],
                        "correct_index": 1,
                    },
                    {
                        "question": "Q2 Short Answer",
                        "question_type": "short_answer",
                        "points": 5,
                        "metadata": {"expected_keywords": [], "rubric": "Explain clearly"},
                    },
                    {
                        "question": "Q3 Multi",
                        "question_type": "mcq_multi",
                        "points": 3,
                        "options": ["A", "B", "C"],
                        "metadata": {"correct_indices": [0, 2]},
                    },
                ],
            )

            answers = {"0": 1, "1": "Detailed response here", "2": [0, 2]}
            graded = exam_service.grade_exam_answers(exam_id, answers, attempt_id=attempt_id)
            assert graded["grading_status"] == "pending_review"
            assert graded["earned_points"] == 5.0
            assert graded["max_points"] == 10.0

            saved = save_submission(
                attempt_id,
                answers,
                graded["correct"],
                graded["total"],
                question_grades=graded["question_grades"],
                earned_points=graded["earned_points"],
                max_points=graded["max_points"],
                grading_status=graded["grading_status"],
            )
            assert saved is True

            pending = list_pending_grading()
            assert any(p["attempt_id"] == attempt_id for p in pending)

            # Grade manual question "1"
            updated_details = grade_submission_manual(
                attempt_id,
                {"1": {"earned_points": 4.5, "feedback": "Strong answer"}},
                "pg_admin@example.com",
            )
            sub = updated_details["attempt"]["submission"]
            assert sub["grading_status"] == "graded"
            assert sub["earned_points"] == 9.5
            assert sub["max_points"] == 10.0
            assert sub["graded_by"] == "pg_admin@example.com"
            assert sub["graded_at"] is not None
            assert sub["question_grades"]["1"]["status"] == "manually_graded"
            assert sub["question_grades"]["1"]["feedback"] == "Strong answer"

            pending_after = list_pending_grading()
            assert not any(p["attempt_id"] == attempt_id for p in pending_after)
        finally:
            if attempt_id is not None:
                with db_cursor(commit=True) as cur:
                    cur.execute("DELETE FROM exam_attempts WHERE id = %s", (attempt_id,))
            with db_cursor(commit=True) as cur:
                cur.execute("DELETE FROM exams WHERE id = %s", (exam_id,))
            exam_service.invalidate_exam_cache(exam_id)
