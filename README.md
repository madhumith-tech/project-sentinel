# Project Sentinel

Project Sentinel is an AI-powered application monitoring, incident investigation, and controlled recovery platform built incrementally as a modular monolith.

- **Phase 0:** Sentinel backend foundation, PostgreSQL 16 setup, Alembic baseline, React dashboard, Docker Compose.
- **Phase 1:** Independent **Demo Shop** (`demo-shop/`) with Product & Payment APIs, transactional checkout, isolated `demo_shop_app` DB role, controlled failure injection (`F001`–`F006`), Prometheus `/metrics`, `/diagnostics/events`, traffic generator, and `/shop` + `/failure-lab`.
- **Phase 2:** In-app async monitoring collector, `metric_samples` history & retention, threshold detection engine (`D001`–`D006`), incident lifecycle (`incidents`, `incident_events`, `incident_evidence`), `/api/v1/monitoring/*` & `/api/v1/incidents/*` APIs, and Overview / Metrics / Incidents React views.
- **Phase 3:** Read-only AI incident investigation (`investigations`, `investigation_evidence`), bounded `<= 24 KB` symptom-only evidence collection with fault-leakage stripping, Adaption AI integration + deterministic `local_fallback`, `/api/v1/investigations*` & `/api/v1/ai/status`, and Incident Detail AI report viewer.
- **Phase 4:** Controlled recovery (`recovery_plans`, `recovery_approvals`, `recovery_executions`), deterministic planner & policy engine (`RESTART_SERVICE`, `START_SERVICE`, `NO_SAFE_ACTION`), isolated Docker `recovery-executor` service (`executor/`), human approval with `X-Operator-Token`, `/api/v1/recovery*` APIs, and Controlled Recovery UI panel on Incident Detail.
- **Phase 5:** Automated post-recovery verification (`recovery_verifications`, `verification_observations`), 4-check streak evaluator + Phase 2 incident resolution gate, timeout verdicts (`VERIFIED`, `FAILED`, `INCONCLUSIVE`, `TIMED_OUT`), restart-safe resumption, retry endpoint, and `RecoveryVerificationPanel` UI.
- **Phase 6:** Advisory incident learning & statistical early warnings (`operational_insights`), explainable similarity & recurrence detection, recovery effectiveness (execution vs verification rates separately), service risk summaries, `IntelligencePage` (`/intelligence`), and `SimilarIncidentsPanel`.

> **Single-Worker Requirement:** Both `backend` and `demo-shop` must run with `--workers 1` (`uvicorn app.main:app --workers 1`). Sentinel keeps its sliding cumulative metric window and collector status in process memory; Demo Shop keeps fault state and diagnostic events in process memory.

## Tech Stack

- **Sentinel Backend (`backend/`):** Python 3.12+, FastAPI, Pydantic Settings, SQLAlchemy 2.x, Alembic, Psycopg 3, `prometheus_client`, `httpx`, Uvicorn (`--workers 1`), Pytest
- **Demo Shop Backend (`demo-shop/`):** Python 3.12+, FastAPI, Pydantic Settings, SQLAlchemy 2.x, Alembic, Psycopg 3, `prometheus_client`, Uvicorn (`--workers 1`), Pytest, HTTPX
- **Frontend (`frontend/`):** React 19, TypeScript, Vite, `react-router-dom`, `@tanstack/react-query`, `recharts`, Fetch API, Vitest, React Testing Library
- **Database & Infrastructure:** PostgreSQL 16 (`postgres:16-alpine`), Docker, Docker Compose, Git

## Key Environment Variables (`.env.example`)

