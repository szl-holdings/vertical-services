import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
DEPLOY = ROOT / "deploy"
if str(DEPLOY) not in sys.path:
    sys.path.insert(0, str(DEPLOY))

os.environ.setdefault("SENTRA_SIGNING_KEY", "readiness-test-key-not-for-production")
os.environ.setdefault("SZL_SOURCE_REVISION", "4" * 40)

import app as app_module  # noqa: E402

app = app_module.app
from szl_verticals.operational import vertical_readiness  # noqa: E402


def _persistent_status():
    return {
        "writable": True,
        "durability": "PERSISTENT_CONFIGURED",
        "configured_path": True,
        "persistent_claim_explicit": True,
        "error": None,
    }


class _AcceptingVerifier:
    @staticmethod
    def verify(**kwargs):
        return (
            kwargs["store_path"] == str(app_module.STORE.path)
            and kwargs["source_revision"] == os.environ["SZL_SOURCE_REVISION"]
            and kwargs["proof_sha256"] == "e" * 64
        )


def _configured_readiness():
    return patch.multiple(
        app_module,
        SENTRA_KEY_SOURCE="env",
    ), patch(
        "szl_verticals.sentra.SENTRA_KEY_SOURCE", "env"
    ), patch.object(
        app_module.STORE, "status", return_value=_persistent_status()
    ), patch.multiple(
        app_module.STORE,
        durability_proof_sha256="e" * 64,
        durability_verifier=_AcceptingVerifier(),
    )


def test_anonymous_readiness_is_configuration_only_not_tenant_production():
    client = TestClient(app)
    app_signing, sentra_signing, store_status, store_proof = _configured_readiness()
    with patch.dict(os.environ, {"SZL_SOURCE_REVISION": "4" * 40}), app_signing, sentra_signing, store_status, store_proof, patch.object(
        app_module.STORE, "counts", side_effect=AssertionError("anonymous readiness queried tenant counts")
    ):
        response = client.get("/readyz")
    assert response.status_code == 200
    payload = response.json()
    assert payload["ready"] is True
    assert payload["production_ready"] is False
    assert payload["session_observation_required"] is False
    assert payload["configuration_ready"] is True
    assert payload["readiness_scope"] == "CONFIGURATION_ONLY_NO_GLOBAL_COUNTS"
    assert payload["durability_verification"] == "RESTART_RESTORE_VERIFIED_BY_SERVER"
    for vertical in payload["verticals"].values():
        assert vertical["ready"] is True
        assert vertical["production_ready"] is False
        assert vertical["readiness_mode"] == "CONFIGURATION_ONLY"
        assert vertical["live_data"]["observations"] is None
        assert vertical["requirements"]["session_scoped_live_observation"] is None


def test_configuration_flag_never_substitutes_for_durability_proof():
    with patch.object(app_module.STORE, "status", return_value=_persistent_status()), patch.object(
        app_module.STORE, "durability_proof_sha256", None
    ):
        anonymous = TestClient(app).get("/readyz")
        scoped = vertical_readiness("sentra", "f" * 64)
    assert anonymous.status_code == 503
    assert anonymous.json()["durability_verification"] == "RESTART_RESTORE_NOT_RUN"
    assert scoped["ready"] is False
    assert scoped["requirements"]["persistent_observation_store"] is False


def test_unready_vertical_uses_http_503_without_exposing_tenant_counts():
    response = TestClient(app).get("/api/verticals/sentra/readyz")
    assert response.status_code == 503
    payload = response.json()
    assert payload["ready"] is False
    assert payload["live_data"]["observations"] is None
    assert payload["live_data"]["scope"] == "NOT_SCOPED_NO_GLOBAL_COUNTS"


def test_backend_verifier_does_not_claim_pass_for_ephemeral_degraded_backend(capsys):
    from tools.verify_vertical_backend import main

    with patch("sys.argv", ["verify_vertical_backend.py", "--vertical", "sentra"]):
        assert main() == 0
    output = json.loads(capsys.readouterr().out)
    assert output["status"] == "DEGRADED"
    assert output["evidence_scope"] == "HASHED_SESSION_BACKEND_CONTRACT"
    assert output["ready"] is False
    assert output["store"] == "EPHEMERAL_FILE"
    assert output["durability_verification"] == "RESTART_RESTORE_NOT_RUN"
    assert output["production_admission_claimed"] is False


def test_workflow_preserves_scoped_observation_as_separate_production_gate():
    workflow = yaml.safe_load((ROOT / ".github/workflows/hf-space.yml").read_text(encoding="utf-8"))
    publish_paths = yaml.safe_load(workflow["jobs"]["publish"]["with"]["smoke-paths"])
    # A fresh exact-source deployment cannot pass readiness until its real
    # provider restart/restore proof has run in the following job.
    assert "/readyz" not in publish_paths
    assert all(
        not path.endswith("/readyz") for path in publish_paths if path != "/readyz"
    )
    smoke = workflow["jobs"]["test"]["steps"][-1]["run"]
    assert "curl --fail --silent --show-error http://127.0.0.1:7860/healthz" in smoke
    assert "/readyz /api/build-info" not in smoke
    assert "/api/verticals/finance/readyz" not in smoke
    assert 'assert payload["store"]["durability"] == "EPHEMERAL_FILE"' in smoke
    assert 'assert payload["production_ready"] is False' in smoke
    assert workflow["jobs"]["probe-live-official-sources"]["needs"] == [
        "resolve-publisher", "publish", "prove-durability"
    ]
    proof_job = workflow["jobs"]["prove-durability"]
    assert proof_job["needs"] == ["publish"]
    assert "needs.publish.result == 'success'" in proof_job["if"]
    assert "tools/prove_space_durability.py" in str(proof_job["steps"])
    probe = (ROOT / "tools/probe_live_verticals.py").read_text(encoding="utf-8")
    assert "root_body.get(\"ready\") is not True" in probe
    assert "root_body.get(\"production_ready\") is not True" in probe
    assert "root_body.get(\"readiness_scope\") != \"HASHED_CALLER_SESSION\"" in probe
    assert "live observation not visible" in probe
