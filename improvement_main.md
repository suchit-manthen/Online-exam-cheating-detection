# Roadmap to 9.2+ / 10 — Completed Engineering Improvements

This document originally served as the engineering roadmap for taking **SecureExam** from its **7.3 / 10** baseline to a **9.2+ / 10** production-grade system. **All seven phases (Phases 1–7) have now been implemented.**

> **Note:** For the full current architecture audit and implemented change logs, see [`IMPROVEMENTS.md`](./IMPROVEMENTS.md), [`PROJECT_AUDIT.md`](./PROJECT_AUDIT.md), and [`README.md`](./README.md).

---

## Score Progression Matrix

| Phase | Focus Area | Status | Score Impact | Key Files |
| :--- | :--- | :---: | :---: | :--- |
| **Baseline** | Initial repository state | — | **7.3 / 10** | — |
| **Phase 1** | Repository Hygiene & Architecture README | Completed | **+0.3** → `7.6` | `README.md`, `.gitignore`, `backend/yolo11n.pt` (removed) |
| **Phase 2** | Server-Side Anti-Cheat & Security Enforcement | Completed | **+0.5** → `8.1` | `backend/routes/exam.py`, `backend/db/attempts.py`, `backend/db/schema.sql` |
| **Phase 3** | Visual Evidence Snapshots on Violations | Completed | **+0.4** → `8.5` | `backend/services/storage_service.py`, `backend/services/proctoring_service.py`, `AttemptDetails.jsx` |
| **Phase 4** | Crash Recovery, Session Resume & Draft Autosave | Completed | **+0.3** → `8.8` | `backend/routes/exam.py`, `frontend/src/pages/Exam.jsx`, `FaceVerify.jsx` |
| **Phase 5** | 3D Head Pitch, Redis State & Client-Edge Vision | Completed | **+0.2** → `9.0` | `backend/proctoring/face.py`, `backend/services/state_store.py`, `frontend/src/utils/edgeVision.js` |
| **Phase 6** | DB-Backed Exam CRUD & Audit Export (CSV/Print) | Completed | **+0.1** → `9.1` | `backend/services/exam_service.py`, `backend/routes/admin.py`, `AdminDashboard.jsx` |
| **Phase 7** | GitHub Actions CI & Automated Frontend Tests | Completed | **+0.1** → **9.2** | `.github/workflows/ci.yml`, `ruff.toml`, `frontend/src/test/*` |

---

## Summary of Completed Phases

### Phase 1 — Repository Hygiene & Presentation (Completed)
- Legacy zip archives (`backend.zip`, `frontend.zip`) are no longer present in the repo, `*.zip` is ignored in `.gitignore`, and the 5.4 MB `backend/yolo11n.pt` weight is untracked from Git.
- Root `README.md` documents the full Mermaid architecture diagram, capabilities, engineering trade-offs, project structure, quick start, and API endpoints.

### Phase 2 — Server-Side Anti-Cheat & Security Enforcement (Completed)
- Server-enforced exam deadlines (`started_at`, `expires_at`, `EXAM_DEADLINE_GRACE_SECONDS=60`).
- Server-enforced face verification gate (`FACE_VERIFICATION_REQUIRED`), exact `exam_id` isolation (`403 EXAM_MISMATCH`), attempt caps (`MAX_ATTEMPTS_PER_EXAM=5`), minimum webcam telemetry density (`MIN_FRAME_COVERAGE_SECONDS_PER_FRAME=15` -> `LOW_TELEMETRY_COVERAGE`), and cumulative fullscreen strike termination (`>= 3`).
- `users(id)` foreign key (`account_id`) on `exam_attempts` and `revoked_tokens` table for JWT revocation.

### Phase 3 — Visual Evidence Snapshots for Admin Review (Completed)
- `evidence_url` and `details JSONB` columns added to `cheating_events`.
- `backend/services/storage_service.py` supports S3/Cloudflare R2 (`s3key:` references resolved to fresh 15-minute presigned URLs on admin read) with a bounded data-URI thumbnail fallback (`MAX_EVIDENCE_SNAPSHOTS=5`).
- Annotated snapshots for high-severity CV events are viewable in a modal lightbox in `AttemptDetails.jsx`.

### Phase 4 — Crash Recovery, Session Resume & Draft Autosave (Completed)
- Implemented `GET /attempts/active` and `PUT /attempts/<attempt_id>/answers` for resuming active sessions and autosaving drafts.
- `FaceVerify.jsx` and `Exam.jsx` support resume prompts, `sessionStorage` backup, debounced draft sync, and server-anchored `<Timer>`.

### Phase 5 — Smarter CV & Scalable ML Architecture (Completed)
- Added 3D `cv2.solvePnP` downward head pitch (`LOOKING_DOWN`), bilateral iris gaze averaging, multi-frame liveness checking, and `threading.local()` MediaPipe instances in `backend/proctoring/face.py`.
- Implemented `RedisStateStore` and `RedisSlidingWindowRateLimiter` for multi-worker Gunicorn scaling (`GUNICORN_WORKERS=2+`) with `InMemoryStateStore` fallback.
- Wired optional browser-side `@mediapipe/tasks-vision` edge pre-filtering via jsDelivr ESM when `VITE_ENABLE_EDGE_VISION=true`.

### Phase 6 — DB-Backed Exam Builder & Report Export (Completed)
- Activated PostgreSQL-backed `exams` and `questions` tables with full admin CRUD (`GET/POST/PUT/DELETE /admin/exams`), `409 ONGOING_ATTEMPTS` protection, and a multi-question builder UI in `AdminDashboard.jsx`.
- Added formula-injection-safe CSV export (`GET /admin/attempts/export`), audited proctor review overrides (`POST /admin/attempts/<id>/review`), and print-ready report styling.

### Phase 7 — CI/CD Pipeline & Automated Frontend Tests (Completed)
- `.github/workflows/ci.yml` runs PostgreSQL 16 + Redis 7 services, UTF-8/headless requirements verification, Ruff linting (configured via repo-root `ruff.toml`), database migrations, `pytest -v backend/tests/`, and frontend `npm ci`, `npm run lint`, `npm test`, and `npm run build`.
- Backend pytest suite covers `smoke_test.py` and `test_security_and_proctoring.py`.
- Frontend Vitest + React Testing Library suite covers `Login`, `FaceVerify`, `Timer`, `Exam`, `AdminDashboard`, and `AttemptDetails`.
