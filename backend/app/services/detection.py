"""Pure rule registry and threshold-based anomaly detection over stored metric_samples."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum
import math
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.incident import IncidentSeverity
from app.models.metric_sample import MetricSample


class SampleState(str, Enum):
    VIOLATING = "VIOLATING"
    CLEAR = "CLEAR"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class EvaluatedSample:
    collected_at: datetime
    state: SampleState
    value: float | None = None
    fired_signals: tuple[str, ...] = ()


@dataclass(frozen=True)
class RuleEvaluation:
    """Pure evaluation output for a single (rule, service, component) target."""

    rule_id: str
    rule_name: str
    severity: IncidentSeverity
    affected_service: str
    affected_component: str
    incident_key: str
    title: str
    description: str
    metric_name: str
    threshold: float
    sustain_seconds: float
    recovery_seconds: float
    should_trigger: bool
    should_resolve: bool
    latest_state: SampleState
    latest_value: float | None
    fired_signals: tuple[str, ...]
    sustain_samples: list[dict[str, Any]] = field(default_factory=list)
    recovery_samples: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class DetectionRule:
    """Registered detection rule descriptor."""

    id: str
    name: str
    severity: IncidentSeverity
    sustain_seconds_fn: Callable[[Settings], float]
    evaluate_fn: Callable[[Session, Settings, datetime], list[RuleEvaluation]]


def _fetch_series(
    session: Session,
    *,
    metric_name: str,
    window_start: datetime,
    now: datetime,
    label_filter: dict[str, str] | None = None,
) -> list[MetricSample]:
    stmt = (
        select(MetricSample)
        .where(
            MetricSample.metric_name == metric_name,
            MetricSample.collected_at >= window_start,
            MetricSample.collected_at <= now,
        )
        .order_by(MetricSample.collected_at.asc(), MetricSample.id.asc())
    )
    rows = list(session.scalars(stmt).all())
    if not label_filter:
        return rows
    return [
        row
        for row in rows
        if all(row.labels.get(k) == v for k, v in label_filter.items())
    ]


def _serialize_samples(samples: list[EvaluatedSample]) -> list[dict[str, Any]]:
    return [
        {
            "collected_at": item.collected_at.isoformat(),
            "state": item.state.value,
            "value": item.value,
            **(
                {"fired_signals": list(item.fired_signals)}
                if item.fired_signals
                else {}
            ),
        }
        for item in samples[-20:]
    ]


def _build_evaluation(
    *,
    rule_id: str,
    rule_name: str,
    severity: IncidentSeverity,
    affected_service: str,
    affected_component: str,
    title: str,
    description: str,
    metric_name: str,
    threshold: float,
    sustain_seconds: float,
    settings: Settings,
    all_evaluated: list[EvaluatedSample],
    now: datetime,
) -> RuleEvaluation:
    min_samples = settings.DETECTION_MIN_SAMPLES
    sustain_start = now - timedelta(seconds=sustain_seconds)
    recovery_start = now - timedelta(seconds=settings.RECOVERY_CONFIRM_SECONDS)

    sustain_window = [s for s in all_evaluated if s.collected_at >= sustain_start]
    recovery_window = [s for s in all_evaluated if s.collected_at >= recovery_start]

    should_trigger = (
        len(sustain_window) >= min_samples
        and all(s.state == SampleState.VIOLATING for s in sustain_window)
    )
    should_resolve = (
        len(recovery_window) >= min_samples
        and all(s.state == SampleState.CLEAR for s in recovery_window)
    )

    latest = all_evaluated[-1] if all_evaluated else None
    return RuleEvaluation(
        rule_id=rule_id,
        rule_name=rule_name,
        severity=severity,
        affected_service=affected_service,
        affected_component=affected_component,
        incident_key=f"{rule_id}:{affected_service}:{affected_component}",
        title=title,
        description=description,
        metric_name=metric_name,
        threshold=threshold,
        sustain_seconds=sustain_seconds,
        recovery_seconds=settings.RECOVERY_CONFIRM_SECONDS,
        should_trigger=should_trigger,
        should_resolve=should_resolve,
        latest_state=latest.state if latest else SampleState.UNKNOWN,
        latest_value=latest.value if latest else None,
        fired_signals=latest.fired_signals if latest else (),
        sustain_samples=_serialize_samples(sustain_window),
        recovery_samples=_serialize_samples(recovery_window),
    )


def _eval_d001(
    session: Session, settings: Settings, now: datetime
) -> list[RuleEvaluation]:
    sustain = settings.DETECTION_UNAVAILABLE_SUSTAIN_SECONDS
    lookback = max(sustain, settings.RECOVERY_CONFIRM_SECONDS)
    rows = _fetch_series(
        session,
        metric_name="demo_shop_up",
        window_start=now - timedelta(seconds=lookback),
        now=now,
    )
    evaluated = [
        EvaluatedSample(
            collected_at=r.collected_at,
            state=(
                SampleState.UNKNOWN
                if r.value is None
                else (SampleState.VIOLATING if r.value == 0.0 else SampleState.CLEAR)
            ),
            value=r.value,
        )
        for r in rows
    ]
    return [
        _build_evaluation(
            rule_id="D001",
            rule_name="Demo Shop Unreachable",
            severity=IncidentSeverity.CRITICAL,
            affected_service="demo-shop",
            affected_component="demo-shop",
            title="Demo Shop service unreachable",
            description="Demo Shop /api/v1/health could not be reached across sustain window.",
            metric_name="demo_shop_up",
            threshold=1.0,
            sustain_seconds=sustain,
            settings=settings,
            all_evaluated=evaluated,
            now=now,
        )
    ]


def _eval_d002(
    session: Session, settings: Settings, now: datetime
) -> list[RuleEvaluation]:
    sustain = settings.DETECTION_SUSTAIN_SECONDS
    lookback = max(sustain, settings.RECOVERY_CONFIRM_SECONDS)
    threshold = settings.DETECTION_ERROR_RATE_THRESHOLD
    results: list[RuleEvaluation] = []

    for service in ("product-api", "payment-api"):
        component = service.replace("-", "_")
        rows = _fetch_series(
            session,
            metric_name="http_error_rate",
            window_start=now - timedelta(seconds=lookback),
            now=now,
            label_filter={"service": service},
        )
        evaluated = [
            EvaluatedSample(
                collected_at=r.collected_at,
                state=(
                    SampleState.UNKNOWN
                    if r.value is None
                    else (
                        SampleState.VIOLATING
                        if r.value > threshold
                        else SampleState.CLEAR
                    )
                ),
                value=r.value,
            )
            for r in rows
        ]
        results.append(
            _build_evaluation(
                rule_id="D002",
                rule_name="High HTTP Error Rate",
                severity=IncidentSeverity.HIGH,
                affected_service=service,
                affected_component=component,
                title=f"High HTTP 5xx error rate on {service}",
                description=f"{service} HTTP 5xx ratio exceeded {threshold:.0%}.",
                metric_name="http_error_rate",
                threshold=threshold,
                sustain_seconds=sustain,
                settings=settings,
                all_evaluated=evaluated,
                now=now,
            )
        )
    return results


def _eval_d003(
    session: Session, settings: Settings, now: datetime
) -> list[RuleEvaluation]:
    sustain = settings.DETECTION_SUSTAIN_SECONDS
    lookback = max(sustain, settings.RECOVERY_CONFIRM_SECONDS)
    threshold = settings.DETECTION_LATENCY_P95_THRESHOLD_SECONDS
    results: list[RuleEvaluation] = []

    for service in ("product-api", "payment-api"):
        component = service.replace("-", "_")
        rows = _fetch_series(
            session,
            metric_name="http_latency_p95_seconds",
            window_start=now - timedelta(seconds=lookback),
            now=now,
            label_filter={"service": service},
        )
        evaluated = [
            EvaluatedSample(
                collected_at=r.collected_at,
                state=(
                    SampleState.UNKNOWN
                    if r.value is None
                    else (
                        SampleState.VIOLATING
                        if r.value > threshold
                        else SampleState.CLEAR
                    )
                ),
                value=r.value,
            )
            for r in rows
        ]
        results.append(
            _build_evaluation(
                rule_id="D003",
                rule_name="High Response Latency",
                severity=IncidentSeverity.MEDIUM,
                affected_service=service,
                affected_component=component,
                title=f"High p95 response latency on {service}",
                description=f"{service} p95 HTTP latency exceeded {threshold:.2f}s.",
                metric_name="http_latency_p95_seconds",
                threshold=threshold,
                sustain_seconds=sustain,
                settings=settings,
                all_evaluated=evaluated,
                now=now,
            )
        )
    return results


def _eval_d004(
    session: Session, settings: Settings, now: datetime
) -> list[RuleEvaluation]:
    sustain = settings.DETECTION_SUSTAIN_SECONDS
    lookback = max(sustain, settings.RECOVERY_CONFIRM_SECONDS)
    window_start = now - timedelta(seconds=lookback)
    query_threshold_s = settings.DETECTION_DB_LATENCY_THRESHOLD_SECONDS
    probe_threshold_ms = query_threshold_s * 1000.0

    query_rows = _fetch_series(
        session,
        metric_name="db_query_latency_p95_seconds",
        window_start=window_start,
        now=now,
    )
    probe_rows = _fetch_series(
        session,
        metric_name="db_health_latency_ms",
        window_start=window_start,
        now=now,
    )

    by_ts: dict[datetime, dict[str, float | None]] = {}
    for row in query_rows:
        by_ts.setdefault(row.collected_at, {})["query_p95_s"] = row.value
    for row in probe_rows:
        by_ts.setdefault(row.collected_at, {})["health_ms"] = row.value

    evaluated: list[EvaluatedSample] = []
    for ts in sorted(by_ts.keys()):
        pair = by_ts[ts]
        q_val = pair.get("query_p95_s")
        p_val = pair.get("health_ms")

        if q_val is None and p_val is None:
            evaluated.append(EvaluatedSample(collected_at=ts, state=SampleState.UNKNOWN))
            continue

        fired: list[str] = []
        if q_val is not None and q_val > query_threshold_s:
            fired.append("db_query_latency_p95_seconds")
        if p_val is not None and p_val > probe_threshold_ms:
            fired.append("db_health_latency_ms")

        # Express primary observed value in seconds for consistent threshold comparison.
        normalized_vals = [
            v
            for v in (
                q_val,
                (p_val / 1000.0) if p_val is not None else None,
            )
            if v is not None
        ]
        observed = max(normalized_vals) if normalized_vals else None

        if fired:
            evaluated.append(
                EvaluatedSample(
                    collected_at=ts,
                    state=SampleState.VIOLATING,
                    value=observed,
                    fired_signals=tuple(fired),
                )
            )
        else:
            evaluated.append(
                EvaluatedSample(
                    collected_at=ts,
                    state=SampleState.CLEAR,
                    value=observed,
                )
            )

    return [
        _build_evaluation(
            rule_id="D004",
            rule_name="Database Latency",
            severity=IncidentSeverity.HIGH,
            affected_service="demo-shop",
            affected_component="database",
            title="High Demo Shop database latency",
            description=(
                f"Database latency exceeded {query_threshold_s:.2f}s "
                f"(query p95 > {query_threshold_s:.2f}s or health probe > {probe_threshold_ms:.0f}ms)."
            ),
            metric_name="db_query_latency_p95_seconds / db_health_latency_ms",
            threshold=query_threshold_s,
            sustain_seconds=sustain,
            settings=settings,
            all_evaluated=evaluated,
            now=now,
        )
    ]


def _eval_d005(
    session: Session, settings: Settings, now: datetime
) -> list[RuleEvaluation]:
    sustain = settings.DETECTION_UNAVAILABLE_SUSTAIN_SECONDS
    lookback = max(sustain, settings.RECOVERY_CONFIRM_SECONDS)
    rows = _fetch_series(
        session,
        metric_name="component_health",
        window_start=now - timedelta(seconds=lookback),
        now=now,
        label_filter={"component": "database"},
    )
    evaluated = [
        EvaluatedSample(
            collected_at=r.collected_at,
            state=(
                SampleState.UNKNOWN
                if r.value is None
                else (SampleState.VIOLATING if r.value == 0.0 else SampleState.CLEAR)
            ),
            value=r.value,
        )
        for r in rows
    ]
    return [
        _build_evaluation(
            rule_id="D005",
            rule_name="Database Unavailable",
            severity=IncidentSeverity.CRITICAL,
            affected_service="demo-shop",
            affected_component="database",
            title="Demo Shop database unavailable",
            description="Demo Shop reported component_health{database} == unavailable (0).",
            metric_name="component_health",
            threshold=1.0,
            sustain_seconds=sustain,
            settings=settings,
            all_evaluated=evaluated,
            now=now,
        )
    ]


def _eval_d006(
    session: Session, settings: Settings, now: datetime
) -> list[RuleEvaluation]:
    sustain = settings.DETECTION_SUSTAIN_SECONDS
    lookback = max(sustain, settings.RECOVERY_CONFIRM_SECONDS)
    results: list[RuleEvaluation] = []

    component_to_service = {
        "product_api": "product-api",
        "payment_api": "payment-api",
        "database": "demo-shop",
    }

    for component, service in component_to_service.items():
        rows = _fetch_series(
            session,
            metric_name="component_health",
            window_start=now - timedelta(seconds=lookback),
            now=now,
            label_filter={"component": component},
        )
        evaluated = [
            EvaluatedSample(
                collected_at=r.collected_at,
                state=(
                    SampleState.UNKNOWN
                    if r.value is None
                    else (
                        SampleState.VIOLATING
                        if r.value == 1.0
                        else SampleState.CLEAR
                    )
                ),
                value=r.value,
            )
            for r in rows
        ]
        results.append(
            _build_evaluation(
                rule_id="D006",
                rule_name="Component Degraded",
                severity=IncidentSeverity.LOW,
                affected_service=service,
                affected_component=component,
                title=f"Demo Shop component {component} degraded",
                description=f"component_health{{{component}}} reported degraded (1).",
                metric_name="component_health",
                threshold=2.0,
                sustain_seconds=sustain,
                settings=settings,
                all_evaluated=evaluated,
                now=now,
            )
        )
    return results


RULE_REGISTRY: tuple[DetectionRule, ...] = (
    DetectionRule(
        id="D001",
        name="Demo Shop Unreachable",
        severity=IncidentSeverity.CRITICAL,
        sustain_seconds_fn=lambda s: s.DETECTION_UNAVAILABLE_SUSTAIN_SECONDS,
        evaluate_fn=_eval_d001,
    ),
    DetectionRule(
        id="D002",
        name="High HTTP Error Rate",
        severity=IncidentSeverity.HIGH,
        sustain_seconds_fn=lambda s: s.DETECTION_SUSTAIN_SECONDS,
        evaluate_fn=_eval_d002,
    ),
    DetectionRule(
        id="D003",
        name="High Response Latency",
        severity=IncidentSeverity.MEDIUM,
        sustain_seconds_fn=lambda s: s.DETECTION_SUSTAIN_SECONDS,
        evaluate_fn=_eval_d003,
    ),
    DetectionRule(
        id="D004",
        name="Database Latency",
        severity=IncidentSeverity.HIGH,
        sustain_seconds_fn=lambda s: s.DETECTION_SUSTAIN_SECONDS,
        evaluate_fn=_eval_d004,
    ),
    DetectionRule(
        id="D005",
        name="Database Unavailable",
        severity=IncidentSeverity.CRITICAL,
        sustain_seconds_fn=lambda s: s.DETECTION_UNAVAILABLE_SUSTAIN_SECONDS,
        evaluate_fn=_eval_d005,
    ),
    DetectionRule(
        id="D006",
        name="Component Degraded",
        severity=IncidentSeverity.LOW,
        sustain_seconds_fn=lambda s: s.DETECTION_SUSTAIN_SECONDS,
        evaluate_fn=_eval_d006,
    ),
    DetectionRule(
        id="D007",
        name="Database Connection Pool Pressure",
        severity=IncidentSeverity.HIGH,
        sustain_seconds_fn=lambda s: s.DETECTION_SUSTAIN_SECONDS,
        evaluate_fn=lambda session, settings, now: _eval_d007(session, settings, now),
    ),
)


def _eval_d007(
    session: Session, settings: Settings, now: datetime
) -> list[RuleEvaluation]:
    sustain = settings.DETECTION_SUSTAIN_SECONDS
    lookback = max(sustain, settings.RECOVERY_CONFIRM_SECONDS)
    threshold = settings.DETECTION_DB_POOL_UTILIZATION_THRESHOLD
    rows = _fetch_series(
        session,
        metric_name="db_pool_utilization_ratio",
        window_start=now - timedelta(seconds=lookback),
        now=now,
    )
    evaluated = [
        EvaluatedSample(
            collected_at=r.collected_at,
            state=(
                SampleState.UNKNOWN
                if r.value is None
                else (
                    SampleState.VIOLATING
                    if r.value >= threshold
                    else SampleState.CLEAR
                )
            ),
            value=r.value,
        )
        for r in rows
    ]
    return [
        _build_evaluation(
            rule_id="D007",
            rule_name="Database Connection Pool Pressure",
            severity=IncidentSeverity.HIGH,
            affected_service="demo-shop",
            affected_component="database",
            title="High Demo Shop DB connection pool pressure",
            description=(
                f"Demo Shop SQLAlchemy connection pool utilization exceeded {threshold:.0%}."
            ),
            metric_name="db_pool_utilization_ratio",
            threshold=threshold,
            sustain_seconds=sustain,
            settings=settings,
            all_evaluated=evaluated,
            now=now,
        )
    ]


def compute_anomaly_stats(
    session: Session,
    *,
    metric_name: str,
    affected_service: str,
    now: datetime,
    observed_value: float | None,
    threshold: float,
) -> dict[str, Any]:
    """Compute statistical baseline, Z-score, and normalized isolation distance over stored samples."""
    lookup_name = (
        "db_query_latency_p95_seconds"
        if " / " in metric_name
        else metric_name
    )
    label_filter = (
        {"service": affected_service}
        if affected_service in ("product-api", "payment-api")
        and lookup_name.startswith("http_")
        else None
    )
    baseline_rows = _fetch_series(
        session,
        metric_name=lookup_name,
        window_start=now - timedelta(minutes=20),
        now=now - timedelta(seconds=20),
        label_filter=label_filter,
    )
    vals = [float(r.value) for r in baseline_rows if r.value is not None]
    if not vals:
        baseline_mean = None
        baseline_std = None
        z_score = None
    else:
        baseline_mean = sum(vals) / len(vals)
        variance = sum((v - baseline_mean) ** 2 for v in vals) / len(vals)
        baseline_std = math.sqrt(variance)
        z_score = (
            (observed_value - baseline_mean) / max(baseline_std, 1e-4)
            if observed_value is not None
            else None
        )

    # Normalized multi-feature statistical deviation score (0.0 - 1.0)
    ratio_signal = (
        abs(observed_value) / max(abs(threshold), 1e-4)
        if observed_value is not None
        else 0.0
    )
    z_signal = min(1.0, abs(z_score) / 6.0) if z_score is not None else 0.0
    combined = min(1.0, round(0.55 * min(1.0, ratio_signal / 2.0) + 0.45 * z_signal, 4))

    return {
        "detection_method": "threshold + statistical_zscore",
        "baseline_samples": len(vals),
        "baseline_mean": round(baseline_mean, 4) if baseline_mean is not None else None,
        "baseline_std": round(baseline_std, 4) if baseline_std is not None else None,
        "z_score": round(z_score, 2) if z_score is not None else None,
        "anomaly_score": combined,
    }


def evaluate_all_rules(
    session: Session, settings: Settings, now: datetime
) -> list[RuleEvaluation]:
    """Evaluate all registered rules purely from stored metric_samples."""
    evaluations: list[RuleEvaluation] = []
    for rule in RULE_REGISTRY:
        evaluations.extend(rule.evaluate_fn(session, settings, now))
    return evaluations
