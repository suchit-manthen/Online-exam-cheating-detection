# Roadmap to 9.2+ / 10 — Future Engineering Improvements

This document is a practical, code-grounded engineering roadmap for taking **SecureExam** from its current **7.3 / 10** state to a **9.2+ / 10** production-grade system and standout system-design portfolio project.

> **Note:** For improvements that have *already* been implemented, see [`IMPROVEMENTS.md`](./IMPROVEMENTS.md) and [`PROJECT_AUDIT.md`](./PROJECT_AUDIT.md).

---

## Score Progression Matrix

| Phase | Focus Area | Effort | Score Impact | Target Files |
| :--- | :--- | :---: | :---: | :--- |
| **Baseline** | Current repository state | — | **7.3 / 10** | — |
| **Phase 1** | Repository Hygiene & Architecture README | ~15 min | **+0.3** → `7.6` | `backend.zip`, `frontend.zip`, `README.md`, `frontend/README.md` |
| **Phase 2** | Server-Side Anti-Cheat & Security Enforcement | ~45 min | **+0.5** → `8.1` | `backend/routes/exam.py`, `backend/db/attempts.py`, `backend/db/schema.sql` |
| **Phase 3** | Visual Evidence Snapshots on Violations | ~1.5–2 hr | **+0.4** → `8.5` | `backend/services/proctoring_service.py`, `backend/db/events.py`, `AttemptDetails.jsx` |
| **Phase 4** | Crash Recovery, Session Resume & Draft Autosave | ~1 hr | **+0.3** → `8.8` | `backend/routes/exam.py`, `frontend/src/pages/Exam.jsx`, `FaceVerify.jsx` |
| **Phase 5** | 3D Head Pitch, Redis State & Client-Edge Vision | ~2–4 hr | **+0.2** → `9.0` | `backend/proctoring/face.py`, `backend/services/state_store.py`, `Webcam.jsx` |
| **Phase 6** | DB-Backed Exam CRUD & Audit Export (CSV/PDF) | ~2 hr | **+0.1** → `9.1` | `backend/services/exam_service.py`, `backend/routes/admin.py`, `AdminDashboard.jsx` |
| **Phase 7** | GitHub Actions CI & Automated Frontend Tests | ~30 min | **+0.1** → **9.2** | `.github/workflows/ci.yml`, `frontend/package.json` |

---

## Phase 1 — Repository Hygiene & Presentation (`+0.3`)

### 1.1 Remove Tracked `.zip` Archives from Git
Right now, `frontend.zip` (54 MB) and `backend.zip` (5 MB) sit in the repository root. Tracking build/backup archives in Git bloats clones and looks unpolished to reviewers.

```bash
git rm frontend.zip backend.zip
rm -f frontend/README.md
echo "*.zip" >> .gitignore
git add .gitignore frontend/README.md
git commit -m "Remove legacy zip archives and boilerplate frontend README"
```

*(Optional: If you want to purge the 59 MB from historical Git objects as well, run `git filter-repo --path frontend.zip --path backend.zip --invert-paths` before force-pushing.)*

### 1.2 Upgrade Root `README.md`
Replace the high-level overview in `README.md` with:
- Live deployed links (Vercel Frontend + Render `/health` endpoint).
- Architecture diagram showing the request lifecycle (`React SPA` → `Flask Blueprints` → `Bounded StateStore` + `PostgreSQL SELECT FOR UPDATE` + `Lazy CV Pipeline`).
- Screenshots of Login, Identity Verification, Active Exam Workspace, and Admin Session Timeline.
- Explicit **Engineering Trade-offs** section (why raw parameterized SQL + connection pooling over an ORM, why bounded `StateStore`, why cooldowns + consecutive frame counters).

---

## Phase 2 — Close Server-Side Anti-Cheat Loopholes (`+0.5`)

Currently, the UI enforces exam rules, but a user calling the REST API directly with `curl` or DevTools can bypass two critical constraints.

