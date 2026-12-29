# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users
- **Primary:** Recruiters, hiring managers, and software engineers visiting the live portfolio deployment to evaluate SecureExam's engineering quality, AI proctoring reliability, and full-stack depth within 1–2 minutes without creating an account or requiring a webcam.
- **Secondary:** Universities, bootcamps, assessment administrators, and exam candidates running real proctored multi-format assessments (as well as external exam platforms integrating via JS SDK, webhooks, or LTI 1.3).

## Product Purpose
SecureExam is an AI-assisted online examination and academic integrity proctoring platform. It enables institutions and exam providers to author, import, deliver, proctor, and audit multi-format assessments (MCQs, multi-select, short/long answers, sandboxed Python/JavaScript coding questions, and file exercises) while keeping automated integrity decisions fair, auditable, and backed by visual evidence.

Success means:
- A first-time visitor or recruiter can launch a Student Exam, inspect the Admin Console, or open a signed Audit Report in one click—even from a work laptop without a webcam.
- Honest candidates are never unfairly auto-terminated for normal screen reading, brief head scratches, or gradual posture shifts, while clear violations are captured with timestamped snapshot evidence and human-review workflows.

## Positioning
**Fair, false-positive-resistant AI proctoring combined with a full multi-format assessment & B2B integration stack:**
- Unlike naive webcam proctors that auto-terminate students for looking across a wide monitor or briefly scratching their head, SecureExam pairs **personal neutral pose baseline + clamped EMA drift adaptation**, **wall-clock dwell filtering**, **active-UI gaze suppression**, a **rolling 5-minute soft window**, and a strict **Hard vs. Soft violation split** (soft posture/gaze signals capture snapshots and can flag for human review, but never auto-terminate on their own).
- Pairs real-time CV proctoring with multi-format exams, 4-format bulk import (CSV, JSON, IMS QTI 2.1/3.0, Moodle XML), sandboxed Python/JS code auto-grading, an embeddable JS SDK + HMAC-SHA256 webhooks, LTI 1.3 LMS integration, multi-tenant workspaces, GDPR retention purging, and tamper-evident HMAC-SHA256 integrity certificates.

## Operating Context
- **Live Production Deployment:** Vercel SPA (`https://secureexam-psi.vercel.app`) + Render Free Web Service (`https://secureexam-api-xi1y.onrender.com`, 512 MB RAM running `requirements-render-free.txt` with MediaPipe FaceMesh & liveness) + Neon PostgreSQL 16 (`us-west-2`).
- **Full-AI / Self-Hosted Deployment:** Docker Compose or 2 GB+ Render Standard running full MediaPipe FaceMesh + YOLO11 phone detection + DeepFace Facenet512 + Redis 7 + optional S3/R2 snapshot storage.
- **Candidate Flow:** Landing page (`/`) or Login (`/login`) → Pre-Exam Identity Verification (`/face-verify`, with camera above assessment selector and optional Demo Camera fallback) → Fullscreen Lockdown Exam (`/exam`) → Submission & Score/Pending Review summary.
- **Admin & Proctor Flow:** Admin Console (`/admin`) with paginated Sessions, Pending Grading Queue, Multi-Type Exam Builder, Bulk Import Wizard, Partner API & SDK modal, LMS / LTI 1.3 modal, Organizations & Privacy modal, and per-session Audit & Override (`/admin/attempt/:id`) plus public signed reports (`/report/:token`).

## Capabilities and Constraints
- **Must Preserve:** 1-click Demo Mode (`POST /auth/demo-login` for `student` and `admin`, `GET /public/demo-report-token`) and webcam-free **Demo Camera Mode** (`demo_camera: true`, strictly gated by `ENABLE_DEMO_MODE`) so visitors without credentials or cameras can test end-to-end.
- **Must Preserve:** Honest capability reporting across deployment tiers—Render Free (512 MB) runs MediaPipe FaceMesh + liveness (`ENABLE_PHONE_DETECTION=false`, `ENABLE_FACE_IDENTITY=false`) and sleeps after 15 minutes of inactivity (~20–30s cold start); 2 GB+ deployments run full YOLO11 + DeepFace.
- **Must Preserve:** Strict server-side anti-cheat invariants—answer keys and hidden coding test cases are never exposed to student payloads; soft behavioral signals never trigger automatic termination; hard repeat rules and score thresholds (`10` warning / `18` flagged / `24` final warning / `30` hard termination) remain server-authoritative.
- **Must Preserve:** Privacy and security baselines—PyJWT HS256 with JTI revocation, parameterized PostgreSQL queries with `SELECT ... FOR UPDATE`, XXE-safe XML import, scrubbed-env code sandbox, HMAC-SHA256 webhooks & integrity certificates, and GDPR/FERPA snapshot & embedding retention purging.
- **Terminology:** Use "SecureExam", "Candidate", "Proctor / Admin", "Assessment", "Session", "Integrity Risk", "Hard Violation" vs "Soft Signal", "Demo Camera Mode", and "Integrity Seal".

## Brand Commitments
- **Name:** SecureExam
- **Voice:** Direct, technical, institutional, and strictly factual. Avoid marketing hype, vague AI buzzwords, or fabricated social proof.
- **Existing Assets:** Cropped silent H.264 webcam demo loops (`frontend/public/demo/normal-reading.mp4`, `head-scratch.mp4`, `look-away.mp4`, `phone-detected.mp4`, `poster.jpg`) and matching photorealistic demo snapshots (`backend/static/demo_snapshots/*.jpg`).

## Evidence on Hand
- **Live URLs:** `https://secureexam-psi.vercel.app` (frontend), `https://secureexam-api-xi1y.onrender.com/health` and `/ready` (backend + Neon DB).
- **Repository:** `https://github.com/suchit-manthen/Online-exam-cheating-detection`
- **Verified Automated Tests:** 112 backend pytest tests + 47 frontend Vitest tests across 12 suites, plus Ruff and ESLint CI checks.
- **Pre-Seeded Showcase Data:** Two built-in exams (`fullstack_showcase_1` with 8 mixed-format questions and `ai_exam_1` with 10 MCQs) and 3 historical demo attempts (`Completed`, `Flagged` with pending manual grading + snapshots, `Terminated` with phone detection snapshots).
- **Absences (Do Not Fabricate):** No real customer logos, paid institutional testimonials, university counts, or third-party accuracy benchmark percentages.

## Product Principles
1. **Zero-Friction Evaluation First:** Any visitor should be able to experience both the student exam and the admin audit console in one click without credentials or a physical webcam.
2. **Fairness Over Hair-Trigger Automation:** Filter natural human behavior (reading, brief occlusions, posture drift) and reserve automatic termination strictly for verified hard violations; route ambiguous soft signals to human proctor review with snapshot proof.
3. **Verifiable Product Truth:** Show real telemetry, real test results, real code execution, and cryptographic integrity seals rather than placeholder widgets or inflated claims.
4. **Honest Tier Degradation:** Communicate clearly which ML capabilities are active in the current deployment (512 MB MediaPipe tier vs 2 GB full YOLO11/DeepFace tier) without faking missing detectors.

## Accessibility & Inclusion
- Maintain semantic landmarks, keyboard navigation, visible focus states, screen-reader labels, `prefers-reduced-motion` support, and clear error/status announcements across all candidate and admin flows.
