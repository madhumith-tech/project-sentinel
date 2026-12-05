"""End-to-end fault detection and recovery verification suite against the live stack.

This script is the ONLY test/verification entrypoint that calls Demo Shop fault
endpoints; Sentinel itself remains strictly symptom-driven.
"""

from __future__ import annotations

import argparse
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import httpx


@dataclass(frozen=True)
class ScenarioSpec:
    name: str
    fault_id: str
    fault_config: dict[str, Any]
    duration_seconds: int
    expected_rule: str
    expected_service: str | None
    correlated_rules: tuple[str, ...] = ()


SCENARIOS: tuple[ScenarioSpec, ...] = (
    ScenarioSpec(
        name="F001_database_latency",
        fault_id="F001",
        fault_config={"latency_seconds": 2.0},
        duration_seconds=120,
        expected_rule="D004",
        expected_service="demo-shop",
        correlated_rules=("D003",),
    ),
    ScenarioSpec(
        name="F003_payment_api_latency",
        fault_id="F003",
        fault_config={"latency_seconds": 2.0},
        duration_seconds=120,
        expected_rule="D003",
        expected_service="payment-api",
    ),
    ScenarioSpec(
        name="F004_product_api_errors",
        fault_id="F004",
        fault_config={"error_rate": 1.0},
        duration_seconds=120,
        expected_rule="D002",
        expected_service="product-api",
    ),
    ScenarioSpec(
        name="F006_database_unavailable",
        fault_id="F006",
        fault_config={},
        duration_seconds=120,
        expected_rule="D005",
        expected_service="demo-shop",
        correlated_rules=("D002",),
    ),
)


def _fetch_active_incidents(
    client: httpx.Client, sentinel_url: str
) -> list[dict[str, Any]]:
    resp = client.get(f"{sentinel_url}/api/v1/incidents", params={"active": "true", "limit": 200})
    resp.raise_for_status()
    return resp.json()["items"]


def _fetch_incident_by_id(
    client: httpx.Client, sentinel_url: str, incident_id: int
) -> dict[str, Any]:
    resp = client.get(f"{sentinel_url}/api/v1/incidents/{incident_id}")
    resp.raise_for_status()
    return resp.json()


def _matches_scenario(inc: dict[str, Any], spec: ScenarioSpec) -> bool:
    if inc["rule_id"] != spec.expected_rule:
        return False
    if spec.expected_service is not None and inc["affected_service"] != spec.expected_service:
        return False
    return True


def run_baseline_check(
    client: httpx.Client, sentinel_url: str, duration_seconds: int
) -> None:
    print(f"[Baseline] Observing healthy stack for {duration_seconds}s (expect 0 incidents)...")
    deadline = time.monotonic() + duration_seconds
    while time.monotonic() < deadline:
        active = _fetch_active_incidents(client, sentinel_url)
        if active:
            raise RuntimeError(
                f"Expected 0 active incidents during baseline, found: {active}"
            )
        time.sleep(min(5.0, max(0.5, deadline - time.monotonic())))
    print("[Baseline] Passed: 0 incidents detected during healthy baseline.")


