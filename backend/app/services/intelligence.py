"""Advisory incident learning, statistics, statistical early warnings, and insight refresh."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import statistics
from collections import Counter
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, sessionmaker

from app.core.config import Settings
from app.models.incident import Incident, IncidentStatus
from app.models.intelligence import (
    InsightLevel,
    InsightStatus,
    InsightType,
    OperationalInsight,
)
from app.models.investigation import Investigation, InvestigationStatus
from app.models.metric_sample import MetricSample
from app.models.recovery import (
    RecoveryExecution,
    RecoveryExecutionStatus,
    RecoveryPlan,
    RecoveryVerification,
    RecoveryVerificationStatus,
)
from app.services.clock import Clock, SystemClock
from app.services.recovery_service import (
    RecoveryConflictError,
    RecoveryNotFoundError,
    verify_operator_token,
)

logger = logging.getLogger(__name__)

_TOKEN_PATTERN = re.compile(r"[a-z0-9_]{3,}")
_IGNORED_TOKENS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "from",
        "was",
        "were",
        "are",
        "not",
        "but",
        "into",
        "over",
        "demo",
        "shop",
        "service",
        "incident",
        "fault",
        "failure",
        "lab",
        "pg_sleep",
        "f001",
        "f002",
        "f003",
        "f004",
        "f005",
        "f006",
    }
)


def _extract_sanitised_tokens(text: str) -> set[str]:
    if not text:
        return set()
    return {
        tok
        for tok in _TOKEN_PATTERN.findall(text.lower())
        if tok not in _IGNORED_TOKENS and not re.fullmatch(r"f00[1-6]", tok)
    }


def _latest_verification_for_exec(
    runs: list[RecoveryVerification],
) -> RecoveryVerification | None:
    if not runs:
        return None
    return max(runs, key=lambda r: (r.run_number, r.id))


def _data_label(executed: int, finished_verifications: int) -> str:
    if executed == 0 or finished_verifications == 0:
        return "no data" if finished_verifications == 0 and executed == 0 else "limited data" if executed < 5 else "no data"
    if executed < 5 or finished_verifications < 5:
        return "limited data"
    return "sufficient"


def compute_similar_and_recurrence(
    session: Session,
    settings: Settings,
    *,
    incident_id: int,
    now: datetime,
    limit: int = 10,
) -> dict[str, Any]:
    """Compute explainable weighted similarity and recurrence count for one incident."""
    target = session.scalar(select(Incident).where(Incident.id == incident_id))
    if target is None:
        raise RecoveryNotFoundError(f"Incident {incident_id} not found.")

    window_h = settings.INTELLIGENCE_RECURRENCE_WINDOW_HOURS
    rec_cutoff = target.started_at - timedelta(hours=window_h)
    rec_upper = max(now, target.started_at)

    # Bounded query of up to 200 recent incidents
    all_recent = list(
        session.scalars(
            select(Incident)
            .order_by(desc(Incident.started_at), desc(Incident.id))
            .limit(200)
        ).all()
    )

    recurrence_count = sum(
        1
        for inc in all_recent
        if inc.rule_id == target.rule_id
        and inc.affected_service == target.affected_service
        and rec_cutoff <= inc.started_at <= rec_upper
    )
    is_recurring = recurrence_count >= 2

    candidates = [inc for inc in all_recent if inc.id != target.id]
    if not candidates:
        return {
            "incident_id": target.id,
            "rule_id": target.rule_id,
            "affected_service": target.affected_service,
            "is_recurring": is_recurring,
            "recurrence_count": recurrence_count,
            "recurrence_window_hours": window_h,
            "similar_incidents": [],
        }

    inc_ids = [target.id] + [c.id for c in candidates]
    inv_rows = list(
        session.scalars(
            select(Investigation)
            .where(
                Investigation.incident_id.in_(inc_ids),
                Investigation.status == InvestigationStatus.COMPLETED.value,
            )
            .order_by(desc(Investigation.completed_at), desc(Investigation.id))
        ).all()
    )
    latest_inv_by_inc: dict[int, Investigation] = {}
    for inv in inv_rows:
        latest_inv_by_inc.setdefault(inv.incident_id, inv)

    plan_rows = list(
        session.scalars(
            select(RecoveryPlan)
            .options(joinedload(RecoveryPlan.execution))
            .where(RecoveryPlan.incident_id.in_([c.id for c in candidates]))
            .order_by(desc(RecoveryPlan.created_at), desc(RecoveryPlan.id))
        )
        .unique()
        .all()
    )
    latest_plan_by_inc: dict[int, RecoveryPlan] = {}
    latest_exec_by_inc: dict[int, RecoveryExecution] = {}
    for plan in plan_rows:
        latest_plan_by_inc.setdefault(plan.incident_id, plan)
        if plan.execution is not None and plan.incident_id not in latest_exec_by_inc:
            latest_exec_by_inc[plan.incident_id] = plan.execution

    def _incident_tokens(inc: Incident) -> set[str]:
        parts = [inc.title, inc.description]
        inv = latest_inv_by_inc.get(inc.id)
        if inv and isinstance(inv.report, dict):
            parts.append(str(inv.report.get("summary", "")))
            assess = inv.report.get("assessment")
            if isinstance(assess, dict):
                parts.append(str(assess.get("what_happened", "")))
        return _extract_sanitised_tokens(" ".join(parts))

    target_tokens = _incident_tokens(target)
    scored: list[dict[str, Any]] = []

    for cand in candidates:
        score = 0.0
        factors: list[str] = []

        if cand.rule_id == target.rule_id:
            score += 0.45
            factors.append(f"same rule ({cand.rule_id}: +0.45)")
        if cand.affected_service == target.affected_service:
            score += 0.30
            factors.append(f"same service ({cand.affected_service}: +0.30)")
        if cand.affected_component == target.affected_component:
            score += 0.10
            factors.append(f"same component ({cand.affected_component}: +0.10)")
        if cand.severity == target.severity:
            score += 0.05
            factors.append(f"same severity ({cand.severity}: +0.05)")

        cand_tokens = _incident_tokens(cand)
        if target_tokens and cand_tokens:
            inter = target_tokens & cand_tokens
            union = target_tokens | cand_tokens
            if inter and union:
                kw_weight = round(0.10 * (len(inter) / len(union)), 3)
                if kw_weight > 0:
                    score += kw_weight
                    factors.append(
                        f"finding keywords overlap ({len(inter)} terms: +{kw_weight:.2f})"
                    )

        score = round(min(score, 1.0), 3)
        if score < 0.20:
            continue

        exec_row = latest_exec_by_inc.get(cand.id)
        plan_row = latest_plan_by_inc.get(cand.id)
        res_secs = (
            round((cand.resolved_at - cand.started_at).total_seconds(), 2)
            if cand.resolved_at is not None
            else None
        )
        scored.append(
            {
                "incident_id": cand.id,
                "title": cand.title,
                "rule_id": cand.rule_id,
                "affected_service": cand.affected_service,
                "affected_component": cand.affected_component,
                "status": cand.status,
                "started_at": cand.started_at,
                "score": score,
                "matching_factors": factors,
                "recovery_action": (
                    exec_row.action
                    if exec_row is not None
                    else (plan_row.action if plan_row is not None else None)
                ),
                "execution_status": exec_row.status if exec_row is not None else None,
                "verification_status": (
                    exec_row.verification_status if exec_row is not None else None
                ),
                "resolution_seconds": res_secs,
            }
        )

    scored.sort(key=lambda item: (-item["score"], -item["started_at"].timestamp()))
    return {
        "incident_id": target.id,
        "rule_id": target.rule_id,
        "affected_service": target.affected_service,
        "is_recurring": is_recurring,
        "recurrence_count": recurrence_count,
        "recurrence_window_hours": window_h,
        "similar_incidents": scored[:limit],
    }


def compute_recovery_effectiveness(session: Session) -> dict[str, Any]:
    """Aggregate recovery effectiveness by (action, service) counting each execution once."""
    rows = list(
        session.execute(
            select(RecoveryExecution, Incident)
            .join(Incident, RecoveryExecution.incident_id == Incident.id)
            .options(joinedload(RecoveryExecution.verifications))
            .order_by(desc(RecoveryExecution.created_at), desc(RecoveryExecution.id))
            .limit(500)
        )
        .unique()
        .all()
    )

    groups: dict[tuple[str, str], dict[str, Any]] = {}
    for exec_row, inc in rows:
        key = (exec_row.action, inc.affected_service)
        bucket = groups.setdefault(
            key,
            {
                "action": exec_row.action,
                "service": inc.affected_service,
                "executed": 0,
                "execution_succeeded": 0,
                "verified": 0,
                "failed": 0,
                "inconclusive_or_timed_out": 0,
                "pending": 0,
                "resolved_durations_by_inc": {},
            },
        )
        bucket["executed"] += 1
        if exec_row.status == RecoveryExecutionStatus.SUCCEEDED.value:
            bucket["execution_succeeded"] += 1

        latest_ver = _latest_verification_for_exec(list(exec_row.verifications or []))
        if latest_ver is not None:
            vstatus = latest_ver.status
            if vstatus == RecoveryVerificationStatus.VERIFIED.value:
                bucket["verified"] += 1
            elif vstatus == RecoveryVerificationStatus.FAILED.value:
                bucket["failed"] += 1
            elif vstatus in (
                RecoveryVerificationStatus.INCONCLUSIVE.value,
                RecoveryVerificationStatus.TIMED_OUT.value,
            ):
                bucket["inconclusive_or_timed_out"] += 1
            elif vstatus in (
                RecoveryVerificationStatus.PENDING.value,
                RecoveryVerificationStatus.VERIFYING.value,
            ):
                bucket["pending"] += 1

        if inc.resolved_at is not None:
            bucket["resolved_durations_by_inc"][inc.id] = (
                inc.resolved_at - inc.started_at
            ).total_seconds()

    items: list[dict[str, Any]] = []
    for (_action, _service), b in sorted(groups.items()):
        executed = b["executed"]
        exec_succ = b["execution_succeeded"]
        finished = b["verified"] + b["failed"] + b["inconclusive_or_timed_out"]
        verified_rate = round(b["verified"] / finished, 4) if finished > 0 else None
        exec_rate = round(exec_succ / executed, 4) if executed > 0 else None
        label = (
            "no data"
            if finished == 0
            else ("limited data" if executed < 5 or finished < 5 else "sufficient")
        )
        durations = list(b["resolved_durations_by_inc"].values())
        avg_res = (
            round(sum(durations) / len(durations), 2) if durations else None
        )
        items.append(
            {
                "action": b["action"],
                "service": b["service"],
                "executed": executed,
                "execution_succeeded": exec_succ,
                "execution_success_rate": exec_rate,
                "verified": b["verified"],
                "failed": b["failed"],
                "inconclusive_or_timed_out": b["inconclusive_or_timed_out"],
                "pending": b["pending"],
                "finished_verifications": finished,
                "verified_rate": verified_rate,
                "data_label": label,
                "avg_resolution_seconds": avg_res,
            }
        )

    return {"total_executions": len(rows), "items": items}


def compute_service_summaries(
    session: Session, settings: Settings, *, now: datetime
) -> dict[str, Any]:
    """Compute per-service incident counts, recurrences, resolution stats, and risk level."""
    window_h = settings.INTELLIGENCE_RECURRENCE_WINDOW_HOURS
    rec_cutoff = now - timedelta(hours=window_h)

    incidents = list(
        session.scalars(
            select(Incident)
            .order_by(desc(Incident.started_at), desc(Incident.id))
            .limit(500)
        ).all()
    )
    if not incidents:
        return {"recurrence_window_hours": window_h, "items": []}

    exec_rows = list(
        session.scalars(
            select(RecoveryExecution)
            .options(joinedload(RecoveryExecution.verifications))
            .order_by(desc(RecoveryExecution.created_at), desc(RecoveryExecution.id))
            .limit(500)
        )
        .unique()
        .all()
    )
    inc_service = {inc.id: inc.affected_service for inc in incidents}

    by_service: dict[str, list[Incident]] = {}
    for inc in incidents:
        by_service.setdefault(inc.affected_service, []).append(inc)

    ver_by_service: dict[str, list[RecoveryVerification]] = {}
    for ex in exec_rows:
        svc = inc_service.get(ex.incident_id)
        if svc is None:
            continue
        latest_ver = _latest_verification_for_exec(list(ex.verifications or []))
        if latest_ver is not None and latest_ver.status in (
            RecoveryVerificationStatus.VERIFIED.value,
            RecoveryVerificationStatus.FAILED.value,
            RecoveryVerificationStatus.INCONCLUSIVE.value,
            RecoveryVerificationStatus.TIMED_OUT.value,
        ):
            ver_by_service.setdefault(svc, []).append(latest_ver)

    items: list[dict[str, Any]] = []
    for service, svc_incs in sorted(by_service.items()):
        rule_counts = Counter(inc.rule_id for inc in svc_incs)
        most_common_rule = sorted(
            rule_counts.items(), key=lambda pair: (-pair[1], pair[0])
        )[0][0]

        recent_rule_counts = Counter(
            inc.rule_id for inc in svc_incs if inc.started_at >= rec_cutoff
        )
        recurrences = sum(max(0, cnt - 1) for cnt in recent_rule_counts.values() if cnt >= 2)

        durations = [
            (inc.resolved_at - inc.started_at).total_seconds()
            for inc in svc_incs
            if inc.resolved_at is not None
        ]
        avg_res = round(sum(durations) / len(durations), 2) if durations else None
        med_res = round(statistics.median(durations), 2) if durations else None

        finished_vers = ver_by_service.get(service, [])
        verified_count = sum(
            1
            for v in finished_vers
            if v.status == RecoveryVerificationStatus.VERIFIED.value
        )
        finished_cnt = len(finished_vers)
        verified_rate = (
            round(verified_count / finished_cnt, 4) if finished_cnt > 0 else None
        )
        label = (
            "no data"
            if len(svc_incs) == 0
            else ("limited data" if len(svc_incs) < 5 else "sufficient")
        )

        # Threshold-based explainable risk level (no uptime claims)
        risk_reasons: list[str] = []
        active_high_crit = any(
            inc.status != IncidentStatus.RESOLVED.value
            and inc.severity in ("HIGH", "CRITICAL")
            for inc in svc_incs
        )
        active_any = any(
            inc.status != IncidentStatus.RESOLVED.value for inc in svc_incs
        )

        high_hit = False
        mod_hit = False
        if active_high_crit:
            high_hit = True
            risk_reasons.append("Active HIGH/CRITICAL incident unresolved.")
        if len(svc_incs) >= settings.INTELLIGENCE_SERVICE_HIGH_RISK_INCIDENTS:
            high_hit = True
            risk_reasons.append(
                f"Incident count ({len(svc_incs)}) >= {settings.INTELLIGENCE_SERVICE_HIGH_RISK_INCIDENTS}."
            )
        elif len(svc_incs) >= settings.INTELLIGENCE_SERVICE_MODERATE_RISK_INCIDENTS:
            mod_hit = True
            risk_reasons.append(
                f"Incident count ({len(svc_incs)}) >= {settings.INTELLIGENCE_SERVICE_MODERATE_RISK_INCIDENTS}."
            )
        if recurrences >= 2:
            high_hit = True
            risk_reasons.append(f"{recurrences} recurring incident repeat(s) within {window_h:.0f}h.")
        elif recurrences >= 1:
            mod_hit = True
            risk_reasons.append(f"{recurrences} recurring incident repeat within {window_h:.0f}h.")
        if finished_cnt >= 2 and verified_rate is not None and verified_rate < 0.5:
            high_hit = True
            risk_reasons.append(
                f"Verified recovery rate is low ({verified_count}/{finished_cnt})."
            )
        if active_any and not active_high_crit:
            mod_hit = True
            risk_reasons.append("Active unresolved incident on service.")

        if high_hit:
            risk_level = InsightLevel.HIGH.value
        elif mod_hit:
            risk_level = InsightLevel.MODERATE.value
        else:
            risk_level = InsightLevel.LOW.value
            risk_reasons.append("Below high/moderate incident and recurrence thresholds.")

        items.append(
            {
                "service": service,
                "incident_count": len(svc_incs),
                "recurrences": recurrences,
                "most_common_rule": most_common_rule,
                "verified": verified_count,
                "finished_verifications": finished_cnt,
                "verified_rate": verified_rate,
                "data_label": label,
                "avg_resolution_seconds": avg_res,
                "median_resolution_seconds": med_res,
                "risk_level": risk_level,
                "risk_reasons": risk_reasons,
            }
        )

    return {"recurrence_window_hours": window_h, "items": items}


def evaluate_early_warnings(
    session: Session, settings: Settings, *, now: datetime
) -> list[dict[str, Any]]:
    """Heuristic statistical comparison of recent vs earlier baseline metric_samples."""
    recent_m = settings.INTELLIGENCE_WARNING_RECENT_MINUTES
    base_m = settings.INTELLIGENCE_WARNING_BASELINE_MINUTES
    min_samples = settings.INTELLIGENCE_WARNING_MIN_SAMPLES

    recent_start = now - timedelta(minutes=recent_m)
    baseline_start = recent_start - timedelta(minutes=base_m)

    specs: tuple[tuple[str, str, dict[str, str], float, float, float, str], ...] = (
        (
            "product-api",
            "http_latency_p95_seconds",
            {"service": "product-api"},
            settings.DETECTION_LATENCY_P95_THRESHOLD_SECONDS,
            0.35,
            0.50,
            "Inspect product-api slow endpoints and downstream DB query timing.",
        ),
        (
            "payment-api",
            "http_latency_p95_seconds",
            {"service": "payment-api"},
            settings.DETECTION_LATENCY_P95_THRESHOLD_SECONDS,
            0.35,
            0.50,
            "Inspect checkout and payment-api response times and lock contention.",
        ),
        (
            "product-api",
            "http_error_rate",
            {"service": "product-api"},
            settings.DETECTION_ERROR_RATE_THRESHOLD,
            0.04,
            0.50,
            "Check product-api 5xx diagnostic events before incident threshold is reached.",
        ),
        (
            "payment-api",
            "http_error_rate",
            {"service": "payment-api"},
            settings.DETECTION_ERROR_RATE_THRESHOLD,
            0.04,
            0.50,
            "Check payment-api checkout failure logs and error counts.",
        ),
        (
            "demo-shop",
            "db_query_latency_p95_seconds",
            {},
            settings.DETECTION_DB_LATENCY_THRESHOLD_SECONDS,
            0.12,
            0.50,
            "Inspect Demo Shop PostgreSQL query latency and connection pool wait time.",
        ),
    )

    metric_names = list({spec[1] for spec in specs})
    rows = list(
        session.scalars(
            select(MetricSample)
            .where(
                MetricSample.metric_name.in_(metric_names),
                MetricSample.collected_at >= baseline_start,
                MetricSample.collected_at <= now,
            )
            .order_by(MetricSample.collected_at.asc())
        ).all()
    )

    results: list[dict[str, Any]] = []
    for svc, metric, lbl_filter, threshold, min_delta, rel_rise, suggestion in specs:
        matching = [
            r
            for r in rows
            if r.metric_name == metric
            and r.value is not None
            and all((r.labels or {}).get(k) == v for k, v in lbl_filter.items())
        ]
        recent_vals = [float(r.value) for r in matching if r.collected_at >= recent_start]
        base_vals = [float(r.value) for r in matching if r.collected_at < recent_start]

        if len(recent_vals) < min_samples or len(base_vals) < min_samples:
            results.append(
                {
                    "service": svc,
                    "metric": metric,
                    "status": "insufficient data",
                    "level": None,
                    "recent_value": round(sum(recent_vals) / len(recent_vals), 4)
                    if recent_vals
                    else None,
                    "baseline_value": round(sum(base_vals) / len(base_vals), 4)
                    if base_vals
                    else None,
                    "incident_threshold": threshold,
                    "recent_samples": len(recent_vals),
                    "baseline_samples": len(base_vals),
                    "recent_window_minutes": recent_m,
                    "baseline_window_minutes": base_m,
                    "explanation": (
                        f"insufficient data: need >= {min_samples} non-NULL samples in both "
                        f"recent ({len(recent_vals)}) and baseline ({len(base_vals)}) windows."
                    ),
                    "suggested_operator_check": None,
                }
            )
            continue

        rec_mean = sum(recent_vals) / len(recent_vals)
        rec_med = statistics.median(recent_vals)
        base_mean = sum(base_vals) / len(base_vals)

        above_floor = sum(
            1 for v in recent_vals if v > (base_mean + min_delta * 0.5)
        ) / len(recent_vals)

        is_below_threshold = rec_mean < threshold and rec_med < threshold
        is_meaningful_rise = (rec_mean - base_mean) >= min_delta and (
            base_mean <= 0.001 or rec_mean >= base_mean * (1.0 + rel_rise)
        )
        is_sustained = above_floor >= 0.6

        if is_below_threshold and is_meaningful_rise and is_sustained:
            if rec_mean >= threshold * 0.80:
                level = InsightLevel.HIGH.value
            elif rec_mean >= threshold * 0.60:
                level = InsightLevel.MODERATE.value
            else:
                level = InsightLevel.LOW.value
            results.append(
                {
                    "service": svc,
                    "metric": metric,
                    "status": "warning",
                    "level": level,
                    "recent_value": round(rec_mean, 4),
                    "baseline_value": round(base_mean, 4),
                    "incident_threshold": threshold,
                    "recent_samples": len(recent_vals),
                    "baseline_samples": len(base_vals),
                    "recent_window_minutes": recent_m,
                    "baseline_window_minutes": base_m,
                    "explanation": (
                        f"Sustained statistical rise in {metric} on {svc}: recent mean {rec_mean:.3f} vs "
                        f"baseline {base_mean:.3f} (still below incident threshold {threshold:.3f})."
                    ),
                    "suggested_operator_check": suggestion,
                }
            )
        else:
            results.append(
                {
                    "service": svc,
                    "metric": metric,
                    "status": "no warning",
                    "level": None,
                    "recent_value": round(rec_mean, 4),
                    "baseline_value": round(base_mean, 4),
                    "incident_threshold": threshold,
                    "recent_samples": len(recent_vals),
                    "baseline_samples": len(base_vals),
                    "recent_window_minutes": recent_m,
                    "baseline_window_minutes": base_m,
                    "explanation": (
                        f"no warning: recent mean {rec_mean:.3f} vs baseline {base_mean:.3f} "
                        f"does not show a sustained pre-threshold rise."
                    ),
                    "suggested_operator_check": None,
                }
            )

    return results


def _upsert_active_insight(
    session: Session,
    *,
    dedup_key: str,
    insight_type: InsightType,
    service: str,
    incident_id: int | None,
    level: str,
    evidence: dict[str, Any],
    explanation: str,
    now: datetime,
    expires_at: datetime,
) -> None:
    existing_active = session.scalar(
        select(OperationalInsight).where(
            OperationalInsight.dedup_key == dedup_key,
            OperationalInsight.status == InsightStatus.ACTIVE.value,
        )
    )
    if existing_active is not None:
        existing_active.level = level
        existing_active.incident_id = incident_id
        existing_active.evidence = evidence
        existing_active.explanation = explanation
        existing_active.updated_at = now
        existing_active.expires_at = expires_at
        return

    # Skip re-opening if an operator already acknowledged an unexpired insight with the same dedup_key
    existing_ack = session.scalar(
        select(OperationalInsight).where(
            OperationalInsight.dedup_key == dedup_key,
            OperationalInsight.status == InsightStatus.ACKNOWLEDGED.value,
            OperationalInsight.expires_at > now,
        )
    )
    if existing_ack is not None:
        existing_ack.updated_at = now
        return

    row = OperationalInsight(
        type=insight_type.value,
        service=service,
        incident_id=incident_id,
        level=level,
        evidence=evidence,
        explanation=explanation,
        status=InsightStatus.ACTIVE.value,
        dedup_key=dedup_key,
        created_at=now,
        updated_at=now,
        expires_at=expires_at,
    )
    session.add(row)
    try:
        session.flush()
    except IntegrityError:
        session.rollback()


class IntelligenceWorker:
    """Periodic 60s background refresher for operational_insights (early warnings + recurrences)."""

    def __init__(
        self,
        *,
        settings: Settings,
        session_factory: sessionmaker[Session],
        clock: Clock | None = None,
    ) -> None:
        self._settings = settings
        self._session_factory = session_factory
        self._clock: Clock = clock or SystemClock()
        self._task: asyncio.Task[None] | None = None
        self._running = False

    def refresh_once(self) -> int:
        """Evaluate early warnings + recurring incident clusters and persist operational_insights."""
        if not self._settings.INTELLIGENCE_ENABLED:
            return 0

        now = self._clock.now()
        window_h = self._settings.INTELLIGENCE_RECURRENCE_WINDOW_HOURS
        rec_cutoff = now - timedelta(hours=window_h)

        with self._session_factory() as session:
            # 1. Expire stale ACTIVE/ACKNOWLEDGED insights
            expiring = list(
                session.scalars(
                    select(OperationalInsight).where(
                        OperationalInsight.status.in_(
                            (InsightStatus.ACTIVE.value, InsightStatus.ACKNOWLEDGED.value)
                        ),
                        OperationalInsight.expires_at <= now,
                    )
                ).all()
            )
            for row in expiring:
                row.status = InsightStatus.EXPIRED.value
                row.updated_at = now

            # 2. Refresh EARLY_WARNING insights
            warnings = evaluate_early_warnings(session, self._settings, now=now)
            active_warning_keys: set[str] = set()
            for w in warnings:
                if w["status"] != "warning":
                    continue
                dkey = f"early_warning:{w['service']}:{w['metric']}"
                active_warning_keys.add(dkey)
                _upsert_active_insight(
                    session,
                    dedup_key=dkey,
                    insight_type=InsightType.EARLY_WARNING,
                    service=w["service"],
                    incident_id=None,
                    level=w["level"] or InsightLevel.LOW.value,
                    evidence=w,
                    explanation=w["explanation"],
                    now=now,
                    expires_at=now + timedelta(minutes=30),
                )

            # Expire active warnings whose metric returned to normal
            old_active_warnings = list(
                session.scalars(
                    select(OperationalInsight).where(
                        OperationalInsight.type == InsightType.EARLY_WARNING.value,
                        OperationalInsight.status == InsightStatus.ACTIVE.value,
                    )
                ).all()
            )
            for old_w in old_active_warnings:
                if old_w.dedup_key not in active_warning_keys:
                    old_w.status = InsightStatus.EXPIRED.value
                    old_w.updated_at = now

            # 3. Refresh RECURRING_INCIDENT insights (>= 2 same rule + service within window)
            recent_incs = list(
                session.scalars(
                    select(Incident)
                    .where(Incident.started_at >= rec_cutoff)
                    .order_by(desc(Incident.started_at), desc(Incident.id))
                    .limit(500)
                ).all()
            )
            clusters: dict[tuple[str, str], list[Incident]] = {}
            for inc in recent_incs:
                clusters.setdefault((inc.rule_id, inc.affected_service), []).append(inc)

            for (rule_id, svc), group in clusters.items():
                if len(group) < 2:
                    continue
                latest_inc = group[0]
                dkey = f"recurring:{rule_id}:{svc}"
                lvl = (
                    InsightLevel.HIGH.value
                    if len(group) >= 3
                    else InsightLevel.MODERATE.value
                )
                explanation = (
                    f"Recurring incident: rule {rule_id} triggered {len(group)} times on "
                    f"{svc} within {window_h:.0f}h (latest #{latest_inc.id})."
                )
                _upsert_active_insight(
                    session,
                    dedup_key=dkey,
                    insight_type=InsightType.RECURRING_INCIDENT,
                    service=svc,
                    incident_id=latest_inc.id,
                    level=lvl,
                    evidence={
                        "rule_id": rule_id,
                        "service": svc,
                        "count": len(group),
                        "window_hours": window_h,
                        "incident_ids": [g.id for g in group[:10]],
                    },
                    explanation=explanation,
                    now=now,
                    expires_at=latest_inc.started_at + timedelta(hours=window_h),
                )

            active_total = len(
                list(
                    session.scalars(
                        select(OperationalInsight.id).where(
                            OperationalInsight.status == InsightStatus.ACTIVE.value
                        )
                    ).all()
                )
            )
            session.commit()
            return active_total

    def acknowledge_insight(
        self, insight_id: int, *, actor: str, token_header: str | None
    ) -> OperationalInsight:
        verify_operator_token(self._settings, token_header)
        now = self._clock.now()
        with self._session_factory() as session:
            row = session.scalar(
                select(OperationalInsight)
                .where(OperationalInsight.id == insight_id)
                .with_for_update()
            )
            if row is None:
                raise RecoveryNotFoundError(f"Insight {insight_id} not found.")
            if row.status in (
                InsightStatus.DISMISSED.value,
                InsightStatus.EXPIRED.value,
            ):
                raise RecoveryConflictError(
                    f"Insight #{insight_id} is already '{row.status}'."
                )
            if row.status == InsightStatus.ACTIVE.value:
                row.status = InsightStatus.ACKNOWLEDGED.value
                row.actor = actor
                row.decided_at = now
                row.updated_at = now
                session.commit()
            session.refresh(row)
            return row

    def dismiss_insight(
        self,
        insight_id: int,
        *,
        actor: str,
        reason: str | None,
        token_header: str | None,
    ) -> OperationalInsight:
        verify_operator_token(self._settings, token_header)
        now = self._clock.now()
        with self._session_factory() as session:
            row = session.scalar(
                select(OperationalInsight)
                .where(OperationalInsight.id == insight_id)
                .with_for_update()
            )
            if row is None:
                raise RecoveryNotFoundError(f"Insight {insight_id} not found.")
            if row.status in (
                InsightStatus.DISMISSED.value,
                InsightStatus.EXPIRED.value,
            ):
                raise RecoveryConflictError(
                    f"Insight #{insight_id} is already '{row.status}'."
                )
            row.status = InsightStatus.DISMISSED.value
            row.actor = actor
            row.decided_at = now
            row.updated_at = now
            if reason:
                ev = dict(row.evidence or {})
                ev["dismiss_reason"] = reason
                row.evidence = ev
            session.commit()
            session.refresh(row)
            return row

    async def start(self) -> None:
        if self._running or not self._settings.INTELLIGENCE_ENABLED:
            return
        self._running = True

        async def _refresh_loop() -> None:
            await asyncio.sleep(1.0)
            while True:
                try:
                    await asyncio.to_thread(self.refresh_once)
                except Exception as exc:
                    logger.warning(
                        "Intelligence refresh cycle failed cleanly: %s",
                        type(exc).__name__,
                    )
                await asyncio.sleep(
                    self._settings.INTELLIGENCE_REFRESH_INTERVAL_SECONDS
                )

        self._task = asyncio.create_task(
            _refresh_loop(), name="intelligence-refresh-loop"
        )

    async def stop(self) -> None:
        self._running = False
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
