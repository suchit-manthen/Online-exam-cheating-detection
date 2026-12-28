# Project Improvements Summary

This document summarizes the architecture, security, AI/computer-vision, frontend UX, and DevOps/CI improvements implemented across the **SecureExam** platform.

---

## 1. Backend Core, Security & Distributed State

- **Production-Grade JWT Auth & Token Revocation (`backend/services/auth_service.py`, `backend/routes/auth.py`)**:
  - Integrated `PyJWT` (`HS256`) with `jti`, `iss`, `iat`, and `exp` validation, plus `POST /auth/logout` (revoking `jti` in PostgreSQL `revoked_tokens` and `StateStore`/Redis) and `POST /auth/refresh`.
  - Enforced fail-fast startup validation in `backend/config.py`: production deployments raise `RuntimeError` if `JWT_SECRET_KEY` is missing or shorter than 32 characters.
  - Enforced minimum 8-character passwords on student registration (`parse_register`) while maintaining login compatibility.
- **Redis Distributed State & Rate Limiting (`backend/services/state_store.py`, `backend/services/rate_limiter.py`)**:
  - Fixed the `cooldown_seconds <= 0` lockout bug in `RedisStateStore.try_acquire_cooldown`, added `reset_cooldown()`, and wired `RedisSlidingWindowRateLimiter` for multi-worker Gunicorn scaling (`GUNICORN_WORKERS=2+`) with automatic `InMemoryStateStore` fallback.
- **Database Schema & Fork-Safe Pooling (`backend/db/schema.sql`, `backend/db/connection.py`, `backend/db/migrate.py`)**:
  - Added PID tracking (`_pool_pid`) in `connection.py` so Gunicorn worker forks never share parent `psycopg2` sockets.
  - Added idempotent audit columns on `exam_attempts` (`flag_reason`, `liveness_verified`, `reviewed_by`, `review_note`, `reviewed_at`), `revoked_tokens` table, `questions(exam_id)` foreign key, and `ON CONFLICT DO NOTHING` on `event_weights` (preserving custom weights across restarts).
- **Non-Expiring S3/R2 Evidence Storage (`backend/services/storage_service.py`)**:
  - Stored canonical `s3key:<key>` references in PostgreSQL for private S3/Cloudflare R2 buckets and resolved them to fresh 15-minute presigned URLs on admin read (`resolve_evidence_url`), eliminating broken 7-day expired evidence links.

---

## 2. Anti-Cheat Exam Integrity & Admin Workflows

- **Closed Exam & Telemetry Bypasses (`backend/routes/exam.py`, `backend/services/scoring_service.py`)**:
  - Removed silent fallback to `ai_exam_1` on unknown exam IDs, enforced cross-exam ownership checks (`403 EXAM_MISMATCH`), added `TERMINATED` retake locks (`403 EXAM_LOCKED`), duplicate active-session conflict detection (`409`), and `MAX_ATTEMPTS_PER_EXAM` (`5`).
  - Closed the 1-frame webcam bypass by enforcing minimum frame density (`MIN_FRAME_COVERAGE_SECONDS_PER_FRAME=15`), logging `LOW_TELEMETRY_COVERAGE` and flagging under-monitored attempts.
  - Enforced server-side cumulative fullscreen exit termination (`>= 3` exits) and blocked post-closure mutations on `COMPLETED`, `TERMINATED`, and `FLAGGED` attempts.
- **Full Exam CRUD, Paginated Admin API & Proctor Review (`backend/routes/admin.py`, `backend/services/exam_service.py`, `backend/db/attempts.py`)**:
  - Added `GET /admin/exams/<id>`, `PUT /admin/exams/<id>` (with `409 ONGOING_ATTEMPTS` safety check), and soft-archive `DELETE /admin/exams/<id>`.
  - Added server-side pagination and filtering (`?limit=&offset=&status=&search=`) with `X-Total-Count` exposed over CORS, formula-injection-safe CSV export, and `POST /admin/attempts/<id>/review` for audited proctor overrides.

---

## 3. AI & Computer Vision Proctoring Overhaul

- **Honest Neural Biometrics (`backend/proctoring/face_auth.py`, `backend/routes/face_auth.py`)**:
  - Removed the synthetic HSV color-histogram fallback, fixed OpenCV BGR input handling for `DeepFace.represent(Facenet512)`, supported optional OpenCV `FaceRecognizerSF` ONNX models, and reported `identity_tracking: "unavailable_lite_mode"` transparently when running lightweight builds.
