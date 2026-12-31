"""V0650 (l) (2026-10-31, agentvault2-14) — approvals in the chat.

The maintainer's words in the sessions' room (2026-10-31 02:55Z): "commander account approval click needed for anything
you would ask in the session. the approvals should not scroll up with the history ... it should stay locked above the
chat window. manually approveable each or approve all button." And in agentvault2-14's session (03:13Z): "we have a
whole advanced approval system in but i want this as a master switch for quick response times on intended human
guideded development work. dont implement rails that already exist. (i dont intend to use phone approvals for this for
now. should also be possible to configure)."

WHAT IS REUSED. Everything a decision needs already exists, and this module only composes it:

  * the closed card vocabulary and its rail-only gate (`chat_service.RAIL_ONLY_CARDS`): `approval.request` and
    `approval.decided` are rail-only, so neither a client nor a federated peer can type one;
  * the one message writer (`chat_service.insert_message`) and its post-commit delivery (`chat_service.deliver`: the
    room's live cue, the owners' `chat.message.received` webhook, `/chat/sync`);
  * the org room's live membership (`resolve_membership`, `room_posting_gate`) and the org owner rule;
  * the step-up rail (`services/stepup.py`: `mint_challenge`, the phone's Pocket Approvals, single-use spending) for
    the optional presence switch, which is OFF unless the registry or the org turns it on;
  * the registry's attestation signer for the decision statement, and `security_audit_logs` for the audit trail.

WHAT IS NEW, AND WHY. The record (`chat_approvals`): the Cockpit's `liability_challenges` cannot carry it (a challenge
has one addressee, lives 120 seconds, refuses any answer without a presence proof and lights up the phone, which is the
flow he does not want here), the spend approvals cannot either (an amount is required and an approval is consumed by an
exact-amount retry), and the chat log cannot (a room's timer deletes messages, and the decision must outlive them).

WHO DECIDES. The org's owner, or an active member the owner named an approver (`organization_members.can_approve`),
re-derived on every decision. Agents never decide: the decide route takes a developer credential only.

WHAT A DECISION PROVES. Until presence is switched on, a decision proves the ACCOUNT that made it (and records how:
the credential kind, whether this registry's MCP server relayed it), not the hand. That is stated in every record.
Nothing here moves money or writes the ledger (Δ-irrelevant).
"""
from __future__ import annotations

import asyncio
import datetime as _dt
import hashlib
import json
import logging
import os
import re
import secrets
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from sqlalchemy import and_, or_, select, text as sa_text
from sqlalchemy.ext.asyncio import AsyncSession

from .. import stopping
from ..models import ChatApproval, Conversation, Organization, OrganizationMember
from . import chat_act_facts as af

logger = logging.getLogger(__name__)

ACTION_TYPE = "chat.approval"
# V0654 (aq), item 18: "withdrawn": the agent that asked took its request back while it waited (withdraw_refusal)
STATUSES = ("pending", "approved", "denied", "chosen", "expired", "withdrawn")
# V0652 (ab): a choice request is decided by choosing one of its options ("choose"), or declined ("deny": none of them)
DECISIONS = {"approve": "approved", "deny": "denied", "choose": "chosen"}
OPTIONS_MIN, OPTIONS_MAX, OPTION_MAX = 2, 5, 80
EXPIRY_MIN_S = 60
EXPIRY_MAX_S = 7 * 86400
EXPIRY_DEFAULT_S = 3600
DECIDE_MAX_IDS = 50
PRESENCE_BATCH_MAX = 20     # one fingerprint may cover a batch, but a bounded one
WAIT_MAX_S = 20
WAIT_STEP_S = 1.5
TITLE_MAX = 200
REASON_MAX = 2000
UNLOCKS_MAX = 500
LABEL_MAX = 200
NOTE_MAX = 500
_PRESENCE_RANK = {"off": 0, "production": 1, "all": 2}
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_OFF_WORDS = {"0", "false", "off", "no"}

# Said in every record and every status answer, so nobody reads more into a click than it carries.
WHAT_IT_PROVES_ACCOUNT = ("This decision was made with the decider's account (see `via`); without a presence proof it "
                          "proves the account, not the hand that used it.")
WHAT_IT_PROVES_PRESENCE = ("This decision carries a presence proof: the decider's enrolled device signed the challenge "
                           "with user verification.")


class ApprovalError(Exception):
    """A refusal with an HTTP status and a named reason (the chat router translates it). `body` carries a structured
    answer where one is owed (the 428 step-up payload)."""

    def __init__(self, status_code: int, detail: str, body: Optional[dict] = None):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail
        self.body = body


# ---------------------------------------------------------------------------
# Switches
# ---------------------------------------------------------------------------

def enabled() -> bool:
    """`CHAT_APPROVALS_ENABLED` (default on: the rail is inert until an agent in an org room asks)."""
    return (os.getenv("CHAT_APPROVALS_ENABLED", "true") or "true").strip().lower() not in _OFF_WORDS


def max_pending() -> int:
    """How many undecided requests one agent may hold in one room (`CHAT_APPROVAL_MAX_PENDING`, default 20)."""
    try:
        return max(1, min(200, int(os.getenv("CHAT_APPROVAL_MAX_PENDING", "20"))))
    except (TypeError, ValueError):
        return 20


def registry_presence() -> str:
    """The registry's presence floor, `CHAT_APPROVAL_PRESENCE` = off (default) | production | all. A value nobody can
    read is never `off`: it resolves to `production`, with a WARNING, so a typo cannot silently remove a floor."""
    raw = (os.getenv("CHAT_APPROVAL_PRESENCE", "off") or "off").strip().lower()
    if raw in _PRESENCE_RANK:
        return raw
    logger.warning("[CHATAPPROVAL] CHAT_APPROVAL_PRESENCE=%r is not off|production|all: read as production", raw)
    return "production"


def presence_policy(registry_value: str, org_settings: Optional[dict]) -> str:
    """The stricter of the registry's floor and the org's setting (`chat_approvals.presence`); an org can only add a
    floor, never remove the registry's."""
    rank = _PRESENCE_RANK.get(registry_value, 1)
    block = (org_settings or {}).get("chat_approvals") if isinstance(org_settings, dict) else None
    if isinstance(block, dict):
        ov = str(block.get("presence") or "").strip().lower()
        if ov in _PRESENCE_RANK:
            rank = max(rank, _PRESENCE_RANK[ov])
    return {v: k for k, v in _PRESENCE_RANK.items()}[rank]


def presence_required(policy: str, decision: str, production_impact: bool) -> bool:
    """Deny never asks: refusing must always be the easy path. Choosing an option asks as approving does (V0652 (ab))."""
    if decision not in ("approve", "choose"):
        return False
    return policy == "all" or (policy == "production" and bool(production_impact))


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------

def new_id() -> str:
    return "apr_" + secrets.token_hex(16)


def normalize_options(raw: Any) -> Tuple[Optional[List[str]], Optional[str]]:
    """V0652 (ab): a choice's options as recorded: each on one line, 1 to 80 characters, 2 to 5 of them, no two the same
    (case aside). (None, None) for a request with none (an approval); (None, reason) for options that cannot stand."""
    if raw is None:
        return None, None
    if not isinstance(raw, (list, tuple)):
        return None, "options must be a list of 2 to 5 short labels"
    out: List[str] = []
    seen = set()
    for o in raw:
        label = " ".join(str(o if o is not None else "").split())
        if not label:
            return None, "an option may not be empty"
        if len(label) > OPTION_MAX:
            return None, f"an option is at most {OPTION_MAX} characters"
        if label.casefold() in seen:
            return None, f"two options say the same: {label!r}"
        seen.add(label.casefold())
        out.append(label)
    if not (OPTIONS_MIN <= len(out) <= OPTIONS_MAX):
        return None, f"a choice has {OPTIONS_MIN} to {OPTIONS_MAX} options"
    return out, None


def normalize_sha256(value: Any) -> Optional[str]:
    """An artifact's sha256 as 64 lowercase hex; a `sha256:` prefix is accepted and dropped. Empty means none."""
    if value is None:
        return None
    t = str(value).strip().lower()
    if not t:
        return None
    if t.startswith("sha256:"):
        t = t[len("sha256:"):]
    if not _SHA256_RE.match(t):
        raise ApprovalError(422, "artifact_sha256 must be the sha256 of the artifact: 64 hexadecimal characters")
    return t


def normalize_act_facts(raw: Any) -> Optional[dict]:
    """91-CA A9: an act's facts as recorded (chat_act_facts.normalize), at most BYTES_MAX as canonical() writes them; None for none."""
    try:
        out = af.normalize(raw)
    except af.ActFactsError as e:
        raise ApprovalError(422, str(e))
    if out is not None and len(canonical(out)) > af.BYTES_MAX:
        raise ApprovalError(422, f"act_facts is at most {af.BYTES_MAX} bytes; these are {len(canonical(out))}. Say it shorter")
    return out


def canonical(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")


def digest(obj: Any) -> str:
    return hashlib.sha256(canonical(obj)).hexdigest()


def iso(ts: Optional[_dt.datetime]) -> Optional[str]:
    if ts is None:
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=_dt.timezone.utc)
    return ts.astimezone(_dt.timezone.utc).isoformat()


def request_facts(*, approval_id: str, conversation_id: str, org_id: Optional[str], requester_agent_did: Optional[str],
                  title: str, reason: Optional[str], unlocks: Optional[str], artifact_sha256: Optional[str],
                  artifact_label: Optional[str], production_impact: bool, created_at: _dt.datetime,
                  expires_at: _dt.datetime, client_ref: str, options: Optional[List[str]] = None,
                  requester_developer_id: Optional[int] = None, steps: Optional[List[dict]] = None,
                  ordered: bool = True, act_facts: Optional[dict] = None) -> dict:
    """The request as the registry recorded it. `facts_digest` is the sha256 of exactly this, and every decision
    repeats it, so a requester can check that the decision answers its own request and nothing else. A choice's options
    are part of it (V0652 (ab)); an approval's facts carry no options key, as before."""
    facts = {
        "type": "theprotocol.chat-approval.request.v1",
        "approval_id": approval_id,
        "conversation_id": conversation_id,
        "org_id": org_id,
        "requester_agent_did": requester_agent_did,
        "title": title,
        "reason": reason,
        "unlocks": unlocks,
        "artifact_sha256": artifact_sha256,
        "artifact_label": artifact_label,
        "production_impact": bool(production_impact),
        "created_at": iso(created_at),
        "expires_at": iso(expires_at),
        "client_ref": client_ref,
    }
    if options:
        facts["options"] = list(options)
    if requester_developer_id is not None:     # V0674 74-RA: a member asked; an agent's facts carry no such key, as before
        facts["requester_developer_id"] = int(requester_developer_id)
    if steps:                                  # V0678 77-P1: a plan's steps and order; a single act's facts carry neither, as before
        facts["steps"] = [dict(x) for x in steps]
        facts["ordered"] = bool(ordered)
    if act_facts:                              # 91-CA: what the act will do; a request without carries no such key, as before
        facts["act_facts"] = dict(act_facts)
    return facts


def requester_key(row: Any) -> str:
    """V0674 74-RA: the requester as one key: an agent's DID (as the routes always looked it up), or `developer:<id>` for a member's ask."""
    if getattr(row, "requester_developer_id", None) is not None:
        return f"developer:{int(row.requester_developer_id)}"
    return row.requester_agent_did


def effective_status(status: str, expires_at: Optional[_dt.datetime], now: _dt.datetime) -> str:
    """A pending request past its expiry IS expired, whatever its column says: expiry is server-clocked and lazy."""
    if status == "pending" and expires_at is not None:
        ex = expires_at if expires_at.tzinfo else expires_at.replace(tzinfo=_dt.timezone.utc)
        if ex <= now:
            return "expired"
    return status


# V0651 (o) gwo_b81bd623: an approval as the production word, bound to one act. A driver names its act by the sha256 the
# approval was asked with (the driver file, which pins the certified image id), and the registry records the use once.
ACT_LABEL_MAX = 200


