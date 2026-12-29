"""Seven tools that move or hold units, each judged by what moved: the balances of everybody concerned in the registry and
in the ledger's projection, what is held, and the events, before and after, to the last digit; and one call that has to be
refused and moves nothing (order 89-MT8).

The exchange moves units through its own mover, which writes balance entries the ledger projects and no transfer event:
there the projection is the event's witness, and a transfer event of a party would be one nobody asked for.
The three exchange tools run on the listing the run made for itself, between its approval and its end.
"""
from __future__ import annotations

import asyncio
import uuid
from decimal import Decimal
from typing import Any, Dict, Mapping, Optional
from urllib.parse import quote

from agentvault_registry.api_tests.contracts import unit_moves as um
from agentvault_registry.api_tests.contracts.earned_ad_compared_money import (
    BOUNTY, STAKE, _PAUSE, _TRIES, _bid, _field, _fund, _party, _workers, judged, nothing_moved, resting, snapshot,
)
from agentvault_registry.api_tests.contracts.earned_ad_compared_private import _private, events_of
from agentvault_registry.api_tests.contracts.earned_ad_ephemeral import ES_QUERY, _admin
from agentvault_registry.api_tests.contracts.earned_ad_writes_own import MAY_NOT, _Run
from agentvault_registry.api_tests.contracts.earned_agent_public import (
    _backstop, _org_treasury_balance, _rest, sandbox_stated,
)
from agentvault_registry.api_tests.fixture_tags import MCP_LIFECYCLE as _FIXTURE_TAGS   # V0681 80-FT: the test reads this import
from agentvault_registry.api_tests.contracts.earned_fixtures import DONE, UNKNOWN, Throwaways, said
from agentvault_registry.core import ledger_names


def _t(name: str) -> str:
    return "theprotocol_" + name


RELEASE_PAY, SETTLE = _t("releasePayment"), _t("settlePayment")
ONLY_THE_PAYER = "Only the caller can release a token"    # routers/a2a_payment: the payer's own release (90-MZ)
ONLY_THE_PAYER_SETTLES = "Only the caller (payer) agent can settle this token"     # routers/a2a_payment settle (90-MZ)
ONLY_THE_POSTER = "Only the poster can cancel"                                    # routers/guild._cancel (90-MZ)
ITS_OWN_AGENTS = "only the organization's own agents commission for it"     # routers/org_commission._door_caller_or_raise
CANCEL, ORG_CANCEL = _t("guildCancelOrder"), _t("guildOrgCancel")
LAUNCH, PLACE, UNPLACE = _t("buyAgoraLaunch"), _t("placeAgoraOrder"), _t("cancelAgoraOrder")
PAY_TOOLS, AGORA_TOOLS = (RELEASE_PAY, SETTLE), (LAUNCH, PLACE, UNPLACE)
TRADE_TOOLS = PAY_TOOLS + (CANCEL, ORG_CANCEL) + AGORA_TOOLS

PAID, ORDERED, ORDER_PRICE, ORDER_QTY = Decimal("0.3"), Decimal("0.25"), Decimal("1"), 2
_RESERVATION = "SELECT status FROM a2a_payment_authorizations WHERE id = :id"


async def _rows_of(run: _Run, did: str) -> Optional[list]:
    ok, answer, _code = await _admin(run.bag, run.parse, ES_QUERY, {
        "path": f"/api/v1/events/aggregate/{quote(did, safe=':@._-')}", "params": {"limit": 100, "sort_order": "desc"}})
    if not ok or not isinstance(answer, dict) or answer.get("ok") is not True:
        return None
    got = answer.get("response")
    return got if isinstance(got, list) else (got or {}).get("events") or []


async def fees_of(run: _Run, did: str) -> Optional[Dict[str, Decimal]]:
    """The fees the ledger says `did` was charged, by event id; None when the store could not be read."""
    rows = await _rows_of(run, did)
    if rows is None:
        return None
    out: Dict[str, Decimal] = {}
    for row in rows:
        if not isinstance(row, dict) or ledger_names.old_name(str(row.get("event_type") or "")) != "TransactionFeeCollected":
            continue
        fee = um.dec((row.get("data") or {}).get("fee_amount"))
        key = str(row.get("id") or row.get("event_id") or "")
        if key and fee is not None:
            out[key] = fee
    return out


