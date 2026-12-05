"""Tests for Prometheus parsing, rate derivation, quantiles, collector resilience, and retention."""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.database import create_db_engine, create_session_factory
from app.models.incident import Incident, IncidentSeverity, IncidentStatus
from app.models.metric_sample import MetricSample
from app.services.collector import (
    MetricCollector,
    cleanup_expired_metric_samples,
    compute_histogram_quantile,
    parse_prometheus_metrics,
)
from tests.conftest import FakeClock

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


def _build_prom_text(
    *,
    prod_200: int = 0,
    prod_404: int = 0,
    prod_500: int = 0,
    pay_201: int = 0,
    pay_402: int = 0,
    pay_500: int = 0,
    platform_500: int = 0,
    db_err: int = 0,
    hist_le_01: int = 0,
    hist_le_05: int = 0,
    hist_le_20: int = 0,
    hist_inf: int = 0,
    hist_sum: float = 0.0,
    db_le_01: int = 0,
    db_le_10: int = 0,
    db_inf: int = 0,
    db_sum: float = 0.0,
) -> str:
    lines = [
        "# HELP http_requests_total Total HTTP requests.",
        "# TYPE http_requests_total counter",
        f'http_requests_total{{method="GET",route="/api/v1/products",service="product-api",status="200"}} {prod_200}',
        f'http_requests_total{{method="GET",route="/api/v1/products/{{id}}",service="product-api",status="404"}} {prod_404}',
        f'http_requests_total{{method="GET",route="/api/v1/products",service="product-api",status="500"}} {prod_500}',
        f'http_requests_total{{method="POST",route="/api/v1/checkout",service="payment-api",status="201"}} {pay_201}',
        f'http_requests_total{{method="POST",route="/api/v1/checkout",service="payment-api",status="402"}} {pay_402}',
        f'http_requests_total{{method="POST",route="/api/v1/checkout",service="payment-api",status="500"}} {pay_500}',
        f'http_requests_total{{method="GET",route="/api/v1/health",service="platform",status="500"}} {platform_500}',
        "# HELP http_request_duration_seconds HTTP latency.",
        "# TYPE http_request_duration_seconds histogram",
        f'http_request_duration_seconds_bucket{{le="0.1",route="/api/v1/products",service="product-api"}} {hist_le_01}',
        f'http_request_duration_seconds_bucket{{le="0.5",route="/api/v1/products",service="product-api"}} {hist_le_05}',
        f'http_request_duration_seconds_bucket{{le="2.0",route="/api/v1/products",service="product-api"}} {hist_le_20}',
        f'http_request_duration_seconds_bucket{{le="+Inf",route="/api/v1/products",service="product-api"}} {hist_inf}',
        f'http_request_duration_seconds_count{{route="/api/v1/products",service="product-api"}} {hist_inf}',
        f'http_request_duration_seconds_sum{{route="/api/v1/products",service="product-api"}} {hist_sum}',
        "# HELP db_query_duration_seconds DB latency.",
        "# TYPE db_query_duration_seconds histogram",
        f'db_query_duration_seconds_bucket{{le="0.1",operation="products_list"}} {db_le_01}',
        f'db_query_duration_seconds_bucket{{le="1.0",operation="products_list"}} {db_le_10}',
        f'db_query_duration_seconds_bucket{{le="+Inf",operation="products_list"}} {db_inf}',
        f'db_query_duration_seconds_count{{operation="products_list"}} {db_inf}',
        f'db_query_duration_seconds_sum{{operation="products_list"}} {db_sum}',
        "# HELP db_errors_total Total db errors.",
        "# TYPE db_errors_total counter",
        f"db_errors_total {db_err}",
        "# HELP checkout_total Checkouts.",
        "# TYPE checkout_total counter",
        f'checkout_total{{result="paid"}} {pay_201}',
    ]
    return "\n".join(lines) + "\n"


