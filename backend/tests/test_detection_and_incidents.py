"""Tests for detection rules D001-D006, incident lifecycle, APIs, and isolation."""

from __future__ import annotations

import ast
from datetime import datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.database import create_db_engine, create_session_factory
from app.main import create_app
from app.models.incident import (
    Incident,
    IncidentEvent,
    IncidentEventType,
    IncidentEvidence,
    IncidentStatus,
)
from app.models.metric_sample import MetricSample
from app.services.incidents import process_detection_results
from tests.conftest import FakeClock


def _insert_sample(
    session: Session,
    *,
    ts: datetime,
    name: str,
    value: float | None,
    labels: dict[str, str] | None = None,
) -> None:
    session.add(
        MetricSample(
            collected_at=ts,
            metric_name=name,
            labels=labels or {},
            value=value,
            source="test",
        )
    )


def _insert_healthy_cycle(session: Session, ts: datetime) -> None:
    _insert_sample(session, ts=ts, name="demo_shop_up", value=1.0)
    for comp in ("product_api", "payment_api", "database", "overall"):
        _insert_sample(
            session,
            ts=ts,
            name="component_health",
            value=2.0,
            labels={"component": comp},
        )
    _insert_sample(session, ts=ts, name="db_health_latency_ms", value=5.0)
    _insert_sample(session, ts=ts, name="db_query_latency_p95_seconds", value=0.02)
    for svc in ("product-api", "payment-api"):
        _insert_sample(
            session, ts=ts, name="http_error_rate", value=0.0, labels={"service": svc}
        )
        _insert_sample(
            session,
            ts=ts,
            name="http_latency_p95_seconds",
            value=0.05,
            labels={"service": svc},
        )


