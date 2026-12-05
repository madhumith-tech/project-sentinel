"""Smoke test for Adaption Labs API (/api/v1/models and /api/v1/chat/completions).

Never logs or prints ADAPTION_API_KEY. Exits cleanly with a clear message if
ADAPTION_API_KEY is not configured.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import httpx


def _load_env_fallback() -> dict[str, str]:
    env_path = Path(__file__).resolve().parents[1] / ".env"
    values: dict[str, str] = {}
    if not env_path.exists():
        return values
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        values[k.strip()] = v.strip()
    return values


def main() -> int:
    env_file = _load_env_fallback()
    base_url = (
        os.getenv("ADAPTION_AI_BASE_URL")
        or env_file.get("ADAPTION_AI_BASE_URL")
        or "https://api.prod.adaptionlabs.ai"
    ).rstrip("/")
    api_key = os.getenv("ADAPTION_API_KEY") or env_file.get("ADAPTION_API_KEY", "")
    configured_model = os.getenv("ADAPTION_AI_MODEL") or env_file.get(
        "ADAPTION_AI_MODEL", ""
    )

    if not api_key:
        print(
            "ADAPTION_API_KEY is not configured; live Adaption AI smoke test skipped. "
            "Set ADAPTION_API_KEY in .env to run a live call."
        )
        return 0

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    with httpx.Client(base_url=base_url, timeout=30.0) as client:
        models_resp = client.get("/api/v1/models", headers=headers)
        print(f"GET /api/v1/models -> status={models_resp.status_code}")
        if models_resp.status_code != 200:
            print(f"Failed to list models: HTTP {models_resp.status_code}")
            return 1

        models_data = models_resp.json()
        raw_models = models_data.get("data", []) if isinstance(models_data, dict) else []
        model_ids = [
            m.get("id") for m in raw_models if isinstance(m, dict) and m.get("id")
        ]
        print(f"Available models ({len(model_ids)}): {model_ids}")
        chosen_model = configured_model or (model_ids[0] if model_ids else "")
        if not chosen_model:
            print("No model ID returned by /api/v1/models.")
            return 1

        schema_format = {
            "type": "json_schema",
            "json_schema": {
                "name": "smoke_check",
                "strict": True,
                "schema": {
                    "type": "object",
                    "properties": {"status": {"type": "string"}},
                    "required": ["status"],
                    "additionalProperties": False,
                },
            },
        }
        payload = {
            "model": chosen_model,
            "store": False,
            "messages": [
                {"role": "system", "content": "Respond only with JSON."},
                {"role": "user", "content": 'Return {"status": "ok"}.'},
            ],
            "response_format": schema_format,
        }

        t0 = time.perf_counter()
        resp = client.post("/api/v1/chat/completions", headers=headers, json=payload)
        if resp.status_code in (400, 422):
            payload["response_format"] = {"type": "json_object"}
            t0 = time.perf_counter()
            resp = client.post("/api/v1/chat/completions", headers=headers, json=payload)

        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        if resp.status_code != 200:
            print(
                f"POST /api/v1/chat/completions failed: status={resp.status_code} "
                f"latency_ms={latency_ms}"
            )
            return 1

        body = resp.json()
        choice = (body.get("choices") or [{}])[0]
        finish_reason = choice.get("finish_reason")
        used_model = body.get("model", chosen_model)
        content = (choice.get("message") or {}).get("content", "")
        parsed = json.loads(content)
        print(
            f"POST /api/v1/chat/completions -> status={resp.status_code} "
            f"model={used_model} latency_ms={latency_ms} finish_reason={finish_reason} "
            f"parsed_keys={list(parsed.keys())}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
