# Development Progress — Project Sentinel

## Completed

### Phase 0: Foundation (Complete)
- Sentinel FastAPI backend, PostgreSQL 16 setup, Alembic baseline (`0001_baseline`), dark ops React dashboard, Docker Compose, Pytest + Vitest suites.

### Phase 1: Demo Shop & Controlled Failure Injection (Complete)
- Independent Demo Shop FastAPI service (`demo-shop/`) with `--workers 1`, PostgreSQL schema (`products`, `inventory`, `orders`, `order_items`, `payments`), Alembic migration (`0001_initial_demo_shop`), and idempotent catalog seed (10 products, `SENT-LIM-001` stock 3).
- Transactional checkout (`SELECT ... FOR UPDATE`), `demo_shop_app` DB role isolation, thread-safe failure-injection engine (`F001`–`F006`), Prometheus `/metrics`, symptom-only `/api/v1/diagnostics/events`, bounded traffic generator, and `/shop` + `/failure-lab` UI pages.

### Phase 2: Monitoring, Detection & Incident Management (Complete)
- Async non-overlapping `MetricCollector` polling Demo Shop `/metrics` and `/api/v1/health` over HTTP with sliding rate window, counter-reset detection, linear-interpolated histogram p95s, and batched `metric_samples` retention cleanup.
- Sentinel Alembic migration `0002_monitoring_and_incidents` creating `metric_samples`, `incidents` (with partial unique active `incident_key` index), `incident_events`, and `incident_evidence`.
- Pure threshold rule registry (`D001`–`D006`) with sustain & recovery windows, `D006` suppression during `D004`/`D005`, lifecycle state machine (`OPEN`, `ACKNOWLEDGED`, `RESOLVED`), timeline throttling, and bounded evidence capture.
- Sentinel REST APIs under `/api/v1/monitoring/*` and `/api/v1/incidents/*` plus React Overview, Metrics (Recharts + TanStack Query), Incidents, and Incident Detail pages.
- Reusable end-to-end verification script ([scripts/e2e_detection.py](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/scripts/e2e_detection.py)).

### Phase 3: Adaption AI Incident Investigation (Complete)
- Sentinel Alembic migration `0003_ai_investigations` creating `investigations` (with partial unique active index `uq_investigations_active_incident` on `incident_id`) and `investigation_evidence` (`UniqueConstraint(investigation_id, ref)`).
- Bounded (`<= 24 KB`), symptom-only evidence bundler ([backend/app/services/ai_evidence.py](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/backend/app/services/ai_evidence.py)) stripping fault IDs (`F001`–`F006`), `failure lab`, `pg_sleep`, and credential/token keys, with priority trimming and `NULL`-safe 5m baseline/post-start window summaries.
- `AdaptionProvider` (`/api/v1/chat/completions`, `store=False`, `json_schema` → `json_object` fallback, backoff retries, 1 validation repair retry) and deterministic `LocalFallbackProvider` (`"Local fallback (not AI)"`), guarded by Pydantic schema & ref validation (`requires_approval=True` forced for `MITIGATE`).
- Asynchronous `InvestigationWorker` with concurrency limit (`Semaphore(2)`), startup recovery (`RUNNING` → `INTERRUPTED`, `QUEUED` resumed), auto-investigation delay (`20s`), and `/api/v1/investigations*` + `/api/v1/ai/status` APIs.
- Incident Detail AI Investigation UI panel (`frontend/src/pages/IncidentDetailPage.tsx`) with manual trigger, active polling, cited evidence inspection, fallback badge, and investigation history.

