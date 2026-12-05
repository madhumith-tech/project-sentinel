# Controlled Recovery with Human Approval — Project Sentinel (Phase 4)

## Overview

Phase 4 adds human-approved, allowlisted container recovery on top of Phase 2 detection and Phase 3 investigation:

`Incident -> COMPLETED Investigation -> Deterministic Recovery Plan -> Policy Check -> Human Approval (X-Operator-Token) -> Internal Docker Executor -> Recorded Audit Result`

Execution records `SUCCEEDED` with `verification_status="NOT_VERIFIED"` solely when Docker completes the action and the target container is reported running. Recovery actions **never** auto-resolve incidents; Phase 2 monitoring and recovery windows continue evaluating normally. Full automated RecoveryProof belongs to Phase 5.

## Supported Actions & Allowlist

| Action | Allowed Target | Pre-State Required | Behavior |
| --- | --- | --- | --- |
| `RESTART_SERVICE` | `demo-shop` | Container `running` | Restarts the running allowlisted Demo Shop application container |
| `START_SERVICE` | `demo-shop` | Container stopped (`exited`/`created`/`dead`) | Starts the stopped allowlisted Demo Shop application container |
| `NO_SAFE_ACTION` | None | Any | Returned when no safe automated action applies (`REJECTED`, not approvable) |

All non-allowlisted containers (`postgres`, `backend`, `frontend`, `recovery-executor`, `traffic-generator`, arbitrary names) and all other Docker operations (`stop`, `remove`, `exec`, `create`, volume/network changes) are strictly forbidden in both Sentinel policy and the internal executor.

## Demo Shop Fault Analysis (`F001`–`F006` + Container Stop)

| Scenario / Fault | How It Works (`demo-shop`) | Primary Rule (`component`) | Deterministic Plan & Rationale |
| --- | --- | --- | --- |
| `F001` Database Latency | In-memory fault injects `SELECT pg_sleep(:seconds)` in Demo Shop DB sessions | `D004` (`database`), correlated `D003` | **`NO_SAFE_ACTION` — manual investigation required.** Restarting/starting an app container cannot safely resolve database contention, and Sentinel never targets databases (`postgres`). |
| `F002` Product API Latency | Non-blocking `asyncio.sleep` on `/api/v1/products*` *(live E2E unverified)* | `D003` (`product_api`) | **`RESTART_SERVICE` (`demo-shop`)** when container is running and no `D004`/`D005` database fault is active (restarting clears hung workers / in-memory Demo Shop state). |
| `F003` Payment API Latency | Non-blocking `asyncio.sleep` on `/api/v1/checkout`, `/api/v1/orders*` | `D003` (`payment_api`) | **`RESTART_SERVICE` (`demo-shop`)** when container is running and no `D004`/`D005` database fault is active. |
| `F004` Product API Error Injection | Returns HTTP 500 on `/api/v1/products*` | `D002` (`product_api`) | **`RESTART_SERVICE` (`demo-shop`)** when container is running and no `D004`/`D005` database fault is active. |
| `F005` Payment API Error Injection | Returns HTTP 500 on `/api/v1/checkout`, `/api/v1/orders*` | `D002` (`payment_api`) | **`RESTART_SERVICE` (`demo-shop`)** when container is running and no `D004`/`D005` database fault is active. |
| `F006` Demo Database Unavailable | Demo Shop DB layer raises HTTP 503 (`health/live` stays up) | `D005` (`database`), correlated `D002` | **`NO_SAFE_ACTION` — manual investigation required.** Sentinel never targets databases, and blocks `RESTART_SERVICE` on correlated `D002` while `D005` is open. |
| Stopped Demo Shop container | Container `sentinel-demo-shop` stopped/exited | `D001` (`demo-shop`) | **`START_SERVICE` (`demo-shop`)** when container is stopped; **`NO_SAFE_ACTION`** if container is already `running`. |

## Safety & Security Controls

1. **Docker Socket Isolation:** `/var/run/docker.sock` is mounted **only** into `sentinel-recovery-executor` (`executor/`). `sentinel-backend` has no Docker socket and communicates only over internal Docker network HTTP using `X-Executor-Secret`. `recovery-executor` publishes **no host port** (`ports:` omitted in `docker-compose.yml`).
2. **Compose Label Resolution:** `recovery-executor` resolves targets strictly by `com.docker.compose.project` and `com.docker.compose.service` labels against its own hardcoded allowlist (`{"demo-shop"}`), without shell commands or arbitrary parameters.
3. **Fail-Closed Operator Auth:** Approve, reject, and execute endpoints require `X-Operator-Token` matching `RECOVERY_OPERATOR_TOKEN` (entered manually in the Incident Detail UI, never baked into `frontend/` build env or logged). When `RECOVERY_OPERATOR_TOKEN` is empty/unset, controlled recovery is completely disabled (`HTTP 503`).
4. **Deterministic Planning & Single-Use Time-Bound Approval:** Plans are derived deterministically from rule ID, component, active DB incidents, and live container state—never parsed from AI report text or Failure Lab state. Each `PENDING` approval expires after `RECOVERY_APPROVAL_TTL_SECONDS` (`600s` default) and supports one single decision and one single execution (`uq_recovery_approvals_plan_id`, `uq_recovery_executions_plan_id`, `uq_recovery_executions_active_target`).
5. **Pre-Execution Re-Check & Non-Retried Execution:** Just before invoking `recovery-executor`, Sentinel re-checks approval status/expiry, unresolved incident status, target allowlist, and live container pre-state. Any mismatch aborts without calling Docker (`FAILED`). Timeouts record `TIMEOUT_OUTCOME_UNKNOWN`; process restart marks leftover `QUEUED`/`RUNNING` executions `FAILED (INTERRUPTED)` without ever retrying.

## Known Limitations

- **Live Adaption AI Unverified:** External Adaption LLM calls have not been verified against a live API key; E2E verification used `local_fallback` (diagnosis accuracy is unmeasured).
- **Log & Free-Text Sanitisation Limits:** Phase 3 strips known fault tokens (`F001`–`F006`, `pg_sleep`, `failure lab`, `fault injection`) and forbidden JSON keys, but arbitrary unstructured free-text secrets outside matched patterns in diagnostic messages cannot be guaranteed 100% sanitised.
- **No Automated Post-Action Health Verification (`RecoveryProof`):** Phase 4 checks only whether Docker restarted/started `demo-shop` cleanly into `running` (`verification_status="NOT_VERIFIED"`). Automated post-recovery SLO/metric verification is deferred to Phase 5.
