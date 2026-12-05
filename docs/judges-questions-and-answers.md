# Project Sentinel — Judges' Technical Q&A (28 Questions)

Every answer below is strictly grounded in the implemented codebase (`03c81661273d7d77758bf9a9530fcc42cef526da`). Where a capability is not implemented or unverified, it is stated explicitly as future scope.

---

### 1. What problem does Project Sentinel solve?
Ordinary monitoring stops at firing alerts, while naive auto-remediation scripts or unguarded AI agents risk executing destructive commands or assuming a container restart fixed an application failure. Sentinel enforces an end-to-end closed loop—monitoring, rule-based detection, symptom-only triage, policy-validated and human-approved recovery, independent post-recovery health verification, and incident learning—without allowing unsafe infrastructure mutations.

### 2. Why is this different from ordinary monitoring tools?
Traditional monitoring emits alerts on threshold breaches and leaves triage, remediation, and verification manual. Sentinel adds: (a) strict `NULL != 0` telemetry semantics so idle services do not fake healthy latency/error metrics, (b) bounded symptom-only evidence collection (`<= 24 KB`), (c) policy-constrained human-approved remediation, (d) independent verification that refuses to mark a service resolved on Docker exit code 0 alone, and (e) historical recovery effectiveness distinguishing execution success from verified health.

### 3. What exactly makes Sentinel autonomous, and where does autonomy stop?
Collection (`5s`), anomaly detection (`D001`–`D006`), incident opening/resolution, bounded evidence capture, AI/fallback investigation (`20s` delay), post-recovery verification cycles (`5s`), and intelligence insight refreshes (`60s`) all run automatically. **Autonomy stops strictly at mutation:** Sentinel never auto-approves or auto-executes container actions. A human operator must explicitly authenticate with `X-Operator-Token` to approve and trigger any execution.

### 4. Why do you require human approval before executing recovery?
Even deterministic heuristics can misinterpret transient cascading failures, and an unverified LLM should never hold production restart keys. Requiring explicit operator approval (`POST /recovery-plans/{id}/approve` + `POST /execute`) ensures human accountability, single-use time-bounded authorization (`RECOVERY_APPROVAL_TTL_SECONDS=600`), and protection against runaway restart loops (`uq_recovery_executions_active_target`).

### 5. Can the AI execute arbitrary shell commands, SQL, or Docker commands?
**No.** In [recovery_planner.py](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/backend/app/services/recovery_planner.py), recovery plans are computed **deterministically** from `(rule_id, affected_component, active DB incidents, live container state)`—never parsed from AI text outputs. Even AI recommendations (`schemas/investigations.py`) force `requires_approval=True` on any `MITIGATE` advice. In [executor/app/main.py](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/executor/app/main.py), Pydantic strictly validates `ExecuteActionRequest` with `extra="forbid"` and `action: Literal["RESTART_SERVICE", "START_SERVICE"]`. Arbitrary shell payloads return `HTTP 422`.

### 6. How do you prevent accidental database deletion or damage?
Defense in depth across four layers: (1) `recovery_planner.py` returns `NO_SAFE_ACTION` (`REJECTED`) for database rules (`D004`, `D005`) and blocks app restarts while a DB fault is open; (2) `executor/app/main.py` hardcodes `FORBIDDEN_SERVICES` (`postgres`, `sentinel-postgres`, etc.) returning `HTTP 403`; (3) the executor API has no remove, stop, exec, SQL, or volume endpoints; and (4) `sentinel-postgres` uses a dedicated persistent volume (`sentinel_postgres_data`) isolated on `sentinel_network`.

### 7. What happens if Sentinel or the AI makes the wrong diagnosis?
Wrong diagnosis cannot cause unapproved or destructive action: (1) the AI report is purely advisory and never feeds into Docker execution; (2) any action outside `RESTART_SERVICE`/`START_SERVICE` on `demo-shop` is impossible; (3) the human operator sees raw cited evidence refs (`INV-EV-*`) alongside the hypothesis before deciding whether to approve or reject; and (4) if a restart doesn't fix the root cause (as proved in Scenario C with `RESTART_SERVICE` during `F006` DB failure), `VerificationWorker` marks verification `FAILED` and keeps the incident `OPEN`.

