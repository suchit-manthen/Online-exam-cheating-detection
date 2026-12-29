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
from config import Config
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
from proctoring.face import analyze_head_pitch
from proctoring.face_auth import average_embeddings, evaluate_face_match
from services.state_store import InMemoryStateStore, RedisStateStore
from services.rate_limiter import RedisSlidingWindowRateLimiter
from services.storage_service import DataUriThumbnailStorage


def _make_dummy_jpeg_data_uri(width=640, height=480):
    img = np.zeros((height, width, 3), dtype=np.uint8)
    ok, buf = cv2.imencode(".jpg", img)
    assert ok
    return "data:image/jpeg;base64," + base64.b64encode(buf).decode("ascii")


class ScoringAndExamServiceTests(unittest.TestCase):
    def test_warning_thresholds(self):
        self.assertIsNone(compute_warning_level(0))
        self.assertIsNone(compute_warning_level(9))
        self.assertEqual(compute_warning_level(10), "WARNING")
        self.assertEqual(compute_warning_level(17), "WARNING")
        self.assertEqual(compute_warning_level(18), "WARNING_YELLOW")
        self.assertEqual(compute_warning_level(23), "WARNING_YELLOW")
        self.assertEqual(compute_warning_level(24), "FINAL_WARNING")
        self.assertEqual(compute_warning_level(29), "FINAL_WARNING")
        self.assertIsNone(compute_warning_level(30))

    def test_repeat_termination_and_flagged_status(self):
        phone_limit = Config.PHONE_REPEAT_LIMIT
        reason = check_termination_reason(10, {"PHONE_DETECTED": phone_limit})
        self.assertIsNotNone(reason)
        self.assertIn("Phone Detected", reason)

        mf_limit = Config.MULTIPLE_FACES_REPEAT_LIMIT
        reason_mf = check_termination_reason(12, {"MULTIPLE_FACES": mf_limit})
        self.assertIsNotNone(reason_mf)
        self.assertIn("Multiple Faces", reason_mf)

        status_mid, _ = compute_final_status(13, {"LOOKING_LEFT": 6, "GAZE_LEFT": 1})
        self.assertEqual(status_mid, "COMPLETED")

        status, _ = compute_final_status(18, {"NO_FACE": 9})
        self.assertEqual(status, "FLAGGED")
        self.assertIn("Flagged", summarize_attempt_reason("FLAGGED", 18, {"NO_FACE": 9}))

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
        test_secret = "super-secret-test-key-at-least-32-bytes"
        wrong_secret = "wrong-secret-test-key-at-least-32-bytes"
        token = create_access_token(
            1, "alice@example.com", "student", secret_key=test_secret, expires_minutes=1
        )
        claims = decode_access_token(token, secret_key=test_secret)
        self.assertEqual(claims["email"], "alice@example.com")
        self.assertEqual(claims["role"], "student")

        with self.assertRaises(AuthError):
            decode_access_token(token, secret_key=wrong_secret)

        expired = create_access_token(
            1, "alice@example.com", "student", secret_key=test_secret, expires_minutes=-1
        )
        with self.assertRaises(AuthError):
            decode_access_token(expired, secret_key=test_secret)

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

    def test_redis_state_store_and_rate_limiter_contract(self):
        class _FakePipe:
            def __init__(self, r):
                self._r = r
                self._ops = []

            def zremrangebyscore(self, k, min_s, max_s):
                self._ops.append(("zrem", k, max_s))
                return self

            def zcard(self, k):
                self._ops.append(("zcard", k))
                return self

            def zadd(self, k, mapping):
                self._ops.append(("zadd", k, mapping))
                return self

            def expire(self, k, ttl):
                return self

            def execute(self):
                out = []
                for op in self._ops:
                    if op[0] == "zrem":
                        _, k, max_s = op
                        self._r._zsets[k] = [(m, s) for m, s in self._r._zsets.get(k, []) if s > max_s]
                        out.append(0)
                    elif op[0] == "zcard":
                        out.append(len(self._r._zsets.get(op[1], [])))
                    elif op[0] == "zadd":
                        _, k, mapping = op
                        self._r._zsets.setdefault(k, []).extend(mapping.items())
                        out.append(len(mapping))
                return out

        class _FakeRedis:
            def __init__(self):
                self._kv = {}
                self._hashes = {}
                self._sets = {}
                self._zsets = {}

            def hgetall(self, k):
                return dict(self._hashes.get(k, {}))

            def hset(self, k, mapping):
                self._hashes.setdefault(k, {}).update(mapping)

            def hincrby(self, k, field, amt):
                h = self._hashes.setdefault(k, {})
                h[field] = int(h.get(field, 0)) + amt
                return h[field]

            def hdel(self, k, field):
                self._hashes.get(k, {}).pop(field, None)

            def get(self, k):
                return self._kv.get(k)

            def set(self, k, v, ex=None, px=None, nx=False):
                if nx and k in self._kv:
                    return False
                self._kv[k] = v
                return True

            def sadd(self, k, member):
                self._sets.setdefault(k, set()).add(member)

            def smembers(self, k):
                return set(self._sets.get(k, set()))

            def expire(self, k, ttl):
                return True

            def delete(self, *keys):
                for k in keys:
                    self._kv.pop(k, None)
                    self._hashes.pop(k, None)
                    self._sets.pop(k, None)
                    self._zsets.pop(k, None)

            def pipeline(self):
                return _FakePipe(self)

            def zrem(self, k, member):
                self._zsets[k] = [(m, s) for m, s in self._zsets.get(k, []) if m != member]

            def zrange(self, k, start, end, withscores=False):
                items = sorted(self._zsets.get(k, []), key=lambda x: x[1])
                return items[start:end + 1] if end >= 0 else items[start:]

            def scan_iter(self, match="*"):
                return list(self._zsets.keys())

        fake = _FakeRedis()
        rstore = RedisStateStore(fake, ttl_seconds=60)
        self.assertEqual(rstore.stats()["backend"], "redis")
        self.assertTrue(rstore.try_acquire_cooldown(10, "PHONE_DETECTED", 5))
        self.assertFalse(rstore.try_acquire_cooldown(10, "PHONE_DETECTED", 5))
        self.assertEqual(rstore.increment_counter(10, "phone"), 1)
        self.assertEqual(rstore.increment_counter(10, "phone"), 2)
        rstore.reset_counter(10, "phone")
        rstore.set_cached_embedding(10, None)
        self.assertEqual(rstore.get_cached_embedding(10), (True, None))
        rstore.set_cached_embedding(10, [0.5, 0.5])
        self.assertEqual(rstore.get_cached_embedding(10), (True, [0.5, 0.5]))
        rstore.update_state(10, {"identity_warned": True})
        self.assertTrue(rstore.get_state(10)["identity_warned"])
        rstore.clear_attempt(10)
        self.assertEqual(rstore.get_state(10), {})

        rlim = RedisSlidingWindowRateLimiter(fake)
        self.assertEqual(rlim.allow("k", 2, 60)[0], True)
        self.assertEqual(rlim.allow("k", 2, 60)[0], True)
        self.assertEqual(rlim.allow("k", 2, 60)[0], False)
        rlim.reset()
        self.assertEqual(rlim.allow("k", 2, 60)[0], True)


