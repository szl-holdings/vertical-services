"""The canonical live witness accepts only the distinct bounded protocol claim."""
import asyncio
import copy
import json
import sys
from pathlib import Path

import httpx
import pytest

from test_public_governed_integration import governed_runtime, install_provider, request
from test_intelligence_evidence_admission import runtime
from test_evidence_resolution import SCOPE, ledger
from tools.probe_public_governed_khipu import sha, verify_invocation


@pytest.fixture
def observed(governed_runtime, monkeypatch):
    r = governed_runtime
    plan = r.build_intelligence_plan("lyte", request(r), SCOPE)
    install_provider(r, monkeypatch)
    result = asyncio.run(r.vertical_intelligence_invoke("lyte", request(r), SCOPE))
    return result, plan


def test_live_witness_verifies_actual_application_receipts(observed):
    verify_invocation(*observed)


@pytest.mark.parametrize("key,value", [
    ("authenticity_established", True), ("quality_evidence", "VERIFIED"),
    ("semantic_entailment", "VERIFIED"), ("training_admission", "ADMITTED"),
    ("local_evidence_forwarded", True), ("output_complete", False),
    ("nemo_envelope_hashes_independently_recomputed", True),
])
def test_live_witness_rejects_overclaim_even_with_rehashed_application_receipt(observed, key, value):
    result, plan = copy.deepcopy(observed)
    result["provider_verification"][key] = value
    basis = {key: value for key, value in result.items() if key not in (
        "output", "receipt", "raw_context_returned", "raw_context_stored", "truth_label")}
    result["receipt"]["basis_sha256"] = sha(basis)
    with pytest.raises(RuntimeError):
        verify_invocation(result, plan)


def test_canonical_publish_uses_new_protocol_witness_and_keeps_historical_script():
    root = Path(__file__).resolve().parents[1]
    workflow = (root / ".github/workflows/hf-space.yml").read_text()
    assert "tools/probe_public_governed_khipu.py" in workflow
    assert "tools/probe_public_khipu.py" not in workflow
    assert "market brief" not in workflow
    assert (root / "tools/probe_public_khipu.py").is_file()


@pytest.mark.parametrize("path,status,body,recorded", [
    ("/api/verticals/lyte/intelligence/invoke", 502, b'{"detail":"model provider returned HTTP 429"}', True),
    ("/api/verticals/lyte/intelligence/plan", 502, b'{"detail":"model provider returned HTTP 429"}', False),
    ("/api/verticals/lyte/intelligence/invoke", 429, b'{"detail":"model provider returned HTTP 429"}', False),
    ("/api/verticals/lyte/intelligence/invoke", 502, b'{"detail":"model provider returned HTTP 503"}', False),
    ("/api/verticals/lyte/intelligence/invoke", 502, b"<html>unclassified failure</html>", False),
    ("/api/verticals/lyte/intelligence/invoke", 502,
     b'{"detail":"model provider returned HTTP 429","private":"do-not-log"}', False),
    ("/api/verticals/lyte/intelligence/invoke", 502, b" " * 1024 + b"{}", False),
])
def test_withheld_witness_records_only_the_public_rate_limit(monkeypatch, tmp_path, path, status, body, recorded):
    from tools import probe_public_governed_khipu as probe

    output = tmp_path / "receipt.json"
    monkeypatch.setattr(sys, "argv", ["probe", "--expected-revision", "a" * 40, "--output", str(output)])
    calls = []

    def unavailable(client, report):
        calls.append(path)
        request = client.build_request("POST", path)
        httpx.Response(status, content=body, request=request).raise_for_status()

    monkeypatch.setattr(probe, "observe", unavailable)
    assert probe.main() == 1
    receipt = json.loads(output.read_bytes())
    assert calls == [path]
    assert receipt["state"] == "WITHHELD_OR_UNAVAILABLE"
    assert receipt["http_status"] == status and receipt["path"] == path
    assert receipt.get("provider_http_status") == (429 if recorded else None)
    assert "do-not-log" not in output.read_text() and "unclassified failure" not in output.read_text()


@pytest.mark.parametrize("outcomes,expected_sleeps,exit_code", [
    (["busy", "ok"], [45], 0),
    (["busy", "busy", "busy"], [45, 45], 1),
    (["busy", "invalid"], [45], 1),
    (["other"], [], 1),
    (["timeout"], [], 1),
    (["invalid"], [], 1),
    (["ok"], [], 0),
])
def test_release_capacity_retry_is_bounded_and_isolated(
    monkeypatch, tmp_path, outcomes, expected_sleeps, exit_code
):
    from tools import probe_public_governed_khipu as probe

    tokens, sleeps = [], []
    output = tmp_path / "receipt.json"
    monkeypatch.setattr(sys, "argv", ["probe", "--retry-busy", "--expected-revision",
                                     "a" * 40, "--output", str(output)])
    monkeypatch.setattr(probe.time, "sleep", sleeps.append)

    def attempt(client, report):
        assert "plan" not in report
        assert "error_class" not in report
        result = outcomes[len(tokens)]
        tokens.append(client.headers["X-SZL-Session"])
        report["plan"] = {"attempt": len(tokens)}
        if result == "ok":
            report["state"] = "VERIFIED_LIVE_PROTOCOL_ONLY"
            return
        if result == "invalid":
            raise RuntimeError("receipt mismatch")
        if result == "timeout":
            raise httpx.ReadTimeout("uncertain dispatch")
        path = "/api/verticals/lyte/intelligence/invoke"
        request = client.build_request("POST", path)
        code = 429 if result == "busy" else 503
        httpx.Response(502, json={"detail": f"model provider returned HTTP {code}"},
                       request=request).raise_for_status()

    monkeypatch.setattr(probe, "observe", attempt)
    assert probe.main() == exit_code
    raw = output.read_text()
    receipt = json.loads(raw)
    assert len(tokens) == len(set(tokens)) == len(outcomes)
    assert not any(token in raw for token in tokens)
    assert sleeps == expected_sleeps
    assert receipt["plan"]["attempt"] == len(outcomes)
    assert [r["wait_seconds"] for r in receipt.get("capacity_retries", [])] == expected_sleeps
    assert all(r["provider_http_status"] == 429 for r in receipt.get("capacity_retries", []))
    assert ("provider_http_status" in receipt) == (outcomes[-1] == "busy")
    assert (receipt["state"] == "VERIFIED_LIVE_PROTOCOL_ONLY") == (exit_code == 0)
