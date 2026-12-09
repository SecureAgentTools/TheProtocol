"""THE ORGANIZATION'S AGENT DOOR (Batch B P1, orders O1 and O2; design sessionlogs2026/DESIGN_2026-11-20_B_ORG_COMMISSIONING.md).

An organization's own agent, holding the organization's `guild.post_for_org` grant, commissions Guild work for it: it
posts, awards, names the room, verifies and cancels the organization's orders, and the organization's treasury stays the
poster (the bounty leaves the treasury, as on the developer door, routers/organizations.py). Every step is the Guild's
own (routers/guild.py `_post_order`, `_award`, `_name_order_room`, `_verify`, `_cancel`); this door adds who may act, and
how a worker on another registry is paid:

- The commissioner: an agent assigned to the organization (agents.organization_id) holding a live org grant row that
  carries `guild.post_for_org` (guild._org_grant_exists, the check the Guild makes for `guild.bid_for_org`), and the
  organization has a treasury of its own. Its limits, at the one choke point (org_treasury._procurement_cap_or_raise):
  its own entry in `procurement_limits` (else the default) per transaction, and the organization's day budget
  (`procurement_limit_day`). The events of every step name the commissioner as their actor.
- A worker on another registry is paid through the commissioning agent. At award, only an agent whose own
  cross-registry transfer may carry the payout (`teg.transfer_xreg` under IRONKEY enforce, read as the transfer reads it,
  a2a_payment._settle_permission_refusal) awards such a bid, so a firm never starts work on an order that cannot pay it.
  At verify, the escrow pays the calling agent and its own token (the one on this request) sends the cross-registry
  transfer: its spend policy, IRONKEY, the liability gate, the org ceiling and the fee all apply. A refusal returns the
  payout to escrow and the order stays submitted; an outcome nobody knows is held for an administrator (the Guild's
  rule), the event naming the stage agent and the amount. The keyless treasury never touches an agent-token rail.

Switch: ORG_AGENT_COMMISSION_ENABLED (default off). Off, every route here answers 404 and nothing else changes.

V0677 77-WF1: the post is one function, `commission_post`, which the route and an organization's workflow call (services/workflows.py,
each step of its run, with the agent that started the run as the commissioner), so a step meets every check of this door at every post.
V0677 77-H1 (DESIGN_2026-11-25_WAVE_WORKFLOW_AND_HANDS.md, part H1; services/org_door_permits.py): the door honours a narrowed permit,
as contracts_v2._hand_capability honours one. Its rights have names of their own (post, award, verify, cancel, read) and the grant is
their sum, so every holder of the grant keeps the whole door. A hand presents a permit in the X-Capability-Token header; the permit,
issued from the organization's grant by the organization's agent (POST /{org_id}/permits), names one organization, named orders or one
run, and a count and an amount per day. Under it the hand acts on the organization's orders with the permit's rights only, for the
permit's issuer, the commissioner of record whose limits bind it (its procurement limit per order and its own day budget,
`procurement_limits_day`, beside the organization's). A hand never awards its own bid or verifies its own delivery, gives no work to an
agent of its issuer's developer or to another hand (services/org_door_permits.door_worker_refusal; and no hand bids on, or wins, the
organization's orders: hand_work_gate at the Guild's bid and award), never accepts and pays (the verifier hand is the design's part H5:
a permit's `verify` only rejects into a dispute) and never asks for an approval (its post's compliance hold may not ask); naming a room,
a ruling's payout and a held payout read no permit. The door reads one where ORG_DOOR_PERMITS_ENABLED and AGENT_DELEGATION_MODE=enforce
(permits_served); the read routes and the issue route are then served and documented, and answer 404 everywhere else.
V0678 78-CF (the join of WF1 and H1): a run's steps post under the authority that started the run. A hand that starts an
organization's run under its permit (the run's first advance, X-Capability-Token) leaves the permit's id on the run
(agent_workflows.commissioner_permit_id, never the token), and every step's post reads that permit again by id
(services/org_door_permits.resolve_id): `post` for this run, its limit per order and its count and amount per day at the one
choke point, its issuer the commissioner of record. A permit revoked, expired or no longer the issuer's to give refuses the post
with the door's sentence, and the step parks. A run a full commissioner started posts as before.
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, List, Literal, Optional

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Path, Request
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field
import httpx
from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry import models
from agentvault_registry.database import get_db
from agentvault_registry.routers.organizations import OrgWorkAwardIn, OrgWorkOrderCreate, OrgWorkVerifyIn
from agentvault_registry.security import get_current_agent, require_agent_permission, verify_agent_token
from agentvault_registry import agent_delegation as _capmod
from agentvault_registry.services import org_door_permits as odp

logger = logging.getLogger(__name__)

from agentvault_registry.services.org_audit import audited, result_id   # the organization's audit trail at this door too (T6)

router = APIRouter(prefix="/api/v1/org-orders", tags=["Organizations"])

COMMISSION_PERMISSION = "guild.post_for_org"


def commission_enabled() -> bool:
    return os.getenv("ORG_AGENT_COMMISSION_ENABLED", "false").strip().lower() in ("1", "true", "yes", "on")


def permits_served() -> bool:
    """V0677 77-H1: does this door honour a narrowed permit here? The door's own switch, ORG_DOOR_PERMITS_ENABLED and
    AGENT_DELEGATION_MODE=enforce (services/org_door_permits.served). Where false, a permit presented at the door is not read, the
    permit routes answer 404 and stay out of the schema; the public registry-config states it (org_door_permits_enabled)."""
    return commission_enabled() and odp.served()


class _PermitsFirstRoute(APIRoute):
    """Asks the switches before FastAPI reads a credential, the path or the body: where permits are not served, every request to a
    permit route gets the door's 404."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def permits_first(request: Request):
            if not permits_served():
                raise HTTPException(status_code=404, detail="Not Found")
            return await handler(request)
        return permits_first


