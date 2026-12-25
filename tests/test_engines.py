"""Engine tests for the canonical vertical runtime.

These tests exercise the combined deployment app and preserve the legacy
``/vessels`` compatibility route while asserting that Killinchu is the only
canonical defense-and-maritime vertical.
"""
import hashlib
import json
import os
import sys
import tempfile
from collections import defaultdict, deque
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

DEPLOY = Path(__file__).resolve().parents[1] / "deploy"
sys.path.insert(0, str(DEPLOY))

_STATE = tempfile.TemporaryDirectory()
os.environ.setdefault("SENTRA_SIGNING_KEY", "pytest-key-not-used-in-production")
os.environ.setdefault("SZL_SOURCE_REVISION", "2" * 40)
os.environ.setdefault("SZL_STATE_PATH", str(Path(_STATE.name) / "state.sqlite3"))

from fastapi.testclient import TestClient  # noqa: E402

import app as vertical  # noqa: E402

client = TestClient(
    vertical.app,
    headers={"X-SZL-Session": "pytest-session-token-0123456789012345"},
)

from szl_verticals.core import Principal, principal_scope  # noqa: E402
import szl_verticals.sentra as sentra_module  # noqa: E402
from szl_verticals.sentra import SENTRA_POLICY_REVISION  # noqa: E402


@contextmanager
def authenticated_principal():
    principal = Principal(
        subject="ops",
        tenant="tenant-a",
        tier="operator",
        policy_revision=SENTRA_POLICY_REVISION,
        authentication_revision="auth@1",
        resource_prefixes=("prod", "db"),
        session_scope_sha256=hashlib.sha256(
            b"pytest-session-token-0123456789012345"
        ).hexdigest(),
    )
    vertical.app.dependency_overrides[principal_scope] = lambda: principal
    try:
        yield principal
    finally:
        vertical.app.dependency_overrides.pop(principal_scope, None)


def evidence_snapshot():
    return SimpleNamespace(
        state="COMPLETE",
        records_json=json.dumps([{"payload_sha256": "a" * 64}]),
        blockers=(),
        fresh_at=lambda _now: True,
    )


def test_root_healthz():
    response = client.get("/healthz")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert set(body["engines"]) == {
        "sentra",
        "lyte",
        "killinchu",
        "finance",
        "terra",
        "counsel",
    }
    assert "vessels" not in body["engines"]
    assert body["compatibility_routes"]["/vessels"]["canonical"] == "/killinchu"
    assert body["ok"] is True
    assert body["truth_label"] == "MEASURED"


def test_root_healthz_source_unavailable_is_not_measured():
    observation = {
        "state": "MISMATCH",
        "revision": "a" * 40,
        "bindings_agree": False,
        "evidence_sources": ["env"],
        "invalid_sources": [],
    }
    with patch("szl_verticals.core._revision_observation", return_value=observation):
        response = client.get("/healthz")
    body = response.json()
    assert response.status_code == 200
    assert body["ok"] is False
    assert body["status"] == "source-unavailable"
    assert body["truth_label"] == "UNAVAILABLE"
    assert body["truth_label"] != "MEASURED"


def test_sentra_allow_requires_server_principal_policy_and_scoped_evidence():
    with authenticated_principal(), patch(
        "szl_verticals.sentra.resolve_evidence", return_value=evidence_snapshot()
    ):
        response = client.post(
            "/sentra/v1/evaluate",
            json={
                "action": "read",
                "resource": "prod/api",
                "evidence_sha256": ["a" * 64],
            },
        )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["decision"] == "ALLOW_READ_REVIEW"
    assert body["decision_scope"] == "READ_ONLY_REVIEW_ONLY"
    assert body["authorization"] == "NOT_GRANTED"
    assert body["failed_gates"] == []
    assert body["actor"] == "ops"
    assert body["tenant_id_sha256"] != "tenant-a"
    assert body["risk_score"] == 0.1
    assert body["evidence"]["ledger_verified"] is True
    assert body["evidence"]["independent_verification"] == "NOT_RUN"
    assert body["execution_state"] == "NOT_EXECUTED"
    assert body["truth_label"] == "MEASURED"
    assert len(body["signature"]) == 64


