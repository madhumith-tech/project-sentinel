# Project Sentinel

Project Sentinel is a modular-monolith operations platform demonstrating end-to-end **monitoring, threshold detection, symptom-only investigation, human-approved controlled recovery, independent post-recovery verification, and advisory incident learning** against a companion **Demo Shop** workload.

---

## Problem Statement

Automated monitoring often stops at alerting, leaving engineers with noisy dashboards, or couples remediation naively to AI/container restarts that report success even when the application remains broken. Project Sentinel enforces four strict invariants:

1. **`NULL` means unknown, never zero:** Missing telemetry or idle traffic never fabricates `0ms` latency or `0%` errors.
2. **Evidence is symptom-only & advisory:** Investigations strip internal failure-injection clues and label local fallback explicitly as **not AI**.
3. **Execution requires human authorization & deterministic policy:** No arbitrary shell commands, no AI-generated Docker calls, and no recovery against databases or Sentinel's own services.
4. **Execution != Verified Recovery:** Container start/restart success never marks an incident `RESOLVED` until independent verification checks pass continuously (`VERIFIED`) alongside Phase 2 detection clearance.

---

## Architecture Overview

| Service | Container | Purpose & Isolation Boundary |
| :--- | :--- | :--- |
| **PostgreSQL 16** | `sentinel-postgres` | Hosts isolated `sentinel` and `demo_shop` databases (`demo_shop_app` role isolated). |
| **Sentinel Backend** | `sentinel-backend` | Single-worker FastAPI service (`:8000`) running `MetricCollector`, rule + Z-score anomaly detector (`D001`–`D007`), `InvestigationWorker` (Adaption/Gemini/Local fallback), `RecoveryService` (`DEACTIVATE_FAULT`, Mode 1 Approval & Mode 2 LOW-risk Autonomous), `VerificationWorker`, and `IntelligenceWorker`. **No Docker socket.** |
| **Demo Shop** | `sentinel-demo-shop` | Independent FastAPI e-commerce app (`:8001`) with `product-api`, `payment-api`, inventory/order history APIs, PostgreSQL inventory locking, `/api/v1/telemetry/live` (`/proc` CPU/mem + DB pool + p95/p99), Prometheus `/metrics`, and Fault Lab (`F001`–`F011`). |
| **Recovery Executor** | `sentinel-recovery-executor` | Internal-only Docker executor (`:8090`, **no published host port**). Requires `X-Executor-Secret`; allows only `RESTART_SERVICE` and `START_SERVICE` on allowlisted `demo-shop`. |
| **Operations Frontend** | `sentinel-frontend` | React 19 + TypeScript + Vite console (`:5173`) with Overview (`/`), Metrics (`/metrics`), Incidents (`/incidents` + 11-stage Live Incident Journey), Intelligence (`/intelligence`), Storefront (`/shop`), Failure Lab (`/failure-lab`), and Run Full Demo (`/demo`). |
| **Traffic Generator** *(opt.)* | `sentinel-traffic-generator` | Profile `traffic` bounded synthetic HTTP load generator against `demo-shop`. |

> **Single-Worker Requirement:** Both `backend` and `demo-shop` MUST run with `--workers 1`. Sentinel keeps its sliding metric rate window in memory; Demo Shop keeps fault state and ring-buffered diagnostic events in memory.

---

## Closed-Loop Workflow

```
Traffic/Faults -> Collector (5s) -> Rule Engine (D001-D006) -> Incident OPEN
    -> Investigation (Adaption AI or local_fallback) -> Deterministic Plan (VALIDATED)
    -> Human Approval (X-Operator-Token + UI/CLI confirm) -> Recovery Execution
    -> Independent Verification (CONTAINER_RUNNING + HEALTH + RULE_CLEAR + NO_RELATED)
    -> VERIFIED -> Incident RESOLVED -> Similarity, Effectiveness & Drift Insights
```

---

## Setup (Windows PowerShell & Docker Compose)

### 1. Prerequisites
- Docker Desktop (with Compose v2)
- Python 3.12+ (for local tests / CLI demo scripts)
- Node.js 20+ / npm (for local frontend builds / Vitest)

### 2. Environment Setup
```powershell
Copy-Item .env.example .env
```
Edit `.env` to set local passwords and tokens (`POSTGRES_PASSWORD`, `DEMO_SHOP_DB_PASSWORD`, `RECOVERY_OPERATOR_TOKEN`, `RECOVERY_EXECUTOR_SHARED_SECRET`). To test live Adaption AI instead of `local_fallback`, set `ADAPTION_AI_ENABLED=true`, `ADAPTION_API_KEY`, and `ADAPTION_AI_MODEL`. See [.env.example](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/.env.example) for all variables.

