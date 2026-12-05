"""Tests for Phase 5 post-recovery verification: checks, streaks, verdicts, retries, and recovery."""

from __future__ import annotations

import asyncio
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
from app.models.investigation import (
    Investigation,
    InvestigationStatus,
    InvestigationTriggerType,
)
from app.models.metric_sample import MetricSample
from app.models.recovery import (
    ObservationResult,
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
    VerificationCheckType,
)
from app.services.recovery_executor_client import ContainerState, ExecutorActionResult
from app.services.recovery_service import RecoveryService
from app.services.recovery_verification import VerificationWorker
from tests.conftest import FakeClock


def _seed_incident_with_execution(
    sf: Any,
    *,
    now: datetime,
    rule_id: str = "D001",
    service: str = "demo-shop",
    component: str = "demo-shop",
    exec_status: str = RecoveryExecutionStatus.SUCCEEDED.value,
    started_at_str: str = "2026-06-01T16:00:00Z",
) -> tuple[int, int]:
    with sf() as s:
        inc = Incident(
            incident_key=f"{rule_id}:{service}:{component}",
            rule_id=rule_id,
            title=f"Incident {rule_id}",
            description=f"{rule_id} fired on {service}",
            severity=IncidentSeverity.CRITICAL.value,
            status=IncidentStatus.OPEN.value,
            affected_service=service,
            affected_component=component,
            started_at=now - timedelta(minutes=2),
            last_observed_at=now,
            peak_value=0.0,
            peak_at=now,
        )
        s.add(inc)
        s.flush()
        inv = Investigation(
            incident_id=inc.id,
            provider="local_fallback",
            model="deterministic-summary-v1",
            status=InvestigationStatus.COMPLETED.value,
            trigger_type=InvestigationTriggerType.AUTOMATIC.value,
            report={"summary": "summary"},
            created_at=now,
            completed_at=now,
        )
        s.add(inv)
        s.flush()
        plan = RecoveryPlan(
            incident_id=inc.id,
            investigation_id=inv.id,
            action=RecoveryAction.START_SERVICE.value,
            target="demo-shop",
            risk=RecoveryRisk.MEDIUM.value,
            status=RecoveryPlanStatus.VALIDATED.value,
            reason="Start stopped container",
            policy_result={"allowed": True},
            created_at=now,
        )
        s.add(plan)
        s.flush()
        s.add(
            RecoveryApproval(
                plan_id=plan.id,
                status=RecoveryApprovalStatus.APPROVED.value,
                actor="op",
                reason="ok",
                expires_at=now + timedelta(minutes=10),
                decided_at=now,
                created_at=now,
            )
        )
        after = (
            {
                "target": "demo-shop",
                "exists": True,
                "status": "running",
                "started_at": started_at_str,
                "restarting": False,
                "restart_count": 0,
            }
            if exec_status == RecoveryExecutionStatus.SUCCEEDED.value
            else None
        )
        exe = RecoveryExecution(
            plan_id=plan.id,
            incident_id=inc.id,
            action=RecoveryAction.START_SERVICE.value,
            target="demo-shop",
            status=exec_status,
            before_state={"target": "demo-shop", "exists": True, "status": "exited"},
            after_state=after,
            started_at=now,
            completed_at=now,
            verification_status="NOT_VERIFIED",
            created_at=now,
        )
        s.add(exe)
        s.commit()
        return inc.id, exe.id


def _insert_clear_d001_sample(sf: Any, ts: datetime, *, val: float | None = 1.0) -> None:
    with sf() as s:
        s.add(
            MetricSample(
                collected_at=ts,
                metric_name="demo_shop_up",
                labels={},
                value=val,
                source="test",
            )
        )
        s.commit()


