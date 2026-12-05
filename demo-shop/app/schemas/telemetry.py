"""Schemas for operational diagnostics events."""

from __future__ import annotations

from pydantic import BaseModel


class DiagnosticEventOut(BaseModel):
    timestamp: str
    level: str
    service: str
    message: str
    request_id: str | None = None
    duration_ms: float | None = None


class DiagnosticEventsResponse(BaseModel):
    events: list[DiagnosticEventOut]
    total: int
