# Project Sentinel — Hackathon Presentation & Live Demo Guide (5–7 Minutes)

> Designed for a live judging session against the real 5-container Docker Compose stack (`sentinel-postgres`, `sentinel-backend`, `sentinel-demo-shop`, `sentinel-recovery-executor`, `sentinel-frontend`). Commit reference: `03c81661273d7d77758bf9a9530fcc42cef526da`.

---

## Pre-Demo Verification (Run 5 Minutes Before Judging)

1. Confirm all 5 core Compose services are `healthy` and database schema is at head:
   ```powershell
   docker compose ps
   docker compose exec backend alembic current
   # Expected: 0006_incident_intelligence (head)
   ```
2. Open browser tabs side-by-side at `1280x720` or `1920x1080`:
   - Tab 1: **Overview** (`http://localhost:5173/`)
   - Tab 2: **Incidents** (`http://localhost:5173/incidents`)
   - Tab 3: **Intelligence** (`http://localhost:5173/intelligence`)
3. Have a terminal open at the repo root (`c:\Users\madhu\OneDrive\Desktop\sentinal`) with your `.env` `RECOVERY_OPERATOR_TOKEN` copied to clipboard (never print or show `.env` to judges).
4. Optional warm traffic: keep Demo Shop Storefront (`http://localhost:5173/shop`) or bounded script traffic ready, or let `demo_sentinel.py` drive the traffic step automatically.

---

## 5–7 Minute Presentation & Live Demo Script

### 0:00 – 1:00 | Framing & Baseline Overview (**Slide 1–4** + **Browser Tab 1**)
- **Page Open:** `http://localhost:5173/` (**Overview**).
- **What Happens on Screen:** `Backend Status` = `Healthy`, `PostgreSQL Status` = `Connected`, `Overall Readiness` = `Ready`, `Demo Shop Service Status` = `ok`, `Active Incidents` = `0`.
- **What to Explain:**
  - *"Most monitoring systems stop at alerting, and naive auto-remediation lets LLMs run shell commands or assumes `docker start` means the service recovered."*
  - *"Project Sentinel separates detection, symptom-only investigation, human-approved allowlisted execution, independent post-recovery verification, and historical learning."*
- **Launch the live scripted demo** in your terminal:
  ```powershell
  backend\.venv\Scripts\python.exe scripts\demo_sentinel.py
  ```

---

### 1:00 – 2:15 | Traffic, Fault Outage & Detection (**Step [1/10]–[3/10]** -> **Tab 1 & Tab 2**)
- **Exact Actions (Automated by `demo_sentinel.py`):**
  1. Checks `GET http://localhost:8000/api/v1/health/ready` and `GET http://localhost:8001/api/v1/health` (`demo_shop=healthy`, `stale=False`).
  2. Sends bounded HTTP traffic to Demo Shop (`10` `GET /api/v1/products` + `2` `GET /api/v1/orders/999999`) so Prometheus `/metrics` sliding rate counters advance cleanly.
  3. Runs `docker stop sentinel-demo-shop`.
- **Expected UI / API Change (~17–21s):**
  - Sentinel's in-process `MetricCollector` (5s loop, 3s timeout, **no standalone Prometheus server**) records `demo_shop_up = 0.0` and `component_health = NULL`.
  - After `DETECTION_UNAVAILABLE_SUSTAIN_SECONDS=12s`, Rule **D001** opens an **`OPEN`** `CRITICAL` incident (`Demo Shop service unreachable`).
  - Switch to **Tab 2** (`http://localhost:5173/incidents`), refresh/watch the new `OPEN` D001 row appear, and click into `/incidents/<id>`.

---

### 2:15 – 3:15 | Symptom-Only Investigation (**Step [4/10]** -> **`/incidents/<id>` AI Investigation Panel**)
- **What Happens Automatically (~16–20s post-incident):**
  - `InvestigationWorker` collects bounded (`<= 24 KB`) evidence refs `INV-EV-001`..`INV-EV-006` (stripping any fault IDs `F001`–`F006` or `Failure Lab` mentions) and transitions investigation from `QUEUED` -> `COMPLETED`.
- **What to Show Judges (UI + Terminal):**
  - Point explicitly to the **Provider / Model badge** on `/incidents/<id>`:
    - Because `ADAPTION_API_KEY` is intentionally unset in local judging mode (`ADAPTION_AI_ENABLED=false`), the UI prominently displays `local_fallback` + **`Local fallback (not AI)`** badge.
    - Explain honestly: *"When Adaption AI is not configured, Sentinel never fakes AI output—it labels `local_fallback` transparently as deterministic non-AI triage."*
  - Expand one `INV-EV-*` JSON item to show sanitised telemetry evidence.

---

### 3:15 – 4:30 | Security Gate & Controlled Recovery (**Step [5/10]–[8/10]** -> **Controlled Recovery Panel**)
- **What Happens Automatically + Interactively:**
  1. `demo_sentinel.py` calls `POST /api/v1/incidents/{id}/recovery-plans`. Policy engine deterministically selects **`START_SERVICE`** on **`demo-shop`** with status **`VALIDATED`** (all 7 policy checks `PASS`).
  2. Script calls `POST /execute` **without** `X-Operator-Token` -> refused with **`HTTP 401`**.
  3. Script **pauses** for human approval:
     ```text
     Type 'approve' to approve plan #X (START_SERVICE on demo-shop): approve
     Enter operator token (X-Operator-Token): <paste hidden token>
     ```
  4. Script proves **approval gate even with valid token**: calling `/execute` before `/approve` is refused with **`HTTP 409`** (`Plan has not been approved`).
  5. Script calls `/approve` (`HTTP 200`) then `/execute` (`HTTP 202`). Isolated `sentinel-recovery-executor` (no host port, `X-Executor-Secret`, Docker allowlist) starts `sentinel-demo-shop` (`exited -> running`, `Execution SUCCEEDED`).