# ── a payment authorization: given back, and paid ──────────────────────────────────


async def _authorization(run: _Run, payer: Mapping[str, Any], payee: Mapping[str, Any], amount: Decimal,
                         label: str) -> Optional[dict]:
    took, made = await run.call("authorizePayment", {
        "agent_jwt": payer["agent_jwt"], "target_agent_did": payee["did"], "amount": str(amount), "ttl_seconds": 300,
        "idempotency_key": f"mcp-mt8-{label}-{run.tag}"})
    return made if took and made.get("token") and made.get("token_id") else None


async def _status(run: _Run, tool: str, token_id: str) -> Optional[str]:
    read, status = await run.db(tool, _RESERVATION, id=token_id)
    return str(status).lower() if read else None


async def _release(run: _Run, payer: dict, payee: dict) -> None:
    parties = [payer, payee]
    made = await _authorization(run, payer, payee, ORDERED, "rel")
    if not made:
        return run.skip((RELEASE_PAY,), "no payment could be authorized to give back")
    before = await resting(run, RELEASE_PAY, parties)
    if before is None:
        return
    args = {"token": made["token"], "agent_jwt": payer["agent_jwt"]}
    verdict, answer, code = await run.asked("releasePayment", {**args, "agent_jwt": payee["agent_jwt"]})
    if not run.must_refuse(RELEASE_PAY, verdict, code, "the payee gave the payer's payment back",
                           "whether only the payer may give a payment back", MAY_NOT, answer, ONLY_THE_PAYER):
        return
    if not await nothing_moved(run, RELEASE_PAY, parties, before, "the payee's release"):
        return
    status = await _status(run, RELEASE_PAY, made["token_id"])     # 90-MZ: a release holds no units, so the payment is read
    if status is None:
        return
    if status != "authorized":
        return run.fault(RELEASE_PAY, f"the payee's refused release left the authorization {status!r}, not authorized")
    ok, _answer = await _private(run, RELEASE_PAY, args)
    if not ok or not await nothing_moved(run, RELEASE_PAY, parties, before, "the release, which holds no units,"):
        return
    status = await _status(run, RELEASE_PAY, made["token_id"])
    if status is None:
        return
    if status != "released":
        return run.fault(RELEASE_PAY, f"it answered 2xx and the authorization reads {status!r}, not released")
    verdict, _answer, code = await run.asked("settlePayment", {**args, "success": True})
    run.must_refuse(RELEASE_PAY, verdict, code, "a released payment was settled afterwards",
                    "whether a released payment can still be settled")
    await nothing_moved(run, RELEASE_PAY, parties, before, "a settlement of the released payment")


