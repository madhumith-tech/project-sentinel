"""Live Phase 6 E2E verification without mocks against the real Compose stack."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx


def _load_operator_token() -> str:
    env_tok = os.environ.get("RECOVERY_OPERATOR_TOKEN", "").strip()
    if env_tok:
        return env_tok
    env_file = Path(__file__).resolve().parents[1] / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if line.startswith("RECOVERY_OPERATOR_TOKEN="):
                val = line.split("=", 1)[1].strip().strip('"').strip("'")
                if val:
                    return val
    raise RuntimeError("RECOVERY_OPERATOR_TOKEN is not configured in env or .env.")


def _wait_backend_ready(client: httpx.Client, base: str, timeout_s: float = 60.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            r = client.get(f"{base}/api/v1/health/ready")
            if r.status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(1.5)
    raise TimeoutError("Sentinel backend did not become ready.")


def _ensure_clean(client: httpx.Client, sentinel_url: str, demo_shop_url: str) -> None:
    subprocess.run(["docker", "start", "sentinel-demo-shop"], check=False, capture_output=True)
    deadline = time.monotonic() + 90.0
    while time.monotonic() < deadline:
        try:
            client.post(f"{demo_shop_url}/api/v1/faults/reset", timeout=3.0)
            client.get(f"{demo_shop_url}/api/v1/products", timeout=3.0)
            client.get(f"{demo_shop_url}/api/v1/orders/99999", timeout=3.0)
        except httpx.HTTPError:
            pass
        active = client.get(
            f"{sentinel_url}/api/v1/incidents", params={"active": "true", "limit": 50}
        ).json()["items"]
        if not active:
            return
        time.sleep(2.0)
    raise TimeoutError("Active incidents did not clear in baseline cleanup.")


def _run_closed_loop_stop_recovery(
    client: httpx.Client, sentinel_url: str, op_headers: dict[str, str], label: str
) -> tuple[int, int]:
    print(f"\n=== Triggering {label}: stop sentinel-demo-shop ===")
    subprocess.run(["docker", "stop", "sentinel-demo-shop"], check=True, capture_output=True)

    inc_id: int | None = None
    deadline = time.monotonic() + 60.0
    while time.monotonic() < deadline:
        items = client.get(
            f"{sentinel_url}/api/v1/incidents",
            params={"active": "true", "rule_id": "D001", "limit": 50},
        ).json()["items"]
        if items:
            inc_id = items[0]["id"]
            break
        time.sleep(2.0)
    if inc_id is None:
        raise TimeoutError(f"{label}: D001 did not trigger within 60s.")

    inv_deadline = time.monotonic() + 50.0
    while time.monotonic() < inv_deadline:
        invs = client.get(f"{sentinel_url}/api/v1/incidents/{inc_id}/investigations").json()
        if invs and invs[0]["status"] == "COMPLETED":
            break
        time.sleep(2.0)
    else:
        raise TimeoutError(f"{label}: investigation did not complete.")

    plan = client.post(f"{sentinel_url}/api/v1/incidents/{inc_id}/recovery-plans")
    assert plan.status_code == 201, plan.text
    plan_id = plan.json()["id"]
    assert plan.json()["action"] == "START_SERVICE"

    client.post(
        f"{sentinel_url}/api/v1/recovery-plans/{plan_id}/approve",
        headers=op_headers,
        json={"actor": "e2e-intel", "reason": f"Phase 6 {label}"},
    ).raise_for_status()
    exec_resp = client.post(
        f"{sentinel_url}/api/v1/recovery-plans/{plan_id}/execute",
        headers=op_headers,
        json={"actor": "e2e-intel"},
    )
    assert exec_resp.status_code == 202, exec_resp.text
    exec_id = exec_resp.json()["id"]

    ver_deadline = time.monotonic() + 210.0
    while time.monotonic() < ver_deadline:
        ver = client.get(f"{sentinel_url}/api/v1/recovery-executions/{exec_id}/verification").json()
        inc = client.get(f"{sentinel_url}/api/v1/incidents/{inc_id}").json()
        latest = ver.get("latest")
        if latest and latest["status"] == "VERIFIED" and inc["status"] == "RESOLVED":
            print(f"{label} completed: incident=#{inc_id} RESOLVED, exec=#{exec_id} VERIFIED")
            return inc_id, exec_id
        time.sleep(2.5)
    raise TimeoutError(f"{label}: incident=#{inc_id} did not reach VERIFIED + RESOLVED.")


def main() -> int:
    sentinel_url = os.environ.get("SENTINEL_URL", "http://localhost:8000").rstrip("/")
    demo_shop_url = os.environ.get("DEMO_SHOP_URL", "http://localhost:8001").rstrip("/")
    token = _load_operator_token()
    op_headers = {"X-Operator-Token": token}

    with httpx.Client(trust_env=False, timeout=10.0) as client:
        _wait_backend_ready(client, sentinel_url)
        _ensure_clean(client, sentinel_url, demo_shop_url)

        inc1, exec1 = _run_closed_loop_stop_recovery(client, sentinel_url, op_headers, "Incident 1")
        _ensure_clean(client, sentinel_url, demo_shop_url)
        inc2, exec2 = _run_closed_loop_stop_recovery(client, sentinel_url, op_headers, "Incident 2")
        _ensure_clean(client, sentinel_url, demo_shop_url)

        # Verify similarity & recurrence on Incident 2 -> finds Incident 1
        sim = client.get(f"{sentinel_url}/api/v1/intelligence/incidents/{inc2}/similar").json()
        print("Similar response for inc2:", json.dumps(sim))
        assert sim["is_recurring"] is True, sim
        assert sim["recurrence_count"] >= 2, sim
        matched_ids = [s["incident_id"] for s in sim["similar_incidents"]]
        assert inc1 in matched_ids, f"Expected first incident #{inc1} in similar_incidents={matched_ids}"
        first_match = next(s for s in sim["similar_incidents"] if s["incident_id"] == inc1)
        assert first_match["recovery_action"] == "START_SERVICE"
        assert first_match["verification_status"] == "VERIFIED"

        # Check effectiveness + DB consistency via /recoveries
        eff = client.get(f"{sentinel_url}/api/v1/intelligence/recovery-effectiveness").json()
        rec_all = client.get(f"{sentinel_url}/api/v1/recoveries?limit=200").json()
        print("Recovery effectiveness:", json.dumps(eff))
        assert eff["total_executions"] == rec_all["total"]

        # Restart Sentinel backend -> refresh loop writes recurring insight (1s post-boot) & insights persist!
        subprocess.run(["docker", "compose", "restart", "backend"], check=True, capture_output=True)
        _wait_backend_ready(client, sentinel_url)

        ins_deadline = time.monotonic() + 20.0
        rec_insights: list[dict[str, Any]] = []
        while time.monotonic() < ins_deadline:
            ins_resp = client.get(
                f"{sentinel_url}/api/v1/intelligence/insights",
                params={"type": "RECURRING_INCIDENT", "status": "ACTIVE"},
            ).json()
            rec_insights = ins_resp["items"]
            if rec_insights:
                break
            time.sleep(1.5)
        assert len(rec_insights) >= 1, "Expected persisted RECURRING_INCIDENT insight after restart"
        print("Persisted recurring insights:", json.dumps(rec_insights))

        # Report natural early warning evaluations (not forced)
        ov = client.get(f"{sentinel_url}/api/v1/intelligence/overview").json()
        print(
            "Overview summary:",
            json.dumps(
                {
                    "total_incidents": ov["total_incidents"],
                    "recurring_patterns": ov["recurring_patterns"],
                    "active_insights": ov["active_insights"],
                    "active_warnings": ov["active_warnings"],
                    "overall_verified_rate": ov["overall_verified_rate"],
                    "warnings": [
                        {"service": w["service"], "metric": w["metric"], "status": w["status"]}
                        for w in ov["warning_evaluations"]
                    ],
                }
            ),
        )

    print(f"\nALL PHASE 6 E2E CHECKS PASSED (inc1=#{inc1}/exec1=#{exec1}, inc2=#{inc2}/exec2=#{exec2})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