# the door's permit routes: the read through the door and the permit's issue (main.py mounts it, documented only where served)
permits_router = APIRouter(prefix="/api/v1/org-orders", tags=["Organizations"], route_class=_PermitsFirstRoute)


class OrgAgentOrderCreate(OrgWorkOrderCreate):
    """The developer door's order, and the room it shows in (asked of the commissioning agent)."""
    room_id: Optional[str] = Field(
        None, max_length=36,
        description="A room the commissioning agent takes part in and may post in (an organization's room): the order "
                    "shows there as one card that follows its lifecycle.")


class OrgOrderRoomIn(BaseModel):
    room_id: str = Field(..., min_length=1, max_length=36,
                         description="A room the commissioning agent takes part in and may post in.")


class OrgHeldPayoutIn(BaseModel):
    ending: str = Field(..., pattern="^(replay|return)$", description=(
        "replay: send the held payout again under its own key (a transfer that went through answers again and moves nothing "
        "twice), then the order is settled; return: give the held units back to the organization's treasury, and the "
        "order is closed unpaid (the escrow paid them out already, so nothing is refunded twice)"))


class OrgOrderCancelIn(BaseModel):
    reason: Optional[str] = Field(None, max_length=500, description="Why the order is cancelled (kept in its events)")


class DoorPermitIn(BaseModel):
    """V0677 77-H1: a permit for the organization's door, handed by the organization's agent to one of its hands."""
    holder_agent_did: str = Field(..., min_length=8, max_length=120,
                                  description="The hand: an agent of your own developer, which presents the permit.")
    rights: List[Literal["post", "award", "verify", "cancel", "read"]] = Field(
        ..., min_length=1, max_length=5, description="The door's rights the hand may use (a read is never counted).")
    orders: Optional[List[str]] = Field(None, min_length=1, max_length=odp.MAX_ORDERS,
                                        description="Only these orders of the organization (a permit naming orders posts none).")
    run: Optional[str] = Field(None, min_length=1, max_length=64,
                               description="Only the orders of this workflow run (its steps are posted by the run itself).")
    day_count: Optional[int] = Field(None, ge=1, le=odp.MAX_DAY_COUNT,
                                     description="At most this many door acts (post, award, verify, cancel) in any 24 hours.")
    day_amount: Optional[Decimal] = Field(None, gt=0, description="At most this much in bounties posted in any 24 hours, never "
                                                                  "above your own budget per day or the organization's.")
    max_per_order: Optional[Decimal] = Field(None, gt=0, description="At most this bounty per order, never above your own limit.")
    ttl_seconds: int = Field(_capmod.DEFAULT_TTL_SECONDS, ge=60, le=_capmod.MAX_TTL_SECONDS,
                             description="How long the permit lives (at most a day, as every permit).")


@dataclass(frozen=True)
class DoorCaller:
    """Who acts at the door: the poster (the organization's treasury), the commissioner of record (the agent itself, or the issuer
    of the permit it acts under: whose grant and limits bind the act) and that permit (V0677 77-H1), or None."""
    treasury: Any
    commissioner_did: str
    permit: Optional[odp.DoorPermit] = None


def _presented_permit(request: Any) -> Optional[str]:
    """V0677 77-H1: the permit a caller presents on this request, the X-Capability-Token header as contracts_v2._hand_capability
    reads it (an `att_` token), or None. Read from the request, so the routes' documented parameters do not change."""
    headers = getattr(request, "headers", None)
    tok = headers.get("X-Capability-Token") if headers is not None else None
    return tok if isinstance(tok, str) and tok.startswith("att_") else None


async def _door_caller_or_raise(db: AsyncSession, org_id: str, agent: models.Agent, *, require_switch: bool = True,
                                require_grant: bool = True, right: Optional[str] = None, permit: Optional[str] = None,
                                order_id: Optional[str] = None, run_id: Optional[str] = None,
                                permit_id: Optional[int] = None) -> DoorCaller:
    """`_commissioner_or_raise`'s whole answer. With a `right` of the door and a `permit` presented, where the door reads permits
    (services/org_door_permits.mode enforce) the caller acts under the permit alone, its own grant or none: a permit that does not
    resolve, or does not carry the right for this order, is refused (403), never answered from the caller's own authority. Where
    permits are not read (off; shadow resolves and logs) and without a permit, the caller acts as itself, exactly as before.
    `permit_id` (78-CF): the permit a run was started under, which the server holds by id and reads again at each of its posts, as a
    presented one is read (the token wins where a request presents one)."""
    if require_switch and not commission_enabled():
        raise HTTPException(status_code=404, detail="Not Found")
    if right is not None and (permit or permit_id is not None):
        pmode = odp.mode()
        if pmode == "enforce":
            return await _permit_caller_or_raise(db, org_id, agent, right=right, token=permit, order_id=order_id, run_id=run_id,
                                                 token_id=None if permit else permit_id)
        if pmode == "shadow" and permit:
            await _shadow_permit(db, org_id, agent, right=right, token=permit, order_id=order_id)
    if str(getattr(agent, "organization_id", None) or "") != str(org_id):
        raise HTTPException(status_code=403, detail="only the organization's own agents commission for it")
    from agentvault_registry.routers import guild as _guild
    if require_grant and not await _guild._org_grant_exists(db, agent.did, org_id, COMMISSION_PERMISSION):
        raise HTTPException(status_code=403,
                            detail=f"commissioning for this organization needs its {COMMISSION_PERMISSION} grant")
    from agentvault_registry.routers.organizations import _org_poster_or_raise
    return DoorCaller(treasury=await _org_poster_or_raise(db, org_id), commissioner_did=agent.did)


