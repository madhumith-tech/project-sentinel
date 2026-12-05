"""Tests for Prometheus metrics, symptom-only events, and Sentinel DB isolation."""

from __future__ import annotations

from urllib.parse import quote_plus

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError

from app.core.config import DemoShopSettings


def test_metrics_expose_expected_series_and_route_templates(client: TestClient) -> None:
    prod_id = client.get("/api/v1/products").json()["items"][0]["id"]
    client.get(f"/api/v1/products/{prod_id}")
    client.post(
        "/api/v1/checkout",
        json={"items": [{"product_id": prod_id, "quantity": 1}]},
    )

    metrics_resp = client.get("/metrics")
    assert metrics_resp.status_code == 200
    text_body = metrics_resp.text

    assert "http_requests_total" in text_body
    assert "http_request_duration_seconds_bucket" in text_body
    assert "db_query_duration_seconds_bucket" in text_body
    assert "db_errors_total" in text_body
    assert "checkout_total" in text_body
    assert 'route="/api/v1/products/{id}"' in text_body
    assert f'/api/v1/products/{prod_id}' not in text_body
    for fid in ("F001", "F002", "F003", "F004", "F005", "F006", "F007", "F008", "F009", "F010", "F011"):
        assert fid not in text_body
    assert "demo_shop_http_latency_p95_seconds" in text_body
    assert "demo_shop_db_pool_utilization_ratio" in text_body

    live = client.get("/api/v1/telemetry/live")
    assert live.status_code == 200
    live_data = live.json()
    assert live_data["total_requests"] >= 2
    assert "db_pool" in live_data
    assert "host" in live_data
    assert live_data["host"]["source"] in {"/proc", "unavailable"}


def test_diagnostic_events_contain_only_symptoms_never_fault_wording(
    client: TestClient,
) -> None:
    client.post(
        "/api/v1/faults/F002/activate",
        json={"config": {"latency_seconds": 0.3}, "duration_seconds": 30},
    )
    client.get("/api/v1/products")
    client.post("/api/v1/faults/F002/deactivate")

    client.post("/api/v1/faults/F004/activate")
    client.get("/api/v1/products")
    client.post("/api/v1/faults/F004/deactivate")

    client.post("/api/v1/faults/F006/activate")
    client.get("/api/v1/products")
    client.post("/api/v1/faults/F006/deactivate")

    events_resp = client.get("/api/v1/diagnostics/events?limit=50")
    assert events_resp.status_code == 200
    events = events_resp.json()["events"]
    assert len(events) >= 3

    combined = events_resp.text.lower()
    for forbidden in ("fault", "f001", "f002", "f003", "f004", "f005", "f006", "pg_sleep"):
        assert forbidden not in combined


def test_demo_shop_isolation_cannot_access_sentinel_database(
    pg_test_config: dict[str, str],
) -> None:
    # Settings model must contain no sentinel URL or fields.
    assert not any("sentinel" in field.lower() for field in DemoShopSettings.model_fields)

    demo_u = quote_plus(pg_test_config["demo_user"])
    demo_p = quote_plus(pg_test_config["demo_password"])
    host = pg_test_config["host"]
    port = pg_test_config["port"]

    forbidden_sentinel_url = f"postgresql+psycopg://{demo_u}:{demo_p}@{host}:{port}/sentinel"
    engine = create_engine(forbidden_sentinel_url, connect_args={"connect_timeout": 2})
    try:
        with pytest.raises(OperationalError):
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
    finally:
        engine.dispose()
