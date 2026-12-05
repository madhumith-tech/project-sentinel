"""Tests for Phase 4 controlled recovery: planner, policy, approvals, executor client, and APIs."""

from __future__ import annotations

import asyncio
import json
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
    Incident,
    IncidentEvent,
    IncidentEventType,
    IncidentSeverity,
    IncidentStatus,
)
from app.models.investigation import (
    Investigation,
    InvestigationStatus,
    InvestigationTriggerType,
)
from app.models.recovery import (
    RecoveryAction,
    RecoveryApproval,
    RecoveryApprovalStatus,
    RecoveryExecution,
    RecoveryExecutionStatus,
    RecoveryPlan,
    RecoveryPlanStatus,
    RecoveryVerificationStatus,
)
from app.services.recovery_executor_client import (
    ContainerState,
    ExecutorActionResult,
    ExecutorError,
    HttpRecoveryExecutorClient,
)
from app.services.recovery_service import RecoveryService
from tests.conftest import FakeClock


def _seed_incident_and_investigation(
    sf: Any,
    *,
    now: datetime,
    rule_id: str = "D002",
    service: str = "payment-api",
    component: str = "payment_api",
    incident_status: str = IncidentStatus.OPEN.value,
    inv_status: str = InvestigationStatus.COMPLETED.value,
    provider: str = "local_fallback",
    report: dict[str, Any] | None = None,
) -> tuple[int, int]:
    with sf() as session:
        inc = Incident(
            incident_key=f"{rule_id}:{service}:{component}:{int(now.timestamp())}",
            rule_id=rule_id,
            title=f"Incident {rule_id}",
            description=f"{rule_id} fired on {service}",
            severity=IncidentSeverity.HIGH.value,
            status=incident_status,
            affected_service=service,
            affected_component=component,
            started_at=now - timedelta(minutes=1),
            last_observed_at=now,
            peak_value=1.0,
            peak_at=now,
        )
        session.add(inc)
        session.flush()
        inv = Investigation(
            incident_id=inc.id,
            provider=provider,
            model="deterministic-summary-v1" if provider == "local_fallback" else "mock",
            status=inv_status,
            trigger_type=InvestigationTriggerType.AUTOMATIC.value,
            report=report
            if report is not None
            else (
                {
                    "summary": "Local fallback symptom summary",
                    "assessment": {
                        "what_happened": "Errors observed",
                        "affected_service": service,
                        "affected_component": component,
                        "impact": "Requests failing",
                        "evidence_quality": "GOOD",
                    },
                    "hypotheses": [],
                    "alternative_explanations": [],
                    "missing_evidence": [],
                    "recommended_actions": [],
                    "overall_confidence": "INSUFFICIENT_EVIDENCE",
                }
                if inv_status == InvestigationStatus.COMPLETED.value
                else None
            ),
            created_at=now,
            completed_at=now if inv_status == InvestigationStatus.COMPLETED.value else None,
        )
        session.add(inv)
        session.commit()
        return inc.id, inv.id


class FakeExecutorClient:
    def __init__(
        self,
        *,
        container_status: str = "running",
        exists: bool = True,
        fail_execute: ExecutorError | None = None,
        post_status: str = "running",
    ) -> None:
        self.container_status = container_status
        self.exists = exists
        self.fail_execute = fail_execute
        self.post_status = post_status
        self.execute_calls: list[tuple[str, str]] = []

    async def get_container_state(self, target: str) -> ContainerState:
        return ContainerState(
            target=target,
            exists=self.exists,
            status=self.container_status,
            health="healthy" if self.container_status == "running" else None,
            container_name=f"sentinel-{target}",
            compose_project="sentinal",
            compose_service=target,
        )

    async def execute_action(self, action: str, target: str) -> ExecutorActionResult:
        self.execute_calls.append((action, target))
        if self.fail_execute is not None:
            raise self.fail_execute
        before = (await self.get_container_state(target)).to_dict()
        self.container_status = self.post_status
        after = (await self.get_container_state(target)).to_dict()
        return ExecutorActionResult(
            action=action, target=target, before_state=before, after_state=after
        )


