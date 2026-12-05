# Failure Injection Guide — Project Sentinel Demo Shop

The Demo Shop includes an in-memory, bounded, opt-in failure-injection engine (`F001`–`F006`) for generating repeatable, observable incidents in local/demo environments.

## Safety Controls & Single-Worker Requirement

- **Opt-in & Environment Guard:** Fault activation is permitted **only** when `FAULT_INJECTION_ENABLED=true` **and** `ENVIRONMENT` is one of `local`, `demo`, or `test`. In `production`, activation always returns `HTTP 403` even if the flag is true.
- **Automatic Expiry:** Every activation requires a bounded duration (`10` to `FAULT_MAX_DURATION_SECONDS`, default `300s`). A background lifespan task sweeps expired faults every 1 second, and reads also enforce lazy expiry.
- **Control Plane Resilience:** `/api/v1/health/live`, `/api/v1/faults*`, `/api/v1/diagnostics/events`, and `/metrics` never touch PostgreSQL and remain available even during `F006`.
- **Single-Worker Requirement:** Fault state and the diagnostics ring buffer live in process memory. Always run Uvicorn with `--workers 1` so all requests and control endpoints share the same in-memory state.

---

## Fault Registry

| ID | Fault Name | Parameters & Bounds | Target Scope | Observable Symptoms |
|---|---|---|---|---|
| `F001` | Database Latency | `latency_seconds` (`0.2`–`5.0`, default `2.0`) | All Demo Shop DB calls (`SELECT pg_sleep(:s)` inside session) | `/api/v1/health` reports `degraded` when latency > `HEALTH_DB_DEGRADED_MS`; `db_query_duration_seconds` and `http_request_duration_seconds` both rise; slow-request diagnostic events appear. |
| `F002` | Product API Latency | `latency_seconds` (`0.2`–`5.0`, default `2.0`) | `/api/v1/products*` (async `asyncio.sleep`) | Product list/detail requests slow down; `http_request_duration_seconds{service="product-api"}` rises; `db_query_duration_seconds` stays normal. |
| `F003` | Payment API Latency | `latency_seconds` (`0.2`–`5.0`, default `2.0`) | `/api/v1/checkout`, `/api/v1/orders*` (async `asyncio.sleep`) | Checkout/order requests slow down; `http_request_duration_seconds{service="payment-api"}` rises; `db_query_duration_seconds` stays normal. |
| `F004` | Product API Error Injection | `error_rate` (`0.1`–`1.0`, default `1.0`) | `/api/v1/products*` | Product requests return `HTTP 500` `{"error": {"code": "internal_error", "message": "Internal server error"}}`; `http_requests_total{status="500"}` and `ERROR` diagnostic events rise. |
| `F005` | Payment API Error Injection | `error_rate` (`0.1`–`1.0`, default `1.0`) | `/api/v1/checkout`, `/api/v1/orders*` | Checkout/order requests return `HTTP 500`; `checkout_total{result="error"}` and `ERROR` diagnostic events rise; no DB rows written. |
| `F006` | Demo Database Unavailable | None (`{}`) | Demo Shop DB access layer | Product, checkout, order, and `/api/v1/health` endpoints return `HTTP 503`; `db_errors_total` increments; PostgreSQL and Sentinel remain unaffected. |

---

## CLI (`curl`) Examples

### List Faults & Audit History
```bash
curl -s http://localhost:8001/api/v1/faults
```

### Activate `F001` (Database Latency: 2.0s for 60s)
```bash
curl -X POST http://localhost:8001/api/v1/faults/F001/activate \
  -H "Content-Type: application/json" \
  -d '{"config": {"latency_seconds": 2.0}, "duration_seconds": 60}'
```

### Activate `F004` (Product API 500s at 50% rate for 120s)
```bash
curl -X POST http://localhost:8001/api/v1/faults/F004/activate \
  -H "Content-Type: application/json" \
  -d '{"config": {"error_rate": 0.5}, "duration_seconds": 120}'
```

### Activate `F006` (Demo DB Unavailable for 60s)
```bash
curl -X POST http://localhost:8001/api/v1/faults/F006/activate \
  -H "Content-Type: application/json" \
  -d '{"duration_seconds": 60}'
```

### Deactivate a Fault / Reset All Faults
```bash
curl -X POST http://localhost:8001/api/v1/faults/F001/deactivate
curl -X POST http://localhost:8001/api/v1/faults/reset
```
