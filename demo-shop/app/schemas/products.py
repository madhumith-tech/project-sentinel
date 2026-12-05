"""Product catalog response schemas."""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel


class ProductOut(BaseModel):
    id: int
    sku: str
    name: str
    description: str
    price: Decimal
    stock_quantity: int
    category: str
    availability: Literal["in_stock", "low_stock", "out_of_stock"]


class ProductListResponse(BaseModel):
    items: list[ProductOut]
    total: int
    categories: list[str] = []


class InventoryItemOut(BaseModel):
    product_id: int
    sku: str
    name: str
    category: str
    stock_quantity: int
    availability: Literal["in_stock", "low_stock", "out_of_stock"]
    updated_at: str | None = None


class InventoryListResponse(BaseModel):
    items: list[InventoryItemOut]
    total: int
