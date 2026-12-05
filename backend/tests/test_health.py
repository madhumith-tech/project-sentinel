"""Tests for root, health endpoints, settings validation, and error handling."""

from __future__ import annotations

import os
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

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
from app.main import create_app  # noqa: E402

for _k in _ADDED_KEYS:
    os.environ.pop(_k, None)


def _make_test_settings(**overrides: object) -> Settings:
    defaults: dict[str, object] = {
        "APP_NAME": "Project Sentinel",
        "APP_DESCRIPTION": (
            "AI-powered application monitoring, incident investigation, "
            "and controlled recovery platform."
        ),
        "APP_VERSION": "0.1.0",
        "ENVIRONMENT": "test",
        "LOG_LEVEL": "INFO",
        "CORS_ORIGINS": ["http://localhost:5173"],
        "POSTGRES_HOST": "127.0.0.1",
        "POSTGRES_PORT": 5432,
        "POSTGRES_USER": "test_user",
        "POSTGRES_PASSWORD": "test_password",
        "POSTGRES_DB": "sentinel",
        "DB_CONNECT_TIMEOUT": 1,
    }
    defaults.update(overrides)
    return Settings(_env_file=None, **defaults)


def test_root_endpoint_returns_metadata() -> None:
    app = create_app(_make_test_settings())
    with TestClient(app) as client:
        response = client.get("/")

    assert response.status_code == 200
    payload = response.json()
    assert payload["name"] == "Project Sentinel"
    assert payload["version"] == "0.1.0"
    assert payload["environment"] == "test"
    assert "description" in payload and len(payload["description"]) > 0


def test_liveness_endpoint_returns_ok_without_touching_database() -> None:
    app = create_app(_make_test_settings())
    with patch("app.api.health.check_database_health") as mock_db_check:
        with TestClient(app) as client:
            response = client.get("/api/v1/health/live")

    mock_db_check.assert_not_called()
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["service"] == "Project Sentinel"
    assert payload["version"] == "0.1.0"
    assert payload["environment"] == "test"
    assert "timestamp" in payload


def test_readiness_endpoint_returns_200_when_database_healthy() -> None:
    app = create_app(_make_test_settings())
    with patch("app.api.health.check_database_health", return_value=(True, 1.85)):
        with TestClient(app) as client:
            response = client.get("/api/v1/health/ready")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ready"
    assert payload["database"]["status"] == "healthy"
    assert payload["database"]["duration_ms"] == 1.85
    assert "timestamp" in payload


def test_readiness_endpoint_returns_503_when_database_unavailable() -> None:
    app = create_app(_make_test_settings())
    with patch("app.api.health.check_database_health", return_value=(False, 12.34)):
        with TestClient(app) as client:
            response = client.get("/api/v1/health/ready")

    assert response.status_code == 503
    payload = response.json()
    assert payload["status"] == "unavailable"
    assert payload["detail"] == "Database is unavailable."
    assert payload["database"]["status"] == "unavailable"
    assert payload["database"]["duration_ms"] == 12.34
    assert "test_password" not in response.text
    assert "sqlalchemy" not in response.text.lower()


def test_settings_validation_rejects_missing_database_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for key in (
        "POSTGRES_HOST",
        "POSTGRES_USER",
        "POSTGRES_PASSWORD",
        "POSTGRES_DB",
        "DATABASE_URL",
    ):
        monkeypatch.delenv(key, raising=False)

    with pytest.raises(ValidationError) as exc_info:
        Settings(_env_file=None)

    assert "Missing required database configuration" in str(exc_info.value)


def test_settings_validation_rejects_non_psycopg_database_url() -> None:
    with pytest.raises(ValidationError) as exc_info:
        _make_test_settings(DATABASE_URL="postgresql://user:pass@localhost:5432/sentinel")

    assert "postgresql+psycopg://" in str(exc_info.value)


def test_settings_parses_comma_separated_cors_origins() -> None:
    settings = _make_test_settings(
        CORS_ORIGINS="http://localhost:5173, https://sentinel.example.com"
    )
    assert settings.CORS_ORIGINS == [
        "http://localhost:5173",
        "https://sentinel.example.com",
    ]


def test_global_exception_handler_returns_json_without_stack_trace() -> None:
    app = create_app(_make_test_settings())

    @app.get("/_test/boom")
    def trigger_error() -> None:
        raise RuntimeError("sensitive internal secret")

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/_test/boom")

    assert response.status_code == 500
    payload = response.json()
    assert payload == {
        "status": "error",
        "detail": "Internal server error.",
    }
    assert "sensitive internal secret" not in response.text
    assert "Traceback" not in response.text


def test_render_runtime_url_normalization_and_cors_regex() -> None:
    render_settings = _make_test_settings(
        RENDER=True,
        DATABASE_URL="postgresql://user:pass@dpg-123.oregon-postgres.render.com/sentinel",
        DEMO_SHOP_BASE_URL="sentinel-demo-shop.onrender.com",
        CORS_ORIGIN_REGEX=r"https://.*\.vercel\.app",
    )
    assert render_settings.sqlalchemy_database_url.startswith("postgresql+psycopg://")
    assert render_settings.DEMO_SHOP_BASE_URL == "https://sentinel-demo-shop.onrender.com"

    internal_settings = _make_test_settings(
        DEMO_SHOP_BASE_URL="sentinel-demo-shop:10000",
    )
    assert internal_settings.DEMO_SHOP_BASE_URL == "http://sentinel-demo-shop:10000"

    app = create_app(render_settings)
    with TestClient(app) as client:
        preflight = client.options(
            "/api/v1/health/live",
            headers={
                "Origin": "https://project-sentinel-preview.vercel.app",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert preflight.status_code == 200
        assert (
            preflight.headers.get("access-control-allow-origin")
            == "https://project-sentinel-preview.vercel.app"
        )