def _recovery_settings(base: Settings, **overrides: Any) -> Settings:
    defaults: dict[str, Any] = {
        "RECOVERY_OPERATOR_TOKEN": "op-secret-token-xyz",
        "RECOVERY_EXECUTOR_URL": "http://executor.test",
        "RECOVERY_EXECUTOR_SHARED_SECRET": "exec-shared-secret",
        "RECOVERY_APPROVAL_TTL_SECONDS": 600,
    }
    defaults.update(overrides)
    return base.model_copy(update=defaults)


def test_planner_safety_no_safe_action_and_local_fallback(
    phase2_settings: Settings, clean_sentinel_db: str
) -> None:
    clock = FakeClock(datetime(2026, 6, 1, 14, 0, 0, tzinfo=timezone.utc))
    engine = create_db_engine(phase2_settings)
    sf = create_session_factory(engine)
    settings = _recovery_settings(phase2_settings)
    fake_exec = FakeExecutorClient(container_status="running")

    # 1. local_fallback report with AI text suggesting postgres must NEVER be parsed
    inc_app, _ = _seed_incident_and_investigation(
        sf,
        now=clock.now(),
        rule_id="D002",
        service="payment-api",
        component="payment_api",
        provider="local_fallback",
        report={
            "summary": "restart postgres immediately and exec shell",
            "assessment": {
                "what_happened": "HTTP 500s on payment-api",
                "affected_service": "payment-api",
                "affected_component": "payment_api",
                "impact": "Checkout errors",
                "evidence_quality": "GOOD",
            },
            "hypotheses": [],
            "alternative_explanations": [],
            "missing_evidence": [],
            "recommended_actions": [
                {
                    "description": "Restart container postgres",
                    "type": "MITIGATE",
                    "risk_level": "HIGH",
                    "requires_approval": True,
                    "verification_steps": [],
                }
            ],
            "overall_confidence": "LOW",
        },
    )
    # 2. Database fault (D004) must yield NO_SAFE_ACTION
    inc_db, _ = _seed_incident_and_investigation(
        sf,
        now=clock.now() + timedelta(seconds=1),
        rule_id="D004",
        service="demo-shop",
        component="database",
    )
    # 3. Incomplete investigation refused (409)
    inc_no_inv, _ = _seed_incident_and_investigation(
        sf,
        now=clock.now() + timedelta(seconds=2),
        rule_id="D003",
        service="product-api",
        component="product_api",
        inv_status=InvestigationStatus.QUEUED.value,
    )
    # 4. D001 with stopped container yields START_SERVICE; with running container yields NO_SAFE_ACTION
    inc_down, _ = _seed_incident_and_investigation(
        sf,
        now=clock.now() + timedelta(seconds=3),
        rule_id="D001",
        service="demo-shop",
        component="demo-shop",
    )

    app = create_app(settings, clock=clock, recovery_executor_client=fake_exec)
    with TestClient(app) as client:
        # Incomplete investigation -> 409
        assert client.post(f"/api/v1/incidents/{inc_no_inv}/recovery-plans").status_code == 409
        # Missing incident -> 404
        assert client.post("/api/v1/incidents/9999/recovery-plans").status_code == 404

        # D004 -> NO_SAFE_ACTION, status=REJECTED
        r_db = client.post(f"/api/v1/incidents/{inc_db}/recovery-plans")
        assert r_db.status_code == 201
        db_plan = r_db.json()
        assert db_plan["action"] == RecoveryAction.NO_SAFE_ACTION.value
        assert db_plan["target"] is None
        assert db_plan["status"] == RecoveryPlanStatus.REJECTED.value
        assert "manual investigation required" in db_plan["reason"].lower()

        # Because D004 is OPEN above, correlated D002 on inc_app also gets NO_SAFE_ACTION!
        r_corr = client.post(f"/api/v1/incidents/{inc_app}/recovery-plans")
        assert r_corr.status_code == 201
        assert r_corr.json()["action"] == RecoveryAction.NO_SAFE_ACTION.value

        # Resolve D004 manually in DB so inc_app can safely plan RESTART_SERVICE on demo-shop
        with sf() as s:
            d004 = s.get(Incident, inc_db)
            assert d004 is not None
            d004.status = IncidentStatus.RESOLVED.value
            d004.resolved_at = clock.now()
            s.commit()

        r_app = client.post(f"/api/v1/incidents/{inc_app}/recovery-plans")
        assert r_app.status_code == 201
        app_plan = r_app.json()
        assert app_plan["action"] == RecoveryAction.RESTART_SERVICE.value
        assert app_plan["target"] == "demo-shop"
        assert app_plan["status"] == RecoveryPlanStatus.VALIDATED.value
        assert app_plan["approval"]["status"] == RecoveryApprovalStatus.PENDING.value

        # D001 while container is RUNNING -> NO_SAFE_ACTION
        r_d001_running = client.post(f"/api/v1/incidents/{inc_down}/recovery-plans")
        assert r_d001_running.status_code == 201
        assert r_d001_running.json()["action"] == RecoveryAction.NO_SAFE_ACTION.value

        # D001 while container is STOPPED ('exited') -> START_SERVICE
        fake_exec.container_status = "exited"
        r_d001_stopped = client.post(f"/api/v1/incidents/{inc_down}/recovery-plans")
        assert r_d001_stopped.status_code == 201
        assert r_d001_stopped.json()["action"] == RecoveryAction.START_SERVICE.value
        assert r_d001_stopped.json()["target"] == "demo-shop"
        assert r_d001_stopped.json()["status"] == RecoveryPlanStatus.VALIDATED.value

    engine.dispose()


