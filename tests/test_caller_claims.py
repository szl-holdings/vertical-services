"""Caller claims are not evidence for Terra, Lyte or Finance.

With no server-side verifier the public routes must not turn request fields into
BOUND coverage, an OBSERVED profile or an ALLOW_READ decision.
"""
from datetime import datetime, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from deploy.szl_verticals import frontier_contracts as fc

NOW = datetime(2026, 10, 27, 12, 0, tzinfo=timezone.utc)
AT = "2026-10-27T11:59:00Z"

TERRA = ("/terra/v1/coverage/evaluate", fc.coverage_verifier, {
    "source_id": "invented", "jurisdiction": "Atlantis", "observed_at": AT,
    "freshness_seconds": 3600, "record_count": 1, "expected_scope": "every tax lot",
})
LYTE = ("/lyte/v1/profiling/evidence", fc.profiling_verifier, {
    "worker_id": "w", "deployed_revision": "invented", "captured_at": AT,
    "duration_seconds": 1, "traffic_observed": True, "source_map_state": "AVAILABLE",
    "cpu_profile_sha256": "0" * 64, "heap_profile_sha256": "0" * 64,
})
FINANCE = ("/finance/v1/adapter/authorize", fc.finance_approval_verifier, {
    "actor_id": "nobody", "tenant_id": "another-tenant", "scopes": ["read:balances"],
    "field_scopes": ["balance"], "query": "select balance", "source_revision": "finance@1",
    "observed_at": AT, "freshness_seconds": 3600, "approval_id": "invented",
})
# route, state field, unverified state, verified state
CASES = {
    "terra": (TERRA, "coverage_state", "UNVERIFIED", "BOUND"),
    "lyte": (LYTE, "evidence_state", "UNVERIFIED", "OBSERVED"),
    "finance": (FINANCE, "decision", "REVIEW_REQUIRED", "ALLOW_READ"),
}


def post(route, verifier=None, **over):
    path, dependency, body = route
    app = FastAPI()
    app.include_router(fc.frontier_contracts)
    app.dependency_overrides[fc.contract_clock] = lambda: NOW
    if verifier is not None:
        app.dependency_overrides[dependency] = lambda: verifier
    response = TestClient(app).post(path, json={**body, **over})
    assert response.status_code == 200, response.text
    return response.json()


def broken(claim):
    raise RuntimeError("verifier unavailable")


@pytest.mark.parametrize("name", sorted(CASES))
def test_default_route_only_reports_a_caller_claim(name):
    route, field, unverified, _ = CASES[name]
    result = post(route)
    assert result[field] == unverified
    assert result["truth_label"] == "REPORTED"


@pytest.mark.parametrize("name", sorted(CASES))
@pytest.mark.parametrize("verifier", [broken, lambda c: False, lambda c: None, lambda c: "yes", lambda c: 1])
def test_only_an_exact_true_verifies(name, verifier):
    route, field, unverified, _ = CASES[name]
    assert post(route, verifier)[field] == unverified


@pytest.mark.parametrize("name", sorted(CASES))
def test_verifier_sees_the_claim_and_can_accept_it(name):
    route, field, _, verified = CASES[name]
    seen = []

    def accept(claim):
        seen.append(claim)
        return True

    result = post(route, accept)
    assert result[field] == verified
    assert result["truth_label"] == "MEASURED"
    [claim] = seen
    body = {k: v for k, v in route[2].items() if k in claim and k not in ("observed_at", "captured_at")}
    assert {k: claim[k] for k in body} == body
    assert len(body) >= 4


@pytest.mark.parametrize("over", [
    {"scopes": ["read:*"]},
    {"scopes": ["read:balances", "read:accounts*"]},
    {"scopes": ["read:"]},
    {"scopes": ["read: "]},
    {"scopes": ["read:%"]},
    {"scopes": ["read:\uff0a"]},
    {"scopes": ["read:\u200b"]},
    {"scopes": ["read:a,write:b"]},
    {"field_scopes": ["*"]},
    {"field_scopes": []},
    {"field_scopes": [" "]},
    {"field_scopes": ["?"]},
])
def test_finance_denies_wildcards_even_with_an_accepting_verifier(over):
    assert post(FINANCE, lambda c: True, **over)["decision"] == "DENY_SCOPE"


# Fields that gate the result before a verifier is asked: not evidence to verify.
GATES = {"state", "conflict_count", "write_requested"}


@pytest.mark.parametrize("name", sorted(CASES))
def test_every_request_field_reaches_the_verifier(name):
    path, dependency, body = CASES[name][0]
    seen = []
    post(CASES[name][0], lambda claim: seen.append(claim) or True)
    model = {
        "terra": fc.CoverageRequest, "lyte": fc.ProfilingEvidenceRequest, "finance": fc.FinanceAdapterRequest,
    }[name]
    assert set(seen[0]) == set(model.model_fields) - GATES


@pytest.mark.parametrize("name", sorted(CASES))
@pytest.mark.parametrize("at", ["0001-01-01T00:00:00+23:59", "9999-12-31T23:59:59-23:59"])
def test_out_of_range_timestamp_is_a_client_error(name, at):
    path, _, body = CASES[name][0]
    app = FastAPI()
    app.include_router(fc.frontier_contracts)
    field = "captured_at" if name == "lyte" else "observed_at"
    client = TestClient(app, raise_server_exceptions=False)
    assert client.post(path, json={**body, field: at}).status_code == 422


def test_unverified_profile_is_not_ready_for_analysis():
    result = post(LYTE)
    assert result["ready_for_analysis"] is False
    assert result["scope"] == "REVISION_CLAIMED"


def test_verifier_cannot_rescue_stale_coverage():
    result = post(TERRA, lambda c: True, observed_at="2026-10-27T10:00:00Z")
    assert result["coverage_state"] == result["truth_label"] == "UNAVAILABLE"
