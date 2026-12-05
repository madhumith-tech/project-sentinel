"""Incident lifecycle state machine, deduplication, timeline throttling, and evidence capture."""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any, Callable

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.models.incident import (
    EvidenceKind,
    Incident,
    IncidentEvent,
    IncidentEventType,
    IncidentEvidence,
    IncidentStatus,
)
from app.services.collector import HealthSnapshot
from app.services.detection import (
    RuleEvaluation,
    SampleState,
    compute_anomaly_stats,
    evaluate_all_rules,
)

logger = logging.getLogger(__name__)

MAX_EVIDENCE_PER_INCIDENT = 20
MAX_EVIDENCE_JSON_BYTES = 16 * 1024
DIAGNOSTIC_WHITELISTED_FIELDS = frozenset(
    {"timestamp", "level", "service", "message", "request_id", "duration_ms"}
)

DECLARED_DEPENDENCY_MAP: dict[str, Any] = {
    "label": "declared, not discovered",
    "platform": "demo-shop",
    "dependencies": [
        {"service": "product-api", "depends_on": ["database"], "hosted_in": "demo-shop"},
        {"service": "payment-api", "depends_on": ["database"], "hosted_in": "demo-shop"},
    ],
}

ALLOWED_TRANSITIONS: dict[IncidentStatus, set[IncidentStatus]] = {
    IncidentStatus.OPEN: {IncidentStatus.ACKNOWLEDGED, IncidentStatus.RESOLVED},
    IncidentStatus.ACKNOWLEDGED: {
        IncidentStatus.ACKNOWLEDGED,
        IncidentStatus.RESOLVED,
    },
    IncidentStatus.RESOLVED: set(),
}


class IncidentNotFoundError(Exception):
    """Raised when an incident ID does not exist."""


class InvalidIncidentTransitionError(Exception):
    """Raised when an invalid incident status transition is requested."""


def transition_incident_status(
    current_status: IncidentStatus, target_status: IncidentStatus
) -> IncidentStatus:
    """Validate and return the next incident status via a single state-machine function."""
    allowed = ALLOWED_TRANSITIONS.get(current_status, set())
    if target_status not in allowed:
        raise InvalidIncidentTransitionError(
            f"Cannot transition incident from {current_status.value} to {target_status.value}."
        )
    return target_status


def _bound_json_payload(data: dict[str, Any]) -> dict[str, Any]:
    """Ensure evidence JSONB stays strictly within 16 KB."""
    encoded = json.dumps(data, ensure_ascii=True, default=str).encode("utf-8")
    if len(encoded) <= MAX_EVIDENCE_JSON_BYTES:
        return json.loads(encoded.decode("utf-8"))

    # Progressively trim list values until payload fits under 16 KB.
    trimmed = json.loads(encoded.decode("utf-8"))
    for key, val in list(trimmed.items()):
        if isinstance(val, list) and len(val) > 5:
            trimmed[key] = val[:5]
            trimmed[f"{key}_truncated"] = True
            candidate = json.dumps(trimmed, ensure_ascii=True).encode("utf-8")
            if len(candidate) <= MAX_EVIDENCE_JSON_BYTES:
                return trimmed

    return {
        "truncated": True,
        "summary": str(data.get("summary", "Evidence payload trimmed to 16KB bound"))[:512],
    }


def fetch_diagnostic_events_for_evidence(settings: Settings) -> dict[str, Any]:
    """Fetch symptom-only diagnostic events from Demo Shop when an incident opens."""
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
                    "reason": f"HTTP {resp.status_code} from diagnostics endpoint",
                    "events": [],
                }
            payload = resp.json()
            raw_events = payload.get("events", []) if isinstance(payload, dict) else []
            sanitised_events = [
                {
                    k: event[k]
                    for k in DIAGNOSTIC_WHITELISTED_FIELDS
                    if isinstance(event, dict) and k in event
                }
                for event in raw_events[: settings.DIAGNOSTIC_EVENTS_EVIDENCE_LIMIT]
            ]
            return {
                "status": "available",
                "count": len(sanitised_events),
                "events": sanitised_events,
            }
    except Exception as exc:
        return {
            "status": "unavailable",
            "reason": f"{type(exc).__name__}",
            "events": [],
        }


def _next_evidence_ref(session: Session, incident_id: int) -> str | None:
    existing_refs = list(
        session.scalars(
            select(IncidentEvidence.evidence_ref).where(
                IncidentEvidence.incident_id == incident_id
            )
        ).all()
    )
    if len(existing_refs) >= MAX_EVIDENCE_PER_INCIDENT:
        return None
    max_num = 0
    for ref in existing_refs:
        if ref.startswith("EV-"):
            try:
                max_num = max(max_num, int(ref[3:]))
            except ValueError:
                pass
    return f"EV-{max_num + 1:03d}"


def _append_evidence(
    session: Session,
    *,
    incident_id: int,
    kind: EvidenceKind,
    captured_at: datetime,
    summary: str,
    data: dict[str, Any],
) -> IncidentEvidence | None:
    ref = _next_evidence_ref(session, incident_id)
    if ref is None:
        return None
    item = IncidentEvidence(
        incident_id=incident_id,
        evidence_ref=ref,
        kind=kind.value,
        captured_at=captured_at,
        summary=summary,
        data=_bound_json_payload(data),
    )
    session.add(item)
    session.flush()
    return item


