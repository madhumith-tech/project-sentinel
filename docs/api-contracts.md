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

### AI Investigations (Phase 3, prefix `/api/v1`)
- `POST /incidents/{id}/investigate` — Enqueue a manual AI investigation (`202` `QUEUED`, `404` if incident not found, `409` if a `QUEUED` or `RUNNING` investigation already exists).
- `GET /incidents/{id}/investigations` — List all investigations for incident `{id}` newest-first (`200` or `404`).
- `GET /investigations?limit=&offset=` — Paginated newest-first investigations across all incidents (`limit` default 50 max 200, `offset` default 0).
- `GET /investigations/{id}` — Full investigation detail including validated `report`, error metadata, provider/model, and timing (`200` or `404`).
- `GET /investigations/{id}/evidence` — Sanitised evidence items (`INV-EV-001`, ...) captured for `{id}` (`200` or `404`).
- `GET /ai/status` — Active provider/model (`adaption` or `local_fallback`), `enabled`, `configured`, auto-investigate settings, active count, and latest timestamps without exposing `ADAPTION_API_KEY`.

### Controlled Recovery (Phase 4, prefix `/api/v1`)
- `POST /incidents/{id}/recovery-plans` — Generate deterministic policy-checked plan (`201`, `404` missing incident, `409` if resolved or no completed investigation, `503` if recovery disabled).
- `GET /incidents/{id}/recovery-plans` — List recovery plans newest-first for incident `{id}` (`200` or `404`).
- `GET /recovery-plans/{id}` — Recovery plan detail including approval & execution (`200` or `404`).
- `POST /recovery-plans/{id}/approve` — Operator approval (`X-Operator-Token` required: `401`/`503`; body `{actor, reason?}`; `409` on expired/already decided/`NO_SAFE_ACTION`).
- `POST /recovery-plans/{id}/reject` — Operator rejection (`X-Operator-Token` required; body `{actor, reason}`; `409` if expired/already decided).
- `POST /recovery-plans/{id}/execute` — Re-check approval/incident/allowlist/container pre-state & queue execution (`202`, `401`/`409`/`422`/`503`).
- `GET /recovery-plans/{id}/executions` — Execution records for plan `{id}` (`200` or `404`).
- `GET /recoveries?limit=&offset=&status=&incident_id=` — Paginated recovery executions audit log.
- `GET /recovery/status` — Non-secret recovery enablement, executor health, allowlisted targets, TTL, and live container states (`started_at`, `restarting`, `restart_count`).

### Recovery Verification (Phase 5, prefix `/api/v1`)
- `GET /recovery-executions/{id}/verification` — Latest verification run, ordered observations, run history, and API-computed `can_retry` eligibility (`404` if execution missing).
- `POST /recovery-executions/{id}/verification/retry` — Queue verification retry ONLY (`202`, `X-Operator-Token` required: `401`/`503`, `404` if missing, `409` if already `VERIFIED`, active, non-`SUCCEEDED`, or `MAX_RUNS` reached).
- `GET /incidents/{id}/verification` — Latest recovery execution summary and verification run/history for incident `{id}` (`200` or `404`).

---

## Demo Shop Backend (`http://localhost:8001`)

- `GET /api/v1/health/live`, `GET /api/v1/health`
- `GET /api/v1/products`, `GET /api/v1/products/{id}`
- `POST /api/v1/checkout`, `GET /api/v1/orders/{id}`
- `GET /api/v1/faults`, `GET /api/v1/faults/active`, `POST /api/v1/faults/{fault_id}/activate`, `POST /api/v1/faults/{fault_id}/deactivate`, `POST /api/v1/faults/reset`
- `GET /metrics`, `GET /api/v1/diagnostics/events?limit=`
