"""Failure-injection control plane endpoints (never touch PostgreSQL)."""

from __future__ import annotations

from fastapi import APIRouter, Body, HTTPException, Request, status

from app.schemas.faults import (
    ActiveFaultsResponse,
    FaultActivateRequest,
    FaultListResponse,
    FaultMutationResponse,
    FaultResetResponse,
)
from app.services.faults import (
    FaultAlreadyActiveError,
    FaultConfigValidationError,
    FaultEngine,
    FaultInjectionDisabledError,
    FaultNotFoundError,
)

router = APIRouter(prefix="/api/v1/faults", tags=["Failure Injection"])


@router.get(
    "",
    response_model=FaultListResponse,
    status_code=status.HTTP_200_OK,
    summary="List all registered faults and audit history",
)
def list_faults(request: Request) -> FaultListResponse:
    engine: FaultEngine = request.app.state.fault_engine
    return FaultListResponse(**engine.list_faults())


@router.get(
    "/active",
    response_model=ActiveFaultsResponse,
    status_code=status.HTTP_200_OK,
    summary="List currently active faults",
)
def list_active_faults(request: Request) -> ActiveFaultsResponse:
    engine: FaultEngine = request.app.state.fault_engine
    return ActiveFaultsResponse(**engine.list_active_faults())


@router.post(
    "/reset",
    response_model=FaultResetResponse,
    status_code=status.HTTP_200_OK,
    summary="Deactivate all active faults immediately",
)
def reset_faults(request: Request) -> FaultResetResponse:
    engine: FaultEngine = request.app.state.fault_engine
    return FaultResetResponse(**engine.reset_all())


@router.post(
    "/{fault_id}/activate",
    response_model=FaultMutationResponse,
    status_code=status.HTTP_200_OK,
    summary="Activate a fault with validated configuration and expiry",
)
def activate_fault(
    fault_id: str,
    request: Request,
    payload: FaultActivateRequest | None = Body(default=None),
) -> FaultMutationResponse:
    engine: FaultEngine = request.app.state.fault_engine
    config = payload.config if payload is not None else None
    duration = payload.duration_seconds if payload is not None else None

    try:
        result = engine.activate(
            fault_id,
            config=config,
            duration_seconds=duration,
        )
        return FaultMutationResponse(**result)
    except FaultInjectionDisabledError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except FaultNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except FaultAlreadyActiveError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except FaultConfigValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc


@router.post(
    "/{fault_id}/deactivate",
    response_model=FaultMutationResponse,
    status_code=status.HTTP_200_OK,
    summary="Deactivate a fault idempotently",
)
def deactivate_fault(fault_id: str, request: Request) -> FaultMutationResponse:
    engine: FaultEngine = request.app.state.fault_engine
    try:
        return FaultMutationResponse(**engine.deactivate(fault_id))
    except FaultNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