def test_detection_rules_trigger_dedupe_recovery_interruption_and_recurrence(
    phase2_settings: Settings, clean_sentinel_db: str
) -> None:
    clock = FakeClock()
    engine = create_db_engine(phase2_settings)
    sf = create_session_factory(engine)
    diag_unavailable = lambda _s: {"status": "unavailable", "reason": "ConnectError", "events": []}

    # 1. Healthy baseline at t=0, then single noisy sample at t+5 does NOT trigger D002
    with sf() as s:
        _insert_healthy_cycle(s, clock.now())
        s.commit()
    clock.advance(5)
    with sf() as s:
        _insert_sample(
            s,
            ts=clock.now(),
            name="http_error_rate",
            value=0.80,
            labels={"service": "product-api"},
        )
        _insert_sample(
            s,
            ts=clock.now(),
            name="http_error_rate",
            value=0.0,
            labels={"service": "payment-api"},
        )
        s.commit()
    process_detection_results(sf, settings=phase2_settings, now=clock.now(), diagnostics_fetcher=diag_unavailable)
    with sf() as s:
        assert s.scalars(select(Incident)).all() == []

    # 2. Three more violating samples at t+10, t+15, t+20 -> 15s sustain window [5..20] triggers D002
    for _ in range(3):
        clock.advance(5)
        with sf() as s:
            _insert_sample(
                s,
                ts=clock.now(),
                name="http_error_rate",
                value=0.60,
                labels={"service": "product-api"},
            )
            _insert_sample(
                s,
                ts=clock.now(),
                name="http_error_rate",
                value=0.0,
                labels={"service": "payment-api"},
            )
            s.commit()
        process_detection_results(
            sf, settings=phase2_settings, now=clock.now(), diagnostics_fetcher=diag_unavailable
        )

    with sf() as s:
        incs = list(s.scalars(select(Incident)).all())
        assert len(incs) == 1
        inc = incs[0]
        assert inc.rule_id == "D002"
        assert inc.affected_service == "product-api"
        first_started_at = inc.started_at
        assert inc.peak_value == 0.60

        evs = list(
            s.scalars(
                select(IncidentEvidence).where(IncidentEvidence.incident_id == inc.id)
            ).all()
        )
        assert [e.evidence_ref for e in evs] == ["EV-001", "EV-002", "EV-003", "EV-004"]

    # 3. UNKNOWN sample neither resolves nor updates peak
    clock.advance(5)
    with sf() as s:
        _insert_sample(
            s,
            ts=clock.now(),
            name="http_error_rate",
            value=None,
            labels={"service": "product-api"},
        )
        s.commit()
    process_detection_results(
        sf, settings=phase2_settings, now=clock.now(), diagnostics_fetcher=diag_unavailable
    )
    with sf() as s:
        inc = s.scalar(select(Incident))
        assert inc is not None
        assert inc.status == IncidentStatus.OPEN.value
        assert inc.started_at == first_started_at

    # 4. Higher violation -> updates peak_value and preserves started_at (dedupe)
    clock.advance(5)
    with sf() as s:
        _insert_sample(
            s,
            ts=clock.now(),
            name="http_error_rate",
            value=0.90,
            labels={"service": "product-api"},
        )
        s.commit()
    process_detection_results(
        sf, settings=phase2_settings, now=clock.now(), diagnostics_fetcher=diag_unavailable
    )
    with sf() as s:
        inc = s.scalar(select(Incident))
        assert inc is not None
        assert inc.started_at == first_started_at
        assert inc.peak_value == 0.90

    # 5. One CLEAR sample -> RECOVERY_OBSERVED; interrupted by violation -> UPDATED & does NOT resolve
    clock.advance(5)
    with sf() as s:
        _insert_sample(
            s,
            ts=clock.now(),
            name="http_error_rate",
            value=0.0,
            labels={"service": "product-api"},
        )
        s.commit()
    process_detection_results(
        sf, settings=phase2_settings, now=clock.now(), diagnostics_fetcher=diag_unavailable
    )
    clock.advance(5)
    with sf() as s:
        _insert_sample(
            s,
            ts=clock.now(),
            name="http_error_rate",
            value=0.50,
            labels={"service": "product-api"},
        )
        s.commit()
    process_detection_results(
        sf, settings=phase2_settings, now=clock.now(), diagnostics_fetcher=diag_unavailable
    )
    with sf() as s:
        inc = s.scalar(select(Incident))
        assert inc is not None
        assert inc.status == IncidentStatus.OPEN.value
        ev_types = [
            e.event_type
            for e in s.scalars(
                select(IncidentEvent)
                .where(IncidentEvent.incident_id == inc.id)
                .order_by(IncidentEvent.id.asc())
            ).all()
        ]
        assert IncidentEventType.RECOVERY_OBSERVED.value in ev_types
        assert IncidentEventType.UPDATED.value in ev_types

    # 6. Full recovery window (35s > 30s) of CLEAR samples -> resolves with RECOVERY evidence
    for _ in range(7):
        clock.advance(5)
        with sf() as s:
            _insert_sample(
                s,
                ts=clock.now(),
                name="http_error_rate",
                value=0.0,
                labels={"service": "product-api"},
            )
            s.commit()
        process_detection_results(
            sf, settings=phase2_settings, now=clock.now(), diagnostics_fetcher=diag_unavailable
        )

    with sf() as s:
        inc = s.scalar(select(Incident))
        assert inc is not None
        assert inc.status == IncidentStatus.RESOLVED.value
        assert inc.resolved_at == clock.now()
        evs = list(
            s.scalars(
                select(IncidentEvidence).where(IncidentEvidence.incident_id == inc.id)
            ).all()
        )
        assert evs[-1].kind == "RECOVERY"
        assert evs[-1].evidence_ref == "EV-005"

    # 7. Recurrence creates a NEW incident (4 violating samples over 15s clears previous CLEAR sample)
    for _ in range(4):
        clock.advance(5)
        with sf() as s:
            _insert_sample(
                s,
                ts=clock.now(),
                name="http_error_rate",
                value=0.75,
                labels={"service": "product-api"},
            )
            s.commit()
        process_detection_results(
            sf, settings=phase2_settings, now=clock.now(), diagnostics_fetcher=diag_unavailable
        )
    with sf() as s:
        all_incs = list(s.scalars(select(Incident).order_by(Incident.id.asc())).all())
        assert len(all_incs) == 2
        assert all_incs[0].status == IncidentStatus.RESOLVED.value
        assert all_incs[1].status == IncidentStatus.OPEN.value

    engine.dispose()


def test_d006_suppression_d004_d005_and_outage_does_not_resolve_other_incidents(
    phase2_settings: Settings, clean_sentinel_db: str
) -> None:
    clock = FakeClock()
    engine = create_db_engine(phase2_settings)
    sf = create_session_factory(engine)
    diag = lambda _s: {"status": "available", "count": 0, "events": []}

    # D004 (db_health_latency_ms > 500) + component_health{database}=1 (degraded) -> D004 opens, D006 suppressed!
    for _ in range(3):
        clock.advance(5)
        with sf() as s:
            _insert_sample(s, ts=clock.now(), name="demo_shop_up", value=1.0)
            _insert_sample(s, ts=clock.now(), name="db_health_latency_ms", value=1500.0)
            _insert_sample(s, ts=clock.now(), name="db_query_latency_p95_seconds", value=None)
            _insert_sample(
                s,
                ts=clock.now(),
                name="component_health",
                value=1.0,
                labels={"component": "database"},
            )
            s.commit()
        process_detection_results(sf, settings=phase2_settings, now=clock.now(), diagnostics_fetcher=diag)

    with sf() as s:
        rule_ids = [i.rule_id for i in s.scalars(select(Incident)).all()]
        assert "D004" in rule_ids
        assert "D006" not in rule_ids

    # Now simulate Demo Shop unreachable (D001 triggers, db latency metrics become NULL -> D004 must NOT resolve!)
    for _ in range(3):
        clock.advance(5)
        with sf() as s:
            _insert_sample(s, ts=clock.now(), name="demo_shop_up", value=0.0)
            _insert_sample(s, ts=clock.now(), name="db_health_latency_ms", value=None)
            _insert_sample(s, ts=clock.now(), name="db_query_latency_p95_seconds", value=None)
            _insert_sample(
                s,
                ts=clock.now(),
                name="component_health",
                value=None,
                labels={"component": "database"},
            )
            s.commit()
        process_detection_results(sf, settings=phase2_settings, now=clock.now(), diagnostics_fetcher=diag)

    with sf() as s:
        by_rule = {i.rule_id: i for i in s.scalars(select(Incident)).all()}
        assert by_rule["D001"].status == IncidentStatus.OPEN.value
        assert by_rule["D004"].status == IncidentStatus.OPEN.value

    engine.dispose()


