"""Live end-to-end demonstration script for Project Sentinel (no mocks, real Docker Compose stack).

Usage:
    python scripts/demo_sentinel.py
    python scripts/demo_sentinel.py --failure

Interactive operator approval and X-Operator-Token entry are required at runtime;
this script never auto-approves recovery plans and never prints secrets.
"""

from __future__ import annotations

import argparse
import getpass
import json
import subprocess
import sys
import time
from typing import Any

import httpx


def _prompt_line(prompt: str) -> str:
    if sys.stdin.isatty():
        return input(prompt).strip()
    sys.stdout.write(prompt)
    sys.stdout.flush()
    line = sys.stdin.readline()
    return line.strip()


def _prompt_secret(prompt: str) -> str:
    if sys.stdin.isatty():
        return getpass.getpass(prompt).strip()
    sys.stdout.write(prompt)
    sys.stdout.flush()
    line = sys.stdin.readline()
    return line.rstrip("\r\n").strip()


def _run_docker(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", *args],
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )


def _wait_ready(
    client: httpx.Client,
    url: str,
    name: str,
    *,
    path: str = "/api/v1/health/ready",
    timeout_s: float = 90.0,
) -> None:
    deadline = time.monotonic() + timeout_s
    last_err = "not checked"
    while time.monotonic() < deadline:
        try:
            resp = client.get(f"{url}{path}", timeout=4.0)
            if resp.status_code == 200:
                return
            last_err = f"HTTP {resp.status_code}"
        except httpx.HTTPError as exc:
            last_err = type(exc).__name__
        time.sleep(1.5)
    raise TimeoutError(f"{name} did not become ready within {timeout_s:.0f}s (last: {last_err}).")


def _restore_demo_shop_healthy(
    client: httpx.Client,
    sentinel_url: str,
    demo_shop_url: str,
    container_name: str,
    *,
    wait_incidents_clear: bool = True,
) -> None:
    print(f"\n[cleanup] Ensuring {container_name} is running and healthy...")
    _run_docker(["start", container_name])
    try:
        _wait_ready(
            client,
            demo_shop_url,
            "Demo Shop",
            path="/api/v1/health",
            timeout_s=60.0,
        )
    except TimeoutError as exc:
        print(f"[cleanup] Warning: {exc}")
        return

    try:
        client.post(f"{demo_shop_url}/api/v1/faults/reset", timeout=5.0)
        client.get(f"{demo_shop_url}/api/v1/products", timeout=5.0)
    except httpx.HTTPError:
        pass

    if not wait_incidents_clear:
        return

    deadline = time.monotonic() + 90.0
    while time.monotonic() < deadline:
        try:
            client.get(f"{demo_shop_url}/api/v1/products", timeout=3.0)
            client.get(f"{demo_shop_url}/api/v1/orders/99999", timeout=3.0)
            resp = client.get(
                f"{sentinel_url}/api/v1/incidents",
                params={"active": "true", "limit": 50},
                timeout=5.0,
            )
            if resp.status_code == 200 and not resp.json().get("items"):
                print("[cleanup] Stack is clean (0 active incidents).")
                return
        except httpx.HTTPError:
            pass
        time.sleep(2.0)
    print("[cleanup] Warning: active incidents still clearing after 90s.")


