"""Pydantic schemas for Sentinel incident management endpoints."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class IncidentOut(BaseModel):
    id: int
    incident_key: str
    rule_id: str
    title: str
    description: str
    severity: str
    status: str
    affected_service: str
    affected_component: str
    started_at: datetime
    last_observed_at: datetime
    resolved_at: datetime | None = None
    acknowledged_at: datetime | None = None
    acknowledged_by: str | None = None
    peak_value: float | None = None
    peak_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class IncidentListResponse(BaseModel):
    items: list[IncidentOut]
    total: int
    limit: int
    offset: int


class IncidentEventOut(BaseModel):
    id: int
    incident_id: int
    event_type: str
    message: str
    details: dict[str, Any]
    occurred_at: datetime


class IncidentTimelineResponse(BaseModel):
    incident_id: int
    events: list[IncidentEventOut]


class IncidentEvidenceOut(BaseModel):
    id: int
    incident_id: int
    evidence_ref: str
    kind: str
    captured_at: datetime
    summary: str
    data: dict[str, Any]
    is_current: bool


class IncidentEvidenceResponse(BaseModel):
    incident_id: int
    items: list[IncidentEvidenceOut]


class AcknowledgeIncidentRequest(BaseModel):
    acknowledged_by: str | None = Field(default=None, max_length=64)


class IncidentJourneyStageOut(BaseModel):
    stage_number: int
    key: str
    title: str
    status: str  # PENDING | RUNNING | COMPLETED | FAILED | SKIPPED
    timestamp: datetime | None = None
    summary: str
    details: dict[str, Any] = Field(default_factory=dict)


class IncidentJourneyResponse(BaseModel):
    incident_id: int
    incident_status: str
    current_stage: str
    stages: list[IncidentJourneyStageOut]
