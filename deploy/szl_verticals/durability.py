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
    """Verify a signed, exact-source restart receipt against the current ledger.

    The store is bound at construction; proof bytes are read on each check so
    provider configuration changes do not require an unobserved restart race.

    The receipt binds a private pre-restart snapshot, a caller-scoped marker,
    and an independently recovered post-restart snapshot. The live database
    must retain the marker and pass SQLite integrity. Its digest is deliberately
    not pinned: normal writes after the proof must not make readiness flap.
    """

    def __init__(self, store: Any) -> None:
        self.store = store

    def refresh(self, *, store_path: str, source_revision: str) -> bool:
        """Load a valid signed digest on demand; invalid input stays unverified."""
        return self.verify(store_path=store_path, proof_sha256=None, source_revision=source_revision)

    def verify(self, *, store_path: str, proof_sha256: str | None, source_revision: str) -> bool:
        if os.environ.get("SZL_STATE_DURABILITY") != "persistent":
            return False
        proof_path = Path(os.environ.get("SZL_DURABILITY_PROOF_PATH", ""))
        snapshot_path = Path(os.environ.get("SZL_DURABILITY_SNAPSHOT_PATH", ""))
        expected_proof = os.environ.get("SZL_DURABILITY_PROOF_SHA256", "")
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
            expected_signature = hmac.new(key, canonical_proof(proof), hashlib.sha256).hexdigest()
            if not hmac.compare_digest(expected_signature, signature):
                return False
            if expected_proof and not hmac.compare_digest(actual_digest, expected_proof):
                return False
            if proof_sha256 is not None and actual_digest != proof_sha256:
                return False
            self.store.record_durability_proof(actual_digest)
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
                or remote_snapshot != os.environ.get("SZL_DURABILITY_SNAPSHOT_BUCKET_PATH", "")
            ):
                return False
            expected = {
                "schema": "szl.provider-restart-restore/v1",
                "provider": "HUGGINGFACE_STORAGE_BUCKET",
                "bucket": bucket,
                "store_path": store_path,
                "source_revision": source_revision,
                "provider_volume_mount_path": str(Path(store_path).parent),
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
            if (
                remote_snapshot == "vertical-services.sqlite3"
                or not remote_snapshot.startswith("restart-proofs/")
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
            database = Path(store_path)
            with closing(sqlite3.connect(f"file:{quote(str(database))}?mode=ro", uri=True)) as connection:
                integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
                row = connection.execute(
                    "SELECT content_sha256 FROM research_briefs "
                    "WHERE vertical='terra' AND session_scope=? AND content_sha256=?",
                    (session_scope, marker),
                ).fetchone()
            return integrity == "ok" and row is not None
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
