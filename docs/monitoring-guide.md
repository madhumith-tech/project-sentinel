# Monitoring Guide — Project Sentinel

## Architecture & Collection Loop
Sentinel monitors the Demo Shop strictly over HTTP (`DEMO_SHOP_BASE_URL`, default `http://demo-shop:8001` inside Docker Compose) without importing Demo Shop code or accessing `demo_shop` PostgreSQL.

- **Single-Worker Requirement:** `MetricCollector` keeps its sliding rate-window snapshot `deque` and runtime `CollectorStatus` in process memory. Always run Sentinel `backend` with `--workers 1` (`uvicorn app.main:app --workers 1`).
- **Collection Cadence:** Every `MONITORING_INTERVAL_SECONDS` (default `5s`), Sentinel fetches `GET /api/v1/health` and `GET /metrics` concurrently with `httpx.AsyncClient` (`MONITORING_REQUEST_TIMEOUT_SECONDS`, default `3s`), parses Prometheus text via `prometheus_client.parser.text_string_to_metric_families` (ignoring `*_created` samples), and writes one batched insert into `metric_samples` via `asyncio.to_thread`. Cycles never overlap.
- **Sliding Rate Window:** Cumulative counters and histogram buckets are differenced across `RATE_WINDOW_SECONDS` (default `30s`). Counter decreases (Demo Shop restarts) clear older window snapshots and emit `NULL` until new snapshots accumulate.
- **Traffic & Error Semantics:**
  - Only HTTP `5xx` statuses count as errors (`402`, `404`, `409` are normal business outcomes).
  - `service="platform"` is excluded from HTTP error-rate and latency derivations.
  - When fewer than `RATE_MIN_REQUESTS` (default `5`) requests occur in the rate window, `http_error_rate`, `http_latency_p95_seconds`, `http_latency_mean_seconds`, and DB query latencies are stored as `NULL` (`no_recent_traffic`).
  - Histogram `p95` values use linear interpolation over bucket deltas and clamp `+Inf` observations to the highest finite bucket bound (`10.0s`); precision is bounded by the Demo Shop histogram bucket boundaries.
- **Staleness & Retention:** Collector state is marked **stale** if no successful cycle completes for `3 * MONITORING_INTERVAL_SECONDS` (`15s`). Expired `metric_samples` older than `METRIC_RETENTION_HOURS` (default `6h`) are deleted in batches every `METRIC_CLEANUP_INTERVAL_SECONDS` (default `600s`) without touching incidents.
- **Control Plane Isolation:** Sentinel never queries `/api/v1/faults*`. `GET /api/v1/diagnostics/events` is fetched only when a new incident is detected to capture symptom evidence.