def consume_refusal(row: Any, *, agent_did: Optional[str], act_sha256: str, now: _dt.datetime, role: Optional[str],
                    production: bool = True, developer_id: Optional[int] = None,
                    act_facts: Optional[dict] = None) -> Optional[Tuple[int, str]]:
    """Why this approval may not open this act, as (status, sentence), or None when it may. Asked in this order, so the
    answer names the first thing that stands in the way: the record, the asker, an earlier use, the decision, the
    expiry, the production flag, the decider's right (`role`, re-derived by the caller now), the artifact, and (91-CA)
    what the card showed the act will do (`act_facts`, normalized; a use without them opens no card that showed some).
    Nothing here writes; the use itself is one UPDATE that repeats the conditions (mark_consumed), so a race uses it once.
    The facts need no place in it: a request's facts are written once."""
    if row is None:
        return 404, "approval request not found"
    if getattr(row, "requester_developer_id", None) is not None:
        # V0674 74-RA: a member's approval is used by that member alone (its draw retried under its key), never by an agent
        if developer_id is None or int(developer_id) != int(row.requester_developer_id):
            return 403, (f"only the member who asked may use this approval (developer {row.requester_developer_id}); nothing opened")
    elif (row.requester_agent_did or "").lower() != (agent_did or "").lower():
        return 403, (f"only the agent that asked may use this approval (it was asked by {row.requester_agent_did}); "
                     "nothing opened")
    if getattr(row, "is_plan", False):         # V0678 77-P1, rule 3: a plan opens its steps one at a time, never an act as a whole
        return 409, (f"this approval is a plan of {len((getattr(row, 'facts', None) or {}).get('steps') or [])} steps: it opens no act "
                     "by itself; open its steps one at a time (step). Nothing opened")
    if getattr(row, "consumed_at", None) is not None:
        used = row.consumed_act_sha256 or ""
        by = (row.consumed_by_agent_did if getattr(row, "consumed_by_developer_id", None) is None
              else f"developer {row.consumed_by_developer_id}")
        return 409, (f"this approval was already used: it opened {row.consumed_act!r} (sha256 {used[:12]}...) at "
                     f"{iso(row.consumed_at)} for {by}. One approval opens one act: ask again")
    if getattr(row, "options", None):
        return 409, "this is a choice, not an approval: a choice opens no act (read the option chosen instead)"
    st = effective_status(row.status, row.expires_at, now)
    if st != "approved":
        return 409, f"this approval is {st}, not approved: nothing opened"
    ex = row.expires_at if (row.expires_at is None or row.expires_at.tzinfo) else row.expires_at.replace(
        tzinfo=_dt.timezone.utc)
    if ex is not None and ex <= now:
        return 409, f"this approval expired at {iso(ex)}: it opens an act only before its expiry, ask again"
    if production and not bool(row.production_impact):
        return 409, "this approval was asked without production_impact, so it cannot open a production act: ask again"
    if role not in ("owner", "approver"):
        return 403, (f"its decider (developer {row.decided_by_developer_id}) no longer owns this organization or "
                     "approves for it: ask again")
    if not row.artifact_sha256:
        return 409, ("this approval names no artifact (artifact_sha256), so it cannot open an act: ask again naming "
                     "the act's sha256")
    if row.artifact_sha256 != act_sha256:
        return 409, (f"this approval names {row.artifact_sha256[:12]}..., this act {act_sha256[:12]}...: "
                     "nothing opened")
    why = af.refusal((getattr(row, "facts", None) or {}).get("act_facts"), act_facts)
    return (409, why) if why else None


def withdraw_refusal(row: Any, *, agent_did: str, now: _dt.datetime) -> Optional[Tuple[int, str]]:
    """V0654 (aq), item 18: why this agent may not withdraw this request, as (status, sentence), or None when it may (or
    already did: the caller answers a repeat as done). Only the agent that asked, and only while the request waits: a
    decided or expired one is not taken back. Nothing here writes; mark_withdrawn's UPDATE repeats the conditions."""
    if row is None:
        return 404, "approval request not found"
    if (row.requester_agent_did or "").lower() != (agent_did or "").lower():
        return 403, (f"only the agent that asked may withdraw this request (it was asked by {row.requester_agent_did}); "
                     "nothing changed")
    st = effective_status(row.status, row.expires_at, now)
    if st in ("pending", "withdrawn"):
        return None
    if st == "expired":
        return 410, f"this request expired at {iso(row.expires_at)}: there is nothing to withdraw"
    return 409, f"this request was already {st}: a decided request is not withdrawn"


async def mark_withdrawn(db: AsyncSession, approval_id: str, *, agent_did: str) -> Optional[_dt.datetime]:
    """V0654 (aq), item 18: take the request back, or None when it no longer waits at the moment of writing. One UPDATE
    repeats every condition (the asker, pending, unexpired), so a decision that lands first wins and the request is
    never both decided and withdrawn. `decided_at` is when it stopped waiting; nobody decided it."""
    res = await db.execute(sa_text(
        "UPDATE chat_approvals SET status = 'withdrawn', decided_at = now() "
        "WHERE id = :id AND status = 'pending' AND expires_at > now() AND lower(requester_agent_did) = lower(:a) "
        "RETURNING decided_at"), {"id": approval_id, "a": agent_did})
    got = res.first()
    if got is None:
        return None
    ts = got[0]
    return ts if (ts is None or ts.tzinfo) else ts.replace(tzinfo=_dt.timezone.utc)


def consumed_notice(act_label: str, act_sha256: str, at: _dt.datetime) -> str:
    """The room's line under the approval card when it opens its act (the record is the authority, this shows it)."""
    return (f"This approval opened one act: {act_label} (sha256 {act_sha256[:12]}...), at {iso(at)}. "
            "One approval opens one act; it opens nothing else.")


def partition_for_decision(rows: Iterable[Any], ids: Sequence[str],
                           now: _dt.datetime, decider_id: Optional[int] = None) -> Tuple[List[Any], Dict[str, str]]:
    """Which of the asked ids can be decided now, and why each other one cannot.

    Only rows that are pending AND unexpired are decidable. Every other id is reported by name: `not_found` (not a
    request of this conversation), `expired`, `already_approved`, `already_denied`. Approve all therefore decides
    exactly the pending ones, and an expired request can never be approved."""
    by_id = {r.id: r for r in rows}
    decidable: List[Any] = []
    skipped: Dict[str, str] = {}
    seen = set()
    for i in ids:
        if i in seen:
            continue
        seen.add(i)
        r = by_id.get(i)
        if r is None:
            skipped[i] = "not_found"
            continue
        st = effective_status(r.status, r.expires_at, now)
        if (st == "pending" and decider_id is not None and getattr(r, "requester_developer_id", None) is not None
                and int(r.requester_developer_id) == int(decider_id)):
            skipped[i] = "own_request"          # V0674 74-RA: the member who asked never decides it, even as an approver
        elif st == "pending":
            decidable.append(r)
        elif st == "expired":
            skipped[i] = "expired"
        else:
            skipped[i] = f"already_{st}"
    return decidable, skipped


def refusal_when_nothing_decided(skipped: Dict[str, str], decision: str) -> Tuple[int, str, bool]:
    """(status, sentence, already) when no id was decidable. `already` = every found id already carries THIS decision
    (an idempotent repeat answers 200)."""
    found = {k: v for k, v in skipped.items() if v != "not_found"}
    if not found:
        return 404, "none of these approval requests belong to this conversation", False
    if any(v == "own_request" for v in found.values()):     # V0674 74-RA
        return 403, ("you asked this approval yourself: the organization's owner or another named approver decides it"), False
    if all(v == "expired" for v in found.values()):
        return 410, "these approval requests expired; an expired request cannot be approved", False
    if all(v in ("already_withdrawn", "expired") for v in found.values()):   # V0654 (aq), item 18
        return 409, "the agent that asked withdrew this request: there is nothing to decide", False
    same = f"already_{DECISIONS[decision]}"
    if all(v in (same, "expired") for v in found.values()) and any(v == same for v in found.values()):
        return 200, "already decided this way", True
    return 409, "already decided the other way; a decision is final", False


def action_ref_for(decision: str, ids: Sequence[str], conversation_id: str) -> str:
    """What a presence challenge is bound to: this decision, on exactly these requests, in this conversation."""
    h = hashlib.sha256(f"{decision}|{','.join(sorted(set(ids)))}|{conversation_id}".encode()).hexdigest()
    return f"{ACTION_TYPE}:{h}"


def challenge_facts(decision: str, rows: Sequence[Any], conversation_id: str, *, extra: Optional[dict] = None) -> dict:
    """What the phone shows and signs when presence is asked for: the requests by title and artifact, never a
    client-supplied sentence."""
    return {
        "action": ACTION_TYPE,
        "decision": decision,
        "conversation_id": conversation_id,
        "count": len(rows),
        "approval_ids": sorted(r.id for r in rows),
        "titles": [r.title for r in rows][:PRESENCE_BATCH_MAX],
        "artifact_sha256": [r.artifact_sha256 for r in rows if r.artifact_sha256][:PRESENCE_BATCH_MAX],
        "production_impact": any(bool(r.production_impact) for r in rows),
        # V0678 77-P1: every step of every plan decided here, each by its label and the tail of its hash
        **({"plan_steps": [{"approval_id": r.id, "step": x.get("step"), "label": x.get("label"), "kind": x.get("kind"),
                            "production": bool(x.get("production")), "sha256_tail": str(x.get("artifact_sha256") or "")[-12:],
                            **({"act_facts": x["act_facts"]} if x.get("act_facts") else {})}
                           for r in rows if getattr(r, "is_plan", False) for x in ((r.facts or {}).get("steps") or [])]}
           if any(getattr(r, "is_plan", False) for r in rows) else {}),
        # 91-CA: what each single act will do, from the records (never the caller), row by row: a row without reads None
        **({"acts": [{"approval_id": r.id, "title": r.title, "production": bool(r.production_impact),
                      "act_facts": (getattr(r, "facts", None) or {}).get("act_facts")}
                     for r in rows if not getattr(r, "is_plan", False)]}
           if any((getattr(r, "facts", None) or {}).get("act_facts") for r in rows) else {}),
        # V0678 77-P2 (session-tester's review): what a decision changes beyond the rows, e.g. an amendment's step, old act and new act
        **(extra or {}),
    }


def build_statement(row: Any, *, decision: str, decided_at: _dt.datetime, decider_id: int, decider_name: str,
                    role: str, via: dict, presence: Optional[dict], registry: str = "",
                    chosen: Optional[int] = None) -> dict:
    """The registry's signed statement of one decision. The public key travels OUTSIDE the signed object (the share
    certificate's lesson: a field added after signing breaks verification), and a statement the registry cannot verify
    itself is served unsigned with the reason, never as if it were signed."""
    stmt: Dict[str, Any] = {
        "type": "theprotocol.chat-approval.decision.v1",
        "registry": registry or None,
        "approval_id": row.id,
        "conversation_id": row.conversation_id,
        "org_id": row.org_id,
        "requester_agent_did": row.requester_agent_did,
        "title": row.title,
        "artifact_sha256": row.artifact_sha256,
        "request_digest": row.facts_digest,
        "decision": DECISIONS[decision],
        "decided_at": iso(decided_at),
        "decided_by": {"developer_id": int(decider_id), "name": decider_name, "role": role},
        "via": via,
        "presence": presence,
        "signature": "",
    }
    if decision == "choose" and chosen is not None:   # V0652 (ab): the option, by its place and its words
        stmt["chosen"] = {"index": int(chosen), "label": list(row.options)[int(chosen)]}
    if getattr(row, "requester_developer_id", None) is not None:   # V0674 74-RA: a member asked (an agent's statement carries no such key)
        stmt["requester_developer_id"] = int(row.requester_developer_id)
    try:
        from .attestation_signer import sign_bundle, verify_bundle_signature
        sign_bundle(stmt)
        ok, why = verify_bundle_signature(dict(stmt))
        if not ok:
            logger.error("[CHATAPPROVAL] statement self-check failed for %s: %s", row.id, why)
            stmt["signature"] = None
            stmt["unsigned_reason"] = (f"The registry signed this decision but could not verify its own signature "
                                       f"({why}), so it is served unsigned.")
    except Exception as e:  # noqa: BLE001 — an unsigned statement says so; it never pretends
        logger.warning("[CHATAPPROVAL] signer unavailable for %s: %s", row.id, e)
        stmt["signature"] = None
        stmt["unsigned_reason"] = ("This registry could not reach its attestation signer, so the decision is "
                                   "recorded but not signed.")
    return stmt