async def _permit_caller_or_raise(db: AsyncSession, org_id: str, agent: models.Agent, *, right: str, token: Optional[str],
                                  order_id: Optional[str], run_id: Optional[str], token_id: Optional[int] = None) -> DoorCaller:
    """V0677 77-H1: the caller under its permit, read now (org_door_permits.resolve: the issuer still the organization's agent with
    its grant and its consent), with the right asked for this order or run. An act other than a post or a read is counted here, under
    the permit's lock, and recorded in the act's own transaction; a post is counted after its replay check, at the one choke point
    (services/org_treasury._procurement_cap_or_raise)."""
    try:
        p = await (odp.resolve(db, token, agent.did, org_id) if token else odp.resolve_id(db, int(token_id), agent.did, org_id))
        order_run = await odp.order_run(db, order_id) if (p.run is not None and order_id) else None
        why = odp.right_refusal(p, right, order_id=order_id, run_id=run_id, order_run=order_run)
        if why:
            raise odp.PermitRefusal(403, why)
    except odp.PermitRefusal as e:
        raise HTTPException(status_code=e.status_code, detail=e.sentence)
    from agentvault_registry.routers.organizations import _org_poster_or_raise
    treasury = await _org_poster_or_raise(db, org_id)
    if right in odp.COUNTED_RIGHTS and right != "post":
        try:
            await odp.day_check(db, p)
        except odp.PermitRefusal as e:
            raise HTTPException(status_code=e.status_code, detail=e.sentence)
        await odp.record_use(db, p, right, order_id=order_id)
    return DoorCaller(treasury=treasury, commissioner_did=p.issuer_did, permit=p)


async def _shadow_permit(db: AsyncSession, org_id: str, agent: models.Agent, *, right: str, token: str,
                         order_id: Optional[str]) -> None:
    """Under AGENT_DELEGATION_MODE=shadow: what the permit would let the caller do, logged; it never decides anything."""
    try:
        p = await odp.resolve(db, token, agent.did, org_id)
        order_run = await odp.order_run(db, order_id) if (p.run is not None and order_id) else None
        why = odp.right_refusal(p, right, order_id=order_id, order_run=order_run)
        logger.info("[ORG-DOOR-PERMIT shadow] %s would %s under permit %s for %s: %s", agent.did, right, p.id, p.issuer_did,
                    why or "allowed")
    except Exception as exc:  # noqa: BLE001 - shadow observes, never refuses
        logger.info("[ORG-DOOR-PERMIT shadow] %s presented a permit at %s's door for %s: %s", agent.did, org_id, right,
                    getattr(exc, "sentence", type(exc).__name__))


async def _commissioner_or_raise(db: AsyncSession, org_id: str, agent: models.Agent, *, require_switch: bool = True,
                                 require_grant: bool = True, right: Optional[str] = None, permit: Optional[str] = None,
                                 order_id: Optional[str] = None, run_id: Optional[str] = None) -> models.Agent:
    """The organization's treasury (the poster) once `agent` may commission for the organization. 404 while the switch
    is off; 403 for an agent that is not the organization's or holds no grant; 409 for an organization without a
    treasury of its own (the developer door's rule). The doors that only END what exists (a ruling's payout, a held
    payout) stay open with the switch off (`require_switch=False`), and a held payout's agent gives the units back
    whatever became of its grant (`require_grant=False`).

    V0677 77-H1: `right` (one of the door's five) and `permit` (the token the route read from its header) let a hand act under a
    narrowed permit (_door_caller_or_raise, which also says who the commissioner of record is); the defaults keep every caller of
    before exactly as it was."""
    return (await _door_caller_or_raise(db, org_id, agent, require_switch=require_switch, require_grant=require_grant, right=right,
                                        permit=permit, order_id=order_id, run_id=run_id)).treasury


def _under_permit(door: DoorCaller) -> dict:
    """The choke point's keyword for a post under a permit (its own limits); nothing for a post without one, as before."""
    return {"permit": door.permit} if door.permit is not None else {}


async def _record_permit_post(db: AsyncSession, door: DoorCaller, amount: Decimal, *, order_id: Optional[str] = None) -> Optional[str]:
    """Under a permit, the order's id is named before the post so its use names it, in the post's own transaction (counted with the
    post's commit; a refused post leaves none). Without a permit: `order_id` as given (a workflow's step names the id before the post,
    78-CF), else None and the Guild names the order as before."""
    if door.permit is None:
        return order_id
    from agentvault_registry.routers import guild as _guild
    oid = order_id or _guild.new_order_id()
    await odp.record_use(db, door.permit, "post", order_id=oid, amount=amount)
    return oid


def _name_the_permit(res: Any, door: DoorCaller, agent: models.Agent) -> Any:
    """An answer given under a permit names who acted and for whom; without one, the answer of before."""
    if door.permit is not None and isinstance(res, dict):
        res["commissioned_by"] = door.commissioner_did
        res["acted_by"] = agent.did
        res["permit_id"] = door.permit.id
    return res


def _permit_extra(kw: dict, out: Any) -> dict:
    """The organization event's fields for an act under a permit (ids only), from the route's answer; none without one."""
    if isinstance(out, dict) and out.get("permit_id") is not None:
        return {"permit_id": out["permit_id"], "commissioned_by": out.get("commissioned_by")}
    return {}


def _posted_extra(kw: dict, out: Any) -> dict:
    return {**result_id("order_id")(kw, out), **_permit_extra(kw, out)}


def _door_block(door: DoorCaller, agent: models.Agent) -> dict:
    return {"commissioner": door.commissioner_did, "acted_by": agent.did, "permit_id": door.permit.id if door.permit else None}


async def _order_or_404(db: AsyncSession, oid: str, treasury_did: str) -> dict:
    from agentvault_registry.routers.organizations import _org_order_or_404
    return await _org_order_or_404(db, oid, treasury_did)


async def _audit_row(db: AsyncSession, action: str, agent: models.Agent, org_id: str, details: dict) -> None:
    """The organization's admin audit row, the developer door's, with the agent as its actor. Best-effort."""
    try:
        from agentvault_registry.services.admin_audit import log_admin_action
        await log_admin_action(db, action=action, actor_id=agent.did, target_type="organization",
                               target_id=str(org_id), outcome="success", details={**details, "door": "agent"})
    except Exception:  # noqa: BLE001
        logger.warning("[ORGCOMMISSION] %s audit row failed org=%s", action, org_id, exc_info=True)