### 8. What if Docker reports `START_SERVICE` / `RESTART_SERVICE` succeeded, but the application is still broken?
Execution status (`SUCCEEDED`) and verification status (`NOT_VERIFIED` -> `VERIFYING` -> `VERIFIED | FAILED | INCONCLUSIVE | TIMED_OUT`) are stored and displayed separately. Both our `--failure` demo (`#59`, `#60`) and `e2e_verification.py` Scenarios B and C prove that when Demo Shop stays stopped or unhealthy (`HTTP 503`) after Docker reports success, verification concludes **`FAILED`**, incident status remains **`OPEN`**, and effectiveness stats count the execution as succeeded (`1.0`) but verification as failed.

### 9. How does Sentinel know a recovery actually worked?
[recovery_verification.py](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/backend/app/services/recovery_verification.py) runs 4 checks every `5s`: `CONTAINER_RUNNING` (via internal executor checking `status=="running"`, `restarting==False`, and matching baseline `StartedAt`), `DEMO_SHOP_HEALTH` (`GET /api/v1/health` HTTP `200 ok`), `ORIGINAL_RULE_CLEAR` (non-stale, non-`NULL` Phase 2 evaluation clear), and `NO_RELATED_INCIDENTS`. `VERIFIED` requires **6 consecutive all-PASS cycles (`30s` streak)** AND Phase 2 actually setting the incident status to **`RESOLVED`**. Any `FAIL` or `UNKNOWN` resets `current_streak` to `0`.

### 10. What happens if the database is unavailable (`F006` / `D005`) or high latency (`F001` / `D004`)?
Rule `D005` (or `D004`) fires cleanly. Because `affected_component == "database"`, `recovery_planner.py` returns **`NO_SAFE_ACTION`** with `status="REJECTED"` and policy check `safe_action_selected` failing cleanly (`Manual investigation required`). Correlated app-tier error/latency rules (`D002`/`D003`) are also blocked from recommending `RESTART_SERVICE` while an active `D004`/`D005` incident is open. Live test on `#56` confirmed `/approve` and `/execute` refuse the `REJECTED` plan with `HTTP 409`.

### 11. How do you protect PostgreSQL credentials and tenant isolation?
`postgres:16-alpine` hosts two separate databases (`sentinel` owned by `sentinel_user`, and `demo_shop` owned by `demo_shop_app`) via [database/init](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/database/init). We verified via `psql` inside `sentinel-postgres` that connecting as `demo_shop_app` to database `sentinel` fails immediately (`FATAL: permission denied for database "sentinel"`). Sentinel's codebase never imports `demo-shop` and cannot inject or read Failure Lab endpoints.

### 12. Why run an isolated Recovery Executor container?
Mounting `/var/run/docker.sock` inside the main FastAPI API server (`sentinel-backend`) would mean any bug or compromise in monitoring/API routing exposes full host Docker control. Isolating the Docker socket strictly inside `sentinel-recovery-executor`—with **no published host port**, internal bridge network only, shared secret (`X-Executor-Secret`), and hardcoded `demo-shop` allowlist—shrinks the privileged blast radius to two container lifecycle calls on one container.

### 13. How do you authenticate recovery requests and insight mutations?
Operator mutations (`approve`, `reject`, `execute`, `verification/retry`, `insights/{id}/acknowledge`, `insights/{id}/dismiss`) validate the `X-Operator-Token` HTTP header against `RECOVERY_OPERATOR_TOKEN` using constant-time `hmac.compare_digest` in [recovery_service.py](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/backend/app/services/recovery_service.py). If `RECOVERY_OPERATOR_TOKEN` is blank/unset, recovery fails closed (`HTTP 503`). Backend -> Executor requests separately validate `X-Executor-Secret` via `hmac.compare_digest` in `executor/app/main.py`.