### 2.1 Server-Enforced Exam Deadline
**Current gap:** `frontend/src/components/Timer.jsx` auto-submits at `00:00`, but `POST /end-exam` (`backend/routes/exam.py`) accepts answers indefinitely regardless of `exam_attempts.started_at`.

**How to fix:**
1. In `backend/db/attempts.py`, include `started_at` in `get_attempt_owner(attempt_id)` and compute elapsed seconds in UTC:
   ```python
   elapsed_seconds = (datetime.now(timezone.utc) - row_started_at).total_seconds()
   ```
2. Return `started_at`, `duration_seconds`, and `expires_at` from `POST /start-exam` so the frontend timer computes remaining time from the server clock rather than resetting on render.
3. In `POST /end-exam` (`backend/routes/exam.py`):
   - Look up `duration_seconds = get_exam_metadata(owner["exam_id"])["duration_seconds"]`.
   - Allow a small network grace window (e.g., `GRACE_SECONDS = 60`).
   - If `elapsed_seconds > duration_seconds + GRACE_SECONDS`, log a `TIME_LIMIT_EXCEEDED` event (or mark the attempt `FLAGGED` with reason `"Late submission past server deadline"`).

### 2.2 Server-Enforced Face Verification & Heartbeat Gate
**Current gap:** A student with a valid JWT can call `POST /start-exam`, `GET /exams/ai_exam_1/questions`, and `POST /end-exam` without ever calling `POST /capture-face` or `POST /analyze-frame`, receiving a `COMPLETED` status with `0` risk points.

**How to fix:**
1. Pass `?attempt_id=<id>` to `GET /exams/<exam_id>/questions` and verify:
   - The caller owns the attempt and `status == 'ONGOING'`.
   - When `Config.ENABLE_FACE_IDENTITY` is `True`, require `owner["face_registered"] is True` (otherwise return `403 FORBIDDEN` with code `FACE_VERIFICATION_REQUIRED`).
2. Add `frames_analyzed INTEGER NOT NULL DEFAULT 0` to `exam_attempts` (incremented alongside `touch_heartbeat()`).
3. On `POST /end-exam`, if `frames_analyzed == 0` while `Config.ENABLE_FACE_ANALYSIS` is `True`, automatically classify the final status as `FLAGGED` (`"No webcam telemetry received during session"`).

### 2.3 Foreign-Key `users.id` on `exam_attempts`
**Current gap:** `exam_attempts.user_id` in `backend/db/schema.sql` is `TEXT` storing the student's email.
- Add `account_id INTEGER REFERENCES users(id) ON DELETE SET NULL` to `exam_attempts`, populate it from `int(g.current_user["id"])` in `create_attempt()`, and check `account_id` in `user_owns_attempt()`.

---

## Phase 3 — Visual Evidence Snapshots for Admin Review (`+0.4`)

In real proctoring disputes (*"I wasn't holding a phone!"*), timestamped text rows in `cheating_events` are not enough—reviewers need visual proof.

### 3.1 Database Schema Change (`backend/db/schema.sql`)
```sql
ALTER TABLE cheating_events
    ADD COLUMN IF NOT EXISTS evidence_url TEXT,
    ADD COLUMN IF NOT EXISTS details JSONB;
```

### 3.2 Storage Service (`backend/services/storage_service.py`)
> **Important:** Render's container filesystem is ephemeral (wiped on every deploy/restart), so do **not** store production images only on local disk.

Create a small `StorageService` interface with two implementations:
- **`S3CompatibleStorage`** (Cloudflare R2, AWS S3, or Supabase Storage via `boto3` when `S3_BUCKET` is configured).
- **`DataUriThumbnailFallback` or Local Dev Storage** (resizes the frame to `320×240`, encodes as WebP quality `55` at ~8–12 KB, and caps snapshots to **max 5 high-severity captures per attempt**).

