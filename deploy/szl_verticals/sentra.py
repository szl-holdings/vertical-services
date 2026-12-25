"""Sentra deny-by-default policy engine and signed verdict receipts.

The request body describes an action and exact evidence references.  Identity,
tenant, policy binding, risk, and evidence state are derived by the server; a
caller can never assert its way to an ALLOW.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Any, Deque, Dict, List
from urllib.parse import unquote

from fastapi import APIRouter, Query
from pydantic import Field, field_validator

from .connector_specs import CONNECTORS
from .core import STATE_LOCK, Principal, PrincipalScope, SessionScope, StrictModel
from .evidence import resolve_evidence
from .evidence_contract import sha256_payload
from .store import STORE

# ----------------------------- sentra -------------------------------------
sentra = APIRouter(prefix="/sentra", tags=["sentra"])
_SENTRA_SECRET = os.environ.get("SENTRA_SIGNING_KEY", "").strip()
SENTRA_KEY_SOURCE = "env" if _SENTRA_SECRET else "ephemeral-dev"
SENTRA_KEY = (_SENTRA_SECRET or secrets.token_hex(32)).encode("utf-8")
VERDICTS: Dict[str, Deque[Dict[str, Any]]] = defaultdict(lambda: deque(maxlen=500))
VERDICT_SCOPES: Deque[str] = deque()
RATE: Dict[tuple[str, str], Deque[float]] = defaultdict(lambda: deque(maxlen=120))
RATE_SCOPES: Deque[tuple[str, str]] = deque()
MAX_STATE_SCOPES = 1024

SENTRA_POLICY_REVISION = "sentra-policy-v2-review-1"
SENTRA_RISK_THRESHOLD = 0.75
DESTRUCTIVE_ACTIONS = frozenset({"delete", "purge", "drop"})
READ_ACTIONS = frozenset({"read", "get", "list", "view"})
_EVIDENCE_DIGEST = re.compile(r"^[0-9a-f]{64}$")


class EvaluateRequest(StrictModel):
    action: str = Field(..., min_length=1, max_length=128)
    resource: str = Field(..., min_length=1, max_length=512)
    # References are resolved against the server's session-scoped ledger.  They
    # are not evidence contents and are never trusted as source assertions.
    evidence_sha256: List[str] = Field(default_factory=list, max_length=32)

    @field_validator("evidence_sha256")
    @classmethod
    def _exact_evidence_references(cls, value: List[str]) -> List[str]:
        if any(_EVIDENCE_DIGEST.fullmatch(item) is None for item in value):
            raise ValueError("evidence references must be lowercase SHA-256 digests")
        if len(value) != len(set(value)):
            raise ValueError("evidence references must be unique")
        return value


@dataclass(frozen=True)
class _GateContext:
    request: EvaluateRequest
    principal: Principal | None
    policy_valid: bool
    risk_score: float | None
    evidence_ready: bool
    evidence_state: str


def _normalized_resource(value: str) -> str | None:
    """Normalize a resource without permitting traversal or ambiguous paths."""

    if not isinstance(value, str) or any(ord(char) < 32 for char in value):
        return None
    decoded = value.strip()
    for _ in range(8):
        next_decoded = unquote(decoded)
        if next_decoded == decoded:
            break
        decoded = next_decoded
    else:
        return None
    if (
        "%" in decoded
        or "\\" in decoded
        or "?" in decoded
        or "#" in decoded
        or any(ord(char) < 32 for char in decoded)
    ):
        return None
    # Colon is a resource separator as well as a path separator for this check.
    if any(part in {".", ".."} for part in decoded.replace(":", "/").split("/")):
        return None
    return decoded


def _resource_allowed(resource: str, principal: Principal | None) -> bool:
    """Check a server-issued resource boundary, never a caller tenant claim."""

    if principal is None:
        return False
    candidate = _normalized_resource(resource)
    if candidate is None:
        return False
    for issued in principal.resource_prefixes:
        prefix = _normalized_resource(issued)
        if prefix is None:
            continue
        prefix = prefix.rstrip("/:")
        if not prefix:
            continue
        if (
            candidate == prefix
            or candidate.startswith(prefix + "/")
            or candidate.startswith(prefix + ":")
        ):
            return True
    return False


GATES = (
    ("g1_actor_present", lambda c: bool(c.principal and c.principal.subject.strip())),
    ("g2_action_present", lambda c: bool(c.request.action.strip())),
    (
        "g3_resource_scoped",
        lambda c: (
            ("/" in c.request.resource or ":" in c.request.resource)
            and _resource_allowed(c.request.resource, c.principal)
        ),
    ),
    (
        "g4_authenticated",
        lambda c: c.principal is not None and c.policy_valid,
    ),
    (
        "g5_tier_allowed",
        lambda c: (
            c.principal is not None
            and c.policy_valid
            and c.principal.tier in {"operator", "admin", "service"}
        ),
    ),
    (
        "g6_risk_threshold",
        lambda c: c.risk_score is not None and c.risk_score < SENTRA_RISK_THRESHOLD,
    ),
    ("g7_evidence_cited", lambda c: c.evidence_ready),
    (
        "g8_read_only_unattended",
        lambda c: c.request.action.strip().lower() in READ_ACTIONS,
    ),
)


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _principal_scope(
    session: str,
    principal: Principal | None,
    vertical: str = "sentra",
) -> str:
    """Bind verdict history to vertical, session, tenant, and principal."""

    if principal is None:
        return f"{vertical}:{session}:unauthenticated"
    return (
        f"{vertical}:{session}:{_digest(principal.tenant)}:"
        f"{_digest(principal.subject)}"
    )


def _register_scope(
    registry: Dict[Any, Any],
    order: Deque[Any],
    scope: Any,
) -> None:
    """Keep the number of caller-influenced state scopes bounded."""

    if scope in registry:
        return
    if len(registry) >= MAX_STATE_SCOPES:
        oldest = order.popleft() if order else next(iter(registry))
        registry.pop(oldest, None)
    order.append(scope)
    # The caller initializes the defaultdict value immediately after registration.


def _rate_scope(vertical: str, principal: Principal | None) -> str:
    if principal is None:
        return f"{vertical}:anonymous"
    return f"{vertical}:{_digest(principal.tenant)}:{_digest(principal.subject)}"


def _rate_ok(
    vertical: str,
    principal: Principal | None,
    limit: int = 60,
    window: float = 60.0,
) -> bool:
    now = time.time()
    key = (vertical, _rate_scope(vertical, principal))
    with STATE_LOCK:
        _register_scope(RATE, RATE_SCOPES, key)
        hits = RATE[key]
        while hits and now - hits[0] >= window:
            hits.popleft()
        allowed = len(hits) < limit
        hits.append(now)
        return allowed


def _sentra_receipt(payload: dict[str, Any]) -> dict[str, Any]:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    signature = hmac.new(SENTRA_KEY, canonical.encode("utf-8"), hashlib.sha256).hexdigest()
    return {
        **payload,
        "receipt_id": hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24],
        "signature": signature,
        "signature_alg": "HMAC-SHA256",
        "key_source": SENTRA_KEY_SOURCE,
    }


def _server_policy(
    request: EvaluateRequest,
    principal: Principal | None,
    session: str,
) -> tuple[dict[str, Any], bool, float | None]:
    """Build the only policy snapshot used by the gates.

    Risk is a deterministic server-side action-class model, not a caller-provided
    score.  A principal must name the exact policy revision this engine implements.
    """

    policy_valid = (
        principal is not None
        and principal.policy_revision == SENTRA_POLICY_REVISION
        and principal.session_scope_sha256 == session
    )
    action = request.action.strip().lower()
    if not policy_valid:
        risk_score = None
    elif action in READ_ACTIONS:
        risk_score = 0.1
    else:
        # Writes, destructive actions, and unknown action classes all require
        # offline approval; none can pass the unattended risk gate.
        risk_score = 1.0
    snapshot = {
        "revision": SENTRA_POLICY_REVISION,
        "state": "BOUND" if policy_valid else "UNBOUND",
        "session_binding": (
            "BOUND"
            if principal is not None and principal.session_scope_sha256 == session
            else "UNBOUND"
        ),
        "risk_threshold": SENTRA_RISK_THRESHOLD,
        "risk_score": risk_score,
        "risk_basis": "SERVER_DETERMINISTIC_ACTION_CLASS",
        "risk_truth_label": "MODELED" if risk_score is not None else "UNAVAILABLE",
        "destructive_actions_require_offline_approval": True,
        "effectors_enabled": False,
        "human_approval_required": True,
    }
    return snapshot, policy_valid, risk_score


def _resolve_evidence(
    request: EvaluateRequest,
    session: str,
    vertical: str,
) -> tuple[Any | None, str, bool]:
    if not request.evidence_sha256:
        return None, "NOT_ATTEMPTED", False
    try:
        snapshot = resolve_evidence(
            STORE,
            vertical=vertical,
            session_scope=session,
            digests=request.evidence_sha256,
            connectors=CONNECTORS,
        )
        ready = snapshot.state == "COMPLETE" and snapshot.fresh_at(time.time())
        return snapshot, snapshot.state, ready
    except (OSError, RuntimeError, TypeError, ValueError):
        # A missing, stale, wrong-scope, or malformed reference is never allowed
        # to become evidence by assertion.  Keep the public reason generic.
        return None, "UNAVAILABLE", False


def _public_evidence(
    snapshot: Any | None,
    request: EvaluateRequest,
    state: str,
    ready: bool,
) -> dict[str, Any]:
    if snapshot is None:
        return {
            "state": state,
            "requested_count": len(request.evidence_sha256),
            "resolved_count": None,
            "unresolved_digests": list(request.evidence_sha256),
            "blockers": ["EVIDENCE_NOT_RESOLVED"] if request.evidence_sha256 else [],
            "ledger_verified": False,
            "independent_verification": "NOT_RUN",
            "verification_scope": "NOT_RESOLVED",
            "source_authentication": "NOT_PERFORMED",
            "payload_bytes_reverified": False,
        }
    return {
        "state": snapshot.state,
        "requested_count": len(request.evidence_sha256),
        "resolved_count": len(json.loads(snapshot.records_json)),
        "unresolved_digests": sorted(
            set(request.evidence_sha256)
            - {item["payload_sha256"] for item in json.loads(snapshot.records_json)}
        ),
        "blockers": list(snapshot.blockers),
        "ledger_verified": ready,
        "independent_verification": "NOT_RUN",
        "verification_scope": "SESSION_AND_VERTICAL_LEDGER_ONLY",
        "source_authentication": "NOT_PERFORMED",
        "payload_bytes_reverified": False,
    }


def _evaluate_gates(context: _GateContext) -> tuple[list[dict[str, Any]], list[str]]:
    traversed: list[dict[str, Any]] = []
    for name, rule in GATES:
        passed = bool(rule(context))
        state = "PASS" if passed else "FAIL"
        if name == "g6_risk_threshold" and context.risk_score is None:
            state = "UNKNOWN"
        elif name == "g7_evidence_cited" and context.request.evidence_sha256 and not passed:
            state = "UNKNOWN" if context.evidence_state in {"PARTIAL", "UNAVAILABLE"} else "FAIL"
        traversed.append({"gate": name, "state": state, "passed": passed})
    return traversed, [item["gate"] for item in traversed if not item["passed"]]


@sentra.get("/healthz")
def sentra_health() -> dict[str, Any]:
    return {
        "status": "ok",
        "service": "sentra",
        "signing_key_source": SENTRA_KEY_SOURCE,
        "gates": len(GATES) + 1,
        "state": "SESSION_ISOLATED_PROCESS_MEMORY",
        "active_sessions": len(VERDICTS),
        "verdict_history": "AUTHENTICATED_PRINCIPAL_SCOPED_BOUNDED_MEMORY",
        "rate_limit_scope": "VERTICAL_PRINCIPAL_OR_SHARED_ANONYMOUS_BUCKET",
        "authentication": "SERVER_VERIFIED_PRINCIPAL_REQUIRED_FOR_READ_REVIEW",
        "effectors_enabled": False,
        "human_approval_required": True,
    }


def evaluate_for_vertical(
    req: EvaluateRequest,
    session: str,
    principal: Principal | None,
    vertical: str,
) -> dict[str, Any]:
    """Internal entry point for canonical verticals; never a route parameter."""

    if vertical not in {"sentra", "killinchu"}:
        raise ValueError("unsupported Sentra policy vertical")
    policy, policy_valid, risk_score = _server_policy(req, principal, session)
    snapshot, evidence_state, evidence_ready = _resolve_evidence(req, session, vertical)
    context = _GateContext(
        request=req,
        principal=principal,
        policy_valid=policy_valid,
        risk_score=risk_score,
        evidence_ready=evidence_ready,
        evidence_state=evidence_state,
    )
    traversed, failed = _evaluate_gates(context)
    rate_passed = _rate_ok(vertical, principal)
    traversed.append({
        "gate": "g9_rate_limit",
        "state": "PASS" if rate_passed else "FAIL",
        "passed": rate_passed,
    })
    if not rate_passed:
        failed.append("g9_rate_limit")
    decision = "ALLOW_READ_REVIEW" if not failed else "DENY"
    payload = {
        "decision": decision,
        "decision_scope": "READ_ONLY_REVIEW_ONLY",
        "authorization": "NOT_GRANTED",
        "vertical": vertical,
        "actor": principal.subject if principal is not None else "UNAUTHENTICATED",
        "principal_id_sha256": _digest(principal.subject) if principal is not None else None,
        "tenant_id_sha256": _digest(principal.tenant) if principal is not None else None,
        "principal_tier": principal.tier if principal is not None else "untrusted",
        "authentication_revision_sha256": (
            _digest(principal.authentication_revision) if principal is not None else None
        ),
        "resource_scope_sha256": (
            sha256_payload(list(principal.resource_prefixes)) if principal is not None else None
        ),
        "action": req.action,
        "resource": req.resource,
        "risk_score": risk_score,
        "risk_truth_label": policy["risk_truth_label"],
        "policy_revision": policy["revision"],
        "policy_state": policy["state"],
        "session_binding_verified": policy["session_binding"] == "BOUND",
        "policy_snapshot_sha256": sha256_payload(policy),
        "evidence": _public_evidence(snapshot, req, evidence_state, evidence_ready),
        "failed_gates": failed,
        "gates_traversed": traversed,
        "timestamp_ns": time.time_ns(),
        "execution_state": "NOT_EXECUTED",
        "effectors_enabled": False,
        "human_approval_required": True,
        "truth_label": "MEASURED",
    }
    receipt = _sentra_receipt(payload)
    if principal is not None and principal.session_scope_sha256 == session:
        scope = _principal_scope(session, principal, vertical)
        with STATE_LOCK:
            _register_scope(VERDICTS, VERDICT_SCOPES, scope)
            VERDICTS[scope].append(receipt)
    return receipt


@sentra.post("/v1/evaluate")
def sentra_evaluate(
    req: EvaluateRequest,
    session: SessionScope,
    principal: PrincipalScope,
) -> dict[str, Any]:
    return evaluate_for_vertical(req, session, principal, "sentra")


@sentra.get("/v1/verdicts")
def sentra_verdicts(
    session: SessionScope,
    principal: PrincipalScope,
    limit: int = Query(50, ge=1, le=200),
) -> dict[str, Any]:
    if principal is None or principal.session_scope_sha256 != session:
        items: list[dict[str, Any]] = []
    else:
        scope = _principal_scope(session, principal, "sentra")
        with STATE_LOCK:
            items = list(VERDICTS.get(scope, ()))[-limit:]
    return {
        "count": len(items),
        "verdicts": items,
        "vertical": "sentra",
        "scope": (
            "PRINCIPAL_BOUND"
            if principal is not None and principal.session_scope_sha256 == session
            else "UNAUTHENTICATED_NO_HISTORY"
        ),
        "truth_label": "MEASURED",
    }