- **Multi-Frame Anti-Spoofing Liveness (`backend/proctoring/face.py`, `backend/routes/face_auth.py`)**:
  - Added `compute_eye_aspect_ratio` and `check_enrollment_liveness` to reject static/replayed images via inter-frame MAD checks, Laplacian blur/sharpness checks, lighting/glare checks, and landmark micro-movement scoring.
- **Parallel Per-Thread MediaPipe & Stabilized 3D Head Pitch (`backend/proctoring/face.py`)**:
  - Replaced the global MediaPipe inference lock with `threading.local()` detector instances for lock-free multi-threaded throughput, and upgraded 3D head pitch estimation (`LOOKING_DOWN`) using `cv2.solvePnP` + direct rotation-matrix extraction (`cv2.Rodrigues` + `atan2`).
- **Dynamic Proctoring Profiles & Batched Telemetry (`backend/config.py`, `backend/services/proctoring_service.py`, `backend/proctoring/phone.py`)**:
  - Configurable `PROCTORING_PROFILE` (`relaxed` / `balanced` / `strict`, `PHONE_CONFIDENCE=0.45` in `balanced`), frame normalization before YOLO11 inference, fixed `FACE_MISMATCH` score reporting, and 15-second batched DB telemetry flushes (`flush_attempt_telemetry`).

---

## 4. Frontend Lockdown, Exam Builder & Proctor UX

- **Student Exam Selector, Liveness Check-In & Lockdown (`FaceVerify.jsx`, `Exam.jsx`, `Timer.jsx`, `Webcam.jsx`, `monitor.js`)**:
  - Dynamic active exam picker, 4-frame spaced liveness capture with real-time progress feedback, session crash-recovery & draft autosave, server `expiresAt` drift-free countdown timer, F5-proof fullscreen enforcement, right-click & DevTools shortcut/dimension blocking, `pagehide` keepalive telemetry, and mid-exam camera disconnect detection.
  - Hidden demo credentials in production builds (`VITE_SHOW_DEMO_CREDENTIALS=false` by default) and fixed optional CDN ESM loading for client-side edge vision (`VITE_ENABLE_EDGE_VISION`).
- **Admin Multi-Question Builder & Review Panel (`AdminDashboard.jsx`, `AttemptDetails.jsx`, `AppHeader.jsx`, `index.css`)**:
  - Full multi-question create/edit/archive Exam Builder (2–6 options per question), server-paginated session table with telemetry coverage badges, interactive Proctor Review & Override decision card with reviewer audit trail, print-ready evidence lightbox, and server-side JWT revocation on Sign Out.

---

## 5. DevOps, Container Hardening & CI/CD

- **Clean UTF-8 Packaging & Git Hygiene**:
  - Rewrote `backend/requirements.txt` (replacing UTF-16LE BOM and GUI `opencv-python` with `opencv-python-headless>=4.10,<4.12`, constraining `numpy<2.0`, `protobuf<5.0`, and `tf-keras<2.20` for `mediapipe==0.10.18`), synced `backend/requirements-lite.txt` (`PyJWT`, `redis`, `boto3`) and `backend/requirements-dev.txt` (`pytest`, `pytest-cov`, `ruff`), and untracked the 5.4 MB `backend/yolo11n.pt` binary weight from Git.
- **Hardened Containers & Security Headers**:
  - Upgraded `backend/Dockerfile` to `python:3.12-slim` with non-root `USER appuser`, CPU-only PyTorch pre-install, GUI OpenCV removal + headless reinstall, writable ML cache dirs (`DEEPFACE_HOME`, `KERAS_HOME`, `TORCH_HOME`, `XDG_CACHE_HOME`), minimal headless runtime libs, `/health` `HEALTHCHECK`, `.dockerignore`, and Redis-aware `GUNICORN_WORKERS`/`GUNICORN_THREADS`.
  - Upgraded `frontend/Dockerfile` (`node:22-alpine` + non-root `nginxinc/nginx-unprivileged:1.27-alpine` on port `8080`), `frontend/.dockerignore`, `frontend/nginx.conf`, and `frontend/vercel.json` with gzip compression, immutable `/assets/` caching, and strict security headers (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`, `Content-Security-Policy`, and `Strict-Transport-Security` on Vercel).
- **Live Redis in Docker Compose & GitHub Actions CI**:
  - Enabled health-checked `redis:7-alpine` in `docker-compose.yml` (loopback-bound ports, multi-worker backend, fail-fast-safe dev `JWT_SECRET_KEY` default, `3000:8080` frontend mapping, optional ML/S3 env passthrough) and `.github/workflows/ci.yml` with `permissions: contents: read`, `concurrency` cancellation, `postgres:16`, UTF-8 requirements verification, repo-root `ruff.toml` linting, DB migrations, single `pytest -v backend/tests/` execution, and frontend lint/test/build checks.