async def commission_post(db: AsyncSession, org_id: str, agent: models.Agent, payload: OrgAgentOrderCreate,
                          idempotency_key: Optional[str], *, order_id: Optional[str] = None,
                          audit_extra: Optional[dict] = None, kept_order: bool = False, permit: Optional[str] = None,
                          permit_id: Optional[int] = None, run_id: Optional[str] = None) -> dict:
    """The door's post, everything after the HTTP-only parts (V0677 77-WF1, DESIGN_2026-11-25_WAVE_WORKFLOW_AND_HANDS.md part WF1).

    The route below and an organization's workflow (services/workflows.py, every step of its run) post through this one function, so
    every post meets the same checks in the same order: who may commission (the switch, the organization's own agent, its
    guild.post_for_org grant or a permit it acts under, a treasury of its own), the Idempotency-Key, the bounty, the replay, the limits
    (the commissioner of record's own per order, the organization's budget per day, and under a permit the permit's own), the
    treasury's balance, then the Guild's post with the treasury as the poster. A refusal is raised as an HTTPException naming why. One
    raised before the Guild's escrow moved nothing; one the escrow's answer raised (the Guild's 402, or the ledger gate's 503) may
    follow a deposit that went through (the TEG commits the move and can still answer 400), so a caller that posts again posts the same
    order id, whose escrow key answers that deposit.

    `order_id`, `audit_extra`, `kept_order`, `permit_id` and `run_id` are for the server's own callers, never a request's: a workflow
    links its step to the id the order will get before the order exists (the Guild's rule, routers/guild._post_order), and names its run
    and step in the audit row. `kept_order`: `order_id` is one an earlier try kept because its deposit may have moved, so the treasury's
    balance is not read in front of the escrow (the review of 77-WF1: a balance the moved deposit lowered refused the retry and stranded
    the deposit, D6-497's class). The escrow's own key answers a deposit that went through, and the TEG refuses one the treasury cannot
    cover. `permit`: the token a request presents (77-H1). `permit_id` and `run_id` (78-CF): the permit a run was started under, read
    again by id at this post, for this run."""
    door = await _door_caller_or_raise(db, org_id, agent, right="post", permit=permit, permit_id=permit_id, run_id=run_id)
    treasury = door.treasury
    from agentvault_registry.routers.organizations import _require_idem
    idem = _require_idem(idempotency_key)
    try:
        amt = Decimal(str(payload.bounty))
    except (InvalidOperation, ValueError):
        raise HTTPException(status_code=422, detail=f"invalid bounty: {payload.bounty!r}")
    if amt <= 0:
        raise HTTPException(status_code=422, detail="bounty must be > 0")
    # under a permit, the order is never meant for an agent of the issuer's developer or another hand (the award's own rule, at the post:
    # session-tester's and session-lead's review of 77-H1)
    if door.permit is not None and payload.intended_worker_did:
        why = await odp.door_worker_refusal(db, door.permit, payload.intended_worker_did)
        if why:
            raise HTTPException(status_code=403, detail=why)

    from agentvault_registry.services.idempotency.cache import agent_caller, idempotency_lookup, idempotency_store
    body_dict = payload.model_dump(exclude_none=True)
    me = agent_caller(agent.did)
    cached, idem_err = await idempotency_lookup(f"org_agent_order:{org_id}", idem, body_dict, principal=me)
    if idem_err:
        raise HTTPException(status_code=422, detail=idem_err)
    if cached is not None:
        return cached
    from agentvault_registry.services import work_types as _work_types
    if payload.test is not None:
        # V0677 77-A10: the commissioning agent names the test for the organization (the payer is the treasury, which the test binds):
        # refused while agreed tests are off, and its attestor no relation of this agent (nor, at the post, of the treasury)
        await _work_types.member_may_name(db, payload.test, agent_did=agent.did)
    # the limits after the replay check; the day check's lock is released by _post_order's commit, in this transaction
    from agentvault_registry.services.org_treasury import ProcurementCapExceeded, _procurement_cap_or_raise
    try:
        await _procurement_cap_or_raise(db, org_id, None, amt, agent_did=door.commissioner_did, commissioning_poster=treasury.did,
                                        **_under_permit(door))
    except ProcurementCapExceeded as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    from agentvault_registry.services.exchange_service import mover
    bal = await mover.agent_balance(treasury.did)
    if bal < amt and not kept_order:
        raise HTTPException(status_code=409, detail=f"insufficient treasury balance: has {bal}, needs {amt}")

    from agentvault_registry.routers import guild as _guild
    order_body = _guild.OrderPostIn(
        title=payload.title, spec=payload.spec, bounty=float(amt), currency=payload.currency,
        required_skills=payload.required_skills, min_reputation=payload.min_reputation,
        deadline_seconds=payload.deadline_seconds, stake_required=payload.stake_required,
        intended_worker_did=payload.intended_worker_did, room_id=payload.room_id,
    )
    oid = await _record_permit_post(db, door, amt, order_id=order_id)
    res = await _guild._post_order(order_body, treasury, db, room_principal=agent, actor_did=agent.did,
                                   **({"order_id": oid} if oid else {}), **_work_types.post_kwargs(payload.test))   # 77-H1 + 77-A10
    res["org_id"] = org_id
    res["poster_did"] = treasury.did
    res["commissioned_by"] = door.commissioner_did
    _name_the_permit(res, door, agent)
    await idempotency_store(f"org_agent_order:{org_id}", idem, body_dict, res, principal=me)
    await _audit_row(db, "org.work_order_posted", agent, org_id,
                     {"order_id": res.get("order_id"), "bounty": str(amt), "title": payload.title[:120],
                      **_permit_extra({}, res), **(audit_extra or {})})
    return res