def test_parse_real_captured_fixtures() -> None:
    raw_metrics = (FIXTURES_DIR / "demo_shop_metrics.txt").read_text(encoding="utf-8")
    clock = FakeClock()
    snap = parse_prometheus_metrics(raw_metrics, clock.now())

    # Platform routes must be excluded from product-api / payment-api totals.
    assert snap.http_total_by_service["product-api"] == 2.0
    assert snap.http_total_by_service["payment-api"] == 1.0
    assert "platform" not in snap.http_total_by_service
    assert snap.db_hist.count == 4.0
    assert snap.checkout_by_result["paid"] == 1.0


def test_histogram_quantile_interpolation_and_inf_clamp() -> None:
    oldest = {"0.1": 0.0, "0.5": 0.0, "2.0": 0.0, "+Inf": 0.0}
    # 10 samples: 5 in <=0.1, 4 in (0.1, 0.5], 1 in (0.5, 2.0] -> 95th rank = 9.5 -> 0.5 + 0.5*(2.0-0.5) = 1.25
    newest = {"0.1": 5.0, "0.5": 9.0, "2.0": 10.0, "+Inf": 10.0}
    assert compute_histogram_quantile(oldest, newest, 0.95) == 1.25

    # If 20% fall in +Inf beyond 2.0, p95 must clamp to highest finite bound (2.0).
    newest_inf = {"0.1": 4.0, "0.5": 6.0, "2.0": 8.0, "+Inf": 10.0}
    assert compute_histogram_quantile(oldest, newest_inf, 0.95) == 2.0


def test_collector_rate_window_4xx_vs_5xx_min_requests_and_reset(
    phase2_settings: Settings, clean_sentinel_db: str
) -> None:
    clock = FakeClock()
    health_json = json.loads(
        (FIXTURES_DIR / "demo_shop_health.json").read_text(encoding="utf-8")
    )
    requested_paths: list[str] = []
    prom_responses = [
        # t=0: baseline
        _build_prom_text(
            prod_200=10,
            prod_404=5,
            prod_500=0,
            pay_201=10,
            pay_402=5,
            pay_500=0,
            platform_500=100,
            hist_le_01=10,
            hist_le_05=10,
            hist_le_20=10,
            hist_inf=10,
            hist_sum=0.5,
            db_le_01=10,
            db_le_10=10,
            db_inf=10,
            db_sum=0.2,
        ),
        # t=5: +3 prod_200, +3 prod_404 (4xx NOT errors!), +4 prod_500 -> 10 reqs, 4 errs = 0.40; pay +2 (< min 5 -> NULL!)
        _build_prom_text(
            prod_200=13,
            prod_404=8,
            prod_500=4,
            pay_201=11,
            pay_402=6,
            pay_500=0,
            platform_500=200,
            hist_le_01=15,
            hist_le_05=19,
            hist_le_20=20,
            hist_inf=20,
            hist_sum=2.0,
            db_le_01=16,
            db_le_10=16,
            db_inf=16,
            db_sum=0.5,
        ),
        # t=10: counter reset (process restarted -> counters dropped!)
        _build_prom_text(
            prod_200=1,
            prod_404=0,
            prod_500=0,
            pay_201=1,
            pay_402=0,
            pay_500=0,
            hist_le_01=1,
            hist_le_05=1,
            hist_le_20=1,
            hist_inf=1,
            hist_sum=0.02,
            db_le_01=1,
            db_le_10=1,
            db_inf=1,
            db_sum=0.01,
        ),
    ]
    call_idx = {"metrics": 0}

    def _handler(request: httpx.Request) -> httpx.Response:
        requested_paths.append(request.url.path)
        if request.url.path == "/api/v1/health":
            return httpx.Response(200, json=health_json)
        if request.url.path == "/metrics":
            idx = min(call_idx["metrics"], len(prom_responses) - 1)
            call_idx["metrics"] += 1
            return httpx.Response(200, text=prom_responses[idx])
        return httpx.Response(404)

    engine = create_db_engine(phase2_settings)
    sf = create_session_factory(engine)
    async_client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))

    async def _run() -> None:
        collector = MetricCollector(
            settings=phase2_settings,
            session_factory=sf,
            clock=clock,
            http_client=async_client,
        )
        await collector.run_once()  # t=0 (1 snapshot -> rates NULL)
        clock.advance(5)
        await collector.run_once()  # t=5 (valid deltas)
        clock.advance(5)
        await collector.run_once()  # t=10 (counter reset -> rates NULL)
        await async_client.aclose()

    asyncio.run(_run())
    engine.dispose()

    # Assert Sentinel never touched /faults*
    assert set(requested_paths) == {"/api/v1/health", "/metrics"}

    check_engine = create_engine(clean_sentinel_db)
    with Session(check_engine) as session:
        t5 = clock.now() - timedelta(seconds=5)
        rows_t5 = list(
            session.scalars(
                select(MetricSample).where(MetricSample.collected_at == t5)
            ).all()
        )
        by_key = {
            (r.metric_name, tuple(sorted((r.labels or {}).items()))): r.value
            for r in rows_t5
        }
        assert by_key[("demo_shop_up", ())] == 1.0
        assert by_key[("http_error_rate", (("service", "product-api"),))] == 0.4
        # payment-api had only 2 requests (< RATE_MIN_REQUESTS=5) -> NULL
        assert by_key[("http_error_rate", (("service", "payment-api"),))] is None
        assert by_key[("http_latency_p95_seconds", (("service", "payment-api"),))] is None

        # t=10 counter reset -> NULL rates
        rows_t10 = list(
            session.scalars(
                select(MetricSample).where(MetricSample.collected_at == clock.now())
            ).all()
        )
        by_key_t10 = {
            (r.metric_name, tuple(sorted((r.labels or {}).items()))): r.value
            for r in rows_t10
        }
        assert by_key_t10[("http_error_rate", (("service", "product-api"),))] is None
    check_engine.dispose()


