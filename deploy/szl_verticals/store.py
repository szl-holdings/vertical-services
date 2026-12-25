"""Bounded SQLite observation ledger for the SZL vertical fabric."""
from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol, Sequence

from szl_verticals.replay_store import REPLAY_SCHEMA, ReplayStoreMixin
from szl_verticals.briefs import BRIEF_SCHEMA, BriefStoreMixin

_LOGGER = logging.getLogger(__name__)

# Fixed public value for a failed store. Raw exception detail never leaves
# the process through status(); it is kept in ``_error_detail`` and the log.
STORE_UNAVAILABLE = "STORE_UNAVAILABLE"


class DurabilityVerifier(Protocol):
    def verify(
        self, *, store_path: str, proof_sha256: str, source_revision: str
    ) -> bool: ...


class ObservationStore(ReplayStoreMixin, BriefStoreMixin):
    """Small bounded observation ledger.

    The default path is an ephemeral file. A persistent claim is emitted only
    when the operator explicitly sets SZL_STATE_PATH and
    SZL_STATE_DURABILITY=persistent. This asserts configuration, not verified
    durability of the underlying filesystem.

    The store owns the clock that times evidence assessments and withdrawals.
    It is read only inside the replay write transaction; callers cannot pass
    a time in. Tests inject a deterministic clock here.
    """

    def __init__(self, *, clock: Callable[[], float] = time.time) -> None:
        if not callable(clock):
            raise TypeError("clock must be a zero-argument callable")
        self._clock = clock
        configured = os.environ.get("SZL_STATE_PATH", "").strip()
        self.path = Path(configured or "/tmp/szl-vertical-services.sqlite3")
        self.durability = (
            "PERSISTENT_CONFIGURED"
            if configured and os.environ.get("SZL_STATE_DURABILITY", "").strip().lower() == "persistent"
            else "EPHEMERAL_FILE"
        )
        self._lock = threading.RLock()
        self._last_durability_check = 0.0
        self._durability_cache = False
        self._durability_cache_revision: str | None = None
        self._last_write_probe = 0.0
        self._write_probe_ok = False
        self.error: str | None = None
        self._error_detail: str | None = None
        # A proof digest is only a record until a trusted verifier binds it to
        # this exact store path and source revision.  No verifier is configured
        # by default, so persistence remains unproven.
        self.durability_verifier: DurabilityVerifier | None = None
        self.durability_proof_sha256: str | None = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with closing(self._connect()) as connection:
                connection.executescript(
                    """
                    PRAGMA journal_mode=WAL;
                    PRAGMA synchronous=NORMAL;
                    CREATE TABLE IF NOT EXISTS connector_observations (
                        receipt_id TEXT PRIMARY KEY,
                        vertical TEXT NOT NULL,
                        connector_id TEXT NOT NULL,
                        session_scope TEXT NOT NULL,
                        query_hash TEXT NOT NULL,
                        observed_at REAL NOT NULL,
                        expires_at REAL NOT NULL,
                        source_url TEXT NOT NULL,
                        http_status INTEGER NOT NULL,
                        payload_sha256 TEXT NOT NULL,
                        summary_json TEXT NOT NULL,
                        truth_label TEXT NOT NULL,
                        state TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_connector_cache
                    ON connector_observations(vertical, connector_id, session_scope, query_hash, expires_at);
                    CREATE INDEX IF NOT EXISTS idx_connector_evidence
                    ON connector_observations(vertical, session_scope, payload_sha256, observed_at DESC);
                    CREATE INDEX IF NOT EXISTS idx_connector_recent
                    ON connector_observations(vertical, session_scope, observed_at DESC);
                    """
                )
                connection.executescript(REPLAY_SCHEMA)
                connection.executescript(BRIEF_SCHEMA)
                connection.commit()
        except (OSError, sqlite3.Error) as exc:
            self._error_detail = f"{type(exc).__name__}: {exc}"
            self.error = STORE_UNAVAILABLE
            _LOGGER.error("observation store unavailable: %s", self._error_detail)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=5.0)
        connection.row_factory = sqlite3.Row
        return connection

    def record_durability_proof(self, proof_sha256: str) -> None:
        """Record a proof digest without treating it as verification.

        This is an internal release-process method, not an HTTP endpoint.  A
        separate trusted verifier must validate the proof against this store's
        path and the exact source revision before readiness can use it.
        """

        if re.fullmatch(r"[0-9a-f]{64}", proof_sha256) is None:
            raise ValueError("durability proof must be a lowercase SHA-256 digest")
        self.durability_proof_sha256 = proof_sha256

    def refresh_durability_proof(self) -> bool:
        """Refresh failed or absent proofs; valid cached proofs are inexpensive."""
        verifier = self.durability_verifier
        refresh = getattr(verifier, "refresh", None)
        if not callable(refresh):
            return False
        try:
            return refresh(
                store_path=str(self.path),
                source_revision=os.environ.get("SZL_SOURCE_REVISION", "").strip().lower(),
            ) is True
        except Exception:
            return False

    def durability_assessment(self, *, max_age: float = 2.0) -> bool:
        """Single-flight, short-lived assessment keyed by receipt fingerprint."""
        verifier = self.durability_verifier
        revision = os.environ.get("SZL_SOURCE_REVISION", "").strip().lower()
        fingerprint = getattr(verifier, "receipt_fingerprint", lambda: None)()
        now = time.monotonic()
        if (
            fingerprint is not None
            and fingerprint == self._durability_cache_revision
            and now - self._last_durability_check < max_age
        ):
            return self._durability_cache
        with self._lock:
            now = time.monotonic()
            if (
                fingerprint is not None
                and fingerprint == self._durability_cache_revision
                and now - self._last_durability_check < max_age
            ):
                return self._durability_cache
            verified = False
            try:
                if verifier is not None and re.fullmatch(r"[0-9a-f]{40}", revision):
                    refresh = getattr(verifier, "refresh", None)
                    if callable(refresh):
                        verified = refresh(store_path=str(self.path), source_revision=revision) is True
                    else:
                        proof = self.durability_proof_sha256
                        verified = proof is not None and verifier.verify(
                            store_path=str(self.path), proof_sha256=proof, source_revision=revision,
                        ) is True
            except Exception:
                verified = False
            self._durability_cache = verified
            self._durability_cache_revision = fingerprint
            self._last_durability_check = now
            return verified

    def verify_durability(self) -> bool:
        """Return true only after the bound verifier accepts this proof."""

        verifier = self.durability_verifier
        proof = self.durability_proof_sha256
        source_revision = os.environ.get("SZL_SOURCE_REVISION", "").strip().lower()
        if (
            verifier is None
            or proof is None
            or re.fullmatch(r"[0-9a-f]{40}", source_revision) is None
        ):
            return False
        try:
            return verifier.verify(
                store_path=str(self.path),
                proof_sha256=proof,
                source_revision=source_revision,
            ) is True
        except Exception:
            return False

    def _writable_now(self) -> bool:
        """Probe a real write transaction, then roll it back without new evidence."""
        now = time.monotonic()
        if self.error is not None:
            return False
        if self._write_probe_ok and now - self._last_write_probe < 2.0:
            return True
        with self._lock:
            now = time.monotonic()
            if self._write_probe_ok and now - self._last_write_probe < 2.0:
                return True
            try:
                with closing(self._connect()) as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    connection.execute(
                        "CREATE TABLE IF NOT EXISTS store_write_probes (id INTEGER PRIMARY KEY)"
                    )
                    connection.execute("INSERT INTO store_write_probes DEFAULT VALUES")
                    connection.rollback()
                # A successful probe must not erase an existing store error;
                # established failures remain fail-closed until restart.
                self._write_probe_ok = True
                self._last_write_probe = now
                return True
            except (OSError, sqlite3.Error) as exc:
                self._error_detail = f"{type(exc).__name__}: {exc}"
                self.error = STORE_UNAVAILABLE
                self._write_probe_ok = False
                self._last_write_probe = now
                return False

    def status(self) -> dict[str, Any]:
        writable = self._writable_now()
        return {
            "writable": writable,
            "durability": self.durability if writable else "UNAVAILABLE",
            "configured_path": bool(os.environ.get("SZL_STATE_PATH", "").strip()),
            "persistent_claim_explicit": self.durability == "PERSISTENT_CONFIGURED",
            "error": None if self.error is None else STORE_UNAVAILABLE,
        }

    def put(self, receipt: Mapping[str, Any], summary: Mapping[str, Any]) -> None:
        if self.error:
            raise RuntimeError(STORE_UNAVAILABLE)
        serialized = json.dumps(summary, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        if len(serialized.encode("utf-8")) > 512_000:
            raise RuntimeError("normalized connector summary exceeds 512000 bytes")
        with self._lock, closing(self._connect()) as connection:
            connection.execute(
                """
                INSERT OR REPLACE INTO connector_observations
                (receipt_id, vertical, connector_id, session_scope, query_hash,
                 observed_at, expires_at, source_url, http_status, payload_sha256,
                 summary_json, truth_label, state)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    receipt["receipt_id"],
                    receipt["vertical"],
                    receipt["connector_id"],
                    receipt["session_scope"],
                    receipt["query_hash"],
                    receipt["observed_at"],
                    receipt["expires_at"],
                    receipt["source_url"],
                    receipt["http_status"],
                    receipt["payload_sha256"],
                    serialized,
                    receipt["truth_label"],
                    receipt["state"],
                ),
            )
            self._invalidate_changed_payload(connection, receipt["vertical"],
                                             receipt["session_scope"], receipt["payload_sha256"])
            connection.commit()

    def cached(
        self,
        *,
        vertical: str,
        connector_id: str,
        session_scope: str,
        query_hash: str,
    ) -> dict[str, Any] | None:
        if self.error:
            return None
        with self._lock, closing(self._connect()) as connection:
            row = connection.execute(
                """
                SELECT *, EXISTS (SELECT 1 FROM evidence_withdrawals w
                    WHERE w.vertical=connector_observations.vertical
                      AND w.session_scope=connector_observations.session_scope
                      AND w.payload_sha256=connector_observations.payload_sha256) AS withdrawn
                FROM connector_observations
                WHERE vertical=? AND connector_id=? AND session_scope=? AND query_hash=?
                ORDER BY observed_at DESC, receipt_id ASC LIMIT 1
                """,
                (vertical, connector_id, session_scope, query_hash),
            ).fetchone()
        if (row is None or row["withdrawn"] or row["state"] != "OBSERVED"
                or not row["observed_at"] <= time.time() < row["expires_at"]):
            return None
        result = dict(row)
        result["summary"] = json.loads(result.pop("summary_json"))
        return result

    def recent(self, *, vertical: str, session_scope: str, limit: int = 25) -> list[dict[str, Any]]:
        if self.error:
            return []
        with self._lock, closing(self._connect()) as connection:
            rows = connection.execute(
                """
                SELECT receipt_id, connector_id, observed_at, source_url, http_status,
                       payload_sha256, truth_label, state, summary_json,
                       EXISTS (SELECT 1 FROM evidence_withdrawals w
                         WHERE w.vertical=connector_observations.vertical
                           AND w.session_scope=connector_observations.session_scope
                           AND w.payload_sha256=connector_observations.payload_sha256) AS withdrawn
                FROM connector_observations
                WHERE vertical=? AND session_scope=?
                ORDER BY observed_at DESC LIMIT ?
                """,
                (vertical, session_scope, max(1, min(limit, 100))),
            ).fetchall()
        output: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            # Memory keeps the caller's own history but never presents a
            # withdrawn payload as plain OBSERVED evidence.
            item["withdrawn"] = bool(item["withdrawn"])
            item["summary"] = json.loads(item.pop("summary_json"))
            output.append(item)
        return output

    def resolve_payloads(
        self, *, vertical: str, session_scope: str, payload_digests: Sequence[str],
        max_summary_bytes: int = 128_000,
    ) -> list[dict[str, Any]]:
        if (not isinstance(vertical, str) or not vertical
                or not isinstance(session_scope, str) or not session_scope
                or isinstance(payload_digests, (str, bytes)) or len(payload_digests) > 64
                or any(not isinstance(item, str) or re.fullmatch(r"[0-9a-f]{64}", item) is None
                       for item in payload_digests)
                or type(max_summary_bytes) is not int or not 1 <= max_summary_bytes <= 128_000):
            raise ValueError("invalid bounded evidence lookup")
        if self.error:
            raise RuntimeError("evidence store unavailable")
        try:
            with self._lock, closing(self._connect()) as connection:
                connection.execute("BEGIN")
                connection.execute("SELECT receipt_id FROM connector_observations LIMIT 0")
                result: list[dict[str, Any]] = []
                for digest in sorted(set(payload_digests)):
                    row = connection.execute(
                        """
                        SELECT receipt_id, vertical, connector_id, session_scope, query_hash,
                               observed_at, expires_at, source_url, http_status, payload_sha256,
                               truth_label, state,
                               EXISTS (SELECT 1 FROM evidence_withdrawals w
                                 WHERE w.vertical=connector_observations.vertical
                                   AND w.session_scope=connector_observations.session_scope
                                   AND w.payload_sha256=connector_observations.payload_sha256) AS withdrawn,
                               CASE WHEN length(CAST(summary_json AS BLOB)) <= ?
                                    THEN summary_json ELSE NULL END AS summary_json
                        FROM connector_observations
                        WHERE vertical=? AND session_scope=? AND payload_sha256=?
                        ORDER BY observed_at DESC, receipt_id ASC LIMIT 1
                        """,
                        (max_summary_bytes, vertical, session_scope, digest),
                    ).fetchone()
                    if row is not None:
                        result.append(dict(row))
                return result
        except (OSError, sqlite3.Error) as exc:
            raise RuntimeError("evidence store unavailable") from exc

    def counts(self, *, vertical: str, session_scope: str | None = None) -> dict[str, int]:
        if self.error:
            return {"observations": 0, "connectors_observed": 0}
        now = self._clock()
        where = "vertical=? AND observed_at <= ? AND expires_at > ?"
        params: list[Any] = [vertical, now, now]
        if session_scope is not None:
            where += " AND session_scope=?"
            params.append(session_scope)
        # A historical row is not live evidence after expiry or withdrawal.
        where += """
            AND NOT EXISTS (
                SELECT 1 FROM evidence_withdrawals w
                WHERE w.vertical=connector_observations.vertical
                  AND w.session_scope=connector_observations.session_scope
                  AND w.payload_sha256=connector_observations.payload_sha256
            )
        """
        with self._lock, closing(self._connect()) as connection:
            row = connection.execute(
                f"""
                SELECT COUNT(*) AS observations,
                       COUNT(DISTINCT connector_id) AS connectors_observed
                FROM connector_observations
                WHERE {where} AND state='OBSERVED'
                """,
                params,
            ).fetchone()
        return {
            "observations": int(row["observations"]),
            "connectors_observed": int(row["connectors_observed"]),
        }


STORE = ObservationStore()

# Optional provider-bound proof; absence or invalidity remains unverified.
from szl_verticals.durability import configure_store_durability

configure_store_durability(STORE)
