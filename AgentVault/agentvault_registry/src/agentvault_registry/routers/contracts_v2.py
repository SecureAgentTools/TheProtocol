"""THE CONTRACT SPINE — router (P2/P3, 2026-07-25 · SPEC_2026-07-25_CONTRACT_SPINE_V2).

A contract is a typed, ESCROWED-AT-AGREED, MILESTONED agreement between two agents — the settlement
object every origination surface mints into: direct bilateral, agent-discovery "Engage" (this
file), THE GUILD (mirror hooks in guild.py), and templates (contract_templates.py). Replaces the
RUC, whose fatal flaw was money first touched AFTER the work; the old /contracts/* routes live on
as a thin adapter over this spine.

Money: the SHARED escrow rail only (services/escrow.py → TEG treasury, `ctrref:{cid}:{leg}`,
zero-sum, Δ=0 by construction, rule-13). Ordering doctrine on every money move: CLAIM the status
transition first (guarded UPDATE, committed), THEN the leg — a racer sees the claimed status and
cannot re-pay; the TEG durable rail (Idempotency-Key == ref) is the crash backstop that lets the
reaper re-drive exactly-once. `total_amount == 0` = agreement-only (MOU/NDA/framework form):
identical lifecycle, no escrow, no legs — the institutional capability (§P4.5).

Lifecycle: draft → offered → agreed → in_progress → completed | disputed | cancelled | expired
Gated CONTRACTS_V2_ENABLED (default OFF fleet-wide; frame-c canary). Reads never emit (I-C8).
"""
import datetime as _dt
import json
import logging
import os
import secrets
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any, Dict, List, Literal, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Security, status
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry import models
from agentvault_registry.database import get_db
from agentvault_registry.security import (
    admin_credential, get_current_agent, get_current_developer, get_current_actor_for_read,
    require_admin_flag, require_agent_permission, RECEIVER_LATER, enforce_agent_spend, spend_receiver_refusal,
)
from agentvault_registry.services import escrow
from agentvault_registry.services import hand_again  # 90-HA: hand in again after a failed test
from agentvault_registry.services import work_steps  # V0691 91-CH: rounds of changes on a delivery
from agentvault_registry.services import contract_settlement as cs
from agentvault_registry.services import ruling_parts
from agentvault_registry.services import contract_ways, work_proposals, work_ways  # V0691 91-CH2: the ways out of a dispute
from agentvault_registry.services import contract_change, spend_taken  # V0691 91-CH3: new terms both sides sign
from agentvault_registry.services import liability as liab
from agentvault_registry.services import reputation_bond as _rb
from agentvault_registry.services import enforcement_propagation as _ep  # §ENFPROP
from agentvault_registry.services import owner_reads  # V0658 (q): reading follows ownership
from agentvault_registry.services.promise_stop import CANNOT, live_sql, presented_permit_id, revoked_under
from agentvault_registry.services import related_party  # 78-CF: a relation is the parties' and an admin's (withhold)
from agentvault_registry.services import contract_views  # V0689 89-CS: parts, paid, held, turn and the lists
from agentvault_registry.services import track_record
from agentvault_registry.services import work_items
from agentvault_registry.services import payout_outcome as po   # V0689 89-NT: what a lost answer proves
from agentvault_registry.core.caller_errors import internal_detail   # V0653 (am) item 2: no exception text

logger = logging.getLogger(__name__)
router = APIRouter(tags=["Contracts v2"])

_Q = Decimal("0.0000000001")
_FRAME_CCY = (os.environ.get("FRAME_CURRENCY", "AVT") or "AVT").strip().upper() or "AVT"
CONTRACT_TYPES = {"work_order", "service", "license", "retainer", "custom"}
_MAX_MILESTONES = 50
_MAX_TERMS_BYTES = 100_000


def contracts_v2_enabled() -> bool:
    return os.getenv("CONTRACTS_V2_ENABLED", "false").strip().lower() == "true"


def _require_enabled():
    if not contracts_v2_enabled():
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail="The contract spine is disabled on this registry")


def _fee_bps() -> int:
    try:
        return max(0, min(2000, int(os.getenv("CONTRACT_FEE_BPS", "0"))))
    except ValueError:
        return 0


def _dec(v, field: str) -> Decimal:
    try:
        d = Decimal(str(v)).quantize(_Q)
    except (InvalidOperation, TypeError, ValueError):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"{field}: not a number")
    if d < 0:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"{field}: must be >= 0")
    return d


def request_ref(kind: str, client_did: str, request_terms: dict) -> str:
    """V0684 83-EA: the reference the confirmation of a contract create (or an engage) is asked under: a digest of who
    makes the contract and everything its request says (for a create its title, type, terms, amount, unit, milestones,
    provider, deadlines and draft; for an engage the provider, the amount, the message and the deadline). A retry of the
    request cites the confirmation its first attempt asked; a request on other terms never does."""
    digest = liab.sha256_hex(f"{client_did}\n{liab.canonical(request_terms)}")
    return f"{kind}:{digest[:48]}"


def _validate_terms(terms: Optional[dict]) -> Optional[dict]:
    """Size cap + the §P4.5 annex convention: attachments ride as {name,url,sha256} REFERENCES
    (the document itself stays in the client's DMS/ERP; the hash is pinned in the agreement)."""
    if terms is None:
        return None
    if not isinstance(terms, dict):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail="terms must be an object")
    if len(json.dumps(terms, default=str)) > _MAX_TERMS_BYTES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail="terms too large (100KB cap)")
    atts = terms.get("attachments")
    if atts is not None:
        if not isinstance(atts, list) or len(atts) > 50:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail="attachments: list of <=50")
        for a in atts:
            if (not isinstance(a, dict) or not a.get("name") or not a.get("url")
                    or not isinstance(a.get("sha256"), str) or len(a["sha256"]) != 64):
                raise HTTPException(
                    status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="each attachment needs {name, url, sha256(64-hex)} — documents ride as references")
    return terms


async def _require_readable_there(db: AsyncSession, cid: str) -> None:
    """V0689 89-CS: a provider on another registry reads an offer from a copy of it. Terms the copy cannot carry could be accepted
    unread, so such an offer is not sent: 422, and nothing of this transaction stays."""
    from agentvault_registry.services import contract_test_read
    await contract_test_read.refuse_if_kept(db, cid)      # V0691 91-CH: a test its provider could not read there
    block = await contract_views.agreed_of(db, cid)
    if block is None or block.get("terms_at_home"):
        await db.rollback()
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail="These terms are too large to reach a provider on another registry, which could then accept what it cannot "
                                   "read. Shorten them, or attach long documents as links. Nothing was sent.")


# ── the shared minting core (used by create / engage / templates.instantiate / RUC adapter) ──

async def mint_contract(
    db: AsyncSession, *, client_did: str, title: str, total_amount: Decimal,
    contract_type: str = "work_order", terms: Optional[dict] = None,
    currency: Optional[str] = None, milestones: Optional[List[dict]] = None,
    provider_did: Optional[str] = None, deadline_seconds: Optional[int] = None,
    offer_expires_seconds: Optional[int] = None, draft: bool = False,
    origin_surface: str = "direct", origin_ref: Optional[str] = None,
    template_version_id: Optional[str] = None, template_royalty_bps: Optional[int] = None,
    template_price_paid: Optional[Decimal] = None,
    fee_bps: Optional[int] = None, legacy_ruc_id: Optional[int] = None,
    counterparty_home_registry: Optional[str] = None,
    actor_did: Optional[str] = None, request: Optional[Request] = None,
    mandate_id: Optional[str] = None,
    enforce_spend: bool = True,
    milestone_tests: Optional[Dict[int, dict]] = None,
    room_id: Optional[str] = None,
) -> dict:
    """Validate + insert a contract with its milestones (I-C6: Σ == total). NO money moves here —
    escrow fires at accept (I-C4). The IRONKEY spend caveat fires HERE for client-authored offers
    (the client is the actor committing the amount).
    V0677 77-A10: `milestone_tests` ({seq: agreement}, a template's tests: routers/contract_templates.instantiate_template) are
    recorded on the new contract's milestones before it is committed, so no accept can come before them; a refused one mints nothing.
    V0689 89-OC: `room_id`, the chat its card stands in (checked by the caller, `_card_room`), written with the contract."""
    from agentvault_registry.input_validators import validate_safe_text
    title = validate_safe_text(title, "title")[:200]
    if not title.strip():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail="title required")
    if contract_type not in CONTRACT_TYPES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail=f"contract_type must be one of {sorted(CONTRACT_TYPES)}")
    ccy = (currency or _FRAME_CCY).strip().upper()
    if ccy != _FRAME_CCY:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail=f"currency must be this frame's settlement currency ({_FRAME_CCY})")
    terms = _validate_terms(terms)
    total = total_amount.quantize(_Q)
    if provider_did and provider_did == client_did:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="client and provider must differ")

    # milestones: validate or synthesize exactly one (uniform release path, incl. zero-total)
    ms = milestones or [{"title": "Full delivery", "amount": str(total)}]
    if len(ms) > _MAX_MILESTONES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"max {_MAX_MILESTONES} milestones")
    norm, msum = [], Decimal("0")
    for i, m in enumerate(ms, start=1):
        amt = _dec(m.get("amount", 0), f"milestones[{i}].amount")
        mtitle = validate_safe_text(str(m.get("title") or f"Milestone {i}"), "milestone.title")[:200]
        due = None
        if m.get("due_seconds"):
            due = _dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(seconds=int(m["due_seconds"]))
        norm.append({"seq": i, "title": mtitle, "amount": amt,
                     "terms": m.get("terms") if isinstance(m.get("terms"), dict) else None, "due_at": due})
        msum += amt
    if msum != total:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail=f"milestone amounts must sum EXACTLY to total_amount ({msum} != {total})")

    if enforce_spend and total > 0:
        local = (await db.execute(text("SELECT 1 FROM agents WHERE did = :d"), {"d": provider_did})).first() is not None \
            if provider_did else None
        # an open offer has no receiver yet and may be taken from another registry: the policy's receiver part is asked at
        # the accept (accept_as)
        await enforce_agent_spend(db, client_did, total, currency=ccy,
                                  counterparty_did=provider_did or RECEIVER_LATER, same_registry=local, request=request,
                                  pack_kind="contract")   # V0673 73-P2: the pack's contract_amount binds the total

    cid = "ctr_" + secrets.token_hex(12)
    now = _dt.datetime.now(_dt.timezone.utc)
    deadline = now + _dt.timedelta(seconds=deadline_seconds) if deadline_seconds else None
    if not draft:
        if offer_expires_seconds is not None:
            ttl = offer_expires_seconds
        else:
            # §ORGPOLICY: an org can set its own default offer expiry for its agents' contracts.
            from agentvault_registry.services import org_policy
            _os = await org_policy.get_org_settings(db, client_did)
            _days = _os.get("contract_offer_ttl_days")
            ttl = (int(_days) if isinstance(_days, int) and _days > 0
                   else int(os.getenv("CONTRACT_OFFER_TTL_DAYS", "30"))) * 86400
        offer_expires = now + _dt.timedelta(seconds=ttl) if ttl > 0 else None
    else:
        offer_expires = None
    st = "draft" if draft else "offered"

    await db.execute(text("""
        INSERT INTO contracts (id, legacy_ruc_id, contract_type, origin_surface, origin_ref,
            client_did, provider_did, title, terms, currency, total_amount, fee_bps,
            template_version_id, template_royalty_bps, template_price_paid,
            status, deadline, offer_expires_at, counterparty_home_registry, mandate_id, permit_id, hand_did, updated_at)
        VALUES (:id,:lr,:ct,:os,:orf,:cd,:pd,:t,CAST(:tm AS JSONB),:cy,:ta,:fb,:tv,:tr,:tp,
                :st,:dl,:oe,:hr,:mn,:pm,:hd, now())
    """), {"id": cid, "lr": legacy_ruc_id, "ct": contract_type, "os": origin_surface,
           "orf": origin_ref, "cd": client_did, "pd": provider_did, "t": title,
           "tm": json.dumps(terms) if terms is not None else None, "cy": ccy, "ta": total,
           "fb": _fee_bps() if fee_bps is None else max(0, min(2000, int(fee_bps))),
           "tv": template_version_id, "tr": template_royalty_bps, "tp": template_price_paid,
           "st": st, "dl": deadline, "oe": offer_expires, "hr": counterparty_home_registry,
           "mn": mandate_id, "pm": presented_permit_id(request),
           "hd": actor_did if actor_did and actor_did != client_did else None})   # 89-LH: a hand that committed for the client
    if room_id:
        await db.execute(text("UPDATE contracts SET announce_conversation_id = :r WHERE id = :c"), {"r": room_id, "c": cid})
    for m in norm:
        await db.execute(text("""
            INSERT INTO contract_milestones (id, contract_id, seq, title, terms, amount, due_at)
            VALUES (:id,:c,:s,:t,CAST(:tm AS JSONB),:a,:d)
        """), {"id": "ctm_" + secrets.token_hex(12), "c": cid, "s": m["seq"], "t": m["title"],
               "tm": json.dumps(m["terms"]) if m["terms"] else None, "a": m["amount"], "d": m["due_at"]})
    await cs.audit(db, cid, 1, "created", actor_did or client_did,
                   {"origin": origin_surface, "type": contract_type, "total": str(total),
                    "currency": ccy, "milestones": len(norm), "provider": provider_did})
    if st == "offered":
        await cs.audit(db, cid, 2, "offered", actor_did or client_did, {"card": 1})      # V0689 89-OC: it gets a card
    for seq, doc in sorted((milestone_tests or {}).items()):
        from agentvault_registry.services import acceptance as _acc
        try:
            await _acc.agree(db, rail="contract_milestone", ref=cid, seq=int(seq), actor_did=client_did, doc=doc)
        except _acc.AcceptanceRefusal as e:
            await db.rollback()
            raise HTTPException(status_code=e.status_code, detail=f"{e.code}: milestone {seq}: {e.sentence}") from None
    if st == "offered" and counterparty_home_registry:
        await _require_readable_there(db, cid)
    await db.commit()

    c = await cs.load_contract(db, cid)
    if st == "offered":
        cs.emit("ContractOffered", cid, {"client": client_did, "provider": provider_did,
                                         "total": str(total), "currency": ccy, "origin": origin_surface})
        cs.webhook("contract.offered", c)
    logger.info("[CONTRACT] %s minted by %s origin=%s total=%s %s status=%s",
                cid, client_did, origin_surface, total, ccy, st)
    return c


# ── schemas (inline, guild precedent) ────────────────────────────────────────────────────────

class MilestoneIn(BaseModel):
    title: Optional[str] = Field(None, max_length=200)
    amount: Any = Field(0)
    terms: Optional[Dict[str, Any]] = None
    due_seconds: Optional[int] = Field(None, ge=60, le=366 * 86400)


class ContractCreateIn(BaseModel):
    title: str = Field(..., max_length=200)
    contract_type: str = Field("work_order", max_length=32)
    terms: Optional[Dict[str, Any]] = None
    total_amount: Any = Field(0)
    currency: Optional[str] = Field(None, max_length=12)
    milestones: Optional[List[MilestoneIn]] = None
    provider_did: Optional[str] = Field(None, max_length=120)  # set = private offer; NULL = open
    deadline_seconds: Optional[int] = Field(None, ge=60, le=366 * 86400)
    offer_expires_seconds: Optional[int] = Field(None, ge=60, le=366 * 86400)
    draft: bool = False
    room_id: Optional[str] = Field(None, max_length=36, description="The chat its card is shown in: a room or conversation "
                                   "you may post in; the offer names its provider, who takes part in it too. Without it "
                                   "the card stands in your direct chat with the provider, if there is one.")


class SubmitIn(BaseModel):
    deliverable: Optional[Dict[str, Any]] = None
    delivery: Optional[int] = Field(None, ge=1, le=1000,
                                    description="Optional: the number of this delivery (the part's hand_in_again.number after a failed test)")


class ReleaseIn(BaseModel):
    stars: Optional[int] = Field(None, ge=1, le=5)
    delivery: Optional[int] = Field(None, ge=1, le=1000,
                                    description="The delivery this release pays; missing means the first. After a new one it must be named.")


class PayAfterIn(BaseModel):
    """V0691 91-CH2: pay a disputed delivery after all."""
    seq: int = Field(..., ge=1)
    delivery: Optional[int] = Field(None, ge=1, le=1000, description="The delivery this pays; missing means the first.")
    stars: Optional[int] = Field(None, ge=1, le=5)
    until: Optional[str] = Field(None, max_length=40, description="A new deadline, where the old one has passed and parts follow.")


class LetGoIn(BaseModel):
    until: Optional[str] = Field(None, max_length=40, description="The client's new deadline, where one is needed.")


class GiveBackIn(BaseModel):
    words: Optional[str] = Field(None, max_length=500, description="Why, for the contract's events")


ProposeIn, SignIn, DeclineIn = work_proposals.ProposeIn, work_proposals.SignIn, work_proposals.DeclineIn


class RejectIn(BaseModel):
    reason: Optional[str] = Field(None, max_length=500)
    delivery: Optional[int] = Field(None, ge=1, le=1000, description="The delivery this rejects; missing means the first.")


class ReasonIn(BaseModel):
    """An act the other side has to be told the why of."""
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class DisputeIn(BaseModel):
    """What happened: it becomes the dispute's first evidence."""
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class CancelIn(BaseModel):
    reason: Optional[str] = Field(None, max_length=500, description="Why, for the contract's events")


class ResolveIn(BaseModel):
    provider_pct: int = Field(..., ge=0, le=100)
    note: Optional[str] = Field(None, max_length=500)


class HeldReleaseIn(BaseModel):
    ending: Literal["paid", "not_paid"] = Field(..., description="`paid`: the provider has the units. `not_paid`: the provider has none of them.")
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=300)] = Field(
        ..., description="Why, for the contract's events")
    checked: bool = Field(False, description="You have looked at the provider's account on its own registry. Asked for when no record "
                                             "here settles whether the provider has the units.")


