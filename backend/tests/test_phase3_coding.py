"""Phase 3 tests: Sandboxed code runner, /run-code endpoint, hidden test stripping, and proportional auto-grading."""

import base64
import json
import os
import sys
import urllib.request
from datetime import UTC, datetime

import pytest

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from app import create_app
from config import Config
from routes import exam as exam_routes
from services import auth_service, code_runner, exam_service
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
    monkeypatch.setattr(Config, "IS_PRODUCTION", False)
    monkeypatch.setattr(Config, "JUDGE0_URL", None)
    monkeypatch.setattr(Config, "PISTON_URL", None)
    monkeypatch.setattr(Config, "CODE_RUNNER_BACKEND", "auto")

    class _Cfg(Config):
        TESTING = True
        DATABASE_URL = None
        JWT_SECRET_KEY = "phase3-test-jwt-secret-key-at-least-32-chars!"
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


def _coding_exam():
    return {
        "exam_id": "coding_exam_1",
        "title": "Algorithms Coding Exam",
        "description": "Coding assessment",
        "duration_seconds": 1800,
        "is_active": True,
        "pool_size": None,
        "shuffle_options": False,
        "questions": [
            {
                "id": 501,
                "question": "Read two integers and print their sum.",
                "question_type": "coding",
                "points": 10,
                "options": [],
                "metadata": {
                    "language": "python",
                    "starter_code": "a, b = map(int, input().split())\nprint(a + b)",
                    "test_cases": [
                        {
                            "input": "2 3\n",
                            "expected_output": "5\n",
                            "is_hidden": False,
                            "weight": 1.0,
                        },
                        {
                            "input": "10 20\n",
                            "expected_output": "30\n",
                            "is_hidden": True,
                            "weight": 3.0,
                        },
                    ],
                },
            },
            {
                "id": 502,
                "question": "What is 1 + 1?",
                "question_type": "mcq_single",
                "points": 2,
                "options": ["1", "2"],
                "correct_index": 1,
                "metadata": {},
            },
        ],
    }


