"""Health check endpoints for liveness and readiness probes."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse

from app.core.config import Settings
from app.core.database import check_database_health
from app.schemas.health import (
    DatabaseHealthStatus,
    LivenessResponse,
    ReadinessResponse,
)

router = APIRouter(prefix="/api/v1/health", tags=["Health"])


@router.get(
    "/live",
    response_model=LivenessResponse,
    status_code=status.HTTP_200_OK,
    summary="Process liveness check",
)
def liveness(request: Request) -> LivenessResponse:
    """Verify the API process is alive without touching external dependencies."""
    settings: Settings = request.app.state.settings
    return LivenessResponse(
        status="ok",
        service=settings.APP_NAME,
        version=settings.APP_VERSION,
        environment=settings.ENVIRONMENT,
        timestamp=datetime.now(timezone.utc),
    )


@router.get(
    "/ready",
    response_model=ReadinessResponse,
    responses={
        status.HTTP_200_OK: {"model": ReadinessResponse},
        status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ReadinessResponse},
    },
    summary="Database-backed readiness check",
)
def readiness(request: Request) -> JSONResponse:
    """Verify the service and PostgreSQL database are ready to handle traffic."""
    is_healthy, duration_ms = check_database_health(request.app.state.db_engine)
    now = datetime.now(timezone.utc)

    if is_healthy:
        payload = ReadinessResponse(
            status="ready",
            database=DatabaseHealthStatus(
                status="healthy",
                duration_ms=duration_ms,
            ),
            timestamp=now,
        )
        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content=payload.model_dump(mode="json", exclude_none=True),
        )

    payload = ReadinessResponse(
        status="unavailable",
        detail="Database is unavailable.",
        database=DatabaseHealthStatus(
            status="unavailable",
            duration_ms=duration_ms,
        ),
        timestamp=now,
    )
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content=payload.model_dump(mode="json", exclude_none=True),
    )
