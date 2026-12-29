"""
1-Click Recruiter Demo Mode service.

Idempotently seeds showcase exams, demo users, and realistic historical proctoring
attempts (including generated annotated WebP evidence thumbnails) so the Admin
Dashboard and Public Shareable Audit Report look authentic out of the box.
"""

import json
import logging
import os

import cv2
import numpy as np
from flask import current_app, has_app_context

from config import Config
from db.connection import db_cursor
from db.users import ensure_demo_users
from services.exam_service import seed_default_exams
from services.storage_service import DataUriThumbnailStorage

logger = logging.getLogger(__name__)

DEMO_SHOWCASE_LOCK_KEY = "secureexam:demo_showcase_seed:v1"

DEMO_CANDIDATE_CLEAN = "alex.chen@demo.edu"
DEMO_CANDIDATE_FLAGGED = "priya.nair@demo.edu"
DEMO_CANDIDATE_TERMINATED = "marcus.lee@demo.edu"


def is_demo_mode_enabled() -> bool:
    """Return True only when ENABLE_DEMO_MODE is enabled on Config and active Flask app config."""
    if not bool(getattr(Config, "ENABLE_DEMO_MODE", False)):
        return False
    if has_app_context() and "ENABLE_DEMO_MODE" in current_app.config:
        return bool(current_app.config["ENABLE_DEMO_MODE"])
    return True


def _build_synthetic_cv_frame(event_type: str) -> np.ndarray:
    """Generate a clean 320x240 BGR synthetic camera preview frame tailored to the event type."""
    width, height = 320, 240
    frame = np.full((height, width, 3), (26, 20, 15), dtype=np.uint8)

    # Subtle architectural calibration grid
    for x in range(0, width, 32):
        cv2.line(frame, (x, 24), (x, height), (42, 34, 26), 1)
    for y in range(24, height, 32):
        cv2.line(frame, (0, y), (width, y), (42, 34, 26), 1)

    # Desk horizon line
    cv2.line(frame, (0, 198), (width, 198), (64, 54, 46), 1)

    if event_type == "NO_FACE":
        # Empty workstation silhouette with dashed bounding guide
        cv2.rectangle(frame, (108, 66), (212, 184), (70, 140, 245), 1, cv2.LINE_AA)
        cv2.putText(
            frame,
            "NO FACE IN FRAME",
            (92, 132),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.46,
            (96, 165, 250),
            1,
            cv2.LINE_AA,
        )
        cv2.putText(
            frame,
            "DWELL > 4.0s",
            (116, 154),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.38,
            (148, 163, 184),
            1,
            cv2.LINE_AA,
        )
    elif event_type == "PHONE_DETECTED":
        # Candidate silhouette + YOLO11 red detection bounding box for handheld phone
        cv2.ellipse(frame, (145, 118), (34, 44), 0, 0, 360, (95, 110, 130), 2, cv2.LINE_AA)
        cv2.ellipse(frame, (145, 212), (72, 46), 0, 180, 360, (70, 82, 100), 2, cv2.LINE_AA)
        # Handheld device + YOLO bounding box
        cv2.rectangle(frame, (214, 118), (254, 182), (48, 56, 72), -1)
        cv2.rectangle(frame, (206, 108), (262, 190), (68, 68, 239), 2, cv2.LINE_AA)
        cv2.rectangle(frame, (206, 92), (288, 108), (68, 68, 239), -1)
        cv2.putText(
            frame,
            "PHONE 0.91",
            (210, 104),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.36,
            (248, 250, 252),
            1,
            cv2.LINE_AA,
        )
    elif event_type == "MULTIPLE_FACES":
        # Primary candidate + secondary person bounding boxes
        cv2.ellipse(frame, (118, 118), (32, 42), 0, 0, 360, (110, 130, 150), 2, cv2.LINE_AA)
        cv2.rectangle(frame, (80, 70), (156, 168), (59, 130, 246), 1, cv2.LINE_AA)
        cv2.ellipse(frame, (226, 112), (28, 36), 0, 0, 360, (100, 115, 135), 2, cv2.LINE_AA)
        cv2.rectangle(frame, (192, 70), (260, 156), (68, 68, 239), 2, cv2.LINE_AA)
        cv2.putText(
            frame,
            "FACES: 2",
            (196, 64),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.38,
            (120, 120, 255),
            1,
            cv2.LINE_AA,
        )
    else:
        # LOOKING_LEFT / LOOKING_DOWN head-pose wireframe
        cv2.ellipse(frame, (152, 122), (38, 48), 0, 0, 360, (120, 145, 175), 2, cv2.LINE_AA)
        cv2.ellipse(frame, (156, 218), (78, 48), 0, 180, 360, (75, 90, 110), 2, cv2.LINE_AA)
        cv2.rectangle(frame, (108, 68), (196, 176), (38, 179, 245), 1, cv2.LINE_AA)
        # Yaw / pitch vector arrow
        end_pt = (84, 122) if event_type == "LOOKING_LEFT" else (152, 184)
        cv2.arrowedLine(frame, (142, 122), end_pt, (56, 189, 248), 2, tipLength=0.28)
        metric_text = "YAW -0.25" if event_type == "LOOKING_LEFT" else "PITCH +24.5 DEG"
        cv2.putText(
            frame,
            metric_text,
            (16, 224),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.40,
            (56, 189, 248),
            1,
            cv2.LINE_AA,
        )

    cv2.putText(
        frame,
        "SIMULATED DEMO TELEMETRY",
        (164, 224),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.32,
        (148, 163, 184),
        1,
        cv2.LINE_AA,
    )
    return frame


