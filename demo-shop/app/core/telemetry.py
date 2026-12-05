"""Prometheus metrics registry and bounded operational diagnostics buffer."""

from __future__ import annotations

import threading
from collections import deque
from datetime import datetime, timezone
from typing import Any

from prometheus_client import CollectorRegistry, Counter, Histogram, generate_latest


class DemoShopTelemetry:
    """Holds Prometheus collectors and symptom-only operational diagnostics events."""

    def __init__(self, max_events: int = 500) -> None:
        self.registry = CollectorRegistry(auto_describe=True)

        self.http_requests_total = Counter(
            "http_requests_total",
            "Total HTTP requests handled by Demo Shop services.",
            labelnames=["service", "method", "route", "status"],
            registry=self.registry,
        )
        self.http_request_duration_seconds = Histogram(
            "http_request_duration_seconds",
            "HTTP request latency in seconds.",
            labelnames=["service", "route"],
            buckets=(0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 3.5, 5.0, 7.5, 10.0),
            registry=self.registry,
        )
        self.db_query_duration_seconds = Histogram(
            "db_query_duration_seconds",
            "Database query execution duration in seconds.",
            labelnames=["operation"],
            buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 3.5, 5.0, 10.0),
            registry=self.registry,
        )
        self.db_errors_total = Counter(
            "db_errors_total",
            "Total database errors encountered by Demo Shop.",
            registry=self.registry,
        )
        self.checkout_total = Counter(
            "checkout_total",
            "Total checkout attempts grouped by outcome.",
            labelnames=["result"],
            registry=self.registry,
        )

        self._lock = threading.Lock()
        self._events: deque[dict[str, Any]] = deque(maxlen=max_events)

    def record_http_request(
        self,
        *,
        service: str,
        method: str,
        route: str,
        status_code: int,
        duration_seconds: float,
    ) -> None:
        """Record HTTP request count and duration histogram."""
        self.http_requests_total.labels(
            service=service,
            method=method.upper(),
            route=route,
            status=str(status_code),
        ).inc()
        self.http_request_duration_seconds.labels(
            service=service,
            route=route,
        ).observe(max(duration_seconds, 0.0))

    def record_db_duration(self, operation: str, duration_seconds: float) -> None:
        """Record database operation latency."""
        self.db_query_duration_seconds.labels(operation=operation).observe(
            max(duration_seconds, 0.0)
        )

    def record_db_error(
        self,
        *,
        service: str,
        message: str,
        request_id: str | None = None,
        duration_ms: float | None = None,
    ) -> None:
        """Increment db_errors_total and log a symptom-only diagnostic event."""
        self.db_errors_total.inc()
        self.record_event(
            level="ERROR",
            service=service,
            message=message,
            request_id=request_id,
            duration_ms=duration_ms,
        )

    def record_checkout_result(self, result: str) -> None:
        """Increment checkout outcome counter."""
        self.checkout_total.labels(result=result).inc()

    def record_event(
        self,
        *,
        level: str,
        service: str,
        message: str,
        request_id: str | None = None,
        duration_ms: float | None = None,
    ) -> None:
        """Append a bounded symptom-only operational event."""
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": level,
            "service": service,
            "message": message,
            "request_id": request_id,
            "duration_ms": round(duration_ms, 2) if duration_ms is not None else None,
        }
        with self._lock:
            self._events.append(entry)

    def get_events(self, limit: int = 100) -> list[dict[str, Any]]:
        """Return newest diagnostic events first, bounded by limit."""
        bounded = max(1, min(limit, 500))
        with self._lock:
            items = list(self._events)
        items.reverse()
        return items[:bounded]

    def export_metrics(self) -> bytes:
        """Render Prometheus text exposition format."""
        return generate_latest(self.registry)


def classify_service_for_path(path: str) -> str:
    """Map request path to logical service label for telemetry and fault targeting."""
    if path.startswith("/api/v1/products"):
        return "product-api"
    if path.startswith("/api/v1/checkout") or path.startswith("/api/v1/orders"):
        return "payment-api"
    return "platform"