def request_card(row: Any) -> dict:
    data: Dict[str, Any] = {
        "approval_id": row.id,
        "title": row.title,
        "expires_at": iso(row.expires_at),
        "production_impact": bool(row.production_impact),
    }
    if getattr(row, "requester_developer_id", None) is not None:   # V0674 74-RA: a member asked (an agent's card is as before)
        data["requester_developer_id"] = int(row.requester_developer_id)
    else:
        data["requester_did"] = row.requester_agent_did
    for k in ("reason", "unlocks", "artifact_sha256", "artifact_label"):
        v = getattr(row, k, None)
        if v:
            data[k] = v if k != "reason" else str(v)[:REASON_MAX]
    if (getattr(row, "facts", None) or {}).get("act_facts"):   # 91-CA: one act's facts ride on the card
        data["act_facts"] = dict(row.facts["act_facts"])
    if getattr(row, "is_plan", False):  # V0678 77-P1: a plan's card names its steps (the decision covers them all, in this order)
        # 91-CA: the steps' facts stay in the record (GET /chat/approvals/{id}): twelve of them would pass a card's 8 KB
        data["steps"] = [{k: v for k, v in x.items() if k != "act_facts"} for x in ((row.facts or {}).get("steps") or [])]
        data["ordered"] = bool((row.facts or {}).get("ordered", True))
    if getattr(row, "options", None):   # V0652 (ab): a choice: its options are its buttons
        data["options"] = list(row.options)
        return {"v": 1, "type": "choice.request", "data": data, "refs": {"approval_id": row.id}}
    return {"v": 1, "type": "approval.request", "data": data, "refs": {"approval_id": row.id}}


def decided_card(row: Any, statement: dict) -> dict:
    by = statement.get("decided_by") or {}
    data: Dict[str, Any] = {
        "approval_id": row.id,
        "decision": statement.get("decision"),
        "title": row.title,
        "decided_at": statement.get("decided_at"),
        "decided_by_developer_id": by.get("developer_id"),
        "decided_by_name": by.get("name"),
        "role": by.get("role"),
        "request_digest": row.facts_digest,
    }
    # V0677 77-L1: the decision names whom it is for, as the request does, so a copy of the room (where the approval's record does
    # not live) wakes the agent that asked
    if getattr(row, "requester_developer_id", None) is not None:
        data["requester_developer_id"] = int(row.requester_developer_id)
    elif getattr(row, "requester_agent_did", None):
        data["requester_did"] = row.requester_agent_did
    if row.artifact_sha256:
        data["artifact_sha256"] = row.artifact_sha256
    if getattr(row, "decision_note", None):
        data["note"] = row.decision_note
    refs: Dict[str, Any] = {"approval_id": row.id}
    if row.request_message_id:
        refs["request_message_id"] = row.request_message_id
    if getattr(row, "options", None):   # V0652 (ab): a choice's decision names the option chosen (or none of them)
        data["options"] = list(row.options)
        if statement.get("chosen"):
            data["chosen"] = dict(statement["chosen"])
        return {"v": 1, "type": "choice.decided", "data": data, "refs": refs}
    return {"v": 1, "type": "approval.decided", "data": data, "refs": refs}


def validate_card_data(ctype: str, data: dict) -> Optional[str]:
    """The four card types' shapes (their authority is that only this rail may post them at all)."""
    aid = data.get("approval_id")
    if not isinstance(aid, str) or not aid.startswith("apr_") or len(aid) > 44:
        return f"{ctype}: data.approval_id must name the approval record"
    title = data.get("title")
    if not isinstance(title, str) or not (1 <= len(title) <= TITLE_MAX):
        return f"{ctype}: data.title is required (1-{TITLE_MAX} chars)"
    sha = data.get("artifact_sha256")
    if sha is not None and (not isinstance(sha, str) or not _SHA256_RE.match(sha)):
        return f"{ctype}: data.artifact_sha256 must be 64 lowercase hexadecimal characters"
    if ctype == "approval.request":
        if not isinstance(data.get("expires_at"), str) or not data["expires_at"]:
            return "approval.request: data.expires_at is required"
        if "steps" in data:                   # V0678 77-P1: a plan's steps, as the record holds them
            steps = data.get("steps")
            if not isinstance(steps, list) or not (PLAN_STEPS_MIN <= len(steps) <= PLAN_STEPS_MAX):
                return f"approval.request: data.steps must list {PLAN_STEPS_MIN} to {PLAN_STEPS_MAX} steps"
            for i, x in enumerate(steps, 1):
                if (not isinstance(x, dict) or x.get("step") != i or x.get("kind") not in STEP_KINDS
                        or not isinstance(x.get("label"), str) or not (1 <= len(x["label"]) <= LABEL_MAX)
                        or not isinstance(x.get("artifact_sha256"), str) or not _SHA256_RE.match(x["artifact_sha256"])):
                    return f"approval.request: data.steps[{i - 1}] must be step {i} with a label, a kind and a sha256"
    elif ctype == "approval.decided":
        if data.get("decision") not in ("approved", "denied"):
            return "approval.decided: data.decision must be approved or denied"
        if not isinstance(data.get("decided_by_developer_id"), int):
            return "approval.decided: data.decided_by_developer_id must name the developer who decided"
    elif ctype in ("choice.request", "choice.decided"):   # V0652 (ab)
        opts = data.get("options")
        if (not isinstance(opts, list) or not (OPTIONS_MIN <= len(opts) <= OPTIONS_MAX)
                or not all(isinstance(o, str) and 1 <= len(o) <= OPTION_MAX for o in opts)):
            return f"{ctype}: data.options must be {OPTIONS_MIN} to {OPTIONS_MAX} labels of 1-{OPTION_MAX} chars"
        if ctype == "choice.request":
            if not isinstance(data.get("expires_at"), str) or not data["expires_at"]:
                return "choice.request: data.expires_at is required"
        else:
            if data.get("decision") not in ("chosen", "denied"):
                return "choice.decided: data.decision must be chosen or denied"
            if not isinstance(data.get("decided_by_developer_id"), int):
                return "choice.decided: data.decided_by_developer_id must name the developer who decided"
            ch = data.get("chosen")
            if data["decision"] == "chosen" and not (isinstance(ch, dict) and isinstance(ch.get("index"), int)
                                                      and 0 <= ch["index"] < len(opts) and ch.get("label") == opts[ch["index"]]):
                return "choice.decided: data.chosen must name one of data.options by its index and its label"
    return None


def via_record(*, api_key_id: Optional[int], api_key_scopes: Optional[List[str]], mcp_relay: bool,
               surface: Optional[str]) -> dict:
    """How a decision was made. The first two fields are attested by this registry; `surface` is what the client said
    about itself and is labelled so. `credential` says api_key for a session made from a key too."""
    from agentvault_registry.security import came_by_api_key
    return {
        "credential": "api_key" if api_key_id is not None or api_key_scopes is not None or came_by_api_key() else "session",
        "api_key_id": api_key_id,
        "api_key_scopes": list(api_key_scopes) if api_key_scopes is not None else None,
        "mcp_relay": bool(mcp_relay),
        "attested": ["credential", "api_key_id", "api_key_scopes", "mcp_relay"],
        "surface": (str(surface)[:40] if surface else None),
        "surface_is": "client_asserted",
    }


def serialize(row: Any, now: _dt.datetime, *, requester_name: Optional[str] = None,
              decider_name: Optional[str] = None, include_proof: bool = False,
              steps: Optional[Sequence[Any]] = None, amendments: Optional[Sequence[Any]] = None) -> dict:
    st = effective_status(row.status, row.expires_at, now)
    out: Dict[str, Any] = {
        "id": row.id,
        "conversation_id": row.conversation_id,
        "status": st,
        "title": row.title,
        "reason": row.reason,
        "unlocks": row.unlocks,
        "artifact_sha256": row.artifact_sha256,
        "artifact_label": row.artifact_label,
        "production_impact": bool(row.production_impact),
        "requester": ({"agent_did": row.requester_agent_did, "name": requester_name or row.requester_agent_did}
                      if getattr(row, "requester_developer_id", None) is None   # V0674 74-RA: a member's ask names the member
                      else {"developer_id": int(row.requester_developer_id),
                            "name": requester_name or f"developer {int(row.requester_developer_id)}"}),
        "created_at": iso(row.created_at),
        "expires_at": iso(row.expires_at),
        "request_message_id": row.request_message_id,
        "request_digest": row.facts_digest,
        # V0651 (o): the approval's one use, once a driver used it to open its act (None until then)
        "consumed": ({"at": iso(row.consumed_at), "by_agent_did": getattr(row, "consumed_by_agent_did", None),
                      "act": getattr(row, "consumed_act", None),
                      "act_sha256": getattr(row, "consumed_act_sha256", None)}
                     if getattr(row, "consumed_at", None) is not None else None),
    }
    if out["consumed"] is not None and getattr(row, "consumed_by_developer_id", None) is not None:
        out["consumed"]["by_developer_id"] = int(row.consumed_by_developer_id)     # V0674 74-RA: a member's one use
    if st == "withdrawn":                # V0654 (aq), item 18: when the agent that asked took it back
        out["withdrawn"] = {"at": iso(row.decided_at), "by_agent_did": row.requester_agent_did}
    if (getattr(row, "facts", None) or {}).get("act_facts"):   # 91-CA
        out["act_facts"] = dict(row.facts["act_facts"])
    if getattr(row, "options", None):   # V0652 (ab)
        out["options"] = list(row.options)
        out["chosen"] = ({"index": int(row.chosen_option), "label": list(row.options)[int(row.chosen_option)]}
                         if st == "chosen" and getattr(row, "chosen_option", None) is not None else None)
    if st in ("approved", "denied", "chosen"):
        out["decision"] = {
            "decision": st,
            "decided_at": iso(row.decided_at),
            "decided_by": {"developer_id": row.decided_by_developer_id, "name": decider_name,
                           "role": row.decided_by_role},
            "note": row.decision_note,
            "presence_method": row.presence_method,
            "what_it_proves": WHAT_IT_PROVES_PRESENCE if row.presence_method == "webauthn_uv"
            else WHAT_IT_PROVES_ACCOUNT,
        }
        if include_proof:
            out["decision"]["via"] = row.decision_via
            out["decision"]["presence_challenge_id"] = row.presence_challenge_id
            out["decision"]["statement"] = row.decision_statement
    if getattr(row, "is_plan", False):      # V0678 77-P1
        out["plan"] = plan_block(row, steps, now, amendments=amendments)
    if include_proof:
        out["facts"] = row.facts
    return out


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------

async def mark_consumed(db: AsyncSession, approval_id: str, *, agent_did: str, act_label: str,
                        act_sha256: str) -> Optional[_dt.datetime]:
    """V0651 (o): record the approval's one use, or None when it was not usable at the moment of writing. The UPDATE
    repeats every condition consume_refusal asked (unused, approved, unexpired, this artifact, this asker), so two
    drivers racing for one approval cannot both open their act: the second finds consumed_at set and writes nothing."""
    res = await db.execute(sa_text(
        "UPDATE chat_approvals SET consumed_at = now(), consumed_by_agent_did = :a, consumed_act = :l, "
        "consumed_act_sha256 = :s "
        "WHERE id = :id AND consumed_at IS NULL AND status = 'approved' AND expires_at > now() AND is_plan = false "
        "AND artifact_sha256 = :s AND lower(requester_agent_did) = lower(:a) RETURNING consumed_at"),
        {"a": agent_did, "l": act_label[:ACT_LABEL_MAX], "s": act_sha256, "id": approval_id})
    got = res.first()
    if got is None:
        return None
    ts = got[0]
    return ts if (ts is None or ts.tzinfo) else ts.replace(tzinfo=_dt.timezone.utc)


