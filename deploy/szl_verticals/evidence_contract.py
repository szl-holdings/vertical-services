"""Source-to-decision provenance and continuity-safe replay contracts.

These helpers are deliberately provider-neutral.  Hashing a caller-supplied
object only addresses bytes; it does not authenticate a source.  Execution stays
blocked until an injected independent verifier returns a matching receipt.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import re
from typing import Any, Iterable, Mapping, Protocol


TRUTH_LABELS = frozenset({"REPORTED", "MODELED", "MEASURED", "UNAVAILABLE"})
SOURCE_STATES = frozenset({"OBSERVED", "UNAVAILABLE", "STALE", "NOT_ATTEMPTED"})
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_payload(value: Any) -> str:
    """Return a deterministic digest for a JSON-compatible payload."""
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _valid_digest(value: str | None) -> bool:
    return value is None or _SHA256.fullmatch(value) is not None


@dataclass(frozen=True)
class SourceObservation:
    """A raw, hash-addressed observation; never a verification assertion."""

    source_id: str
    source_revision: str
    observed_at: str
    state: str
    truth_label: str
    payload_sha256: str | None = None
    unavailable_reason: str | None = None

    def __post_init__(self) -> None:
        if not self.source_id or not self.source_revision or not self.observed_at:
            raise ValueError("source identity and observation time are required")
        if self.state not in SOURCE_STATES:
            raise ValueError(f"invalid source state: {self.state}")
        if self.truth_label not in TRUTH_LABELS:
            raise ValueError(f"invalid truth label: {self.truth_label}")
        if not _valid_digest(self.payload_sha256):
            raise ValueError("source digest must be lowercase SHA-256")
        if self.state == "OBSERVED":
            if not self.payload_sha256:
                raise ValueError("observed source requires payload_sha256")
            # Verification is supplied separately by an injected verifier.  A
            # raw observation must not upgrade itself to MEASURED.
            if self.truth_label != "REPORTED":
                raise ValueError("raw observed source must be REPORTED")
        else:
            if self.truth_label != "UNAVAILABLE" or self.payload_sha256 is not None:
                raise ValueError("unobserved source must be UNAVAILABLE without a payload")
        if self.state == "UNAVAILABLE" and not self.unavailable_reason:
            raise ValueError("unavailable source requires unavailable_reason")

    @classmethod
    def observed(
        cls,
        source_id: str,
        source_revision: str,
        payload: Any,
        observed_at: str | None = None,
        truth_label: str = "REPORTED",
    ) -> "SourceObservation":
        """Address observed bytes without performing or claiming verification.

        ``bytes`` are hashed directly.  Other JSON-compatible values are hashed
        in canonical form.  No network fetch or source authentication occurs.
        """

        digest = (
            hashlib.sha256(payload).hexdigest()
            if isinstance(payload, bytes)
            else sha256_payload(payload)
        )
        return cls(
            source_id=source_id,
            source_revision=source_revision,
            observed_at=observed_at or datetime.now(timezone.utc).isoformat(),
            state="OBSERVED",
            truth_label=truth_label,
            payload_sha256=digest,
        )

    @classmethod
    def unavailable(
        cls,
        source_id: str,
        reason: str,
        source_revision: str = "UNAVAILABLE",
        observed_at: str | None = None,
    ) -> "SourceObservation":
        return cls(
            source_id=source_id,
            source_revision=source_revision,
            observed_at=observed_at or datetime.now(timezone.utc).isoformat(),
            state="UNAVAILABLE",
            truth_label="UNAVAILABLE",
            unavailable_reason=reason,
        )


@dataclass(frozen=True)
class VerificationReceipt:
    """A verifier receipt bound to one source identity and exact payload."""

    verifier_revision: str
    source_id: str
    source_revision: str
    observed_at: str
    payload_sha256: str
    receipt_sha256: str

    def _basis(self) -> dict[str, str]:
        return {
            "verifier_revision": self.verifier_revision,
            "source_id": self.source_id,
            "source_revision": self.source_revision,
            "observed_at": self.observed_at,
            "payload_sha256": self.payload_sha256,
        }

    def __post_init__(self) -> None:
        if not self.verifier_revision or not self.verifier_revision.strip():
            raise ValueError("verifier revision is required")
        if not self.source_id or not self.source_revision or not self.observed_at:
            raise ValueError("verification receipt must bind source identity and time")
        if (
            not isinstance(self.receipt_sha256, str)
            or _SHA256.fullmatch(self.receipt_sha256) is None
            or not isinstance(self.payload_sha256, str)
            or _SHA256.fullmatch(self.payload_sha256) is None
        ):
            raise ValueError("verification digests must be non-null lowercase SHA-256")
        if self.receipt_sha256 != sha256_payload(self._basis()):
            raise ValueError("verification receipt hash does not cover its contents")

    @classmethod
    def for_source(
        cls, verifier_revision: str, source: SourceObservation
    ) -> "VerificationReceipt":
        basis = {
            "verifier_revision": verifier_revision,
            "source_id": source.source_id,
            "source_revision": source.source_revision,
            "observed_at": source.observed_at,
            "payload_sha256": source.payload_sha256,
        }
        return cls(
            verifier_revision=verifier_revision,
            source_id=source.source_id,
            source_revision=source.source_revision,
            observed_at=source.observed_at,
            payload_sha256=source.payload_sha256 or "",
            receipt_sha256=sha256_payload(basis),
        )


class SourceVerifier(Protocol):
    def verify(
        self, source: SourceObservation, payload: bytes
    ) -> VerificationReceipt: ...


def _verified_receipt(
    source: SourceObservation,
    verifier: SourceVerifier | None,
    source_payload: bytes | None,
) -> VerificationReceipt | None:
    if verifier is None or not isinstance(source_payload, bytes):
        return None
    try:
        # The verifier receives bytes, not just a caller-declared hash.  Bind
        # both the supplied bytes and its receipt to the exact observation.
        if hashlib.sha256(source_payload).hexdigest() != source.payload_sha256:
            return None
        receipt = verifier.verify(source, source_payload)
        if not isinstance(receipt, VerificationReceipt):
            return None
        if (
            receipt.payload_sha256 != source.payload_sha256
            or receipt.source_id != source.source_id
            or receipt.source_revision != source.source_revision
            or receipt.observed_at != source.observed_at
        ):
            return None
        return receipt
    except Exception:
        # A verifier failure is not evidence.  Never expose its internals or
        # convert a failed verification into an executable decision.
        return None


def provenance_envelope(
    *,
    decision_id: str,
    source: SourceObservation,
    model_revision: str,
    formula_revision: str,
    policy_result: str,
    approval_required: bool,
    freshness_seconds: int | None,
    execution_state: str = "NOT_EXECUTED",
    verifier: SourceVerifier | None = None,
    source_payload: bytes | None = None,
) -> dict[str, Any]:
    """Build a decision envelope with an independent verification boundary.

    ``verifier`` and ``source_payload`` must be supplied by the trusted server
    integration, not by the request.  The verifier receives the actual bytes;
    their hash and its receipt must match ``source.payload_sha256``.  Without
    that match, any requested execution state becomes BLOCKED_UNVERIFIED.
    """
    if not decision_id or not model_revision or not formula_revision:
        raise ValueError("decision, model, and formula revisions are required")
    if freshness_seconds is not None and (
        type(freshness_seconds) is not int or freshness_seconds < 0
    ):
        raise ValueError("freshness must be a non-negative integer or None")
    receipt = (
        _verified_receipt(source, verifier, source_payload)
        if source.state == "OBSERVED"
        else None
    )
    if source.state != "OBSERVED":
        execution_state = "BLOCKED_UNAVAILABLE"
    elif receipt is None:
        execution_state = "BLOCKED_UNVERIFIED"
    source_body = {
        "id": source.source_id,
        "revision": source.source_revision,
        "observed_at": source.observed_at,
        "state": source.state,
        "truth_label": source.truth_label,
        "payload_sha256": source.payload_sha256,
        "verification_state": "VERIFIED" if receipt is not None else "NOT_VERIFIED",
        "verifier_revision": receipt.verifier_revision if receipt else None,
        "verification_receipt_sha256": receipt.receipt_sha256 if receipt else None,
        "payload_bytes_reverified": receipt is not None,
    }
    digest_basis = {
        "decision_id": decision_id,
        "source": source_body,
        "model_revision": model_revision,
        "formula_revision": formula_revision,
        "policy_result": policy_result,
        "approval_required": approval_required,
        "freshness_seconds": freshness_seconds,
        "execution_state": execution_state,
    }
    return {
        "schema": "szl.source-to-decision-provenance/v1",
        "decision_id": decision_id,
        "source": {
            **source_body,
            "unavailable_reason": source.unavailable_reason,
        },
        "model_revision": model_revision,
        "formula_revision": formula_revision,
        "policy_result": policy_result,
        "approval_boundary": {
            "required": approval_required,
            "effectors_enabled": False,
        },
        "freshness_seconds": freshness_seconds,
        "execution_state": execution_state,
        "envelope_sha256": sha256_payload(digest_basis),
    }


@dataclass(frozen=True)
class ContinuityEvent:
    event_id: str
    event_time: str
    kind: str
    payload: Mapping[str, Any]
    source_id: str | None = None
    source_revision: str | None = None
    evidence_sha256: str | None = None
    payload_sha256: str | None = None

    def __post_init__(self) -> None:
        binding = (self.source_id, self.source_revision, self.evidence_sha256)
        if any(binding) and not all(binding):
            raise ValueError("continuity event source binding is incomplete")
        if self.evidence_sha256 is not None and not _valid_digest(self.evidence_sha256):
            raise ValueError("continuity evidence digest must be lowercase SHA-256")
        if self.payload_sha256 is not None and not _valid_digest(self.payload_sha256):
            raise ValueError("continuity payload digest must be lowercase SHA-256")


@dataclass(frozen=True)
class EventVerificationReceipt:
    """An independent verifier receipt for one exact continuity event."""

    verifier_revision: str
    event_id: str
    event_time: str
    kind: str
    event_payload_sha256: str
    source_id: str
    source_revision: str
    evidence_sha256: str
    receipt_sha256: str

    def _basis(self) -> dict[str, str]:
        return {
            "verifier_revision": self.verifier_revision,
            "event_id": self.event_id,
            "event_time": self.event_time,
            "kind": self.kind,
            "event_payload_sha256": self.event_payload_sha256,
            "source_id": self.source_id,
            "source_revision": self.source_revision,
            "evidence_sha256": self.evidence_sha256,
        }

    def __post_init__(self) -> None:
        if not self.verifier_revision or not self.event_id or not self.event_time or not self.kind:
            raise ValueError("event verifier, ID, time, and kind are required")
        if not self.source_id or not self.source_revision or not self.evidence_sha256:
            raise ValueError("event receipt must bind its source and evidence")
        for value in (
            self.event_payload_sha256,
            self.evidence_sha256,
            self.receipt_sha256,
        ):
            if not isinstance(value, str) or _SHA256.fullmatch(value) is None:
                raise ValueError("event receipt digests must be lowercase SHA-256")
        if self.receipt_sha256 != sha256_payload(self._basis()):
            raise ValueError("event receipt hash does not cover its contents")

    @classmethod
    def for_event(
        cls, verifier_revision: str, event: "ContinuityEvent"
    ) -> "EventVerificationReceipt":
        if not event.source_id or not event.source_revision or not event.evidence_sha256:
            raise ValueError("event source binding is required")
        payload_digest = event.payload_sha256 or sha256_payload(event.payload)
        basis = {
            "verifier_revision": verifier_revision,
            "event_id": event.event_id,
            "event_time": event.event_time,
            "kind": event.kind,
            "event_payload_sha256": payload_digest,
            "source_id": event.source_id,
            "source_revision": event.source_revision,
            "evidence_sha256": event.evidence_sha256,
        }
        return cls(
            verifier_revision=verifier_revision,
            event_id=event.event_id,
            event_time=event.event_time,
            kind=event.kind,
            event_payload_sha256=payload_digest,
            source_id=event.source_id,
            source_revision=event.source_revision,
            evidence_sha256=event.evidence_sha256,
            receipt_sha256=sha256_payload(basis),
        )


class ContinuityEventVerifier(Protocol):
    def verify_event(
        self, event: ContinuityEvent, payload: bytes
    ) -> EventVerificationReceipt: ...


def _verified_event_receipt(
    event: ContinuityEvent,
    source: SourceObservation,
    verifier: ContinuityEventVerifier | None,
    payload: bytes,
    event_bytes: bytes,
) -> EventVerificationReceipt | None:
    if verifier is None or event.payload_sha256 != hashlib.sha256(payload).hexdigest():
        return None
    try:
        # The verifier receives both the exact payload bytes and a canonical
        # representation containing event_time, kind, and source binding.
        receipt = verifier.verify_event(event, event_bytes)
        if not isinstance(receipt, EventVerificationReceipt):
            return None
        if (
            receipt.event_id != event.event_id
            or receipt.event_time != event.event_time
            or receipt.kind != event.kind
            or receipt.event_payload_sha256 != event.payload_sha256
            or receipt.source_id != source.source_id
            or receipt.source_revision != source.source_revision
            or receipt.evidence_sha256 != source.payload_sha256
        ):
            return None
        return receipt
    except Exception:
        return None


@dataclass(frozen=True)
class ReplayResult:
    recovered: tuple[ContinuityEvent, ...]
    duplicate_event_ids: tuple[str, ...]
    source_unavailable: bool
    deadline_state_changed: bool


def replay_continuity(
    *,
    prior_event_ids: Iterable[str],
    incoming: Iterable[ContinuityEvent],
    source_state: str,
    deadline_state: str,
    source: SourceObservation | None = None,
    source_payload: bytes | None = None,
    verifier: SourceVerifier | None = None,
    event_verifier: ContinuityEventVerifier | None = None,
) -> ReplayResult:
    """Deduplicate replay without advancing deadlines or using bad sources.

    Recovery requires an OBSERVED source, the same independent byte verification
    boundary used by :func:`provenance_envelope`, and an event bound to that
    source identity and evidence digest.  ``event_verifier`` must also verify
    the canonical event bytes and return an event-bound receipt.  An asserted
    source_state or copied binding fields alone are insufficient.
    """
    if source_state not in SOURCE_STATES:
        raise ValueError(f"invalid source state: {source_state}")
    receipt = (
        _verified_receipt(source, verifier, source_payload)
        if source_state == "OBSERVED"
        and source is not None
        and source.state == "OBSERVED"
        else None
    )
    verified = receipt is not None
    seen = set(prior_event_ids)
    recovered: list[ContinuityEvent] = []
    duplicates: list[str] = []
    for event in incoming:
        if event.event_id in seen:
            duplicates.append(event.event_id)
            continue
        seen.add(event.event_id)
        if (
            verified
            and source is not None
            and event.source_id == source.source_id
            and event.source_revision == source.source_revision
            and event.evidence_sha256 == source.payload_sha256
        ):
            event_payload = _canonical(event.payload).encode("utf-8")
            event_bytes = _canonical({
                "event_id": event.event_id,
                "event_time": event.event_time,
                "kind": event.kind,
                "payload": event.payload,
                "source_id": event.source_id,
                "source_revision": event.source_revision,
                "evidence_sha256": event.evidence_sha256,
                "payload_sha256": event.payload_sha256,
            }).encode("utf-8")
            if _verified_event_receipt(
                event, source, event_verifier, event_payload, event_bytes
            ) is not None:
                recovered.append(event)
        # Unavailable, stale, unverified, unbound, and not-attempted sources can
        # acknowledge duplicate IDs but cannot recover new events or deadlines.
    return ReplayResult(
        tuple(recovered),
        tuple(duplicates),
        not verified,
        False,
    )
