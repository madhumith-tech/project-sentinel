"""Bounded performance evaluation against the live Project Sentinel Compose stack.

Measures real bounded HTTP API latency (average, p50, p95, max, error rate, count)
and aggregates historical workflow durations persisted in Sentinel's database
(investigation durations labelled strictly by provider, execution, verification,
and incident resolution durations with exact sample sizes).

Test runs reflect local Docker Compose hardware only, never production reliability.
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any

import httpx


def _percentile(sorted_vals: list[float], p: float) -> float | None:
    if not sorted_vals:
        return None
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    rank = (len(sorted_vals) - 1) * (p / 100.0)
    lo = math.floor(rank)
    hi = math.ceil(rank)
    if lo == hi:
        return sorted_vals[lo]
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (rank - lo)


def _summarize_ms(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"n": 0, "avg_ms": None, "median_ms": None, "p95_ms": None, "max_ms": None}
    ordered = sorted(values)
    return {
        "n": len(ordered),
        "avg_ms": round(statistics.fmean(ordered), 2),
        "median_ms": round(statistics.median(ordered), 2),
        "p95_ms": round(_percentile(ordered, 95.0) or ordered[-1], 2),
        "max_ms": round(ordered[-1], 2),
    }


def _summarize_seconds(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"n": 0, "min_s": None, "avg_s": None, "median_s": None, "p95_s": None, "max_s": None}
    ordered = sorted(values)
    return {
        "n": len(ordered),
        "min_s": round(ordered[0], 2),
        "avg_s": round(statistics.fmean(ordered), 2),
        "median_s": round(statistics.median(ordered), 2),
        "p95_s": round(_percentile(ordered, 95.0) or ordered[-1], 2),
        "max_s": round(ordered[-1], 2),
    }


def _parse_ts(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None


def _benchmark_endpoint(
    base_url: str,
    path: str,
    *,
    count: int,
    concurrency: int,
) -> dict[str, Any]:
    latencies: list[float] = []
    errors = 0

    per_worker = [count // concurrency + (1 if i < (count % concurrency) else 0) for i in range(concurrency)]

    def _worker(n_reqs: int) -> tuple[list[float], int]:
        w_latencies: list[float] = []
        w_errors = 0
        with httpx.Client(trust_env=False, timeout=10.0) as c:
            # One warmup call per worker opens keep-alive TCP socket before timed requests
            try:
                c.get(f"{base_url}{path}")
            except httpx.HTTPError:
                pass
            for _ in range(n_reqs):
                t0 = time.perf_counter()
                try:
                    r = c.get(f"{base_url}{path}")
                    elapsed_ms = (time.perf_counter() - t0) * 1000.0
                    w_latencies.append(elapsed_ms)
                    if r.status_code >= 400:
                        w_errors += 1
                except httpx.HTTPError:
                    w_latencies.append((time.perf_counter() - t0) * 1000.0)
                    w_errors += 1
        return w_latencies, w_errors

    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        for w_lat, w_err in pool.map(_worker, per_worker):
            latencies.extend(w_lat)
            errors += w_err

    summary = _summarize_ms(latencies)
    summary["endpoint"] = path
    summary["errors"] = errors
    summary["error_rate"] = round(errors / count, 4) if count > 0 else 0.0
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Bounded performance measurements for Project Sentinel")
    parser.add_argument("--sentinel-url", default="http://127.0.0.1:8000")
    parser.add_argument("--demo-shop-url", default="http://127.0.0.1:8001")
    parser.add_argument("--requests-per-endpoint", type=int, default=40)
    parser.add_argument("--concurrency", type=int, default=4)
    args = parser.parse_args()

    sentinel_url = args.sentinel_url.rstrip("/")
    demo_shop_url = args.demo_shop_url.rstrip("/")

    with httpx.Client(trust_env=False, timeout=10.0) as client:
        r1 = client.get(f"{sentinel_url}/api/v1/health/ready")
        if r1.status_code != 200:
            raise RuntimeError(f"Sentinel backend is not ready ({r1.status_code})")
        r2 = client.get(f"{demo_shop_url}/api/v1/health")
        if r2.status_code != 200:
            raise RuntimeError(f"Demo Shop is not healthy ({r2.status_code})")

        sentinel_targets = [
            "/api/v1/health/live",
            "/api/v1/health/ready",
            "/api/v1/monitoring/overview",
            "/api/v1/incidents",
            "/api/v1/intelligence/overview",
        ]
        demo_shop_targets = [
            "/api/v1/products",
            "/api/v1/health",
        ]

        api_benchmarks: list[dict[str, Any]] = []
        for path in sentinel_targets:
            api_benchmarks.append(
                _benchmark_endpoint(
                    sentinel_url,
                    path,
                    count=args.requests_per_endpoint,
                    concurrency=args.concurrency,
                )
            )
        for path in demo_shop_targets:
            api_benchmarks.append(
                _benchmark_endpoint(
                    demo_shop_url,
                    path,
                    count=args.requests_per_endpoint,
                    concurrency=args.concurrency,
                )
            )

        # Historical persisted workflow durations
        incidents = client.get(f"{sentinel_url}/api/v1/incidents", params={"limit": 200}).json().get("items", [])
        investigations = client.get(f"{sentinel_url}/api/v1/investigations", params={"limit": 200}).json().get("items", [])
        recoveries = client.get(f"{sentinel_url}/api/v1/recoveries", params={"limit": 200}).json().get("items", [])

        inv_by_provider: dict[str, list[float]] = {}
        for inv in investigations:
            if inv.get("status") != "COMPLETED" or inv.get("duration_ms") is None:
                continue
            prov = str(inv.get("provider") or "unknown")
            inv_by_provider.setdefault(prov, []).append(float(inv["duration_ms"]) / 1000.0)

        exec_durations: list[float] = []
        ver_by_status: dict[str, list[float]] = {}
        for ex in recoveries:
            st = _parse_ts(ex.get("started_at"))
            ct = _parse_ts(ex.get("completed_at"))
            if ex.get("status") == "SUCCEEDED" and st and ct:
                exec_durations.append(max(0.0, (ct - st).total_seconds()))

            ver_resp = client.get(f"{sentinel_url}/api/v1/recovery-executions/{ex['id']}/verification")
            if ver_resp.status_code == 200:
                latest = ver_resp.json().get("latest")
                if latest and latest.get("status") in ("VERIFIED", "FAILED", "INCONCLUSIVE"):
                    vst = _parse_ts(latest.get("started_at"))
                    vct = _parse_ts(latest.get("completed_at"))
                    if vst and vct:
                        ver_by_status.setdefault(str(latest["status"]), []).append(
                            max(0.0, (vct - vst).total_seconds())
                        )

        resolution_durations: list[float] = []
        for inc in incidents:
            if inc.get("status") != "RESOLVED":
                continue
            ist = _parse_ts(inc.get("started_at"))
            ict = _parse_ts(inc.get("resolved_at"))
            if ist and ict:
                resolution_durations.append(max(0.0, (ict - ist).total_seconds()))

        overview = client.get(f"{sentinel_url}/api/v1/monitoring/overview").json()

    report = {
        "load_config": {
            "requests_per_endpoint": args.requests_per_endpoint,
            "concurrency": args.concurrency,
            "total_benchmark_requests": args.requests_per_endpoint * len(api_benchmarks),
        },
        "api_benchmarks": api_benchmarks,
        "collector_last_cycle_duration_ms": (overview.get("collector") or {}).get("last_cycle_duration_ms"),
        "workflow_durations": {
            "investigation_by_provider_s": {
                prov: _summarize_seconds(vals) for prov, vals in sorted(inv_by_provider.items())
            },
            "execution_succeeded_s": _summarize_seconds(exec_durations),
            "verification_by_status_s": {
                st: _summarize_seconds(vals) for st, vals in sorted(ver_by_status.items())
            },
            "incident_resolution_s": _summarize_seconds(resolution_durations),
        },
    }

    print("=== Project Sentinel Bounded Performance Evaluation ===")
    print(
        f"Load config: {args.requests_per_endpoint} requests/endpoint, concurrency={args.concurrency}, "
        f"total={report['load_config']['total_benchmark_requests']} requests"
    )
    print("\n--- API Latencies ---")
    for b in api_benchmarks:
        print(
            f"{b['endpoint']:34s} n={b['n']:3d} err={b['errors']} ({b['error_rate']*100:.1f}%) "
            f"avg={b['avg_ms']}ms p95={b['p95_ms']}ms max={b['max_ms']}ms"
        )
    print(f"\nCollector last scrape cycle: {report['collector_last_cycle_duration_ms']} ms")
    print("\n--- Persisted Workflow Durations (from Sentinel DB) ---")
    print("Investigation by provider (s):", json.dumps(report["workflow_durations"]["investigation_by_provider_s"]))
    print("Execution SUCCEEDED (s):", json.dumps(report["workflow_durations"]["execution_succeeded_s"]))
    print("Verification by verdict (s):", json.dumps(report["workflow_durations"]["verification_by_status_s"]))
    print("Incident resolution (s):", json.dumps(report["workflow_durations"]["incident_resolution_s"]))
    print("\nRAW_JSON:", json.dumps(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
