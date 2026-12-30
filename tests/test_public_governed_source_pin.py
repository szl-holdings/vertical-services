"""Reviewed source/template identity using a public snapshot and synthetic replies.

No live inference is performed and unsigned consistency grants no authority.
"""
from __future__ import annotations

import asyncio

import pytest
from fastapi import HTTPException

from governed_fixtures import identity, reply, reseal
from test_evidence_resolution import SCOPE, ledger
from test_intelligence_evidence_admission import runtime
from test_public_governed_integration import governed_runtime, install_provider, request
from szl_verticals import public_governed_khipu as k


REVIEWED_SOURCE = "d6ea55bd995a29e6fd0d68e03f8ddbb2cf17231e"
PREVIOUS_SOURCE = "1ece0d342319c1204c0391a4b445171341275f28"


def test_reviewed_health_and_template_match_without_granting_authority():
    contract, health = identity(k)
    assert health["source_revision"] == REVIEWED_SOURCE
    identity_receipt = k.verify_identity(contract, health)
    assert identity_receipt["source_revision"] == REVIEWED_SOURCE
    assert identity_receipt["authenticity_established"] is False

    value = reply(k)
    value["model"]["template_revision"] = REVIEWED_SOURCE
    output, verification = k.verify_reply(reseal(k, value), k.payload(k.SYSTEM, k.PROMPT))
    assert output == value["output"]
    assert verification["source_revision"] == REVIEWED_SOURCE
    assert verification["authenticity_established"] is False
    assert verification["authority_state"] == "NO_ACTION_AUTHORITY"
    assert verification["training_admission"] == "NOT_ADMITTED"
    assert verification["executed"] is False


def test_previous_source_is_rejected_before_inference(governed_runtime, monkeypatch):
    r = governed_runtime
    seen, health = install_provider(r, monkeypatch)
    health["source_revision"] = PREVIOUS_SOURCE
    with pytest.raises(HTTPException) as error:
        asyncio.run(r.vertical_intelligence_invoke("lyte", request(r), SCOPE))
    assert error.value.status_code == 502
    assert seen == [("GET", k.CONTRACT_URL), ("GET", k.HEALTH_URL)]


def test_previous_template_is_rejected_even_with_consistent_unsigned_hashes():
    value = reply(k)
    value["model"]["template_revision"] = PREVIOUS_SOURCE
    with pytest.raises(HTTPException) as error:
        k.verify_reply(reseal(k, value), k.payload(k.SYSTEM, k.PROMPT))
    assert error.value.status_code == 502
