# Project Audit — AI-Based Online Exam Proctoring System

This audit covers the complete full-stack **SecureExam** codebase (`frontend/`, `backend/`, PostgreSQL 16 schema, Redis 7 state/rate-limiting layer, AI/CV proctoring pipeline, security posture, containerization, CI/CD, and deployment readiness for **Vercel** + **Render**).

---

## Architecture Overview

| Layer | Technology | Entry / Key Files |
| :--- | :--- | :--- |
| **Frontend SPA** | React 19 + Vite 7 + React Router 7 + Vitest | `frontend/src/App.jsx`, `frontend/src/config/api.js`, `frontend/src/pages/*` |
| **Backend API** | Python 3.12 + Flask 3.1 (Blueprints) + PyJWT + Gunicorn | `backend/app.py`, `backend/config.py`, `backend/routes/*`, `backend/services/*` |
| **Database** | PostgreSQL 16 (`psycopg2` fork-safe `ThreadedConnectionPool`) | `backend/db/schema.sql`, `backend/db/connection.py`, `backend/db/migrate.py` |
| **Distributed State** | Redis 7 (`RedisStateStore` + `RedisSlidingWindowRateLimiter`, `InMemory` fallback) | `backend/services/state_store.py`, `backend/services/rate_limiter.py` |
| **Evidence Storage** | S3 / Cloudflare R2 (`s3key:` on-read presigning) + WebP/JPEG data-URI fallback | `backend/services/storage_service.py` |
| **AI Proctoring** | OpenCV Headless, MediaPipe (`threading.local()`), Ultralytics YOLO11, DeepFace (Facenet512) | `backend/proctoring/face.py`, `face_auth.py`, `phone.py` |
| **DevOps & CI/CD** | Non-root Docker, `nginx-unprivileged:1.27-alpine`, Docker Compose, GitHub Actions (`postgres:16` + `redis:7`) | `backend/Dockerfile`, `frontend/nginx.conf`, `docker-compose.yml`, `ruff.toml`, `.github/workflows/ci.yml` |

---

## Identified Issues, Root Causes & Resolutions

### Critical Severity

| # | Area | Issue | Root Cause | Solution Implemented |
| :--- | :--- | :--- | :--- | :--- |
| 1 | **Packaging / DevOps** | `backend/requirements.txt` failed on Linux/Docker/CI and omitted runtime libraries | `backend/requirements.txt` was encoded in **UTF-16LE with BOM** and referenced GUI `opencv-python` while omitting `PyJWT`, `redis`, and `boto3`; `mediapipe==0.10.18` conflicted with unpinned `numpy`/`protobuf`/`tf-keras` and pulled GUI OpenCV alongside CUDA PyTorch; `backend/yolo11n.pt` (5.4 MB binary blob) was tracked in Git. | Rewrote all `requirements*.txt` files in clean **UTF-8 (LF)** with `opencv-python-headless>=4.10,<4.12`, pinned `numpy<2.0`, `protobuf<5.0`, and `tf-keras<2.20` for `mediapipe==0.10.18`, pre-installed CPU-only `torch`/`torchvision` and stripped GUI OpenCV wheels in `backend/Dockerfile` & `render.yaml`, added `PyJWT`, `redis`, and `boto3`, untracked `backend/yolo11n.pt`, and added a UTF-8 BOM/CRLF/headless sanity gate in GitHub Actions CI. |
| 2 | **StateStore / Redis** | 90-minute identity verification lockout in Redis mode | `RedisStateStore.try_acquire_cooldown(..., cooldown_seconds=0)` called `SET key 1 EX 5400` instead of clearing the cooldown, locking out identity rechecks for the entire session. | Fixed `cooldown_seconds <= 0` to delete the cooldown key/index and added explicit `reset_cooldown()`, `revoke_token()`, and `is_token_revoked()` across `StateStore`, `InMemoryStateStore`, and `RedisStateStore`. |
| 3 | **Auth / Security** | Production sessions silently used ephemeral JWT secrets and lacked token revocation | Missing `JWT_SECRET_KEY` logged an error and generated a random secret per worker boot; logged-out JWTs remained valid until expiry. | Enforced fail-fast `RuntimeError` in production when `JWT_SECRET_KEY` is missing or `< 32` characters, integrated `PyJWT` (`HS256`, `jti`, `iss`, `iat`, `exp`), and added `POST /auth/logout` + `POST /auth/refresh` backed by PostgreSQL `revoked_tokens` and `StateStore`. |
| 4 | **Biometrics / AI Integrity** | Deceptive HSV color-histogram fallback & RGB/BGR mismatch in DeepFace | When DeepFace was absent, `_fallback_face_embedding` generated skin/clothing HSV histograms and treated them as biometric embeddings; DeepFace also received RGB arrays instead of expected OpenCV BGR arrays. | Removed the fake histogram fallback completely, passed native BGR frames to `DeepFace.represent(Facenet512)`, added multi-frame anti-spoofing liveness (`check_enrollment_liveness`), and reported `identity_tracking: "unavailable_lite_mode"` honestly when running lite presence-only mode. |
| 5 | **Anti-Cheat / Backend** | Cross-exam question leak, 1-frame webcam bypass, and F5 fullscreen strike reset | Unknown `exam_id` fell back to `ai_exam_1`; `GET /exams/<id>/questions` did not verify `owner["exam_id"] == exam_id`; sending 1 frame satisfied `frames_analyzed == 0`; refreshing the page reset client fullscreen strike counters. | Enforced exact `exam_id` matching (`403 EXAM_MISMATCH`) and `404 EXAM_NOT_FOUND`, added retake/attempt limits (`MAX_ATTEMPTS_PER_EXAM=5`), enforced minimum frame density (`MIN_FRAME_COVERAGE_SECONDS_PER_FRAME=15` -> `LOW_TELEMETRY_COVERAGE`), and added cumulative server-side fullscreen exit termination (`>= 3` strikes) plus mount-time fullscreen enforcement in `Exam.jsx`. |

