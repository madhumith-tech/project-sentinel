"""In-memory, thread-safe, bounded failure-injection engine for Demo Shop."""

from __future__ import annotations

import asyncio
import contextlib
import threading
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from app.core.config import DemoShopSettings


class FaultEngineError(Exception):
    """Base exception for fault engine operations."""


class FaultNotFoundError(FaultEngineError):
    """Raised when an unknown fault ID is requested."""


class FaultAlreadyActiveError(FaultEngineError):
    """Raised when trying to activate an already-active fault."""


class FaultInjectionDisabledError(FaultEngineError):
    """Raised when fault injection is disabled or forbidden in the current environment."""


class FaultConfigValidationError(FaultEngineError):
    """Raised when fault activation parameters or duration violate server bounds."""


@dataclass(frozen=True)
class FaultDefinition:
    """Static metadata and parameter bounds for a registered fault."""

    id: str
    name: str
    description: str
    param_type: str  # "latency" | "error_rate" | "hold_seconds" | "rps" | "none"
    default_config: dict[str, Any]
    severity: str = "HIGH"
    affected_component: str = "platform"
    affected_endpoints: tuple[str, ...] = ()


@dataclass
class FaultRuntimeState:
    """Mutable runtime state for a single registered fault."""

    definition: FaultDefinition
    enabled: bool = False
    config: dict[str, Any] = field(default_factory=dict)
    activated_at: datetime | None = None
    expires_at: datetime | None = None