def test_sentra_deny_by_default():
    response = client.post(
        "/sentra/v1/evaluate",
        json={"action": "delete", "resource": "prod:ledger"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["decision"] == "DENY"
    assert body["actor"] == "UNAUTHENTICATED"
    assert body["risk_score"] is None
    assert "g8_read_only_unattended" in body["failed_gates"]
    assert len(body["failed_gates"]) >= 4


def test_sentra_rejects_caller_identity_assertions():
    response = client.post(
        "/sentra/v1/evaluate",
        json={
            "actor": "ops",
            "action": "read",
            "resource": "prod/api",
            "authenticated": True,
            "tier": "admin",
            "risk_score": 0.0,
            "evidence": ["ticket-1"],
        },
    )
    assert response.status_code == 422


def test_sentra_verdicts_recorded_in_principal_scope():
    with authenticated_principal(), patch(
        "szl_verticals.sentra.resolve_evidence", return_value=evidence_snapshot()
    ):
        posted = client.post(
            "/sentra/v1/evaluate",
            json={
                "action": "read",
                "resource": "db:table",
                "evidence_sha256": ["a" * 64],
            },
        )
        assert posted.status_code == 200
        response = client.get("/sentra/v1/verdicts")
    assert response.status_code == 200
    assert response.json()["count"] >= 1
    assert response.json()["scope"] == "PRINCIPAL_BOUND"
    assert all(item["actor"] == "ops" for item in response.json()["verdicts"])


def test_sentra_denies_out_of_scope_resources_and_unattended_writes():
    with authenticated_principal(), patch(
        "szl_verticals.sentra.resolve_evidence", return_value=evidence_snapshot()
    ):
        for resource in (
            "other/secret",
            "prod/../secret",
            "prod/%2e%2e/secret",
            "prod/%252e%252e/secret",
            "prod:%2e%2e:secret",
            "prod\\secret",
        ):
            outside = client.post(
                "/sentra/v1/evaluate",
                json={
                    "action": "read",
                    "resource": resource,
                    "evidence_sha256": ["a" * 64],
                },
            )
            assert outside.json()["decision"] == "DENY", resource
            assert "g3_resource_scoped" in outside.json()["failed_gates"], resource
        write = client.post(
            "/sentra/v1/evaluate",
            json={
                "action": "deploy",
                "resource": "prod/api",
                "evidence_sha256": ["a" * 64],
            },
        )
    assert write.json()["decision"] == "DENY"
    assert "g8_read_only_unattended" in write.json()["failed_gates"]


def test_sentra_rejects_principal_with_unbound_session():
    other = TestClient(
        vertical.app,
        headers={"X-SZL-Session": "another-session-token-0123456789012345"},
    )
    with authenticated_principal(), patch(
        "szl_verticals.sentra.resolve_evidence", return_value=evidence_snapshot()
    ):
        response = other.post(
            "/sentra/v1/evaluate",
            json={
                "action": "read",
                "resource": "prod/api",
                "evidence_sha256": ["a" * 64],
            },
        )
        history = other.get("/sentra/v1/verdicts")
    assert response.status_code == 200
    assert response.json()["decision"] == "DENY"
    assert response.json()["session_binding_verified"] is False
    assert history.status_code == 200
    assert history.json()["count"] == 0
    assert history.json()["scope"] == "UNAUTHENTICATED_NO_HISTORY"


def test_rate_limit_is_not_reset_by_caller_session():
    principal = Principal(
        subject="rate-user",
        tenant="rate-tenant",
        tier="operator",
        policy_revision=SENTRA_POLICY_REVISION,
        authentication_revision="auth@1",
        resource_prefixes=("prod",),
    )
    vertical = "rate-contract-test"
    assert sentra_module._rate_ok(vertical, principal, limit=2)
    assert sentra_module._rate_ok(vertical, principal, limit=2)
    assert not sentra_module._rate_ok(vertical, principal, limit=2)
    assert sentra_module._rate_ok("anonymous-rate-contract-test", None, limit=1)
    assert not sentra_module._rate_ok("anonymous-rate-contract-test", None, limit=1)


def test_state_scope_registry_is_bounded(monkeypatch):
    monkeypatch.setattr(sentra_module, "MAX_STATE_SCOPES", 2)
    registry = defaultdict(list)
    order = deque()
    for index in range(5):
        key = ("scope-test", index)
        sentra_module._register_scope(registry, order, key)
        registry[key].append(index)
    assert len(registry) == 2
    assert len(order) == 2


def test_sentra_rejects_duplicate_evidence_references():
    response = client.post(
        "/sentra/v1/evaluate",
        json={
            "action": "read",
            "resource": "prod/api",
            "evidence_sha256": ["a" * 64, "a" * 64],
        },
    )
    assert response.status_code == 422


def test_killinchu_defense_route_threads_principal_and_vertical():
    response = client.post(
        "/killinchu/v1/defense/evaluate",
        json={"action": "read", "resource": "prod/api"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["decision"] == "DENY"
    assert response.json()["vertical"] == "killinchu"

    with authenticated_principal(), patch(
        "szl_verticals.sentra.resolve_evidence", return_value=evidence_snapshot()
    ) as resolver:
        allowed = client.post(
            "/killinchu/v1/defense/evaluate",
            json={
                "action": "read",
                "resource": "prod/api",
                "evidence_sha256": ["a" * 64],
            },
        )
    assert allowed.status_code == 200
    assert allowed.json()["decision"] == "ALLOW_READ_REVIEW"
    assert allowed.json()["vertical"] == "killinchu"
    assert resolver.call_args.kwargs["vertical"] == "killinchu"


def test_lyte_summary_and_unknown_stream():
    for index in range(25):
        client.post("/lyte/v1/metrics", json={"stream": "s1", "value": float(index)})
    response = client.get("/lyte/v1/summary", params={"stream": "s1"})
    assert response.status_code == 200
    body = response.json()
    assert body["n"] == 25
    assert body["min"] == 0.0 and body["max"] == 24.0
    assert client.get("/lyte/v1/summary", params={"stream": "nope"}).status_code == 404


def test_lyte_zero_baseline_deviation_is_unknown_not_a_drift_claim():
    for _ in range(20):
        client.post(
            "/lyte/v1/metrics",
            json={"stream": "constant-zero-variance", "value": 7.0},
        )
    response = client.get(
        "/lyte/v1/drift", params={"stream": "constant-zero-variance"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["baseline_stdev"] == 0.0
    assert body["z_shift"] is None
    assert body["drift_detected"] is None
    assert body["drift_state"] == "UNKNOWN"
    assert body["analysis_state"] == "NOT_RUN"
    assert body["unavailable_reason"] == "ZERO_BASELINE_DEVIATION"
    assert body["truth_label"] == "UNAVAILABLE"


def test_killinchu_maritime_dark_gap_and_speed_anomaly():
    base = 1_700_000_000.0
    client.post(
        "/killinchu/v1/maritime/positions",
        json={"imo": "IMO-1", "lat": 40.0, "lon": -70.0, "sog": 5.0, "ts": base},
    )
    client.post(
        "/killinchu/v1/maritime/positions",
        json={"imo": "IMO-1", "lat": 41.0, "lon": -70.0, "sog": 5.0, "ts": base + 7200},
    )
    response = client.get(
        "/killinchu/v1/maritime/vessel/risk",
        params={"imo": "IMO-1"},
    )
    body = response.json()
    assert body["dark_gaps"] == 1
    assert body["max_implied_speed_kn"] > 28.0
    assert body["truth_label"] == "MODELED"
    assert body["vertical"] == "killinchu"
    assert any(flag.startswith("dark_activity") for flag in body["flags"])
    assert client.get(
        "/killinchu/v1/maritime/vessel/risk",
        params={"imo": "IMO-X"},
    ).status_code == 404

    legacy = client.get("/vessels/healthz").json()
    assert legacy["consolidated"] is True
    assert legacy["public_surface"] == "SZLHOLDINGS/killinchu"


def test_finance_needs_three_points():
    client.post("/finance/v1/observations", json={"symbol": "TST", "price": 10.0})
    client.post("/finance/v1/observations", json={"symbol": "TST", "price": 10.5})
    response = client.get("/finance/v1/symbol/brief", params={"symbol": "TST"})
    assert response.status_code == 400
    client.post("/finance/v1/observations", json={"symbol": "TST", "price": 11.0})
    response = client.get("/finance/v1/symbol/brief", params={"symbol": "TST"})
    assert response.status_code == 200
    body = response.json()
    assert body["n"] == 3
    assert body["truth_label"] == "MODELED"
    assert body["signal"] in {"LONG", "SHORT", "FLAT"}


def test_terra_market_analysis():
    client.post(
        "/terra/v1/listings",
        json={
            "market": "NYC",
            "price": 1_000_000,
            "sqft": 1000,
            "noi_annual": 50000,
        },
    )
    client.post(
        "/terra/v1/listings",
        json={"market": "NYC", "price": 2_000_000, "sqft": 1000},
    )
    response = client.get("/terra/v1/market/analysis", params={"market": "NYC"})
    assert response.status_code == 200
    body = response.json()
    assert body["n"] == 2
    assert body["psf_median"] == 1500.0
    assert body["cap_rate_median"] == 0.05
    assert client.get("/terra/v1/market/analysis", params={"market": "ATL"}).status_code == 404


def test_counsel_chain_and_docket():
    response = client.post(
        "/counsel/v1/matters",
        json={
            "title": "Contract dispute",
            "client": "ACME",
            "exposure_usd": 500000,
        },
    )
    assert response.status_code == 200
    matter_id = response.json()["id"]
    assert response.json()["receipt"]["truth_label"] == "MEASURED"

    client.post(
        f"/counsel/v1/matters/{matter_id}/obligations",
        json={
            "clause": "5.2",
            "obligation": "Deliver audit by Q4",
            "severity": "critical",
        },
    )
    client.post(
        f"/counsel/v1/matters/{matter_id}/obligations",
        json={
            "clause": "9.1",
            "obligation": "Renew insurance",
            "severity": "low",
        },
    )

    matter = client.get(f"/counsel/v1/matters/{matter_id}").json()
    assert matter["obligations_by_severity"][0]["severity"] == "critical"

    docket = client.get("/counsel/v1/docket").json()
    assert docket["matters"] >= 1
    assert docket["docket"][0]["high_severity"] >= 1
    assert docket["truth_label"] == "MODELED"


def test_operational_contract_for_every_vertical():
    for engine in vertical.ENGINES:
        anatomy = client.get(f"/api/verticals/{engine}/anatomy").json()
        formulas = client.get(f"/api/verticals/{engine}/formulas").json()
        connectors = client.get(f"/api/verticals/{engine}/connectors").json()
        assert len(anatomy["organs"]) == 9
        assert formulas["count"] > 0
        assert connectors["count"] > 0
        assert connectors["caller_supplied_urls_allowed"] is False