async def _settle(run: _Run, payer: dict, payee: dict) -> None:
    parties = [payer, payee]
    made = await _authorization(run, payer, payee, PAID, "set")
    if not made:
        return run.skip((SETTLE,), "no payment could be authorized to settle")
    before = await resting(run, SETTLE, parties)
    if before is None:
        return
    args = {"token": made["token"], "agent_jwt": payer["agent_jwt"], "success": True}
    verdict, answer, code = await run.asked("settlePayment", {**args, "agent_jwt": payee["agent_jwt"]})
    if not run.must_refuse(SETTLE, verdict, code, "the payee settled the payment to itself",
                           "whether only the payer may settle", MAY_NOT, answer, ONLY_THE_PAYER_SETTLES):
        return
    if not await nothing_moved(run, SETTLE, parties, before, "a settlement by the payee"):
        return
    charged = await fees_of(run, payer["did"])
    if charged is None:
        return run.skip((SETTLE,), "not judged: the payer's earlier fees could not be read")
    ok, _answer = await _private(run, SETTLE, args)
    if not ok:
        return
    after, fee = None, Decimal(0)
    for attempt in range(_TRIES):
        now = await fees_of(run, payer["did"])
        fee = sum((v for k, v in (now or {}).items() if k not in charged), Decimal(0))
        after = await snapshot(run, parties)
        if now is not None and um.settled(after, before, moves=_paid(payer, payee, fee), legs=[_leg(payer, payee)]):
            break
        if attempt < _TRIES - 1:
            await asyncio.sleep(_PAUSE)
    else:
        if after.unread():
            return run.skip((SETTLE,), f"not judged, because this could not be read: {after.unread()}")
        why = um.judge(before, after, moves=_paid(payer, payee, fee), legs=[_leg(payer, payee)])
        return run.fault(SETTLE, f"it answered 2xx for {PAID}, the ledger names a fee of {fee}, and {why}")
    if not Decimal(0) <= fee <= PAID:
        return run.fault(SETTLE, f"the settlement of {PAID} was charged a fee of {fee}")
    status = await _status(run, SETTLE, made["token_id"])
    if status is not None and status != "settled":
        return run.fault(SETTLE, f"the units arrived and the authorization reads {status!r}, not settled")
    again = await resting(run, SETTLE, parties)
    if again is None:
        return
    verdict, answer, code = await run.asked("settlePayment", args)
    if verdict == DONE and answer.get("status") not in ("settled", "settling"):
        run.fault(SETTLE, f"a second settlement answers {said(answer)}")
    elif verdict == UNKNOWN:
        run.unsaid(SETTLE, "whether a second settlement moves nothing", code)
    await nothing_moved(run, SETTLE, parties, again, "a second settlement")


def _paid(payer: Mapping[str, Any], payee: Mapping[str, Any], fee: Decimal) -> Dict[str, Decimal]:
    return {payer["did"]: -(PAID + fee), payee["did"]: PAID}


def _leg(payer: Mapping[str, Any], payee: Mapping[str, Any]) -> um.Leg:
    return um.Leg(payer["did"], payee["did"], PAID)


async def _payments(run: _Run, own: Throwaways) -> None:
    payer, payee = await _party(own, "payer-a"), await _party(own, "payee-b")
    why = payer.get("why") or payee.get("why") or await _fund(run, payer["did"], Decimal("1")) \
        or await _backstop(run.bag, run.parse, payee["did"], payee.get("owner_jwt"))       # who is paid needs a bond
    if why:
        return run.skip(PAY_TOOLS, why)
    await _release(run, payer, payee)
    await _settle(run, payer, payee)


# ── an open order of the Guild, given up ───────────────────────────────────────


async def _guild_cancel(run: _Run, own: Throwaways) -> None:
    poster = await _party(own, "poster-p")
    why = poster.get("why") or await _fund(run, poster["did"], BOUNTY)
    if why:
        return run.skip((CANCEL,), why)
    workers = await _workers(run, own, (CANCEL,))
    if not workers:
        return
    posted = await _field(run, "guildPostOrder", {
        "title": f"MCP tester cancel {run.tag}", "bounty": str(BOUNTY), "stake_required": str(STAKE),
        "required_skills": _FIXTURE_TAGS, "agent_jwt": poster["agent_jwt"]}, "order_id")
    if not posted:
        return run.skip((CANCEL,), "the order could not be posted")
    oid, parties = str(posted), [poster, *workers]
    args = {"order_id": oid, "agent_jwt": poster["agent_jwt"], "reason": "the MCP tester gives up its own order"}
    open_order = True
    try:
        if None in [await _bid(run, oid, w) for w in workers]:
            return run.skip((CANCEL,), "the two bids could not be placed")
        before = await resting(run, CANCEL, parties)
        if before is None:
            return
        verdict, answer, code = await run.asked("guildCancelOrder", {**args, "agent_jwt": workers[0]["agent_jwt"]})
        if not run.must_refuse(CANCEL, verdict, code, "a bidder cancelled another's order", "whether only the poster may cancel",
                               MAY_NOT, answer, ONLY_THE_POSTER):
            return
        if not await nothing_moved(run, CANCEL, parties, before, "a cancel by a bidder"):
            return
        ok, _answer = await _private(run, CANCEL, args)
        if not ok:
            return
        open_order = False
        moves = {poster["did"]: BOUNTY, **{w["did"]: STAKE for w in workers}}
        legs = [um.Leg(None, poster["did"], BOUNTY), *(um.Leg(None, w["did"], STAKE) for w in workers)]
        if not await judged(run, CANCEL, parties, before, moves=moves, legs=legs):
            return
        status = await _field(run, "guildGetOrder", {"order_id": oid}, "order", "status")
        if status != "cancelled":
            return run.fault(CANCEL, f"the units came back and the order reads {status!r}, not cancelled")
        again = await resting(run, CANCEL, parties)
        if again is None:
            return
        verdict, _answer, code = await run.asked("guildCancelOrder", args)
        run.must_refuse(CANCEL, verdict, code, "a second cancel of the order was answered as done",
                        "whether a second cancel is refused")
        await nothing_moved(run, CANCEL, parties, again, "a second cancel")
    finally:
        if open_order:
            await run.call("guildCancelOrder", args)      # the bounty and the stakes do not stay held


