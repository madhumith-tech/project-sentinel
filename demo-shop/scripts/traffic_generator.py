"""Bounded, fault-resilient synthetic traffic generator for Demo Shop."""

from __future__ import annotations

import logging
import os
import random
import signal
import sys
import time
from typing import Any

import httpx

HARD_MAX_RPS = 10.0
SUMMARY_INTERVAL_SECONDS = 10.0

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [traffic-generator] %(message)s",
)
logger = logging.getLogger("traffic-generator")


def _read_float_env(name: str, default: float, *, minimum: float, maximum: float) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw)
    except ValueError:
        logger.warning("Invalid %s=%r; falling back to %.2f", name, raw, default)
        return default
    return max(minimum, min(value, maximum))


def run_traffic_loop() -> None:
    """Send bounded product and checkout requests until SIGINT/SIGTERM."""
    base_url = os.getenv("DEMO_SHOP_BASE_URL", "http://demo-shop:8001").rstrip("/")
    rps = _read_float_env("TRAFFIC_RPS", 2.0, minimum=0.1, maximum=HARD_MAX_RPS)
    checkout_ratio = _read_float_env(
        "TRAFFIC_CHECKOUT_RATIO", 0.2, minimum=0.0, maximum=1.0
    )
    interval_seconds = 1.0 / rps

    stopping = False

    def _handle_signal(signum: int, _frame: Any) -> None:
        nonlocal stopping
        logger.info("Received signal %d; shutting down traffic generator cleanly.", signum)
        stopping = True

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    logger.info(
        "Starting traffic generator target=%s rps=%.2f (hard cap %.1f) checkout_ratio=%.2f",
        base_url,
        rps,
        HARD_MAX_RPS,
        checkout_ratio,
    )

    cached_product_ids: list[int] = []
    total_requests = 0
    total_errors = 0
    latency_sum_ms = 0.0
    last_summary_at = time.monotonic()

    with httpx.Client(base_url=base_url, timeout=10.0, trust_env=False) as client:
        while not stopping:
            loop_started = time.monotonic()
            req_started = time.perf_counter()
            is_error = False

            try:
                if not cached_product_ids or random.random() >= checkout_ratio:
                    if cached_product_ids and random.random() < 0.5:
                        pid = random.choice(cached_product_ids)
                        resp = client.get(f"/api/v1/products/{pid}")
                    else:
                        resp = client.get("/api/v1/products")
                        if resp.status_code == 200:
                            items = resp.json().get("items", [])
                            high_stock = [
                                int(item["id"])
                                for item in items
                                if int(item.get("stock_quantity", 0)) > 20
                            ]
                            if high_stock:
                                cached_product_ids = high_stock
                            elif items:
                                cached_product_ids = [int(item["id"]) for item in items]

                    if resp.status_code >= 500:
                        is_error = True
                        logger.warning(
                            "Read request failed: %s -> HTTP %d",
                            resp.request.url.path,
                            resp.status_code,
                        )
                else:
                    pid = random.choice(cached_product_ids)
                    payment_method = (
                        "test_card_declined" if random.random() < 0.1 else "test_card_ok"
                    )
                    resp = client.post(
                        "/api/v1/checkout",
                        json={
                            "items": [{"product_id": pid, "quantity": 1}],
                            "payment_method": payment_method,
                        },
                    )
                    if resp.status_code >= 500:
                        is_error = True
                        logger.warning("Checkout failed with HTTP %d", resp.status_code)
                    elif resp.status_code not in (201, 402, 409):
                        is_error = True
                        logger.warning("Unexpected checkout HTTP %d", resp.status_code)
            except httpx.HTTPError as exc:
                is_error = True
                logger.warning("Request exception against %s: %s", base_url, type(exc).__name__)

            elapsed_ms = (time.perf_counter() - req_started) * 1000.0
            total_requests += 1
            latency_sum_ms += elapsed_ms
            if is_error:
                total_errors += 1

            now = time.monotonic()
            if now - last_summary_at >= SUMMARY_INTERVAL_SECONDS:
                avg_ms = latency_sum_ms / max(total_requests, 1)
                logger.info(
                    "Summary: requests=%d errors=%d avg_latency_ms=%.1f",
                    total_requests,
                    total_errors,
                    avg_ms,
                )
                last_summary_at = now

            sleep_for = interval_seconds - (time.monotonic() - loop_started)
            if sleep_for > 0:
                time.sleep(sleep_for)

    avg_ms = latency_sum_ms / max(total_requests, 1)
    logger.info(
        "Stopped cleanly. Final totals: requests=%d errors=%d avg_latency_ms=%.1f",
        total_requests,
        total_errors,
        avg_ms,
    )


if __name__ == "__main__":
    try:
        run_traffic_loop()
    except KeyboardInterrupt:
        sys.exit(0)
