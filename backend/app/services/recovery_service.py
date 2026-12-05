"""Controlled recovery workflow: planning, approvals, guarded execution, and startup recovery."""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import logging
from datetime import timedelta
from typing import Any, Awaitable, Callable

import httpx
from sqlalchemy import desc, exists, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, sessionmaker

from app.core.config import Settings
from app.models.incident import Incident, IncidentEvent, IncidentEventType, IncidentStatus
from app.models.investigation import Investigation, InvestigationStatus
from app.models.recovery import (
    RecoveryAction,
    RecoveryApproval,
    RecoveryApprovalStatus,
    RecoveryExecution,
    RecoveryExecutionStatus,
    RecoveryPlan,
    RecoveryPlanStatus,
    RecoveryRisk,
    RecoveryVerificationStatus,
)
from app.services.clock import Clock, SystemClock
from app.services.recovery_executor_client import (
    ContainerState,
    ExecutorError,
    HttpRecoveryExecutorClient,
    RecoveryExecutorClient,
)
from app.services.recovery_planner import (
    ALLOWLISTED_FAULT_IDS,
    ALLOWLISTED_TARGETS,
    EXECUTOR_ACTION_VALUES,
    REMEDIABLE_ACTION_VALUES,
    STOPPED_CONTAINER_STATES,
    plan_deterministic_recovery,
)

logger = logging.getLogger(__name__)


class RecoveryError(Exception):
    """Base domain error for controlled recovery operations."""

    def __init__(self, message: str, *, status_code: int) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class RecoveryDisabledError(RecoveryError):
    def __init__(self, message: str = "Recovery is disabled: RECOVERY_OPERATOR_TOKEN is not configured.") -> None:
        super().__init__(message, status_code=503)


class RecoveryAuthError(RecoveryError):
    def __init__(self, message: str = "Invalid or missing X-Operator-Token.") -> None:
        super().__init__(message, status_code=401)


class RecoveryNotFoundError(RecoveryError):
    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=404)


class RecoveryConflictError(RecoveryError):
    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=409)


class RecoveryValidationError(RecoveryError):
    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=422)


def verify_operator_token(settings: Settings, token_header: str | None) -> None:
    """Enforce operator token authentication and fail closed if unconfigured."""
    configured = settings.RECOVERY_OPERATOR_TOKEN.strip()
    if not configured:
        raise RecoveryDisabledError()
    if not token_header or not hmac.compare_digest(token_header, configured):
        raise RecoveryAuthError()


def is_recovery_enabled(settings: Settings) -> bool:
    return bool(settings.RECOVERY_OPERATOR_TOKEN.strip())


def _append_incident_event(
    session: Session,
    *,
    incident_id: int,
    event_type: IncidentEventType,
    message: str,
    details: dict[str, Any],
    occurred_at: Any,
) -> None:
    session.add(
        IncidentEvent(
            incident_id=incident_id,
            event_type=event_type.value,
            message=message,
            details=details,
            occurred_at=occurred_at,
        )
    )