def test_auth_disabled_rejection_expiry_and_duplicate_guards(
    phase2_settings: Settings, clean_sentinel_db: str
) -> None:
    clock = FakeClock(datetime(2026, 6, 1, 14, 0, 0, tzinfo=timezone.utc))
    engine = create_db_engine(phase2_settings)
    sf = create_session_factory(engine)
    inc_id, _ = _seed_incident_and_investigation(sf, now=clock.now())
    fake_exec = FakeExecutorClient(container_status="running")

    # 1. When RECOVERY_OPERATOR_TOKEN is unset, recovery is disabled (503)
    disabled_app = create_app(
        _recovery_settings(phase2_settings, RECOVERY_OPERATOR_TOKEN=""),
        clock=clock,
        recovery_executor_client=fake_exec,
    )
    with TestClient(disabled_app) as client:
        st = client.get("/api/v1/recovery/status").json()
        assert st["enabled"] is False
        assert client.post(f"/api/v1/incidents/{inc_id}/recovery-plans").status_code == 503

    settings = _recovery_settings(phase2_settings)
    app = create_app(settings, clock=clock, recovery_executor_client=fake_exec)
    headers_ok = {"X-Operator-Token": "op-secret-token-xyz"}
    headers_bad = {"X-Operator-Token": "wrong-token"}

    with TestClient(app) as client:
        status_json = client.get("/api/v1/recovery/status").json()
        assert status_json["enabled"] is True
        assert "op-secret-token-xyz" not in json.dumps(status_json)
        assert "exec-shared-secret" not in json.dumps(status_json)

        p1 = client.post(f"/api/v1/incidents/{inc_id}/recovery-plans").json()
        p1_id = p1["id"]

        # Unauthenticated execute/approve/reject -> 401
        assert (
            client.post(f"/api/v1/recovery-plans/{p1_id}/approve", json={"actor": "alice"}).status_code
            == 401
        )
        assert (
            client.post(
                f"/api/v1/recovery-plans/{p1_id}/approve",
                headers=headers_bad,
                json={"actor": "alice"},
            ).status_code
            == 401
        )
        assert (
            client.post(
                f"/api/v1/recovery-plans/{p1_id}/execute",
                headers=headers_bad,
                json={"actor": "alice"},
            ).status_code
            == 401
        )

        # Validation error (blank actor) -> 422
        assert (
            client.post(
                f"/api/v1/recovery-plans/{p1_id}/approve",
                headers=headers_ok,
                json={"actor": "   "},
            ).status_code
            == 422
        )

        # Execution without approval refused -> 409
        assert (
            client.post(
                f"/api/v1/recovery-plans/{p1_id}/execute",
                headers=headers_ok,
                json={"actor": "alice"},
            ).status_code
            == 409
        )

        # Reject p1 -> marks REJECTED and blocks subsequent approve/execute (409)
        rej = client.post(
            f"/api/v1/recovery-plans/{p1_id}/reject",
            headers=headers_ok,
            json={"actor": "alice", "reason": "Waiting for maintenance window"},
        )
        assert rej.status_code == 200
        assert rej.json()["approval"]["status"] == RecoveryApprovalStatus.REJECTED.value
        assert rej.json()["status"] == RecoveryPlanStatus.REJECTED.value
        assert (
            client.post(
                f"/api/v1/recovery-plans/{p1_id}/approve",
                headers=headers_ok,
                json={"actor": "bob"},
            ).status_code
            == 409
        )

        # Plan 2: expire approval after 10 minutes
        p2_id = client.post(f"/api/v1/incidents/{inc_id}/recovery-plans").json()["id"]
        clock.advance(601)
        exp_resp = client.post(
            f"/api/v1/recovery-plans/{p2_id}/approve",
            headers=headers_ok,
            json={"actor": "alice"},
        )
        assert exp_resp.status_code == 409
        assert (
            client.get(f"/api/v1/recovery-plans/{p2_id}").json()["approval"]["status"]
            == RecoveryApprovalStatus.EXPIRED.value
        )

        # Plan 3: duplicate approve refused, and DB enforces single approval per plan
        p3_id = client.post(f"/api/v1/incidents/{inc_id}/recovery-plans").json()["id"]
        ok_app = client.post(
            f"/api/v1/recovery-plans/{p3_id}/approve",
            headers=headers_ok,
            json={"actor": "alice", "reason": "Approved restart"},
        )
        assert ok_app.status_code == 200
        assert (
            client.post(
                f"/api/v1/recovery-plans/{p3_id}/approve",
                headers=headers_ok,
                json={"actor": "bob"},
            ).status_code
            == 409
        )

        with sf() as s:
            s.add(
                RecoveryApproval(
                    plan_id=p3_id,
                    status=RecoveryApprovalStatus.PENDING.value,
                    expires_at=clock.now() + timedelta(minutes=10),
                    created_at=clock.now(),
                )
            )
            with pytest.raises(IntegrityError):
                s.commit()
            s.rollback()

    engine.dispose()