See [.env.example](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/.env.example) for all variables, including Phase 2 settings:
- `MONITORING_ENABLED` (`true`), `DEMO_SHOP_BASE_URL` (`http://demo-shop:8001`), `MONITORING_INTERVAL_SECONDS` (`5`), `MONITORING_REQUEST_TIMEOUT_SECONDS` (`3`)
- `RATE_WINDOW_SECONDS` (`30`), `RATE_MIN_REQUESTS` (`5`), `METRIC_RETENTION_HOURS` (`6`), `METRIC_CLEANUP_INTERVAL_SECONDS` (`600`)
- `DETECTION_MIN_SAMPLES` (`3`), `DETECTION_SUSTAIN_SECONDS` (`15`), `DETECTION_UNAVAILABLE_SUSTAIN_SECONDS` (`10`), `RECOVERY_CONFIRM_SECONDS` (`30`)
- `DETECTION_ERROR_RATE_THRESHOLD` (`0.20`), `DETECTION_LATENCY_P95_THRESHOLD_SECONDS` (`1.0`), `DETECTION_DB_LATENCY_THRESHOLD_SECONDS` (`0.5`), `DIAGNOSTIC_EVENTS_EVIDENCE_LIMIT` (`50`)
- `VITE_REFRESH_INTERVAL_MS` (`5000`)
- Phase 3 AI Investigation settings (`ADAPTION_AI_ENABLED`, `ADAPTION_API_KEY`, `ADAPTION_AI_BASE_URL`, `ADAPTION_AI_MODEL`, `AI_REQUEST_TIMEOUT_SECONDS`, `AI_MAX_RETRIES`, `AI_AUTO_INVESTIGATE`, `AI_AUTO_INVESTIGATE_DELAY_SECONDS`) — see [docs/ai-investigation.md](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/docs/ai-investigation.md).
- Phase 4 Controlled Recovery settings (`RECOVERY_OPERATOR_TOKEN`, `RECOVERY_EXECUTOR_URL`, `RECOVERY_EXECUTOR_SHARED_SECRET`, `RECOVERY_REQUEST_TIMEOUT_SECONDS`, `RECOVERY_APPROVAL_TTL_SECONDS`) — see [docs/autonomous-recovery.md](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/docs/autonomous-recovery.md).
- Phase 5 Recovery Verification settings (`RECOVERY_VERIFICATION_ENABLED`, `RECOVERY_VERIFICATION_INTERVAL_SECONDS`, `RECOVERY_VERIFICATION_REQUIRED_PASSES`, `RECOVERY_VERIFICATION_TIMEOUT_SECONDS`, `RECOVERY_VERIFICATION_MAX_RUNS`) — see [docs/recovery-verification.md](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/docs/recovery-verification.md).
- Phase 6 Incident Intelligence settings (`INTELLIGENCE_ENABLED`, `INTELLIGENCE_REFRESH_INTERVAL_SECONDS`, `INTELLIGENCE_RECURRENCE_WINDOW_HOURS`, `INTELLIGENCE_WARNING_MIN_SAMPLES`, `INTELLIGENCE_WARNING_RECENT_MINUTES`, `INTELLIGENCE_WARNING_BASELINE_MINUTES`, `INTELLIGENCE_SERVICE_HIGH_RISK_INCIDENTS`, `INTELLIGENCE_SERVICE_MODERATE_RISK_INCIDENTS`) — see [docs/incident-intelligence.md](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/docs/incident-intelligence.md).

## Running with Docker Compose

```bash
Copy-Item .env.example .env   # PowerShell (or cp .env.example .env in Bash)
docker compose up --build
docker compose --profile traffic up -d traffic-generator
```

- **Frontend:** `http://localhost:5173` (`/`, `/metrics`, `/incidents`, `/shop`, `/failure-lab`)
- **Sentinel API & Docs:** `http://localhost:8000` / `http://localhost:8000/docs`
- **Demo Shop API & Docs:** `http://localhost:8001` / `http://localhost:8001/docs`

Stop: `docker compose down` (or `docker compose down -v` to wipe database volumes).

## Running Tests & E2E Verification

- Sentinel backend: `cd backend && .\.venv\Scripts\python.exe -m pytest -v`
- Demo Shop backend: `cd demo-shop && .\.venv\Scripts\python.exe -m pytest -v`
- Frontend: `cd frontend && npm test`
- E2E detection verification: `backend\.venv\Scripts\python.exe scripts\e2e_detection.py --baseline-seconds 180`
- E2E AI investigation verification: `backend\.venv\Scripts\python.exe scripts\e2e_investigation.py`
- E2E controlled recovery verification: `backend\.venv\Scripts\python.exe scripts\e2e_recovery.py`
- E2E recovery verification (closed-loop A–D): `backend\.venv\Scripts\python.exe scripts\e2e_verification.py`
- E2E incident intelligence verification: `backend\.venv\Scripts\python.exe scripts\e2e_intelligence.py`
- Adaption AI smoke test: `backend\.venv\Scripts\python.exe scripts\adaption_smoke_test.py`

See [docs/monitoring-guide.md](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/docs/monitoring-guide.md), [docs/detection-rules.md](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/docs/detection-rules.md), [docs/ai-investigation.md](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/docs/ai-investigation.md), [docs/autonomous-recovery.md](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/docs/autonomous-recovery.md), [docs/recovery-verification.md](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/docs/recovery-verification.md), and [docs/incident-intelligence.md](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/docs/incident-intelligence.md) for details and limits.
