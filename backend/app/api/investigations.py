"""API endpoints for AI incident investigations and AI provider status."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.database import get_db
from app.models.incident import Incident
from app.models.investigation import (
    Investigation,
    InvestigationEvidence,
    InvestigationStatus,
)
from app.schemas.investigations import (
    AIStatusResponse,
    InvestigationEvidenceOut,
    InvestigationEvidenceResponse,
    InvestigationListResponse,
    InvestigationOut,
)
from app.services.ai_provider import is_adaption_configured
from app.services.investigation_worker import (
    ActiveInvestigationExistsError,
    InvestigationIncidentNotFoundError,
    InvestigationWorker,
)

router = APIRouter(prefix="/api/v1", tags=["AI Investigations"])


def _serialize_investigation(inv: Investigation) -> InvestigationOut:
    return InvestigationOut(
        id=inv.id,
        incident_id=inv.incident_id,
        provider=inv.provider,
        model=inv.model,
        status=inv.status,
        trigger_type=inv.trigger_type,
        report=inv.report,
        error_code=inv.error_code,
        error_message=inv.error_message,
        created_at=inv.created_at,
        started_at=inv.started_at,
        completed_at=inv.completed_at,
        duration_ms=inv.duration_ms,
    )


@router.post(
    "/incidents/{incident_id}/investigate",
    response_model=InvestigationOut,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Trigger a manual investigation for an incident",
)
def trigger_investigation(
    incident_id: int, request: Request
) -> InvestigationOut:
    worker: InvestigationWorker = request.app.state.investigation_worker
    try:
        inv = worker.enqueue_manual(incident_id)
        return _serialize_investigation(inv)
    except InvestigationIncidentNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except ActiveInvestigationExistsError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc


@router.get(
    "/incidents/{incident_id}/investigations",
    response_model=list[InvestigationOut],
    summary="List all investigations for an incident",
)
def list_incident_investigations(
    incident_id: int, db: Session = Depends(get_db)
) -> list[InvestigationOut]:
    exists_id = db.scalar(select(Incident.id).where(Incident.id == incident_id))
    if exists_id is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Incident {incident_id} not found.",
        )
    rows = list(
        db.scalars(
            select(Investigation)
            .where(Investigation.incident_id == incident_id)
            .order_by(desc(Investigation.created_at), desc(Investigation.id))
        ).all()
    )
    return [_serialize_investigation(row) for row in rows]


@router.get(
    "/investigations",
    response_model=InvestigationListResponse,
    summary="List paginated investigations across all incidents",
)
def list_investigations(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> InvestigationListResponse:
    total = db.scalar(select(func.count(Investigation.id))) or 0
    rows = list(
        db.scalars(
            select(Investigation)
            .order_by(desc(Investigation.created_at), desc(Investigation.id))
            .offset(offset)
            .limit(limit)
        ).all()
    )
    return InvestigationListResponse(
        items=[_serialize_investigation(row) for row in rows],
        total=int(total),
        limit=limit,
        offset=offset,
    )


@router.get(
    "/investigations/{investigation_id}",
    response_model=InvestigationOut,
    summary="Get an investigation and its report",
)
def get_investigation(
    investigation_id: int, db: Session = Depends(get_db)
) -> InvestigationOut:
    inv = db.scalar(select(Investigation).where(Investigation.id == investigation_id))
    if inv is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Investigation {investigation_id} not found.",
        )
    return _serialize_investigation(inv)


@router.get(
    "/investigations/{investigation_id}/evidence",
    response_model=InvestigationEvidenceResponse,
    summary="Get sanitised evidence captured for an investigation",
)
def get_investigation_evidence(
    investigation_id: int, db: Session = Depends(get_db)
) -> InvestigationEvidenceResponse:
    exists_id = db.scalar(
        select(Investigation.id).where(Investigation.id == investigation_id)
    )
    if exists_id is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Investigation {investigation_id} not found.",
        )
    rows = list(
        db.scalars(
            select(InvestigationEvidence)
            .where(InvestigationEvidence.investigation_id == investigation_id)
            .order_by(InvestigationEvidence.id.asc())
        ).all()
    )
    return InvestigationEvidenceResponse(
        investigation_id=investigation_id,
        items=[
            InvestigationEvidenceOut(
                id=row.id,
                investigation_id=row.investigation_id,
                ref=row.ref,
                evidence_type=row.evidence_type,
                source=row.source,
                observed_at=row.observed_at,
                summary=row.summary,
                data=row.data or {},
            )
            for row in rows
        ],
    )


@router.get(
    "/ai/status",
    response_model=AIStatusResponse,
    summary="Report AI investigation provider status without exposing secrets",
)
def get_ai_status(
    request: Request, db: Session = Depends(get_db)
) -> AIStatusResponse:
    settings: Settings = request.app.state.settings
    worker: InvestigationWorker = request.app.state.investigation_worker
    provider_name, model_name = worker.active_provider_info()
    active_count = (
        db.scalar(
            select(func.count(Investigation.id)).where(
                Investigation.status.in_(
                    (
                        InvestigationStatus.QUEUED.value,
                        InvestigationStatus.RUNNING.value,
                    )
                )
            )
        )
        or 0
    )
    rt = worker.runtime_status
    return AIStatusResponse(
        enabled=settings.ADAPTION_AI_ENABLED,
        configured=is_adaption_configured(settings),
        provider=provider_name,
        model=model_name,
        auto_investigate=settings.AI_AUTO_INVESTIGATE,
        auto_investigate_delay_seconds=settings.AI_AUTO_INVESTIGATE_DELAY_SECONDS,
        active_investigations=int(active_count),
        last_success_at=rt.last_success_at,
        last_error_at=rt.last_error_at,
        last_error_message=rt.last_error_message,
    )
