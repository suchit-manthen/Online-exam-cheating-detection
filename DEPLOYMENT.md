# Production Deployment Guide (Hugging Face Spaces + Neon + Vercel, or Render)

This guide walks through deploying the **SecureExam** full AI backend (**MediaPipe + YOLO11 + DeepFace + Python/JS Code Sandbox**), PostgreSQL 16 database, and React + Vite frontend.

---

## Option 1 — 100% Free Full-AI Stack: Hugging Face Spaces + Neon + Vercel (Recommended)

Runs the **entire AI stack** (`requirements.txt`: MediaPipe + YOLO11 + DeepFace + Node.js/Python coding runner) on **16 GB RAM Free** with a permanent PostgreSQL database and Vercel CDN.

```text
Browser (HTTPS + Webcam)
   │
   ├──► Vercel (Frontend SPA: https://<your-app>.vercel.app)
   │       └─ VITE_API_URL = https://<hf-user>-<space-name>.hf.space
   │
   └──► Hugging Face Spaces Docker (16 GB RAM Free: https://<hf-user>-<space-name>.hf.space)
           ├─ CORS_ORIGINS / FRONTEND_BASE_URL = https://<your-app>.vercel.app
           ├─ DATABASE_URL = Neon.tech Free PostgreSQL 16 (?sslmode=require)
           └─ REDIS_URL / S3_BUCKET = Optional Upstash Redis + Cloudflare R2
```

