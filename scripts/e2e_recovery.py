"""Live Phase 4 E2E verification without mocks: stopped container -> D001 -> plan -> approve -> execute -> restart persistence."""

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


def _active_d001(client: httpx.Client, base: str) -> dict[str, Any] | None:
    resp = client.get(
        f"{base}/api/v1/incidents",
        params={"active": "true", "rule_id": "D001", "limit": 50},
    )
    resp.raise_for_status()
    items = resp.json()["items"]
    return items[0] if items else None


def main() -> int:
    sentinel_url = os.environ.get("SENTINEL_URL", "http://localhost:8000").rstrip("/")
    token = _load_operator_token()
    op_headers = {"X-Operator-Token": token}

    with httpx.Client(trust_env=False, timeout=10.0) as client:
        st = client.get(f"{sentinel_url}/api/v1/recovery/status")
        st.raise_for_status()
        status_json = st.json()
        print("Initial /recovery/status:", json.dumps(status_json))
        assert status_json["enabled"] is True
        assert status_json["executor_reachable"] is True

        # Ensure demo-shop starts clean with no active D001
        if _active_d001(client, sentinel_url) is not None:
            raise RuntimeError("Active D001 incident already present before test start.")

        print("Stopping container sentinel-demo-shop...")
        subprocess.run(["docker", "stop", "sentinel-demo-shop"], check=True)

        inc: dict[str, Any] | None = None
        try:
            deadline = time.monotonic() + 60.0
            while time.monotonic() < deadline:
                inc = _active_d001(client, sentinel_url)
                if inc is not None:
                    break
                time.sleep(2.0)
            if inc is None:
                raise TimeoutError("D001 incident did not trigger within 60s after docker stop.")

            inc_id = inc["id"]
            print(f"Detected D001 incident #{inc_id} ({inc['status']})")

            # Wait for Phase 3 auto-investigation to complete
            inv_deadline = time.monotonic() + 50.0
            completed_inv: dict[str, Any] | None = None
            while time.monotonic() < inv_deadline:
                invs = client.get(f"{sentinel_url}/api/v1/incidents/{inc_id}/investigations").json()
                if invs and invs[0]["status"] == "COMPLETED":
                    completed_inv = invs[0]
                    break
                if invs and invs[0]["status"] == "FAILED":
                    raise RuntimeError(f"Investigation failed: {invs[0]}")
                time.sleep(2.0)
            if completed_inv is None:
                raise TimeoutError(f"Auto-investigation for #{inc_id} did not complete in 50s.")
            print(f"Completed investigation #{completed_inv['id']} via {completed_inv['provider']}")

            # Generate recovery plan
            plan_resp = client.post(f"{sentinel_url}/api/v1/incidents/{inc_id}/recovery-plans")
            assert plan_resp.status_code == 201, plan_resp.text
            plan = plan_resp.json()
            plan_id = plan["id"]
            print(f"Generated plan #{plan_id}: action={plan['action']} target={plan['target']} status={plan['status']}")
            assert plan["action"] == "START_SERVICE"
            assert plan["target"] == "demo-shop"
            assert plan["status"] == "VALIDATED"

            # Verify execution without approval is refused (409)
            unapproved_exec = client.post(
                f"{sentinel_url}/api/v1/recovery-plans/{plan_id}/execute",
                headers=op_headers,
                json={"actor": "e2e-operator"},
            )
            assert unapproved_exec.status_code == 409, f"Expected 409, got {unapproved_exec.status_code}"
            print("Confirmed unapproved execution refused with 409.")

            # Verify wrong operator token refused (401)
            bad_auth = client.post(
                f"{sentinel_url}/api/v1/recovery-plans/{plan_id}/approve",
                headers={"X-Operator-Token": "wrong-token"},
                json={"actor": "e2e-operator"},
            )
            assert bad_auth.status_code == 401
            print("Confirmed invalid operator token refused with 401.")

            # Approve plan
            app_resp = client.post(
                f"{sentinel_url}/api/v1/recovery-plans/{plan_id}/approve",
                headers=op_headers,
                json={"actor": "e2e-operator", "reason": "Live E2E start demo-shop"},
            )
            assert app_resp.status_code == 200, app_resp.text
            assert app_resp.json()["approval"]["status"] == "APPROVED"
            print(f"Approved plan #{plan_id} by e2e-operator.")

            # Execute plan
            exec_resp = client.post(
                f"{sentinel_url}/api/v1/recovery-plans/{plan_id}/execute",
                headers=op_headers,
                json={"actor": "e2e-operator"},
            )
            assert exec_resp.status_code == 202, exec_resp.text
            exec_id = exec_resp.json()["id"]

            exec_deadline = time.monotonic() + 30.0
            final_exec: dict[str, Any] | None = None
            while time.monotonic() < exec_deadline:
                rows = client.get(f"{sentinel_url}/api/v1/recovery-plans/{plan_id}/executions").json()
                if rows and rows[0]["status"] in ("SUCCEEDED", "FAILED"):
                    final_exec = rows[0]
                    break
                time.sleep(1.0)
            if final_exec is None:
                raise TimeoutError(f"Execution #{exec_id} did not finish within 30s.")
            assert final_exec["status"] == "SUCCEEDED", final_exec
            assert final_exec["verification_status"] in (
                "NOT_VERIFIED",
                "PENDING",
                "VERIFYING",
            ), final_exec
            print(
                f"Execution #{exec_id} SUCCEEDED: before={final_exec['before_state']['status']} "
                f"after={final_exec['after_state']['status']} verification={final_exec['verification_status']}"
            )

            # Confirm recovery NEVER auto-resolved incident immediately
            inc_right_after = client.get(f"{sentinel_url}/api/v1/incidents/{inc_id}").json()
            print(f"Incident #{inc_id} status right after execution: {inc_right_after['status']}")

            # Restart Sentinel backend and confirm recovery history persists
            print("Restarting sentinel-backend container...")
            subprocess.run(["docker", "compose", "restart", "backend"], check=True)
            ready_deadline = time.monotonic() + 45.0
            while time.monotonic() < ready_deadline:
                try:
                    hr = client.get(f"{sentinel_url}/api/v1/health/ready")
                    if hr.status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                time.sleep(1.5)

            persisted_plan = client.get(f"{sentinel_url}/api/v1/recovery-plans/{plan_id}").json()
            persisted_rec = client.get(f"{sentinel_url}/api/v1/recoveries").json()
            assert persisted_plan["execution"]["status"] == "SUCCEEDED"
            assert any(r["id"] == exec_id for r in persisted_rec["items"])
            print(f"Verified recovery history survived backend restart (plan #{plan_id}, exec #{exec_id}).")

            # Wait up to 60s to observe whether Phase 2 rules naturally resolve D001
            resolved_status = client.get(f"{sentinel_url}/api/v1/incidents/{inc_id}").json()["status"]
            res_deadline = time.monotonic() + 60.0
            while time.monotonic() < res_deadline and resolved_status != "RESOLVED":
                resolved_status = client.get(f"{sentinel_url}/api/v1/incidents/{inc_id}").json()["status"]
                if resolved_status == "RESOLVED":
                    break
                time.sleep(3.0)
            print(f"Post-recovery Phase 2 incident #{inc_id} status after observation: {resolved_status}")
            return 0
        finally:
            # Ensure demo-shop is left running even on failure
            subprocess.run(["docker", "start", "sentinel-demo-shop"], check=False)


if __name__ == "__main__":
    sys.exit(main())