class ProctoringStateMachineTests(unittest.TestCase):
    def setUp(self):
        self.aid = 999001
        self._store = InMemoryStateStore(ttl_seconds=300, max_entries=50)
        self._store_patcher = patch.object(ps, "state_store", self._store)
        self._store_patcher.start()
        self.frame = np.zeros((240, 320, 3), dtype=np.uint8)

    def tearDown(self):
        self._store.clear_attempt(self.aid)
        self._store_patcher.stop()

    def _run_sequence(self, steps):
        logged = []
        responses = []

        def fake_log(event_type, attempt_id):
            logged.append((event_type, attempt_id))
            return {"status": None, "warning": "WARNING", "cheating_score": 5}

        with (
            patch.object(ps, "flush_attempt_telemetry"),
            patch.object(ps, "touch_heartbeat"),
            patch.object(ps, "increment_frames_analyzed"),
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
        face_head = {"faces": 1, "direction": "RIGHT", "gaze": "RIGHT", "gaze_event": "GAZE_RIGHT", "event": "LOOKING_RIGHT", "face_crop": None}
        face_multi = {"faces": 2, "direction": "MULTIPLE", "gaze": "NONE", "gaze_event": None, "event": "MULTIPLE_FACES", "face_crop": None}

        # Balanced profile uses wall-clock dwell + hysteresis & deduplicates head & gaze
        responses, logged = self._run_sequence([
            (100.0, True, face_gaze),
            (102.0, True, face_gaze),
            (104.0, False, face_gaze),
            (106.5, False, face_gaze),
            (108.0, False, face_head),
            (110.5, False, face_head),
            (113.5, False, face_head),
            (115.0, False, face_multi),
            (116.5, False, face_multi),
        ])
        event_names = [e[0] for e in logged]
        self.assertIn("PHONE_DETECTED", event_names)
        self.assertIn("GAZE_LEFT", event_names)
        self.assertIn("LOOKING_RIGHT", event_names)
        self.assertNotIn("GAZE_RIGHT", event_names)  # Deduplicated while head is turned right
        self.assertIn("MULTIPLE_FACES", event_names)
        self.assertEqual(responses[1]["confirmed_event"], "PHONE_DETECTED")
        self.assertEqual(responses[8]["confirmed_event"], "MULTIPLE_FACES")

    def test_no_face_logging(self):
        no_face = {"faces": 0, "direction": "NONE", "gaze": "NONE", "gaze_event": None, "event": "NO_FACE", "face_crop": None}
        _, logged = self._run_sequence([
            (100.0, False, no_face),
            (103.0, False, no_face),
            (106.5, False, no_face),
        ])
        self.assertEqual([e[0] for e in logged], ["NO_FACE"])

    def test_dual_band_and_evidence_helpers(self):
        centroid = average_embeddings([[1.0, 0.0, 0.0], [0.9, 0.1, 0.0]])
        self.assertIsNotNone(centroid)
        band_match, _ = evaluate_face_match(centroid, [1.0, 0.0, 0.0])
        self.assertEqual(band_match, "MATCH")
        band_mismatch, _ = evaluate_face_match([1.0, 0.0, 0.0], [0.0, 1.0, 0.0])
        self.assertEqual(band_mismatch, "MISMATCH")

        storage = DataUriThumbnailStorage()
        uri = storage.save_snapshot(999, "PHONE_DETECTED", self.frame)
        self.assertIsNotNone(uri)
        self.assertTrue(uri.startswith("data:image/"))

    def test_head_pitch_down_detection(self):
        class _Lm:
            def __init__(self, x, y):
                self.x = x
                self.y = y

        def _make_face(nose_y):
            lms = [_Lm(0.5, 0.5) for _ in range(300)]
            lms[33] = _Lm(0.35, 0.35)
            lms[263] = _Lm(0.65, 0.35)
            lms[1] = _Lm(0.5, nose_y)
            lms[152] = _Lm(0.5, 0.75)
            lms[61] = _Lm(0.42, 0.62)
            lms[291] = _Lm(0.58, 0.62)
            return lms

        label_ok, evt_ok = analyze_head_pitch(_make_face(0.50), frame_shape=None)
        self.assertEqual(label_ok, "CENTER")
        self.assertIsNone(evt_ok)

        label_down, evt_down = analyze_head_pitch(_make_face(0.66), frame_shape=None)
        self.assertEqual(label_down, "DOWN")
        self.assertEqual(evt_down, "LOOKING_DOWN")

        face_down = {
            "faces": 1,
            "direction": "CENTER",
            "pitch": "DOWN",
            "pitch_event": "LOOKING_DOWN",
            "gaze": "LEFT",
            "gaze_event": "GAZE_LEFT",
            "event": "LOOKING_DOWN",
            "face_crop": None,
        }
        responses, logged = self._run_sequence([
            (300.0, False, face_down),
            (302.5, False, face_down),
            (305.5, False, face_down),
        ])
        self.assertEqual([e[0] for e in logged], ["LOOKING_DOWN"])
        self.assertEqual(responses[2]["confirmed_event"], "LOOKING_DOWN")

    def test_identity_mismatch_warning_preserved_then_terminated(self):
        ref = [1.0, 0.0, 0.0]
        diff = [0.0, 1.0, 0.0]
        face_ok = {"faces": 1, "direction": "CENTER", "gaze": "CENTER", "gaze_event": None, "event": None, "face_crop": self.frame}
        logged = []
        terminated = []

        def fake_log(event_type, attempt_id, **kwargs):
            logged.append(event_type)
            return {"status": None, "warning": "WARNING_YELLOW", "cheating_score": 8}

        with (
            patch.object(ps, "flush_attempt_telemetry"),
            patch.object(ps, "touch_heartbeat"),
            patch.object(ps, "increment_frames_analyzed"),
            patch.object(ps, "get_face_embedding", return_value=ref),
            patch.object(ps, "has_identity_warning", return_value=False),
            patch.object(ps, "detect_phone", return_value=False),
            patch.object(ps, "analyze_face", return_value=face_ok),
            patch.object(ps, "extract_embedding", return_value=diff),
            patch.object(ps, "log_event_and_evaluate", side_effect=fake_log),
            patch.object(ps, "terminate_attempt", side_effect=lambda a: terminated.append(a)),
            patch.object(ps, "evaluate_attempt", return_value={"status": None, "warning": None}),
            patch.object(ps.time, "time") as m_time,
        ):
            r = None
            for i in range(ps.FACE_MISMATCH_CONSECUTIVE):
                m_time.return_value = 200.0 + i * 6.0
                r = ps.process_frame(self.aid, self.frame)
            self.assertEqual(r["warning"], "IDENTITY_MISMATCH")
            self.assertEqual(logged, ["IDENTITY_MISMATCH_WARNING"])

            for i in range(ps.FACE_MISMATCH_CONSECUTIVE, ps.FACE_MISMATCH_CONSECUTIVE * 2):
                m_time.return_value = 200.0 + i * 6.0
                r = ps.process_frame(self.aid, self.frame)
            self.assertEqual(r["status"], "TERMINATED")
            self.assertEqual(logged[-1], "FACE_MISMATCH")
            self.assertEqual(terminated, [self.aid])


@unittest.skipUnless(os.environ.get("DATABASE_URL"), "Requires live DATABASE_URL")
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

        # Student must supply attempt_id on /exams/<id>/questions
        self.assertEqual(
            self.client.get("/exams/ai_exam_1/questions", headers=self.student_headers).status_code,
            400,
        )

        # Admin can preview server-side questions without attempt_id (correct_index hidden)
        q_resp = self.client.get("/exams/ai_exam_1/questions", headers=self.admin_headers)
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
        start_body = r_start.get_json()
        aid = start_body["attempt_id"]
        self.assertEqual(start_body["student_id"], "student@example.com")
        self.assertIn("started_at", start_body)
        self.assertIn("expires_at", start_body)
        self.assertIn("duration_seconds", start_body)

        try:
            # Questions gated until face verification is registered for student attempt
            q_blocked = self.client.get(
                f"/exams/ai_exam_1/questions?attempt_id={aid}",
                headers=self.student_headers,
            )
            self.assertEqual(q_blocked.status_code, 403)
            self.assertEqual(q_blocked.get_json()["error"]["code"], "FACE_VERIFICATION_REQUIRED")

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
            # Because NO_FACE now requires 3 consecutive frames in 'balanced' profile,
            # send a few blank frames and assert NO_FACE is logged (with anti-swap recheck armed).
            ra = self.client.get(f"/admin/attempt/{aid}/details", headers=self.admin_headers)
            self.assertEqual(ra.status_code, 200)
            details = ra.get_json()
            self.assertEqual(details["attempt"]["event_counts"].get("NO_FACE"), 1)
            self.assertEqual(details["attempt"]["event_counts"].get("TAB_SWITCH"), 1)
            self.assertIn("flag_reason", details["attempt"])
            self.assertEqual(details["attempt"]["submission"]["score"], 10)
            self.assertEqual(details["attempt"]["submission"]["total_questions"], 10)
            self.assertIn("evidence_url", details["events"][0])
            self.assertIn("details", details["events"][0])

            rlst = self.client.get("/admin/attempts", headers=self.admin_headers)
            self.assertEqual(rlst.status_code, 200)
            row = next(a for a in rlst.get_json() if a["id"] == aid)
            self.assertIn("flag_reason", row)
            self.assertEqual(row["event_count"], 2)
            self.assertEqual(row["submission"]["score"], 10)

            # Admin CSV export works and includes attempt row
            rcsv = self.client.get("/admin/attempts/export", headers=self.admin_headers)
            self.assertEqual(rcsv.status_code, 200)
            self.assertIn("text/csv", rcsv.content_type)
            self.assertIn("attempt_id,user_id,exam_id", rcsv.get_data(as_text=True))
        finally:
            ps.clear_attempt_state(aid)
            with db_cursor(commit=True) as cur:
                cur.execute("DELETE FROM submissions WHERE attempt_id = %s", (aid,))
                cur.execute("DELETE FROM cheating_events WHERE attempt_id = %s", (aid,))
                cur.execute("DELETE FROM exam_attempts WHERE id = %s", (aid,))

    def test_server_deadline_and_zero_telemetry_gates(self):
        # 1) Zero webcam frames analyzed -> FLAGGED on submit
        r1 = self.client.post("/start-exam", json={"exam_id": "ai_exam_1"}, headers=self.student_headers)
        self.assertEqual(r1.status_code, 201)
        aid1 = r1.get_json()["attempt_id"]
        try:
            end1 = self.client.post("/end-exam", json={"attempt_id": aid1, "answers": {}}, headers=self.student_headers)
            self.assertEqual(end1.status_code, 200)
            self.assertEqual(end1.get_json()["status"], "FLAGGED")
            self.assertIn("telemetry", end1.get_json()["reason"].lower())
        finally:
            ps.clear_attempt_state(aid1)
            with db_cursor(commit=True) as cur:
                cur.execute("DELETE FROM submissions WHERE attempt_id = %s", (aid1,))
                cur.execute("DELETE FROM cheating_events WHERE attempt_id = %s", (aid1,))
                cur.execute("DELETE FROM exam_attempts WHERE id = %s", (aid1,))

        # 2) Late submission past server deadline -> FLAGGED + TIME_LIMIT_EXCEEDED event
        r2 = self.client.post("/start-exam", json={"exam_id": "ai_exam_1"}, headers=self.student_headers)
        self.assertEqual(r2.status_code, 201)
        aid2 = r2.get_json()["attempt_id"]
        try:
            with db_cursor(commit=True) as cur:
                cur.execute(
                    "UPDATE exam_attempts SET started_at = NOW() - INTERVAL '2 hours', frames_analyzed = 5 WHERE id = %s",
                    (aid2,),
                )
            end2 = self.client.post("/end-exam", json={"attempt_id": aid2, "answers": {}}, headers=self.student_headers)
            self.assertEqual(end2.status_code, 200)
            self.assertEqual(end2.get_json()["status"], "FLAGGED")
            self.assertIn("deadline", end2.get_json()["reason"].lower())
            with db_cursor() as cur:
                cur.execute(
                    "SELECT COUNT(*) FROM cheating_events WHERE attempt_id = %s AND event_type = 'TIME_LIMIT_EXCEEDED'",
                    (aid2,),
                )
                self.assertEqual(cur.fetchone()[0], 1)
        finally:
            ps.clear_attempt_state(aid2)
            with db_cursor(commit=True) as cur:
                cur.execute("DELETE FROM submissions WHERE attempt_id = %s", (aid2,))
                cur.execute("DELETE FROM cheating_events WHERE attempt_id = %s", (aid2,))
                cur.execute("DELETE FROM exam_attempts WHERE id = %s", (aid2,))

    def test_active_attempt_resume_and_draft_autosave(self):
        r = self.client.post("/start-exam", json={"exam_id": "ai_exam_1"}, headers=self.student_headers)
        self.assertEqual(r.status_code, 201)
        aid = r.get_json()["attempt_id"]
        try:
            # Save draft answers
            save = self.client.put(
                f"/attempts/{aid}/answers",
                json={"answers": {"0": 1, "3": 2}},
                headers=self.student_headers,
            )
            self.assertEqual(save.status_code, 200)
            self.assertEqual(save.get_json()["saved_count"], 2)

            # GET /attempts/active returns saved draft + remaining_seconds
            act = self.client.get("/attempts/active", headers=self.student_headers)
            self.assertEqual(act.status_code, 200)
            active = act.get_json()["active_attempt"]
            self.assertIsNotNone(active)
            self.assertEqual(active["attempt_id"], aid)
            self.assertEqual(active["draft_answers"], {"0": 1, "3": 2})
            self.assertGreater(active["remaining_seconds"], 0)
            self.assertIn("expires_at", active)
        finally:
            ps.clear_attempt_state(aid)
            with db_cursor(commit=True) as cur:
                cur.execute("DELETE FROM submissions WHERE attempt_id = %s", (aid,))
                cur.execute("DELETE FROM cheating_events WHERE attempt_id = %s", (aid,))
                cur.execute("DELETE FROM exam_attempts WHERE id = %s", (aid,))

    def test_admin_exam_crud_and_csv_alias(self):
        # Student cannot create exams
        self.assertEqual(
            self.client.post("/admin/exams", json={"exam_id": "x"}, headers=self.student_headers).status_code,
            403,
        )

        # CSV .csv alias works
        rcsv = self.client.get("/admin/attempts/export.csv", headers=self.admin_headers)
        self.assertEqual(rcsv.status_code, 200)
        self.assertIn("text/csv", rcsv.content_type)

        test_exam_id = "smoke_db_exam_temp"
        review_attempt_id = None
        try:
            created = self.client.post(
                "/admin/exams",
                json={
                    "exam_id": test_exam_id,
                    "title": "Smoke Test Exam",
                    "description": "Created by smoke_test.py",
                    "duration_seconds": 600,
                    "questions": [
                        {"question": "2 + 2 = ?", "options": ["3", "4", "5"], "correct_index": 1},
                    ],
                },
                headers=self.admin_headers,
            )
            self.assertEqual(created.status_code, 201)
            self.assertEqual(created.get_json()["exam"]["question_count"], 1)

            # Duplicate exam_id returns 409 EXAM_ALREADY_EXISTS
            dup = self.client.post(
                "/admin/exams",
                json={
                    "exam_id": test_exam_id,
                    "title": "Duplicate Smoke Exam",
                    "duration_seconds": 600,
                    "questions": [
                        {"question": "1 + 1 = ?", "options": ["1", "2"], "correct_index": 1},
                    ],
                },
                headers=self.admin_headers,
            )
            self.assertEqual(dup.status_code, 409)
            self.assertEqual(dup.get_json()["error"]["code"], "EXAM_ALREADY_EXISTS")

            listed = self.client.get("/admin/exams", headers=self.admin_headers)
            self.assertEqual(listed.status_code, 200)
            self.assertTrue(any(e["exam_id"] == test_exam_id for e in listed.get_json()["exams"]))

            graded = grade_exam_answers(test_exam_id, {"0": 1})
            self.assertEqual(graded["correct"], 1)
            self.assertEqual(graded["percentage"], 100.0)

            # PUT /admin/exams/<id> updates metadata & questions
            updated = self.client.put(
                f"/admin/exams/{test_exam_id}",
                json={
                    "title": "Updated Smoke Test Exam",
                    "description": "Updated by smoke_test.py",
                    "duration_seconds": 900,
                    "is_active": True,
                    "questions": [
                        {"question": "3 + 3 = ?", "options": ["5", "6", "7"], "correct_index": 1},
                        {"question": "5 + 5 = ?", "options": ["9", "10"], "correct_index": 1},
                    ],
                },
                headers=self.admin_headers,
            )
            self.assertEqual(updated.status_code, 200)
            self.assertEqual(updated.get_json()["exam"]["title"], "Updated Smoke Test Exam")
            self.assertEqual(updated.get_json()["exam"]["question_count"], 2)

            # POST /admin/attempts/<id>/review updates attempt status & review note
            started = self.client.post(
                "/start-exam",
                json={"exam_id": test_exam_id},
                headers=self.student_headers,
            )
            self.assertEqual(started.status_code, 201)
            review_attempt_id = started.get_json()["attempt_id"]
            reviewed = self.client.post(
                f"/admin/attempts/{review_attempt_id}/review",
                json={"status": "COMPLETED", "review_note": "Cleared by smoke test"},
                headers=self.admin_headers,
            )
            self.assertEqual(reviewed.status_code, 200)
            rev_attempt = reviewed.get_json()["attempt"]
            self.assertEqual(rev_attempt["status"], "COMPLETED")
            self.assertEqual(rev_attempt["review_note"], "Cleared by smoke test")
            self.assertEqual(rev_attempt["reviewed_by"], "admin@example.com")

            # DELETE /admin/exams/<id> deactivates the exam
            deleted = self.client.delete(
                f"/admin/exams/{test_exam_id}",
                headers=self.admin_headers,
            )
            self.assertEqual(deleted.status_code, 200)
            self.assertEqual(deleted.get_json()["status"], "DEACTIVATED")
            self.assertFalse(deleted.get_json()["is_active"])
        finally:
            if review_attempt_id is not None:
                ps.clear_attempt_state(review_attempt_id)
            with db_cursor(commit=True) as cur:
                if review_attempt_id is not None:
                    cur.execute("DELETE FROM submissions WHERE attempt_id = %s", (review_attempt_id,))
                    cur.execute("DELETE FROM cheating_events WHERE attempt_id = %s", (review_attempt_id,))
                    cur.execute("DELETE FROM exam_attempts WHERE id = %s", (review_attempt_id,))
                cur.execute("DELETE FROM questions WHERE exam_id = %s", (test_exam_id,))
                cur.execute("DELETE FROM exams WHERE id = %s", (test_exam_id,))


if __name__ == "__main__":
    unittest.main(verbosity=2)
