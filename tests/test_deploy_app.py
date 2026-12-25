import hashlib
import hmac
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
APP_PATH = ROOT / "deploy" / "app.py"
DEPLOY_PATH = str(APP_PATH.parent)
if DEPLOY_PATH not in sys.path:
    sys.path.insert(0, DEPLOY_PATH)

_TEST_STATE_DIR = tempfile.TemporaryDirectory()
os.environ.setdefault("SENTRA_SIGNING_KEY", "unit-test-key-do-not-use-in-production")
os.environ.setdefault("SZL_SOURCE_REVISION", "1" * 40)
os.environ.setdefault("SZL_STATE_PATH", str(Path(_TEST_STATE_DIR.name) / "vertical-services.sqlite3"))


def load_app():
    spec = importlib.util.spec_from_file_location("vertical_services_app", APP_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class VerticalServicesContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = load_app()
        cls.client = TestClient(cls.module.app)
        cls.client.headers.update({"X-SZL-Session": "unit-test-session-token-0123456789"})

    def test_root_and_control_plane(self):
        root = self.client.get("/")
        self.assertEqual(root.status_code, 200)
        self.assertIn("Six engines. One second brain.", root.text)
        self.assertIn("<strong>REACHABLE</strong> Python runtime contract", root.text)
        self.assertNotIn("<strong>LIVE</strong> Python runtime contract", root.text)
        self.assertNotIn("<strong>ALLOW</strong>", root.text)
        self.assertNotIn("<strong>MEASURED</strong>", root.text)
        health = self.client.get("/healthz")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.json()["engines"], list(self.module.ENGINES))
        self.assertEqual(health.json()["status"], "ok")
        self.assertEqual(health.json()["truth_label"], "MEASURED")
        self.assertFalse(health.json()["compatibility_routes"]["/vessels"]["canonical"] != "/killinchu")
        build = self.client.get("/api/build-info")
        self.assertEqual(build.status_code, 200)
        self.assertFalse(build.json()["receipt_minted"])
        readiness = self.client.get("/readyz")
        # Session-scoped readiness remains degraded without durable storage or
        # observations. An anonymous probe is configuration-only, never tenant
        # production evidence, and must still fail closed on ephemeral storage.
        self.assertEqual(readiness.status_code, 503)
        self.assertFalse(readiness.json()["ready"])
        self.assertFalse(readiness.json()["production_ready"])
        self.assertTrue(readiness.json()["session_observation_required"])
        self.assertEqual(
            readiness.json()["readiness_scope"], "HASHED_CALLER_SESSION"
        )
        anonymous = TestClient(self.module.app).get("/readyz")
        self.assertEqual(anonymous.status_code, 503)
        self.assertFalse(anonymous.json()["ready"])
        self.assertFalse(anonymous.json()["production_ready"])
        self.assertFalse(anonymous.json()["session_observation_required"])
        self.assertEqual(
            anonymous.json()["readiness_scope"], "CONFIGURATION_ONLY_NO_GLOBAL_COUNTS"
        )
        self.assertTrue(
            all(
                item["live_data"]["scope"] == "CONFIGURATION_ONLY_NO_GLOBAL_COUNTS"
                and item["live_data"]["observations"] is None
                and item["requirements"]["session_scoped_live_observation"] is None
                for item in anonymous.json()["verticals"].values()
            )
        )
        self.assertTrue(
            all(
                item["live_data"]["scope"] == "HASHED_CALLER_SESSION"
                for item in readiness.json()["verticals"].values()
            )
        )

    def test_runtime_source_identity_routes_have_safe_parity(self):
        from szl_verticals.core import (
            RUNTIME_REPOSITORY,
            RUNTIME_SOURCE_IDENTITY_FIELDS,
            SOURCE_REPOSITORY,
        )

        paths = (
            "/healthz",
            "/api/build-info",
            "/api/source",
            "/.well-known/szl-source.json",
        )
        expected_revision = os.environ["SZL_SOURCE_REVISION"].strip().lower()
        expected = {
            "source_repository": SOURCE_REPOSITORY,
            "source_revision": expected_revision,
            "runtime_repository": RUNTIME_REPOSITORY,
            "runtime_source_revision": expected_revision,
            "effectors_enabled": False,
            "human_approval_required": True,
        }
        bodies = {}
        for path in paths:
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                body = response.json()
                identity = {
                    field: body[field]
                    for field in RUNTIME_SOURCE_IDENTITY_FIELDS
                }
                self.assertEqual(identity, expected)
                self.assertEqual(body["build"]["state"], "OBSERVED")
                self.assertEqual(body["build"]["revision"], expected_revision)
                bodies[path] = body

        self.assertEqual(
            bodies["/api/source"],
            bodies["/api/build-info"],
        )
        self.assertEqual(
            bodies["/.well-known/szl-source.json"],
            bodies["/api/build-info"],
        )
        self.assertEqual(
            bodies["/healthz"]["build"],
            bodies["/api/build-info"]["build"],
        )

    def test_runtime_source_identity_fails_closed_on_revision_mismatch(self):
        import szl_verticals.core as core

        observation = {
            "state": "MISMATCH",
            "revision": "a" * 40,
            "bindings_agree": False,
            "evidence_sources": ["container-file", "env"],
            "invalid_sources": [],
        }
        identity = core.runtime_source_identity(observation)
        self.assertEqual(identity["source_revision"], "UNAVAILABLE")
        self.assertEqual(identity["runtime_source_revision"], "UNAVAILABLE")
        self.assertFalse(identity["effectors_enabled"])
        self.assertTrue(identity["human_approval_required"])

        with patch.object(core, "_revision_observation", return_value=observation):
            build = core.build_info()
            self.assertEqual(build["build"]["revision"], "UNAVAILABLE")
            self.assertEqual(build["source_revision"], "UNAVAILABLE")

            health = self.client.get("/healthz")
            health_body = health.json()
            self.assertEqual(health.status_code, 200)
            self.assertFalse(health_body["ok"])
            self.assertEqual(health_body["status"], "source-unavailable")
            self.assertEqual(health_body["source_revision"], "UNAVAILABLE")
            self.assertEqual(health_body["truth_label"], "UNAVAILABLE")
            self.assertNotEqual(health_body["truth_label"], "MEASURED")

            landing = self.client.get("/")
            self.assertEqual(landing.status_code, 200)
            self.assertIn("UNAVAILABLE Python runtime contract", landing.text)
            self.assertNotIn("<strong>LIVE</strong>", landing.text)
            self.assertNotIn("<strong>REACHABLE</strong> Python runtime contract", landing.text)
            self.assertNotIn("<strong>MEASURED</strong>", landing.text)

            readiness = self.client.get("/readyz")
            ready_body = readiness.json()
            self.assertEqual(readiness.status_code, 503)
            self.assertFalse(ready_body["ready"])
            self.assertEqual(ready_body["source_revision"], "UNAVAILABLE")
            self.assertEqual(ready_body["truth_label"], "UNAVAILABLE")
            self.assertNotEqual(ready_body["truth_label"], "MEASURED")

    def test_present_malformed_revision_bindings_fail_closed(self):
        import szl_verticals.core as core

        for configured_value in ("", "   ", "malformed-configured-revision"):
            with (
                self.subTest(configured_value=configured_value),
                patch.dict(
                    os.environ,
                    {"SZL_SOURCE_REVISION": configured_value},
                ),
                patch.object(core.Path, "read_text", return_value="a" * 40),
            ):
                observation = core._revision_observation()
                self.assertEqual(observation["state"], "INVALID")
                self.assertEqual(observation["revision"], "UNAVAILABLE")
                self.assertFalse(observation["bindings_agree"])
                self.assertEqual(observation["invalid_sources"], ["env"])

        with (
            patch.dict(os.environ, {"SZL_SOURCE_REVISION": "b" * 40}),
            patch.object(core.Path, "read_text", return_value="not-a-git-sha"),
        ):
            observation = core._revision_observation()
            self.assertEqual(observation["state"], "INVALID")
            self.assertEqual(observation["revision"], "UNAVAILABLE")
            self.assertFalse(observation["bindings_agree"])
            self.assertEqual(
                observation["invalid_sources"],
                ["adjacent-file", "container-file"],
            )

    def test_every_canonical_engine_health_route(self):
        for engine in self.module.ENGINES:
            with self.subTest(engine=engine):
                response = self.client.get(f"/{engine}/healthz")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()["service"], engine)

    def test_stateful_routes_require_and_isolate_session_tokens(self):
        anonymous = TestClient(self.module.app)
        missing = anonymous.post("/lyte/v1/metrics", json={"stream": "private", "value": 1.0})
        self.assertEqual(missing.status_code, 422)
        other = TestClient(
            self.module.app,
            headers={"X-SZL-Session": "other-session-token-01234567890123"},
        )
        hidden = other.get("/lyte/v1/summary?stream=latency")
        self.assertEqual(hidden.status_code, 404)

    def test_sentra_denies_untrusted_and_signs_canonical_receipt(self):
        response = self.client.post(
            "/sentra/v1/evaluate",
            json={"action": "delete", "resource": "prod:ledger"},
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["decision"], "DENY")
        self.assertIn("g8_read_only_unattended", body["failed_gates"])
        signature = body.pop("signature")
        body.pop("receipt_id")
        body.pop("signature_alg")
        body.pop("key_source")
        canonical = json.dumps(body, sort_keys=True, separators=(",", ":"))
        expected = hmac.new(
            os.environ["SENTRA_SIGNING_KEY"].encode(),
            canonical.encode(),
            hashlib.sha256,
        ).hexdigest()
        self.assertEqual(signature, expected)

    def test_lyte_ingest_summary_and_drift(self):
        for index in range(20):
            response = self.client.post(
                "/lyte/v1/metrics",
                json={"stream": "latency", "value": float(index)},
            )
            self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.get("/lyte/v1/summary?stream=latency").status_code, 200)
        drift = self.client.get("/lyte/v1/drift?stream=latency")
        self.assertEqual(drift.status_code, 200)
        self.assertEqual(drift.json()["truth_label"], "MODELED")

    def test_finance_rejects_non_positive_price_and_calculates(self):
        self.assertEqual(
            self.client.post(
                "/finance/v1/observations",
                json={"symbol": "SZL", "price": 0},
            ).status_code,
            422,
        )
        for price in (100, 103, 99, 106):
            self.assertEqual(
                self.client.post(
                    "/finance/v1/observations",
                    json={"symbol": "SZL", "price": price},
                ).status_code,
                200,
            )
        brief = self.client.get("/finance/v1/symbol/brief?symbol=SZL")
        self.assertEqual(brief.status_code, 200)
        self.assertEqual(brief.json()["truth_label"], "MODELED")

    def test_terra_and_counsel_workflows(self):
        listing = self.client.post(
            "/terra/v1/listings",
            json={
                "market": "Westchester",
                "price": 900000,
                "sqft": 3000,
                "noi_annual": 72000,
            },
        )
        self.assertEqual(listing.status_code, 200)
        analysis = self.client.get("/terra/v1/market/analysis?market=Westchester")
        self.assertEqual(analysis.status_code, 200)
        matter = self.client.post(
            "/counsel/v1/matters",
            json={"title": "Vendor review", "client": "SZL", "exposure_usd": 250000},
        )
        self.assertEqual(matter.status_code, 200)
        matter_id = matter.json()["id"]
        obligation = self.client.post(
            f"/counsel/v1/matters/{matter_id}/obligations",
            json={
                "clause": "8.2",
                "obligation": "Notify within five days",
                "severity": "high",
            },
        )
        self.assertEqual(obligation.status_code, 200)
        docket = self.client.get("/counsel/v1/docket")
        self.assertEqual(docket.status_code, 200)
        self.assertEqual(docket.json()["docket"][0]["high_severity"], 1)

    def test_vessels_is_killinchu_organ_and_not_independent_vertical(self):
        catalog = self.client.get("/api/catalog").json()
        self.assertFalse(catalog["vessels_independent_vertical"])
        self.assertNotIn("vessels", catalog["engines"])
        legacy_health = self.client.get("/vessels/healthz").json()
        self.assertTrue(legacy_health["consolidated"])
        self.assertEqual(legacy_health["public_surface"], "SZLHOLDINGS/killinchu")

        for payload in (
            {"imo": "IMO1234567", "lat": 40.0, "lon": -70.0, "sog": 12.0, "ts": 1000},
            {"imo": "IMO1234567", "lat": 41.0, "lon": -69.0, "sog": 12.0, "ts": 5000},
        ):
            response = self.client.post("/killinchu/v1/maritime/positions", json=payload)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["vertical"], "killinchu")
        risk = self.client.get("/killinchu/v1/maritime/vessel/risk?imo=IMO1234567")
        self.assertEqual(risk.status_code, 200)
        self.assertEqual(risk.json()["truth_label"], "MODELED")
        self.assertEqual(risk.json()["canonical_surface"], "SZLHOLDINGS/killinchu")

    def test_every_vertical_has_anatomy_formulas_connectors_and_second_brain(self):
        for vertical in self.module.ENGINES:
            with self.subTest(vertical=vertical):
                anatomy = self.client.get(f"/api/verticals/{vertical}/anatomy")
                formulas = self.client.get(f"/api/verticals/{vertical}/formulas")
                connectors = self.client.get(f"/api/verticals/{vertical}/connectors")
                second_brain = self.client.get(f"/api/verticals/{vertical}/second-brain")
                self.assertEqual(anatomy.status_code, 200)
                self.assertEqual(len(anatomy.json()["organs"]), 9)
                self.assertEqual(formulas.status_code, 200)
                self.assertGreater(formulas.json()["count"], 0)
                self.assertEqual(connectors.status_code, 200)
                self.assertGreater(connectors.json()["count"], 0)
                self.assertEqual(second_brain.status_code, 200)
                self.assertEqual(second_brain.json()["vertical"], vertical)
                self.assertFalse(second_brain.json()["effectors_enabled"])

    def test_vessels_alias_resolves_to_killinchu_operational_contract(self):
        anatomy = self.client.get("/api/verticals/vessels/anatomy")
        self.assertEqual(anatomy.status_code, 200)
        self.assertEqual(anatomy.json()["vertical"], "killinchu")
        self.assertEqual(anatomy.json()["consolidation"]["vessels_status"], "CONSOLIDATED")


if __name__ == "__main__":
    unittest.main()