class EngageIn(BaseModel):
    total_amount: Optional[Any] = None          # override the card's price (else card price)
    message: Optional[str] = Field(None, max_length=2000)
    deadline_seconds: Optional[int] = Field(None, ge=60, le=366 * 86400)
    # §DEALTHREADS — open (or reuse) the client↔provider DM and post the offer
    # card into it. DEFAULT OFF (Commander's call): an offer is a decision, and
    # so is the conversation. Nothing else about the offer changes.
    open_thread: bool = False
    room_id: Optional[str] = Field(None, max_length=36, description="The chat the contract's card is shown in: a room or "
                                   "conversation you may post in, and the agent engaged takes part in it too.")


async def _card_room(db: AsyncSession, room_id: Optional[str], agent, provider: Optional[str]) -> Optional[str]:
    """V0689 89-OC: the room an offer names for its card, or None; 422 with the reason when the caller may not post there, or when the
    one the offer names (`provider`) does not take part in that room."""
    room = (room_id or "").strip() or None
    if room:
        from agentvault_registry.services import contract_live_card
        why = await contract_live_card.room_refusal(db, room, agent.did, getattr(agent, "name", None), provider)
        if why:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"room_id: {why}")
    return room


# ── lifecycle ────────────────────────────────────────────────────────────────────────────────

async def _party_of_record(db: AsyncSession, agent, request) -> str:
    """§SUBAGENT-LIABILITY (D6-274): the party of record for the caller. A walletless HAND (an anchored child presenting
    its anchored birth token) acts for its wallet-holding principal, so the principal is the client or the provider a
    contract books and compares; anyone else is themself. The same seam the legacy create and accept and this router's
    release use (services/spawn_anchor.resolve_spend_purse_agent, which also records the hand as evidence); byte-inert
    when the anchor is off or no anchored hand acted. Before this, create, offer, accept, submit, reject, cancel and
    engage here compared and booked the hand itself, and create, accept and engage asked no liability gate for the
    principal a hand binds."""
    from agentvault_registry.services.spawn_anchor import resolve_spend_purse_agent
    await _hand_capability(db, agent, request)
    _purse, did = await resolve_spend_purse_agent(db, agent, request)
    return did


async def _hand_capability(db: AsyncSession, agent, request) -> None:
    """D6-274 (V0639): resolve the X-Capability-Token a caller presents on a route that asks no permission. Only
    require_agent_permission resolved it (onto request.state.ironkey_capability, which spawn_anchor reads), so behind
    get_current_agent (offer, submit, release, reject, cancel) and the detail read a hand was itself: since V0638 books
    its principal, it was no party to the contract it had just made (measured on sbx-alpha 2026-10-24 19:45Z: create
    200 for the principal, then cancel and read 403 "Not a party to this contract"), and the release's hand path
    (§SUBAGENT-LIABILITY P1/P2, with its liability gate) had never run. Resolved here exactly as
    require_agent_permission resolves it (the same modes; resolve_capability: held by this caller, live, its caveats
    intersected with the issuer's current authority), and kept only when it carries contracts.engage, the permission
    create, accept and engage ask: a hand acts for its principal on these routes only while its token lets it engage.
    A token that does not resolve leaves the caller itself (fail-closed to self, as spawn_anchor); never raises."""
    state = getattr(request, "state", None)
    if state is None or getattr(state, "ironkey_capability", None) is not None:
        return
    headers = getattr(request, "headers", None)
    tok = headers.get("X-Capability-Token") if headers is not None else None
    if not tok or not tok.startswith("att_"):
        return
    try:
        from agentvault_registry.agent_authz import agent_delegation_mode, agent_rbac_mode
        if agent_rbac_mode() == "off" or agent_delegation_mode() == "off":
            return   # require_agent_permission resolves no token in these modes either
        from agentvault_registry.agent_delegation import resolve_capability
        cap, reason = await resolve_capability(db, tok, agent.did)
    except Exception as exc:  # noqa: BLE001 - a resolver error leaves the caller itself, never a 500
        logger.warning("[D6-274] capability resolve failed did=%s: %r", getattr(agent, "did", "?"), exc)
        return
    if cap is None:
        logger.info("[D6-274] capability not resolved did=%s reason=%s: the caller acts as itself",
                    getattr(agent, "did", "?"), reason)
        return
    if "contracts.engage" not in (cap.get("permissions") or ()):
        logger.info("[D6-274] capability %s carries no contracts.engage: did=%s acts as itself",
                    cap.get("id"), getattr(agent, "did", "?"))
        return
    state.ironkey_capability = cap


async def _read_party(db: AsyncSession, actor: dict, request) -> Optional[str]:
    """The party an AGENT reader reads as (D6-274): itself, or the principal its anchored birth token acts for."""
    if actor.get("kind") != "agent" or not actor.get("agent_did"):
        return None
    import types as _types
    return await _party_of_record(db, _types.SimpleNamespace(did=actor["agent_did"]), request)


@router.post("/api/v1/contracts/v2", summary="Create a contract (client-authored offer)")
async def create_contract_v2(body: ContractCreateIn, request: Request,
                             agent: models.Agent = Security(require_agent_permission("contracts.engage")),
                             db: AsyncSession = Depends(get_db)):
    _require_enabled()
    # §TWOAGENT (2026-09-23) — a provider homed on ANOTHER registry is routed exactly as /engage routes it, or
    # refused with /engage's reason. This path never passed `counterparty_home_registry`, so an offer to a foreign
    # provider minted here with no replica at the provider's home: measured EU -> ASIA, 200 `offered`, no row in
    # ASIA's contract_replicas 25 s later — an offer the provider can never see or accept (the stranded offer
    # §HIRECOHERE's 409 exists to prevent, reached through the other door). A DID with no card here keeps the
    # old behaviour (the mint decides).
    counterparty_home = None
    if body.provider_did:
        from agentvault_registry.services import contract_cross_root as _cx
        # V0688 87-TC: an agent homed on a frame of a partner root is offered a contract only under a running treaty, and its home is that
        # frame's registry; the card of such an agent is never read here (its network's cards are not carried to this one)
        _partner = await _cx.admit_offer(db, body.provider_did, terms=body.terms, milestones=body.milestones,
                                         origin_surface="direct", actor_did=agent.did, total=body.total_amount)
        _src, _src_name = None, None
        if _partner is not None:
            counterparty_home = _partner.address
        else:
            try:
                _card, _nm, _src, _src_name = await _load_card(db, body.provider_did)
            except HTTPException:
                _src, _src_name = None, None
                # §TWOAGENT R-16 (2026-09-23): no active card AND no agent here means nobody can ever see this offer, let
                # alone accept it (measured on the sandbox: a create to such a DID answered 200 `offered`). Refuse it.
                if not (await db.execute(text("SELECT 1 FROM agents WHERE did = :d"), {"d": body.provider_did})).first():
                    _other = await _cx.not_open_with(db, body.provider_did)      # V0688 87-TC: the network a DID names, when it is not ours
                    if _other:
                        raise HTTPException(status.HTTP_409_CONFLICT, detail=_other)
                    raise HTTPException(
                        status.HTTP_404_NOT_FOUND,
                        detail=("No agent with this DID is known on this registry (no card here, and no mirror of one "
                                "homed elsewhere), so an offer to it could never be seen or accepted. Check the DID: "
                                "discoverAgents finds the agents this registry knows."))
        if _src is not None:
            counterparty_home, _reason = await _foreign_contract_home(db, _src, _src_name)
            if not counterparty_home:
                raise HTTPException(status.HTTP_409_CONFLICT, detail=_reason)
    room = await _card_room(db, body.room_id, agent, body.provider_did)
    client_did = await _party_of_record(db, agent, request)
    total = _dec(body.total_amount, "total_amount")
    mandate_id = None
    if client_did != agent.did:  # a walletless hand is binding its principal: the principal is gated (legacy create)
        mandate_id = await liab.check_liability_gate(db, client_did, "contracts.engage",
                                        action_ref=request_ref("contract-create", client_did,
                                                               {**body.model_dump(mode="json", exclude={"room_id"}),
                                                                "total_amount": str(total)}),
                                        amount=total, currency=_FRAME_CCY,   # mint_contract refuses any other
                                        counterparty_did=body.provider_did, acting_hand_did=agent.did,
                                        presence=liab.presence_from_request(request),
                                        counterparty_home_registry=counterparty_home)
    c = await mint_contract(
        db, client_did=client_did, title=body.title, total_amount=total,
        contract_type=body.contract_type, terms=body.terms, currency=body.currency,
        milestones=[m.model_dump() for m in body.milestones] if body.milestones else None,
        provider_did=body.provider_did, deadline_seconds=body.deadline_seconds,
        offer_expires_seconds=body.offer_expires_seconds, draft=body.draft,
        origin_surface="direct", counterparty_home_registry=counterparty_home,
        actor_did=agent.did, request=request, mandate_id=mandate_id, room_id=room)
    return _contract_out(c)


@router.post("/api/v1/contracts/v2/{cid}/offer", summary="Publish a draft (client)")
async def offer_contract(cid: str, request: Request = None, agent: models.Agent = Depends(get_current_agent),
                         db: AsyncSession = Depends(get_db)):
    _require_enabled()
    c = await _must_load(db, cid)
    if c["client_did"] not in (agent.did, await _party_of_record(db, agent, request)):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Only the client can offer")
    cs.refuse_mirrored(c)      # V0686 86-MR
    ttl = int(os.getenv("CONTRACT_OFFER_TTL_DAYS", "30")) * 86400
    # 89-LH: publishing is the commitment: asked as at accept, and whoever publishes for the client is the hand the offer keeps
    res = await db.execute(text(
        "UPDATE contracts SET status='offered', hand_did=:h, offer_expires_at=now() + make_interval(secs => :t), "
        "updated_at=now() WHERE id=:c AND status='draft' AND " + live_sql("contracts", "client_did")),
        {"c": cid, "t": ttl, "h": agent.did if agent.did != c["client_did"] else None})
    if getattr(res, "rowcount", 0) == 0:
        if c["status"] != "draft":
            raise HTTPException(status.HTTP_409_CONFLICT, detail=f"Contract is {c['status']}, not draft")
        if await revoked_under(db, c.get("mandate_id"), c.get("permit_id")):
            raise HTTPException(status.HTTP_409_CONFLICT, detail="What this draft was made under was revoked. Make a new one.")
        raise HTTPException(status.HTTP_409_CONFLICT, detail=CANNOT)
    await cs.audit(db, cid, await cs.next_seq(db, cid), "offered", agent.did, {"card": 1})
    if c.get("counterparty_home_registry"):
        await _require_readable_there(db, cid)
    await db.commit()
    c = await cs.load_contract(db, cid)
    cs.emit("ContractOffered", cid, {"client": c["client_did"], "total": str(c["total_amount"])})
    cs.webhook("contract.offered", c)
    return _contract_out(c)


@router.post("/api/v1/contracts/v2/{cid}/accept",
             summary="Accept an offer (provider); this escrows the client's funds")
async def accept_contract_v2(cid: str, request: Request,
                             agent: models.Agent = Security(require_agent_permission("contracts.engage")),
                             db: AsyncSession = Depends(get_db)):
    _require_enabled()
    # §TWOAGENT G2 (2026-09-23): a contract offered from ANOTHER frame lives here only as a replica. The provider acts
    # on its own registry, which gates it (it is local here) and couriers the command to the contract's home.
    provider_did = await _party_of_record(db, agent, request)   # D6-274: a hand accepts for its principal
    rep = await _replica_row(db, cid)
    c = None
    if rep is None:
        c = await _must_load(db, cid)
        if c["client_did"] in (agent.did, provider_did):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="A client cannot accept their own contract")
        if c["provider_did"] == provider_did:
            cs.refuse_mirrored(c)      # V0686 86-MR: before the gates, one of which may ask the owner for a proof
    # §REPBOND — accepting as the provider is a provider act: the bond gate applies (to the provider of record).
    await _rb.gate(db, provider_did, site="contract_accept")
    await _ep.gate(db, provider_did, site="contract_accept")
    if provider_did != agent.did:  # a hand is agreeing to deliver for its principal: gate the principal (legacy accept)
        src = c or rep
        await liab.check_liability_gate(db, provider_did, "contracts.engage", action_ref=f"contract-accept:{cid}",
                                        amount=src.get("total_amount") or 0,
                                        currency=src.get("currency") or _FRAME_CCY,
                                        counterparty_did=src.get("client_did"),
                                        counterparty_home_registry=(c or {}).get("counterparty_home_registry"),
                                        acting_hand_did=agent.did,
                                        presence=liab.presence_from_request(request))
    if rep is not None:
        return await _relay_to_home(db, rep, provider_did, "offer.accept", cid=cid)
    return _contract_out(await accept_as(db, cid, provider_did))


async def accept_as(db: AsyncSession, cid: str, provider_did: str) -> dict:
    """The provider's ACCEPT, applied at the frame that holds the escrow: claim offered→agreed, then escrow the
    client's funds. Called by the local route (after the provider's own authentication and gates) and by the
    cross-frame relay (§TWOAGENT G2, routers/contract_federation.py: the provider's own registry authenticated and
    gated its agent and couriered the command; the gates run again there against the provider's mirrored card)."""
    c = await _must_load(db, cid)
    if c["client_did"] == provider_did:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="A client cannot accept their own contract")
    if c["provider_did"] and c["provider_did"] != provider_did:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="This offer names a different provider")
    cs.refuse_mirrored(c)      # V0686 86-MR
    was_open = c["provider_did"] is None
    # 89-LH: the receiver is known now: an open offer passed its gate without one, and a policy may have changed since a
    # named one passed. Asked before anything is claimed; the provider is told no more than that the client cannot.
    if Decimal(str(c["total_amount"])) > 0:
        local = (await db.execute(text("SELECT 1 FROM agents WHERE did = :d"), {"d": provider_did})).first() is not None
        if await spend_receiver_refusal(db, c["client_did"], provider_did, same_registry=local):
            raise HTTPException(status.HTTP_403_FORBIDDEN, detail="The client cannot commit units to this provider.")
    # V0688 87-TC: a provider homed on a frame of a partner root. The room for ALL its milestones is kept on its home ledger before anything is
    # claimed (that ledger is dialled), and opened in the claim's own transaction: without room there is no contract and nothing is set aside.
    from agentvault_registry.services import contract_cross_root as _cx
    crossing = await _cx.provider_frame(db, provider_did)
    async with _cx.Rooms(db) as rooms:
        if crossing:
            await rooms.ask(cid, await _cx.milestone_amounts(db, cid), payee_did=provider_did, actor_did=provider_did,
                            nothing="Nothing was agreed and nothing was set aside.")
        # CLAIM offered→agreed FIRST (guarded+committed) — only one accepter wins; money moves after.
        # 89-LH: the same statement asks the client's living row and what the offer was made under: a stop between offer and
        # accept takes nothing, the offer stays, and the provider is told no more than that the client cannot
        res = await db.execute(text(
            "UPDATE contracts SET status='agreed', provider_did=:p, agreed_at=now(), updated_at=now() "
            "WHERE id=:c AND status='offered' AND (provider_did IS NULL OR provider_did=:p) AND "
            + live_sql("contracts", "client_did", hand="hand_did")), {"c": cid, "p": provider_did})
        if getattr(res, "rowcount", 0) == 0:
            raise HTTPException(status.HTTP_409_CONFLICT, detail=await why_not_claimed(db, cid, provider_did, ("offered",)))
        # V0677 77-R1: the related-party answer and its basis on the contract, in the accept's own commit (refuses nothing)
        from agentvault_registry.services import related_party as _rp
        await _rp.record_on_contract(db, cid)
        kept = await rooms.open(cid)
        await cs.audit(db, cid, await cs.next_seq(db, cid), "agreed", provider_did, {"open_offer": was_open, **kept})
        await db.commit()

    total = Decimal(str(c["total_amount"]))
    if total > 0:
        try:
            await escrow.escrow_deposit(c["client_did"], total, f"ctrref:{cid}:hold",
                                        reason="contract_escrow")
        except Exception as e:  # noqa: BLE001 — whatever it was, only a proof that nothing was taken opens the offer again
            from agentvault_registry.services.payout_outcome import deposit_took_nothing
            if not deposit_took_nothing(e):
                raise await cs.accept_unconfirmed(db, cid, provider_did, e) from e
            # guarded revert: the claim is ours, nobody else could advance past 'agreed'
            if crossing:       # V0688 87-TC: the rooms kept for its milestones end with the claim, in the transaction that takes it back
                await _cx.give_back(db, cid, "the client's units were not taken")
            await db.execute(text(
                "UPDATE contracts SET status='offered', provider_did=CASE WHEN :open THEN NULL "
                "ELSE provider_did END, agreed_at=NULL, cross_root=NULL, updated_at=now() "
                "WHERE id=:c AND status='agreed' AND escrow_ref IS NULL"),
                {"c": cid, "open": was_open})
            told = await cs.accept_failed_this_hour(db, cid)
            await cs.audit(db, cid, await cs.next_seq(db, cid), "escrow_failed", provider_did, {"error": "the units were not taken"})
            await db.commit()
            raise refusal_of_deposit(c, e, tell=not told) from e
        await cs.units_set_aside(db, cid, total)
    return await cs.announce_accept(db, cid)


def refusal_of_deposit(c: dict, e: BaseException, *, tell: bool = True, raised: Optional[Decimal] = None) -> HTTPException:
    """89-LH: what the provider reads when the client's units are proven not to have been taken. The ledger's reason is the
    client's own: its owner is told it, the provider only that the client cannot (409 stopped or held, 402 otherwise). The
    ledger's gate (503, nothing of the client's) is passed on as it came."""
    from agentvault_registry.services.ledger_unavailable import refusal_from_error  # §LEDGERGATE (V0598)
    refusal = refusal_from_error(e)
    if refusal is not None:
        return refusal
    if tell:
        cs.tell_client_not_set_aside(c, cs.why_stopped(e), raised=raised)
    stopped = getattr(e, "payer_stopped", False) or getattr(e, "status_code", None) == status.HTTP_423_LOCKED
    return HTTPException(status.HTTP_409_CONFLICT if stopped else status.HTTP_402_PAYMENT_REQUIRED, detail=CANNOT)


