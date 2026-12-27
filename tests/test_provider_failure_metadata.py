"""Error-stage metadata stays bounded and never becomes model authority."""
import asyncio
import hashlib
import json
import sys

import httpx
import pytest
from fastapi import HTTPException

from szl_verticals.provider_response import read_provider_json
from tools import probe_public_governed_khipu as probe


class UnreadErrorBody(httpx.AsyncByteStream):
    async def __aiter__(self):
        raise AssertionError("an upstream refusal body must never be read")
        yield b""


def failure(headers=None, *, diagnostic_stage="contract", status=429):
    response = httpx.Response(status, headers=headers, stream=UnreadErrorBody())
    with pytest.raises(HTTPException) as error:
        asyncio.run(read_provider_json(response, diagnostic_stage=diagnostic_stage))
    return error.value


@pytest.mark.parametrize("raw,expected", [
    ("45", "45"), ("0045", "45"), ("0", "0"), ("3600", "3600"),
    (" 45\t", "45"), ("3601", None), ("99999999999999999999", None),
    ("-1", None), ("1.5", None), ("45, 90", None), ("45\r\nsecret", None),
    ("Wed, 01 Jan 2030 00:00:00 GMT", None), ("not-a-delay", None),
])
def test_retry_after_is_normalized_or_flagged_never_clamped(raw, expected):
    exc = failure({"Retry-After": raw, "Set-Cookie": "PRIVATE_COOKIE"})
    assert exc.status_code == 502
    assert exc.detail == "model provider returned HTTP 429"
    assert exc.headers.get("Retry-After") == expected
    assert exc.headers.get("X-SZL-Provider-Retry-After-State") == (
        "unusable" if expected is None else None)
    assert "Set-Cookie" not in exc.headers
    if expected is None:
        assert raw not in json.dumps(exc.headers)


@pytest.mark.parametrize("value,accepted", [
    ("edge-123_A.b:c", True), ("x" * 128, True), ("x" * 129, False),
    ("", False), ("Bearer PRIVATE_SECRET", False), ("safe\r\nPRIVATE", False),
    ("https://private.example/path", False), ("one,two", False),
])
def test_request_id_is_constrained_and_only_its_digest_leaves(value, accepted):
    exc = failure({"X-Request-Id": value, "Authorization": "PRIVATE_SECRET"})
    digest = exc.headers.get("X-SZL-Provider-Request-Id-SHA256")
    assert digest == (hashlib.sha256(value.encode("ascii")).hexdigest() if accepted else None)
    assert value == "" or value not in json.dumps(exc.headers)
    assert "PRIVATE" not in json.dumps(exc.headers)


def test_duplicate_metadata_headers_are_not_projected():
    exc = failure([("Retry-After", "45"), ("Retry-After", "90"),
                   ("X-Request-Id", "one"), ("X-Request-Id", "two")])
    assert "Retry-After" not in exc.headers
    assert exc.headers["X-SZL-Provider-Retry-After-State"] == "unusable"
    assert "X-SZL-Provider-Request-Id-SHA256" not in exc.headers


def test_other_bindings_keep_existing_error_contract():
    exc = failure({"Retry-After": "45", "X-Request-Id": "edge"}, diagnostic_stage=None)
    assert exc.headers is None
    assert exc.detail == "model provider returned HTTP 429"


def test_unknown_stage_is_rejected_before_reading_or_reflecting():
    response = httpx.Response(429, stream=UnreadErrorBody())
    with pytest.raises(ValueError, match="unsupported provider diagnostic stage"):
        asyncio.run(read_provider_json(response, diagnostic_stage="PRIVATE_STAGE"))


def test_success_does_not_return_error_metadata_or_change_body():
    response = httpx.Response(200, json={"ok": True}, headers={"X-Request-Id": "PRIVATE_ID"})
    assert asyncio.run(read_provider_json(response, diagnostic_stage="inference")) == {"ok": True}


def test_invalid_json_keeps_original_status_and_reports_the_actual_http_stage():
    response = httpx.Response(200, content=b'{"broken":', headers={"Content-Type": "application/json"})
    with pytest.raises(HTTPException) as error:
        asyncio.run(read_provider_json(response, diagnostic_stage="governed_health"))
    assert error.value.status_code == 502
    assert error.value.headers["X-SZL-Provider-Stage"] == "governed_health"
    assert error.value.headers["X-SZL-Provider-HTTP-Status"] == "200"