### 3. Start Stack
```powershell
docker compose up --build -d
docker compose ps
docker compose exec backend alembic current
```
Optional continuous background load (needed for HTTP latency/error early-warning baselines):
```powershell
docker compose --profile traffic up -d traffic-generator
```

- **Frontend:** `http://localhost:5173`
- **Sentinel API & Swagger:** `http://localhost:8000/docs`
- **Demo Shop API & Swagger:** `http://localhost:8001/docs`
- **Render + Vercel Cloud Deployment:** See [docs/render-deployment.md](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/docs/render-deployment.md) and [render.yaml](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/render.yaml).

Stop without deleting database volumes: `docker compose down`.

---

## Verification, Demo & Evaluation Commands

### Unit & Component Suites
```powershell
cd backend; .\.venv\Scripts\python.exe -m pytest -v
cd ..\demo-shop; .\.venv\Scripts\python.exe -m pytest -v
docker run --rm -v "${PWD}/executor/tests:/app/tests:ro" sentinal-recovery-executor pytest -v
cd ..\frontend; npm run build; npm test
```

### Live Closed-Loop Demo (`scripts/demo_sentinel.py`)
```powershell
# Happy path (requires interactive typing 'approve' + X-Operator-Token):
backend\.venv\Scripts\python.exe scripts\demo_sentinel.py

# Post-recovery failure proof (stops Demo Shop after execution; verifies FAILED verdict):
backend\.venv\Scripts\python.exe scripts\demo_sentinel.py --failure
```
See [docs/final-demo-guide.md](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/docs/final-demo-guide.md) for the presenter script and failure-recovery table.

### Bounded Performance & Regression E2E Scripts
```powershell
backend\.venv\Scripts\python.exe scripts\evaluate_performance.py
backend\.venv\Scripts\python.exe scripts\adaption_smoke_test.py
backend\.venv\Scripts\python.exe scripts\e2e_detection.py --baseline-seconds 180
backend\.venv\Scripts\python.exe scripts\e2e_investigation.py
backend\.venv\Scripts\python.exe scripts\e2e_recovery.py
backend\.venv\Scripts\python.exe scripts\e2e_verification.py
backend\.venv\Scripts\python.exe scripts\e2e_intelligence.py
```

---

## Safety Guardrails & Known Limitations

- **Safety:** Fail-closed operator token (`X-Operator-Token`) & executor shared secret (`X-Executor-Secret`), hardcoded allowlist (`demo-shop` only), forbidden target list (`postgres`, `backend`, `frontend`, `recovery-executor`), non-wildcard CORS, sanitized 24 KB evidence payloads, and human-in-the-loop approval expiry (`600s`).
- **Limitations:**
  - Single-host, `--workers 1` local Docker Compose scope (not production multi-node HA).
  - Live Adaption AI investigation is **unverified** when `ADAPTION_API_KEY` is unset (`local_fallback` is used and labelled clearly as **not AI**).
  - Without `traffic-generator` running continuously, statistical early warnings report `insufficient data` for request-derived HTTP metrics (`>= 6` non-NULL samples required per recent/baseline window).
  - Raw `metric_samples` retention is `6h`.

---

## Documentation Index

- [docs/final-demo-guide.md](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/docs/final-demo-guide.md) — 5–7 minute live demo walkthrough & recovery table
- [docs/evaluation-and-security.md](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/docs/evaluation-and-security.md) — Performance measurements, security audit, AI status & limitations
- [docs/architecture.md](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/docs/architecture.md) · [docs/api-contracts.md](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/docs/api-contracts.md) · [docs/setup-guide.md](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/docs/setup-guide.md)
- [docs/monitoring-guide.md](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/docs/monitoring-guide.md) · [docs/detection-rules.md](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/docs/detection-rules.md) · [docs/failure-injection-guide.md](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/docs/failure-injection-guide.md)
- [docs/ai-investigation.md](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/docs/ai-investigation.md) · [docs/autonomous-recovery.md](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/docs/autonomous-recovery.md) · [docs/recovery-verification.md](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/docs/recovery-verification.md) · [docs/incident-intelligence.md](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/docs/incident-intelligence.md)
- [docs/development-progress.md](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/docs/development-progress.md)
