"""Read-only monitoring, overview, services, config, and metrics history APIs."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.database import get_db
from app.models.incident import Incident, IncidentSeverity, IncidentStatus
from app.models.metric_sample import MetricSample
from app.schemas.monitoring import (
    ActiveIncidentCountsOut,
    CollectorStatusOut,
    DeclaredDependencyOut,
    DemoShopComponentHealthOut,
    IncidentSummaryOut,
    LatestMetricsResponse,
    LatestMetricValueOut,
    MetricHistoryPointOut,
    MetricHistoryResponse,
    MonitoringConfigResponse,
    MonitoringOverviewResponse,
    MonitoringServiceOut,
    MonitoringServicesResponse,
)
from app.services.collector import MetricCollector
from app.services.incidents import DECLARED_DEPENDENCY_MAP

router = APIRouter(prefix="/api/v1/monitoring", tags=["Monitoring"])

WHITELISTED_METRICS = frozenset(
    {
        "demo_shop_up",
        "component_health",
        "db_health_latency_ms",
        "http_request_rate",
        "http_error_rate",
        "http_4xx_rate",
        "http_latency_p95_seconds",
        "http_latency_p99_seconds",
        "http_latency_mean_seconds",
        "db_query_latency_p95_seconds",
        "db_query_latency_mean_seconds",
        "db_error_rate",
        "db_pool_utilization_ratio",
        "host_cpu_percent",
        "host_memory_percent",
        "host_memory_available_mb",
        "checkout_rate",
    }
)


def _decode_health_value(val: float | None) -> str:
    if val is None:
        return "unknown"
    if val >= 2.0:
        return "healthy"
    if val >= 1.0:
        return "degraded"
    return "unavailable"


def _build_collector_status(request: Request, now: datetime) -> CollectorStatusOut:
    settings: Settings = request.app.state.settings
    collector: MetricCollector = request.app.state.collector
    st = collector.status
    stale = st.is_stale(now, settings.MONITORING_INTERVAL_SECONDS)
    stale_since: datetime | None = None
    if stale:
        base = st.last_success_at or st.started_at
        if base is not None:
            stale_since = base + timedelta(
                seconds=3.0 * settings.MONITORING_INTERVAL_SECONDS
            )

    return CollectorStatusOut(
        monitoring_enabled=settings.MONITORING_ENABLED,
        running=st.running,
        stale=stale,
        stale_since=stale_since,
        last_attempt_at=st.last_attempt_at,
        last_success_at=st.last_success_at,
        consecutive_failures=st.consecutive_failures,
        last_error=st.last_error,
        last_cycle_duration_ms=st.last_cycle_duration_ms,
    )


def _load_latest_cycle_samples(
    db: Session,
) -> tuple[datetime | None, list[MetricSample]]:
    latest_ts = db.scalar(select(func.max(MetricSample.collected_at)))
    if latest_ts is None:
        return None, []
    rows = list(
        db.scalars(
            select(MetricSample)
            .where(MetricSample.collected_at == latest_ts)
            .order_by(MetricSample.id.asc())
        ).all()
    )
    return latest_ts, rows


def _format_latest_metrics(
    rows: list[MetricSample], *, stale: bool
) -> tuple[
    str,
    DemoShopComponentHealthOut,
    list[LatestMetricValueOut],
]:
    if stale or not rows:
        reason = "stale" if stale else "unavailable"
        metrics_out = [
            LatestMetricValueOut(
                metric_name=r.metric_name,
                labels={str(k): str(v) for k, v in (r.labels or {}).items()},
                value=None,
                reason=reason,
                collected_at=r.collected_at,
            )
            for r in rows
        ]
        return (
            "unknown",
            DemoShopComponentHealthOut(
                product_api="unknown",
                payment_api="unknown",
                database="unknown",
            ),
            metrics_out,
        )

    demo_shop_up_val: float | None = None
    comp_map: dict[str, float | None] = {}
    for row in rows:
        if row.metric_name == "demo_shop_up":
            demo_shop_up_val = row.value
        elif row.metric_name == "component_health":
            comp = (row.labels or {}).get("component")
            if comp:
                comp_map[str(comp)] = row.value

    if demo_shop_up_val == 0.0:
        demo_status = "unavailable"
    elif demo_shop_up_val == 1.0:
        demo_status = _decode_health_value(comp_map.get("overall"))
    else:
        demo_status = "unknown"

    components = DemoShopComponentHealthOut(
        product_api=_decode_health_value(comp_map.get("product_api")),  # type: ignore[arg-type]
        payment_api=_decode_health_value(comp_map.get("payment_api")),  # type: ignore[arg-type]
        database=_decode_health_value(comp_map.get("database")),  # type: ignore[arg-type]
    )

    formatted: list[LatestMetricValueOut] = []
    for row in rows:
        reason: str | None = None
        if row.value is None:
            if demo_shop_up_val in (0.0, None) and row.metric_name in (
                "component_health",
                "db_health_latency_ms",
            ):
                reason = "unavailable"
            elif row.metric_name in (
                "http_error_rate",
                "http_4xx_rate",
                "http_latency_p95_seconds",
                "http_latency_p99_seconds",
                "http_latency_mean_seconds",
                "db_query_latency_p95_seconds",
                "db_query_latency_mean_seconds",
            ):
                reason = "no_recent_traffic" if demo_shop_up_val == 1.0 else "unavailable"
            else:
                reason = "unavailable"

        formatted.append(
            LatestMetricValueOut(
                metric_name=row.metric_name,
                labels={str(k): str(v) for k, v in (row.labels or {}).items()},
                value=row.value,
                reason=reason,  # type: ignore[arg-type]
                collected_at=row.collected_at,
            )
        )

    return demo_status, components, formatted


@router.get("/status", response_model=CollectorStatusOut)
def get_monitoring_status(request: Request) -> CollectorStatusOut:
    now = request.app.state.clock.now()
    return _build_collector_status(request, now)


@router.get("/overview", response_model=MonitoringOverviewResponse)
def get_monitoring_overview(
    request: Request, db: Session = Depends(get_db)
) -> MonitoringOverviewResponse:
    now = request.app.state.clock.now()
    collector_status = _build_collector_status(request, now)
    _, latest_rows = _load_latest_cycle_samples(db)
    demo_status, components, latest_metrics = _format_latest_metrics(
        latest_rows, stale=collector_status.stale
    )

    active_rows = list(
        db.scalars(
            select(Incident).where(Incident.status != IncidentStatus.RESOLVED.value)
        ).all()
    )
    severity_counts = {sev.value: 0 for sev in IncidentSeverity}
    for inc in active_rows:
        if inc.severity in severity_counts:
            severity_counts[inc.severity] += 1

    recent_rows = list(
        db.scalars(
            select(Incident)
            .order_by(desc(Incident.started_at), desc(Incident.id))
            .limit(5)
        ).all()
    )

    return MonitoringOverviewResponse(
        server_time=now,
        collector=collector_status,
        demo_shop_status=demo_status,  # type: ignore[arg-type]
        components=components,
        latest_metrics=latest_metrics,
        active_incidents=ActiveIncidentCountsOut(
            total=len(active_rows),
            by_severity=severity_counts,
        ),
        recent_incidents=[
            IncidentSummaryOut(
                id=inc.id,
                incident_key=inc.incident_key,
                rule_id=inc.rule_id,
                title=inc.title,
                severity=inc.severity,
                status=inc.status,
                affected_service=inc.affected_service,
                affected_component=inc.affected_component,
                started_at=inc.started_at,
                last_observed_at=inc.last_observed_at,
                resolved_at=inc.resolved_at,
                peak_value=inc.peak_value,
            )
            for inc in recent_rows
        ],
    )


@router.get("/services", response_model=MonitoringServicesResponse)
def get_monitoring_services(
    request: Request, db: Session = Depends(get_db)
) -> MonitoringServicesResponse:
    now = request.app.state.clock.now()
    collector_status = _build_collector_status(request, now)
    _, latest_rows = _load_latest_cycle_samples(db)
    demo_status, components, _ = _format_latest_metrics(
        latest_rows, stale=collector_status.stale
    )

    services = [
        MonitoringServiceOut(
            service="product-api",
            status=components.product_api,
            components=["product_api", "database"],
        ),
        MonitoringServiceOut(
            service="payment-api",
            status=components.payment_api,
            components=["payment_api", "database"],
        ),
        MonitoringServiceOut(
            service="demo-shop",
            status=demo_status,  # type: ignore[arg-type]
            components=["product_api", "payment_api", "database"],
        ),
    ]
    return MonitoringServicesResponse(
        demo_shop_status=demo_status,  # type: ignore[arg-type]
        dependency_label=DECLARED_DEPENDENCY_MAP["label"],
        services=services,
        dependencies=[
            DeclaredDependencyOut(**dep)
            for dep in DECLARED_DEPENDENCY_MAP["dependencies"]
        ],
    )


@router.get("/config", response_model=MonitoringConfigResponse)
def get_monitoring_config(request: Request) -> MonitoringConfigResponse:
    s: Settings = request.app.state.settings
    return MonitoringConfigResponse(
        monitoring_enabled=s.MONITORING_ENABLED,
        monitoring_interval_seconds=s.MONITORING_INTERVAL_SECONDS,
        monitoring_request_timeout_seconds=s.MONITORING_REQUEST_TIMEOUT_SECONDS,
        rate_window_seconds=s.RATE_WINDOW_SECONDS,
        rate_min_requests=s.RATE_MIN_REQUESTS,
        metric_retention_hours=s.METRIC_RETENTION_HOURS,
        detection_min_samples=s.DETECTION_MIN_SAMPLES,
        detection_sustain_seconds=s.DETECTION_SUSTAIN_SECONDS,
        detection_unavailable_sustain_seconds=s.DETECTION_UNAVAILABLE_SUSTAIN_SECONDS,
        recovery_confirm_seconds=s.RECOVERY_CONFIRM_SECONDS,
        error_rate_threshold=s.DETECTION_ERROR_RATE_THRESHOLD,
        latency_p95_threshold_seconds=s.DETECTION_LATENCY_P95_THRESHOLD_SECONDS,
        db_latency_threshold_seconds=s.DETECTION_DB_LATENCY_THRESHOLD_SECONDS,
        db_latency_threshold_ms=s.DETECTION_DB_LATENCY_THRESHOLD_SECONDS * 1000.0,
    )


@router.get("/metrics", response_model=LatestMetricsResponse)
def get_latest_metrics(
    request: Request, db: Session = Depends(get_db)
) -> LatestMetricsResponse:
    now = request.app.state.clock.now()
    collector_status = _build_collector_status(request, now)
    latest_ts, latest_rows = _load_latest_cycle_samples(db)
    _, _, metrics = _format_latest_metrics(latest_rows, stale=collector_status.stale)
    return LatestMetricsResponse(
        collected_at=latest_ts,
        stale=collector_status.stale,
        metrics=metrics,
    )


@router.get("/metrics/history", response_model=MetricHistoryResponse)
def get_metric_history(
    request: Request,
    metric: str = Query(..., min_length=1, max_length=128),
    service: str | None = Query(default=None, max_length=64),
    component: str | None = Query(default=None, max_length=64),
    from_time: datetime | None = Query(default=None, alias="from"),
    to_time: datetime | None = Query(default=None, alias="to"),
    max_points: int = Query(default=300, ge=1, le=1000),
    db: Session = Depends(get_db),
) -> MetricHistoryResponse:
    if metric not in WHITELISTED_METRICS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Metric '{metric}' is not in the whitelisted metrics set.",
        )

    now = request.app.state.clock.now()
    resolved_to = to_time or now
    if resolved_to.tzinfo is None:
        resolved_to = resolved_to.replace(tzinfo=timezone.utc)
    resolved_from = from_time or (resolved_to - timedelta(hours=1))
    if resolved_from.tzinfo is None:
        resolved_from = resolved_from.replace(tzinfo=timezone.utc)

    span_seconds = (resolved_to - resolved_from).total_seconds()
    if span_seconds <= 0:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="'from' must be strictly earlier than 'to'.",
        )
    if span_seconds > 24 * 3600:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Time range cannot exceed 24 hours.",
        )

    rows = list(
        db.scalars(
            select(MetricSample)
            .where(
                MetricSample.metric_name == metric,
                MetricSample.collected_at >= resolved_from,
                MetricSample.collected_at <= resolved_to,
            )
            .order_by(MetricSample.collected_at.asc(), MetricSample.id.asc())
        ).all()
    )

    if service is not None:
        rows = [r for r in rows if (r.labels or {}).get("service") == service]
    if component is not None:
        rows = [r for r in rows if (r.labels or {}).get("component") == component]

    settings: Settings = request.app.state.settings
    interval = max(1.0, settings.MONITORING_INTERVAL_SECONDS)

    if len(rows) <= max_points:
        points = [
            MetricHistoryPointOut(timestamp=r.collected_at, value=r.value)
            for r in rows
        ]
        return MetricHistoryResponse(
            metric=metric,
            service=service,
            component=component,
            from_time=resolved_from,
            to_time=resolved_to,
            bucket_seconds=interval,
            points=points,
        )

    bucket_count = max_points
    bucket_seconds = span_seconds / bucket_count
    buckets: list[list[float | None]] = [[] for _ in range(bucket_count)]

    for r in rows:
        offset_s = (r.collected_at - resolved_from).total_seconds()
        idx = int(offset_s // bucket_seconds)
        idx = max(0, min(bucket_count - 1, idx))
        buckets[idx].append(r.value)

    points: list[MetricHistoryPointOut] = []
    for idx, vals in enumerate(buckets):
        bucket_ts = resolved_from + timedelta(seconds=(idx + 0.5) * bucket_seconds)
        non_null = [v for v in vals if v is not None]
        if not vals:
            # Preserve empty bucket only if surrounding samples exist; keeps nulls as gaps.
            avg_val = None
        elif not non_null:
            avg_val = None
        else:
            avg_val = round(sum(non_null) / len(non_null), 6)
        points.append(MetricHistoryPointOut(timestamp=bucket_ts, value=avg_val))

    return MetricHistoryResponse(
        metric=metric,
        service=service,
        component=component,
        from_time=resolved_from,
        to_time=resolved_to,
        bucket_seconds=round(bucket_seconds, 2),
        points=points,
    )
