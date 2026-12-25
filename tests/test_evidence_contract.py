"""Tests for source-to-decision provenance and continuity-safe replay."""
import hashlib
from dataclasses import replace

import pytest

from deploy.szl_verticals.evidence_contract import (
    ContinuityEvent,
    EventVerificationReceipt,
    SourceObservation,
    VerificationReceipt,
    provenance_envelope,
    replay_continuity,
    sha256_payload,
)


class _Verifier:
    def verify(self, source, payload):
        assert payload
        return VerificationReceipt.for_source("verifier@1", source)


class _EventVerifier:
    def verify_event(self, event, payload):
        assert payload
        return EventVerificationReceipt.for_event("event-verifier@1", event)


def test_unavailable_source_blocks_execution_and_preserves_boundary():
    source = SourceObservation.unavailable("pacer", "maintenance window")
    envelope = provenance_envelope(
        decision_id="matter-1", source=source, model_revision="model@1",
        formula_revision="formula@1", policy_result="REVIEW_REQUIRED",
        approval_required=True, freshness_seconds=None,
    )
    assert envelope["source"]["truth_label"] == "UNAVAILABLE"
    assert envelope["execution_state"] == "BLOCKED_UNAVAILABLE"
    assert envelope["approval_boundary"]["effectors_enabled"] is False


def test_observation_is_hash_addressed_and_revision_bound():
    source = SourceObservation.observed(
        "nyc-pluto", "pluto@2026-10-20", {"bbl": "1000010001", "lot": 1},
        observed_at="2026-10-27T12:00:00+00:00",
    )
    envelope = provenance_envelope(
        decision_id="parcel-1", source=source, model_revision="terra@7",
        formula_revision="formulas@3", policy_result="PASS",
        approval_required=True, freshness_seconds=120,
        execution_state="READY_FOR_REVIEW",
    )
    assert len(source.payload_sha256) == 64
    assert source.truth_label == "REPORTED"
    assert envelope["source"]["verification_state"] == "NOT_VERIFIED"
    assert envelope["execution_state"] == "BLOCKED_UNVERIFIED"
    assert envelope["envelope_sha256"] == provenance_envelope(
        decision_id="parcel-1", source=source, model_revision="terra@7",
        formula_revision="formulas@3", policy_result="PASS",
        approval_required=True, freshness_seconds=120,
        execution_state="READY_FOR_REVIEW",
    )["envelope_sha256"]


def test_replay_deduplicates_and_never_advances_deadline():
    events = [
        ContinuityEvent(
            "f-1", "2026-10-22T01:00:00Z", "filing", {"document": "A"},
            source_id="fixture", source_revision="fixture@1",
            evidence_sha256=hashlib.sha256(b"continuity bytes").hexdigest(),
            payload_sha256=sha256_payload({"document": "A"}),
        ),
        ContinuityEvent(
            "f-2", "2026-10-23T01:00:00Z", "filing", {"document": "B"},
            source_id="fixture", source_revision="fixture@1",
            evidence_sha256=hashlib.sha256(b"continuity bytes").hexdigest(),
            payload_sha256=sha256_payload({"document": "B"}),
        ),
    ]
    payload = b"continuity bytes"
    source = SourceObservation.observed("fixture", "fixture@1", payload)
    result = replay_continuity(
        prior_event_ids=["f-1"], incoming=events,
        source_state="OBSERVED", deadline_state="OPEN",
        source=source, source_payload=payload, verifier=_Verifier(),
        event_verifier=_EventVerifier(),
    )
    assert [item.event_id for item in result.recovered] == ["f-2"]
    assert result.duplicate_event_ids == ("f-1",)
    assert result.deadline_state_changed is False
    unavailable = replay_continuity(
        prior_event_ids=[], incoming=[], source_state="UNAVAILABLE",
        deadline_state="OPEN",
    )
    assert unavailable.source_unavailable is True
    assert unavailable.deadline_state_changed is False

def test_provenance_digest_covers_decision_controls():
    source = SourceObservation.observed(
        "sec", "sec@1", b"filing A", observed_at="2026-10-27T12:00:00+00:00"
    )
    base = provenance_envelope(
        decision_id="d-1", source=source, model_revision="m@1",
        formula_revision="f@1", policy_result="PASS",
        approval_required=True, freshness_seconds=60,
        execution_state="READY_FOR_REVIEW", verifier=_Verifier(),
        source_payload=b"filing A",
    )
    changed = provenance_envelope(
        decision_id="d-1", source=source, model_revision="m@1",
        formula_revision="f@1", policy_result="PASS",
        approval_required=False, freshness_seconds=120,
        execution_state="NOT_EXECUTED", verifier=_Verifier(),
        source_payload=b"filing A",
    )
    assert base["envelope_sha256"] != changed["envelope_sha256"]


