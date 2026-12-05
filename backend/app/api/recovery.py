"""API endpoints for Phase 4 controlled recovery plans, approvals, executions, and status."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session, joinedload

from app.core.config import Settings
from app.core.database import get_db
from app.models.incident import Incident
from app.models.recovery import (
    RecoveryApproval,
    RecoveryExecution,
    RecoveryExecutionStatus,
    RecoveryPlan,
)
from app.schemas.recovery import (
    ApproveRecoveryRequest,
    ContainerStateOut,
    ExecuteRecoveryRequest,
    RecoveryApprovalOut,
    RecoveryExecutionOut,
    RecoveryListResponse,
    RecoveryModeRequest,
    RecoveryModeResponse,
    RecoveryPlanOut,
    RecoveryStatusResponse,
    RejectRecoveryRequest,
)
from app.services.recovery_executor_client import ExecutorError
from app.services.recovery_planner import (
    ALLOWLISTED_TARGETS,
    EXECUTOR_ACTION_VALUES,
    REMEDIABLE_ACTION_VALUES,
)
from app.services.recovery_service import (
    RecoveryError,
    RecoveryService,
    is_recovery_enabled,
)

router = APIRouter(prefix="/api/v1", tags=["Controlled Recovery"])


def _serialize_approval(app_row: RecoveryApproval | None) -> RecoveryApprovalOut | None:
    if app_row is None:
        return None
    return RecoveryApprovalOut(
        id=app_row.id,
        plan_id=app_row.plan_id,
        status=app_row.status,
        actor=app_row.actor,
        reason=app_row.reason,
        expires_at=app_row.expires_at,
        decided_at=app_row.decided_at,
        created_at=app_row.created_at,
    )


def _serialize_execution(exec_row: RecoveryExecution | None) -> RecoveryExecutionOut | None:
    if exec_row is None:
        return None
    return RecoveryExecutionOut(
        id=exec_row.id,
        plan_id=exec_row.plan_id,
        incident_id=exec_row.incident_id,
        action=exec_row.action,
        target=exec_row.target,
        status=exec_row.status,
        before_state=exec_row.before_state,
        after_state=exec_row.after_state,
        error_code=exec_row.error_code,
        error_message=exec_row.error_message,
        started_at=exec_row.started_at,
        completed_at=exec_row.completed_at,
        verification_status=exec_row.verification_status,
        created_at=exec_row.created_at,
    )


def _serialize_plan(plan: RecoveryPlan) -> RecoveryPlanOut:
    return RecoveryPlanOut(
        id=plan.id,
        incident_id=plan.incident_id,
        investigation_id=plan.investigation_id,
        action=plan.action,
        target=plan.target,
        risk=plan.risk,
        status=plan.status,
        reason=plan.reason,
        policy_result=plan.policy_result or {},
        created_at=plan.created_at,
        approval=_serialize_approval(plan.approval),
        execution=_serialize_execution(plan.execution),
    )


def _raise_http(exc: RecoveryError) -> None:
    raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.post(
    "/incidents/{incident_id}/recovery-plans",
    response_model=RecoveryPlanOut,
    status_code=status.HTTP_201_CREATED,
    summary="Generate a deterministic, policy-checked recovery plan",
)
async def create_recovery_plan(
    incident_id: int, request: Request
) -> RecoveryPlanOut:
    svc: RecoveryService = request.app.state.recovery_service
    try:
        plan = await svc.generate_plan(incident_id)
        return _serialize_plan(plan)
    except RecoveryError as exc:
        _raise_http(exc)


@router.get(
    "/incidents/{incident_id}/recovery-plans",
    response_model=list[RecoveryPlanOut],
    summary="List all recovery plans for an incident",
)
def list_incident_recovery_plans(
    incident_id: int, db: Session = Depends(get_db)
) -> list[RecoveryPlanOut]:
    exists_id = db.scalar(select(Incident.id).where(Incident.id == incident_id))
    if exists_id is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Incident {incident_id} not found.",
        )
    plans = list(
        db.scalars(
            select(RecoveryPlan)
            .options(
                joinedload(RecoveryPlan.approval),
                joinedload(RecoveryPlan.execution),
            )
            .where(RecoveryPlan.incident_id == incident_id)
            .order_by(desc(RecoveryPlan.created_at), desc(RecoveryPlan.id))
        )
        .unique()
        .all()
    )
    return [_serialize_plan(plan) for plan in plans]


@router.get(
    "/recovery-plans/{plan_id}",
    response_model=RecoveryPlanOut,
    summary="Get recovery plan details",
)
def get_recovery_plan(
    plan_id: int, db: Session = Depends(get_db)
) -> RecoveryPlanOut:
    plan = db.scalar(
        select(RecoveryPlan)
        .options(
            joinedload(RecoveryPlan.approval),
            joinedload(RecoveryPlan.execution),
        )
        .where(RecoveryPlan.id == plan_id)
    )
    if plan is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Recovery plan {plan_id} not found.",
        )
    return _serialize_plan(plan)


@router.post(
    "/recovery-plans/{plan_id}/approve",
    response_model=RecoveryPlanOut,
    summary="Approve a validated recovery plan with operator token",
)
def approve_recovery_plan(
    plan_id: int,
    body: ApproveRecoveryRequest,
    request: Request,
    x_operator_token: str | None = Header(default=None),
) -> RecoveryPlanOut:
    svc: RecoveryService = request.app.state.recovery_service
    try:
        plan = svc.approve_plan(
            plan_id,
            actor=body.actor,
            reason=body.reason,
            token_header=x_operator_token,
        )
        return _serialize_plan(plan)
    except RecoveryError as exc:
        _raise_http(exc)


@router.post(
    "/recovery-plans/{plan_id}/reject",
    response_model=RecoveryPlanOut,
    summary="Reject a recovery plan with operator token",
)
def reject_recovery_plan(
    plan_id: int,
    body: RejectRecoveryRequest,
    request: Request,
    x_operator_token: str | None = Header(default=None),
) -> RecoveryPlanOut:
    svc: RecoveryService = request.app.state.recovery_service
    try:
        plan = svc.reject_plan(
            plan_id,
            actor=body.actor,
            reason=body.reason,
            token_header=x_operator_token,
        )
        return _serialize_plan(plan)
    except RecoveryError as exc:
        _raise_http(exc)


@router.post(
    "/recovery-plans/{plan_id}/execute",
    response_model=RecoveryExecutionOut,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Execute an approved recovery plan via internal Docker executor",
)
async def execute_recovery_plan(
    plan_id: int,
    body: ExecuteRecoveryRequest,
    request: Request,
    x_operator_token: str | None = Header(default=None),
) -> RecoveryExecutionOut:
    svc: RecoveryService = request.app.state.recovery_service
    try:
        execution = await svc.enqueue_execution(
            plan_id,
            actor=body.actor,
            token_header=x_operator_token,
        )
        serialized = _serialize_execution(execution)
        assert serialized is not None
        return serialized
    except RecoveryError as exc:
        _raise_http(exc)


@router.get(
    "/recovery-plans/{plan_id}/executions",
    response_model=list[RecoveryExecutionOut],
    summary="Get executions recorded for a recovery plan",
)
def list_plan_executions(
    plan_id: int, db: Session = Depends(get_db)
) -> list[RecoveryExecutionOut]:
    exists_id = db.scalar(select(RecoveryPlan.id).where(RecoveryPlan.id == plan_id))
    if exists_id is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Recovery plan {plan_id} not found.",
        )
    rows = list(
        db.scalars(
            select(RecoveryExecution)
            .where(RecoveryExecution.plan_id == plan_id)
            .order_by(desc(RecoveryExecution.created_at), desc(RecoveryExecution.id))
        ).all()
    )
    return [item for r in rows if (item := _serialize_execution(r)) is not None]


@router.get(
    "/recoveries",
    response_model=RecoveryListResponse,
    summary="List paginated recovery executions across incidents",
)
def list_recoveries(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    status_filter: str | None = Query(default=None, alias="status", max_length=32),
    incident_id: int | None = Query(default=None, ge=1),
    db: Session = Depends(get_db),
) -> RecoveryListResponse:
    conditions = []
    if status_filter is not None:
        conditions.append(RecoveryExecution.status == status_filter)
    if incident_id is not None:
        conditions.append(RecoveryExecution.incident_id == incident_id)

    total = (
        db.scalar(
            select(func.count(RecoveryExecution.id)).where(*conditions)
        )
        or 0
    )
    rows = list(
        db.scalars(
            select(RecoveryExecution)
            .where(*conditions)
            .order_by(desc(RecoveryExecution.created_at), desc(RecoveryExecution.id))
            .offset(offset)
            .limit(limit)
        ).all()
    )
    return RecoveryListResponse(
        items=[item for r in rows if (item := _serialize_execution(r)) is not None],
        total=int(total),
        limit=limit,
        offset=offset,
    )


@router.get(
    "/recovery/status",
    response_model=RecoveryStatusResponse,
    summary="Report controlled recovery readiness and allowlisted container states without exposing secrets",
)
async def get_recovery_status(
    request: Request, db: Session = Depends(get_db)
) -> RecoveryStatusResponse:
    settings: Settings = request.app.state.settings
    svc: RecoveryService = request.app.state.recovery_service
    enabled = is_recovery_enabled(settings)

    active_count = (
        db.scalar(
            select(func.count(RecoveryExecution.id)).where(
                RecoveryExecution.status.in_(
                    (
                        RecoveryExecutionStatus.QUEUED.value,
                        RecoveryExecutionStatus.RUNNING.value,
                    )
                )
            )
        )
        or 0
    )

    containers: list[ContainerStateOut] = []
    executor_reachable = True
    executor_error: str | None = None
    for target in sorted(ALLOWLISTED_TARGETS):
        try:
            st = await svc.executor_client.get_container_state(target)
            containers.append(
                ContainerStateOut(
                    target=st.target,
                    exists=st.exists,
                    status=st.status,
                    health=st.health,
                    container_name=st.container_name,
                    compose_project=st.compose_project,
                    compose_service=st.compose_service,
                    started_at=st.started_at,
                    restarting=st.restarting,
                    restart_count=st.restart_count,
                )
            )
        except ExecutorError as exc:
            executor_reachable = False
            executor_error = exc.message

    return RecoveryStatusResponse(
        enabled=enabled,
        disabled_reason=(
            None
            if enabled
            else "RECOVERY_OPERATOR_TOKEN is unset; recovery actions are disabled."
        ),
        executor_reachable=executor_reachable,
        executor_error=executor_error,
        allowlisted_targets=sorted(ALLOWLISTED_TARGETS),
        allowed_actions=sorted(REMEDIABLE_ACTION_VALUES),
        approval_ttl_seconds=settings.RECOVERY_APPROVAL_TTL_SECONDS,
        active_executions=int(active_count),
        autonomous_mode_enabled=settings.AUTONOMOUS_RECOVERY_ENABLED,
        containers=containers,
    )


@router.post(
    "/recovery/mode",
    response_model=RecoveryModeResponse,
    summary="Toggle controlled autonomous remediation mode (operator token required)",
)
def set_recovery_mode(
    body: RecoveryModeRequest,
    request: Request,
    x_operator_token: str | None = Header(default=None),
) -> RecoveryModeResponse:
    svc: RecoveryService = request.app.state.recovery_service
    try:
        enabled = svc.set_autonomous_mode(
            enabled=body.autonomous_enabled,
            actor=body.actor,
            token_header=x_operator_token,
        )
    except RecoveryError as exc:
        _raise_http(exc)
    return RecoveryModeResponse(
        autonomous_mode_enabled=enabled,
        allowed_autonomous_action="DEACTIVATE_FAULT",
        allowed_autonomous_risk="LOW",
        updated_by=body.actor,
    )
