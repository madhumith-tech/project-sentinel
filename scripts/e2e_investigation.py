"""End-to-end Phase 3 AI investigation verification against the live Docker stack."""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import dataclass
from typing import Any

import httpx


@dataclass(frozen=True)
class InvestigationScenario:
    name: str
    fault_id: str
    fault_config: dict[str, Any]
    expected_rules: tuple[str, ...]
    expected_service: str | None = None


SCENARIOS: tuple[InvestigationScenario, ...] = (
    InvestigationScenario(
        name="F001_database_latency",
        fault_id="F001",
        fault_config={"latency_seconds": 2.0},
        expected_rules=("D004",),
        expected_service="demo-shop",
    ),
    InvestigationScenario(
        name="F005_payment_api_errors",
        fault_id="F005",
        fault_config={"error_rate": 1.0},
        expected_rules=("D002", "D006"),
        expected_service="payment-api",
    ),
    InvestigationScenario(
        name="F006_database_unavailable",
        fault_id="F006",
        fault_config={},
        expected_rules=("D005",),
        expected_service="demo-shop",
    ),
)

FORBIDDEN_TERMS = ("f001", "f005", "f006", "failure lab", "fault injection", "pg_sleep")


def _active_incidents(client: httpx.Client, sentinel_url: str) -> list[dict[str, Any]]:
    r = client.get(f"{sentinel_url}/api/v1/incidents", params={"active": "true", "limit": 200})
    r.raise_for_status()
    return r.json()["items"]


def _wait_no_active_incidents(
    client: httpx.Client, sentinel_url: str, timeout_s: float = 75.0
) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        active = _active_incidents(client, sentinel_url)
        if not active:
            return
        time.sleep(2.5)
    remaining = [(i["id"], i["rule_id"], i["status"]) for i in _active_incidents(client, sentinel_url)]
    raise TimeoutError(f"Active incidents did not resolve within {timeout_s}s: {remaining}")


