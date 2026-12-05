"""Bounded, symptom-only evidence collection and sanitisation for AI investigations."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable

import httpx
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.incident import Incident, IncidentEvidence, IncidentStatus
from app.models.metric_sample import MetricSample
from app.services.collector import CollectorStatus

MAX_AI_CONTEXT_BYTES = 24 * 1024

_FORBIDDEN_TEXT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bF00[1-6]\b", re.IGNORECASE), "[REDACTED_TOKEN]"),
    (re.compile(r"\bfailure[-_\s]?lab\b", re.IGNORECASE), "[REDACTED_SOURCE]"),
    (re.compile(r"\bfault[-_\s]?injection\b", re.IGNORECASE), "[REDACTED_SOURCE]"),
    (re.compile(r"\bpg_sleep\b", re.IGNORECASE), "[REDACTED_SQL]"),
    (re.compile(r"(?i)(bearer\s+)[a-z0-9._-]+"), r"\1[REDACTED]"),
)

_FORBIDDEN_KEY_SUBSTRINGS = (
    "password",
    "secret",
    "token",
    "api_key",
    "authorization",
    "cookie",
    "fault",
    "card",
)

_WHITELISTED_METRIC_LABELS = frozenset({"service", "component", "result"})
_WHITELISTED_DIAG_FIELDS = frozenset(
    {"timestamp", "level", "service", "message", "request_id", "duration_ms"}
)


@dataclass
class EvidenceBundleItem:
    ref: str
    evidence_type: str
    source: str
    observed_at: datetime | None
    summary: str
    data: dict[str, Any]
    priority: int  # 1 = highest (keep), 6 = lowest (trim first)


@dataclass
class CollectedContext:
    incident_id: int
    incident_summary: dict[str, Any]
    items: list[EvidenceBundleItem] = field(default_factory=list)
    trimmed_items: list[str] = field(default_factory=list)
    total_bytes: int = 0

    @property
    def allowed_refs(self) -> set[str]:
        return {item.ref for item in self.items}

    def to_prompt_payload(self) -> dict[str, Any]:
        return {
            "incident": self.incident_summary,
            "trimmed_context_notes": self.trimmed_items,
            "evidence": [
                {
                    "ref": item.ref,
                    "type": item.evidence_type,
                    "source": item.source,
                    "observed_at": item.observed_at.isoformat() if item.observed_at else None,
                    "summary": item.summary,
                    "data": item.data,
                }
                for item in self.items
            ],
        }


def sanitise_text(value: str) -> str:
    """Strip fault IDs, failure-lab terms, and secret patterns from untrusted text."""
    cleaned = value
    for pattern, replacement in _FORBIDDEN_TEXT_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned


def sanitise_value(val: Any) -> Any:
    """Recursively strip forbidden keys and fault/secret strings from nested structures."""
    if isinstance(val, str):
        return sanitise_text(val)
    if isinstance(val, list):
        return [sanitise_value(item) for item in val]
    if isinstance(val, dict):
        cleaned: dict[str, Any] = {}
        for k, v in val.items():
            key_str = str(k)
            key_lower = key_str.lower()
            if any(bad in key_lower for bad in _FORBIDDEN_KEY_SUBSTRINGS):
                continue
            cleaned[key_str] = sanitise_value(v)
        return cleaned
    return val


def _rule_threshold_for(rule_id: str, settings: Settings) -> dict[str, Any]:
    mapping: dict[str, dict[str, Any]] = {
        "D001": {
            "metric": "demo_shop_up",
            "condition": "== 0",
            "sustain_seconds": settings.DETECTION_UNAVAILABLE_SUSTAIN_SECONDS,
        },
        "D002": {
            "metric": "http_error_rate",
            "condition": f"> {settings.DETECTION_ERROR_RATE_THRESHOLD}",
            "sustain_seconds": settings.DETECTION_SUSTAIN_SECONDS,
        },
        "D003": {
            "metric": "http_latency_p95_seconds",
            "condition": f"> {settings.DETECTION_LATENCY_P95_THRESHOLD_SECONDS}s",
            "sustain_seconds": settings.DETECTION_SUSTAIN_SECONDS,
        },
        "D004": {
            "metric": "db_query_latency_p95_seconds / db_health_latency_ms",
            "condition": f"> {settings.DETECTION_DB_LATENCY_THRESHOLD_SECONDS}s / {settings.DETECTION_DB_LATENCY_THRESHOLD_SECONDS * 1000:.0f}ms",
            "sustain_seconds": settings.DETECTION_SUSTAIN_SECONDS,
        },
        "D005": {
            "metric": "component_health{database}",
            "condition": "== 0",
            "sustain_seconds": settings.DETECTION_UNAVAILABLE_SUSTAIN_SECONDS,
        },
        "D006": {
            "metric": "component_health",
            "condition": "== 1 (degraded)",
            "sustain_seconds": settings.DETECTION_SUSTAIN_SECONDS,
        },
        "D007": {
            "metric": "db_pool_utilization_ratio",
            "condition": f">= {settings.DETECTION_DB_POOL_UTILIZATION_THRESHOLD:.2f}",
            "sustain_seconds": settings.DETECTION_SUSTAIN_SECONDS,
        },
    }
    return mapping.get(rule_id, {"metric": "unknown", "condition": "unknown"})


def _relevant_metric_names_for_incident(incident: Incident) -> set[str]:
    base = {
        "demo_shop_up",
        "component_health",
        "db_health_latency_ms",
        "host_cpu_percent",
        "host_memory_percent",
    }
    rule_specific = {
        "D001": set(),
        "D002": {"http_error_rate", "http_4xx_rate", "http_request_rate"},
        "D003": {
            "http_latency_p95_seconds",
            "http_latency_p99_seconds",
            "http_latency_mean_seconds",
            "http_request_rate",
        },
        "D004": {
            "db_query_latency_p95_seconds",
            "db_query_latency_mean_seconds",
            "db_error_rate",
            "db_pool_utilization_ratio",
        },
        "D005": {"db_error_rate", "db_query_latency_p95_seconds", "db_pool_utilization_ratio"},
        "D006": {
            "http_latency_p95_seconds",
            "db_query_latency_p95_seconds",
            "db_pool_utilization_ratio",
        },
        "D007": {
            "db_pool_utilization_ratio",
            "db_query_latency_p95_seconds",
            "db_health_latency_ms",
        },
    }
    return base | rule_specific.get(incident.rule_id, set())


def _summarize_metric_rows(rows: list[MetricSample]) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, tuple[tuple[str, str], ...]], list[MetricSample]] = {}
    for row in rows:
        safe_labels = tuple(
            sorted(
                (str(k), str(v))
                for k, v in (row.labels or {}).items()
                if k in _WHITELISTED_METRIC_LABELS
            )
        )
        grouped.setdefault((row.metric_name, safe_labels), []).append(row)

    summaries: list[dict[str, Any]] = []
    for (name, label_pairs), series_rows in sorted(grouped.items()):
        non_null = [r.value for r in series_rows if r.value is not None]
        null_count = sum(1 for r in series_rows if r.value is None)
        summaries.append(
            {
                "metric_name": name,
                "labels": dict(label_pairs),
                "sample_count": len(series_rows),
                "null_count": null_count,
                "min": round(min(non_null), 4) if non_null else None,
                "max": round(max(non_null), 4) if non_null else None,
                "avg": round(sum(non_null) / len(non_null), 4) if non_null else None,
                "latest": round(series_rows[-1].value, 4)
                if series_rows[-1].value is not None
                else None,
                "first_ts": series_rows[0].collected_at.isoformat(),
                "last_ts": series_rows[-1].collected_at.isoformat(),
            }
        )
    return summaries


def fetch_sanitised_diagnostics(settings: Settings) -> dict[str, Any]:
    """Fetch symptom-only diagnostic events from Demo Shop with strict sanitisation."""
    url = f"{settings.DEMO_SHOP_BASE_URL}/api/v1/diagnostics/events"
    try:
        with httpx.Client(
            timeout=settings.MONITORING_REQUEST_TIMEOUT_SECONDS, trust_env=False
        ) as client:
            resp = client.get(
                url, params={"limit": settings.DIAGNOSTIC_EVENTS_EVIDENCE_LIMIT}
            )
            if resp.status_code != 200:
                return {
                    "status": "unavailable",
                    "reason": f"HTTP {resp.status_code}",
                    "events": [],
                }
            payload = resp.json()
            raw_events = payload.get("events", []) if isinstance(payload, dict) else []
            events: list[dict[str, Any]] = []
            for ev in raw_events[: settings.DIAGNOSTIC_EVENTS_EVIDENCE_LIMIT]:
                if not isinstance(ev, dict):
                    continue
                cleaned_ev = {
                    k: sanitise_value(ev[k])
                    for k in _WHITELISTED_DIAG_FIELDS
                    if k in ev
                }
                events.append(cleaned_ev)
            return {"status": "available", "count": len(events), "events": events}
    except Exception as exc:
        return {"status": "unavailable", "reason": type(exc).__name__, "events": []}


def _payload_size_bytes(context: CollectedContext) -> int:
    return len(
        json.dumps(context.to_prompt_payload(), ensure_ascii=True, default=str).encode(
            "utf-8"
        )
    )


def build_investigation_context(
    session: Session,
    *,
    incident: Incident,
    settings: Settings,
    now: datetime,
    collector_status: CollectorStatus | None = None,
    diagnostics_fetcher: Callable[[Settings], dict[str, Any]] | None = None,
) -> CollectedContext:
    """Gather and bound symptom-only evidence within 24 KB for AI investigation."""
    incident_summary = {
        "incident_id": incident.id,
        "rule_id": incident.rule_id,
        "title": sanitise_text(incident.title),
        "description": sanitise_text(incident.description),
        "severity": incident.severity,
        "status": incident.status,
        "affected_service": incident.affected_service,
        "affected_component": incident.affected_component,
        "started_at": incident.started_at.isoformat(),
        "last_observed_at": incident.last_observed_at.isoformat(),
        "peak_value": incident.peak_value,
        "rule_threshold": _rule_threshold_for(incident.rule_id, settings),
    }

    items: list[EvidenceBundleItem] = [
        EvidenceBundleItem(
            ref="INV-EV-001",
            evidence_type="INCIDENT_AND_THRESHOLD",
            source="sentinel_db",
            observed_at=incident.started_at,
            summary=f"Incident #{incident.id} ({incident.rule_id}) on {incident.affected_service}/{incident.affected_component}",
            data=incident_summary,
            priority=1,
        )
    ]

    # 2. Relevant metrics: 5m baseline before started_at and up to 5m after started_at
    relevant_names = _relevant_metric_names_for_incident(incident)
    baseline_start = incident.started_at - timedelta(minutes=5)
    window_end = min(now, incident.started_at + timedelta(minutes=5))

    all_metric_rows = list(
        session.scalars(
            select(MetricSample)
            .where(
                MetricSample.metric_name.in_(relevant_names),
                MetricSample.collected_at >= baseline_start,
                MetricSample.collected_at <= window_end,
            )
            .order_by(MetricSample.collected_at.asc(), MetricSample.id.asc())
        ).all()
    )
    baseline_rows = [r for r in all_metric_rows if r.collected_at < incident.started_at]
    during_rows = [r for r in all_metric_rows if r.collected_at >= incident.started_at]

    baseline_stats = _summarize_metric_rows(baseline_rows)
    incident_stats = _summarize_metric_rows(during_rows)
    items.append(
        EvidenceBundleItem(
            ref="INV-EV-002",
            evidence_type="METRIC_WINDOWS",
            source="sentinel_db",
            observed_at=window_end,
            summary=(
                f"Metric stats 5m baseline ({len(baseline_rows)} rows) and up to 5m post-start ({len(during_rows)} rows)"
            ),
            data={
                "baseline_window": {
                    "from": baseline_start.isoformat(),
                    "to": incident.started_at.isoformat(),
                    "series": baseline_stats,
                },
                "incident_window": {
                    "from": incident.started_at.isoformat(),
                    "to": window_end.isoformat(),
                    "series": incident_stats,
                },
            },
            priority=2,
        )
    )

    # 3. Latest health snapshot & collector freshness
    latest_health_ts = session.scalar(
        select(MetricSample.collected_at)
        .where(MetricSample.metric_name == "demo_shop_up")
        .order_by(desc(MetricSample.collected_at))
        .limit(1)
    )
    health_data: dict[str, Any] = {"status": "unavailable"}
    if latest_health_ts is not None:
        h_rows = list(
            session.scalars(
                select(MetricSample).where(
                    MetricSample.collected_at == latest_health_ts,
                    MetricSample.metric_name.in_(
                        ("demo_shop_up", "component_health", "db_health_latency_ms")
                    ),
                )
            ).all()
        )
        health_data = {
            "status": "available",
            "collected_at": latest_health_ts.isoformat(),
            "samples": _summarize_metric_rows(h_rows),
        }
    if collector_status is not None:
        health_data["collector_freshness"] = {
            "running": collector_status.running,
            "stale": collector_status.is_stale(
                now, settings.MONITORING_INTERVAL_SECONDS
            ),
            "last_success_at": (
                collector_status.last_success_at.isoformat()
                if collector_status.last_success_at
                else None
            ),
            "consecutive_failures": collector_status.consecutive_failures,
        }
    items.append(
        EvidenceBundleItem(
            ref="INV-EV-003",
            evidence_type="HEALTH_AND_FRESHNESS",
            source="sentinel_collector",
            observed_at=latest_health_ts or now,
            summary="Latest Demo Shop health snapshot and Sentinel collector freshness",
            data=sanitise_value(health_data),
            priority=3,
        )
    )

    # 4. Demo Shop diagnostic events near the incident (fetched live, sanitised)
    diag_fn = diagnostics_fetcher or fetch_sanitised_diagnostics
    diag_raw = sanitise_value(diag_fn(settings))
    items.append(
        EvidenceBundleItem(
            ref="INV-EV-004",
            evidence_type="DIAGNOSTIC_EVENTS",
            source="demo_shop_http",
            observed_at=now,
            summary=f"Demo Shop diagnostic events ({diag_raw.get('status', 'unavailable')})",
            data=diag_raw,
            priority=4,
        )
    )

    # 5. Existing incident_evidence
    existing_ev_rows = list(
        session.scalars(
            select(IncidentEvidence)
            .where(IncidentEvidence.incident_id == incident.id)
            .order_by(IncidentEvidence.id.asc())
        ).all()
    )
    items.append(
        EvidenceBundleItem(
            ref="INV-EV-005",
            evidence_type="STORED_INCIDENT_EVIDENCE",
            source="sentinel_db",
            observed_at=incident.last_observed_at,
            summary=f"{len(existing_ev_rows)} stored evidence item(s) on incident #{incident.id}",
            data={
                "items": [
                    {
                        "evidence_ref": row.evidence_ref,
                        "kind": row.kind,
                        "summary": sanitise_text(row.summary),
                        "data": sanitise_value(row.data),
                    }
                    for row in existing_ev_rows[:10]
                ]
            },
            priority=5,
        )
    )

    # 6. Up to 5 related incidents within +/- 15 minutes
    related_rows = list(
        session.scalars(
            select(Incident)
            .where(
                Incident.id != incident.id,
                Incident.started_at >= incident.started_at - timedelta(minutes=15),
                Incident.started_at <= incident.started_at + timedelta(minutes=15),
            )
            .order_by(desc(Incident.started_at))
            .limit(5)
        ).all()
    )
    items.append(
        EvidenceBundleItem(
            ref="INV-EV-006",
            evidence_type="RELATED_INCIDENTS",
            source="sentinel_db",
            observed_at=now,
            summary=f"{len(related_rows)} related incident(s) within +/-15m",
            data={
                "related_incidents": [
                    {
                        "id": r.id,
                        "rule_id": r.rule_id,
                        "severity": r.severity,
                        "status": r.status,
                        "affected_service": r.affected_service,
                        "affected_component": r.affected_component,
                        "started_at": r.started_at.isoformat(),
                    }
                    for r in related_rows
                ]
            },
            priority=6,
        )
    )

    context = CollectedContext(
        incident_id=incident.id,
        incident_summary=incident_summary,
        items=items,
    )

    # Trim lowest-priority items first if total serialized context exceeds 24 KB.
    while _payload_size_bytes(context) > MAX_AI_CONTEXT_BYTES:
        # First try shrinking large event lists inside INV-EV-004 or INV-EV-005 before dropping.
        ev4 = next((i for i in context.items if i.ref == "INV-EV-004"), None)
        if ev4 and isinstance(ev4.data.get("events"), list) and len(ev4.data["events"]) > 5:
            ev4.data["events"] = ev4.data["events"][:5]
            context.trimmed_items.append("INV-EV-004.events truncated to 5 entries")
            continue

        ev5 = next((i for i in context.items if i.ref == "INV-EV-005"), None)
        if ev5 and isinstance(ev5.data.get("items"), list) and len(ev5.data["items"]) > 3:
            ev5.data["items"] = ev5.data["items"][:3]
            context.trimmed_items.append("INV-EV-005.items truncated to 3 entries")
            continue

        # Otherwise drop the lowest-priority (highest priority integer > 2) item.
        droppable = [i for i in context.items if i.priority > 2]
        if not droppable:
            break
        victim = max(droppable, key=lambda i: i.priority)
        context.items.remove(victim)
        context.trimmed_items.append(
            f"Dropped {victim.ref} ({victim.evidence_type}) to stay within 24 KB budget"
        )

    context.total_bytes = _payload_size_bytes(context)
    return context
