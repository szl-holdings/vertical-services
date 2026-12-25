"""Offline contracts for Hub credential routing and write authorization."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from huggingface_hub.errors import HfHubHTTPError

import tools.resolve_hf_writer as subject
from tools.resolve_hf_writer import main, resolve_writer


class FakeApi:
    authorized: set[str] = set()

    def __init__(self, token: str):
        self.token = token

    def whoami(self):
        if self.token not in self.authorized:
            raise HfHubHTTPError("expired credential")
        return {"name": "publisher", "type": "user"}

    def auth_check(self, **kwargs):
        if self.token not in self.authorized:
            raise HfHubHTTPError("write access denied")
        assert kwargs["write"] is True

    def get_space_secrets(self, repository):
        if self.token not in self.authorized:
            raise HfHubHTTPError("secret metadata denied")
        return {}


def test_expired_first_candidate_does_not_shadow_authorized_writer():
    FakeApi.authorized = {"fresh"}
    selected, receipt = resolve_writer(
        FakeApi,
        {"HF_ORG_TOKEN": "expired", "HF_TOKEN": "fresh"},
        source_revision="abc",
    )
    assert selected == "HF_TOKEN"
    assert receipt["state"] == "LOCAL"
    assert receipt["selected_credential_name"] == "HF_TOKEN"
    assert [a["state"] for a in receipt["credential_attempts"]] == ["REJECTED", "AUTHORIZED"]
    assert "expired" not in json.dumps(receipt)
    assert "fresh" not in json.dumps(receipt)


def test_all_rejected_credentials_delegate_without_claiming_deployment():
    FakeApi.authorized = set()
    selected, receipt = resolve_writer(
        FakeApi, {"HF_TOKEN": "expired"}, source_revision="abc"
    )
    assert selected is None
    assert receipt["state"] == "DELEGATED"
    assert receipt["local_hf_token_available"] is False
    assert receipt["write_authorized_repositories"] == []


def test_empty_candidates_fail_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    for name in ("HF_WRITE_TOKEN", "HF_TOKEN", "HF_ORG_TOKEN", "HF_ORG_TOKEN1"):
        monkeypatch.delenv(f"HF_CANDIDATE_{name}", raising=False)
    assert main(["--source-revision", "abc", "--output", str(tmp_path / "route.json")]) == 2
    assert not (tmp_path / "route.json").exists()


def test_selected_credential_only_reaches_protected_github_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    FakeApi.authorized = {"fresh"}
    monkeypatch.setattr(subject, "HfApi", FakeApi, raising=False)
    monkeypatch.setenv("HF_CANDIDATE_HF_TOKEN", "fresh")
    monkeypatch.setenv("HF_CANDIDATE_HF_ORG_TOKEN", "expired")
    output = tmp_path / "github-env"
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "github-output"))
    assert main([
        "--source-revision", "abc", "--output", str(tmp_path / "route.json"),
        "--github-env", str(output),
    ]) == 0
    assert "fresh\n" in output.read_text(encoding="utf-8")
    captured = capsys.readouterr()
    assert "fresh" not in captured.out + captured.err
    assert "expired" not in captured.out + captured.err


def test_workflow_resolves_authorized_writer_before_consumer_jobs():
    workflow = (Path(__file__).resolve().parents[1] / ".github/workflows/hf-space.yml").read_text(
        encoding="utf-8"
    )
    router = workflow.split("resolve-publisher:\n", 1)[1].split("\n  publish:", 1)[0]
    assert "tools/resolve_hf_writer.py" in router
    assert "Resolve authorized provider writer" in workflow
    assert "tools/resolve_hf_writer.py" in workflow.split("Resolve authorized provider writer", 1)[1]
    assert router.index("Install hash-locked Hugging Face client") < router.index(
        "Resolve writer without exposing token material"
    )
    assert "HF_CANDIDATE_" not in router.split("steps:\n", 1)[0]
    for step in ("Harden runner", "Checkout exact source for local writer helpers", "Set up Python for local writer"):
        assert "HF_CANDIDATE_" not in router.split(f"- name: {step}\n", 1)[1].split("\n      - name:", 1)[0]
    assert "RESOLVED_HF_TOKEN" not in workflow
    assert "--check-bucket SZLHOLDINGS/vertical-services-state" in workflow
    assert "HF_TOKEN: ${{ env.HF_TOKEN }}" in workflow
    assert "hf_token: ${{ steps.route.outputs" not in workflow
    assert "HF_TOKEN: ${{ secrets[needs.resolve-publisher.outputs.credential_name] }}" in workflow
    assert "HF_TOKEN: ${{ secrets.HF_ORG_TOKEN ||" not in workflow
    assert "canonical_writer_job" in (Path(__file__).resolve().parents[1] / "tools/resolve_hf_writer.py").read_text(encoding="utf-8")
