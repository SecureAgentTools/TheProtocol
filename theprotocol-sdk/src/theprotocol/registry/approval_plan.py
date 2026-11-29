"""An approval plan's statements, checked offline (V0678 77-P3).

A plan is one approval of a pinned sequence of acts in an organization's room (the registry's chat approvals, DESIGN "approval
plans"). The registry signs each decision about it with its attestation key:

  theprotocol.chat-approval.decision.v1         the plan's one decision; `request_digest` is the digest of the plan's facts
                                                (its steps among them), so the decision signs the whole sequence
  theprotocol.chat-approval.plan-amendment.v1   one step's act replaced by a new decision; it names the decision it amends
                                                (`decision_digest`), the step, the old act and the new one
  theprotocol.chat-approval.plan-resume.v1      a halted plan resumed; it names the decision it resumes

The format: canonical JSON = json.dumps(doc, sort_keys=True, separators=(",", ":")) (non-ASCII escaped), UTF-8, with "signature" set
to "" while signing; signature = base64 Ed25519 over those bytes; a digest is the sha256 hex of a document's canonical JSON, the
signature included. The registry's key: GET /api/v1/attestations/signing-pubkey (or the read of the approval's room).

verify_plan answers whether every statement verifies and every link holds, and which act each step opens now. A refusal names why:

  not_a_plan     the facts carry no steps (2 to 12)
  malformed      a statement or the key is not what the format says
  signature      a statement does not verify with the key (one byte of it changed, or another key signed it)
  facts          the decision's request_digest is not the digest of these facts (one byte of the facts changed)
  not_approved   the decision is not an approval of this plan
  chain          an amendment or a resume names another plan or another decision, a step the plan has not, or an old act that is
                 not the act the step opened at that point
"""
from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional

DECISION_TYPE = "theprotocol.chat-approval.decision.v1"
AMENDMENT_TYPE = "theprotocol.chat-approval.plan-amendment.v1"
RESUME_TYPE = "theprotocol.chat-approval.plan-resume.v1"


@dataclass(frozen=True)
class PlanResult:
    ok: bool
    reason: Optional[str] = None
    detail: Optional[str] = None
    approval_id: Optional[str] = None
    steps: List[Dict[str, Any]] = field(default_factory=list)   # the act each step opens now, amendments applied

    def __bool__(self) -> bool:
        return self.ok


def canonical(doc: Any) -> bytes:
    return json.dumps(doc, sort_keys=True, separators=(",", ":")).encode("utf-8")


def digest(doc: Any) -> str:
    return hashlib.sha256(canonical(doc)).hexdigest()


def _no(reason: str, detail: str = "", approval_id: Optional[str] = None) -> PlanResult:
    return PlanResult(False, reason, detail, approval_id)


def verify_statement(stmt: Any, pubkey_b64: str, kind: str) -> Optional[PlanResult]:
    """None when `stmt` is a statement of `kind` that verifies with the key; else the refusal."""
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError:  # pragma: no cover
        return _no("malformed", "the check needs the `cryptography` package")
    if not isinstance(stmt, dict) or stmt.get("type") != kind:
        return _no("malformed", f"not a {kind} statement")
    if stmt.get("signature_alg") not in (None, "Ed25519"):
        return _no("malformed", f"unsupported signature_alg {stmt.get('signature_alg')!r}")
    if not stmt.get("signature"):
        return _no("signature", f"the {kind} statement carries no signature")
    try:
        sig = base64.b64decode(str(stmt["signature"]), validate=True)
        key = Ed25519PublicKey.from_public_bytes(base64.b64decode(pubkey_b64, validate=True))
    except Exception:  # noqa: BLE001
        return _no("malformed", "the signature or the key is not base64 of the right length")
    try:
        key.verify(sig, canonical({**stmt, "signature": ""}))
    except InvalidSignature:
        return _no("signature", f"the {kind} statement does not verify with this key")
    return None


def _first_refusal(first: Optional[PlanResult], then) -> Optional[PlanResult]:
    """The first refusal of two checks (a refusal is falsy, so `a or b` would skip it)."""
    return first if first is not None else then()


