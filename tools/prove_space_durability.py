#!/usr/bin/env python3
"""Execute a provider restart/restore proof and require server verification.

The session token and HMAC key remain in process memory or provider secret
storage. The output report contains no private brief, database bytes, token,
session value, signature, or HMAC key. The proof is scoped to SQLite recovery;
it is not a general durability theorem or Rust/Lean receipt-parity claim.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import sys
import tempfile
import time
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

SHA40 = re.compile(r"[0-9a-f]{40}")
SHA256 = re.compile(r"[0-9a-f]{64}")
INSTANCE = re.compile(r"[0-9a-f]{64}")
SPACE = "SZLHOLDINGS/vertical-services"
BUCKET = "SZLHOLDINGS/vertical-services-state"
MOUNT = "/data/szl-vertical-services"
BASE_URL = "https://szlholdings-vertical-services.hf.space"
STORE_PATH = f"{MOUNT}/vertical-services.sqlite3"


def canonical_proof(proof: dict[str, Any]) -> bytes:
    return json.dumps(proof, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")


def get_json(path: str, *, session: str | None = None, expected: int | tuple[int, ...] = 200) -> dict[str, Any]:
    headers = {"Accept": "application/json", "Cache-Control": "no-cache"}
    if session is not None:
        headers["X-SZL-Session"] = session
    request = Request(BASE_URL + path, headers=headers)
    try:
        with urlopen(request, timeout=30) as response:
            status = response.status
            body = response.read(1_048_577)
    except HTTPError as error:
        status = error.code
        body = error.read(1_048_577)
    allowed = (expected,) if isinstance(expected, int) else expected
    if status not in allowed or len(body) > 1_048_576:
        raise RuntimeError(f"bounded HTTP contract failed for {path}: status={status}")
    payload = json.loads(body)
    if not isinstance(payload, dict):
        raise RuntimeError(f"non-object response for {path}")
    return payload


def exact_health(revision: str) -> dict[str, Any]:
    health = get_json("/healthz")
    if (
        health.get("source_revision") != revision
        or health.get("runtime_source_revision") != revision
        or health.get("build", {}).get("revision") != revision
        or health.get("build", {}).get("state") != "OBSERVED"
        or INSTANCE.fullmatch(str(health.get("runtime_instance_id", ""))) is None
    ):
        raise RuntimeError("runtime identity or exact source did not converge")
    return health


def wait_health(
    revision: str, timeout: float = 1200, *, changed_from: str | None = None,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    stable: dict[str, Any] | None = None
    while time.monotonic() < deadline:
        try:
            health = exact_health(revision)
            if changed_from is not None and health["runtime_instance_id"] == changed_from:
                stable = None
            elif stable is not None and stable["runtime_instance_id"] == health["runtime_instance_id"]:
                return health
            else:
                stable = health
        except (OSError, ValueError, RuntimeError, HTTPError, URLError):
            stable = None
        time.sleep(5)
    raise TimeoutError("exact-source runtime did not become healthy before timeout")


def stage(name: str) -> None:
    """Report a fixed public milestone; never include runtime payload data."""
    print(f"Durability proof stage: {name}", flush=True)


def provider_volume(api: Any) -> dict[str, Any]:
    info = api.space_info(SPACE, expand=["private", "runtime", "sha", "sdk"])
    runtime = info.runtime
    volumes = list(getattr(runtime, "volumes", None) or [])
    matches = [v for v in volumes if getattr(v, "mount_path", None) == MOUNT]
    if (
        info.private is not False or info.sdk != "docker" or len(matches) != 1
        or matches[0].type != "bucket" or matches[0].source != BUCKET
        or matches[0].read_only is not False or getattr(matches[0], "path", None)
    ):
        raise RuntimeError("required private read-write bucket mount is not exactly configured")
    return {"bucket": BUCKET, "mount_path": MOUNT, "read_only": False}


def configure_base(api: Any, revision: str, *, generate_key: bool) -> bool:
    provider_volume(api)
    variables = {
        "SZL_SOURCE_REVISION": revision,
        "SZL_STATE_PATH": STORE_PATH,
        "SZL_STATE_DURABILITY": "persistent",
        "SZL_DURABILITY_PROOF_PATH": f"{MOUNT}/durability-proof.json",
        "SZL_DURABILITY_SNAPSHOT_PATH": f"{MOUNT}/recovered.sqlite3",
        "SZL_DURABILITY_BUCKET": BUCKET,
        "SZL_DURABILITY_MOUNT_PATH": MOUNT,
    }
    for key, value in variables.items():
        api.add_space_variable(SPACE, key, value, description="Exact-source durable observation-store release configuration.")
    secrets_present = set(api.get_space_secrets(SPACE))
    if "SENTRA_SIGNING_KEY" not in secrets_present:
        raise RuntimeError("existing Sentra signing secret is missing; refusing to replace it")
    if "SZL_DURABILITY_PROOF_SIGNING_KEY" not in secrets_present:
        raise RuntimeError("durability signing key is absent; configure the same random value in both secret stores")
    return True


def download_snapshot(api: Any, remote: str, local_dir: Path) -> Path:
    destination = local_dir / "download"
    destination.mkdir()
    api.download_bucket_files(BUCKET, [(remote, destination / "snapshot.sqlite3")], raise_on_missing_files=True)
    return destination / "snapshot.sqlite3"


def normalized_snapshot(source: Path, target: Path) -> str:
    """Use SQLite backup and close sidecars to produce self-contained bytes."""
    with closing(sqlite3.connect(f"file:{source}?mode=ro", uri=True)) as origin, closing(sqlite3.connect(target)) as destination:
        origin.backup(destination)
        if destination.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("restored SQLite snapshot failed integrity_check")
        if destination.execute("PRAGMA journal_mode=DELETE").fetchone()[0].lower() != "delete":
            raise RuntimeError("snapshot did not become self-contained")
        destination.commit()
    for suffix in ("-wal", "-shm"):
        if Path(str(target) + suffix).exists():
            raise RuntimeError("snapshot still has an uncheckpointed sidecar")
    return hashlib.sha256(target.read_bytes()).hexdigest()


def upload_private(api: Any, source: Path, remote: str) -> None:
    """Upload one exact path; never sync/delete unrelated bucket objects."""
    api.batch_bucket_files(BUCKET, add=[(source, remote)])


def prove(api: Any, revision: str, output: Path) -> dict[str, Any]:
    stage("verify_mount_and_runtime")
    provider_volume(api)
    before = exact_health(revision)
    stage("create_scoped_marker")
    session = secrets.token_urlsafe(48)
    monday = date.today() - timedelta(days=date.today().weekday())
    brief = {
        "week_start": monday.isoformat(),
        "title": "Provider restart/restore release probe",
        "coverage_state": "NO_MATERIAL_CHANGE",
        "coverage_note": secrets.token_urlsafe(48),
        "sources": [], "developments": [], "opportunities": [],
    }
    request = Request(
        BASE_URL + "/api/verticals/terra/briefs", method="POST",
        headers={"Accept": "application/json", "Content-Type": "application/json", "X-SZL-Session": session},
        data=json.dumps(brief).encode("utf-8"),
    )
    with urlopen(request, timeout=30) as response:
        if response.status != 200:
            raise RuntimeError("scoped marker creation failed")
        saved = json.load(response)
    marker = saved.get("content_sha256")
    if SHA256.fullmatch(str(marker)) is None or saved.get("inserted") is not True:
        raise RuntimeError("unique scoped marker was not inserted")
    remote = f"restart-proofs/{revision}-{marker}.sqlite3"
    session_scope = hashlib.sha256(session.encode("utf-8")).hexdigest()
    # The snapshot path is unique to source and random marker. Only the active
    # receipt pointer is replaced after the new restart evidence is complete.
    if any(getattr(item, "path", None) == remote for item in api.list_bucket_tree(BUCKET, recursive=True)):
        raise RuntimeError("refusing to overwrite an existing immutable proof snapshot")
    stage("restart_provider_and_wait_for_new_process")
    api.restart_space(SPACE)
    after = wait_health(revision, changed_from=before["runtime_instance_id"])
    provider_volume(api)
    if after["runtime_instance_id"] == before["runtime_instance_id"]:
        raise RuntimeError("provider returned without a new application process")
    stage("recover_scoped_marker")
    recovered = get_json("/api/verticals/terra/briefs?limit=25", session=session)
    if sum(item.get("content_sha256") == marker for item in recovered.get("items", [])) != 1:
        raise RuntimeError("scoped marker was not recovered exactly once after restart")
    stage("download_and_normalize_snapshot")
    with tempfile.TemporaryDirectory(prefix="szl-durability-") as temporary:
        root = Path(temporary)
        downloaded = download_snapshot(api, remote=STORE_PATH.removeprefix(MOUNT + "/"), local_dir=root)
        snapshot = root / "upload" / "recovered.sqlite3"
        snapshot.parent.mkdir()
        digest = normalized_snapshot(downloaded, snapshot)
        upload_private(api, snapshot, remote)
        # The mounted path used by the server must refer to the exact validated
        # post-restore bytes, not an unrelated local temporary file.
        upload_private(api, snapshot, "recovered.sqlite3")
        # Round-trip the uploaded private snapshot, not just the local bytes.
        roundtrip = root / "roundtrip"
        roundtrip.mkdir()
        api.download_bucket_files(BUCKET, [(remote, roundtrip / "recovered.sqlite3")], raise_on_missing_files=True)
        if hashlib.sha256((roundtrip / "recovered.sqlite3").read_bytes()).hexdigest() != digest:
            raise RuntimeError("private snapshot round-trip digest mismatch")
        mounted_roundtrip = root / "mounted-roundtrip"
        mounted_roundtrip.mkdir()
        api.download_bucket_files(BUCKET, [("recovered.sqlite3", mounted_roundtrip / "recovered.sqlite3")], raise_on_missing_files=True)
        if hashlib.sha256((mounted_roundtrip / "recovered.sqlite3").read_bytes()).hexdigest() != digest:
            raise RuntimeError("mounted snapshot round-trip digest mismatch")
        proof = {
            "schema": "szl.provider-restart-restore/v1",
            "provider": "HUGGINGFACE_STORAGE_BUCKET",
            "bucket": BUCKET,
            "store_path": STORE_PATH,
            "source_revision": revision,
            "provider_volume_mount_path": MOUNT,
            "provider_volume_read_only": False,
            "provider_restart_completed": True,
            "marker_recovered_through_scoped_api": True,
            "bucket_recovered_through_provider_api": True,
            "marker": marker,
            "session_scope_sha256": session_scope,
            "snapshot_bucket_path": remote,
            "snapshot_sha256": digest,
        }
        proof_digest = hashlib.sha256(canonical_proof(proof)).hexdigest()
        key = os.environ.get("SZL_DURABILITY_PROOF_SIGNING_KEY", "")
        if len(key) < 32:
            raise RuntimeError("local proof-signing key is required only for signing; never print it")
        receipt = {"proof": proof, "signature": hmac.new(key.encode(), canonical_proof(proof), hashlib.sha256).hexdigest()}
        proof_file = root / "proof-upload" / "durability-proof.json"
        proof_file.parent.mkdir()
        proof_file.write_text(json.dumps(receipt, sort_keys=True, separators=(",", ":")), encoding="utf-8")
        stage("upload_signed_receipt")
        upload_private(api, proof_file, "durability-proof.json")
    if exact_health(revision)["runtime_instance_id"] != after["runtime_instance_id"]:
        raise RuntimeError("runtime changed while proof was being assembled")
    # Do not alter an existing proof for another running revision.
    variables = api.get_space_variables(SPACE)
    if variables["SZL_SOURCE_REVISION"].value != revision:
        raise RuntimeError("deployment source changed during proof")
    # The signed marker and source uniquely determine the immutable snapshot
    # pointer; no late environment-variable update is needed.
    # Readiness now refreshes the signed digest from the durable receipt. Do
    # not depend on a second asynchronous environment-injection restart.
    stage("wait_for_server_verification")
    deadline = time.monotonic() + 120
    anonymous: dict[str, Any] = {}
    while time.monotonic() < deadline:
        anonymous = get_json("/readyz", expected=(200, 503))
        if anonymous.get("durability_verification") == "RESTART_RESTORE_VERIFIED_BY_SERVER":
            break
        time.sleep(2)
    else:
        raise RuntimeError("server did not independently accept the proof within timeout")
    if (
        anonymous.get("ready") is not True
        or anonymous.get("durability_verification") != "RESTART_RESTORE_VERIFIED_BY_SERVER"
        or anonymous.get("source_revision") != revision
        or anonymous.get("readiness_scope") != "CONFIGURATION_ONLY_NO_GLOBAL_COUNTS"
        or anonymous.get("production_ready") is not False
    ):
        raise RuntimeError("server did not independently accept exact-source durability proof")
    report = {
        "schema": "szl.provider-durability-release/v1",
        "source_revision": revision,
        "space": SPACE,
        "bucket": BUCKET,
        "mount_path": MOUNT,
        "provider_restart_completed": True,
        "runtime_instance_changed": True,
        "marker_recovered_through_scoped_api": True,
        "bucket_recovered_through_provider_api": True,
        "server_verified_configuration_readiness": True,
        "durability_proof_sha256": proof_digest,
        "snapshot_bucket_path": remote,
        "snapshot_sha256": digest,
        "marker": marker,
        "credential_values_recorded": False,
        "private_database_recorded": False,
        "signature_recorded": False,
        "production_ready_claimed": False,
        "production_ready_requires": "scoped official-source observations and live probes",
        "truth_label": "MEASURED",
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-revision", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--configure-only", action="store_true")
    args = parser.parse_args()
    revision = args.source_revision.lower()
    if SHA40.fullmatch(revision) is None:
        parser.error("source revision must be an exact lowercase Git SHA")
    if not os.environ.get("HF_TOKEN"):
        parser.error("HF_TOKEN is required; its value is never printed")
    from huggingface_hub import HfApi
    api = HfApi(token=os.environ["HF_TOKEN"])
    api.auth_check(repo_id=SPACE, repo_type="space", write=True)
    try:
        configure_base(api, revision, generate_key=args.configure_only)
        if args.configure_only:
            wait_health(revision)
            print("Base durable-store configuration applied; no durability proof claimed.")
            return 0
        report = prove(api, revision, args.output)
        print(json.dumps({"server_verified": report["server_verified_configuration_readiness"], "source_revision": revision}))
        return 0
    except Exception as exc:
        # Provider exception bodies can contain request material. Keep logs to
        # the exception class and our own non-secret error strings.
        detail = str(exc) if isinstance(exc, (RuntimeError, TimeoutError, ValueError)) else ""
        print(f"Durability proof failed: {type(exc).__name__}: {detail}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