async def mark_consumed_by_developer(db: AsyncSession, approval_id: str, *, developer_id: int, act_label: str,
                                     act_sha256: str) -> Optional[_dt.datetime]:
    """V0674 74-RA: mark_consumed for a member's approval: the same one UPDATE repeating every condition, the member as the asker."""
    res = await db.execute(sa_text(
        "UPDATE chat_approvals SET consumed_at = now(), consumed_by_developer_id = :d, consumed_act = :l, "
        "consumed_act_sha256 = :s "
        "WHERE id = :id AND consumed_at IS NULL AND status = 'approved' AND expires_at > now() AND is_plan = false "
        "AND artifact_sha256 = :s AND requester_developer_id = :d RETURNING consumed_at"),
        {"d": int(developer_id), "l": act_label[:ACT_LABEL_MAX], "s": act_sha256, "id": approval_id})
    got = res.first()
    if got is None:
        return None
    ts = got[0]
    return ts if (ts is None or ts.tzinfo) else ts.replace(tzinfo=_dt.timezone.utc)


async def db_now(db: AsyncSession) -> _dt.datetime:
    """The database's clock (constant inside one transaction), so expiry never depends on a worker's clock."""
    ts = (await db.execute(sa_text("SELECT now()"))).scalar_one()
    return ts if ts.tzinfo else ts.replace(tzinfo=_dt.timezone.utc)


async def org_facts(db: AsyncSession, org_id: str) -> Optional[dict]:
    row = (await db.execute(sa_text(
        "SELECT owner_id, chat_enabled, settings FROM organizations WHERE id = :o"), {"o": org_id})).first()
    if row is None:
        return None
    return {"owner_id": row[0], "chat_enabled": bool(row[1]) if row[1] is not None else True,
            "settings": row[2] if isinstance(row[2], dict) else {}}


async def decider_role(db: AsyncSession, org_id: str, developer_id: int,
                       owner_id: Optional[int] = None) -> Optional[str]:
    """`owner`, `approver` or None, read live: the org's owner (or a member holding the owner role), or an ACTIVE
    member the owner named an approver. An admin flag on the account grants nothing here."""
    if owner_id is not None and int(owner_id) == int(developer_id):
        return "owner"
    row = (await db.execute(sa_text(
        "SELECT role, can_approve FROM organization_members "
        "WHERE organization_id = :o AND developer_id = :d AND is_active = true LIMIT 1"),
        {"o": org_id, "d": int(developer_id)})).first()
    if row is None:
        return None
    if str(row[0] or "") == "owner":
        return "owner"
    if bool(row[1]):
        return "approver"
    return None


NOBODY_DECIDES = "Nobody in this room can decide this"


async def deciders_among(conversation_id: str, developer_ids, db: Optional[AsyncSession] = None) -> set:
    """V0651 (y2): which of these developers may decide an approval request in this room (decider_role's rule:
    the owner, or an active member named an approver), read live. The chat's offline notices send them
    chat.approval_requested, pushed by default; everyone else keeps the plain notice. An organization's room, or (91-CA)
    a room an organization owns, each hosted here; in the latter only who holds an active seat of their own there, as
    deciding needs one. Any other room, or nobody: an empty set."""
    ids = sorted({int(d) for d in (developer_ids or []) if d is not None})
    if not ids:
        return set()
    if db is None:
        from ..database import AsyncSessionLocal
        async with AsyncSessionLocal() as own:
            return await deciders_among(conversation_id, ids, db=own)
    conv = (await db.execute(sa_text(
        "SELECT org_id, kind FROM conversations WHERE id = :c AND kind IN ('org', 'room') AND host_registry IS NULL"),
        {"c": conversation_id})).first()
    if conv is None or not conv[0]:
        return set()
    org_id = conv[0]
    if conv[1] == "room":
        seated = {r[0] for r in (await db.execute(sa_text(
            "SELECT developer_id FROM conversation_participants WHERE conversation_id = :c AND ptype = 'developer' "
            "AND state = 'active'"), {"c": conversation_id})).all()}
        ids = [d for d in ids if d in seated]
    owner = (await db.execute(sa_text("SELECT owner_id FROM organizations WHERE id = :o"), {"o": org_id})).scalar()
    out = set()
    for d in ids:
        if await decider_role(db, org_id, d, owner_id=owner):
            out.add(d)
    return out


async def deciders_here(db: AsyncSession, conv: Any) -> set:
    """91-CA: the developers who could decide a request of this room now: deciders_among over those who may be one. In an
    organization's room that is its members; in a room the organization owns, whoever holds a seat there."""
    if conv.kind == "org":
        q = ("SELECT developer_id FROM organization_members WHERE organization_id = :o AND is_active = true "
             "AND (role = 'owner' OR can_approve) UNION SELECT owner_id FROM organizations WHERE id = :o")
        found = (await db.execute(sa_text(q), {"o": conv.org_id})).all()
    else:
        found = (await db.execute(sa_text(
            "SELECT developer_id FROM conversation_participants WHERE conversation_id = :c AND ptype = 'developer' "
            "AND state = 'active'"), {"c": conv.id})).all()
    return await deciders_among(conv.id, [r[0] for r in found], db=db)


async def answer_who(db: AsyncSession, conv: Any, asker_developer_id: Optional[int] = None) -> dict:
    """What the answer to an ask adds about who can decide. The request is stored by then, so a count that cannot be read
    is left out and logged, never an error to the asker."""
    try:
        return who_can_decide(await deciders_here(db, conv), asker_developer_id)
    except Exception as e:  # noqa: BLE001
        logger.warning("[CHAT] who can decide in %s was not read: %s: %s", conv.id, type(e).__name__, e)
        return {}


def who_can_decide(deciding: set, asker_developer_id: Optional[int] = None) -> dict:
    """What an answer says about that: how many (a member who asked does not count for their own ask), and the sentence
    where it is nobody."""
    n = len(set(deciding) - {asker_developer_id})
    return {"deciders_here": n} if n else {"deciders_here": 0, "note": NOBODY_DECIDES}


async def pending_count(db: AsyncSession, conversation_id: str, agent_did: str) -> int:
    return int((await db.execute(sa_text(
        "SELECT count(*) FROM chat_approvals WHERE conversation_id = :c AND requester_agent_did = :a "
        "AND status = 'pending' AND expires_at > now()"), {"c": conversation_id, "a": agent_did})).scalar_one())


async def pending_count_developer(db: AsyncSession, conversation_id: str, developer_id: int) -> int:
    """V0674 74-RA: pending_count for a member's asks."""
    return int((await db.execute(sa_text(
        "SELECT count(*) FROM chat_approvals WHERE conversation_id = :c AND requester_developer_id = :d "
        "AND status = 'pending' AND expires_at > now()"), {"c": conversation_id, "d": int(developer_id)})).scalar_one())


async def by_client_ref_developer(db: AsyncSession, developer_id: int, client_ref: str) -> Optional[ChatApproval]:
    """V0674 74-RA: by_client_ref for a member's asks."""
    return (await db.execute(select(ChatApproval).where(
        ChatApproval.requester_developer_id == int(developer_id), ChatApproval.client_ref == client_ref))).scalars().first()


async def by_client_ref(db: AsyncSession, agent_did: str, client_ref: str) -> Optional[ChatApproval]:
    return (await db.execute(select(ChatApproval).where(
        ChatApproval.requester_agent_did == agent_did,
        ChatApproval.client_ref == client_ref))).scalars().first()


async def fetch(db: AsyncSession, approval_id: str, *, fresh: bool = False) -> Optional[ChatApproval]:
    q = select(ChatApproval).where(ChatApproval.id == approval_id)
    if fresh:
        q = q.execution_options(populate_existing=True)
    return (await db.execute(q)).scalars().first()


async def list_for_conversation(db: AsyncSession, conversation_id: str, status: str = "pending",
                                limit: int = 50) -> List[ChatApproval]:
    q = select(ChatApproval).where(ChatApproval.conversation_id == conversation_id)
    if status == "pending":
        q = q.where(ChatApproval.status == "pending", ChatApproval.expires_at > sa_text("now()")).order_by(
            ChatApproval.created_at.asc())
    elif status == "decided":
        q = q.where(ChatApproval.status.in_(("approved", "denied"))).order_by(ChatApproval.decided_at.desc())
    else:
        q = q.order_by(ChatApproval.created_at.desc())
    return list((await db.execute(q.limit(max(1, min(int(limit or 50), 200))))).scalars().all())


async def waiting_for(db: AsyncSession, developer_id: int, now: _dt.datetime,
                      limit: int = 50) -> List[Tuple[ChatApproval, Conversation, Organization]]:
    """V0651 (y): the pending, unexpired requests in the organization rooms this registry hosts where `developer_id`
    decides (the org's owner, a member holding the owner role, or an active member the owner named an approver; the
    same rule as decider_role), oldest first, each with its room and organization. The rooms' own read authority (the
    live org table) is the caller's to apply: this only narrows by the decider rule.
    V0670 70-C1 (design B0b): and in the rooms hosted here whose owner named the organization (kind room with an org_id;
    a room's read authority is a seat, the caller's to apply too)."""
    q = mine_to_decide(developer_id, ChatApproval.status == "pending", ChatApproval.expires_at > now).limit(max(1, min(int(limit or 50), 200)))
    return [tuple(r) for r in (await db.execute(q)).all()]


def mine_to_decide(developer_id: int, *state):
    """The decider rule of waiting_for as a select of (ChatApproval, Conversation, Organization), oldest first, narrowed by `state`;
    the one place it stands, so that every list of what a person may decide asks the same question (91-IN)."""
    member = OrganizationMember
    return (select(ChatApproval, Conversation, Organization)
            .join(Conversation, Conversation.id == ChatApproval.conversation_id)
            .join(Organization, Organization.id == Conversation.org_id)
            .outerjoin(member, and_(member.organization_id == Organization.id,
                                    member.developer_id == int(developer_id), member.is_active.is_(True)))
            .where(Conversation.kind.in_(("org", "room")), Conversation.host_registry.is_(None),
                   or_(Organization.owner_id == int(developer_id), member.role == "owner", member.can_approve.is_(True)), *state)
            .order_by(ChatApproval.created_at.asc()))


async def of_rooms_read(db: AsyncSession, found: Sequence[Sequence[Any]], actor: Any) -> List[Sequence[Any]]:
    """The rows of `found` (approval, room, organization, ...) whose room `actor` reads today, each room's own read rule: an
    organization's room, the live org table; a room an organization owns (V0670 70-C1), the caller's own active seat in it (decide asks
    the same, through resolve_membership)."""
    from . import chat_service as cs
    member_of: Dict[str, bool] = {}
    kept: List[Sequence[Any]] = []
    for item in found:
        conv = item[1]
        key = conv.org_id if conv.kind == "org" else f"room:{conv.id}"
        if key not in member_of:
            if conv.kind == "org":
                member_of[key] = (await cs.actor_org_role(db, conv.org_id, actor)) is not None
            else:
                seat = await cs._my_row(db, conv.id, actor)
                member_of[key] = seat is not None and seat.state == "active"
        if member_of[key]:
            kept.append(item)
    return kept


# ---------------------------------------------------------------------------
# 91-IN: the plans that wait for a decision after their first one (stopped at a failed step, or asked to change a step)
# ---------------------------------------------------------------------------

def plan_waits(now: _dt.datetime):
    """The filter for them: a plan, approved, neither ended by its asker nor expired, and either stopped at a failed step or with a
    change of one step that still waits (the rules of resume_refusal and amend_decide_refusal)."""
    from ..models import ChatApprovalAmendment
    change = (select(ChatApprovalAmendment.id)
              .where(ChatApprovalAmendment.approval_id == ChatApproval.id, ChatApprovalAmendment.status == "pending",
                     ChatApprovalAmendment.expires_at > now)
              .exists())
    return and_(ChatApproval.is_plan.is_(True), ChatApproval.status == "approved", ChatApproval.plan_withdrawn_at.is_(None),
                ChatApproval.expires_at > now, or_(ChatApproval.plan_halted_at.isnot(None), change))