### Phase 4: Controlled Recovery with Human Approval (Complete)
- Sentinel Alembic migration `0004_incident_recoveries` creating `recovery_plans`, `recovery_approvals` (`uq_recovery_approvals_plan_id`), and `recovery_executions` (`uq_recovery_executions_plan_id`, partial unique active target index `uq_recovery_executions_active_target`).
- Deterministic planner and policy engine ([backend/app/services/recovery_planner.py](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/backend/app/services/recovery_planner.py)) supporting only `RESTART_SERVICE` and `START_SERVICE` on allowlisted `demo-shop`, returning `NO_SAFE_ACTION` for database faults (`D004`, `D005`).
- Isolated internal Docker executor ([executor/app/main.py](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/executor/app/main.py)) with no host port, shared secret (`X-Executor-Secret`), hardcoded `demo-shop` allowlist, and Compose label resolution.
- Guarded recovery service & `/api/v1/recovery*` APIs with fail-closed `X-Operator-Token` auth, 10-minute approval expiry, pre-execution state re-checks, unknown-outcome timeout handling, restart `INTERRUPTED` cleanup, and Controlled Recovery UI panel ([frontend/src/components/ControlledRecoveryPanel.tsx](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/frontend/src/components/ControlledRecoveryPanel.tsx)).

### Phase 5: Recovery Verification (Complete)
- Sentinel Alembic migration `0005_recovery_verification` creating `recovery_verifications` (partial unique active index `uq_recovery_verifications_active_execution`, `uq_recovery_verifications_exec_run`) and `verification_observations`.
- Asynchronous `VerificationWorker` ([backend/app/services/recovery_verification.py](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/backend/app/services/recovery_verification.py)) checking container stability via `recovery-executor`, Demo Shop `/api/v1/health`, Phase 2 rule clearance, and absence of newly active related incidents; enforcing `UNKNOWN` on NULL/stale/missing data, streak reset, `VERIFIED` gated on Phase 2 resolution, and terminal verdict precedence (`FAILED` > `INCONCLUSIVE` > `TIMED_OUT`).
- Verification APIs ([backend/app/api/recovery_verification.py](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/backend/app/api/recovery_verification.py)) and side-by-side `RecoveryVerificationPanel` ([frontend/src/components/RecoveryVerificationPanel.tsx](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/frontend/src/components/RecoveryVerificationPanel.tsx)).

### Phase 6: Incident Learning and Early Warnings (Complete)
- Sentinel Alembic migration `0006_incident_intelligence` creating `operational_insights` (`uq_operational_insights_active_dedup_key`).
- Advisory intelligence engine ([backend/app/services/intelligence.py](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/backend/app/services/intelligence.py)): weighted explainable similarity & 24h recurrence, recovery effectiveness with strict execution vs verification separation (`no data` / `limited data`), service risk summary, non-ML statistical early warnings, and 60s background refresh task.
- REST endpoints (`/api/v1/intelligence/*`) + React `IntelligencePage` (`/intelligence`) and `SimilarIncidentsPanel` on `IncidentDetailPage`.

### Phase 7: Final Hardening and Demo Validation (Complete)
- Live interactive presenter demo script ([scripts/demo_sentinel.py](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/scripts/demo_sentinel.py)) supporting both happy-path (`VERIFIED` + `RESOLVED`) and `--failure` verification proofs without auto-approval or secret leakage.
- Bounded load & persisted workflow evaluation script ([scripts/evaluate_performance.py](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/scripts/evaluate_performance.py)).
- Security hardening: removed `env_file: .env` exposure from the `frontend` Compose container, completed `.env.example`, added security regression suite ([backend/tests/test_security_hardening.py](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/backend/tests/test_security_hardening.py)), and fixed frontend 404 route fallback, invalid incident ID handling, and loading-state polish.
- Finalized [README.md](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/README.md), [docs/final-demo-guide.md](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/docs/final-demo-guide.md), and [docs/evaluation-and-security.md](file:///c:/Users/madhu/OneDrive/Desktop/sentinal/docs/evaluation-and-security.md).

## Pending Phases

- **Future / Optional:** Google Cloud Run deployment & live Adaption AI credential verification (`ADAPTION_API_KEY`).
