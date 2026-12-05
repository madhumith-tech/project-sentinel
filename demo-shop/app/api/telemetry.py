"""Operational telemetry endpoints (/metrics and /api/v1/diagnostics/events)."""

from __future__ import annotations

from fastapi import APIRouter, Query, Request, Response, status
from prometheus_client import CONTENT_TYPE_LATEST

from app.core.telemetry import DemoShopTelemetry
from app.schemas.telemetry import DiagnosticEventsResponse, LiveTelemetryResponse

router = APIRouter(tags=["Telemetry"])


@router.get(
    "/metrics",
    include_in_schema=True,
    summary="Prometheus metrics exposition",
)
def metrics(request: Request) -> Response:
    """Expose Prometheus metrics in standard text exposition format."""
    telemetry: DemoShopTelemetry = request.app.state.telemetry
    return Response(content=telemetry.export_metrics(), media_type=CONTENT_TYPE_LATEST)


@router.get(
    "/api/v1/diagnostics/events",
    response_model=DiagnosticEventsResponse,
    status_code=status.HTTP_200_OK,
    summary="Symptom-only operational diagnostics events",
)
def diagnostics_events(
    request: Request,
    limit: int = Query(default=100, ge=1, le=500),
) -> DiagnosticEventsResponse:
    """Return bounded operational symptom events without revealing fault state."""
    telemetry: DemoShopTelemetry = request.app.state.telemetry
    events = telemetry.get_events(limit=limit)
    return DiagnosticEventsResponse(events=events, total=len(events))


@router.get(
    "/api/v1/telemetry/live",
    response_model=LiveTelemetryResponse,
    status_code=status.HTTP_200_OK,
    summary="Real-time rolling HTTP, database pool, and host telemetry",
)
def live_telemetry(
    request: Request,
    window_seconds: int = Query(default=60, ge=10, le=300),
) -> LiveTelemetryResponse:
    """Return real-time rolling telemetry for Demo Shop and host container."""
    telemetry: DemoShopTelemetry = request.app.state.telemetry
    return LiveTelemetryResponse(**telemetry.get_live_telemetry(window_seconds=window_seconds))