### 3.3 Capture Triggers & Admin UI
1. In `backend/services/proctoring_service.py`, capture an evidence frame **only** when logging high-severity CV events (`PHONE_DETECTED`, `MULTIPLE_FACES`, `IDENTITY_MISMATCH_WARNING`, `FACE_MISMATCH`).
2. Overlay a simple OpenCV timestamp + event label banner on the thumbnail before saving.
3. Return `evidence_url` in `get_attempt_details()` (`backend/db/attempts.py`).
4. In `frontend/src/pages/AttemptDetails.jsx`, add a **"View Snapshot"** button on events that have `evidence_url`, opening the frame inside a native `<dialog>` lightbox.

---

## Phase 4 — Crash Recovery, Session Resume & Draft Autosave (`+0.3`)

**Current gap:** `Exam.jsx` reads `attemptId` from `location.state` and keeps `answers` only in React memory. If a student's browser crashes or refreshes on Question 9, their answers are lost and they are redirected to `/face-verify` to start a new attempt.

### 4.1 Backend Endpoints (`backend/routes/exam.py`)
1. **`GET /attempts/active`**:
   - Query `SELECT id, exam_id, started_at, face_embedding IS NOT NULL FROM exam_attempts WHERE user_id = %s AND status = 'ONGOING' ORDER BY started_at DESC LIMIT 1`.
   - Join `submissions` (or a `draft_answers JSONB` column on `exam_attempts`) to return saved answers and `remaining_seconds`.
2. **`PUT /attempts/<int:attempt_id>/answers`**:
   - Upsert draft answers (`JSONB`) while `status == 'ONGOING'` without closing or grading the attempt.

### 4.2 Frontend Resume Flow
1. On `/face-verify` mount, call `GET /attempts/active` first:
   - If an `ONGOING` attempt exists and `face_registered` is `true`, prompt the student to **Resume Active Session** (navigating straight to `/exam`) instead of creating a duplicate `/start-exam` row.
   - If `face_registered` is `false`, reuse that `attempt_id` for face capture.
2. In `Exam.jsx`, store `attemptId` in `sessionStorage` as a backup to `location.state`, sync draft answers via a debounced `PUT /attempts/<id>/answers` call (every 5–10 seconds after changes), and initialize `<Timer durationSeconds={remainingSeconds} />` from the server's remaining clock.

---

## Phase 5 — Smarter CV & Scalable ML Architecture (`+0.2`)

### 5.1 Add Vertical Head Pitch (`LOOKING_DOWN`) & Bilateral Gaze (`backend/proctoring/face.py`)
- **Head Pitch:** Looking **down** at a phone or notes on the desk is far more common than looking left/right. In `analyze_head_direction(landmarks)`, add vertical pitch estimation using 3D `cv2.solvePnP` (nose tip `1`, chin `152`, left eye corner `33`, right eye corner `263`, left mouth `61`, right mouth `291`) or normalized vertical nose ratio `(nose_y - brow_mid_y) / (chin_y - brow_mid_y)`. Log `LOOKING_DOWN` (weight `2` in `event_weights`).
- **Bilateral Iris Gaze:** In `analyze_eye_gaze(landmarks)`, average both left iris (`468` within `33`–`133`) and right iris (`473` within `362`–`263`) to reduce false positives when a student wears glasses or tilts slightly.

### 5.2 Redis StateStore & Multi-Worker Gunicorn
- `Config.REDIS_URL` is already wired in `backend/config.py`, and `StateStore` in `backend/services/state_store.py` is already abstracted as an interface.
- Implement `RedisStateStore(StateStore)` using Redis `SET key 1 EX cooldown NX` for atomic cooldown locks, `HINCRBY` for counters, and `HSET`/`HGET` for cached face embeddings.
- Update `SlidingWindowRateLimiter` (`backend/services/rate_limiter.py`) to use a Redis sorted set (`ZREMRANGEBYSCORE` + `ZCARD` + `ZADD`) when `REDIS_URL` is set.
- Once enabled, Gunicorn can safely run `--workers 2+` across multiple replicas without losing proctoring cooldowns or rate-limit state.