class MutableVerificationExecutor:
    def __init__(
        self,
        *,
        status: str = "running",
        exists: bool = True,
        started_at: str | None = "2026-06-01T16:00:00Z",
        restarting: bool | None = False,
    ) -> None:
        self.status = status
        self.exists = exists
        self.started_at = started_at
        self.restarting = restarting
        self.execute_calls = 0

    async def get_container_state(self, target: str) -> ContainerState:
        return ContainerState(
            target=target,
            exists=self.exists,
            status=self.status,
            health="healthy" if self.status == "running" else None,
            container_name=f"sentinel-{target}",
            compose_project="sentinal",
            compose_service=target,
            started_at=self.started_at,
            restarting=self.restarting,
            restart_count=0,
        )

    async def execute_action(self, action: str, target: str) -> ExecutorActionResult:
        self.execute_calls += 1
        before = (await self.get_container_state(target)).to_dict()
        self.status = "running"
        after = (await self.get_container_state(target)).to_dict()
        return ExecutorActionResult(
            action=action, target=target, before_state=before, after_state=after
        )


def _ver_settings(base: Settings, **overrides: Any) -> Settings:
    defaults: dict[str, Any] = {
        "RECOVERY_OPERATOR_TOKEN": "op-secret-phase5",
        "RECOVERY_EXECUTOR_URL": "http://executor.test",
        "RECOVERY_EXECUTOR_SHARED_SECRET": "exec-secret-phase5",
        "RECOVERY_VERIFICATION_ENABLED": True,
        "RECOVERY_VERIFICATION_INTERVAL_SECONDS": 5.0,
        "RECOVERY_VERIFICATION_REQUIRED_PASSES": 3,
        "RECOVERY_VERIFICATION_TIMEOUT_SECONDS": 40.0,
        "RECOVERY_VERIFICATION_MAX_RUNS": 3,
    }
    defaults.update(overrides)
    return base.model_copy(update=defaults)