class FaultEngine:
    """Thread-safe registry and lifecycle manager for controlled faults F001-F006."""

    def __init__(self, settings: DemoShopSettings) -> None:
        self._settings = settings
        self._lock = threading.RLock()
        self._audit_history: deque[dict[str, Any]] = deque(maxlen=200)
        self._watcher_task: asyncio.Task[None] | None = None

        max_latency = settings.FAULT_MAX_LATENCY_SECONDS
        default_latency = min(2.0, max_latency)

        definitions = (
            FaultDefinition(
                id="F001",
                name="Database Latency",
                description=(
                    "Injects a fixed server-validated SELECT pg_sleep delay inside "
                    "every Demo Shop database session."
                ),
                param_type="latency",
                default_config={"latency_seconds": default_latency},
                severity="HIGH",
                affected_component="database",
                affected_endpoints=("/api/v1/products", "/api/v1/checkout", "/api/v1/health"),
            ),
            FaultDefinition(
                id="F002",
                name="Product API Latency",
                description=(
                    "Injects non-blocking async delay into Product API endpoints "
                    "(/api/v1/products*)."
                ),
                param_type="latency",
                default_config={"latency_seconds": default_latency},
                severity="MEDIUM",
                affected_component="product-api",
                affected_endpoints=("/api/v1/products", "/api/v1/inventory"),
            ),
            FaultDefinition(
                id="F003",
                name="Payment API Latency",
                description=(
                    "Injects non-blocking async delay into Payment/Checkout API endpoints "
                    "(/api/v1/checkout and /api/v1/orders*)."
                ),
                param_type="latency",
                default_config={"latency_seconds": default_latency},
                severity="MEDIUM",
                affected_component="payment-api",
                affected_endpoints=("/api/v1/checkout", "/api/v1/orders"),
            ),
            FaultDefinition(
                id="F004",
                name="Product API Error Injection",
                description=(
                    "Returns HTTP 500 Internal Server Error for Product API requests "
                    "at the configured probability."
                ),
                param_type="error_rate",
                default_config={"error_rate": 1.0},
                severity="HIGH",
                affected_component="product-api",
                affected_endpoints=("/api/v1/products",),
            ),
            FaultDefinition(
                id="F005",
                name="Payment API Error Injection",
                description=(
                    "Returns HTTP 500 Internal Server Error for Payment/Checkout API requests "
                    "at the configured probability."
                ),
                param_type="error_rate",
                default_config={"error_rate": 1.0},
                severity="HIGH",
                affected_component="payment-api",
                affected_endpoints=("/api/v1/checkout",),
            ),
            FaultDefinition(
                id="F006",
                name="Demo Database Unavailable",
                description=(
                    "Simulates unavailability of the Demo Shop database access layer "
                    "(HTTP 503) without affecting PostgreSQL or Sentinel."
                ),
                param_type="none",
                default_config={},
                severity="CRITICAL",
                affected_component="database",
                affected_endpoints=("/api/v1/products", "/api/v1/checkout", "/api/v1/health"),
            ),
            FaultDefinition(
                id="F007",
                name="Database Connection Pressure",
                description=(
                    "Holds bounded PostgreSQL pool connections during Demo Shop queries "
                    "to elevate pool utilization and query wait time."
                ),
                param_type="hold_seconds",
                default_config={"hold_seconds": min(1.2, max_latency)},
                severity="HIGH",
                affected_component="database",
                affected_endpoints=("/api/v1/products", "/api/v1/checkout"),
            ),
            FaultDefinition(
                id="F008",
                name="Payment API Timeout",
                description=(
                    "Delays payment gateway handling and aborts checkout with HTTP 504 "
                    "before creating duplicate orders."
                ),
                param_type="latency",
                default_config={"latency_seconds": min(1.5, max_latency)},
                severity="HIGH",
                affected_component="payment-api",
                affected_endpoints=("/api/v1/checkout",),
            ),
            FaultDefinition(
                id="F009",
                name="Inventory API Latency",
                description=(
                    "Injects non-blocking async delay into Demo Shop inventory stock "
                    "lookups (/api/v1/inventory)."
                ),
                param_type="latency",
                default_config={"latency_seconds": min(1.5, max_latency)},
                severity="MEDIUM",
                affected_component="product-api",
                affected_endpoints=("/api/v1/inventory",),
            ),
            FaultDefinition(
                id="F010",
                name="Controlled Traffic Spike",
                description=(
                    "Generates bounded internal catalog/inventory load against Demo Shop "
                    "endpoints at a controlled RPS rate."
                ),
                param_type="rps",
                default_config={"target_rps": 4.0},
                severity="MEDIUM",
                affected_component="platform",
                affected_endpoints=("/api/v1/products", "/api/v1/inventory"),
            ),
            FaultDefinition(
                id="F011",
                name="Service Unhealthy Probe",
                description=(
                    "Marks /api/v1/health unavailable (HTTP 503) while /api/v1/health/live "
                    "stays responsive."
                ),
                param_type="none",
                default_config={},
                severity="CRITICAL",
                affected_component="platform",
                affected_endpoints=("/api/v1/health",),
            ),
        )

        self._faults: dict[str, FaultRuntimeState] = {
            defn.id: FaultRuntimeState(
                definition=defn,
                enabled=False,
                config=dict(defn.default_config),
            )
            for defn in definitions
        }

    def _now(self) -> datetime:
        return datetime.now(timezone.utc)

    def _record_audit_locked(
        self,
        *,
        fault_id: str,
        action: str,
        config: dict[str, Any],
        duration_seconds: int | None,
        timestamp: datetime,
    ) -> None:
        self._audit_history.append(
            {
                "fault_id": fault_id,
                "action": action,
                "config": dict(config),
                "duration_seconds": duration_seconds,
                "timestamp": timestamp.isoformat(),
            }
        )

    def _purge_expired_locked(self, now: datetime | None = None) -> list[str]:
        current = now or self._now()
        expired_ids: list[str] = []
        for fault_id, state in self._faults.items():
            if state.enabled and state.expires_at is not None and current >= state.expires_at:
                prev_config = dict(state.config)
                state.enabled = False
                state.activated_at = None
                state.expires_at = None
                state.config = dict(state.definition.default_config)
                self._record_audit_locked(
                    fault_id=fault_id,
                    action="expired",
                    config=prev_config,
                    duration_seconds=None,
                    timestamp=current,
                )
                expired_ids.append(fault_id)
        return expired_ids

    def purge_expired(self) -> list[str]:
        """Expire any faults past their expires_at timestamp."""
        with self._lock:
            return self._purge_expired_locked()

    def _parameter_bounds(self, definition: FaultDefinition) -> dict[str, Any]:
        if definition.param_type == "latency":
            return {
                "latency_seconds": {
                    "min": 0.2,
                    "max": self._settings.FAULT_MAX_LATENCY_SECONDS,
                    "default": definition.default_config["latency_seconds"],
                }
            }
        if definition.param_type == "error_rate":
            return {
                "error_rate": {
                    "min": 0.1,
                    "max": 1.0,
                    "default": definition.default_config["error_rate"],
                }
            }
        if definition.param_type == "hold_seconds":
            return {
                "hold_seconds": {
                    "min": 0.2,
                    "max": self._settings.FAULT_MAX_LATENCY_SECONDS,
                    "default": definition.default_config["hold_seconds"],
                }
            }
        if definition.param_type == "rps":
            return {
                "target_rps": {
                    "min": 1.0,
                    "max": 8.0,
                    "default": definition.default_config["target_rps"],
                }
            }
        return {}

    def _serialize_fault(self, state: FaultRuntimeState) -> dict[str, Any]:
        return {
            "id": state.definition.id,
            "name": state.definition.name,
            "description": state.definition.description,
            "severity": state.definition.severity,
            "affected_component": state.definition.affected_component,
            "affected_endpoints": list(state.definition.affected_endpoints),
            "enabled": state.enabled,
            "config": dict(state.config),
            "default_config": dict(state.definition.default_config),
            "parameter_bounds": self._parameter_bounds(state.definition),
            "activated_at": state.activated_at.isoformat() if state.activated_at else None,
            "expires_at": state.expires_at.isoformat() if state.expires_at else None,
        }

    def _validate_activation_input(
        self,
        definition: FaultDefinition,
        config: dict[str, Any] | None,
        duration_seconds: int | None,
    ) -> tuple[dict[str, Any], int]:
        resolved_duration = (
            duration_seconds
            if duration_seconds is not None
            else self._settings.FAULT_DEFAULT_DURATION_SECONDS
        )
        if not isinstance(resolved_duration, int) or isinstance(resolved_duration, bool):
            raise FaultConfigValidationError("duration_seconds must be an integer.")
        if (
            resolved_duration < 10
            or resolved_duration > self._settings.FAULT_MAX_DURATION_SECONDS
        ):
            raise FaultConfigValidationError(
                f"duration_seconds must be between 10 and "
                f"{self._settings.FAULT_MAX_DURATION_SECONDS}."
            )

        raw_cfg = dict(config) if config is not None else {}

        if definition.param_type == "none":
            if raw_cfg:
                raise FaultConfigValidationError(
                    f"Fault {definition.id} does not accept configuration parameters."
                )
            return {}, resolved_duration

        if definition.param_type == "latency":
            unknown_keys = set(raw_cfg.keys()) - {"latency_seconds"}
            if unknown_keys:
                raise FaultConfigValidationError(
                    f"Unsupported parameter(s) for {definition.id}: "
                    + ", ".join(sorted(unknown_keys))
                )
            val = raw_cfg.get(
                "latency_seconds", definition.default_config["latency_seconds"]
            )
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                raise FaultConfigValidationError("latency_seconds must be a number.")
            latency = float(val)
            if latency < 0.2 or latency > self._settings.FAULT_MAX_LATENCY_SECONDS:
                raise FaultConfigValidationError(
                    f"latency_seconds must be between 0.2 and "
                    f"{self._settings.FAULT_MAX_LATENCY_SECONDS}."
                )
            return {"latency_seconds": round(latency, 3)}, resolved_duration

        if definition.param_type == "error_rate":
            unknown_keys = set(raw_cfg.keys()) - {"error_rate"}
            if unknown_keys:
                raise FaultConfigValidationError(
                    f"Unsupported parameter(s) for {definition.id}: "
                    + ", ".join(sorted(unknown_keys))
                )
            val = raw_cfg.get("error_rate", definition.default_config["error_rate"])
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                raise FaultConfigValidationError("error_rate must be a number.")
            rate = float(val)
            if rate < 0.1 or rate > 1.0:
                raise FaultConfigValidationError("error_rate must be between 0.1 and 1.0.")
            return {"error_rate": round(rate, 3)}, resolved_duration

        if definition.param_type == "hold_seconds":
            unknown_keys = set(raw_cfg.keys()) - {"hold_seconds"}
            if unknown_keys:
                raise FaultConfigValidationError(
                    f"Unsupported parameter(s) for {definition.id}: "
                    + ", ".join(sorted(unknown_keys))
                )
            val = raw_cfg.get("hold_seconds", definition.default_config["hold_seconds"])
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                raise FaultConfigValidationError("hold_seconds must be a number.")
            hold = float(val)
            if hold < 0.2 or hold > self._settings.FAULT_MAX_LATENCY_SECONDS:
                raise FaultConfigValidationError(
                    f"hold_seconds must be between 0.2 and "
                    f"{self._settings.FAULT_MAX_LATENCY_SECONDS}."
                )
            return {"hold_seconds": round(hold, 3)}, resolved_duration

        if definition.param_type == "rps":
            unknown_keys = set(raw_cfg.keys()) - {"target_rps"}
            if unknown_keys:
                raise FaultConfigValidationError(
                    f"Unsupported parameter(s) for {definition.id}: "
                    + ", ".join(sorted(unknown_keys))
                )
            val = raw_cfg.get("target_rps", definition.default_config["target_rps"])
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                raise FaultConfigValidationError("target_rps must be a number.")
            rps = float(val)
            if rps < 1.0 or rps > 8.0:
                raise FaultConfigValidationError("target_rps must be between 1.0 and 8.0.")
            return {"target_rps": round(rps, 2)}, resolved_duration

        raise FaultConfigValidationError("Unsupported fault parameter configuration.")

    def list_faults(self) -> dict[str, Any]:
        """Return all registered faults, audit history, and safety status."""
        with self._lock:
            now = self._now()
            self._purge_expired_locked(now)
            return {
                "server_time": now.isoformat(),
                "environment": self._settings.ENVIRONMENT,
                "fault_injection_enabled": self._settings.fault_injection_allowed,
                "max_duration_seconds": self._settings.FAULT_MAX_DURATION_SECONDS,
                "default_duration_seconds": self._settings.FAULT_DEFAULT_DURATION_SECONDS,
                "faults": [
                    self._serialize_fault(self._faults[fid])
                    for fid in sorted(self._faults.keys())
                ],
                "audit_history": list(reversed(self._audit_history)),
            }

    def list_active_faults(self) -> dict[str, Any]:
        """Return only currently active faults with server_time for countdown sync."""
        with self._lock:
            now = self._now()
            self._purge_expired_locked(now)
            active = [
                self._serialize_fault(self._faults[fid])
                for fid in sorted(self._faults.keys())
                if self._faults[fid].enabled
            ]
            return {
                "server_time": now.isoformat(),
                "environment": self._settings.ENVIRONMENT,
                "fault_injection_enabled": self._settings.fault_injection_allowed,
                "active_faults": active,
            }

    def activate(
        self,
        fault_id: str,
        *,
        config: dict[str, Any] | None = None,
        duration_seconds: int | None = None,
    ) -> dict[str, Any]:
        """Activate a fault with validated configuration and automatic expiration."""
        if not self._settings.fault_injection_allowed:
            if self._settings.ENVIRONMENT == "production":
                raise FaultInjectionDisabledError(
                    "Fault injection is strictly forbidden in production environment."
                )
            raise FaultInjectionDisabledError(
                "Fault injection is disabled by server configuration."
            )

        with self._lock:
            now = self._now()
            self._purge_expired_locked(now)

            state = self._faults.get(fault_id)
            if state is None:
                raise FaultNotFoundError(f"Unknown fault '{fault_id}'.")

            if state.enabled:
                raise FaultAlreadyActiveError(
                    f"Fault '{fault_id}' is already active."
                )

            validated_cfg, resolved_duration = self._validate_activation_input(
                state.definition, config, duration_seconds
            )
            expires_at = now + timedelta(seconds=resolved_duration)

            state.enabled = True
            state.config = validated_cfg
            state.activated_at = now
            state.expires_at = expires_at

            self._record_audit_locked(
                fault_id=fault_id,
                action="activated",
                config=validated_cfg,
                duration_seconds=resolved_duration,
                timestamp=now,
            )

            return {
                "server_time": now.isoformat(),
                "fault": self._serialize_fault(state),
            }

    def deactivate(self, fault_id: str) -> dict[str, Any]:
        """Deactivate a fault idempotently (safe for automated retries)."""
        with self._lock:
            now = self._now()
            self._purge_expired_locked(now)

            state = self._faults.get(fault_id)
            if state is None:
                raise FaultNotFoundError(f"Unknown fault '{fault_id}'.")

            if state.enabled:
                prev_config = dict(state.config)
                state.enabled = False
                state.activated_at = None
                state.expires_at = None
                state.config = dict(state.definition.default_config)
                self._record_audit_locked(
                    fault_id=fault_id,
                    action="deactivated",
                    config=prev_config,
                    duration_seconds=None,
                    timestamp=now,
                )

            return {
                "server_time": now.isoformat(),
                "fault": self._serialize_fault(state),
            }

    def reset_all(self) -> dict[str, Any]:
        """Deactivate all active faults immediately."""
        with self._lock:
            now = self._now()
            self._purge_expired_locked(now)
            reset_ids: list[str] = []
            for fault_id in sorted(self._faults.keys()):
                state = self._faults[fault_id]
                if state.enabled:
                    prev_config = dict(state.config)
                    state.enabled = False
                    state.activated_at = None
                    state.expires_at = None
                    state.config = dict(state.definition.default_config)
                    self._record_audit_locked(
                        fault_id=fault_id,
                        action="reset",
                        config=prev_config,
                        duration_seconds=None,
                        timestamp=now,
                    )
                    reset_ids.append(fault_id)

            return {
                "server_time": now.isoformat(),
                "reset_fault_ids": reset_ids,
                "active_faults": [],
            }

    def get_active_config(self, fault_id: str) -> dict[str, Any] | None:
        """Return active fault config if enabled and not expired, otherwise None."""
        if not self._settings.fault_injection_allowed:
            return None
        with self._lock:
            now = self._now()
            self._purge_expired_locked(now)
            state = self._faults.get(fault_id)
            if state is None or not state.enabled:
                return None
            return dict(state.config)

    def is_active(self, fault_id: str) -> bool:
        """Return True when the fault is currently active and enabled."""
        return self.get_active_config(fault_id) is not None

    async def start_expiry_watcher(self) -> None:
        """Start the background task that expires faults every second."""
        if self._watcher_task is not None and not self._watcher_task.done():
            return

        async def _watch() -> None:
            while True:
                await asyncio.sleep(1.0)
                self.purge_expired()

        self._watcher_task = asyncio.create_task(_watch(), name="fault-expiry-watcher")

    async def stop_expiry_watcher(self) -> None:
        """Stop the background expiry watcher cleanly on shutdown."""
        if self._watcher_task is None:
            return
        self._watcher_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._watcher_task
        self._watcher_task = None
