"""Database engine, lifespan disposal, and real PostgreSQL readiness tests."""

from __future__ import annotations

import os
import socket
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

_TEMP_DEFAULTS = {
    "POSTGRES_HOST": "localhost",
    "POSTGRES_PORT": "5432",
    "POSTGRES_USER": "test_user",
    "POSTGRES_PASSWORD": "test_password",
    "POSTGRES_DB": "sentinel",
}
_ADDED_KEYS = [k for k in _TEMP_DEFAULTS if k not in os.environ]
for _k in _ADDED_KEYS:
    os.environ[_k] = _TEMP_DEFAULTS[_k]

from app.core.config import Settings  # noqa: E402
from app.core.database import check_database_health, create_db_engine  # noqa: E402
from app.main import create_app  # noqa: E402

for _k in _ADDED_KEYS:
    os.environ.pop(_k, None)


def _load_env_file_defaults() -> dict[str, str]:
    """Read key=value pairs from workspace .env if present (for integration tests)."""
    env_path = Path(__file__).resolve().parents[2] / ".env"
    values: dict[str, str] = {}
    if not env_path.exists():
        return values
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        values[key.strip()] = val.strip()
    return values


def _resolve_integration_host(configured_host: str) -> str:
    """Use configured host if DNS-resolvable, otherwise fall back to 127.0.0.1."""
    if configured_host == "postgres":
        try:
            socket.gethostbyname(configured_host)
            return configured_host
        except OSError:
            return "127.0.0.1"
    return configured_host


def test_readiness_returns_503_when_database_port_unreachable() -> None:
    """Connect to an unused local port and verify fast-fail 503 JSON response."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        unused_port = sock.getsockname()[1]

    settings = Settings(
        _env_file=None,
        ENVIRONMENT="test",
        POSTGRES_HOST="127.0.0.1",
        POSTGRES_PORT=unused_port,
        POSTGRES_USER="sentinel_user",
        POSTGRES_PASSWORD="wrong_password_never_leaked",
        POSTGRES_DB="sentinel",
        DB_CONNECT_TIMEOUT=1,
    )
    app = create_app(settings)

    with TestClient(app) as client:
        response = client.get("/api/v1/health/ready")

    assert response.status_code == 503
    payload = response.json()
    assert payload["status"] == "unavailable"
    assert payload["detail"] == "Database is unavailable."
    assert payload["database"]["status"] == "unavailable"
    assert isinstance(payload["database"]["duration_ms"], float)
    assert "wrong_password_never_leaked" not in response.text


def test_lifespan_disposes_engine_on_shutdown(monkeypatch: pytest.MonkeyPatch) -> None:
    mock_engine = MagicMock()
    monkeypatch.setattr("app.main.create_db_engine", lambda _settings: mock_engine)
    monkeypatch.setattr("app.main.create_session_factory", lambda _engine: MagicMock())

    settings = Settings(
        _env_file=None,
        ENVIRONMENT="test",
        POSTGRES_HOST="127.0.0.1",
        POSTGRES_PORT=5432,
        POSTGRES_USER="sentinel_user",
        POSTGRES_PASSWORD="test_password",
        POSTGRES_DB="sentinel",
    )
    app = create_app(settings)

    with TestClient(app) as client:
        assert client.app.state.db_engine is mock_engine

    mock_engine.dispose.assert_called_once()


@pytest.mark.integration
def test_readiness_with_real_postgresql_database() -> None:
    """Verify real PostgreSQL SELECT 1 readiness check and duration measurement."""
    env_defaults = _load_env_file_defaults()
    test_db_url = os.getenv("TEST_DATABASE_URL")
    if test_db_url:
        settings = Settings(
            _env_file=None,
            ENVIRONMENT="test",
            DATABASE_URL=test_db_url,
            DB_CONNECT_TIMEOUT=3,
        )
    else:
        host = _resolve_integration_host(
            os.getenv("POSTGRES_HOST") or env_defaults.get("POSTGRES_HOST", "127.0.0.1")
        )
        port = int(os.getenv("POSTGRES_PORT") or env_defaults.get("POSTGRES_PORT", "5432"))
        user = os.getenv("POSTGRES_USER") or env_defaults.get("POSTGRES_USER", "sentinel_user")
        password = os.getenv("POSTGRES_PASSWORD") or env_defaults.get("POSTGRES_PASSWORD", "")
        db_name = os.getenv("POSTGRES_DB") or env_defaults.get("POSTGRES_DB", "sentinel")

        if not password:
            pytest.skip("POSTGRES_PASSWORD not configured for real PostgreSQL integration test")

        settings = Settings(
            _env_file=None,
            ENVIRONMENT="test",
            POSTGRES_HOST=host,
            POSTGRES_PORT=port,
            POSTGRES_USER=user,
            POSTGRES_PASSWORD=password,
            POSTGRES_DB=db_name,
            DB_CONNECT_TIMEOUT=3,
        )

    engine = create_db_engine(settings)
    try:
        is_healthy, duration_ms = check_database_health(engine)
    finally:
        engine.dispose()

    assert is_healthy is True
    assert duration_ms >= 0

    app = create_app(settings)
    with TestClient(app) as client:
        response = client.get("/api/v1/health/ready")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ready"
    assert payload["database"]["status"] == "healthy"
    assert isinstance(payload["database"]["duration_ms"], float)