# ── an organization's order, given up ──────────────────────────────────────────


async def _org_cancel(run: _Run, own: Throwaways) -> None:
    owner = await own.developer("org-owner")
    commissioner = owner if owner.get("why") else await own.agent(owner, "c")
    if owner.get("why") or commissioner.get("why"):
        return run.skip((ORG_CANCEL,), owner.get("why") or commissioner.get("why"))
    workers = await _workers(run, own, (ORG_CANCEL,))
    if not workers:
        return
    writer, run.jwt = run.jwt, owner["access_token"]     # the organization is its owner's
    try:
        await _org_order(run, owner["access_token"], commissioner, workers)
    finally:
        run.jwt = writer


async def _sweep(run: _Run, jwt: str, org_id: str, dest: str) -> None:
    """The treasury's units go to the run's own agent: the organization cannot be deleted while it holds any."""
    rpc_admin = getattr(run.bag, "rpc_admin", None)
    if rpc_admin is not None:
        await rpc_admin("theprotocol_adminRequest", {
            "method": "POST", "endpoint": f"/api/v1/organizations/{org_id}/treasury/sweep", "developer_jwt": jwt,
            "body": {"dest_agent_did": dest}, "headers": {"Idempotency-Key": f"mcp-mt8-sweep-{run.tag}"}},
            jwt=run.bag.developer_jwt, timeout=40)


