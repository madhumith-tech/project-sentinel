# Reproducible Setup Guide

## 1. Configure Environment
```powershell
Copy-Item .env.example .env
```
Set real local passwords for `POSTGRES_PASSWORD` and `DEMO_SHOP_DB_PASSWORD` in `.env`.

## 2. Start the Stack
```bash
docker compose up --build
```
Optional traffic generator:
```bash
docker compose --profile traffic up -d traffic-generator
```

Services:
1. `sentinel-postgres` (`127.0.0.1:5432`)
2. `sentinel-backend` (`127.0.0.1:8000`, runs `alembic upgrade head` through `0002_monitoring_and_incidents` + single-worker collector)
3. `sentinel-demo-shop` (`127.0.0.1:8001`, runs `alembic upgrade head` on `demo_shop` + single-worker fault engine)
4. `sentinel-frontend` (`127.0.0.1:5173`)

## 3. Run Automated Tests
- Sentinel backend: `cd backend && .venv\Scripts\python.exe -m pytest -v`
- Demo Shop backend: `cd demo-shop && .venv\Scripts\python.exe -m pytest -v`
- Frontend: `cd frontend && npm test`

## 4. Run End-to-End Detection Verification
```bash
docker compose --profile traffic up -d traffic-generator
backend\.venv\Scripts\python.exe scripts\e2e_detection.py --baseline-seconds 180
```