### 5.3 Client-Edge Vision Offloading (10x Concurrency Upgrade)
- Running MediaPipe + YOLOv11 + Facenet512 on the server CPU for every frame limits a single node to ~5–10 simultaneous test-takers.
- **Upgrade path:** Run `@mediapipe/tasks-vision` (`FaceLandmarker`) directly in the candidate's browser via WebAssembly/WebGL at 10 FPS for instant local feedback (`NO_FACE`, `MULTIPLE_FACES`, head yaw/pitch, iris gaze), and only upload JPEG snapshots to `/analyze-frame` every 8–10 seconds (or when client telemetry flags an anomaly) for authoritative server-side YOLOv11 phone detection + DeepFace identity verification.

---

## Phase 6 — DB-Backed Exam Builder & Report Export (`+0.1`)

### 6.1 Activate the PostgreSQL `questions` Table
`backend/db/schema.sql` already creates a `questions` table (`exam_id`, `prompt`, `options JSONB`, `correct_index`).
1. Create an `exams` table (`id TEXT PRIMARY KEY`, `title TEXT`, `description TEXT`, `duration_seconds INTEGER`, `is_active BOOLEAN`).
2. Seed `ai_exam_1` from `exam_service.py` into `exams` + `questions` during `init_db_schema()`.
3. Update `get_exam_questions()` and `grade_exam_answers()` in `backend/services/exam_service.py` to query PostgreSQL (with a short in-memory cache).
4. Add `POST /admin/exams` and an **"Exam Management"** tab in `AdminDashboard.jsx` so administrators can create exams and questions from the UI.

### 6.2 Admin Audit Export (CSV / Printable Report)
- Add `GET /admin/attempts/export.csv` (streaming CSV of all sessions, scores, risk totals, and flag reasons) and a **"Download CSV"** button in `AdminDashboard.jsx`.
- Add a `@media print` stylesheet rule in `frontend/src/index.css` + **"Export PDF / Print Audit"** button in `AttemptDetails.jsx` for clean one-click academic integrity reports.

---

## Phase 7 — CI/CD Pipeline & Automated Frontend Tests (`+0.1`)

### 7.1 GitHub Actions CI (`.github/workflows/ci.yml`)
Add an automated pipeline that runs on every push and pull request:

```yaml
name: CI

on:
  push:
    branches: [main]
  pull_request:

jobs:
  backend-test:
    runs-on: ubuntu-latest
    services:
      postgres:
        image: postgres:16
        env:
          POSTGRES_USER: postgres
          POSTGRES_PASSWORD: postgres
          POSTGRES_DB: exam_proctoring
        ports:
          - 5432:5432
        options: >-
          --health-cmd pg_isready
          --health-interval 5s
          --health-timeout 5s
          --health-retries 5
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - name: Install backend lite dependencies
        run: pip install -r backend/requirements-lite.txt
      - name: Run migrations & test suite
        env:
          DATABASE_URL: postgresql://postgres:postgres@127.0.0.1:5432/exam_proctoring
          JWT_SECRET_KEY: ci-test-secret-key-at-least-32-characters
          SEED_DEMO_USERS: "true"
        run: |
          cd backend
          python -m db.migrate
          python tests/smoke_test.py

  frontend-build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-node@v4
        with:
          node-version: "22"
          cache: "npm"
          cache-dependency-path: frontend/package-lock.json
      - name: Install, lint, and build
        working-directory: frontend
        run: |
          npm ci
          npm run lint
          npm run build
```

### 7.2 Frontend Component & E2E Tests
- Add **Vitest + React Testing Library** in `frontend/` covering:
  - `Login.jsx`: role switching, validation errors, and JWT storage on successful login.
  - `Timer.jsx`: `MM:SS` countdown formatting, warning/critical classes, and `onExpire` firing once at `00:00`.
  - `Exam.jsx`: rendering server questions, flagging items, opening the confirmation `<dialog>`, and rendering graded results.
