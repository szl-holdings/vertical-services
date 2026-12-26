"""Regression tests for drift that ordinary health checks cannot see."""
import json
from pathlib import Path

import httpx
import pytest

from governed_fixtures import identity
from tools import check_governed_provider as check
from tools import probe_public_governed_khipu as probe


@pytest.fixture
def payloads():
    contract, health = identity(check.provider)
    return {
        check.provider.CONTRACT_URL: contract,
        check.provider.HEALTH_URL: health,
        check.SOURCE_URL: {"service": {"repository": "szl-holdings/szl-forge",
                                       "revision": check.provider.SOURCE_REVISION}},
        check.HUB_URL: {"id": check.SPACE, "sha": check.provider.SPACE_REVISION,
                        "private": False, "runtime": {"stage": "RUNNING"}},
    }


@pytest.fixture
def observe(payloads):
    def request_handler(request):
        assert request.method == "GET"
        assert not {"authorization", "x-szl-session"} & set(request.headers)
        return httpx.Response(200, json=payloads[str(request.url)])

    def run():
        with httpx.Client(transport=httpx.MockTransport(request_handler)) as client:
            return check.observe(client)
    return run


def test_live_probe_and_monitor_agree(observe):
    assert probe.SOURCE_REVISION == check.provider.SOURCE_REVISION
    assert observe() == {"state": "MATCH", "stage": "public_provider_identity"}
    workflow = (Path(__file__).resolve().parents[1] / ".github/workflows/uptime-monitor.yml").read_text()
    assert "timeout 75s python -m tools.check_governed_provider" in workflow


@pytest.mark.parametrize("url,path,value,stage", [
    (check.provider.HEALTH_URL, ("source_revision",), "a" * 40, "health_source"),
    (check.SOURCE_URL, ("service", "revision"), "b" * 40, "source"),
    (check.SOURCE_URL, ("service", "repository"), "other", "source"),
    (check.HUB_URL, ("sha",), "c" * 40, "hub"),
    (check.HUB_URL, ("id",), "other", "hub"),
    (check.HUB_URL, ("private",), True, "hub"),
    (check.provider.CONTRACT_URL, ("schema",), "v0", "contract"),
    (check.provider.CONTRACT_URL, ("unexpected",), True, "contract"),
    (check.provider.HEALTH_URL, ("dependency_status", "contract_ready"), False, "governed_health"),
    (check.provider.HEALTH_URL, ("second_brain", "private_graph_present"), True, "governed_health"),
])
def test_independent_changes_fail_closed(payloads, observe, url, path, value, stage):
    target = payloads[url]
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    assert observe() == {"state": "MISMATCH", "stage": stage}


def test_missing_source_and_malformed_hub(payloads, observe):
    service = payloads[check.SOURCE_URL]["service"]
    saved = service.pop("revision")
    assert observe() == {"state": "UNAVAILABLE", "stage": "source"}
    service["revision"] = saved
    payloads[check.HUB_URL]["runtime"]["stage"] = "BUILDING"
    assert observe()["state"] == "UNAVAILABLE"
    payloads[check.HUB_URL] = []
    assert observe() == {"state": "UNAVAILABLE", "stage": "hub"}


@pytest.mark.parametrize("status,calls", [(302, 1), (401, 1), (429, 1), (503, 2), (200, 1)])
def test_error_bodies_withheld_and_redirects_refused(monkeypatch, status, calls):
    seen = []
    monkeypatch.setattr(check.time, "sleep", lambda _: None)

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(status, text="sensitive error", headers={"location": check.SOURCE_URL})

    with httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True) as client:
        result = check.observe(client)
    assert result["state"] == "UNAVAILABLE"
    assert "sensitive" not in json.dumps(result)
    assert seen == [check.provider.CONTRACT_URL] * calls


def test_transient_recovery(payloads, monkeypatch):
    sleeps = []
    monkeypatch.setattr(check.time, "sleep", sleeps.append)

    def handler(request):
        if not sleeps:
            return httpx.Response(503)
        return httpx.Response(200, json=payloads[str(request.url)])

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert check.observe(client)["state"] == "MATCH"
    assert sleeps == [1]


@pytest.mark.parametrize("failure", ["timeout", "too_large", "retry_after", "encoded"])
def test_bounded_failures(failure, monkeypatch):
    def handler(request):
        if failure == "timeout":
            raise httpx.ReadTimeout("private detail")
        if failure == "encoded":
            return httpx.Response(200, headers={"Content-Encoding": "unexpected"}, json={"x": 1})
        if failure == "retry_after":
            return httpx.Response(503, headers={"Retry-After": "60"})
        return httpx.Response(200, content=b" " * check.MAX_BYTES + b'{"x":1}')

    monkeypatch.setattr(check.time, "sleep", lambda _: pytest.fail("unexpected retry"))
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = check.observe(client)
    assert result["state"] == "UNAVAILABLE"
    assert "private" not in json.dumps(result)
