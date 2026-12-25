#!/usr/bin/env python3
"""Select an explicitly configured, currently authorized Hub writer.

The caller supplies named credentials through HF_CANDIDATE_* variables. This
helper never includes their values in its receipt or ordinary standard output.
The selected value is never a job output. The selected secret name may be
reported separately so a reusable workflow can use dynamic secret selection.
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA = "szl.hf-publication-routing/v1"
REPOSITORIES = (
    "SZLHOLDINGS/vertical-services",
    "SZLHOLDINGS/szl-model-inference-lab",
)
DEFAULT_CANDIDATES = ("HF_WRITE_TOKEN", "HF_TOKEN", "HF_ORG_TOKEN", "HF_ORG_TOKEN1")


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def resolve_writer(
    api_factory: Any,
    candidates: dict[str, str],
    *,
    repositories: tuple[str, ...] = REPOSITORIES,
    source_revision: str,
    dataset: str | None = None,
) -> tuple[str | None, dict[str, Any]]:
    """Return the selected secret name and a value-free authorization receipt."""
    attempts: list[dict[str, Any]] = []
    for name, token in candidates.items():
        if not token.strip():
            continue
        try:
            api = api_factory(token)
            identity = api.whoami()
            for repository in repositories:
                # auth_check is an authorization assertion, not an identity response.
                api.auth_check(repo_id=repository, repo_type="space", write=True)
                if repository == repositories[0]:
                    api.get_space_secrets(repository)
            if dataset:
                # Hub Buckets use their own API; ordinary repo auth_check is not valid.
                next(api.list_bucket_tree(dataset, recursive=False), None)
        except Exception as exc:  # A rejected credential must not prevent a fallback.
            attempts.append({
                "credential_name": name,
                "state": "REJECTED",
                "error_type": type(exc).__name__,
            })
            continue
        attempts.append({
            "credential_name": name,
            "state": "AUTHORIZED",
            "account_type": identity.get("type"),
        })
        receipt = {
            "schema": SCHEMA,
            "state": "LOCAL",
            "source_repository": "szl-holdings/vertical-services",
            "source_revision": source_revision,
            "hf_repository": repositories[0],
            "local_hf_token_available": True,
            "selected_credential_name": name,
            "credential_attempts": attempts,
            "write_authorized_repositories": list(repositories),
            "bucket_read_authorized": dataset,
            "canonical_writer_repository": "szl-holdings/a11oy",
            "canonical_writer_workflow": ".github/workflows/hf-sync.yml",
            "canonical_writer_job": "publish-vertical-flagships",
            "credential_value_recorded": False,
            "mutation_performed_by_router": False,
            "observed_at": _now(),
            "truth_label": "MEASURED",
        }
        return name, receipt
    return None, {
        "schema": SCHEMA,
        "state": "DELEGATED",
        "source_repository": "szl-holdings/vertical-services",
        "source_revision": source_revision,
        "hf_repository": repositories[0],
        "local_hf_token_available": False,
        "selected_credential_name": None,
        "credential_attempts": attempts,
        "write_authorized_repositories": [],
        "canonical_writer_repository": "szl-holdings/a11oy",
        "canonical_writer_workflow": ".github/workflows/hf-sync.yml",
        "canonical_writer_job": "publish-vertical-flagships",
        "credential_value_recorded": False,
        "mutation_performed_by_router": False,
        "observed_at": _now(),
        "truth_label": "MEASURED",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-revision", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--github-env", help="Protected GitHub environment file, never stdout")
    parser.add_argument("--require-writer", action="store_true")
    parser.add_argument("--check-bucket", help="Also require readable Hub Bucket access")
    args = parser.parse_args(argv)

    candidates = {name: os.environ.get(f"HF_CANDIDATE_{name}", "") for name in DEFAULT_CANDIDATES}
    if not any(candidates.values()):
        print("::error::No explicitly named Hub credential was configured", file=sys.stderr)
        return 2

    from huggingface_hub import HfApi

    api_factory = globals().get("HfApi")
    if api_factory is None:
        api_factory = lambda token: HfApi(token=token)  # noqa: E731
    selected, receipt = resolve_writer(
        api_factory, candidates, source_revision=args.source_revision, dataset=args.check_bucket
    )
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.github_env and selected:
        delimiter = "hf_" + secrets.token_hex(24)
        with Path(args.github_env).open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(f"HF_TOKEN<<{delimiter}\n{candidates[selected]}\n{delimiter}\n")
    print(f"Hub writer state: {receipt['state']}; authorization attempts are recorded without credential values.")
    if args.require_writer and not selected:
        print("::error::No configured credential has the required write authorization", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