def _sanitise_health_snapshot(health: HealthSnapshot | None) -> dict[str, Any]:
    if health is None or not health.reachable:
        return {"reachable": False, "status": "unavailable"}
    return {
        "reachable": True,
        "http_status": health.http_status,
        "status": health.overall_status,
        "components": health.component_statuses,
        "db_latency_ms": health.db_latency_ms,
    }


def _should_write_material_update(
    incident: Incident,
    last_event: IncidentEvent | None,
    evaluation: RuleEvaluation,
    now: datetime,
) -> bool:
    if last_event is None:
        return False
    if last_event.event_type == IncidentEventType.RECOVERY_OBSERVED.value:
        # Recovery was interrupted by a renewed violation: log immediately.
        return True
    elapsed = (now - last_event.occurred_at).total_seconds()
    if elapsed < 60.0:
        return False

    if evaluation.latest_value is None:
        return False
    prev_val = (last_event.details or {}).get("observed_value")
    if prev_val is None:
        return True
    try:
        prev_num = float(prev_val)
    except (TypeError, ValueError):
        return True
    if prev_num == 0.0:
        return evaluation.latest_value != 0.0
    return abs(evaluation.latest_value - prev_num) / abs(prev_num) >= 0.10


def process_detection_results(
    session_factory: sessionmaker[Session],
    *,
    settings: Settings,
    now: datetime,
    health: HealthSnapshot | None = None,
    diagnostics_fetcher: Callable[[Settings], dict[str, Any]] | None = None,
) -> None:
    """Evaluate all rules against stored samples and update incidents atomically."""
    diag_fn = diagnostics_fetcher or fetch_diagnostic_events_for_evidence

    with session_factory() as session:
        evaluations = evaluate_all_rules(session, settings, now)
        active_incidents = list(
            session.scalars(
                select(Incident).where(Incident.status != IncidentStatus.RESOLVED.value)
            ).all()
        )
        active_by_key = {inc.incident_key: inc for inc in active_incidents}

        # Track whether D004/D005 is active (or triggering right now) for D006 suppression.
        db_severe_active_components = {
            inc.affected_component
            for inc in active_incidents
            if inc.rule_id in ("D004", "D005")
        }
        for ev in evaluations:
            if ev.rule_id in ("D004", "D005") and ev.should_trigger:
                db_severe_active_components.add(ev.affected_component)

        for ev in evaluations:
            existing = active_by_key.get(ev.incident_key)

            if existing is None:
                if not ev.should_trigger:
                    continue
                if ev.rule_id == "D006" and ev.affected_component in db_severe_active_components:
                    continue

                incident = Incident(
                    incident_key=ev.incident_key,
                    rule_id=ev.rule_id,
                    title=ev.title,
                    description=ev.description,
                    severity=ev.severity.value,
                    status=IncidentStatus.OPEN.value,
                    affected_service=ev.affected_service,
                    affected_component=ev.affected_component,
                    started_at=now,
                    last_observed_at=now,
                    peak_value=ev.latest_value,
                    peak_at=now if ev.latest_value is not None else None,
                )
                session.add(incident)
                session.flush()

                session.add(
                    IncidentEvent(
                        incident_id=incident.id,
                        event_type=IncidentEventType.DETECTED.value,
                        message=f"Incident detected by {ev.rule_id} ({ev.rule_name}).",
                        details={
                            "rule_id": ev.rule_id,
                            "observed_value": ev.latest_value,
                            "threshold": ev.threshold,
                            "fired_signals": list(ev.fired_signals),
                        },
                        occurred_at=now,
                    )
                )

                anomaly_stats = compute_anomaly_stats(
                    session,
                    metric_name=ev.metric_name,
                    affected_service=ev.affected_service,
                    now=now,
                    observed_value=ev.latest_value,
                    threshold=ev.threshold,
                )
                _append_evidence(
                    session,
                    incident_id=incident.id,
                    kind=EvidenceKind.METRIC_WINDOW,
                    captured_at=now,
                    summary=(
                        f"{ev.metric_name} observed={ev.latest_value} vs threshold={ev.threshold} "
                        f"over {ev.sustain_seconds}s"
                    ),
                    data={
                        "metric_name": ev.metric_name,
                        "observed_value": ev.latest_value,
                        "threshold": ev.threshold,
                        "window_seconds": ev.sustain_seconds,
                        "component": ev.affected_component,
                        "fired_signals": list(ev.fired_signals),
                        "samples": ev.sustain_samples,
                        "anomaly_analysis": anomaly_stats,
                    },
                )
                _append_evidence(
                    session,
                    incident_id=incident.id,
                    kind=EvidenceKind.HEALTH_SNAPSHOT,
                    captured_at=now,
                    summary="Demo Shop component health snapshot at detection",
                    data=_sanitise_health_snapshot(health),
                )
                _append_evidence(
                    session,
                    incident_id=incident.id,
                    kind=EvidenceKind.DEPENDENCY_CONTEXT,
                    captured_at=now,
                    summary="Declared service dependency context",
                    data=DECLARED_DEPENDENCY_MAP,
                )
                diag_data = diag_fn(settings)
                _append_evidence(
                    session,
                    incident_id=incident.id,
                    kind=EvidenceKind.DIAGNOSTIC_EVENTS,
                    captured_at=now,
                    summary=(
                        f"Demo Shop diagnostic events ({diag_data.get('status', 'unavailable')})"
                    ),
                    data=diag_data,
                )
                continue

            # Update existing OPEN or ACKNOWLEDGED incident
            if ev.latest_state == SampleState.VIOLATING:
                existing.last_observed_at = now
                if ev.latest_value is not None and (
                    existing.peak_value is None or ev.latest_value > existing.peak_value
                ):
                    existing.peak_value = ev.latest_value
                    existing.peak_at = now

                last_event = session.scalar(
                    select(IncidentEvent)
                    .where(IncidentEvent.incident_id == existing.id)
                    .order_by(IncidentEvent.occurred_at.desc(), IncidentEvent.id.desc())
                    .limit(1)
                )
                if _should_write_material_update(existing, last_event, ev, now):
                    interrupted = (
                        last_event is not None
                        and last_event.event_type
                        == IncidentEventType.RECOVERY_OBSERVED.value
                    )
                    session.add(
                        IncidentEvent(
                            incident_id=existing.id,
                            event_type=IncidentEventType.UPDATED.value,
                            message=(
                                "Recovery interrupted by renewed rule violation."
                                if interrupted
                                else "Ongoing violation recorded with material value change."
                            ),
                            details={
                                "observed_value": ev.latest_value,
                                "threshold": ev.threshold,
                                "fired_signals": list(ev.fired_signals),
                                "recovery_interrupted": interrupted,
                            },
                            occurred_at=now,
                        )
                    )

            elif ev.latest_state == SampleState.CLEAR:
                if ev.should_resolve:
                    current_status = IncidentStatus(existing.status)
                    next_status = transition_incident_status(
                        current_status, IncidentStatus.RESOLVED
                    )
                    existing.status = next_status.value
                    existing.resolved_at = now
                    session.add(
                        IncidentEvent(
                            incident_id=existing.id,
                            event_type=IncidentEventType.RESOLVED.value,
                            message=(
                                f"Incident resolved after {ev.recovery_seconds:.0f}s clean recovery window."
                            ),
                            details={
                                "observed_value": ev.latest_value,
                                "recovery_seconds": ev.recovery_seconds,
                            },
                            occurred_at=now,
                        )
                    )
                    _append_evidence(
                        session,
                        incident_id=existing.id,
                        kind=EvidenceKind.RECOVERY,
                        captured_at=now,
                        summary=f"Clean recovery confirmed over {ev.recovery_seconds:.0f}s",
                        data={
                            "metric_name": ev.metric_name,
                            "observed_value": ev.latest_value,
                            "threshold": ev.threshold,
                            "recovery_seconds": ev.recovery_seconds,
                            "samples": ev.recovery_samples,
                        },
                    )
                else:
                    last_event = session.scalar(
                        select(IncidentEvent)
                        .where(IncidentEvent.incident_id == existing.id)
                        .order_by(
                            IncidentEvent.occurred_at.desc(), IncidentEvent.id.desc()
                        )
                        .limit(1)
                    )
                    if (
                        last_event is None
                        or last_event.event_type
                        != IncidentEventType.RECOVERY_OBSERVED.value
                    ):
                        session.add(
                            IncidentEvent(
                                incident_id=existing.id,
                                event_type=IncidentEventType.RECOVERY_OBSERVED.value,
                                message="First clear sample observed; confirming recovery window.",
                                details={
                                    "observed_value": ev.latest_value,
                                    "threshold": ev.threshold,
                                },
                                occurred_at=now,
                            )
                        )

        session.commit()


def acknowledge_incident(
    session: Session,
    *,
    incident_id: int,
    acknowledged_by: str | None,
    now: datetime,
) -> Incident:
    """Acknowledge an OPEN incident or return idempotently if already ACKNOWLEDGED."""
    incident = session.scalar(select(Incident).where(Incident.id == incident_id))
    if incident is None:
        raise IncidentNotFoundError(f"Incident {incident_id} not found.")

    current_status = IncidentStatus(incident.status)
    if current_status == IncidentStatus.ACKNOWLEDGED:
        return incident

    next_status = transition_incident_status(current_status, IncidentStatus.ACKNOWLEDGED)
    incident.status = next_status.value
    incident.acknowledged_at = now
    incident.acknowledged_by = (acknowledged_by or "operator").strip()[:64] or "operator"

    session.add(
        IncidentEvent(
            incident_id=incident.id,
            event_type=IncidentEventType.ACKNOWLEDGED.value,
            message=f"Incident acknowledged by {incident.acknowledged_by}.",
            details={"acknowledged_by": incident.acknowledged_by},
            occurred_at=now,
        )
    )
    session.commit()
    session.refresh(incident)
    return incident