class RecoveryService:
    """Orchestrates deterministic plans, operator approvals, and executor calls."""

    def __init__(
        self,
        *,
        settings: Settings,
        session_factory: sessionmaker[Session],
        clock: Clock | None = None,
        executor_client: RecoveryExecutorClient | None = None,
        executor_http_client: httpx.AsyncClient | None = None,
        on_execution_succeeded: Callable[[int], Any] | None = None,
        active_faults_fetcher: Callable[[], Awaitable[list[dict[str, Any]]]] | None = None,
        fault_deactivator: Callable[[str], Awaitable[dict[str, Any]]] | None = None,
    ) -> None:
        self._settings = settings
        self._session_factory = session_factory
        self._clock: Clock = clock or SystemClock()
        self._executor_client: RecoveryExecutorClient = (
            executor_client
            if executor_client is not None
            else HttpRecoveryExecutorClient(
                settings, http_client=executor_http_client
            )
        )
        self._on_execution_succeeded = on_execution_succeeded
        self._active_faults_fetcher = active_faults_fetcher
        self._fault_deactivator = fault_deactivator
        self._queue: asyncio.Queue[int] = asyncio.Queue()
        self._worker_task: asyncio.Task[None] | None = None
        self._auto_task: asyncio.Task[None] | None = None
        self._running = False
        self._exec_lock = asyncio.Lock()

    async def _fetch_active_faults(self) -> list[dict[str, Any]]:
        if self._active_faults_fetcher is not None:
            return await self._active_faults_fetcher()
        url = f"{self._settings.DEMO_SHOP_BASE_URL}/api/v1/faults/active"
        try:
            async with httpx.AsyncClient(trust_env=False) as client:
                resp = await client.get(url, timeout=1.5)
                if resp.status_code != 200:
                    return []
                body = resp.json()
                faults = body.get("active_faults", []) if isinstance(body, dict) else []
                return [f for f in faults if isinstance(f, dict)]
        except Exception:
            return []

    async def _deactivate_fault(self, fault_id: str) -> dict[str, Any]:
        if fault_id not in ALLOWLISTED_FAULT_IDS:
            raise RecoveryConflictError(f"Fault '{fault_id}' is not allowlisted for deactivation.")
        if self._fault_deactivator is not None:
            return await self._fault_deactivator(fault_id)
        url = f"{self._settings.DEMO_SHOP_BASE_URL}/api/v1/faults/{fault_id}/deactivate"
        async with httpx.AsyncClient(trust_env=False) as client:
            resp = await client.post(url, timeout=5.0)
            if resp.status_code != 200:
                raise RecoveryError(
                    f"Demo Shop fault deactivation returned HTTP {resp.status_code}.",
                    status_code=502,
                )
            return resp.json()

    def set_autonomous_mode(
        self,
        *,
        enabled: bool,
        actor: str,
        token_header: str | None,
    ) -> bool:
        """Toggle controlled autonomous remediation mode (LOW-risk DEACTIVATE_FAULT only)."""
        verify_operator_token(self._settings, token_header)
        self._settings.AUTONOMOUS_RECOVERY_ENABLED = bool(enabled)
        logger.warning(
            "Autonomous recovery mode set to %s by operator '%s'",
            self._settings.AUTONOMOUS_RECOVERY_ENABLED,
            actor,
        )
        return self._settings.AUTONOMOUS_RECOVERY_ENABLED

    async def process_autonomous_remediations(self) -> int:
        """When AUTONOMOUS_RECOVERY_ENABLED=true, plan & execute LOW-risk DEACTIVATE_FAULT only."""
        if not self._settings.AUTONOMOUS_RECOVERY_ENABLED:
            return 0
        if not is_recovery_enabled(self._settings):
            return 0

        with self._session_factory() as session:
            open_incidents = list(
                session.scalars(
                    select(Incident)
                    .where(
                        Incident.status != IncidentStatus.RESOLVED.value,
                        exists(
                            select(Investigation.id).where(
                                Investigation.incident_id == Incident.id,
                                Investigation.status == InvestigationStatus.COMPLETED.value,
                            )
                        ),
                        ~exists(
                            select(RecoveryPlan.id).where(
                                RecoveryPlan.incident_id == Incident.id
                            )
                        ),
                    )
                    .order_by(Incident.started_at.asc())
                ).all()
            )
            candidate_ids = [inc.id for inc in open_incidents]

        handled = 0
        for inc_id in candidate_ids:
            try:
                plan = await self.generate_plan(inc_id)
                if (
                    plan.status == RecoveryPlanStatus.VALIDATED.value
                    and plan.action == RecoveryAction.DEACTIVATE_FAULT.value
                    and plan.risk == RecoveryRisk.LOW.value
                ):
                    token = self._settings.RECOVERY_OPERATOR_TOKEN
                    approved = self.approve_plan(
                        plan.id,
                        actor="autonomous-policy",
                        reason="Controlled autonomous remediation for LOW-risk active fault.",
                        token_header=token,
                    )
                    await self.enqueue_execution(
                        approved.id,
                        actor="autonomous-policy",
                        token_header=token,
                    )
                    handled += 1
            except Exception as exc:
                logger.warning(
                    "Autonomous remediation skipped for incident #%d: %s",
                    inc_id,
                    type(exc).__name__,
                )
        return handled

    @property
    def executor_client(self) -> RecoveryExecutorClient:
        return self._executor_client

    def recover_on_startup(self) -> int:
        """Mark leftover QUEUED/RUNNING recovery executions FAILED (INTERRUPTED); never rerun."""
        now = self._clock.now()
        interrupted_count = 0
        with self._session_factory() as session:
            leftover = list(
                session.scalars(
                    select(RecoveryExecution).where(
                        RecoveryExecution.status.in_(
                            (
                                RecoveryExecutionStatus.QUEUED.value,
                                RecoveryExecutionStatus.RUNNING.value,
                            )
                        )
                    )
                ).all()
            )
            for row in leftover:
                row.status = RecoveryExecutionStatus.FAILED.value
                row.error_code = "INTERRUPTED"
                row.error_message = (
                    "Recovery execution interrupted by Sentinel restart; "
                    "outcome unknown and never automatically retried."
                )
                row.completed_at = now
                _append_incident_event(
                    session,
                    incident_id=row.incident_id,
                    event_type=IncidentEventType.RECOVERY_FAILED,
                    message=f"Recovery execution #{row.id} marked FAILED (INTERRUPTED) after restart.",
                    details={
                        "execution_id": row.id,
                        "plan_id": row.plan_id,
                        "action": row.action,
                        "target": row.target,
                        "error_code": "INTERRUPTED",
                    },
                    occurred_at=now,
                )
                interrupted_count += 1
            session.commit()
        return interrupted_count

    async def start(self) -> None:
        if self._running:
            return
        self._running = True

        async def _worker_loop() -> None:
            try:
                await asyncio.to_thread(self.recover_on_startup)
            except Exception as exc:
                logger.warning(
                    "Recovery startup cleanup deferred/failed: %s",
                    type(exc).__name__,
                )
            while True:
                execution_id = await self._queue.get()
                try:
                    await self.execute_execution(execution_id)
                except Exception as exc:
                    logger.warning(
                        "Recovery execution #%d raised unexpected %s",
                        execution_id,
                        type(exc).__name__,
                    )
                finally:
                    self._queue.task_done()

        async def _auto_loop() -> None:
            while self._running:
                await asyncio.sleep(5.0)
                if self._settings.AUTONOMOUS_RECOVERY_ENABLED:
                    try:
                        await self.process_autonomous_remediations()
                    except Exception as exc:
                        logger.warning("Autonomous recovery loop error: %s", type(exc).__name__)

        self._worker_task = asyncio.create_task(
            _worker_loop(), name="recovery-executor-worker"
        )
        self._auto_task = asyncio.create_task(
            _auto_loop(), name="recovery-autonomous-scanner"
        )

    async def stop(self) -> None:
        self._running = False
        for task in (self._worker_task, self._auto_task):
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        self._worker_task = None
        self._auto_task = None

    async def generate_plan(self, incident_id: int) -> RecoveryPlan:
        """Create a deterministic, policy-checked recovery plan for an unresolved incident."""
        if not is_recovery_enabled(self._settings):
            raise RecoveryDisabledError()

        now = self._clock.now()
        with self._session_factory() as session:
            incident = session.scalar(
                select(Incident).where(Incident.id == incident_id)
            )
            if incident is None:
                raise RecoveryNotFoundError(f"Incident {incident_id} not found.")
            if incident.status == IncidentStatus.RESOLVED.value:
                raise RecoveryConflictError(
                    f"Incident {incident_id} is already RESOLVED; recovery plan refused."
                )

            investigation = session.scalar(
                select(Investigation)
                .where(
                    Investigation.incident_id == incident_id,
                    Investigation.status == InvestigationStatus.COMPLETED.value,
                )
                .order_by(desc(Investigation.completed_at), desc(Investigation.id))
                .limit(1)
            )
            if investigation is None:
                raise RecoveryConflictError(
                    f"Incident {incident_id} has no COMPLETED investigation yet; "
                    "wait for or trigger an investigation before planning recovery."
                )

            active_incidents = list(
                session.scalars(
                    select(Incident).where(
                        Incident.status != IncidentStatus.RESOLVED.value
                    )
                ).all()
            )
            session.expunge_all()

        container_state: ContainerState | None = None
        try:
            container_state = await self._executor_client.get_container_state(
                "demo-shop"
            )
        except ExecutorError as exc:
            logger.warning(
                "Executor state query failed during planning for incident #%d: %s",
                incident_id,
                exc.code,
            )

        active_faults = await self._fetch_active_faults()
        decision = plan_deterministic_recovery(
            settings=self._settings,
            incident=incident,
            investigation=investigation,
            active_incidents=active_incidents,
            container_state=container_state,
            active_faults=active_faults,
        )
        policy_payload = decision.policy_result.model_dump(mode="json")
        if decision.fault_id is not None:
            policy_payload["remediation_params"] = {"fault_id": decision.fault_id}

        with self._session_factory() as session:
            plan = RecoveryPlan(
                incident_id=incident.id,
                investigation_id=investigation.id,
                action=decision.action.value,
                target=decision.target,
                risk=decision.risk.value,
                status=decision.plan_status.value,
                reason=decision.reason,
                policy_result=policy_payload,
                created_at=now,
            )
            session.add(plan)
            session.flush()

            if decision.plan_status == RecoveryPlanStatus.VALIDATED:
                ttl = timedelta(seconds=self._settings.RECOVERY_APPROVAL_TTL_SECONDS)
                session.add(
                    RecoveryApproval(
                        plan_id=plan.id,
                        status=RecoveryApprovalStatus.PENDING.value,
                        expires_at=now + ttl,
                        created_at=now,
                    )
                )

            _append_incident_event(
                session,
                incident_id=incident.id,
                event_type=IncidentEventType.RECOVERY_PLANNED,
                message=(
                    f"Recovery plan #{plan.id}: {plan.action}"
                    + (f" on {plan.target}" if plan.target else "")
                    + f" ({plan.status})."
                ),
                details={
                    "plan_id": plan.id,
                    "investigation_id": investigation.id,
                    "action": plan.action,
                    "target": plan.target,
                    "risk": plan.risk,
                    "status": plan.status,
                },
                occurred_at=now,
            )
            session.commit()
            return _load_plan_with_relations(session, plan.id)

    def approve_plan(
        self,
        plan_id: int,
        *,
        actor: str,
        reason: str | None,
        token_header: str | None,
    ) -> RecoveryPlan:
        """Record one-time human approval for a VALIDATED plan."""
        verify_operator_token(self._settings, token_header)
        now = self._clock.now()

        with self._session_factory() as session:
            plan = session.scalar(
                select(RecoveryPlan)
                .where(RecoveryPlan.id == plan_id)
                .with_for_update()
            )
            if plan is None:
                raise RecoveryNotFoundError(f"Recovery plan {plan_id} not found.")
            if (
                plan.status != RecoveryPlanStatus.VALIDATED.value
                or plan.action == RecoveryAction.NO_SAFE_ACTION.value
            ):
                raise RecoveryConflictError(
                    f"Recovery plan #{plan_id} ({plan.action}/{plan.status}) cannot be approved."
                )

            incident = session.scalar(
                select(Incident).where(Incident.id == plan.incident_id)
            )
            if incident is None or incident.status == IncidentStatus.RESOLVED.value:
                raise RecoveryConflictError(
                    f"Incident #{plan.incident_id} is already RESOLVED; approval refused."
                )

            approval = session.scalar(
                select(RecoveryApproval)
                .where(RecoveryApproval.plan_id == plan_id)
                .with_for_update()
            )
            if approval is None:
                raise RecoveryConflictError(
                    f"Recovery plan #{plan_id} has no approval record."
                )
            if approval.status != RecoveryApprovalStatus.PENDING.value:
                raise RecoveryConflictError(
                    f"Approval already finalized with status '{approval.status}'."
                )
            if now >= approval.expires_at:
                approval.status = RecoveryApprovalStatus.EXPIRED.value
                approval.decided_at = now
                approval.reason = "Approval window expired before operator decision."
                _append_incident_event(
                    session,
                    incident_id=plan.incident_id,
                    event_type=IncidentEventType.RECOVERY_REJECTED,
                    message=f"Recovery plan #{plan.id} approval expired.",
                    details={"plan_id": plan.id, "status": "EXPIRED"},
                    occurred_at=now,
                )
                session.commit()
                raise RecoveryConflictError(
                    f"Recovery plan #{plan_id} approval expired at {approval.expires_at.isoformat()}."
                )

            approval.status = RecoveryApprovalStatus.APPROVED.value
            approval.actor = actor
            approval.reason = reason
            approval.decided_at = now
            _append_incident_event(
                session,
                incident_id=plan.incident_id,
                event_type=IncidentEventType.RECOVERY_APPROVED,
                message=f"Recovery plan #{plan.id} ({plan.action} on {plan.target}) approved by {actor}.",
                details={
                    "plan_id": plan.id,
                    "actor": actor,
                    "reason": reason,
                    "expires_at": approval.expires_at.isoformat(),
                },
                occurred_at=now,
            )
            session.commit()
            return _load_plan_with_relations(session, plan.id)

    def reject_plan(
        self,
        plan_id: int,
        *,
        actor: str,
        reason: str,
        token_header: str | None,
    ) -> RecoveryPlan:
        """Record one-time human rejection for a recovery plan."""
        verify_operator_token(self._settings, token_header)
        now = self._clock.now()

        with self._session_factory() as session:
            plan = session.scalar(
                select(RecoveryPlan)
                .where(RecoveryPlan.id == plan_id)
                .with_for_update()
            )
            if plan is None:
                raise RecoveryNotFoundError(f"Recovery plan {plan_id} not found.")

            approval = session.scalar(
                select(RecoveryApproval)
                .where(RecoveryApproval.plan_id == plan_id)
                .with_for_update()
            )
            if approval is None:
                raise RecoveryConflictError(
                    f"Recovery plan #{plan_id} ({plan.action}/{plan.status}) cannot be rejected."
                )
            if approval.status != RecoveryApprovalStatus.PENDING.value:
                raise RecoveryConflictError(
                    f"Approval already finalized with status '{approval.status}'."
                )
            if now >= approval.expires_at:
                approval.status = RecoveryApprovalStatus.EXPIRED.value
                approval.decided_at = now
                plan.status = RecoveryPlanStatus.REJECTED.value
                session.commit()
                raise RecoveryConflictError(
                    f"Recovery plan #{plan_id} approval expired before rejection."
                )

            approval.status = RecoveryApprovalStatus.REJECTED.value
            approval.actor = actor
            approval.reason = reason
            approval.decided_at = now
            plan.status = RecoveryPlanStatus.REJECTED.value
            _append_incident_event(
                session,
                incident_id=plan.incident_id,
                event_type=IncidentEventType.RECOVERY_REJECTED,
                message=f"Recovery plan #{plan.id} rejected by {actor}: {reason}",
                details={"plan_id": plan.id, "actor": actor, "reason": reason},
                occurred_at=now,
            )
            session.commit()
            return _load_plan_with_relations(session, plan.id)

    async def enqueue_execution(
        self,
        plan_id: int,
        *,
        actor: str,
        token_header: str | None,
    ) -> RecoveryExecution:
        """Re-verify policy, approval, incident, and container state, then queue execution."""
        verify_operator_token(self._settings, token_header)
        now = self._clock.now()

        with self._session_factory() as session:
            plan = session.scalar(
                select(RecoveryPlan).where(RecoveryPlan.id == plan_id)
            )
            if plan is None:
                raise RecoveryNotFoundError(f"Recovery plan {plan_id} not found.")
            if (
                plan.status != RecoveryPlanStatus.VALIDATED.value
                or plan.action not in REMEDIABLE_ACTION_VALUES
                or plan.target not in ALLOWLISTED_TARGETS
            ):
                raise RecoveryConflictError(
                    f"Plan #{plan_id} is not eligible for execution ({plan.action}/{plan.status})."
                )

            incident = session.scalar(
                select(Incident).where(Incident.id == plan.incident_id)
            )
            if incident is None or incident.status == IncidentStatus.RESOLVED.value:
                raise RecoveryConflictError(
                    f"Incident #{plan.incident_id} is RESOLVED; execution refused."
                )

            approval = session.scalar(
                select(RecoveryApproval).where(RecoveryApproval.plan_id == plan_id)
            )
            if approval is None or approval.status == RecoveryApprovalStatus.PENDING.value:
                raise RecoveryConflictError(
                    f"Plan #{plan_id} has not been approved; human approval is required."
                )
            if approval.status != RecoveryApprovalStatus.APPROVED.value:
                raise RecoveryConflictError(
                    f"Plan #{plan_id} approval is '{approval.status}' and cannot execute."
                )
            if now >= approval.expires_at:
                approval.status = RecoveryApprovalStatus.EXPIRED.value
                approval.reason = "Approval expired before execution."
                session.commit()
                raise RecoveryConflictError(
                    f"Plan #{plan_id} approval expired at {approval.expires_at.isoformat()}."
                )

            existing_for_plan = session.scalar(
                select(RecoveryExecution.id).where(RecoveryExecution.plan_id == plan_id)
            )
            if existing_for_plan is not None:
                raise RecoveryConflictError(
                    f"Plan #{plan_id} has already been executed (single-use approval)."
                )

            active_for_target = session.scalar(
                select(RecoveryExecution.id).where(
                    RecoveryExecution.target == plan.target,
                    RecoveryExecution.status.in_(
                        (
                            RecoveryExecutionStatus.QUEUED.value,
                            RecoveryExecutionStatus.RUNNING.value,
                        )
                    ),
                )
            )
            if active_for_target is not None:
                raise RecoveryConflictError(
                    f"Another recovery execution (#{active_for_target}) is active on '{plan.target}'."
                )

            target = plan.target
            action = plan.action
            session.expunge_all()

        # Recheck live container state BEFORE creating QUEUED execution
        try:
            before_state = await self._executor_client.get_container_state(target)
        except ExecutorError as exc:
            raise RecoveryError(exc.message, status_code=exc.status_code) from exc

        _validate_prestate_or_raise(action, target, before_state)

        with self._session_factory() as session:
            # Re-verify atomically under lock right before INSERT
            now_insert = self._clock.now()
            approval_row = session.scalar(
                select(RecoveryApproval)
                .where(RecoveryApproval.plan_id == plan_id)
                .with_for_update()
            )
            if approval_row is None or approval_row.status != RecoveryApprovalStatus.APPROVED.value:
                raise RecoveryConflictError("Approval state changed before queuing.")
            if now_insert >= approval_row.expires_at:
                approval_row.status = RecoveryApprovalStatus.EXPIRED.value
                session.commit()
                raise RecoveryConflictError("Approval expired before queuing.")

            execution = RecoveryExecution(
                plan_id=plan_id,
                incident_id=incident.id,
                action=action,
                target=target,
                status=RecoveryExecutionStatus.QUEUED.value,
                before_state=before_state.to_dict(),
                verification_status=RecoveryVerificationStatus.NOT_VERIFIED.value,
                created_at=now_insert,
            )
            session.add(execution)
            try:
                session.flush()
            except IntegrityError as exc:
                session.rollback()
                raise RecoveryConflictError(
                    f"Execution refused: duplicate plan execution or active target execution for '{target}'."
                ) from exc

            _append_incident_event(
                session,
                incident_id=incident.id,
                event_type=IncidentEventType.RECOVERY_STARTED,
                message=f"Recovery execution #{execution.id} queued ({action} on {target}) by {actor}.",
                details={
                    "execution_id": execution.id,
                    "plan_id": plan_id,
                    "actor": actor,
                    "action": action,
                    "target": target,
                    "before_state": before_state.to_dict(),
                },
                occurred_at=now_insert,
            )
            session.commit()
            session.refresh(execution)

        self._queue.put_nowait(execution.id)
        return execution

    async def execute_execution(self, execution_id: int) -> None:
        """Perform final pre-flight checks, call internal executor once, and record audit result."""
        async with self._exec_lock:
            now = self._clock.now()
            with self._session_factory() as session:
                exec_row = session.scalar(
                    select(RecoveryExecution).where(RecoveryExecution.id == execution_id)
                )
                if (
                    exec_row is None
                    or exec_row.status != RecoveryExecutionStatus.QUEUED.value
                ):
                    return

                plan = session.scalar(
                    select(RecoveryPlan).where(RecoveryPlan.id == exec_row.plan_id)
                )
                approval = session.scalar(
                    select(RecoveryApproval).where(
                        RecoveryApproval.plan_id == exec_row.plan_id
                    )
                )
                incident = session.scalar(
                    select(Incident).where(Incident.id == exec_row.incident_id)
                )

                exec_row.status = RecoveryExecutionStatus.RUNNING.value
                exec_row.started_at = now
                session.commit()

                abort_code: str | None = None
                abort_msg: str | None = None
                if (
                    plan is None
                    or plan.status != RecoveryPlanStatus.VALIDATED.value
                    or plan.target not in ALLOWLISTED_TARGETS
                    or plan.action not in REMEDIABLE_ACTION_VALUES
                ):
                    abort_code = "POLICY_INVALID"
                    abort_msg = "Plan policy validation or allowlist no longer holds."
                elif incident is None or incident.status == IncidentStatus.RESOLVED.value:
                    abort_code = "INCIDENT_RESOLVED"
                    abort_msg = "Incident resolved before recovery execution ran."
                elif (
                    approval is None
                    or approval.status != RecoveryApprovalStatus.APPROVED.value
                ):
                    abort_code = "APPROVAL_INVALID"
                    abort_msg = "Approval is missing or no longer APPROVED."
                elif now >= approval.expires_at:
                    approval.status = RecoveryApprovalStatus.EXPIRED.value
                    abort_code = "APPROVAL_EXPIRED"
                    abort_msg = "Approval expired right before execution."

                if abort_code is not None:
                    self._mark_failed_locked(
                        session,
                        exec_row=exec_row,
                        error_code=abort_code,
                        error_message=abort_msg or "Pre-execution check refused.",
                        after_state=None,
                    )
                    session.commit()
                    return

                action = exec_row.action
                target = exec_row.target
                remediation_params = (plan.policy_result or {}).get("remediation_params") or {}
                fault_id = (
                    str(remediation_params.get("fault_id"))
                    if isinstance(remediation_params, dict) and remediation_params.get("fault_id")
                    else None
                )

            if action == RecoveryAction.DEACTIVATE_FAULT.value:
                if not fault_id or fault_id not in ALLOWLISTED_FAULT_IDS:
                    self._finalize_failure(
                        execution_id,
                        error_code="INVALID_FAULT_TARGET",
                        error_message=f"Fault ID '{fault_id}' is missing or outside allowlist.",
                        after_state=None,
                    )
                    return
                try:
                    live_state = await self._executor_client.get_container_state(target)
                except ExecutorError:
                    live_state = ContainerState(target=target, exists=True, status="running")
                before_payload = {
                    **live_state.to_dict(),
                    "fault_id": fault_id,
                    "fault_enabled": True,
                }
                try:
                    deact_res = await self._deactivate_fault(fault_id)
                except RecoveryError as exc:
                    self._finalize_failure(
                        execution_id,
                        error_code=f"HTTP_{exc.status_code}",
                        error_message=exc.message,
                        after_state=None,
                    )
                    return
                except Exception as exc:
                    self._finalize_failure(
                        execution_id,
                        error_code="FAULT_DEACTIVATE_ERROR",
                        error_message=f"Fault deactivation error ({type(exc).__name__}).",
                        after_state=None,
                    )
                    return
                after_payload = {
                    **live_state.to_dict(),
                    "fault_id": fault_id,
                    "fault_enabled": bool(((deact_res or {}).get("fault") or {}).get("enabled", False)),
                }
                done_at = self._clock.now()
                with self._session_factory() as session:
                    exec_row = session.scalar(
                        select(RecoveryExecution).where(RecoveryExecution.id == execution_id)
                    )
                    if exec_row is None:
                        return
                    exec_row.before_state = before_payload
                    exec_row.after_state = after_payload
                    exec_row.completed_at = done_at
                    exec_row.verification_status = RecoveryVerificationStatus.NOT_VERIFIED.value
                    exec_row.status = RecoveryExecutionStatus.SUCCEEDED.value
                    exec_row.error_code = None
                    exec_row.error_message = None
                    _append_incident_event(
                        session,
                        incident_id=exec_row.incident_id,
                        event_type=IncidentEventType.RECOVERY_SUCCEEDED,
                        message=(
                            f"Recovery execution #{exec_row.id} deactivated fault {fault_id} on {target}; "
                            "awaiting post-recovery verification."
                        ),
                        details={
                            "execution_id": exec_row.id,
                            "plan_id": exec_row.plan_id,
                            "action": action,
                            "target": target,
                            "fault_id": fault_id,
                            "verification_status": exec_row.verification_status,
                            "after_state": after_payload,
                        },
                        occurred_at=done_at,
                    )
                    session.commit()
                if self._on_execution_succeeded is not None:
                    try:
                        self._on_execution_succeeded(execution_id)
                    except Exception as exc:
                        logger.warning(
                            "Failed to enqueue verification for execution #%d: %s",
                            execution_id,
                            type(exc).__name__,
                        )
                return

            # Re-check live container state right before sending Docker action
            try:
                live_state = await self._executor_client.get_container_state(target)
                _validate_prestate_or_raise(action, target, live_state)
            except RecoveryConflictError as exc:
                self._finalize_failure(
                    execution_id,
                    error_code="STATE_CHANGED_BEFORE_EXECUTION",
                    error_message=exc.message,
                    after_state=None,
                )
                return
            except ExecutorError as exc:
                self._finalize_failure(
                    execution_id,
                    error_code=exc.code,
                    error_message=exc.message,
                    after_state=None,
                )
                return

            # Single non-retried Docker execution
            try:
                result = await self._executor_client.execute_action(action, target)
            except ExecutorError as exc:
                self._finalize_failure(
                    execution_id,
                    error_code=exc.code,
                    error_message=exc.message,
                    after_state=None,
                )
                return

            after_status = str(result.after_state.get("status", "unknown"))
            done_at = self._clock.now()
            with self._session_factory() as session:
                exec_row = session.scalar(
                    select(RecoveryExecution).where(RecoveryExecution.id == execution_id)
                )
                if exec_row is None:
                    return
                exec_row.before_state = result.before_state
                exec_row.after_state = result.after_state
                exec_row.completed_at = done_at
                exec_row.verification_status = RecoveryVerificationStatus.NOT_VERIFIED.value

                if result.after_state.get("exists") and after_status == "running":
                    exec_row.status = RecoveryExecutionStatus.SUCCEEDED.value
                    exec_row.error_code = None
                    exec_row.error_message = None
                    _append_incident_event(
                        session,
                        incident_id=exec_row.incident_id,
                        event_type=IncidentEventType.RECOVERY_SUCCEEDED,
                        message=(
                            f"Recovery execution #{exec_row.id} completed {action} on {target}; "
                            "container is running (recovery not verified)."
                        ),
                        details={
                            "execution_id": exec_row.id,
                            "plan_id": exec_row.plan_id,
                            "action": action,
                            "target": target,
                            "verification_status": exec_row.verification_status,
                            "after_state": result.after_state,
                        },
                        occurred_at=done_at,
                    )
                else:
                    self._mark_failed_locked(
                        session,
                        exec_row=exec_row,
                        error_code="POST_CHECK_NOT_RUNNING",
                        error_message=(
                            f"Docker action finished but container state is '{after_status}' instead of 'running'."
                        ),
                        after_state=result.after_state,
                    )
                succeeded = exec_row.status == RecoveryExecutionStatus.SUCCEEDED.value
                session.commit()

            if succeeded and self._on_execution_succeeded is not None:
                try:
                    self._on_execution_succeeded(execution_id)
                except Exception as exc:
                    logger.warning(
                        "Failed to enqueue verification for execution #%d: %s",
                        execution_id,
                        type(exc).__name__,
                    )

    def _mark_failed_locked(
        self,
        session: Session,
        *,
        exec_row: RecoveryExecution,
        error_code: str,
        error_message: str,
        after_state: dict[str, Any] | None,
    ) -> None:
        done_at = self._clock.now()
        exec_row.status = RecoveryExecutionStatus.FAILED.value
        exec_row.error_code = error_code[:64]
        exec_row.error_message = error_message[:500]
        if after_state is not None:
            exec_row.after_state = after_state
        exec_row.completed_at = done_at
        _append_incident_event(
            session,
            incident_id=exec_row.incident_id,
            event_type=IncidentEventType.RECOVERY_FAILED,
            message=f"Recovery execution #{exec_row.id} failed ({error_code}): {error_message[:200]}",
            details={
                "execution_id": exec_row.id,
                "plan_id": exec_row.plan_id,
                "error_code": error_code[:64],
                "error_message": error_message[:500],
            },
            occurred_at=done_at,
        )

    def _finalize_failure(
        self,
        execution_id: int,
        *,
        error_code: str,
        error_message: str,
        after_state: dict[str, Any] | None,
    ) -> None:
        with self._session_factory() as session:
            exec_row = session.scalar(
                select(RecoveryExecution).where(RecoveryExecution.id == execution_id)
            )
            if exec_row is None:
                return
            self._mark_failed_locked(
                session,
                exec_row=exec_row,
                error_code=error_code,
                error_message=error_message,
                after_state=after_state,
            )
            session.commit()