def test_verification_streak_unknown_reset_and_verified_requires_phase2_resolution(
    phase2_settings: Settings, clean_sentinel_db: str
) -> None:
    clock = FakeClock(datetime(2026, 6, 1, 16, 0, 0, tzinfo=timezone.utc))
    engine = create_db_engine(phase2_settings)
    sf = create_session_factory(engine)
    settings = _ver_settings(phase2_settings)

    # FAILED execution never auto-starts verification
    _, failed_exec_id = _seed_incident_with_execution(
        sf,
        now=clock.now(),
        exec_status=RecoveryExecutionStatus.FAILED.value,
    )
    fake_exec = MutableVerificationExecutor()
    health_mode = "ok"

    def _probe(_s: Settings) -> tuple[str, int | None, dict[str, Any]]:
        if health_mode == "ok":
            return "ok", 200, {"status": "ok"}
        if health_mode == "fail":
            return "fail", 503, {"status": "unavailable"}
        return "unknown", None, {"error": "TimeoutException"}

    worker = VerificationWorker(
        settings=settings,
        session_factory=sf,
        clock=clock,
        executor_client=fake_exec,
        health_probe_fn=_probe,
    )
    assert worker.start_for_execution(failed_exec_id) is None

    # Clean incident for SUCCEEDED execution
    with sf() as s:
        s.query(RecoveryExecution).delete()
        s.query(RecoveryPlan).delete()
        s.query(Investigation).delete()
        s.query(Incident).delete()
        s.commit()

    inc_id, exec_id = _seed_incident_with_execution(sf, now=clock.now())
    ver = worker.start_for_execution(exec_id)
    assert ver is not None and ver.status == RecoveryVerificationStatus.PENDING.value

    # Duplicate active verification prevented by DB partial unique index
    with sf() as s:
        s.add(
            RecoveryVerification(
                execution_id=exec_id,
                incident_id=inc_id,
                run_number=2,
                status=RecoveryVerificationStatus.PENDING.value,
                required_passes=3,
                deadline_at=clock.now() + timedelta(seconds=40),
                created_at=clock.now(),
            )
        )
        with pytest.raises(IntegrityError):
            s.commit()
        s.rollback()

    # Cycle 1: clear metrics -> PASS -> streak=1
    _insert_clear_d001_sample(sf, clock.now(), val=1.0)
    assert asyncio.run(worker.run_observation_step(ver.id)) == "VERIFYING"
    with sf() as s:
        assert s.get(RecoveryVerification, ver.id).current_streak == 1

    # Cycle 2: UNKNOWN (NULL telemetry) resets streak to 0!
    clock.advance(5)
    _insert_clear_d001_sample(sf, clock.now(), val=None)
    asyncio.run(worker.run_observation_step(ver.id))
    with sf() as s:
        row = s.get(RecoveryVerification, ver.id)
        assert row.current_streak == 0
        obs = [o for o in row.observations if o.cycle_number == 2 and o.check_type == VerificationCheckType.ORIGINAL_RULE_CLEAR.value][0]
        assert obs.result == ObservationResult.UNKNOWN.value

    # Cycles 3, 4, 5: 3 consecutive passes (streak == 3), BUT Phase 2 incident still OPEN -> still VERIFYING!
    for _ in range(3):
        clock.advance(5)
        _insert_clear_d001_sample(sf, clock.now(), val=1.0)
        st = asyncio.run(worker.run_observation_step(ver.id))
        assert st == "VERIFYING"

    with sf() as s:
        row = s.get(RecoveryVerification, ver.id)
        inc = s.get(Incident, inc_id)
        assert row.current_streak == 3
        assert inc.status == IncidentStatus.OPEN.value  # Phase 5 never modifies incident status

    # Simulate Phase 2 naturally resolving incident, then next clean cycle -> VERIFIED!
    with sf() as s:
        inc = s.get(Incident, inc_id)
        inc.status = IncidentStatus.RESOLVED.value
        inc.resolved_at = clock.now()
        s.commit()

    clock.advance(5)
    _insert_clear_d001_sample(sf, clock.now(), val=1.0)
    assert asyncio.run(worker.run_observation_step(ver.id)) == "VERIFIED"

    with sf() as s:
        ex = s.get(RecoveryExecution, exec_id)
        assert ex.status == RecoveryExecutionStatus.SUCCEEDED.value
        assert ex.verification_status == RecoveryVerificationStatus.VERIFIED.value

    engine.dispose()


