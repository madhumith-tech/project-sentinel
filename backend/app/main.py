"""FastAPI application entrypoint, lifespan management, and global handlers."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
import httpx
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.health import router as health_router
from app.api.incidents import router as incidents_router
from app.api.intelligence import router as intelligence_router
from app.api.investigations import router as investigations_router
from app.api.monitoring import router as monitoring_router
from app.api.recovery import router as recovery_router
from app.api.recovery_verification import router as verification_router
from app.core.config import Settings, configure_logging, get_settings
from app.core.database import create_db_engine, create_session_factory
from app.schemas.health import ErrorResponse, RootInfoResponse
from app.services.ai_provider import AIProvider
from app.services.clock import Clock, SystemClock
from app.services.collector import HealthSnapshot, MetricCollector
from app.services.incidents import process_detection_results
from app.services.intelligence import IntelligenceWorker
from app.services.investigation_worker import InvestigationWorker
from app.services.recovery_executor_client import RecoveryExecutorClient
from app.services.recovery_service import RecoveryService
from app.services.recovery_verification import VerificationWorker

logger = logging.getLogger(__name__)


def _build_lifespan(
    settings: Settings,
    *,
    clock: Clock,
    http_client: httpx.AsyncClient | None = None,
    diagnostics_fetcher=None,
    ai_http_client: httpx.AsyncClient | None = None,
    ai_provider_override: AIProvider | None = None,
    recovery_executor_client: RecoveryExecutorClient | None = None,
    recovery_http_client: httpx.AsyncClient | None = None,
    verification_health_http_client: httpx.AsyncClient | None = None,
    verification_health_probe_fn=None,
):
    """Create the FastAPI lifespan context manager bound to validated settings."""

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        configure_logging(settings.LOG_LEVEL)
        engine = create_db_engine(settings)
        session_factory = create_session_factory(engine)

        def _on_cycle(collected_at, health_snapshot: HealthSnapshot | None) -> None:
            process_detection_results(
                session_factory,
                settings=settings,
                now=collected_at,
                health=health_snapshot,
                diagnostics_fetcher=diagnostics_fetcher,
            )

        collector = MetricCollector(
            settings=settings,
            session_factory=session_factory,
            clock=clock,
            http_client=http_client,
            on_cycle_complete=_on_cycle,
        )
        investigation_worker = InvestigationWorker(
            settings=settings,
            session_factory=session_factory,
            clock=clock,
            collector_status_fn=lambda: collector.status,
            ai_http_client=ai_http_client,
            diagnostics_fetcher=diagnostics_fetcher,
            provider_override=ai_provider_override,
        )
        verification_worker = VerificationWorker(
            settings=settings,
            session_factory=session_factory,
            clock=clock,
            executor_client=recovery_executor_client,
            executor_http_client=recovery_http_client,
            health_http_client=verification_health_http_client,
            health_probe_fn=verification_health_probe_fn,
        )
        recovery_service = RecoveryService(
            settings=settings,
            session_factory=session_factory,
            clock=clock,
            executor_client=recovery_executor_client,
            executor_http_client=recovery_http_client,
            on_execution_succeeded=verification_worker.start_for_execution,
        )
        intelligence_worker = IntelligenceWorker(
            settings=settings,
            session_factory=session_factory,
            clock=clock,
        )

        application.state.settings = settings
        application.state.db_engine = engine
        application.state.session_factory = session_factory
        application.state.clock = clock
        application.state.collector = collector
        application.state.investigation_worker = investigation_worker
        application.state.recovery_service = recovery_service
        application.state.verification_worker = verification_worker
        application.state.intelligence_worker = intelligence_worker

        await collector.start()
        await investigation_worker.start()
        await recovery_service.start()
        await verification_worker.start()
        await intelligence_worker.start()

        logger.info(
            "Starting %s v%s in %s environment",
            settings.APP_NAME,
            settings.APP_VERSION,
            settings.ENVIRONMENT,
        )
        try:
            yield
        finally:
            await intelligence_worker.stop()
            await verification_worker.stop()
            await recovery_service.stop()
            await investigation_worker.stop()
            await collector.stop()
            logger.info("Shutting down %s; disposing database engine", settings.APP_NAME)
            engine.dispose()

    return lifespan


def _register_exception_handlers(application: FastAPI) -> None:
    """Register consistent JSON exception handlers with no stack-trace leakage."""

    @application.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        logger.warning(
            "Request validation error on %s %s (%d errors)",
            request.method,
            request.url.path,
            len(exc.errors()),
        )
        payload = ErrorResponse(detail="Request validation failed.")
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content=payload.model_dump(),
        )

    @application.exception_handler(StarletteHTTPException)
    async def http_exception_handler(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        logger.warning(
            "HTTP %s on %s %s: %s",
            exc.status_code,
            request.method,
            request.url.path,
            exc.detail,
        )
        payload = ErrorResponse(detail=str(exc.detail))
        return JSONResponse(
            status_code=exc.status_code,
            content=payload.model_dump(),
        )

    @application.exception_handler(Exception)
    async def unhandled_exception_handler(
        request: Request, exc: Exception
    ) -> JSONResponse:
        logger.exception(
            "Unhandled error on %s %s: %s",
            request.method,
            request.url.path,
            type(exc).__name__,
        )
        payload = ErrorResponse(detail="Internal server error.")
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=payload.model_dump(),
        )


def create_app(
    settings: Settings | None = None,
    *,
    clock: Clock | None = None,
    http_client: httpx.AsyncClient | None = None,
    diagnostics_fetcher=None,
    ai_http_client: httpx.AsyncClient | None = None,
    ai_provider_override: AIProvider | None = None,
    recovery_executor_client: RecoveryExecutorClient | None = None,
    recovery_http_client: httpx.AsyncClient | None = None,
    verification_health_http_client: httpx.AsyncClient | None = None,
    verification_health_probe_fn=None,
) -> FastAPI:
    """Create and configure the Project Sentinel FastAPI application."""
    resolved_settings = settings if settings is not None else get_settings()
    resolved_clock = clock or SystemClock()
    configure_logging(resolved_settings.LOG_LEVEL)

    application = FastAPI(
        title=resolved_settings.APP_NAME,
        description=resolved_settings.APP_DESCRIPTION,
        version=resolved_settings.APP_VERSION,
        lifespan=_build_lifespan(
            resolved_settings,
            clock=resolved_clock,
            http_client=http_client,
            diagnostics_fetcher=diagnostics_fetcher,
            ai_http_client=ai_http_client,
            ai_provider_override=ai_provider_override,
            recovery_executor_client=recovery_executor_client,
            recovery_http_client=recovery_http_client,
            verification_health_http_client=verification_health_http_client,
            verification_health_probe_fn=verification_health_probe_fn,
        ),
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=resolved_settings.CORS_ORIGINS,
        allow_origin_regex=resolved_settings.CORS_ORIGIN_REGEX or None,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["*"],
    )

    _register_exception_handlers(application)
    application.include_router(health_router)
    application.include_router(monitoring_router)
    application.include_router(incidents_router)
    application.include_router(investigations_router)
    application.include_router(recovery_router)
    application.include_router(verification_router)
    application.include_router(intelligence_router)

    @application.get("/", response_model=RootInfoResponse, tags=["Meta"])
    def root(request: Request) -> RootInfoResponse:
        active_settings: Settings = request.app.state.settings
        return RootInfoResponse(
            name=active_settings.APP_NAME,
            description=active_settings.APP_DESCRIPTION,
            version=active_settings.APP_VERSION,
            environment=active_settings.ENVIRONMENT,
        )

    return application


app = create_app()
