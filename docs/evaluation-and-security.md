# Project Sentinel — Evaluation & Security Report

> **Scope Notice:** All latency, workflow, and security checks below were measured on a single local Windows host running Docker Compose (`postgres`, `backend`, `demo-shop`, `recovery-executor`, `frontend`). They describe observed local behavior for bounded tests and demonstrations only—**never** production reliability, SLA capacity, or external cloud hardening.

---

## 1. Bounded Performance Evaluation (`scripts/evaluate_performance.py`)

Evaluated against the live Compose stack via pooled HTTP clients (`40` requests/endpoint at concurrency `4` = `280` total requests, `0` HTTP errors across all endpoints).

### API Read Latencies (Bounded Load: `n = 40` per endpoint, `c = 4`)

| Endpoint | Service | Requests (`n`) | Errors | Error Rate | Avg (ms) | Median (ms) | p95 (ms) | Max (ms) |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `/api/v1/health/live` | Sentinel Backend | 40 | 0 | 0.0% | 5.88 | 5.40 | 11.79 | 12.56 |
| `/api/v1/health/ready` | Sentinel Backend | 40 | 0 | 0.0% | 8.50 | 7.56 | 11.99 | 28.36 |
| `/api/v1/monitoring/overview` | Sentinel Backend | 40 | 0 | 0.0% | 27.67 | 29.58 | 36.10 | 47.35 |
| `/api/v1/incidents` | Sentinel Backend | 40 | 0 | 0.0% | 25.59 | 26.73 | 34.06 | 38.03 |
| `/api/v1/intelligence/overview` | Sentinel Backend | 40 | 0 | 0.0% | 232.23 | 236.65 | 350.91 | 384.83 |
| `/api/v1/products` | Demo Shop | 40 | 0 | 0.0% | 25.42 | 22.55 | 80.40 | 83.87 |
| `/api/v1/health` | Demo Shop | 40 | 0 | 0.0% | 14.20 | 14.27 | 20.52 | 25.07 |

- **MetricCollector last scrape cycle duration:** `415.51 ms` (target polling interval `5.0s`).

### Persisted Workflow Stage Durations (From Sentinel PostgreSQL DB + Live Demo Runs)

| Stage / Provider / Verdict | Sample Size (`n`) | Min (s) | Avg (s) | Median (s) | p95 (s) | Max (s) | Notes |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| **Detection (`D001`, wall-clock live demo)** | 4 | 17.32 | 19.43 | 19.49 | 21.15 | 21.41 | Live `scripts/demo_sentinel.py` runs (sustain `12s` + `5s` scrape cycle) |
| **Investigation (`provider=local_fallback`)** | 54 | 0.03 | 1.66 | 0.10 | 4.06 | 4.10 | Deterministic fallback (`Not AI`). Persisted DB `duration_ms` |
| **Investigation (`provider=adaption_ai`)** | 0 | — | — | — | — | — | **Unverified:** `ADAPTION_API_KEY` not configured |
| **Recovery Execution (`SUCCEEDED`)** | 24 | 0.29 | 0.86 | 0.46 | 1.46 | 8.18 | `START_SERVICE` / `RESTART_SERVICE` via internal executor |
| **Verification (`VERIFIED`)** | 14 | 31.73 | 35.48 | 36.11 | 36.41 | 36.53 | Requires `6` consecutive passes + `30s` rule clear window |
| **Verification (`FAILED`)** | 9 | 180.83 | 183.75 | 182.48 | 188.62 | 190.30 | Post-recovery failure runs exceeding `180s` verification timeout |
| **Incident Resolution (all `RESOLVED`)** | 60 | 35.00 | 106.42 | 61.98 | 251.90 | 520.04 | Includes mixed manual, auto-cleared, and verified incidents |

### Live Demo (`scripts/demo_sentinel.py`) End-to-End Timings

| Run | Mode | Detection (s) | Investigation (s) | Plan (s) | Exec (s) | Verify (s) | Total (s) | Outcome |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| Happy Run 1 (`#57`) | Normal | 19.67 | 20.21 | 3.37 | 1.67 | 35.56 | 91.03 | `VERIFIED` & `RESOLVED` |
| Happy Run 2 (`#58`) | Normal | 17.32 | 18.19 | 0.72 | 1.77 | 35.47 | 84.06 | `VERIFIED` & `RESOLVED` |
| Failure Run 1 (`#59`) | `--failure` | 19.30 | 20.23 | 3.70 | 1.76 | 186.38 | 241.83 | `FAILED` (Incident `OPEN`) |
| Failure Run 2 (`#60`) | `--failure` | 21.41 | 16.24 | 0.36 | 1.65 | 183.90 | 234.07 | `FAILED` (Incident `OPEN`) |

---

## 2. Real Adaption AI Status

