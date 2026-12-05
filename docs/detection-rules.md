# Detection Rules & Incident Lifecycle — Project Sentinel

## Rule Registry

All rules evaluate purely over stored `metric_samples` rows after every collection cycle (restart-safe). A rule **triggers** only when at least `DETECTION_MIN_SAMPLES` (`3`) samples exist in the sustain window and all are `VIOLATING`. An active incident **resolves** only when at least `DETECTION_MIN_SAMPLES` (`3`) samples exist in `RECOVERY_CONFIRM_SECONDS` (`30s`) and all are `CLEAR`. `UNKNOWN` (`NULL`) samples never trigger and never resolve.

| Rule ID | Name | Signal(s) | Default Threshold | Sustain Window | Recovery Window | Severity | Expected Timing (5s interval) |
|---|---|---|---|---|---|---|---|
| `D001` | Demo Shop Unreachable | `demo_shop_up == 0` | `0` (unreachable) | `10s` | `30s` | `CRITICAL` | Detect ~10–25s / Resolve ~30–50s |
| `D002` | High HTTP Error Rate | `http_error_rate{service}` (`product-api`, `payment-api`) | `> 0.20` (20% 5xx) | `15s` | `30s` | `HIGH` | Detect ~15–45s / Resolve ~45–75s |
| `D003` | High Response Latency | `http_latency_p95_seconds{service}` (`product-api`, `payment-api`) | `> 1.0s` | `15s` | `30s` | `MEDIUM` | Detect ~15–45s / Resolve ~45–75s |
| `D004` | Database Latency | `db_query_latency_p95_seconds > 0.5s` OR `db_health_latency_ms > 500ms` | `> 0.5s` / `500ms` | `15s` | `30s` | `HIGH` | Detect ~15–45s / Resolve ~45–75s |
| `D005` | Database Unavailable | `component_health{database} == 0` | `0` (unavailable) | `10s` | `30s` | `CRITICAL` | Detect ~10–25s / Resolve ~30–50s |
| `D006` | Component Degraded | `component_health{comp} == 1` (`product_api`, `payment_api`, `database`) | `1` (degraded) | `15s` | `30s` | `LOW` | Suppressed if `D004` or `D005` open |

## Expected Fault-to-Incident Mapping (Failure Lab Verification)

| Failure Lab Fault | Primary Expected Incident | Expected Correlated Incidents |
|---|---|---|
| `F001` (DB latency > 1s) | `D004` (`database`) | `D003` (`product-api` / `payment-api` latency when traffic is active); `D006` suppressed while `D004` is open |
| `F002` (Product API latency > 1s) | `D003` (`product-api`) | None |
| `F003` (Payment API latency > 1s) | `D003` (`payment-api`) | None |
| `F004` (Product API 500s > 20%) | `D002` (`product-api`) | None |
| `F005` (Payment API 500s > 20%) | `D002` (`payment-api`) | None |
| `F006` (Demo DB unavailable) | `D005` (`database`) | `D002` (`product-api` / `payment-api` due to 503 responses) |
| Stop `demo-shop` container | `D001` (`demo-shop`) | Existing incidents pause (`UNKNOWN`) and do not falsely resolve |

## End-to-End Verification Script

Run the automated labelled scenario suite (the only place calling Demo Shop fault endpoints):
```bash
python scripts/e2e_detection.py --baseline-seconds 180
```

## Known Limitations

- Threshold-based static rules (not ML, not predictive).
- Correlated incidents (e.g., `F001` causing both `D004` and `D003`, or `F006` causing `D005` and `D002`) are recorded independently and not yet grouped until Phase 3.
- Counter-derived error rates and latencies require at least `RATE_MIN_REQUESTS` (`5`) requests inside `RATE_WINDOW_SECONDS` (`30s`).
- Static thresholds apply globally across monitored endpoints.