def test_collector_handles_503_json_unreachable_malformed_and_no_overlap(
    phase2_settings: Settings, clean_sentinel_db: str
) -> None:
    clock = FakeClock()
    mode = {"step": "503_json"}

    def _handler(request: httpx.Request) -> httpx.Response:
        if mode["step"] == "503_json":
            if request.url.path == "/api/v1/health":
                return httpx.Response(
                    503,
                    json={
                        "status": "unavailable",
                        "components": {
                            "product_api": {"status": "unavailable"},
                            "payment_api": {"status": "unavailable"},
                            "database": {"status": "unavailable", "latency_ms": 1.2},
                        },
                    },
                )
            return httpx.Response(200, text=_build_prom_text())
        if mode["step"] == "unreachable":
            raise httpx.ConnectError("connection refused")
        if mode["step"] == "malformed":
            if request.url.path == "/api/v1/health":
                return httpx.Response(200, text="{not-json")
            return httpx.Response(200, text="invalid prometheus ::::")
        return httpx.Response(500)

    engine = create_db_engine(phase2_settings)
    sf = create_session_factory(engine)
    async_client = httpx.AsyncClient(transport=httpx.MockTransport(_handler))

    async def _run() -> None:
        collector = MetricCollector(
            settings=phase2_settings,
            session_factory=sf,
            clock=clock,
            http_client=async_client,
        )
        await collector.run_once()
        assert collector.status.consecutive_failures == 0

        clock.advance(5)
        mode["step"] = "unreachable"
        await collector.run_once()
        assert collector.status.consecutive_failures == 1
        assert collector.status.last_error is not None

        clock.advance(5)
        mode["step"] = "malformed"
        await collector.run_once()
        assert collector.status.consecutive_failures == 2

        # Verify non-overlapping guard skips when lock is held
        await collector._cycle_lock.acquire()
        try:
            await collector.run_once()
        finally:
            collector._cycle_lock.release()

        await async_client.aclose()

    asyncio.run(_run())
    engine.dispose()

    check_engine = create_engine(clean_sentinel_db)
    with Session(check_engine) as session:
        # Step 1 (503 JSON) -> reachable (demo_shop_up=1.0), database component_health=0.0
        t0 = datetime_from = clock.now() - timedelta(seconds=10)
        s0 = {
            (r.metric_name, tuple(sorted((r.labels or {}).items()))): r.value
            for r in session.scalars(
                select(MetricSample).where(MetricSample.collected_at == t0)
            ).all()
        }
        assert s0[("demo_shop_up", ())] == 1.0
        assert s0[("component_health", (("component", "database"),))] == 0.0

        # Step 2 (unreachable) -> demo_shop_up=0.0
        t1 = datetime_from + timedelta(seconds=5)
        s1 = {
            r.metric_name: r.value
            for r in session.scalars(
                select(MetricSample).where(MetricSample.collected_at == t1)
            ).all()
        }
        assert s1["demo_shop_up"] == 0.0
    check_engine.dispose()


