"""Live Phase 5 E2E verification suite (Scenarios A, B, C, D) against the real Compose stack."""

from __future__ import annotations

import argparse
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
    raise TimeoutError("Sentinel backend did not become ready in time.")


def _ensure_clean_baseline(
    client: httpx.Client, sentinel_url: str, demo_shop_url: str, timeout_s: float = 120.0
) -> None:
    subprocess.run(["docker", "start", "sentinel-demo-shop"], check=False, capture_output=True)
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            client.post(f"{demo_shop_url}/api/v1/faults/reset", timeout=3.0)
            h = client.get(f"{demo_shop_url}/api/v1/health", timeout=3.0)
            if h.status_code == 200:
                break
        except httpx.HTTPError:
            pass
        time.sleep(1.5)

    # Keep light healthy requests flowing to product-api & payment-api while waiting so rate rules resolve
    while time.monotonic() < deadline:
        try:
            client.get(f"{demo_shop_url}/api/v1/products", timeout=3.0)
            client.get(f"{demo_shop_url}/api/v1/orders/99999", timeout=3.0)
        except httpx.HTTPError:
            pass
        active = client.get(
            f"{sentinel_url}/api/v1/incidents", params={"active": "true", "limit": 100}
        ).json()["items"]
        if not active:
            subprocess.run(["docker", "compose", "stop", "traffic-generator"], check=False, capture_output=True)
            return
        time.sleep(1.5)
    subprocess.run(["docker", "compose", "stop", "traffic-generator"], check=False, capture_output=True)
    raise TimeoutError("Active incidents did not clear before starting next scenario.")


def _trigger_d001_and_start_execution(
    client: httpx.Client,
    sentinel_url: str,
    op_headers: dict[str, str],
    *,
    check_unapproved_refusal: bool = False,
) -> tuple[int, int, int]:
    """Stop demo-shop -> D001 -> investigation -> plan -> approve -> execute -> return (inc_id, plan_id, exec_id)."""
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
        raise TimeoutError("D001 did not trigger within 60s of stopping demo-shop.")

    inv_deadline = time.monotonic() + 50.0
    while time.monotonic() < inv_deadline:
        invs = client.get(f"{sentinel_url}/api/v1/incidents/{inc_id}/investigations").json()
        if invs and invs[0]["status"] == "COMPLETED":
            break
        if invs and invs[0]["status"] == "FAILED":
            raise RuntimeError(f"Investigation failed for #{inc_id}: {invs[0]}")
        time.sleep(2.0)
    else:
        raise TimeoutError(f"Auto-investigation for #{inc_id} did not complete in 50s.")

    plan_resp = client.post(f"{sentinel_url}/api/v1/incidents/{inc_id}/recovery-plans")
    assert plan_resp.status_code == 201, plan_resp.text
    plan = plan_resp.json()
    plan_id = plan["id"]
    assert plan["action"] == "START_SERVICE" and plan["status"] == "VALIDATED", plan

    if check_unapproved_refusal:
        ref = client.post(
            f"{sentinel_url}/api/v1/recovery-plans/{plan_id}/execute",
            headers=op_headers,
            json={"actor": "e2e-verifier"},
        )
        assert ref.status_code == 409, f"Expected 409 before approval, got {ref.status_code}"

    app_resp = client.post(
        f"{sentinel_url}/api/v1/recovery-plans/{plan_id}/approve",
        headers=op_headers,
        json={"actor": "e2e-verifier", "reason": "Phase 5 E2E"},
    )
    assert app_resp.status_code == 200, app_resp.text

    exec_resp = client.post(
        f"{sentinel_url}/api/v1/recovery-plans/{plan_id}/execute",
        headers=op_headers,
        json={"actor": "e2e-verifier"},
    )
    assert exec_resp.status_code == 202, exec_resp.text
    exec_id = exec_resp.json()["id"]

    exec_deadline = time.monotonic() + 30.0
    while time.monotonic() < exec_deadline:
        ex = client.get(f"{sentinel_url}/api/v1/recovery-plans/{plan_id}/executions").json()[0]
        if ex["status"] == "SUCCEEDED":
            return inc_id, plan_id, exec_id
        if ex["status"] == "FAILED":
            raise RuntimeError(f"Execution #{exec_id} failed unexpectedly: {ex}")
        time.sleep(1.0)
    raise TimeoutError(f"Execution #{exec_id} did not finish in 30s.")


