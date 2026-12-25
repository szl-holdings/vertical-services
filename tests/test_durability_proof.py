"""Provider restart evidence must be independently validated and fail closed."""
from __future__ import annotations

import hashlib
import hmac
import json
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

DEPLOY = Path(__file__).resolve().parents[1] / "deploy"
if str(DEPLOY) not in sys.path:
    sys.path.insert(0, str(DEPLOY))

from szl_verticals.briefs import WeeklyBriefRequest
from szl_verticals.durability import (
    SignedRestartRestoreVerifier, canonical_proof, configure_store_durability, proof_digest,
)
from szl_verticals.store import ObservationStore

KEY = "d" * 64
SOURCE = "a" * 40
BUCKET = "SZLHOLDINGS/vertical-services-state"
MOUNT = "/data/szl-vertical-services"


def brief(note: str) -> WeeklyBriefRequest:
    return WeeklyBriefRequest(
        week_start=(date.today() - timedelta(days=date.today().weekday())).isoformat(),
        title="Restart/restore release probe",
        coverage_state="NO_MATERIAL_CHANGE", coverage_note=note,
    )


def configure(monkeypatch, database: Path, proof: Path, snapshot: Path, digest: str) -> None:
    mount = str(database.parent)
    values = {
        "SZL_STATE_PATH": str(database),
        "SZL_STATE_DURABILITY": "persistent",
        "SZL_SOURCE_REVISION": SOURCE,
        "SZL_DURABILITY_PROOF_SHA256": digest,
        "SZL_DURABILITY_PROOF_PATH": str(proof),
        "SZL_DURABILITY_PROOF_SIGNING_KEY": KEY,
        "SZL_DURABILITY_SNAPSHOT_PATH": str(snapshot),
        "SZL_DURABILITY_BUCKET": BUCKET,
        "SZL_DURABILITY_MOUNT_PATH": mount,
    }
    for name, value in values.items():
        monkeypatch.setenv(name, value)


@pytest.fixture
def recovered(tmp_path, monkeypatch):
    database = tmp_path / "vertical-services.sqlite3"
    monkeypatch.setenv("SZL_STATE_PATH", str(database))
    before = ObservationStore()
    raw_session = "random-private-scope"
    scope = hashlib.sha256(raw_session.encode("utf-8")).hexdigest()
    saved = before.put_brief("terra", scope, brief("random release marker"))
    marker = saved["content_sha256"]
    # A new store instance models process restart and must see the same marker.
    after = ObservationStore()
    assert after.recent_briefs("terra", scope)[0]["content_sha256"] == marker
    snapshot = tmp_path / "recovered.sqlite3"
    with sqlite3.connect(database) as source, sqlite3.connect(snapshot) as destination:
        source.backup(destination)
        destination.commit()
    with sqlite3.connect(snapshot) as connection:
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        assert connection.execute("PRAGMA journal_mode=DELETE").fetchone()[0] == "delete"
        connection.commit()
    assert not Path(str(snapshot) + "-wal").exists()
    snapshot_digest = hashlib.sha256(snapshot.read_bytes()).hexdigest()
    proof = {
        "session_scope_sha256": scope,
        "schema": "szl.provider-restart-restore/v1",
        "provider": "HUGGINGFACE_STORAGE_BUCKET",
        "bucket": BUCKET,
        "store_path": str(database),
        "source_revision": SOURCE,
        "provider_volume_mount_path": str(database.parent),
        "provider_volume_read_only": False,
        "provider_restart_completed": True,
        "marker_recovered_through_scoped_api": True,
        "bucket_recovered_through_provider_api": True,
        "marker": marker,
        "snapshot_bucket_path": f"restart-proofs/{SOURCE}-{marker}.sqlite3",
        "snapshot_sha256": snapshot_digest,
    }
    receipt = tmp_path / "durability-proof.json"
    receipt.write_text(json.dumps({
        "proof": proof,
        "signature": hmac.new(KEY.encode(), canonical_proof(proof), hashlib.sha256).hexdigest(),
    }))
    configure(monkeypatch, database, receipt, snapshot, proof_digest(proof))
    assert after.verify_durability() is False
    after.record_durability_proof(proof_digest(proof))
    after.durability_verifier = SignedRestartRestoreVerifier(after)
    return database, receipt, snapshot, proof, after