### 14. What is the role of Prometheus-format metrics in Demo Shop?
Demo Shop exposes `/metrics` using `prometheus_client` (`http_requests_total`, `http_request_duration_seconds`, `db_queries_total`, `db_query_duration_seconds`, `demo_shop_up`, etc.). Using Prometheus exposition format ensures standard counter/histogram instrumentation without vendor lock-in, while Sentinel parses counters, detects counter restarts cleanly, computes sliding 30s rates (`RATE_MIN_REQUESTS=5`), and interpolates histogram p95s from cumulative buckets.

### 15. Do you deploy a standalone Prometheus or Alertmanager server?
**No.** By architecture decision (since Phase 0 and Phase 2), there is no standalone Prometheus or Alertmanager container. Sentinel's in-process `MetricCollector` in [collector.py](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/backend/app/services/collector.py) polls Demo Shop `/metrics` and `/api/v1/health` directly every `5s` (`3s` timeout) and persists derived metrics in PostgreSQL `metric_samples`.

### 16. How does incident similarity and recurrence detection work?
[intelligence.py](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/backend/app/services/intelligence.py) uses an explainable deterministic weighted formula (0.0–1.0, no embeddings or black-box ML): same `rule_id` (`+0.45`), same `affected_service` (`+0.30`), same `affected_component` (`+0.10`), same `severity` (`+0.05`), and Jaccard overlap of sanitised finding keywords up to `+0.10` (`>= 0.20` minimum match threshold), returning exact matching factors alongside each match's recovery action, verification status, and resolution time. **Recurrence** triggers when `>= 2` incidents share `(rule_id, affected_service)` within `INTELLIGENCE_RECURRENCE_WINDOW_HOURS` (`24h`).

### 17. How does the early-warning system work without false alarms on idle services?
`evaluate_early_warnings` compares non-`NULL` `metric_samples` from a recent window (`5m`) against an earlier baseline (`20m`) across `http_latency_p95_seconds`, `http_error_rate`, and `db_query_latency_p95_seconds`. Both windows require `>= INTELLIGENCE_WARNING_MIN_SAMPLES` (`6`) non-`NULL` samples; otherwise status returns `"insufficient data"` cleanly (preventing false zero baselines when traffic stops). A `"warning"` triggers only on a sustained upward shift (`>= 50%` relative increase and minimum absolute delta across `>= 60%` of recent samples) that is still below the Phase 2 incident threshold.

### 18. What happens when Adaption AI is unavailable or `ADAPTION_API_KEY` is unset?
[ai_provider.py](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/backend/app/services/ai_provider.py) routes via `resolve_ai_provider`: when `ADAPTION_AI_ENABLED=false` or credentials are empty, `LocalFallbackProvider` (`provider="local_fallback"`, `model="deterministic-summary-v1"`) produces a symptom-only summary explicitly labelled **`"Local fallback (not AI)"`** with `hypotheses=[]`—never presented as AI. If Adaption AI fails at runtime (timeout, HTTP `401`/`429`/`5xx`, invalid schema), the investigation records `FAILED` cleanly without disrupting Phase 2 monitoring, Phase 4 recovery, or Phase 5 verification.

### 19. What happens if the backend restarts while verification or execution is active?
`RecoveryService.recover_on_startup` scans `QUEUED`/`RUNNING` recovery executions and marks them `FAILED` (`INTERRUPTED`)—it **never** automatically re-runs Docker commands whose pre-restart outcome is unknown. `VerificationWorker.resume_on_startup`, on the other hand, safely resets `current_streak = 0` on interrupted `PENDING`/`VERIFYING` verifications and resumes observation polling cleanly (if before `deadline_at`) or finalizes deterministically (`FAILED`/`INCONCLUSIVE`/`TIMED_OUT`), proven live in `e2e_verification.py` Scenario D (`#45 VERIFIED`).

### 20. How is recovery effectiveness measured?
[intelligence.py](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/backend/app/services/intelligence.py) aggregates by `(action, service)` over recent executions (pairing each execution strictly with its latest verification run via `max(run_number)` so verification retries never double-count). It displays `execution_success_rate` and `verified_rate` (`verified / finished_verifications`) in separate columns, returns `null` (`"no data"`) if `finished_verifications == 0`, and tags `< 5` samples as `"limited data"`.