def make_error(headers, *, method="POST", path="/api/verticals/lyte/intelligence/invoke", status=502):
    request = httpx.Request(method, "https://caller.example" + path)
    response = httpx.Response(status, request=request, headers=headers,
                              content=b'{"detail":"model provider returned HTTP 429"}')
    return httpx.HTTPStatusError("withheld", request=request, response=response)


def test_probe_keeps_only_bounded_caller_metadata():
    digest = hashlib.sha256(b"edge-request").hexdigest()
    result = probe.provider_failure_metadata(make_error({
        "X-SZL-Provider-Stage": "contract", "X-SZL-Provider-HTTP-Status": "429",
        "Retry-After": "45", "X-SZL-Provider-Request-Id-SHA256": digest,
        "X-Request-Id": "PRIVATE_RAW_ID", "Set-Cookie": "PRIVATE_COOKIE",
    }))
    assert result == {"stage": "contract", "http_status": 429, "retry_after_seconds": 45,
                      "request_id_sha256": digest,
                      "metadata_scope": "CALLER_REPORTED_UPSTREAM_RESPONSE",
                      "origin_authenticity_established": False}
    assert "PRIVATE" not in json.dumps(result)


@pytest.mark.parametrize("overrides", [
    {"method": "GET"}, {"path": "/api/verticals/lyte/intelligence/plan"}, {"status": 429},
])
def test_probe_rejects_wrong_request_scope(overrides):
    assert probe.provider_failure_metadata(make_error(
        {"X-SZL-Provider-Stage": "contract"}, **overrides)) == {}


def test_probe_ignores_malformed_and_extra_metadata():
    assert probe.provider_failure_metadata(make_error({
        "X-SZL-Provider-Stage": "PRIVATE_STAGE",
    })) == {}
    result = probe.provider_failure_metadata(make_error({
        "X-SZL-Provider-Stage": "inference", "X-SZL-Provider-HTTP-Status": "999",
        "Retry-After": "3601", "X-SZL-Provider-Request-Id-SHA256": "PRIVATE_ID",
        "Authorization": "PRIVATE_SECRET",
    }))
    assert result == {"stage": "inference", "retry_after_unusable": True,
                      "metadata_scope": "CALLER_REPORTED_UPSTREAM_RESPONSE",
                      "origin_authenticity_established": False}


def test_probe_saves_metadata_and_keeps_one_failed_attempt(monkeypatch, tmp_path):
    output = tmp_path / "receipt.json"
    monkeypatch.setattr(sys, "argv", ["probe", "--expected-revision", "a" * 40,
                                     "--output", str(output)])
    calls = []
    def unavailable(client, report):
        calls.append(True)
        raise make_error({"X-SZL-Provider-Stage": "governed_health",
                          "X-SZL-Provider-HTTP-Status": "429", "Retry-After": "45"})
    monkeypatch.setattr(probe, "observe", unavailable)
    assert probe.main() == 1
    report = json.loads(output.read_text())
    assert calls == [True]
    assert report["state"] == "WITHHELD_OR_UNAVAILABLE"
    assert report["provider_http_status"] == 429
    assert report["provider_failure"]["stage"] == "governed_health"
    assert report["provider_failure"]["retry_after_seconds"] == 45


def test_existing_opt_in_retry_keeps_failure_stage_metadata(monkeypatch, tmp_path):
    output = tmp_path / "receipt.json"
    monkeypatch.setattr(sys, "argv", ["probe", "--expected-revision", "a" * 40,
                                     "--output", str(output), "--retry-busy"])
    calls = []
    waits = []
    def observe(client, report):
        calls.append(True)
        if len(calls) == 1:
            raise make_error({"X-SZL-Provider-Stage": "contract",
                              "X-SZL-Provider-HTTP-Status": "429", "Retry-After": "45"})
        report["state"] = "VERIFIED_LIVE_PROTOCOL_ONLY"
    monkeypatch.setattr(probe, "observe", observe)
    monkeypatch.setattr(probe.time, "sleep", waits.append)
    assert probe.main() == 0
    report = json.loads(output.read_text())
    assert calls == [True, True] and waits == [45]
    assert report["capacity_retries"][0]["provider_failure"]["stage"] == "contract"
    assert report["capacity_retries"][0]["provider_failure"]["retry_after_seconds"] == 45
    assert report["capacity_retries"][0]["provider_http_status"] == 429