def _render_demo_snapshot(attempt_id: int, event_type: str) -> str | None:
    """Render an annotated WebP data-URI thumbnail using DataUriThumbnailStorage."""
    storage = DataUriThumbnailStorage()
    frame = _build_synthetic_cv_frame(event_type)
    return storage.save_snapshot(attempt_id, event_type, frame)


def _seed_sample_attempts_in_db() -> int | None:
    """Idempotently seed 3 historical demo attempts and return the FLAGGED demo attempt ID."""
    demo_embedding = json.dumps({"mode": "demo_camera"})

    with db_cursor(commit=True) as cur:
        cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (DEMO_SHOWCASE_LOCK_KEY,))

        # 1. Clean COMPLETED candidate: alex.chen@demo.edu
        cur.execute(
            """
            SELECT id FROM exam_attempts
            WHERE user_id = %s AND exam_id = 'fullstack_showcase_1'
            ORDER BY id ASC
            LIMIT 1
            """,
            (DEMO_CANDIDATE_CLEAN,),
        )
        if cur.fetchone() is None:
            cur.execute(
                """
                INSERT INTO exam_attempts (
                    user_id, account_id, exam_id, status, cheating_score,
                    face_embedding, frames_analyzed, max_frame_gap_seconds,
                    flag_reason, liveness_verified,
                    started_at, last_heartbeat_at, ended_at
                )
                VALUES (
                    %s, NULL, 'fullstack_showcase_1', 'COMPLETED', 0,
                    %s, 96, 3.2,
                    'Completed cleanly with zero integrity violations.', TRUE,
                    NOW() - INTERVAL '3 hours',
                    NOW() - INTERVAL '2 hours 22 minutes',
                    NOW() - INTERVAL '2 hours 22 minutes'
                )
                RETURNING id
                """,
                (DEMO_CANDIDATE_CLEAN, demo_embedding),
            )
            clean_id = cur.fetchone()[0]
            clean_grades = {
                "0": {"question_type": "mcq_single", "earned_points": 2.0, "max_points": 2.0, "status": "auto_graded", "feedback": ""},
                "1": {"question_type": "mcq_single", "earned_points": 2.0, "max_points": 2.0, "status": "auto_graded", "feedback": ""},
                "2": {"question_type": "mcq_multi", "earned_points": 3.0, "max_points": 3.0, "status": "auto_graded", "feedback": ""},
                "3": {"question_type": "short_answer", "earned_points": 4.0, "max_points": 4.0, "status": "auto_graded", "feedback": "Matched 3/3 expected keyword(s)"},
                "4": {"question_type": "short_answer", "earned_points": 4.5, "max_points": 5.0, "status": "manually_graded", "feedback": "Clear HMAC + exponential backoff design."},
                "5": {"question_type": "coding", "earned_points": 6.0, "max_points": 6.0, "status": "auto_graded", "feedback": "Passed 4/4 test case(s)"},
                "6": {"question_type": "coding", "earned_points": 6.0, "max_points": 6.0, "status": "auto_graded", "feedback": "Passed 4/4 test case(s)"},
                "7": {"question_type": "exercise_upload", "earned_points": 4.5, "max_points": 5.0, "status": "manually_graded", "feedback": "Well-structured deployment topology."},
            }
            cur.execute(
                """
                INSERT INTO submissions (
                    attempt_id, answers, score, total_questions,
                    question_grades, earned_points, max_points,
                    grading_status, graded_by, graded_at, submitted_at
                )
                VALUES (
                    %s, %s, 6, 8,
                    %s, 32.0, 33.0,
                    'graded', 'admin@example.com',
                    NOW() - INTERVAL '2 hours 10 minutes',
                    NOW() - INTERVAL '2 hours 22 minutes'
                )
                ON CONFLICT (attempt_id) DO NOTHING
                """,
                (
                    clean_id,
                    json.dumps({
                        "0": 0,
                        "1": 1,
                        "2": [0, 2, 3],
                        "3": "PUT is idempotent; an idempotency key ensures a retry does not create duplicate writes.",
                        "4": "Sign each payload with HMAC-SHA256 + timestamp, enqueue deliveries asynchronously, retry with exponential backoff, and record every attempt.",
                        "5": {"language": "python", "code": "# Verified O(n) Two Sum solution"},
                        "6": {"language": "javascript", "code": "// Verified stack-based Balanced Brackets solution"},
                        "7": {"notes": "Stateless Flask API behind TLS proxy, PostgreSQL primary + Redis state store + S3 snapshot bucket.", "file_name": "secureexam-topology.md"},
                    }),
                    json.dumps(clean_grades),
                ),
            )

        # 2. FLAGGED candidate: priya.nair@demo.edu (also used for /public/demo-report-token)
        cur.execute(
            """
            SELECT id FROM exam_attempts
            WHERE user_id = %s AND exam_id = 'fullstack_showcase_1'
            ORDER BY id ASC
            LIMIT 1
            """,
            (DEMO_CANDIDATE_FLAGGED,),
        )
        flagged_row = cur.fetchone()
        if flagged_row is not None:
            flagged_id = int(flagged_row[0])
        else:
            cur.execute(
                """
                INSERT INTO exam_attempts (
                    user_id, account_id, exam_id, status, cheating_score,
                    face_embedding, frames_analyzed, max_frame_gap_seconds,
                    flag_reason, liveness_verified,
                    started_at, last_heartbeat_at, ended_at
                )
                VALUES (
                    %s, NULL, 'fullstack_showcase_1', 'FLAGGED', 19,
                    %s, 84, 9.4,
                    'Flagged for proctor review: Repeated off-screen glances (LOOKING_LEFT), temporary face absence (NO_FACE), and browser focus loss.',
                    TRUE,
                    NOW() - INTERVAL '95 minutes',
                    NOW() - INTERVAL '58 minutes',
                    NOW() - INTERVAL '58 minutes'
                )
                RETURNING id
                """,
                (DEMO_CANDIDATE_FLAGGED, demo_embedding),
            )
            flagged_id = int(cur.fetchone()[0])

            look_left_snap = _render_demo_snapshot(flagged_id, "LOOKING_LEFT")
            no_face_snap = _render_demo_snapshot(flagged_id, "NO_FACE")

            flagged_events = [
                (
                    "LOOKING_LEFT",
                    2,
                    look_left_snap,
                    {"yaw_offset": -0.24, "dwell_seconds": 4.2, "soft_window_count": 1, "window_seconds": 300},
                    88,
                ),
                (
                    "NO_FACE",
                    2,
                    no_face_snap,
                    {"dwell_seconds": 5.6, "soft_window_count": 2, "window_seconds": 300},
                    82,
                ),
                (
                    "TAB_SWITCH",
                    3,
                    None,
                    {"source": "browser_visibility", "hidden_ms": 4200},
                    77,
                ),
                (
                    "LOOKING_LEFT",
                    2,
                    look_left_snap,
                    {"yaw_offset": -0.27, "dwell_seconds": 4.8, "soft_window_count": 3, "window_seconds": 300},
                    72,
                ),
                (
                    "COPY_ATTEMPT",
                    3,
                    None,
                    {"source": "clipboard_guard"},
                    69,
                ),
                (
                    "NO_FACE",
                    2,
                    no_face_snap,
                    {"dwell_seconds": 6.1, "soft_window_count": 4, "window_seconds": 300},
                    65,
                ),
                (
                    "FULLSCREEN_EXIT_WARNING",
                    2,
                    None,
                    {"source": "fullscreen_guard", "exit_count": 1},
                    62,
                ),
                (
                    "TAB_SWITCH",
                    3,
                    None,
                    {"source": "browser_visibility", "hidden_ms": 6800},
                    60,
                ),
            ]
            for ev_type, weight, evidence_url, details, mins_ago in flagged_events:
                cur.execute(
                    """
                    INSERT INTO cheating_events (attempt_id, event_type, weight, evidence_url, details, created_at)
                    VALUES (%s, %s, %s, %s, %s, NOW() - make_interval(mins => %s))
                    """,
                    (flagged_id, ev_type, weight, evidence_url, json.dumps(details), mins_ago),
                )

            flagged_grades = {
                "0": {"question_type": "mcq_single", "earned_points": 2.0, "max_points": 2.0, "status": "auto_graded", "feedback": ""},
                "1": {"question_type": "mcq_single", "earned_points": 2.0, "max_points": 2.0, "status": "auto_graded", "feedback": ""},
                "2": {"question_type": "mcq_multi", "earned_points": 2.0, "max_points": 3.0, "status": "auto_graded", "feedback": ""},
                "3": {"question_type": "short_answer", "earned_points": 2.67, "max_points": 4.0, "status": "auto_graded", "feedback": "Matched 2/3 expected keyword(s)"},
                "4": {"question_type": "short_answer", "earned_points": 0.0, "max_points": 5.0, "status": "pending_manual", "feedback": ""},
                "5": {"question_type": "coding", "earned_points": 6.0, "max_points": 6.0, "status": "auto_graded", "feedback": "Passed 4/4 test case(s)"},
                "6": {"question_type": "coding", "earned_points": 3.0, "max_points": 6.0, "status": "auto_graded", "feedback": "Passed 2/4 test case(s)"},
                "7": {"question_type": "exercise_upload", "earned_points": 0.0, "max_points": 5.0, "status": "pending_manual", "feedback": ""},
            }
            cur.execute(
                """
                INSERT INTO submissions (
                    attempt_id, answers, score, total_questions,
                    question_grades, earned_points, max_points,
                    grading_status, submitted_at
                )
                VALUES (
                    %s, %s, 3, 8,
                    %s, 17.67, 33.0,
                    'pending_review',
                    NOW() - INTERVAL '58 minutes'
                )
                ON CONFLICT (attempt_id) DO NOTHING
                """,
                (
                    flagged_id,
                    json.dumps({
                        "0": 0,
                        "1": 1,
                        "2": [0, 2],
                        "3": "PUT is idempotent across retry attempts so clients do not trigger side effects twice.",
                        "4": "Use HMAC headers with retries and log failures in PostgreSQL for inspection.",
                        "5": {"language": "python", "code": "# Two Sum solution passed all 4 cases"},
                        "6": {"language": "javascript", "code": "// Partial bracket checker"},
                        "7": {"notes": "Single region Postgres + S3 thumbnails.", "file_name": "notes.txt"},
                    }),
                    json.dumps(flagged_grades),
                ),
            )

        # 3. TERMINATED candidate: marcus.lee@demo.edu
        cur.execute(
            """
            SELECT id FROM exam_attempts
            WHERE user_id = %s AND exam_id = 'ai_exam_1'
            ORDER BY id ASC
            LIMIT 1
            """,
            (DEMO_CANDIDATE_TERMINATED,),
        )
        if cur.fetchone() is None:
            cur.execute(
                """
                INSERT INTO exam_attempts (
                    user_id, account_id, exam_id, status, cheating_score,
                    face_embedding, frames_analyzed, max_frame_gap_seconds,
                    flag_reason, liveness_verified,
                    started_at, last_heartbeat_at, ended_at
                )
                VALUES (
                    %s, NULL, 'ai_exam_1', 'TERMINATED', 30,
                    %s, 42, 4.1,
                    'Terminated: Repeated mobile phone detection (2 occurrences) and integrity score threshold exceeded.',
                    TRUE,
                    NOW() - INTERVAL '48 minutes',
                    NOW() - INTERVAL '31 minutes',
                    NOW() - INTERVAL '31 minutes'
                )
                RETURNING id
                """,
                (DEMO_CANDIDATE_TERMINATED, demo_embedding),
            )
            terminated_id = int(cur.fetchone()[0])

            phone_snap = _render_demo_snapshot(terminated_id, "PHONE_DETECTED")
            multi_snap = _render_demo_snapshot(terminated_id, "MULTIPLE_FACES")
            down_snap = _render_demo_snapshot(terminated_id, "LOOKING_DOWN")

            terminated_events = [
                (
                    "LOOKING_DOWN",
                    2,
                    down_snap,
                    {"pitch_deg": 24.5, "dwell_seconds": 4.0},
                    44,
                ),
                (
                    "PHONE_DETECTED",
                    5,
                    phone_snap,
                    {"confidence": 0.91, "model": "yolo11n", "occurrence": 1},
                    41,
                ),
                (
                    "DEVTOOLS_OPEN",
                    4,
                    None,
                    {"source": "devtools_detector"},
                    38,
                ),
                (
                    "MULTIPLE_FACES",
                    5,
                    multi_snap,
                    {"faces_detected": 2},
                    36,
                ),
                (
                    "TAB_SWITCH",
                    3,
                    None,
                    {"source": "browser_visibility", "hidden_ms": 5100},
                    34,
                ),
                (
                    "FACE_MISMATCH",
                    6,
                    multi_snap,
                    {"cosine_distance": 0.64, "band": "MISMATCH"},
                    32,
                ),
                (
                    "PHONE_DETECTED",
                    5,
                    phone_snap,
                    {"confidence": 0.94, "model": "yolo11n", "occurrence": 2},
                    31,
                ),
            ]
            for ev_type, weight, evidence_url, details, mins_ago in terminated_events:
                cur.execute(
                    """
                    INSERT INTO cheating_events (attempt_id, event_type, weight, evidence_url, details, created_at)
                    VALUES (%s, %s, %s, %s, %s, NOW() - make_interval(mins => %s))
                    """,
                    (terminated_id, ev_type, weight, evidence_url, json.dumps(details), mins_ago),
                )

    return flagged_id


