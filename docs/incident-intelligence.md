# Incident Learning & Early Warnings — Project Sentinel (Phase 6)

## Overview

Phase 6 adds an advisory operational-intelligence layer on top of Phases 2–5 without touching detection rules, approvals, verification gates, or Demo Shop code.

## Capabilities & Calculations

1. **Similar Past Incidents & Recurrence (`GET /api/v1/intelligence/incidents/{id}/similar`)**
   - Evaluates up to the 200 most recent incidents using an explainable additive weighted score (`0.0`–`1.0`):
     - Same `rule_id`: `+0.45`
     - Same `affected_service`: `+0.30`
     - Same `affected_component`: `+0.10`
     - Same `severity`: `+0.05`
     - Sanitized finding keyword overlap (Jaccard over incident title/description + completed investigation `summary`/`what_happened`): up to `+0.10`
   - Never reads Failure Lab state and strips fault tokens (`F001`–`F006`, `pg_sleep`, etc.).
   - **Recurring:** Same `rule_id` and `affected_service` occurred at least `2` times within `INTELLIGENCE_RECURRENCE_WINDOW_HOURS` (`24h` default).

2. **Recovery Effectiveness (`GET /api/v1/intelligence/recovery-effectiveness`)**
   - Grouped by `(action, affected_service)` across up to 500 recent executions.
   - Each execution is counted **once**, paired strictly with its latest verification run (`max(run_number)`).
   - **Execution Success Rate** and **Verified Rate** (`VERIFIED / finished verifications`) are kept completely separate.
   - When `finished_verifications == 0`, Verified Rate returns `null` (`"no data"` — never fake `0%` or `100%`). Sample counts `< 5` display `"limited data"`.

3. **Service Summary (`GET /api/v1/intelligence/services`)**
   - Reports per-service `incident_count`, `recurrences`, `most_common_rule`, `verified_rate`, average & median resolution time, and threshold-based `risk_level` (`LOW`, `MODERATE`, `HIGH`) with explicit reasons. No uptime percentage claims are made.

4. **Statistical Early Warnings (`GET /api/v1/intelligence/overview`)**
   - Non-ML statistical comparison between recent window (`INTELLIGENCE_WARNING_RECENT_MINUTES=5m`) and earlier baseline (`INTELLIGENCE_WARNING_BASELINE_MINUTES=20m`) for HTTP p95 latency, HTTP error rate, and DB p95 query latency.
   - Requires `>= INTELLIGENCE_WARNING_MIN_SAMPLES` (`6`) non-`NULL` samples in **both** windows; otherwise returns `"insufficient data"`.
   - Warns only when the recent window shows a sustained meaningful rise (`>= 50%` relative increase and `>= min_delta`, sustained across `>= 60%` of recent samples) while still below the Phase 2 incident threshold; otherwise returns `"no warning"`.

5. **Persisted Insights & Refresh Loop (`operational_insights`, Alembic `0006_incident_intelligence`)**
   - Stores active warnings and recurring incident clusters with a PostgreSQL partial unique index (`uq_operational_insights_active_dedup_key` on `dedup_key WHERE status = 'ACTIVE'`).
   - Refreshed every `INTELLIGENCE_REFRESH_INTERVAL_SECONDS` (`60s`) by a standalone background `asyncio` task; failures are caught cleanly so monitoring, recovery, and verification remain unaffected.
   - `POST /api/v1/intelligence/insights/{id}/acknowledge` and `/dismiss` require `X-Operator-Token`.

## Explicit Limitations

- **Test-Run History Only:** Historical statistics, recovery effectiveness, and similarity scores reflect synthetic lab/test incidents recorded in the local Sentinel database rather than production traffic.
- **6-Hour Metric Retention:** `metric_samples` rows expire after `METRIC_RETENTION_HOURS` (`6h`), limiting early-warning baseline comparisons and telemetry lookups to the retained 6-hour window.
- **Advisory Only & Deterministic Heuristics:** No ML/embeddings are used, warning accuracy is not benchmarked, and insights never create, approve, or trigger recovery actions.