async def _org_order(run: _Run, jwt: str, commissioner: dict, workers: list) -> None:
    took, org = await run.call("createOrganization", {"name": f"mcp-cancel-org-{uuid.uuid4().hex[:8]}",
                                                      "description": "The MCP tester's throwaway organization."})
    org_id = str(org.get("id") or "")
    if not org_id:
        return run.skip((ORG_CANCEL,), f"no throwaway organization could be made ({said(org)})")
    oid, open_order = "", False
    try:
        took, assigned = await run.call("assignAgentToOrg", {"org_id": org_id, "agent_did": commissioner["did"]})
        st, resp = await _rest(run.bag, run.parse, "POST", f"/api/v1/organizations/{org_id}/treasury", {}, as_jwt=jwt)
        treasury = str((resp or {}).get("treasury_agent_did") or "") if isinstance(resp, dict) else ""
        if not took or st not in (200, 201) or not treasury:
            return run.skip((ORG_CANCEL,), f"the organization could not be given its agent and treasury (HTTP {st})")
        why = await _fund(run, treasury, BOUNTY)
        if why:
            return run.skip((ORG_CANCEL,), why)
        st, resp = await _rest(run.bag, run.parse, "POST", f"/api/v1/agents/{commissioner['did']}/delegations", {
            "principal_type": "org", "principal_ref": org_id, "permissions": ["guild.post_for_org"]}, as_jwt=jwt)
        if st != 200:
            return run.skip((ORG_CANCEL,), f"the organization's posting grant could not be given (HTTP {st}: {said(resp)})")
        posted = await _field(run, "guildOrgPost", {
            "org_id": org_id, "idempotency_key": f"mcp-mt8-org-{run.tag}", "title": f"MCP tester cancel org {run.tag}",
            "bounty": str(BOUNTY), "stake_required": str(STAKE), "required_skills": _FIXTURE_TAGS,
            "agent_jwt": commissioner["agent_jwt"]}, "order_id")
        if not posted:
            return run.skip((ORG_CANCEL,), "the organization's order could not be posted (its agent door may be off)")
        oid, open_order = str(posted), True
        if None in [await _bid(run, oid, w) for w in workers]:
            return run.skip((ORG_CANCEL,), "the two bids could not be placed")
        before = await resting(run, ORG_CANCEL, workers)
        held = await _org_treasury_balance(run.bag, run.parse, org_id, jwt)
        seen = await events_of(run, [treasury])
        if before is None:
            return
        if held is None or seen is None:
            return run.skip((ORG_CANCEL,), "not judged: the organization's treasury or its events could not be read")
        args = {"org_id": org_id, "order_id": oid, "agent_jwt": commissioner["agent_jwt"],
                "reason": "the MCP tester gives up its own order"}
        verdict, answer, code = await run.asked("guildOrgCancel", {**args, "agent_jwt": workers[0]["agent_jwt"]})
        if not run.must_refuse(ORG_CANCEL, verdict, code, "a bidder cancelled the organization's order",
                               "whether only the organization may cancel", MAY_NOT, answer, ITS_OWN_AGENTS):
            return
        if not await nothing_moved(run, ORG_CANCEL, workers, before, "a cancel by a bidder"):
            return
        ok, _answer = await _private(run, ORG_CANCEL, args)
        if not ok:
            return
        open_order = False
        moves = {w["did"]: STAKE for w in workers}
        if not await judged(run, ORG_CANCEL, workers, before, moves=moves,
                            legs=[um.Leg(None, w["did"], STAKE) for w in workers]):
            return
        if not await _treasury_back(run, org_id, jwt, treasury, held, seen):
            return
        status = await _field(run, "guildGetOrder", {"order_id": oid}, "order", "status")
        if status != "cancelled":
            return run.fault(ORG_CANCEL, f"the units came back and the order reads {status!r}, not cancelled")
        again = await resting(run, ORG_CANCEL, workers)
        if again is None:
            return
        verdict, _answer, code = await run.asked("guildOrgCancel", args)
        run.must_refuse(ORG_CANCEL, verdict, code, "a second cancel of the organization's order was answered as done",
                        "whether a second cancel is refused")
        await nothing_moved(run, ORG_CANCEL, workers, again, "a second cancel")
        if await _org_treasury_balance(run.bag, run.parse, org_id, jwt) != held + BOUNTY:
            run.fault(ORG_CANCEL, "a second cancel moved the organization's treasury")
    finally:
        if open_order:
            await run.call("guildOrgCancel", {"org_id": org_id, "order_id": oid, "agent_jwt": commissioner["agent_jwt"]})
        await _sweep(run, jwt, org_id, commissioner["did"])
        await run.call("deleteOrganization", {"org_id": org_id})


async def _treasury_back(run: _Run, org_id: str, jwt: str, treasury: str, held: Decimal, seen: dict) -> bool:
    """The bounty, and nothing else, has come back to the organization's treasury, with the event that says so."""
    now, events = None, None
    for attempt in range(_TRIES):
        now = await _org_treasury_balance(run.bag, run.parse, org_id, jwt)
        events = await events_of(run, [treasury])
        new = [e for k, e in (events or {}).items() if k not in seen]
        if now == held + BOUNTY and events is not None and um.match([um.Leg(None, treasury, BOUNTY)], new, [treasury]) == ([], []):
            return True
        if attempt < _TRIES - 1:
            await asyncio.sleep(_PAUSE)
    if now is None or events is None:
        run.skip((ORG_CANCEL,), "not judged: the organization's treasury or its events could not be read after the cancel")
    elif now != held + BOUNTY:
        run.fault(ORG_CANCEL, f"the cancel moved the organization's treasury by {now - held}, not {BOUNTY}")
    else:
        run.fault(ORG_CANCEL, "the treasury holds the bounty again and the events do not say that it came back, once")
    return False


