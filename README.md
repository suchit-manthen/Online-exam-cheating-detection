# SecureExam — AI-Based Online Exam Proctoring System

An enterprise-grade, AI-powered online examination and proctoring platform built with **Flask + PostgreSQL 16 + Redis 7 + MediaPipe + YOLO11 + DeepFace (Facenet512)** on the backend and **React 19 + Vite 7** on the frontend.

> **Deployment:** Configure your live URLs once deployed (see [DEPLOYMENT.md](./DEPLOYMENT.md)).
> - Frontend (Vercel): _`<your-frontend-url>`_
> - Backend Health (Render): _`<your-backend-url>/health`_

---

## Architecture

```mermaid
flowchart LR
    UI["React 19 SPA (Vite)"] -->|"PyJWT Bearer / REST"| API["Flask Blueprints (Gunicorn)"]
    API -->|"Cooldowns, Counters, Revoked JTIs, Rate Limits"| Redis[("Redis 7 StateStore (InMemory fallback)")]
    API -->|"Parameterized SQL + SELECT ... FOR UPDATE"| DB[("PostgreSQL 16 (Fork-Safe Pool)")]
    API -->|"s3key Presigned Snapshots"| S3[("S3 / R2 Evidence Storage (Data-URI fallback)")]
    API -->|"Lazy, Per-Thread Inference"| CV["CV Pipeline"]
    CV --> Face["MediaPipe FaceMesh 3D Pose + Liveness (Haar lite fallback)"]
    CV --> Phone["YOLO11 Phone Detector"]
    CV --> ID["DeepFace Facenet512 (BGR)"]
```

---

## Key Capabilities

### Security, Authentication & Session Integrity
- **Production-grade JWT authentication (`PyJWT`, HS256)** with `jti`, `iss`, `iat`, and `exp` claims (`POST /auth/register`, `POST /auth/login`, `POST /auth/logout`, `POST /auth/refresh`, `GET /auth/me`), fail-fast 32+ character `JWT_SECRET_KEY` validation in production, and 8+ character registration password enforcement.
- **Server-side token revocation:** `POST /auth/logout` immediately revokes the token's `jti` in both `StateStore`/Redis and PostgreSQL (`revoked_tokens`).
- **Role-based access control (`student` vs `admin`)** and **cross-exam isolation**: every exam, question, frame, and telemetry route verifies attempt ownership, `ONGOING` status, face check-in completion, and exact `exam_id` match.
- **Anti-cheat enforcement:** server-authoritative exam deadlines (`expires_at` + grace window), retake blocking on `TERMINATED` attempts, configurable `MAX_ATTEMPTS_PER_EXAM` (`5`), minimum webcam telemetry coverage enforcement (`MIN_FRAME_COVERAGE_SECONDS_PER_FRAME=15`, auto-flagging `LOW_TELEMETRY_COVERAGE`), and cumulative server-side fullscreen strike termination (`>= 3` exits).
- **Client lockdown:** F5-resistant fullscreen guard, right-click blocking (`RIGHT_CLICK_ATTEMPT`), DevTools shortcut/dimension detection (`DEVTOOLS_OPEN`), tab/window blur monitoring, clipboard blocking, `pagehide` keepalive telemetry, and crash-resilient draft autosave (`PUT /attempts/<id>/answers`).

### AI Proctoring & Multi-Frame Liveness
- **Configurable Proctoring Profiles (`PROCTORING_PROFILE=balanced`):** switch between `relaxed`, `balanced`, and `strict` sensitivity profiles (with fine-grained env overrides such as `PHONE_CONFIDENCE=0.45`).
- **Multi-frame anti-spoofing liveness check-in (`ENABLE_LIVENESS_CHECK=true`):** captures spaced enrollment frames to reject static/replayed images via inter-frame MAD motion analysis, Laplacian blur/sharpness checks, brightness/glare validation, and Eye Aspect Ratio (EAR) / landmark micro-motion scoring.
- **True parallel MediaPipe FaceMesh (`threading.local()`):** per-thread `FaceMesh` + `FaceDetection` instances eliminate cross-thread lock contention while computing face count, 3D `solvePnP` head pitch (`LOOKING_DOWN`), distance-normalized yaw (`LOOKING_AWAY`), and bilateral iris gaze (`GAZE_LEFT` / `GAZE_RIGHT`).
- **YOLO11 prohibited-object detection:** detects mobile phones (`PHONE_CONFIDENCE=0.45` in `balanced` profile, `PHONE_IMGSZ=416`, configurable `PROHIBITED_CLASSES=67`).
- **Honest biometric identity verification (`DeepFace` Facenet512):** continuous cosine-distance verification against enrollment embeddings in native OpenCV BGR space. In 512 MB lite deployments without neural recognition libraries, the API honestly reports `identity_tracking: "unavailable_lite_mode"` (presence-only tracking, never fake color-histogram matching).
- **Visual evidence snapshots:** captures annotated violation thumbnails on high-severity events (`PHONE_DETECTED`, `MULTIPLE_FACES`, `IDENTITY_MISMATCH_WARNING`, `FACE_MISMATCH`), storing permanent `s3key:<key>` references in S3/Cloudflare R2 (resolved to fresh 15-minute presigned URLs on admin read) or bounded data-URI thumbnails.

