"""Tests for 1-Click Recruiter Demo Mode, Showcase Exam seeding, Audit Report token, and Demo Camera."""

import base64
import os
import sys

import cv2
import numpy as np
import pytest

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from app import create_app
from config import Config
from db.attempts import create_attempt, create_attempt_guarded, terminate_attempt
from db.connection import db_cursor, init_db_pool
from db.migrate import init_db_schema
from routes import auth as auth_routes
from routes import face_auth as face_auth_routes
from services import auth_service, demo_service, exam_service
from services import proctoring_service as ps
from services.rate_limiter import limiter
from services.state_store import InMemoryStateStore


def _make_tiny_jpeg_data_uri() -> str:
    img = np.full((16, 16, 3), 48, dtype=np.uint8)
    ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), 60])
    assert ok
    return "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode("ascii")


@pytest.fixture
def unit_env(monkeypatch):
    limiter.reset()
    mem_store = InMemoryStateStore(ttl_seconds=300, max_entries=100)
    rev_store = InMemoryStateStore(ttl_seconds=300, max_entries=100)
    old_rev = auth_service._revocation_store
    auth_service.set_revocation_store(rev_store)
    monkeypatch.setattr(ps, "state_store", mem_store)
    monkeypatch.setattr(Config, "DATABASE_URL", None)
    monkeypatch.setattr(Config, "ENABLE_DEMO_MODE", True)

    class _Cfg(Config):
        TESTING = True
        DATABASE_URL = None
        JWT_SECRET_KEY = "demo-mode-unit-test-secret-key-at-least-32-chars!"
        JWT_ISSUER = "secureexam-api"
        SEED_DEMO_USERS = False
        ENABLE_DEMO_MODE = True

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
        yield {"app": app, "client": client, "headers": _headers, "cfg": _Cfg}
    finally:
        auth_service.set_revocation_store(old_rev)
        limiter.reset()


class TestDemoLoginAndCameraUnit:
    def test_demo_login_student_and_admin(self, unit_env, monkeypatch):
        client = unit_env["client"]
        cfg = unit_env["cfg"]

        showcase_calls = []
        unlock_calls = []
        monkeypatch.setattr(auth_routes, "ensure_demo_showcase_data", lambda: showcase_calls.append(1) or 42)
        monkeypatch.setattr(auth_routes, "reset_student_demo_locks", lambda email: unlock_calls.append(email) or 0)

        fake_users = {
            "student@example.com": {"id": 10, "email": "student@example.com", "role": "student"},
            "admin@example.com": {"id": 11, "email": "admin@example.com", "role": "admin"},
        }
        monkeypatch.setattr(auth_routes, "get_user_by_email", lambda email: fake_users.get(email))

        # Student login (default role)
        r_student = client.post("/auth/demo-login", json={})
        assert r_student.status_code == 200
        s_body = r_student.get_json()
        assert s_body["demo_mode"] is True
        assert s_body["token_type"] == "Bearer"
        assert s_body["token"] == s_body["access_token"]
        assert s_body["expires_in"] == cfg.JWT_EXPIRY_MINUTES * 60
        assert s_body["user"] == {"id": 10, "email": "student@example.com", "role": "student"}
        assert unlock_calls == ["student@example.com"]

        claims = auth_service.decode_access_token(
            s_body["token"], secret_key=cfg.JWT_SECRET_KEY, issuer=cfg.JWT_ISSUER
        )
        assert claims["email"] == "student@example.com"
        assert claims["role"] == "student"

        # Token works on /auth/me
        r_me = client.get("/auth/me", headers={"Authorization": f"Bearer {s_body['token']}"})
        assert r_me.status_code == 200
        assert r_me.get_json()["user"]["email"] == "student@example.com"

        # Admin login
        r_admin = client.post("/auth/demo-login", json={"role": "admin"})
        assert r_admin.status_code == 200
        a_body = r_admin.get_json()
        assert a_body["demo_mode"] is True
        assert a_body["user"] == {"id": 11, "email": "admin@example.com", "role": "admin"}
        # Admin login does not call reset_student_demo_locks
        assert len(unlock_calls) == 1
        assert len(showcase_calls) == 2

        # Invalid role rejected with 400
        r_bad = client.post("/auth/demo-login", json={"role": "superadmin"})
        assert r_bad.status_code == 400

    def test_demo_login_and_report_token_return_403_when_disabled(self, unit_env, monkeypatch):
        client = unit_env["client"]
        monkeypatch.setattr(Config, "ENABLE_DEMO_MODE", False)

        r_login = client.post("/auth/demo-login", json={"role": "student"})
        assert r_login.status_code == 403
        assert r_login.get_json()["error"]["code"] == "DEMO_MODE_DISABLED"

        r_admin = client.post("/auth/demo-login", json={"role": "admin"})
        assert r_admin.status_code == 403
        assert r_admin.get_json()["error"]["code"] == "DEMO_MODE_DISABLED"

        r_report = client.get("/public/demo-report-token")
        assert r_report.status_code == 403
        assert r_report.get_json()["error"]["code"] == "DEMO_MODE_DISABLED"

    def test_capture_face_demo_camera_allowed_when_enabled_and_rejected_when_disabled(
        self, unit_env, monkeypatch
    ):
        client = unit_env["client"]
        headers = unit_env["headers"](user_id="10", email="student@example.com", role="student")
        tiny_jpeg = _make_tiny_jpeg_data_uri()

        monkeypatch.setattr(
            face_auth_routes,
            "get_attempt_owner",
            lambda aid: {
                "user_id": "student@example.com",
                "account_id": 10,
                "status": "ONGOING",
                "face_registered": False,
            },
        )
        persisted = {}
        monkeypatch.setattr(
            face_auth_routes,
            "save_face_embedding",
            lambda aid, emb, liveness_verified=False: persisted.update(
                attempt_id=aid, emb=emb, liveness_verified=liveness_verified
            )
            or True,
        )

        # Enabled -> 200 FACE_REGISTERED without calling real CV/liveness
        r_ok = client.post(
            "/capture-face",
            json={"attempt_id": 55, "frame": tiny_jpeg, "demo_camera": True},
            headers=headers,
        )
        assert r_ok.status_code == 200
        body = r_ok.get_json()
        assert body["status"] == "FACE_REGISTERED"
        assert body["identity_tracking"] == "demo_camera"
        assert body["liveness"]["passed"] is True
        assert body["liveness"]["mode"] == "demo_camera"
        assert persisted["attempt_id"] == 55
        assert persisted["emb"] == {"mode": "demo_camera"}
        assert persisted["liveness_verified"] is True

        # Disabled -> 403 DEMO_MODE_DISABLED
        monkeypatch.setattr(Config, "ENABLE_DEMO_MODE", False)
        r_disabled = client.post(
            "/capture-face",
            json={"attempt_id": 55, "frame": tiny_jpeg, "demo_camera": True},
            headers=headers,
        )
        assert r_disabled.status_code == 403
        assert r_disabled.get_json()["error"]["code"] == "DEMO_MODE_DISABLED"


