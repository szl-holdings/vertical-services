"""Local contract checks for provider durability orchestration; no Hub access."""
from __future__ import annotations

import hashlib
import importlib.util
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
DEPLOY = ROOT / "deploy"
if str(DEPLOY) not in sys.path:
    sys.path.insert(0, str(DEPLOY))
spec = importlib.util.spec_from_file_location("prove_space_durability", ROOT / "tools/prove_space_durability.py")
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


def test_upload_private_preserves_exact_remote_path(tmp_path):
    source = tmp_path / "local-name.sqlite3"
    source.write_bytes(b"private test bytes")
    calls = []
    api = SimpleNamespace(batch_bucket_files=lambda bucket, **kw: calls.append((bucket, kw)))
    remote = "restart-proofs/revision-marker.sqlite3"
    tool.upload_private(api, source, remote)
    assert calls == [(tool.BUCKET, {"add": [(source, remote)]})]


def test_normalized_snapshot_contains_marker_and_is_self_contained(tmp_path):
    live = tmp_path / "live.sqlite3"
    marker = hashlib.sha256(b"marker").hexdigest()
    with sqlite3.connect(live) as connection:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("CREATE TABLE research_briefs (vertical, session_scope, content_sha256)")
        connection.execute("INSERT INTO research_briefs VALUES ('terra', 'scope', ?)", (marker,))
        connection.commit()
    snapshot = tmp_path / "snapshot.sqlite3"
    digest = tool.normalized_snapshot(live, snapshot)
    assert hashlib.sha256(snapshot.read_bytes()).hexdigest() == digest
    assert not Path(str(snapshot) + "-wal").exists()
    with sqlite3.connect(snapshot) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert connection.execute("SELECT content_sha256 FROM research_briefs").fetchone()[0] == marker


def test_mount_must_be_private_bucket_read_write_exactly():
    volume = SimpleNamespace(
        type="bucket", source=tool.BUCKET, mount_path=tool.MOUNT, read_only=False, path=None,
    )
    info = SimpleNamespace(private=False, sdk="docker", runtime=SimpleNamespace(volumes=[volume]))
    api = SimpleNamespace(space_info=lambda *args, **kwargs: info)
    assert tool.provider_volume(api)["read_only"] is False
    volume.read_only = True
    with pytest.raises(RuntimeError):
        tool.provider_volume(api)
    volume.read_only = False
    volume.source = "another/bucket"
    with pytest.raises(RuntimeError):
        tool.provider_volume(api)


def test_wait_health_requires_stable_new_process(monkeypatch):
    old = "b" * 64
    new = "c" * 64
    observations = iter([
        {"runtime_instance_id": old, "source_revision": "a" * 40,
         "runtime_source_revision": "a" * 40,
         "build": {"state": "OBSERVED", "revision": "a" * 40}},
        {"runtime_instance_id": new, "source_revision": "a" * 40,
         "runtime_source_revision": "a" * 40,
         "build": {"state": "OBSERVED", "revision": "a" * 40}},
        {"runtime_instance_id": new, "source_revision": "a" * 40,
         "runtime_source_revision": "a" * 40,
         "build": {"state": "OBSERVED", "revision": "a" * 40}},
    ])
    monkeypatch.setattr(tool, "get_json", lambda path: next(observations))
    monkeypatch.setattr(tool.time, "sleep", lambda _: None)
    assert tool.wait_health("a" * 40, changed_from=old)["runtime_instance_id"] == new


def test_process_instance_id_is_stable_across_requests():
    from fastapi.testclient import TestClient
    from deploy.app import app
    with TestClient(app) as client:
        first = client.get("/healthz").json()["runtime_instance_id"]
        second = client.get("/healthz").json()["runtime_instance_id"]
    assert first == second
    assert tool.INSTANCE.fullmatch(first) is not None