class _FakeHttpResponse:
    def __init__(self, payload):
        self._data = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class TestLocalSandboxExecution:
    def test_python_local_sandbox_passes_and_normalizes_whitespace(self, monkeypatch):
        monkeypatch.setattr(Config, "IS_PRODUCTION", False)
        monkeypatch.setattr(Config, "JUDGE0_URL", None)
        monkeypatch.setattr(Config, "PISTON_URL", None)
        monkeypatch.setattr(Config, "CODE_RUNNER_BACKEND", "auto")

        code = "import sys\nparts = sys.stdin.read().strip().split()\nprint(int(parts[0]) + int(parts[1]), '  \\r')"
        cases = [
            {"input": "4 6", "expected_output": "10\n", "is_hidden": False, "weight": 1.0},
            {"input": "100 200", "expected_output": "300", "is_hidden": True, "weight": 2.0},
        ]

        sample_res = code_runner.run_code_test_cases("python", code, cases, include_hidden=False)
        assert sample_res["backend"] == "local_sandbox"
        assert sample_res["total"] == 1
        assert sample_res["passed"] == 1
        assert sample_res["results"][0]["status"] == "PASSED"
        assert sample_res["results"][0]["is_hidden"] is False

        full_res = code_runner.run_code_test_cases("python", code, cases, include_hidden=True)
        assert full_res["total"] == 2
        assert full_res["passed"] == 2
        assert full_res["earned_weight"] == 3.0
        assert full_res["total_weight"] == 3.0

    def test_javascript_local_sandbox_execution(self, monkeypatch):
        monkeypatch.setattr(Config, "IS_PRODUCTION", False)
        monkeypatch.setattr(Config, "JUDGE0_URL", None)
        monkeypatch.setattr(Config, "PISTON_URL", None)
        monkeypatch.setattr(Config, "CODE_RUNNER_BACKEND", "auto")

        if code_runner._find_node_executable() is None:
            pytest.skip("Node.js executable not available")

        code = (
            "const fs = require('fs');\n"
            "const nums = fs.readFileSync(0, 'utf8').trim().split(/\\s+/).map(Number);\n"
            "console.log(nums[0] * nums[1]);\n"
        )
        cases = [
            {"input": "3 7", "expected_output": "21", "is_hidden": False},
            {"input": "5 5", "expected_output": "99", "is_hidden": False},
        ]
        res = code_runner.run_code_test_cases("javascript", code, cases, include_hidden=False)
        assert res["backend"] == "local_sandbox"
        assert res["total"] == 2
        assert res["passed"] == 1
        assert res["results"][0]["status"] == "PASSED"
        assert res["results"][1]["status"] == "FAILED"

    def test_python_syntax_error_and_timeout_and_output_cap(self, monkeypatch):
        monkeypatch.setattr(Config, "IS_PRODUCTION", False)
        monkeypatch.setattr(Config, "JUDGE0_URL", None)
        monkeypatch.setattr(Config, "PISTON_URL", None)

        # Syntax error -> ERROR
        syn_res = code_runner.run_code_test_cases(
            "python",
            "def broken(:\n  pass",
            [{"input": "", "expected_output": "", "is_hidden": False}],
        )
        assert syn_res["passed"] == 0
        assert syn_res["results"][0]["status"] == "ERROR"
        assert "SyntaxError" in syn_res["results"][0]["stderr"]

        # Timeout -> TIMEOUT
        timeout_res = code_runner.run_code_test_cases(
            "python",
            "while True:\n    pass",
            [{"input": "", "expected_output": "", "is_hidden": False}],
            timeout_seconds=0.4,
        )
        assert timeout_res["passed"] == 0
        assert timeout_res["results"][0]["status"] == "TIMEOUT"

        # Output size cap
        monkeypatch.setattr(Config, "CODE_MAX_OUTPUT_BYTES", 64)
        cap_res = code_runner.run_code_test_cases(
            "python",
            "print('X' * 500)",
            [{"input": "", "expected_output": "ok", "is_hidden": False}],
        )
        assert "[output truncated]" in cap_res["results"][0]["stdout"]

    def test_secret_env_vars_are_scrubbed(self, monkeypatch):
        monkeypatch.setattr(Config, "IS_PRODUCTION", False)
        monkeypatch.setattr(Config, "JUDGE0_URL", None)
        monkeypatch.setattr(Config, "PISTON_URL", None)

        secret_keys = [
            "DATABASE_URL",
            "JWT_SECRET_KEY",
            "REDIS_URL",
            "AWS_SECRET_ACCESS_KEY",
            "S3_BUCKET",
            "PGPASSWORD",
        ]
        for k in secret_keys:
            monkeypatch.setenv(k, f"top-secret-{k}")

        code = (
            "import os\n"
            f"keys = {secret_keys!r}\n"
            "found = [k for k in keys if os.environ.get(k)]\n"
            "print(','.join(found) if found else 'CLEAN')\n"
        )
        res = code_runner.run_code_test_cases(
            "python",
            code,
            [{"input": "", "expected_output": "CLEAN", "is_hidden": False}],
        )
        assert res["passed"] == 1
        assert res["results"][0]["stdout"].strip() == "CLEAN"

    def test_production_guard_refuses_local_sandbox_unless_allowed(self, monkeypatch):
        monkeypatch.setattr(Config, "IS_PRODUCTION", True)
        monkeypatch.setattr(Config, "ALLOW_LOCAL_CODE_SANDBOX", False)
        monkeypatch.setattr(Config, "JUDGE0_URL", None)
        monkeypatch.setattr(Config, "PISTON_URL", None)
        monkeypatch.setattr(Config, "CODE_RUNNER_BACKEND", "auto")

        with pytest.raises(code_runner.CodeRunnerUnavailableError, match="disabled in production"):
            code_runner.run_code_test_cases(
                "python",
                "print(1)",
                [{"input": "", "expected_output": "1", "is_hidden": False}],
            )

        monkeypatch.setattr(Config, "ALLOW_LOCAL_CODE_SANDBOX", True)
        res = code_runner.run_code_test_cases(
            "python",
            "print(1)",
            [{"input": "", "expected_output": "1", "is_hidden": False}],
        )
        assert res["passed"] == 1
        assert res["backend"] == "local_sandbox"