### Scoring, Flags & Automatic Termination

| Score / Rule | Outcome |
| :--- | :--- |
| `0–4` | Clean (`COMPLETED`) |
| `5–7` | `WARNING` banner |
| `8–11` | `WARNING_YELLOW` (marked **`FLAGGED`** on completion) |
| `12–14` | `FINAL_WARNING` (marked **`FLAGGED`** on completion) |
| `>= 15` | **`TERMINATED`** immediately (`ended_at = NOW()`) |
| `2x PHONE_DETECTED`, `2x MULTIPLE_FACES`, `>= 3` fullscreen exits / `FULLSCREEN_TERMINATED`, or repeated `FACE_MISMATCH` | **`TERMINATED`** immediately with persisted reason |
| Zero frames or `< expected` frame density (`MIN_FRAME_COVERAGE_SECONDS_PER_FRAME=15`) | Marked **`FLAGGED`** (`LOW_TELEMETRY_COVERAGE`) |

### Admin Console, Exam Builder & Proctor Review
- **Server-side paginated session monitoring** (`GET /admin/attempts?limit=25&offset=0&status=&search=` with `X-Total-Count`), auto-refresh, telemetry frame count badges, **Flag Abandoned**, and formula-injection-safe **CSV Export** (`GET /admin/attempts/export`).
- **Full Multi-Question Exam Builder:** create, edit, and archive assessments (`GET/POST /admin/exams`, `GET/PUT/DELETE /admin/exams/<exam_id>`) with dynamic questions (2–6 options each) and live `ONGOING` attempt conflict protection (`409 ONGOING_ATTEMPTS`).
- **Proctor Review & Override workflow:** inspect chronological violation timelines, view/print annotated evidence snapshots, and record audited review decisions (`POST /admin/attempts/<id>/review` -> `reviewed_by`, `reviewed_at`, `review_note`).

---

## Engineering Trade-offs

- **Raw parameterized SQL + fork-safe `ThreadedConnectionPool` over an ORM:** Predictable query plans, PID-aware pool re-initialization across Gunicorn worker forks, advisory-locked idempotent migrations (`pg_advisory_xact_lock`), and row-level locking (`SELECT ... FOR UPDATE`) for atomic risk-score evaluation.
- **Redis-backed `StateStore` & Sliding-Window Rate Limiter with In-Memory fallback:** Uses `RedisStateStore` and `RedisSlidingWindowRateLimiter` when `REDIS_URL` is configured (enabling multi-worker `GUNICORN_WORKERS=2+` scaling), while falling back cleanly to a bounded LRU/TTL `InMemoryStateStore` for zero-dependency single-worker local runs.
- **Batched telemetry writes:** Flushes initial webcam proof immediately on frame 1 and batches subsequent frame counts every 15 seconds (`flush_attempt_telemetry`), cutting PostgreSQL write amplification by ~10x during active exams.
- **Headless container security:** `python:3.12-slim` with `opencv-python-headless`, CPU-only PyTorch, minimal shared libraries, non-root `appuser` (UID `10001`), writable ML cache directories, non-root `nginxinc/nginx-unprivileged:1.27-alpine` frontend (port `8080`), `.dockerignore` hygiene, and strict `X-Frame-Options`, `X-Content-Type-Options`, `Referrer-Policy`, `Permissions-Policy`, `Content-Security-Policy`, and HSTS (Vercel) headers.

---

## Project Structure

