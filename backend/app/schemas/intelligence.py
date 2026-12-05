"""Pydantic schemas for Phase 6 incident learning, statistics, warnings, and insights."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator


class SimilarIncidentOut(BaseModel):
    incident_id: int
    title: str
    rule_id: str
    affected_service: str
    affected_component: str
    status: str
    started_at: datetime
    score: float
    matching_factors: list[str]
    recovery_action: str | None = None
    execution_status: str | None = None
    verification_status: str | None = None
    resolution_seconds: float | None = None


class SimilarIncidentsResponse(BaseModel):
    incident_id: int
    rule_id: str
    affected_service: str
    is_recurring: bool
    recurrence_count: int
    recurrence_window_hours: float
    similar_incidents: list[SimilarIncidentOut]


class RecoveryEffectivenessItem(BaseModel):
    action: str
    service: str
    executed: int
    execution_succeeded: int
    execution_success_rate: float | None = None
    verified: int
    failed: int
    inconclusive_or_timed_out: int
    pending: int
    finished_verifications: int
    verified_rate: float | None = None
    data_label: str  # "no data" | "limited data" | "sufficient"
    avg_resolution_seconds: float | None = None


class RecoveryEffectivenessResponse(BaseModel):
    total_executions: int
    items: list[RecoveryEffectivenessItem]


class ServiceSummaryItem(BaseModel):
    service: str
    incident_count: int
    recurrences: int
    most_common_rule: str | None = None
    verified: int
    finished_verifications: int
    verified_rate: float | None = None
    data_label: str  # "no data" | "limited data" | "sufficient"
    avg_resolution_seconds: float | None = None
    median_resolution_seconds: float | None = None
    risk_level: str  # "LOW" | "MODERATE" | "HIGH"
    risk_reasons: list[str]


class ServiceSummaryResponse(BaseModel):
    recurrence_window_hours: float
    items: list[ServiceSummaryItem]


class EarlyWarningEvaluationOut(BaseModel):
    service: str
    metric: str
    status: str  # "warning" | "no warning" | "insufficient data"
    level: str | None = None  # "LOW" | "MODERATE" | "HIGH"
    recent_value: float | None = None
    baseline_value: float | None = None
    incident_threshold: float
    recent_samples: int
    baseline_samples: int
    recent_window_minutes: float
    baseline_window_minutes: float
    explanation: str
    suggested_operator_check: str | None = None


class OperationalInsightOut(BaseModel):
    id: int
    type: str
    service: str
    incident_id: int | None = None
    level: str
    evidence: dict[str, Any]
    explanation: str
    status: str
    dedup_key: str
    actor: str | None = None
    decided_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    expires_at: datetime


class OperationalInsightsListResponse(BaseModel):
    total: int
    items: list[OperationalInsightOut]


class IntelligenceOverviewResponse(BaseModel):
    total_incidents: int
    active_incidents: int
    recurring_patterns: int
    active_insights: int
    active_warnings: int
    total_executions: int
    verified_executions: int
    finished_verifications: int
    overall_verified_rate: float | None = None
    metric_retention_hours: float
    recurrence_window_hours: float
    warning_evaluations: list[EarlyWarningEvaluationOut]


class AcknowledgeInsightRequest(BaseModel):
    actor: str = Field(min_length=1, max_length=64)

    @field_validator("actor")
    @classmethod
    def strip_actor(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("actor must not be blank.")
        return cleaned


class DismissInsightRequest(BaseModel):
    actor: str = Field(min_length=1, max_length=64)
    reason: str | None = Field(default=None, max_length=500)

    @field_validator("actor")
    @classmethod
    def strip_actor(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("actor must not be blank.")
        return cleaned