def _poll_verification_terminal(
    client: httpx.Client, sentinel_url: str, exec_id: int, timeout_s: float = 220.0
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        res = client.get(f"{sentinel_url}/api/v1/recovery-executions/{exec_id}/verification").json()
        latest = res.get("latest")
        if latest and latest["status"] in ("VERIFIED", "FAILED", "INCONCLUSIVE", "TIMED_OUT"):
            return res
        time.sleep(2.5)
    raise TimeoutError(f"Verification for execution #{exec_id} did not terminate in {timeout_s}s.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Live Phase 5 E2E suite.")
    parser.add_argument("--scenarios", default="A,B,C,D", help="Comma-separated subset of A,B,C,D")
    args = parser.parse_args()
    selected = {s.strip().upper() for s in args.scenarios.split(",") if s.strip()}

    sentinel_url = os.environ.get("SENTINEL_URL", "http://localhost:8000").rstrip("/")
    demo_shop_url = os.environ.get("DEMO_SHOP_URL", "http://localhost:8001").rstrip("/")
    token = _load_operator_token()
    op_headers = {"X-Operator-Token": token}

    with httpx.Client(trust_env=False, timeout=10.0) as client:
        _wait_backend_ready(client, sentinel_url)
        _ensure_clean_baseline(client, sentinel_url, demo_shop_url)

        try:
            # --- SCENARIO A: Stop -> START_SERVICE -> VERIFIED & Phase 2 RESOLVED ---
            if "A" in selected:
                t0 = time.monotonic()
                print("\n=== Scenario A: Full closed-loop VERIFIED + RESOLVED ===")
                inc_a, _, exec_a = _trigger_d001_and_start_execution(
                    client, sentinel_url, op_headers, check_unapproved_refusal=True
                )
                res_a = _poll_verification_terminal(client, sentinel_url, exec_a)
                inc_a_after = client.get(f"{sentinel_url}/api/v1/incidents/{inc_a}").json()
                assert res_a["latest"]["status"] == "VERIFIED", res_a
                assert res_a["execution_status"] == "SUCCEEDED"
                assert res_a["can_retry"] is False
                assert inc_a_after["status"] == "RESOLVED", inc_a_after
                print(
                    f"Scenario A PASSED in {time.monotonic() - t0:.1f}s: "
                    f"exec=#{exec_a} status={res_a['latest']['status']} streak={res_a['latest']['current_streak']}/{res_a['latest']['required_passes']} "
                    f"incident #{inc_a}={inc_a_after['status']}"
                )
                _ensure_clean_baseline(client, sentinel_url, demo_shop_url)

            # --- SCENARIO B: Re-stop Demo Shop during verification -> FAILED ---
            if "B" in selected:
                t0 = time.monotonic()
                print("\n=== Scenario B: Container stopped again mid-verification -> NOT VERIFIED ===")
                inc_b, _, exec_b = _trigger_d001_and_start_execution(client, sentinel_url, op_headers)
                time.sleep(3.0)
                subprocess.run(["docker", "stop", "sentinel-demo-shop"], check=True, capture_output=True)
                res_b = _poll_verification_terminal(client, sentinel_url, exec_b)
                assert res_b["latest"]["status"] != "VERIFIED", res_b
                assert res_b["latest"]["status"] == "FAILED", res_b
                assert res_b["execution_status"] == "SUCCEEDED"
                print(
                    f"Scenario B PASSED in {time.monotonic() - t0:.1f}s: "
                    f"exec=#{exec_b} stayed SUCCEEDED, verification={res_b['latest']['status']} "
                    f"reason={res_b['latest']['failure_reason']!r}"
                )
                _ensure_clean_baseline(client, sentinel_url, demo_shop_url)

            # --- SCENARIO C: Container running, application unhealthy via F004->RESTART_SERVICE->F006 ---
            if "C" in selected:
                t0 = time.monotonic()
                print("\n=== Scenario C: Container running but app unhealthy (D002/RESTART_SERVICE + F006) -> FAILED ===")
                subprocess.run(
                    ["docker", "compose", "--profile", "traffic", "up", "-d", "traffic-generator"],
                    check=True,
                    capture_output=True,
                )
                time.sleep(10.0)
                client.post(
                    f"{demo_shop_url}/api/v1/faults/F004/activate",
                    json={"duration_seconds": 300, "config": {"error_rate": 1.0}},
                ).raise_for_status()

                inc_c: int | None = None
                dl_c = time.monotonic() + 70.0
                while time.monotonic() < dl_c:
                    items = client.get(
                        f"{sentinel_url}/api/v1/incidents",
                        params={"active": "true", "rule_id": "D002", "service": "product-api", "limit": 50},
                    ).json()["items"]
                    if items:
                        inc_c = items[0]["id"]
                        break
                    time.sleep(2.0)
                if inc_c is None:
                    raise TimeoutError("D002 on product-api did not trigger in Scenario C.")

                inv_dl = time.monotonic() + 50.0
                while time.monotonic() < inv_dl:
                    invs = client.get(f"{sentinel_url}/api/v1/incidents/{inc_c}/investigations").json()
                    if invs and invs[0]["status"] == "COMPLETED":
                        break
                    time.sleep(2.0)
                else:
                    raise TimeoutError("Investigation did not complete in Scenario C.")

                plan_c = client.post(f"{sentinel_url}/api/v1/incidents/{inc_c}/recovery-plans")
                assert plan_c.status_code == 201, plan_c.text
                pc_json = plan_c.json()
                assert pc_json["action"] == "RESTART_SERVICE", pc_json
                pc_id = pc_json["id"]

                client.post(
                    f"{sentinel_url}/api/v1/recovery-plans/{pc_id}/approve",
                    headers=op_headers,
                    json={"actor": "e2e-verifier", "reason": "Scenario C restart"},
                ).raise_for_status()
                ex_c_resp = client.post(
                    f"{sentinel_url}/api/v1/recovery-plans/{pc_id}/execute",
                    headers=op_headers,
                    json={"actor": "e2e-verifier"},
                )
                assert ex_c_resp.status_code == 202, ex_c_resp.text
                exec_c = ex_c_resp.json()["id"]

                ex_dl = time.monotonic() + 30.0
                while time.monotonic() < ex_dl:
                    cur_ex = client.get(f"{sentinel_url}/api/v1/recovery-plans/{pc_id}/executions").json()[0]
                    if cur_ex["status"] == "SUCCEEDED":
                        break
                    time.sleep(1.0)
                else:
                    raise TimeoutError("RESTART_SERVICE execution did not succeed in Scenario C.")

                # Activate F006 right after restart so container keeps running cleanly while /health returns 503
                act_deadline = time.monotonic() + 30.0
                while time.monotonic() < act_deadline:
                    try:
                        fr = client.post(
                            f"{demo_shop_url}/api/v1/faults/F006/activate",
                            json={"duration_seconds": 300, "config": {}},
                            timeout=3.0,
                        )
                        if fr.status_code in (200, 201):
                            break
                    except httpx.HTTPError:
                        pass
                    time.sleep(1.0)

                res_c = _poll_verification_terminal(client, sentinel_url, exec_c)
                inc_c_after = client.get(f"{sentinel_url}/api/v1/incidents/{inc_c}").json()
                assert res_c["latest"]["status"] == "FAILED", res_c
                assert res_c["execution_status"] == "SUCCEEDED"
                assert inc_c_after["status"] != "RESOLVED", inc_c_after
                print(
                    f"Scenario C PASSED in {time.monotonic() - t0:.1f}s: "
                    f"exec=#{exec_c} (RESTART_SERVICE) verification={res_c['latest']['status']} "
                    f"incident #{inc_c}={inc_c_after['status']} (stayed open)"
                )
                _ensure_clean_baseline(client, sentinel_url, demo_shop_url)

            # --- SCENARIO D: Restart Sentinel backend mid-verification -> history kept, 1 active job, consistent ---
            if "D" in selected:
                t0 = time.monotonic()
                print("\n=== Scenario D: Restart Sentinel backend mid-verification ===")
                inc_d, _, exec_d = _trigger_d001_and_start_execution(client, sentinel_url, op_headers)
                obs_deadline = time.monotonic() + 30.0
                while time.monotonic() < obs_deadline:
                    st = client.get(f"{sentinel_url}/api/v1/recovery-executions/{exec_d}/verification").json()
                    if st.get("latest") and st["latest"]["total_checks"] >= 4:
                        break
                    time.sleep(1.5)
                subprocess.run(["docker", "compose", "restart", "backend"], check=True, capture_output=True)
                _wait_backend_ready(client, sentinel_url)
                res_d = _poll_verification_terminal(client, sentinel_url, exec_d)
                inc_d_after = client.get(f"{sentinel_url}/api/v1/incidents/{inc_d}").json()
                assert len(res_d["history"]) == 1, f"Expected single resumed run, got {len(res_d['history'])}"
                assert res_d["latest"]["status"] == "VERIFIED", res_d
                assert inc_d_after["status"] == "RESOLVED", inc_d_after
                print(
                    f"Scenario D PASSED in {time.monotonic() - t0:.1f}s: "
                    f"history_runs={len(res_d['history'])} final_status={res_d['latest']['status']} "
                    f"incident #{inc_d}={inc_d_after['status']}"
                )
                _ensure_clean_baseline(client, sentinel_url, demo_shop_url)
        finally:
            _ensure_clean_baseline(client, sentinel_url, demo_shop_url)

    print(f"\nALL SELECTED PHASE 5 LIVE E2E SCENARIOS ({','.join(sorted(selected))}) PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