def test_monitoring_and_incident_api_endpoints(
    phase2_settings: Settings, clean_sentinel_db: str
) -> None:
    clock = FakeClock()
    engine = create_db_engine(phase2_settings)
    sf = create_session_factory(engine)
    diag = lambda _s: {"status": "available", "count": 0, "events": []}

    for _ in range(3):
        clock.advance(5)
        with sf() as s:
            _insert_sample(s, ts=clock.now(), name="demo_shop_up", value=1.0)
            _insert_sample(
                s,
                ts=clock.now(),
                name="component_health",
                value=0.0,
                labels={"component": "database"},
            )
            _insert_sample(
                s,
                ts=clock.now(),
                name="http_latency_p95_seconds",
                value=1.8,
                labels={"service": "payment-api"},
            )
            s.commit()
        process_detection_results(sf, settings=phase2_settings, now=clock.now(), diagnostics_fetcher=diag)
    engine.dispose()

    app = create_app(phase2_settings, clock=clock)
    with TestClient(app) as client:
        assert client.get("/api/v1/monitoring/status").status_code == 200
        ov = client.get("/api/v1/monitoring/overview")
        assert ov.status_code == 200
        assert ov.json()["active_incidents"]["total"] == 2

        services = client.get("/api/v1/monitoring/services")
        assert services.status_code == 200
        assert services.json()["dependency_label"] == "declared, not discovered"

        cfg = client.get("/api/v1/monitoring/config")
        assert cfg.status_code == 200
        assert cfg.json()["error_rate_threshold"] == 0.20

        # Invalid metric / time range / max_points -> 422
        assert (
            client.get(
                "/api/v1/monitoring/metrics/history?metric=unknown_metric"
            ).status_code
            == 422
        )
        t_to = clock.now().isoformat()
        t_from = (clock.now() - timedelta(hours=30)).isoformat()
        assert (
            client.get(
                "/api/v1/monitoring/metrics/history",
                params={"metric": "demo_shop_up", "from": t_from, "to": t_to},
            ).status_code
            == 422
        )
        hist = client.get(
            "/api/v1/monitoring/metrics/history",
            params={"metric": "demo_shop_up", "max_points": 300},
        )
        assert hist.status_code == 200
        assert len(hist.json()["points"]) == 3

        downsampled = client.get(
            "/api/v1/monitoring/metrics/history",
            params={"metric": "demo_shop_up", "max_points": 2},
        )
        assert downsampled.status_code == 200
        assert len(downsampled.json()["points"]) == 2

        # Incidents list, filtering, timeline, evidence, acknowledge semantics
        inc_list = client.get("/api/v1/incidents?active=true&limit=10").json()
        assert inc_list["total"] == 2
        inc_id = inc_list["items"][0]["id"]

        assert client.get(f"/api/v1/incidents/{inc_id}").status_code == 200
        ev_resp = client.get(f"/api/v1/incidents/{inc_id}/evidence").json()
        assert all(item["is_current"] is True for item in ev_resp["items"])

        # Acknowledge OPEN -> 200 + event; repeat -> 200 idempotent without extra event
        ack1 = client.post(
            f"/api/v1/incidents/{inc_id}/acknowledge",
            json={"acknowledged_by": "alice"},
        )
        assert ack1.status_code == 200
        assert ack1.json()["status"] == "ACKNOWLEDGED"

        tl1 = client.get(f"/api/v1/incidents/{inc_id}/timeline").json()["events"]
        ack2 = client.post(f"/api/v1/incidents/{inc_id}/acknowledge")
        assert ack2.status_code == 200
        tl2 = client.get(f"/api/v1/incidents/{inc_id}/timeline").json()["events"]
        assert len(tl2) == len(tl1)

        assert (
            client.post(
                f"/api/v1/incidents/{inc_id}/acknowledge",
                json={"acknowledged_by": "x" * 65},
            ).status_code
            == 422
        )
        assert client.post("/api/v1/incidents/999999/acknowledge").status_code == 404


def test_sentinel_code_never_imports_demo_shop() -> None:
    backend_app_dir = Path(__file__).resolve().parents[1] / "app"
    for py_file in backend_app_dir.rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert "demo_shop" not in alias.name
                    assert "demo-shop" not in alias.name
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert "demo_shop" not in node.module
                assert "demo-shop" not in node.module
