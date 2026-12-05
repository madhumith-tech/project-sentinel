"""Tests for controlled failure-injection engine F001-F006, expiry, and safety."""

from __future__ import annotations

import re
import time
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.core.config import DemoShopSettings
from app.main import create_app


def _extract_metric_value(metrics_text: str, metric_line_prefix: str) -> float:
    for line in metrics_text.splitlines():
        if line.startswith(metric_line_prefix):
            parts = line.split()
            return float(parts[-1])
    return 0.0


def test_f001_database_latency_affects_db_metrics_and_health_degraded(
    client: TestClient,
) -> None:
    before_metrics = client.get("/metrics").text
    before_sum = _extract_metric_value(
        before_metrics, 'db_query_duration_seconds_sum{operation="health_check"}'
    )

    act = client.post(
        "/api/v1/faults/F001/activate",
        json={"config": {"latency_seconds": 1.1}, "duration_seconds": 60},
    )
    assert act.status_code == 200

    health_resp = client.get("/api/v1/health")
    assert health_resp.status_code == 200
    health_body = health_resp.json()
    assert health_body["status"] == "degraded"
    assert health_body["components"]["database"]["status"] == "degraded"
    assert health_body["components"]["database"]["latency_ms"] >= 1000.0

    after_metrics = client.get("/metrics").text
    after_sum = _extract_metric_value(
        after_metrics, 'db_query_duration_seconds_sum{operation="health_check"}'
    )
    assert (after_sum - before_sum) >= 1.0

    deact = client.post("/api/v1/faults/F001/deactivate")
    assert deact.status_code == 200

    recovered = client.get("/api/v1/health").json()
    assert recovered["status"] == "ok"
    assert recovered["components"]["database"]["latency_ms"] < 500.0


def test_f002_product_api_latency_and_deactivation(client: TestClient) -> None:
    act = client.post(
        "/api/v1/faults/F002/activate",
        json={"config": {"latency_seconds": 0.35}, "duration_seconds": 30},
    )
    assert act.status_code == 200

    t0 = time.perf_counter()
    prod_resp = client.get("/api/v1/products")
    elapsed = time.perf_counter() - t0
    assert prod_resp.status_code == 200
    assert elapsed >= 0.30

    assert client.post("/api/v1/faults/F002/deactivate").status_code == 200
    t1 = time.perf_counter()
    assert client.get("/api/v1/products").status_code == 200
    assert (time.perf_counter() - t1) < 0.25


def test_f003_payment_api_latency_does_not_inflate_db_query_duration(
    client: TestClient,
) -> None:
    pid = client.get("/api/v1/products").json()["items"][0]["id"]
    before_metrics = client.get("/metrics").text
    before_db_sum = _extract_metric_value(
        before_metrics, 'db_query_duration_seconds_sum{operation="checkout"}'
    )

    act = client.post(
        "/api/v1/faults/F003/activate",
        json={"config": {"latency_seconds": 0.35}, "duration_seconds": 30},
    )
    assert act.status_code == 200

    t0 = time.perf_counter()
    checkout_resp = client.post(
        "/api/v1/checkout",
        json={"items": [{"product_id": pid, "quantity": 1}]},
    )
    elapsed = time.perf_counter() - t0
    assert checkout_resp.status_code == 201
    assert elapsed >= 0.30

    after_metrics = client.get("/metrics").text
    after_db_sum = _extract_metric_value(
        after_metrics, 'db_query_duration_seconds_sum{operation="checkout"}'
    )
    assert (after_db_sum - before_db_sum) < 0.25

    client.post("/api/v1/faults/F003/deactivate")


