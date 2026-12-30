#!/usr/bin/env python3
"""Witness the distinct fixed-question governed protocol through Lyte.

This does not witness a finance echo, model quality, semantic grounding, private
memory access, or dataset training admission. Session tokens are never recorded.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import secrets
import time
from pathlib import Path

import httpx

INPUT_SCOPE = "FIXED_GOVERNANCE_QUERY_PROVIDER_PUBLIC_CORPUS_ONLY"
MODEL_REVISION = "67d60ec577730747055491640cfb91fc4a4b5d25"
SOURCE_REVISION = "d6ea55bd995a29e6fd0d68e03f8ddbb2cf17231e"
RETRY_WAIT_SECONDS = 45


def sha(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                    ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def verify_invocation(result, plan):
    """Check application receipts and explicit limits of the provider witness."""
    basis = {key: value for key, value in result.items() if key not in (
        "output", "receipt", "raw_context_returned", "raw_context_stored", "truth_label")}
    plan_basis = {key: value for key, value in plan.items() if key not in ("receipt", "truth_label")}
    verified = result["provider_verification"]
    if (plan["receipt"]["basis_sha256"] != sha(plan_basis)
            or plan["decision"] != "READY_FOR_INFERENCE"
            or plan["inference_input_scope"] != INPUT_SCOPE
            or plan["local_evidence_forwarded"] is not False
            or plan["selected_model"]["alias"] != "khipu-governed-public"
            or result["output_sha256"] != hashlib.sha256(result["output"].encode()).hexdigest()
            or result["receipt"]["basis_sha256"] != sha(basis)
            or result["plan_receipt_sha256"] != plan["receipt"]["basis_sha256"]
            or result["inference_input_sha256"] != plan["inference_input_sha256"]
            or result["model_repo_id"] != "SZLHOLDINGS/SZL-Khipu-1.5B-GGUF"
            or result["model_revision"] != MODEL_REVISION
            or result["protocol"] != "szl-public-governed-v3"
            or result["truth_label"] != "MODELED"
            or result["inference_input_scope"] != INPUT_SCOPE
            or result["local_evidence_forwarded"] is not False
            or result["effectors_enabled"] is not False or result["can_execute"] is not False
            or result["human_approval_required"] is not True
            or verified["state"] != "UNSIGNED_CONTRACT_CONSISTENT"
            or verified["provider_state"] != "PROPOSAL"
            or verified["source_revision"] != SOURCE_REVISION
            or verified["provider_identity"]["source_revision"] != SOURCE_REVISION
            or verified["provider_identity"]["source_claim_matches_pin"] is not True
            or verified["model_identity_consistent_with_pins"] is not True
            or verified["hash_consistency_verified"] is not True
            or verified["request_hash_verified"] is not True or verified["output_hash_verified"] is not True
            or verified["nemo_text_input_hash_verified"] is not True
            or verified["output_complete"] is not True or verified["finish_reason"] != "stop"
            or verified["signature_status"] != "UNSIGNED_LOCAL"
            or verified["authenticity_established"] is not False
            or verified["runtime_binary_attested"] is not False
            or verified["local_evidence_forwarded"] is not False
            or verified["quality_evidence"] != "UNAVAILABLE"
            or verified["semantic_entailment"] != "UNAVAILABLE"
            or verified["training_admission"] != "NOT_ADMITTED"
            or verified["authority_state"] != "NO_ACTION_AUTHORITY" or verified["executed"] is not False
            or verified["nemo_envelope_hashes_independently_recomputed"] is not False
            or verified["provider_corpus_hashes_independently_recomputed"] is not False):
        raise RuntimeError("governed invocation receipt consistency failed")


def observe(client, report):
    identity = client.get("/api/build-info")
    identity.raise_for_status()
    if identity.json()["build"]["revision"] != report["source_revision"]:
        raise RuntimeError("source revision mismatch")
    refs = []
    receipts = []
    for connector, parameters in (("hf-datasets", {}),
                                  ("github-actions", {"repository": "vertical-services", "limit": 5})):
        response = client.post(f"/api/verticals/lyte/connectors/{connector}/fetch",
                               json={"parameters": parameters, "force_refresh": True})
        response.raise_for_status()
        receipt = response.json()["receipt"]
        if receipt["state"] != "OBSERVED":
            raise RuntimeError("session source observation unavailable")
        refs.append(receipt["payload_sha256"])
        receipts.append(receipt)
    report["session_gate_observations"] = receipts
    request = {"task": "governed-evidence-review", "objective": "Review the fixed public governance proposal.",
               "context": "", "axes": {"evidence": .9, "freshness": .9, "reversibility": .9},
               "evidence_sha256": refs, "preferred_model": "khipu-governed-public",
               "public_demo_consent": True}
    planned = client.post("/api/verticals/lyte/intelligence/plan", json=request)
    planned.raise_for_status()
    plan = planned.json()
    report["plan"] = plan
    if plan["decision"] != "READY_FOR_INFERENCE":
        raise RuntimeError("governed invocation plan withheld")
    invoked = client.post("/api/verticals/lyte/intelligence/invoke",
                          json={**request, "max_new_tokens": 32, "temperature": 0})
    invoked.raise_for_status()
    result = invoked.json()
    verify_invocation(result, plan)
    report["invocation"] = result
    denied = client.post("/api/verticals/lyte/intelligence/plan", json=request,
                         headers={"X-SZL-Session": secrets.token_urlsafe(32)})
    denied.raise_for_status()
    if denied.json()["decision"] != "ABSTAIN":
        raise RuntimeError("cross-session evidence isolation failed")
    report["cross_session_evidence_rejected"] = True
    report["state"] = "VERIFIED_LIVE_PROTOCOL_ONLY"


def reports_provider_rate_limit(exc: httpx.HTTPStatusError) -> bool:
    """Recognize the public wrapper's exact mapping without retaining provider text."""
    if (exc.request.method != "POST"
            or exc.request.url.path != "/api/verticals/lyte/intelligence/invoke"
            or exc.response.status_code != 502 or len(exc.response.content) > 1024):
        return False
    try:
        return exc.response.json() == {"detail": "model provider returned HTTP 429"}
    except (ValueError, RecursionError):
        return False


