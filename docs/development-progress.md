# Development Progress — Project Sentinel

## Completed

### Phase 0: Project Foundation (Complete)
- Sentinel FastAPI backend, PostgreSQL 16 setup, Alembic baseline (`0001_baseline`), dark ops React dashboard, Docker Compose, Pytest + Vitest suites.

### Phase 1: Demo Shop & Controlled Failure Injection (Complete)
- Independent Demo Shop FastAPI service (`demo-shop/`) with `--workers 1`, PostgreSQL schema (`products`, `inventory`, `orders`, `order_items`, `payments`), Alembic migration (`0001_initial_demo_shop`), and idempotent catalog seed (10 products, `SENT-LIM-001` stock 3).
- Transactional checkout (`SELECT ... FOR UPDATE` in deterministic product ID order) handling `PAID` (201), `PAYMENT_FAILED` (402), insufficient stock (409), unknown product (404), and validation errors (422).
- Dedicated `demo_shop_app` PostgreSQL role with `CONNECT` on `sentinel` revoked from `PUBLIC`.
- Thread-safe failure-injection engine (`F001`–`F006`) with parameter/duration bounds, production refusal, background expiry watcher, lazy expiry on read, and bounded audit history.
- Prometheus `/metrics`, symptom-only `/api/v1/diagnostics/events`, and structured JSON request logs.
- Bounded synthetic traffic generator (`demo-shop/scripts/traffic_generator.py`) under Docker Compose `traffic` profile.
- Extended React frontend with `react-router-dom` (`/`, `/shop`, `/failure-lab`), Demo Shop service status cards, live Shop checkout + round-trip timing, and Failure Lab confirmation & countdown UI.

## Pending Phases

- **Phase 2:** In-app latency monitoring and threshold-based anomaly detection.
- **Phase 3:** Incident creation engine and evidence collection.
- **Phase 4:** Adaption AI incident investigation integration.
- **Phase 5:** Human-approved recovery from a fixed action registry and independent recovery verification.
- **Phase 6:** Operations dashboard expansion.
- **Phase 7:** End-to-end integration and Google Cloud Run deployment of the Sentinel backend.
