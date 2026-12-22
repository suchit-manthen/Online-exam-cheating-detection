"""
Comprehensive smoke & state-machine tests for the Online Exam Proctoring backend.
Run from repo root:
    backend\\venv\\Scripts\\python.exe backend\\tests\\smoke_test.py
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
from services.scoring_service import (
    check_termination_reason,
    compute_final_status,
    compute_warning_level,
    summarize_attempt_reason,
)


def _make_dummy_jpeg_data_uri(width=640, height=480):
    img = np.zeros((height, width, 3), dtype=np.uint8)
    ok, buf = cv2.imencode(".jpg", img)
    assert ok
    return "data:image/jpeg;base64," + base64.b64encode(buf).decode("ascii")


class ScoringServiceTests(unittest.TestCase):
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
        # 2x PHONE_DETECTED terminates immediately even if score < 15
        reason = check_termination_reason(10, {"PHONE_DETECTED": 2})
        self.assertIsNotNone(reason)
        self.assertIn("Phone Detected", reason)

        # 2x MULTIPLE_FACES terminates immediately
        reason_mf = check_termination_reason(12, {"MULTIPLE_FACES": 2})
        self.assertIsNotNone(reason_mf)
        self.assertIn("Multiple Faces", reason_mf)

        # Score 8-14 without repeat rule -> FLAGGED on end
        status, _ = compute_final_status(8, {"NO_FACE": 4})
        self.assertEqual(status, "FLAGGED")
        self.assertIn("Flagged", summarize_attempt_reason("FLAGGED", 8, {"NO_FACE": 4}))

        # Score 0 -> COMPLETED clean
        status_ok, _ = compute_final_status(0, {})
        self.assertEqual(status_ok, "COMPLETED")
        self.assertIn("Clean session", summarize_attempt_reason("COMPLETED", 0, {}))


class ProctoringStateMachineTests(unittest.TestCase):
    def setUp(self):
        self.aid = 999001
        ps.clear_attempt_state(self.aid)
        self.frame = np.zeros((240, 320, 3), dtype=np.uint8)

    def tearDown(self):
        ps.clear_attempt_state(self.aid)

    def _run_sequence(self, steps):
        """
        steps: list of (timestamp, phone_detected, face_result, live_embedding)
        returns: (responses, logged_events)
        """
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
            # First 3 mismatches must emit IDENTITY_MISMATCH warning (not overwritten)
            self.assertEqual(r["warning"], "IDENTITY_MISMATCH")
            self.assertEqual(logged, ["IDENTITY_MISMATCH_WARNING"])

            # Next 3 mismatches must terminate
            for i in range(3, 6):
                m_time.return_value = 200.0 + i * 6.0
                r = ps.process_frame(self.aid, self.frame)
            self.assertEqual(r["status"], "TERMINATED")
            self.assertEqual(logged[-1], "FACE_MISMATCH")
            self.assertEqual(terminated, [self.aid])


class LiveApiSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app()
        cls.client = cls.app.test_client()
        cls.data_uri = _make_dummy_jpeg_data_uri()

    def test_health_and_ready(self):
        h = self.client.get("/health")
        self.assertEqual(h.status_code, 200)
        self.assertEqual(h.get_json()["status"], "ok")
        self.assertTrue(h.headers.get("X-Request-ID"))

        r = self.client.get("/ready")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["database"], "up")

    def test_validation_and_404_errors(self):
        self.assertEqual(self.client.post("/end-exam", json={}).status_code, 400)
        self.assertEqual(self.client.post("/end-exam", json={"attempt_id": "abc"}).status_code, 400)
        self.assertEqual(self.client.post("/end-exam", json={"attempt_id": 999999999}).status_code, 404)
        self.assertEqual(self.client.post("/log-event", json={"attempt_id": 999999999, "event": "TAB_SWITCH"}).status_code, 404)
        self.assertEqual(self.client.post("/capture-face", json={"attempt_id": 1}).status_code, 400)
        self.assertEqual(self.client.post("/analyze-frame", json={"attempt_id": "bad", "image": "x"}).status_code, 400)
        self.assertEqual(self.client.post("/analyze-frame", json={"attempt_id": 1, "image": "not-base64!!!"}).status_code, 400)

    def test_full_lifecycle_and_concurrent_frames(self):
        # 1. Start exam
        r_start = self.client.post("/start-exam", json={"exam_id": "smoke_test"})
        self.assertEqual(r_start.status_code, 201)
        aid = r_start.get_json()["attempt_id"]

        try:
            # 2. Measure single-frame latency
            t0 = time.perf_counter()
            rf = self.client.post("/analyze-frame", json={"attempt_id": aid, "image": self.data_uri})
            elapsed_ms = (time.perf_counter() - t0) * 1000
            self.assertEqual(rf.status_code, 200)
            print(f"[PERF] Single /analyze-frame latency: {elapsed_ms:.1f} ms")

            # 3. 8-way concurrent frame burst (verifies thread-safety & pool stability)
            def _send(_):
                c = self.app.test_client()
                resp = c.post("/analyze-frame", json={"attempt_id": aid, "image": self.data_uri})
                return resp.status_code, resp.get_json()

            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
                results = list(ex.map(_send, range(8)))
            for status, body in results:
                self.assertEqual(status, 200, f"Concurrent frame failed: {body}")

            # 4. Log event & verify admin details
            rl = self.client.post("/log-event", json={"attempt_id": aid, "event": "TAB_SWITCH"})
            self.assertEqual(rl.status_code, 200)
            self.assertGreater(rl.get_json()["cheating_score"], 0)

            ra = self.client.get(f"/admin/attempt/{aid}/details")
            self.assertEqual(ra.status_code, 200)
            details = ra.get_json()
            self.assertEqual(details["attempt"]["event_counts"].get("NO_FACE"), 1)
            self.assertEqual(details["attempt"]["event_counts"].get("TAB_SWITCH"), 1)
            self.assertIn("flag_reason", details["attempt"])
            self.assertEqual(len(details["events"]), 2)

            # Admin list endpoint includes flag_reason & event_count
            rlst = self.client.get("/admin/attempts")
            self.assertEqual(rlst.status_code, 200)
            row = next(a for a in rlst.get_json() if a["id"] == aid)
            self.assertIn("flag_reason", row)
            self.assertEqual(row["event_count"], 2)

            # 5. End exam
            re_end = self.client.post("/end-exam", json={"attempt_id": aid})
            self.assertEqual(re_end.status_code, 200)
            self.assertIn(re_end.get_json()["status"], ("COMPLETED", "FLAGGED", "TERMINATED"))
        finally:
            ps.clear_attempt_state(aid)
            with db_cursor(commit=True) as cur:
                cur.execute("DELETE FROM cheating_events WHERE attempt_id = %s", (aid,))
                cur.execute("DELETE FROM exam_attempts WHERE id = %s", (aid,))


if __name__ == "__main__":
    unittest.main(verbosity=2)
