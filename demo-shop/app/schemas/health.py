"""Health and error schemas for Demo Shop."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class ErrorDetail(BaseModel):
    code: str
    message: str


class ErrorEnvelope(BaseModel):
    error: ErrorDetail


class LivenessResponse(BaseModel):
    status: Literal["ok"]
    service: str
    version: str
    environment: str
    timestamp: datetime


class ComponentStatus(BaseModel):
    status: Literal["ok", "degraded", "unavailable"]


class DatabaseComponentStatus(ComponentStatus):
    latency_ms: float


class HealthComponents(BaseModel):
    product_api: ComponentStatus
    payment_api: ComponentStatus
    database: DatabaseComponentStatus


class DemoShopHealthResponse(BaseModel):
    status: Literal["ok", "degraded", "unavailable"]
    service: str
    version: str
    environment: str
    components: HealthComponents
    timestamp: datetime