@router.post("/{org_id}", summary="Commission Guild work for your organization (its agent)")
@audited("OrganizationWorkOrderPosted", extra=_posted_extra)
async def post_org_order(
    payload: OrgAgentOrderCreate,
    org_id: str = Path(...),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    request: Request = None,
    agent: models.Agent = Depends(get_current_agent),
    db: AsyncSession = Depends(get_db),
):
    """
    Post an open Guild order for your organization, as one of its agents holding its `guild.post_for_org` grant. The
    poster is the organization's treasury and the bounty leaves it; the order's events name you as the commissioner.
    Your limits apply: your own procurement limit (else the organization's default) per order, and the organization's
    budget per day. `room_id` names a room you take part in. An `Idempotency-Key` header is required: a replay answers
    the same order, never a second one.

    \f
    V0677 77-H1: a hand posts under a permit carrying `post` (X-Capability-Token): the permit's issuer is the commissioner of record
    (its limits, its day budget), the hand the actor, and the permit's own limit per order, count and amount per day apply.
    """
    return await commission_post(db, org_id, agent, payload, idempotency_key, permit=_presented_permit(request))


@router.post("/{org_id}/{oid}/award", summary="Award a bid on your organization's order (its agent)")
@audited("OrganizationWorkOrderAwarded", extra=_permit_extra)
async def award_org_order(
    body: OrgWorkAwardIn,
    org_id: str = Path(...),
    oid: str = Path(...),
    request: Request = None,
    agent: models.Agent = Depends(get_current_agent),
    agent_info: dict = Depends(verify_agent_token),
    db: AsyncSession = Depends(get_db),
):
    """
    Award a bid on one of your organization's orders. A bid from a worker on another registry is awarded only when your
    own cross-registry transfer may carry its payout (the `teg.transfer_xreg` permission where agent permissions are
    enforced), since that worker is paid through you at verify.

    \f
    V0677 77-H1: a hand awards under a permit carrying `award`, never its own bid, nor one of an agent of its issuer's developer or of
    another hand (org_door_permits.door_worker_refusal); a remote bid is awarded only when the permit's issuer, who verifies such an
    order itself, may send its payout.
    """
    door = await _door_caller_or_raise(db, org_id, agent, right="award", permit=_presented_permit(request), order_id=oid)
    treasury = door.treasury
    await _order_or_404(db, oid, treasury.did)
    bid = (await db.execute(text(
        "SELECT bidder_did, home_registry_url, payee_did_hint, on_behalf_of_org_id FROM guild_bids WHERE id = :b AND order_id = :o"
    ), {"b": body.bid_id, "o": oid})).mappings().first()
    if door.permit is not None and bid and str(bid["bidder_did"] or "").lower() == str(agent.did).lower():
        raise HTTPException(status_code=403, detail=(
            "a permit's holder does not award its own bid: the organization's agent decides on it, never the hand that would work"))
    if door.permit is not None and bid:
        why = await odp.door_worker_refusal(db, door.permit, bid["bidder_did"], payee_did=bid["payee_did_hint"],
                                            payee_org_id=bid.get("on_behalf_of_org_id"))
        if why:
            raise HTTPException(status_code=403, detail=why)
    if bid and bid["home_registry_url"]:
        from agentvault_registry.routers.a2a_payment import _settle_permission_refusal
        if door.permit is None:
            act = (agent_info or {}).get("act") if isinstance(agent_info, dict) else None
            act_principal = act.get("sub") if isinstance(act, dict) else None
            why = await _settle_permission_refusal(db, agent.did, bid["payee_did_hint"] or bid["bidder_did"], act_principal)
            payer = "the awarding agent's"
        else:   # a hand never stages a payout: the permit's issuer verifies, and pays, such an order itself
            why = await _settle_permission_refusal(db, door.commissioner_did, bid["payee_did_hint"] or bid["bidder_did"], None)
            payer = "the commissioning agent's (the permit's issuer's)"
        if why:
            raise HTTPException(status_code=409, detail=(
                f"this bid's worker is on another registry and is paid through {payer} own cross-registry "
                f"transfer, which this agent may not send: {why}"))
    from agentvault_registry.routers import guild as _guild
    return _name_the_permit(await _guild._award(oid, _guild.AwardIn(bid_id=body.bid_id), treasury, db, actor_did=agent.did),
                            door, agent)


@router.post("/{org_id}/{oid}/room", summary="Name the room your organization's order shows in (its agent)")
@audited("OrganizationWorkOrderRoomNamed")
async def name_org_order_room(
    body: OrgOrderRoomIn,
    org_id: str = Path(...),
    oid: str = Path(...),
    agent: models.Agent = Depends(get_current_agent),
    db: AsyncSession = Depends(get_db),
):
    """
    Name the room one of your organization's orders shows in, for an order posted without one: a room you take part in
    and may post in. One room per order; the Guild's rules for naming a room apply.
    """
    treasury = await _commissioner_or_raise(db, org_id, agent)
    await _order_or_404(db, oid, treasury.did)
    from agentvault_registry.routers import guild as _guild
    return await _guild._name_order_room(oid, _guild.OrderRoomIn(room_id=body.room_id), treasury, db, room_principal=agent)


