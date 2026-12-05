"""Tests for transactional checkout, order/payment persistence, and concurrency."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.core.config import DemoShopSettings
from app.models.orders import Order, Payment


def test_checkout_success_decrements_stock_and_persists_order(client: TestClient) -> None:
    products = client.get("/api/v1/products").json()["items"]
    target = next(p for p in products if p["sku"] == "SENT-CMP-001")
    initial_stock = target["stock_quantity"]

    resp = client.post(
        "/api/v1/checkout",
        json={
            "items": [{"product_id": target["id"], "quantity": 2}],
            "payment_method": "test_card_ok",
        },
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["status"] == "PAID"
    assert data["payment_status"] == "SUCCEEDED"
    assert data["total_amount"] == "298.00"
    assert data["processing_ms"] >= 0

    order_resp = client.get(f"/api/v1/orders/{data['order_id']}")
    assert order_resp.status_code == 200
    assert order_resp.json()["status"] == "PAID"
    assert order_resp.json()["payment_status"] == "SUCCEEDED"

    updated = client.get(f"/api/v1/products/{target['id']}").json()
    assert updated["stock_quantity"] == initial_stock - 2


def test_checkout_insufficient_stock_writes_nothing(
    client: TestClient, demo_settings: DemoShopSettings
) -> None:
    limited = next(
        p for p in client.get("/api/v1/products").json()["items"] if p["sku"] == "SENT-LIM-001"
    )
    resp = client.post(
        "/api/v1/checkout",
        json={"items": [{"product_id": limited["id"], "quantity": 4}]},
    )
    assert resp.status_code == 409

    after = client.get(f"/api/v1/products/{limited['id']}").json()
    assert after["stock_quantity"] == 3

    engine = create_engine(demo_settings.sqlalchemy_database_url)
    try:
        with Session(engine) as session:
            assert session.scalar(select(func.count(Order.id))) == 0
            assert session.scalar(select(func.count(Payment.id))) == 0
    finally:
        engine.dispose()


def test_checkout_declined_payment_persists_failed_records_and_keeps_stock(
    client: TestClient,
) -> None:
    limited = next(
        p for p in client.get("/api/v1/products").json()["items"] if p["sku"] == "SENT-LIM-001"
    )
    resp = client.post(
        "/api/v1/checkout",
        json={
            "items": [{"product_id": limited["id"], "quantity": 2}],
            "payment_method": "test_card_declined",
        },
    )
    assert resp.status_code == 402
    data = resp.json()
    assert data["status"] == "PAYMENT_FAILED"
    assert data["payment_status"] == "FAILED"

    order_resp = client.get(f"/api/v1/orders/{data['order_id']}")
    assert order_resp.status_code == 200
    assert order_resp.json()["status"] == "PAYMENT_FAILED"
    assert order_resp.json()["payment_status"] == "FAILED"

    after = client.get(f"/api/v1/products/{limited['id']}").json()
    assert after["stock_quantity"] == 3


def test_checkout_unknown_product_and_invalid_body(
    client: TestClient, demo_settings: DemoShopSettings
) -> None:
    not_found = client.post(
        "/api/v1/checkout",
        json={"items": [{"product_id": 999999, "quantity": 1}]},
    )
    assert not_found.status_code == 404

    invalid_empty = client.post("/api/v1/checkout", json={"items": []})
    assert invalid_empty.status_code == 422

    invalid_qty = client.post(
        "/api/v1/checkout",
        json={"items": [{"product_id": 1, "quantity": 11}]},
    )
    assert invalid_qty.status_code == 422

    engine = create_engine(demo_settings.sqlalchemy_database_url)
    try:
        with Session(engine) as session:
            assert session.scalar(select(func.count(Order.id))) == 0
    finally:
        engine.dispose()


def test_concurrent_checkouts_never_oversell(client: TestClient) -> None:
    limited = next(
        p for p in client.get("/api/v1/products").json()["items"] if p["sku"] == "SENT-LIM-001"
    )
    pid = limited["id"]

    def _buy_one() -> int:
        resp = client.post(
            "/api/v1/checkout",
            json={"items": [{"product_id": pid, "quantity": 1}]},
        )
        return resp.status_code

    with ThreadPoolExecutor(max_workers=5) as pool:
        statuses = list(pool.map(lambda _: _buy_one(), range(5)))

    assert statuses.count(201) == 3
    assert statuses.count(409) == 2

    final_prod = client.get(f"/api/v1/products/{pid}").json()
    assert final_prod["stock_quantity"] == 0
    assert final_prod["availability"] == "out_of_stock"
