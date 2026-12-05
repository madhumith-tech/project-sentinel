"""Shared fixtures for Phase 2 Sentinel monitoring and incident tests."""

from __future__ import annotations

import os
import socket
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote_plus

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

_TEMP_DEFAULTS = {
    "POSTGRES_HOST": "127.0.0.1",
    "POSTGRES_PORT": "5432",
    "POSTGRES_USER": "sentinel_user",
    "POSTGRES_PASSWORD": "test_password",
    "POSTGRES_DB": "sentinel_test",
}
_ADDED = [k for k in _TEMP_DEFAULTS if k not in os.environ]
for _k in _ADDED:
    os.environ[_k] = _TEMP_DEFAULTS[_k]

from app.core.config import Settings  # noqa: E402

for _k in _ADDED:
    os.environ.pop(_k, None)


class FakeClock:
    """Deterministic controllable UTC clock for collector and detection tests."""

    def __init__(self, initial: datetime | None = None) -> None:
        self._now = initial or datetime(2026, 12, 5, 12, 0, 0, tzinfo=timezone.utc)

    def now(self) -> datetime:
        return self._now

    def advance(self, seconds: float) -> datetime:
        self._now = self._now + timedelta(seconds=seconds)
        return self._now


def _read_workspace_env() -> dict[str, str]:
    env_path = Path(__file__).resolve().parents[2] / ".env"
    values: dict[str, str] = {}
    if not env_path.exists():
        return values
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        values[k.strip()] = v.strip()
    return values


def _resolve_host(configured_host: str) -> str:
    if configured_host == "postgres":
        try:
            socket.gethostbyname(configured_host)
            return configured_host
        except OSError:
            return "127.0.0.1"
    return configured_host


@pytest.fixture(scope="session")
def sentinel_test_db_url() -> str:
    """Create throwaway sentinel_test database, run Sentinel migrations, and drop on teardown."""
    env_file = _read_workspace_env()
    host = _resolve_host(
        os.getenv("POSTGRES_HOST") or env_file.get("POSTGRES_HOST", "127.0.0.1")
    )
    port = os.getenv("POSTGRES_PORT") or env_file.get("POSTGRES_PORT", "5432")
    user = os.getenv("POSTGRES_USER") or env_file.get("POSTGRES_USER", "sentinel_user")
    password = os.getenv("POSTGRES_PASSWORD") or env_file.get("POSTGRES_PASSWORD", "")

    if not password:
        pytest.fail("POSTGRES_PASSWORD must be configured in .env or environment.")

    u_q = quote_plus(user)
    p_q = quote_plus(password)
    maint_url = f"postgresql+psycopg://{u_q}:{p_q}@{host}:{port}/postgres"
    test_url = f"postgresql+psycopg://{u_q}:{p_q}@{host}:{port}/sentinel_test"

    maint_engine = create_engine(
        maint_url, isolation_level="AUTOCOMMIT", connect_args={"connect_timeout": 3}
    )
    with maint_engine.connect() as conn:
        conn.execute(
            text(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = 'sentinel_test' AND pid <> pg_backend_pid()"
            )
        )
        conn.execute(text("DROP DATABASE IF EXISTS sentinel_test"))
        conn.execute(text(f'CREATE DATABASE sentinel_test OWNER "{user}"'))

    alembic_ini = Path(__file__).resolve().parents[1] / "alembic.ini"
    alembic_cfg = Config(str(alembic_ini))
    prev_db_url = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = test_url
    try:
        from app.core.config import get_settings

        get_settings.cache_clear()
        command.upgrade(alembic_cfg, "head")
    finally:
        if prev_db_url is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = prev_db_url
        from app.core.config import get_settings

        get_settings.cache_clear()

    try:
        yield test_url
    finally:
        with maint_engine.connect() as conn:
            conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = 'sentinel_test' AND pid <> pg_backend_pid()"
                )
            )
            conn.execute(text("DROP DATABASE IF EXISTS sentinel_test"))
        maint_engine.dispose()


@pytest.fixture()
def phase2_settings(sentinel_test_db_url: str) -> Settings:
    return Settings(
        _env_file=None,
        ENVIRONMENT="test",
        LOG_LEVEL="WARNING",
        DATABASE_URL=sentinel_test_db_url,
        MONITORING_ENABLED=False,
        DEMO_SHOP_BASE_URL="http://demo-shop.test",
        MONITORING_INTERVAL_SECONDS=5.0,
        MONITORING_REQUEST_TIMEOUT_SECONDS=3.0,
        RATE_WINDOW_SECONDS=30.0,
        RATE_MIN_REQUESTS=5,
        METRIC_RETENTION_HOURS=6.0,
        METRIC_CLEANUP_INTERVAL_SECONDS=600.0,
        DETECTION_MIN_SAMPLES=3,
        DETECTION_SUSTAIN_SECONDS=15.0,
        DETECTION_UNAVAILABLE_SUSTAIN_SECONDS=10.0,
        RECOVERY_CONFIRM_SECONDS=30.0,
        DETECTION_ERROR_RATE_THRESHOLD=0.20,
        DETECTION_LATENCY_P95_THRESHOLD_SECONDS=1.0,
        DETECTION_DB_LATENCY_THRESHOLD_SECONDS=0.5,
        DIAGNOSTIC_EVENTS_EVIDENCE_LIMIT=50,
    )


@pytest.fixture()
def clean_sentinel_db(phase2_settings: Settings) -> str:
    engine = create_engine(phase2_settings.sqlalchemy_database_url)
    with engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE TABLE operational_insights, verification_observations, recovery_verifications, "
                "recovery_executions, recovery_approvals, recovery_plans, "
                "investigation_evidence, investigations, "
                "incident_evidence, incident_events, incidents, metric_samples "
                "RESTART IDENTITY CASCADE"
            )
        )
    engine.dispose()
    return phase2_settings.sqlalchemy_database_url