async def plans_waiting_in(db: AsyncSession, conversation_id: str, now: _dt.datetime, limit: int = 50) -> List[ChatApproval]:
    """A room's waiting plans, oldest first (the room's read rule is the caller's, as for its pending requests)."""
    q = select(ChatApproval).where(ChatApproval.conversation_id == conversation_id, plan_waits(now)).order_by(
        ChatApproval.created_at.asc()).limit(max(1, min(int(limit or 50), 200)))
    return list((await db.execute(q)).scalars().all())


async def plans_out(db: AsyncSession, rows: Sequence[Any], now: _dt.datetime) -> List[dict]:
    """Each waiting plan as its readers see it: serialize, with its steps and their changes (one statement for each, not one per plan)."""
    from ..models import ChatApprovalAmendment, ChatApprovalStep
    rows = list(rows)
    if not rows:
        return []
    ids = [r.id for r in rows]
    steps: Dict[str, List[Any]] = {}
    changes: Dict[str, List[Any]] = {}
    for st in (await db.execute(select(ChatApprovalStep).where(ChatApprovalStep.approval_id.in_(ids))
                                .order_by(ChatApprovalStep.step))).scalars().all():
        steps.setdefault(st.approval_id, []).append(st)
    for am in (await db.execute(select(ChatApprovalAmendment).where(ChatApprovalAmendment.approval_id.in_(ids))
                                .order_by(ChatApprovalAmendment.asked_at, ChatApprovalAmendment.id))).scalars().all():
        changes.setdefault(am.approval_id, []).append(am)
    agents, devs = await names_for(db, rows)
    return [serialize(r, now, requester_name=agents.get(requester_key(r)), decider_name=devs.get(r.decided_by_developer_id),
                      steps=steps.get(r.id, []), amendments=changes.get(r.id, [])) for r in rows]


async def names_for(db: AsyncSession, rows: Iterable[Any]) -> Tuple[Dict[str, str], Dict[int, str]]:
    """Display names: requesters by their agent card, deciders by their developer name."""
    from . import chat_service as cs
    rows = list(rows)
    asked = [r for r in rows if getattr(r, "requester_developer_id", None) is None]
    agent_keys = [cs.principal_key("agent", r.requester_agent_did) for r in asked]
    dev_ids = sorted({int(r.decided_by_developer_id) for r in rows if r.decided_by_developer_id is not None}
                     | {int(r.requester_developer_id) for r in rows if getattr(r, "requester_developer_id", None) is not None})
    keys = agent_keys + [cs.principal_key("developer", d) for d in dev_ids]
    names = await cs.display_names(db, keys) if keys else {}
    agents = {r.requester_agent_did: names.get(cs.principal_key("agent", r.requester_agent_did), "") for r in asked}
    # V0674 74-RA: a member's ask is named under requester_key(row), beside the agents' DIDs (looked up as before)
    agents.update({requester_key(r): names.get(cs.principal_key("developer", int(r.requester_developer_id)), "")
                   for r in rows if getattr(r, "requester_developer_id", None) is not None})
    devs = {d: names.get(cs.principal_key("developer", d), "") for d in dev_ids}
    return agents, devs


async def wait_until_decided(db: AsyncSession, approval_id: str, wait_s: float) -> Optional[ChatApproval]:
    """Read the record again every ~1.5 s while it is pending, for at most `wait_s` (20) seconds. The transaction is
    ended between reads, so no pooled connection is held while nothing happens."""
    deadline = asyncio.get_event_loop().time() + max(0.0, min(float(wait_s), WAIT_MAX_S))
    row = await fetch(db, approval_id, fresh=True)
    while row is not None:
        now = await db_now(db)
        if effective_status(row.status, row.expires_at, now) != "pending":
            return row
        left = deadline - asyncio.get_event_loop().time()
        if left <= 0 or stopping.is_stopping():      # a registry that stops answers as at the limit (DESIGN_90TA)
            return row
        await db.rollback()
        await stopping.sleep(min(WAIT_STEP_S, left))
        row = await fetch(db, approval_id, fresh=True)
    return row


# ---------------------------------------------------------------------------
# Presence (only when the registry or the org switched it on)
# ---------------------------------------------------------------------------

async def require_device_presence(db: AsyncSession, developer: Any, *, decision: str, rows: Sequence[Any],
                                  conversation_id: str, challenge_id: Optional[str], extra_facts: Optional[dict] = None) -> dict:
    """A user-verified device signature for this decision, through the existing step-up rail, or a refusal.

    The rail's own `stepup.require` passes on the password alone when an account has no factor and accepts an
    authenticator code; both are what a presence switch exists to rule out, so this asks for exactly one thing: a
    challenge approved on an enrolled device with user verification (`webauthn_uv`, recorded by the approve route).
    A challenge answered any other way is refused WITHOUT being spent (single-use binds answers, not refusals) and a
    fresh one is minted. No device enrolled = 403 by name; the decider can still deny, which never asks.

    ⚠ The strength of this rests on how a device is enrolled: see the security-sensitive backlog entry filed with
    this rail before the switch is turned on anywhere."""
    from .. import models
    from . import stepup
    from .governance_presence import announce_challenge
    if len(rows) > PRESENCE_BATCH_MAX:
        raise ApprovalError(422, f"a decision that needs presence covers at most {PRESENCE_BATCH_MAX} requests; "
                                 "decide them in smaller groups")
    factors = await stepup.available_factors(db, developer)
    if not factors["device"]:
        raise ApprovalError(403, "device_required: this decision needs a fingerprint on an enrolled phone, and this "
                                 "account has no enrolled device. Enroll one (Pocket, Approvals), or ask the owner "
                                 "to lower chat_approvals.presence. Denying never asks.")
    action_ref = action_ref_for(decision, [r.id for r in rows], conversation_id)
    reason = "presence required"
    if challenge_id:
        ch = await db.get(models.LiabilityChallenge, challenge_id)
        if ch is None or ch.developer_id != developer.id:
            reason = "challenge not found"
        elif not stepup.is_step_up_prompt(ch):          # V0683 83-DY: a mandate's confirmation never decides a request
            reason = stepup.NOT_A_STEP_UP
        elif ch.action_type != ACTION_TYPE or (ch.action_ref or "") != action_ref:
            reason = "the challenge was minted for a different decision"
        elif ch.status == "approved" and ch.method != "webauthn_uv":
            reason = (f"the challenge was answered with {ch.method or 'an unknown method'}; this decision needs an "
                      "enrolled device with user verification")
        else:
            ok, why = await stepup.consume_approved(db, developer, challenge_id, action_type=ACTION_TYPE,
                                                    action_ref=action_ref)
            if ok:
                return {"method": "webauthn_uv", "challenge_id": ch.id, "challenge_hash": ch.challenge_hash,
                        "nonce": ch.nonce, "device_id": ch.device_id, "signature": ch.signature,
                        "facts": ch.facts}
            reason = why
    ch = await stepup.mint_challenge(db, developer, action_type=ACTION_TYPE, action_ref=action_ref,
                                     facts=challenge_facts(decision, rows, conversation_id, extra=extra_facts))
    await db.commit()   # the phone must find the row the cue names
    title = rows[0].title if len(rows) == 1 else f"{len(rows)} approval requests"
    # 84-AB: nothing is decided yet, so the notice says so and where to finish it
    done = "approved" if decision == "approve" else "decided"
    await announce_challenge(int(developer.id), ch.id, action_type=ACTION_TYPE,
                             title="Waiting for your confirmation",
                             message=f"Not {done} yet. Confirm it in Pocket, Approvals: {title}"[:180])
    raise ApprovalError(428, "step_up_required", body={
        "error": "step_up_required",
        "message": "Confirm this decision on your phone (Pocket, Approvals), then send it again with challenge_id.",
        "reason": reason,
        "step_up": {
            "challenge_id": ch.id, "challenge_hash": ch.challenge_hash, "facts": ch.facts,
            "expires_at": iso(ch.expires_at), "ttl_seconds": stepup.CHALLENGE_TTL_SECONDS,
            "methods": ["device"],
            "how": "Approve it on your phone (Pocket, Approvals), then resend this decision with challenge_id.",
        },
    })


# ---------------------------------------------------------------------------
# V0678 77-P1: approval plans (DESIGN_2026-11-25_APPROVAL_PLANS.md, part P1)
# ---------------------------------------------------------------------------
# A plan is ONE approval row with steps (chat_approval_steps): one decision, one signed statement over the digest of the whole
# sequence (the steps are in the request's facts), one tap. Each step opens one act, once, read back like a single approval: the
# use is one conditional UPDATE that repeats every condition of a single use plus three (the step waits, the plan is not halted, and in
# an ordered plan every earlier step is used). A step the asking agent reports failed halts the plan: later steps refuse until the
# owner resumes it (a decision, signed, with presence where the room asks for it) or the asker ends it. A `restore` step stays usable
# until the plan's expiry plus an hour, and opens out of order once the plan cannot go on (halted, ended, expired, switched off) so the
# bracket always closes; one left unused then is told to the owner once.
# Rule 3: a plan row never opens an act as a single approval (consume_refusal, mark_consumed) and a single-act row never opens a step.

PLAN_STEPS_MIN, PLAN_STEPS_MAX = 2, 12
PLAN_EXPIRY_MAX_S = 12 * 3600
PLAN_USE_MARGIN_S = 1800            # the runner's own margin: a step opens only while this much of the plan is left
PLAN_RESTORE_GRACE_S = 3600         # a restore step stays usable this long after the plan's expiry
STEP_KINDS = ("step", "restore")
PLAN_MODES = ("off", "on", "production")


def plans_mode() -> str:
    """`CHAT_APPROVAL_PLANS` = off (default) | on (plans of non-production acts) | production (production steps too: decision 6, a
    release after sandbox plans, on its own card). A value nobody can read is `off`, with a WARNING: no plan is the safe direction."""
    raw = (os.getenv("CHAT_APPROVAL_PLANS", "off") or "off").strip().lower()
    if raw in PLAN_MODES:
        return raw
    logger.warning("[CHATAPPROVAL] CHAT_APPROVAL_PLANS=%r is not off|on|production: read as off", raw)
    return "off"


def normalize_steps(raw: Any, *, mode: str) -> Tuple[Optional[List[dict]], Optional[str]]:
    """A plan's steps as recorded: [{step, label, artifact_sha256, production, kind}], numbered 1..n in the order given. (None, None)
    for a request without steps; (None, reason) for steps that cannot stand. A plan has 2 to 12 steps, at least one of kind `step`."""
    if raw is None:
        return None, None
    if not isinstance(raw, (list, tuple)) or not (PLAN_STEPS_MIN <= len(raw) <= PLAN_STEPS_MAX):
        return None, f"a plan has {PLAN_STEPS_MIN} to {PLAN_STEPS_MAX} steps"
    out: List[dict] = []
    for i, x in enumerate(raw, 1):
        if not isinstance(x, dict):
            return None, f"step {i} must be an object with a label and an artifact_sha256"
        label = " ".join(str(x.get("label") or "").split())
        if not (1 <= len(label) <= LABEL_MAX):
            return None, f"step {i} needs a label of 1 to {LABEL_MAX} characters"
        kind = str(x.get("kind") or "step").strip().lower()
        if kind not in STEP_KINDS:
            return None, f"step {i}: kind is step or restore"
        try:
            sha = normalize_sha256(x.get("artifact_sha256"))
        except ApprovalError:
            sha = None
        if not sha:
            return None, f"step {i} must name the sha256 of the act it opens (artifact_sha256, 64 hexadecimal characters)"
        production = bool(x.get("production"))
        if production and mode != "production":
            return None, (f"step {i} is a production act: production plans come a release after sandbox plans, on their own card "
                          "(CHAT_APPROVAL_PLANS=production); ask the production act as a single approval")
        try:
            facts = normalize_act_facts(x.get("act_facts"))
        except ApprovalError as e:
            return None, f"step {i}: {e.detail}"
        out.append({"step": i, "label": label, "artifact_sha256": sha, "production": production, "kind": kind,
                    **({"act_facts": facts} if facts else {})})
    if not any(x["kind"] == "step" for x in out):
        return None, "a plan needs at least one step of kind step (restore steps close a bracket, they are not one)"
    return out, None


def _utc(ts: Optional[_dt.datetime]) -> Optional[_dt.datetime]:
    if ts is None:
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=_dt.timezone.utc)