def test_signed_restart_restore_and_later_writes(recovered):
    database, receipt, snapshot, proof, after = recovered
    assert after.verify_durability() is True
    assert after.verify_durability() is True  # no spurious DB writes by verification
    # Normal ledger growth does not invalidate the immutable recovered snapshot.
    after.put_brief("terra", "later-scope", brief("ordinary later write"))
    assert after.verify_durability() is True
    configure_store_durability(after)
    assert isinstance(after.durability_verifier, SignedRestartRestoreVerifier)
    assert after.verify_durability() is True


@pytest.mark.parametrize("field,value", [
    ("source_revision", "b" * 40),
    ("store_path", "/tmp/another.sqlite3"),
    ("provider_volume_mount_path", "/tmp"),
    ("provider_volume_read_only", True),
    ("provider_restart_completed", False),
    ("marker_recovered_through_scoped_api", False),
    ("bucket_recovered_through_provider_api", False),
    ("bucket", "another/bucket"),
    ("snapshot_bucket_path", "vertical-services.sqlite3"),
    ("snapshot_sha256", "0" * 64),
    ("marker", "0" * 64),
    ("session_scope_sha256", "0" * 64),
])
def test_valid_signature_cannot_substitute_for_real_evidence(recovered, monkeypatch, field, value):
    _, receipt, _, proof, after = recovered
    proof[field] = value
    receipt.write_text(json.dumps({
        "proof": proof,
        "signature": hmac.new(KEY.encode(), canonical_proof(proof), hashlib.sha256).hexdigest(),
    }))
    monkeypatch.setenv("SZL_DURABILITY_PROOF_SHA256", proof_digest(proof))
    after.record_durability_proof(proof_digest(proof))
    assert after.verify_durability() is False


def test_wrong_signature_and_proof_digest_fail(recovered, monkeypatch):
    _, receipt, _, proof, after = recovered
    receipt.write_text(json.dumps({"proof": proof, "signature": "0" * 64}))
    assert after.verify_durability() is False
    monkeypatch.setenv("SZL_DURABILITY_PROOF_SHA256", "f" * 64)
    assert after.verify_durability() is False
    monkeypatch.setenv("SZL_DURABILITY_PROOF_SIGNING_KEY", "short")
    assert after.verify_durability() is False


@pytest.mark.parametrize("contents", ["not json", "[]", "{}", '{"proof": null, "signature": 1}'])
def test_malformed_receipt_fails(recovered, contents):
    _, receipt, _, _, after = recovered
    receipt.write_text(contents)
    assert after.verify_durability() is False


def test_missing_marker_and_corrupt_database_fail(recovered):
    database, _, _, proof, after = recovered
    with sqlite3.connect(database) as connection:
        connection.execute("DELETE FROM research_briefs WHERE content_sha256=?", (proof["marker"],))
    assert after.verify_durability() is False
    database.write_bytes(b"not SQLite")
    assert after.verify_durability() is False


def test_ephemeral_and_missing_files_fail(recovered, monkeypatch):
    _, receipt, snapshot, _, after = recovered
    monkeypatch.setenv("SZL_STATE_DURABILITY", "ephemeral")
    assert after.verify_durability() is False
    monkeypatch.setenv("SZL_STATE_DURABILITY", "persistent")
    receipt.unlink()
    assert after.verify_durability() is False
    monkeypatch.setenv("SZL_DURABILITY_SNAPSHOT_PATH", str(snapshot.with_name("absent.sqlite3")))
    assert after.verify_durability() is False


def test_late_signed_receipt_is_refreshed_without_another_restart(recovered):
    _, _, _, proof, after = recovered
    after.durability_proof_sha256 = None
    assert after.refresh_durability_proof() is True
    assert after.durability_proof_sha256 == proof_digest(proof)
    assert after.verify_durability() is True


