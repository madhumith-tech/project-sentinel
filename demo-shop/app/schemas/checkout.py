"""Checkout and order schemas."""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field


class CheckoutItemRequest(BaseModel):
    product_id: int = Field(gt=0)
    quantity: int = Field(ge=1, le=10)


class CheckoutRequest(BaseModel):
    items: list[CheckoutItemRequest] = Field(min_length=1, max_length=20)
    payment_method: Literal["test_card_ok", "test_card_declined"] = "test_card_ok"


class OrderItemOut(BaseModel):
    product_id: int
    sku: str | None = None
    name: str | None = None
    quantity: int
    unit_price: Decimal
    line_total: Decimal


class CheckoutResponse(BaseModel):
    order_id: int
    status: Literal["PAID", "PAYMENT_FAILED"]
    total_amount: Decimal
    payment_method: Literal["test_card_ok", "test_card_declined"]
    payment_status: Literal["SUCCEEDED", "FAILED"]
    failure_reason: str | None = None
    processing_ms: float
    items: list[OrderItemOut]
    created_at: str


class OrderDetailResponse(BaseModel):
    id: int
    status: Literal["PAID", "PAYMENT_FAILED"]
    total_amount: Decimal
    payment_method: str | None
    payment_status: str | None
    failure_reason: str | None
    items: list[OrderItemOut]
    created_at: str


class OrderListResponse(BaseModel):
    items: list[OrderDetailResponse]
    total: int
    limit: int
    offset: int
