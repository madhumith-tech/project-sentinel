# Project Sentinel — Final Live Demo Guide (5–7 Minutes)

This guide walks through the live closed-loop Project Sentinel demonstration against the real Docker Compose stack (no mocks).

## Pre-Flight Checklist (Before Presenting)

1. Confirm all 5 core Compose services are `healthy`:
   ```powershell
   docker compose ps
   docker compose exec backend alembic current   # expect 0006_incident_intelligence (head)
   ```
2. Open the operations dashboard at `http://localhost:5173`:
   - Tab 1: **Overview** (`http://localhost:5173/`) — confirm Sentinel backend & PostgreSQL `healthy`, Demo Shop `ok`, 0 active incidents.
   - Tab 2: **Incidents** (`http://localhost:5173/incidents`) — ready to drill into the live incident detail page.
   - Tab 3: **Intelligence** (`http://localhost:5173/intelligence`) — ready to show historical effectiveness and warnings.
3. Have `.env`'s `RECOVERY_OPERATOR_TOKEN` value copied to your clipboard (never paste or echo it on screen).

---

## Walkthrough Timing (~5–7 Minutes)

### Minute 0–1: System Baseline & Problem Framing
- **Script:** Explain Sentinel's core safety thesis: an incident detector monitors the live Demo Shop (`demo-shop/`), gathers bounded symptom-only evidence, lets AI/fallback advise read-only, restricts mutations to deterministic allowlisted plans behind human operator-token approval, and independently verifies real service health before resolution.
- Start the automated CLI presenter alongside the browser UI:
  ```powershell
  backend\.venv\Scripts\python.exe scripts\demo_sentinel.py
  ```

### Minute 1–2: Bounded Traffic & Outage Detection (`D001`)
- The script confirms Sentinel and Demo Shop readiness, sends bounded traffic (`10` catalog GETs + `2` 404 probes), then runs `docker stop sentinel-demo-shop`.
- In the browser (**Overview**), Demo Shop shifts to unavailable and rule **D001** opens an active `CRITICAL` incident (~20s).
- Open the newly created incident (`/incidents/<id>`) to view its evidence timeline live.

### Minute 2–3: Evidence Collection & Investigation
- After ~20s auto-delay, the investigation moves to `COMPLETED`.
- Point out on both CLI and UI:
  - **Provider transparency:** Shows `provider=local_fallback` (`Local fallback (not AI)`) when `ADAPTION_API_KEY` is empty, or `adaption_ai` if configured.
  - **Symptom-only evidence:** Refs `INV-EV-001`..`INV-EV-006` contain metrics/health/events with fault IDs (`F001`–`F006`) stripped.
  - **No auto-remediation:** Investigation only recommends read-only / approval-gated steps.

### Minute 3–4: Controlled Recovery & Human Approval Gate
- The script creates a deterministic **Recovery Plan** (`START_SERVICE` on `demo-shop`, `VALIDATED` against all 7 policy checks).
- **Security proof live on screen:**
  1. Unauthenticated `POST /execute` is refused (`HTTP 401`).
  2. The CLI pauses for human input: type `approve` and paste the hidden `X-Operator-Token`.
  3. Even with a valid token, pre-approval `POST /execute` is proved refused (`HTTP 409`).
  4. Approval succeeds (`HTTP 200`), execution triggers (`HTTP 202`), and `recovery-executor` starts `sentinel-demo-shop` (`exited` -> `running`).
- Highlight on `/incidents/<id>` that execution `SUCCEEDED` displays **"Executed, recovery not verified"** — execution never implies incident resolution.

### Minute 4–5: Independent Post-Recovery Verification & Resolution
- Observe the streaming verification cycles (`CONTAINER_RUNNING`, `DEMO_SHOP_HEALTH`, `ORIGINAL_RULE_CLEAR`, `NO_RELATED_INCIDENTS`).
- Initial cycles show `DEMO_SHOP_HEALTH` transitioning and `ORIGINAL_RULE_CLEAR` clearing until Sentinel's recovery confirm window (`30s`) + streak (`6/6` consecutive passes) finish (~35s).
- Verification transitions to `VERIFIED` and **only then** Phase 2 transitions the incident to `RESOLVED`.

### Minute 5–6: Historical Learning & Effectiveness (`/intelligence`)
- Inspect the final CLI summary and open `/intelligence`:
  - **Similar Incidents panel** on `/incidents/<id>` shows weighted matching factors (`D001`, `demo-shop`, component, severity), past action (`START_SERVICE`), execution status, verification verdict, and resolution time.
  - **Recovery Effectiveness** explicitly separates execution success (`100%`) from real verified rate (`VERIFIED / finished_verifications`).

### Minute 6–7 (Optional Failure Proof): `--failure` Mode
- To demonstrate that running a container never fakes `VERIFIED`:
  ```powershell
  backend\.venv\Scripts\python.exe scripts\demo_sentinel.py --failure
  ```
- As soon as `START_SERVICE` succeeds, the script stops `sentinel-demo-shop` again; verification fails `CONTAINER_RUNNING` & `ORIGINAL_RULE_CLEAR`, times out at `180s` with verdict **`FAILED`**, leaves the incident **`OPEN`**, and restores healthy state in `finally`.

---

## Presenter Recovery Plan (If Something Fails Live)

| Failure Scenario | Immediate Action |
| :--- | :--- |
| **`sentinel-demo-shop` left stopped or faulted from earlier run** | `docker start sentinel-demo-shop` then `Invoke-RestMethod -Method Post http://localhost:8001/api/v1/faults/reset` (both `demo_sentinel.py` `finally:` and startup cleanup also do this automatically). |
| **Token rejected (`HTTP 401`) at approval prompt** | Confirm `.env` has matching `RECOVERY_OPERATOR_TOKEN` and re-run `scripts\demo_sentinel.py` without trailing whitespace/quotes. |
| **Docker Compose container unhealthy or backend unready** | Run `docker compose restart backend` and verify `docker compose ps` shows all 5 services `(healthy)`. |
| **Active stale incident blocks start** | Ensure `sentinel-demo-shop` is running and healthy, send a couple `GET http://localhost:8001/api/v1/products` requests, and wait up to `35s` for Phase 2's recovery confirmation window to resolve it cleanly. |
| **Adaption AI requested mid-demo without key** | Explicitly state live `ADAPTION_API_KEY` is unconfigured in `.env`; Sentinel safely falls back to clearly labelled `local_fallback` (`Local fallback (not AI)`). |
