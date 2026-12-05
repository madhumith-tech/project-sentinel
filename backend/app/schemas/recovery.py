"""Pydantic schemas for Phase 4 controlled recovery APIs, policy checks, and executor."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

RecoveryActionLiteral = Literal[
    "RESTART_SERVICE", "START_SERVICE", "DEACTIVATE_FAULT", "NO_SAFE_ACTION"
]


class RecoveryPolicyCheckOut(BaseModel):
    name: str
    passed: bool
    detail: str


class RecoveryPolicyResult(BaseModel):
    allowed: bool
    reason: str
    checks: list[RecoveryPolicyCheckOut] = Field(default_factory=list)


class RecoveryApprovalOut(BaseModel):
    id: int
    plan_id: int
    status: str
    actor: str | None = None
    reason: str | None = None
    expires_at: datetime
    decided_at: datetime | None = None
    created_at: datetime


class RecoveryExecutionOut(BaseModel):
    id: int
    plan_id: int
    incident_id: int
    action: str
    target: str
    status: str
    before_state: dict[str, Any] | None = None
    after_state: dict[str, Any] | None = None
    error_code: str | None = None
    error_message: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    verification_status: str
    created_at: datetime


class RecoveryPlanOut(BaseModel):
    id: int
    incident_id: int
    investigation_id: int
    action: str
    target: str | None = None
    risk: str
    status: str
    reason: str
    policy_result: dict[str, Any]
    created_at: datetime
    approval: RecoveryApprovalOut | None = None
    execution: RecoveryExecutionOut | None = None


class ApproveRecoveryRequest(BaseModel):
    actor: str = Field(min_length=1, max_length=64)
    reason: str | None = Field(default=None, max_length=500)

    @field_validator("actor")
    @classmethod
    def strip_actor(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("actor must not be blank.")
        return cleaned


class RejectRecoveryRequest(BaseModel):
    actor: str = Field(min_length=1, max_length=64)
    reason: str = Field(min_length=1, max_length=500)

    @field_validator("actor", "reason")
    @classmethod
    def strip_non_empty(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field must not be blank.")
        return cleaned


class ExecuteRecoveryRequest(BaseModel):
    actor: str = Field(min_length=1, max_length=64)

    @field_validator("actor")
    @classmethod
    def strip_actor(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("actor must not be blank.")
        return cleaned


class RecoveryListResponse(BaseModel):
    items: list[RecoveryExecutionOut]
    total: int
    limit: int
    offset: int


class ContainerStateOut(BaseModel):
    target: str
    exists: bool
    status: str
    health: str | None = None
    container_name: str | None = None
    compose_project: str | None = None
    compose_service: str | None = None
    started_at: str | None = None
    restarting: bool | None = None
    restart_count: int | None = None


class RecoveryStatusResponse(BaseModel):
    enabled: bool
    disabled_reason: str | None = None
    executor_reachable: bool
    executor_error: str | None = None
    allowlisted_targets: list[str]
    allowed_actions: list[str]
    approval_ttl_seconds: int
    active_executions: int
    autonomous_mode_enabled: bool = False
    containers: list[ContainerStateOut] = Field(default_factory=list)


class RecoveryModeRequest(BaseModel):
    autonomous_enabled: bool
    actor: str = Field(default="operator", min_length=1, max_length=64)


class RecoveryModeResponse(BaseModel):
    autonomous_mode_enabled: bool
    allowed_autonomous_action: str
    allowed_autonomous_risk: str
    updated_by: str
