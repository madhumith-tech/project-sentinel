"""Phase 7 security, input-validation, CORS, and secret non-leakage hardening tests."""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.database import create_db_engine, create_session_factory
from app.main import create_app
from app.models.incident import Incident, IncidentSeverity, IncidentStatus
from app.models.investigation import (
    Investigation,
    InvestigationStatus,
    InvestigationTriggerType,
)
from app.models.recovery import (
    RecoveryAction,
    RecoveryApproval,
    RecoveryApprovalStatus,
    RecoveryPlan,
    RecoveryPlanStatus,
    RecoveryRisk,
)
from app.services.recovery_executor_client import ContainerState
from tests.conftest import FakeClock


class _StoppedDemoShopExecutor:
    async def get_container_state(self, target: str) -> ContainerState:
        return ContainerState(
            target=target,
            exists=True,
            status="exited",
            health=None,
            container_name="sentinel-demo-shop",
            compose_project="sentinal",
            compose_service=target,
        )

    async def execute_action(self, action: str, target: str):  # pragma: no cover
        raise AssertionError("execute_action must never run for unapproved/unauth requests")


def test_cors_and_url_settings_reject_wildcard_and_unsafe_schemes(
    phase2_settings: Settings,
) -> None:
    base_data = phase2_settings.model_dump()
    with pytest.raises(ValueError, match="http:// or https://"):
        Settings.model_validate({**base_data, "CORS_ORIGINS": "*"})
    with pytest.raises(ValueError, match="http:// or https://"):
        Settings.model_validate({**base_data, "CORS_ORIGINS": "http://localhost:5173,*"})
    with pytest.raises(ValueError, match="http:// or https://"):
        Settings.model_validate({**base_data, "DEMO_SHOP_BASE_URL": "ftp://demo-shop:8001"})
    with pytest.raises(ValueError, match="http:// or https://"):
        Settings.model_validate({**base_data, "RECOVERY_EXECUTOR_URL": "file:///var/run/docker.sock"})


def test_cors_preflight_blocks_unknown_origins_and_endpoints_never_leak_secrets(
    phase2_settings: Settings,
) -> None:
    secret_op = "super-secret-op-token-999"
    secret_exec = "super-secret-exec-key-888"
    secret_ai = "sk-adaption-super-secret-777"
    sec_settings = phase2_settings.model_copy(
        update={
            "RECOVERY_OPERATOR_TOKEN": secret_op,
            "RECOVERY_EXECUTOR_SHARED_SECRET": secret_exec,
            "ADAPTION_API_KEY": secret_ai,
            "ADAPTION_AI_ENABLED": True,
            "ADAPTION_AI_MODEL": "demo-model",
            "MONITORING_ENABLED": False,
            "RECOVERY_VERIFICATION_ENABLED": False,
            "INTELLIGENCE_ENABLED": False,
        }
    )

    app = create_app(
        sec_settings,
        clock=FakeClock(datetime(2026, 12, 5, 16, 0, tzinfo=timezone.utc)),
        recovery_executor_client=_StoppedDemoShopExecutor(),
    )
    with TestClient(app) as client:
        evil_preflight = client.options(
            "/api/v1/recovery/status",
            headers={
                "Origin": "https://evil.example",
                "Access-Control-Request-Method": "POST",
            },
        )
        assert evil_preflight.headers.get("access-control-allow-origin") is None

        ok_preflight = client.options(
            "/api/v1/recovery/status",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "POST",
            },
        )
        assert ok_preflight.headers.get("access-control-allow-origin") == "http://localhost:5173"

        for ep in (
            "/api/v1/recovery/status",
            "/api/v1/ai/status",
            "/api/v1/monitoring/config",
            "/api/v1/intelligence/overview",
            "/api/v1/nonexistent-endpoint",
        ):
            r = client.get(ep)
            body_text = r.text
            for secret in (secret_op, secret_exec, secret_ai):
                assert secret not in body_text, f"Secret leaked in {ep}"

        # Unwhitelisted metric rejected cleanly
        bad_metric = client.get(
            "/api/v1/monitoring/metrics/history",
            params={"metric": "../../etc/passwd"},
        )
        assert bad_metric.status_code in (400, 422)


def test_unapproved_and_unauthenticated_recovery_actions_are_refused(
    phase2_settings: Settings, clean_sentinel_db: None
) -> None:
    op_tok = "hardening-op-tok-123"
    settings = phase2_settings.model_copy(
        update={
            "DATABASE_URL": clean_sentinel_db,
            "RECOVERY_OPERATOR_TOKEN": op_tok,
            "MONITORING_ENABLED": False,
            "RECOVERY_VERIFICATION_ENABLED": False,
            "INTELLIGENCE_ENABLED": False,
        }
    )
    now = datetime(2026, 12, 5, 16, 5, tzinfo=timezone.utc)
    engine = create_db_engine(settings)
    factory = create_session_factory(engine)
    try:
        with factory() as session:
            inc = Incident(
                incident_key="D001:demo-shop:demo-shop",
                rule_id="D001",
                title="Demo Shop unreachable",
                description="Outage",
                severity=IncidentSeverity.CRITICAL.value,
                status=IncidentStatus.OPEN.value,
                affected_service="demo-shop",
                affected_component="demo-shop",
                started_at=now,
                last_observed_at=now,
            )
            session.add(inc)
            session.flush()
            inv = Investigation(
                incident_id=inc.id,
                provider="local_fallback",
                model="deterministic-summary-v1",
                status=InvestigationStatus.COMPLETED.value,
                trigger_type=InvestigationTriggerType.MANUAL.value,
                report={"summary": "Outage"},
                created_at=now,
                completed_at=now,
            )
            session.add(inv)
            session.flush()
            plan = RecoveryPlan(
                incident_id=inc.id,
                investigation_id=inv.id,
                action=RecoveryAction.START_SERVICE.value,
                target="demo-shop",
                risk=RecoveryRisk.MEDIUM.value,
                status=RecoveryPlanStatus.VALIDATED.value,
                reason="Start stopped container",
                policy_result={"checks": []},
                created_at=now,
            )
            session.add(plan)
            session.flush()
            session.add(
                RecoveryApproval(
                    plan_id=plan.id,
                    status=RecoveryApprovalStatus.PENDING.value,
                    expires_at=now.replace(minute=20),
                    created_at=now,
                )
            )
            session.commit()
            plan_id = plan.id
    finally:
        engine.dispose()

    app = create_app(
        settings,
        clock=FakeClock(now),
        recovery_executor_client=_StoppedDemoShopExecutor(),
    )
    with TestClient(app) as client:
        # Missing & wrong token rejected everywhere
        assert (
            client.post(
                f"/api/v1/recovery-plans/{plan_id}/execute",
                json={"actor": "attacker"},
            ).status_code
            == 401
        )
        assert (
            client.post(
                f"/api/v1/recovery-plans/{plan_id}/approve",
                headers={"X-Operator-Token": "wrong-token"},
                json={"actor": "attacker", "reason": "bad"},
            ).status_code
            == 401
        )
        # Valid token STILL cannot execute unapproved plan (409)
        pre_approve_exec = client.post(
            f"/api/v1/recovery-plans/{plan_id}/execute",
            headers={"X-Operator-Token": op_tok},
            json={"actor": "operator"},
        )
        assert pre_approve_exec.status_code == 409
        assert op_tok not in json.dumps(pre_approve_exec.json())
