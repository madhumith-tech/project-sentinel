# Architecture — Project Sentinel

## Logical Independence & Monitoring Pipeline

Sentinel (`backend/`) and Demo Shop (`demo-shop/`) are strictly independent FastAPI services sharing one PostgreSQL 16 instance with isolated databases and roles (`sentinel_user` on `sentinel`; `demo_shop_app` on `demo_shop`).

```
Demo Shop (port 8001, --workers 1)
  ├── GET /api/v1/health
  ├── GET /metrics
  └── GET /api/v1/diagnostics/events
         │  (HTTP only — Sentinel NEVER calls /api/v1/faults*)
         ▼
Sentinel Backend (port 8000, --workers 1)
  ├── MetricCollector (5s async loop, 30s rate window, 6h retention)
  ├── Detection Engine (D001–D006 pure rules over metric_samples)
  ├── Incident Manager (incidents, incident_events, incident_evidence in DB: sentinel)
  ├── InvestigationWorker (async AI queue, 20s delay, 24 KB sanitised evidence, Adaption AI / local_fallback)
  ├── Controlled Recovery (deterministic planner, policy engine, single-use approvals, audit history)
  ├── VerificationWorker (async post-recovery 4-check streak evaluator + Phase 2 resolution gate)
  └── REST APIs (/api/v1/monitoring/*, /api/v1/incidents/*, /api/v1/investigations*, /api/v1/ai/status, /api/v1/recovery*, /api/v1/recovery-executions/*)
         │  (HTTP + X-Executor-Secret, internal sentinel_network only)
         ├──► Recovery Executor (`executor/`, port 8090 internal-only, Docker SDK, allowlisted `demo-shop` only)
         │
         ▼
React Operations UI (port 5173)
  ├── /              Overview (Sentinel + Demo Shop + Incidents + Latest Metrics)
  ├── /metrics       Recharts time-series + /monitoring/config thresholds
  ├── /incidents     Filterable, paginated incident table
  ├── /incidents/:id Detail, timeline, evidence, AI Investigation, Controlled Recovery & Verification panels, Acknowledge action
  ├── /shop          Demo Shop storefront
  └── /failure-lab   Controlled Failure Lab
```

- **Why single worker (`--workers 1`) for Sentinel:** `MetricCollector` keeps its sliding cumulative snapshot `deque` and live `CollectorStatus` in process memory. Multiple workers would duplicate collection loops and split snapshot windows across processes.
- **Fault blindness:** Sentinel never imports `demo-shop` code, never connects to `demo_shop`, and never requests `/api/v1/faults*`.
- **Restart-safe detection:** Rules `D001`–`D006` evaluate purely from stored `metric_samples` rows in PostgreSQL.
