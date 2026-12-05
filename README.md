# Project Sentinel

Project Sentinel is an AI-powered application monitoring, incident investigation, and controlled recovery platform built as an incremental modular monolith. **Phase 0** establishes the runnable backend, frontend, PostgreSQL database, Docker Compose stack, automated tests, and documentation foundation.

## Tech Stack

- **Backend:** Python 3.12+, FastAPI, Pydantic Settings, SQLAlchemy 2.x, Alembic, Psycopg 3 (`postgresql+psycopg://`), Uvicorn, Pytest, HTTPX
- **Frontend:** React 19, TypeScript, Vite, Fetch API, Vitest, React Testing Library
- **Database:** PostgreSQL 16 (official Docker image)
- **Infrastructure:** Docker, Docker Compose, Git

## Prerequisites

- Docker Desktop (or Docker Engine + Docker Compose v2)
- Git
- For local non-Docker development & testing:
  - Python 3.12+
  - Node.js 22+ / npm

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

2. Edit `.env` and replace the placeholder `POSTGRES_PASSWORD` (and matching password in `DATABASE_URL`) with your local password. Never commit `.env`.

### Key Environment Variables

| Variable | Purpose | Default / Example |
|---|---|---|
| `APP_NAME` | Service display name | `Project Sentinel` |
| `APP_VERSION` | Semantic version exposed by API | `0.1.0` |
| `ENVIRONMENT` | `development`, `staging`, `production`, or `test` | `development` |
| `LOG_LEVEL` | `DEBUG`, `INFO`, `WARNING`, `ERROR`, or `CRITICAL` | `INFO` |
| `PORT` | Backend HTTP port (honoured by Cloud Run & Docker) | `8000` |
| `CORS_ORIGINS` | Allowed browser origins (JSON array or comma-separated) | `["http://localhost:5173"]` |
| `POSTGRES_USER` | PostgreSQL superuser | `sentinel_user` |
| `POSTGRES_PASSWORD` | PostgreSQL password | *(set in `.env`)* |
| `POSTGRES_DB` | Primary PostgreSQL database | `sentinel` |
| `SENTINEL_DB_NAME` | Sentinel platform database created at init | `sentinel` |
| `DEMO_SHOP_DB_NAME` | Empty database reserved for Phase 1 Demo Shop | `demo_shop` |
| `DATABASE_URL` | SQLAlchemy URL (`postgresql+psycopg://...`) | `postgresql+psycopg://...@postgres:5432/sentinel` |
| `VITE_API_BASE_URL` | Host-reachable backend URL for the browser | `http://localhost:8000` |

## Running with Docker Compose

Start all services (PostgreSQL, FastAPI backend with Alembic baseline migration, Vite React dashboard):

```bash
docker compose up --build
```

Service URLs:
- **Frontend Dashboard:** http://localhost:5173
- **Backend API:** http://localhost:8000
- **Interactive API Docs (Swagger):** http://localhost:8000/docs

### Stopping & Resetting

- Stop containers while preserving PostgreSQL data:
  ```bash
  docker compose down
  ```
- Stop containers **and** delete the PostgreSQL volume (wipes all databases):
  ```bash
  docker compose down -v
  ```

## Local Development (Without Docker for App Processes)

1. Start only PostgreSQL via Docker (or use a local PostgreSQL 16+ instance):
   ```bash
   docker compose up -d postgres
   ```
2. In `.env`, point `DATABASE_URL` (or `POSTGRES_HOST`) to `127.0.0.1:5432`.
3. **Backend:**
   ```bash
   cd backend
   python -m venv .venv
   # Windows PowerShell: .venv\Scripts\Activate.ps1
   # Linux/macOS: source .venv/bin/activate
   pip install -r requirements.txt
   alembic upgrade head
   uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
   ```
4. **Frontend:**
   ```bash
   cd frontend
   npm install
   npm run dev
   ```

## Running Tests

### Backend Tests (Pytest)
- Unit tests (no live database required):
  ```bash
  cd backend
  pytest -m "not integration"
  ```
- All tests including PostgreSQL integration tests (requires running PostgreSQL and `TEST_DATABASE_URL` or `.env` pointing to `127.0.0.1:5432`):
  ```bash
  cd backend
  pytest
  ```

### Frontend Tests (Vitest + React Testing Library)
```bash
cd frontend
npm test
```

## Troubleshooting

- **Port conflicts (`5432`, `8000`, or `5173` already in use):** Stop local PostgreSQL, Vite, or backend services occupying those ports, or update `POSTGRES_PORT` / `PORT` in `.env`.
- **Docker daemon not running:** Start Docker Desktop and wait for the engine to report ready (`docker info`).
- **CORS errors in browser:** Ensure `CORS_ORIGINS` in `.env` includes `http://localhost:5173` and `VITE_API_BASE_URL` uses `http://localhost:8000` (not the Docker service name `backend`).
- **Database not ready:** Check `docker compose ps` and `docker compose logs postgres`. The backend runs `alembic upgrade head` only after PostgreSQL passes `pg_isready`. If you changed credentials after volume creation, run `docker compose down -v` and `docker compose up --build`.
