"""Negative controls for the separately buildable compatibility images."""
from __future__ import annotations

import importlib.util
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]


def load_service(name: str, relative: str):
    path = ROOT / relative
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_compat_sentra_rejects_caller_assertions_and_isolates_verdicts():
    module = load_service("compat_sentra_app", "services/sentra/app.py")
    headers = {"X-SZL-Session": "compat-sentra-session-0123456789"}
    client = TestClient(module.app, headers=headers)
    old_shape = client.post(
        "/v1/evaluate",
        json={
            "actor": "caller",
            "action": "read",
            "target": "prod/api",
            "authenticated": True,
            "tier": "admin",
            "risk_score": 0,
        },
    )
    assert old_shape.status_code == 422

    denied = client.post(
        "/v1/evaluate",
        json={"action": "read", "resource": "prod/api"},
    )
    assert denied.status_code == 200, denied.text
    assert denied.json()["decision"] == "DENY"
    assert denied.json()["authorization"] == "NOT_GRANTED"
    assert client.get("/v1/verdicts").json()["count"] == 0
    assert client.get("/v1/verdicts").json()["scope"] == "UNAUTHENTICATED_NO_HISTORY"

    other = TestClient(
        module.app,
        headers={"X-SZL-Session": "compat-sentra-other-0123456789012"},
    )
    assert other.get("/v1/verdicts").json()["count"] == 0


def test_compat_lyte_zero_variance_is_unknown_even_when_recent_mean_changes():
    module = load_service("compat_lyte_app", "services/lyte/app.py")
    row = module.stats([5.0] * 15 + [9.0] * 15)
    assert row["drift"] == "UNKNOWN"
    assert row["drift_state"] == "NOT_RUN"
    assert row["drift_z"] is None
    assert row["unavailable_reason"] == "ZERO_BASELINE_DEVIATION"