- **What to Highlight on UI (`/incidents/<id>`):**
  - Right after execution succeeds, the UI shows badge **`Executed, recovery not verified`** and Verification = **`VERIFYING`**. Incident remains **`OPEN`**.

---

### 4:30 – 5:45 | Independent Verification, Resolution & Learning (**Step [9/10]–[10/10]** -> **Tab 3**)
- **What Happens Over ~35s:**
  - `VerificationWorker` runs 4 independent checks every `5s`:
    1. `CONTAINER_RUNNING` (read-only executor check: `running`, matching baseline `StartedAt`)
    2. `DEMO_SHOP_HEALTH` (`GET http://demo-shop:8001/api/v1/health` -> `HTTP 200 ok`)
    3. `ORIGINAL_RULE_CLEAR` (Phase 2 rule `D001` evaluates `CLEAR`)
    4. `NO_RELATED_INCIDENTS` (`0` active related incidents)
  - Streak builds `1/6` -> ... -> `6/6` alongside Phase 2's `30s` `RECOVERY_CONFIRM_SECONDS` window -> Verification = **`VERIFIED`** and Incident = **`RESOLVED`**.
- **Switch to Tab 3 (`http://localhost:5173/intelligence`) & Similar Incidents Panel:**
  - Show explainable similarity scoring (`rule_id +0.45`, `service +0.30`, `component +0.10`, `severity +0.05`, keyword overlap up to `+0.10`), recurrence badge, and **Recovery Effectiveness** showing `Execution Succeeded` separately from `Verified Rate`.

---

### 5:45 – 7:00 | Failure Proof (`--failure`) or Recap
- **Run `--failure` mode (if timing permits, ~4 min total including 180s timeout, or trigger & walk through first 2 cycles live):**
  ```powershell
  backend\.venv\Scripts\python.exe scripts\demo_sentinel.py --failure
  ```
- **What Happens:** After `START_SERVICE` succeeds (`exited -> running`), the script stops `sentinel-demo-shop` again. Verification cycles show `CONTAINER_RUNNING: FAIL` and `ORIGINAL_RULE_CLEAR: FAIL`; deadline finishes **`FAILED`** (never `VERIFIED`) and Incident stays **`OPEN`**. `finally:` automatically restores healthy state.

---

## Recovery Playbook (If Anything Fails Live)

| Problem | Fast Recovery Action |
| :--- | :--- |
| **`sentinel-demo-shop` stopped or faulted from a prior run** | `docker start sentinel-demo-shop` then `Invoke-RestMethod -Method Post http://localhost:8001/api/v1/faults/reset` (also automatic in `demo_sentinel.py` `finally:`). |
| **`HTTP 401` at operator token prompt** | Verify clipboard matches `.env` `RECOVERY_OPERATOR_TOKEN` with no extra quotes/spaces and re-run `scripts\demo_sentinel.py`. |
| **Stale `OPEN` incident blocks baseline** | Ensure `demo-shop` is running, hit `http://localhost:8001/api/v1/products` a few times, and wait up to `35s` for Phase 2 recovery confirmation. |
| **Database outage (`F006`) shown on Failure Lab (`/failure-lab`)** | Point out that Sentinel intentionally returns **`NO_SAFE_ACTION`** (`REJECTED`) and locks `/approve` & `/execute` (`HTTP 409`) because container restarts cannot fix database failure. Reset fault cleanly in Failure Lab UI. |
| **Network/Docker hiccup prevents live run (Backup Strategy)** | Present recorded metrics and timelines from [evaluation-and-security.md](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/docs/evaluation-and-security.md) (`Happy Run #57: 91.03s`, `#58: 84.06s`; `Failure Run #59: 241.83s`, `#60: 234.07s`), show the live persisted `/incidents`, `/intelligence`, and `/metrics` history already stored in PostgreSQL, and show unit/E2E suite outputs (`37` backend, `18` Demo Shop, `1` executor, `24` frontend, 4 E2E suites passed). |

---

## Complete Verified Command Reference (Actual Existing Scripts)

- `backend\.venv\Scripts\python.exe scripts\demo_sentinel.py` *(Happy-path interactive live closed-loop demo)*
- `backend\.venv\Scripts\python.exe scripts\demo_sentinel.py --failure` *(Verification failure proof despite succeeded execution)*
- `backend\.venv\Scripts\python.exe scripts\e2e_detection.py --baseline-seconds 15` *(Phase 2 `F001`/`F003`/`F004`/`F006` detection & resolution; requires `traffic-generator` profile active)*
- `backend\.venv\Scripts\python.exe scripts\e2e_investigation.py` *(Phase 3 auto/manual investigations, sanitised evidence, `F001`/`F005`/`F006`; requires `traffic-generator` active for `F005`)*
- `backend\.venv\Scripts\python.exe scripts\e2e_recovery.py` *(Phase 4 plan/approval/execution + backend restart persistence)*
- `backend\.venv\Scripts\python.exe scripts\e2e_verification.py` *(Phase 5 Scenarios `A`, `B`, `C`, `D` including backend restart mid-verification)*
- `backend\.venv\Scripts\python.exe scripts\e2e_intelligence.py` *(Phase 6 similarity, recurrence, effectiveness, restart-persisted insights)*
- `backend\.venv\Scripts\python.exe scripts\evaluate_performance.py` *(Bounded API load + persisted DB duration evaluation)*
- `backend\.venv\Scripts\python.exe scripts\adaption_smoke_test.py` *(Checks `ADAPTION_API_KEY`; skips cleanly when unset)*
