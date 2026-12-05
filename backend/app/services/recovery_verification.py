"""Post-recovery verification service, observation checks, and async worker."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Callable

import httpx
from sqlalchemy import desc, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, sessionmaker

from app.core.config import Settings
from app.models.incident import Incident, IncidentEvent, IncidentEventType, IncidentStatus
from app.models.metric_sample import MetricSample
from app.models.recovery import (
    ObservationResult,
    RecoveryExecution,
    RecoveryExecutionStatus,
    RecoveryVerification,
    RecoveryVerificationStatus,
    VerificationCheckType,
    VerificationObservation,
)
from app.services.clock import Clock, SystemClock
from app.services.detection import RuleEvaluation, SampleState, evaluate_all_rules
from app.services.recovery_executor_client import (
    ContainerState,
    ExecutorError,
    HttpRecoveryExecutorClient,
    RecoveryExecutorClient,
)
from app.services.recovery_service import (
    RecoveryConflictError,
    RecoveryNotFoundError,
    verify_operator_token,
)

logger = logging.getLogger(__name__)

_TERMINAL_VERIFICATION_STATUSES = frozenset(
    {
        RecoveryVerificationStatus.VERIFIED.value,
        RecoveryVerificationStatus.FAILED.value,
        RecoveryVerificationStatus.INCONCLUSIVE.value,
        RecoveryVerificationStatus.TIMED_OUT.value,
    }
)
_ACTIVE_VERIFICATION_STATUSES = (
    RecoveryVerificationStatus.PENDING.value,
    RecoveryVerificationStatus.VERIFYING.value,
)
_RETRYABLE_STATUSES = frozenset(
    {
        RecoveryVerificationStatus.FAILED.value,
        RecoveryVerificationStatus.INCONCLUSIVE.value,
        RecoveryVerificationStatus.TIMED_OUT.value,
    }
)
_RELATED_SERVICES = frozenset({"demo-shop", "product-api", "payment-api"})


@dataclass(frozen=True)
class CheckOutcome:
    check_type: VerificationCheckType
    result: ObservationResult
    observed_value: str | None
    expected_condition: str
    evidence: dict[str, Any]


async def _fetch_demo_shop_health(
    settings: Settings,
    *,
    http_client: httpx.AsyncClient | None = None,
) -> tuple[str, int | None, dict[str, Any]]:
    """Probe Demo Shop /api/v1/health returning ('ok'|'fail'|'unknown', http_code, details)."""
    url = f"{settings.DEMO_SHOP_BASE_URL}/api/v1/health"
    timeout = settings.MONITORING_REQUEST_TIMEOUT_SECONDS
    owns = http_client is None
    client = http_client or httpx.AsyncClient(trust_env=False)
    try:
        resp = await client.get(url, timeout=timeout)
    except (httpx.TimeoutException, httpx.HTTPError) as exc:
        return "unknown", None, {"error": type(exc).__name__}
    finally:
        if owns:
            await client.aclose()

    try:
        body = resp.json()
    except ValueError:
        return "unknown", resp.status_code, {"error": "non_json_response"}

    if not isinstance(body, dict):
        return "unknown", resp.status_code, {"error": "invalid_payload_type"}

    health_status = str(body.get("status", "")).lower()
    if resp.status_code == 200 and health_status in ("ok", "healthy"):
        return "ok", resp.status_code, {"status": health_status, "components": body.get("components")}
    return "fail", resp.status_code, {"status": health_status or "error", "components": body.get("components")}


def compute_retry_eligibility(
    *,
    settings: Settings,
    execution: RecoveryExecution,
    verifications: list[RecoveryVerification],
) -> tuple[bool, str | None]:
    """Determine whether operator-initiated verification retry is allowed."""
    if not settings.RECOVERY_OPERATOR_TOKEN.strip():
        return False, "RECOVERY_OPERATOR_TOKEN is not configured."
    if execution.status != RecoveryExecutionStatus.SUCCEEDED.value:
        return (
            False,
            f"Execution status is '{execution.status}'; only SUCCEEDED executions can be verified.",
        )
    if any(v.status in _ACTIVE_VERIFICATION_STATUSES for v in verifications):
        return False, "A verification run is already active for this execution."
    if verifications and verifications[0].status == RecoveryVerificationStatus.VERIFIED.value:
        return False, "Execution is already VERIFIED."
    if verifications and verifications[0].status not in _RETRYABLE_STATUSES:
        return False, f"Verification status '{verifications[0].status}' is not retryable."
    if len(verifications) >= settings.RECOVERY_VERIFICATION_MAX_RUNS:
        return (
            False,
            f"Maximum verification runs ({settings.RECOVERY_VERIFICATION_MAX_RUNS}) reached.",
        )
    if not verifications and not settings.RECOVERY_VERIFICATION_ENABLED:
        return False, "Recovery verification is disabled in settings."
    return True, None


def _resolve_deadline_verdict(
    observations: list[VerificationObservation],
    *,
    current_streak: int,
    required_passes: int,
    incident_status: str,
) -> tuple[RecoveryVerificationStatus, IncidentEventType, str]:
    """Resolve terminal non-VERIFIED status in strict precedence: FAILED > INCONCLUSIVE > TIMED_OUT."""
    if not observations:
        return (
            RecoveryVerificationStatus.INCONCLUSIVE,
            IncidentEventType.VERIFICATION_INCONCLUSIVE,
            "Verification deadline expired before any observations were recorded.",
        )

    by_cycle: dict[int, list[VerificationObservation]] = {}
    for obs in observations:
        by_cycle.setdefault(obs.cycle_number, []).append(obs)
    cycles = [by_cycle[k] for k in sorted(by_cycle.keys())]

    seen_full_pass = False
    passed_then_failed = False
    for cycle in cycles:
        results = [obs.result for obs in cycle]
        if all(r == ObservationResult.PASS.value for r in results) and len(cycle) == 4:
            seen_full_pass = True
        elif seen_full_pass and any(r == ObservationResult.FAIL.value for r in results):
            passed_then_failed = True

    latest = cycles[-1]
    latest_fails = [o for o in latest if o.result == ObservationResult.FAIL.value]
    latest_unknowns = [o for o in latest if o.result == ObservationResult.UNKNOWN.value]

    if latest_fails or passed_then_failed:
        failing_summary = "; ".join(
            f"{o.check_type}={o.observed_value}" for o in latest_fails
        )
        reason = (
            f"Latest observation failed ({failing_summary})."
            if latest_fails
            else "Service passed all checks briefly then regressed to FAIL before completion."
        )
        return (
            RecoveryVerificationStatus.FAILED,
            IncidentEventType.VERIFICATION_FAILED,
            reason,
        )

    if latest_unknowns:
        unknown_summary = "; ".join(
            f"{o.check_type}={o.observed_value}" for o in latest_unknowns
        )
        return (
            RecoveryVerificationStatus.INCONCLUSIVE,
            IncidentEventType.VERIFICATION_INCONCLUSIVE,
            f"Required verification evidence missing or unknown ({unknown_summary}).",
        )

    return (
        RecoveryVerificationStatus.TIMED_OUT,
        IncidentEventType.VERIFICATION_TIMED_OUT,
        (
            f"Checks were passing (streak {current_streak}/{required_passes}, "
            f"incident status={incident_status}), but verification did not finish before deadline."
        ),
    )


class VerificationWorker:
    """Executes post-recovery verification loops without touching incident or execution status."""

    def __init__(
        self,
        *,
        settings: Settings,
        session_factory: sessionmaker[Session],
        clock: Clock | None = None,
        executor_client: RecoveryExecutorClient | None = None,
        executor_http_client: httpx.AsyncClient | None = None,
        health_http_client: httpx.AsyncClient | None = None,
        health_probe_fn: Callable[[Settings], Any] | None = None,
    ) -> None:
        self._settings = settings
        self._session_factory = session_factory
        self._clock: Clock = clock or SystemClock()
        self._executor_client: RecoveryExecutorClient = (
            executor_client
            if executor_client is not None
            else HttpRecoveryExecutorClient(settings, http_client=executor_http_client)
        )
        self._health_http_client = health_http_client
        self._health_probe_fn = health_probe_fn
        self._queue: asyncio.Queue[int] = asyncio.Queue()
        self._active_tasks: dict[int, asyncio.Task[None]] = {}
        self._dispatcher_task: asyncio.Task[None] | None = None
        self._running = False

    def _enqueue_active_task(self, verification_id: int) -> None:
        if verification_id in self._active_tasks and not self._active_tasks[verification_id].done():
            return
        self._queue.put_nowait(verification_id)

    def start_for_execution(
        self,
        execution_id: int,
        *,
        run_number: int = 1,
        trigger_event: IncidentEventType = IncidentEventType.VERIFICATION_STARTED,
        actor: str | None = None,
        reason: str | None = None,
    ) -> RecoveryVerification | None:
        """Create a PENDING verification run for a SUCCEEDED execution."""
        if run_number == 1 and not self._settings.RECOVERY_VERIFICATION_ENABLED:
            return None

        now = self._clock.now()
        deadline = now + timedelta(
            seconds=self._settings.RECOVERY_VERIFICATION_TIMEOUT_SECONDS
        )
        with self._session_factory() as session:
            exec_row = session.scalar(
                select(RecoveryExecution).where(RecoveryExecution.id == execution_id)
            )
            if exec_row is None or exec_row.status != RecoveryExecutionStatus.SUCCEEDED.value:
                return None

            baseline_started_at = None
            if isinstance(exec_row.after_state, dict):
                raw_sa = exec_row.after_state.get("started_at")
                if raw_sa:
                    baseline_started_at = str(raw_sa)

            ver = RecoveryVerification(
                execution_id=exec_row.id,
                incident_id=exec_row.incident_id,
                run_number=run_number,
                status=RecoveryVerificationStatus.PENDING.value,
                required_passes=self._settings.RECOVERY_VERIFICATION_REQUIRED_PASSES,
                current_streak=0,
                total_checks=0,
                passed_checks=0,
                baseline_started_at=baseline_started_at,
                deadline_at=deadline,
                created_at=now,
            )
            session.add(ver)
            try:
                session.flush()
            except IntegrityError:
                session.rollback()
                return None

            exec_row.verification_status = RecoveryVerificationStatus.PENDING.value
            session.add(
                IncidentEvent(
                    incident_id=exec_row.incident_id,
                    event_type=trigger_event.value,
                    message=(
                        f"Verification run #{ver.id} (attempt {run_number}) queued for recovery execution #{exec_row.id}."
                        + (f" Requested by {actor}." if actor else "")
                    ),
                    details={
                        "verification_id": ver.id,
                        "execution_id": exec_row.id,
                        "run_number": run_number,
                        "required_passes": ver.required_passes,
                        "deadline_at": deadline.isoformat(),
                        **({"actor": actor, "reason": reason} if actor else {}),
                    },
                    occurred_at=now,
                )
            )
            session.commit()
            session.refresh(ver)

        self._enqueue_active_task(ver.id)
        return ver

    def retry_verification(
        self,
        execution_id: int,
        *,
        actor: str,
        reason: str | None,
        token_header: str | None,
    ) -> RecoveryVerification:
        """Re-run verification ONLY (never executes recovery actions), subject to MAX_RUNS and auth."""
        verify_operator_token(self._settings, token_header)
        with self._session_factory() as session:
            exec_row = session.scalar(
                select(RecoveryExecution).where(RecoveryExecution.id == execution_id)
            )
            if exec_row is None:
                raise RecoveryNotFoundError(
                    f"Recovery execution {execution_id} not found."
                )
            existing_runs = list(
                session.scalars(
                    select(RecoveryVerification)
                    .where(RecoveryVerification.execution_id == execution_id)
                    .order_by(desc(RecoveryVerification.run_number))
                ).all()
            )
            allowed, deny_reason = compute_retry_eligibility(
                settings=self._settings,
                execution=exec_row,
                verifications=existing_runs,
            )
            if not allowed:
                raise RecoveryConflictError(deny_reason or "Verification retry not allowed.")
            next_run = (existing_runs[0].run_number + 1) if existing_runs else 1

        ver = self.start_for_execution(
            execution_id,
            run_number=next_run,
            trigger_event=IncidentEventType.VERIFICATION_RETRIED,
            actor=actor,
            reason=reason,
        )
        if ver is None:
            raise RecoveryConflictError(
                f"Could not queue verification retry for execution #{execution_id}."
            )
        return ver

    def recover_on_startup(self) -> list[int]:
        """Reset streak on active runs after restart; resume before deadline or finalize if expired."""
        now = self._clock.now()
        resumed_ids: list[int] = []
        with self._session_factory() as session:
            active_runs = list(
                session.scalars(
                    select(RecoveryVerification)
                    .options(joinedload(RecoveryVerification.observations))
                    .where(
                        RecoveryVerification.status.in_(_ACTIVE_VERIFICATION_STATUSES)
                    )
                    .order_by(RecoveryVerification.id.asc())
                )
                .unique()
                .all()
            )
            for ver in active_runs:
                exec_row = session.scalar(
                    select(RecoveryExecution).where(
                        RecoveryExecution.id == ver.execution_id
                    )
                )
                inc = session.scalar(
                    select(Incident).where(Incident.id == ver.incident_id)
                )
                ver.current_streak = 0
                if now >= ver.deadline_at:
                    obs_sorted = sorted(
                        ver.observations, key=lambda o: (o.cycle_number, o.id)
                    )
                    final_status, event_type, reason = _resolve_deadline_verdict(
                        obs_sorted,
                        current_streak=0,
                        required_passes=ver.required_passes,
                        incident_status=inc.status if inc else "UNKNOWN",
                    )
                    ver.status = final_status.value
                    ver.failure_reason = f"{reason} (Finalized on startup past deadline.)"
                    ver.completed_at = now
                    if exec_row is not None:
                        exec_row.verification_status = final_status.value
                    session.add(
                        IncidentEvent(
                            incident_id=ver.incident_id,
                            event_type=event_type.value,
                            message=(
                                f"Verification run #{ver.id} finalized as {final_status.value} on restart: {reason}"
                            ),
                            details={
                                "verification_id": ver.id,
                                "execution_id": ver.execution_id,
                                "status": final_status.value,
                            },
                            occurred_at=now,
                        )
                    )
                else:
                    ver.status = RecoveryVerificationStatus.VERIFYING.value
                    if exec_row is not None:
                        exec_row.verification_status = RecoveryVerificationStatus.VERIFYING.value
                    resumed_ids.append(ver.id)
            session.commit()

        for ver_id in resumed_ids:
            self._enqueue_active_task(ver_id)
        return resumed_ids

    async def _probe_health(self) -> tuple[str, int | None, dict[str, Any]]:
        if self._health_probe_fn is not None:
            res = self._health_probe_fn(self._settings)
            if asyncio.iscoroutine(res):
                return await res
            return res
        return await _fetch_demo_shop_health(
            self._settings, http_client=self._health_http_client
        )

    async def run_observation_step(self, verification_id: int) -> str | None:
        """Execute one observation cycle (4 checks), update streak/status, and return status."""
        now = self._clock.now()
        with self._session_factory() as session:
            ver = session.scalar(
                select(RecoveryVerification)
                .options(joinedload(RecoveryVerification.observations))
                .where(RecoveryVerification.id == verification_id)
            )
            if ver is None:
                return None
            if ver.status in _TERMINAL_VERIFICATION_STATUSES:
                return ver.status

            exec_row = session.scalar(
                select(RecoveryExecution).where(RecoveryExecution.id == ver.execution_id)
            )
            inc = session.scalar(
                select(Incident).where(Incident.id == ver.incident_id)
            )
            if exec_row is None or inc is None:
                return None

            if ver.started_at is None:
                ver.started_at = now
            if ver.status == RecoveryVerificationStatus.PENDING.value:
                ver.status = RecoveryVerificationStatus.VERIFYING.value
                exec_row.verification_status = RecoveryVerificationStatus.VERIFYING.value

            # Deadline reached before completing verification?
            if now >= ver.deadline_at:
                obs_sorted = sorted(
                    ver.observations, key=lambda o: (o.cycle_number, o.id)
                )
                final_status, event_type, reason = _resolve_deadline_verdict(
                    obs_sorted,
                    current_streak=ver.current_streak,
                    required_passes=ver.required_passes,
                    incident_status=inc.status,
                )
                self._finalize_terminal_locked(
                    session,
                    ver=ver,
                    exec_row=exec_row,
                    final_status=final_status,
                    event_type=event_type,
                    reason=reason,
                    now=now,
                )
                session.commit()
                return ver.status

            target = exec_row.target
            baseline_started_at = ver.baseline_started_at
            next_cycle = (
                max((o.cycle_number for o in ver.observations), default=0) + 1
            )
            incident_snapshot_rule = inc.rule_id
            incident_snapshot_service = inc.affected_service
            incident_snapshot_component = inc.affected_component
            incident_snapshot_key = inc.incident_key
            session.commit()

        # Perform async external reads (container via executor, Demo Shop /api/v1/health)
        c_outcome, updated_baseline = await self._check_container_state(
            target=target, baseline_started_at=baseline_started_at
        )
        h_outcome = await self._check_demo_shop_health()

        # Evaluate DB-backed Phase 2 rule clearance + related incidents cleanly in one session
        with self._session_factory() as session:
            ver = session.scalar(
                select(RecoveryVerification)
                .options(joinedload(RecoveryVerification.observations))
                .where(RecoveryVerification.id == verification_id)
            )
            exec_row = session.scalar(
                select(RecoveryExecution).where(RecoveryExecution.id == ver.execution_id)
            )
            inc = session.scalar(
                select(Incident).where(Incident.id == ver.incident_id)
            )
            if ver is None or exec_row is None or inc is None:
                return None
            if ver.status in _TERMINAL_VERIFICATION_STATUSES:
                return ver.status

            if ver.baseline_started_at is None and updated_baseline is not None:
                ver.baseline_started_at = updated_baseline

            rule_outcome = self._check_original_rule_clear(
                session,
                now=now,
                incident_key=incident_snapshot_key,
                rule_id=incident_snapshot_rule,
                service=incident_snapshot_service,
                component=incident_snapshot_component,
            )
            rel_outcome = self._check_no_related_incidents(
                session,
                incident_id=inc.id,
                service=inc.affected_service,
            )

            outcomes = (c_outcome, h_outcome, rule_outcome, rel_outcome)
            for out in outcomes:
                session.add(
                    VerificationObservation(
                        verification_id=ver.id,
                        cycle_number=next_cycle,
                        check_type=out.check_type.value,
                        result=out.result.value,
                        observed_value=out.observed_value,
                        expected_condition=out.expected_condition,
                        evidence=out.evidence,
                        observed_at=now,
                    )
                )

            ver.total_checks += len(outcomes)
            ver.passed_checks += sum(
                1 for o in outcomes if o.result == ObservationResult.PASS
            )

            all_passed = all(o.result == ObservationResult.PASS for o in outcomes)
            if all_passed:
                ver.current_streak += 1
            else:
                ver.current_streak = 0

            # Flush so observations are visible if we finalize on deadline
            session.flush()

            if (
                all_passed
                and ver.current_streak >= ver.required_passes
                and inc.status == IncidentStatus.RESOLVED.value
            ):
                self._finalize_terminal_locked(
                    session,
                    ver=ver,
                    exec_row=exec_row,
                    final_status=RecoveryVerificationStatus.VERIFIED,
                    event_type=IncidentEventType.VERIFICATION_PASSED,
                    reason=(
                        f"Verified across {ver.current_streak}/{ver.required_passes} consecutive "
                        f"all-pass observations with incident resolved by Phase 2."
                    ),
                    now=now,
                )
            elif now >= ver.deadline_at:
                obs_sorted = sorted(
                    list(ver.observations), key=lambda o: (o.cycle_number, o.id)
                )
                final_status, event_type, reason = _resolve_deadline_verdict(
                    obs_sorted,
                    current_streak=ver.current_streak,
                    required_passes=ver.required_passes,
                    incident_status=inc.status,
                )
                self._finalize_terminal_locked(
                    session,
                    ver=ver,
                    exec_row=exec_row,
                    final_status=final_status,
                    event_type=event_type,
                    reason=reason,
                    now=now,
                )

            session.commit()
            return ver.status

    async def _check_container_state(
        self, *, target: str, baseline_started_at: str | None
    ) -> tuple[CheckOutcome, str | None]:
        expected = (
            "Container running, restarting=false, and unchanged StartedAt"
            + (f" ({baseline_started_at})" if baseline_started_at else "")
        )
        try:
            st: ContainerState = await self._executor_client.get_container_state(target)
        except ExecutorError as exc:
            result = (
                ObservationResult.FAIL
                if exc.code == "TARGET_NOT_ALLOWLISTED"
                else ObservationResult.UNKNOWN
            )
            return (
                CheckOutcome(
                    check_type=VerificationCheckType.CONTAINER_RUNNING,
                    result=result,
                    observed_value=f"executor_error:{exc.code}",
                    expected_condition=expected,
                    evidence={"error_code": exc.code, "message": exc.message},
                ),
                baseline_started_at,
            )

        ev = st.to_dict()
        if not st.exists or st.status != "running" or st.restarting is True:
            return (
                CheckOutcome(
                    check_type=VerificationCheckType.CONTAINER_RUNNING,
                    result=ObservationResult.FAIL,
                    observed_value=f"exists={st.exists}, status={st.status}, restarting={st.restarting}",
                    expected_condition=expected,
                    evidence=ev,
                ),
                baseline_started_at,
            )

        if st.started_at is None or st.restarting is None:
            return (
                CheckOutcome(
                    check_type=VerificationCheckType.CONTAINER_RUNNING,
                    result=ObservationResult.UNKNOWN,
                    observed_value="missing container start_at or restarting metadata",
                    expected_condition=expected,
                    evidence=ev,
                ),
                baseline_started_at,
            )

        effective_baseline = baseline_started_at or st.started_at
        if st.started_at != effective_baseline:
            return (
                CheckOutcome(
                    check_type=VerificationCheckType.CONTAINER_RUNNING,
                    result=ObservationResult.FAIL,
                    observed_value=f"container restarted (started_at={st.started_at}, expected={effective_baseline})",
                    expected_condition=expected,
                    evidence={**ev, "expected_started_at": effective_baseline},
                ),
                effective_baseline,
            )

        return (
            CheckOutcome(
                check_type=VerificationCheckType.CONTAINER_RUNNING,
                result=ObservationResult.PASS,
                observed_value=f"running (started_at={st.started_at})",
                expected_condition=expected,
                evidence=ev,
            ),
            effective_baseline,
        )

    async def _check_demo_shop_health(self) -> CheckOutcome:
        expected = "GET /api/v1/health returns HTTP 200 with status ok/healthy"
        outcome_kind, http_code, details = await self._probe_health()
        if outcome_kind == "ok":
            return CheckOutcome(
                check_type=VerificationCheckType.DEMO_SHOP_HEALTH,
                result=ObservationResult.PASS,
                observed_value=f"HTTP {http_code} ({details.get('status')})",
                expected_condition=expected,
                evidence={"http_status": http_code, **details},
            )
        if outcome_kind == "fail":
            return CheckOutcome(
                check_type=VerificationCheckType.DEMO_SHOP_HEALTH,
                result=ObservationResult.FAIL,
                observed_value=f"HTTP {http_code} ({details.get('status')})",
                expected_condition=expected,
                evidence={"http_status": http_code, **details},
            )
        return CheckOutcome(
            check_type=VerificationCheckType.DEMO_SHOP_HEALTH,
            result=ObservationResult.UNKNOWN,
            observed_value=details.get("error", "health_probe_unavailable"),
            expected_condition=expected,
            evidence={"http_status": http_code, **details},
        )

    def _check_original_rule_clear(
        self,
        session: Session,
        *,
        now: datetime,
        incident_key: str,
        rule_id: str,
        service: str,
        component: str,
    ) -> CheckOutcome:
        expected = f"Phase 2 rule {rule_id} on {service}/{component} latest_state == CLEAR with fresh samples"
        latest_sample_ts = session.scalar(
            select(func.max(MetricSample.collected_at))
        )
        stale_limit = max(
            3.0 * self._settings.MONITORING_INTERVAL_SECONDS,
            3.0 * self._settings.RECOVERY_VERIFICATION_INTERVAL_SECONDS,
        )
        if latest_sample_ts is None:
            return CheckOutcome(
                check_type=VerificationCheckType.ORIGINAL_RULE_CLEAR,
                result=ObservationResult.UNKNOWN,
                observed_value="no_metric_samples",
                expected_condition=expected,
                evidence={"reason": "no_metric_samples"},
            )
        age_s = (now - latest_sample_ts).total_seconds()
        if age_s > stale_limit:
            return CheckOutcome(
                check_type=VerificationCheckType.ORIGINAL_RULE_CLEAR,
                result=ObservationResult.UNKNOWN,
                observed_value=f"stale_metrics ({age_s:.1f}s > {stale_limit:.1f}s)",
                expected_condition=expected,
                evidence={
                    "reason": "stale_metrics",
                    "latest_sample_at": latest_sample_ts.isoformat(),
                    "age_seconds": round(age_s, 2),
                },
            )

        evaluations = evaluate_all_rules(session, self._settings, now)
        matched: RuleEvaluation | None = next(
            (ev for ev in evaluations if ev.incident_key == incident_key), None
        )
        if matched is None:
            matched = next(
                (
                    ev
                    for ev in evaluations
                    if ev.rule_id == rule_id
                    and ev.affected_service == service
                    and ev.affected_component == component
                ),
                None,
            )

        if matched is None:
            return CheckOutcome(
                check_type=VerificationCheckType.ORIGINAL_RULE_CLEAR,
                result=ObservationResult.UNKNOWN,
                observed_value="rule_evaluation_missing",
                expected_condition=expected,
                evidence={"incident_key": incident_key},
            )

        ev_evidence = {
            "rule_id": matched.rule_id,
            "metric_name": matched.metric_name,
            "latest_state": matched.latest_state.value,
            "latest_value": matched.latest_value,
            "threshold": matched.threshold,
            "should_resolve": matched.should_resolve,
        }
        if matched.latest_state == SampleState.UNKNOWN:
            return CheckOutcome(
                check_type=VerificationCheckType.ORIGINAL_RULE_CLEAR,
                result=ObservationResult.UNKNOWN,
                observed_value="UNKNOWN (NULL telemetry)",
                expected_condition=expected,
                evidence=ev_evidence,
            )
        if matched.latest_state == SampleState.VIOLATING:
            return CheckOutcome(
                check_type=VerificationCheckType.ORIGINAL_RULE_CLEAR,
                result=ObservationResult.FAIL,
                observed_value=f"VIOLATING (value={matched.latest_value}, threshold={matched.threshold})",
                expected_condition=expected,
                evidence=ev_evidence,
            )
        return CheckOutcome(
            check_type=VerificationCheckType.ORIGINAL_RULE_CLEAR,
            result=ObservationResult.PASS,
            observed_value=f"CLEAR (value={matched.latest_value}, should_resolve={matched.should_resolve})",
            expected_condition=expected,
            evidence=ev_evidence,
        )

    def _check_no_related_incidents(
        self,
        session: Session,
        *,
        incident_id: int,
        service: str,
    ) -> CheckOutcome:
        scope = _RELATED_SERVICES if service in _RELATED_SERVICES else {service}
        expected = f"No other active incidents on related services ({', '.join(sorted(scope))})"
        others = list(
            session.scalars(
                select(Incident)
                .where(
                    Incident.id != incident_id,
                    Incident.status != IncidentStatus.RESOLVED.value,
                    Incident.affected_service.in_(scope),
                )
                .order_by(Incident.id.asc())
            ).all()
        )
        if others:
            active_desc = [
                {
                    "id": o.id,
                    "rule_id": o.rule_id,
                    "service": o.affected_service,
                    "status": o.status,
                }
                for o in others
            ]
            summary = ", ".join(
                f"#{o.id}:{o.rule_id}({o.affected_service})" for o in others
            )
            return CheckOutcome(
                check_type=VerificationCheckType.NO_RELATED_INCIDENTS,
                result=ObservationResult.FAIL,
                observed_value=f"active_related=[{summary}]",
                expected_condition=expected,
                evidence={"active_incidents": active_desc},
            )
        return CheckOutcome(
            check_type=VerificationCheckType.NO_RELATED_INCIDENTS,
            result=ObservationResult.PASS,
            observed_value="0 active related incidents",
            expected_condition=expected,
            evidence={"active_incidents": []},
        )

    def _finalize_terminal_locked(
        self,
        session: Session,
        *,
        ver: RecoveryVerification,
        exec_row: RecoveryExecution,
        final_status: RecoveryVerificationStatus,
        event_type: IncidentEventType,
        reason: str,
        now: datetime,
    ) -> None:
        ver.status = final_status.value
        ver.failure_reason = (
            None if final_status == RecoveryVerificationStatus.VERIFIED else reason[:500]
        )
        ver.completed_at = now
        exec_row.verification_status = final_status.value
        session.add(
            IncidentEvent(
                incident_id=ver.incident_id,
                event_type=event_type.value,
                message=(
                    f"Verification run #{ver.id} (attempt {ver.run_number}) finished with status "
                    f"{final_status.value}: {reason[:240]}"
                ),
                details={
                    "verification_id": ver.id,
                    "execution_id": ver.execution_id,
                    "run_number": ver.run_number,
                    "status": final_status.value,
                    "current_streak": ver.current_streak,
                    "required_passes": ver.required_passes,
                    "reason": reason[:500],
                },
                occurred_at=now,
            )
        )

    async def _run_loop(self, verification_id: int) -> None:
        interval = self._settings.RECOVERY_VERIFICATION_INTERVAL_SECONDS
        while self._running:
            try:
                st = await self.run_observation_step(verification_id)
                if st is None or st in _TERMINAL_VERIFICATION_STATUSES:
                    return
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(
                    "Verification #%d step raised %s",
                    verification_id,
                    type(exc).__name__,
                )
            await asyncio.sleep(interval)

    async def start(self) -> None:
        if self._running:
            return
        self._running = True

        async def _dispatcher() -> None:
            try:
                await asyncio.to_thread(self.recover_on_startup)
            except Exception as exc:
                logger.warning(
                    "Verification startup recovery deferred/failed: %s",
                    type(exc).__name__,
                )
            while True:
                ver_id = await self._queue.get()
                try:
                    existing = self._active_tasks.get(ver_id)
                    if existing is None or existing.done():
                        self._active_tasks[ver_id] = asyncio.create_task(
                            self._run_loop(ver_id),
                            name=f"recovery-verification-{ver_id}",
                        )
                finally:
                    self._queue.task_done()

        self._dispatcher_task = asyncio.create_task(
            _dispatcher(), name="recovery-verification-dispatcher"
        )

    async def stop(self) -> None:
        self._running = False
        tasks: list[asyncio.Task[None]] = []
        if self._dispatcher_task is not None:
            tasks.append(self._dispatcher_task)
        tasks.extend(self._active_tasks.values())
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self._active_tasks.clear()
        self._dispatcher_task = None
