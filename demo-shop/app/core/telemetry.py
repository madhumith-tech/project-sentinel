"""Prometheus metrics registry and bounded operational diagnostics buffer."""

from __future__ import annotations

import os
import threading
import time
from collections import deque
from datetime import datetime, timezone
from typing import Any

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest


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
        self.http_latency_p95_seconds = Gauge(
            "demo_shop_http_latency_p95_seconds",
            "Rolling 60s p95 HTTP latency in seconds.",
            labelnames=["service"],
            registry=self.registry,
        )
        self.http_latency_p99_seconds = Gauge(
            "demo_shop_http_latency_p99_seconds",
            "Rolling 60s p99 HTTP latency in seconds.",
            labelnames=["service"],
            registry=self.registry,
        )
        self.throughput_rps = Gauge(
            "demo_shop_throughput_rps",
            "Rolling 60s HTTP request throughput in requests per second.",
            labelnames=["service"],
            registry=self.registry,
        )
        self.db_pool_size = Gauge(
            "demo_shop_db_pool_size",
            "Configured Demo Shop SQLAlchemy database pool size.",
            registry=self.registry,
        )
        self.db_pool_checked_out = Gauge(
            "demo_shop_db_pool_checked_out",
            "Currently checked-out Demo Shop SQLAlchemy database connections.",
            registry=self.registry,
        )
        self.db_pool_utilization_ratio = Gauge(
            "demo_shop_db_pool_utilization_ratio",
            "Current Demo Shop SQLAlchemy pool utilization ratio (0.0-1.0).",
            registry=self.registry,
        )
        self.host_cpu_percent = Gauge(
            "demo_shop_host_cpu_percent",
            "Host CPU utilization percentage sampled from /proc/stat when available.",
            registry=self.registry,
        )
        self.host_memory_percent = Gauge(
            "demo_shop_host_memory_percent",
            "Host memory utilization percentage sampled from /proc/meminfo when available.",
            registry=self.registry,
        )
        self.host_memory_available_mb = Gauge(
            "demo_shop_host_memory_available_mb",
            "Host available memory in MB sampled from /proc/meminfo when available.",
            registry=self.registry,
        )

        self._lock = threading.Lock()
        self._events: deque[dict[str, Any]] = deque(maxlen=max_events)
        self._request_window: deque[tuple[float, str, int, float]] = deque(maxlen=4000)
        self._db_window: deque[tuple[float, float]] = deque(maxlen=2000)
        self._engine_ref: Any = None
        self._prev_cpu_sample: tuple[int, int] | None = None

    def attach_engine(self, engine: Any) -> None:
        """Attach SQLAlchemy engine so pool utilization gauges reflect live pool state."""
        with self._lock:
            self._engine_ref = engine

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
        now = time.monotonic()
        with self._lock:
            self._request_window.append((now, service, int(status_code), max(duration_seconds, 0.0)))

    def record_db_duration(self, operation: str, duration_seconds: float) -> None:
        """Record database operation latency."""
        clamped = max(duration_seconds, 0.0)
        self.db_query_duration_seconds.labels(operation=operation).observe(clamped)
        now = time.monotonic()
        with self._lock:
            self._db_window.append((now, clamped))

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

    def _read_linux_cpu_percent(self) -> float | None:
        if not os.path.exists("/proc/stat"):
            return None
        try:
            with open("/proc/stat", "r", encoding="utf-8") as fh:
                first_line = fh.readline().strip()
            parts = first_line.split()
            if len(parts) < 5 or parts[0] != "cpu":
                return None
            values = [int(v) for v in parts[1:9]]
            idle = values[3] + (values[4] if len(values) > 4 else 0)
            total = sum(values)
            prev = self._prev_cpu_sample
            self._prev_cpu_sample = (idle, total)
            if prev is None:
                return None
            idle_delta = idle - prev[0]
            total_delta = total - prev[1]
            if total_delta <= 0:
                return None
            usage = 100.0 * (1.0 - (idle_delta / total_delta))
            return round(max(0.0, min(usage, 100.0)), 2)
        except OSError:
            return None

    def _read_linux_memory(self) -> tuple[float | None, float | None]:
        if not os.path.exists("/proc/meminfo"):
            return None, None
        try:
            mem_total_kb: int | None = None
            mem_available_kb: int | None = None
            with open("/proc/meminfo", "r", encoding="utf-8") as fh:
                for line in fh:
                    if line.startswith("MemTotal:"):
                        mem_total_kb = int(line.split()[1])
                    elif line.startswith("MemAvailable:"):
                        mem_available_kb = int(line.split()[1])
                    if mem_total_kb is not None and mem_available_kb is not None:
                        break
            if not mem_total_kb or mem_available_kb is None:
                return None, None
            used_pct = ((mem_total_kb - mem_available_kb) / mem_total_kb) * 100.0
            avail_mb = mem_available_kb / 1024.0
            return round(max(0.0, min(used_pct, 100.0)), 2), round(max(0.0, avail_mb), 2)
        except (OSError, ValueError):
            return None, None

    @staticmethod
    def _percentile(sorted_values: list[float], pct: float) -> float | None:
        if not sorted_values:
            return None
        if len(sorted_values) == 1:
            return sorted_values[0]
        idx = (len(sorted_values) - 1) * pct
        low = int(idx)
        high = min(low + 1, len(sorted_values) - 1)
        frac = idx - low
        return sorted_values[low] * (1.0 - frac) + sorted_values[high] * frac

    def get_pool_snapshot(self) -> dict[str, Any]:
        """Inspect real SQLAlchemy engine pool utilization if attached."""
        engine = self._engine_ref
        if engine is None:
            return {
                "size": None,
                "checked_out": None,
                "overflow": None,
                "utilization_ratio": None,
            }
        pool = getattr(engine, "pool", None)
        if pool is None or not hasattr(pool, "size") or not hasattr(pool, "checkedout"):
            return {
                "size": None,
                "checked_out": None,
                "overflow": None,
                "utilization_ratio": None,
            }
        try:
            size = int(pool.size())
            checked_out = int(pool.checkedout())
            overflow = int(pool.overflow()) if hasattr(pool, "overflow") else 0
            capacity = max(1, size + max(0, overflow))
            util = min(1.0, checked_out / max(1, size))
            return {
                "size": size,
                "checked_out": checked_out,
                "overflow": overflow,
                "capacity": capacity,
                "utilization_ratio": round(util, 4),
            }
        except Exception:
            return {
                "size": None,
                "checked_out": None,
                "overflow": None,
                "utilization_ratio": None,
            }

    def get_live_telemetry(self, *, window_seconds: int = 60) -> dict[str, Any]:
        """Compute rolling real HTTP, DB, and host telemetry metrics."""
        cutoff = time.monotonic() - float(window_seconds)
        with self._lock:
            while self._request_window and self._request_window[0][0] < cutoff:
                self._request_window.popleft()
            while self._db_window and self._db_window[0][0] < cutoff:
                self._db_window.popleft()
            reqs = list(self._request_window)
            dbs = [item[1] for item in self._db_window]

        by_service: dict[str, list[tuple[int, float]]] = {
            "product-api": [],
            "payment-api": [],
            "platform": [],
        }
        all_durations: list[float] = []
        total_4xx = 0
        total_5xx = 0
        for _, svc, code, dur in reqs:
            by_service.setdefault(svc, []).append((code, dur))
            all_durations.append(dur)
            if 400 <= code < 500:
                total_4xx += 1
            elif code >= 500:
                total_5xx += 1

        services_summary: dict[str, dict[str, Any]] = {}
        for svc, items in by_service.items():
            durs = sorted(item[1] for item in items)
            count = len(items)
            c_4xx = sum(1 for code, _ in items if 400 <= code < 500)
            c_5xx = sum(1 for code, _ in items if code >= 500)
            p95 = self._percentile(durs, 0.95)
            p99 = self._percentile(durs, 0.99)
            rps = round(count / float(window_seconds), 4)
            self.throughput_rps.labels(service=svc).set(rps)
            if p95 is not None:
                self.http_latency_p95_seconds.labels(service=svc).set(round(p95, 6))
            if p99 is not None:
                self.http_latency_p99_seconds.labels(service=svc).set(round(p99, 6))
            services_summary[svc] = {
                "requests": count,
                "rps": rps,
                "error_4xx_rate": round(c_4xx / count, 4) if count else 0.0,
                "error_5xx_rate": round(c_5xx / count, 4) if count else 0.0,
                "avg_latency_ms": round((sum(durs) / count) * 1000.0, 2) if count else 0.0,
                "p95_latency_ms": round(p95 * 1000.0, 2) if p95 is not None else 0.0,
                "p99_latency_ms": round(p99 * 1000.0, 2) if p99 is not None else 0.0,
            }

        sorted_all = sorted(all_durations)
        total_reqs = len(reqs)
        sorted_dbs = sorted(dbs)
        pool = self.get_pool_snapshot()
        if pool["size"] is not None:
            self.db_pool_size.set(pool["size"])
            self.db_pool_checked_out.set(pool["checked_out"])
            self.db_pool_utilization_ratio.set(pool["utilization_ratio"])

        with self._lock:
            cpu_pct = self._read_linux_cpu_percent()
            mem_pct, mem_avail_mb = self._read_linux_memory()
        if cpu_pct is not None:
            self.host_cpu_percent.set(cpu_pct)
        if mem_pct is not None:
            self.host_memory_percent.set(mem_pct)
        if mem_avail_mb is not None:
            self.host_memory_available_mb.set(mem_avail_mb)

        overall_p95 = self._percentile(sorted_all, 0.95)
        overall_p99 = self._percentile(sorted_all, 0.99)
        return {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "window_seconds": window_seconds,
            "total_requests": total_reqs,
            "throughput_rps": round(total_reqs / float(window_seconds), 4),
            "error_4xx_rate": round(total_4xx / total_reqs, 4) if total_reqs else 0.0,
            "error_5xx_rate": round(total_5xx / total_reqs, 4) if total_reqs else 0.0,
            "avg_latency_ms": round((sum(sorted_all) / total_reqs) * 1000.0, 2) if total_reqs else 0.0,
            "p95_latency_ms": round(overall_p95 * 1000.0, 2) if overall_p95 is not None else 0.0,
            "p99_latency_ms": round(overall_p99 * 1000.0, 2) if overall_p99 is not None else 0.0,
            "db_avg_latency_ms": round((sum(sorted_dbs) / len(sorted_dbs)) * 1000.0, 2)
            if sorted_dbs
            else 0.0,
            "db_max_latency_ms": round(max(sorted_dbs) * 1000.0, 2) if sorted_dbs else 0.0,
            "db_pool": pool,
            "host": {
                "cpu_percent": cpu_pct,
                "memory_percent": mem_pct,
                "memory_available_mb": mem_avail_mb,
                "source": "/proc" if (mem_pct is not None or cpu_pct is not None) else "unavailable",
            },
            "services": services_summary,
        }

    def export_metrics(self) -> bytes:
        """Refresh gauges from real state and render Prometheus text exposition format."""
        self.get_live_telemetry(window_seconds=60)
        return generate_latest(self.registry)


def classify_service_for_path(path: str) -> str:
    """Map request path to logical service label for telemetry and fault targeting."""
    if path.startswith("/api/v1/products") or path.startswith("/api/v1/inventory"):
        return "product-api"
    if path.startswith("/api/v1/checkout") or path.startswith("/api/v1/orders"):
        return "payment-api"
    return "platform"