def test_snapshot_must_contain_same_scoped_marker(recovered, tmp_path, monkeypatch):
    database, _, snapshot, proof, after = recovered
    other = tmp_path / "other.sqlite3"
    monkeypatch.setenv("SZL_STATE_PATH", str(other))
    other_store = ObservationStore()
    # Identical content in another caller scope is not the recovered proof row.
    assert other_store.put_brief("terra", "some-other-scope", brief("random release marker"))["content_sha256"] == proof["marker"]
    with sqlite3.connect(other) as source, sqlite3.connect(snapshot) as destination:
        source.backup(destination)
        destination.execute("PRAGMA journal_mode=DELETE")
        destination.commit()
    proof["snapshot_sha256"] = hashlib.sha256(snapshot.read_bytes()).hexdigest()
    digest = proof_digest(proof)
    receipt = database.parent / "durability-proof.json"
    receipt.write_text(json.dumps({
        "proof": proof,
        "signature": hmac.new(KEY.encode(), canonical_proof(proof), hashlib.sha256).hexdigest(),
    }))
    monkeypatch.setenv("SZL_DURABILITY_PROOF_SHA256", digest)
    after.record_durability_proof(digest)
    monkeypatch.setenv("SZL_STATE_PATH", str(database))
    assert after.verify_durability() is False
    # Even the live row alone cannot repair a snapshot lacking the scoped row.
    after.put_brief("terra", "test-later", brief("ordinary later write"))
    assert after.verify_durability() is False


def test_writability_is_measured_after_startup(tmp_path, monkeypatch):
    database = tmp_path / "write-probe.sqlite3"
    monkeypatch.setenv("SZL_STATE_PATH", str(database))
    store = ObservationStore()
    assert store.status()["writable"] is True
    original = store._connect

    def read_only_now():
        connection = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        return connection

    store._connect = read_only_now
    store._last_write_probe -= 3.0
    assert store.status()["writable"] is False
    assert store.status()["error"] == "STORE_UNAVAILABLE"
    assert store.status()["durability"] == "UNAVAILABLE"
    store._connect = original


def test_failed_receipt_does_not_poison_valid_replacement(recovered, monkeypatch):
    database, receipt, snapshot, proof, after = recovered
    original = proof["marker"]
    # A correctly signed but false recovery claim must not record its digest.
    proof["provider_restart_completed"] = False
    bad_digest = proof_digest(proof)
    receipt.write_text(json.dumps({
        "proof": proof,
        "signature": hmac.new(KEY.encode(), canonical_proof(proof), hashlib.sha256).hexdigest(),
    }))
    monkeypatch.setenv("SZL_DURABILITY_PROOF_SHA256", bad_digest)
    after.record_durability_proof(bad_digest)
    assert after.durability_assessment(max_age=0) is False
    assert after.durability_proof_sha256 == bad_digest  # explicit operator pin, not verifier acceptance
    # A repaired valid receipt is re-read even while an old digest is recorded.
    proof["provider_restart_completed"] = True
    good_digest = proof_digest(proof)
    receipt.write_text(json.dumps({
        "proof": proof,
        "signature": hmac.new(KEY.encode(), canonical_proof(proof), hashlib.sha256).hexdigest(),
    }))
    monkeypatch.setenv("SZL_DURABILITY_PROOF_SHA256", good_digest)
    assert after.durability_assessment(max_age=0) is True
    assert after.durability_proof_sha256 == good_digest
    assert proof["marker"] == original


def test_unconfigured_store_never_becomes_verified(monkeypatch, tmp_path):
    for name in ("SZL_DURABILITY_PROOF_SHA256", "SZL_STATE_DURABILITY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SZL_STATE_PATH", str(tmp_path / "fresh.sqlite3"))
    store = ObservationStore()
    configure_store_durability(store)
    assert store.durability_verifier is None
    assert store.verify_durability() is False
