"""Internal allowlisted Docker recovery executor (host port disabled, shared secret required)."""

from __future__ import annotations

import asyncio
import hmac
import logging
import os
from typing import Any, Callable, Literal

import docker
from docker.errors import APIError, DockerException
from fastapi import Depends, FastAPI, Header, HTTPException, status
from pydantic import BaseModel, ConfigDict

logger = logging.getLogger("recovery_executor")

ALLOWLISTED_SERVICES = frozenset({"demo-shop"})
FORBIDDEN_SERVICES = frozenset(
    {
        "postgres",
        "sentinel-postgres",
        "backend",
        "sentinel-backend",
        "frontend",
        "sentinel-frontend",
        "recovery-executor",
        "sentinel-recovery-executor",
        "traffic-generator",
        "sentinel-traffic-generator",
    }
)
ALLOWED_ACTIONS = frozenset({"RESTART_SERVICE", "START_SERVICE"})
STOPPED_STATES = frozenset({"exited", "created", "dead", "stopped"})


class ExecuteActionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["RESTART_SERVICE", "START_SERVICE"]
    target: str


class ContainerStatePayload(BaseModel):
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


class ExecuteActionResponse(BaseModel):
    action: str
    target: str
    before_state: ContainerStatePayload
    after_state: ContainerStatePayload


def _get_shared_secret() -> str:
    return os.environ.get("RECOVERY_EXECUTOR_SHARED_SECRET", "").strip()


def _verify_secret(x_executor_secret: str | None = Header(default=None)) -> None:
    expected = _get_shared_secret()
    if not expected:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Executor shared secret is not configured.",
        )
    if not x_executor_secret or not hmac.compare_digest(x_executor_secret, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unauthorized executor request.",
        )


def _assert_allowlisted_target(target: str) -> str:
    cleaned = target.strip()
    if cleaned in FORBIDDEN_SERVICES or cleaned not in ALLOWLISTED_SERVICES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Target '{cleaned}' is not in the executor allowlist.",
        )
    return cleaned


def _resolve_compose_project(client: Any) -> str:
    explicit = os.environ.get("RECOVERY_COMPOSE_PROJECT", "").strip()
    if explicit:
        return explicit

    hostname = os.environ.get("HOSTNAME", "").strip()
    if hostname:
        try:
            self_container = client.containers.get(hostname)
            proj = (self_container.labels or {}).get("com.docker.compose.project", "")
            if proj:
                return proj
        except Exception:
            pass
    return "sentinal"


def _find_allowlisted_container(client: Any, target: str) -> tuple[Any | None, str]:
    project = _resolve_compose_project(client)
    matches = client.containers.list(
        all=True,
        filters={
            "label": [
                f"com.docker.compose.project={project}",
                f"com.docker.compose.service={target}",
            ]
        },
    )
    verified = [
        c
        for c in matches
        if (c.labels or {}).get("com.docker.compose.project") == project
        and (c.labels or {}).get("com.docker.compose.service") == target
    ]
    if len(verified) > 1:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Multiple containers matched '{target}' in project '{project}'.",
        )
    return (verified[0] if verified else None), project


def _extract_state(
    container: Any | None, *, target: str, project: str
) -> ContainerStatePayload:
    if container is None:
        return ContainerStatePayload(
            target=target,
            exists=False,
            status="missing",
            compose_project=project,
            compose_service=target,
        )
    container.reload()
    attrs = getattr(container, "attrs", {}) or {}
    state_info = attrs.get("State") or {}
    health_info = state_info.get("Health") or {}
    labels = getattr(container, "labels", {}) or {}
    raw_restarting = state_info.get("Restarting")
    restarting_val = bool(raw_restarting) if raw_restarting is not None else None
    raw_restart_count = attrs.get("RestartCount")
    restart_count_val = int(raw_restart_count) if raw_restart_count is not None else None
    started_at_val = state_info.get("StartedAt")
    return ContainerStatePayload(
        target=target,
        exists=True,
        status=str(getattr(container, "status", "unknown")).lower(),
        health=health_info.get("Status"),
        container_name=str(getattr(container, "name", "")).lstrip("/") or None,
        compose_project=labels.get("com.docker.compose.project", project),
        compose_service=labels.get("com.docker.compose.service", target),
        started_at=str(started_at_val) if started_at_val else None,
        restarting=restarting_val,
        restart_count=restart_count_val,
    )


