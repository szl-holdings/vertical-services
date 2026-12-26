"""Check Lyte's pinned public provider with anonymous GETs and no inference.

Run from the repository root with python -m tools.check_governed_provider.
MATCH only means the public observations agree with the reviewed pins.
"""
from __future__ import annotations

import json
import time

import httpx
from fastapi import HTTPException

from deploy.szl_verticals import public_governed_khipu as provider

SPACE = "SZLHOLDINGS/szl-model-inference-lab"
HUB_URL = "https://huggingface.co/api/spaces/" + SPACE
SOURCE_URL = provider.ORIGIN + "/api/source"
MAX_BYTES = 512 * 1024


def _read(client, url):
    retried = False
    while True:
        with client.stream("GET", url, follow_redirects=False, timeout=6,
                           headers={"Accept-Encoding": "identity"}) as response:
            retry = (not retried and response.status_code in (502, 503, 504)
                     and "retry-after" not in response.headers)
            if not retry:
                response.raise_for_status()
                if (response.status_code != 200
                        or response.headers.get("content-encoding", "identity").lower() != "identity"):
                    raise ValueError
                body = bytearray()
                for block in response.iter_bytes():
                    if len(body) + len(block) > MAX_BYTES:
                        raise ValueError
                    body.extend(block)
                value = json.loads(body)
                if not isinstance(value, dict) or not value:
                    raise ValueError
                return value
        retried = True
        time.sleep(1)


def observe(client):
    """Return fixed labels only. Never copy provider error pages or credentials."""
    stage = "contract"
    try:
        contract = _read(client, provider.CONTRACT_URL)
        if provider.digest(contract) != provider.CONTRACT_SHA256:
            return {"state": "MISMATCH", "stage": stage}
        stage = "governed_health"
        health = _read(client, provider.HEALTH_URL)
        if health["source_revision"] != provider.SOURCE_REVISION:
            return {"state": "MISMATCH", "stage": "health_source"}
        provider.verify_identity(contract, health)
        stage = "source"
        service = _read(client, SOURCE_URL)["service"]
        if (service["repository"] != "szl-holdings/szl-forge"
                or service["revision"] != provider.SOURCE_REVISION):
            return {"state": "MISMATCH", "stage": stage}
        stage = "hub"
        space = _read(client, HUB_URL)
        if (space["id"] != SPACE or space["private"] is not False
                or space["sha"] != provider.SPACE_REVISION):
            return {"state": "MISMATCH", "stage": stage}
        if space["runtime"]["stage"] != "RUNNING":
            return {"state": "UNAVAILABLE", "stage": "hub_runtime"}
    except HTTPException:
        return {"state": "MISMATCH", "stage": stage}
    except httpx.HTTPStatusError as exc:
        return {"state": "UNAVAILABLE", "stage": stage, "http_status": exc.response.status_code}
    except (httpx.HTTPError, ValueError, KeyError, TypeError, RecursionError, OverflowError):
        return {"state": "UNAVAILABLE", "stage": stage}
    return {"state": "MATCH", "stage": "public_provider_identity"}


def main():
    with httpx.Client(trust_env=False, follow_redirects=False) as client:
        result = observe(client)
    print(json.dumps(result, sort_keys=True))
    return 0 if result["state"] == "MATCH" else 1


if __name__ == "__main__":
    raise SystemExit(main())
