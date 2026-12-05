"""FastAPI entrypoint for the independent Project Sentinel Demo Shop."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import random
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import select
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.routing import Match

from app.api.checkout import router as checkout_router
from app.api.faults import router as faults_router
from app.api.health import router as health_router
from app.api.products import inventory_router, router as products_router
from app.api.telemetry import router as telemetry_router
from app.models.catalog import Product
from app.core.config import DemoShopSettings, get_settings
from app.core.database import (
    DatabaseUnavailableError,
    create_db_engine,
    create_session_factory,
    run_db_operation,
)
from app.core.logging import configure_logging
from app.core.telemetry import DemoShopTelemetry, classify_service_for_path
from app.schemas.health import ErrorDetail, ErrorEnvelope
from app.services.faults import FaultEngine
from app.services.seed import seed_catalog_if_missing

logger = logging.getLogger(__name__)


def _resolve_route_template(request: Request) -> str:
    """Resolve FastAPI route template path even if middleware short-circuits early."""
    matched = request.scope.get("route")
    if matched is not None and hasattr(matched, "path"):
        return str(matched.path)

    for route in request.app.routes:
        match, _ = route.matches(request.scope)
        if match == Match.FULL and hasattr(route, "path"):
            return str(route.path)

    return "unmatched"


def _error_response(status_code: int, code: str, message: str) -> JSONResponse:
    payload = ErrorEnvelope(error=ErrorDetail(code=code, message=message))
    return JSONResponse(status_code=status_code, content=payload.model_dump())


def create_app(
    settings: DemoShopSettings | None = None,
    *,
    auto_seed: bool = True,
) -> FastAPI:
    """Create and configure the independent Demo Shop FastAPI application."""
    resolved_settings = settings if settings is not None else get_settings()
    configure_logging(resolved_settings.LOG_LEVEL)

    fault_engine = FaultEngine(resolved_settings)
    telemetry = DemoShopTelemetry(max_events=500)

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        configure_logging(resolved_settings.LOG_LEVEL)
        engine = create_db_engine(resolved_settings)
        session_factory = create_session_factory(engine)

        application.state.settings = resolved_settings
        application.state.db_engine = engine
        application.state.session_factory = session_factory
        application.state.fault_engine = fault_engine
        application.state.telemetry = telemetry
        telemetry.attach_engine(engine)

        if auto_seed:
            try:
                inserted = run_db_operation(
                    session_factory=session_factory,
                    fault_engine=fault_engine,
                    telemetry=telemetry,
                    operation="seed_catalog",
                    service="platform",
                    fn=seed_catalog_if_missing,
                )
                logger.info("Demo Shop catalog seed checked (%d inserted)", inserted)
            except Exception as exc:
                logger.warning(
                    "Initial catalog seed skipped or failed (%s); service starting anyway",
                    type(exc).__name__,
                )

        async def _traffic_spike_loop() -> None:
            while True:
                f010 = fault_engine.get_active_config("F010")
                if f010 is None:
                    await asyncio.sleep(1.0)
                    continue
                target_rps = max(1.0, min(8.0, float(f010.get("target_rps", 4.0))))
                interval = 1.0 / target_rps
                op_started = time.perf_counter()
                try:
                    def _spike_query(session):
                        return len(session.scalars(select(Product.id)).all())

                    await asyncio.to_thread(
                        run_db_operation,
                        session_factory=session_factory,
                        fault_engine=fault_engine,
                        telemetry=telemetry,
                        operation="traffic_spike_catalog",
                        service="product-api",
                        fn=_spike_query,
                    )
                    telemetry.record_http_request(
                        service="product-api",
                        method="GET",
                        route="/api/v1/products",
                        status_code=200,
                        duration_seconds=time.perf_counter() - op_started,
                    )
                except Exception:
                    telemetry.record_http_request(
                        service="product-api",
                        method="GET",
                        route="/api/v1/products",
                        status_code=503,
                        duration_seconds=time.perf_counter() - op_started,
                    )
                elapsed = time.perf_counter() - op_started
                await asyncio.sleep(max(0.05, interval - elapsed))

        await fault_engine.start_expiry_watcher()
        spike_task = asyncio.create_task(_traffic_spike_loop(), name="f010-traffic-spike")
        logger.info(
            "Started %s v%s in %s environment",
            resolved_settings.DEMO_SHOP_APP_NAME,
            resolved_settings.DEMO_SHOP_APP_VERSION,
            resolved_settings.ENVIRONMENT,
        )
        try:
            yield
        finally:
            spike_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await spike_task
            await fault_engine.stop_expiry_watcher()
            engine.dispose()
            logger.info("Stopped %s and disposed database engine", resolved_settings.DEMO_SHOP_APP_NAME)

    application = FastAPI(
        title=resolved_settings.DEMO_SHOP_APP_NAME,
        description="Independent Demo Shop service with controlled failure injection.",
        version=resolved_settings.DEMO_SHOP_APP_VERSION,
        lifespan=lifespan,
    )
    application.state.settings = resolved_settings
    application.state.fault_engine = fault_engine
    application.state.telemetry = telemetry

    application.add_middleware(
        CORSMiddleware,
        allow_origins=resolved_settings.CORS_ORIGINS,
        allow_origin_regex=resolved_settings.CORS_ORIGIN_REGEX or None,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["*"],
    )

    @application.middleware("http")
    async def telemetry_and_fault_middleware(request: Request, call_next):
        request_id = request.headers.get("x-request-id") or str(uuid.uuid4())
        request.state.request_id = request_id
        path = request.url.path
        service = classify_service_for_path(path)
        started = time.perf_counter()

        response = None
        try:
            if request.method != "OPTIONS":
                if service == "product-api":
                    f002 = fault_engine.get_active_config("F002")
                    if f002 is not None:
                        await asyncio.sleep(float(f002["latency_seconds"]))

                    if path.startswith("/api/v1/inventory"):
                        f009 = fault_engine.get_active_config("F009")
                        if f009 is not None:
                            await asyncio.sleep(float(f009["latency_seconds"]))

                    f004 = fault_engine.get_active_config("F004")
                    if f004 is not None and random.random() < float(f004["error_rate"]):
                        response = _error_response(
                            status.HTTP_500_INTERNAL_SERVER_ERROR,
                            "internal_error",
                            "Internal server error",
                        )

                elif service == "payment-api":
                    f003 = fault_engine.get_active_config("F003")
                    if f003 is not None:
                        await asyncio.sleep(float(f003["latency_seconds"]))

                    f005 = fault_engine.get_active_config("F005")
                    if f005 is not None and random.random() < float(f005["error_rate"]):
                        if path == "/api/v1/checkout" and request.method == "POST":
                            telemetry.record_checkout_result("error")
                        response = _error_response(
                            status.HTTP_500_INTERNAL_SERVER_ERROR,
                            "internal_error",
                            "Internal server error",
                        )

                    if response is None and path == "/api/v1/checkout" and request.method == "POST":
                        f008 = fault_engine.get_active_config("F008")
                        if f008 is not None:
                            await asyncio.sleep(float(f008["latency_seconds"]))
                            telemetry.record_checkout_result("timeout")
                            response = _error_response(
                                status.HTTP_504_GATEWAY_TIMEOUT,
                                "gateway_timeout",
                                "Payment gateway timed out before order confirmation.",
                            )

            if response is None:
                response = await call_next(request)

            return response
        finally:
            duration_s = time.perf_counter() - started
            duration_ms = round(duration_s * 1000.0, 2)
            status_code = response.status_code if response is not None else 500
            route_label = _resolve_route_template(request)

            if response is not None:
                response.headers["X-Request-ID"] = request_id

            telemetry.record_http_request(
                service=service,
                method=request.method,
                route=route_label,
                status_code=status_code,
                duration_seconds=duration_s,
            )

            if duration_ms >= resolved_settings.SLOW_REQUEST_THRESHOLD_MS:
                telemetry.record_event(
                    level="WARNING",
                    service=service,
                    message=(
                        f"{request.method} {route_label} completed in {duration_ms:.1f} ms "
                        f"with status {status_code}"
                    ),
                    request_id=request_id,
                    duration_ms=duration_ms,
                )

            if status_code >= 500:
                telemetry.record_event(
                    level="ERROR",
                    service=service,
                    message=f"{request.method} {route_label} returned HTTP {status_code}",
                    request_id=request_id,
                    duration_ms=duration_ms,
                )

            logger.info(
                "HTTP request handled",
                extra={
                    "request_id": request_id,
                    "service": service,
                    "route": route_label,
                    "status": status_code,
                    "duration_ms": duration_ms,
                },
            )

    @application.exception_handler(DatabaseUnavailableError)
    async def db_unavailable_handler(_request: Request, _exc: DatabaseUnavailableError) -> JSONResponse:
        return _error_response(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "database_unavailable",
            "Database is unavailable.",
        )

    @application.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        logger.warning("Validation error (%d details)", len(exc.errors()))
        return _error_response(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "validation_error",
            "Request validation failed.",
        )

    @application.exception_handler(StarletteHTTPException)
    async def http_exception_handler(
        _request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        code_map = {
            403: "forbidden",
            404: "not_found",
            409: "conflict",
            422: "validation_error",
            503: "service_unavailable",
        }
        return _error_response(
            exc.status_code,
            code_map.get(exc.status_code, "http_error"),
            str(exc.detail),
        )

    @application.exception_handler(Exception)
    async def unhandled_exception_handler(_request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled Demo Shop error: %s", type(exc).__name__)
        return _error_response(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "internal_error",
            "Internal server error",
        )

    application.include_router(health_router)
    application.include_router(products_router)
    application.include_router(inventory_router)
    application.include_router(checkout_router)
    application.include_router(faults_router)
    application.include_router(telemetry_router)

    return application


app = create_app()