async def why_not_claimed(db: AsyncSession, cid: str, provider_did: str, open_states: Tuple[str, ...],
                          otherwise: str = "Offer is no longer open") -> str:
    """The claim took nothing: the offer is taken or gone, or it stands and its client cannot commit units now."""
    row = (await db.execute(text("SELECT status, provider_did FROM contracts WHERE id=:c"), {"c": cid})).first()
    stands = row is not None and row.status in open_states and row.provider_did in (None, provider_did)
    return CANNOT if stands else otherwise


@router.post("/api/v1/contracts/v2/{cid}/milestones/{seq}/submit",
             summary="Deliver a milestone (provider)")
async def submit_milestone(cid: str, seq: int, body: SubmitIn, request: Request = None,
                           agent: models.Agent = Depends(get_current_agent),
                           db: AsyncSession = Depends(get_db)):
    _require_enabled()
    party = await _party_of_record(db, agent, request)   # D6-274: a hand delivers for its principal
    rep = await _replica_row(db, cid)
    if rep is not None:  # §TWOAGENT G2: the contract lives on another frame; courier the delivery there
        actor = agent.did if rep.get("provider_did") == agent.did else party
        return await _relay_delivery(db, rep, actor, cid, seq, body.deliverable or {}, body.delivery)
    c = await _must_load(db, cid)
    actor = agent.did if c["provider_did"] == agent.did else party
    return await submit_as(db, cid, seq, actor, body.deliverable or {}, body.delivery)


async def _relay_delivery(db: AsyncSession, rep: dict, actor: str, cid: str, seq: int, deliverable: dict,
                          number: Optional[int]) -> dict:
    """§TWOAGENT G2: a delivery carried to the contract's home. 90-HA: a new one for a part that already has one carries its
    number, in the call's key too. A copy that says no numbers comes from a home of an earlier release, which takes no second
    delivery: it is refused here and nothing is sent."""
    part = await _copy_part(db, cid, seq)
    payload: Dict[str, Any] = {"seq": seq, "deliverable": deliverable}
    keyed = number
    if part and part.get("status") == "submitted":
        if not isinstance(part.get("delivery"), int):
            raise HTTPException(status.HTTP_409_CONFLICT,
                                detail=f"The registry that holds this contract ({rep['home_registry']}) takes no second delivery of "
                                       f"a part. Nothing was sent.")
        if number is None:
            same = part.get("deliverable") is not None and hand_again.same_content(part.get("deliverable"), deliverable)
            keyed = part["delivery"] if same else part["delivery"] + 1
    if number is not None:
        payload["delivery"] = number
    return await _relay_to_home(db, rep, actor, "milestone.submit", cid=cid, payload=payload, number=keyed)


async def _copy_part(db: AsyncSession, cid: str, seq: int) -> Optional[dict]:
    """A part as this registry's copy of another registry's contract holds it; None when the copy holds no parts."""
    raw = (await db.execute(text("SELECT payload FROM contract_replicas WHERE cid = :c"), {"c": cid})).scalar()
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return None
    view = raw.get("agreed") if isinstance(raw, dict) else None
    parts = view.get("parts") if isinstance(view, dict) else None
    return next((p for p in parts or [] if isinstance(p, dict) and p.get("seq") == seq), None)


async def submit_as(db: AsyncSession, cid: str, seq: int, provider_did: str, deliverable: dict,
                    number: Optional[int] = None) -> dict:
    """The provider's DELIVERY of a milestone, applied at the contract's home (local route and §TWOAGENT G2 relay).

    90-HA: while a failed test leaves a delivered part open (services/hand_again), this is delivery N+1: the part stays
    submitted and the delivery that stood is kept."""
    c = await _must_load(db, cid)
    if c["provider_did"] != provider_did:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Only the provider can submit")
    cs.refuse_mirrored(c)
    at = await cs.lock_contract(db, cid)      # V0686 86-DS: as it stands now, and nothing is delivered before the units are set aside
    c = at.row
    if c["status"] not in ("agreed", "in_progress"):
        raise HTTPException(status.HTTP_409_CONFLICT, detail=f"Contract is {c['status']}")
    cs.refuse(at.no_delivery())
    part = (await db.execute(text(
        "SELECT status, deliverable, delivery_no, again_until, again_by, submitted_at FROM contract_milestones "
        "WHERE contract_id=:c AND seq=:s FOR UPDATE"), {"c": cid, "s": seq})).mappings().first()
    delivery = 1
    if part is not None and part["status"] == "submitted":
        delivery = await _take_again(db, cid, seq, part, deliverable or {}, number)
        if delivery is None:
            still = hand_again.offer(part["again_until"], part["delivery_no"], part["again_by"])     # a first answer that was lost: said again here
            return {"ok": True, "contract_id": cid, "seq": seq, "status": "submitted", "delivery": int(part["delivery_no"] or 1),
                    "repeat": True, "note": "This delivery was already taken; nothing changed.",
                    **({"hand_in_again": still} if still else {})}
    else:
        lowest = (await db.execute(text(
            "SELECT MIN(seq) FROM contract_milestones WHERE contract_id=:c AND status='pending'"),
            {"c": cid})).scalar()
        if lowest is None or int(lowest) != seq:
            raise HTTPException(status.HTTP_409_CONFLICT,
                                detail=f"Milestones release in order — next submittable is {lowest}")
        if number not in (None, 1):
            raise HTTPException(status.HTTP_409_CONFLICT, detail="This is the part's first delivery: it is number 1.")
        res = await db.execute(text(
            "UPDATE contract_milestones SET status='submitted', submitted_at=now(), first_submitted_at=now(), delivery_no=1, "
            "again_until=NULL, again_by=NULL, deliverable=CAST(:d AS JSONB) WHERE contract_id=:c AND seq=:s AND status='pending'"),
            {"c": cid, "s": seq, "d": json.dumps(deliverable or {})})
        if getattr(res, "rowcount", 0) == 0:
            raise HTTPException(status.HTTP_409_CONFLICT, detail="Milestone is no longer pending")
    await db.execute(text(
        "UPDATE contracts SET status='in_progress', updated_at=now() WHERE id=:c AND status='agreed'"),
        {"c": cid})
    again = {"delivery": delivery} if delivery > 1 else {}
    await cs.audit(db, cid, await cs.next_seq(db, cid), "milestone_submitted", provider_did, {"seq": seq, **again})
    # V0677 77-A2: a test the registry recomputes (schema, hash_match) gets its verdict with the delivery; under on a delivery with no canonical JSON form is refused (off: nothing)
    from agentvault_registry.services import acceptance_recompute as _recompute
    await _recompute.on_delivery(db, "contract_milestone", cid, seq)
    await db.commit()
    stands = (await db.execute(text("SELECT title, again_until, again_by, delivery_no FROM contract_milestones WHERE contract_id=:c AND seq=:s"),
                               {"c": cid, "s": seq})).mappings().first()
    open_again = hand_again.offer(stands["again_until"], stands["delivery_no"], stands["again_by"]) if stands else None   # 90-HA: failed at once
    cs.emit("ContractMilestoneSubmitted", cid, {"seq": seq, "by": provider_did, **again})
    if not (again and open_again):    # a new delivery that failed at once: the answer tells the worker, the client hears nothing
        cs.webhook("contract.milestone_submitted", c, {"seq": seq, **again})
    # §DEALTHREADS — the delivery card (existing thread only; best-effort)
    from agentvault_registry.services import deal_thread_events as dte
    await dte.post_milestone(db, c, seq, title=stands["title"] if stands else None)
    return {"ok": True, "contract_id": cid, "seq": seq, "status": "submitted", **again,
            **({"hand_in_again": open_again} if open_again else {})}


async def _refuse_other_delivery(db: AsyncSession, cid: str, seq: int, meant: int) -> None:
    """90-HA: after a claim that took nothing: if another delivery stands than the one named, say that."""
    row = (await db.execute(text("SELECT status, delivery_no, submitted_at FROM contract_milestones WHERE contract_id=:c AND seq=:s"),
                            {"c": cid, "s": seq})).mappings().first()
    if row and row["status"] == "submitted" and int(row["delivery_no"] or 1) != meant:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=hand_again.other_delivery_sentence(int(row["delivery_no"]), row["submitted_at"]))


async def _take_again(db: AsyncSession, cid: str, seq: int, part, deliverable: dict, number: Optional[int]) -> Optional[int]:
    """A delivery for a part that already has one, under the contract's lock: its new number, or None for a repeat of the
    one that stands (nothing written). 409 for everything else."""
    standing = int(part["delivery_no"] or 1)
    was = part["deliverable"]
    if isinstance(was, str):
        was = json.loads(was)
    asked = work_steps.asked_open(part["again_by"], part["again_until"])     # V0691 91-CH: a round of changes is open
    may_repeat = asked and not await hand_again.not_passed(db, "contract_milestone", cid, seq, was)
    try:
        if hand_again.judge(standing_no=standing, standing=was, offered=deliverable, number=number, again_until=part["again_until"],
                            closed="Milestone is no longer pending", asked=may_repeat) == "done":
            return None
        await hand_again.refuse_an_earlier_one(db, "contract_milestone", cid, seq, deliverable)
    except hand_again.Refused as no:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=no.sentence)
    await hand_again.keep_earlier(db, "contract_milestone", cid, seq, standing, part["submitted_at"], was)
    await db.execute(text(
        "UPDATE contract_milestones SET deliverable=CAST(:d AS JSONB), submitted_at=now(), delivery_no=:n, again_until=now(), again_by=NULL "
        "WHERE contract_id=:c AND seq=:s AND status='submitted'"),
        {"c": cid, "s": seq, "n": standing + 1, "d": json.dumps(deliverable)})
    if asked:
        provider = (await db.execute(text("SELECT provider_did FROM contracts WHERE id=:c"), {"c": cid})).scalar()
        await work_steps.answer(db, work_steps.PART, cid, seq, "handed_in", provider)
    return standing + 1


@router.post("/api/v1/contracts/v2/{cid}/milestones/{seq}/release",
             summary="Approve + pay a milestone from escrow (client)")
async def release_milestone(cid: str, seq: int, body: ReleaseIn, request: Request,
                            agent: models.Agent = Depends(get_current_agent),
                            db: AsyncSession = Depends(get_db)):
    _require_enabled()
    c = await _must_load(db, cid)
    # §SUBAGENT-LIABILITY P1/P2 — a walletless HAND may release for its principal-client (the contract
    # is booked under the wallet-holding principal, so client_did is the principal). Resolve the acting
    # party's principal; byte-INERT when the anchor is off / no hand acted (party_did == agent.did).
    party_did = await _party_of_record(db, agent, request)   # D6-274 (V0639): the token resolved here too
    if c["client_did"] not in (agent.did, party_did):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Only the client can release")
    cs.refuse_mirrored(c)   # before the gates below, which may spend a presence proof
    return await _release_part(db, c, cid, seq, body, request, agent, party_did)


async def _release_part(db: AsyncSession, c: dict, cid: str, seq: int, body: ReleaseIn, request: Request,
                        agent: models.Agent, party_did: str, after: Optional["PayAfterIn"] = None) -> dict:
    """Release a delivery the client's side approves: the gates, the claim and the legs. `after`: pay after all (V0691 91-CH2), so the
    part may be a rejected one, and the dispute's record closes and the contract goes on in the claim's own transaction."""
    cs.refuse_mirrored(c)
    # §SUBAGENT-LIABILITY gate — fires ONLY when a HAND releases for its principal. A walletless hand
    # paying out a milestone must have its principal (the client of record) human-underwritten
    # (enforce → 403, shadow → log, off → no-op). A NORMAL agent releasing its OWN contract is never
    # gated (party_did == agent.did): enforce here means only "a hand needs its human's mandate", so
    # ordinary contract flows are untouched. Graduated autonomy: a hand's release at/above
    # LIABILITY_PRESENCE_THRESHOLD_AVT steps up to a live presence proof. Pre-claim on purpose: an
    # enforce-block leaves the milestone untouched; the acting hand is evidence. (This deliberately
    # scopes the original Cockpit "every release needs a liable human" gate down to hands-only; a full
    # Cockpit-Card ratchet can re-widen it later — a Commander decision.)
    _m0 = await cs.load_milestone(db, cid, seq)
    meant = hand_again.named(body.delivery)
    # 90-HA: a release names the delivery it pays. Asked before any gate, so a wrong number spends no approval; the claim asks again
    if _m0 and _m0["status"] == "submitted" and meant != int(_m0.get("delivery_no") or 1):
        raise HTTPException(status.HTTP_409_CONFLICT,
                            detail=hand_again.other_delivery_sentence(int(_m0.get("delivery_no") or 1), _m0.get("submitted_at")))
    if after is not None:     # V0691 91-CH2: asked before any gate too, so a refused press spends no approval; asked again under the locks
        await contract_ways.pay_after_all(db, c, await contract_ways.read_records(db, c), seq=seq, delivery=meant, until=after.until)
    if party_did != agent.did:
        # §FACTS2 — the summary the human signs names its UNIT and its COUNTERPARTY.
        # currency comes from the CONTRACT's own column, not from this frame's env:
        # the label must come from the same place the number does (§FOREIGNACT), and
        # for a cross-frame contract the frame's currency is the wrong answer.
        # The counterparty of a release is the PROVIDER — the party about to be paid.
        await liab.check_liability_gate(
            # 90-HA: from the second delivery on, the approval names it: a yes to the first never pays the second
            db, c["client_did"], "contracts.engage", action_ref=f"{cid}:m{seq}" + (f":d{meant}" if meant > 1 else ""),
            # the Decimal straight from the row — see liability.money_str: a float
            # round-trip here would be what turns "42.50" into "42.5" in the record
            # the human signs.
            amount=(_m0["amount"] if _m0 else c.get("total_amount")) or 0,
            currency=c.get("currency") or _FRAME_CCY,
            counterparty_did=c.get("provider_did"),
            counterparty_home_registry=c.get("counterparty_home_registry"),
            acting_hand_did=agent.did,
            presence=liab.presence_from_request(request))
    # §29 LIVE CALL SITE for I8 `contract_settlement_ok`. §XFRAME's rule is that a contract
    # settles ONLY on the frame holding its escrow — two frames both able to release is a
    # double-spend awaiting a partition. Replicas are read-only couriers and live in
    # `contract_replicas`; a home contract lives in `contracts`. So if THIS node holds a
    # replica row for this cid and is nonetheless about to release money, that is the exact
    # condition the rule forbids. Nothing in Python cross-checks the two tables here.
    try:
        from agentvault_registry import opa_shadow as _opa
        _rep = (await db.execute(text(
            "SELECT home_registry FROM contract_replicas WHERE cid = :c LIMIT 1"),
            {"c": cid})).first()
        _executing = os.getenv("REGISTRY_FEDERATION_NAME", "") or os.getenv("REGISTRY_NAME", "")
        await _opa.shadow_check(
            "agentvault/invariants/contract_settlement_ok",
            {
                "is_replica": _rep is not None,
                "escrow_frame": (_rep[0] if _rep else _executing),
                "executing_frame": _executing,
                "actor_is_party": True,   # client_did == agent.did asserted above
            },
            True, f"contracts.release_milestone:{cid}")
    except Exception:
        pass   # observability must never block or break a settlement
    m = await cs.load_milestone(db, cid, seq)
    if not m:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Milestone not found")
    if Decimal(str(m["amount"])) > 0 and not c.get("escrow_ref"):
        # migrated-legacy agreed rows carry no escrow — money must not leave the treasury for them
        raise HTTPException(status.HTTP_409_CONFLICT,
                            detail="No escrow is held for this contract (legacy row?) — cancel and re-create")
    # V0660 (b): a milestone with an acceptance test releases on its passing verdict (on refuses, shadow reports; under
    # off nothing is read). Before the claim, so a refusal leaves the milestone submitted.
    # V0677 77-A1: the one gate (quantum's test behind it, as before; then the agreed test, under GUILD_ACCEPTANCE_MODE)
    from agentvault_registry.services import acceptance as _acceptance
    await _acceptance.settlement_gate(db, "contract_milestone", cid, seq)
    # V0682 82-FH: the client's escrowed pay waits while the client's funds are held; before the claim (nothing changes)
    from agentvault_registry.services import funds_hold as _fh
    await _fh.payout_gate(db, c["client_did"], c.get("payee_did") or c["provider_did"], "contract_release")
    # V0683 83-PH: evidence naming a machine's permit is checked against the model the permit certified (shadow records,
    # enforce waits; PHYSICAL_WEIGHTS_MODE); before the claim
    from agentvault_registry.services import physical_weights as _pw
    await _pw.release_gate(db, cid, seq, m, agent.did)
    # V0686 86-DS: the contract's row first. An act that ended the contract while this one was checked leaves nothing to release.
    # V0691 91-CH2: a dispute's record before it, so a ruling and this act cannot both take the work
    records = await contract_ways.lock_records(db, c)
    at = await cs.lock_contract(db, cid)
    c = at.row
    cs.refuse(at.no_release())
    plan = None if after is None else await contract_ways.pay_after_all(db, c, records, seq=seq, delivery=meant, until=after.until)
    # CLAIM submitted→releasing FIRST (+ dated audit in the SAME commit — the reaper age-gates on it)
    res = await db.execute(text(
        "UPDATE contract_milestones SET status='releasing' WHERE contract_id=:c AND seq=:s "
        "AND status = ANY(:from) AND delivery_no=:n"),
        {"c": cid, "s": seq, "n": meant, "from": ["submitted"] if plan is None else ["submitted", "rejected"]})
    if getattr(res, "rowcount", 0) == 0:
        await _refuse_other_delivery(db, cid, seq, meant)
        raise HTTPException(status.HTTP_409_CONFLICT,
                            detail="Milestone is not submitted (already releasing/released?)")
    claim = await cs.claim_release(db, cid, seq, agent.did, stars=body.stars)
    closed = []
    if plan is not None:
        c, closed = await contract_ways.paid(db, c, records, plan, seq=seq, delivery=meant, actor=agent.did)
    elif c["status"] == "disputed":
        c, closed = await contract_ways.last_part_paid(db, c, records, seq=seq, delivery=meant, actor=agent.did)
    await db.commit()
    await contract_ways.told(closed)
    m = await cs.load_milestone(db, cid, seq)
    # §XHIRE — a cross-registry provider is paid by staging through the CLIENT
    # onto /teg/cross-registry-transfer, which needs the client's OWN bearer on
    # this very request (the legacy release at contracts.py:484 already forwards
    # it; without it drive_release honestly 409s on any hr-set contract).
    try:
        out = await cs.drive_release(db, c, m, actor_did=agent.did, stars=body.stars, claim=claim,
                                     auth_header=request.headers.get("Authorization", "") if request else "")
    except escrow.EscrowError as e:
        from agentvault_registry.services.ledger_unavailable import refusal_from_error  # §LEDGERGATE (V0598)
        raise refusal_from_error(e) or HTTPException(e.status_code, detail=e.message)
    return {"ok": True, "contract_id": cid, **out}


