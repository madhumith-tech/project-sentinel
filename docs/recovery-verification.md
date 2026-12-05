# Recovery Verification — Project Sentinel (Phase 5)

## Overview

Phase 5 completes the closed-loop monitoring and recovery pipeline:

`Detect -> Investigate -> Plan -> Approve -> Execute (SUCCEEDED) -> Verify (PENDING -> VERIFYING -> VERIFIED | FAILED | INCONCLUSIVE | TIMED_OUT)`

Docker completion or a running container **never** automatically marks recovery verified (`SUCCEEDED != VERIFIED`) and **never** resolves incidents directly. `VERIFIED` requires both:
1. `RECOVERY_VERIFICATION_REQUIRED_PASSES` (`6` default) consecutive observation cycles where every check returns `PASS`, and
2. The original incident being resolved (`RESOLVED`) by Phase 2 monitoring and recovery-window rules (`RECOVERY_CONFIRM_SECONDS=30s`).

## Observation Checks (per 5s cycle)

1. **`CONTAINER_RUNNING`** — Read-only container inspection via `recovery-executor` (`GET /containers/{target}`): container exists, `status == "running"`, `restarting == False`, and `StartedAt` matches baseline `StartedAt`. (`backend` never mounts `/var/run/docker.sock`.)
2. **`DEMO_SHOP_HEALTH`** — Probes Demo Shop `GET /api/v1/health`: HTTP `200` with status `ok`/`healthy` (`503`/degraded -> `FAIL`; timeout/network/parse error -> `UNKNOWN`).
3. **`ORIGINAL_RULE_CLEAR`** — Evaluates existing Phase 2 detection rules (`evaluate_all_rules`) and thresholds: latest telemetry must be fresh (not stale), non-`NULL` (`UNKNOWN`), and `CLEAR`.
4. **`NO_RELATED_INCIDENTS`** — Verifies no other active (`OPEN`/`ACKNOWLEDGED`) related incident exists on `demo-shop`, `product-api`, or `payment-api`.

Any `FAIL` or `UNKNOWN` resets `current_streak` to `0`.

## Timeout Finalization Precedence

If `VERIFIED` is not reached before `deadline_at` (`RECOVERY_VERIFICATION_TIMEOUT_SECONDS=180s`):
1. **`FAILED`** — Latest observation cycle contains a `FAIL`, or an earlier cycle passed all 4 checks and later regressed to `FAIL`.
2. **`INCONCLUSIVE`** — No failure occurred, and required evidence is missing or `UNKNOWN` in the latest cycle.
3. **`TIMED_OUT`** — Latest checks are `PASS` without prior regression, but the required streak or Phase 2 incident resolution did not finish before the deadline.

## Configuration & Retries

| Variable | Default | Purpose |
| --- | --- | --- |
| `RECOVERY_VERIFICATION_ENABLED` | `true` | Automatically start verification when an execution reaches `SUCCEEDED` |
| `RECOVERY_VERIFICATION_INTERVAL_SECONDS` | `5` | Seconds between observation cycles |
| `RECOVERY_VERIFICATION_REQUIRED_PASSES` | `6` | Consecutive all-pass observation cycles needed for `VERIFIED` |
| `RECOVERY_VERIFICATION_TIMEOUT_SECONDS` | `180` | Verification run deadline (comfortably > 30s rate + 30s recovery + 30s streak) |
| `RECOVERY_VERIFICATION_MAX_RUNS` | `3` | Maximum verification runs per execution (including retries) |

- **Restart behavior:** Active `PENDING`/`VERIFYING` runs reset `current_streak` to `0` on backend restart and resume the existing run if before `deadline_at` (no duplicate run), or finalize deterministically if past `deadline_at`.
- **Retries (`POST /api/v1/recovery-executions/{id}/verification/retry`):** Require `X-Operator-Token`, are allowed only after a finished non-`VERIFIED` run (`FAILED`, `INCONCLUSIVE`, `TIMED_OUT`) within `MAX_RUNS`, and re-run verification checks only without executing container actions. Any new action requires generating a new Phase 4 plan, policy check, and human approval.
- **Database incidents (`D004`, `D005`):** Phase 4/5 never target or restart databases, and never claim restarting Demo Shop repairs an external database fault.