@pytest.mark.parametrize("upstream_headers,can_retry,stop_reason", [
    (None, True, None),
    ({"Retry-After": "0"}, True, None),
    ({"Retry-After": "12"}, True, None),
    ({"Retry-After": "45"}, True, None),
    ({"Retry-After": "46"}, False, "RETRY_AFTER_EXCEEDS_WAIT_BUDGET"),
    ({"Retry-After": "3600"}, False, "RETRY_AFTER_EXCEEDS_WAIT_BUDGET"),
    ({"Retry-After": "3601"}, False, "RETRY_AFTER_UNUSABLE"),
    ({"Retry-After": ""}, False, "RETRY_AFTER_UNUSABLE"),
    ({"Retry-After": "Wed, 01 Jan 2030 00:00:00 GMT"}, False, "RETRY_AFTER_UNUSABLE"),
    ({"Retry-After": "PRIVATE_MALFORMED"}, False, "RETRY_AFTER_UNUSABLE"),
    ([("Retry-After", "45"), ("Retry-After", "45")], False, "RETRY_AFTER_UNUSABLE"),
])
def test_release_retry_respects_projected_upstream_delay(
    monkeypatch, tmp_path, upstream_headers, can_retry, stop_reason,
):
    # Exercise the actual upstream projection and release-probe decision together.
    caller_headers = failure(upstream_headers).headers
    output = tmp_path / "receipt.json"
    monkeypatch.setattr(sys, "argv", ["probe", "--retry-busy", "--expected-revision",
                                     "a" * 40, "--output", str(output)])
    calls, waits = [], []
    def observe(client, report):
        calls.append(True)
        if len(calls) == 1:
            raise make_error(caller_headers)
        report["state"] = "VERIFIED_LIVE_PROTOCOL_ONLY"
    monkeypatch.setattr(probe, "observe", observe)
    monkeypatch.setattr(probe.time, "sleep", waits.append)
    assert probe.main() == (0 if can_retry else 1)
    report = json.loads(output.read_text())
    assert len(calls) == (2 if can_retry else 1)
    assert waits == ([45] if can_retry else [])
    assert report.get("provider_retry_stop_reason") == stop_reason
    assert "PRIVATE_MALFORMED" not in output.read_text()
    if not can_retry:
        assert report["state"] == "WITHHELD_OR_UNAVAILABLE"
        assert "capacity_retries" not in report


@pytest.mark.parametrize("headers,expected", [
    ({"Retry-After": "90"}, {"retry_after_seconds": 90}),
    ({"Retry-After": "PRIVATE_BAD_DELAY"}, {"retry_after_unusable": True}),
    ({"X-SZL-Provider-Retry-After-State": "unusable"}, {"retry_after_unusable": True}),
    ({"Retry-After": "0", "X-SZL-Provider-Retry-After-State": "unusable"},
     {"retry_after_unusable": True}),
    ({"X-SZL-Provider-Retry-After-State": "PRIVATE_UNKNOWN_STATE"},
     {"retry_after_unusable": True}),
    ([("Retry-After", "0"), ("Retry-After", "0")], {"retry_after_unusable": True}),
])
def test_retry_delay_does_not_become_missing_when_stage_is_unavailable(headers, expected):
    metadata = probe.provider_failure_metadata(make_error(headers))
    assert metadata == {
        **expected, "metadata_scope": "CALLER_REPORTED_UPSTREAM_RESPONSE",
        "origin_authenticity_established": False,
    }
    assert "PRIVATE" not in json.dumps(metadata)


def test_later_long_delay_stops_before_another_wait_or_attempt(monkeypatch, tmp_path):
    output = tmp_path / "receipt.json"
    monkeypatch.setattr(sys, "argv", ["probe", "--retry-busy", "--expected-revision",
                                     "a" * 40, "--output", str(output)])
    calls, waits = [], []
    def observe(client, report):
        calls.append(True)
        raise make_error(failure({"Retry-After": "45" if len(calls) == 1 else "90"}).headers)
    monkeypatch.setattr(probe, "observe", observe)
    monkeypatch.setattr(probe.time, "sleep", waits.append)
    assert probe.main() == 1
    report = json.loads(output.read_text())
    assert calls == [True, True] and waits == [45]
    assert report["provider_retry_stop_reason"] == "RETRY_AFTER_EXCEEDS_WAIT_BUDGET"
    assert report["provider_failure"]["retry_after_seconds"] == 90
    assert len(report["capacity_retries"]) == 1
    assert report["capacity_retries"][0]["provider_failure"]["retry_after_seconds"] == 45