def create_executor_app(
    docker_client_factory: Callable[[], Any] | None = None,
) -> FastAPI:
    factory = docker_client_factory or docker.from_env
    application = FastAPI(title="Sentinel Recovery Executor", version="0.1.0")
    exec_lock = asyncio.Lock()

    @application.get("/health/live")
    def health_live() -> dict[str, str]:
        return {"status": "ok"}

    @application.get(
        "/containers/{target}",
        response_model=ContainerStatePayload,
        dependencies=[Depends(_verify_secret)],
    )
    async def get_container_state(target: str) -> ContainerStatePayload:
        cleaned = _assert_allowlisted_target(target)

        def _inspect() -> ContainerStatePayload:
            client = factory()
            try:
                container, project = _find_allowlisted_container(client, cleaned)
                return _extract_state(container, target=cleaned, project=project)
            except HTTPException:
                raise
            except DockerException as exc:
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail=f"Docker inspect failed: {type(exc).__name__}",
                ) from exc
            finally:
                close_fn = getattr(client, "close", None)
                if callable(close_fn):
                    close_fn()

        return await asyncio.to_thread(_inspect)

    @application.post(
        "/execute",
        response_model=ExecuteActionResponse,
        dependencies=[Depends(_verify_secret)],
    )
    async def execute_action(body: ExecuteActionRequest) -> ExecuteActionResponse:
        cleaned = _assert_allowlisted_target(body.target)
        if body.action not in ALLOWED_ACTIONS:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Action '{body.action}' is not permitted.",
            )

        timeout_s = int(os.environ.get("RECOVERY_DOCKER_TIMEOUT_SECONDS", "15"))

        async with exec_lock:
            def _run_docker() -> ExecuteActionResponse:
                client = factory()
                try:
                    container, project = _find_allowlisted_container(client, cleaned)
                    if container is None:
                        raise HTTPException(
                            status_code=status.HTTP_404_NOT_FOUND,
                            detail=f"Container '{cleaned}' not found in Compose project '{project}'.",
                        )

                    before_state = _extract_state(
                        container, target=cleaned, project=project
                    )

                    if body.action == "RESTART_SERVICE":
                        if before_state.status != "running":
                            raise HTTPException(
                                status_code=status.HTTP_409_CONFLICT,
                                detail=(
                                    f"Cannot restart '{cleaned}': current status is "
                                    f"'{before_state.status}' (requires running)."
                                ),
                            )
                        container.restart(timeout=timeout_s)
                    elif body.action == "START_SERVICE":
                        if before_state.status not in STOPPED_STATES:
                            raise HTTPException(
                                status_code=status.HTTP_409_CONFLICT,
                                detail=(
                                    f"Cannot start '{cleaned}': current status is "
                                    f"'{before_state.status}' (requires stopped)."
                                ),
                            )
                        container.start()

                    after_state = _extract_state(
                        container, target=cleaned, project=project
                    )
                    return ExecuteActionResponse(
                        action=body.action,
                        target=cleaned,
                        before_state=before_state,
                        after_state=after_state,
                    )
                except HTTPException:
                    raise
                except (APIError, DockerException) as exc:
                    logger.warning(
                        "Docker action %s on %s failed: %s",
                        body.action,
                        cleaned,
                        type(exc).__name__,
                    )
                    raise HTTPException(
                        status_code=status.HTTP_502_BAD_GATEWAY,
                        detail=f"Docker error during {body.action}: {type(exc).__name__}",
                    ) from exc
                finally:
                    close_fn = getattr(client, "close", None)
                    if callable(close_fn):
                        close_fn()

            return await asyncio.to_thread(_run_docker)

    return application


app = create_executor_app()