class TestExternalRunnerAdapters:
    def test_judge0_adapter_mocked(self, monkeypatch):
        monkeypatch.setattr(Config, "IS_PRODUCTION", True)
        monkeypatch.setattr(Config, "JUDGE0_URL", "https://judge0.example.com")
        monkeypatch.setattr(Config, "JUDGE0_API_KEY", "secret-judge0-key")
        monkeypatch.setattr(Config, "PISTON_URL", None)
        monkeypatch.setattr(Config, "CODE_RUNNER_BACKEND", "auto")

        captured = {}

        def fake_urlopen(req, timeout=None):
            captured["url"] = req.full_url
            captured["headers"] = dict(req.header_items())
            captured["body"] = json.loads(req.data.decode("utf-8"))
            return _FakeHttpResponse({
                "status": {"id": 3, "description": "Accepted"},
                "stdout": base64.b64encode(b"42\n").decode("ascii"),
                "stderr": None,
                "time": "0.015",
            })

        monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

        res = code_runner.run_code_test_cases(
            "python",
            "print(42)",
            [{"input": "hi", "expected_output": "42", "is_hidden": False}],
            timeout_seconds=2.5,
        )
        assert res["backend"] == "judge0"
        assert res["passed"] == 1
        assert res["results"][0]["status"] == "PASSED"
        assert res["results"][0]["runtime_ms"] == 15.0
        assert "/submissions?base64_encoded=true&wait=true" in captured["url"]
        assert captured["headers"].get("X-auth-token") == "secret-judge0-key"
        assert captured["body"]["cpu_time_limit"] == 2.5
        assert captured["body"]["memory_limit"] == 128000
        assert base64.b64decode(captured["body"]["source_code"]).decode("utf-8") == "print(42)"

    def test_piston_adapter_mocked_pass_and_timeout(self, monkeypatch):
        monkeypatch.setattr(Config, "IS_PRODUCTION", True)
        monkeypatch.setattr(Config, "JUDGE0_URL", None)
        monkeypatch.setattr(Config, "PISTON_URL", "https://piston.example.com")
        monkeypatch.setattr(Config, "CODE_RUNNER_BACKEND", "auto")

        responses = iter([
            {
                "run": {"stdout": "hello\n", "stderr": "", "code": 0, "signal": None},
            },
            {
                "run": {"stdout": "", "stderr": "", "code": 1, "signal": "SIGKILL"},
            },
        ])
        captured_bodies = []

        def fake_urlopen(req, timeout=None):
            assert req.full_url == "https://piston.example.com/api/v2/execute"
            captured_bodies.append(json.loads(req.data.decode("utf-8")))
            return _FakeHttpResponse(next(responses))

        monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

        res = code_runner.run_code_test_cases(
            "java",
            "class Main {}",
            [
                {"input": "1", "expected_output": "hello", "is_hidden": False},
                {"input": "2", "expected_output": "world", "is_hidden": True},
            ],
            include_hidden=True,
            timeout_seconds=4.0,
        )
        assert res["backend"] == "piston"
        assert res["total"] == 2
        assert res["passed"] == 1
        assert res["results"][0]["status"] == "PASSED"
        assert res["results"][1]["status"] == "TIMEOUT"
        assert captured_bodies[0]["run_timeout"] == 4000


