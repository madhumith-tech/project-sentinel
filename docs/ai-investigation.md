# AI Incident Investigation — Project Sentinel (Phase 3)

## Overview

Phase 3 adds read-only, bounded AI incident investigation on top of the Phase 2 monitoring and detection pipeline:

1. **Detection (`D001`–`D006`)** opens an incident in the Sentinel PostgreSQL database (`incidents`).
2. **Background Worker (`InvestigationWorker`)**:
   - Auto-investigates new incidents whose `started_at >= process_started_at` once `AI_AUTO_INVESTIGATE_DELAY_SECONDS` (default `20s`) has elapsed so ~20–30s of post-start telemetry and diagnostic events exist.
   - Accepts on-demand triggers via `POST /api/v1/incidents/{id}/investigate` (`202 Accepted`, `409 Conflict` while a `QUEUED` or `RUNNING` investigation already exists, enforced both in service logic and by PostgreSQL partial unique index `uq_investigations_active_incident`).
   - Bounds concurrency with `asyncio.Semaphore(2)` and runs startup recovery (`RUNNING` → `FAILED` with `error_code="INTERRUPTED"`, `QUEUED` → re-queued).
3. **Symptom-Only Sanitised Context (`ai_evidence.py`)**:
   - Builds a `<= 24 KB` (`MAX_AI_CONTEXT_BYTES = 24576`) JSON bundle (`INV-EV-001`..`INV-EV-005`) containing incident metadata + rule threshold, 5m baseline & up to 5m post-start metric summaries (preserving `NULL` counts), latest Demo Shop health & collector freshness, sanitised Demo Shop `/api/v1/diagnostics/events`, recent incident evidence, and declared dependencies.
   - Trims lowest-priority items first if serialized context exceeds 24 KB and records omitted/truncated references in `trimmed_items`.
   - **Zero answer leakage:** strips fault IDs (`F001`–`F006`), `failure lab`, `fault injection`, `pg_sleep`, and secret/token/credential keys before persisting `investigation_evidence` or sending anything to an AI provider. Untrusted text inside diagnostic events is passed as data only with an explicit prompt guardrail.
4. **Provider & Validation (`ai_provider.py`, `schemas/investigations.py`)**:
   - **Adaption AI (`AdaptionProvider`):** OpenAI-compatible `POST {ADAPTION_AI_BASE_URL}/api/v1/chat/completions` with `store=False`, `ADAPTION_AI_MODEL`, trying `response_format={"type": "json_schema", ...}` and falling back to `json_object` on HTTP 400/422. Rejects `finish_reason == "length"`, retries timeouts/`429`/`5xx` with exponential backoff (`AI_MAX_RETRIES`), never retries `401`/`403`, and performs at most 1 repair retry on schema or unknown-reference validation errors.
   - **Local Fallback (`LocalFallbackProvider`):** Used whenever `ADAPTION_AI_ENABLED=false` or `ADAPTION_API_KEY` / `ADAPTION_AI_MODEL` is empty. Produces a deterministic symptom-only summary tagged `provider="local_fallback"` (`"Local fallback (not AI)"` in the UI) with `hypotheses=[]`.
   - **Pydantic Guardrails (`validate_report_payload`):** Rejects unknown evidence refs not present in `allowed_refs` and coerces `requires_approval=True` on every `MITIGATE` recommended action.

## Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `ADAPTION_AI_ENABLED` | `false` | Enable external Adaption AI calls |
| `ADAPTION_API_KEY` | empty | Bearer token for Adaption API (never logged or returned by APIs) |
| `ADAPTION_AI_BASE_URL` | `https://api.prod.adaptionlabs.ai` | Adaption API base URL (validated HTTP/HTTPS) |
| `ADAPTION_AI_MODEL` | empty | Chosen model ID from `GET /api/v1/models` |
| `AI_REQUEST_TIMEOUT_SECONDS` | `60` | Per-request timeout for Adaption completions |
| `AI_MAX_RETRIES` | `2` | Retries on timeout / 429 / 5xx |
| `AI_AUTO_INVESTIGATE` | `true` | Automatically queue investigations for new incidents after delay |
| `AI_AUTO_INVESTIGATE_DELAY_SECONDS` | `20` | Delay after `incident.started_at` before queuing auto-investigation |

Run `python scripts/adaption_smoke_test.py` with `ADAPTION_API_KEY` (and optional `ADAPTION_AI_MODEL`) set to verify live `GET /api/v1/models` discovery and `POST /api/v1/chat/completions`.

## Safety & Operational Limits

- **Read-only & non-blocking:** Phase 3 never executes any recovery action, never modifies Demo Shop, and never auto-acknowledges or auto-resolves incidents. Failures in Adaption AI (such as HTTP 401/429/timeout) mark the investigation `FAILED` without interrupting metric collection or incident detection.
- **No `demo-shop` fault access:** Investigation evidence reads only Sentinel DB tables plus `GET /api/v1/diagnostics/events` when Demo Shop is reachable, reporting `status="unavailable"` honestly when unreachable.
