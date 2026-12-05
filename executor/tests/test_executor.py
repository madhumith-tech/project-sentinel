"""Unit tests for the isolated Docker recovery executor (mocked Docker SDK)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.main import create_executor_app  # noqa: E402


class FakeContainer:
    def __init__(
        self,
        *,
        name: str,
        project: str,
        service: str,
        status: str,
        health: str | None = "healthy",
        fail_on: str | None = None,
    ) -> None:
        self.name = name
        self.labels = {
            "com.docker.compose.project": project,
            "com.docker.compose.service": service,
        }
        self.status = status
        self._health = health
        self._fail_on = fail_on
        self.actions_called: list[str] = []

    @property
    def attrs(self) -> dict[str, Any]:
        state: dict[str, Any] = {
            "StartedAt": "2026-12-05T14:00:00Z",
            "Restarting": False,
        }
        if self._health:
            state["Health"] = {"Status": self._health}
        return {"State": state, "RestartCount": 0}

    def reload(self) -> None:
        return None

    def restart(self, timeout: int = 15) -> None:
        if self._fail_on == "restart":
            from docker.errors import DockerException

            raise DockerException("simulated restart error")
        self.actions_called.append(f"restart:{timeout}")
        self.status = "running"

    def start(self) -> None:
        if self._fail_on == "start":
            from docker.errors import DockerException

            raise DockerException("simulated start error")
        self.actions_called.append("start")
        self.status = "running"


class FakeContainersAPI:
    def __init__(self, containers: list[FakeContainer]) -> None:
        self._containers = containers

    def list(self, all: bool = False, filters: dict[str, Any] | None = None) -> list[FakeContainer]:
        labels = (filters or {}).get("label", [])
        results: list[FakeContainer] = []
        for c in self._containers:
            ok = True
            for cond in labels:
                k, _, v = cond.partition("=")
                if c.labels.get(k) != v:
                    ok = False
                    break
            if ok:
                results.append(c)
        return results

    def get(self, key: str) -> FakeContainer:
        for c in self._containers:
            if c.name == key:
                return c
        raise KeyError(key)


class FakeDockerClient:
    def __init__(self, containers: list[FakeContainer]) -> None:
        self.containers = FakeContainersAPI(containers)

    def close(self) -> None:
        return None


def test_executor_secret_allowlist_and_actions(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RECOVERY_COMPOSE_PROJECT", "sentinal")
    monkeypatch.setenv("RECOVERY_EXECUTOR_SHARED_SECRET", "")

    demo_shop = FakeContainer(
        name="sentinel-demo-shop",
        project="sentinal",
        service="demo-shop",
        status="running",
    )
    postgres = FakeContainer(
        name="sentinel-postgres",
        project="sentinal",
        service="postgres",
        status="running",
    )
    fake_client = FakeDockerClient([demo_shop, postgres])
    client = TestClient(create_executor_app(lambda: fake_client))

    # Fails closed when shared secret is unset
    assert client.get("/containers/demo-shop").status_code == 503

    monkeypatch.setenv("RECOVERY_EXECUTOR_SHARED_SECRET", "exec-secret-123")
    # Wrong/missing secret -> 401
    assert client.get("/containers/demo-shop").status_code == 401
    assert (
        client.get(
            "/containers/demo-shop", headers={"X-Executor-Secret": "wrong"}
        ).status_code
        == 401
    )

    headers = {"X-Executor-Secret": "exec-secret-123"}

    # Forbidden targets blocked -> 403
    for blocked in ("postgres", "backend", "frontend", "recovery-executor", "arbitrary"):
        assert client.get(f"/containers/{blocked}", headers=headers).status_code == 403
        assert (
            client.post(
                "/execute",
                headers=headers,
                json={"action": "RESTART_SERVICE", "target": blocked},
            ).status_code
            == 403
        )
    assert postgres.actions_called == []

    # Invalid action or extra params rejected -> 422
    assert (
        client.post(
            "/execute",
            headers=headers,
            json={"action": "STOP_SERVICE", "target": "demo-shop"},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/execute",
            headers=headers,
            json={"action": "RESTART_SERVICE", "target": "demo-shop", "cmd": "sh"},
        ).status_code
        == 422
    )

    # RESTART_SERVICE on running demo-shop succeeds
    res = client.post(
        "/execute",
        headers=headers,
        json={"action": "RESTART_SERVICE", "target": "demo-shop"},
    )
    assert res.status_code == 200
    assert res.json()["before_state"]["status"] == "running"
    assert res.json()["after_state"]["status"] == "running"
    assert demo_shop.actions_called == ["restart:15"]

    # START_SERVICE on already running demo-shop refused -> 409
    assert (
        client.post(
            "/execute",
            headers=headers,
            json={"action": "START_SERVICE", "target": "demo-shop"},
        ).status_code
        == 409
    )

    # START_SERVICE on stopped demo-shop succeeds
    demo_shop.status = "exited"
    res2 = client.post(
        "/execute",
        headers=headers,
        json={"action": "START_SERVICE", "target": "demo-shop"},
    )
    assert res2.status_code == 200
    assert res2.json()["before_state"]["status"] == "exited"
    assert res2.json()["after_state"]["status"] == "running"
    assert res2.json()["after_state"]["started_at"] == "2026-12-05T14:00:00Z"
    assert res2.json()["after_state"]["restarting"] is False
    assert demo_shop.actions_called[-1] == "start"
