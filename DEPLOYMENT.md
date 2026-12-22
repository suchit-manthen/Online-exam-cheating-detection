# Production Deployment Guide (Render + Vercel)

This guide walks through deploying the **SecureExam** backend + PostgreSQL database to **Render** and the React + Vite frontend to **Vercel**.

---

## Architecture in Production

```text
Browser (HTTPS + Webcam)
   │
   ├──► Vercel (Frontend SPA: https://<your-app>.vercel.app)
   │       └─ VITE_API_URL = https://<your-api>.onrender.com
   │
   └──► Render Web Service (Flask + Gunicorn: https://<your-api>.onrender.com)
           └─ CORS_ORIGINS = https://<your-app>.vercel.app
           └─ DATABASE_URL = Render Managed PostgreSQL (internal URL)
```

> **Important:** Browser webcam access (`getUserMedia`) requires **HTTPS** in production. Both Vercel and Render provide HTTPS automatically.

---

## Part 1 — Deploy Backend & PostgreSQL on Render

### Option A: One-Click Blueprint (`render.yaml`) — Recommended

1. Push your repository to GitHub.
2. In the [Render Dashboard](https://dashboard.render.com/), click **New +** → **Blueprint**.
3. Connect your GitHub repository. Render will automatically detect `render.yaml`, which provisions:
   - **`secureexam-db`** — Managed PostgreSQL database (`exam_proctoring`)
   - **`secureexam-api`** — Python 3.12 Web Service rooted at `backend/`
4. When prompted for `CORS_ORIGINS`, enter a temporary placeholder (e.g., `http://localhost:5173`) — you will update this with your exact Vercel URL right after Part 2.
5. Click **Apply** and wait for the build and health check (`/health`) to succeed.

### Option B: Manual Render Setup

1. **Create PostgreSQL Database**:
   - Click **New +** → **PostgreSQL** → name it `secureexam-db` (Database: `exam_proctoring`).
   - Copy its **Internal Database URL** once provisioned.
2. **Create Web Service**:
   - Click **New +** → **Web Service** → select your GitHub repository.
   - Configure the service settings exactly as follows:

| Setting | Value |
| :--- | :--- |
| **Root Directory** | `backend` |
| **Runtime** | `Python 3` |
| **Build Command (Full AI — 2 GB+ RAM)** | `pip install --upgrade pip && pip install -r requirements.txt` |
| **Build Command (Lite — 512 MB Free/Starter)** | `pip install --upgrade pip && pip install -r requirements-lite.txt` |
| **Start Command** | `gunicorn app:app --bind 0.0.0.0:$PORT --workers 1 --threads 4 --timeout 120` |
| **Health Check Path** | `/health` |

> **Why `--workers 1 --threads 4`?**
> Per-attempt proctoring cooldowns (`InMemoryStateStore`) and rate limits are currently stored in process memory, and loading ML models once per process prevents multiplying RAM usage.

3. **Configure Render Environment Variables**:

| Variable | Required | Example / Recommended Production Value |
| :--- | :---: | :--- |
| `PYTHON_VERSION` | Yes | `3.12.7` |
| `ENVIRONMENT` | Yes | `production` |
| `DATABASE_URL` | Yes | *(Paste Internal Database URL from Render PostgreSQL)* |
| `JWT_SECRET_KEY` | Yes | *(Generate a 32+ character random secret, e.g. `openssl rand -hex 32`)* |
| `CORS_ORIGINS` | Yes | `https://<your-vercel-domain>.vercel.app` *(exact origin, no trailing slash)* |
| `TRUST_PROXY_COUNT` | Yes | `1` |
| `AUTO_INIT_SCHEMA` | Yes | `true` *(runs idempotent `backend/db/schema.sql` on boot)* |
| `SEED_DEMO_USERS` | No | `false` *(set `true` with strong `DEMO_ADMIN_PASSWORD` only if you want initial accounts auto-created)* |
| `DEMO_ADMIN_EMAIL` | Optional | `admin@yourdomain.com` *(used only if `SEED_DEMO_USERS=true`)* |
| `DEMO_ADMIN_PASSWORD` | Optional | *(Strong password; used only if `SEED_DEMO_USERS=true`)* |
| `DEMO_STUDENT_EMAIL` | Optional | `student@yourdomain.com` *(used only if `SEED_DEMO_USERS=true`)* |
| `DEMO_STUDENT_PASSWORD` | Optional | *(Strong password; used only if `SEED_DEMO_USERS=true`)* |
| `FLASK_DEBUG` | No | `false` |
| `LOG_LEVEL` | No | `INFO` |
| `JWT_EXPIRY_MINUTES` | No | `120` |
| `DB_POOL_MIN` | No | `1` |
| `DB_POOL_MAX` | No | `10` |
| `ENABLE_FACE_ANALYSIS` | No | `true` |
| `ENABLE_PHONE_DETECTION` | No | `true` *(set `false` on 512 MB Starter/Free tier)* |
| `ENABLE_FACE_IDENTITY` | No | `true` *(set `false` on 512 MB Starter/Free tier)* |

### Database Migrations & Creating Your First Admin Account

- **Automatic Migration:** With `AUTO_INIT_SCHEMA=true`, the backend automatically runs `backend/db/schema.sql` idempotently on boot.
- **Manual Migration (optional):** You can also run migrations manually from the Render Shell:
  ```bash
  python -m db.migrate
  ```
- **Creating a Production Admin User (when `SEED_DEMO_USERS=false`):**
  Open the Render Shell in `backend/` and run:
  ```bash
  python -c "from db.connection import init_db_pool; from db.users import create_user; from services.auth_service import hash_password; init_db_pool(); print(create_user('admin@yourdomain.com', hash_password('REPLACE_WITH_STRONG_PASSWORD'), role='admin'))"
  ```

### Verify Backend Health

Once deployed, open these endpoints in your browser or `curl`:
- `https://<your-api>.onrender.com/health` → expect HTTP `200` with `{"status": "ok", ...}`
- `https://<your-api>.onrender.com/ready` → expect HTTP `200` with `{"database": "up", "status": "ready"}`

---

## Part 2 — Deploy Frontend on Vercel

1. In the [Vercel Dashboard](https://vercel.com/new), click **Add New…** → **Project** and import your GitHub repository.
2. Configure the project settings:

| Setting | Value |
| :--- | :--- |
| **Root Directory** | `frontend` |
| **Framework Preset** | `Vite` |
| **Build Command** | `npm run build` |
| **Output Directory** | `dist` |

3. Add the **Environment Variable** (for Production, Preview, and Development):

| Name | Value |
| :--- | :--- |
| `VITE_API_URL` | `https://<your-api>.onrender.com` *(no trailing slash)* |

4. Click **Deploy**.
   - `frontend/vercel.json` is automatically applied to rewrite SPA routes (`/admin`, `/face-verify`, `/exam`, `/admin/attempt/:id`) to `/index.html` and send security + webcam permission headers (`Permissions-Policy: camera=(self)`).

---

## Part 3 — Connect Frontend & Backend (CORS)

1. Copy your live Vercel URL (e.g., `https://secureexam.vercel.app`).
2. Go back to your Render Web Service → **Environment** → update `CORS_ORIGINS`:
   ```text
   https://secureexam.vercel.app
   ```
   *(If you have a custom domain as well, separate origins with a comma: `https://secureexam.vercel.app,https://exam.yourdomain.com`.)*
3. Save changes on Render to trigger a redeploy.

---

## Part 4 — Post-Deployment Verification Checklist

1. Visit `https://<your-app>.vercel.app` and confirm the Login page loads cleanly over HTTPS.
2. Register a new student account (or sign in with your seeded account).
3. Grant webcam access on `/face-verify`, verify your face, and confirm fullscreen exam entry on `/exam`.
4. Confirm all 10 exam questions load from the backend, the countdown timer ticks down, and submitting displays the graded result.
5. Sign in as an administrator, visit `/admin`, refresh the browser directly on `/admin` (verifies Vercel SPA rewrite), inspect an attempt at `/admin/attempt/<id>`, and test **Flag Abandoned**.

---

## Troubleshooting

| Symptom | Likely Cause | Fix |
| :--- | :--- | :--- |
| **CORS error in browser console** | `CORS_ORIGINS` on Render does not exactly match the Vercel origin (e.g., `http` vs `https` or preview URL mismatch). | Set `CORS_ORIGINS` on Render to the exact origin shown in the browser address bar (no trailing slash). |
| **404 on refreshing `/admin` or `/exam` on Vercel** | Vercel Root Directory was not set to `frontend`, so `frontend/vercel.json` was not picked up. | In Vercel Project Settings → General, set **Root Directory** to `frontend` and redeploy. |
| **Render build or boot runs out of memory (OOM)** | TensorFlow + DeepFace + PyTorch exceed 512 MB RAM on Free/Starter plans. | Upgrade Render Web Service to **Standard (2 GB RAM)**, or change Build Command to `pip install -r requirements-lite.txt` and set `ENABLE_PHONE_DETECTION=false`. |
| **`/ready` returns 503 (`database: down`)** | `DATABASE_URL` missing or pointing to an unreachable host. | Verify `DATABASE_URL` in Render Environment Variables uses the Render PostgreSQL Internal URL. |
| **Camera fails with "Camera Access Required"** | Page served over insecure HTTP, browser blocked camera permission, or another app holds the webcam. | Ensure you are using the HTTPS Vercel URL and allow camera access in browser site settings. |
| **Users get logged out after every Render redeploy** | `JWT_SECRET_KEY` was left unset, causing an ephemeral secret to be generated on boot. | Set a persistent 32+ character `JWT_SECRET_KEY` in Render Environment Variables. |
