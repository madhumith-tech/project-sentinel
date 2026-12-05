"""API endpoints for Phase 6 advisory incident learning, stats, warnings, and insights."""

from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.database import get_db
from app.models.incident import Incident, IncidentStatus
from app.models.intelligence import InsightStatus, InsightType, OperationalInsight
from app.schemas.intelligence import (
    AcknowledgeInsightRequest,
    DismissInsightRequest,
    EarlyWarningEvaluationOut,
    IntelligenceOverviewResponse,
    OperationalInsightOut,
    OperationalInsightsListResponse,
    RecoveryEffectivenessItem,
    RecoveryEffectivenessResponse,
    ServiceSummaryItem,
    ServiceSummaryResponse,
    SimilarIncidentOut,
    SimilarIncidentsResponse,
)
from app.services.clock import Clock
from app.services.intelligence import (
    IntelligenceWorker,
    compute_recovery_effectiveness,
    compute_service_summaries,
    compute_similar_and_recurrence,
    evaluate_early_warnings,
)
from app.services.recovery_service import RecoveryError

router = APIRouter(prefix="/api/v1/intelligence", tags=["Incident Intelligence"])


def _serialize_insight(row: OperationalInsight) -> OperationalInsightOut:
    return OperationalInsightOut(
        id=row.id,
        type=row.type,
        service=row.service,
        incident_id=row.incident_id,
        level=row.level,
        evidence=row.evidence or {},
        explanation=row.explanation,
        status=row.status,
        dedup_key=row.dedup_key,
        actor=row.actor,
        decided_at=row.decided_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
        expires_at=row.expires_at,
    )


@router.get(
    "/overview",
    response_model=IntelligenceOverviewResponse,
    summary="Advisory overview: incident counts, recurrences, verification rate, and warning checks",
)
def get_intelligence_overview(
    request: Request, db: Session = Depends(get_db)
) -> IntelligenceOverviewResponse:
    settings: Settings = request.app.state.settings
    clock: Clock = request.app.state.clock
    now = clock.now()

    total_incidents = db.scalar(select(func.count(Incident.id))) or 0
    active_incidents = (
        db.scalar(
            select(func.count(Incident.id)).where(
                Incident.status != IncidentStatus.RESOLVED.value
            )
        )
        or 0
    )

    rec_cutoff = now - timedelta(hours=settings.INTELLIGENCE_RECURRENCE_WINDOW_HOURS)
    recent_incs = list(
        db.scalars(
            select(Incident)
            .where(Incident.started_at >= rec_cutoff)
            .order_by(desc(Incident.started_at))
            .limit(500)
        ).all()
    )
    pair_counts: dict[tuple[str, str], int] = {}
    for inc in recent_incs:
        key = (inc.rule_id, inc.affected_service)
        pair_counts[key] = pair_counts.get(key, 0) + 1
    recurring_patterns = sum(1 for cnt in pair_counts.values() if cnt >= 2)

    active_insights = (
        db.scalar(
            select(func.count(OperationalInsight.id)).where(
                OperationalInsight.status == InsightStatus.ACTIVE.value
            )
        )
        or 0
    )
    active_warnings = (
        db.scalar(
            select(func.count(OperationalInsight.id)).where(
                OperationalInsight.status == InsightStatus.ACTIVE.value,
                OperationalInsight.type == InsightType.EARLY_WARNING.value,
            )
        )
        or 0
    )

    eff = compute_recovery_effectiveness(db)
    verified_total = sum(i["verified"] for i in eff["items"])
    finished_total = sum(i["finished_verifications"] for i in eff["items"])
    overall_verified_rate = (
        round(verified_total / finished_total, 4) if finished_total > 0 else None
    )

    warnings = evaluate_early_warnings(db, settings, now=now)
    return IntelligenceOverviewResponse(
        total_incidents=int(total_incidents),
        active_incidents=int(active_incidents),
        recurring_patterns=recurring_patterns,
        active_insights=int(active_insights),
        active_warnings=int(active_warnings),
        total_executions=eff["total_executions"],
        verified_executions=verified_total,
        finished_verifications=finished_total,
        overall_verified_rate=overall_verified_rate,
        metric_retention_hours=settings.METRIC_RETENTION_HOURS,
        recurrence_window_hours=settings.INTELLIGENCE_RECURRENCE_WINDOW_HOURS,
        warning_evaluations=[EarlyWarningEvaluationOut(**w) for w in warnings],
    )