### High Severity

| # | Area | Issue | Root Cause | Solution Implemented |
| :--- | :--- | :--- | :--- | :--- |
| 6 | **CV Concurrency & 3D Pose** | Global `_mp_lock` serialized all face requests & 3D pitch suffered gimbal flips | A single process-wide lock blocked concurrent Gunicorn threads on MediaPipe inference, and `RQDecomp3x3` Euler angles flipped 180 degrees. | Replaced global MediaPipe locking with `threading.local()` per-thread `FaceMesh`/`FaceDetection` instances and stabilized 3D downward pitch (`LOOKING_DOWN`) via `cv2.solvePnP` + direct rotation-matrix extraction (`cv2.Rodrigues` + `atan2`). |
| 7 | **DB Reliability & Storage** | Fork-unsafe connection pool, expiring S3 URLs, and overwritten `event_weights` | Inherited `ThreadedConnectionPool` across Gunicorn forks risked `psycopg2` corruption; S3 stored 7-day expiring presigned URLs in PostgreSQL; `AUTO_INIT_SCHEMA` overwrote customized `event_weights`. | Added `_pool_pid` detection to re-initialize pools post-fork, switched `event_weights` seeding to `ON CONFLICT DO NOTHING`, and stored permanent `s3key:<key>` identifiers resolved to fresh 15-minute presigned URLs on admin read. |
| 8 | **Database Write Load** | Every analyzed webcam frame executed synchronous PostgreSQL updates | `increment_frames_analyzed` and heartbeat updates hit PostgreSQL on every 1.5s frame per student. | Added immediate frame-1 proof followed by 15-second batched flushes (`flush_attempt_telemetry`) and automatic flush on session completion/termination. |
| 9 | **Admin & Product Workflow** | Single-question exam form, unpaginated attempts, CSV formula injection, and no false-positive override | `AdminDashboard.jsx` only created 1-question exams and loaded all attempts at once; CSV export did not sanitize `=`, `+`, `-`, `@` prefixes; flagged students could not be cleared by proctors. | Built a full Multi-Question Exam Builder (`GET/POST/PUT/DELETE /admin/exams`), server-side pagination (`X-Total-Count`), CSV formula-injection neutralization, and an audited Proctor Review & Override endpoint/UI (`POST /admin/attempts/<id>/review`). |
| 10 | **Frontend Security & Timer** | Hardcoded demo credentials in prod UI, tab-throttled timer drift, and dead edgeVision import | `Login.jsx` rendered admin demo credentials unconditionally; `Timer.jsx` decremented local state every 1s (drifting in background tabs); `edgeVision.js` used an unresolvable bare dynamic import. | Gated demo credentials behind `DEV \|\| VITE_SHOW_DEMO_CREDENTIALS === "true"`, anchored `Timer.jsx` to server `expiresAt` + `visibilitychange`, wired `edgeVision.js` to jsDelivr ESM when `VITE_ENABLE_EDGE_VISION=true`, and added `MediaStreamTrack` disconnect detection in `Webcam.jsx`. |
| 11 | **Container & CI Hardening** | Root Docker user, missing `.dockerignore`, basic Nginx config, and no Redis in CI | `backend/Dockerfile` used Python 3.11 as `root` without `HEALTHCHECK` or `.dockerignore`; `frontend/nginx.conf` lacked security headers/gzip/asset caching; CI had no Redis service or Ruff/pytest gates. | Upgraded `backend/Dockerfile` to `python:3.12-slim` with non-root `appuser`, `HEALTHCHECK`, `.dockerignore`, and Redis-aware `GUNICORN_WORKERS`; hardened `frontend/nginx.conf` & `vercel.json`; enabled live `redis:7-alpine` in `docker-compose.yml` and `.github/workflows/ci.yml`. |

---

## Operational Notes & Production Guidance

1. **Memory Sizing (Full AI vs. Lite Mode):**
   - Running MediaPipe + YOLO11 + DeepFace (`Facenet512` / TensorFlow) simultaneously requires **2 GB+ RAM** (Render Standard tier or self-hosted Docker VM).
   - On 512 MB Starter/Free instances or fast CI runners, install `backend/requirements-lite.txt`: OpenCV Haar Cascade handles face presence while `/capture-face` and `/health` transparently report `identity_tracking: "unavailable_lite_mode"`.
2. **Multi-Worker Scaling (`REDIS_URL`):**
   - Configure `REDIS_URL` whenever running `GUNICORN_WORKERS >= 2` or multiple container replicas so proctoring cooldowns, frame batch counters, revoked token `jti` checks, and sliding-window rate limits are shared atomically across workers.
3. **Object Storage for Evidence Snapshots (`S3_BUCKET`):**
   - Without `S3_BUCKET`, the backend stores up to `MAX_EVIDENCE_SNAPSHOTS` (`5`) annotated compressed data-URI thumbnails directly in PostgreSQL so ephemeral container restarts never break image links. For high-volume deployments, configure Cloudflare R2 or AWS S3 via `S3_BUCKET`.
