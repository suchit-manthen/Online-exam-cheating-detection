# Project Audit — AI-Based Online Exam Proctoring System

This audit covers the complete full-stack codebase (`frontend/`, `backend/`, PostgreSQL schema, ML proctoring pipeline, security posture, and deployment readiness for **Vercel** + **Render**).

---

## Architecture Overview

| Layer | Technology | Entry / Key Files |
| :--- | :--- | :--- |
| **Frontend** | React 19 + Vite 7 + React Router 7 | `frontend/src/App.jsx`, `frontend/src/config/api.js`, `frontend/src/pages/*` |
| **Backend API** | Python 3.12 + Flask 3.1 (Blueprints) + Gunicorn | `backend/app.py`, `backend/routes/*`, `backend/services/*` |
| **Database** | PostgreSQL (`psycopg2` `ThreadedConnectionPool`) | `backend/db/schema.sql`, `backend/db/connection.py`, `backend/db/migrate.py` |
| **AI Proctoring** | OpenCV, MediaPipe, Ultralytics YOLOv11, DeepFace (Facenet512) | `backend/proctoring/face.py`, `face_auth.py`, `phone.py` |

---

## Identified Issues, Root Causes & Resolutions

### Critical Severity

| # | Area | Issue | Root Cause | Solution Implemented |
| :--- | :--- | :--- | :--- | :--- |
| 1 | **Backend / DevOps** | `backend/requirements.txt` failed to install on Linux/Render | File was encoded as **UTF-16LE with CRLF** (Windows PowerShell `pip freeze` output) and contained ~200 unrelated global packages (`jupyterlab`, `spacy`, `google-genai`, `Flask-SQLAlchemy`, etc.). Root `requirements.txt` was also a 0-byte file. | Rewrote `backend/requirements.txt` in clean UTF-8 with only real production dependencies (`opencv-python-headless` for headless Linux), added `backend/requirements-lite.txt` for 512 MB tiers/CI, and removed the empty root `requirements.txt`. |
| 2 | **Full-Stack Integration** | Exam questions and server-side grading were completely mismatched | `frontend/src/pages/Exam.jsx` imported 15 hardcoded questions from `frontend/src/data/questions.js`, ignoring `GET /exams/ai_exam_1/questions` (which had 4 different AI questions). Submitted answers were graded against the wrong question bank, and `Exam.jsx` discarded the returned `exam_result`. | Made `backend/services/exam_service.py` the single source of truth (10-question assessment with metadata & duration), updated `Exam.jsx` to fetch questions dynamically from `/exams/<exam_id>/questions`, removed dead `questions.js`, and displayed real graded scores on submission. |
| 3 | **Backend / Performance** | ML models loaded synchronously at module import time | `backend/proctoring/phone.py` (`YOLO(...)`), `face.py` (`FaceMesh`/`FaceDetection`), and `face_auth.py` (`from deepface import DeepFace`) executed eagerly on import, causing slow Gunicorn startup, Render health-check timeouts, and OOM crashes on constrained RAM tiers. | Converted all ML detectors to thread-safe lazy singletons with env-var toggles (`ENABLE_FACE_ANALYSIS`, `ENABLE_PHONE_DETECTION`, `ENABLE_FACE_IDENTITY`) and automatic OpenCV Haar Cascade + histogram fallback when optional heavy libraries are absent. |
| 4 | **Database / DevOps** | Fresh PostgreSQL databases failed on startup | `backend/app.py` ran `ensure_demo_users()` immediately on boot without ever applying `backend/db/schema.sql`, causing relation-not-found errors on new Render PostgreSQL instances. | Added idempotent `backend/db/migrate.py` (`init_db_schema()`), executed automatically before seeding when `AUTO_INIT_SCHEMA=true` and runnable standalone via `python -m db.migrate`. |
| 5 | **Deployment / Routing** | Direct navigation or refresh on Vercel routes returned 404 | No `vercel.json` rewrite rule existed for React Router SPA routes (`/admin`, `/face-verify`, `/exam`, `/admin/attempt/:id`). | Created `frontend/vercel.json` with SPA rewrite to `/index.html` and production security headers including `Permissions-Policy: camera=(self)`. |

### High Severity

