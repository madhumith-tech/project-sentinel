# Development Progress — Project Sentinel

## Completed

### Phase 0: Foundation (Complete)
- Sentinel FastAPI backend, PostgreSQL 16 setup, Alembic baseline (`0001_baseline`), dark ops React dashboard, Docker Compose, Pytest + Vitest suites.

### Phase 1: Demo Shop & Controlled Failure Injection (Complete)
- Independent Demo Shop FastAPI service (`demo-shop/`) with `--workers 1`, PostgreSQL schema (`products`, `inventory`, `orders`, `order_items`, `payments`), Alembic migration (`0001_initial_demo_shop`), and idempotent catalog seed (10 products, `SENT-LIM-001` stock 3).
- Transactional checkout (`SELECT ... FOR UPDATE`), `demo_shop_app` DB role isolation, thread-safe failure-injection engine (`F001`–`F006`), Prometheus `/metrics`, symptom-only `/api/v1/diagnostics/events`, bounded traffic generator, and `/shop` + `/failure-lab` UI pages.

### Phase 2: Monitoring, Detection & Incident Management (Complete)
- Async non-overlapping `MetricCollector` polling Demo Shop `/metrics` and `/api/v1/health` over HTTP with sliding rate window, counter-reset detection, linear-interpolated histogram p95s, and batched `metric_samples` retention cleanup.
- Sentinel Alembic migration `0002_monitoring_and_incidents` creating `metric_samples`, `incidents` (with partial unique active `incident_key` index), `incident_events`, and `incident_evidence`.
- Pure threshold rule registry (`D001`–`D006`) with sustain & recovery windows, `D006` suppression during `D004`/`D005`, lifecycle state machine (`OPEN`, `ACKNOWLEDGED`, `RESOLVED`), timeline throttling, and bounded evidence capture.
- Sentinel REST APIs under `/api/v1/monitoring/*` and `/api/v1/incidents/*` plus React Overview, Metrics (Recharts + TanStack Query), Incidents, and Incident Detail pages.
- Reusable end-to-end verification script ([scripts/e2e_detection.py](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/scripts/e2e_detection.py)).

## Pending Phases

- **Phase 3:** Adaption AI investigation.
- **Phase 4:** Approved recovery + RecoveryProof.
- **Phase 5:** Remaining dashboard work.
- **Phase 6:** Integration + Cloud Run deployment.
