"""Pydantic schemas for Phase 5 recovery verification and observations."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator


class VerificationObservationOut(BaseModel):
    id: int
    verification_id: int
    cycle_number: int
    check_type: str
    result: str
    observed_value: str | None = None
    expected_condition: str
    evidence: dict[str, Any]
    observed_at: datetime


class RecoveryVerificationOut(BaseModel):
    id: int
    execution_id: int
    incident_id: int
    run_number: int
    status: str
    required_passes: int
    current_streak: int
    total_checks: int
    passed_checks: int
    baseline_started_at: str | None = None
    failure_reason: str | None = None
    started_at: datetime | None = None
    deadline_at: datetime
    completed_at: datetime | None = None
    created_at: datetime
    observations: list[VerificationObservationOut] = Field(default_factory=list)


class MetricComparisonRowOut(BaseModel):
    metric_name: str
    service: str | None = None
    unit: str = ""
    before_value: float | None = None
    after_value: float | None = None
    delta: float | None = None
    improved: bool | None = None


class ExecutionVerificationDetailResponse(BaseModel):
    execution_id: int
    execution_status: str
    execution_verification_status: str
    outcome_label: str = "PENDING"
    next_suggested_action: str | None = None
    incident_id: int
    max_runs: int
    can_retry: bool
    retry_disabled_reason: str | None = None
    latest: RecoveryVerificationOut | None = None
    history: list[RecoveryVerificationOut] = Field(default_factory=list)
    before_after_metrics: list[MetricComparisonRowOut] = Field(default_factory=list)


class IncidentVerificationDetailResponse(BaseModel):
    incident_id: int
    execution_id: int | None = None
    execution_status: str | None = None
    execution_action: str | None = None
    execution_target: str | None = None
    execution_verification_status: str | None = None
    outcome_label: str = "PENDING"
    next_suggested_action: str | None = None
    max_runs: int
    can_retry: bool
    retry_disabled_reason: str | None = None
    latest: RecoveryVerificationOut | None = None
    history: list[RecoveryVerificationOut] = Field(default_factory=list)
    before_after_metrics: list[MetricComparisonRowOut] = Field(default_factory=list)


class RetryVerificationRequest(BaseModel):
    actor: str = Field(min_length=1, max_length=64)
    reason: str | None = Field(default=None, max_length=500)

    @field_validator("actor")
    @classmethod
    def strip_actor(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("actor must not be blank.")
        return cleaned
