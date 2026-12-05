"""Schemas for controlled failure-injection endpoints."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class FaultActivateRequest(BaseModel):
    config: dict[str, Any] | None = None
    duration_seconds: int | None = Field(default=None)


class FaultAuditEntry(BaseModel):
    fault_id: str
    action: str
    config: dict[str, Any]
    duration_seconds: int | None
    timestamp: str


class FaultStateOut(BaseModel):
    id: str
    name: str
    description: str
    severity: str = "HIGH"
    affected_component: str = "platform"
    affected_endpoints: list[str] = Field(default_factory=list)
    enabled: bool
    config: dict[str, Any]
    default_config: dict[str, Any]
    parameter_bounds: dict[str, Any]
    activated_at: str | None
    expires_at: str | None


class FaultListResponse(BaseModel):
    server_time: str
    environment: str
    fault_injection_enabled: bool
    max_duration_seconds: int
    default_duration_seconds: int
    faults: list[FaultStateOut]
    audit_history: list[FaultAuditEntry]


class ActiveFaultsResponse(BaseModel):
    server_time: str
    environment: str
    fault_injection_enabled: bool
    active_faults: list[FaultStateOut]


class FaultMutationResponse(BaseModel):
    server_time: str
    fault: FaultStateOut


class FaultResetResponse(BaseModel):
    server_time: str
    reset_fault_ids: list[str]
    active_faults: list[FaultStateOut]
