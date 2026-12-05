"""Deterministic recovery planner and hard policy evaluator (no AI command parsing)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.core.config import Settings
from app.models.incident import Incident, IncidentStatus
from app.models.investigation import Investigation, InvestigationStatus
from app.models.recovery import RecoveryAction, RecoveryPlanStatus, RecoveryRisk
from app.schemas.recovery import RecoveryPolicyCheckOut, RecoveryPolicyResult
from app.services.recovery_executor_client import ContainerState

ALLOWLISTED_TARGETS = frozenset({"demo-shop"})
ALLOWLISTED_FAULT_IDS = frozenset(f"F{i:03d}" for i in range(1, 12))
EXECUTOR_ACTION_VALUES = frozenset(
    {RecoveryAction.RESTART_SERVICE.value, RecoveryAction.START_SERVICE.value}
)
REMEDIABLE_ACTION_VALUES = EXECUTOR_ACTION_VALUES | {
    RecoveryAction.DEACTIVATE_FAULT.value
}
FORBIDDEN_TARGETS = frozenset(
    {
        "postgres",
        "sentinel-postgres",
        "backend",
        "sentinel-backend",
        "frontend",
        "sentinel-frontend",
        "recovery-executor",
        "sentinel-recovery-executor",
        "traffic-generator",
        "sentinel-traffic-generator",
    }
)
STOPPED_CONTAINER_STATES = frozenset({"exited", "created", "dead", "stopped"})
APP_SERVICES_ON_DEMO_SHOP = frozenset({"demo-shop", "product-api", "payment-api"})
APP_COMPONENTS_ON_DEMO_SHOP = frozenset({"product_api", "payment_api"})


@dataclass(frozen=True)
class PlannedRecoveryDecision:
    action: RecoveryAction
    target: str | None
    risk: RecoveryRisk
    reason: str
    plan_status: RecoveryPlanStatus
    policy_result: RecoveryPolicyResult
    fault_id: str | None = None


def _evaluate_policy(
    *,
    settings: Settings,
    incident: Incident,
    investigation: Investigation,
    action: RecoveryAction,
    target: str | None,
    selection_reason: str,
    container_state: ContainerState | None,
) -> RecoveryPolicyResult:
    checks: list[RecoveryPolicyCheckOut] = []

    token_ok = bool(settings.RECOVERY_OPERATOR_TOKEN.strip())
    checks.append(
        RecoveryPolicyCheckOut(
            name="recovery_enabled",
            passed=token_ok,
            detail=(
                "Operator token configured."
                if token_ok
                else "RECOVERY_OPERATOR_TOKEN is unset; recovery disabled."
            ),
        )
    )

    inv_ok = investigation.status == InvestigationStatus.COMPLETED.value
    checks.append(
        RecoveryPolicyCheckOut(
            name="investigation_completed",
            passed=inv_ok,
            detail=(
                f"Investigation #{investigation.id} is COMPLETED."
                if inv_ok
                else f"Investigation #{investigation.id} status is {investigation.status}."
            ),
        )
    )

    inc_ok = incident.status != IncidentStatus.RESOLVED.value
    checks.append(
        RecoveryPolicyCheckOut(
            name="incident_unresolved",
            passed=inc_ok,
            detail=(
                f"Incident #{incident.id} status is {incident.status}."
                if inc_ok
                else f"Incident #{incident.id} is already RESOLVED."
            ),
        )
    )

    action_ok = action.value in REMEDIABLE_ACTION_VALUES
    checks.append(
        RecoveryPolicyCheckOut(
            name="safe_action_selected",
            passed=action_ok,
            detail=selection_reason,
        )
    )

    target_ok = (
        target is not None
        and target in ALLOWLISTED_TARGETS
        and target.lower() not in FORBIDDEN_TARGETS
    )
    if action == RecoveryAction.NO_SAFE_ACTION:
        target_ok = False
    checks.append(
        RecoveryPolicyCheckOut(
            name="target_allowlisted",
            passed=target_ok,
            detail=(
                f"Target '{target}' is in Demo Shop application allowlist."
                if target_ok
                else f"Target '{target}' is absent or outside allowlist."
            ),
        )
    )

    state_ok = False
    if action == RecoveryAction.DEACTIVATE_FAULT:
        if container_state is not None and not container_state.exists:
            state_detail = "Demo Shop container does not exist."
        elif container_state is not None and container_state.status != "running":
            state_detail = f"Container status is '{container_state.status}'; DEACTIVATE_FAULT requires running Demo Shop."
        else:
            state_ok = True
            state_detail = "Demo Shop fault control plane is targeted for safe fault deactivation."
    elif container_state is None or not container_state.exists:
        state_detail = "Target container state is unavailable or container does not exist."
    elif action == RecoveryAction.RESTART_SERVICE:
        state_ok = container_state.status == "running"
        state_detail = (
            f"Container status is '{container_state.status}' (eligible for restart)."
            if state_ok
            else f"Container status is '{container_state.status}'; RESTART_SERVICE requires running."
        )
    elif action == RecoveryAction.START_SERVICE:
        state_ok = container_state.status in STOPPED_CONTAINER_STATES
        state_detail = (
            f"Container status is '{container_state.status}' (eligible for start)."
            if state_ok
            else f"Container status is '{container_state.status}'; START_SERVICE requires stopped."
        )
    else:
        state_detail = (
            f"Container status is '{container_state.status}'; no safe action permitted."
        )
    checks.append(
        RecoveryPolicyCheckOut(
            name="container_prestate_valid",
            passed=state_ok,
            detail=state_detail,
        )
    )

    checks.append(
        RecoveryPolicyCheckOut(
            name="human_approval_required",
            passed=True,
            detail=(
                "LOW-risk fault deactivation can run in human-approved or controlled autonomous mode."
                if action == RecoveryAction.DEACTIVATE_FAULT
                else "Explicit operator token approval is mandatory before execution."
            ),
        )
    )

    allowed = all(c.passed for c in checks)
    return RecoveryPolicyResult(
        allowed=allowed,
        reason=(
            f"Policy approved {action.value} on '{target}' pending human approval."
            if allowed
            else selection_reason
        ),
        checks=checks,
    )


def _match_active_fault_for_incident(
    incident: Incident,
    active_faults: list[dict[str, Any]] | None,
) -> dict[str, Any] | None:
    """Match an active Demo Shop fault ID that explains the incident without guessing."""
    if not active_faults:
        return None

    active_by_id = {
        str(f.get("id")): f
        for f in active_faults
        if isinstance(f, dict) and str(f.get("id")) in ALLOWLISTED_FAULT_IDS and f.get("enabled")
    }
    if not active_by_id:
        return None

    candidate_order: list[str] = []
    if incident.affected_component == "database" or incident.rule_id in ("D004", "D005", "D007"):
        candidate_order = ["F001", "F006", "F007", "F011"]
    elif incident.affected_service == "product-api":
        candidate_order = ["F002", "F004", "F009", "F010", "F001", "F006", "F007"]
    elif incident.affected_service == "payment-api":
        candidate_order = ["F003", "F005", "F008", "F001", "F006", "F007"]
    else:
        candidate_order = ["F011", "F006", "F001", "F007", "F010"]

    for fid in candidate_order:
        if fid in active_by_id:
            return active_by_id[fid]
    return None


def plan_deterministic_recovery(
    *,
    settings: Settings,
    incident: Incident,
    investigation: Investigation,
    active_incidents: list[Incident],
    container_state: ContainerState | None,
    active_faults: list[dict[str, Any]] | None = None,
) -> PlannedRecoveryDecision:
    """Select an allowlisted action strictly from incident rule, component, and container state."""
    action = RecoveryAction.NO_SAFE_ACTION
    target: str | None = None
    risk = RecoveryRisk.HIGH
    fault_id: str | None = None
    reason = "Manual investigation required: no safe automated action applies."

    matched_fault = _match_active_fault_for_incident(incident, active_faults)
    has_active_db_fault = any(
        inc.id != incident.id
        and inc.status != IncidentStatus.RESOLVED.value
        and (
            inc.rule_id in ("D004", "D005", "D007")
            or inc.affected_component == "database"
        )
        for inc in active_incidents
    )

    if matched_fault is not None:
        fault_id = str(matched_fault["id"])
        action = RecoveryAction.DEACTIVATE_FAULT
        target = "demo-shop"
        risk = RecoveryRisk.LOW
        reason = (
            f"Active Demo Shop fault {fault_id} ({matched_fault.get('name', 'Fault')}) "
            f"directly correlates with rule {incident.rule_id} on "
            f"{incident.affected_service}/{incident.affected_component}; safely deactivating {fault_id}."
        )
    elif incident.affected_component == "database" or incident.rule_id in ("D004", "D005", "D007"):
        reason = (
            f"Manual investigation required: rule {incident.rule_id} affects component "
            f"'{incident.affected_component}'. Sentinel never targets databases, and restarting "
            "an application container cannot safely resolve database latency or unavailability."
        )
    elif has_active_db_fault:
        reason = (
            f"Manual investigation required: an unresolved database incident (D004/D005) "
            f"coexists with {incident.rule_id} on {incident.affected_service}; restarting "
            "Demo Shop will not safely fix an underlying database problem."
        )
    elif incident.rule_id == "D001" and incident.affected_service == "demo-shop":
        if container_state is None or not container_state.exists:
            reason = (
                "Manual investigation required: Demo Shop is unreachable (D001), "
                "and container state could not be confirmed."
            )
        elif container_state.status in STOPPED_CONTAINER_STATES:
            action = RecoveryAction.START_SERVICE
            target = "demo-shop"
            risk = RecoveryRisk.MEDIUM
            reason = (
                f"Demo Shop container is '{container_state.status}' while rule D001 reports "
                "the application unreachable; starting allowlisted container demo-shop."
            )
        elif container_state.status == "running":
            reason = (
                "Manual investigation required: D001 reports Demo Shop unreachable while the "
                "container is already running (possible network, binding, or startup stall)."
            )
        else:
            reason = (
                f"Manual investigation required: Demo Shop container state is '{container_state.status}'."
            )
    elif (
        incident.rule_id in ("D002", "D003", "D006")
        and incident.affected_service in APP_SERVICES_ON_DEMO_SHOP
        and incident.affected_component in APP_COMPONENTS_ON_DEMO_SHOP
    ):
        if container_state is None or not container_state.exists:
            reason = (
                f"Manual investigation required: rule {incident.rule_id} fired on "
                f"{incident.affected_service}, but demo-shop container state is unavailable."
            )
        elif container_state.status == "running":
            action = RecoveryAction.RESTART_SERVICE
            target = "demo-shop"
            risk = RecoveryRisk.MEDIUM
            reason = (
                f"Rule {incident.rule_id} indicates unhealthy application behavior on "
                f"{incident.affected_service} hosted in running allowlisted container 'demo-shop'."
            )
        else:
            reason = (
                f"Manual investigation required: rule {incident.rule_id} flagged {incident.affected_service}, "
                f"but container state is '{container_state.status}' rather than running."
            )
    else:
        reason = (
            f"Manual investigation required: no allowlisted recovery action is defined for "
            f"rule {incident.rule_id} ({incident.affected_service}/{incident.affected_component})."
        )

    policy = _evaluate_policy(
        settings=settings,
        incident=incident,
        investigation=investigation,
        action=action,
        target=target,
        selection_reason=reason,
        container_state=container_state,
    )
    plan_status = (
        RecoveryPlanStatus.VALIDATED
        if policy.allowed
        else RecoveryPlanStatus.REJECTED
    )
    return PlannedRecoveryDecision(
        action=action,
        target=target,
        risk=risk,
        reason=reason,
        plan_status=plan_status,
        policy_result=policy,
        fault_id=fault_id,
    )