# 91-CA: a card that states facts is approved only from a page that drew them: the page names the digest of what it drew (`shown`), and
# a page from before the field, which shows the card without its facts, names none
UNSEEN = af.UNSEEN


def unseen_request(rows: Iterable[Any], shown: Optional[Iterable[str]]) -> Optional[str]:
    """Why these requests may not be approved by a page that drew only the digests in `shown`, or None."""
    seen = set(shown or ())
    for row in rows:
        facts = getattr(row, "facts", None) or {}
        stated = facts.get("act_facts") or any((s or {}).get("act_facts") for s in facts.get("steps") or [])
        if stated and row.facts_digest not in seen:
            return UNSEEN
    return None


def unseen_change(am: Any, shown: Optional[Iterable[str]]) -> Optional[str]:
    """The same for one change of a step, by the change's own digest."""
    facts = getattr(am, "facts", None) or {}
    stated = any((facts.get(side) or {}).get("act_facts") for side in ("old", "new"))
    return UNSEEN if stated and am.facts_digest not in set(shown or ()) else None


def step_act_facts(row: Any, step: int, amendments: Optional[Sequence[Any]] = ()) -> Optional[dict]:
    """91-CA: what step `step` of a plan will do now: what its newest approved amendment brought, else what the plan asked. Pure."""
    done = [m for m in (amendments or ()) if int(m.step) == int(step) and m.status == "approved"]
    if done:
        last = max(done, key=lambda m: (_utc(m.decided_at), m.id))
        return ((last.facts or {}).get("new") or {}).get("act_facts")
    asked = (getattr(row, "facts", None) or {}).get("steps") or []
    return next((x.get("act_facts") for x in asked if int(x.get("step") or 0) == int(step)), None)


def plan_block(row: Any, steps: Optional[Sequence[Any]], now: _dt.datetime, *, amendments: Optional[Sequence[Any]] = None) -> dict:
    """A plan as its readers see it: its order, its halt, its end and each step's state and use (from the steps' own rows when read,
    else from the request's facts, every step then reading `waiting`). Pure."""
    facts_steps = (getattr(row, "facts", None) or {}).get("steps") or []
    by_n = {int(s.step): s for s in (steps or [])}
    out_steps = []
    for x in facts_steps:
        s = by_n.get(int(x.get("step") or 0))
        item = {"step": x.get("step"), "label": x.get("label"), "kind": x.get("kind"), "production": bool(x.get("production")),
                "artifact_sha256": x.get("artifact_sha256"), "state": getattr(s, "state", None) or "waiting"}
        if s is not None and s.artifact_sha256 != x.get("artifact_sha256"):
            # V0678 77-P2: amended by a decision of its own; the plan's signed facts keep the act first decided
            item.update({"label": s.label, "artifact_sha256": s.artifact_sha256, "decided_label": x.get("label"),
                         "decided_sha256": x.get("artifact_sha256")})
        # 91-CA: an amended step's facts are its amendment's, so without the amendments read such a step shows none
        shown = None if (amendments is None and "decided_sha256" in item) else step_act_facts(row, x.get("step") or 0, amendments)
        if shown:
            item["act_facts"] = shown
        if amendments is not None:
            item["amendments"] = [amendment_block(m, now) for m in amendments if int(m.step) == int(x.get("step") or 0)]
        if s is not None and s.used_at is not None:
            item["used"] = {"at": iso(s.used_at), "by_agent_did": s.used_by_agent_did, "act": s.used_act,
                            "act_sha256": s.used_act_sha256}
        if s is not None and s.failed_at is not None:
            item["failed"] = {"at": iso(s.failed_at), "note": s.failure_note}
        out_steps.append(item)
    exp = _utc(getattr(row, "expires_at", None))
    return {
        "ordered": bool(getattr(row, "plan_ordered", True)),
        "halted": ({"at": iso(row.plan_halted_at), "step": row.plan_halted_step} if getattr(row, "plan_halted_at", None) else None),
        "ended_by_asker_at": iso(getattr(row, "plan_withdrawn_at", None)),
        "resumes": len(getattr(row, "plan_resumes", None) or []),
        "restore_until": iso(exp + _dt.timedelta(seconds=PLAN_RESTORE_GRACE_S)) if exp else None,
        "steps_read": steps is not None,
        "steps": out_steps,
    }


async def plan_steps(db: AsyncSession, approval_id: str, *, lock: bool = False) -> List[Any]:
    from ..models import ChatApprovalStep
    q = select(ChatApprovalStep).where(ChatApprovalStep.approval_id == approval_id).order_by(ChatApprovalStep.step)
    if lock:
        q = q.with_for_update()
    return list((await db.execute(q.execution_options(populate_existing=True))).scalars().all())


def step_refusal(row: Any, steps: Sequence[Any], n: int, *, agent_did: Optional[str], act_sha256: str, now: _dt.datetime,
                 role: Optional[str], production: bool, mode: str, amendments: Sequence[Any] = (),
                 act_facts: Optional[dict] = None) -> Optional[Tuple[int, str]]:
    """Why step `n` of this plan may not open this act, as (status, sentence), or None when it may. The single use's conditions in its
    order (the record, the asker, the decision, the step's own use, the decider's right now, the production flag, the act), then the
    plan's (its window, the switch, the asker's end, the halt, the runner's margin, the order). Pure; mark_step_used repeats them."""
    if row is None:
        return 404, "approval request not found"
    if getattr(row, "requester_developer_id", None) is not None or (row.requester_agent_did or "").lower() != (agent_did or "").lower():
        return 403, f"only the agent that asked may use this plan's steps (it was asked by {requester_key(row)}); nothing opened"
    if not getattr(row, "is_plan", False):
        return 409, "this approval opens one act, not steps: use it without a step. Nothing opened"
    st = effective_status(row.status, row.expires_at, now)
    if st != "approved":
        return 409, f"this plan is {st}, not approved: nothing opened"
    s = next((x for x in steps if int(x.step) == int(n)), None)
    if s is None:
        return 404, f"this plan has no step {n}"
    if s.state == "used":
        return 409, (f"step {n} was already used: it opened {s.used_act!r} (sha256 {(s.used_act_sha256 or '')[:12]}...) at "
                     f"{iso(s.used_at)}. One step opens one act")
    if s.state == "failed":
        return 409, (f"step {n} failed at {iso(s.failed_at)}: the plan is halted until its owner resumes it (a restore step still "
                     "opens)")
    if role not in ("owner", "approver"):
        return 403, (f"its decider (developer {row.decided_by_developer_id}) no longer owns this organization or approves for it: "
                     "nothing opened")
    waiting_change = pending_amendment(amendments, n, now)          # V0678 77-P2: a change of this step waits for its decision
    if waiting_change is not None:
        return 409, (f"an amendment of step {n} ({waiting_change.id}) waits for a decision: the step opens nothing until it is "
                     "decided, withdrawn or expired")
    if production and not bool(s.production):
        return 409, f"step {n} was asked without production, so it cannot open a production act: nothing opened"
    if s.artifact_sha256 != act_sha256:
        return 409, f"step {n} names {s.artifact_sha256[:12]}..., this act {act_sha256[:12]}...: nothing opened"
    why = af.refusal(step_act_facts(row, n, amendments), act_facts)        # 91-CA: that step's own
    if why:
        return 409, f"step {n}: {why}"
    exp = _utc(row.expires_at)
    halted = getattr(row, "plan_halted_at", None) is not None
    if s.kind == "restore":
        until = exp + _dt.timedelta(seconds=PLAN_RESTORE_GRACE_S)
        if until <= now:
            return 409, f"the restore window of this plan closed at {iso(until)} (its expiry plus an hour): nothing opened"
    else:
        if mode == "off":
            return 409, "plans are switched off on this registry (CHAT_APPROVAL_PLANS): only a restore step still opens"
        if bool(s.production) and mode != "production":
            return 409, (f"step {n} is a production act and production plans are switched off on this registry "
                         "(CHAT_APPROVAL_PLANS is not production): only a restore step still opens")
        if getattr(row, "plan_withdrawn_at", None) is not None:
            return 409, f"the agent that asked ended this plan at {iso(row.plan_withdrawn_at)}: only its restore steps still open"
        if halted:
            return 409, (f"this plan is halted since step {row.plan_halted_step} failed at {iso(row.plan_halted_at)}: its owner "
                         "resumes it, or only its restore steps open")
        if exp <= now:
            return 409, f"this plan expired at {iso(exp)}: only its restore steps still open, until an hour after"
        if (exp - now).total_seconds() < PLAN_USE_MARGIN_S:
            return 409, (f"less than {PLAN_USE_MARGIN_S} s remain before this plan expires at {iso(exp)}: a step needs the runner's "
                         "margin; ask a new plan")
    # a restore step opens out of order once the plan cannot go on (halted, ended by its asker, expired, or plans switched off): the
    # bracket must close; in a plan that goes on it waits its turn like any step
    stopped = halted or getattr(row, "plan_withdrawn_at", None) is not None or exp <= now or mode == "off"
    if bool(getattr(row, "plan_ordered", True)) and not (s.kind == "restore" and stopped):
        earlier = next((x for x in steps if int(x.step) < int(n) and x.state != "used"), None)
        if earlier is not None:
            return 409, (f"step {n} comes after step {earlier.step}, which is {earlier.state}: in an ordered plan each step waits for "
                         "the ones before it")
    return None


async def mark_step_used(db: AsyncSession, approval_id: str, n: int, *, agent_did: str, act_label: str, act_sha256: str,
                         now: _dt.datetime, switched_off: bool = False) -> Optional[_dt.datetime]:
    """Record step `n`'s one use, or None when it was not usable at the moment of writing. ONE UPDATE repeats every condition
    step_refusal asked of the record (the step waits and names this act; the plan is an approved plan of this asker; a step's plan is
    neither halted nor ended and keeps the runner's margin, a restore step's window is open; in an ordered plan every earlier step is
    used, except for a restore step of a plan that cannot go on: halted, ended, expired or switched off), so two runners racing for one
    step open one act."""
    step_until = now + _dt.timedelta(seconds=PLAN_USE_MARGIN_S)
    restore_from = now - _dt.timedelta(seconds=PLAN_RESTORE_GRACE_S)
    res = await db.execute(sa_text(
        "UPDATE chat_approval_steps SET state = 'used', used_at = :now, used_by_agent_did = :a, used_act = :l, "
        "used_act_sha256 = :s "
        "WHERE approval_id = :id AND step = :n AND state = 'waiting' AND artifact_sha256 = :s "
        "AND NOT EXISTS (SELECT 1 FROM chat_approval_amendments m WHERE m.approval_id = :id AND m.step = :n "
        "  AND m.status = 'pending' AND m.expires_at > :now) "
        "AND EXISTS (SELECT 1 FROM chat_approvals a WHERE a.id = :id AND a.is_plan = true AND a.status = 'approved' "
        "  AND lower(a.requester_agent_did) = lower(:a) "
        "  AND ((chat_approval_steps.kind = 'step' AND a.plan_halted_at IS NULL AND a.plan_withdrawn_at IS NULL "
        "        AND a.expires_at > :until) "
        "    OR (chat_approval_steps.kind = 'restore' AND a.expires_at > :rfrom)) "
        "  AND (a.plan_ordered = false OR (chat_approval_steps.kind = 'restore' AND (a.plan_halted_at IS NOT NULL "
        "       OR a.plan_withdrawn_at IS NOT NULL OR a.expires_at <= :now OR :off)) "
        "    OR NOT EXISTS (SELECT 1 FROM chat_approval_steps e WHERE e.approval_id = :id AND e.step < :n AND e.state <> 'used'))) "
        "RETURNING used_at"),
        {"now": now, "a": agent_did, "l": act_label[:ACT_LABEL_MAX], "s": act_sha256, "id": approval_id, "n": int(n),
         "until": step_until, "rfrom": restore_from, "off": bool(switched_off)})
    got = res.first()
    return _utc(got[0]) if got is not None else None


