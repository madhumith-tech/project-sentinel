"""Async Demo Shop metric collector, Prometheus parser, rate window, and retention."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable

import httpx
from prometheus_client.parser import text_string_to_metric_families
from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.models.metric_sample import MetricSample
from app.services.clock import Clock, SystemClock

logger = logging.getLogger(__name__)

WHITELISTED_LABEL_KEYS = frozenset({"service", "component", "result"})
MONITORED_SERVICES = ("product-api", "payment-api")
COMPONENT_HEALTH_ENCODING = {"ok": 2.0, "degraded": 1.0, "unavailable": 0.0}


@dataclass
class HistogramCumulative:
    """Cumulative histogram state for one aggregated scope."""

    buckets: dict[str, float] = field(default_factory=dict)
    count: float = 0.0
    sum_val: float = 0.0


@dataclass
class MetricsSnapshot:
    """Cumulative Prometheus snapshot captured at one point in time."""

    collected_at: datetime
    http_requests_by_series: dict[tuple[str, str, str, str], float]
    http_total_by_service: dict[str, float]
    http_4xx_by_service: dict[str, float]
    http_5xx_by_service: dict[str, float]
    http_hist_by_service: dict[str, HistogramCumulative]
    db_hist: HistogramCumulative
    db_errors_total: float
    checkout_by_result: dict[str, float]
    gauges: dict[str, float] = field(default_factory=dict)
    gauge_by_service: dict[tuple[str, str], float] = field(default_factory=dict)


@dataclass
class HealthSnapshot:
    """Parsed summary from Demo Shop /api/v1/health."""

    reachable: bool
    http_status: int | None = None
    overall_status: str | None = None
    component_statuses: dict[str, str] = field(default_factory=dict)
    db_latency_ms: float | None = None
    raw_payload: dict[str, Any] | None = None


@dataclass
class CollectorStatus:
    """Live runtime health of the Sentinel background collector."""

    running: bool = False
    started_at: datetime | None = None
    last_attempt_at: datetime | None = None
    last_success_at: datetime | None = None
    consecutive_failures: int = 0
    last_error: str | None = None
    last_cycle_duration_ms: float | None = None

    def is_stale(self, now: datetime, interval_seconds: float) -> bool:
        stale_threshold = 3.0 * interval_seconds
        if self.last_success_at is not None:
            return (now - self.last_success_at).total_seconds() > stale_threshold
        if self.started_at is not None:
            return (now - self.started_at).total_seconds() >= stale_threshold
        return False


def parse_prometheus_metrics(
    metrics_text: str, collected_at: datetime
) -> MetricsSnapshot:
    """Parse Prometheus text exposition using official prometheus_client parser."""
    http_by_series: dict[tuple[str, str, str, str], float] = {}
    http_total_by_service: dict[str, float] = defaultdict(float)
    http_4xx_by_service: dict[str, float] = defaultdict(float)
    http_5xx_by_service: dict[str, float] = defaultdict(float)
    http_hist_by_service: dict[str, HistogramCumulative] = defaultdict(
        HistogramCumulative
    )
    db_hist = HistogramCumulative()
    db_errors_total = 0.0
    checkout_by_result: dict[str, float] = defaultdict(float)
    gauges: dict[str, float] = {}
    gauge_by_service: dict[tuple[str, str], float] = {}

    for family in text_string_to_metric_families(metrics_text):
        for sample in family.samples:
            sample_name = sample.name
            if sample_name.endswith("_created"):
                continue

            labels = sample.labels
            val = float(sample.value)

            if sample_name == "http_requests_total":
                service = labels.get("service", "")
                if service == "platform" or not service:
                    continue
                method = labels.get("method", "")
                route = labels.get("route", "")
                status = labels.get("status", "")
                http_by_series[(service, method, route, status)] = val
                http_total_by_service[service] += val
                if status.startswith("4"):
                    http_4xx_by_service[service] += val
                elif status.startswith("5"):
                    http_5xx_by_service[service] += val

            elif sample_name.startswith("http_request_duration_seconds_"):
                service = labels.get("service", "")
                if service == "platform" or not service:
                    continue
                hist = http_hist_by_service[service]
                if sample_name == "http_request_duration_seconds_bucket":
                    le = labels.get("le", "")
                    if le:
                        hist.buckets[le] = hist.buckets.get(le, 0.0) + val
                elif sample_name == "http_request_duration_seconds_count":
                    hist.count += val
                elif sample_name == "http_request_duration_seconds_sum":
                    hist.sum_val += val

            elif sample_name.startswith("db_query_duration_seconds_"):
                if sample_name == "db_query_duration_seconds_bucket":
                    le = labels.get("le", "")
                    if le:
                        db_hist.buckets[le] = db_hist.buckets.get(le, 0.0) + val
                elif sample_name == "db_query_duration_seconds_count":
                    db_hist.count += val
                elif sample_name == "db_query_duration_seconds_sum":
                    db_hist.sum_val += val

            elif sample_name == "db_errors_total":
                db_errors_total += val

            elif sample_name == "checkout_total":
                result = labels.get("result", "")
                if result:
                    checkout_by_result[result] += val

            elif sample_name in (
                "demo_shop_db_pool_utilization_ratio",
                "demo_shop_host_cpu_percent",
                "demo_shop_host_memory_percent",
                "demo_shop_host_memory_available_mb",
            ):
                gauges[sample_name] = val

            elif sample_name == "demo_shop_http_latency_p99_seconds":
                service = labels.get("service", "")
                if service and service != "platform":
                    gauge_by_service[("http_latency_p99_seconds", service)] = val

    return MetricsSnapshot(
        collected_at=collected_at,
        http_requests_by_series=http_by_series,
        http_total_by_service=dict(http_total_by_service),
        http_4xx_by_service=dict(http_4xx_by_service),
        http_5xx_by_service=dict(http_5xx_by_service),
        http_hist_by_service=dict(http_hist_by_service),
        db_hist=db_hist,
        db_errors_total=db_errors_total,
        checkout_by_result=dict(checkout_by_result),
        gauges=gauges,
        gauge_by_service=gauge_by_service,
    )


def _detect_counter_reset(
    previous: MetricsSnapshot, current: MetricsSnapshot
) -> bool:
    """Return True if any cumulative counter or histogram count decreased."""
    for key, prev_val in previous.http_requests_by_series.items():
        if current.http_requests_by_series.get(key, 0.0) < prev_val:
            return True

    for svc, prev_hist in previous.http_hist_by_service.items():
        cur_hist = current.http_hist_by_service.get(svc)
        if cur_hist is None:
            if prev_hist.count > 0:
                return True
            continue
        if cur_hist.count < prev_hist.count or cur_hist.sum_val < prev_hist.sum_val:
            return True

    if (
        current.db_hist.count < previous.db_hist.count
        or current.db_hist.sum_val < previous.db_hist.sum_val
    ):
        return True

    if current.db_errors_total < previous.db_errors_total:
        return True

    for res, prev_val in previous.checkout_by_result.items():
        if current.checkout_by_result.get(res, 0.0) < prev_val:
            return True

    return False


def compute_histogram_quantile(
    oldest_buckets: dict[str, float],
    newest_buckets: dict[str, float],
    quantile: float = 0.95,
) -> float | None:
    """Compute linear-interpolated quantile over bucket deltas (precision bounded by buckets).

    Samples falling above the highest finite bound (+Inf bucket) are clamped to the
    highest finite bound.
    """
    all_keys = set(oldest_buckets.keys()) | set(newest_buckets.keys())
    finite_bounds: list[tuple[float, str]] = []
    for key in all_keys:
        if key == "+Inf":
            continue
        try:
            finite_bounds.append((float(key), key))
        except ValueError:
            continue
    finite_bounds.sort(key=lambda item: item[0])

    if not finite_bounds:
        return None

    total_delta = newest_buckets.get("+Inf", 0.0) - oldest_buckets.get("+Inf", 0.0)
    if total_delta <= 0:
        # Fallback to highest finite bucket if +Inf was omitted in synthetic tests
        last_key = finite_bounds[-1][1]
        total_delta = newest_buckets.get(last_key, 0.0) - oldest_buckets.get(
            last_key, 0.0
        )
    if total_delta <= 0:
        return None

    target_rank = quantile * total_delta
    prev_bound = 0.0
    prev_cum = 0.0

    for bound, key in finite_bounds:
        cum_delta = max(0.0, newest_buckets.get(key, 0.0) - oldest_buckets.get(key, 0.0))
        if cum_delta >= target_rank:
            bucket_delta = cum_delta - prev_cum
            if bucket_delta <= 0:
                return round(bound, 6)
            fraction = (target_rank - prev_cum) / bucket_delta
            fraction = max(0.0, min(1.0, fraction))
            return round(prev_bound + fraction * (bound - prev_bound), 6)
        prev_bound = bound
        prev_cum = cum_delta

    # Clamp +Inf observations to highest finite bound.
    return round(finite_bounds[-1][0], 6)


def parse_health_response(response: httpx.Response) -> HealthSnapshot:
    """Parse /api/v1/health response (200 or valid 503 JSON)."""
    if response.status_code not in (200, 503):
        raise ValueError(f"Unexpected health status code: {response.status_code}")

    payload = response.json()
    if not isinstance(payload, dict) or "components" not in payload:
        raise ValueError("Malformed health JSON payload.")

    overall = str(payload.get("status", "")).lower()
    if overall not in COMPONENT_HEALTH_ENCODING:
        raise ValueError(f"Invalid overall health status: {overall!r}")

    components = payload.get("components") or {}
    if not isinstance(components, dict):
        raise ValueError("Malformed components object in health payload.")

    component_statuses: dict[str, str] = {"overall": overall}
    db_latency_ms: float | None = None

    for comp_name in ("product_api", "payment_api", "database"):
        comp_obj = components.get(comp_name)
        if isinstance(comp_obj, dict):
            comp_status = str(comp_obj.get("status", "")).lower()
            if comp_status in COMPONENT_HEALTH_ENCODING:
                component_statuses[comp_name] = comp_status
            if comp_name == "database" and comp_obj.get("latency_ms") is not None:
                db_latency_ms = float(comp_obj["latency_ms"])

    return HealthSnapshot(
        reachable=True,
        http_status=response.status_code,
        overall_status=overall,
        component_statuses=component_statuses,
        db_latency_ms=db_latency_ms,
        raw_payload=payload,
    )


def _sanitise_labels(labels: dict[str, str]) -> dict[str, str]:
    return {k: str(v) for k, v in labels.items() if k in WHITELISTED_LABEL_KEYS}


def _sanitise_error(exc: Exception) -> str:
    if isinstance(exc, httpx.TimeoutException):
        return "Request to Demo Shop timed out"
    if isinstance(exc, httpx.ConnectError):
        return "Unable to connect to Demo Shop"
    if isinstance(exc, httpx.HTTPError):
        return f"HTTP client error ({type(exc).__name__})"
    return f"{type(exc).__name__}: {str(exc)[:180]}"


def cleanup_expired_metric_samples(
    session_factory: sessionmaker[Session],
    *,
    retention_hours: float,
    now: datetime,
    batch_size: int = 5000,
) -> int:
    """Delete expired rows from metric_samples in bounded batches."""
    cutoff = now - timedelta(hours=retention_hours)
    total_deleted = 0
    while True:
        with session_factory() as session:
            ids = session.scalars(
                select(MetricSample.id)
                .where(MetricSample.collected_at < cutoff)
                .limit(batch_size)
            ).all()
            if not ids:
                break
            session.execute(delete(MetricSample).where(MetricSample.id.in_(ids)))
            session.commit()
            total_deleted += len(ids)
            if len(ids) < batch_size:
                break
    return total_deleted


class MetricCollector:
    """Async collector polling Demo Shop /metrics and /api/v1/health into metric_samples."""

    def __init__(
        self,
        *,
        settings: Settings,
        session_factory: sessionmaker[Session],
        clock: Clock | None = None,
        http_client: httpx.AsyncClient | None = None,
        on_cycle_complete: Callable[[datetime, HealthSnapshot | None], None] | None = None,
    ) -> None:
        self._settings = settings
        self._session_factory = session_factory
        self._clock: Clock = clock or SystemClock()
        self._external_client = http_client
        self._on_cycle_complete = on_cycle_complete
        self._snapshots: deque[MetricsSnapshot] = deque(maxlen=512)
        self._status = CollectorStatus()
        self._cycle_lock = asyncio.Lock()
        self._collector_task: asyncio.Task[None] | None = None
        self._cleanup_task: asyncio.Task[None] | None = None
        self._latest_health: HealthSnapshot | None = None

    @property
    def status(self) -> CollectorStatus:
        return self._status

    @property
    def latest_health(self) -> HealthSnapshot | None:
        return self._latest_health

    def reset_window(self) -> None:
        """Clear in-memory cumulative snapshots (used on counter resets or tests)."""
        self._snapshots.clear()

    async def _fetch_endpoints(
        self, client: httpx.AsyncClient
    ) -> tuple[HealthSnapshot | Exception, str | Exception]:
        timeout = self._settings.MONITORING_REQUEST_TIMEOUT_SECONDS
        overall_timeout = min(
            timeout * 1.5 + 0.5,
            max(timeout + 0.2, self._settings.MONITORING_INTERVAL_SECONDS * 0.9),
        )

        async def _get_health() -> HealthSnapshot:
            resp = await client.get(
                f"{self._settings.DEMO_SHOP_BASE_URL}/api/v1/health",
                timeout=timeout,
            )
            return parse_health_response(resp)

        async def _get_metrics() -> str:
            resp = await client.get(
                f"{self._settings.DEMO_SHOP_BASE_URL}/metrics",
                timeout=timeout,
            )
            if resp.status_code != 200:
                raise ValueError(f"Unexpected /metrics status {resp.status_code}")
            return resp.text

        results = await asyncio.wait_for(
            asyncio.gather(_get_health(), _get_metrics(), return_exceptions=True),
            timeout=overall_timeout,
        )
        return results[0], results[1]  # type: ignore[return-value]

    def _derive_samples(
        self,
        collected_at: datetime,
        health: HealthSnapshot | None,
        metrics_snapshot: MetricsSnapshot | None,
    ) -> list[MetricSample]:
        samples: list[MetricSample] = []

        def _add(
            name: str,
            value: float | None,
            source: str,
            labels: dict[str, str] | None = None,
        ) -> None:
            samples.append(
                MetricSample(
                    collected_at=collected_at,
                    metric_name=name,
                    labels=_sanitise_labels(labels or {}),
                    value=value,
                    source=source,
                )
            )

        # 1. Health-derived series
        if health is None or not health.reachable:
            _add("demo_shop_up", 0.0, "demo_shop_health")
            for comp in ("product_api", "payment_api", "database", "overall"):
                _add("component_health", None, "demo_shop_health", {"component": comp})
            _add("db_health_latency_ms", None, "demo_shop_health")
        else:
            _add("demo_shop_up", 1.0, "demo_shop_health")
            for comp in ("product_api", "payment_api", "database", "overall"):
                comp_status = health.component_statuses.get(comp)
                encoded = (
                    COMPONENT_HEALTH_ENCODING[comp_status]
                    if comp_status in COMPONENT_HEALTH_ENCODING
                    else None
                )
                _add(
                    "component_health",
                    encoded,
                    "demo_shop_health",
                    {"component": comp},
                )
            _add("db_health_latency_ms", health.db_latency_ms, "demo_shop_health")

        # 2. Prometheus counter/histogram rate-window series
        counter_reset = False
        if metrics_snapshot is not None:
            if self._snapshots and _detect_counter_reset(
                self._snapshots[-1], metrics_snapshot
            ):
                logger.warning(
                    "Detected counter reset in Demo Shop metrics; discarding older window snapshots"
                )
                self._snapshots.clear()
                counter_reset = True

            self._snapshots.append(metrics_snapshot)
            cutoff = collected_at - timedelta(seconds=self._settings.RATE_WINDOW_SECONDS)
            while self._snapshots and self._snapshots[0].collected_at < cutoff:
                self._snapshots.popleft()

        can_derive_rates = (
            metrics_snapshot is not None
            and not counter_reset
            and len(self._snapshots) >= 2
            and (self._snapshots[-1].collected_at - self._snapshots[0].collected_at).total_seconds()
            > 0
        )

        if not can_derive_rates:
            for svc in MONITORED_SERVICES:
                _add("http_request_rate", None, "demo_shop_metrics", {"service": svc})
                _add("http_error_rate", None, "demo_shop_metrics", {"service": svc})
                _add(
                    "http_latency_p95_seconds",
                    None,
                    "demo_shop_metrics",
                    {"service": svc},
                )
                _add(
                    "http_latency_mean_seconds",
                    None,
                    "demo_shop_metrics",
                    {"service": svc},
                )
            _add("db_query_latency_p95_seconds", None, "demo_shop_metrics")
            _add("db_query_latency_mean_seconds", None, "demo_shop_metrics")
            _add("db_error_rate", None, "demo_shop_metrics")
            return samples

        oldest = self._snapshots[0]
        newest = self._snapshots[-1]
        elapsed = (newest.collected_at - oldest.collected_at).total_seconds()
        min_reqs = self._settings.RATE_MIN_REQUESTS

        for svc in MONITORED_SERVICES:
            req_delta = max(
                0.0,
                newest.http_total_by_service.get(svc, 0.0)
                - oldest.http_total_by_service.get(svc, 0.0),
            )
            err_delta = max(
                0.0,
                newest.http_5xx_by_service.get(svc, 0.0)
                - oldest.http_5xx_by_service.get(svc, 0.0),
            )
            _add(
                "http_request_rate",
                round(req_delta / elapsed, 6),
                "demo_shop_metrics",
                {"service": svc},
            )

            if req_delta < min_reqs:
                _add("http_error_rate", None, "demo_shop_metrics", {"service": svc})
                _add(
                    "http_latency_p95_seconds",
                    None,
                    "demo_shop_metrics",
                    {"service": svc},
                )
                _add(
                    "http_latency_mean_seconds",
                    None,
                    "demo_shop_metrics",
                    {"service": svc},
                )
            else:
                _add(
                    "http_error_rate",
                    round(err_delta / req_delta, 6),
                    "demo_shop_metrics",
                    {"service": svc},
                )
                old_hist = oldest.http_hist_by_service.get(svc, HistogramCumulative())
                new_hist = newest.http_hist_by_service.get(svc, HistogramCumulative())
                count_delta = max(0.0, new_hist.count - old_hist.count)
                sum_delta = max(0.0, new_hist.sum_val - old_hist.sum_val)
                if count_delta < min_reqs:
                    _add(
                        "http_latency_p95_seconds",
                        None,
                        "demo_shop_metrics",
                        {"service": svc},
                    )
                    _add(
                        "http_latency_mean_seconds",
                        None,
                        "demo_shop_metrics",
                        {"service": svc},
                    )
                else:
                    p95 = compute_histogram_quantile(
                        old_hist.buckets, new_hist.buckets, 0.95
                    )
                    mean = round(sum_delta / count_delta, 6)
                    _add(
                        "http_latency_p95_seconds",
                        p95,
                        "demo_shop_metrics",
                        {"service": svc},
                    )
                    _add(
                        "http_latency_mean_seconds",
                        mean,
                        "demo_shop_metrics",
                        {"service": svc},
                    )

        db_count_delta = max(0.0, newest.db_hist.count - oldest.db_hist.count)
        db_sum_delta = max(0.0, newest.db_hist.sum_val - oldest.db_hist.sum_val)
        db_err_delta = max(0.0, newest.db_errors_total - oldest.db_errors_total)

        _add("db_error_rate", round(db_err_delta / elapsed, 6), "demo_shop_metrics")
        if db_count_delta < min_reqs:
            _add("db_query_latency_p95_seconds", None, "demo_shop_metrics")
            _add("db_query_latency_mean_seconds", None, "demo_shop_metrics")
        else:
            db_p95 = compute_histogram_quantile(
                oldest.db_hist.buckets, newest.db_hist.buckets, 0.95
            )
            db_mean = round(db_sum_delta / db_count_delta, 6)
            _add("db_query_latency_p95_seconds", db_p95, "demo_shop_metrics")
            _add("db_query_latency_mean_seconds", db_mean, "demo_shop_metrics")

        if metrics_snapshot is not None:
            gauge_map = {
                "demo_shop_db_pool_utilization_ratio": "db_pool_utilization_ratio",
                "demo_shop_host_cpu_percent": "host_cpu_percent",
                "demo_shop_host_memory_percent": "host_memory_percent",
                "demo_shop_host_memory_available_mb": "host_memory_available_mb",
            }
            for src_gauge, dest_metric in gauge_map.items():
                if src_gauge in metrics_snapshot.gauges:
                    _add(dest_metric, metrics_snapshot.gauges[src_gauge], "demo_shop_metrics")
            for (dest_metric, svc), gauge_val in metrics_snapshot.gauge_by_service.items():
                _add(dest_metric, gauge_val, "demo_shop_metrics", {"service": svc})

        all_checkout_results = set(newest.checkout_by_result.keys()) | set(
            oldest.checkout_by_result.keys()
        )
        for svc in MONITORED_SERVICES:
            req_delta = max(
                0.0,
                newest.http_total_by_service.get(svc, 0.0)
                - oldest.http_total_by_service.get(svc, 0.0),
            )
            err_4xx_delta = max(
                0.0,
                newest.http_4xx_by_service.get(svc, 0.0)
                - oldest.http_4xx_by_service.get(svc, 0.0),
            )
            if req_delta >= min_reqs:
                _add(
                    "http_4xx_rate",
                    round(err_4xx_delta / req_delta, 6),
                    "demo_shop_metrics",
                    {"service": svc},
                )
        for result_name in sorted(all_checkout_results):
            delta = max(
                0.0,
                newest.checkout_by_result.get(result_name, 0.0)
                - oldest.checkout_by_result.get(result_name, 0.0),
            )
            _add(
                "checkout_rate",
                round(delta / elapsed, 6),
                "demo_shop_metrics",
                {"result": result_name},
            )

        return samples

    def _persist_and_evaluate(
        self,
        collected_at: datetime,
        samples: list[MetricSample],
        health: HealthSnapshot | None,
    ) -> None:
        with self._session_factory() as session:
            session.add_all(samples)
            session.commit()

        if self._on_cycle_complete is not None:
            self._on_cycle_complete(collected_at, health)

    async def run_once(self) -> None:
        """Execute one non-overlapping collection + storage + detection cycle."""
        if self._cycle_lock.locked():
            logger.warning("Previous monitoring cycle still running; skipping tick")
            return

        async with self._cycle_lock:
            cycle_start = time.perf_counter()
            collected_at = self._clock.now()
            self._status.last_attempt_at = collected_at

            health_snapshot: HealthSnapshot | None = None
            metrics_snapshot: MetricsSnapshot | None = None
            errors: list[str] = []

            try:
                if self._external_client is not None:
                    health_res, metrics_res = await self._fetch_endpoints(
                        self._external_client
                    )
                else:
                    async with httpx.AsyncClient(trust_env=False) as owned_client:
                        health_res, metrics_res = await self._fetch_endpoints(
                            owned_client
                        )

                if isinstance(health_res, Exception):
                    errors.append(f"/health: {_sanitise_error(health_res)}")
                else:
                    health_snapshot = health_res

                if isinstance(metrics_res, Exception):
                    errors.append(f"/metrics: {_sanitise_error(metrics_res)}")
                else:
                    try:
                        metrics_snapshot = parse_prometheus_metrics(
                            metrics_res, collected_at
                        )
                    except Exception as exc:
                        errors.append(f"/metrics parse: {_sanitise_error(exc)}")

            except Exception as exc:
                errors.append(_sanitise_error(exc))

            self._latest_health = health_snapshot
            samples = self._derive_samples(
                collected_at, health_snapshot, metrics_snapshot
            )

            try:
                await asyncio.to_thread(
                    self._persist_and_evaluate,
                    collected_at,
                    samples,
                    health_snapshot,
                )
            except Exception as exc:
                errors.append(f"storage/detection: {_sanitise_error(exc)}")
                logger.exception(
                    "Failed during metric persistence or rule evaluation: %s",
                    type(exc).__name__,
                )

            duration_ms = round((time.perf_counter() - cycle_start) * 1000.0, 2)
            self._status.last_cycle_duration_ms = duration_ms

            if errors:
                self._status.consecutive_failures += 1
                self._status.last_error = "; ".join(errors)
                logger.warning(
                    "Monitoring cycle completed with errors (%d consecutive): %s",
                    self._status.consecutive_failures,
                    self._status.last_error,
                )
            else:
                self._status.consecutive_failures = 0
                self._status.last_error = None
                self._status.last_success_at = collected_at

    async def start(self) -> None:
        """Start periodic collection and retention cleanup background tasks."""
        if not self._settings.MONITORING_ENABLED:
            logger.info("Monitoring disabled via MONITORING_ENABLED=false")
            return
        if self._collector_task is not None and not self._collector_task.done():
            return

        self._status.running = True
        self._status.started_at = self._clock.now()

        async def _collector_loop() -> None:
            while True:
                tick_started = time.monotonic()
                await self.run_once()
                elapsed = time.monotonic() - tick_started
                sleep_for = self._settings.MONITORING_INTERVAL_SECONDS - elapsed
                if sleep_for > 0:
                    await asyncio.sleep(sleep_for)
                else:
                    logger.warning(
                        "Monitoring cycle duration (%.2fs) exceeded interval (%.2fs); starting next cycle immediately",
                        elapsed,
                        self._settings.MONITORING_INTERVAL_SECONDS,
                    )

        async def _cleanup_loop() -> None:
            while True:
                await asyncio.sleep(self._settings.METRIC_CLEANUP_INTERVAL_SECONDS)
                try:
                    deleted = await asyncio.to_thread(
                        cleanup_expired_metric_samples,
                        self._session_factory,
                        retention_hours=self._settings.METRIC_RETENTION_HOURS,
                        now=self._clock.now(),
                    )
                    if deleted > 0:
                        logger.info("Retention cleanup deleted %d expired metric samples", deleted)
                except Exception as exc:
                    logger.warning("Metric retention cleanup failed: %s", type(exc).__name__)

        self._collector_task = asyncio.create_task(
            _collector_loop(), name="sentinel-metric-collector"
        )
        self._cleanup_task = asyncio.create_task(
            _cleanup_loop(), name="sentinel-metric-cleanup"
        )

    async def stop(self) -> None:
        """Cancel and await background collector and cleanup tasks cleanly."""
        self._status.running = False
        for task in (self._collector_task, self._cleanup_task):
            if task is None:
                continue
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self._collector_task = None
        self._cleanup_task = None