### 1. Create Free Permanent PostgreSQL 16 on Neon
1. Sign up at [neon.tech](https://neon.tech) and create a project (`secureexam`, PostgreSQL 16).
2. Copy the **Connection String** (`postgresql://neondb_owner:...@ep-...neon.tech/neondb?sslmode=require`).
   *(SecureExam's connection pool automatically keeps sockets alive and recovers transparently when Neon scales to zero.)*

### 2. Create a Docker Space on Hugging Face
1. Go to [huggingface.co/new-space](https://huggingface.co/new-space).
2. Enter **Space name** (e.g. `secureexam-api`), choose **SDK → Docker → Blank**, **Hardware → CPU basic (2 vCPU · 16 GB RAM · Free)**, visibility **Public** (so your Vercel frontend can reach the API cleanly), and click **Create Space**.
3. Create a Hugging Face **Write** Access Token at [huggingface.co/settings/tokens](https://huggingface.co/settings/tokens) (used as your Git password when pushing).
4. In your Space's **Settings → Variables and secrets**, add:

| Type | Name | Value |
| :--- | :--- | :--- |
| **Secret** | `DATABASE_URL` | *(Your Neon connection string with `?sslmode=require`)* |
| **Secret** | `JWT_SECRET_KEY` | *(Any 64-char random hex secret)* |
| **Variable** | `ENVIRONMENT` | `production` |
| **Variable** | `PORT` | `7860` |
| **Variable** | `TRUST_PROXY_COUNT` | `1` |
| **Variable** | `AUTO_INIT_SCHEMA` | `true` |
| **Variable** | `ENABLE_DEMO_MODE` | `true` *(1-click Student/Admin/Report demo + Demo Camera)* |
| **Variable** | `ALLOW_LOCAL_CODE_SANDBOX` | `true` *(runs Python + JS coding tests inside the Space container)* |
| **Variable** | `PROCTORING_PROFILE` | `balanced` |
| **Variable** | `WARNING_SCORE_THRESHOLD` | `10` |
| **Variable** | `FLAG_SCORE_THRESHOLD` | `18` |
| **Variable** | `FINAL_WARNING_SCORE_THRESHOLD` | `24` |
| **Variable** | `TERMINATION_SCORE_THRESHOLD` | `30` |
| **Variable** | `MAX_EVIDENCE_SNAPSHOTS` | `25` |
| **Variable** | `CORS_ORIGINS` | *(Set to your exact Vercel URL after Step 4, e.g. `https://secureexam.vercel.app`)* |
| **Variable** | `FRONTEND_BASE_URL` | *(Same exact Vercel URL)* |

5. Push `backend/` in **one command** from PowerShell:
   ```powershell
   .\scripts\deploy_hf_space.ps1 -SpaceUrl "https://huggingface.co/spaces/<YOUR_HF_USERNAME>/secureexam-api"
   ```
6. Wait ~3–5 minutes for the Docker build in the Space **Logs** tab, then verify:
   - `https://<YOUR_HF_USERNAME>-secureexam-api.hf.space/health` → `200 OK`
   - `https://<YOUR_HF_USERNAME>-secureexam-api.hf.space/ready` → `{"database": "up", "status": "ready"}`

### 3. Deploy Frontend on Vercel & Link Origins
1. Follow **Part 2 (Vercel)** below, setting `VITE_API_URL=https://<YOUR_HF_USERNAME>-secureexam-api.hf.space` (no trailing slash).
2. Copy your live Vercel URL (`https://<your-app>.vercel.app`) back into your HF Space **Settings → Variables** for BOTH `CORS_ORIGINS` and `FRONTEND_BASE_URL` (the Space restarts automatically in ~10s).

---

## Option 2 — Render + Vercel Architecture

```text
Browser (HTTPS + Webcam)
   │
   ├──► Vercel (Frontend SPA: https://<your-app>.vercel.app)
   │       ├─ VITE_API_URL = https://<your-api>.onrender.com
   │       ├─ VITE_SHOW_DEMO_CREDENTIALS = false
   │       └─ VITE_ENABLE_EDGE_VISION = false
   │
   └──► Render Web Service (Flask + Gunicorn: https://<your-api>.onrender.com)
           ├─ CORS_ORIGINS = https://<your-app>.vercel.app
           ├─ DATABASE_URL = Render Managed PostgreSQL 16 (internal URL)
           ├─ REDIS_URL = Render Key Value / Upstash Redis (optional, enables multi-worker scaling)
           └─ S3_BUCKET = Cloudflare R2 / AWS S3 (optional, stores violation evidence snapshots)
```

> **Important:** Browser webcam access (`getUserMedia`) and fullscreen proctoring require **HTTPS** in production. Both Vercel and Render provide HTTPS automatically.

---

## Part 1 — Deploy Backend & PostgreSQL on Render

### Option A: One-Click Blueprint (`render.yaml`) — Recommended

1. Push your repository to GitHub.
2. In the [Render Dashboard](https://dashboard.render.com/), click **New +** -> **Blueprint**.
3. Connect your GitHub repository. Render will automatically detect `render.yaml`, which provisions:
   - **`secureexam-db`** — Managed PostgreSQL database (`exam_proctoring`)
   - **`secureexam-api`** — Python 3.12 Web Service rooted at `backend/` with auto-generated 32+ char `JWT_SECRET_KEY`
4. When prompted for `sync: false` variables:
   - `CORS_ORIGINS`: enter a temporary placeholder (`http://localhost:5173`) and update it to your exact Vercel URL after Part 2.
   - `REDIS_URL` *(optional)*: paste your Render Key Value or Upstash Redis URL if deploying multiple Gunicorn workers.
   - `S3_BUCKET` / `S3_ENDPOINT_URL` / `S3_PUBLIC_BASE_URL` *(optional)*: leave blank to use bounded data-URI thumbnails, or configure Cloudflare R2 / AWS S3 for external object storage.
5. Click **Apply** and wait for the build and `/health` check to succeed.

### Option B: Manual Render Setup

1. **Create PostgreSQL Database**:
   - Click **New +** -> **PostgreSQL** -> name it `secureexam-db` (Database: `exam_proctoring`).
   - Copy its **Internal Database URL** once provisioned.
2. **Create Web Service**:
   - Click **New +** -> **Web Service** -> select your GitHub repository.
   - Configure the service settings:

| Setting | Value |
| :--- | :--- |
| **Root Directory** | `backend` |
| **Runtime** | `Python 3` (`3.12.7`) |
| **Build Command (Full AI — 2 GB+ RAM)** | `pip install --upgrade pip && pip install --index-url https://download.pytorch.org/whl/cpu torch torchvision && pip install -r requirements.txt && (pip uninstall -y opencv-python opencv-contrib-python || true) && pip install --no-deps --force-reinstall "opencv-contrib-python-headless>=4.10,<4.12"` |
| **Build Command (Lite — 512 MB Free/Starter)** | `pip install --upgrade pip && pip install -r requirements-lite.txt` |
| **Start Command** | `gunicorn app:app --bind 0.0.0.0:$PORT --workers ${GUNICORN_WORKERS:-1} --threads ${GUNICORN_THREADS:-4} --timeout 180` |
| **Health Check Path** | `/health` |

> **Worker Sizing (`GUNICORN_WORKERS` & `REDIS_URL`):**
> - Without `REDIS_URL`, keep `GUNICORN_WORKERS=1` (`GUNICORN_THREADS=4`) so `InMemoryStateStore` and per-process rate limits stay unified in one worker process.
> - With `REDIS_URL` configured (`RedisStateStore` + `RedisSlidingWindowRateLimiter`), you can safely increase `GUNICORN_WORKERS=2+` and scale across multiple instances (note: each worker loads ML models lazily, so ensure sufficient RAM when scaling workers with the full AI stack).

3. **Configure Render Environment Variables**:

| Variable | Required | Recommended Production Value |
| :--- | :---: | :--- |
| `PYTHON_VERSION` | Yes | `3.12.7` |
| `ENVIRONMENT` | Yes | `production` |
| `DATABASE_URL` | Yes | *(Internal Database URL from Render PostgreSQL)* |
| `JWT_SECRET_KEY` | **Yes** | *(32+ character random secret, e.g. `openssl rand -hex 32` — **fails fast on boot in production if missing or `< 32` chars**)* |
| `JWT_ISSUER` | No | `secureexam-api` |
| `JWT_EXPIRY_MINUTES` | No | `120` |
| `CORS_ORIGINS` | Yes | `https://<your-vercel-domain>.vercel.app` *(exact origin, no trailing slash)* |
| `FRONTEND_BASE_URL` | Yes | `https://<your-vercel-domain>.vercel.app` *(used for LTI 1.3 SSO callback redirects)* |
| `TRUST_PROXY_COUNT` | Yes | `1` |
| `AUTO_INIT_SCHEMA` | Yes | `true` *(runs idempotent `backend/db/schema.sql` under advisory lock on boot)* |
| `SEED_DEMO_USERS` | No | `false` *(leave `false`; `ENABLE_DEMO_MODE=true` safely seeds portfolio demo accounts/sessions)* |
| `ENABLE_DEMO_MODE` | No | `true` *(enables 1-click Student/Admin/Report demo & Demo Camera on public portfolio; set `false` for strict production)* |
| `ALLOW_LOCAL_CODE_SANDBOX` | No | `true` *(for portfolio demo when `PISTON_URL`/`JUDGE0_URL` are unset; set `false` with Judge0/Piston in multi-tenant prod)* |
| `PISTON_URL` / `JUDGE0_URL` | Optional | External isolated sandbox URL for multi-language (`python`, `javascript`, `java`, `cpp`) code grading |
| `REDIS_URL` | Optional | `redis://...` or `rediss://...` *(enables `RedisStateStore` & distributed rate limiting)* |
| `GUNICORN_WORKERS` | No | `1` *(set `2` when `REDIS_URL` is configured on 2 GB+ plans)* |
| `GUNICORN_THREADS` | No | `4` |
| `PROCTORING_PROFILE` | No | `balanced` *(`relaxed` \| `balanced` \| `strict`)* |
| `PHONE_CONFIDENCE` | No | `0.45` |
| `ENABLE_LIVENESS_CHECK` | No | `true` |
| `ENABLE_FACE_ANALYSIS` | No | `true` |
| `ENABLE_PHONE_DETECTION` | No | `true` *(set `false` on 512 MB Starter/Free tier)* |
| `ENABLE_FACE_IDENTITY` | No | `true` *(in 512 MB lite mode without DeepFace, reports `unavailable_lite_mode` honestly)* |
| `WARNING_SCORE_THRESHOLD` | No | `10` |
| `FLAG_SCORE_THRESHOLD` | No | `18` |
| `FINAL_WARNING_SCORE_THRESHOLD` | No | `24` |
| `TERMINATION_SCORE_THRESHOLD` | No | `30` |
| `PHONE_REPEAT_LIMIT` | No | `2` |
| `MULTIPLE_FACES_REPEAT_LIMIT` | No | `2` |
| `ABANDONED_TIMEOUT_MINUTES` | No | `5` |
| `EXAM_DEADLINE_GRACE_SECONDS` | No | `60` |
| `MAX_ATTEMPTS_PER_EXAM` | No | `5` |
| `MIN_FRAME_COVERAGE_SECONDS_PER_FRAME` | No | `15` |
| `MAX_EVIDENCE_SNAPSHOTS` | No | `25` |
| `S3_BUCKET` | Optional | *(Cloudflare R2 / AWS S3 bucket name for violation snapshots)* |
| `S3_REGION` | Optional | `auto` *(or AWS region such as `us-east-1`)* |
| `S3_ENDPOINT_URL` | Optional | `https://<account_id>.r2.cloudflarestorage.com` |
| `S3_PUBLIC_BASE_URL` | Optional | *(Leave empty for private buckets — backend stores `s3key:<key>` and generates fresh 15-min presigned URLs on admin read)* |
| `AWS_ACCESS_KEY_ID` | Optional | *(Required when `S3_BUCKET` is set)* |
| `AWS_SECRET_ACCESS_KEY` | Optional | *(Required when `S3_BUCKET` is set)* |

### Database Migrations & Creating Your First Admin Account

- **Automatic Migration:** With `AUTO_INIT_SCHEMA=true`, the backend applies `backend/db/schema.sql` idempotently on startup without overwriting admin-customized `event_weights`.
- **Manual Migration (optional):** Run from Render Shell in `backend/`:
  ```bash
  python -m db.migrate
  ```
- **Creating a Production Admin User (when `SEED_DEMO_USERS=false`):**
  Open the Render Shell in `backend/` and run:
  ```bash
  python -c "from db.connection import init_db_pool; from db.users import create_user; from services.auth_service import hash_password; init_db_pool(); print(create_user('admin@yourdomain.com', hash_password('REPLACE_WITH_STRONG_PASSWORD'), role='admin'))"
  ```

---

## Part 2 — Deploy Frontend on Vercel

1. In the [Vercel Dashboard](https://vercel.com/new), click **Add New...** -> **Project** and import your GitHub repository.
2. Configure the project settings:

| Setting | Value |
| :--- | :--- |
| **Root Directory** | `frontend` |
| **Framework Preset** | `Vite` |
| **Build Command** | `npm run build` |
| **Output Directory** | `dist` |

3. Add the **Environment Variables**:

| Name | Value |
| :--- | :--- |
| `VITE_API_URL` | `https://<your-api>.onrender.com` *(no trailing slash)* |
| `VITE_SHOW_DEMO_CREDENTIALS` | `false` *(hides demo credential autofill box in production)* |
| `VITE_ENABLE_EDGE_VISION` | `false` *(set `true` to enable browser-side MediaPipe WASM pre-filtering)* |

4. Click **Deploy**.
   - `frontend/vercel.json` rewrites SPA routes (`/admin`, `/face-verify`, `/exam`, `/admin/attempt/:id`) to `/index.html`, caches hashed `/assets/*` bundles immutably (`max-age=31536000, immutable`), and sets `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, `Permissions-Policy: camera=(self), microphone=(), geolocation=()`, `Strict-Transport-Security`, and `Content-Security-Policy`.

---

## Part 3 — Self-Hosted Docker Deployment

To deploy the complete stack on any Linux VM with Docker:

```bash
cp .env.example .env
# Edit .env with a strong 32+ character JWT_SECRET_KEY, POSTGRES_PASSWORD, and CORS_ORIGINS
ENVIRONMENT=production SEED_DEMO_USERS=false docker compose up -d --build
```

- Postgres (`127.0.0.1:5432`) and Redis (`127.0.0.1:6379`) bind strictly to loopback on the host.
- Backend runs as non-root `appuser` (`python:3.12-slim`) with built-in `/health` `HEALTHCHECK` and `GUNICORN_WORKERS=2`, `GUNICORN_THREADS=4` backed by `redis:7-alpine`.
- Frontend runs as non-root `nginxinc/nginx-unprivileged:1.27-alpine` (port `8080`, mapped to host `3000`) with gzip compression, immutable `/assets/` caching, and hardened security headers including `Content-Security-Policy`.

---

## Troubleshooting

| Symptom | Likely Cause | Fix |
| :--- | :--- | :--- |
| **Backend exits on boot with `RuntimeError: JWT_SECRET_KEY`** | `ENVIRONMENT=production` (or `RENDER=true`) and `JWT_SECRET_KEY` is unset or shorter than 32 characters. | Set a persistent 32+ character `JWT_SECRET_KEY` (e.g., `openssl rand -hex 32`) in Render Environment Variables. |
| **CORS error in browser console** | `CORS_ORIGINS` on Render does not exactly match the Vercel origin (or includes a trailing slash). | Set `CORS_ORIGINS` on Render to the exact origin (`https://your-app.vercel.app`). |
| **404 on refreshing `/admin` or `/exam` on Vercel** | Vercel Root Directory was not set to `frontend`, so `frontend/vercel.json` was not applied. | Set **Root Directory** to `frontend` in Vercel Project Settings -> General and redeploy. |
| **Render build or boot runs out of memory (OOM)** | TensorFlow + DeepFace + PyTorch exceed 512 MB RAM on Free/Starter plans. | Upgrade Render Web Service to **Standard (2 GB RAM)**, or deploy with `pip install -r requirements-lite.txt` and `ENABLE_PHONE_DETECTION=false`. |
| **`/ready` returns 503 (`database: down`)** | `DATABASE_URL` missing or pointing to an unreachable host. | Verify `DATABASE_URL` uses the Render PostgreSQL Internal Database URL. |
| **Evidence snapshots fail to load from private S3/R2 bucket** | Missing S3 credentials or `S3_PUBLIC_BASE_URL` pointing to a non-public domain. | Leave `S3_PUBLIC_BASE_URL` empty for private buckets so the backend resolves `s3key:` references via fresh 15-minute presigned URLs using `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY`. |
