"""Tests for Phase 6 incident learning, stats, early warnings, dedup, and auth."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.config import Settings
from app.core.database import create_db_engine, create_session_factory
from app.main import create_app
from app.models.incident import Incident, IncidentSeverity, IncidentStatus
from app.models.intelligence import InsightStatus, OperationalInsight
from app.models.investigation import (
    Investigation,
    InvestigationStatus,
    InvestigationTriggerType,
)
from app.models.metric_sample import MetricSample
from app.models.recovery import (
    RecoveryAction,
    RecoveryApproval,
    RecoveryApprovalStatus,
    RecoveryExecution,
    RecoveryExecutionStatus,
    RecoveryPlan,
    RecoveryPlanStatus,
    RecoveryRisk,
    RecoveryVerification,
    RecoveryVerificationStatus,
)
from app.services.intelligence import (
    IntelligenceWorker,
    compute_recovery_effectiveness,
    compute_service_summaries,
    compute_similar_and_recurrence,
    evaluate_early_warnings,
)
from tests.conftest import FakeClock


def _intel_settings(base: Settings, **overrides: Any) -> Settings:
    defaults: dict[str, Any] = {
        "RECOVERY_OPERATOR_TOKEN": "op-secret-phase6",
        "INTELLIGENCE_ENABLED": True,
        "INTELLIGENCE_RECURRENCE_WINDOW_HOURS": 24.0,
        "INTELLIGENCE_WARNING_MIN_SAMPLES": 6,
        "INTELLIGENCE_WARNING_RECENT_MINUTES": 5.0,
        "INTELLIGENCE_WARNING_BASELINE_MINUTES": 20.0,
    }
    defaults.update(overrides)
    return base.model_copy(update=defaults)


def _create_incident_bundle(
    sf: Any,
    *,
    started_at: datetime,
    resolved_at: datetime | None,
    rule_id: str,
    service: str,
    component: str,
    severity: str = "HIGH",
    title: str = "Latency spike",
    inv_summary: str | None = None,
    action: str | None = None,
    exec_status: str | None = None,
    ver_statuses: list[str] | None = None,
) -> int:
    with sf() as s:
        inc = Incident(
            incident_key=f"{rule_id}:{service}:{component}:{int(started_at.timestamp())}",
            rule_id=rule_id,
            title=title,
            description=f"{rule_id} description on {service}",
            severity=severity,
            status=(
                IncidentStatus.RESOLVED.value
                if resolved_at is not None
                else IncidentStatus.OPEN.value
            ),
            affected_service=service,
            affected_component=component,
            started_at=started_at,
            last_observed_at=resolved_at or started_at,
            resolved_at=resolved_at,
        )
        s.add(inc)
        s.flush()
        inv = Investigation(
            incident_id=inc.id,
            provider="local_fallback",
            model="v1",
            status=InvestigationStatus.COMPLETED.value,
            trigger_type=InvestigationTriggerType.AUTOMATIC.value,
            report={
                "summary": inv_summary or f"{rule_id} summary {service}",
                "assessment": {"what_happened": title},
            },
            created_at=started_at,
            completed_at=started_at,
        )
        s.add(inv)
        s.flush()
        if action is not None:
            plan = RecoveryPlan(
                incident_id=inc.id,
                investigation_id=inv.id,
                action=action,
                target="demo-shop" if action != "NO_SAFE_ACTION" else None,
                risk=RecoveryRisk.MEDIUM.value,
                status=(
                    RecoveryPlanStatus.VALIDATED.value
                    if exec_status is not None
                    else RecoveryPlanStatus.REJECTED.value
                ),
                reason="plan reason",
                policy_result={"allowed": exec_status is not None},
                created_at=started_at,
            )
            s.add(plan)
            s.flush()
            if exec_status is not None:
                s.add(
                    RecoveryApproval(
                        plan_id=plan.id,
                        status=RecoveryApprovalStatus.APPROVED.value,
                        actor="op",
                        expires_at=started_at + timedelta(minutes=10),
                        decided_at=started_at,
                        created_at=started_at,
                    )
                )
                latest_v = ver_statuses[-1] if ver_statuses else "NOT_VERIFIED"
                exe = RecoveryExecution(
                    plan_id=plan.id,
                    incident_id=inc.id,
                    action=action,
                    target="demo-shop",
                    status=exec_status,
                    verification_status=latest_v,
                    created_at=started_at,
                )
                s.add(exe)
                s.flush()
                for idx, vst in enumerate(ver_statuses or [], start=1):
                    s.add(
                        RecoveryVerification(
                            execution_id=exe.id,
                            incident_id=inc.id,
                            run_number=idx,
                            status=vst,
                            required_passes=6,
                            current_streak=6 if vst == "VERIFIED" else 0,
                            total_checks=4,
                            passed_checks=4 if vst == "VERIFIED" else 0,
                            deadline_at=started_at + timedelta(minutes=3),
                            completed_at=started_at + timedelta(minutes=1)
                            if vst not in ("PENDING", "VERIFYING")
                            else None,
                            created_at=started_at + timedelta(seconds=idx),
                        )
                    )
        s.commit()
        return inc.id


def test_similarity_ranking_recurrence_and_no_fault_leakage(
    phase2_settings: Settings, clean_sentinel_db: str
) -> None:
    clock = FakeClock(datetime(2026, 6, 1, 18, 0, 0, tzinfo=timezone.utc))
    engine = create_db_engine(phase2_settings)
    sf = create_session_factory(engine)
    settings = _intel_settings(phase2_settings)

    # Exact historical match 2h ago (resolved with START_SERVICE + VERIFIED)
    hist_exact = _create_incident_bundle(
        sf,
        started_at=clock.now() - timedelta(hours=2),
        resolved_at=clock.now() - timedelta(hours=2) + timedelta(seconds=75),
        rule_id="D001",
        service="demo-shop",
        component="demo-shop",
        severity="CRITICAL",
        title="Demo Shop unreachable pg_sleep F001",
        inv_summary="Demo Shop socket closed timeout unresponsive",
        action=RecoveryAction.START_SERVICE.value,
        exec_status=RecoveryExecutionStatus.SUCCEEDED.value,
        ver_statuses=["FAILED", "VERIFIED"],
    )
    # Partial match (same service demo-shop, different rule D004)
    hist_partial = _create_incident_bundle(
        sf,
        started_at=clock.now() - timedelta(hours=3),
        resolved_at=clock.now() - timedelta(hours=3) + timedelta(seconds=120),
        rule_id="D004",
        service="demo-shop",
        component="database",
        severity="HIGH",
        title="DB latency",
    )
    # Unrelated match (different rule, service, component, severity -> filtered out < 0.20)
    _create_incident_bundle(
        sf,
        started_at=clock.now() - timedelta(hours=4),
        resolved_at=clock.now() - timedelta(hours=4) + timedelta(seconds=40),
        rule_id="D003",
        service="payment-api",
        component="payment_api",
        severity="MEDIUM",
        title="Checkout latency",
    )
    # Old same incident outside 24h window (30h ago) -> still similar, NOT counted in 24h recurrence
    hist_old = _create_incident_bundle(
        sf,
        started_at=clock.now() - timedelta(hours=30),
        resolved_at=clock.now() - timedelta(hours=30) + timedelta(seconds=60),
        rule_id="D001",
        service="demo-shop",
        component="demo-shop",
        severity="CRITICAL",
        title="Old Demo Shop unreachable",
    )

    current_id = _create_incident_bundle(
        sf,
        started_at=clock.now(),
        resolved_at=None,
        rule_id="D001",
        service="demo-shop",
        component="demo-shop",
        severity="CRITICAL",
        title="Demo Shop unreachable now",
        inv_summary="Demo Shop socket closed timeout",
    )

    with sf() as s:
        res = compute_similar_and_recurrence(
            s, settings, incident_id=current_id, now=clock.now()
        )
    assert res["is_recurring"] is True
    assert res["recurrence_count"] == 2  # current + hist_exact (hist_old excluded from 24h)
    sim = res["similar_incidents"]
    assert sim[0]["incident_id"] == hist_exact
    assert sim[0]["score"] > sim[1]["score"]
    assert sim[0]["recovery_action"] == RecoveryAction.START_SERVICE.value
    assert sim[0]["execution_status"] == RecoveryExecutionStatus.SUCCEEDED.value
    assert sim[0]["verification_status"] == RecoveryVerificationStatus.VERIFIED.value
    assert sim[0]["resolution_seconds"] == pytest.approx(75.0)
    factors_text = json.dumps([item["matching_factors"] for item in sim]).lower()
    assert "f001" not in factors_text
    assert "pg_sleep" not in factors_text
    assert any(item["incident_id"] == hist_old for item in sim)
    assert all(item["affected_service"] == "demo-shop" for item in sim)  # unrelated payment-api filtered
    engine.dispose()


def test_effectiveness_and_service_summary_incomplete_and_no_history(
    phase2_settings: Settings, clean_sentinel_db: str
) -> None:
    clock = FakeClock(datetime(2026, 6, 1, 18, 0, 0, tzinfo=timezone.utc))
    engine = create_db_engine(phase2_settings)
    sf = create_session_factory(engine)
    settings = _intel_settings(phase2_settings)

    # 1. Empty history returns clean empty structures and no fake 0%/100%
    app = create_app(settings, clock=clock)
    with TestClient(app) as client:
        ov = client.get("/api/v1/intelligence/overview").json()
        assert ov["total_incidents"] == 0
        assert ov["overall_verified_rate"] is None
        assert client.get("/api/v1/intelligence/recovery-effectiveness").json()["items"] == []
        assert client.get("/api/v1/intelligence/services").json()["items"] == []

    # 2. Seed execution with Run1=FAILED, Run2=VERIFIED (counts ONCE using latest Run2=VERIFIED!)
    _create_incident_bundle(
        sf,
        started_at=clock.now() - timedelta(minutes=30),
        resolved_at=clock.now() - timedelta(minutes=28),
        rule_id="D001",
        service="demo-shop",
        component="demo-shop",
        action=RecoveryAction.START_SERVICE.value,
        exec_status=RecoveryExecutionStatus.SUCCEEDED.value,
        ver_statuses=["FAILED", "VERIFIED"],
    )
    # 3. Seed execution still PENDING verification -> finished_verifications stays 1 (not inflated!)
    _create_incident_bundle(
        sf,
        started_at=clock.now() - timedelta(minutes=10),
        resolved_at=None,
        rule_id="D001",
        service="demo-shop",
        component="demo-shop",
        action=RecoveryAction.START_SERVICE.value,
        exec_status=RecoveryExecutionStatus.SUCCEEDED.value,
        ver_statuses=["PENDING"],
    )
    # 4. Seed RESTART_SERVICE with ONLY pending verification -> verified_rate MUST be None ("no data")!
    _create_incident_bundle(
        sf,
        started_at=clock.now() - timedelta(minutes=5),
        resolved_at=None,
        rule_id="D002",
        service="product-api",
        component="product_api",
        action=RecoveryAction.RESTART_SERVICE.value,
        exec_status=RecoveryExecutionStatus.SUCCEEDED.value,
        ver_statuses=["VERIFYING"],
    )

    with sf() as s:
        eff = compute_recovery_effectiveness(s)
        svc = compute_service_summaries(s, settings, now=clock.now())

    by_key = {(i["action"], i["service"]): i for i in eff["items"]}
    start_ds = by_key[(RecoveryAction.START_SERVICE.value, "demo-shop")]
    assert start_ds["executed"] == 2
    assert start_ds["verified"] == 1
    assert start_ds["failed"] == 0  # Latest run for exec1 was VERIFIED!
    assert start_ds["pending"] == 1
    assert start_ds["finished_verifications"] == 1
    assert start_ds["verified_rate"] == 1.0
    assert start_ds["data_label"] == "limited data"

    restart_prod = by_key[(RecoveryAction.RESTART_SERVICE.value, "product-api")]
    assert restart_prod["finished_verifications"] == 0
    assert restart_prod["verified_rate"] is None
    assert restart_prod["data_label"] == "no data"

    svc_map = {s["service"]: s for s in svc["items"]}
    assert svc_map["demo-shop"]["incident_count"] == 2
    assert svc_map["demo-shop"]["recurrences"] == 1
    assert svc_map["demo-shop"]["risk_level"] == "HIGH"  # active CRITICAL incident
    assert svc_map["demo-shop"]["median_resolution_seconds"] == pytest.approx(120.0)
    assert svc_map["product-api"]["verified_rate"] is None
    engine.dispose()


def test_early_warnings_samples_dedup_and_insight_auth(
    phase2_settings: Settings, clean_sentinel_db: str
) -> None:
    clock = FakeClock(datetime(2026, 6, 1, 18, 0, 0, tzinfo=timezone.utc))
    engine = create_db_engine(phase2_settings)
    sf = create_session_factory(engine)
    settings = _intel_settings(phase2_settings)

    # 1. Fewer than 6 baseline/recent samples (including NULLs) -> "insufficient data"
    with sf() as s:
        for i in range(3):
            s.add(
                MetricSample(
                    collected_at=clock.now() - timedelta(minutes=10 - i),
                    metric_name="http_latency_p95_seconds",
                    labels={"service": "product-api"},
                    value=0.10,
                    source="test",
                )
            )
            s.add(
                MetricSample(
                    collected_at=clock.now() - timedelta(minutes=2) + timedelta(seconds=i * 10),
                    metric_name="http_latency_p95_seconds",
                    labels={"service": "product-api"},
                    value=None,
                    source="test",
                )
            )
        s.commit()

        w_insuff = evaluate_early_warnings(s, settings, now=clock.now())
    prod_w = next(
        w for w in w_insuff if w["service"] == "product-api" and w["metric"] == "http_latency_p95_seconds"
    )
    assert prod_w["status"] == "insufficient data"

    # 2. Add 6+ baseline (~0.10s) and 6+ recent (~0.65s < 1.0s threshold) -> "warning" (MODERATE)
    with sf() as s:
        for i in range(8):
            s.add(
                MetricSample(
                    collected_at=clock.now() - timedelta(minutes=15) + timedelta(seconds=i * 30),
                    metric_name="http_latency_p95_seconds",
                    labels={"service": "product-api"},
                    value=0.10,
                    source="test",
                )
            )
        for i in range(6):
            s.add(
                MetricSample(
                    collected_at=clock.now() - timedelta(minutes=3) + timedelta(seconds=i * 20),
                    metric_name="http_latency_p95_seconds",
                    labels={"service": "product-api"},
                    value=0.65,
                    source="test",
                )
            )
        s.commit()

    worker = IntelligenceWorker(settings=settings, session_factory=sf, clock=clock)
    assert worker.refresh_once() >= 1
    # Refresh a second time -> deduplicated cleanly (still exactly 1 ACTIVE row)
    worker.refresh_once()

    with sf() as s:
        active_warnings = list(
            s.scalars(
                select(OperationalInsight).where(
                    OperationalInsight.dedup_key == "early_warning:product-api:http_latency_p95_seconds",
                    OperationalInsight.status == InsightStatus.ACTIVE.value,
                )
            ).all()
        )
        assert len(active_warnings) == 1
        ins_id = active_warnings[0].id
        assert active_warnings[0].level == "MODERATE"

        # DB partial unique index also rejects a second ACTIVE row with same dedup_key
        s.add(
            OperationalInsight(
                type=active_warnings[0].type,
                service="product-api",
                level="MODERATE",
                evidence={},
                explanation="dup",
                status=InsightStatus.ACTIVE.value,
                dedup_key="early_warning:product-api:http_latency_p95_seconds",
                created_at=clock.now(),
                updated_at=clock.now(),
                expires_at=clock.now() + timedelta(minutes=30),
            )
        )
        with pytest.raises(IntegrityError):
            s.commit()
        s.rollback()

    # 3. Acknowledge & dismiss require operator token (401/422) and update status
    app = create_app(settings, clock=clock)
    with TestClient(app) as client:
        assert (
            client.post(
                f"/api/v1/intelligence/insights/{ins_id}/acknowledge",
                json={"actor": "alice"},
            ).status_code
            == 401
        )
        ack_r = client.post(
            f"/api/v1/intelligence/insights/{ins_id}/acknowledge",
            headers={"X-Operator-Token": "op-secret-phase6"},
            json={"actor": "alice"},
        )
        assert ack_r.status_code == 200
        assert ack_r.json()["status"] == "ACKNOWLEDGED"
        assert ack_r.json()["actor"] == "alice"

        dis_r = client.post(
            f"/api/v1/intelligence/insights/{ins_id}/dismiss",
            headers={"X-Operator-Token": "op-secret-phase6"},
            json={"actor": "alice", "reason": "Known canary"},
        )
        assert dis_r.status_code == 200
        assert dis_r.json()["status"] == "DISMISSED"

        # Missing incident on /similar -> 404
        assert client.get("/api/v1/intelligence/incidents/9999/similar").status_code == 404

    engine.dispose()