class TestDemoModePostgresEndToEnd:
    @pytest.fixture
    def pg_client(self, monkeypatch):
        if not Config.DATABASE_URL:
            pytest.skip("DATABASE_URL not configured")

        limiter.reset()
        init_db_pool()
        init_db_schema()
        monkeypatch.setattr(Config, "ENABLE_DEMO_MODE", True)

        class _PgCfg(Config):
            TESTING = True
            ENABLE_DEMO_MODE = True
            SEED_DEMO_USERS = True

        app = create_app(_PgCfg)
        yield app.test_client()
        limiter.reset()

    def test_seed_default_exams_seeds_fullstack_showcase_with_8_mixed_questions(self, pg_client):
        exam_service.seed_default_exams()

        detail = exam_service.get_exam_detail("fullstack_showcase_1", include_answers=True)
        assert detail is not None
        assert detail["title"] == "Full-Stack & Algorithms Practical Assessment"
        assert detail["duration_seconds"] == 2700
        assert detail["question_count"] == 8

        questions = detail["questions"]
        types = [q["question_type"] for q in questions]
        assert types.count("mcq_single") == 2
        assert types.count("mcq_multi") == 1
        assert types.count("short_answer") == 2
        assert types.count("coding") == 2
        assert types.count("exercise_upload") == 1

        # Verify short_answer split: 1 auto-graded keyword + 1 long rubric
        short_qs = [q for q in questions if q["question_type"] == "short_answer"]
        assert any(len(q["metadata"].get("expected_keywords") or []) >= 2 for q in short_qs)
        assert any(len(q["metadata"].get("expected_keywords") or []) == 0 and q["metadata"].get("rubric") for q in short_qs)

        # Verify coding split: 1 Python + 1 JavaScript, each with 2 sample + 2 hidden test cases
        coding_qs = [q for q in questions if q["question_type"] == "coding"]
        langs = {q["metadata"]["language"] for q in coding_qs}
        assert langs == {"python", "javascript"}
        for cq in coding_qs:
            tcs = cq["metadata"]["test_cases"]
            sample_tcs = [tc for tc in tcs if not tc.get("is_hidden")]
            hidden_tcs = [tc for tc in tcs if tc.get("is_hidden")]
            assert len(sample_tcs) == 2
            assert len(hidden_tcs) == 2

        # Verify answer keys & hidden tests are stripped for public/student view
        public_qs = exam_service.get_exam_questions("fullstack_showcase_1", include_answers=False)
        assert len(public_qs) == 8
        for pq in public_qs:
            assert "correct_index" not in pq
            assert "correct_indices" not in pq["metadata"]
            assert "expected_keywords" not in pq["metadata"]
            if pq["question_type"] == "coding":
                assert pq["hidden_test_count"] == 2
                assert len(pq["sample_test_cases"]) == 2
                assert all(not tc.get("is_hidden") for tc in pq["metadata"]["test_cases"])

    def test_public_demo_report_token_end_to_end_with_events_and_snapshots(self, pg_client):
        # Idempotent showcase seeding
        first_id = demo_service.ensure_demo_showcase_data()
        second_id = demo_service.ensure_demo_showcase_data()
        assert isinstance(first_id, int) and first_id > 0
        assert first_id == second_id

        with db_cursor() as cur:
            cur.execute(
                """
                SELECT user_id, COUNT(*)
                FROM exam_attempts
                WHERE user_id IN (%s, %s, %s)
                GROUP BY user_id
                """,
                (
                    demo_service.DEMO_CANDIDATE_CLEAN,
                    demo_service.DEMO_CANDIDATE_FLAGGED,
                    demo_service.DEMO_CANDIDATE_TERMINATED,
                ),
            )
            counts = dict(cur.fetchall())
        assert counts[demo_service.DEMO_CANDIDATE_CLEAN] == 1
        assert counts[demo_service.DEMO_CANDIDATE_FLAGGED] == 1
        assert counts[demo_service.DEMO_CANDIDATE_TERMINATED] == 1

        # Mint signed shared report token
        r_tok = pg_client.get("/public/demo-report-token")
        assert r_tok.status_code == 200
        tok_body = r_tok.get_json()
        assert tok_body["attempt_id"] == first_id
        assert tok_body["token"]
        assert tok_body["report_path"] == f"/report/{tok_body['token']}"

        # Verify token end-to-end against GET /public/report/<token>
        r_rep = pg_client.get(f"/public/report/{tok_body['token']}")
        assert r_rep.status_code == 200
        report = r_rep.get_json()
        assert report["attempt_id"] == first_id
        assert report["status"] == "FLAGGED"
        assert report["candidate_label"] == demo_service.DEMO_CANDIDATE_FLAGGED
        assert report["exam_id"] == "fullstack_showcase_1"
        assert len(report["events"]) >= 4

        event_types = {ev["event_type"] for ev in report["events"]}
        assert "LOOKING_LEFT" in event_types
        assert "NO_FACE" in event_types

        snapshots = [ev["evidence_url"] for ev in report["events"] if ev.get("evidence_url")]
        assert len(snapshots) >= 2
        assert all(
            url.startswith("data:image/webp;base64,") or url.startswith("data:image/jpeg;base64,")
            for url in snapshots
        )

    def test_demo_login_unblocks_terminated_student_and_supports_demo_camera_e2e(self, pg_client):
        # Ensure demo student exists and simulate a prior TERMINATED lock on fullstack_showcase_1
        r_init = pg_client.post("/auth/demo-login", json={"role": "student"})
        assert r_init.status_code == 200
        student_user = r_init.get_json()["user"]
        student_email = student_user["email"]
        student_id = student_user["id"]

        locked_attempt_id = create_attempt(student_email, "fullstack_showcase_1", account_id=student_id)
        terminate_attempt(locked_attempt_id)

        # Confirm the lock is active before demo-login
        blocked = create_attempt_guarded(student_email, "fullstack_showcase_1", account_id=student_id)
        assert blocked["created"] is False
        assert blocked["error"] == "EXAM_LOCKED"

        # Calling POST /auth/demo-login as student resets the demo lock
        r_demo = pg_client.post("/auth/demo-login", json={"role": "student"})
        assert r_demo.status_code == 200
        token = r_demo.get_json()["token"]
        headers = {"Authorization": f"Bearer {token}"}

        # Student can now start fullstack_showcase_1 and register via demo_camera
        created_attempt_id = None
        try:
            r_start = pg_client.post(
                "/start-exam",
                json={"exam_id": "fullstack_showcase_1"},
                headers=headers,
            )
            assert r_start.status_code == 201
            created_attempt_id = r_start.get_json()["attempt_id"]

            r_face = pg_client.post(
                "/capture-face",
                json={
                    "attempt_id": created_attempt_id,
                    "frame": _make_tiny_jpeg_data_uri(),
                    "demo_camera": True,
                },
                headers=headers,
            )
            assert r_face.status_code == 200
            face_body = r_face.get_json()
            assert face_body["status"] == "FACE_REGISTERED"
            assert face_body["identity_tracking"] == "demo_camera"
            assert face_body["liveness"]["passed"] is True
        finally:
            with db_cursor(commit=True) as cur:
                if created_attempt_id is not None:
                    cur.execute("DELETE FROM exam_attempts WHERE id = %s", (created_attempt_id,))
                cur.execute("DELETE FROM exam_attempts WHERE id = %s", (locked_attempt_id,))