| # | Area | Issue | Root Cause | Solution Implemented |
| :--- | :--- | :--- | :--- | :--- |
| 6 | **Security** | Rate limiter saw Render proxy IP instead of client IP | Flask did not configure `ProxyFix`, so `request.remote_addr` resolved to Render's load balancer for every unauthenticated request (meaning one user hitting `/auth/login` limits could block everyone). | Applied `werkzeug.middleware.proxy_fix.ProxyFix` when `TRUST_PROXY_COUNT > 0` (defaults to `1` in production). |
| 7 | **Security** | Weak demo accounts seeded automatically in production | `SEED_DEMO_USERS` defaulted to `True` unconditionally in `backend/config.py`, exposing `admin@example.com` / `admin123` on newly deployed production databases. | Defaulted `SEED_DEMO_USERS` to `False` when `ENVIRONMENT=production` or `RENDER=true` (while remaining `True` for local development). |
| 8 | **Database Reliability** | Stale pooled PostgreSQL sockets could break requests | `db_cursor()` returned connections to `ThreadedConnectionPool` without checking `conn.closed` or closing broken sockets on `OperationalError` / `InterfaceError`. | Updated `db_cursor()` to validate `conn.closed` before reuse, add `connect_timeout=10`, normalize `postgres://` URLs, and close broken connections cleanly on failure. |
| 9 | **Backend API** | Closed exam attempts still ran expensive CV inference and allowed face overwrites | `/analyze-frame` ran YOLO/MediaPipe even after termination/completion, `/capture-face` allowed re-registering faces on closed attempts and had no rate limit, and `/capture-face` returned string errors (`{"error": "..."}`) inconsistent with the rest of the API (`{"error": {"code", "message"}}`). | Short-circuited `/analyze-frame` on closed attempts, enforced `status == 'ONGOING'` (`409 CONFLICT`) + rate limit on `/capture-face`, and standardized all error payloads via shared `routes.api_error()`. |
| 10 | **Frontend Logic** | Hardcoded placeholder exam timer & broken `Timer.jsx` | `Exam.jsx` displayed static `"Time Remaining: 45:00"` while unused `Timer.jsx` counted down into negative numbers with no formatting or auto-submit. | Rebuilt `Timer.jsx` with `MM:SS` formatting, warning/critical visual thresholds, and one-shot `onExpire` auto-submit wired to server `duration_seconds`. |
| 11 | **Frontend Logic** | Stale closures, stacked fullscreen timers, and double-submit race conditions | `Exam.jsx` created `setInterval` on fullscreen exit without clearing prior intervals, called stale `logEvent`, had no submitting lock or confirmation modal, and checked non-existent `data.identity_mismatch`. | Refactored `Exam.jsx` with `useCallback`, ref-tracked intervals and closed state, native `<dialog>` confirmation & fullscreen modals, and idempotent submission error handling. |
| 12 | **Performance / Rate Limits** | Webcam sent 2 full frames/second, colliding with rate limits | `Webcam.jsx` captured frames every `500ms`, matching the exact `60 req / 30s` backend limit and saturating CPU/bandwidth. | Adjusted capture cadence to `1500ms` with `screenshotQuality={0.7}`, `480×360` constraints, and in-flight request locking. |

### Medium Severity

| # | Area | Issue | Root Cause | Solution Implemented |
| :--- | :--- | :--- | :--- | :--- |
| 13 | **Security** | Missing HTTP security headers and sensitive response cache control | `backend/app.py` only set `X-Request-ID`. | Added `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy`, and `Cache-Control: no-store` on auth/admin/exam endpoints. |
| 14 | **Backend API** | Submitting an exam with 0 answers skipped grading and submission storage | `routes/exam.py` gated grading behind `if payload.answers:` (falsy for `{}`), and `grade_exam_answers()` did not guard against invalid/out-of-range option indices. | Graded all ongoing exam submissions regardless of empty answers and hardened `grade_exam_answers()` against non-integer, boolean, or out-of-bounds values. |
| 15 | **Backend / Admin UX** | Admin console did not display academic exam scores or expose abandoned-session cleanup | `list_attempts()` and `get_attempt_details()` did not join `submissions`, and `AdminDashboard.jsx` had no UI trigger for `POST /admin/attempts/flag-abandoned`. | Joined `submissions` into both admin queries and added academic scores, average score KPI, and a working "Flag Abandoned" action in `AdminDashboard.jsx`. |
| 16 | **Frontend Auth & Routing** | No route guards, Enter-key submit broken, role switch left register mode stuck | `Login.jsx` did not use `<form>`, switching to Administrator kept `mode="register"`, `App.jsx` had no `<ProtectedRoute>` or catch-all route, and `FaceVerify.jsx` created duplicate attempts in StrictMode and entered fullscreen before verification succeeded. | Added `<ProtectedRoute>`, catch-all redirect, semantic `<form>` with password visibility toggle, StrictMode init guard, camera error UI, and post-verification fullscreen transition. |
| 17 | **UI / UX & Responsiveness** | Inline styles broke mobile/tablet layouts and lacked accessibility | `index.css` was not imported; pages locked `overflow: hidden` / fixed pixel heights; webcam widget overlapped exam controls; hover-only admin logout menu failed on touch/keyboard; tables overflowed mobile screens. | Built a unified CSS design system in `index.css` with container-query responsive tables, docked exam sidebar, native `<dialog>` modals, clean SVG icons, and verified zero horizontal overflow at `390×844` and `1280×800`. |
| 18 | **Dependency Hygiene** | Unused heavy packages and dead files in frontend | `axios` and `firebase` were listed in `frontend/package.json` but never imported; `Question.jsx` and `data/questions.js` were unused. | Removed unused dependencies and dead source files, regenerating `frontend/package-lock.json`. |

---

## Remaining Limitations & Recommendations

1. **Repository Binary Archives (`backend.zip`, `frontend.zip`)**: Two legacy archive files (~60 MB total) remain tracked in the repository root and were left untouched to preserve user files. Consider removing them from Git before production CI/CD to reduce clone times.
2. **Multi-Worker State Sharing**: `InMemoryStateStore` and `SlidingWindowRateLimiter` are per-process. Keep Gunicorn configured with `--workers 1 --threads 4` on Render until migrating `StateStore` and rate limiting to Redis (`REDIS_URL`).
3. **Full ML Stack Memory Footprint**: Running MediaPipe + YOLOv11 + DeepFace (TensorFlow) simultaneously requires **at least 2 GB RAM** (Render Standard tier or higher). For 512 MB Starter/Free instances, deploy with `backend/requirements-lite.txt` (uses OpenCV Haar Cascade + lightweight histogram identity fallback).
4. **Live Webcam ML Accuracy Testing**: Automated verification in this environment validated the full stack using `requirements-lite.txt` (OpenCV Haar Cascade fallback) and headless Chrome without a physical camera. Full MediaPipe gaze/head-pose, YOLOv11 phone detection, and DeepFace Facenet512 accuracy should be spot-checked with a real webcam after deploying to Render Standard.