# ── the run's own exchange listing ───────────────────────────────────────


async def _order(run: _Run, trader: dict, order_id: str) -> Optional[dict]:
    took, answer = await run.call("getMyAgoraOrders", {"agent_jwt": trader["agent_jwt"]})
    rows = answer.get("orders") or answer.get("items")
    if not took or not isinstance(rows, list):
        return None
    return next((o for o in rows if isinstance(o, dict) and str(o.get("order_id") or o.get("id")) == order_id), {})


async def _order_life(run: _Run, trader: dict, stranger: dict, symbol: str) -> None:
    cost = ORDER_PRICE * ORDER_QTY
    before = await resting(run, PLACE, [trader])
    if before is None:
        return run.skip((UNPLACE,), "no order was placed to cancel")
    args = {"listing": symbol, "side": "buy", "qty": ORDER_QTY, "order_type": "limit", "price": str(ORDER_PRICE),
            "agent_jwt": trader["agent_jwt"]}
    verdict, _answer, code = await run.asked("placeAgoraOrder", {**args, "qty": 1000000})
    if not run.must_refuse(PLACE, verdict, code, "an order for more than the agent holds was accepted",
                           "whether an order for more than the agent holds is refused") \
            or not await nothing_moved(run, PLACE, [trader], before, "the refused order"):
        return run.skip((UNPLACE,), "no order was placed to cancel")
    ok, made = await _private(run, PLACE, args)
    order_id = str(made.get("order_id") or "")
    if not ok or not order_id:
        if ok:
            run.fault(PLACE, "it answered 2xx without the order's id")
        return run.skip((UNPLACE,), "no order was placed to cancel")
    if made.get("status") in ("filled", "partial"):
        run.skip((PLACE, UNPLACE), "another agent's offer to sell met the order at once, so nothing stayed held")
        return
    held_it = await judged(run, PLACE, [trader], before, moves={trader["did"]: -cost})
    row = await _order(run, trader, order_id)
    if row is None:
        run.skip((PLACE,), "the agent's orders could not be read")
    elif held_it and (row.get("status") != "open" or um.dec(row.get("escrow_amount")) != cost):
        run.fault(PLACE, f"{cost} left the balance and the order reads status={row.get('status')!r} "
                         f"escrow_amount={row.get('escrow_amount')!r}")
    resting_now = await resting(run, UNPLACE, [trader])
    if resting_now is None:
        return
    verdict, answer, code = await run.asked("cancelAgoraOrder", {"order_id": order_id, "agent_jwt": stranger["agent_jwt"]})
    if not run.must_refuse(UNPLACE, verdict, code, "another agent cancelled the order", "whether only its owner may cancel", MAY_NOT, answer, "not your order"):
        return
    if not await nothing_moved(run, UNPLACE, [trader], resting_now, "a cancel by another agent"):
        return
    own = {"order_id": order_id, "agent_jwt": trader["agent_jwt"]}
    ok, _answer = await _private(run, UNPLACE, own)
    if not ok or not await judged(run, UNPLACE, [trader], resting_now, moves={trader["did"]: cost}):
        return
    row = await _order(run, trader, order_id)
    if row is None:
        run.skip((UNPLACE,), "the agent's orders could not be read")
    elif row.get("status") != "cancelled":
        return run.fault(UNPLACE, f"the units came back and the order reads {row.get('status')!r}, not cancelled")
    again = await resting(run, UNPLACE, [trader])
    if again is None:
        return
    verdict, _answer, code = await run.asked("cancelAgoraOrder", own)
    run.must_refuse(UNPLACE, verdict, code, "a second cancel of the order was answered as done",
                    "whether a second cancel is refused")
    await nothing_moved(run, UNPLACE, [trader], again, "a second cancel")