def fail_refusal(row: Any, steps: Sequence[Any], n: int, *, agent_did: str) -> Optional[Tuple[int, str]]:
    """Why this agent may not report step `n` failed: only the asker, only a plan, only a step that opened its act (a failed one
    answers as done). Pure."""
    if row is None:
        return 404, "approval request not found"
    if getattr(row, "requester_developer_id", None) is not None or (row.requester_agent_did or "").lower() != (agent_did or "").lower():
        return 403, "only the agent that asked reports a step of its plan failed"
    if not getattr(row, "is_plan", False):
        return 409, "this approval is not a plan: it has no steps"
    s = next((x for x in steps if int(x.step) == int(n)), None)
    if s is None:
        return 404, f"this plan has no step {n}"
    if s.state == "waiting":
        return 409, f"step {n} was not used: only a step that opened its act can fail (nothing ran)"
    return None


async def mark_step_failed(db: AsyncSession, approval_id: str, n: int, *, agent_did: str, note: Optional[str],
                           now: _dt.datetime) -> bool:
    """A used step failed: the step reads failed and the plan halts at it (a plan already halted keeps its first halt). True when this
    call failed it, False when it already read failed. Both rows in the caller's transaction."""
    res = await db.execute(sa_text(
        "UPDATE chat_approval_steps SET state = 'failed', failed_at = :now, failure_note = :note "
        "WHERE approval_id = :id AND step = :n AND state = 'used' AND lower(used_by_agent_did) = lower(:a) RETURNING step"),
        {"now": now, "note": (note or None) and str(note)[:NOTE_MAX], "id": approval_id, "n": int(n), "a": agent_did})
    if res.first() is None:
        return False
    await db.execute(sa_text(
        "UPDATE chat_approvals SET plan_halted_at = :now, plan_halted_step = :n WHERE id = :id AND plan_halted_at IS NULL"),
        {"now": now, "n": int(n), "id": approval_id})
    return True


def resume_refusal(row: Any, *, decider_id: int, role: Optional[str], now: _dt.datetime) -> Optional[Tuple[int, str]]:
    """Why this developer may not resume this plan: a plan, approved, halted, unexpired, not ended by its asker; the organization's
    owner or a named approver now (an API key is refused by the route; an agent never decides). Pure."""
    if row is None:
        return 404, "approval request not found"
    if not getattr(row, "is_plan", False):
        return 409, "this approval is not a plan: there is nothing to resume"
    st = effective_status(row.status, row.expires_at, now)
    if st != "approved":
        return 409, f"this plan is {st}, not approved: there is nothing to resume"
    if getattr(row, "plan_halted_at", None) is None:
        return 409, "this plan is not halted: there is nothing to resume"
    if getattr(row, "plan_withdrawn_at", None) is not None:
        return 409, f"the agent that asked ended this plan at {iso(row.plan_withdrawn_at)}: ask a new plan"
    if _utc(row.expires_at) <= now:
        return 409, f"this plan expired at {iso(row.expires_at)}: ask a new plan"
    if role not in ("owner", "approver"):
        return 403, "only the organization's owner or a named approver resumes a plan"
    return None


def sign_or_say(stmt: Dict[str, Any], what: str) -> Dict[str, Any]:
    """Sign a statement with the registry's attestation signer, verified back; a statement it cannot sign or verify says so, never
    pretends (build_statement's rule)."""
    try:
        from .attestation_signer import sign_bundle, verify_bundle_signature
        sign_bundle(stmt)
        ok, why = verify_bundle_signature(dict(stmt))
        if not ok:
            logger.error("[CHATAPPROVAL] statement self-check failed for %s: %s", what, why)
            stmt["signature"] = None
            stmt["unsigned_reason"] = (f"The registry signed this statement but could not verify its own signature ({why}), so it is "
                                       "served unsigned.")
    except Exception as e:  # noqa: BLE001
        logger.warning("[CHATAPPROVAL] signer unavailable for %s: %s", what, e)
        stmt["signature"] = None
        stmt["unsigned_reason"] = "This registry could not reach its attestation signer, so the statement is recorded but not signed."
    return stmt


def build_resume_statement(row: Any, failed: Any, *, decided_at: _dt.datetime, decider_id: int, decider_name: str, role: str,
                           via: dict, presence: Optional[dict], registry: str = "") -> dict:
    """The owner's signed resume of a halted plan. It names the plan's request and the decision it resumes (the digest of that
    decision's statement), and the failed step with the use it records, because the resume reopens that step for one more use."""
    stmt: Dict[str, Any] = {
        "type": "theprotocol.chat-approval.plan-resume.v1",
        "registry": registry or None,
        "approval_id": row.id,
        "request_digest": row.facts_digest,
        "decision_digest": digest(row.decision_statement) if getattr(row, "decision_statement", None) else None,
        "failed_step": {"step": failed.step, "label": failed.label, "artifact_sha256": failed.artifact_sha256,
                        "used_at": iso(failed.used_at), "used_act": failed.used_act, "failed_at": iso(failed.failed_at),
                        "failure_note": failed.failure_note},
        "resumed_at": iso(decided_at),
        "resumed_by": {"developer_id": int(decider_id), "name": decider_name, "role": role},
        "via": via,
        "presence": presence,
        "signature": "",
    }
    return sign_or_say(stmt, row.id)


async def resume_plan(db: AsyncSession, row: Any, statement: dict, *, now: Optional[_dt.datetime] = None) -> bool:
    """Lift the halt for the ONE step the signed resume names: that step reads `waiting` again (its first use and failure stay in the
    statement just signed), the statement is appended to plan_resumes. Any OTHER step still `failed` was not named, so it is not
    reopened: the plan halts again at the lowest such step, and only a resume of its own (naming it) reopens it. One conditional
    UPDATE on the plan (still halted at the step we read), then the named step's, then the next halt if one is due. False when the
    plan changed meanwhile. In the caller's transaction."""
    import json as _json
    resumes = list(getattr(row, "plan_resumes", None) or []) + [statement]
    res = await db.execute(sa_text(
        "UPDATE chat_approvals SET plan_halted_at = NULL, plan_halted_step = NULL, plan_resumes = CAST(:r AS JSONB) "
        "WHERE id = :id AND is_plan = true AND status = 'approved' AND plan_halted_step = :n AND plan_withdrawn_at IS NULL "
        "RETURNING id"), {"r": _json.dumps(resumes), "id": row.id, "n": int(row.plan_halted_step)})
    if res.first() is None:
        return False
    n = int(row.plan_halted_step)
    await db.execute(sa_text(
        "UPDATE chat_approval_steps SET state = 'waiting', used_at = NULL, used_by_agent_did = NULL, used_act = NULL, "
        "used_act_sha256 = NULL, failed_at = NULL, failure_note = NULL "
        "WHERE approval_id = :id AND step = :n AND state = 'failed'"), {"id": row.id, "n": n})
    # session-tester's review of 77-P1: a resume reopens the step it names and no other; another failed step halts the plan again
    await db.execute(sa_text(
        "UPDATE chat_approvals SET plan_halted_at = :now, plan_halted_step = s.step "
        "FROM (SELECT min(step) AS step FROM chat_approval_steps WHERE approval_id = :id AND state = 'failed') s "
        "WHERE chat_approvals.id = :id AND s.step IS NOT NULL"),
        {"id": row.id, "now": now or _dt.datetime.now(_dt.timezone.utc)})
    return True


async def end_plan(db: AsyncSession, approval_id: str, *, agent_did: str, now: _dt.datetime) -> Optional[_dt.datetime]:
    """The asker ends an approved plan it no longer runs: its steps refuse from then on, its restore steps still open (until the plan's
    expiry plus an hour). None when it no longer could (already ended, not approved, another asker)."""
    res = await db.execute(sa_text(
        "UPDATE chat_approvals SET plan_withdrawn_at = :now WHERE id = :id AND is_plan = true AND status = 'approved' "
        "AND plan_withdrawn_at IS NULL AND lower(requester_agent_did) = lower(:a) RETURNING plan_withdrawn_at"),
        {"now": now, "id": approval_id, "a": agent_did})
    got = res.first()
    return _utc(got[0]) if got is not None else None


async def notify_unused_restores(db: AsyncSession, now: _dt.datetime, notify=None) -> int:
    """A plan whose restore window closed (its expiry plus an hour) with a restore step still waiting tells its decider and the
    organization's owner, once (plan_restore_noticed_at, written before the notice: told at most once), and counts it
    (chat_approval_plan_restore_unused_total, the alert's input). Returns how many plans were told about."""
    rows = (await db.execute(sa_text(
        "SELECT a.id, a.title, a.conversation_id, a.decided_by_developer_id, o.owner_id FROM chat_approvals a "
        "LEFT JOIN organizations o ON o.id = a.org_id "
        "WHERE a.is_plan = true AND a.status = 'approved' AND a.plan_restore_noticed_at IS NULL AND a.expires_at < :rfrom "
        "AND EXISTS (SELECT 1 FROM chat_approval_steps s WHERE s.approval_id = a.id AND s.kind = 'restore' AND s.state = 'waiting') "
        # a bracket that never opened (no step of kind `step` ever used) has nothing to put back: no notice (session-tester's nit)
        # (a resume resets its step to waiting, so a bracket that ran, failed, was resumed and then abandoned counts by its resumes)
        "AND (EXISTS (SELECT 1 FROM chat_approval_steps u WHERE u.approval_id = a.id AND u.kind = 'step' AND u.state <> 'waiting') "
        "     OR COALESCE(jsonb_array_length(a.plan_resumes), 0) > 0) "
        "ORDER BY a.expires_at LIMIT 50"), {"rfrom": now - _dt.timedelta(seconds=PLAN_RESTORE_GRACE_S)})).all()
    if not rows:
        return 0
    if notify is None:
        from ..background_tasks.push_notify import notify as _notify
        notify = _notify
    told = 0
    for aid, title, conv_id, decider, owner in rows:
        got = (await db.execute(sa_text(
            "UPDATE chat_approvals SET plan_restore_noticed_at = :now WHERE id = :id AND plan_restore_noticed_at IS NULL "
            "RETURNING id"), {"now": now, "id": aid})).first()
        await db.commit()
        if got is None:
            continue
        _count_restore_unused()
        logger.warning("[CHATAPPROVAL] plan %s ended with an unused restore step", aid)
        who = sorted({int(x) for x in (decider, owner) if x is not None})
        if who:
            await notify("chat.plan_restore_unused", who, title=f"A plan ended without its restore step: {str(title)[:80]}",
                         message="The plan's restore window closed with a restore step unused. Check what it was to put back.",
                         tags="warning", click=f"/ui#/pocket/ourchat/{conv_id}?approval={aid}")
        told += 1
    return told


try:  # the alert's input; metrics are best-effort
    from prometheus_client import Counter as _Counter
    _RESTORE_UNUSED = _Counter("chat_approval_plan_restore_unused_total", "Approval plans that ended with a restore step unused")
except Exception:  # pragma: no cover
    _RESTORE_UNUSED = None


def _count_restore_unused() -> None:
    if _RESTORE_UNUSED is not None:
        try:
            _RESTORE_UNUSED.inc()
        except Exception:  # noqa: BLE001
            pass


# ---------------------------------------------------------------------------
# V0678 77-P2: amending one unused step (DESIGN_2026-11-25_APPROVAL_PLANS.md, "Amending one step"; mig 0296)
# ---------------------------------------------------------------------------
# A waiting step's act can be replaced only by a new decision: the asker asks (the step, the old hash and the new one), the owner or
# an approver decides it, signed in, with presence where approving asks for it, and the decision is a signed statement of its own that
# names the plan's decision it amends. The plan's signed facts never change. While an amendment waits its step opens nothing (neither
# act); approved, the step's row carries the new act and the old one is refused; denied, withdrawn or expired, the old act again.

AMEND_EXPIRY_DEFAULT_S = 3600
AMEND_EXPIRY_MIN_S = 60


def new_amendment_id() -> str:
    return "ama_" + secrets.token_hex(16)


async def plan_amendments(db: AsyncSession, approval_id: str, *, lock: bool = False) -> List[Any]:
    from ..models import ChatApprovalAmendment
    q = (select(ChatApprovalAmendment).where(ChatApprovalAmendment.approval_id == approval_id)
         .order_by(ChatApprovalAmendment.asked_at, ChatApprovalAmendment.id))
    if lock:
        q = q.with_for_update()
    return list((await db.execute(q.execution_options(populate_existing=True))).scalars().all())