def _validate_prestate_or_raise(
    action: str, target: str, state: ContainerState
) -> None:
    if not state.exists:
        raise RecoveryConflictError(
            f"Target container '{target}' does not exist; refusing {action}."
        )
    if action == RecoveryAction.RESTART_SERVICE.value:
        if state.status != "running":
            raise RecoveryConflictError(
                f"Container '{target}' state changed to '{state.status}'; "
                "RESTART_SERVICE requires a running container."
            )
    elif action == RecoveryAction.START_SERVICE.value:
        if state.status not in STOPPED_CONTAINER_STATES:
            raise RecoveryConflictError(
                f"Container '{target}' state changed to '{state.status}'; "
                "START_SERVICE requires a stopped container."
            )
    elif action == RecoveryAction.DEACTIVATE_FAULT.value:
        if state.status != "running":
            raise RecoveryConflictError(
                f"Container '{target}' state changed to '{state.status}'; "
                "DEACTIVATE_FAULT requires a running container."
            )


def _load_plan_with_relations(session: Session, plan_id: int) -> RecoveryPlan:
    plan = session.scalar(
        select(RecoveryPlan)
        .options(
            joinedload(RecoveryPlan.approval),
            joinedload(RecoveryPlan.execution),
        )
        .where(RecoveryPlan.id == plan_id)
    )
    assert plan is not None
    return plan