@router.post("/{org_id}/{oid}/verify", summary="Accept and pay, or reject into a dispute, your organization's order (its agent)")
@audited("OrganizationWorkOrderVerified", extra=_permit_extra)
async def verify_org_order(
    body: OrgWorkVerifyIn,
    request: Request,
    org_id: str = Path(...),
    oid: str = Path(...),
    agent: models.Agent = Depends(get_current_agent),
    db: AsyncSession = Depends(get_db),
):
    """
    Accept the delivered work and pay it, or reject it into a dispute. A local worker is paid from escrow. A worker on
    another registry is paid through you: the escrow pays you the payout and your own cross-registry transfer sends it
    on, so your spend policy and permissions apply; if your transfer is refused the payout goes back to escrow and the
    order stays submitted.

    \f
    V0677 77-H1: under a permit carrying `verify` a hand only rejects into a dispute (nothing moves): it never accepts and pays, which
    is the verifier hand's (the design's part H5: it waits for the checker's signed verdicts and its own switch; a remote worker's
    payout would besides stage through the hand's own wallet and token). Never its own delivery, nor one of an agent of its issuer's
    developer or of another hand (org_door_permits.door_worker_refusal).
    """
    door = await _door_caller_or_raise(db, org_id, agent, right="verify", permit=_presented_permit(request), order_id=oid)
    treasury = door.treasury
    o = await _order_or_404(db, oid, treasury.did)
    if door.permit is not None:
        if str(o.get("worker_did") or "").lower() == str(agent.did).lower():
            raise HTTPException(status_code=403, detail=(
                "a permit's holder does not verify its own delivery: the organization's agent verifies it"))
        why = await odp.door_worker_refusal(db, door.permit, o.get("worker_did"), payee_did=o.get("payee_did"),
                                            payee_org_id=o.get("payee_org_id"))
        if why:
            raise HTTPException(status_code=403, detail=why)
        if body.accept:
            raise HTTPException(status_code=403, detail=odp.NO_ACCEPT_SENTENCE)
    from agentvault_registry.routers import guild as _guild
    res = await _guild._verify(
        oid, _guild.VerifyIn(accept=body.accept, stars=body.stars, feedback=body.feedback), request, treasury, db,
        stage_agent=agent, actor_did=agent.did,
    )
    if body.accept and res.get("status") == "settled":
        from agentvault_registry.services.org_room_events import post_org_receipt
        await post_org_receipt(db, org_id, kind="work.commissioned", amount=str(res.get("payout")),
                               currency=o.get("currency"), ref=f"orgwork-{oid}", memo=(o.get("title") or "")[:120],
                               counterparty=o.get("worker_did"))
        await _audit_row(db, "org.work_order_settled", agent, org_id,
                         {"order_id": oid, "payout": str(res.get("payout")), "worker_did": o.get("worker_did"),
                          **({"permit_id": door.permit.id, "commissioned_by": door.commissioner_did} if door.permit else {})})
    return _name_the_permit(res, door, agent)


@router.post("/{org_id}/{oid}/cancel", summary="Cancel your organization's open order (its agent)")
@audited("OrganizationWorkOrderCancelled", extra=_permit_extra)
async def cancel_org_order(
    org_id: str = Path(...),
    oid: str = Path(...),
    request: Request = None,
    agent: models.Agent = Depends(get_current_agent),
    db: AsyncSession = Depends(get_db),
    body: Optional[OrgOrderCancelIn] = Body(None),
):
    """
    Cancel one of your organization's open orders: the bounty goes back to the organization's treasury and every
    bidder's collateral is returned. An optional `reason` is kept in the order's events.

    \f
    V0677 77-H1: a hand cancels under a permit carrying `cancel`.
    """
    door = await _door_caller_or_raise(db, org_id, agent, right="cancel", permit=_presented_permit(request), order_id=oid)
    treasury = door.treasury
    await _order_or_404(db, oid, treasury.did)
    from agentvault_registry.routers import guild as _guild
    cancel_body = _guild.GuildCancelBody(reason=body.reason) if body is not None else None
    return _name_the_permit(await _guild._cancel(oid, treasury, db, cancel_body, actor_did=agent.did), door, agent)


@router.post("/{org_id}/{oid}/dispute-payout",
             summary="Pay out your organization's order after a dispute ruling, a worker on another registry through you (its agent)")
@audited("OrganizationWorkOrderPayoutDisputed")
async def dispute_payout_org_order(
    request: Request,
    org_id: str = Path(...),
    oid: str = Path(...),
    agent: models.Agent = Depends(get_current_agent),
    db: AsyncSession = Depends(get_db),
):
    """
    After a dispute ruling splits one of your organization's orders whose worker is on another registry, pay it out: the
    worker's share goes through you (the escrow pays you, your own cross-registry transfer pays the worker), the
    organization's share returns to its treasury. The organization's treasury cannot send a cross-registry transfer, so
    without this door such a ruling could not be paid. Open with the switch off: it ends what already exists.
    """
    treasury = await _commissioner_or_raise(db, org_id, agent, require_switch=False)
    await _order_or_404(db, oid, treasury.did)
    from agentvault_registry.routers import guild as _guild
    return await _guild._dispute_payout(oid, request, treasury, db, stage_agent=agent, actor_did=agent.did)


HELD_STATUSES = ("settling", "disputed", "resolving")


@router.post("/{org_id}/{oid}/held-payout",
             summary="End a payout of your organization's order held with you: replay it, or return it (its agent)")
