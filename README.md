# Project Sentinel

Project Sentinel is an AI-powered application monitoring, incident investigation, and controlled recovery platform built incrementally as a modular monolith.

- **Phase 0:** Sentinel backend foundation, PostgreSQL 16 setup, Alembic baseline, React operations dashboard, Docker Compose.
- **Phase 1:** Independent **Demo Shop** (`demo-shop/`) with Product & Payment APIs, transactional checkout, isolated `demo_shop_app` DB role, controlled failure-injection engine (`F001`–`F006`), Prometheus `/metrics`, symptom-only `/diagnostics/events`, bounded traffic generator, and extended React UI (`/`, `/shop`, `/failure-lab`).

## Tech Stack

- **Sentinel Backend (`backend/`):** Python 3.12+, FastAPI, Pydantic Settings, SQLAlchemy 2.x, Alembic, Psycopg 3, Uvicorn, Pytest, HTTPX
- **Demo Shop Backend (`demo-shop/`):** Python 3.12+, FastAPI, Pydantic Settings, SQLAlchemy 2.x, Alembic, Psycopg 3, `prometheus_client`, Uvicorn (`--workers 1`), Pytest, HTTPX
- **Frontend (`frontend/`):** React 19, TypeScript, Vite, `react-router-dom`, Fetch API, Vitest, React Testing Library
- **Database & Infrastructure:** PostgreSQL 16 (`postgres:16-alpine`), Docker, Docker Compose, Git

> **Single-Worker Requirement (`demo-shop`):** Demo Shop fault state and diagnostics ring buffer reside in process memory. Always run `demo-shop` with `--workers 1` (`uvicorn app.main:app --workers 1`).

## Prerequisites

- Docker Desktop (or Docker Engine + Docker Compose v2)
- Git
- For local non-Docker development/testing: Python 3.12+, Node.js 22+ / npm

## Environment Setup

1. Copy `.env.example` to `.env`:

   **Linux / macOS / Git Bash:**
   ```bash
   cp .env.example .env
   ```

   **Windows PowerShell:**
   ```powershell
   Copy-Item .env.example .env
   ```

2. Edit `.env` and replace `POSTGRES_PASSWORD` and `DEMO_SHOP_DB_PASSWORD` placeholders. Never commit `.env`.

### Environment Variables

| Variable | Purpose | Default / Example |
|---|---|---|
| `APP_NAME`, `APP_VERSION` | Sentinel service metadata | `Project Sentinel`, `0.1.0` |
| `ENVIRONMENT` | Shared environment (`local`, `demo`, `test`, `development`, `staging`, `production`) | `demo` |
| `LOG_LEVEL` | Structured JSON log level | `INFO` |
| `PORT` | Sentinel backend HTTP port | `8000` |
| `CORS_ORIGINS` | Allowed browser origins | `http://localhost:5173` |
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | PostgreSQL admin credentials & Sentinel DB | `sentinel_user`, *(secret)*, `sentinel` |
| `DEMO_SHOP_APP_NAME`, `DEMO_SHOP_APP_VERSION` | Demo Shop service metadata | `Project Sentinel Demo Shop`, `0.1.0` |
| `DEMO_SHOP_PORT` | Demo Shop HTTP port | `8001` |
| `DEMO_SHOP_DB_NAME`, `DEMO_SHOP_DB_USER`, `DEMO_SHOP_DB_PASSWORD` | Isolated Demo Shop DB & owner role | `demo_shop`, `demo_shop_app`, *(secret)* |
| `FAULT_INJECTION_ENABLED` | Enable fault activation (only in `local`/`demo`/`test`) | `true` |
| `FAULT_MAX_DURATION_SECONDS`, `FAULT_DEFAULT_DURATION_SECONDS` | Fault expiry bounds (seconds) | `600`, `300` |
| `FAULT_MAX_LATENCY_SECONDS` | Maximum injected latency (seconds) | `5.0` |
| `HEALTH_DB_DEGRADED_MS` | DB latency threshold marking Demo Shop `/health` as `degraded` | `1000` |
| `SLOW_REQUEST_THRESHOLD_MS` | Threshold for recording slow HTTP diagnostic events | `1000` |
| `TRAFFIC_RPS`, `TRAFFIC_CHECKOUT_RATIO` | Traffic generator rate (hard-capped at 10 RPS) & checkout mix | `2`, `0.2` |
| `VITE_API_BASE_URL`, `VITE_DEMO_SHOP_API_URL` | Browser-reachable API URLs | `http://localhost:8000`, `http://localhost:8001` |

## Running with Docker Compose

Start PostgreSQL, Sentinel backend, Demo Shop, and Frontend:

```bash
docker compose up --build
```

Optional bounded traffic generator (`traffic` profile, not started by default):

```bash
docker compose --profile traffic up traffic-generator
```

### Local URLs
- **Frontend Dashboard / Shop / Failure Lab:** http://localhost:5173
- **Sentinel Backend API & Docs:** http://localhost:8000 / http://localhost:8000/docs
- **Demo Shop API & Docs:** http://localhost:8001 / http://localhost:8001/docs
- **Demo Shop Prometheus Metrics:** http://localhost:8001/metrics

### Stopping & Resetting

- Stop containers (preserve database volume): `docker compose down`
- Stop containers and wipe PostgreSQL volume (required if DB roles/init scripts change): `docker compose down -v`

## Running Tests

### Sentinel Backend (Phase 0)
```bash
cd backend
.\.venv\Scripts\python.exe -m pytest -v
```

### Demo Shop Backend (Phase 1 — requires running PostgreSQL; uses throwaway `demo_shop_test` DB)
```bash
cd demo-shop
.\.venv\Scripts\python.exe -m pytest -v
```

### Frontend (Phase 0 + Phase 1)
```bash
cd frontend
npm test
```

## Troubleshooting

- **Database role errors after upgrading from Phase 0:** PostgreSQL init scripts only run on an empty volume. Run `docker compose down -v` once, then `docker compose up --build`.
- **Fault activation returns HTTP 403:** Ensure `FAULT_INJECTION_ENABLED=true` and `ENVIRONMENT` is `local`, `demo`, or `test` (never `production`).
- **CORS errors in browser:** Ensure `CORS_ORIGINS` includes `http://localhost:5173`, and `VITE_API_BASE_URL` / `VITE_DEMO_SHOP_API_URL` use `localhost` (not Docker service names).