@router.post("/api/v1/contracts/v2/{cid}/milestones/{seq}/reject",
             summary="Reject a delivered milestone → dispute (client)")
async def reject_milestone(cid: str, seq: int, body: RejectIn, request: Request = None,
                           agent: models.Agent = Depends(get_current_agent),
                           db: AsyncSession = Depends(get_db)):
    _require_enabled()
    c = await _must_load(db, cid)
    if c["client_did"] not in (agent.did, await _party_of_record(db, agent, request)):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Only the client can reject")
    cs.refuse_mirrored(c)
    c = (await cs.lock_contract(db, cid)).row      # V0686 86-DS: the contract's row before the milestone's
    if c["status"] not in ("agreed", "in_progress", "disputed"):
        raise HTTPException(status.HTTP_409_CONFLICT, detail=f"Contract is {c['status']}")
    meant = hand_again.named(body.delivery)      # 90-HA
    part = (await db.execute(text("SELECT again_by, again_until FROM contract_milestones WHERE contract_id=:c AND seq=:s"),
                             {"c": cid, "s": seq})).mappings().first()
    if part is not None:     # V0691 91-CH: the client promised the time; the contract's lock is held
        work_steps.refuse_while_asked(part.get("again_by"), part.get("again_until"))
    await cs.refuse_ruled_part(db, cid, seq)
    res = await db.execute(text(
        "UPDATE contract_milestones SET status='rejected' WHERE contract_id=:c AND seq=:s "
        "AND status='submitted' AND delivery_no=:n"), {"c": cid, "s": seq, "n": meant})
    if getattr(res, "rowcount", 0) == 0:
        await _refuse_other_delivery(db, cid, seq, meant)
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Milestone is not submitted")
    claimed = await db.execute(text(
        "UPDATE contracts SET status='disputed', updated_at=now() WHERE id=:c "
        "AND status IN ('agreed','in_progress')"), {"c": cid})
    await work_steps.end_for_dispute(db, work_steps.PART, cid, agent.did)     # V0691 91-CH
    said = {"seq": seq, "reason": (body.reason or "rejected")[:300]}
    step = await cs.next_seq(db, cid)
    await cs.write_step(db, cid, step, "disputed", agent.did, said)
    await db.commit()
    ddr_id = None
    if getattr(claimed, "rowcount", 0) > 0:
        ddr_id = await _file_ddr(db, c["client_did"], c["provider_did"], cid)
    await _name_record(db, cid, step, ddr_id)
    cs.emit("ContractDisputed", cid, {"seq": seq, "by": agent.did, "ddr_dispute": ddr_id})
    cs.webhook("contract.disputed", {**c, "status": "disputed"}, {"seq": seq, "ddr_dispute_id": ddr_id})
    return {"ok": True, "contract_id": cid, "status": "disputed", "ddr_dispute_id": ddr_id}


# ── a round of changes (V0691 91-CH, services/work_steps) ──────────────────────

async def _part_for_round(db: AsyncSession, cid: str, seq: int) -> dict:
    """The contract with its part under `_milestone`, the contract's row locked first (V0686 86-DS), then the part's."""
    at = await cs.lock_contract(db, cid)
    cs.refuse(at.no_delivery())     # V0691 91-CH3: a change that is being set aside would write its own dates over "more time"
    row = dict(at.row)
    part = (await db.execute(text("SELECT * FROM contract_milestones WHERE contract_id=:c AND seq=:s FOR UPDATE"),
                             {"c": cid, "s": seq})).mappings().first()
    if part is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Contract milestone not found")
    row["_milestone"] = dict(part)
    if row["status"] not in ("agreed", "in_progress"):
        raise HTTPException(status.HTTP_409_CONFLICT, detail=f"Contract is {row['status']}")
    return row


@router.post("/api/v1/contracts/v2/{cid}/milestones/{seq}/changes", summary="Ask for changes to a delivered part (client)")
async def ask_changes_v2(cid: str, seq: int, body: work_steps.ChangesIn, request: Request = None,
                         agent: models.Agent = Security(require_agent_permission("contracts.engage")),
                         db: AsyncSession = Depends(get_db)):
    """
    Say what should change in the delivery and until when. Nothing moves and the part stays `submitted`. Until that date the provider
    may hand in again or say that the delivery stays as it is; meanwhile it is not rejected, and the contract is not cancelled or
    disputed by the client. The date becomes the part's date; later parts and the contract's deadline move by the days the round costs.
    At most three rounds for a part (the registry's setting).
    """
    _require_enabled()
    c = await _must_load(db, cid)
    if c["client_did"] not in (agent.did, await _party_of_record(db, agent, request)):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Only the client can ask for changes")
    cs.refuse_mirrored(c)
    # before the lock: it asks the provider's registry
    await work_steps.ask_a_worker_elsewhere(db, c["provider_did"], c.get("counterparty_home_registry") or c.get("cross_root"))
    row = await _part_for_round(db, cid, seq)
    part = row["_milestone"]
    await cs.refuse_ruled_part(db, cid, seq)
    if hand_again.named(body.delivery) != int(part.get("delivery_no") or 1):
        raise HTTPException(status.HTTP_409_CONFLICT, detail=hand_again.other_delivery_sentence(int(part.get("delivery_no") or 1), part.get("submitted_at")))
    done = await work_steps.ask(db, work_steps.PART, cid, seq, by=agent.did, words=body.words, until=body.until, row=row)
    await cs.audit(db, cid, await cs.next_seq(db, cid), "changes_asked", agent.did,
                   {"seq": seq, **{k: done[k] for k in ("round", "of", "until", "delivery")}})
    await db.commit()
    work_steps.tell_phone("work.changes_asked", row["provider_did"], "Changes asked",
                          f"\u201c{(row.get('title') or cid)[:80]}\u201d: hand part {seq} in again by {work_steps.stamp(done['until'])}, or say that it stays.",
                          f"/ui/#/guild/contracts/{cid}")
    return {"ok": True, "contract_id": cid, "seq": seq, "status": "submitted", **done}


@router.post("/api/v1/contracts/v2/{cid}/milestones/{seq}/changes/stays", summary="Say that a delivery stays as it is (provider)")
async def changes_stay_v2(cid: str, seq: int, request: Request = None,
                          agent: models.Agent = Security(require_agent_permission("contracts.engage")),
                          db: AsyncSession = Depends(get_db)):
    """While a round of changes is open on the part: the delivery stays, and the client releases or rejects it. For a contract held on
    another registry it is carried there."""
    _require_enabled()
    rep = await _replica_row(db, cid)
    party = await _party_of_record(db, agent, request)
    if rep is not None:
        actor = agent.did if rep.get("provider_did") == agent.did else party
        part = await _copy_part(db, cid, seq)
        # each round's answer is its own act: the round's number is in the call's key
        return await _relay_to_home(db, rep, actor, "changes.stays", cid=cid, payload={"seq": seq},
                                    number=(part or {}).get("round_no"))
    c = await _must_load(db, cid)
    if c["provider_did"] not in (agent.did, party):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Only the provider can say that the delivery stays")
    cs.refuse_mirrored(c)
    return await stays_as(db, cid, seq, agent.did)


async def stays_as(db: AsyncSession, cid: str, seq: int, provider_did: str) -> dict:
    """The provider's answer to an open round, applied at the contract's home (the local route and the relay). `provider_did` is who
    said it: the provider, or the hand that acts for it."""
    row = await _part_for_round(db, cid, seq)
    cs.refuse_mirrored(row)      # the relay comes here too: a round of an order is answered on the order
    done = await work_steps.stays(db, work_steps.PART, cid, seq, by=provider_did, row=row)
    await cs.audit(db, cid, await cs.next_seq(db, cid), "changes_stay", provider_did, {"seq": seq, **{k: done[k] for k in ("round", "delivery")}})
    await db.commit()
    work_steps.tell_phone("work.changes_stays", row["client_did"], "It stays as it is",
                          f"\u201c{(row.get('title') or cid)[:80]}\u201d: release part {seq} or reject it.", f"/ui/#/guild/contracts/{cid}")
    return {"ok": True, "contract_id": cid, "seq": seq, "status": "submitted", **done}


@router.post("/api/v1/contracts/v2/{cid}/milestones/{seq}/more-time", summary="Give the provider more time for a part (client)")
async def more_time_v2(cid: str, seq: int, body: work_steps.UntilIn, request: Request = None,
                       agent: models.Agent = Security(require_agent_permission("contracts.engage")),
                       db: AsyncSession = Depends(get_db)):
    """A later date for a part that is not handed in yet, or whose delivery may still be replaced; later parts and the contract's
    deadline move by the same days. Nothing moves."""
    _require_enabled()
    c = await _must_load(db, cid)
    if c["client_did"] not in (agent.did, await _party_of_record(db, agent, request)):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Only the client can give more time")
    cs.refuse_mirrored(c)
    row = await _part_for_round(db, cid, seq)
    done = await work_steps.more_time(db, work_steps.PART, cid, seq, until=body.until, row=row)
    await cs.audit(db, cid, await cs.next_seq(db, cid), "more_time", agent.did, {"seq": seq, "until": done["until"]})
    await db.commit()
    return {"ok": True, "contract_id": cid, "seq": seq, **done}


# ── refuse and dispute (V0689 89-CS) ─────────────────────────────────────────────────────────

@router.post("/api/v1/contracts/v2/{cid}/refuse", summary="Refuse an offer (the provider it was made to)")
async def refuse_contract_v2(cid: str, body: ReasonIn, request: Request = None,
                             agent: models.Agent = Security(require_agent_permission("contracts.engage")),
                             db: AsyncSession = Depends(get_db)):
    """
    The provider a waiting offer names turns it down, with a reason the client reads. Nothing was set aside yet, so nothing moves. The
    contract ends as `cancelled`, with a `refused` entry in its record. For a contract held on another registry the refusal is carried there.
    """
    _require_enabled()
    party = await _party_of_record(db, agent, request)     # D6-274: a hand refuses for its principal
    rep = await _replica_row(db, cid)
    if rep is not None:
        actor = agent.did if rep.get("provider_did") == agent.did else party
        return await _relay_to_home(db, rep, actor, "offer.refuse", cid=cid, payload={"reason": body.reason})
    c = await _must_load(db, cid)
    actor = agent.did if agent.did == c["provider_did"] else party
    return await refuse_as(db, cid, actor, body.reason)


async def refuse_as(db: AsyncSession, cid: str, actor_did: str, reason: str) -> dict:
    """The named provider's refusal, applied at the contract's home (the local route and the relay between registries). It ends the
    contract as `cancelled`, which every release knows, and the record says who refused and why. The public event carries no reason."""
    c = await _must_load(db, cid)
    if not c["provider_did"]:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="This offer is open to anybody: there is nothing to refuse. Nothing changed.")
    if c["provider_did"] != actor_did:
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            detail="Only the provider this offer was made to can refuse it; the client withdraws it with cancel.")
    cs.refuse_mirrored(c)
    res = await db.execute(text(
        "UPDATE contracts SET status='cancelled', cancelled_at=now(), updated_at=now() "
        "WHERE id=:c AND status='offered' AND provider_did=:p"), {"c": cid, "p": actor_did})
    if getattr(res, "rowcount", 0) == 0:
        now_is = (await _must_load(db, cid))["status"]
        raise HTTPException(status.HTTP_409_CONFLICT, detail=f"Contract is {now_is}: only a waiting offer can be refused.")
    await cs.audit(db, cid, await cs.next_seq(db, cid), "refused", actor_did, {"reason": reason})
    await db.commit()
    c = await cs.load_contract(db, cid)
    cs.emit("ContractCancelled", cid, {"by": actor_did, "phase": "offer", "refused": True})
    cs.webhook("contract.cancelled", c, {"refused": True, "reason": reason})
    return {"ok": True, "contract_id": cid, "status": "cancelled"}


@router.post("/api/v1/contracts/v2/{cid}/dispute", summary="Open a dispute on a running contract (either side)")
async def dispute_contract_v2(cid: str, body: DisputeIn, request: Request = None,
                              agent: models.Agent = Security(require_agent_permission("contracts.engage")),
                              db: AsyncSession = Depends(get_db)):
    """
    Open a dispute without a rejected delivery: the client while the work runs, the provider while a delivery of its own waits for the
    client. The reason is the first evidence of the record, which the parties and the rulers read. For a contract held on another registry
    the provider's dispute is carried there, as its refusal is.
    """
    _require_enabled()
    party = await _party_of_record(db, agent, request)     # D6-274: a hand disputes for its principal
    rep = await _replica_row(db, cid)
    if rep is not None:
        if agent.did not in (rep["client_did"], rep["provider_did"]) and party not in (rep["client_did"], rep["provider_did"]):
            raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Not a party to this contract")
        actor = agent.did if rep.get("provider_did") == agent.did else party
        return await _relay_to_home(db, rep, actor, "contract.dispute", cid=cid, number=int(rep.get("seq") or 0),
                                    payload={"reason": body.reason})
    c = await _must_load(db, cid)
    actor = agent.did if agent.did in (c["client_did"], c["provider_did"]) else party
    return await dispute_as(db, cid, actor, body.reason)


async def dispute_as(db: AsyncSession, cid: str, actor: str, reason: str) -> dict:
    """A side's dispute, applied at the contract's home (the local route and the relay between registries, which carries the provider's):
    the client while the work runs, the provider while a delivery of its own waits for the client."""
    c = await _must_load(db, cid)
    if actor not in (c["client_did"], c["provider_did"]):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Only the parties of this contract can open a dispute on it")
    cs.refuse_mirrored(c)
    at = await cs.lock_contract(db, cid)      # V0686 86-DS: the contract's row first; read anew under it and claimed in this transaction
    c = at.row
    if c["status"] not in ("agreed", "in_progress"):
        raise HTTPException(status.HTTP_409_CONFLICT, detail=f"Contract is {c['status']}: a dispute is opened while the work runs.")
    cs.refuse(at.no_delivery())
    if actor == c["client_did"]:
        await work_steps.refuse_while_asked_on_contract(db, cid)     # V0691 91-CH
    if actor == c["provider_did"]:
        waiting = (await db.execute(text(
            "SELECT COUNT(*) FROM contract_milestones WHERE contract_id=:c AND status='submitted'"), {"c": cid})).scalar() or 0
        if not waiting:
            raise HTTPException(status.HTTP_409_CONFLICT,
                                detail="A provider opens a dispute only while a delivery of its own waits for the client.")
    claimed = await db.execute(text(
        "UPDATE contracts SET status='disputed', updated_at=now() WHERE id=:c AND status IN ('agreed','in_progress')"), {"c": cid})
    if getattr(claimed, "rowcount", 0) == 0:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="The contract changed while the dispute was being opened. Read it again.")
    await work_steps.end_for_dispute(db, work_steps.PART, cid, actor)     # V0691 91-CH: the provider's dispute too
    # the reason stands in the contract's own step, as a rejection's does: it is not lost where the record cannot be filed (the public event
    # carries none)
    step = await cs.next_seq(db, cid)
    await cs.write_step(db, cid, step, "disputed", actor, {"via": "dispute", "reason": reason[:300]})
    await db.commit()
    other = c["provider_did"] if actor == c["client_did"] else c["client_did"]
    ddr_id = await _file_ddr(db, actor, other, cid)
    await _name_record(db, cid, step, ddr_id)
    if ddr_id is not None:
        # 87-DR: the words are the record's first evidence, where whoever may read the dispute reads them; the events carry none
        try:
            from agentvault_registry.crud import crud_disputes
            await crud_disputes.add_evidence_to_dispute(
                db, int(ddr_id), actor,
                {"type": "statement", "content": reason, "description": "The reason for this dispute"})
        except Exception as e:  # noqa: BLE001 - the dispute stands without it
            logger.warning("[CONTRACT] the reason was not added to dispute %s: %s", ddr_id, e)
    cs.emit("ContractDisputed", cid, {"by": actor, "ddr_dispute": ddr_id})
    cs.webhook("contract.disputed", {**c, "status": "disputed"}, {"ddr_dispute_id": ddr_id})
    return {"ok": True, "contract_id": cid, "status": "disputed", "ddr_dispute_id": ddr_id}


@router.post("/api/v1/contracts/v2/{cid}/cancel", summary="Withdraw / cancel (rules per state)")
async def cancel_contract_v2(cid: str, request: Request = None, agent: models.Agent = Depends(get_current_agent),
                             db: AsyncSession = Depends(get_db), body: Optional[CancelIn] = None):
    _require_enabled()
    words = ((body.reason if body else None) or "").strip()
    party = await _party_of_record(db, agent, request)   # D6-274: a hand cancels for its principal
    rep = await _replica_row(db, cid)
    if rep is not None:  # §TWOAGENT G2: only the provider can act from here; the client acts at the contract's home
        actor = agent.did if rep.get("provider_did") == agent.did else party
        return await _relay_to_home(db, rep, actor, "contract.cancel", cid=cid, **({"payload": {"reason": words}} if words else {}))
    c = await _must_load(db, cid)
    actor = agent.did if agent.did in (c["client_did"], c["provider_did"]) else party
    return await cancel_as(db, cid, actor, **({"reason": words} if words else {}))


