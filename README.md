# SecureExam — AI Online Exam Proctoring & Multi-Format Assessment Platform

An end-to-end, enterprise-ready online examination and AI proctoring platform built with **Flask + PostgreSQL 16 + Redis 7 + MediaPipe + YOLO11 + DeepFace (Facenet512)** on the backend and **React 19 + Vite 7** on the frontend.

> ### Live Deployment
> - **Live Web App (Vercel):** https://secureexam-psi.vercel.app
> - **Backend Health (Render):** https://secureexam-api-xi1y.onrender.com/health
> - **Database Readiness (Neon PostgreSQL 16):** https://secureexam-api-xi1y.onrender.com/ready
>
> **30-Second Reviewer Tour (No Account Setup Required):**
> Open **https://secureexam-psi.vercel.app** and use the **1-click demo buttons** on the landing page:
> 1. **Try Student Exam (1-Click Demo)** — Take the 8-question **Full-Stack & Algorithms Practical Assessment** (MCQs, multi-select, short/long answers, Python/JS coding with live sample test runner, and exercise upload). No webcam handy? Click **No webcam? Continue with Demo Camera** on check-in.
> 2. **Explore Admin Console** — Inspect pre-seeded sessions (`Completed`, `Flagged`, `Terminated`) with photorealistic violation snapshots, the **Pending Grading Queue**, **Bulk Importer**, **Partner SDK & Webhooks**, **LMS / LTI 1.3**, **Organizations & Privacy**, and **HMAC-SHA256 Integrity Seals**.
> 3. **Inspect Sample Signed Audit Report** — View a public, tamper-evident shareable report (`/report/:token`) in one click.
>
> *(Note: The live demo backend runs on Render's free 512 MB tier using `requirements-render-free.txt` with real MediaPipe FaceMesh 3D pose & liveness; it may take ~20–30s to wake after 15 minutes of inactivity. Full YOLO11 + DeepFace runs in 2 GB+ Docker/Standard deployments.)*

---

## Architecture

```mermaid
flowchart LR
    UI["React 19 SPA / Embeddable JS SDK"] -->|"PyJWT Bearer · Edge Heartbeat · REST"| API["Flask Blueprints (Gunicorn)"]
    LMS["Canvas · Moodle · Blackboard"] -->|"LTI 1.3 OIDC / RS256 / AGS"| API
    API -->|"Cooldowns · Rate Limits · Nonces"| Redis[("Redis 7 StateStore (InMemory fallback)")]
    API -->|"Parameterized SQL · FOR UPDATE · Keepalive Pool"| DB[("PostgreSQL 16 (Neon / Docker)")]
    API -->|"s3key Presigned Snapshots · GDPR Purge"| S3[("S3 / R2 Storage (WebP Data-URI fallback)")]
    API -->|"HMAC-SHA256 Signed Webhooks"| Partner["External Exam Platforms"]
    API -->|"Lazy Per-Thread Inference"| CV["AI Proctoring & Sandbox"]
    CV --> Face["MediaPipe FaceMesh (3D Pose · Gaze · EAR Liveness)"]
    CV --> Phone["YOLO11 Phone Detector"]
    CV --> ID["DeepFace Facenet512"]
    CV --> Code["Sandboxed Code Runner (Judge0 / Piston / Local)"]
```

---

## Key Engineering Highlights

### 1. False-Positive-Resistant AI Proctoring
- **Personal Neutral Baseline + Clamped EMA Adaptation:** Records each candidate's resting head yaw/pitch at check-in and slowly adapts via an Exponential Moving Average (`|yaw| <= 0.12`, clamped so gradual sideways leaning cannot game the detector).
- **Wall-Clock Dwell & Brief-Occlusion Filtering:** Requires real elapsed dwell time (`3.0s` head turn, `4.0s` no-face, `4.5s` eye gaze in `balanced` profile) so natural 1–2s fidgets, head scratches, or eye rubs trigger **zero** false warnings.
- **Active-UI Gaze Suppression & Screen-Edge Calibration:** Tracks pointer/keyboard interaction (`ui_active`) so reading across options never triggers false `GAZE_LEFT`/`GAZE_RIGHT` alerts, and supports optional screen-edge gaze calibration.
- **Hard vs. Soft Violation Split:** Soft behavioral signals (`LOOKING_*`, `GAZE_*`, `NO_FACE`) capture timestamped WebP evidence snapshots and can mark a session **`FLAGGED`** for human proctor review—**never** auto-terminating an honest student on posture alone. Only hard integrity breaches (`PHONE_DETECTED`, `MULTIPLE_FACES`, `FACE_MISMATCH`, fullscreen exit strikes, DevTools/clipboard/tab breaches reaching the hard risk limit) can auto-terminate.
- **Multi-Frame Anti-Spoofing Liveness:** Captures spaced check-in frames to reject static photos/replayed streams via inter-frame pixel MAD, Laplacian sharpness, glare checks, and Eye Aspect Ratio (EAR) blink/landmark micro-motion scoring.
- **Hybrid Edge-AI Heartbeat Mode:** Supports `mode="edge_heartbeat"` on `POST /analyze-frame` (when `VITE_ENABLE_EDGE_VISION=true`) to log clean telemetry heartbeats without heavy server CV cost while still uploading full frames periodically and on anomalies.

### 2. Multi-Format Assessments, Bulk Import & Sandboxed Coding
- **5 Question Formats:** `mcq_single`, `mcq_multi` (partial credit), `short_answer` (keyword auto-grading or rubric-based manual grading), `coding` (Python, JavaScript, Java, C++), and `exercise_upload` (notes + bounded file attachment).
- **Deterministic Question Pools & Shuffling:** Optional `pool_size` and `shuffle_options` per exam, with strict server-side stripping of answer keys and hidden test cases before serving student payloads.
- **Admin Pending Grading Queue:** Review subjective written answers and uploaded exercises side-by-side with the candidate's proctoring timeline (`GET /admin/grading/pending`, `POST /admin/attempts/<id>/grade`).
- **4-Format Bulk Importer:** Drag-and-drop import wizard (`POST /admin/exams/import/preview` & `/import`) supporting **CSV** (UTF-8 BOM / Excel-ready), **JSON**, **IMS QTI 2.1/3.0 XML**, and **Moodle XML** with XXE/DOCTYPE protection, downloadable templates, row-level validation preview, and `409 ONGOING_ATTEMPTS` protection.
- **Sandboxed Code Auto-Grader:** Pluggable execution engine (`Judge0 CE`, `Piston`, or hardened env-scrubbed local dev sandbox with Python `-I` + Node.js, strict timeouts, and output caps). Students test against sample cases live (`POST /attempts/<id>/run-code`); submissions grade proportionally against sample + hidden test cases with hidden outputs redacted from student responses.

### 3. Enterprise B2B Extensibility, LMS Integration & Privacy
- **Proctoring-as-a-Service (JS SDK + Signed Webhooks):** Zero-dependency embeddable browser SDK (`GET /sdk/secureexam-proctor.js`), SHA-256 Partner API keys (`POST /api/v1/partner/sessions`), cross-partner isolated reports, timing-safe **HMAC-SHA256 webhooks** (`session.flagged`, `session.terminated`, `report.ready`), and signed public shareable audit reports (`/report/:token`).
- **LMS Integration (LTI 1.3):** RFC 7517 RS256 Tool JWKS (`GET /lti/jwks`), OIDC login initiation (`GET/POST /lti/login`) with single-use state/nonce anti-replay, RS256/JWKS launch verification (`POST /lti/launch`) with SSO user provisioning, and **Assignment & Grade Services (AGS)** OAuth2 score passback.
- **Multi-Tenancy, GDPR Retention & Tamper-Evident Seals:** Organization workspaces & branding (`/admin/organizations`, `/tenant/branding`), audited biometric consent (`POST /attempts/<id>/consent`), dry-run & live retention purging (`POST /admin/privacy/purge-expired` for expired snapshots & face embeddings), and canonical **HMAC-SHA256 Integrity Certificates** (`/admin/attempt/<id>/certificate` & `/public/verify-certificate`).

---

## Risk Scoring & Enforcement Policy

| Score / Rule | Outcome |
| :--- | :--- |
| `0 – 9 pts` | Clean (`COMPLETED`) |
| `10 – 17 pts` | `WARNING` banner — still finishes as **`COMPLETED`** |
| `18 – 23 pts` | `WARNING_YELLOW` — marked **`FLAGGED`** for Admin Review on submit |
| `24 – 29 pts` | `FINAL_WARNING` — marked **`FLAGGED`** for Admin Review on submit |
| `>= 30 pts` *(hard risk score)* | **`TERMINATED`** immediately (`ended_at = NOW()`) |
| Repeat hard breaches (`2x PHONE_DETECTED`, `2x MULTIPLE_FACES`, `>= 3` fullscreen exits, repeated `FACE_MISMATCH`) | **`TERMINATED`** immediately with persisted reason |
| Soft posture/gaze signals only (`LOOKING_*`, `GAZE_*`, `NO_FACE`) | **Never auto-terminates** — captures snapshots & flags for human review |
| Zero / low webcam frame coverage (`MIN_FRAME_COVERAGE_SECONDS_PER_FRAME=15`) | Marked **`FLAGGED`** (`LOW_TELEMETRY_COVERAGE`) |

---

## Project Structure

```text
backend/
  app.py                      # Flask app factory, CORS, security headers, /health, /ready
  config.py                   # Env-driven Config, proctoring profiles & threshold tiers
  schemas.py                  # Request validation, base64 decoding & edge heartbeat schemas
  requirements.txt            # Full AI stack (MediaPipe + YOLO11 + DeepFace + PyTorch)
  requirements-render-free.txt # 512 MB Render Free stack (Flask + LTI + MediaPipe FaceMesh)
  requirements-lite.txt       # Minimal CI/512 MB Haar fallback stack
  db/
    schema.sql, migrate.py    # Idempotent PostgreSQL 16 schema + advisory-locked migrations
    connection.py             # Fork-safe ThreadedConnectionPool with keepalives & stale-socket eviction
    users.py, attempts.py, events.py
  proctoring/
    face.py                   # Thread-local MediaPipe FaceMesh, 3D PnP pitch, EMA baseline, EAR liveness
    face_auth.py              # DeepFace Facenet512 (BGR) embeddings + honest lite-mode reporting
    phone.py                  # YOLO11 prohibited-object / mobile phone detector
  services/
    auth_service.py           # PyJWT HS256 auth, JTI revocation, @require_auth / @require_role
    exam_service.py           # Multi-type exam CRUD, pooling, stripping & weighted grading
    import_service.py         # CSV, JSON, IMS QTI & Moodle XML parser with XXE defense
    code_runner.py            # Judge0 CE, Piston & hardened env-scrubbed local dev sandbox
    partner_service.py        # Partner API keys, HMAC-SHA256 webhooks & shared report tokens
    lti_service.py            # LTI 1.3 RS256 JWKS, OIDC state/nonce, launch & AGS grade passback
    tenant_service.py         # Multi-tenant organizations & branding
    privacy_service.py        # Biometric consent audit, GDPR/FERPA purge & signed certificates
    demo_service.py           # 1-click recruiter demo seeding & photorealistic demo snapshots
    proctoring_service.py     # Dwell filtering, baseline EMA, rolling soft window & evidence capture
    scoring_service.py, state_store.py, rate_limiter.py, storage_service.py
  routes/
    auth.py, exam.py, face_auth.py, frontend_events.py, proctoring.py, admin.py, partner.py, lti.py, tenant.py
  static/
    secureexam-proctor.js     # Zero-dependency embeddable browser Proctoring SDK
    demo_snapshots/           # Photorealistic demo evidence snapshots
  tests/                      # 112+ automated unit, security, CV, coding, SDK, LTI & live DB tests
frontend/
  src/pages/                  # Landing, Login, FaceVerify, Exam, AdminDashboard, AttemptDetails, SharedReport, LtiCallback
  src/components/             # AppHeader, CodeEditor, ExamImportModal, PartnerIntegrationsModal, LtiPlatformsModal, OrgGovernanceModal, Webcam, Timer
  src/utils/                  # auth.js, monitor.js, clipboard.js, fullscreen.js, edgeVision.js
  src/test/                   # 47 Vitest + React Testing Library tests across 12 suites
  public/demo/                # Cropped silent H.264 webcam demo loops for the Landing Page
scripts/
  deploy_hf_space.ps1         # 1-command Docker push helper for Hugging Face Spaces
docker-compose.yml            # PostgreSQL 16 + Redis 7 + Multi-Worker Backend + Nginx Frontend
render.yaml                   # Render Blueprint configuration
DEPLOYMENT.md                 # Full Render + Neon + Vercel & Docker deployment guide
```

---

## Quick Start (Local Development)

### Option A — Docker Compose (Recommended)
```bash
docker compose up --build
```
- Frontend: `http://localhost:3000` · Backend Health: `http://localhost:5000/health`

### Option B — Local Python 3.12 + Node.js 22 + PostgreSQL 16
1. Copy `backend/.env.example` → `backend/.env` and `frontend/.env.example` → `frontend/.env`, and set `DATABASE_URL` + a 32+ char `JWT_SECRET_KEY` in `backend/.env`.
2. **Backend (Windows PowerShell):**
   ```powershell
   cd backend
   py -3.12 -m venv .venv
   .\.venv\Scripts\python.exe -m pip install --index-url https://download.pytorch.org/whl/cpu torch torchvision
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-dev.txt
   .\.venv\Scripts\python.exe -m db.migrate
   .\.venv\Scripts\python.exe app.py
   ```
3. **Frontend:**
   ```powershell
   cd frontend
   npm install
   npm run dev
   ```
4. Open **http://localhost:5173** and use the 1-click demo buttons on the landing page (or sign in at `/login` with `student@example.com` / `exam123` or `admin@example.com` / `admin123`).

---

## Running Automated Tests & Linting

```bash
# Backend (112+ tests + Ruff lint)
ruff check backend/
PYTHONPATH=backend pytest -v backend/tests/

# Frontend (47 tests + ESLint + Vite production build)
npm --prefix frontend ci
npm --prefix frontend run lint
npm --prefix frontend test
npm --prefix frontend run build
```

---

## Deployment

See **[DEPLOYMENT.md](./DEPLOYMENT.md)** for full step-by-step instructions covering:
- **Free Production Stack:** Neon PostgreSQL 16 + Render Free (`requirements-render-free.txt`) + Vercel
- **Full-AI Production Stack (2 GB+ RAM):** Render Standard / Docker + PostgreSQL 16 + Redis 7 + S3/R2