- **Status:** **Unverified** (live `ADAPTION_API_KEY` is not configured in `.env` or environment; `ADAPTION_AI_ENABLED=false`).
- `scripts/adaption_smoke_test.py` exited cleanly skipping live network requests.
- `LocalFallbackProvider` (`provider="local_fallback"`, `model="deterministic-summary-v1"`) is strictly labelled `"Local fallback (not AI)"` across API JSON responses, investigation evidence reports, frontend status badges, and `demo_sentinel.py` CLI output.

---

## 3. Security Scope & Verified Controls

1. **Docker Socket Isolation:** Verified via `docker inspect sentinel-backend` -> `Mounts=[]`. Only `sentinel-recovery-executor` mounts `/var/run/docker.sock`.
2. **Internal Executor Isolation:** Verified via `docker inspect sentinel-recovery-executor` -> `Ports=map[8090/tcp:[]] HostPortBindings=map[]`. No host port is published; requests require constant-time verified `X-Executor-Secret` (`401` on invalid/missing, `503` when unset).
3. **Allowlist & Action Restraint:** Only `RESTART_SERVICE` and `START_SERVICE` against `demo-shop` (matching Compose project & service labels) are permitted. Database faults (`D004`, `D005`) produce `NO_SAFE_ACTION`. Executor explicitly rejects `postgres`, `backend`, `frontend`, `recovery-executor`, `traffic-generator`, and any unknown target (`403`/`422`).
4. **Human Approval & Token Enforcement:** Missing/invalid `X-Operator-Token` is rejected (`401`; `503` when unset) across approve, reject, execute, retry verification, and insight acknowledge/dismiss endpoints. Valid tokens still cannot execute an unapproved plan (`409` verified in tests and live demo), and approvals expire after `RECOVERY_APPROVAL_TTL_SECONDS` (`600s`) and are single-use.
5. **Frontend Container & Bundle Secret Isolation:**
   - **Hardening fix applied:** Removed `env_file: - .env` from the `frontend` service in `docker-compose.yml` so server credentials (`POSTGRES_PASSWORD`, `RECOVERY_OPERATOR_TOKEN`, `RECOVERY_EXECUTOR_SHARED_SECRET`, `ADAPTION_API_KEY`) are never passed into the `sentinel-frontend` container environment. Only `VITE_API_BASE_URL`, `VITE_DEMO_SHOP_API_URL`, and `VITE_REFRESH_INTERVAL_MS` are passed.
   - Scanned compiled `frontend/dist/assets/*.js`: `0` configured secret values appear in the client bundle.
6. **CORS & URL/Input Validation:** `Settings.parse_cors_origins` rejects wildcards (`*`) and non-HTTP schemes; unknown preflight origins receive no `Access-Control-Allow-Origin` header. `Settings` validates `http://`/`https://` URLs and `postgresql+psycopg://` database URLs at startup. Metric history queries restrict metrics to `WHITELISTED_METRICS`.
7. **Secrets & Git Hygiene:** Verified via `git ls-files .env .env.*` -> `.env` is ignored by `.gitignore` and has never been committed. Verified API error handlers and status endpoints never expose tokens/keys in responses.
8. **Startup, Migrations & Worker Deduplication:** `postgres` healthcheck gates `backend` and `demo-shop`; `backend` executes `alembic upgrade head` before Uvicorn (`--workers 1`). Partial unique indexes prevent duplicate active incidents (`uq_incidents_active_key`), active investigations (`uq_investigations_active_incident`), concurrent target executions (`uq_recovery_executions_active_target`), active verification runs (`uq_recovery_verifications_active_execution`), and active insights (`uq_operational_insights_active_dedup_key`). Restart cleanup marks interrupted executions/investigations `FAILED`/`INTERRUPTED` rather than blindly retrying, and resumes interrupted `VERIFYING` checks safely.

---

## 4. Explicit Limitations

- **Single-Host / Single-Worker Design:** Both `backend` and `demo-shop` require `--workers 1` due to in-process sliding telemetry windows and fault engines; horizontal scaling is out of scope.
- **Synthetic Incident & Traffic Data:** Historical metrics, incidents, and effectiveness counts come from bounded test runs and Fault Lab simulations rather than external customer workloads.
- **Early Warnings Show `insufficient data` Without Continuous Traffic:** Because statistical early warnings require `>= 6` non-NULL samples in both the recent (`5m`) and earlier (`20m`) windows, `product-api` and `payment-api` latency/error rate warnings naturally report `insufficient data` whenever continuous synthetic traffic (`traffic-generator`) is not running.
- **Metric Retention (`6h`) & Live AI:** Raw `metric_samples` expire after 6 hours; live Adaption AI remains unverified without `ADAPTION_API_KEY`.
- **Verification Timeout Tradeoff:** Stopping Demo Shop immediately after execution yields `FAILED` verification after `180s` (`RECOVERY_VERIFICATION_TIMEOUT_SECONDS`) because continuous transient recovery probes keep evaluating until deadline expiration rather than terminating on a single failed check.