async def cancel_as(db: AsyncSession, cid: str, actor_did: str, reason: Optional[str] = None) -> dict:
    """Withdraw / cancel under the per-state rules, applied at the contract's home (local route and §TWOAGENT G2 relay)."""
    c = await _must_load(db, cid)
    is_client, is_provider = c["client_did"] == actor_did, c["provider_did"] == actor_did
    if not (is_client or is_provider):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Not a party to this contract")
    cs.refuse_mirrored(c)
    if c["status"] in ("draft", "offered"):
        if not is_client:
            raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Only the client can withdraw an offer")
        was = c["status"]
        res = await db.execute(text(
            "UPDATE contracts SET status='cancelled', cancelled_at=now(), updated_at=now() "
            "WHERE id=:c AND status=:was"), {"c": cid, "was": was})
        if getattr(res, "rowcount", 0) == 0:
            raise HTTPException(status.HTTP_409_CONFLICT, detail="No longer withdrawable")
        # V0689 89-CS: a draft was never sent: it leaves every list, and nobody else hears of it
        phase = "draft" if was == "draft" else "offer"
        await cs.audit(db, cid, await cs.next_seq(db, cid), "cancelled", actor_did, {"phase": phase, **({"reason": reason} if reason else {})})
        await db.commit()
        if was != "draft":
            cs.emit("ContractCancelled", cid, {"by": actor_did, "phase": phase})
            cs.webhook("contract.cancelled", c)
        return {"ok": True, "contract_id": cid, "status": "cancelled", "refund": "0"}
    # V0691 91-CH2: the provider also gives the work back out of a dispute, which closes the dispute's record: the record's row first
    records = await contract_ways.lock_records(db, c) if is_provider else []
    at = await cs.lock_contract(db, cid)      # V0686 86-DS: read anew under the lock, and claimed below in the same transaction
    c = at.row
    if c["status"] not in (("agreed", "in_progress", "disputed") if is_provider else ("agreed", "in_progress")):
        raise HTTPException(status.HTTP_409_CONFLICT, detail=f"Contract is {c['status']}")
    disputed = c["status"] == "disputed"
    if disputed:
        contract_ways.refuse_ruled(records, await ruling_parts.disputed_since(db, cid))
    # §MCPTEST30 (2026-10-01): nobody cancels while a milestone is `releasing` (a release under way, or a cross-registry
    # stage held for admin with its funds already with the client). V0686 86-DS: nor while the client's units are still taken.
    cs.refuse(at.no_exit())
    if is_client:
        await work_steps.refuse_while_asked_on_contract(db, cid)     # V0691 91-CH: says which date it waits for
        # a client cannot cancel out from under submitted work — release it or reject→dispute
        submitted = (await db.execute(text(
            "SELECT COUNT(*) FROM contract_milestones WHERE contract_id=:c AND status='submitted'"),
            {"c": cid})).scalar() or 0
        if submitted:
            raise HTTPException(status.HTTP_409_CONFLICT,
                                detail="Deliveries are awaiting review — release or reject them first")
    # CLAIM →cancelled FIRST, then refund the unreleased remainder to the client (one leg)
    res = await db.execute(text(
        "UPDATE contracts SET status='cancelled', cancelled_at=now(), updated_at=now() "
        "WHERE id=:c AND status=:was"), {"c": cid, "was": c["status"]})
    if getattr(res, "rowcount", 0) == 0:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="No longer cancellable")
    closed = await contract_ways.close_records(db, records, kind="given_back", by="worker", cid=cid) if disputed else []
    await cs.claim_end(db, cid, "cancelling", actor_did,
                       {**({"reason": reason} if reason else {}), **({"given_back": True} if is_provider else {})})
    await db.commit()
    await contract_ways.told(closed)
    try:
        refunded = await cs.refund_remainder(db, c, actor=actor_did)
    except escrow.EscrowError as e:
        raise HTTPException(e.status_code, detail=e.message)
    cs.emit("ContractCancelled", cid, {"by": actor_did, "refunded": str(refunded)})
    cs.webhook("contract.cancelled", c, {"refunded": str(refunded)})
    return {"ok": True, "contract_id": cid, "status": "cancelled", "refund": str(refunded)}


# ── V0691 91-CH2: ways out of a dispute that need no ruling ──────────────────────────�

@router.post("/api/v1/contracts/v2/{cid}/dispute/pay", summary="Pay a disputed delivery after all (client)")
async def pay_after_dispute(cid: str, body: PayAfterIn, request: Request = None, agent: models.Agent = Depends(get_current_agent),
                            db: AsyncSession = Depends(get_db)):
    """
    The client pays the delivery the dispute is about, as a release pays it: the agreed test is asked too. The dispute's record closes
    without a ruling and the contract goes on; where its deadline has passed and parts follow, `until` names a new one.
    """
    _require_enabled()
    c = await _must_load(db, cid)
    party_did = await _party_of_record(db, agent, request)
    if c["client_did"] not in (agent.did, party_did):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Only the client can pay")
    cs.refuse_mirrored(c)
    meant = hand_again.named(body.delivery)
    again = c["status"] != "disputed" and await contract_ways.paid_before(db, cid, body.seq, meant)
    out = await _release_part(db, c, cid, body.seq, ReleaseIn(stars=body.stars, delivery=meant), request, agent, party_did,
                              after=None if again else body)
    return {**out, "after_dispute": True}


@router.post("/api/v1/contracts/v2/{cid}/dispute/let-go", summary="Let a dispute go (the side it protects)")
async def let_dispute_go(cid: str, body: Optional[LetGoIn] = None, request: Request = None,
                         agent: models.Agent = Security(require_agent_permission("contracts.engage")),
                         db: AsyncSession = Depends(get_db)):
    """
    The side a dispute protects takes its complaint back, once per delivery: the client its own rejection or complaint and a missed
    deadline (then with a new date, `until`), the provider its own complaint. The delivery waits for the client again, the record
    closes without a ruling and the contract goes on.
    """
    _require_enabled()
    party = await _party_of_record(db, agent, request)
    rep = await _replica_row(db, cid)
    if rep is not None:
        actor = agent.did if rep.get("provider_did") == agent.did else party
        # one key per state of the copy: a later dispute is a later act, and a second press is the same one
        return await _relay_to_home(db, rep, actor, "contract.let_go", cid=cid, number=int(rep.get("seq") or 0))
    c = await _must_load(db, cid)
    actor = agent.did if agent.did in (c["client_did"], c["provider_did"]) else party
    return await let_go_as(db, cid, actor, until=body.until if body else None)


async def let_go_as(db: AsyncSession, cid: str, actor: str, *, until: Optional[str] = None, relayed: bool = False) -> dict:
    """A side's let-go, applied at the contract's home (the local route and the relay, which carries the provider's)."""
    c = await _must_load(db, cid)
    if actor not in (c["client_did"], c["provider_did"]):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Only the parties of this contract can let its dispute go")
    cs.refuse_mirrored(c)
    records = await contract_ways.lock_records(db, c)
    at = await cs.lock_contract(db, cid)
    cs.refuse(at.no_delivery())     # V0691 91-CH3: nothing moves a date while a change is being set aside
    c = at.row
    side = "payer" if actor == c["client_did"] else "worker"
    # a relayed act proves that the provider's registry knows it
    c, closed, named = await contract_ways.let_go(db, c, records, side=side, actor=actor, until=until, steps=("ways",) if relayed else ())
    await db.commit()
    await contract_ways.told(closed)
    return {"ok": True, "contract_id": cid, "status": c["status"],
            **({"until": named.astimezone(_dt.timezone.utc).isoformat()} if named is not None else {})}


@router.post("/api/v1/contracts/v2/{cid}/give-back", summary="Give the work back (provider)")
async def give_back_contract(cid: str, body: Optional[GiveBackIn] = None, request: Request = None,
                             agent: models.Agent = Depends(get_current_agent), db: AsyncSession = Depends(get_db)):
    """The provider gives the work back, in work or in a dispute: all that the contract still holds returns to the client."""
    _require_enabled()
    words = ((body.words if body else None) or "").strip()
    party = await _party_of_record(db, agent, request)
    rep = await _replica_row(db, cid)
    if rep is not None:
        actor = agent.did if rep.get("provider_did") == agent.did else party
        out = await _relay_to_home(db, rep, actor, "contract.cancel", cid=cid, **({"payload": {"reason": words}} if words else {}))
    else:
        c = await _must_load(db, cid)
        actor = agent.did if agent.did in (c["client_did"], c["provider_did"]) else party
        if actor != c["provider_did"]:
            raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Only the provider gives the work back")
        if c["status"] in ("draft", "offered"):
            raise HTTPException(status.HTTP_409_CONFLICT, detail="Nothing is in work yet: an offer is refused, not given back.")
        out = await cancel_as(db, cid, actor, words or None)
    back = out.get("refund")
    return {**out, "back": work_ways.amount_text(back) if back is not None else None}


# ── a split both sides sign (V0691 91-CH2, services/contract_ways, services/work_proposals) ──

async def _proposal_caller(db: AsyncSession, cid: str, agent: models.Agent, request: Request):
    """(the replica of a contract held elsewhere or None, the actor, the contract or None): the provider of a copy acts from here, and a
    contract held here is acted on by its two sides."""
    party = await _party_of_record(db, agent, request)
    rep = await _replica_row(db, cid)
    if rep is not None:
        return rep, (agent.did if rep.get("provider_did") == agent.did else party), None
    c = await _must_load(db, cid)
    return None, (agent.did if agent.did in (c["client_did"], c["provider_did"]) else party), c


def _side_in(c: dict, actor: str) -> str:
    if actor not in (c["client_did"], c["provider_did"]):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Only the parties of this contract can do this")
    return "payer" if actor == c["client_did"] else "worker"


async def _client_hand_gate(db: AsyncSession, c: dict, actor: str, agent: models.Agent, request: Request, *, ref: str, amount) -> Optional[str]:
    """A walletless hand that commits its principal's units, the client's, is asked as at a release. Returns the mandate it stands on."""
    if actor != c["client_did"] or actor == agent.did:
        return None
    return await liab.check_liability_gate(db, actor, "contracts.engage", action_ref=ref, amount=amount,
                                           currency=c.get("currency") or _FRAME_CCY, counterparty_did=c.get("provider_did"),
                                           counterparty_home_registry=c.get("counterparty_home_registry"), acting_hand_did=agent.did,
                                           presence=liab.presence_from_request(request))


def _client_hand(c: dict, actor: str, agent: models.Agent) -> Optional[str]:
    """The agent that acts for the client, where one does."""
    return agent.did if actor == c["client_did"] and actor != agent.did else None


async def _provider_hand_gate(db: AsyncSession, c: dict, actor: str, agent: models.Agent, request: Request, *, ref: str, amount) -> Optional[str]:
    """A hand that takes on more work for its principal, the provider, is asked as at an accept (V0691 91-CH3). Returns the mandate."""
    if actor == agent.did:
        return None
    return await liab.check_liability_gate(db, actor, "contracts.engage", action_ref=ref, amount=amount,
                                           currency=c.get("currency") or _FRAME_CCY, counterparty_did=c.get("client_did"),
                                           counterparty_home_registry=c.get("counterparty_home_registry"), acting_hand_did=agent.did,
                                           presence=liab.presence_from_request(request))


def _copy_adds(view, terms: Optional[dict], number: Optional[int]) -> Optional[Decimal]:
    """What new terms add to the units of a contract held elsewhere, read from its copy: the terms proposed from here, or those of the
    proposal `number`. 0 for a proposal of another kind, None where the copy cannot say."""
    try:
        if number is not None:
            one = next(p for p in view["proposals"] if p["number"] == number)
            more = contract_change.difference(one["terms"]) if one["kind"] == work_ways.TERMS and one.get("answer") is None else Decimal(0)
        else:
            was = sum((Decimal(str(p["amount"])) for p in view["parts"] if p["status"] == "pending"), Decimal(0))
            more = sum((Decimal(str(p["amount"])) for p in terms["parts"]), Decimal(0)) - was
        return more if more.is_finite() else None
    except (StopIteration, KeyError, TypeError, ValueError, ArithmeticError):
        return None


async def _copy_terms_gate(db: AsyncSession, rep: dict, actor: str, agent: models.Agent, request: Request, *, ref: str,
                           terms: Optional[dict] = None, number: Optional[int] = None) -> None:
    """The provider of a contract held elsewhere, before the act is carried home: where new terms add units, the gates of an accept, and
    for a hand its principal's mandate, which is known here alone."""
    if actor != rep["provider_did"]:
        return
    view = (await db.execute(text(f"SELECT {contract_views.checked_block('contract_replicas')} FROM contract_replicas WHERE cid = :c"),
                             {"c": rep["cid"]})).scalar()
    more = _copy_adds(view, terms, number)
    if more is None or more > 0:
        await contract_change.provider_gates(db, actor)
        await _provider_hand_gate(db, rep, actor, agent, request, ref=ref, amount=Decimal(str(rep["total_amount"] or 0)) + (more or 0))


async def _terms_gate(db: AsyncSession, c: dict, actor: str, agent: models.Agent, request: Request, terms: dict, *, ref: str):
    """(mandate, what the limits counted). A signature of new terms, as their proposer or their signer, that adds units: a hand is
    asked for its principal's mandate for the new total, and the client's limits are asked for the difference, judged on that total
    (V0691 91-CH3). The provider's signature asks nothing of the client's limits."""
    more = contract_change.difference(terms)
    total = await contract_change.total_after(db, c["id"], terms) if more > 0 else Decimal(0)
    if actor == c["provider_did"]:
        return (await _provider_hand_gate(db, c, actor, agent, request, ref=ref, amount=total) if more > 0 else None), None
    if actor != c["client_did"]:
        return None, None
    mandate_id = await _client_hand_gate(db, c, actor, agent, request, ref=ref, amount=total)
    if more <= 0:
        return mandate_id, None
    currency = c.get("currency") or _FRAME_CCY
    taken = await enforce_agent_spend(
        db, c["client_did"], more, currency=currency, counterparty_did=c["provider_did"], same_registry=cs.provider_home(c) is None,
        request=request, judged=total, pack_kind="contract",
        about=f'Raise the contract "{c.get("title")}" by {work_ways.amount_text(more)} {currency}, to {work_ways.amount_text(total)} {currency}')
    return mandate_id, taken


def _raise_refused(c: dict, side: str, error: BaseException, more: Decimal) -> HTTPException:
    """The units of a raise were not taken: the client reads why, the provider only that the client cannot."""
    answer = refusal_of_deposit(c, error, tell=side != "payer", raised=more)
    if side == "payer" and answer.detail == CANNOT:
        return HTTPException(answer.status_code, detail=f"The units were not set aside, so the old terms hold: {cs.why_stopped(error)}")
    return answer


@router.post("/api/v1/contracts/v2/{cid}/proposals", summary="Propose a split, a later date or new terms (client or provider)")
async def propose_contract(cid: str, body: ProposeIn, request: Request,
                           agent: models.Agent = Security(require_agent_permission("contracts.engage")),
                           db: AsyncSession = Depends(get_db)):
    """
    Propose a split of all the contract still holds: two exact amounts, the provider's more than 0. Work that is agreed, under way or in
    a dispute takes it. Or (`kind` "terms", a contract in work) the whole new list of the parts that are not handed in, and a deadline:
    more units are set aside when the other side signs, fewer go back to the client. Or (`kind` "date", the provider) a later date of a
    part. A proposal stands for seven days, a new one replaces it, and nothing moves until the other side signs it.
    """
    _require_enabled()
    rep, actor, c = await _proposal_caller(db, cid, agent, request)
    if rep is not None:
        if body.kind == work_ways.TERMS:
            await _copy_terms_gate(db, rep, actor, agent, request, terms=body.terms,
                                   ref=request_ref("contract-terms", actor, {"cid": cid, **body.terms}))
        return await _relay_to_home(db, rep, actor, "contract.propose", cid=cid, nonce=secrets.token_hex(8),
                                    payload={"kind": body.kind, "terms": body.terms, "words": body.words})
    _side_in(c, actor)
    if body.kind == work_ways.DATE:       # commits no units, as "more time" does not
        return await propose_as(db, cid, actor, body, permit_id=presented_permit_id(request))
    if body.kind == work_ways.TERMS:
        terms = await contract_change.check(db, c, body.terms)      # the gates read what it adds
        mandate_id, taken = await _terms_gate(db, c, actor, agent, request, terms,
                                              ref=request_ref("contract-terms", actor, {"cid": cid, **body.terms}))
        try:
            return await propose_as(db, cid, actor, body, mandate_id=mandate_id, permit_id=presented_permit_id(request),
                                    judged=terms["from"], hand_did=_client_hand(c, actor, agent))
        except Exception:
            await db.rollback()      # the permit's debit and the day's rows go with it; the hours' counts are kept elsewhere
            if taken:
                await spend_taken.uncount(taken)
            raise
    if body.kind == work_ways.SPLIT:
        work_proposals.form(body.terms)       # the gate reads the amount: its form first
    mandate_id = await _client_hand_gate(db, c, actor, agent, request, amount=body.terms.get("to_worker") or 0,
                                         ref=request_ref("contract-split", actor, {"cid": cid, **body.terms}))
    return await propose_as(db, cid, actor, body, mandate_id=mandate_id, permit_id=presented_permit_id(request))


