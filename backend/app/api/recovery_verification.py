"""API endpoints for Phase 5 post-recovery verification and retries."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy import desc, select
from sqlalchemy.orm import Session, joinedload

from app.core.config import Settings
from app.core.database import get_db
from app.models.incident import Incident
from app.models.recovery import RecoveryExecution, RecoveryVerification
from app.schemas.recovery_verification import (
    ExecutionVerificationDetailResponse,
    IncidentVerificationDetailResponse,
    RecoveryVerificationOut,
    RetryVerificationRequest,
    VerificationObservationOut,
)
from app.services.recovery_service import RecoveryError
from app.services.recovery_verification import (
    VerificationWorker,
    compute_retry_eligibility,
)

router = APIRouter(prefix="/api/v1", tags=["Recovery Verification"])


def _serialize_verification(ver: RecoveryVerification) -> RecoveryVerificationOut:
    obs_sorted = sorted(
        ver.observations or [],
        key=lambda o: (o.cycle_number, o.id),
    )
    return RecoveryVerificationOut(
        id=ver.id,
        execution_id=ver.execution_id,
        incident_id=ver.incident_id,
        run_number=ver.run_number,
        status=ver.status,
        required_passes=ver.required_passes,
        current_streak=ver.current_streak,
        total_checks=ver.total_checks,
        passed_checks=ver.passed_checks,
        baseline_started_at=ver.baseline_started_at,
        failure_reason=ver.failure_reason,
        started_at=ver.started_at,
        deadline_at=ver.deadline_at,
        completed_at=ver.completed_at,
        created_at=ver.created_at,
        observations=[
            VerificationObservationOut(
                id=obs.id,
                verification_id=obs.verification_id,
                cycle_number=obs.cycle_number,
                check_type=obs.check_type,
                result=obs.result,
                observed_value=obs.observed_value,
                expected_condition=obs.expected_condition,
                evidence=obs.evidence or {},
                observed_at=obs.observed_at,
            )
            for obs in obs_sorted
        ],
    )


def _load_execution_verifications(
    db: Session, execution_id: int
) -> list[RecoveryVerification]:
    return list(
        db.scalars(
            select(RecoveryVerification)
            .options(joinedload(RecoveryVerification.observations))
            .where(RecoveryVerification.execution_id == execution_id)
            .order_by(desc(RecoveryVerification.run_number), desc(RecoveryVerification.id))
        )
        .unique()
        .all()
    )


@router.get(
    "/recovery-executions/{execution_id}/verification",
    response_model=ExecutionVerificationDetailResponse,
    summary="Get latest verification run, history, and observations for an execution",
)
def get_execution_verification(
    execution_id: int, request: Request, db: Session = Depends(get_db)
) -> ExecutionVerificationDetailResponse:
    settings: Settings = request.app.state.settings
    exec_row = db.scalar(
        select(RecoveryExecution).where(RecoveryExecution.id == execution_id)
    )
    if exec_row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Recovery execution {execution_id} not found.",
        )

    runs = _load_execution_verifications(db, execution_id)
    can_retry, disabled_reason = compute_retry_eligibility(
        settings=settings,
        execution=exec_row,
        verifications=runs,
    )
    serialized = [_serialize_verification(r) for r in runs]
    return ExecutionVerificationDetailResponse(
        execution_id=exec_row.id,
        execution_status=exec_row.status,
        execution_verification_status=exec_row.verification_status,
        incident_id=exec_row.incident_id,
        max_runs=settings.RECOVERY_VERIFICATION_MAX_RUNS,
        can_retry=can_retry,
        retry_disabled_reason=disabled_reason,
        latest=serialized[0] if serialized else None,
        history=serialized,
    )


@router.post(
    "/recovery-executions/{execution_id}/verification/retry",
    response_model=RecoveryVerificationOut,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Retry verification for a non-VERIFIED execution (never executes recovery)",
)
def retry_execution_verification(
    execution_id: int,
    body: RetryVerificationRequest,
    request: Request,
    x_operator_token: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> RecoveryVerificationOut:
    worker: VerificationWorker = request.app.state.verification_worker
    try:
        ver = worker.retry_verification(
            execution_id,
            actor=body.actor,
            reason=body.reason,
            token_header=x_operator_token,
        )
    except RecoveryError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    loaded = db.scalar(
        select(RecoveryVerification)
        .options(joinedload(RecoveryVerification.observations))
        .where(RecoveryVerification.id == ver.id)
    )
    return _serialize_verification(loaded or ver)


@router.get(
    "/incidents/{incident_id}/verification",
    response_model=IncidentVerificationDetailResponse,
    summary="Get verification state for the latest recovery execution of an incident",
)
def get_incident_verification(
    incident_id: int, request: Request, db: Session = Depends(get_db)
) -> IncidentVerificationDetailResponse:
    settings: Settings = request.app.state.settings
    exists_id = db.scalar(select(Incident.id).where(Incident.id == incident_id))
    if exists_id is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Incident {incident_id} not found.",
        )

    latest_exec = db.scalar(
        select(RecoveryExecution)
        .where(RecoveryExecution.incident_id == incident_id)
        .order_by(desc(RecoveryExecution.created_at), desc(RecoveryExecution.id))
        .limit(1)
    )
    if latest_exec is None:
        return IncidentVerificationDetailResponse(
            incident_id=incident_id,
            max_runs=settings.RECOVERY_VERIFICATION_MAX_RUNS,
            can_retry=False,
            retry_disabled_reason="No recovery execution recorded yet for this incident.",
            latest=None,
            history=[],
        )

    runs = _load_execution_verifications(db, latest_exec.id)
    can_retry, disabled_reason = compute_retry_eligibility(
        settings=settings,
        execution=latest_exec,
        verifications=runs,
    )
    serialized = [_serialize_verification(r) for r in runs]
    return IncidentVerificationDetailResponse(
        incident_id=incident_id,
        execution_id=latest_exec.id,
        execution_status=latest_exec.status,
        execution_action=latest_exec.action,
        execution_target=latest_exec.target,
        execution_verification_status=latest_exec.verification_status,
        max_runs=settings.RECOVERY_VERIFICATION_MAX_RUNS,
        can_retry=can_retry,
        retry_disabled_reason=disabled_reason,
        latest=serialized[0] if serialized else None,
        history=serialized,
    )
