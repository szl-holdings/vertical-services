"""Fail-closed provider restart/restore proof for the observation ledger."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import quote

MAX_PROOF_BYTES = 16_384
SHA256 = re.compile(r"[0-9a-f]{64}")
SHA40 = re.compile(r"[0-9a-f]{40}")
BUCKET_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*")


def canonical_proof(proof: Mapping[str, Any]) -> bytes:
    return json.dumps(
        proof, sort_keys=True, separators=(",", ":"),
        ensure_ascii=False, allow_nan=False,
    ).encode("utf-8")


def proof_digest(proof: Mapping[str, Any]) -> str:
    return hashlib.sha256(canonical_proof(proof)).hexdigest()


def _sqlite_snapshot_ok(path: Path, digest: str, *, marker: str, session_scope: str) -> bool:
    """Validate immutable bytes without opening them as a writable database."""
    try:
        if SHA256.fullmatch(digest) is None or not path.is_file():
            return False
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            return False
        with closing(sqlite3.connect(f"file:{quote(str(path))}?mode=ro&immutable=1", uri=True)) as connection:
            row = connection.execute(
                "SELECT content_sha256 FROM research_briefs "
                "WHERE vertical='terra' AND session_scope=? AND content_sha256=?",
                (session_scope, marker),
            ).fetchone()
            return connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok" and row is not None
    except (OSError, sqlite3.Error):
        return False


class SignedRestartRestoreVerifier:
    """Verify an exact-source restart receipt against the current ledger.

    The receipt and its unique snapshot pointer are read from durable storage,
    not from a late environment-variable update. A digest is recorded only
    after every check succeeds; a failed receipt cannot block a later repair.
    """

    def __init__(self, store: Any) -> None:
        self.store = store

    def receipt_fingerprint(self) -> str | None:
        """Return a cache key without exposing proof contents or credentials."""
        try:
            path = Path(os.environ.get("SZL_DURABILITY_PROOF_PATH", ""))
            content = path.read_bytes()
            if len(content) > MAX_PROOF_BYTES:
                return None
            return hashlib.sha256(content).hexdigest()
        except OSError:
            return None

    def refresh(self, *, store_path: str, source_revision: str) -> bool:
        return self._verify(store_path=store_path, expected_digest=None, source_revision=source_revision)

    def verify(self, *, store_path: str, proof_sha256: str | None, source_revision: str) -> bool:
        return self._verify(store_path=store_path, expected_digest=proof_sha256, source_revision=source_revision)

    def _verify(self, *, store_path: str, expected_digest: str | None, source_revision: str) -> bool:
        if os.environ.get("SZL_STATE_DURABILITY") != "persistent":
            return False
        proof_path = Path(os.environ.get("SZL_DURABILITY_PROOF_PATH", ""))
        snapshot_path = Path(os.environ.get("SZL_DURABILITY_SNAPSHOT_PATH", ""))
        key = os.environ.get("SZL_DURABILITY_PROOF_SIGNING_KEY", "").encode("utf-8")
        if (
            not proof_path.is_file() or not snapshot_path.is_file()
            or len(key) < 32 or SHA40.fullmatch(source_revision) is None
        ):
            return False
        try:
            serialized = proof_path.read_bytes()
            if len(serialized) > MAX_PROOF_BYTES:
                return False
            receipt = json.loads(serialized)
            if (
                not isinstance(receipt, dict) or set(receipt) != {"proof", "signature"}
                or not isinstance(receipt["proof"], dict)
            ):
                return False
            proof = receipt["proof"]
            signature = receipt["signature"]
            if not isinstance(signature, str) or SHA256.fullmatch(signature) is None:
                return False
            actual_digest = proof_digest(proof)
            if expected_digest is not None and not hmac.compare_digest(actual_digest, expected_digest):
                return False
            expected_signature = hmac.new(key, canonical_proof(proof), hashlib.sha256).hexdigest()
            if not hmac.compare_digest(expected_signature, signature):
                return False
            bucket = proof.get("bucket")
            mount = proof.get("provider_volume_mount_path")
            remote_snapshot = proof.get("snapshot_bucket_path")
            if (
                not isinstance(bucket, str) or BUCKET_ID.fullmatch(bucket) is None
                or os.environ.get("SZL_DURABILITY_BUCKET", "") != bucket
                or not isinstance(mount, str)
                or mount != os.environ.get("SZL_DURABILITY_MOUNT_PATH", "")
                or Path(store_path).parent != Path(mount)
                or not isinstance(remote_snapshot, str)
                or remote_snapshot != f"restart-proofs/{source_revision}-{proof.get('marker')}.sqlite3"
            ):
                return False
            expected = {
                "schema": "szl.provider-restart-restore/v1",
                "provider": "HUGGINGFACE_STORAGE_BUCKET",
                "bucket": bucket,
                "store_path": store_path,
                "source_revision": source_revision,
                "provider_volume_mount_path": mount,
                "provider_volume_read_only": False,
                "provider_restart_completed": True,
                "marker_recovered_through_scoped_api": True,
                "bucket_recovered_through_provider_api": True,
            }
            if any(proof.get(field) != value for field, value in expected.items()):
                return False
            marker = proof.get("marker")
            session_scope = proof.get("session_scope_sha256")
            if (
                not isinstance(marker, str) or SHA256.fullmatch(marker) is None
                or not isinstance(session_scope, str) or SHA256.fullmatch(session_scope) is None
            ):
                return False
            snapshot_digest = proof.get("snapshot_sha256")
            if (
                not isinstance(snapshot_digest, str)
                or not _sqlite_snapshot_ok(
                    snapshot_path, snapshot_digest, marker=marker, session_scope=session_scope,
                )
            ):
                return False
            with closing(sqlite3.connect(f"file:{quote(store_path)}?mode=ro", uri=True)) as connection:
                integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
                row = connection.execute(
                    "SELECT content_sha256 FROM research_briefs "
                    "WHERE vertical='terra' AND session_scope=? AND content_sha256=?",
                    (session_scope, marker),
                ).fetchone()
            if integrity != "ok" or row is None:
                return False
            self.store.record_durability_proof(actual_digest)
            return True
        except (OSError, ValueError, TypeError, KeyError, sqlite3.Error):
            return False


def configure_store_durability(store: Any) -> None:
    """Install the verifier; a receipt alone never establishes readiness."""
    if os.environ.get("SZL_STATE_DURABILITY", "").strip().lower() != "persistent":
        return
    proof = os.environ.get("SZL_DURABILITY_PROOF_SHA256", "").strip().lower()
    if SHA256.fullmatch(proof) is not None:
        store.record_durability_proof(proof)
    store.durability_verifier = SignedRestartRestoreVerifier(store)