def test_independent_verifier_is_required_for_execution():
    source = SourceObservation.observed(
        "sec", "sec@1", b"filing bytes", observed_at="2026-10-27T12:00:00+00:00",
    )
    envelope = provenance_envelope(
        decision_id="d-verified", source=source, model_revision="m@1",
        formula_revision="f@1", policy_result="PASS", approval_required=True,
        freshness_seconds=60, execution_state="READY_FOR_REVIEW", verifier=_Verifier(),
        source_payload=b"filing bytes",
    )
    assert envelope["execution_state"] == "READY_FOR_REVIEW"
    assert envelope["source"]["verification_state"] == "VERIFIED"
    assert envelope["source"]["payload_bytes_reverified"] is True

    blocked = provenance_envelope(
        decision_id="d-unverified", source=source, model_revision="m@1",
        formula_revision="f@1", policy_result="PASS", approval_required=True,
        freshness_seconds=60, execution_state="READY_FOR_REVIEW",
    )
    assert blocked["execution_state"] == "BLOCKED_UNVERIFIED"

    class WrongDigestVerifier:
        def verify(self, source, payload):
            other = SourceObservation.observed("other", "other@1", b"other bytes")
            return VerificationReceipt.for_source("verifier@1", other)

    mismatched = provenance_envelope(
        decision_id="d-mismatch", source=source, model_revision="m@1",
        formula_revision="f@1", policy_result="PASS", approval_required=True,
        freshness_seconds=60, execution_state="READY_FOR_REVIEW",
        verifier=WrongDigestVerifier(), source_payload=b"filing bytes",
    )
    assert mismatched["execution_state"] == "BLOCKED_UNVERIFIED"

    original = source

    class StaticReceiptVerifier:
        def verify(self, _source, _payload):
            return VerificationReceipt.for_source("verifier@1", original)

    other_source = SourceObservation.observed("other", "other@1", b"filing bytes")
    reused = provenance_envelope(
        decision_id="d-reused", source=other_source, model_revision="m@1",
        formula_revision="f@1", policy_result="PASS", approval_required=True,
        freshness_seconds=60, execution_state="READY_FOR_REVIEW",
        verifier=StaticReceiptVerifier(), source_payload=b"filing bytes",
    )
    assert reused["execution_state"] == "BLOCKED_UNVERIFIED"


def test_unavailable_replay_does_not_recover_new_events():
    event = ContinuityEvent("f-new", "2026-10-24T01:00:00Z", "filing", {})
    result = replay_continuity(
        prior_event_ids=[], incoming=[event], source_state="UNAVAILABLE",
        deadline_state="OPEN",
    )
    assert result.recovered == ()
    assert result.source_unavailable is True
    assert result.deadline_state_changed is False


def test_replay_requires_verified_bytes_not_asserted_observed_state():
    event = ContinuityEvent("f-unverified", "2026-10-24T01:00:00Z", "filing", {})
    result = replay_continuity(
        prior_event_ids=[], incoming=[event], source_state="OBSERVED",
        deadline_state="OPEN",
    )
    assert result.recovered == ()
    assert result.source_unavailable is True


def test_replay_rejects_unbound_event_even_with_verified_source():
    payload = b"bound bytes"
    source = SourceObservation.observed("fixture", "fixture@1", payload)
    event = ContinuityEvent("f-unbound", "2026-10-24T01:00:00Z", "filing", {})
    result = replay_continuity(
        prior_event_ids=[], incoming=[event], source_state="OBSERVED",
        deadline_state="OPEN", source=source, source_payload=payload,
        verifier=_Verifier(),
    )
    assert result.recovered == ()
    assert result.source_unavailable is False


def test_replay_rejects_event_payload_tampering():
    source_payload = b"bound bytes"
    source = SourceObservation.observed("fixture", "fixture@1", source_payload)
    original_payload = {"document": "original"}
    original_hash = sha256_payload(original_payload)
    tampered = ContinuityEvent(
        "f-tampered", "2026-10-24T01:00:00Z", "filing", {"document": "tampered"},
        source_id="fixture", source_revision="fixture@1",
        evidence_sha256=source.payload_sha256, payload_sha256=original_hash,
    )
    result = replay_continuity(
        prior_event_ids=[], incoming=[tampered], source_state="OBSERVED",
        deadline_state="OPEN", source=source, source_payload=source_payload,
        verifier=_Verifier(), event_verifier=_EventVerifier(),
    )
    assert result.recovered == ()


def test_replay_rejects_event_metadata_tampering():
    source_payload = b"bound bytes"
    source = SourceObservation.observed("fixture", "fixture@1", source_payload)
    payload = {"document": "original"}
    original = ContinuityEvent(
        "f-metadata", "2026-10-24T01:00:00Z", "filing", payload,
        source_id="fixture", source_revision="fixture@1",
        evidence_sha256=source.payload_sha256, payload_sha256=sha256_payload(payload),
    )

    class StaticEventVerifier:
        def verify_event(self, _event, _payload):
            return EventVerificationReceipt.for_event("event-verifier@1", original)

    for changes in ({"event_time": "2026-10-25T01:00:00Z"}, {"kind": "other"}):
        tampered = replace(original, **changes)
        result = replay_continuity(
            prior_event_ids=[], incoming=[tampered], source_state="OBSERVED",
            deadline_state="OPEN", source=source, source_payload=source_payload,
            verifier=_Verifier(), event_verifier=StaticEventVerifier(),
        )
        assert result.recovered == (), changes


def test_verification_receipt_rejects_null_digests():
    with pytest.raises(ValueError):
        VerificationReceipt(
            verifier_revision="verifier@1",
            source_id="sec",
            source_revision="sec@1",
            observed_at="2026-10-27T12:00:00+00:00",
            receipt_sha256=None,
            payload_sha256="a" * 64,
        )