```text
backend/
  app.py                    # Flask app factory, CORS, security headers, /health, /ready
  config.py                 # Env-driven Config + proctoring profiles (relaxed/balanced/strict)
  schemas.py                # Input validation, 8+ char password rule & base64 image decoding
  db/
    schema.sql              # Idempotent PostgreSQL schema, FKs, revoked_tokens & event_weights
    migrate.py              # Advisory-locked schema initializer & default exam seeder
    connection.py           # Fork-safe ThreadedConnectionPool + db_cursor() context manager
    users.py                # User CRUD + non-production demo account seeding
    attempts.py             # Paginated attempts, telemetry batching, persisted flag_reason & reviews
    events.py               # Atomic log_event_and_evaluate() using SELECT ... FOR UPDATE
  proctoring/
    face.py                 # Thread-local MediaPipe FaceMesh, 3D PnP pitch, EAR liveness & quality
    face_auth.py            # DeepFace Facenet512 (BGR) embeddings + honest lite-mode handling
    phone.py                # YOLO11 prohibited-object / mobile phone detection
  services/
    auth_service.py         # PyJWT HS256 tokens, JTI revocation, @require_auth / @require_role
    exam_service.py         # PostgreSQL-backed exam CRUD, caching & defensive server grading
    proctoring_service.py   # Frame analysis orchestration, batched heartbeats & evidence capture
    rate_limiter.py         # Redis & in-memory sliding-window rate limiters
    scoring_service.py      # Risk thresholds, fullscreen/repeat termination rules & summaries
    state_store.py          # RedisStateStore + bounded LRU/TTL InMemoryStateStore
    storage_service.py      # S3/R2 s3key storage with on-read presigning + data-URI fallback
  routes/
    auth.py, exam.py, face_auth.py, frontend_events.py, proctoring.py, admin.py
  tests/
    smoke_test.py           # Unit, auth/RBAC, Redis/InMemory StateStore, live DB & concurrency tests
    test_security_and_proctoring.py # Self-contained security, anti-cheat, Redis, CV/liveness & admin tests
frontend/
  src/pages/                # Login, FaceVerify, Exam, AdminDashboard, AttemptDetails
  src/components/           # AppHeader, ConfirmDialog, Icons, ProtectedRoute, StatusBadge, Timer, Webcam
  src/config/               # api.js (centralized fetch wrapper & error normalization)
  src/utils/                # auth.js, monitor.js, clipboard.js, fullscreen.js, edgeVision.js
  src/test/                 # Vitest + RTL suite (Login, FaceVerify, Timer, Exam, AdminDashboard, AttemptDetails)
docker-compose.yml          # PostgreSQL 16 + Redis 7 + Multi-Worker Backend + Nginx Frontend
render.yaml                 # Render Blueprint for production API + PostgreSQL
```

---

## Quick Start (Docker Compose — Recommended)

Starts **PostgreSQL 16**, **Redis 7**, **Flask/Gunicorn Backend** (`2` workers x `4` threads), and **Nginx Frontend**:

```bash
docker compose up --build
```

- Frontend: `http://localhost:3000`
- Backend Health: `http://localhost:5000/health`
- Backend Readiness: `http://localhost:5000/ready`

*(Tip: For a fast lightweight build without TensorFlow/PyTorch, run `REQUIREMENTS_FILE=requirements-lite.txt docker compose up --build`.)*

---

## Quick Start (Local Development)

### 1. Configure Environment
Copy `backend/.env.example` -> `backend/.env` and `frontend/.env.example` -> `frontend/.env`.
Set at minimum in `backend/.env`:
- `DATABASE_URL=postgresql://postgres:your-password@localhost:5432/exam_proctoring`
- `JWT_SECRET_KEY=<32+ character random secret>`
- `REDIS_URL=redis://localhost:6379/0` *(optional locally; falls back to `InMemoryStateStore` if omitted)*

### 2. Backend (Python 3.12)

**Linux / macOS:**
```bash
cd backend
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt   # or requirements-lite.txt for lightweight dev
python -m db.migrate
python app.py
```

**Windows PowerShell:**
```powershell
cd backend
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m db.migrate
python app.py
```

### 3. Frontend (Node.js 22)
```bash
cd frontend
npm install
npm run dev
```

### Demo Accounts (seeded when `SEED_DEMO_USERS=true` outside production)
- **Student:** `student@example.com` / `exam123` *(new registrations require 8+ character passwords)*
- **Admin:** `admin@example.com` / `admin123`
- Note: The demo quick-fill card on `/login` is only rendered during local `npm run dev` (or when `VITE_SHOW_DEMO_CREDENTIALS=true`), never in default production builds.

---

## Running Linting & Tests

```bash
# Backend lint & test suite
pip install -r backend/requirements-lite.txt -r backend/requirements-dev.txt
ruff check backend/
PYTHONPATH=backend python -m db.migrate
PYTHONPATH=backend pytest -v backend/tests/

# Frontend lint, unit tests & production build
npm --prefix frontend ci
npm --prefix frontend run lint
npm --prefix frontend test
npm --prefix frontend run build
```

---

## Key API Endpoints

- **Health & Readiness:** `GET /health` · `GET /ready`
- **Authentication:** `POST /auth/register` · `POST /auth/login` · `POST /auth/logout` · `POST /auth/refresh` · `GET /auth/me`
- **Student Exam Flow:** `GET /exams` · `GET /exams/<exam_id>/questions` · `POST /start-exam` · `GET /attempts/active` · `PUT /attempts/<id>/answers` · `POST /end-exam`
- **AI Proctoring & Telemetry:** `POST /capture-face` · `POST /analyze-frame` · `POST /log-event`
- **Admin & Audit:** `GET /admin/attempts` · `GET /admin/attempts/export` · `POST /admin/attempts/flag-abandoned` · `GET /admin/attempt/<id>/details` · `POST /admin/attempts/<id>/review` · `GET/POST /admin/exams` · `GET/PUT/DELETE /admin/exams/<exam_id>`