def verify_plan(facts: Any, decision: Any, pubkey_b64: str, *, amendments: Iterable[Any] = (),
                resumes: Iterable[Any] = ()) -> PlanResult:
    """Check a plan's statements offline: the decision signs these facts and approves them, each amendment and resume is signed and
    names this plan and this decision, and each amendment replaced the act its step opened at that point. Amendments apply in the
    order they were decided; a denied amendment changes nothing. The result carries the act each step opens now."""
    if not isinstance(facts, dict) or not isinstance(facts.get("steps"), list) or not 2 <= len(facts["steps"]) <= 12:
        return _no("not_a_plan", "the facts carry no steps (a plan has 2 to 12)")
    aid = facts.get("approval_id")
    bad = verify_statement(decision, pubkey_b64, DECISION_TYPE)
    if bad is not None:          # a refusal is a PlanResult whose truth is its `ok`, False: never test it by truth
        return PlanResult(False, bad.reason, f"the decision: {bad.detail}", aid)
    if decision.get("approval_id") != aid:
        return _no("chain", "the decision names another approval", aid)
    if decision.get("request_digest") != digest(facts):
        return _no("facts", "the decision's request_digest is not the digest of these facts", aid)
    if decision.get("decision") != "approved":
        return _no("not_approved", f"the decision is {decision.get('decision')!r}", aid)
    decision_digest = digest(decision)
    acts: Dict[int, Dict[str, Any]] = {}
    for x in facts["steps"]:
        if not isinstance(x, dict) or not isinstance(x.get("step"), int):
            return _no("malformed", "a step of the facts carries no number", aid)
        acts[x["step"]] = {k: x.get(k) for k in ("step", "label", "artifact_sha256", "kind", "production")}

    def _names_this_plan(stmt: Dict[str, Any], what: str) -> Optional[PlanResult]:
        if stmt.get("approval_id") != aid or stmt.get("request_digest") != decision.get("request_digest"):
            return _no("chain", f"{what} names another plan", aid)
        if stmt.get("decision_digest") != decision_digest:
            return _no("chain", f"{what} names another decision of this plan", aid)
        return None

    for stmt in resumes or ():
        bad = _first_refusal(verify_statement(stmt, pubkey_b64, RESUME_TYPE), lambda: _names_this_plan(stmt, "a resume"))
        if bad is not None:
            return PlanResult(False, bad.reason, bad.detail, aid)
    ordered = sorted(list(amendments or ()), key=lambda s: str((s or {}).get("decided_at") or "") if isinstance(s, dict) else "")
    for stmt in ordered:
        bad = _first_refusal(verify_statement(stmt, pubkey_b64, AMENDMENT_TYPE), lambda: _names_this_plan(stmt, "an amendment"))
        if bad is not None:
            return PlanResult(False, bad.reason, bad.detail, aid)
        n = stmt.get("step")
        if n not in acts:
            return _no("chain", f"an amendment names step {n!r}, which this plan has not", aid)
        old, new = stmt.get("old") or {}, stmt.get("new") or {}
        if old.get("artifact_sha256") != acts[n]["artifact_sha256"]:
            return _no("chain", f"an amendment of step {n} replaces an act the step did not open at that point", aid)
        if stmt.get("decision") == "approved":
            acts[n] = {**acts[n], "label": new.get("label"), "artifact_sha256": new.get("artifact_sha256"),
                       "amended_from": old.get("artifact_sha256")}
        elif stmt.get("decision") != "denied":
            return _no("malformed", f"an amendment of step {n} is neither approved nor denied", aid)
    return PlanResult(True, approval_id=aid, steps=[acts[k] for k in sorted(acts)])


def verify_plan_read(read: Any, pubkey_b64: str) -> PlanResult:
    """The same check on the registry's read of the approval (GET /api/v1/chat/approvals/{id}): its facts, its decision's statement
    and the statements of its steps' amendments."""
    if not isinstance(read, dict):
        return _no("malformed", "not an approval read")
    stmts = [a.get("statement") for s in ((read.get("plan") or {}).get("steps") or []) for a in (s.get("amendments") or [])
             if isinstance(a, dict) and a.get("status") in ("approved", "denied")]
    return verify_plan(read.get("facts"), (read.get("decision") or {}).get("statement"), pubkey_b64, amendments=stmts)
