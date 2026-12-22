# AI-Based Online Exam Proctoring System

An AI-powered online examination and proctoring platform built with **Flask + PostgreSQL + MediaPipe + YOLO11 + DeepFace** on the backend and **React + Vite** on the frontend.

---

## Features

### Security & Authentication
- **JWT Bearer authentication** (`POST /auth/register`, `POST /auth/login`, `GET /auth/me`) with Werkzeug password hashing.
- **Role-based access control** (`student` vs `admin`) — all `/admin/*` endpoints require `admin`, and exam/proctoring routes enforce attempt ownership.
- **Anti-tampering:** strict frontend event allowlist, 3s per-event dedup cooldown, sliding-window rate limiting (`429` + `Retry-After`), 5 MB payload cap, and server-side exam grading.

### AI Proctoring & Monitoring
- Single-pass **MediaPipe FaceMesh** (`static_image_mode=True`, thread-safe) for face count, distance-normalized head pose, and eye gaze tracking.
- **YOLO11** mobile phone detection (`conf=0.30`, `imgsz=416`, thread-safe).
- **DeepFace (Facenet512)** continuous identity verification (throttled to every 5s with in-memory embedding caching).
- Browser monitoring: tab switch, window blur, copy/paste blocking, and fullscreen enforcement.
- **Bounded LRU + TTL `StateStore`** seam ready to swap to Redis for multi-worker deployments.

### Scoring, Flags & Termination
| Score / Rule | Outcome |
| :--- | :--- |
| `0–4` | Clean |
| `5–7` | `WARNING` banner |
| `8–11` | `WARNING_YELLOW` (marked **`FLAGGED`** on completion) |
| `12–14` | `FINAL_WARNING` (marked **`FLAGGED`** on completion) |
| `≥ 15` | **`TERMINATED`** immediately (`ended_at = NOW()`) |
| `2× PHONE_DETECTED`, `2× MULTIPLE_FACES`, `1× FULLSCREEN_TERMINATED`, or repeated `FACE_MISMATCH` | **`TERMINATED`** immediately with exact reason |

### Admin Dashboard
- Auto-refreshing attempts table (every 10s) with manual **Refresh**, search, status filters, **Reason / Events** column, and **CSV Export** (`GET /admin/attempts/export`).
- Detailed attempt view with color-coded **Reason Banner**, event count pills, and chronological violation log with cumulative score.

---

## Project Structure

```text
backend/
  app.py                    # Flask app factory (create_app), logging, error handlers, /health, /ready
  config.py                 # Env-driven Config class (loads backend/.env)
  schemas.py                # Request payload validation & base64 image decoding
  db/
    schema.sql              # Idempotent PostgreSQL schema + seeded event_weights
    connection.py           # ThreadedConnectionPool + db_cursor() context manager
    users.py                # User CRUD + optional demo account seeding
    attempts.py             # Attempt lifecycle, heartbeats, flag reasons, admin queries
    events.py               # Atomic log_event_and_evaluate() using SELECT ... FOR UPDATE
  proctoring/
    face.py                 # Single-pass MediaPipe FaceMesh + face extraction
    face_auth.py            # DeepFace Facenet512 embeddings + safe cosine distance
    phone.py                # YOLO11 phone detection
  services/
    auth_service.py         # HS256 JWT, password hashing, @require_auth / @require_role
    exam_service.py         # Server-side question bank & grading
    proctoring_service.py   # Frame analysis orchestration & cooldown logic
    rate_limiter.py         # Thread-safe sliding-window rate limiter
    scoring_service.py      # Thresholds, repeat termination rules, flag_reason builder
    state_store.py          # StateStore interface + bounded LRU/TTL InMemoryStateStore
  routes/
    auth.py, exam.py, face_auth.py, frontend_events.py, proctoring.py, admin.py
  tests/
    smoke_test.py           # Unit, auth/RBAC, StateStore, live DB & concurrency tests
frontend/
  src/pages/                # Login, FaceVerify, Exam, AdminDashboard, AttemptDetails
  src/components/           # Webcam (in-flight guard), Timer, Question
  src/utils/                # auth.js, monitor.js, clipboard.js, fullscreen.js
docker-compose.yml          # PostgreSQL + Backend + Frontend
```

---

## Quick Start (Local — Windows PowerShell)

### 1. Configure Environment
Copy `backend/.env.example` → `backend/.env` and set:
- `DATABASE_URL` (your PostgreSQL / Supabase / Neon connection string)
- `JWT_SECRET_KEY` (a long random string so logins persist across restarts)

Run `backend/db/schema.sql` against your database once (idempotent — safe on existing DBs).

### 2. Backend (Python 3.11 recommended)
```powershell
cd backend
py -3.11 -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
python app.py
```

Check:
- `http://127.0.0.1:5000/health` → `{"status": "ok", ...}`
- `http://127.0.0.1:5000/ready` → `{"status": "ready", "database": "up"}`

### 3. Frontend
```powershell
cd frontend
npm install
npm run dev
```

### Demo Accounts (seeded when `SEED_DEMO_USERS=true`)
- **Student:** `student@example.com` / `exam123` (or register a new student account from the login page)
- **Admin:** `admin@example.com` / `admin123`

---

## Quick Start (Docker)
```bash
docker compose up --build
```
- Frontend: `http://localhost:3000`
- Backend: `http://localhost:5000`

---

## Running Tests
```powershell
backend\venv\Scripts\python.exe backend\tests\smoke_test.py
npm --prefix frontend run build
```

---

## Key API Endpoints
- `GET /health` · `GET /ready`
- `POST /auth/register` · `POST /auth/login` · `GET /auth/me`
- `GET /exams/<exam_id>/questions` · `POST /start-exam` · `POST /end-exam`
- `POST /capture-face` · `POST /analyze-frame` · `POST /log-event`
- `GET /admin/attempts` · `GET /admin/attempts/export` · `POST /admin/attempts/flag-abandoned` · `GET /admin/attempt/<id>/details`