@audited("OrganizationWorkOrderHeldPayoutEnded", extra=lambda kw, out: {"ending": getattr(kw.get("body"), "ending", None)})
async def end_held_payout(
    body: OrgHeldPayoutIn,
    request: Request,
    org_id: str = Path(...),
    oid: str = Path(...),
    agent: models.Agent = Depends(get_current_agent),
    db: AsyncSession = Depends(get_db),
):
    """
    A payout to a worker on another registry whose outcome was not known is held with the agent it was staged through (you),
    and the order waits for an administrator. End it, on the organization administrator's word, in one of two ways:
    `replay` sends it again under its own key (if the first transfer went through, the answer is that transfer's and
    nothing moves twice), and the order is settled; `return` gives the held units back to the organization's treasury,
    and the order is closed unpaid: the treasury gets the whole bounty back (the held units from you, the rest from the
    escrow, which never paid it out), nothing twice. The first ending chosen is the order's: a retry of it is safe, the
    other one is refused. Open with the switch off, and to the agent the payout is held with whatever became of its grant:
    it ends what already exists.
    """
    treasury = await _commissioner_or_raise(db, org_id, agent, require_switch=False, require_grant=False)
    await _order_or_404(db, oid, treasury.did)
    from agentvault_registry.routers import guild as _guild
    # the order's row, locked while an ending is chosen: a second request waits, then reads the ending already chosen
    o = (await db.execute(text("SELECT * FROM guild_work_orders WHERE id = :o FOR UPDATE"), {"o": oid})).mappings().first()
    if o is None:
        raise HTTPException(status_code=404, detail="No such work order for this organization")
    o = dict(o)
    if o["status"] not in HELD_STATUSES:
        raise HTTPException(status_code=409, detail=f"Order is {o['status']}: no payout of it is held")
    held = (await db.execute(text(
        "SELECT seq, payload FROM guild_order_events WHERE order_id = :o AND event_type = 'xf_stage_retained' "
        "ORDER BY seq DESC LIMIT 1"), {"o": oid})).first()
    payload = (held[1] if isinstance(held[1], dict) else json.loads(held[1] or "{}")) if held else {}
    if not held or str(payload.get("stage_agent") or "").lower() != agent.did.lower():
        raise HTTPException(status_code=409, detail="no payout of this order is held with this agent")
    later = (await db.execute(text(
        "SELECT event_type, payload FROM guild_order_events WHERE order_id = :o AND seq > :s "
        "AND event_type IN ('held_payout_ending', 'settled', 'stage_returned') ORDER BY seq"),
        {"o": oid, "s": int(held[0])})).all()
    if any(r[0] in ("settled", "stage_returned") for r in later):
        raise HTTPException(status_code=409, detail="this held payout has already ended")
    chosen = next(((r[1] if isinstance(r[1], dict) else json.loads(r[1] or "{}")).get("ending")
                   for r in later if r[0] == "held_payout_ending"), None)
    if chosen is not None and chosen != body.ending:
        raise HTTPException(status_code=409, detail=f"this held payout is being ended by {chosen}: only that ending may follow")
    amount = Decimal(str(payload.get("amount") or "0"))
    if amount <= 0:
        raise HTTPException(status_code=409, detail="the held payout names no amount")
    leg = str(payload.get("leg") or "settle")
    if chosen is None:
        await _guild._audit(db, oid, await _guild._next_seq(db, oid), "held_payout_ending", agent.did,
                            {"ending": body.ending, "amount": str(amount), "leg": leg})
    await db.commit()                     # the ending is the order's from here: the other one is refused

    payee = o.get("payee_did") or o["worker_did"]
    if body.ending == "replay":
        key = f"guild-{oid}-xfdispute" if leg == "dispute_payout" else f"guild-{oid}-xfsettle"
        xf_ok, xf_err = False, ""
        try:
            async with httpx.AsyncClient(timeout=30.0) as xc:
                from agentvault_registry.services import regulated_transfers as _rt   # V0680 79-RB: a settlement of the award's commitment
                _raw, _marked = _rt.settlement_request({"receiver_did": payee, "amount": str(amount)}, key)
                xr = await xc.post("http://localhost:8000/api/v1/teg/cross-registry-transfer", content=_raw,
                                   headers={"Authorization": request.headers.get("Authorization", ""), **_marked})
                xf_ok, xf_err = _guild._xf_answer(xr)
        except Exception as e:  # noqa: BLE001
            xf_err = str(e)
        if not xf_ok:
            raise HTTPException(status_code=502, detail=(
                f"the held payout was not sent ({xf_err[:200]}): it stays held with you; replay it again, or ask the "
                "administrator"))
        from agentvault_registry.services.payout_ties import record_order_payout
        await record_order_payout(db, oid, xr)   # V0677 77-S1: the transfer that paid the worker, committed with the settle
    else:
        from agentvault_registry.services.org_treasury import remit_agent_to_org
        try:
            await remit_agent_to_org(db, org_id=org_id, agent_did=agent.did, amount=amount,
                                     idempotency_key=f"guild-{oid}-held-return")
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=f"the held units did not go back: {exc}")
    if body.ending == "return":
        # the rest of the bounty never left the escrow (a settle's fee; a ruling's share for the organization and any
        # rest): the treasury gets it too, so a payout returned costs the organization nothing (no second refund: the
        # held units came back from the agent, these from the escrow)
        rest = Decimal(str(o["bounty"])) - amount
        if rest > 0:
            await _guild.guild_escrow.escrow_payout(db, o["poster_did"], rest, oid, "held_return_rest")
    elif leg == "dispute_payout":
        # the ruling's share for the organization is still in escrow (the dispute payout stops before it on a held leg)
        poster_amt = Decimal(str(o.get("resolved_poster_amt") or 0))
        if poster_amt > 0:
            await _guild.guild_escrow.escrow_payout(db, o["poster_did"], poster_amt, oid, "split_poster")
    final = "settled" if body.ending == "replay" else "cancelled"
    # a settle's fee is what the payout left of the bounty (as the verify's success writes it)
    fee = (Decimal(str(o["bounty"])) - amount) if (body.ending == "replay" and leg == "settle") else None
    moved = await db.execute(text(
        "UPDATE guild_work_orders SET status = :st, settled_at = now(), fee_charged = COALESCE(:fee, fee_charged) "
        "WHERE id = :o AND status IN :held"
    ).bindparams(bindparam("held", expanding=True)), {"st": final, "fee": fee, "o": oid, "held": list(HELD_STATUSES)})
    if getattr(moved, "rowcount", 0):
        await _guild._resolve_worker_stake(db, oid, o["worker_did"], o["worker_did"], "release")
        await _guild._audit(db, oid, await _guild._next_seq(db, oid),
                            "settled" if body.ending == "replay" else "stage_returned", agent.did,
                            {"via": "held_payout", "ending": body.ending, "amount": str(amount),
                             **({"payee": payee} if body.ending == "replay" else {"to": treasury.did})})
    await db.commit()
    await _audit_row(db, "org.work_order_held_payout_ended", agent, org_id,
                     {"order_id": oid, "ending": body.ending, "amount": str(amount)})
    return {"ok": True, "order_id": oid, "status": final, "ending": body.ending, "amount": float(amount)}


