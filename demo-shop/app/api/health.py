"""Liveness and dependency-backed health endpoints for Demo Shop."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse

from app.core.config import DemoShopSettings
from app.core.database import check_database_health
from app.schemas.health import (
    ComponentStatus,
    DatabaseComponentStatus,
    DemoShopHealthResponse,
    HealthComponents,
    LivenessResponse,
)

router = APIRouter(prefix="/api/v1/health", tags=["Health"])


@router.get(
    "/live",
    response_model=LivenessResponse,
    status_code=status.HTTP_200_OK,
    summary="Demo Shop process liveness",
)
def liveness(request: Request) -> LivenessResponse:
    """Process-only liveness probe; never touches database or fault state."""
    settings: DemoShopSettings = request.app.state.settings
    return LivenessResponse(
        status="ok",
        service=settings.DEMO_SHOP_APP_NAME,
        version=settings.DEMO_SHOP_APP_VERSION,
        environment=settings.ENVIRONMENT,
        timestamp=datetime.now(timezone.utc),
    )


@router.get(
    "",
    response_model=DemoShopHealthResponse,
    responses={
        status.HTTP_200_OK: {"model": DemoShopHealthResponse},
        status.HTTP_503_SERVICE_UNAVAILABLE: {"model": DemoShopHealthResponse},
    },
    summary="Demo Shop component health check",
)
def health(request: Request) -> JSONResponse:
    """Check database connectivity/latency through the normal DB access layer."""
    settings: DemoShopSettings = request.app.state.settings
    request_id: str | None = getattr(request.state, "request_id", None)

    db_status, latency_ms = check_database_health(
        session_factory=request.app.state.session_factory,
        fault_engine=request.app.state.fault_engine,
        telemetry=request.app.state.telemetry,
        degraded_threshold_ms=settings.HEALTH_DB_DEGRADED_MS,
        request_id=request_id,
    )

    fault_engine = request.app.state.fault_engine
    f011_active = fault_engine.is_active("F011")
    product_degraded = (
        fault_engine.is_active("F002")
        or fault_engine.is_active("F004")
        or fault_engine.is_active("F009")
    )
    payment_degraded = (
        fault_engine.is_active("F003")
        or fault_engine.is_active("F005")
        or fault_engine.is_active("F008")
    )
    db_pressure = fault_engine.is_active("F007")

    if f011_active or db_status == "unavailable":
        overall_status = "unavailable"
        product_status = "unavailable"
        payment_status = "unavailable"
    elif db_status == "degraded" or db_pressure or product_degraded or payment_degraded:
        overall_status = "degraded"
        product_status = "degraded" if product_degraded else "ok"
        payment_status = "degraded" if payment_degraded else "ok"
    else:
        overall_status = "ok"
        product_status = "ok"
        payment_status = "ok"

    effective_db_status = "degraded" if (db_status == "ok" and db_pressure) else db_status

    payload = DemoShopHealthResponse(
        status=overall_status,  # type: ignore[arg-type]
        service=settings.DEMO_SHOP_APP_NAME,
        version=settings.DEMO_SHOP_APP_VERSION,
        environment=settings.ENVIRONMENT,
        components=HealthComponents(
            product_api=ComponentStatus(status=product_status),  # type: ignore[arg-type]
            payment_api=ComponentStatus(status=payment_status),  # type: ignore[arg-type]
            database=DatabaseComponentStatus(
                status=effective_db_status,  # type: ignore[arg-type]
                latency_ms=latency_ms,
            ),
        ),
        timestamp=datetime.now(timezone.utc),
    )

    http_code = (
        status.HTTP_503_SERVICE_UNAVAILABLE
        if overall_status == "unavailable"
        else status.HTTP_200_OK
    )
    return JSONResponse(status_code=http_code, content=payload.model_dump(mode="json"))