def test_retention_cleanup_deletes_only_expired_samples_keeps_incidents(
    phase2_settings: Settings, clean_sentinel_db: str
) -> None:
    clock = FakeClock()
    engine = create_db_engine(phase2_settings)
    sf = create_session_factory(engine)

    with sf() as session:
        session.add(
            MetricSample(
                collected_at=clock.now() - timedelta(hours=7),
                metric_name="demo_shop_up",
                labels={},
                value=1.0,
                source="demo_shop_health",
            )
        )
        session.add(
            MetricSample(
                collected_at=clock.now() - timedelta(hours=1),
                metric_name="demo_shop_up",
                labels={},
                value=1.0,
                source="demo_shop_health",
            )
        )
        session.add(
            Incident(
                incident_key="D001:demo-shop:demo-shop",
                rule_id="D001",
                title="Old incident",
                description="Must remain untouched",
                severity=IncidentSeverity.CRITICAL.value,
                status=IncidentStatus.RESOLVED.value,
                affected_service="demo-shop",
                affected_component="demo-shop",
                started_at=clock.now() - timedelta(hours=10),
                last_observed_at=clock.now() - timedelta(hours=9),
                resolved_at=clock.now() - timedelta(hours=9),
            )
        )
        session.commit()

    deleted = cleanup_expired_metric_samples(
        sf, retention_hours=phase2_settings.METRIC_RETENTION_HOURS, now=clock.now()
    )
    assert deleted == 1

    with sf() as session:
        assert session.scalar(select(func.count(MetricSample.id))) == 1
        assert session.scalar(select(func.count(Incident.id))) == 1

    engine.dispose()


def test_phase2_config_startup_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "DATABASE_URL", "postgresql+psycopg://u:p@127.0.0.1:5432/sentinel_test"
    )
    monkeypatch.setenv("MONITORING_INTERVAL_SECONDS", "5")
    monkeypatch.setenv("MONITORING_REQUEST_TIMEOUT_SECONDS", "5")
    with pytest.raises(ValidationError, match="strictly less than"):
        Settings(_env_file=None)

    monkeypatch.setenv("MONITORING_REQUEST_TIMEOUT_SECONDS", "2")
    monkeypatch.setenv("RATE_WINDOW_SECONDS", "8")
    with pytest.raises(ValidationError, match="2x MONITORING_INTERVAL_SECONDS"):
        Settings(_env_file=None)

    monkeypatch.setenv("RATE_WINDOW_SECONDS", "30")
    monkeypatch.setenv("DETECTION_MIN_SAMPLES", "3")
    monkeypatch.setenv("DETECTION_SUSTAIN_SECONDS", "5")
    with pytest.raises(ValidationError, match="DETECTION_SUSTAIN_SECONDS"):
        Settings(_env_file=None)
