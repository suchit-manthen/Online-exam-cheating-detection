"""
Comprehensive unit, auth/security, StateStore, and live PostgreSQL integration tests
for the Online Exam Proctoring backend.

Run from repo root:
    python backend/tests/smoke_test.py
"""
import base64
import concurrent.futures
import os
import sys
import time
import unittest
from unittest.mock import patch

import cv2
import numpy as np

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(BACKEND_DIR)
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from app import create_app
from db.connection import db_cursor
from services import proctoring_service as ps
from services.auth_service import AuthError, create_access_token, decode_access_token
from services.exam_service import get_exam_questions, grade_exam_answers
from services.rate_limiter import limiter
from services.scoring_service import (
    check_termination_reason,
    compute_final_status,
    compute_warning_level,
    summarize_attempt_reason,
)
from services.state_store import InMemoryStateStore


def _make_dummy_jpeg_data_uri(width=640, height=480):
    img = np.zeros((height, width, 3), dtype=np.uint8)
    ok, buf = cv2.imencode(".jpg", img)
    assert ok
    return "data:image/jpeg;base64," + base64.b64encode(buf).decode("ascii")


class ScoringAndExamServiceTests(unittest.TestCase):
    def test_warning_thresholds(self):
        self.assertIsNone(compute_warning_level(0))
        self.assertIsNone(compute_warning_level(4))
        self.assertEqual(compute_warning_level(5), "WARNING")
        self.assertEqual(compute_warning_level(7), "WARNING")
        self.assertEqual(compute_warning_level(8), "WARNING_YELLOW")
        self.assertEqual(compute_warning_level(11), "WARNING_YELLOW")
        self.assertEqual(compute_warning_level(12), "FINAL_WARNING")
        self.assertEqual(compute_warning_level(14), "FINAL_WARNING")
        self.assertIsNone(compute_warning_level(15))

    def test_repeat_termination_and_flagged_status(self):
        reason = check_termination_reason(10, {"PHONE_DETECTED": 2})
        self.assertIsNotNone(reason)
        self.assertIn("Phone Detected", reason)

        reason_mf = check_termination_reason(12, {"MULTIPLE_FACES": 2})
        self.assertIsNotNone(reason_mf)
        self.assertIn("Multiple Faces", reason_mf)

        status, _ = compute_final_status(8, {"NO_FACE": 4})
        self.assertEqual(status, "FLAGGED")
        self.assertIn("Flagged", summarize_attempt_reason("FLAGGED", 8, {"NO_FACE": 4}))

        status_ok, _ = compute_final_status(0, {})
        self.assertEqual(status_ok, "COMPLETED")
        self.assertIn("Clean session", summarize_attempt_reason("COMPLETED", 0, {}))

    def test_exam_grading_defensive(self):
        questions = get_exam_questions("ai_exam_1", include_answers=True)
        perfect_answers = {str(i): q["correct_index"] for i, q in enumerate(questions)}
        res = grade_exam_answers("ai_exam_1", perfect_answers)
        self.assertEqual(res["correct"], len(questions))
        self.assertEqual(res["total"], len(questions))
        self.assertEqual(res["percentage"], 100.0)

        # Invalid/non-numeric/out-of-bounds answers should not raise
        bad_res = grade_exam_answers("ai_exam_1", {"0": "invalid", "1": 999, "2": True, "3": None})
        self.assertEqual(bad_res["correct"], 0)
        self.assertEqual(bad_res["answered"], 0)


class StateStoreAndAuthTests(unittest.TestCase):
    def test_jwt_roundtrip_and_expiry(self):
        token = create_access_token(
            1, "alice@example.com", "student", secret_key="super-secret-test-key", expires_minutes=1
        )
        claims = decode_access_token(token, secret_key="super-secret-test-key")
        self.assertEqual(claims["email"], "alice@example.com")
        self.assertEqual(claims["role"], "student")

        with self.assertRaises(AuthError):
            decode_access_token(token, secret_key="wrong-key")

        expired = create_access_token(
            1, "alice@example.com", "student", secret_key="super-secret-test-key", expires_minutes=-1
        )
        with self.assertRaises(AuthError):
            decode_access_token(expired, secret_key="super-secret-test-key")

    def test_in_memory_state_store_cooldown_and_bounds(self):
        store = InMemoryStateStore(ttl_seconds=60, max_entries=2)
        self.assertTrue(store.try_acquire_cooldown(1, "PHONE_DETECTED", 5, now=100.0))
        self.assertFalse(store.try_acquire_cooldown(1, "PHONE_DETECTED", 5, now=102.0))
        self.assertTrue(store.try_acquire_cooldown(1, "PHONE_DETECTED", 5, now=106.0))

        # Bounded LRU evicts oldest attempt when max_entries exceeded
        store.update_state(2, {"x": 2})
        store.update_state(3, {"x": 3})
        self.assertEqual(store.stats()["tracked_attempts"], 2)
        self.assertEqual(store.get_state(1), {})

        store.set_cached_embedding(2, [0.1, 0.2])
        self.assertEqual(store.get_cached_embedding(2), (True, [0.1, 0.2]))
        store.clear_attempt(2)
        self.assertEqual(store.get_cached_embedding(2), (False, None))