class TestPhase3RoutesAndGrading:
    def test_questions_endpoint_strips_hidden_tests_and_returns_counts(self, client_env, monkeypatch):
        exam = _coding_exam()
        monkeypatch.setattr(
            exam_service, "_resolve_exam", lambda eid: exam if eid == exam["exam_id"] else None
        )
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
                "frames_analyzed": 1,
                "liveness_verified": True,
                "last_frame_at": None,
                "max_frame_gap_seconds": 0.0,
            },
        )
        resp = client_env["client"].get(
            f"/exams/{exam['exam_id']}/questions?attempt_id=10",
            headers=client_env["headers"](),
        )
        assert resp.status_code == 200
        q0 = resp.get_json()["questions"][0]
        assert q0["hidden_test_count"] == 1
        assert len(q0["sample_test_cases"]) == 1
        assert q0["sample_test_cases"][0]["input"] == "2 3\n"
        assert len(q0["metadata"]["test_cases"]) == 1
        # Hidden test case ("10 20") must never appear anywhere in response
        assert "10 20" not in resp.get_data(as_text=True)

    def test_run_code_endpoint_validations_and_sample_execution(self, client_env, monkeypatch):
        exam = _coding_exam()
        monkeypatch.setattr(
            exam_service, "_resolve_exam", lambda eid: exam if eid == exam["exam_id"] else None
        )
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
                "frames_analyzed": 1,
                "liveness_verified": True,
                "last_frame_at": None,
                "max_frame_gap_seconds": 0.0,
            },
        )

        # Missing auth -> 401
        assert client_env["client"].post("/attempts/10/run-code", json={}).status_code == 401

        # Other user -> 403
        other_headers = client_env["headers"](user_id="999", email="other@example.com")
        assert (
            client_env["client"]
            .post(
                "/attempts/10/run-code",
                json={"question_index": 0, "language": "python", "code": "print(5)"},
                headers=other_headers,
            )
            .status_code
            == 403
        )

        # Code > 32 KB -> 400
        too_big = "x = 1\n" * 7000
        r_big = client_env["client"].post(
            "/attempts/10/run-code",
            json={"question_index": 0, "language": "python", "code": too_big},
            headers=client_env["headers"](),
        )
        assert r_big.status_code == 400

        # Non-coding question -> 400
        r_mcq = client_env["client"].post(
            "/attempts/10/run-code",
            json={"question_index": 1, "language": "python", "code": "print(2)"},
            headers=client_env["headers"](),
        )
        assert r_mcq.status_code == 400

        # Valid sample run -> executes ONLY non-hidden test case (total == 1, hidden_test_count == 1)
        r_ok = client_env["client"].post(
            "/attempts/10/run-code",
            json={
                "question_index": 0,
                "language": "python",
                "code": "a, b = map(int, input().split())\nprint(a + b)",
            },
            headers=client_env["headers"](),
        )
        assert r_ok.status_code == 200
        body = r_ok.get_json()
        assert body["passed"] == 1
        assert body["total"] == 1
        assert body["hidden_test_count"] == 1
        assert body["results"][0]["status"] == "PASSED"

    def test_proportional_coding_grading_redacts_hidden_in_end_exam_and_falls_back_when_unavailable(
        self, client_env, monkeypatch
    ):
        exam = _coding_exam()
        monkeypatch.setattr(
            exam_service, "_resolve_exam", lambda eid: exam if eid == exam["exam_id"] else None
        )

        # Code that passes ONLY the sample test ("2 3" -> "5"), fails hidden test ("10 20" -> "30")
        sample_only_code = "print(5)"
        graded = exam_service.grade_exam_answers(
            exam["exam_id"],
            {"0": {"language": "python", "code": sample_only_code}, "1": 1},
        )
        assert graded["grading_status"] == "graded"
        # Sample weight=1.0, hidden weight=3.0 -> 1/4 * 10 = 2.5 pts + 2.0 pts MCQ = 4.5 / 12.0
        assert graded["question_grades"]["0"]["status"] == "auto_graded"
        assert graded["question_grades"]["0"]["earned_points"] == 2.5
        assert graded["question_grades"]["0"]["test_results"]["passed"] == 1
        assert graded["question_grades"]["0"]["test_results"]["total"] == 2
        assert graded["earned_points"] == 4.5
        assert graded["max_points"] == 12.0

        # /end-exam stores full details in DB while redacting hidden test inputs/outputs from student response
        saved_capture = {}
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
                "frames_analyzed": 5,
                "liveness_verified": True,
                "last_frame_at": datetime.now(UTC),
                "max_frame_gap_seconds": 1.0,
            },
        )
        monkeypatch.setattr(exam_routes, "flush_pending_frames", lambda aid: None, raising=False)
        monkeypatch.setattr(ps, "flush_pending_frames", lambda aid: None)
        monkeypatch.setattr(ps, "clear_attempt_state", lambda aid: None)

        def fake_save_sub(attempt_id, answers, score, total, **kwargs):
            saved_capture["question_grades"] = kwargs.get("question_grades")
            return True

        monkeypatch.setattr(exam_routes, "save_submission", fake_save_sub)
        monkeypatch.setattr(
            exam_routes,
            "end_attempt",
            lambda aid, force_flag=False, flag_reason=None: {
                "status": "COMPLETED",
                "score": 0,
                "reason": "Clean session",
            },
        )

        end_resp = client_env["client"].post(
            "/end-exam",
            json={
                "attempt_id": 10,
                "answers": {"0": {"language": "python", "code": sample_only_code}, "1": 1},
            },
            headers=client_env["headers"](),
        )
        assert end_resp.status_code == 200
        # DB received full hidden test breakdown for admin
        db_results = saved_capture["question_grades"]["0"]["test_results"]["results"]
        assert db_results[1]["is_hidden"] is True
        assert db_results[1]["expected_output"] == "30\n"
        # Student HTTP response redacted hidden input/stdout/expected_output
        student_results = end_resp.get_json()["exam_result"]["question_grades"]["0"]["test_results"]["results"]
        assert student_results[1]["is_hidden"] is True
        assert "expected_output" not in student_results[1]
        assert "stdout" not in student_results[1]
        assert "10 20" not in end_resp.get_data(as_text=True)

        # Fallback to pending_manual when runner is unavailable (production without external runner)
        monkeypatch.setattr(Config, "IS_PRODUCTION", True)
        monkeypatch.setattr(Config, "ALLOW_LOCAL_CODE_SANDBOX", False)
        fallback = exam_service.grade_exam_answers(
            exam["exam_id"],
            {"0": {"language": "python", "code": sample_only_code}, "1": 1},
        )
        assert fallback["grading_status"] == "pending_review"
        assert fallback["question_grades"]["0"]["status"] == "pending_manual"
