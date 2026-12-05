"""Tests for Demo Shop products endpoints and idempotent catalog seeding."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select

from app.core.config import DemoShopSettings
from app.models.catalog import Product
from app.services.seed import seed_catalog_if_missing


def test_list_products_and_limited_edition_stock(client: TestClient) -> None:
    resp = client.get("/api/v1/products")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 10
    assert len(body["items"]) == 10

    limited = [p for p in body["items"] if p["sku"] == "SENT-LIM-001"]
    assert len(limited) == 1
    assert limited[0]["stock_quantity"] == 3
    assert limited[0]["availability"] == "low_stock"


def test_get_product_detail_and_not_found(client: TestClient) -> None:
    list_resp = client.get("/api/v1/products")
    first = list_resp.json()["items"][0]

    detail_resp = client.get(f"/api/v1/products/{first['id']}")
    assert detail_resp.status_code == 200
    assert detail_resp.json()["sku"] == first["sku"]

    missing_resp = client.get("/api/v1/products/999999")
    assert missing_resp.status_code == 404
    assert missing_resp.json()["error"]["code"] == "not_found"

    bad_id_resp = client.get("/api/v1/products/not-an-int")
    assert bad_id_resp.status_code == 422


def test_seed_is_idempotent_and_preserves_modified_stock(
    client: TestClient, demo_settings: DemoShopSettings
) -> None:
    limited = next(
        p for p in client.get("/api/v1/products").json()["items"] if p["sku"] == "SENT-LIM-001"
    )
    checkout_resp = client.post(
        "/api/v1/checkout",
        json={"items": [{"product_id": limited["id"], "quantity": 1}]},
    )
    assert checkout_resp.status_code == 201

    engine = create_engine(demo_settings.sqlalchemy_database_url)
    try:
        from sqlalchemy.orm import Session

        with Session(engine) as session:
            inserted = seed_catalog_if_missing(session)
            session.commit()
            assert inserted == 0

            prod = session.scalar(select(Product).where(Product.sku == "SENT-LIM-001"))
            assert prod is not None
            assert prod.inventory.quantity == 2
    finally:
        engine.dispose()