def test_f004_and_f005_error_injection_and_recovery(client: TestClient) -> None:
    pid = client.get("/api/v1/products").json()["items"][0]["id"]

    assert (
        client.post(
            "/api/v1/faults/F004/activate",
            json={"config": {"error_rate": 1.0}, "duration_seconds": 30},
        ).status_code
        == 200
    )
    err_prod = client.get("/api/v1/products")
    assert err_prod.status_code == 500
    assert err_prod.json() == {
        "error": {"code": "internal_error", "message": "Internal server error"}
    }
    client.post("/api/v1/faults/F004/deactivate")
    assert client.get("/api/v1/products").status_code == 200

    assert (
        client.post(
            "/api/v1/faults/F005/activate",
            json={"config": {"error_rate": 1.0}, "duration_seconds": 30},
        ).status_code
        == 200
    )
    err_checkout = client.post(
        "/api/v1/checkout",
        json={"items": [{"product_id": pid, "quantity": 1}]},
    )
    assert err_checkout.status_code == 500
    assert err_checkout.json() == {
        "error": {"code": "internal_error", "message": "Internal server error"}
    }
    client.post("/api/v1/faults/F005/deactivate")
    assert (
        client.post(
            "/api/v1/checkout",
            json={"items": [{"product_id": pid, "quantity": 1}]},
        ).status_code
        == 201
    )


def test_f006_db_unavailable_keeps_control_and_telemetry_endpoints_working(
    client: TestClient,
) -> None:
    assert client.post("/api/v1/faults/F006/activate").status_code == 200

    assert client.get("/api/v1/products").status_code == 503
    assert client.get("/api/v1/health").status_code == 503

    # Critical control-plane and telemetry endpoints must keep returning 200.
    assert client.get("/api/v1/health/live").status_code == 200
    assert client.get("/api/v1/faults").status_code == 200
    assert len(client.get("/api/v1/faults/active").json()["active_faults"]) == 1
    assert client.get("/metrics").status_code == 200
    assert client.get("/api/v1/diagnostics/events").status_code == 200

    assert client.post("/api/v1/faults/F006/deactivate").status_code == 200
    assert client.get("/api/v1/products").status_code == 200
    assert client.get("/api/v1/health").status_code == 200


def test_fault_auto_expiry_without_requests_and_reset_all(client: TestClient) -> None:
    assert (
        client.post(
            "/api/v1/faults/F002/activate",
            json={"config": {"latency_seconds": 0.5}, "duration_seconds": 60},
        ).status_code
        == 200
    )
    # Force expires_at to 0.2s from now and let background watcher expire it with no API calls.
    engine = client.app.state.fault_engine
    with engine._lock:
        engine._faults["F002"].expires_at = datetime.now(timezone.utc) + timedelta(
            milliseconds=200
        )

    time.sleep(1.5)

    active = client.get("/api/v1/faults/active").json()["active_faults"]
    assert active == []
    history = client.get("/api/v1/faults").json()["audit_history"]
    assert any(h["fault_id"] == "F002" and h["action"] == "expired" for h in history)

    # Test reset_all and idempotent deactivate
    assert client.post("/api/v1/faults/F004/activate").status_code == 200
    assert client.post("/api/v1/faults/F006/activate").status_code == 200
    reset_resp = client.post("/api/v1/faults/reset")
    assert reset_resp.status_code == 200
    assert sorted(reset_resp.json()["reset_fault_ids"]) == ["F004", "F006"]
    assert client.post("/api/v1/faults/F004/deactivate").status_code == 200


