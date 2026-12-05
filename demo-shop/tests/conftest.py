"""Pytest fixtures creating an isolated throwaway demo_shop_test PostgreSQL database."""

from __future__ import annotations

import os
import socket
from pathlib import Path
from urllib.parse import quote_plus

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

_TEMP_DEFAULTS = {
    "DEMO_SHOP_DB_HOST": "127.0.0.1",
    "DEMO_SHOP_DB_PORT": "5432",
    "DEMO_SHOP_DB_USER": "demo_shop_app",
    "DEMO_SHOP_DB_PASSWORD": "test_password",
    "DEMO_SHOP_DB_NAME": "demo_shop_test",
}
_ADDED = [k for k in _TEMP_DEFAULTS if k not in os.environ]
for _k in _ADDED:
    os.environ[_k] = _TEMP_DEFAULTS[_k]

from app.core.config import DemoShopSettings  # noqa: E402
from app.main import create_app  # noqa: E402

for _k in _ADDED:
    os.environ.pop(_k, None)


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
def pg_test_config() -> dict[str, str]:
    env_file = _read_workspace_env()
    host = _resolve_host(
        os.getenv("POSTGRES_HOST") or env_file.get("POSTGRES_HOST", "127.0.0.1")
    )
    port = os.getenv("POSTGRES_PORT") or env_file.get("POSTGRES_PORT", "5432")
    admin_user = os.getenv("POSTGRES_USER") or env_file.get("POSTGRES_USER", "sentinel_user")
    admin_password = os.getenv("POSTGRES_PASSWORD") or env_file.get("POSTGRES_PASSWORD", "")
    demo_user = os.getenv("DEMO_SHOP_DB_USER") or env_file.get("DEMO_SHOP_DB_USER", "demo_shop_app")
    demo_password = os.getenv("DEMO_SHOP_DB_PASSWORD") or env_file.get(
        "DEMO_SHOP_DB_PASSWORD", ""
    )

    if not admin_password or not demo_password:
        pytest.fail(
            "POSTGRES_PASSWORD and DEMO_SHOP_DB_PASSWORD must be configured in .env or environment."
        )

    return {
        "host": host,
        "port": port,
        "admin_user": admin_user,
        "admin_password": admin_password,
        "demo_user": demo_user,
        "demo_password": demo_password,
    }


@pytest.fixture(scope="session")
def test_database_url(pg_test_config: dict[str, str]) -> str:
    """Create throwaway demo_shop_test database, run Alembic migrations, and drop on teardown."""
    host = pg_test_config["host"]
    port = pg_test_config["port"]
    admin_u = quote_plus(pg_test_config["admin_user"])
    admin_p = quote_plus(pg_test_config["admin_password"])
    demo_user = pg_test_config["demo_user"]
    demo_u = quote_plus(demo_user)
    demo_p = quote_plus(pg_test_config["demo_password"])

    admin_maintenance_url = f"postgresql+psycopg://{admin_u}:{admin_p}@{host}:{port}/postgres"
    demo_test_url = f"postgresql+psycopg://{demo_u}:{demo_p}@{host}:{port}/demo_shop_test"

    admin_engine = create_engine(
        admin_maintenance_url,
        isolation_level="AUTOCOMMIT",
        connect_args={"connect_timeout": 3},
    )

    with admin_engine.connect() as conn:
        conn.execute(
            text(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = 'demo_shop_test' AND pid <> pg_backend_pid()"
            )
        )
        conn.execute(text("DROP DATABASE IF EXISTS demo_shop_test"))
        conn.execute(text(f'CREATE DATABASE demo_shop_test OWNER "{demo_user}"'))

    alembic_ini = Path(__file__).resolve().parents[1] / "alembic.ini"
    alembic_cfg = Config(str(alembic_ini))
    previous_env = {
        "DEMO_SHOP_DATABASE_URL": os.environ.get("DEMO_SHOP_DATABASE_URL"),
        "DEMO_SHOP_DB_HOST": os.environ.get("DEMO_SHOP_DB_HOST"),
        "DEMO_SHOP_DB_PORT": os.environ.get("DEMO_SHOP_DB_PORT"),
        "DEMO_SHOP_DB_USER": os.environ.get("DEMO_SHOP_DB_USER"),
        "DEMO_SHOP_DB_PASSWORD": os.environ.get("DEMO_SHOP_DB_PASSWORD"),
        "DEMO_SHOP_DB_NAME": os.environ.get("DEMO_SHOP_DB_NAME"),
    }
    os.environ["DEMO_SHOP_DATABASE_URL"] = demo_test_url
    try:
        from app.core.config import get_settings

        get_settings.cache_clear()
        command.upgrade(alembic_cfg, "head")
    finally:
        for k, v in previous_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        from app.core.config import get_settings

        get_settings.cache_clear()

    try:
        yield demo_test_url
    finally:
        with admin_engine.connect() as conn:
            conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = 'demo_shop_test' AND pid <> pg_backend_pid()"
                )
            )
            conn.execute(text("DROP DATABASE IF EXISTS demo_shop_test"))
        admin_engine.dispose()


@pytest.fixture()
def demo_settings(test_database_url: str) -> DemoShopSettings:
    return DemoShopSettings(
        _env_file=None,
        ENVIRONMENT="test",
        LOG_LEVEL="WARNING",
        CORS_ORIGINS=["http://localhost:5173"],
        DEMO_SHOP_DATABASE_URL=test_database_url,
        FAULT_INJECTION_ENABLED=True,
        FAULT_MAX_DURATION_SECONDS=600,
        FAULT_DEFAULT_DURATION_SECONDS=300,
        FAULT_MAX_LATENCY_SECONDS=5.0,
        HEALTH_DB_DEGRADED_MS=1000.0,
        SLOW_REQUEST_THRESHOLD_MS=250.0,
    )


@pytest.fixture()
def client(demo_settings: DemoShopSettings) -> TestClient:
    """Provide a clean seeded TestClient backed by demo_shop_test."""
    reset_engine = create_engine(demo_settings.sqlalchemy_database_url)
    with reset_engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE TABLE order_items, payments, orders, inventory, products "
                "RESTART IDENTITY CASCADE"
            )
        )
    reset_engine.dispose()

    application = create_app(demo_settings, auto_seed=True)
    with TestClient(application) as test_client:
        yield test_client