class ProctoringStateMachineTests(unittest.TestCase):
    def setUp(self):
        self.aid = 999001
        ps.clear_attempt_state(self.aid)
        self.frame = np.zeros((240, 320, 3), dtype=np.uint8)

    def tearDown(self):
        ps.clear_attempt_state(self.aid)

    def _run_sequence(self, steps):
        logged = []
        responses = []

        def fake_log(event_type, attempt_id):
            logged.append((event_type, attempt_id))
            return {"status": None, "warning": "WARNING", "cheating_score": 5}

        with (
            patch.object(ps, "touch_heartbeat"),
            patch.object(ps, "get_face_embedding", return_value=None),
            patch.object(ps, "detect_phone") as m_phone,
            patch.object(ps, "analyze_face") as m_face,
            patch.object(ps, "log_event_and_evaluate", side_effect=fake_log),
            patch.object(ps, "evaluate_attempt", return_value={"status": None, "warning": None}),
            patch.object(ps.time, "time") as m_time,
        ):
            for ts, phone, face_res in steps:
                m_time.return_value = ts
                m_phone.return_value = phone
                m_face.return_value = face_res
                responses.append(ps.process_frame(self.aid, self.frame))
        return responses, logged

    def test_phone_and_gaze_and_head_logging(self):
        face_gaze = {"faces": 1, "direction": "CENTER", "gaze": "LEFT", "gaze_event": "GAZE_LEFT", "event": "GAZE_LEFT", "face_crop": None}
        face_head = {"faces": 1, "direction": "RIGHT", "gaze": "CENTER", "gaze_event": None, "event": "LOOKING_RIGHT", "face_crop": None}
        face_multi = {"faces": 2, "direction": "MULTIPLE", "gaze": "NONE", "gaze_event": None, "event": "MULTIPLE_FACES", "face_crop": None}

        responses, logged = self._run_sequence([
            (100.0, True, face_gaze),
            (101.0, False, face_head),
            (102.0, False, face_multi),
        ])
        event_names = [e[0] for e in logged]
        self.assertIn("PHONE_DETECTED", event_names)
        self.assertIn("GAZE_LEFT", event_names)
        self.assertIn("LOOKING_RIGHT", event_names)
        self.assertIn("MULTIPLE_FACES", event_names)
        self.assertEqual(responses[0]["active_event"], "PHONE_DETECTED")
        self.assertEqual(responses[2]["active_event"], "MULTIPLE_FACES")

    def test_no_face_logging(self):
        no_face = {"faces": 0, "direction": "NONE", "gaze": "NONE", "gaze_event": None, "event": "NO_FACE", "face_crop": None}
        _, logged = self._run_sequence([
            (100.0, False, no_face),
            (102.0, False, no_face),
        ])
        self.assertEqual([e[0] for e in logged], ["NO_FACE"])

    def test_identity_mismatch_warning_preserved_then_terminated(self):
        ref = [1.0, 0.0, 0.0]
        diff = [0.0, 1.0, 0.0]
        face_ok = {"faces": 1, "direction": "CENTER", "gaze": "CENTER", "gaze_event": None, "event": None, "face_crop": self.frame}
        logged = []
        terminated = []

        def fake_log(event_type, attempt_id):
            logged.append(event_type)
            return {"status": None, "warning": "WARNING_YELLOW", "cheating_score": 8}

        with (
            patch.object(ps, "touch_heartbeat"),
            patch.object(ps, "get_face_embedding", return_value=ref),
            patch.object(ps, "detect_phone", return_value=False),
            patch.object(ps, "analyze_face", return_value=face_ok),
            patch.object(ps, "extract_embedding", return_value=diff),
            patch.object(ps, "log_event_and_evaluate", side_effect=fake_log),
            patch.object(ps, "terminate_attempt", side_effect=lambda a: terminated.append(a)),
            patch.object(ps, "evaluate_attempt", return_value={"status": None, "warning": None}),
            patch.object(ps.time, "time") as m_time,
        ):
            r = None
            for i in range(3):
                m_time.return_value = 200.0 + i * 6.0
                r = ps.process_frame(self.aid, self.frame)
            self.assertEqual(r["warning"], "IDENTITY_MISMATCH")
            self.assertEqual(logged, ["IDENTITY_MISMATCH_WARNING"])

            for i in range(3, 6):
                m_time.return_value = 200.0 + i * 6.0
                r = ps.process_frame(self.aid, self.frame)
            self.assertEqual(r["status"], "TERMINATED")
            self.assertEqual(logged[-1], "FACE_MISMATCH")
            self.assertEqual(terminated, [self.aid])


class LiveApiSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        limiter.reset()
        cls.app = create_app()
        cls.client = cls.app.test_client()
        cls.data_uri = _make_dummy_jpeg_data_uri()

        s_resp = cls.client.post("/auth/login", json={"email": "student@example.com", "password": "exam123"})
        assert s_resp.status_code == 200, f"Student login failed: {s_resp.get_json()}"
        cls.student_headers = {"Authorization": f"Bearer {s_resp.get_json()['token']}"}

        a_resp = cls.client.post("/auth/login", json={"email": "admin@example.com", "password": "admin123"})
        assert a_resp.status_code == 200, f"Admin login failed: {a_resp.get_json()}"
        cls.admin_headers = {"Authorization": f"Bearer {a_resp.get_json()['token']}"}

    def test_health_ready_and_security_headers(self):
        root = self.client.get("/")
        self.assertEqual(root.status_code, 200)
        self.assertEqual(root.get_json()["status"], "ok")

        h = self.client.get("/health")
        self.assertEqual(h.status_code, 200)
        body = h.get_json()
        self.assertEqual(body["status"], "ok")
        self.assertIn("state_store", body)
        self.assertIn("capabilities", body)
        self.assertTrue(h.headers.get("X-Request-ID"))
        self.assertEqual(h.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(h.headers.get("X-Frame-Options"), "DENY")

        r = self.client.get("/ready")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["database"], "up")

    def test_auth_rbac_and_allowlist(self):
        # Unauthenticated requests blocked with 401
        self.assertEqual(self.client.get("/admin/attempts").status_code, 401)
        self.assertEqual(self.client.post("/start-exam", json={}).status_code, 401)
        self.assertEqual(self.client.post("/log-event", json={"attempt_id": 1, "event": "TAB_SWITCH"}).status_code, 401)

        # Student cannot access admin endpoints (403)
        self.assertEqual(self.client.get("/admin/attempts", headers=self.student_headers).status_code, 403)

        # Auth /me returns current user
        me = self.client.get("/auth/me", headers=self.student_headers)
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.get_json()["user"]["email"], "student@example.com")
        self.assertEqual(me.headers.get("Cache-Control"), "no-store")

        # Disallowed event type rejected (400)
        bad_evt = self.client.post(
            "/log-event",
            json={"attempt_id": 1, "event": "FAKE_ADMIN_EVENT"},
            headers=self.student_headers,
        )
        self.assertEqual(bad_evt.status_code, 400)

        # Server-side questions hide correct_index and include metadata
        q_resp = self.client.get("/exams/ai_exam_1/questions", headers=self.student_headers)
        self.assertEqual(q_resp.status_code, 200)
        q_body = q_resp.get_json()
        self.assertIn("title", q_body)
        self.assertIn("duration_seconds", q_body)
        questions = q_body["questions"]
        self.assertEqual(len(questions), 10)
        self.assertNotIn("correct_index", questions[0])

    def test_validation_and_404_errors(self):
        self.assertEqual(self.client.post("/end-exam", json={}, headers=self.student_headers).status_code, 400)
        self.assertEqual(self.client.post("/end-exam", json={"attempt_id": "abc"}, headers=self.student_headers).status_code, 400)
        self.assertEqual(self.client.post("/end-exam", json={"attempt_id": 999999999}, headers=self.student_headers).status_code, 404)
        self.assertEqual(self.client.post("/log-event", json={"attempt_id": 999999999, "event": "TAB_SWITCH"}, headers=self.student_headers).status_code, 404)
        self.assertEqual(self.client.post("/capture-face", json={"attempt_id": 1}, headers=self.student_headers).status_code, 400)
        self.assertEqual(self.client.post("/analyze-frame", json={"attempt_id": "bad", "image": "x"}, headers=self.student_headers).status_code, 400)

    def test_full_lifecycle_and_concurrent_frames(self):
        r_start = self.client.post("/start-exam", json={"exam_id": "ai_exam_1"}, headers=self.student_headers)
        self.assertEqual(r_start.status_code, 201)
        aid = r_start.get_json()["attempt_id"]
        self.assertEqual(r_start.get_json()["student_id"], "student@example.com")

        try:
            # Standardized error structure on blank image face capture
            rc = self.client.post(
                "/capture-face",
                json={"attempt_id": aid, "frame": self.data_uri},
                headers=self.student_headers,
            )
            self.assertEqual(rc.status_code, 400)
            self.assertIsInstance(rc.get_json()["error"], dict)
            self.assertEqual(rc.get_json()["error"]["code"], "NO_FACE_DETECTED")

            t0 = time.perf_counter()
            rf = self.client.post("/analyze-frame", json={"attempt_id": aid, "image": self.data_uri}, headers=self.student_headers)
            elapsed_ms = (time.perf_counter() - t0) * 1000
            self.assertEqual(rf.status_code, 200)
            print(f"[PERF] Single /analyze-frame latency: {elapsed_ms:.1f} ms")

            def _send(_):
                c = self.app.test_client()
                resp = c.post("/analyze-frame", json={"attempt_id": aid, "image": self.data_uri}, headers=self.student_headers)
                return resp.status_code, resp.get_json()

            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
                results = list(ex.map(_send, range(8)))
            for status, body in results:
                self.assertEqual(status, 200, f"Concurrent frame failed: {body}")

            rl = self.client.post("/log-event", json={"attempt_id": aid, "event": "TAB_SWITCH"}, headers=self.student_headers)
            self.assertEqual(rl.status_code, 200)
            self.assertGreater(rl.get_json()["cheating_score"], 0)

            # Submit with all 10 correct answers -> server-side grading
            correct_answers = {
                str(i): q["correct_index"]
                for i, q in enumerate(get_exam_questions("ai_exam_1", include_answers=True))
            }
            re_end = self.client.post(
                "/end-exam",
                json={"attempt_id": aid, "answers": correct_answers},
                headers=self.student_headers,
            )
            self.assertEqual(re_end.status_code, 200)
            body = re_end.get_json()
            self.assertIn(body["status"], ("COMPLETED", "FLAGGED", "TERMINATED"))
            self.assertEqual(body["exam_result"]["correct"], 10)
            self.assertEqual(body["exam_result"]["percentage"], 100.0)

            # Closed attempt rejects new face capture (409) and short-circuits analyze-frame
            rc_closed = self.client.post(
                "/capture-face",
                json={"attempt_id": aid, "frame": self.data_uri},
                headers=self.student_headers,
            )
            self.assertEqual(rc_closed.status_code, 409)

            rf_closed = self.client.post(
                "/analyze-frame",
                json={"attempt_id": aid, "image": self.data_uri},
                headers=self.student_headers,
            )
            self.assertEqual(rf_closed.status_code, 200)
            self.assertEqual(rf_closed.get_json()["status"], body["status"])

            # Admin views include submission score + events
            ra = self.client.get(f"/admin/attempt/{aid}/details", headers=self.admin_headers)
            self.assertEqual(ra.status_code, 200)
            details = ra.get_json()
            self.assertEqual(details["attempt"]["event_counts"].get("NO_FACE"), 1)
            self.assertEqual(details["attempt"]["event_counts"].get("TAB_SWITCH"), 1)
            self.assertIn("flag_reason", details["attempt"])
            self.assertEqual(details["attempt"]["submission"]["score"], 10)
            self.assertEqual(details["attempt"]["submission"]["total_questions"], 10)

            rlst = self.client.get("/admin/attempts", headers=self.admin_headers)
            self.assertEqual(rlst.status_code, 200)
            row = next(a for a in rlst.get_json() if a["id"] == aid)
            self.assertIn("flag_reason", row)
            self.assertEqual(row["event_count"], 2)
            self.assertEqual(row["submission"]["score"], 10)
        finally:
            ps.clear_attempt_state(aid)
            with db_cursor(commit=True) as cur:
                cur.execute("DELETE FROM submissions WHERE attempt_id = %s", (aid,))
                cur.execute("DELETE FROM cheating_events WHERE attempt_id = %s", (aid,))
                cur.execute("DELETE FROM exam_attempts WHERE id = %s", (aid,))


if __name__ == "__main__":
    unittest.main(verbosity=2)