def ensure_demo_showcase_data() -> int | None:
    """
    Idempotently ensure demo accounts, showcase exams, and sample historical attempts exist.
    Returns the attempt ID of the pre-seeded FLAGGED demo session.
    """
    ensure_demo_users()
    seed_default_exams()
    return _seed_sample_attempts_in_db()


def reset_student_demo_locks(email: str) -> int:
    """
    Ensure the demo student account is never blocked by a prior TERMINATED lock
    or MAX_ATTEMPTS_PER_EXAM cap during back-to-back recruiter walkthroughs.
    Archives blocking historical rows under a separate label so Admin history stays intact.
    Returns the number of attempts archived/unblocked.
    """
    cleaned_email = str(email or "").strip().lower()
    demo_student_email = os.environ.get("DEMO_STUDENT_EMAIL", "student@example.com").strip().lower()
    if not cleaned_email or cleaned_email != demo_student_email:
        return 0

    max_attempts = max(1, int(getattr(Config, "MAX_ATTEMPTS_PER_EXAM", 5)))
    archived_count = 0

    with db_cursor(commit=True) as cur:
        # Resolve demo student account_id if present
        cur.execute("SELECT id FROM users WHERE email = %s", (cleaned_email,))
        user_row = cur.fetchone()
        account_id = user_row[0] if user_row else None

        # 1. Archive any TERMINATED attempts for the demo student so EXAM_LOCKED never triggers
        if account_id is not None:
            cur.execute(
                """
                UPDATE exam_attempts
                SET user_id = 'demo_archive_' || id::text || '_' || %s,
                    account_id = NULL
                WHERE (account_id = %s OR user_id = %s)
                  AND status = 'TERMINATED'
                """,
                (cleaned_email, account_id, cleaned_email),
            )
        else:
            cur.execute(
                """
                UPDATE exam_attempts
                SET user_id = 'demo_archive_' || id::text || '_' || %s,
                    account_id = NULL
                WHERE user_id = %s
                  AND status = 'TERMINATED'
                """,
                (cleaned_email, cleaned_email),
            )
        archived_count += cur.rowcount

        # 2. If any exam has reached MAX_ATTEMPTS_PER_EXAM for the demo student,
        # archive oldest closed attempts so at least 2 fresh attempts remain available.
        keep_budget = max(0, max_attempts - 2)
        if account_id is not None:
            cur.execute(
                """
                SELECT exam_id, COUNT(*)
                FROM exam_attempts
                WHERE account_id = %s OR user_id = %s
                GROUP BY exam_id
                HAVING COUNT(*) >= %s
                """,
                (account_id, cleaned_email, max_attempts),
            )
        else:
            cur.execute(
                """
                SELECT exam_id, COUNT(*)
                FROM exam_attempts
                WHERE user_id = %s
                GROUP BY exam_id
                HAVING COUNT(*) >= %s
                """,
                (cleaned_email, max_attempts),
            )

        capped_exams = cur.fetchall()
        for exam_id, total_cnt in capped_exams:
            to_archive = max(1, int(total_cnt) - keep_budget)
            if account_id is not None:
                cur.execute(
                    """
                    UPDATE exam_attempts
                    SET user_id = 'demo_archive_' || id::text || '_' || %s,
                        account_id = NULL
                    WHERE id IN (
                        SELECT id
                        FROM exam_attempts
                        WHERE (account_id = %s OR user_id = %s)
                          AND exam_id = %s
                          AND status <> 'ONGOING'
                        ORDER BY started_at ASC, id ASC
                        LIMIT %s
                    )
                    """,
                    (cleaned_email, account_id, cleaned_email, exam_id, to_archive),
                )
            else:
                cur.execute(
                    """
                    UPDATE exam_attempts
                    SET user_id = 'demo_archive_' || id::text || '_' || %s,
                        account_id = NULL
                    WHERE id IN (
                        SELECT id
                        FROM exam_attempts
                        WHERE user_id = %s
                          AND exam_id = %s
                          AND status <> 'ONGOING'
                        ORDER BY started_at ASC, id ASC
                        LIMIT %s
                    )
                    """,
                    (cleaned_email, cleaned_email, exam_id, to_archive),
                )
            archived_count += cur.rowcount

    return archived_count