def test_execution_lifecycle_state_change_timeout_docker_failure_and_interrupted(
    phase2_settings: Settings, clean_sentinel_db: str
) -> None:
    clock = FakeClock(datetime(2026, 6, 1, 15, 0, 0, tzinfo=timezone.utc))
    engine = create_db_engine(phase2_settings)
    sf = create_session_factory(engine)
    settings = _recovery_settings(phase2_settings)
    inc_id, _ = _seed_incident_and_investigation(
        sf, now=clock.now(), rule_id="D001", service="demo-shop", component="demo-shop"
    )
    fake_exec = FakeExecutorClient(container_status="exited", post_status="running")
    svc = RecoveryService(
        settings=settings, session_factory=sf, clock=clock, executor_client=fake_exec
    )

    # 1. Happy path START_SERVICE: plan -> approve -> enqueue -> execute -> SUCCEEDED (NOT_VERIFIED)
    plan1 = asyncio.run(svc.generate_plan(inc_id))
    assert plan1.action == RecoveryAction.START_SERVICE.value
    svc.approve_plan(
        plan1.id, actor="operator-1", reason="Start stopped container", token_header="op-secret-token-xyz"
    )
    exec1 = asyncio.run(
        svc.enqueue_execution(plan1.id, actor="operator-1", token_header="op-secret-token-xyz")
    )
    assert exec1.status == RecoveryExecutionStatus.QUEUED.value

    # Duplicate plan execution blocked (409) & concurrent execution on same target blocked (409)
    with pytest.raises(Exception):
        asyncio.run(
            svc.enqueue_execution(plan1.id, actor="operator-1", token_header="op-secret-token-xyz")
        )

    plan2 = asyncio.run(svc.generate_plan(inc_id))  # container still exited right now
    svc.approve_plan(
        plan2.id, actor="operator-1", reason="Second plan", token_header="op-secret-token-xyz"
    )
    with pytest.raises(Exception):
        # Active execution already QUEUED for target 'demo-shop'
        asyncio.run(
            svc.enqueue_execution(plan2.id, actor="operator-1", token_header="op-secret-token-xyz")
        )

    asyncio.run(svc.execute_execution(exec1.id))
    with sf() as s:
        e1 = s.get(RecoveryExecution, exec1.id)
        inc_after = s.get(Incident, inc_id)
        events = list(
            s.scalars(
                select(IncidentEvent)
                .where(IncidentEvent.incident_id == inc_id)
                .order_by(IncidentEvent.id.asc())
            ).all()
        )
        assert e1 is not None
        assert e1.status == RecoveryExecutionStatus.SUCCEEDED.value
        assert e1.verification_status == RecoveryVerificationStatus.NOT_VERIFIED.value
        assert e1.before_state["status"] == "exited"
        assert e1.after_state["status"] == "running"
        # Recovery NEVER resolves the incident on its own
        assert inc_after is not None and inc_after.status == IncidentStatus.OPEN.value
        event_types = [ev.event_type for ev in events]
        assert IncidentEventType.RECOVERY_PLANNED.value in event_types
        assert IncidentEventType.RECOVERY_APPROVED.value in event_types
        assert IncidentEventType.RECOVERY_STARTED.value in event_types
        assert IncidentEventType.RECOVERY_SUCCEEDED.value in event_types

    # 2. Pre-state changed before execution -> FAILED (STATE_CHANGED_BEFORE_EXECUTION), executor NOT called
    # plan2 wants START_SERVICE (requires stopped), container is now 'running', so swap to RESTART_SERVICE plan3
    inc_err, _ = _seed_incident_and_investigation(
        sf,
        now=clock.now() + timedelta(minutes=1),
        rule_id="D002",
        service="payment-api",
        component="payment_api",
    )
    plan3 = asyncio.run(svc.generate_plan(inc_err))
    assert plan3.action == RecoveryAction.RESTART_SERVICE.value
    svc.approve_plan(
        plan3.id, actor="operator-1", reason="Restart app", token_header="op-secret-token-xyz"
    )
    exec3 = asyncio.run(
        svc.enqueue_execution(plan3.id, actor="operator-1", token_header="op-secret-token-xyz")
    )
    calls_before = len(fake_exec.execute_calls)
    fake_exec.container_status = "exited"  # State changes right before running!
    asyncio.run(svc.execute_execution(exec3.id))
    assert len(fake_exec.execute_calls) == calls_before
    with sf() as s:
        e3 = s.get(RecoveryExecution, exec3.id)
        assert e3 is not None
        assert e3.status == RecoveryExecutionStatus.FAILED.value
        assert e3.error_code == "STATE_CHANGED_BEFORE_EXECUTION"

    # 3. Docker failure & Timeout outcome unknown via real HttpRecoveryExecutorClient
    fake_exec_fail = FakeExecutorClient(
        container_status="running",
        fail_execute=ExecutorError("DOCKER_ACTION_FAILED", "Docker daemon error", status_code=502),
    )
    svc_fail = RecoveryService(
        settings=settings, session_factory=sf, clock=clock, executor_client=fake_exec_fail
    )
    plan4 = asyncio.run(svc_fail.generate_plan(inc_err))
    svc_fail.approve_plan(plan4.id, actor="op", reason=None, token_header="op-secret-token-xyz")
    exec4 = asyncio.run(svc_fail.enqueue_execution(plan4.id, actor="op", token_header="op-secret-token-xyz"))
    asyncio.run(svc_fail.execute_execution(exec4.id))
    assert len(fake_exec_fail.execute_calls) == 1  # No automatic retries
    with sf() as s:
        e4 = s.get(RecoveryExecution, exec4.id)
        assert e4 is not None and e4.status == RecoveryExecutionStatus.FAILED.value
        assert e4.error_code == "DOCKER_ACTION_FAILED"

    # Timeout via HttpRecoveryExecutorClient -> TIMEOUT_OUTCOME_UNKNOWN, no retries
    exec_http_calls = 0

    def _timeout_transport(request: httpx.Request) -> httpx.Response:
        nonlocal exec_http_calls
        if request.url.path.startswith("/containers/"):
            return httpx.Response(
                200,
                json={"target": "demo-shop", "exists": True, "status": "running"},
            )
        exec_http_calls += 1
        raise httpx.ReadTimeout("timed out", request=request)

    async def _run_timeout_test() -> int:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(_timeout_transport)
        ) as http_client:
            http_exec = HttpRecoveryExecutorClient(settings, http_client=http_client)
            svc_to = RecoveryService(
                settings=settings, session_factory=sf, clock=clock, executor_client=http_exec
            )
            plan5 = await svc_to.generate_plan(inc_err)
            svc_to.approve_plan(plan5.id, actor="op", reason=None, token_header="op-secret-token-xyz")
            exec5 = await svc_to.enqueue_execution(plan5.id, actor="op", token_header="op-secret-token-xyz")
            await svc_to.execute_execution(exec5.id)
            return exec5.id

    exec5_id = asyncio.run(_run_timeout_test())
    assert exec_http_calls == 1
    with sf() as s:
        e5 = s.get(RecoveryExecution, exec5_id)
        assert e5 is not None and e5.status == RecoveryExecutionStatus.FAILED.value
        assert e5.error_code == "TIMEOUT_OUTCOME_UNKNOWN"
        assert "unknown" in (e5.error_message or "").lower()

        # Blocked target guard in HttpRecoveryExecutorClient
        async def _check_blocked() -> None:
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(
                    lambda _r: httpx.Response(403, json={"detail": "Not allowlisted"})
                )
            ) as hc:
                c = HttpRecoveryExecutorClient(settings, http_client=hc)
                await c.get_container_state("postgres")

        with pytest.raises(ExecutorError) as exc_blk:
            asyncio.run(_check_blocked())
        assert exc_blk.value.code == "TARGET_NOT_ALLOWLISTED"

    # 4. Restart recovery: leftover RUNNING -> FAILED (INTERRUPTED)
    plan6 = asyncio.run(svc_fail.generate_plan(inc_err))
    svc_fail.approve_plan(plan6.id, actor="op", reason=None, token_header="op-secret-token-xyz")
    with sf() as s:
        stale_exec = RecoveryExecution(
            plan_id=plan6.id,
            incident_id=inc_err,
            action=RecoveryAction.RESTART_SERVICE.value,
            target="demo-shop",
            status=RecoveryExecutionStatus.RUNNING.value,
            started_at=clock.now(),
            created_at=clock.now(),
        )
        s.add(stale_exec)
        s.commit()
        stale_id = stale_exec.id

    interrupted = svc_fail.recover_on_startup()
    assert interrupted == 1
    with sf() as s:
        row = s.get(RecoveryExecution, stale_id)
        assert row is not None
        assert row.status == RecoveryExecutionStatus.FAILED.value
        assert row.error_code == "INTERRUPTED"

    # 5. Audit & listing HTTP endpoints return full history cleanly
    app = create_app(settings, clock=clock, recovery_executor_client=fake_exec)
    with TestClient(app) as client:
        plan_list = client.get(f"/api/v1/incidents/{inc_err}/recovery-plans")
        assert plan_list.status_code == 200
        assert len(plan_list.json()) >= 4

        exec_list = client.get(f"/api/v1/recovery-plans/{plan1.id}/executions")
        assert exec_list.status_code == 200
        assert len(exec_list.json()) == 1
        assert exec_list.json()[0]["status"] == RecoveryExecutionStatus.SUCCEEDED.value
        assert exec_list.json()[0]["verification_status"] == RecoveryVerificationStatus.NOT_VERIFIED.value

        all_rec = client.get("/api/v1/recoveries?limit=20&offset=0")
        assert all_rec.status_code == 200
        assert all_rec.json()["total"] >= 4
        assert "op-secret-token-xyz" not in json.dumps(all_rec.json())

    engine.dispose()


