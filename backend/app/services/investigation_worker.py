"""Background AI investigation queue, concurrency limiter, and startup recovery."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable

import httpx
from sqlalchemy import exists, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.models.incident import Incident
from app.models.investigation import (
    Investigation,
    InvestigationEvidence,
    InvestigationStatus,
    InvestigationTriggerType,
)
from app.services.ai_evidence import (
    CollectedContext,
    build_investigation_context,
)
from app.services.ai_provider import (
    AIProvider,
    AIProviderError,
    resolve_ai_provider,
)
from app.services.clock import Clock, SystemClock
from app.services.collector import CollectorStatus

logger = logging.getLogger(__name__)


class InvestigationIncidentNotFoundError(Exception):
    """Raised when attempting to investigate a non-existent incident."""


class ActiveInvestigationExistsError(Exception):
    """Raised when an incident already has a QUEUED or RUNNING investigation."""


@dataclass
class AIRuntimeStatus:
    last_success_at: datetime | None = None
    last_error_at: datetime | None = None
    last_error_message: str | None = None


class InvestigationWorker:
    """Manages automatic and manual incident investigations with bounded concurrency."""

    def __init__(
        self,
        *,
        settings: Settings,
        session_factory: sessionmaker[Session],
        clock: Clock | None = None,
        collector_status_fn: Callable[[], CollectorStatus | None] | None = None,
        ai_http_client: httpx.AsyncClient | None = None,
        diagnostics_fetcher: Callable[[Settings], dict[str, Any]] | None = None,
        provider_override: AIProvider | None = None,
    ) -> None:
        self._settings = settings
        self._session_factory = session_factory
        self._clock: Clock = clock or SystemClock()
        self._collector_status_fn = collector_status_fn
        self._ai_http_client = ai_http_client
        self._diagnostics_fetcher = diagnostics_fetcher
        self._provider_override = provider_override

        self._semaphore = asyncio.Semaphore(2)
        self._queue: asyncio.Queue[int] = asyncio.Queue()
        self._worker_tasks: list[asyncio.Task[None]] = []
        self._scanner_task: asyncio.Task[None] | None = None
        self._process_started_at: datetime = self._clock.now()
        self._runtime_status = AIRuntimeStatus()
        self._running = False

    @property
    def runtime_status(self) -> AIRuntimeStatus:
        return self._runtime_status

    def active_provider_info(self) -> tuple[str, str]:
        provider = self._resolve_provider()
        return provider.provider_name, provider.model_name

    def _resolve_provider(self) -> AIProvider:
        if self._provider_override is not None:
            return self._provider_override
        return resolve_ai_provider(self._settings, http_client=self._ai_http_client)

    def recover_on_startup(self) -> list[int]:
        """Mark leftover RUNNING rows FAILED (INTERRUPTED) and return QUEUED row IDs."""
        now = self._clock.now()
        queued_ids: list[int] = []
        with self._session_factory() as session:
            running_rows = list(
                session.scalars(
                    select(Investigation).where(
                        Investigation.status == InvestigationStatus.RUNNING.value
                    )
                ).all()
            )
            for row in running_rows:
                row.status = InvestigationStatus.FAILED.value
                row.error_code = "INTERRUPTED"
                row.error_message = "Investigation interrupted by process restart."
                row.completed_at = now
                if row.started_at is not None:
                    row.duration_ms = round(
                        (now - row.started_at).total_seconds() * 1000.0, 2
                    )

            queued_rows = list(
                session.scalars(
                    select(Investigation)
                    .where(Investigation.status == InvestigationStatus.QUEUED.value)
                    .order_by(Investigation.created_at.asc(), Investigation.id.asc())
                ).all()
            )
            queued_ids = [r.id for r in queued_rows]
            session.commit()

        return queued_ids

    def enqueue_manual(self, incident_id: int) -> Investigation:
        """Create a QUEUED manual investigation or raise 404/409."""
        provider = self._resolve_provider()
        now = self._clock.now()
        with self._session_factory() as session:
            inc = session.scalar(select(Incident).where(Incident.id == incident_id))
            if inc is None:
                raise InvestigationIncidentNotFoundError(
                    f"Incident {incident_id} not found."
                )

            existing_active = session.scalar(
                select(Investigation).where(
                    Investigation.incident_id == incident_id,
                    Investigation.status.in_(
                        (
                            InvestigationStatus.QUEUED.value,
                            InvestigationStatus.RUNNING.value,
                        )
                    ),
                )
            )
            if existing_active is not None:
                raise ActiveInvestigationExistsError(
                    f"Incident {incident_id} already has an active investigation (#{existing_active.id})."
                )

            inv = Investigation(
                incident_id=incident_id,
                provider=provider.provider_name,
                model=provider.model_name,
                status=InvestigationStatus.QUEUED.value,
                trigger_type=InvestigationTriggerType.MANUAL.value,
                created_at=now,
            )
            session.add(inv)
            try:
                session.commit()
            except IntegrityError as exc:
                session.rollback()
                raise ActiveInvestigationExistsError(
                    f"Incident {incident_id} already has an active investigation."
                ) from exc
            session.refresh(inv)

        self._queue.put_nowait(inv.id)
        return inv

    def scan_and_enqueue_auto_investigations(self) -> list[int]:
        """Find new incidents past delay without any investigation and queue them."""
        if not self._settings.AI_AUTO_INVESTIGATE:
            return []

        now = self._clock.now()
        provider = self._resolve_provider()
        enqueued: list[int] = []

        with self._session_factory() as session:
            candidates = list(
                session.scalars(
                    select(Incident)
                    .where(
                        Incident.started_at >= self._process_started_at,
                        ~exists(
                            select(Investigation.id).where(
                                Investigation.incident_id == Incident.id
                            )
                        ),
                    )
                    .order_by(Incident.started_at.asc(), Incident.id.asc())
                ).all()
            )
            for inc in candidates:
                age_seconds = (now - inc.started_at).total_seconds()
                if age_seconds < self._settings.AI_AUTO_INVESTIGATE_DELAY_SECONDS:
                    continue
                inv = Investigation(
                    incident_id=inc.id,
                    provider=provider.provider_name,
                    model=provider.model_name,
                    status=InvestigationStatus.QUEUED.value,
                    trigger_type=InvestigationTriggerType.AUTOMATIC.value,
                    created_at=now,
                )
                session.add(inv)
                try:
                    session.commit()
                    session.refresh(inv)
                    enqueued.append(inv.id)
                except IntegrityError:
                    session.rollback()

        for inv_id in enqueued:
            self._queue.put_nowait(inv_id)
        return enqueued

    def _prepare_running_context(
        self, investigation_id: int
    ) -> tuple[CollectedContext, AIProvider] | None:
        now = self._clock.now()
        provider = self._resolve_provider()
        collector_st = (
            self._collector_status_fn() if self._collector_status_fn else None
        )

        with self._session_factory() as session:
            inv = session.scalar(
                select(Investigation).where(Investigation.id == investigation_id)
            )
            if inv is None or inv.status != InvestigationStatus.QUEUED.value:
                return None

            inc = session.scalar(
                select(Incident).where(Incident.id == inv.incident_id)
            )
            if inc is None:
                inv.status = InvestigationStatus.FAILED.value
                inv.error_code = "INCIDENT_MISSING"
                inv.error_message = "Associated incident no longer exists."
                inv.completed_at = now
                session.commit()
                return None

            inv.status = InvestigationStatus.RUNNING.value
            inv.provider = provider.provider_name
            inv.model = provider.model_name
            inv.started_at = now
            session.commit()

            context = build_investigation_context(
                session,
                incident=inc,
                settings=self._settings,
                now=now,
                collector_status=collector_st,
                diagnostics_fetcher=self._diagnostics_fetcher,
            )

            for item in context.items:
                session.add(
                    InvestigationEvidence(
                        investigation_id=inv.id,
                        ref=item.ref,
                        evidence_type=item.evidence_type,
                        source=item.source,
                        observed_at=item.observed_at,
                        summary=item.summary,
                        data=item.data,
                    )
                )
            session.commit()
            return context, provider

    def _finalize_success(
        self,
        investigation_id: int,
        *,
        provider: str,
        model: str,
        report: dict[str, Any],
        duration_ms: float,
    ) -> None:
        now = self._clock.now()
        with self._session_factory() as session:
            inv = session.scalar(
                select(Investigation).where(Investigation.id == investigation_id)
            )
            if inv is None:
                return
            inv.status = InvestigationStatus.COMPLETED.value
            inv.provider = provider
            inv.model = model
            inv.report = report
            inv.error_code = None
            inv.error_message = None
            inv.completed_at = now
            inv.duration_ms = round(duration_ms, 2)
            session.commit()
        self._runtime_status.last_success_at = now

    def _finalize_failure(
        self,
        investigation_id: int,
        *,
        error_code: str,
        error_message: str,
        duration_ms: float,
    ) -> None:
        now = self._clock.now()
        with self._session_factory() as session:
            inv = session.scalar(
                select(Investigation).where(Investigation.id == investigation_id)
            )
            if inv is None:
                return
            inv.status = InvestigationStatus.FAILED.value
            inv.error_code = error_code[:64]
            inv.error_message = error_message[:500]
            inv.completed_at = now
            inv.duration_ms = round(duration_ms, 2)
            session.commit()
        self._runtime_status.last_error_at = now
        self._runtime_status.last_error_message = error_message[:500]

    async def execute_investigation(self, investigation_id: int) -> None:
        """Run one investigation bounded by concurrency semaphore."""
        async with self._semaphore:
            started_mono = time.perf_counter()
            prepared = await asyncio.to_thread(
                self._prepare_running_context, investigation_id
            )
            if prepared is None:
                return
            context, provider = prepared

            try:
                result = await provider.investigate(context)
                duration_ms = (time.perf_counter() - started_mono) * 1000.0
                await asyncio.to_thread(
                    self._finalize_success,
                    investigation_id,
                    provider=result.provider,
                    model=result.model,
                    report=result.report,
                    duration_ms=duration_ms,
                )
            except AIProviderError as exc:
                duration_ms = (time.perf_counter() - started_mono) * 1000.0
                logger.warning(
                    "Investigation #%d failed (%s): %s",
                    investigation_id,
                    exc.code,
                    exc.message,
                )
                await asyncio.to_thread(
                    self._finalize_failure,
                    investigation_id,
                    error_code=exc.code,
                    error_message=exc.message,
                    duration_ms=duration_ms,
                )
            except Exception as exc:
                duration_ms = (time.perf_counter() - started_mono) * 1000.0
                logger.exception(
                    "Unexpected failure during investigation #%d: %s",
                    investigation_id,
                    type(exc).__name__,
                )
                await asyncio.to_thread(
                    self._finalize_failure,
                    investigation_id,
                    error_code="INTERNAL_ERROR",
                    error_message=f"Investigation failed unexpectedly ({type(exc).__name__}).",
                    duration_ms=duration_ms,
                )

    async def start(self) -> None:
        """Start worker tasks, run startup recovery asynchronously, and poll auto-investigations."""
        if self._running:
            return
        self._running = True
        self._process_started_at = self._clock.now()

        async def _worker_loop(worker_idx: int) -> None:
            while True:
                inv_id = await self._queue.get()
                try:
                    await self.execute_investigation(inv_id)
                except Exception as exc:
                    logger.warning(
                        "Worker %d failed on investigation #%d: %s",
                        worker_idx,
                        inv_id,
                        type(exc).__name__,
                    )
                finally:
                    self._queue.task_done()

        async def _auto_scan_loop() -> None:
            try:
                queued_ids = await asyncio.to_thread(self.recover_on_startup)
                for inv_id in queued_ids:
                    self._queue.put_nowait(inv_id)
            except Exception as exc:
                logger.warning(
                    "Investigation startup recovery deferred/failed: %s",
                    type(exc).__name__,
                )

            while True:
                await asyncio.sleep(2.0)
                try:
                    await asyncio.to_thread(self.scan_and_enqueue_auto_investigations)
                except Exception as exc:
                    logger.warning(
                        "Auto-investigation scan failed: %s", type(exc).__name__
                    )

        self._worker_tasks = [
            asyncio.create_task(_worker_loop(idx), name=f"ai-worker-{idx}")
            for idx in range(2)
        ]
        self._scanner_task = asyncio.create_task(
            _auto_scan_loop(), name="ai-auto-investigate-scanner"
        )

    async def stop(self) -> None:
        """Cancel and await all investigation background tasks cleanly."""
        self._running = False
        tasks = list(self._worker_tasks)
        if self._scanner_task is not None:
            tasks.append(self._scanner_task)
        for task in tasks:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self._worker_tasks.clear()
        self._scanner_task = None
