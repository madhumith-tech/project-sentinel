"""Tests for Phase 3 AI incident investigation: evidence, Adaption provider, worker, and APIs."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.config import Settings
from app.core.database import create_db_engine, create_session_factory
from app.main import create_app
from app.models.incident import (
    EvidenceKind,
    Incident,
    IncidentEvidence,
    IncidentSeverity,
    IncidentStatus,
)
from app.models.investigation import (
    Investigation,
    InvestigationEvidence,
    InvestigationStatus,
    InvestigationTriggerType,
)
from app.models.metric_sample import MetricSample
from app.schemas.investigations import validate_report_payload
from app.services.ai_evidence import MAX_AI_CONTEXT_BYTES, build_investigation_context
from app.services.ai_provider import (
    AIProviderError,
    AdaptionProvider,
    LocalFallbackProvider,
    resolve_ai_provider,
)
from app.services.incidents import process_detection_results
from app.services.investigation_worker import InvestigationWorker
from tests.conftest import FakeClock


def _seed_incident(
    session_factory: Any,
    *,
    started_at: datetime,
    rule_id: str = "D004",
    service: str = "database",
    component: str = "database",
) -> int:
    with session_factory() as session:
        inc = Incident(
            incident_key=f"{rule_id}:{service}:{int(started_at.timestamp())}",
            rule_id=rule_id,
            title="Database latency elevated",
            description="Database p95 exceeded 0.5s.",
            severity=IncidentSeverity.CRITICAL.value,
            status=IncidentStatus.OPEN.value,
            affected_service=service,
            affected_component=component,
            started_at=started_at,
            last_observed_at=started_at,
            peak_value=2.9,
            peak_at=started_at,
        )
        session.add(inc)
        session.flush()
        session.add(
            IncidentEvidence(
                incident_id=inc.id,
                evidence_ref="EV-001",
                kind=EvidenceKind.METRIC_WINDOW.value,
                captured_at=started_at,
                summary="Snapshot at incident start",
                data={"db_query_latency_p95_seconds": 2.4},
            )
        )
        session.commit()
        return inc.id


def _valid_ai_report_dict(ref: str = "INV-EV-001") -> dict[str, Any]:
    return {
        "summary": "Database query p95 latency rose sharply relative to baseline.",
        "assessment": {
            "what_happened": "Database latency elevated across monitored database checks.",
            "affected_service": "database",
            "affected_component": "database",
            "impact": "Slow checkout and product API database operations.",
            "evidence_quality": "GOOD",
        },
        "hypotheses": [
            {
                "description": "Database contention or slow query execution increased p95 latency.",
                "confidence": "HIGH",
                "supporting_refs": [ref],
                "contradicting_refs": [],
                "explanation": "Post-start p95 latency jumped compared to the baseline window.",
                "how_to_verify": "Inspect slow query logs and active database locks.",
            }
        ],
        "alternative_explanations": [
            "Connection pool saturation during a traffic burst."
        ],
        "missing_evidence": ["Database lock table snapshot was not collected."],
        "recommended_actions": [
            {
                "description": "Restart or drain stalled database sessions after review.",
                "type": "MITIGATE",
                "risk_level": "MEDIUM",
                "requires_approval": False,
                "verification_steps": ["Confirm db_query_latency_p95_seconds drops below 0.5s."],
            }
        ],
        "overall_confidence": "HIGH",
    }


def test_evidence_context_windows_nulls_size_limit_and_no_fault_leakage(
    phase2_settings: Settings, clean_sentinel_db: str
) -> None:
    clock = FakeClock(datetime(2026, 6, 1, 12, 10, 0, tzinfo=timezone.utc))
    engine = create_db_engine(phase2_settings)
    sf = create_session_factory(engine)
    started_at = clock.now() - timedelta(minutes=2)

    inc_id = _seed_incident(sf, started_at=started_at)

    with sf() as session:
        # Baseline window samples (-5m to 0m before incident start)
        for offset_min in (4, 3, 2):
            session.add(
                MetricSample(
                    collected_at=started_at - timedelta(minutes=offset_min),
                    metric_name="db_query_latency_p95_seconds",
                    labels={"service": "demo-shop", "fault_name": "F001"},
                    value=0.04,
                    source="test",
                )
            )
        # Incident window samples including explicit NULL (None)
        session.add(
            MetricSample(
                collected_at=started_at + timedelta(seconds=15),
                metric_name="db_query_latency_p95_seconds",
                labels={"service": "demo-shop"},
                value=None,
                source="test",
            )
        )
        session.add(
            MetricSample(
                collected_at=started_at + timedelta(seconds=30),
                metric_name="db_query_latency_p95_seconds",
                labels={"service": "demo-shop"},
                value=2.8,
                source="test",
            )
        )
        # Oversized + leaking IncidentEvidence payload to test trimming and sanitisation
        huge_events = [
            {
                "timestamp": (started_at + timedelta(seconds=i)).isoformat(),
                "level": "ERROR",
                "service": "product-api",
                "message": (
                    f"Failure Lab fault injection F001 pg_sleep timeout bearer secret_tok_{i} "
                    + ("X" * 900)
                ),
                "password": "should-never-leak-password",
                "fault_id": "F001",
            }
            for i in range(40)
        ]
        session.add(
            IncidentEvidence(
                incident_id=inc_id,
                evidence_ref="EV-002",
                kind=EvidenceKind.DIAGNOSTIC_EVENTS.value,
                captured_at=started_at + timedelta(seconds=20),
                summary="Fault F001 injected via Failure Lab with pg_sleep",
                data={
                    "status": "available",
                    "authorization": "Bearer secret123",
                    "events": huge_events,
                },
            )
        )
        session.commit()

        inc = session.get(Incident, inc_id)
        assert inc is not None

        ctx = build_investigation_context(
            session,
            incident=inc,
            settings=phase2_settings,
            now=clock.now(),
            diagnostics_fetcher=lambda _s: {
                "status": "unavailable",
                "reason": "ConnectTimeout",
                "events": [],
            },
        )

    payload_json = json.dumps(ctx.to_prompt_payload(), sort_keys=True)
    assert len(payload_json.encode("utf-8")) <= MAX_AI_CONTEXT_BYTES
    assert ctx.trimmed_items, "Expected oversized evidence to record trimmed_items"

    lowered = payload_json.lower()
    for forbidden in (
        "f001",
        "failure lab",
        "fault injection",
        "pg_sleep",
        "should-never-leak-password",
        "secret123",
    ):
        assert forbidden not in lowered

    ev2 = next(item for item in ctx.items if item.ref == "INV-EV-002")
    inc_stat = next(
        s
        for s in ev2.data["incident_window"]["series"]
        if s["metric_name"] == "db_query_latency_p95_seconds"
    )
    base_stat = next(
        s
        for s in ev2.data["baseline_window"]["series"]
        if s["metric_name"] == "db_query_latency_p95_seconds"
    )
    assert inc_stat["null_count"] >= 1
    assert inc_stat["avg"] == pytest.approx(2.8)
    assert base_stat["avg"] == pytest.approx(0.04)

    ev4 = next(item for item in ctx.items if item.ref == "INV-EV-004")
    assert ev4.data["status"] == "unavailable"
    engine.dispose()


def test_adaption_provider_schema_fallback_retries_and_validation(
    phase2_settings: Settings, clean_sentinel_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _no_sleep(_sec: float) -> None:
        return None

    monkeypatch.setattr(asyncio, "sleep", _no_sleep)

    clock = FakeClock()
    engine = create_db_engine(phase2_settings)
    sf = create_session_factory(engine)
    inc_id = _seed_incident(sf, started_at=clock.now())
    with sf() as session:
        inc = session.get(Incident, inc_id)
        assert inc is not None
        ctx = build_investigation_context(
            session,
            incident=inc,
            settings=phase2_settings,
            now=clock.now(),
            diagnostics_fetcher=lambda _s: {"status": "available", "events": []},
        )

    # Fallback provider resolved when disabled or unconfigured
    disabled_provider = resolve_ai_provider(phase2_settings)
    assert isinstance(disabled_provider, LocalFallbackProvider)
    fallback_result = asyncio.run(disabled_provider.investigate(ctx))
    assert fallback_result.provider == "local_fallback"
    assert fallback_result.report["hypotheses"] == []

    ai_settings = phase2_settings.model_copy(
        update={
            "ADAPTION_AI_ENABLED": True,
            "ADAPTION_API_KEY": "test-adaption-secret-key",
            "ADAPTION_AI_MODEL": "adaption/test-model",
            "AI_MAX_RETRIES": 2,
        }
    )

    # 1) json_schema 400 -> json_object -> 429 retry -> repair invalid ref -> valid report with MITIGATE forced approval
    seen_payloads: list[dict[str, Any]] = []
    call_idx = 0

    def _transport_repair_success(request: httpx.Request) -> httpx.Response:
        nonlocal call_idx
        call_idx += 1
        body = json.loads(request.content.decode("utf-8"))
        seen_payloads.append(body)
        if call_idx == 1:
            assert body["response_format"]["type"] == "json_schema"
            assert body["store"] is False
            return httpx.Response(400, json={"error": "json_schema unsupported"})
        if call_idx == 2:
            assert body["response_format"]["type"] == "json_object"
            return httpx.Response(429, json={"error": "rate_limited"})
        if call_idx == 3:
            # Returns unknown ref to trigger 1 repair retry
            bad = _valid_ai_report_dict(ref="INV-EV-999")
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {"content": json.dumps(bad)},
                        }
                    ]
                },
            )
        # Call 4: repaired valid payload with requires_approval=False on MITIGATE
        good = _valid_ai_report_dict(ref="INV-EV-001")
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": json.dumps(good)},
                    }
                ]
            },
        )

    async def _run_success() -> Any:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(_transport_repair_success)
        ) as client:
            provider = AdaptionProvider(ai_settings, http_client=client)
            return await provider.investigate(ctx)

    result = asyncio.run(_run_success())
    assert call_idx == 4
    assert result.provider == "adaption"
    assert result.report["recommended_actions"][0]["type"] == "MITIGATE"
    assert result.report["recommended_actions"][0]["requires_approval"] is True

    # 2) finish_reason="length" fails cleanly after repair retry without saving
    def _transport_truncated(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "length",
                        "message": {"content": '{"summary": "cut off'},
                    }
                ]
            },
        )

    async def _run_truncated() -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(_transport_truncated)
        ) as client:
            provider = AdaptionProvider(ai_settings, http_client=client)
            await provider.investigate(ctx)

    with pytest.raises(AIProviderError) as exc_info:
        asyncio.run(_run_truncated())
    assert exc_info.value.code == "INVALID_RESPONSE"

    # 3) 401 fails immediately without retrying
    auth_calls = 0

    def _transport_401(_request: httpx.Request) -> httpx.Response:
        nonlocal auth_calls
        auth_calls += 1
        return httpx.Response(401, json={"error": "invalid_api_key"})

    async def _run_401() -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(_transport_401)
        ) as client:
            provider = AdaptionProvider(ai_settings, http_client=client)
            await provider.investigate(ctx)

    with pytest.raises(AIProviderError) as auth_exc:
        asyncio.run(_run_401())
    assert auth_calls == 1
    assert auth_exc.value.code == "AUTH_ERROR"

    # 4) Direct validator rejects unknown refs even on valid structure
    with pytest.raises(ValueError):
        validate_report_payload(_valid_ai_report_dict("INV-EV-404"), {"INV-EV-001"})

    engine.dispose()


def test_investigation_worker_api_recovery_and_auto_delay(
    phase2_settings: Settings, clean_sentinel_db: str
) -> None:
    clock = FakeClock(datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc))
    engine = create_db_engine(phase2_settings)
    sf = create_session_factory(engine)

    # Pre-startup incident (10 minutes BEFORE process startup) must be skipped by auto-investigate
    pre_startup_inc = _seed_incident(
        sf,
        started_at=clock.now() - timedelta(minutes=10),
        rule_id="D002",
        service="product-api",
        component="product_api",
    )

    ai_settings = phase2_settings.model_copy(
        update={
            "ADAPTION_AI_ENABLED": True,
            "ADAPTION_API_KEY": "secret-adaption-key-never-expose",
            "ADAPTION_AI_MODEL": "adaption/mock-model",
            "AI_AUTO_INVESTIGATE": True,
            "AI_AUTO_INVESTIGATE_DELAY_SECONDS": 20.0,
        }
    )

    def _mock_adaption_ok(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": json.dumps(_valid_ai_report_dict("INV-EV-001"))},
                    }
                ]
            },
        )

    release_gate = threading.Event()

    class _GatedProvider:
        provider_name = "adaption"
        model_name = "adaption/mock-model"

        async def investigate(self, context: Any) -> Any:
            await asyncio.to_thread(release_gate.wait, 2.0)
            from app.services.ai_provider import AIProviderResult

            return AIProviderResult(
                provider=self.provider_name,
                model=self.model_name,
                report=validate_report_payload(
                    _valid_ai_report_dict("INV-EV-001"), context.allowed_refs
                ).model_dump(mode="json"),
            )

    app = create_app(
        ai_settings,
        clock=clock,
        diagnostics_fetcher=lambda _s: {"status": "available", "events": []},
        ai_provider_override=_GatedProvider(),
    )

    with TestClient(app) as client:
        # Missing incident -> 404
        assert client.post("/api/v1/incidents/9999/investigate").status_code == 404

        # Status never leaks API key
        status_resp = client.get("/api/v1/ai/status")
        assert status_resp.status_code == 200
        status_json = status_resp.json()
        assert status_json["enabled"] is True
        assert status_json["configured"] is True
        assert status_json["provider"] == "adaption"
        assert "secret-adaption-key-never-expose" not in json.dumps(status_json)

        # Manual trigger -> 202 QUEUED, duplicate -> 409 CONFLICT while gated active
        r1 = client.post(f"/api/v1/incidents/{pre_startup_inc}/investigate")
        assert r1.status_code == 202
        inv_id = r1.json()["id"]
        assert r1.json()["status"] == "QUEUED"
        assert r1.json()["trigger_type"] == "MANUAL"

        r_dup = client.post(f"/api/v1/incidents/{pre_startup_inc}/investigate")
        assert r_dup.status_code == 409

        # Partial unique index at DB level also blocks second active investigation
        with sf() as s:
            s.add(
                Investigation(
                    incident_id=pre_startup_inc,
                    provider="adaption",
                    model="adaption/mock-model",
                    status=InvestigationStatus.RUNNING.value,
                    trigger_type=InvestigationTriggerType.MANUAL.value,
                    created_at=clock.now(),
                )
            )
            with pytest.raises(IntegrityError):
                s.commit()
            s.rollback()

        release_gate.set()
        for _ in range(50):
            cur = client.get(f"/api/v1/investigations/{inv_id}").json()
            if cur["status"] in ("COMPLETED", "FAILED"):
                break
            time.sleep(0.02)

    # Worker unit verification outside TestClient lifespan
    worker = InvestigationWorker(
        settings=ai_settings,
        session_factory=sf,
        clock=clock,
        diagnostics_fetcher=lambda _s: {"status": "available", "events": []},
        ai_http_client=httpx.AsyncClient(
            transport=httpx.MockTransport(_mock_adaption_ok)
        ),
    )
    # Pre-startup incident stays un-investigated automatically
    assert worker.scan_and_enqueue_auto_investigations() == []

    with sf() as s:
        completed = s.get(Investigation, inv_id)
        assert completed is not None
        assert completed.status == InvestigationStatus.COMPLETED.value
        assert completed.report is not None
        ev_rows = list(
            s.scalars(
                select(InvestigationEvidence).where(
                    InvestigationEvidence.investigation_id == inv_id
                )
            ).all()
        )
        assert len(ev_rows) >= 3

    # History preserved on re-investigate + API endpoints return full detail and evidence
    inv2 = worker.enqueue_manual(pre_startup_inc)
    asyncio.run(worker.execute_investigation(inv2.id))
    with TestClient(app) as client:
        hist = client.get(f"/api/v1/incidents/{pre_startup_inc}/investigations").json()
        assert [row["id"] for row in hist] == [inv2.id, inv_id]
        detail = client.get(f"/api/v1/investigations/{inv2.id}")
        assert detail.status_code == 200
        assert detail.json()["status"] == "COMPLETED"
        ev_resp = client.get(f"/api/v1/investigations/{inv2.id}/evidence")
        assert ev_resp.status_code == 200
        assert len(ev_resp.json()["items"]) >= 3
        list_resp = client.get("/api/v1/investigations?limit=10&offset=0")
        assert list_resp.status_code == 200
        assert list_resp.json()["total"] == 2

    # Startup recovery: RUNNING -> FAILED(INTERRUPTED), QUEUED -> resumed
    new_inc = _seed_incident(sf, started_at=clock.now() + timedelta(seconds=1))
    with sf() as s:
        stale_running = Investigation(
            incident_id=pre_startup_inc,
            provider="adaption",
            model="adaption/mock-model",
            status=InvestigationStatus.RUNNING.value,
            trigger_type=InvestigationTriggerType.MANUAL.value,
            created_at=clock.now(),
            started_at=clock.now(),
        )
        s.add(stale_running)
        s.commit()
        stale_id = stale_running.id

    # Auto-investigate skips new_inc before 20s delay, triggers after 20s
    assert worker.scan_and_enqueue_auto_investigations() == []
    clock.advance(25)
    queued_ids = worker.scan_and_enqueue_auto_investigations()
    assert len(queued_ids) == 1
    recovered = worker.recover_on_startup()
    assert queued_ids[0] in recovered

    with sf() as s:
        interrupted = s.get(Investigation, stale_id)
        assert interrupted is not None
        assert interrupted.status == InvestigationStatus.FAILED.value
        assert interrupted.error_code == "INTERRUPTED"

    asyncio.run(worker.execute_investigation(queued_ids[0]))
    with sf() as s:
        auto_done = s.get(Investigation, queued_ids[0])
        assert auto_done is not None
        assert auto_done.status == InvestigationStatus.COMPLETED.value
        assert auto_done.trigger_type == InvestigationTriggerType.AUTOMATIC.value

    engine.dispose()


def test_invalid_adaption_key_never_breaks_phase2_detection(
    phase2_settings: Settings, clean_sentinel_db: str
) -> None:
    clock = FakeClock(datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc))
    engine = create_db_engine(phase2_settings)
    sf = create_session_factory(engine)
    bad_ai_settings = phase2_settings.model_copy(
        update={
            "ADAPTION_AI_ENABLED": True,
            "ADAPTION_API_KEY": "invalid-api-key",
            "ADAPTION_AI_MODEL": "adaption/test-model",
            "AI_AUTO_INVESTIGATE_DELAY_SECONDS": 0.0,
        }
    )

    with sf() as session:
        for i in range(4):
            session.add(
                MetricSample(
                    collected_at=clock.now() + timedelta(seconds=i * 5),
                    metric_name="demo_shop_up",
                    labels={},
                    value=0.0,
                    source="test",
                )
            )
        session.commit()
    clock.advance(15)
    process_detection_results(
        sf,
        settings=bad_ai_settings,
        now=clock.now(),
        diagnostics_fetcher=lambda _s: {"status": "unavailable", "events": []},
    )
    with sf() as session:
        incidents = list(session.scalars(select(Incident)).all())
        assert len(incidents) == 1
        inc_id = incidents[0].id

    worker = InvestigationWorker(
        settings=bad_ai_settings,
        session_factory=sf,
        clock=clock,
        diagnostics_fetcher=lambda _s: {"status": "unavailable", "events": []},
        ai_http_client=httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _req: httpx.Response(401, json={"error": "invalid_api_key"})
            )
        ),
    )
    inv = worker.enqueue_manual(inc_id)
    asyncio.run(worker.execute_investigation(inv.id))

    with sf() as session:
        inc = session.get(Incident, inc_id)
        failed_inv = session.get(Investigation, inv.id)
        assert inc is not None and inc.status == IncidentStatus.OPEN.value
        assert failed_inv is not None
        assert failed_inv.status == InvestigationStatus.FAILED.value
        assert failed_inv.error_code == "AUTH_ERROR"

    engine.dispose()
