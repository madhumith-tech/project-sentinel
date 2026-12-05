# Project Sentinel — Render & Vercel Deployment Guide

## 1. Inspected Architecture & Service Map

| Component | Root Directory | Framework / Runtime | Entry Point | Deployed Service Type |
| :--- | :--- | :--- | :--- | :--- |
| **Sentinel Backend** | `backend` | FastAPI (`0.165.1`) + Uvicorn + SQLAlchemy + Alembic | `app.main:app` ([backend/app/main.py](../backend/app/main.py)) | **Render Web Service** (`sentinel-backend`) |
| **Demo Shop API** | `demo-shop` | FastAPI (`0.165.1`) + Uvicorn + SQLAlchemy + Alembic | `app.main:app` ([demo-shop/app/main.py](../demo-shop/app/main.py)) | **Render Web Service** (`sentinel-demo-shop`) |
| **Operations Frontend** | `frontend` | React 19 + TypeScript + Vite (`8.4.1`) | `src/main.tsx` ([frontend/src/main.tsx](../frontend/src/main.tsx)) | **Render Static Site** (`sentinel-frontend`) and **Vercel** ([vercel.json](../frontend/vercel.json)) |
| **Docker Recovery Executor** | `executor` | FastAPI (`docker` CLI / `/var/run/docker.sock`) | `app.main:app` ([executor/app/main.py](../executor/app/main.py)) | Docker Compose / VM only (no Docker socket on Render managed Web Services) |

### Background Loops & Concurrency Rules
- **WebSockets:** None used. All frontend and inter-service traffic runs over standard HTTP/REST JSON polling.
- **No Separate Background Worker Required:** `MetricCollector`, `InvestigationWorker`, `RecoveryService`, `VerificationWorker`, and `IntelligenceWorker` start automatically inside `sentinel-backend`'s FastAPI `lifespan`, and `FaultEngine` / `F010` traffic loop start inside `sentinel-demo-shop`'s FastAPI `lifespan`. Both services store sliding windows / fault state in process memory and **MUST run with `--workers 1`**.

---

## 2. Exact Render Build & Start Commands

Both `sentinel-backend` and `sentinel-demo-shop` use [requirements.txt](../backend/requirements.txt) (Python `3.12.8`, native wheels via `psycopg[binary]`, zero OS compiler dependencies).

- **Sentinel Backend (`rootDir: backend`):**
  - Build command: `pip install -r requirements.txt`
  - Start command: `alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1`
  - Health check path: `/api/v1/health/live` (readiness with DB check: `/api/v1/health/ready`)
- **Demo Shop (`rootDir: demo-shop`):**
  - Build command: `pip install -r requirements.txt`
  - Start command: `alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1`
  - Health check path: `/api/v1/health/live` (dependency health check: `/api/v1/health`)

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
- `CORS_ORIGIN_REGEX=https://.*\.vercel\.app`
- `CORS_ORIGINS=http://localhost:5173` (append your custom domain comma-separated if not using `*.vercel.app`)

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