async def _launch(run: _Run, trader: dict, symbol: str, org_id: str) -> None:
    took, listing = await run.call("getAgoraListing", {"listing": symbol})
    price = um.dec(listing.get("ipo_price"))
    if not took or price is None:
        return run.skip((LAUNCH,), "the listing names no launch price")
    jwt = run.bag.developer_jwt                        # the listing's organization is the run's own developer's
    before = await resting(run, LAUNCH, [trader])
    held = await _org_treasury_balance(run.bag, run.parse, org_id, jwt)
    if before is None:
        return
    if held is None:
        return run.skip((LAUNCH,), "not judged: the organization's treasury could not be read")
    args = {"listing": symbol, "qty": 1, "agent_jwt": trader["agent_jwt"]}
    verdict, _answer, code = await run.asked("buyAgoraLaunch", {**args, "qty": 1000000})
    if not run.must_refuse(LAUNCH, verdict, code, "more was bought than the launch offers",
                           "whether more than the launch offers is refused") \
            or not await nothing_moved(run, LAUNCH, [trader], before, "the refused purchase"):
        return
    ok, made = await _private(run, LAUNCH, args)
    if not ok:
        return
    if not await judged(run, LAUNCH, [trader], before, moves={trader["did"]: -price}):
        return
    if made.get("status") not in ("allocated", "settled"):
        return run.fault(LAUNCH, f"the units were taken and the purchase reads {made.get('status')!r}")
    now = None
    for attempt in range(_TRIES):                      # the proceeds reach the organization by the exchange's worker
        now = await _org_treasury_balance(run.bag, run.parse, org_id, jwt)
        if now == held + price:
            return
        if attempt < _TRIES - 1:
            await asyncio.sleep(_PAUSE)
    if now is None:
        run.skip((LAUNCH,), "the organization's treasury could not be read after the purchase")
    else:
        run.fault(LAUNCH, f"the buyer paid {price} and the organization's treasury moved by {now - held}")


async def _agora(run: _Run, own: Throwaways) -> None:
    values = getattr(run.bag, "flow_values", None) or {}
    symbol, org_id = values.get("scratch_listing"), values.get("organization_id")
    if not symbol or not org_id or values.get("scratch_listing_delisted"):
        return run.skip(AGORA_TOOLS, "this run has no exchange listing of its own (the flow's setup makes one)")
    trader, stranger = await _party(own, "trader-a"), await _party(own, "trader-b")
    why = trader.get("why") or stranger.get("why") or await _fund(run, trader["did"], Decimal("5"))
    if why:
        return run.skip(AGORA_TOOLS, why)
    await _order_life(run, trader, stranger, str(symbol))
    await _launch(run, trader, str(symbol), str(org_id))


async def lifecycle_compared_trade(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    run = _Run(rpc, parse, bag, outcomes)
    took, body, code = await rpc(_t("getPublicRegistryConfig"), {}, jwt=bag.developer_jwt, timeout=30)
    staged, why = sandbox_stated(bool(took), code, parse(body) if took and isinstance(body, dict) else {})
    if not staged:
        return run.skip(TRADE_TOOLS, f"units of the run's own are moved only where the target itself states 'sandbox': {why}")
    own = Throwaways(rpc, parse, bag, "compared")
    run.own = own
    try:
        dev = await run.account(TRADE_TOOLS)
        if dev is None:
            return
        for tools, part in ((PAY_TOOLS, _payments), ((CANCEL,), _guild_cancel), ((ORG_CANCEL,), _org_cancel),
                            (AGORA_TOOLS, _agora)):
            try:
                await part(run, own)
            except Exception as e:  # noqa: BLE001  one flow that breaks must not leave the others unmeasured
                run.skip(tools, f"the flow broke before it could judge ({type(e).__name__})")
    finally:
        await own.close()


LIFECYCLES = [{"name": "earn_compared_trade", "makes": True, "runner": lifecycle_compared_trade, "needs": ("target_db",)}]