def test_terminal_verdicts_flapping_inconclusive_timeout_and_retry_flow(
    phase2_settings: Settings, clean_sentinel_db: str
) -> None:
    clock = FakeClock(datetime(2026, 6, 1, 17, 0, 0, tzinfo=timezone.utc))
    engine = create_db_engine(phase2_settings)
    sf = create_session_factory(engine)
    settings = _ver_settings(
        phase2_settings,
        RECOVERY_VERIFICATION_REQUIRED_PASSES=4,
        RECOVERY_VERIFICATION_TIMEOUT_SECONDS=20.0,
        RECOVERY_VERIFICATION_MAX_RUNS=3,
    )

    inc_id, exec_id = _seed_incident_with_execution(sf, now=clock.now())
    fake_exec = MutableVerificationExecutor()
    health_mode = "ok"

    def _probe(_s: Settings) -> tuple[str, int | None, dict[str, Any]]:
        if health_mode == "ok":
            return "ok", 200, {"status": "ok"}
        if health_mode == "fail":
            return "fail", 503, {"status": "unavailable"}
        return "unknown", None, {"error": "ConnectError"}

    worker = VerificationWorker(
        settings=settings,
        session_factory=sf,
        clock=clock,
        executor_client=fake_exec,
        health_probe_fn=_probe,
    )

    # Run 1 (Flapping): Pass -> Fail -> Pass before timeout => MUST finish FAILED (passed then failed)
    v1 = worker.start_for_execution(exec_id)
    assert v1 is not None
    _insert_clear_d001_sample(sf, clock.now(), val=1.0)
    asyncio.run(worker.run_observation_step(v1.id))

    clock.advance(5)
    health_mode = "fail"
    _insert_clear_d001_sample(sf, clock.now(), val=1.0)
    asyncio.run(worker.run_observation_step(v1.id))

    clock.advance(15)  # hits 20s deadline while cycle 3 is OK -> still FAILED due to prior regression!
    health_mode = "ok"
    _insert_clear_d001_sample(sf, clock.now(), val=1.0)
    assert asyncio.run(worker.run_observation_step(v1.id)) == "FAILED"

    # Execution record stays SUCCEEDED
    with sf() as s:
        ex = s.get(RecoveryExecution, exec_id)
        assert ex.status == RecoveryExecutionStatus.SUCCEEDED.value
        assert ex.verification_status == RecoveryVerificationStatus.FAILED.value

    # Retry auth & API check via FastAPI TestClient
    app = create_app(
        settings,
        clock=clock,
        recovery_executor_client=fake_exec,
        verification_health_probe_fn=_probe,
    )
    with TestClient(app) as client:
        # Wrong/missing token -> 401
        assert (
            client.post(
                f"/api/v1/recovery-executions/{exec_id}/verification/retry",
                headers={"X-Operator-Token": "bad"},
                json={"actor": "alice"},
            ).status_code
            == 401
        )
        # Valid token retries ONLY verification (no executor.execute_action called!)
        health_mode = "unknown"
        r_retry = client.post(
            f"/api/v1/recovery-executions/{exec_id}/verification/retry",
            headers={"X-Operator-Token": "op-secret-phase5"},
            json={"actor": "alice", "reason": "Retry after transient blip"},
        )
        assert r_retry.status_code == 202
        assert r_retry.json()["run_number"] == 2
        assert fake_exec.execute_calls == 0

    # Manually drive Run 2 to INCONCLUSIVE (UNKNOWN metrics/health at deadline)
    with sf() as s:
        v2 = s.scalar(
            select(RecoveryVerification).where(RecoveryVerification.run_number == 2)
        )
        v2_id = v2.id
    _insert_clear_d001_sample(sf, clock.now(), val=None)
    asyncio.run(worker.run_observation_step(v2_id))
    clock.advance(20)
    assert asyncio.run(worker.run_observation_step(v2_id)) == "INCONCLUSIVE"

    # Retry Run 3 -> all checks PASS -> deadline hits with incident OPEN -> TIMED_OUT!
    v3 = worker.retry_verification(
        exec_id, actor="alice", reason="Check again", token_header="op-secret-phase5"
    )
    assert v3.run_number == 3
    health_mode = "ok"
    clock.advance(5)
    _insert_clear_d001_sample(sf, clock.now(), val=1.0)
    asyncio.run(worker.run_observation_step(v3.id))
    clock.advance(16)
    _insert_clear_d001_sample(sf, clock.now(), val=1.0)
    assert asyncio.run(worker.run_observation_step(v3.id)) == "TIMED_OUT"

    # Run 4 refused (MAX_RUNS=3 reached -> 409 and can_retry=False)
    with TestClient(app) as client:
        detail = client.get(f"/api/v1/recovery-executions/{exec_id}/verification").json()
        assert detail["can_retry"] is False
        assert len(detail["history"]) == 3
        inc_ver = client.get(f"/api/v1/incidents/{inc_id}/verification").json()
        assert inc_ver["latest"]["status"] == "TIMED_OUT"
        assert (
            client.post(
                f"/api/v1/recovery-executions/{exec_id}/verification/retry",
                headers={"X-Operator-Token": "op-secret-phase5"},
                json={"actor": "alice"},
            ).status_code
            == 409
        )

    engine.dispose()