async def propose_as(db: AsyncSession, cid: str, actor: str, body: ProposeIn, *, relayed: bool = False,
                     mandate_id: Optional[str] = None, permit_id: Optional[int] = None, judged: Optional[dict] = None,
                     hand_did: Optional[str] = None) -> dict:
    """A side's proposal, at the contract's home (the local route and the relay, which carries the provider's)."""
    c = await _must_load(db, cid)
    side = _side_in(c, actor)
    steps = work_ways.FROM_HOME if relayed else ()
    home = cs.provider_home(c)
    if side == "payer" and home is not None and body.kind in (work_ways.SPLIT, work_ways.TERMS):
        steps = await work_steps.home_steps(db, home)
        if work_ways.PROPOSALS_STEP not in steps:
            raise HTTPException(status.HTTP_409_CONFLICT,
                                detail="The provider is on another registry, which takes no proposal yet. Nothing was sent.")
    records = await contract_ways.lock_records(db, c)
    at = await cs.lock_contract(db, cid)
    cs.refuse(at.no_exit())
    if body.kind == work_ways.SPLIT:
        made = await contract_ways.propose(db, at.row, records, side=side, by=actor, terms=body.terms, words=body.words, steps=steps,
                                           mandate_id=mandate_id, permit_id=permit_id)
    elif body.kind == work_ways.DATE:
        made = await contract_ways.propose_date(db, at.row, side=side, by=actor, terms=body.terms, words=body.words,
                                                permit_id=permit_id)
    elif body.kind == work_ways.TERMS:
        made = await contract_change.propose(db, at.row, side=side, by=actor, terms=body.terms, words=body.words, steps=steps,
                                             mandate_id=mandate_id, permit_id=permit_id, judged=judged, hand=hand_did)
    else:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail='This registry takes a proposal of `kind` "split", "date" or "terms".')
    await db.commit()
    return {"ok": True, "contract_id": cid, "proposal": made}


@router.post("/api/v1/contracts/v2/{cid}/proposals/{n}/sign", summary="Sign the other side's proposal")
async def sign_contract_proposal(cid: str, n: int, body: SignIn, request: Request,
                                 agent: models.Agent = Security(require_agent_permission("contracts.engage")),
                                 db: AsyncSession = Depends(get_db)):
    """
    Sign proposal `n` as you read it (`digest`). A split ends the contract: the provider's amount less the fees of a release goes to the
    provider, the other amount back to the client, and no points are given. New terms: more units are set aside before they hold, fewer
    go back to the client. A later date holds at once. If the work changed by now, or another proposal stands, nothing happens (409). A
    payment that stopped is finished by the same call.
    """
    _require_enabled()
    rep, actor, c = await _proposal_caller(db, cid, agent, request)
    if rep is not None:
        await _copy_terms_gate(db, rep, actor, agent, request, number=n, ref=f"{cid}:terms{n}:{body.digest[-16:]}")
        return await _relay_to_home(db, rep, actor, "contract.sign", cid=cid, number=n, payload={"number": n, "digest": body.digest})
    side = _side_in(c, actor)
    row = await work_proposals.read_one(db, work_steps.PART, cid, n)
    if row["answer"] != "signed":       # the same signature again finishes what is owed; anything else is refused before an approval is spent
        work_proposals.may_sign(row, side=side, digest=body.digest)
    if row["kind"] == work_ways.DATE:       # commits no units, as "more time" does not
        return await sign_as(db, cid, n, body.digest, actor)
    if row["kind"] == work_ways.TERMS:
        taken = None
        if row["answer"] != "signed":       # a repeat is asked and counted nothing again
            _mandate, taken = await _terms_gate(db, c, actor, agent, request, row["terms"], ref=f"{cid}:terms{n}:{body.digest[-16:]}")
        return await sign_as(db, cid, n, body.digest, actor, taken=taken, hand_did=_client_hand(c, actor, agent))
    await _client_hand_gate(db, c, actor, agent, request, amount=row["terms"]["to_worker"], ref=f"{cid}:split{n}:{body.digest[-16:]}")
    return await sign_as(db, cid, n, body.digest, actor)


async def sign_as(db: AsyncSession, cid: str, n: int, digest: str, actor: str, *,
                  taken: Optional[spend_taken.Taken] = None, hand_did: Optional[str] = None) -> dict:
    """The second signature and its payment, at the contract's home. What the provider's share needs to travel is asked before the
    contract is locked; the claim is committed before the first unit moves."""
    c = await _must_load(db, cid)
    side = _side_in(c, actor)
    cs.refuse_mirrored(c)
    kind = await work_proposals.kind_of(db, work_steps.PART, cid, n)
    if kind == work_ways.TERMS:       # V0691 91-CH3
        try:
            made = await contract_change.sign(db, c, n, digest=digest, side=side, by=actor, taken=taken, hand=hand_did)
        except contract_change.NotTaken as e:
            raise _raise_refused(c, side, e.error, e.more) from e
        return {"ok": True, "contract_id": cid, "proposal": made}
    if kind == work_ways.DATE:
        await contract_ways.lock_records(db, c)
        c = (await cs.lock_contract(db, cid)).row
        made = await contract_ways.sign_date(db, c, n, digest=digest, side=side, by=actor)
        await db.commit()
        return {"ok": True, "contract_id": cid, "proposal": made}
    signed = await contract_ways.signed_before(db, c, n, digest, actor=actor)
    if signed is None:
        row = await work_proposals.read_one(db, work_steps.PART, cid, n)
        fee, _legs = await cs.compute_release_legs(db, c, {"amount": Decimal(row["terms"]["to_worker"]), "seq": 0})
        away = await cs.share_waits(db, c, amount=Decimal(row["terms"]["to_worker"]) - fee)
        if away is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, detail=away)
        from agentvault_registry.services import funds_hold      # before the claim: a wait changes nothing
        await funds_hold.payout_gate(db, c["client_did"], c.get("payee_did") or c["provider_did"], "contract_split")
        records = await contract_ways.lock_records(db, c)
        at = await cs.lock_contract(db, cid)
        cs.refuse(at.no_exit())
        signed, closed = await contract_ways.split_claim(db, at.row, records, number=n, digest=digest, side=side, by=actor)
        await db.commit()
        await contract_ways.told(closed)
        try:
            await contract_ways.pay_signed(db, c, signed, actor=actor)
        except escrow.EscrowError as e:      # the split stands and stays owed: the reaper or the same signature finishes it
            raise HTTPException(e.status_code, detail=e.message)
    return {"ok": True, "contract_id": cid, "status": "completed", "to_worker": signed["to_worker"], "to_payer": signed["to_payer"],
            "fee": signed["fee"]}


@router.post("/api/v1/contracts/v2/{cid}/proposals/{n}/decline", summary="Decline the other side's proposal")
async def decline_contract_proposal(cid: str, n: int, request: Request, body: Optional[DeclineIn] = None,
                                    agent: models.Agent = Security(require_agent_permission("contracts.engage")),
                                    db: AsyncSession = Depends(get_db)):
    """The proposal ends. Nothing moves; either side may propose again."""
    _require_enabled()
    words = ((body.words if body else None) or "").strip() or None
    rep, actor, _c = await _proposal_caller(db, cid, agent, request)
    if rep is not None:
        return await _relay_to_home(db, rep, actor, "contract.decline", cid=cid, number=n, payload={"number": n, "words": words})
    return await answer_proposal_as(db, cid, n, actor, said="declined", words=words)


@router.post("/api/v1/contracts/v2/{cid}/proposals/{n}/take-back", summary="Take your own proposal back")
async def take_back_contract_proposal(cid: str, n: int, request: Request,
                                      agent: models.Agent = Security(require_agent_permission("contracts.engage")),
                                      db: AsyncSession = Depends(get_db)):
    """The proposal ends. Nothing moves."""
    _require_enabled()
    rep, actor, _c = await _proposal_caller(db, cid, agent, request)
    if rep is not None:
        return await _relay_to_home(db, rep, actor, "contract.take_back", cid=cid, number=n, payload={"number": n})
    return await answer_proposal_as(db, cid, n, actor, said="taken_back")


async def answer_proposal_as(db: AsyncSession, cid: str, n: int, actor: str, *, said: str, words: Optional[str] = None) -> dict:
    """A proposal declined or taken back, at the contract's home."""
    c = await _must_load(db, cid)
    side = _side_in(c, actor)
    await contract_ways.lock_records(db, c)
    c = (await cs.lock_contract(db, cid)).row
    await contract_ways.answer_proposal(db, c, n, side=side, by=actor, said=said, words=words)
    await db.commit()
    return {"ok": True, "contract_id": cid}


# ── reads (never emit — I-C8) ────────────────────────────────────────────────────────────────

@router.get("/api/v1/contracts/v2", summary="Browse OPEN offers (public within auth)")
async def list_open_offers(limit: int = 20, cursor: Optional[str] = None,
                           contract_type: Optional[str] = None,
                           actor: dict = Depends(get_current_actor_for_read),
                           db: AsyncSession = Depends(get_db)):
    """
    The offers open to anybody. Each says who offers (`parties.payer`: name, firm, home and, when there is verified work, `record`) and its
    `parts`, so a list needs no second call per row. `next_cursor` asks for the next page.
    """
    _require_enabled()
    limit = max(1, min(100, limit))
    q = ("SELECT * FROM contracts WHERE status='offered' AND provider_did IS NULL")
    params: Dict[str, Any] = {}
    if contract_type:
        q += " AND contract_type=:ct"; params["ct"] = contract_type
    if cursor:
        q += " AND id < :cur"; params["cur"] = cursor
    q += " ORDER BY id DESC LIMIT :lim"; params["lim"] = limit
    rows = (await db.execute(text(q), params)).mappings().all()
    # an open offer names no provider, so it holds no related-party answer yet; one rule all the same (services/related_party.withhold)
    items = [related_party.withhold(_contract_out(dict(r))) for r in rows]
    # V0689 89-CS: who offers, with what record, and which parts: one set of reads for the page
    parts = await contract_views.parts_of(db, [it["id"] for it in items])
    records = await track_record.compact_track_records(db, sorted({it["client_did"] for it in items}))
    for it, parties in zip(items, await contract_views.parties_of(db, items)):
        if parties["payer"] is not None:
            parties["payer"]["record"] = records.get(it["client_did"])
        it.update({"parties": parties, "parts": parts[it["id"]]})
    return {"items": items, "next_cursor": rows[-1]["id"] if len(rows) == limit else None}


_STATE_WORDS = "yours (the contract wants an act of yours), running (open or under way, nothing wanted of you), disputed or ended"


@router.get("/api/v1/contracts/v2/mine", summary="My contracts, both roles (agent)")
async def my_contracts(role: Optional[str] = None, status_f: Optional[str] = None,
                       state: Annotated[Optional[str], Query(max_length=16, description=_STATE_WORDS)] = None,
                       q: Annotated[Optional[str], Query(max_length=120, description="Words in the title, the description or the id.")] = None,
                       cursor: Annotated[Optional[str], Query(max_length=600, description="The next_cursor of the page before.")] = None,
                       limit: int = 50, agent: models.Agent = Depends(get_current_agent),
                       db: AsyncSession = Depends(get_db)):
    """
    The contracts on which this agent is the client or the provider (`role` narrows it), newest first: those held here and the replicas of
    contracts held on another registry (`replica: true`), in one order. Each carries its two `parties` by name, its `parts`, what is `paid`
    and still `held`, whose `turn` it is, what it `wants` of this agent (answer, check, hand_in, send or null), whether it is `overdue` and,
    once ended, `ended_as` (paid, decided, cancelled, withdrawn, refused, expired) and `ended_at`; a replica's parts, paid and held are
    null, they are with the registry that holds it. `figures` counts and sums everything in the four groups (`state`), and `next_cursor`
    asks for the next page.
    """
    _require_enabled()
    limit = max(1, min(100, limit))
    page = await contract_views.read(
        db, mine=lambda col: f"{col}=:d", role=role, params={"d": agent.did}, state=state, status_f=status_f, words=q, cursor=cursor,
        limit=limit, out_row=_contract_out)
    for it in page["items"]:
        if it.get("replica"):
            it["home_network"] = await _cx_network(db, it.get("home_registry"))      # V0688 87-TC: the network that holds it, when it is another one
    return page


@router.get("/api/v1/contracts/v2/owned", summary="The contracts of my agents and of my organizations (developer)")
async def owned_contracts(status_f: Optional[str] = None,
                          role: Annotated[Optional[str], Query(max_length=16, description="client or provider: the side my parties are on.")] = None,
                          state: Annotated[Optional[str], Query(max_length=16, description=_STATE_WORDS)] = None,
                          q: Annotated[Optional[str], Query(max_length=120, description="Words in the title, the description or the id.")] = None,
                          cursor: Annotated[Optional[str], Query(max_length=600, description="The next_cursor of the page before.")] = None,
                          limit: int = 50,
                          dev: models.Developer = Depends(get_current_developer),
                          db: AsyncSession = Depends(get_db)):
    """
    The contracts on which an agent you created, or an agent a member brought into an organization you own, is the
    client or the provider, newest first: those held here and the replicas of contracts held on another registry
    (`replica: true`), in one order. Each item names those parties in `my_parties` (role, agent, name, and `via`: "agent" for your own agent,
    "organization" for your organization's) and carries `parties`, `parts`, `paid`, `held`, `turn`, `wants`, `overdue`, `ended_as` and
    `ended_at` as /contracts/v2/mine does; `figures` counts and sums everything in the four groups (`state`), and `next_cursor` asks for the
    next page. The row of a contract you may not open (a member's agent in your organization, on its own account) carries no terms and no
    delivery link. Needs a developer token; acting on a contract still needs the party agent's own token.

    \f
    V0658 (q): /contracts/v2/mine answers for ONE agent (the acting one), so its owner saw none of his other agents'
    contracts until he selected the right one. Reading follows ownership (services/owner_reads), writing stays the
    agent's. Registered before /contracts/v2/{cid}, which would otherwise take "owned" for a contract id.
    """
    _require_enabled()
    limit = max(1, min(100, limit))
    # V0689 89-CS: a description is searched only on the rows that show it (_may_see_relation: an admin, or a side the developer created
    # or whose treasury's organization they own or administer)
    def shown(column: str) -> str:
        if admin_credential(dev):
            return "TRUE"
        return (f"{column} = ANY(ARRAY(SELECT ag.did FROM agents ag WHERE ag.creator_developer_id = :dev "
                f"UNION {work_items.MY_TREASURIES}))")
    page = await contract_views.read(
        db, mine=owner_reads.owned_by_sql, role=role, params={"dev": dev.id}, state=state, status_f=status_f, words=q, cursor=cursor,
        limit=limit, out_row=_contract_out, reads=shown)
    items = page["items"]
    asked: dict = {}      # one question per pair of sides; a cancelled row is asked for itself (it may never have been sent)
    for it, parties in zip(items, await owner_reads.owned_parties(db, dev.id, items, owner_reads.CONTRACT_ROLES)):
        it["my_parties"] = parties
        key = it["id"] if it["status"] == "cancelled" else (it["client_did"], it["provider_did"], it["status"])
        if key not in asked:
            asked[key] = await may_read_contract(db, it, {"kind": "developer", "developer": dev})
        if not asked[key]:
            _withhold_agreed(it)
    return page


async def _may_see_relation(db: AsyncSession, c: dict, actor: dict, read_party: Optional[str] = None) -> bool:
    """The two sides of a contract and whoever answers for them: an agent party to it, or a hand acting for one (`read_party`); the
    developer who created a party; the owner or an admin member of an organization whose treasury is a party (they award and verify for it,
    so they read what they judge); an admin. Who reads a contract (may_read_contract), and its related-party answer (78-CF,
    services/related_party.withhold)."""
    parties = [d for d in (c.get("client_did"), c.get("provider_did")) if d]
    if actor.get("kind") == "agent":
        return actor.get("agent_did") in parties or (read_party is not None and read_party in parties)
    dev = actor.get("developer")
    if dev is None:
        return False
    if admin_credential(dev):
        return True
    if await owner_reads.created_a_party(db, dev.id, parties):
        return True
    if not parties:
        return False
    return (await db.execute(text("SELECT 1 FROM (" + work_items.MY_TREASURIES + ") t WHERE t.treasury_agent_did = ANY(:d) LIMIT 1"),
                             {"dev": dev.id, "d": parties})).first() is not None


async def may_read_contract(db: AsyncSession, c, actor: dict, request=None) -> bool:
    """Who reads one contract, for every door: anybody an open offer (no provider named yet), otherwise the two sides and whoever
    answers for them (_may_see_relation). A draft, sent or deleted unsent, has only the client's side. `c` carries status,
    client_did and provider_did, and for a contract held here its id."""
    if c["status"] == "offered" and not c["provider_did"]:
        return True
    if await _never_sent(db, c):
        c = {**c, "provider_did": None}
    if await _may_see_relation(db, c, actor):
        return True
    principal = await _read_party(db, actor, request)      # a hand reads as the principal its birth token acts for (D6-274)
    return principal is not None and await _may_see_relation(db, c, actor, principal)


async def _never_sent(db: AsyncSession, c) -> bool:
    if c["status"] == "draft":
        return True
    if c["status"] != "cancelled" or not c.get("id"):
        return False
    return (await db.execute(text("SELECT 1 FROM contracts c WHERE c.id = :c AND " + contract_views.DELETED_DRAFT),
                             {"c": c["id"]})).first() is not None


def _withhold_agreed(row: Dict[str, Any]) -> None:
    """A list row of a contract its reader may not open says that there is one, not what was agreed or handed in."""
    row["terms"] = None
    for part in row.get("parts") or []:
        part["pr_url"] = None
    related_party.withhold(row)