def test_deactivate_fault_autonomous_mode_journey_and_verification_metrics(
    phase2_settings: Settings, clean_sentinel_db: str
) -> None:
    clock = FakeClock(datetime(2026, 6, 1, 16, 0, 0, tzinfo=timezone.utc))
    engine = create_db_engine(phase2_settings)
    sf = create_session_factory(engine)
    inc_db, _ = _seed_incident_and_investigation(
        sf,
        now=clock.now(),
        rule_id="D004",
        service="demo-shop",
        component="database",
    )

    from app.models.metric_sample import MetricSample
    from app.services.detection import compute_anomaly_stats
    from app.services.recovery_planner import plan_deterministic_recovery
    from app.services.recovery_service import RecoveryService

    with sf() as s:
        for i in range(6):
            s.add(
                MetricSample(
                    collected_at=clock.now() - timedelta(minutes=10 - i),
                    metric_name="db_health_latency_ms",
                    labels={},
                    value=5.0 + (i % 2),
                    source="test",
                )
            )
        s.add(
            MetricSample(
                collected_at=clock.now() + timedelta(seconds=5),
                metric_name="db_health_latency_ms",
                labels={},
                value=2100.0,
                source="test",
            )
        )
        s.commit()

        stats = compute_anomaly_stats(
            s,
            metric_name="db_health_latency_ms",
            affected_service="demo-shop",
            now=clock.now() + timedelta(seconds=5),
            observed_value=2100.0,
            threshold=500.0,
        )
        assert stats["detection_method"] == "threshold + statistical_zscore"
        assert stats["z_score"] is not None and stats["z_score"] > 3.0
        assert 0.0 < stats["anomaly_score"] <= 1.0

    settings = _recovery_settings(phase2_settings)
    fake_exec = FakeExecutorClient(container_status="running")
    deactivated: list[str] = []

    async def _active_faults() -> list[dict[str, object]]:
        return [{"id": "F001", "name": "Database Latency", "enabled": True}]

    async def _deactivate(fault_id: str) -> dict[str, object]:
        deactivated.append(fault_id)
        return {"fault": {"id": fault_id, "enabled": False}}

    svc = RecoveryService(
        settings=settings,
        session_factory=sf,
        clock=clock,
        executor_client=fake_exec,
        active_faults_fetcher=_active_faults,
        fault_deactivator=_deactivate,
    )

    # Without active_faults -> NO_SAFE_ACTION (preserves safety unit invariant)
    with sf() as s:
        inc = s.get(Incident, inc_db)
        inv = s.scalars(select(Investigation).where(Investigation.incident_id == inc_db)).first()
        assert inc is not None and inv is not None
        no_fault_decision = plan_deterministic_recovery(
            settings=settings,
            incident=inc,
            investigation=inv,
            active_incidents=[inc],
            container_state=ContainerState(target="demo-shop", exists=True, status="running"),
            active_faults=None,
        )
        assert no_fault_decision.action == RecoveryAction.NO_SAFE_ACTION

    # Enable autonomous mode and process LOW-risk DEACTIVATE_FAULT
    svc.set_autonomous_mode(enabled=True, actor="sec-op", token_header="op-secret-token-xyz")
    handled = asyncio.run(svc.process_autonomous_remediations())
    assert handled == 1

    queued_id = svc._queue.get_nowait()
    asyncio.run(svc.execute_execution(queued_id))
    assert deactivated == ["F001"]

    app = create_app(settings, clock=clock, recovery_executor_client=fake_exec)
    with TestClient(app) as client:
        # Mode endpoint requires valid operator token
        assert (
            client.post("/api/v1/recovery/mode", json={"autonomous_enabled": False, "actor": "op"}).status_code
            == 401
        )
        mode_res = client.post(
            "/api/v1/recovery/mode",
            headers={"X-Operator-Token": "op-secret-token-xyz"},
            json={"autonomous_enabled": True, "actor": "op"},
        )
        assert mode_res.status_code == 200
        assert mode_res.json()["autonomous_mode_enabled"] is True

        journey = client.get(f"/api/v1/incidents/{inc_db}/journey")
        assert journey.status_code == 200
        stages = journey.json()["stages"]
        assert len(stages) == 11
        by_key = {st["key"]: st for st in stages}
        assert by_key["REMEDIATION_PLANNED"]["status"] == "COMPLETED"
        assert by_key["HUMAN_APPROVAL"]["status"] == "COMPLETED"
        assert by_key["REMEDIATION_EXECUTED"]["status"] == "COMPLETED"

        ver = client.get(f"/api/v1/incidents/{inc_db}/verification")
        assert ver.status_code == 200
        assert ver.json()["execution_action"] == "DEACTIVATE_FAULT"
        assert "before_after_metrics" in ver.json()

    engine.dispose()