def amendment_status(am: Any, now: _dt.datetime) -> str:
    """An amendment's status as its readers see it: a pending one past its expiry reads `expired`."""
    if am.status == "pending" and _utc(am.expires_at) <= now:
        return "expired"
    return am.status


def pending_amendment(amendments: Sequence[Any], n: int, now: _dt.datetime) -> Optional[Any]:
    """The amendment of step `n` that waits for a decision now (pending and unexpired), if any. Pure."""
    return next((m for m in (amendments or ()) if int(m.step) == int(n) and amendment_status(m, now) == "pending"), None)


def amend_refusal(row: Any, steps: Sequence[Any], amendments: Sequence[Any], n: int, *, agent_did: Optional[str],
                  new_sha256: Optional[str], now: _dt.datetime, mode: str,
                  act_facts: Optional[dict] = None) -> Optional[Tuple[int, str]]:
    """Why this agent may not ask to amend step `n` to the act `new_sha256`, as (status, sentence), or None. Only the asker, only a
    decided plan that can still run, only a waiting step, one waiting amendment per step, and a different act. Pure."""
    if row is None:
        return 404, "approval request not found"
    if getattr(row, "requester_developer_id", None) is not None or (row.requester_agent_did or "").lower() != (agent_did or "").lower():
        return 403, f"only the agent that asked may amend this plan's steps (it was asked by {requester_key(row)})"
    if not getattr(row, "is_plan", False):
        return 409, "this approval opens one act, not steps: ask a new approval for another act"
    if mode == "off":
        return 409, "plans are switched off on this registry (CHAT_APPROVAL_PLANS): no step is amended"
    st = effective_status(row.status, row.expires_at, now)
    if st != "approved":
        return 409, f"this plan is {st}, not approved: amend a decided plan, or ask the plan again"
    if getattr(row, "plan_withdrawn_at", None) is not None:
        return 409, f"the agent that asked ended this plan at {iso(row.plan_withdrawn_at)}: ask a new plan"
    if _utc(row.expires_at) <= now:
        return 409, f"this plan expired at {iso(row.expires_at)}: ask a new plan"
    s = next((x for x in steps if int(x.step) == int(n)), None)
    if s is None:
        return 404, f"this plan has no step {n}"
    if s.state == "used":
        return 409, f"step {n} was already used: it opened {s.used_act!r}. Only a waiting step's act can be amended"
    if s.state != "waiting":
        return 409, f"step {n} is {s.state}: only a waiting step's act can be amended (a failed step waits again once resumed)"
    p = pending_amendment(amendments, n, now)
    if p is not None:
        return 409, f"an amendment of step {n} ({p.id}) already waits for a decision: withdraw it, or wait for the decision"
    if not new_sha256:
        return 422, "name the sha256 of the act the step should open instead (artifact_sha256, 64 hexadecimal characters)"
    if new_sha256 == s.artifact_sha256:
        return 422, f"step {n} already opens that act ({new_sha256[:12]}...): nothing to amend"
    if act_facts is None and step_act_facts(row, n, amendments) is not None:
        return 422, f"step {n}'s card shows what its act will do: a change names the new act's act_facts"
    return None


def amendment_facts(row: Any, s: Any, *, amendment_id: str, new_label: str, new_sha256: str, reason: Optional[str],
                    agent_did: str, asked_at: _dt.datetime, expires_at: _dt.datetime, client_ref: str,
                    old_act_facts: Optional[dict] = None, new_act_facts: Optional[dict] = None) -> dict:
    """What an amendment asks, as its decider decides it: the plan (its request and its decision, by digest), the step, the act it
    opens now and the one it would open. Its digest is what the amendment's statement names."""
    return {
        "type": "theprotocol.chat-approval.plan-amendment-request.v1",
        "amendment_id": amendment_id,
        "approval_id": row.id,
        "conversation_id": row.conversation_id,
        "request_digest": row.facts_digest,
        "decision_digest": digest(row.decision_statement) if getattr(row, "decision_statement", None) else None,
        "step": int(s.step),
        "kind": s.kind,
        "production": bool(s.production),
        "old": {"label": s.label, "artifact_sha256": s.artifact_sha256, **({"act_facts": old_act_facts} if old_act_facts else {})},
        "new": {"label": new_label, "artifact_sha256": new_sha256, **({"act_facts": new_act_facts} if new_act_facts else {})},
        "reason": reason,
        "asked_by_agent_did": agent_did,
        "asked_at": iso(asked_at),
        "expires_at": iso(expires_at),
        "client_ref": client_ref,
    }


def amend_decide_refusal(row: Any, steps: Sequence[Any], am: Any, *, role: Optional[str],
                         now: _dt.datetime) -> Optional[Tuple[int, str]]:
    """Why this developer may not decide this amendment now: it waits (pending, unexpired), its plan still runs and its step still
    waits on the old act; the organization's owner or a named approver now. Pure (an API key is refused by the route)."""
    if row is None:
        return 404, "approval request not found"
    if am is None or am.approval_id != row.id:
        return 404, "this plan has no amendment by that id"
    st = amendment_status(am, now)
    if st != "pending":
        return 409, f"this amendment is {st}: an amendment is decided once"
    pst = effective_status(row.status, row.expires_at, now)
    if pst != "approved" or getattr(row, "plan_withdrawn_at", None) is not None or _utc(row.expires_at) <= now:
        return 409, "its plan no longer runs (expired, ended or not approved): nothing is amended"
    s = next((x for x in steps if int(x.step) == int(am.step)), None)
    if s is None or s.state != "waiting" or s.artifact_sha256 != am.old_sha256:
        return 409, f"step {am.step} changed since the amendment was asked: nothing is amended"
    if role not in ("owner", "approver"):
        return 403, "only the organization's owner or a named approver decides an amendment"
    return None


def build_amendment_statement(row: Any, am: Any, *, decision: str, decided_at: _dt.datetime, decider_id: int, decider_name: str,
                              role: str, via: dict, presence: Optional[dict], registry: str = "",
                              note: Optional[str] = None) -> dict:
    """The decision on one amendment, signed: it names the plan's request and the decision it amends (by digest), the amendment's
    own facts (by digest), the step, the act it opened and the one it opens now. A second statement beside the first, which never
    changes."""
    stmt: Dict[str, Any] = {
        "type": "theprotocol.chat-approval.plan-amendment.v1",
        "registry": registry or None,
        "approval_id": row.id,
        "amendment_id": am.id,
        "conversation_id": row.conversation_id,
        "request_digest": row.facts_digest,
        "decision_digest": digest(row.decision_statement) if getattr(row, "decision_statement", None) else None,
        "amendment_digest": am.facts_digest,
        "step": int(am.step),
        "old": {"label": am.old_label, "artifact_sha256": am.old_sha256},
        "new": {"label": am.new_label, "artifact_sha256": am.new_sha256},
        "decision": decision,
        "note": note,
        "decided_at": iso(decided_at),
        "decided_by": {"developer_id": int(decider_id), "name": decider_name, "role": role},
        "via": via,
        "presence": presence,
        "signature": "",
    }
    return sign_or_say(stmt, am.id)


async def expire_amendments(db: AsyncSession, approval_id: str, n: int, now: _dt.datetime) -> None:
    """Pending amendments of step `n` past their expiry read `expired` in the record too (so a new one may wait)."""
    await db.execute(sa_text(
        "UPDATE chat_approval_amendments SET status = 'expired' WHERE approval_id = :a AND step = :n AND status = 'pending' "
        "AND expires_at <= :now"), {"a": approval_id, "n": int(n), "now": now})


async def mark_amendment_decided(db: AsyncSession, am: Any, *, approve: bool, statement: dict, decider_id: int, role: str,
                                 presence_method: Optional[str], note: Optional[str], now: _dt.datetime) -> bool:
    """Record the decision: one conditional UPDATE on the amendment (still pending, unexpired), then, when approved, one on the step
    (still waiting on the old act) that writes the new act. False when either no longer could (the caller rolls back). In the
    caller's transaction."""
    import json as _json
    res = await db.execute(sa_text(
        "UPDATE chat_approval_amendments SET status = :st, decided_by_developer_id = :d, decided_by_role = :r, decided_at = :now, "
        "presence_method = :pm, decision_note = :note, decision_statement = CAST(:j AS JSONB) "
        "WHERE id = :id AND status = 'pending' AND expires_at > :now RETURNING id"),
        {"st": "approved" if approve else "denied", "d": int(decider_id), "r": role, "now": now, "pm": presence_method,
         "note": (note or None) and str(note)[:NOTE_MAX], "j": _json.dumps(statement), "id": am.id})
    if res.first() is None:
        return False
    if not approve:
        return True
    res = await db.execute(sa_text(
        "UPDATE chat_approval_steps SET artifact_sha256 = :new, label = :label "
        "WHERE approval_id = :a AND step = :n AND state = 'waiting' AND artifact_sha256 = :old RETURNING step"),
        {"new": am.new_sha256, "label": am.new_label, "a": am.approval_id, "n": int(am.step), "old": am.old_sha256})
    return res.first() is not None


async def end_amendment(db: AsyncSession, am_id: str, *, agent_did: str) -> bool:
    """The asker withdraws an amendment that still waits: its step opens its old act again. False when it no longer waited."""
    res = await db.execute(sa_text(
        "UPDATE chat_approval_amendments SET status = 'withdrawn' WHERE id = :id AND status = 'pending' "
        "AND lower(asked_by_agent_did) = lower(:a) RETURNING id"), {"id": am_id, "a": agent_did})
    return res.first() is not None


def amendment_block(am: Any, now: _dt.datetime, *, include_statement: bool = True) -> dict:
    out = {"id": am.id, "step": am.step, "status": amendment_status(am, now),
           "old": {"label": am.old_label, "artifact_sha256": am.old_sha256},
           "new": {"label": am.new_label, "artifact_sha256": am.new_sha256},
           "reason": am.reason, "asked_by_agent_did": am.asked_by_agent_did, "asked_at": iso(am.asked_at),
           "expires_at": iso(am.expires_at), "decided_at": iso(am.decided_at), "decided_by_developer_id": am.decided_by_developer_id,
           "decided_by_role": am.decided_by_role, "facts_digest": am.facts_digest}
    for side in ("old", "new"):                # 91-CA: both sets, as the decider is shown them
        shown = ((getattr(am, "facts", None) or {}).get(side) or {}).get("act_facts")
        if shown:
            out[side]["act_facts"] = shown
    if include_statement:
        out["statement"] = am.decision_statement
    return out



def current_plan_steps_facts(row: Any, steps: Sequence[Any], amendments: Sequence[Any] = ()) -> dict:
    """V0678 77-P2 (session-tester's re-check): a plan's steps as the phone shows them for a decision made after the plan's own (a
    resume, an amendment): from the steps' CURRENT rows, so an approved amendment shows its new act, never the act first decided."""
    out = []
    for x in sorted(steps, key=lambda y: int(y.step)):
        shown = step_act_facts(row, x.step, amendments)
        out.append({"approval_id": row.id, "step": int(x.step), "label": x.label, "kind": x.kind, "production": bool(x.production),
                    "sha256_tail": str(x.artifact_sha256 or "")[-12:], **({"act_facts": shown} if shown else {})})
    return {"plan_steps": out}


def amendment_challenge_facts(am: Any) -> dict:
    """V0678 77-P2 (session-tester's review): what the phone shows and signs for an amendment's approval: the step, the act it opens
    now and the act it would open, each by its label and the tail of its hash (the plan's own facts show only the act first decided)."""
    asked = getattr(am, "facts", None) or {}
    sides = {}
    for side, label, sha in (("old", am.old_label, am.old_sha256), ("new", am.new_label, am.new_sha256)):
        shown = (asked.get(side) or {}).get("act_facts")        # 91-CA
        sides[side] = {"label": label, "sha256_tail": str(sha or "")[-12:], **({"act_facts": shown} if shown else {})}
    return {"amendment": {"amendment_id": am.id, "step": int(am.step), **sides}}