def run_suite(sentinel_url: str, demo_shop_url: str) -> None:
    with httpx.Client(trust_env=False, timeout=10.0) as client:
        # 1. Check /ai/status and ensure clean starting state
        ai_status = client.get(f"{sentinel_url}/api/v1/ai/status")
        ai_status.raise_for_status()
        status_json = ai_status.json()
        print("AI status:", json.dumps(status_json))
        assert status_json["auto_investigate"] is True

        client.post(f"{demo_shop_url}/api/v1/faults/reset").raise_for_status()
        _wait_no_active_incidents(client, sentinel_url, timeout_s=75.0)
        print("Baseline clean; warming traffic for 15s...")
        time.sleep(15.0)

        for idx, scenario in enumerate(SCENARIOS):
            print(f"\n=== Running scenario {scenario.name} ===")
            act_resp = client.post(
                f"{demo_shop_url}/api/v1/faults/{scenario.fault_id}/activate",
                json={"duration_seconds": 180, "config": scenario.fault_config},
            )
            act_resp.raise_for_status()

            try:
                target_inc: dict[str, Any] | None = None
                fired_rules: list[str] = []
                deadline = time.monotonic() + 70.0
                while time.monotonic() < deadline:
                    active = _active_incidents(client, sentinel_url)
                    fired_rules = sorted({inc["rule_id"] for inc in active})
                    for inc in active:
                        if inc["rule_id"] in scenario.expected_rules and (
                            scenario.expected_service is None
                            or inc["affected_service"] == scenario.expected_service
                            or inc["rule_id"] in ("D004", "D005")
                        ):
                            target_inc = inc
                            break
                    if target_inc is not None:
                        break
                    time.sleep(2.5)

                if target_inc is None:
                    raise AssertionError(
                        f"Expected rule(s) {scenario.expected_rules} did not fire for {scenario.name}; "
                        f"observed active rules={fired_rules}"
                    )

                inc_id = target_inc["id"]
                print(
                    f"Detected incident #{inc_id}: rule={target_inc['rule_id']} "
                    f"service={target_inc['affected_service']} active_rules={fired_rules}"
                )

                # Wait for auto-investigation (20s delay + scan interval + execution)
                completed_inv: dict[str, Any] | None = None
                inv_deadline = time.monotonic() + 50.0
                while time.monotonic() < inv_deadline:
                    invs_resp = client.get(f"{sentinel_url}/api/v1/incidents/{inc_id}/investigations")
                    invs_resp.raise_for_status()
                    invs = invs_resp.json()
                    if invs and invs[0]["status"] == "COMPLETED":
                        completed_inv = invs[0]
                        break
                    if invs and invs[0]["status"] == "FAILED":
                        raise AssertionError(
                            f"Auto-investigation failed for #{inc_id}: {invs[0]['error_code']} {invs[0]['error_message']}"
                        )
                    time.sleep(2.0)

                if completed_inv is None:
                    raise TimeoutError(
                        f"Auto-investigation for incident #{inc_id} did not complete within 50s."
                    )

                inv_id = completed_inv["id"]
                ev_resp = client.get(f"{sentinel_url}/api/v1/investigations/{inv_id}/evidence")
                ev_resp.raise_for_status()
                ev_items = ev_resp.json()["items"]

                bundle_str = json.dumps({"inv": completed_inv, "evidence": ev_items}).lower()
                for forbidden in FORBIDDEN_TERMS:
                    assert forbidden not in bundle_str, (
                        f"Forbidden fault token '{forbidden}' leaked into investigation #{inv_id}"
                    )

                refs = [item["ref"] for item in ev_items]
                ev4 = next((i for i in ev_items if i["ref"] == "INV-EV-004"), None)
                print(
                    f"Investigation #{inv_id} COMPLETED: provider={completed_inv['provider']} "
                    f"trigger={completed_inv['trigger_type']} evidence_refs={refs} "
                    f"summary={completed_inv['report']['summary']!r}"
                )

                if scenario.fault_id == "F006":
                    diag_status = ev4["data"].get("status") if ev4 else None
                    print(f"F006 INV-EV-004 diagnostics status: {diag_status}")
                    if diag_status != "available":
                        missing_text = " ".join(completed_inv["report"].get("missing_evidence", [])).lower()
                        assert "diagnostic" in missing_text or "unavailable" in missing_text

                # On first scenario, also verify manual re-investigate preserves history
                if idx == 0:
                    man_resp = client.post(f"{sentinel_url}/api/v1/incidents/{inc_id}/investigate")
                    assert man_resp.status_code == 202, f"Expected 202, got {man_resp.status_code}"
                    man_id = man_resp.json()["id"]
                    man_deadline = time.monotonic() + 20.0
                    while time.monotonic() < man_deadline:
                        cur = client.get(f"{sentinel_url}/api/v1/investigations/{man_id}").json()
                        if cur["status"] == "COMPLETED":
                            break
                        time.sleep(1.0)
                    hist = client.get(f"{sentinel_url}/api/v1/incidents/{inc_id}/investigations").json()
                    assert len(hist) >= 2, "Expected investigation history to retain both runs"
                    print(f"Manual re-investigation #{man_id} COMPLETED; history count={len(hist)}")
            finally:
                client.post(f"{demo_shop_url}/api/v1/faults/reset").raise_for_status()

            print("Fault deactivated; waiting for active incidents to resolve...")
            _wait_no_active_incidents(client, sentinel_url, timeout_s=75.0)
            print(f"Scenario {scenario.name} resolved cleanly.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify Phase 3 AI investigation pipeline E2E.")
    parser.add_argument("--sentinel-url", default="http://localhost:8000")
    parser.add_argument("--demo-shop-url", default="http://localhost:8001")
    args = parser.parse_args()
    run_suite(args.sentinel_url.rstrip("/"), args.demo_shop_url.rstrip("/"))
    print("\nALL PHASE 3 E2E CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
