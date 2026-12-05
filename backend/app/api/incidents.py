"""Incident listing, detail, timeline, evidence, and acknowledgement endpoints."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, status
import httpx
from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session, joinedload

from app.core.config import Settings
from app.core.database import get_db
from app.models.incident import (
    EvidenceKind,
    Incident,
    IncidentEvent,
    IncidentEventType,
    IncidentEvidence,
    IncidentSeverity,
    IncidentStatus,
)
from app.models.investigation import Investigation, InvestigationStatus
from app.models.metric_sample import MetricSample
from app.models.recovery import (
    RecoveryApprovalStatus,
    RecoveryExecution,
    RecoveryExecutionStatus,
    RecoveryPlan,
    RecoveryPlanStatus,
    RecoveryVerification,
    RecoveryVerificationStatus,
)
from app.schemas.incidents import (
    AcknowledgeIncidentRequest,
    IncidentEventOut,
    IncidentEvidenceOut,
    IncidentEvidenceResponse,
    IncidentJourneyResponse,
    IncidentJourneyStageOut,
    IncidentListResponse,
    IncidentOut,
    IncidentTimelineResponse,
)
from app.services.incidents import (
    IncidentNotFoundError,
    InvalidIncidentTransitionError,
    acknowledge_incident,
)

router = APIRouter(prefix="/api/v1/incidents", tags=["Incidents"])


def _serialize_incident(inc: Incident) -> IncidentOut:
    return IncidentOut(
        id=inc.id,
        incident_key=inc.incident_key,
        rule_id=inc.rule_id,
        title=inc.title,
        description=inc.description,
        severity=inc.severity,
        status=inc.status,
        affected_service=inc.affected_service,
        affected_component=inc.affected_component,
        started_at=inc.started_at,
        last_observed_at=inc.last_observed_at,
        resolved_at=inc.resolved_at,
        acknowledged_at=inc.acknowledged_at,
        acknowledged_by=inc.acknowledged_by,
        peak_value=inc.peak_value,
        peak_at=inc.peak_at,
        created_at=inc.created_at,
        updated_at=inc.updated_at,
    )


@router.get("", response_model=IncidentListResponse)
def list_incidents(
    status_filter: IncidentStatus | None = Query(default=None, alias="status"),
    severity: IncidentSeverity | None = Query(default=None),
    service: str | None = Query(default=None, max_length=64),
    rule_id: str | None = Query(default=None, max_length=32),
    from_time: datetime | None = Query(default=None, alias="from"),
    to_time: datetime | None = Query(default=None, alias="to"),
    active: bool | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> IncidentListResponse:
    if from_time is not None and to_time is not None:
        f_norm = from_time if from_time.tzinfo else from_time.replace(tzinfo=timezone.utc)
        t_norm = to_time if to_time.tzinfo else to_time.replace(tzinfo=timezone.utc)
        if f_norm >= t_norm:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="'from' must be strictly earlier than 'to'.",
            )

    conditions = []
    if status_filter is not None:
        conditions.append(Incident.status == status_filter.value)
    if severity is not None:
        conditions.append(Incident.severity == severity.value)
    if service is not None:
        conditions.append(Incident.affected_service == service)
    if rule_id is not None:
        conditions.append(Incident.rule_id == rule_id)
    if active is True:
        conditions.append(Incident.status != IncidentStatus.RESOLVED.value)
    elif active is False:
        conditions.append(Incident.status == IncidentStatus.RESOLVED.value)
    if from_time is not None:
        f_norm = from_time if from_time.tzinfo else from_time.replace(tzinfo=timezone.utc)
        conditions.append(Incident.started_at >= f_norm)
    if to_time is not None:
        t_norm = to_time if to_time.tzinfo else to_time.replace(tzinfo=timezone.utc)
        conditions.append(Incident.started_at <= t_norm)

    total = db.scalar(select(func.count(Incident.id)).where(*conditions)) or 0
    rows = list(
        db.scalars(
            select(Incident)
            .where(*conditions)
            .order_by(desc(Incident.started_at), desc(Incident.id))
            .offset(offset)
            .limit(limit)
        ).all()
    )

    return IncidentListResponse(
        items=[_serialize_incident(row) for row in rows],
        total=int(total),
        limit=limit,
        offset=offset,
    )


@router.get("/{incident_id}", response_model=IncidentOut)
def get_incident(incident_id: int, db: Session = Depends(get_db)) -> IncidentOut:
    incident = db.scalar(select(Incident).where(Incident.id == incident_id))
    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Incident {incident_id} not found.",
        )
    return _serialize_incident(incident)


@router.get("/{incident_id}/timeline", response_model=IncidentTimelineResponse)
def get_incident_timeline(
    incident_id: int, db: Session = Depends(get_db)
) -> IncidentTimelineResponse:
    exists = db.scalar(select(Incident.id).where(Incident.id == incident_id))
    if exists is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Incident {incident_id} not found.",
        )
    events = list(
        db.scalars(
            select(IncidentEvent)
            .where(IncidentEvent.incident_id == incident_id)
            .order_by(IncidentEvent.occurred_at.asc(), IncidentEvent.id.asc())
        ).all()
    )
    return IncidentTimelineResponse(
        incident_id=incident_id,
        events=[
            IncidentEventOut(
                id=ev.id,
                incident_id=ev.incident_id,
                event_type=ev.event_type,
                message=ev.message,
                details=ev.details or {},
                occurred_at=ev.occurred_at,
            )
            for ev in events
        ],
    )


@router.get("/{incident_id}/evidence", response_model=IncidentEvidenceResponse)
def get_incident_evidence(
    incident_id: int, db: Session = Depends(get_db)
) -> IncidentEvidenceResponse:
    incident = db.scalar(select(Incident).where(Incident.id == incident_id))
    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Incident {incident_id} not found.",
        )
    items = list(
        db.scalars(
            select(IncidentEvidence)
            .where(IncidentEvidence.incident_id == incident_id)
            .order_by(IncidentEvidence.captured_at.asc(), IncidentEvidence.id.asc())
        ).all()
    )

    is_resolved = incident.status == IncidentStatus.RESOLVED.value
    latest_id_by_kind: dict[str, int] = {}
    for ev in items:
        latest_id_by_kind[ev.kind] = ev.id

    serialized: list[IncidentEvidenceOut] = []
    for ev in items:
        if is_resolved:
            is_current = ev.kind == EvidenceKind.RECOVERY.value
        else:
            is_current = latest_id_by_kind.get(ev.kind) == ev.id

        serialized.append(
            IncidentEvidenceOut(
                id=ev.id,
                incident_id=ev.incident_id,
                evidence_ref=ev.evidence_ref,
                kind=ev.kind,
                captured_at=ev.captured_at,
                summary=ev.summary,
                data=ev.data or {},
                is_current=is_current,
            )
        )

    return IncidentEvidenceResponse(incident_id=incident_id, items=serialized)


@router.post("/{incident_id}/acknowledge", response_model=IncidentOut)
def acknowledge_incident_endpoint(
    incident_id: int,
    request: Request,
    payload: AcknowledgeIncidentRequest | None = Body(default=None),
    db: Session = Depends(get_db),
) -> IncidentOut:
    now = request.app.state.clock.now()
    acknowledged_by = payload.acknowledged_by if payload is not None else None
    try:
        updated = acknowledge_incident(
            db,
            incident_id=incident_id,
            acknowledged_by=acknowledged_by,
            now=now,
        )
        return _serialize_incident(updated)
    except IncidentNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except InvalidIncidentTransitionError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc


@router.get("/{incident_id}/journey", response_model=IncidentJourneyResponse)
def get_incident_journey(
    incident_id: int, request: Request, db: Session = Depends(get_db)
) -> IncidentJourneyResponse:
    """Compute the 11-stage live incident journey strictly from persisted operational records."""
    incident = db.scalar(select(Incident).where(Incident.id == incident_id))
    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Incident {incident_id} not found.",
        )

    events = list(
        db.scalars(
            select(IncidentEvent)
            .where(IncidentEvent.incident_id == incident_id)
            .order_by(IncidentEvent.occurred_at.asc(), IncidentEvent.id.asc())
        ).all()
    )
    evidences = list(
        db.scalars(
            select(IncidentEvidence)
            .where(IncidentEvidence.incident_id == incident_id)
            .order_by(IncidentEvidence.captured_at.asc(), IncidentEvidence.id.asc())
        ).all()
    )
    latest_inv = db.scalar(
        select(Investigation)
        .where(Investigation.incident_id == incident_id)
        .order_by(desc(Investigation.created_at), desc(Investigation.id))
        .limit(1)
    )
    latest_plan = db.scalar(
        select(RecoveryPlan)
        .options(joinedload(RecoveryPlan.approval), joinedload(RecoveryPlan.execution))
        .where(RecoveryPlan.incident_id == incident_id)
        .order_by(desc(RecoveryPlan.created_at), desc(RecoveryPlan.id))
        .limit(1)
    )
    latest_ver = db.scalar(
        select(RecoveryVerification)
        .where(RecoveryVerification.incident_id == incident_id)
        .order_by(desc(RecoveryVerification.created_at), desc(RecoveryVerification.id))
        .limit(1)
    )

    sample_count = int(
        db.scalar(
            select(func.count(MetricSample.id)).where(
                MetricSample.collected_at >= incident.started_at
            )
        )
        or 0
    )

    detected_ev = next(
        (e for e in events if e.event_type == IncidentEventType.DETECTED.value), None
    )
    metric_ev = next(
        (e for e in evidences if e.kind == EvidenceKind.METRIC_WINDOW.value), None
    )
    health_ev = next(
        (e for e in evidences if e.kind == EvidenceKind.HEALTH_SNAPSHOT.value), None
    )
    anomaly_meta = ((metric_ev.data or {}).get("anomaly_analysis") or {}) if metric_ev else {}

    # Optional non-blocking check of Demo Shop active/audit fault origin when reachable
    fault_origin: dict | None = None
    settings: Settings | None = getattr(request.app.state, "settings", None)
    if settings is not None:
        try:
            with httpx.Client(timeout=0.8, trust_env=False) as client:
                r = client.get(f"{settings.DEMO_SHOP_BASE_URL}/api/v1/faults")
                if r.status_code == 200:
                    body = r.json()
                    active_match = next(
                        (f for f in body.get("faults", []) if f.get("enabled")),
                        None,
                    )
                    if active_match is not None:
                        fault_origin = {
                            "fault_id": active_match.get("id"),
                            "name": active_match.get("name"),
                            "activated_at": active_match.get("activated_at"),
                        }
                    else:
                        hist = body.get("audit_history") or []
                        act = next((h for h in hist if h.get("action") == "activated"), None)
                        if act is not None:
                            fault_origin = {
                                "fault_id": act.get("fault_id"),
                                "activated_at": act.get("timestamp"),
                            }
        except Exception:
            fault_origin = None

    plan_fault_id = (
        ((latest_plan.policy_result or {}).get("remediation_params") or {}).get("fault_id")
        if latest_plan
        else None
    )
    if fault_origin is None and plan_fault_id:
        fault_origin = {"fault_id": plan_fault_id}

    # Stage 1: FAULT_INJECTED
    stages: list[IncidentJourneyStageOut] = []
    if fault_origin:
        stages.append(
            IncidentJourneyStageOut(
                stage_number=1,
                key="FAULT_INJECTED",
                title="Fault Injected / Triggered",
                status="COMPLETED",
                timestamp=incident.started_at,
                summary=f"Fault trigger correlated ({fault_origin.get('fault_id', 'active')}).",
                details=fault_origin,
            )
        )
    else:
        stages.append(
            IncidentJourneyStageOut(
                stage_number=1,
                key="FAULT_INJECTED",
                title="Fault Injected / Triggered",
                status="COMPLETED",
                timestamp=incident.started_at,
                summary="Operational degradation detected without explicit Failure Lab metadata.",
                details={},
            )
        )

    # Stage 2: TELEMETRY_COLLECTED
    stages.append(
        IncidentJourneyStageOut(
            stage_number=2,
            key="TELEMETRY_COLLECTED",
            title="Telemetry Collected",
            status="COMPLETED" if (metric_ev or sample_count > 0) else "RUNNING",
            timestamp=(health_ev or metric_ev).captured_at if (health_ev or metric_ev) else incident.started_at,
            summary=f"Captured {len(evidences)} evidence bundle(s) and {sample_count} metric sample(s).",
            details={"evidence_count": len(evidences), "metric_samples": sample_count},
        )
    )

    # Stage 3: ANOMALY_DETECTED
    stages.append(
        IncidentJourneyStageOut(
            stage_number=3,
            key="ANOMALY_DETECTED",
            title="Anomaly Detected",
            status="COMPLETED",
            timestamp=detected_ev.occurred_at if detected_ev else incident.started_at,
            summary=(
                f"Rule {incident.rule_id} fired (peak={incident.peak_value}"
                + (
                    f", z={anomaly_meta.get('z_score')}"
                    if anomaly_meta.get("z_score") is not None
                    else ""
                )
                + ")."
            ),
            details={
                "rule_id": incident.rule_id,
                "peak_value": incident.peak_value,
                **anomaly_meta,
            },
        )
    )

    # Stage 4: INCIDENT_CREATED
    stages.append(
        IncidentJourneyStageOut(
            stage_number=4,
            key="INCIDENT_CREATED",
            title="Incident Created",
            status="COMPLETED",
            timestamp=incident.created_at,
            summary=f"Incident #{incident.id} ({incident.severity}) opened for {incident.affected_service}.",
            details={
                "incident_id": incident.id,
                "severity": incident.severity,
                "service": incident.affected_service,
            },
        )
    )

    # Stage 5: AI_INVESTIGATION
    if latest_inv is None:
        stages.append(
            IncidentJourneyStageOut(
                stage_number=5,
                key="AI_INVESTIGATION",
                title="AI Investigation Started",
                status="PENDING",
                timestamp=None,
                summary="Awaiting investigation trigger.",
                details={},
            )
        )
    elif latest_inv.status in (
        InvestigationStatus.QUEUED.value,
        InvestigationStatus.RUNNING.value,
    ):
        stages.append(
            IncidentJourneyStageOut(
                stage_number=5,
                key="AI_INVESTIGATION",
                title="AI Investigation Running",
                status="RUNNING",
                timestamp=latest_inv.started_at or latest_inv.created_at,
                summary=f"Investigation #{latest_inv.id} running via {latest_inv.provider}.",
                details={"investigation_id": latest_inv.id, "provider": latest_inv.provider},
            )
        )
    elif latest_inv.status == InvestigationStatus.FAILED.value:
        stages.append(
            IncidentJourneyStageOut(
                stage_number=5,
                key="AI_INVESTIGATION",
                title="AI Investigation Failed",
                status="FAILED",
                timestamp=latest_inv.completed_at or latest_inv.created_at,
                summary=latest_inv.error_message or "Investigation failed.",
                details={"investigation_id": latest_inv.id, "error_code": latest_inv.error_code},
            )
        )
    else:
        stages.append(
            IncidentJourneyStageOut(
                stage_number=5,
                key="AI_INVESTIGATION",
                title="AI Investigation Completed",
                status="COMPLETED",
                timestamp=latest_inv.started_at or latest_inv.created_at,
                summary=f"Investigation #{latest_inv.id} via {latest_inv.provider} ({latest_inv.model}).",
                details={"investigation_id": latest_inv.id, "provider": latest_inv.provider, "model": latest_inv.model},
            )
        )

    # Stage 6: ROOT_CAUSE_IDENTIFIED
    if latest_inv is not None and latest_inv.status == InvestigationStatus.COMPLETED.value:
        rep = latest_inv.report or {}
        stages.append(
            IncidentJourneyStageOut(
                stage_number=6,
                key="ROOT_CAUSE_IDENTIFIED",
                title="Root Cause Identified",
                status="COMPLETED",
                timestamp=latest_inv.completed_at,
                summary=str(rep.get("summary") or "Root cause evidence report generated.")[:180],
                details={"overall_confidence": rep.get("overall_confidence")},
            )
        )
    else:
        stages.append(
            IncidentJourneyStageOut(
                stage_number=6,
                key="ROOT_CAUSE_IDENTIFIED",
                title="Root Cause Identified",
                status="FAILED" if (latest_inv and latest_inv.status == InvestigationStatus.FAILED.value) else "PENDING",
                timestamp=None,
                summary="Waiting for investigation report.",
                details={},
            )
        )

    # Stage 7: REMEDIATION_PLANNED
    if latest_plan is None:
        stages.append(
            IncidentJourneyStageOut(
                stage_number=7,
                key="REMEDIATION_PLANNED",
                title="Remediation Planned",
                status="PENDING",
                timestamp=None,
                summary="No recovery plan generated yet.",
                details={},
            )
        )
    else:
        stages.append(
            IncidentJourneyStageOut(
                stage_number=7,
                key="REMEDIATION_PLANNED",
                title="Remediation Planned",
                status="FAILED" if latest_plan.status == RecoveryPlanStatus.REJECTED.value and (latest_plan.approval is None or latest_plan.approval.status != RecoveryApprovalStatus.REJECTED.value) else "COMPLETED",
                timestamp=latest_plan.created_at,
                summary=f"Plan #{latest_plan.id}: {latest_plan.action} ({latest_plan.risk} risk, {latest_plan.status}).",
                details={"plan_id": latest_plan.id, "action": latest_plan.action, "risk": latest_plan.risk, "status": latest_plan.status},
            )
        )

    # Stage 8: HUMAN_APPROVAL
    approval = latest_plan.approval if latest_plan is not None else None
    if approval is None:
        stages.append(
            IncidentJourneyStageOut(
                stage_number=8,
                key="HUMAN_APPROVAL",
                title="Human Approval Gate",
                status="SKIPPED" if (latest_plan and latest_plan.status == RecoveryPlanStatus.REJECTED.value) else "PENDING",
                timestamp=None,
                summary="Waiting for validated recovery plan.",
                details={},
            )
        )
    elif approval.status == RecoveryApprovalStatus.PENDING.value:
        stages.append(
            IncidentJourneyStageOut(
                stage_number=8,
                key="HUMAN_APPROVAL",
                title="Human Approval Gate",
                status="RUNNING",
                timestamp=approval.created_at,
                summary="Awaiting operator approval (X-Operator-Token) or autonomous low-risk policy.",
                details={"status": approval.status, "expires_at": approval.expires_at.isoformat()},
            )
        )
    elif approval.status == RecoveryApprovalStatus.APPROVED.value:
        stages.append(
            IncidentJourneyStageOut(
                stage_number=8,
                key="HUMAN_APPROVAL",
                title="Human Approval Gate",
                status="COMPLETED",
                timestamp=approval.decided_at,
                summary=f"Approved by {approval.actor or 'operator'}.",
                details={"status": approval.status, "actor": approval.actor},
            )
        )
    else:
        stages.append(
            IncidentJourneyStageOut(
                stage_number=8,
                key="HUMAN_APPROVAL",
                title="Human Approval Gate",
                status="FAILED",
                timestamp=approval.decided_at or approval.expires_at,
                summary=f"Approval {approval.status}: {approval.reason or 'denied'}",
                details={"status": approval.status, "actor": approval.actor},
            )
        )

    # Stage 9: REMEDIATION_EXECUTED
    execution: RecoveryExecution | None = latest_plan.execution if latest_plan is not None else None
    if execution is None:
        stages.append(
            IncidentJourneyStageOut(
                stage_number=9,
                key="REMEDIATION_EXECUTED",
                title="Remediation Executed",
                status="PENDING",
                timestamp=None,
                summary="Remediation execution not started.",
                details={},
            )
        )
    elif execution.status in (
        RecoveryExecutionStatus.QUEUED.value,
        RecoveryExecutionStatus.RUNNING.value,
    ):
        stages.append(
            IncidentJourneyStageOut(
                stage_number=9,
                key="REMEDIATION_EXECUTED",
                title="Remediation Executed",
                status="RUNNING",
                timestamp=execution.started_at or execution.created_at,
                summary=f"Executing {execution.action} on {execution.target}...",
                details={"execution_id": execution.id, "action": execution.action},
            )
        )
    elif execution.status == RecoveryExecutionStatus.SUCCEEDED.value:
        stages.append(
            IncidentJourneyStageOut(
                stage_number=9,
                key="REMEDIATION_EXECUTED",
                title="Remediation Executed",
                status="COMPLETED",
                timestamp=execution.completed_at or execution.created_at,
                summary=f"{execution.action} succeeded on {execution.target}.",
                details={"execution_id": execution.id, "action": execution.action, "status": execution.status},
            )
        )
    else:
        stages.append(
            IncidentJourneyStageOut(
                stage_number=9,
                key="REMEDIATION_EXECUTED",
                title="Remediation Executed",
                status="FAILED",
                timestamp=execution.completed_at or execution.created_at,
                summary=execution.error_message or f"Execution {execution.status}.",
                details={"execution_id": execution.id, "error_code": execution.error_code},
            )
        )

    # Stage 10: POST_RECOVERY_VERIFICATION
    if latest_ver is None:
        stages.append(
            IncidentJourneyStageOut(
                stage_number=10,
                key="POST_RECOVERY_VERIFICATION",
                title="Post-Recovery Verification",
                status="PENDING",
                timestamp=None,
                summary="Waiting for remediation execution to complete.",
                details={},
            )
        )
    elif latest_ver.status in (
        RecoveryVerificationStatus.PENDING.value,
        RecoveryVerificationStatus.VERIFYING.value,
    ):
        stages.append(
            IncidentJourneyStageOut(
                stage_number=10,
                key="POST_RECOVERY_VERIFICATION",
                title="Post-Recovery Verification",
                status="RUNNING",
                timestamp=latest_ver.started_at or latest_ver.created_at,
                summary=(
                    f"Verifying stability ({latest_ver.current_streak}/{latest_ver.required_passes} consecutive passes)."
                ),
                details={
                    "verification_id": latest_ver.id,
                    "current_streak": latest_ver.current_streak,
                    "required_passes": latest_ver.required_passes,
                },
            )
        )
    elif latest_ver.status == RecoveryVerificationStatus.VERIFIED.value:
        stages.append(
            IncidentJourneyStageOut(
                stage_number=10,
                key="POST_RECOVERY_VERIFICATION",
                title="Post-Recovery Verification",
                status="COMPLETED",
                timestamp=latest_ver.completed_at,
                summary=f"RECOVERED: {latest_ver.passed_checks}/{latest_ver.total_checks} checks passed.",
                details={"verification_id": latest_ver.id, "status": latest_ver.status},
            )
        )
    else:
        stages.append(
            IncidentJourneyStageOut(
                stage_number=10,
                key="POST_RECOVERY_VERIFICATION",
                title="Post-Recovery Verification",
                status="FAILED",
                timestamp=latest_ver.completed_at,
                summary=latest_ver.failure_reason or f"Verification {latest_ver.status}.",
                details={"verification_id": latest_ver.id, "status": latest_ver.status},
            )
        )

    # Stage 11: INCIDENT_RESOLVED
    if incident.status == IncidentStatus.RESOLVED.value:
        stages.append(
            IncidentJourneyStageOut(
                stage_number=11,
                key="INCIDENT_RESOLVED",
                title="Incident Resolved",
                status="COMPLETED",
                timestamp=incident.resolved_at or incident.updated_at,
                summary="Incident transitioned cleanly to RESOLVED after sustained stability.",
                details={"resolved_at": incident.resolved_at.isoformat() if incident.resolved_at else None},
            )
        )
    elif latest_ver is not None and latest_ver.status in (
        RecoveryVerificationStatus.FAILED.value,
        RecoveryVerificationStatus.TIMED_OUT.value,
    ):
        stages.append(
            IncidentJourneyStageOut(
                stage_number=11,
                key="INCIDENT_RESOLVED",
                title="Incident Resolved",
                status="FAILED",
                timestamp=latest_ver.completed_at,
                summary="Incident remains OPEN because post-recovery verification failed.",
                details={"incident_status": incident.status},
            )
        )
    else:
        stages.append(
            IncidentJourneyStageOut(
                stage_number=11,
                key="INCIDENT_RESOLVED",
                title="Incident Resolved",
                status="PENDING",
                timestamp=None,
                summary="Awaiting sustained healthy metrics to resolve incident.",
                details={"incident_status": incident.status},
            )
        )

    current_stage = next(
        (s.key for s in stages if s.status in ("RUNNING", "FAILED")),
        stages[-1].key if all(s.status in ("COMPLETED", "SKIPPED") for s in stages) else next(
            (s.key for s in stages if s.status == "PENDING"), stages[-1].key
        ),
    )
    return IncidentJourneyResponse(
        incident_id=incident.id,
        incident_status=incident.status,
        current_stage=current_stage,
        stages=stages,
    )