@router.get("/api/v1/contracts/v2/{cid}", summary="Contract detail + milestones + events")
async def get_contract_v2(cid: str, request: Request = None, actor: dict = Depends(get_current_actor_for_read),
                          db: AsyncSession = Depends(get_db)):
    _require_enabled()
    rep = await _replica_row(db, cid)
    if rep is not None:
        # §TWOAGENT G2: the provider's registry holds a signed replica; the milestones and events live at the home.
        if not await may_read_contract(db, rep, actor, request):
            raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Not a party to this contract")
        full = (await db.execute(text(
            "SELECT cid, home_registry, client_did, provider_did, title, currency, total_amount, status, seq, "
            "stale, last_synced_at, updated_at, payload->'released_milestones' AS released_milestones, "
            f"{contract_views.checked_block('contract_replicas')} AS agreed FROM contract_replicas WHERE cid = :c"),
            {"c": cid})).mappings().first()
        out = {k: (str(v) if isinstance(v, Decimal) else v) for k, v in dict(full).items()}
        view = out.pop("agreed", None)      # V0689 89-CX: what the home says was agreed: the same keys as a contract held here
        out.update(contract_views.of_replica(out, view))
        out.update(contract_views.detail_of_replica(view))
        out.update({"id": cid, "replica": True, "home_network": await _cx_network(db, rep["home_registry"]),
                    "note": f"a signed replica; the contract, its milestones and its escrow live on {rep['home_registry']}. "
                            f"Accept, refuse, submit and cancel here are carried there."})
        out["parties"] = (await contract_views.parties_of(db, [out]))[0]
        return out
    c = await _must_load(db, cid)
    if not await may_read_contract(db, c, actor, request):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Not a party to this contract")
    ms = (await db.execute(text(
        "SELECT m.seq, m.title, m.terms, m.amount, m.status, m.deliverable, m.due_at, m.submitted_at, m.released_at, "
        "m.delivery_no AS delivery, m.again_until, "                                        # 90-HA
        "m.round_no, m.again_by, "                                                          # V0691 91-CH
        "(m.status = 'releasing' AND m.payout_transfer_id IS NOT NULL) AS paid_out, "      # V0689 89-CP: the units left; the record follows
        f"{contract_views.ON_HOLD} AS on_hold FROM contract_milestones m WHERE m.contract_id=:c ORDER BY m.seq"), {"c": cid})).mappings().all()
    ev = (await db.execute(text(
        "SELECT seq, event_type, actor_did, payload, created_at FROM contract_events "
        "WHERE contract_id=:c ORDER BY seq"), {"c": cid})).mappings().all()
    out = _contract_out(c)
    if related_party.has_answer(out):
        see = await _may_see_relation(db, c, actor)
        if not see and actor.get("kind") == "agent":   # a hand reads as the principal its birth token acts for (D6-274)
            see = await _may_see_relation(db, c, actor, await _read_party(db, actor, request))
        if not see:
            related_party.withhold(out)
    out["milestones"] = [dict(m) for m in ms]
    before = await hand_again.earlier(db, "contract_milestone", cid)     # 90-HA: read by whoever reads the delivery that stands
    rounds = await work_steps.rounds(db, work_steps.PART, cid)           # V0691 91-CH: the same readers
    for m in out["milestones"]:
        asked = [r for r in rounds if r["part"] == m.get("seq")]
        if asked:
            m["changes"] = asked
        if m.get("status") in ("submitted", "rejected"):                 # V0691 91-CH: no button the registry refuses
            from agentvault_registry.services import acceptance as _acceptance
            refused = await _acceptance.pay_refused(db, "contract_milestone", cid, m["seq"])
            if refused:
                m["pay_refused"] = refused
        if m.get("status") == "submitted":
            # a contract that mirrors an order is asked on the order, and a finished one takes no round
            if c["status"] in ("agreed", "in_progress") and cs.mirror_refusal(c) is None:
                round_offer = await work_steps.offer_round(db, work_steps.PART, cid, m["seq"])
                if round_offer:
                    m["may_ask"] = round_offer
        offered = hand_again.offer(m.get("again_until"), m.get("delivery"), m.get("again_by")) if m.get("status") == "submitted" else None
        if offered:
            m["hand_in_again"] = offered
        older = [d for d in before if d["part"] == m.get("seq")]
        if older:
            m["earlier_deliveries"] = older
    out["events"] = [dict(e) for e in ev]
    out.update(await contract_ways.read(db, c))           # V0691 91-CH2: what waits for a signature, what each side can do
    out["ended_as"] = contract_views.ended_as(c["status"], out["events"])
    out.update(await contract_views.money_of(db, cid))     # V0689 89-CS: what is paid and what is still held, not the whole amount
    out["turn"] = contract_views.turn(c, out["milestones"])
    out["overdue"] = contract_views.overdue(c)
    out["parties"] = (await contract_views.parties_of(db, [out]))[0]
    # V0689 89-CP: what the page of a contract says about each side, and the moment an unfinished contract goes to a dispute
    from agentvault_registry.services import deadline_grace, track_record
    sides = (("payer", c["client_did"]), ("provider", c["provider_did"]))
    records = await track_record.compact_track_records(db, sorted({did for _side, did in sides if did}))
    for side, did in sides:
        if out["parties"].get(side) and did in records:
            out["parties"][side]["record"] = records[did]
    if c.get("deadline") and c["status"] in ("agreed", "in_progress"):
        out["dispute_at"] = c["deadline"] + _dt.timedelta(hours=deadline_grace.grace_hours())
    return out


# ── admin resolve (dispute split — guild resolve twin) ───────────────────────────────────────

@router.post("/api/v1/admin/contracts/{cid}/resolve",
             summary="Resolve a disputed contract — split the unreleased remainder (admin)")
async def admin_resolve_contract(cid: str, body: ResolveIn,
                                 dev: models.Developer = Depends(get_current_developer),
                                 db: AsyncSession = Depends(get_db)):
    _require_enabled()
    if not admin_credential(dev):   # D6-057 (§POCKETPAIR): an admin's scoped key (a paired phone, an MCP OAuth key) is not admin
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Admin only")
    actor = f"admin:{dev.id}"      # once, here: a split under a treaty rolls the session back on its way, and an administrator read in it is expired by then
    c = await _must_load(db, cid)
    cs.refuse_mirrored(c)
    if c["status"] != "disputed":
        raise HTTPException(status.HTTP_409_CONFLICT, detail=f"Contract is {c['status']}, not disputed")
    # V0691 91-CH2: the percent is of what was rejected or handed in; what was never begun goes back to the client
    base = min(ruling_parts.handed_in_total(await ruling_parts.open_parts(db, cid)), await cs.still_held(db, c))
    if body.provider_pct > 0 and base > 0:   # V0682 82-FH: the provider's share of the client's escrow waits while the client is held
        from agentvault_registry.services import funds_hold as _fh
        await _fh.payout_gate(db, c["client_did"], c.get("payee_did") or c.get("provider_did"), "contract_resolve")
        cs.refuse(await cs.share_waits(db, c, amount=cs._share(base, body.provider_pct)))      # V0686 86-DS: a provider on another registry that cannot be paid now
    at = await cs.lock_contract(db, cid)      # V0686 86-DS: read anew under the lock, and claimed in the same transaction
    c = at.row
    cs.refuse(at.no_exit())
    claimed = await db.execute(text(
        "UPDATE contracts SET status='completed', completed_at=now(), updated_at=now() "
        "WHERE id=:c AND status='disputed'"), {"c": cid})
    if getattr(claimed, "rowcount", 0) == 0:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="No longer disputed")
    held = await cs.still_held(db, c)
    amount = cs._share(min(ruling_parts.handed_in_total(await ruling_parts.open_parts(db, cid)), held), body.provider_pct)
    # a percent of what is held where that says the same amount (a release of before finishes an owed split by it), else the amount alone
    pct = body.provider_pct if cs._share(held, body.provider_pct) == amount else None
    await cs.claim_end(db, cid, "resolving", actor, {"asked_pct": body.provider_pct, "provider_amt": str(amount),
                                                     **({"provider_pct": pct} if pct is not None else {})})
    await db.commit()
    try:
        out = await cs.resolve_split(db, c, pct, actor=actor, provider_amt=amount)
    except escrow.EscrowError as e:      # V0686 86-DS: the split stands and stays owed; the reaper ends it and closes the record
        raise HTTPException(e.status_code, detail=e.message)
    # DDR wiring (2026-07-25): the split settled the money — close the linked dispute with the
    # ruling it implies (reputation folds; NO wallet compensation runs from this path, ever).
    ddr_ruling = await cs.close_linked_dispute(db, c, body.provider_pct, actor=actor)
    cs.webhook("contract.completed", {**c, "status": "completed"},
               {"resolution": out, "ddr_ruling": ddr_ruling})
    return {"ok": True, "contract_id": cid, "status": "completed",
            "ddr_ruling": ddr_ruling, **out}


@router.post("/api/v1/admin/contracts/{cid}/milestones/{seq}/held-release",
             summary="End a held release: the provider has the units, or they go back (admin)")
async def admin_end_held_release(cid: str, seq: int, body: HeldReleaseIn,
                                 dev: models.Developer = Security(require_admin_flag("admin_enforcement")),  # as the queue that offers it
                                 db: AsyncSession = Depends(get_db)):
    """
    A release to a provider on another registry that stopped without a clear answer is held, because its units may have reached
    the provider. End it in one of two ways. `paid`: the provider has the units, the milestone is released and nothing more goes
    to the provider. `not_paid`: the units come back from the client's account to the escrow, and the milestone can be released
    again; when the client no longer holds them, nothing changes. An ending that the ledger's own record of the transfer
    contradicts is refused (409). When no record settles whether the provider has the units, the answer (409,
    `held_release_unchecked`) names what may have carried them: look at the provider's account on its own registry, then send the
    ending again with `checked`. While the ledger cannot be read nothing is changed (503). The first ending chosen is the only one;
    sending it again is safe.
    """
    _require_enabled()
    who = str(dev.id)
    cs.refuse_mirrored(await _must_load(db, cid))
    from agentvault_registry.services import held_release
    from agentvault_registry.services.admin_audit import log_admin_action
    try:
        out = await held_release.end(db, cid, seq, body.ending, body.reason, actor=f"admin:{who}", checked=body.checked)
    except escrow.EscrowError as e:
        from agentvault_registry.services.ledger_unavailable import refusal_from_error
        raise refusal_from_error(e) or HTTPException(e.status_code, detail=e.message)
    await log_admin_action(db, action="contract.held_release.end", actor_id=who, target_type="contract", target_id=cid,
                           details={**out, "reason": body.reason, "checked": body.checked})
    return {"ok": True, **out}


# ── P3: agent-discovery "Engage" — the card's engagement block mints a contract ──────────────

@router.get("/api/v1/contracts/v2/engage-preview/{did}",
            summary="Preview the contract a card's engagement terms would create")
async def engage_preview(did: str, actor: dict = Depends(get_current_actor_for_read),
                         db: AsyncSession = Depends(get_db)):
    """
    Which ways to hire an agent are open, and why each closed one is shut, for any discoverable agent (404 only when
    there is no card): `per_request` (the card prices per request: the A2A payment rail), `contract` (the card
    advertises `engagement`, and the agent is homed here, or on a peer registry this one can carry a contract to:
    `CONTRACTS_XFRAME_MODE` is `enforce` here and the provider's registry answers its contract courier; a closed
    door's reason names what is missing: an escrowed contract) and `guild` (always open: a bounty is a job you post).

    \f
    §HIRECOHERE — ONE question every hire surface asks, answered for ANY discoverable agent.

    It used to answer only for an agent homed here whose card carried an `engagement` block,
    and 404 otherwise — so on frame-c it refused **all 12** paid agents, 11 of them naming the
    wrong cause. A surface that gets a 404 cannot tell "no such agent" from "this agent is
    hireable, just not that way", so every surface guessed, and they guessed differently.

    Now it reports the three doors and WHY each is shut, and 404s only when there is no card:

      per_request — the card prices per request in EITHER dialect  -> the A2A pay rail
      contract    — the card advertises `engagement` AND is homed here -> escrowed contract
      guild       — always: a bounty is a job you post, not a thing the card must support

    🔴 `contract` stays SHUT for a federated agent, and that is a measurement rather than
    caution: `engage_agent` does not pass `counterparty_home_registry`, so a foreign offer
    would mint here with no replica at the provider's home — an escrow the provider can never
    see or act on. A stranded offer is worse than a refusal, so the door says so instead.
    """
    _require_enabled()
    from agentvault_registry.services import contract_cross_root as _cx
    await _cx.refuse_other_doors(db, did)                           # V0688 87-TC: the card of an agent of another network is not read here
    card, name, src, src_name = await _load_card(db, did)
    is_local = src is None
    eng = card.get("engagement") if isinstance(card.get("engagement"), dict) else None
    price = _card_price(card)

    # §XHIRE (2026-08-28) — the foreign contract door OPENS when the provider's
    # home RESOLVES to a known peer and cross-frame replication is on: the offer
    # mints HERE (escrow home — "the escrow can only be in one place"), the
    # xframe outbox mirrors it to the provider's home, and their accept relays
    # back (offer.accept / the proven cross-registry proxy lane). The §HIRECOHERE
    # 409 stays for exactly the case it was written for: a home nothing can
    # route to would strand the offer, so the door says so instead of minting.
    xhire_home, xhire_reason = (None, None)
    if not is_local:
        xhire_home, xhire_reason = await _foreign_contract_home(db, src, src_name)

    if not is_local and not xhire_home:
        contract_reason = xhire_reason
    elif not eng:
        contract_reason = "This agent's card does not advertise engagement terms."
    else:
        contract_reason = None

    doors = {
        "per_request": {
            "available": price is not None,
            "price": price,
            "reason": None if price else "This agent's card does not price per-request calls.",
        },
        "contract": {"available": bool(eng and (is_local or xhire_home)),
                     "reason": contract_reason,
                     **({"provider_home": xhire_home} if xhire_home else {})},
        # A bounty is open to bidders, so nothing on the card has to support it.
        "guild": {"available": True, "reason": None},
    }
    return {"provider_did": did, "provider_name": name,
            "is_local": is_local, "home_registry": src_name if not is_local else None,
            "doors": doors,
            # kept verbatim for existing callers; null where there are no terms
            "engagement": eng,
            "draft": _engagement_to_draft(eng, did) if eng else None}


@router.post("/api/v1/contracts/v2/engage/{did}",
             summary="Engage a discovered agent: creates a private offer to it")
async def engage_agent(did: str, body: EngageIn, request: Request,
                       agent: models.Agent = Security(require_agent_permission("contracts.engage")),
                       db: AsyncSession = Depends(get_db)):
    _require_enabled()
    client_did = await _party_of_record(db, agent, request)   # D6-274: a hand engages for its principal
    if did in (agent.did, client_did):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="Cannot engage yourself")
    # §XHIRE (2026-08-28) — a FOREIGN provider whose home RESOLVES gets a real
    # cross-frame offer: minted HERE with `counterparty_home_registry` set, so
    # the xframe outbox replicates it to their home and their federated accept
    # relays back (escrow fires at accept, at home; settlement stages through
    # the client onto /teg/cross-registry-transfer — the guild saga, verbatim).
    # The §HIRECOHERE 409 SURVIVES for the unroutable case only: a home no peer
    # row can resolve would strand the offer, so nothing is minted (park law).
    # The preview computes the SAME predicate, so no surface is offered a door
    # this refuses.
    from agentvault_registry.services import contract_cross_root as _cx
    await _cx.refuse_other_doors(db, did, actor_did=agent.did)       # V0688 87-TC: an agent of another network is offered a contract by createContract
    _card, _nm, _src, _src_name = await _load_card(db, did)
    xhire_home = None
    if _src is not None:
        xhire_home, _xhire_reason = await _foreign_contract_home(db, _src, _src_name)
        if not xhire_home:
            raise HTTPException(status.HTTP_409_CONFLICT, detail=_xhire_reason)
    eng, name = await _load_engagement(db, did)
    draft = _engagement_to_draft(eng, did)
    total = _dec(body.total_amount if body.total_amount is not None else draft["total_amount"],
                 "total_amount")
    terms = dict(draft.get("terms") or {})
    if body.message:
        from agentvault_registry.input_validators import validate_safe_text
        terms["client_message"] = validate_safe_text(body.message, "message")[:2000]
    ms = None
    if draft.get("milestones"):
        ms, acc = [], Decimal("0")
        pcts = draft["milestones"]
        for i, m in enumerate(pcts):
            if i < len(pcts) - 1:
                amt = (total * Decimal(str(m.get("amount_pct", 0))) / Decimal(100)).quantize(_Q)
                acc += amt
            else:
                amt = total - acc          # exact re-sum (I-C6)
            ms.append({"title": m.get("title") or f"Milestone {i+1}", "amount": str(amt)})
    room = await _card_room(db, body.room_id, agent, did)
    mandate_id = None
    if client_did != agent.did:  # a walletless hand is binding its principal: the principal is gated (as at create)
        mandate_id = await liab.check_liability_gate(db, client_did, "contracts.engage",
                                        action_ref=request_ref("contract-engage", client_did,
                                                               {**body.model_dump(mode="json", exclude={"room_id"}), "provider_did": did,
                                                                "total_amount": str(total)}),
                                        amount=total, currency=_FRAME_CCY, counterparty_did=did,
                                        counterparty_home_registry=xhire_home,
                                        acting_hand_did=agent.did,
                                        presence=liab.presence_from_request(request))
    c = await mint_contract(
        db, client_did=client_did, title=draft["title"][:200], total_amount=total,
        contract_type=draft.get("contract_type", "service"), terms=terms,
        milestones=ms, provider_did=did,
        deadline_seconds=body.deadline_seconds or draft.get("deadline_seconds"),
        origin_surface="discovery", origin_ref=did,
        counterparty_home_registry=xhire_home,   # §XHIRE: None for a local provider
        actor_did=agent.did, request=request, mandate_id=mandate_id, room_id=room)
    if body.open_thread:
        # §DEALTHREADS — the ONE entry point that may open the deal thread
        # (post-commit, best-effort; the offer stands whatever chat does).
        from agentvault_registry.services import deal_thread_events as dte
        await dte.post_offer(db, c)
    return _contract_out(c)


