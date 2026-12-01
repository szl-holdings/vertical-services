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
