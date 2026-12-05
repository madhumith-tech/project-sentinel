# Architecture — Project Sentinel

## Architectural Style
Project Sentinel is built as a **modular monolith** backed by PostgreSQL, paired with a single-page React TypeScript operations console. No microservices or message brokers are introduced.

## Phase 0 Component Overview

```
+---------------------------+          HTTP / JSON          +---------------------------------+
|   React Operations UI     | ----------------------------> |        FastAPI Backend          |
|  (Vite, port 5173)        |   GET /, /live, /ready        |  (Uvicorn, port 8000 / $PORT)   |
+---------------------------+                               +---------------------------------+
                                                              |  SQLAlchemy 2.x + Psycopg 3
                                                              |  Alembic (0001_baseline)
                                                              v
                                                            +---------------------------------+
                                                            |       PostgreSQL 16             |
                                                            |  - sentinel   (Sentinel data)   |
                                                            |  - demo_shop  (Phase 1 reserve) |
                                                            +---------------------------------+
```

### Backend (`backend/app/`)
- `core/config.py`: Centralised Pydantic Settings validation (fail-fast at startup) and structured JSON logging configuration.
- `core/database.py`: SQLAlchemy `Engine` with `pool_pre_ping=True`, bounded pool size, short `connect_timeout`, `DeclarativeBase`, session dependency (`get_db`), and `check_database_health` (`SELECT 1` with millisecond timing).
- `api/health.py`: Liveness (`GET /api/v1/health/live`) and database-backed readiness (`GET /api/v1/health/ready`) endpoints.
- `models/`, `schemas/`, `services/`: Modular package boundaries ready for future domain modules without refactoring core wiring.
- `main.py`: FastAPI application factory with `lifespan` engine initialization/disposal, CORS middleware, and global JSON exception handlers (never leaking stack traces).

### Database (`database/init/`)
- Single PostgreSQL 16 container backed by a persistent named volume (`sentinel_postgres_data`) bound only to `127.0.0.1:5432`.
- `01-init-databases.sh` creates two empty databases (`sentinel` and `demo_shop`) using environment variables.

### Frontend (`frontend/src/`)
- Single-page React dashboard (no client-side router) polling the backend health endpoints via `VITE_API_BASE_URL` (host-reachable URL).
- Distinguishes between **backend unreachable** (database state reported as `unknown`) and **backend live + database unavailable** (HTTP 503 from `/ready`).

## How Later Phases Plug In

- **Phase 1 (Demo Shop & Failure Injection):** Demo Shop services connect to the pre-created `demo_shop` database; failure-injection controls attach via dedicated `api/` and `services/` modules.
- **Phase 2 (Monitoring & Anomaly Detection):** In-app middleware/trackers record endpoint latencies into `sentinel` tables (added via Alembic migrations) and evaluate thresholds.
- **Phase 3 (Incident Engine):** Models in `app/models/`, schemas in `app/schemas/`, and routes in `app/api/` persist incidents and collected evidence in the `sentinel` database.
- **Phase 4 (Adaption AI):** A service module in `app/services/` consumes incident evidence and returns structured investigation findings.
- **Phase 5 (Controlled Recovery & Verification):** A fixed action registry in `app/services/` executes only approved, parameterized actions after human approval, reusing health/latency probes for independent verification.
- **Phase 6 (Operations Dashboard):** New sections/cards extend `DashboardPage.tsx` using the existing `services/` and `types/` layers.
- **Phase 7 (Cloud Run):** `backend/Dockerfile` already runs as a non-root user and listens on `$PORT` without Docker Compose assumptions.
