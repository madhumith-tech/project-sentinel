# Reproducible Setup Guide

## 1. Clone and Configure Environment

```powershell
# PowerShell
Copy-Item .env.example .env
```

```bash
# Bash
cp .env.example .env
```

Update `POSTGRES_PASSWORD` and the password inside `DATABASE_URL` in `.env` with a local development password.

## 2. Start the Full Stack with Docker Compose

```bash
docker compose up --build
```

Startup sequence:
1. `sentinel-postgres` starts PostgreSQL 16, runs `database/init/01-init-databases.sh` to ensure empty `sentinel` and `demo_shop` databases exist, and waits for `pg_isready`.
2. `sentinel-backend` starts after PostgreSQL is healthy, runs `alembic upgrade head` (applying `0001_baseline`), and starts Uvicorn on port `8000`.
3. `sentinel-frontend` starts after the backend is healthy and serves the Vite React dashboard on port `5173`.

## 3. Verify Endpoints and Dashboard

- API root: `http://localhost:8000/`
- Liveness: `http://localhost:8000/api/v1/health/live`
- Readiness: `http://localhost:8000/api/v1/health/ready`
- Swagger UI: `http://localhost:8000/docs`
- Dashboard: `http://localhost:5173/`

## 4. Run Automated Tests Locally

### Backend
```bash
cd backend
python -m venv .venv
# Activate .venv, then:
pip install -r requirements.txt
pytest
```
Note: Integration tests in `tests/test_database.py` connect to PostgreSQL using `TEST_DATABASE_URL` or `DATABASE_URL` (pointing to `127.0.0.1:5432` when running outside Docker).

### Frontend
```bash
cd frontend
npm install
npm test
```

## 5. Stop or Reset

- Preserve data: `docker compose down`
- Wipe PostgreSQL volume: `docker compose down -v`
