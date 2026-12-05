"""HTTP client and protocol for communicating with the isolated recovery executor."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from app.core.config import Settings


class ExecutorError(Exception):
    """Error raised when communicating with or running on the recovery executor."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int = 502,
        outcome_unknown: bool = False,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.outcome_unknown = outcome_unknown


@dataclass(frozen=True)
class ContainerState:
    target: str
    exists: bool
    status: str
    health: str | None = None
    container_name: str | None = None
    compose_project: str | None = None
    compose_service: str | None = None
    started_at: str | None = None
    restarting: bool | None = None
    restart_count: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "target": self.target,
            "exists": self.exists,
            "status": self.status,
            "health": self.health,
            "container_name": self.container_name,
            "compose_project": self.compose_project,
            "compose_service": self.compose_service,
            "started_at": self.started_at,
            "restarting": self.restarting,
            "restart_count": self.restart_count,
        }


@dataclass(frozen=True)
class ExecutorActionResult:
    action: str
    target: str
    before_state: dict[str, Any]
    after_state: dict[str, Any]


class RecoveryExecutorClient(Protocol):
    """Protocol implemented by the HTTP executor client and test doubles."""

    async def get_container_state(self, target: str) -> ContainerState: ...

    async def execute_action(self, action: str, target: str) -> ExecutorActionResult: ...


class HttpRecoveryExecutorClient:
    """Strict shared-secret HTTP client for the internal recovery-executor service."""

    def __init__(
        self,
        settings: Settings,
        *,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._settings = settings
        self._external_client = http_client

    def _headers(self) -> dict[str, str]:
        return {
            "X-Executor-Secret": self._settings.RECOVERY_EXECUTOR_SHARED_SECRET,
            "Content-Type": "application/json",
        }

    async def _get_client(self) -> tuple[httpx.AsyncClient, bool]:
        if self._external_client is not None:
            return self._external_client, False
        return httpx.AsyncClient(trust_env=False), True

    async def get_container_state(self, target: str) -> ContainerState:
        if not self._settings.RECOVERY_EXECUTOR_SHARED_SECRET.strip():
            raise ExecutorError(
                "EXECUTOR_NOT_CONFIGURED",
                "RECOVERY_EXECUTOR_SHARED_SECRET is not configured.",
                status_code=503,
            )

        url = f"{self._settings.RECOVERY_EXECUTOR_URL}/containers/{target}"
        client, owns = await self._get_client()
        try:
            resp = await client.get(
                url,
                headers=self._headers(),
                timeout=min(self._settings.RECOVERY_REQUEST_TIMEOUT_SECONDS, 10.0),
            )
        except httpx.TimeoutException as exc:
            raise ExecutorError(
                "EXECUTOR_TIMEOUT",
                "Timed out querying container state from executor.",
                status_code=504,
            ) from exc
        except httpx.HTTPError as exc:
            raise ExecutorError(
                "EXECUTOR_UNREACHABLE",
                f"Recovery executor unreachable ({type(exc).__name__}).",
                status_code=503,
            ) from exc
        finally:
            if owns:
                await client.aclose()

        if resp.status_code == 401:
            raise ExecutorError(
                "EXECUTOR_AUTH_ERROR",
                "Recovery executor rejected shared secret.",
                status_code=502,
            )
        if resp.status_code in (403, 422):
            detail = _extract_detail(resp, f"Target '{target}' rejected by executor.")
            raise ExecutorError(
                "TARGET_NOT_ALLOWLISTED", detail, status_code=resp.status_code
            )
        if resp.status_code != 200:
            detail = _extract_detail(resp, f"Executor returned HTTP {resp.status_code}.")
            raise ExecutorError("EXECUTOR_ERROR", detail, status_code=502)

        body = resp.json()
        return ContainerState(
            target=str(body.get("target", target)),
            exists=bool(body.get("exists", False)),
            status=str(body.get("status", "unknown")),
            health=body.get("health"),
            container_name=body.get("container_name"),
            compose_project=body.get("compose_project"),
            compose_service=body.get("compose_service"),
            started_at=body.get("started_at"),
            restarting=body.get("restarting"),
            restart_count=body.get("restart_count"),
        )

    async def execute_action(self, action: str, target: str) -> ExecutorActionResult:
        if not self._settings.RECOVERY_EXECUTOR_SHARED_SECRET.strip():
            raise ExecutorError(
                "EXECUTOR_NOT_CONFIGURED",
                "RECOVERY_EXECUTOR_SHARED_SECRET is not configured.",
                status_code=503,
            )

        url = f"{self._settings.RECOVERY_EXECUTOR_URL}/execute"
        client, owns = await self._get_client()
        try:
            resp = await client.post(
                url,
                headers=self._headers(),
                json={"action": action, "target": target},
                timeout=self._settings.RECOVERY_REQUEST_TIMEOUT_SECONDS,
            )
        except httpx.TimeoutException as exc:
            raise ExecutorError(
                "TIMEOUT_OUTCOME_UNKNOWN",
                "Recovery executor request timed out; container outcome is unknown.",
                status_code=504,
                outcome_unknown=True,
            ) from exc
        except httpx.HTTPError as exc:
            raise ExecutorError(
                "EXECUTOR_TRANSPORT_ERROR",
                f"Recovery executor transport error ({type(exc).__name__}).",
                status_code=502,
            ) from exc
        finally:
            if owns:
                await client.aclose()

        if resp.status_code == 401:
            raise ExecutorError(
                "EXECUTOR_AUTH_ERROR",
                "Recovery executor rejected shared secret.",
                status_code=502,
            )
        if resp.status_code in (403, 409, 422):
            detail = _extract_detail(resp, f"Executor refused action ({resp.status_code}).")
            code = "STATE_MISMATCH" if resp.status_code == 409 else "POLICY_REJECTED"
            raise ExecutorError(code, detail, status_code=resp.status_code)
        if resp.status_code != 200:
            detail = _extract_detail(
                resp, f"Docker executor failed with HTTP {resp.status_code}."
            )
            raise ExecutorError("DOCKER_ACTION_FAILED", detail, status_code=502)

        body = resp.json()
        return ExecutorActionResult(
            action=str(body.get("action", action)),
            target=str(body.get("target", target)),
            before_state=dict(body.get("before_state") or {}),
            after_state=dict(body.get("after_state") or {}),
        )


def _extract_detail(resp: httpx.Response, fallback: str) -> str:
    try:
        data = resp.json()
        if isinstance(data, dict) and data.get("detail"):
            return str(data["detail"])
    except ValueError:
        pass
    return fallback
