"""SQLAlchemy engine, session lifecycle, and database health checks."""

from __future__ import annotations

import logging
from collections.abc import Generator
from time import perf_counter

from fastapi import Request
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import Settings

logger = logging.getLogger(__name__)


class Base(DeclarativeBase):
    """Base declarative class for future SQLAlchemy ORM models."""


def create_db_engine(settings: Settings) -> Engine:
    """Create a pooled SQLAlchemy engine configured for fast-fail readiness checks."""
    return create_engine(
        settings.sqlalchemy_database_url,
        pool_pre_ping=True,
        pool_size=settings.DB_POOL_SIZE,
        max_overflow=settings.DB_MAX_OVERFLOW,
        pool_timeout=settings.DB_POOL_TIMEOUT,
        connect_args={"connect_timeout": settings.DB_CONNECT_TIMEOUT},
    )


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create a session factory bound to the given SQLAlchemy engine."""
    return sessionmaker(
        bind=engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )


def get_db(request: Request) -> Generator[Session, None, None]:
    """FastAPI dependency yielding a database session per request."""
    session_factory: sessionmaker[Session] = request.app.state.session_factory
    session = session_factory()
    try:
        yield session
    finally:
        session.close()


def check_database_health(engine: Engine) -> tuple[bool, float]:
    """Execute a live SELECT 1 check and return (is_healthy, duration_ms)."""
    start = perf_counter()
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        duration_ms = round((perf_counter() - start) * 1000, 2)
        return True, duration_ms
    except SQLAlchemyError as exc:
        duration_ms = round((perf_counter() - start) * 1000, 2)
        logger.warning(
            "Database readiness check failed (%s) after %.2f ms",
            type(exc).__name__,
            duration_ms,
        )
        return False, duration_ms
    except Exception as exc:  # pragma: no cover - defensive guard
        duration_ms = round((perf_counter() - start) * 1000, 2)
        logger.warning(
            "Unexpected database check failure (%s) after %.2f ms",
            type(exc).__name__,
            duration_ms,
        )
        return False, duration_ms