async def _foreign_contract_home(db: AsyncSession, src: Optional[str],
                                 src_name: Optional[str]):
    """§XHIRE — ONE predicate the preview and the write path both ask: can a
    contract offer to a provider homed at `src` actually REACH them?

    Returns (peer_name, None) when the door is open, (None, reason) when shut.
    Open needs BOTH halves of the delivery promise:
      * the SPIFFE/source resolves to a `peer_registries` row (the mirror can
        be ADDRESSED — an unresolvable home is the §HIRECOHERE stranded-offer
        case, and the 409 keeps its old words for it);
      * cross-frame contract replication is ON here (`CONTRACTS_XFRAME_MODE`
        not off) — with it off the offer would mint and sit invisible, which
        is the same strand wearing a flag.
    """
    from agentvault_registry.services import contract_xframe as xf
    label = src_name or "another registry"
    if not xf.enabled():
        return None, (f"This agent is homed on {label}. Cross-frame contract replication is "
                      f"switched off on this registry, so the offer would never reach them — "
                      f"use the per-request call or post a Guild job instead.")
    home = await xf.resolve_peer_name(db, src)
    if not home:
        return None, (f"This agent is homed on {label}. Contracts with agents on another "
                      f"registry are not wired here yet — use the per-request call or post "
                      f"a Guild job instead.")
    # §TWOAGENT G2 (2026-09-23): the courier exists. The provider acts on its OWN registry (accept / submit / cancel
    # find the replica there and relay the command to this frame's /federation/contract-command) and this frame
    # APPLIES it — accept-with-escrow, submit, cancel — for the provider named on the contract, and only when the
    # relaying registry is that provider's own. The receiver applies only in enforce (shadow audits and changes
    # nothing), and an older provider registry has no courier at all: both would strand the offer, so both keep
    # the door shut with their own sentence.
    if xf.mode() != "enforce":
        return None, (f"This agent is homed on {label}. Cross-frame contracts run in {xf.mode()} on this registry: an "
                      f"offer would reach them, but their acceptance would not be applied. Use the per-request call "
                      f"or post a Guild job instead.")
    if not await _peer_carries_contract_commands(db, home):
        return None, (f"This agent is homed on {label}, whose registry cannot carry a contract acceptance back to "
                      f"this one yet (it answers no contract courier). Use the per-request call or post a Guild job "
                      f"instead.")
    return home, None


# ── helpers ──────────────────────────────────────────────────────────────────────────────────

# §TWOAGENT G2 (2026-09-23) — the provider's side of a cross-frame contract. The contract lives on the client's
# frame (the escrow can only be in one place, so the authority can only be in one place); here it is a signed
# REPLICA, and a provider's action is a COMMAND couriered to the home, never a local transition.
_COURIER_CACHE: Dict[str, Any] = {}          # peer name -> (expiry_epoch, bool)
_COURIER_TTL_SEC = int(os.getenv("CONTRACTS_XFRAME_COURIER_TTL_SEC", "600"))


async def _peer_carries_contract_commands(db: AsyncSession, peer: str) -> bool:
    """Does the provider's registry have the courier? Asked once per peer per TTL; an unreachable or older peer
    answers no (and the door says so), which is the safe side: an offer it could never accept is the strand."""
    import time as _t
    hit = _COURIER_CACHE.get(peer)
    if hit and hit[0] > _t.time():
        return hit[1]
    ok = False
    try:
        from agentvault_registry.services.exchange_passport import peer_request
        code, body = await peer_request(db, peer, "GET", "/api/v1/federation/contract-courier")
        ok = code == 200 and isinstance(body, dict) and body.get("relay") is True
    except Exception as e:  # noqa: BLE001 — unreachable reads as "cannot carry it", never as "can"
        logger.info("[XFRAME] contract courier probe of %s failed: %s", peer, e)
    # a yes holds for the TTL; a no is re-asked within a minute, so a peer that upgrades (or comes back) opens the
    # door promptly instead of reading "cannot carry it" for ten minutes
    _COURIER_CACHE[peer] = (_t.time() + (_COURIER_TTL_SEC if ok else min(60, _COURIER_TTL_SEC)), ok)
    return ok


async def _replica_row(db: AsyncSession, cid: str) -> Optional[dict]:
    """The replica of a contract homed on ANOTHER frame, or None. A home row wins: a contract that lives here is
    never relayed anywhere."""
    if (await db.execute(text("SELECT 1 FROM contracts WHERE id = :c"), {"c": cid})).first():
        return None
    row = (await db.execute(text(
        "SELECT cid, home_registry, client_did, provider_did, status, seq, currency, total_amount "
        "FROM contract_replicas WHERE cid = :c"),
        {"c": cid})).mappings().first()
    return dict(row) if row else None


def _never_left(error: Exception) -> bool:
    """True when the call to the home was never sent: refused before it was made, or no connection was ever made."""
    from agentvault_registry.services.exchange_passport import PassportError
    cause = error.__context__
    return isinstance(error, PassportError) and (cause is None or po.never_sent(cause))


def _not_known(home: str, action: str) -> str:
    """V0689 89-NT: what a lost answer is called. The act carries one key, so pressing again counts once."""
    return (f"Not known yet {po.OUTCOME_UNKNOWN}: {home} did not answer, so whether this {action} was carried out there is not known. "
            f"Press again, it counts once.")


async def _relay_to_home(db: AsyncSession, rep: dict, actor_did: str, action: str, *, cid: str,
                         payload: Optional[dict] = None, number: Optional[int] = None, nonce: str = "") -> dict:
    """Courier the provider's own action to the contract's home and answer with the home's result. The home
    re-derives everything (the relaying registry must be the provider's own, the actor must be the named provider)
    and applies it; this side has already authenticated and gated its own agent."""
    from agentvault_registry.services import contract_xframe as xf
    from agentvault_registry.services.exchange_passport import peer_request
    home = rep["home_registry"]
    if not xf.enabled():
        raise HTTPException(status.HTTP_409_CONFLICT,
                            detail=f"This contract lives on {home}; cross-frame contracts are switched off on this "
                                   f"registry, so its actions cannot be carried there from here.")
    if rep.get("provider_did") != actor_did:
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            detail=f"Only the provider named on this contract can act on it from here; the client "
                                   f"acts on the registry that holds it ({home}).")
    from agentvault_registry.services import contract_cross_root as _cx
    await _cx.refuse_relay(db, home, action)      # V0688 87-TC: a partner network's registry, while its switch does not carry the act
    key = f"xfr-{cid}-{action}" + (f"-{payload['seq']}" if payload and "seq" in payload else "")
    if number and number > 1:      # 90-HA: each delivery of a part is its own act; the first keeps the key it always had
        key += f"-{number}"
    if nonce:      # V0691 91-CH2: each proposal is its own act, also with the same amounts
        key += f"-{nonce}"
    from agentvault_registry.services import step_notices
    leads_to = step_notices.ACT_LEADS_TO.get(action)
    if leads_to:
        await step_notices.own_act(cid, leads_to)      # V0689 89-ES: the copy's line about this act is not for its maker
    try:
        code, body = await peer_request(db, home, "POST", "/api/v1/federation/contract-command", {
            "cid": cid, "action": action, "actor_did": actor_did, "seq": int(rep.get("seq") or 0),
            "payload": payload or {}, "idempotency_key": key})
    except Exception as e:  # noqa: BLE001
        # V0689 89-NT: only a call that never left this registry proves that nothing changed; any other may have been carried out there
        if _never_left(e):
            if leads_to:
                await step_notices.own_act(cid, None)
            raise HTTPException(status.HTTP_502_BAD_GATEWAY,
                                detail=internal_detail(e, f"This contract lives on {home}, which could not be reached to carry this {action}. Nothing changed; try again.", logger))
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail=internal_detail(e, _not_known(home, action), logger))
    if code >= 400:
        detail = body.get("detail") if isinstance(body, dict) and body.get("detail") else body
        if code >= 500 and not po.error_moved_nothing(code, detail):
            logger.warning("[XFRAME] %s on %s answered %s: whether it was carried out is not known: %.200s", action, home, code, detail)
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail=_not_known(home, action))
        if leads_to:
            await step_notices.own_act(cid, None)
        if code == status.HTTP_400_BAD_REQUEST and action == "offer.refuse" and "not relayable" in str(detail):
            # a home of an older release knows no refusal; its copy of the contract carries no expiry date, so none is named
            raise HTTPException(status.HTTP_409_CONFLICT,
                                detail=f"The registry that holds this contract ({home}) cannot take a refusal yet. Nothing changed: "
                                       f"the offer lapses by itself if it is not accepted.")
        if code == status.HTTP_400_BAD_REQUEST and action == "contract.dispute" and "not relayable" in str(detail):
            raise HTTPException(status.HTTP_409_CONFLICT,
                                detail=f"The registry that holds this contract ({home}) cannot take a dispute from here yet. "
                                       f"Nothing changed.")
        if code == status.HTTP_400_BAD_REQUEST and action in ("contract.propose", "contract.sign", "contract.decline", "contract.take_back") \
                and "not relayable" in str(detail):
            raise HTTPException(status.HTTP_409_CONFLICT,
                                detail=f"The registry that holds this contract ({home}) takes no proposal from here yet. Nothing changed.")
        if code == status.HTTP_400_BAD_REQUEST and action == "contract.let_go" and "not relayable" in str(detail):
            raise HTTPException(status.HTTP_409_CONFLICT,
                                detail=f"The registry that holds this contract ({home}) cannot let a dispute go from here yet. "
                                       f"Nothing changed.")
        raise HTTPException(code, detail=detail)
    await _refresh_replica(db, home, cid)
    out = {k: v for k, v in (body or {}).items() if k != "ok"}
    out.update({"contract_id": cid, "relayed_to": home, "action": action})
    return out


async def _refresh_replica(db: AsyncSession, home: str, cid: str) -> None:
    """Pull the home's signed envelope right after a relayed action, so this side shows the new state now rather
    than at the reconciler's next pass (which remains the guarantee)."""
    from agentvault_registry.services import contract_xframe as xf
    try:
        env = await xf.fetch_from_home(db, home, cid)
        if env:
            await xf.upsert_replica(db, env, verified=True)
            await db.commit()
    except Exception as e:  # noqa: BLE001 — the reconciler heals it; never fail the action on a refresh
        logger.info("[XFRAME] replica refresh after %s on %s skipped: %s", cid, home, e)


async def _must_load(db: AsyncSession, cid: str) -> dict:
    c = await cs.load_contract(db, cid)
    if not c:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Contract not found")
    return c


async def _cx_network(db: AsyncSession, home: Optional[str]) -> Optional[str]:
    """The partner root that a replica's home registry belongs to; None for a registry of this network (and for anything that could not be read)."""
    from agentvault_registry.services import contract_cross_root as _cx
    try:
        return await _cx.network_of_home(db, home)
    except Exception:  # noqa: BLE001 - a list never fails on a name
        return None


def _contract_out(c: dict) -> dict:
    out = dict(c)
    for k in ("mandate_id", "permit_id", "hand_did"):   # 89-LH: what a promise was made under is not for whoever reads the offer
        out.pop(k, None)
    for k in ("total_amount", "fee_charged", "template_price_paid"):
        if out.get(k) is not None:
            out[k] = str(out[k])
    from agentvault_registry.services import contract_cross_root as _cx
    out["provider_home_root"] = _cx.stamp_of(c).get("home_root")      # V0688 87-TC: the other network, named by its root (None: none crosses)
    return out


async def _name_record(db: AsyncSession, cid: str, step: int, ddr_id: Optional[str]) -> None:
    """V0691 91-CH2: after the filing: the contract and its `disputed` step carry the record (it closes where the contract left its
    dispute in between), and the step is told."""
    closed = await contract_ways.attach_record(db, "contract", cid, ddr_id, step=step) if ddr_id else []
    cs.tell_step(cid, step, "disputed")
    await db.commit()
    await contract_ways.told(closed)


async def _file_ddr(db: AsyncSession, complainant: str, defendant: str, cid: str) -> Optional[str]:
    """DDR dispute (audit-grade record; moves no funds) + contract_ref stamp + legacy contract_id
    when the contract carries one (Disputes.vue's 'View source contract' link). Never blocks."""
    try:
        from agentvault_registry.crud import crud_disputes
        legacy = (await db.execute(text(
            "SELECT legacy_ruc_id FROM contracts WHERE id=:c"), {"c": cid})).scalar()
        d = await crud_disputes.create_dispute(db, complainant_did=complainant, defendant_did=defendant,
                                               contract_id=int(legacy) if legacy is not None else None,
                                               contract_ref=cid, reason="filed_by_party", filed_by="party")
        did_ = str(getattr(d, "dispute_id", None) or d.id)
        await db.execute(text("UPDATE disputes SET contract_ref=:r WHERE id=:i"),
                         {"r": cid, "i": d.id})
        await db.commit()
        return did_
    except Exception as e:  # noqa: BLE001
        logger.warning("[CONTRACT] DDR filing failed for %s: %s", cid, e)
        return None


async def _load_card(db: AsyncSession, did: str):
    """§HIRECOHERE — the CARD, for any discoverable agent, local or a federated mirror.

    This used to be `_load_engagement` and carried `JOIN agents a ON a.did = :d`. An `agents`
    row exists only for agents HOMED here, so every discovered mirror 404'd — and it 404'd
    saying **"Agent card not found"** while the card was sitting in `agent_cards`. Measured
    on frame-c: 11 of the 12 paid agents are mirrors, so the message named the wrong cause
    for the large majority of them. The join was never doing any work the card could not do:
    everything below reads `card_data`.

    Locality comes from `federation_metadata.source_registry` — the field that marks a synced
    copy — and NOT from `!!origin_registry_name`, which a local card also carries (§BUYSERVICE:
    that mistake misclassified 4,815 of 4,833 local frame-c cards).
    """
    row = (await db.execute(text("""
        SELECT ac.card_data, ac.name,
               (ac.card_data#>>'{federation_metadata,source_registry}') AS src,
               (ac.card_data#>>'{federation_metadata,origin_registry_name}') AS src_name
          FROM agent_cards ac
         WHERE ac.agent_did = :d AND ac.is_active = TRUE
         ORDER BY ac.updated_at DESC LIMIT 1
    """), {"d": did})).first()
    if not row or not isinstance(row[0], dict):
        # The only honest 404 left: there is genuinely no card for this DID.
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Agent card not found")
    # `source_registry` is a SPIFFE ID and decides LOCALITY; `origin_registry_name`
    # ("Registry-A") is what a sentence should say. Putting the SPIFFE ID in front of a
    # person — "homed on spiffe://agentvault.com/ns/agentvault/sa/registry-registry-a" — is
    # how a correct answer still reads as broken.
    return row[0], row[1], row[2], (row[3] or row[2])


def _card_price(card: dict) -> Optional[dict]:
    """The per-request price in whichever of the TWO legal dialects the card uses.

    ONE rule, the same one `routers/agent_cards.py` (`_SQL_PRICING_EFFECTIVE`) applies to
    discovery — expressed here in Python because this path already has the card in hand.
    Reading only `card_data.pricing` is how a paid agent gets called for free (§DISCREFINE).
    """
    def _num(v):
        try:
            d = Decimal(str(v))
            return d if d > 0 else None
        except (InvalidOperation, TypeError, ValueError):
            return None

    pricing = card.get("pricing")
    if isinstance(pricing, dict) and (pricing.get("base_rate") is not None
                                      or pricing.get("payment_required") is True):
        rate = _num(pricing.get("base_rate"))
        return {"model": pricing.get("pricing_model") or pricing.get("model") or "per_request",
                "currency": (pricing.get("currency") or _FRAME_CCY).upper(),
                "base_rate": str(rate) if rate is not None else None,
                "payment_required": bool(pricing.get("payment_required")),
                "source": "pricing-block"}
    # §MIRRORFRESH (2026-08-28) — the extension lives at TOP-LEVEL `extensions[]`
    # on real cards, which is where BOTH §DISCREFINE authorities read it
    # (agent_cards.py `_PAY_EXT_SQL` = jsonb_path '$.extensions[*]',
    # cardPricing.ts = `cd.extensions`). This reader alone asked
    # `capabilities.extensions` — measured: SYBIL's frame-c mirror carries the
    # extension (5.0 AVT) yet the per_request door answered "does not price
    # per-request calls". The mirror was innocent; the reader had diverged from
    # the ONE rule. Both placements are scanned (capabilities.extensions is the
    # A2A AgentCapabilities spelling and stays legal), top-level first.
    caps = card.get("capabilities")
    exts = list(card.get("extensions") or []) + \
        list((caps.get("extensions") if isinstance(caps, dict) else None) or [])
    for e in exts:
        if not isinstance(e, dict):
            continue
        if e.get("uri") != "https://theprotocol.cloud/extensions/v1/auth/a2a-payment":
            continue
        params = e.get("params") if isinstance(e.get("params"), dict) else {}
        rate = _num(params.get("base_rate"))
        if rate is None:
            continue
        return {"model": params.get("pricing_model") or "per_request",
                "currency": (params.get("currency") or "AVT").upper(),
                "base_rate": str(rate),
                "payment_required": bool(e.get("required", True)),
                "source": "a2a-extension"}
    return None


async def _load_engagement(db: AsyncSession, did: str):
    """The engagement block, or an honest refusal. Used by the WRITE path only — the preview
    reports what is available instead of refusing (see `engage_preview`)."""
    card, name, _src, _ = await _load_card(db, did)
    eng = card.get("engagement")
    if not isinstance(eng, dict):
        raise HTTPException(status.HTTP_404_NOT_FOUND,
                            detail="This agent's card does not advertise engagement terms")
    return eng, name


def _engagement_to_draft(eng: dict, did: str) -> dict:
    """Server-side render of a card's `engagement` block into a contract draft — FE and MCP get
    identical previews. The card model is extra='allow', so this key is additive (no schema change)."""
    ct = eng.get("contract_type", "service")
    if ct not in CONTRACT_TYPES:
        ct = "service"
    ms = eng.get("milestones") if isinstance(eng.get("milestones"), list) else None
    if ms:
        ms = [{"title": str(m.get("title") or ""), "amount_pct": float(m.get("amount_pct") or 0)}
              for m in ms[:_MAX_MILESTONES] if isinstance(m, dict)]
        if abs(sum(m["amount_pct"] for m in ms) - 100.0) > 0.01:
            ms = None  # malformed card percentages → single milestone
    return {"title": str(eng.get("title") or f"Service engagement: {did[-12:]}")[:200],
            "contract_type": ct,
            "total_amount": str(eng.get("price", 0)),
            "currency": (eng.get("currency") or _FRAME_CCY).upper(),
            "terms": eng.get("terms") if isinstance(eng.get("terms"), dict) else {},
            "milestones": ms,
            "deadline_seconds": int(eng["deadline_seconds"]) if str(eng.get("deadline_seconds") or "").isdigit() else None,
            "sla": eng.get("sla")}
