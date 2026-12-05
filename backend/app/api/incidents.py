"""Incident listing, detail, timeline, evidence, and acknowledgement endpoints."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, status
from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.incident import (
    EvidenceKind,
    Incident,
    IncidentEvent,
    IncidentEvidence,
    IncidentSeverity,
    IncidentStatus,
)
from app.schemas.incidents import (
    AcknowledgeIncidentRequest,
    IncidentEventOut,
    IncidentEvidenceOut,
    IncidentEvidenceResponse,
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