### 21. Why must `backend` and `demo-shop` run with `--workers 1`?
`MetricCollector` stores its cumulative Prometheus counter `deque` window and transient collector health state in Python process memory, while `demo-shop` keeps in-memory Failure Lab toggles and ring-buffered diagnostic events in process memory. Running multiple Uvicorn workers without an external distributed coordinator would split sliding windows and duplicate background worker loops.

### 22. What are the main current limitations?
1. **Unverified Live External AI:** `ADAPTION_API_KEY` was not configured during validation, so live Adaption Labs API latency and hypothesis accuracy remain untested (`local_fallback` was exercised).
2. **Single-Host, Single-Worker Architecture:** Tested on local Windows Docker Compose (`--workers 1`), not multi-node HA.
3. **6-Hour Raw Metric Retention:** `metric_samples` purge after `6h`, bounding long-term trend analysis.
4. **Traffic Dependency for HTTP Warnings:** Without continuous `traffic-generator` load, HTTP latency/error samples become `NULL` (`no_recent_traffic`), causing HTTP early warnings to return `"insufficient data"`.
5. **180s Verification Failure Deadline:** Verification keeps re-probing across the `180s` deadline to tolerate brief container startup windows rather than aborting immediately after one failed cycle (`FAILED` runs take ~`184s`).

### 23. Why doesn't Sentinel rely on container healthchecks alone?
Docker healthchecks (`live`) only verify a process responds locally; `demo-shop`'s `F006` fault keeps `/api/v1/health/live` returning `200` while PostgreSQL queries fail with `503`. Sentinel combines container status with real application readiness (`/api/v1/health`), Phase 2 telemetry clearance (`ORIGINAL_RULE_CLEAR`), and cross-component checks (`NO_RELATED_INCIDENTS`).

### 24. Can this work with Kubernetes?
**Not currently—future scope.** Right now `executor/app/main.py` integrates strictly with Docker Engine via Docker SDK filtering `com.docker.compose.project` and `com.docker.compose.service` labels. Supporting Kubernetes would mean writing an executor implementation backed by Kubernetes RBAC (`Patch`/`Rollout Restart` on a single allowlisted `Deployment` namespace) behind the same `RecoveryExecutorClient` protocol.

### 25. Can Sentinel monitor multiple applications or services?
Today Sentinel's monitoring URL, target allowlist (`ALLOWLISTED_TARGETS = {"demo-shop"}`), and rule thresholds are scoped cleanly to the Demo Shop multi-component app (`demo-shop`, `product-api`, `payment-api`, `database`). Supporting arbitrary onboarding of multiple target apps would require parameterized scrape registries, per-target alert rules, and per-tenant RBAC/allowlists (**future scope**).

### 26. Is Project Sentinel production-ready?
**No—it is a verified hackathon engineering prototype (`demo` environment scope).** It has clean unit/integration/security tests (`80` automated tests + 5 E2E scripts + 280-request local benchmark with `0` errors), but production deployment would additionally require TLS termination, centralized secret management, RBAC multi-operator identity (instead of a single shared `X-Operator-Token`), distributed locking for multi-replica scaling, and external alert routing.

### 27. How would you scale Sentinel beyond one laptop?
Keep detection/verification stateless workers coordinated by PostgreSQL advisory locks or leader election, push Prometheus scraping or OpenTelemetry ingestion into a time-series store for `>6h` retention, shard targets per worker pool, and deploy isolated per-cluster/per-namespace recovery executors enforcing strict RBAC and rate-limited blast radius policies.

### 28. What prevents an attacker with network access to the host from calling `recovery-executor` directly?
In [docker-compose.yml](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/docker-compose.yml), `recovery-executor` defines zero `ports:` bindings, exposing port `8090` strictly on the internal `sentinel_network` bridge. Live validation proved `http://127.0.0.1:8090` times out (`ConnectTimeout`) from the host, and even internal requests without `X-Executor-Secret` are refused (`HTTP 401`).
