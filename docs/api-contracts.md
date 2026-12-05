# API Contracts

## Sentinel Backend (`http://localhost:8000`)

### Health
- `GET /` — Service metadata (`name`, `description`, `version`, `environment`).
- `GET /api/v1/health/live` — Process liveness (`200`).
- `GET /api/v1/health/ready` — Real PostgreSQL `SELECT 1` readiness (`200` with `duration_ms`, or `503` when unavailable).

### Monitoring (Phase 2, prefix `/api/v1/monitoring`)
- `GET /status` — Collector runtime status (`running`, `stale`, `stale_since`, `last_attempt_at`, `last_success_at`, `consecutive_failures`, `last_error`, `last_cycle_duration_ms`).
- `GET /overview` — Aggregated dashboard payload: collector status, Demo Shop status (`healthy|degraded|unavailable|unknown`), component health, latest derived metrics (with `reason`: `no_recent_traffic|unavailable|stale`), active incident counts (total & by severity), and 5 most recent incidents.
- `GET /services` — Monitored services, component statuses, and declared dependency map (`"declared, not discovered"`).
- `GET /config` — Non-secret thresholds, rate/sustain/recovery windows, and intervals.
- `GET /metrics` — Latest collected cycle values.
- `GET /metrics/history?metric=&service=&component=&from=&to=&max_points=` — Whitelisted metric time series (`max_points` 1–1000, max range 24h; `422` on invalid input), downsampled via time-bucket averaging while preserving `null` gaps.

### Incidents (Phase 2, prefix `/api/v1/incidents`)
- `GET /` — Paginated newest-first list (`limit` default 50 max 200, `offset`; filters `status`, `severity`, `service`, `rule_id`, `from`, `to`, `active=true`).
- `GET /{id}` — Incident detail (`200` or `404`).
- `GET /{id}/timeline` — Chronological `incident_events` (`DETECTED`, `UPDATED`, `ACKNOWLEDGED`, `RECOVERY_OBSERVED`, `RESOLVED`).
- `GET /{id}/evidence` — Ordered `incident_evidence` items (`EV-001`, ...), each with server-computed `is_current`.
- `POST /{id}/acknowledge` — Optional body `{"acknowledged_by": "operator"}` (max 64 chars). `OPEN -> ACKNOWLEDGED` (`200`), already `ACKNOWLEDGED` (`200` idempotent, no extra event), `RESOLVED` (`409`), unknown (`404`).

---

## Demo Shop Backend (`http://localhost:8001`)

- `GET /api/v1/health/live`, `GET /api/v1/health`
- `GET /api/v1/products`, `GET /api/v1/products/{id}`
- `POST /api/v1/checkout`, `GET /api/v1/orders/{id}`
- `GET /api/v1/faults`, `GET /api/v1/faults/active`, `POST /api/v1/faults/{fault_id}/activate`, `POST /api/v1/faults/{fault_id}/deactivate`, `POST /api/v1/faults/reset`
- `GET /metrics`, `GET /api/v1/diagnostics/events?limit=`