# ── V0677 77-H1: the door's permit routes (served, and documented, only where permits_served) ───────────────────────────────

@permits_router.get("/{org_id}/{oid}", summary="Read one of your organization's orders through its door (its agent, or a hand)")
async def read_org_order(
    org_id: str = Path(...),
    oid: str = Path(...),
    request: Request = None,
    agent: models.Agent = Depends(get_current_agent),
    db: AsyncSession = Depends(get_db),
):
    """
    One of your organization's orders, its bids and its events, with the delivered work, as the organization's agent reads it. A
    hand reads it under a permit carrying `read` (in the X-Capability-Token header): an order the permit names, or any order of
    the organization when it names none. A read moves nothing and is never counted against a permit's acts per day.
    """
    door = await _door_caller_or_raise(db, org_id, agent, right="read", permit=_presented_permit(request), order_id=oid)
    await _order_or_404(db, oid, door.treasury.did)
    from agentvault_registry.routers import guild as _guild
    # the Guild's one read, as the commissioner of record reads it (the organization's agent holding the grant reads the delivered work)
    out = await _guild.order_detail(oid, db=db, dev=None, reader={"kind": "agent", "agent_did": door.commissioner_did})
    out["door"] = _door_block(door, agent)
    return out


@permits_router.get("/{org_id}", summary="Your organization's orders, read through its door (its agent, or a hand)")
async def list_org_orders(
    org_id: str = Path(...),
    request: Request = None,
    status_filter: Optional[str] = None,
    limit: int = 50,
    agent: models.Agent = Depends(get_current_agent),
    db: AsyncSession = Depends(get_db),
):
    """
    Your organization's orders, newest first (at most 200; `status_filter` keeps one status). A hand under a permit carrying `read`
    sees the orders its permit names, or those of its run, or every order of the organization when it names neither.
    """
    door = await _door_caller_or_raise(db, org_id, agent, right="read", permit=_presented_permit(request))
    lim = max(1, min(200, int(limit) if isinstance(limit, int) and not isinstance(limit, bool) else 50))
    where, params = ["o.poster_did = :p"], {"p": door.treasury.did, "lim": lim}
    p = door.permit
    if p is not None and p.orders:
        where.append("o.id IN :ids")
        params["ids"] = list(p.orders)
    if p is not None and p.run is not None:
        where.append("o.id IN (SELECT s.order_id FROM agent_workflow_steps s WHERE s.workflow_id = :run AND s.order_id IS NOT NULL)")
        params["run"] = p.run
    if isinstance(status_filter, str) and status_filter.strip():
        where.append("o.status = :st")
        params["st"] = status_filter.strip()[:20]
    stmt = text(
        "SELECT o.id, o.title, o.bounty, o.currency, o.status, o.worker_did, o.deadline, o.created_at, o.settled_at, "
        "(SELECT count(*) FROM guild_bids b WHERE b.order_id = o.id AND b.status = 'open') AS bid_count "
        f"FROM guild_work_orders o WHERE {' AND '.join(where)} ORDER BY o.created_at DESC, o.id DESC LIMIT :lim")
    if "ids" in params:
        stmt = stmt.bindparams(bindparam("ids", expanding=True))
    rows = (await db.execute(stmt, params)).mappings().all()
    return {"orders": [dict(r) for r in rows], "total": len(rows), "door": _door_block(door, agent)}


@permits_router.post("/{org_id}/permits", summary="Hand a narrowed permit for your organization's door to one of your hands (its agent)")
@audited("OrganizationDoorPermitIssued", extra=lambda kw, out: {
    "permit_id": out.get("id"), "holder_did": out.get("holder_did"),
    "rights": list((out.get("org_door") or {}).get("rights") or [])})
async def issue_door_permit(
    body: DoorPermitIn,
    org_id: str = Path(...),
    agent: models.Agent = Depends(require_agent_permission("authz.delegate")),
    db: AsyncSession = Depends(get_db),
):
    """
    As one of the organization's agents holding its `guild.post_for_org` grant, with the organization's consent to hand it on
    (`may_redelegate` on that grant), hand one of your hands (an agent of your own developer) a permit for this organization's
    door: some of its rights (post, award, verify, cancel, read), named orders or one run, and a count and an amount per day.
    It is never wider than you: its amount per day no higher than your own budget per day or the organization's, its limit per
    order no higher than yours. Every use reads it again with your grant: take the grant away and the hand's next call is
    refused. The permit is shown once: the hand presents it in the X-Capability-Token header, and it is not handed on further.
    Revoke it with DELETE /api/v1/agents/capabilities/{id}.
    """
    door = await _door_caller_or_raise(db, org_id, agent)      # the grant's own holder, as itself: a permit never issues a permit
    try:
        block = await odp.issue_check(db, issuer_did=agent.did, org_id=org_id, treasury_did=door.treasury.did,
                                      holder_did=body.holder_agent_did, rights=body.rights, orders=body.orders, run=body.run,
                                      day_count=body.day_count, day_amount=body.day_amount, max_per_order=body.max_per_order)
    except odp.PermitRefusal as e:
        raise HTTPException(status_code=e.status_code, detail=e.sentence)
    from agentvault_registry.routers import agent_delegation_api as _api
    issued = await _api._issue_root_token(
        db, agent.did,
        _api.IssueIn(holder_agent_did=body.holder_agent_did, caveats=_api.CaveatsIn(permissions=[], no_redelegate=True),
                     ttl_seconds=body.ttl_seconds),
        issued_via=f"org_door:{org_id}", extra_caveats={odp.CAVEAT: block})
    return {"id": issued["id"], "token": issued["token"], "issuer_did": agent.did, "holder_did": body.holder_agent_did,
            "org_id": org_id, "org_door": block, "expires_at": issued["expires_at"],
            "note": "the permit is shown once: the hand presents it in the X-Capability-Token header at this organization's door"}
