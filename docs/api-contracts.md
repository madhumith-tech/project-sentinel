# API Contracts

## Sentinel Backend (`http://localhost:8000`)

- `GET /` — Service metadata (`name`, `description`, `version`, `environment`).
- `GET /api/v1/health/live` — Process liveness (`200`).
- `GET /api/v1/health/ready` — Real PostgreSQL `SELECT 1` readiness (`200` with `duration_ms`, or `503` when unavailable).

---

## Demo Shop Backend (`http://localhost:8001`)

### Health
- `GET /api/v1/health/live` — Process-only liveness (`200`), never touches DB or faults.
- `GET /api/v1/health` — Component health (`product_api`, `payment_api`, `database` with `latency_ms`). Returns `200` (`ok` or `degraded` if `latency_ms > HEALTH_DB_DEGRADED_MS`) or `503` (`unavailable`).

### Catalog & Checkout
- `GET /api/v1/products` — List seeded products (`id`, `sku`, `name`, `description`, `price`, `stock_quantity`, `category`, `availability`).
- `GET /api/v1/products/{id}` — Product detail (`200`, `404` unknown id, `422` invalid id).
- `POST /api/v1/checkout` — Request: `{"items": [{"product_id": 1, "quantity": 1}], "payment_method": "test_card_ok" | "test_card_declined"}`.
  - `201`: `status="PAID"`, inventory decremented.
  - `402`: `status="PAYMENT_FAILED"`, audit order & failed payment persisted, inventory unchanged.
  - `404`: unknown product (no rows written).
  - `409`: insufficient stock (no rows written).
  - `422`: invalid request body.
  - `503`: database unavailable / `F006` active (full rollback).
- `GET /api/v1/orders/{id}` — Persisted order + items + payment summary (`200` or `404`).

### Controlled Failure Injection
- `GET /api/v1/faults` — Lists `F001`–`F006`, parameter bounds, `fault_injection_enabled`, `server_time`, and bounded `audit_history`.
- `GET /api/v1/faults/active` — Currently active faults + `server_time`.
- `POST /api/v1/faults/{fault_id}/activate` — Optional body `{"config": {...}, "duration_seconds": 60}`. Returns `200`, `403` (disabled/production), `404` (unknown), `409` (already active), or `422` (invalid config/duration).
- `POST /api/v1/faults/{fault_id}/deactivate` — Idempotent deactivation (`200`, or `404` unknown fault).
- `POST /api/v1/faults/reset` — Deactivates all active faults (`200`).

### Telemetry
- `GET /metrics` — Prometheus text format (`http_requests_total`, `http_request_duration_seconds`, `db_query_duration_seconds`, `db_errors_total`, `checkout_total`).
- `GET /api/v1/diagnostics/events?limit=100` — Bounded symptom-only operational events (slow requests, 5xx, DB errors).