def _generate_bounded_traffic(client: httpx.Client, demo_shop_url: str) -> dict[str, int]:
    ok_count = 0
    not_found_count = 0
    for i in range(10):
        r = client.get(f"{demo_shop_url}/api/v1/products", timeout=5.0)
        if r.status_code == 200:
            ok_count += 1
        if i % 5 == 0:
            r404 = client.get(f"{demo_shop_url}/api/v1/orders/999999", timeout=5.0)
            if r404.status_code == 404:
                not_found_count += 1
    return {"products_200": ok_count, "orders_404": not_found_count}


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True)
    parser = argparse.ArgumentParser(description="Project Sentinel live closed-loop demo")
    parser.add_argument(
        "--failure",
        action="store_true",
        help="Simulate failed post-recovery verification by stopping Demo Shop right after execution succeeds.",
    )
    parser.add_argument("--sentinel-url", default="http://localhost:8000")
    parser.add_argument("--demo-shop-url", default="http://localhost:8001")
    parser.add_argument("--container", default="sentinel-demo-shop")
    parser.add_argument("--actor", default="demo-operator")
    args = parser.parse_args()

    sentinel_url = args.sentinel_url.rstrip("/")
    demo_shop_url = args.demo_shop_url.rstrip("/")
    mode_label = "FAILURE (--failure)" if args.failure else "HAPPY PATH"
    timings: dict[str, float] = {}
    run_start = time.monotonic()

    print(f"=== Project Sentinel Live Demo [{mode_label}] ===")

    with httpx.Client(trust_env=False, timeout=15.0) as client:
        try:
            # 1. Check health & ensure clean starting state
            t0 = time.monotonic()
            _wait_ready(client, sentinel_url, "Sentinel Backend", timeout_s=60.0)
            _restore_demo_shop_healthy(
                client,
                sentinel_url,
                demo_shop_url,
                args.container,
                wait_incidents_clear=True,
            )
            overview = client.get(f"{sentinel_url}/api/v1/monitoring/overview").json()
            timings["health_and_baseline_s"] = round(time.monotonic() - t0, 2)
            print(
                f"[1/10] Health verified in {timings['health_and_baseline_s']}s "
                f"(demo_shop={overview.get('demo_shop_status')}, "
                f"stale={(overview.get('collector') or {}).get('stale')})."
            )

            # 2. Generate bounded traffic
            t0 = time.monotonic()
            traffic_counts = _generate_bounded_traffic(client, demo_shop_url)
            time.sleep(5.5)  # allow collector scrape cycle to sample fresh metrics
            timings["traffic_s"] = round(time.monotonic() - t0, 2)
            print(
                f"[2/10] Generated bounded traffic {traffic_counts} in {timings['traffic_s']}s."
            )

            # 3. Stop Demo Shop and wait for incident detection
            t0 = time.monotonic()
            stop_res = _run_docker(["stop", args.container])
            if stop_res.returncode != 0:
                raise RuntimeError(
                    f"Failed to stop {args.container}: {stop_res.stderr.strip()}"
                )
            print(f"[3/10] Stopped {args.container}; waiting for D001 detection...")

            inc: dict[str, Any] | None = None
            det_deadline = time.monotonic() + 75.0
            while time.monotonic() < det_deadline:
                items = client.get(
                    f"{sentinel_url}/api/v1/incidents",
                    params={"active": "true", "rule_id": "D001", "limit": 20},
                ).json().get("items", [])
                if items:
                    inc = items[0]
                    break
                time.sleep(2.0)
            if inc is None:
                raise TimeoutError("Rule D001 did not open an incident within 75s.")

            inc_id = int(inc["id"])
            timings["detection_s"] = round(time.monotonic() - t0, 2)
            print(
                f"[3/10] Incident #{inc_id} opened in {timings['detection_s']}s: "
                f"[{inc['severity']}] {inc['rule_id']} - {inc['title']}"
            )

            # 4. Wait for investigation & print provider + evidence refs
            t0 = time.monotonic()
            inv: dict[str, Any] | None = None
            inv_deadline = time.monotonic() + 75.0
            while time.monotonic() < inv_deadline:
                invs = client.get(
                    f"{sentinel_url}/api/v1/incidents/{inc_id}/investigations"
                ).json()
                if invs and invs[0]["status"] == "COMPLETED":
                    inv = invs[0]
                    break
                if invs and invs[0]["status"] == "FAILED":
                    raise RuntimeError(
                        f"Investigation failed: {invs[0].get('error_code')} - {invs[0].get('error_message')}"
                    )
                time.sleep(2.0)
            if inv is None:
                raise TimeoutError("Investigation did not complete within 75s.")

            inv_id = int(inv["id"])
            ev_resp = client.get(
                f"{sentinel_url}/api/v1/investigations/{inv_id}/evidence"
            ).json()
            ev_refs = [item["ref"] for item in ev_resp.get("items", [])]
            provider = inv.get("provider", "unknown")
            model = inv.get("model", "unknown")
            provider_note = " (Local fallback - not AI)" if provider == "local_fallback" else ""
            report = inv.get("report") or {}
            cited_refs: list[str] = []
            for hyp in report.get("hypotheses", []) or []:
                cited_refs.extend(hyp.get("supporting_refs") or [])
                cited_refs.extend(hyp.get("contradicting_refs") or [])
            timings["investigation_s"] = round(time.monotonic() - t0, 2)
            print(
                f"[4/10] Investigation #{inv_id} COMPLETED in {timings['investigation_s']}s | "
                f"provider={provider}{provider_note} model={model}"
            )
            print(f"       Summary: {report.get('summary')}")
            print(
                f"       Evidence refs collected={ev_refs}, hypothesis citations={sorted(set(cited_refs))}"
            )

            # 5. Generate recovery plan
            t0 = time.monotonic()
            plan_resp = client.post(
                f"{sentinel_url}/api/v1/incidents/{inc_id}/recovery-plans"
            )
            if plan_resp.status_code != 201:
                raise RuntimeError(
                    f"Recovery plan creation failed ({plan_resp.status_code}): {plan_resp.text}"
                )
            plan = plan_resp.json()
            plan_id = int(plan["id"])
            if plan.get("status") != "VALIDATED" or plan.get("action") != "START_SERVICE":
                raise RuntimeError(
                    f"Unexpected recovery plan: status={plan.get('status')}, action={plan.get('action')}"
                )
            timings["plan_s"] = round(time.monotonic() - t0, 2)
            checks = plan.get("policy_result", {}).get("checks", [])
            passed_checks = [c["name"] for c in checks if c.get("passed")]
            print(
                f"[5/10] Recovery Plan #{plan_id} VALIDATED in {timings['plan_s']}s: "
                f"action={plan['action']} target={plan['target']} risk={plan['risk']} checks={passed_checks}"
            )

            # 6. Show unapproved / unauthenticated execution is refused BEFORE prompting
            unauth_exec = client.post(
                f"{sentinel_url}/api/v1/recovery-plans/{plan_id}/execute",
                json={"actor": args.actor},
            )
            if unauth_exec.status_code not in (401, 403, 409):
                raise RuntimeError(
                    f"SECURITY FAILURE: unauthenticated execute returned HTTP {unauth_exec.status_code}"
                )
            print(
                f"[6/10] Unapproved/unauthenticated execution refused as expected "
                f"(HTTP {unauth_exec.status_code}: {unauth_exec.json().get('detail')})"
            )

            # 7. Interactive operator approval + token input (never auto-approve, never echo/print token)
            print("\n--- Operator Human-in-the-Loop Gate ---")
            decision = _prompt_line(
                f"Type 'approve' to approve plan #{plan_id} ({plan['action']} on {plan['target']}): "
            ).lower()
            if decision != "approve":
                print(f"[7/10] Operator entered '{decision}' (not approved); aborting execution.")
                return 1

            operator_token = _prompt_secret("Enter operator token (X-Operator-Token): ")
            if not operator_token:
                print("[7/10] Empty operator token provided; aborting execution.")
                return 1

            op_headers = {"X-Operator-Token": operator_token}

            # Verify valid token STILL cannot execute an unapproved plan (409 Conflict)
            unapproved_with_tok = client.post(
                f"{sentinel_url}/api/v1/recovery-plans/{plan_id}/execute",
                headers=op_headers,
                json={"actor": args.actor},
            )
            if unapproved_with_tok.status_code == 401:
                raise RuntimeError("Invalid operator token rejected by server (HTTP 401).")
            if unapproved_with_tok.status_code != 409:
                raise RuntimeError(
                    f"SECURITY FAILURE: pre-approval execute with token returned HTTP {unapproved_with_tok.status_code}"
                )
            print(
                f"[7/10] Confirmed human approval gate with valid token: pre-approval execute refused "
                f"(HTTP 409: {unapproved_with_tok.json().get('detail')})"
            )

            # Approve and execute
            t0 = time.monotonic()
            app_resp = client.post(
                f"{sentinel_url}/api/v1/recovery-plans/{plan_id}/approve",
                headers=op_headers,
                json={"actor": args.actor, "reason": f"Live demo ({mode_label})"},
            )
            if app_resp.status_code != 200:
                raise RuntimeError(f"Approval failed ({app_resp.status_code}): {app_resp.text}")

            exec_resp = client.post(
                f"{sentinel_url}/api/v1/recovery-plans/{plan_id}/execute",
                headers=op_headers,
                json={"actor": args.actor},
            )
            if exec_resp.status_code != 202:
                raise RuntimeError(f"Execute enqueue failed ({exec_resp.status_code}): {exec_resp.text}")
            exec_id = int(exec_resp.json()["id"])

            exec_deadline = time.monotonic() + 60.0
            exec_data: dict[str, Any] | None = None
            while time.monotonic() < exec_deadline:
                p = client.get(f"{sentinel_url}/api/v1/recovery-plans/{plan_id}").json()
                ex = p.get("execution")
                if ex and ex.get("status") in ("SUCCEEDED", "FAILED"):
                    exec_data = ex
                    break
                time.sleep(1.5)
            if exec_data is None or exec_data["status"] != "SUCCEEDED":
                raise RuntimeError(f"Execution #{exec_id} did not succeed: {exec_data}")

            timings["execution_s"] = round(time.monotonic() - t0, 2)
            before_st = (exec_data.get("before_state") or {}).get("status")
            after_st = (exec_data.get("after_state") or {}).get("status")
            print(
                f"[8/10] Execution #{exec_id} SUCCEEDED in {timings['execution_s']}s "
                f"(container: {before_st} -> {after_st}, verification_status={exec_data.get('verification_status')})"
            )

            # 8. Post-recovery verification
            t0 = time.monotonic()
            if args.failure:
                print(
                    f"[9/10] [--failure mode] Stopping {args.container} again before verification completes..."
                )
                stop_again = _run_docker(["stop", args.container])
                if stop_again.returncode != 0:
                    raise RuntimeError(
                        f"Failed to stop {args.container} for --failure check: {stop_again.stderr.strip()}"
                    )

            seen_obs: set[int] = set()
            ver_deadline = time.monotonic() + 210.0
            final_ver: dict[str, Any] | None = None
            final_inc: dict[str, Any] | None = None
            while time.monotonic() < ver_deadline:
                ver_detail = client.get(
                    f"{sentinel_url}/api/v1/recovery-executions/{exec_id}/verification"
                ).json()
                latest = ver_detail.get("latest")
                if latest:
                    for obs in latest.get("observations", []):
                        oid = int(obs["id"])
                        if oid not in seen_obs:
                            seen_obs.add(oid)
                            print(
                                f"       [verify cycle={obs['cycle_number']}] "
                                f"{obs['check_type']}: {obs['result']} ({obs['observed_value']})"
                            )
                    v_status = latest.get("status")
                    inc_now = client.get(f"{sentinel_url}/api/v1/incidents/{inc_id}").json()
                    if args.failure:
                        if v_status in ("FAILED", "INCONCLUSIVE"):
                            final_ver = latest
                            final_inc = inc_now
                            break
                    else:
                        if v_status == "VERIFIED" and inc_now.get("status") == "RESOLVED":
                            final_ver = latest
                            final_inc = inc_now
                            break
                        if v_status in ("FAILED", "INCONCLUSIVE"):
                            raise RuntimeError(
                                f"Verification finished with unexpected status '{v_status}': "
                                f"{latest.get('failure_reason')}"
                            )
                time.sleep(2.5)

            if final_ver is None or final_inc is None:
                raise TimeoutError("Verification did not finish within 210s.")

            timings["verification_s"] = round(time.monotonic() - t0, 2)
            if args.failure:
                if final_ver["status"] == "VERIFIED":
                    raise RuntimeError("SECURITY/LOGIC FAILURE: --failure run still became VERIFIED!")
                print(
                    f"[9/10] Verification correctly did NOT verify (status={final_ver['status']}, "
                    f"incident_status={final_inc['status']}, reason={final_ver.get('failure_reason')}) "
                    f"in {timings['verification_s']}s."
                )
            else:
                print(
                    f"[9/10] Verification VERIFIED & Incident #{inc_id} RESOLVED in "
                    f"{timings['verification_s']}s (streak={final_ver['current_streak']}/{final_ver['required_passes']})."
                )

            # 9. Similar incidents and recovery effectiveness
            sim = client.get(
                f"{sentinel_url}/api/v1/intelligence/incidents/{inc_id}/similar"
            ).json()
            eff = client.get(
                f"{sentinel_url}/api/v1/intelligence/recovery-effectiveness"
            ).json()
            timings["total_demo_s"] = round(time.monotonic() - run_start, 2)

            top_match = (sim.get("similar_incidents") or [None])[0]
            start_eff = next(
                (
                    i
                    for i in eff.get("items", [])
                    if i["action"] == "START_SERVICE" and i["service"] == "demo-shop"
                ),
                None,
            )
            print(
                f"[10/10] Intelligence: is_recurring={sim.get('is_recurring')} "
                f"(count={sim.get('recurrence_count')} in {sim.get('recurrence_window_hours')}h), "
                f"similar_count={len(sim.get('similar_incidents', []))}"
            )
            if top_match:
                print(
                    f"        Top similar match: incident #{top_match['incident_id']} "
                    f"(score={top_match['score']}, action={top_match['recovery_action']}, "
                    f"verified={top_match['verification_status']})"
                )
            if start_eff:
                print(
                    f"        Effectiveness (START_SERVICE / demo-shop): "
                    f"executed={start_eff['executed']}, succeeded={start_eff['execution_succeeded']}, "
                    f"verified={start_eff['verified']}/{start_eff['finished_verifications']} "
                    f"(rate={start_eff['verified_rate']}, label={start_eff['data_label']})"
                )
            print(f"\nDemo timings [{mode_label}]: {json.dumps(timings)}")
            return 0
        finally:
            _restore_demo_shop_healthy(
                client,
                sentinel_url,
                demo_shop_url,
                args.container,
                wait_incidents_clear=True,
            )


if __name__ == "__main__":
    sys.exit(main())