def test_fault_validation_and_safety_restrictions(
    client: TestClient, demo_settings: DemoShopSettings
) -> None:
    assert client.post("/api/v1/faults/F999/activate").status_code == 404
    assert (
        client.post(
            "/api/v1/faults/F001/activate",
            json={"config": {"latency_seconds": 99.0}},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/faults/F006/activate",
            json={"config": {"latency_seconds": 1.0}},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/faults/F001/activate",
            json={"duration_seconds": 5},
        ).status_code
        == 422
    )

    assert client.post("/api/v1/faults/F004/activate").status_code == 200
    assert client.post("/api/v1/faults/F004/activate").status_code == 409
    client.post("/api/v1/faults/reset")

    disabled_settings = demo_settings.model_copy(update={"FAULT_INJECTION_ENABLED": False})
    with TestClient(create_app(disabled_settings, auto_seed=False)) as disabled_client:
        listing = disabled_client.get("/api/v1/faults")
        assert listing.status_code == 200
        assert listing.json()["fault_injection_enabled"] is False
        assert disabled_client.post("/api/v1/faults/F001/activate").status_code == 403

    prod_settings = demo_settings.model_copy(
        update={"ENVIRONMENT": "production", "FAULT_INJECTION_ENABLED": True}
    )
    with TestClient(create_app(prod_settings, auto_seed=False)) as prod_client:
        assert prod_client.get("/api/v1/faults").json()["fault_injection_enabled"] is False
        assert prod_client.post("/api/v1/faults/F001/activate").status_code == 403


def test_extended_faults_f007_to_f011_and_shop_endpoints(client: TestClient) -> None:
    listing = client.get("/api/v1/faults")
    assert listing.status_code == 200
    fault_map = {f["id"]: f for f in listing.json()["faults"]}
    for fid in ("F007", "F008", "F009", "F010", "F011"):
        assert fid in fault_map
        assert fault_map[fid]["severity"] in {"LOW", "MEDIUM", "HIGH", "CRITICAL"}
        assert fault_map[fid]["affected_endpoints"]

    # F008 payment timeout returns 504 without creating an order
    products = client.get("/api/v1/products").json()
    assert products["total"] >= 1
    first_prod = products["items"][0]
    filtered = client.get(
        "/api/v1/products",
        params={"q": first_prod["sku"], "category": first_prod["category"]},
    )
    assert filtered.status_code == 200
    assert any(p["id"] == first_prod["id"] for p in filtered.json()["items"])

    inv_resp = client.get("/api/v1/inventory")
    assert inv_resp.status_code == 200
    assert inv_resp.json()["total"] == products["total"]

    orders_before = client.get("/api/v1/orders").json()["total"]
    assert (
        client.post(
            "/api/v1/faults/F008/activate",
            json={"config": {"latency_seconds": 0.2}, "duration_seconds": 30},
        ).status_code
        == 200
    )
    timeout_resp = client.post(
        "/api/v1/checkout",
        json={"items": [{"product_id": first_prod["id"], "quantity": 1}]},
    )
    assert timeout_resp.status_code == 504
    assert client.post("/api/v1/faults/F008/deactivate").status_code == 200
    assert client.get("/api/v1/orders").json()["total"] == orders_before

    # F009 inventory latency + F007 connection pressure
    assert (
        client.post(
            "/api/v1/faults/F009/activate",
            json={"config": {"latency_seconds": 0.25}, "duration_seconds": 30},
        ).status_code
        == 200
    )
    assert client.get("/api/v1/inventory").status_code == 200
    assert (
        client.post(
            "/api/v1/faults/F007/activate",
            json={"config": {"hold_seconds": 0.25}, "duration_seconds": 30},
        ).status_code
        == 200
    )
    assert client.get("/api/v1/health").json()["components"]["database"]["status"] == "degraded"

    # F011 marks /api/v1/health 503 while /api/v1/health/live stays 200
    assert client.post("/api/v1/faults/F011/activate").status_code == 200
    assert client.get("/api/v1/health").status_code == 503
    assert client.get("/api/v1/health/live").status_code == 200

    # F010 traffic spike bounds + reset clears all
    assert (
        client.post(
            "/api/v1/faults/F010/activate",
            json={"config": {"target_rps": 99.0}},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/faults/F010/activate",
            json={"config": {"target_rps": 2.0}, "duration_seconds": 30},
        ).status_code
        == 200
    )
    assert client.post("/api/v1/faults/reset").status_code == 200
    assert client.get("/api/v1/health").status_code == 200