def witness_once(args):
    report = {"schema": "szl.public-governed-khipu-live-probe/v1", "observed_at": time.time(),
              "source_revision": args.expected_revision, "state": "WITHHELD_OR_UNAVAILABLE",
              "session_token_recorded": False, "effectors_enabled": False,
              "inference_input_scope": INPUT_SCOPE, "local_evidence_forwarded": False,
              "quality_evidence": "UNAVAILABLE", "semantic_entailment": "UNAVAILABLE",
              "training_admission": "NOT_ADMITTED", "authenticity_established": False}
    try:
        with httpx.Client(base_url=args.base_url.rstrip("/"), timeout=90,
                          follow_redirects=False, trust_env=False,
                          headers={"X-SZL-Session": secrets.token_urlsafe(32)}) as client:
            observe(client, report)
    except (httpx.HTTPError, KeyError, TypeError, ValueError, RuntimeError) as exc:
        report["error_class"] = type(exc).__name__
        if isinstance(exc, httpx.HTTPStatusError):
            report["http_status"] = exc.response.status_code
            report["path"] = exc.request.url.path
            if reports_provider_rate_limit(exc):
                report["provider_http_status"] = 429
            metadata = provider_failure_metadata(exc)
            if metadata:
                report["provider_failure"] = metadata
        elif isinstance(exc, RuntimeError):
            report["error"] = str(exc)
    return report


def _retry_after_metadata(headers: httpx.Headers) -> dict[str, object]:
    """Distinguish absence from an unusable delay without retaining raw text."""
    values = headers.get_list("retry-after")
    if "x-szl-provider-retry-after-state" in headers:
        # An unknown, duplicate or conflicting state also forbids the fallback.
        return {"retry_after_unusable": True}
    if not values:
        return {}
    retry = values[0].strip(" \t")
    if (len(values) == 1 and re.fullmatch(r"[0-9]{1,4}", retry)
            and int(retry) <= 3600):
        return {"retry_after_seconds": int(retry)}
    return {"retry_after_unusable": True}


def provider_failure_metadata(exc: httpx.HTTPStatusError) -> dict[str, object]:
    """Keep only the caller's bounded stage metadata, never provider content."""
    if (exc.request.method != "POST"
            or exc.request.url.path != "/api/verticals/lyte/intelligence/invoke"
            or exc.response.status_code != 502):
        return {}
    headers = exc.response.headers
    stage = headers.get("x-szl-provider-stage")
    known_stage = stage in {"contract", "governed_health", "inference"}
    retry_metadata = _retry_after_metadata(headers)
    if not known_stage and not retry_metadata:
        return {}
    result: dict[str, object] = {
        "metadata_scope": "CALLER_REPORTED_UPSTREAM_RESPONSE",
        "origin_authenticity_established": False,
        **retry_metadata,
    }
    if known_stage:
        result["stage"] = stage
    status = headers.get("x-szl-provider-http-status", "")
    if re.fullmatch(r"[1-5][0-9]{2}", status):
        result["http_status"] = int(status)
    request_id_sha256 = headers.get("x-szl-provider-request-id-sha256", "")
    if re.fullmatch(r"[0-9a-f]{64}", request_id_sha256):
        result["request_id_sha256"] = request_id_sha256
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="https://szlholdings-vertical-services.hf.space")
    parser.add_argument("--expected-revision", required=True)
    parser.add_argument("--output", default="artifacts/public-governed-khipu-probe.json")
    parser.add_argument("--retry-busy", action="store_true",
                        help="Retry explicit provider HTTP 429, twice at most, within the wait budget")
    args = parser.parse_args()
    # Only the release workflow opts in. Rebuild the session, observations and
    # plan on retry; a 429 alone does not establish its upstream request stage.
    report = witness_once(args)
    retries = []
    while (args.retry_busy and len(retries) < 2
           and report.get("provider_http_status") == 429):
        failure = report.get("provider_failure", {})
        if failure.get("retry_after_unusable"):
            report["provider_retry_stop_reason"] = "RETRY_AFTER_UNUSABLE"
            break
        requested_wait = failure.get("retry_after_seconds")
        if requested_wait is not None and requested_wait > RETRY_WAIT_SECONDS:
            report["provider_retry_stop_reason"] = "RETRY_AFTER_EXCEEDS_WAIT_BUDGET"
            break
        retry = {"http_status": report["http_status"], "provider_http_status": 429,
                 "observed_at": time.time(), "wait_seconds": RETRY_WAIT_SECONDS}
        if "provider_failure" in report:
            retry["provider_failure"] = report["provider_failure"]
        retries.append(retry)
        time.sleep(RETRY_WAIT_SECONDS)
        report = witness_once(args)
    if retries:
        report["capacity_retries"] = retries
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"state": report["state"], "output": str(output)}))
    return 0 if report["state"] == "VERIFIED_LIVE_PROTOCOL_ONLY" else 1


if __name__ == "__main__":
    raise SystemExit(main())
