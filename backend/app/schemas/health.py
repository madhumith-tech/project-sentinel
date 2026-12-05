"""Health and service metadata response schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class RootInfoResponse(BaseModel):
    """Metadata returned by GET /."""

    name: str
    description: str
    version: str
    environment: str


class LivenessResponse(BaseModel):
    """Process liveness response returned by GET /api/v1/health/live."""

    status: Literal["ok"]
    service: str
    version: str
    environment: str
    timestamp: datetime


class DatabaseHealthStatus(BaseModel):
    """Database connectivity probe summary."""

    status: Literal["healthy", "unavailable"]
    duration_ms: float


class ReadinessResponse(BaseModel):
    """Readiness probe response returned by GET /api/v1/health/ready."""

    status: Literal["ready", "unavailable"]
    detail: str | None = None
    database: DatabaseHealthStatus
    timestamp: datetime


class ErrorResponse(BaseModel):
    """Consistent error JSON payload."""

    status: Literal["error"] = "error"
    detail: str