@router.get(
    "/incidents/{incident_id}/similar",
    response_model=SimilarIncidentsResponse,
    summary="Find explainable similar past incidents and recurrence status",
)
def get_similar_incidents(
    incident_id: int,
    request: Request,
    limit: int = Query(default=10, ge=1, le=50),
    db: Session = Depends(get_db),
) -> SimilarIncidentsResponse:
    settings: Settings = request.app.state.settings
    clock: Clock = request.app.state.clock
    try:
        res = compute_similar_and_recurrence(
            db, settings, incident_id=incident_id, now=clock.now(), limit=limit
        )
    except RecoveryError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    return SimilarIncidentsResponse(
        incident_id=res["incident_id"],
        rule_id=res["rule_id"],
        affected_service=res["affected_service"],
        is_recurring=res["is_recurring"],
        recurrence_count=res["recurrence_count"],
        recurrence_window_hours=res["recurrence_window_hours"],
        similar_incidents=[SimilarIncidentOut(**item) for item in res["similar_incidents"]],
    )


@router.get(
    "/recovery-effectiveness",
    response_model=RecoveryEffectivenessResponse,
    summary="Execution and verification effectiveness grouped by action and service",
)
def get_recovery_effectiveness(
    db: Session = Depends(get_db),
) -> RecoveryEffectivenessResponse:
    eff = compute_recovery_effectiveness(db)
    return RecoveryEffectivenessResponse(
        total_executions=eff["total_executions"],
        items=[RecoveryEffectivenessItem(**item) for item in eff["items"]],
    )


@router.get(
    "/services",
    response_model=ServiceSummaryResponse,
    summary="Per-service incident counts, recurrences, resolution metrics, and risk levels",
)
def get_service_summaries(
    request: Request, db: Session = Depends(get_db)
) -> ServiceSummaryResponse:
    settings: Settings = request.app.state.settings
    clock: Clock = request.app.state.clock
    summary = compute_service_summaries(db, settings, now=clock.now())
    return ServiceSummaryResponse(
        recurrence_window_hours=summary["recurrence_window_hours"],
        items=[ServiceSummaryItem(**item) for item in summary["items"]],
    )


@router.get(
    "/insights",
    response_model=OperationalInsightsListResponse,
    summary="List operational insights (early warnings and recurring incidents)",
)
def list_operational_insights(
    status_filter: str | None = Query(default=None, alias="status", max_length=32),
    type_filter: str | None = Query(default=None, alias="type", max_length=32),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> OperationalInsightsListResponse:
    conditions = []
    if status_filter:
        conditions.append(OperationalInsight.status == status_filter)
    if type_filter:
        conditions.append(OperationalInsight.type == type_filter)

    total = (
        db.scalar(select(func.count(OperationalInsight.id)).where(*conditions)) or 0
    )
    rows = list(
        db.scalars(
            select(OperationalInsight)
            .where(*conditions)
            .order_by(desc(OperationalInsight.updated_at), desc(OperationalInsight.id))
            .offset(offset)
            .limit(limit)
        ).all()
    )
    return OperationalInsightsListResponse(
        total=int(total),
        items=[_serialize_insight(row) for row in rows],
    )


@router.post(
    "/insights/{insight_id}/acknowledge",
    response_model=OperationalInsightOut,
    summary="Acknowledge an operational insight (requires X-Operator-Token)",
)
def acknowledge_operational_insight(
    insight_id: int,
    body: AcknowledgeInsightRequest,
    request: Request,
    x_operator_token: str | None = Header(default=None),
) -> OperationalInsightOut:
    worker: IntelligenceWorker = request.app.state.intelligence_worker
    try:
        row = worker.acknowledge_insight(
            insight_id, actor=body.actor, token_header=x_operator_token
        )
        return _serialize_insight(row)
    except RecoveryError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.post(
    "/insights/{insight_id}/dismiss",
    response_model=OperationalInsightOut,
    summary="Dismiss an operational insight (requires X-Operator-Token)",
)
def dismiss_operational_insight(
    insight_id: int,
    body: DismissInsightRequest,
    request: Request,
    x_operator_token: str | None = Header(default=None),
) -> OperationalInsightOut:
    worker: IntelligenceWorker = request.app.state.intelligence_worker
    try:
        row = worker.dismiss_insight(
            insight_id,
            actor=body.actor,
            reason=body.reason,
            token_header=x_operator_token,
        )
        return _serialize_insight(row)
    except RecoveryError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