def run_scenario(
    client: httpx.Client,
    sentinel_url: str,
    demo_shop_url: str,
    spec: ScenarioSpec,
    *,
    detect_timeout: float = 90.0,
    resolve_timeout: float = 120.0,
) -> dict[str, Any]:
    print(f"\n[Scenario {spec.name}] Resetting faults and activating {spec.fault_id}...")
    client.post(f"{demo_shop_url}/api/v1/faults/reset").raise_for_status()
    time.sleep(2.0)

    activate_body: dict[str, Any] = {"duration_seconds": spec.duration_seconds}
    if spec.fault_config:
        activate_body["config"] = spec.fault_config

    activated_at = time.monotonic()
    act_resp = client.post(
        f"{demo_shop_url}/api/v1/faults/{spec.fault_id}/activate",
        json=activate_body,
    )
    act_resp.raise_for_status()

    detected_inc: dict[str, Any] | None = None
    detect_latency_s: float | None = None

    while time.monotonic() - activated_at < detect_timeout:
        active = _fetch_active_incidents(client, sentinel_url)
        matches = [inc for inc in active if _matches_scenario(inc, spec)]
        if matches:
            detected_inc = matches[0]
            detect_latency_s = round(time.monotonic() - activated_at, 2)
            break
        time.sleep(2.0)

    if detected_inc is None or detect_latency_s is None:
        client.post(f"{demo_shop_url}/api/v1/faults/{spec.fault_id}/deactivate")
        raise RuntimeError(
            f"Scenario {spec.name} timed out waiting for {spec.expected_rule} after {detect_timeout}s."
        )

    # Confirm Sentinel remains healthy & no duplicate incident is created over 2 extra cycles.
    no_duplicates = True
    for _ in range(2):
        time.sleep(5.5)
        ready = client.get(f"{sentinel_url}/api/v1/health/ready")
        if ready.status_code != 200:
            raise RuntimeError(f"Sentinel readiness failed during {spec.name}: {ready.status_code}")
        active = _fetch_active_incidents(client, sentinel_url)
        same_key = [
            inc for inc in active if inc["incident_key"] == detected_inc["incident_key"]
        ]
        if len(same_key) != 1:
            no_duplicates = False

    # Deactivate fault and measure resolution latency.
    deactivated_at = time.monotonic()
    client.post(f"{demo_shop_url}/api/v1/faults/{spec.fault_id}/deactivate").raise_for_status()

    resolve_latency_s: float | None = None
    while time.monotonic() - deactivated_at < resolve_timeout:
        current = _fetch_incident_by_id(client, sentinel_url, detected_inc["id"])
        if current["status"] == "RESOLVED":
            resolve_latency_s = round(time.monotonic() - deactivated_at, 2)
            detected_inc = current
            break
        time.sleep(2.0)

    if resolve_latency_s is None:
        raise RuntimeError(
            f"Scenario {spec.name} timed out waiting for resolution after {resolve_timeout}s."
        )

    # Give any correlated incidents time to resolve before next scenario
    cleanup_deadline = time.monotonic() + 60.0
    while time.monotonic() < cleanup_deadline:
        if not _fetch_active_incidents(client, sentinel_url):
            break
        time.sleep(2.0)

    return {
        "scenario": spec.name,
        "fault": spec.fault_id,
        "rule": detected_inc["rule_id"],
        "service": detected_inc["affected_service"],
        "severity": detected_inc["severity"],
        "incident_id": detected_inc["id"],
        "detect_s": detect_latency_s,
        "resolve_s": resolve_latency_s,
        "dedupe_ok": no_duplicates,
        "status": "PASSED",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Project Sentinel Phase 2 E2E detection runner.")
    parser.add_argument("--sentinel-url", default="http://127.0.0.1:8000")
    parser.add_argument("--demo-shop-url", default="http://127.0.0.1:8001")
    parser.add_argument("--baseline-seconds", type=int, default=180)
    args = parser.parse_args()

    results: list[dict[str, Any]] = []
    with httpx.Client(trust_env=False, timeout=10.0) as client:
        if args.baseline_seconds > 0:
            run_baseline_check(client, args.sentinel_url, args.baseline_seconds)

        for spec in SCENARIOS:
            row = run_scenario(client, args.sentinel_url, args.demo_shop_url, spec)
            results.append(row)

    print("\n=== E2E DETECTION & RESOLUTION RESULTS ===")
    header = (
        f"{'Scenario':<26} {'Fault':<6} {'Rule':<5} {'Service':<12} "
        f"{'Sev':<8} {'ID':<4} {'Detect(s)':<10} {'Resolve(s)':<11} {'Dedupe':<7} {'Result'}"
    )
    print(header)
    print("-" * len(header))
    for r in results:
        print(
            f"{r['scenario']:<26} {r['fault']:<6} {r['rule']:<5} {r['service']:<12} "
            f"{r['severity']:<8} {r['incident_id']:<4} {r['detect_s']:<10.2f} "
            f"{r['resolve_s']:<11.2f} {str(r['dedupe_ok']):<7} {r['status']}"
        )
    print(f"Completed at {datetime.now(timezone.utc).isoformat()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
