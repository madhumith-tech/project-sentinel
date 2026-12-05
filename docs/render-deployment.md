# Project Sentinel — Render & Vercel Deployment Guide

## 1. Inspected Architecture & Service Map

| Component | Root / Context | Runtime / Build | Entry Point / Migrations | Render Service Type |
| :--- | :--- | :--- | :--- | :--- |
| **Sentinel Backend** | `backend` | `runtime: docker` ([backend/Dockerfile](../backend/Dockerfile)) | `uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1`; `preDeployCommand: alembic upgrade head` | **Render Web Service** (`sentinel-backend`, `starter`) |
| **Demo Shop API** | `demo-shop` | `runtime: docker` ([demo-shop/Dockerfile](../demo-shop/Dockerfile)) | `uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8001} --workers 1`; `preDeployCommand: alembic upgrade head` | **Render Web Service** (`sentinel-demo-shop`, `starter`) |
| **Operations Frontend** | `frontend` | `runtime: static` (`npm ci && npm run build`) | Publish `dist` + SPA rewrite `/* -> /index.html` | **Render Static Site** (`sentinel-frontend`) & **Vercel** ([vercel.json](../frontend/vercel.json)) |
| **Docker Recovery Executor** | `executor` | Docker Engine API (`/var/run/docker.sock`) | Incompatible with Render managed containers (not deployed on Render) | Docker Compose / VM only |

### Background Loops & Concurrency Rules
- **WebSockets:** None used. All frontend and inter-service traffic runs over standard HTTP/REST JSON polling.
- **No Separate Background Worker Required:** `MetricCollector`, `InvestigationWorker`, `RecoveryService`, `VerificationWorker`, and `IntelligenceWorker` start automatically inside `sentinel-backend`'s FastAPI `lifespan`, and `FaultEngine` / `F010` traffic loop start inside `sentinel-demo-shop`'s FastAPI `lifespan`. Both services store sliding windows / fault state in process memory and **MUST run with `--workers 1`**.

---

## 2. Docker & Static Blueprint Configuration

Both `sentinel-backend` and `sentinel-demo-shop` deploy via `runtime: docker` using their existing [backend/Dockerfile](../backend/Dockerfile) and [demo-shop/Dockerfile](../demo-shop/Dockerfile):

- Both Dockerfiles bind `0.0.0.0` using Render's injected `$PORT` with `--workers 1` (required for in-memory collector windows and fault state).
- Both services run `preDeployCommand: alembic upgrade head` prior to serving traffic.
- `sentinel-backend` reaches `sentinel-demo-shop` over Render internal private networking via `fromService` `property: hostport` (`DEMO_SHOP_BASE_URL`).
- Both PostgreSQL instances (`sentinel-postgres`, `demo-shop-postgres`) run on `plan: basic-256mb` with persistent storage (`diskSizeGB: 1`).

---

## 3. PostgreSQL Databases & Environment Variables

[render.yaml](../render.yaml) provisions **two isolated PostgreSQL databases** (`sentinel-postgres` and `demo-shop-postgres`) so each Alembic migration chain maintains its own `alembic_version` table without schema collision.

- `sentinel-backend` binds `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` from `sentinel-postgres` (plus `RENDER=true` auto-normalizes `postgres://` or `postgresql://` `DATABASE_URL` to `postgresql+psycopg://` if manually configured).
- `sentinel-demo-shop` binds `DEMO_SHOP_DB_HOST`, `DEMO_SHOP_DB_PORT`, `DEMO_SHOP_DB_NAME`, `DEMO_SHOP_DB_USER`, `DEMO_SHOP_DB_PASSWORD` from `demo-shop-postgres`.
- **Secrets Safety:** `RECOVERY_OPERATOR_TOKEN` and `RECOVERY_EXECUTOR_SHARED_SECRET` use `generateValue: true` in `render.yaml`. Optional AI keys (`ADAPTION_API_KEY`, `GEMINI_API_KEY`) use `sync: false` so secrets are never stored in GitHub.
- **Note on Failure Lab in Demo Environment:** `ENVIRONMENT=demo` and `FAULT_INJECTION_ENABLED=true` are set in `render.yaml` so Failure Lab endpoints (`F001`–`F011`) and Demo Mode function on Render while preserving the `ENVIRONMENT=production` safety block (`403 Forbidden`).

---

## 4. Connecting Vercel Frontend to Render Backends

In [render.yaml](../render.yaml), both `sentinel-backend` and `sentinel-demo-shop` set:
- `CORS_ORIGIN_REGEX=https://.*(\.vercel\.app|\.onrender\.com)`
- `CORS_ORIGINS=http://localhost:5173,https://project-sentinel-beyd.vercel.app` (append any custom domain comma-separated if needed)

In your **Vercel Project Settings -> Environment Variables** (`Production` and `Preview`), set:
```text
VITE_API_BASE_URL=https://<your-sentinel-backend>.onrender.com
VITE_DEMO_SHOP_API_URL=https://<your-sentinel-demo-shop>.onrender.com
```
Trigger a Vercel redeploy after updating `VITE_*` variables (Vite bakes `import.meta.env.VITE_*` into the bundle at build time).

---

## 5. Render CLI Installation & Blueprint Deployment

### Install Render CLI (Windows PowerShell)
```powershell
# Using npm / Homebrew / direct release binary:
winget install Render.RenderCLI
# Or see official releases: https://github.com/render-oss/cli/releases
```

### Authenticate & Deploy
1. Push this repository (including `render.yaml`) to GitHub (`origin main`).
2. Authenticate Render CLI (opens browser OAuth):
   ```powershell
   render login
   ```
3. Or deploy via **Render Blueprint Dashboard** directly from GitHub:
   `https://dashboard.render.com/blueprint/new?repo=https://github.com/madhumith-tech/project-sentinel`

---

## 6. Post-Deployment Live Verification Checklist

Once both Render services show **Live** (replace `<BACKEND_URL>` and `<DEMO_SHOP_URL>`):

```powershell
# 1. Backend & DB Health
Invoke-RestMethod "<BACKEND_URL>/api/v1/health/live"
Invoke-RestMethod "<BACKEND_URL>/api/v1/health/ready"

# 2. Demo Shop Product, Checkout, Failure Lab & Telemetry APIs
Invoke-RestMethod "<DEMO_SHOP_URL>/api/v1/health"
Invoke-RestMethod "<DEMO_SHOP_URL>/api/v1/products"
Invoke-RestMethod "<DEMO_SHOP_URL>/api/v1/faults"
Invoke-RestMethod "<DEMO_SHOP_URL>/api/v1/telemetry/live"

# 3. AI Provider & Controlled Recovery Status
Invoke-RestMethod "<BACKEND_URL>/api/v1/ai/status"
Invoke-RestMethod "<BACKEND_URL>/api/v1/recovery/status"
```

> **Render Free Tier Note:** Free Render Web Services spin down after 15 minutes of inactivity (~50s cold wake-up), and free PostgreSQL instances expire after 30 days. Upgrade the plans in `render.yaml` (`plan: starter`) for continuous always-on monitoring.
