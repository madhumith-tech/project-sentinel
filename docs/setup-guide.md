# Reproducible Setup Guide

## 1. Configure Environment
```powershell
Copy-Item .env.example .env
```
Set real local passwords for `POSTGRES_PASSWORD` and `DEMO_SHOP_DB_PASSWORD` in `.env`. Keep `ENVIRONMENT=demo` (or `local`) and `FAULT_INJECTION_ENABLED=true` for Failure Lab testing.

## 2. Start the Stack
If upgrading from a Phase 0 volume, recreate the volume once so `01-init-databases.sh` creates the `demo_shop_app` role and `sentinel` permissions:
```bash
docker compose down -v
docker compose up --build
```

Services started:
1. `sentinel-postgres` (`127.0.0.1:5432`)
2. `sentinel-backend` (`127.0.0.1:8000`) — runs `alembic upgrade head` on `sentinel`
3. `sentinel-demo-shop` (`127.0.0.1:8001`) — runs `alembic upgrade head` on `demo_shop` and idempotently seeds 10 products
4. `sentinel-frontend` (`127.0.0.1:5173`)

## 3. Optional Traffic Generator
```bash
docker compose --profile traffic up traffic-generator
```

## 4. Run Automated Tests
- Sentinel backend: `cd backend && .venv\Scripts\python.exe -m pytest -v`
- Demo Shop backend: `cd demo-shop && .venv\Scripts\python.exe -m pytest -v`
- Frontend: `cd frontend && npm test`
