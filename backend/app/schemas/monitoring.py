"""Pydantic schemas for Sentinel monitoring and metrics endpoints."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel


class CollectorStatusOut(BaseModel):
    monitoring_enabled: bool
    running: bool
    stale: bool
    stale_since: datetime | None = None
    last_attempt_at: datetime | None = None
    last_success_at: datetime | None = None
    consecutive_failures: int
    last_error: str | None = None
    last_cycle_duration_ms: float | None = None


class LatestMetricValueOut(BaseModel):
    metric_name: str
    labels: dict[str, str]
    value: float | None
    reason: Literal["no_recent_traffic", "unavailable", "stale"] | None = None
    collected_at: datetime | None = None


class IncidentSummaryOut(BaseModel):
    id: int
    incident_key: str
    rule_id: str
    title: str
    severity: str
    status: str
    affected_service: str
    affected_component: str
    started_at: datetime
    last_observed_at: datetime
    resolved_at: datetime | None = None
    peak_value: float | None = None


class ActiveIncidentCountsOut(BaseModel):
    total: int
    by_severity: dict[str, int]


class DemoShopComponentHealthOut(BaseModel):
    product_api: Literal["healthy", "degraded", "unavailable", "unknown"]
    payment_api: Literal["healthy", "degraded", "unavailable", "unknown"]
    database: Literal["healthy", "degraded", "unavailable", "unknown"]


class MonitoringOverviewResponse(BaseModel):
    server_time: datetime
    collector: CollectorStatusOut
    demo_shop_status: Literal["healthy", "degraded", "unavailable", "unknown"]
    components: DemoShopComponentHealthOut
    latest_metrics: list[LatestMetricValueOut]
    active_incidents: ActiveIncidentCountsOut
    recent_incidents: list[IncidentSummaryOut]


class DeclaredDependencyOut(BaseModel):
    service: str
    depends_on: list[str]
    hosted_in: str


class MonitoringServiceOut(BaseModel):
    service: str
    status: Literal["healthy", "degraded", "unavailable", "unknown"]
    components: list[str]


class MonitoringServicesResponse(BaseModel):
    demo_shop_status: Literal["healthy", "degraded", "unavailable", "unknown"]
    dependency_label: str
    services: list[MonitoringServiceOut]
    dependencies: list[DeclaredDependencyOut]


class MonitoringConfigResponse(BaseModel):
    monitoring_enabled: bool
    monitoring_interval_seconds: float
    monitoring_request_timeout_seconds: float
    rate_window_seconds: float
    rate_min_requests: int
    metric_retention_hours: float
    detection_min_samples: int
    detection_sustain_seconds: float
    detection_unavailable_sustain_seconds: float
    recovery_confirm_seconds: float
    error_rate_threshold: float
    latency_p95_threshold_seconds: float
    db_latency_threshold_seconds: float
    db_latency_threshold_ms: float


class LatestMetricsResponse(BaseModel):
    collected_at: datetime | None
    stale: bool
    metrics: list[LatestMetricValueOut]


class MetricHistoryPointOut(BaseModel):
    timestamp: datetime
    value: float | None


class MetricHistoryResponse(BaseModel):
    metric: str
    service: str | None = None
    component: str | None = None
    from_time: datetime
    to_time: datetime
    bucket_seconds: float
    points: list[MetricHistoryPointOut]
