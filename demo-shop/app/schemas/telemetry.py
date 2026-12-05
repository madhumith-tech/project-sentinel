"""Schemas for operational diagnostics events."""

from __future__ import annotations

from typing import Any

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


class LiveTelemetryResponse(BaseModel):
    timestamp: str
    window_seconds: int
    total_requests: int
    throughput_rps: float
    error_4xx_rate: float
    error_5xx_rate: float
    avg_latency_ms: float
    p95_latency_ms: float
    p99_latency_ms: float
    db_avg_latency_ms: float
    db_max_latency_ms: float
    db_pool: dict[str, Any]
    host: dict[str, Any]
    services: dict[str, dict[str, Any]]
