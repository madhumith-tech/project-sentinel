"""SQLAlchemy engine, transaction runner, and fault-aware DB access layer."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import TypeVar

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import IntegrityError, OperationalError, SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import DemoShopSettings
from app.core.telemetry import DemoShopTelemetry
from app.services.faults import FaultEngine

logger = logging.getLogger(__name__)
T = TypeVar("T")


class Base(DeclarativeBase):
    """Declarative base for Demo Shop ORM models."""


class DatabaseUnavailableError(Exception):
    """Raised when the Demo Shop database cannot be reached or F006 is active."""


def create_db_engine(settings: DemoShopSettings) -> Engine:
    """Create a pooled SQLAlchemy engine for the demo_shop database."""
    return create_engine(
        settings.sqlalchemy_database_url,
        pool_pre_ping=True,
        pool_size=settings.DB_POOL_SIZE,
        max_overflow=settings.DB_MAX_OVERFLOW,
        pool_timeout=settings.DB_POOL_TIMEOUT,
        connect_args={"connect_timeout": settings.DB_CONNECT_TIMEOUT},
    )


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create a session factory bound to the given engine."""
    return sessionmaker(
        bind=engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )


def run_db_operation(
    *,
    session_factory: sessionmaker[Session],
    fault_engine: FaultEngine,
    telemetry: DemoShopTelemetry,
    operation: str,
    service: str,
    fn: Callable[[Session], T],
    request_id: str | None = None,
) -> T:
    """Execute a DB operation inside one transaction, applying F006 and F001 safely."""
    if fault_engine.is_active("F006"):
        telemetry.record_db_error(
            service=service,
            message="Database connection unavailable during operation",
            request_id=request_id,
        )
        raise DatabaseUnavailableError("Database is unavailable.")

    f001_cfg = fault_engine.get_active_config("F001")
    f007_cfg = fault_engine.get_active_config("F007")
    started = time.perf_counter()
    session = session_factory()
    recorded = False

    try:
        if f001_cfg is not None:
            delay = float(f001_cfg["latency_seconds"])
            session.execute(text("SELECT pg_sleep(:seconds)"), {"seconds": delay})

        result = fn(session)
        session.commit()

        if f007_cfg is not None:
            hold_seconds = min(float(f007_cfg.get("hold_seconds", 1.2)), 5.0)
            time.sleep(hold_seconds)

        elapsed_s = time.perf_counter() - started
        telemetry.record_db_duration(operation, elapsed_s)
        recorded = True
        return result
    except OperationalError as exc:
        session.rollback()
        elapsed_s = time.perf_counter() - started
        telemetry.record_db_duration(operation, elapsed_s)
        telemetry.record_db_error(
            service=service,
            message="Database connection unavailable during operation",
            request_id=request_id,
            duration_ms=elapsed_s * 1000.0,
        )
        recorded = True
        logger.warning("Database OperationalError during %s: %s", operation, type(exc).__name__)
        raise DatabaseUnavailableError("Database is unavailable.") from exc
    except IntegrityError:
        session.rollback()
        if not recorded:
            telemetry.record_db_duration(operation, time.perf_counter() - started)
        raise
    except SQLAlchemyError as exc:
        session.rollback()
        elapsed_s = time.perf_counter() - started
        if not recorded:
            telemetry.record_db_duration(operation, elapsed_s)
        telemetry.record_db_error(
            service=service,
            message="Database query failed during operation",
            request_id=request_id,
            duration_ms=elapsed_s * 1000.0,
        )
        logger.warning("Database SQLAlchemyError during %s: %s", operation, type(exc).__name__)
        raise DatabaseUnavailableError("Database error occurred.") from exc
    except Exception:
        session.rollback()
        if not recorded:
            telemetry.record_db_duration(operation, time.perf_counter() - started)
        raise
    finally:
        session.close()


def check_database_health(
    *,
    session_factory: sessionmaker[Session],
    fault_engine: FaultEngine,
    telemetry: DemoShopTelemetry,
    degraded_threshold_ms: float,
    request_id: str | None = None,
) -> tuple[str, float]:
    """Run SELECT 1 through the normal DB access layer and return (status, latency_ms)."""
    started = time.perf_counter()
    try:
        run_db_operation(
            session_factory=session_factory,
            fault_engine=fault_engine,
            telemetry=telemetry,
            operation="health_check",
            service="platform",
            fn=lambda session: session.execute(text("SELECT 1")).scalar_one(),
            request_id=request_id,
        )
        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
        if latency_ms > degraded_threshold_ms:
            return "degraded", latency_ms
        return "ok", latency_ms
    except DatabaseUnavailableError:
        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return "unavailable", latency_ms