def test_restart_resume_container_restart_detection_and_auto_enqueue(
    phase2_settings: Settings, clean_sentinel_db: str
) -> None:
    clock = FakeClock(datetime(2026, 6, 1, 18, 0, 0, tzinfo=timezone.utc))
    engine = create_db_engine(phase2_settings)
    sf = create_session_factory(engine)
    settings = _ver_settings(phase2_settings, RECOVERY_VERIFICATION_REQUIRED_PASSES=2)
    inc_id, exec_id = _seed_incident_with_execution(sf, now=clock.now())
    fake_exec = MutableVerificationExecutor()
    worker = VerificationWorker(
        settings=settings,
        session_factory=sf,
        clock=clock,
        executor_client=fake_exec,
        health_probe_fn=lambda _s: ("ok", 200, {"status": "ok"}),
    )

    # Start verification and build streak=1
    v1 = worker.start_for_execution(exec_id)
    assert v1 is not None
    _insert_clear_d001_sample(sf, clock.now(), val=1.0)
    asyncio.run(worker.run_observation_step(v1.id))
    with sf() as s:
        assert s.get(RecoveryVerification, v1.id).current_streak == 1

    # Simulated backend restart before deadline: streak resets to 0, resumes SAME run (no duplicate!)
    resumed = worker.recover_on_startup()
    assert resumed == [v1.id]
    with sf() as s:
        runs = list(s.scalars(select(RecoveryVerification)).all())
        assert len(runs) == 1
        assert runs[0].current_streak == 0
        assert runs[0].status == RecoveryVerificationStatus.VERIFYING.value

    # Container restarts unexpectedly (StartedAt changes!) -> CONTAINER_RUNNING FAIL!
    clock.advance(5)
    fake_exec.started_at = "2026-06-01T18:00:05Z"
    _insert_clear_d001_sample(sf, clock.now(), val=1.0)
    asyncio.run(worker.run_observation_step(v1.id))
    with sf() as s:
        row = s.get(RecoveryVerification, v1.id)
        obs = [o for o in row.observations if o.cycle_number == 2 and o.check_type == VerificationCheckType.CONTAINER_RUNNING.value][0]
        assert obs.result == ObservationResult.FAIL.value
        assert row.current_streak == 0

    # RecoveryService auto-triggers VerificationWorker when execution SUCCEEDS
    with sf() as s:
        inc2 = Incident(
            incident_key="D002:payment-api:payment_api",
            rule_id="D002",
            title="Errs",
            description="Errs",
            severity=IncidentSeverity.HIGH.value,
            status=IncidentStatus.OPEN.value,
            affected_service="payment-api",
            affected_component="payment_api",
            started_at=clock.now(),
            last_observed_at=clock.now(),
        )
        s.add(inc2)
        s.flush()
        inv2 = Investigation(
            incident_id=inc2.id,
            provider="local_fallback",
            model="v1",
            status=InvestigationStatus.COMPLETED.value,
            trigger_type=InvestigationTriggerType.AUTOMATIC.value,
            report={},
            created_at=clock.now(),
            completed_at=clock.now(),
        )
        s.add(inv2)
        s.commit()
        inc2_id = inc2.id

    rec_svc = RecoveryService(
        settings=settings,
        session_factory=sf,
        clock=clock,
        executor_client=fake_exec,
        on_execution_succeeded=worker.start_for_execution,
    )
    plan = asyncio.run(rec_svc.generate_plan(inc2_id))
    rec_svc.approve_plan(plan.id, actor="op", reason=None, token_header="op-secret-phase5")
    ex2 = asyncio.run(rec_svc.enqueue_execution(plan.id, actor="op", token_header="op-secret-phase5"))
    asyncio.run(rec_svc.execute_execution(ex2.id))
    with sf() as s:
        auto_ver = s.scalar(
            select(RecoveryVerification).where(RecoveryVerification.execution_id == ex2.id)
        )
        assert auto_ver is not None
        assert auto_ver.status == RecoveryVerificationStatus.PENDING.value

    engine.dispose()
