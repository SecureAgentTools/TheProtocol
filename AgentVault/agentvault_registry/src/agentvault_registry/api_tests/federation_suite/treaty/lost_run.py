"""89-VL: the press whose answer is lost, between the sandbox and another registry.

For each case the same act is pressed twice. First undisturbed: what one press does to both ledgers and both event stores is the
measure. Then with the lane (lane.py) in front of the TEG that is asked: the act happens there, the answer is lost, and the same
press comes again under the same key. That press and the one before it together must have done exactly what the one undisturbed
press did: paid once, the same events in both stores, nothing left held, both supplies exact. Where the case says so, a third press
with a NEW key shows what a person would cause who fills the form again.

Nothing here names an event or a fee: the undisturbed press is the measure, so a change of either stays measured.

A row that could not lose the answer it was armed for is "not measured", never passed: the lane saw no such request.
Sandbox only, and by hand: the console has no Docker socket, so the lane is put up from the host.

    PYTHONPATH=agentvault_registry/src python3 -m agentvault_registry.api_tests.federation_suite.treaty.lost_run \
        --partner-login <file with admin_email and admin_password of side B>
    ... lost_run --pair siblings        # sbx-alpha with sbx-beta's operator: orders, contracts, smart send, A2A; no treaty switch
    ... lost_run --pair operator        # sbx-alpha with its own operator: the two phases between two TEGs of one unit
    ... lost_run --pair operator --only at_once   # what arrives at the same moment (at_once.py): two payments of one agent, ten first grants

A lane needs the asked TEG's socket. The operators and the partner network have one; a frame whose nginx reaches its TEG over
the network (sbx-alpha, sbx-beta) has none, and a case that pays it says "could not check".

The shell carries what the suite's rig reads for side A (API_TEST_*) and MCP_TESTER_TEST_GENESIS, both from the sandbox
registry of side A. `--restore` puts both TEG sockets back if a run was killed.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import subprocess
import uuid
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from .. import throwaways
from ...fixture_tags import FEDERATION_SUITE
from . import at_once, lost_ways, relation, rows
from . import report as rp
from .sides import Actor, Answer, Side, to_decimal

LOST_HEADER = "X-SSL-Client-Verify: SUCCESS"     # only what came in from another registry, never the asked registry's own calls
ALL = 20                        # more lost answers than any sender asks again: the person sees it
SLIPPAGE = Decimal("0.05")      # a second payment meets the pool a little further along; paid twice differs by the whole amount
SETTLE_SEC, STEP_SEC = 120.0, 3.0
# a registry's words for a payment it holds until the other ledger confirms it; a sweep (CONTRACT_STUCK_MONEY_MINUTES, 30 by
# default) then finishes the act, longer than a run can wait
CONFIRMED_THERE = "That network's ledger confirms it"
QUIET_SEC = 30.0                # after the numbers are right: room for a worker that would pay a second time
LIQUID = ("liquid_balance", "liquid", "balance", "available_balance", "total_balance")   # as Side.balance reads it
# where units can be left behind: compared to the unit. Nothing else in a balance answer is (a voting power follows balances,
# and a payment in another unit credits a little differently each time)
HELD = ("locked_balance", "escrow_balance", "staked_balance", "pending_rewards", "active_stakes")


@dataclass(frozen=True)
class Case:
    id: str
    way: str                    # a key of lost_ways.WAYS
    payer: str                  # "a" or "b": whose agent pays
    leg: str                    # the path the lane loses the answer of (a regular expression)
    lost: int                   # how many answers are lost
    new_key_too: bool = False
    amount: str = "1"
    act: str = "send"           # how it is prepared and pressed: a key of ACTS
    pair: str = "partner"       # "partner": a treaty network. "siblings": sbx-alpha and sbx-beta's operator, one network and two
                                # units, so a payment is exchanged and no treaty switch is needed. "operator": sbx-alpha and its own
                                # operator, which share a unit, so the two TEGs commit in two phases
    before: bool = False        # the request is lost: the ledger never gets it (else it acts and only the answer is lost)
    at_payer: bool = False      # the lane stands in front of the payer's own ledger and takes the payer registry's own call: a
                                # payment between two ledgers of one network goes ledger to ledger and passes no socket there
    known: str = ""             # the order that ends what is known here (see _known_picture): for that picture the row is not
                                # red, it says "known"; once the picture is gone the row is red until the mark is taken off
    warns: bool = False         # a failure the caller reads must say that the payment is not known or on its way, and not to send again

    @property
    def lane_side(self) -> str:
        """"a" or "b": in front of whose ledger the lane stands."""
        return self.payer if self.at_payer else ("b" if self.payer == "a" else "a")


_MOVE = r"/admin/fx/move$"
# between a frame and another network's operator the exchange runs on the two frames' TEGs, which have no socket; what reaches
# the operator's TEG is the commit of the two phases that follow
_COMMIT = r"/cross-teg/commit/"
CASES: Tuple[Case, ...] = (
    Case("send/one_answer_lost", "send", "a", _MOVE, 1),
    Case("send/every_answer_lost", "send", "a", _MOVE, ALL, new_key_too=True),
    Case("send/the_other_way_every_answer_lost", "send", "b", _MOVE, ALL, new_key_too=True),
    Case("treaty_order/one_answer_lost", "treaty_order", "a", _MOVE, 1, act="order"),
    Case("treaty_order/every_answer_lost", "treaty_order", "a", _MOVE, ALL, act="order"),
    Case("treaty_contract/one_answer_lost", "treaty_contract", "a", _MOVE, 1, act="milestone"),
    Case("treaty_contract/every_answer_lost", "treaty_contract", "a", _MOVE, ALL, act="milestone"),
    Case("contract_milestone/one_answer_lost", "contract_milestone", "a", _COMMIT, 1, act="milestone", pair="siblings"),
    Case("contract_milestone/every_answer_lost", "contract_milestone", "a", _COMMIT, ALL, act="milestone", pair="siblings",
         known="90-HS"),
    Case("order_payout/one_answer_lost", "order_payout", "a", _COMMIT, 1, act="order", pair="siblings"),
    Case("order_payout/every_answer_lost", "order_payout", "a", _COMMIT, ALL, act="order", pair="siblings", known="90-HS"),
    Case("smart_send/one_answer_lost", "smart_send", "a", _COMMIT, 1, act="smart", pair="siblings", warns=True),
    Case("smart_send/every_answer_lost", "smart_send", "a", _COMMIT, ALL, new_key_too=True, act="smart", pair="siblings",
         known="90-HS", warns=True),
    Case("a2a_payment/one_answer_lost", "a2a_payment", "a", _COMMIT, 1, act="a2a", pair="siblings"),
    Case("a2a_payment/every_answer_lost", "a2a_payment", "a", _COMMIT, ALL, act="a2a", pair="siblings"),
    Case("send/two_phase_accept_lost", "send", "a", r"/cross-teg/accept$", ALL, new_key_too=True, pair="operator"),
    Case("send/two_phase_prepare_lost", "send", "a", r"/cross-teg/prepare/", ALL, new_key_too=True, pair="operator"),
    Case("send/two_phase_one_commit_answer_lost", "send", "a", r"/cross-teg/commit/", 1, pair="operator"),
    Case("send/two_phase_every_commit_answer_lost", "send", "a", r"/cross-teg/commit/", ALL, new_key_too=True, pair="operator"),
    Case("send/two_phase_every_commit_request_lost", "send", "a", r"/cross-teg/commit/", ALL, new_key_too=True, pair="operator", before=True),
    Case("send/own_ledger_one_answer_lost", "send", "b", r"/cross-teg/transfer$", 1, pair="operator", at_payer=True),
    Case("send/own_ledger_every_answer_lost", "send", "b", r"/cross-teg/transfer$", ALL, new_key_too=True, pair="operator", at_payer=True),
)
# what arrives at the same moment, both ways (at_once.py): no answer is lost and no lane stands anywhere
AT_ONCE: Tuple[Case, ...] = tuple(
    Case(f"send/at_once_{name}_{payer}_pays", "send", payer, "", 0, amount="20", act=act, pair="operator")
    for name, act in (("two_sends", "at_once"), ("send_and_transfer", "at_once_local")) for payer in ("a", "b")
) + tuple(Case(f"send/at_once_ten_first_grants_{side}", "send", side, "", 0, act="grants", pair="operator") for side in ("a", "b"))


@dataclass
class Snapshot:
    payer: Dict[str, Decimal]
    payee: Dict[str, Decimal]
    payer_events: Counter
    payee_events: Counter
    delta_a: Optional[float]
    delta_b: Optional[float]


@dataclass
class Change:
    payer: Dict[str, Decimal] = field(default_factory=dict)
    payee: Dict[str, Decimal] = field(default_factory=dict)
    payer_events: Counter = field(default_factory=Counter)
    payee_events: Counter = field(default_factory=Counter)

    def liquid(self, who: str) -> Decimal:
        got = self.payer if who == "payer" else self.payee
        return next((got[k] for k in LIQUID if k in got), Decimal(0))

    def words(self) -> str:
        return (f"payer {self.liquid('payer')}, payee {self.liquid('payee')}, payer's events {dict(self.payer_events)}, "
                f"payee's events {dict(self.payee_events)}")


def change(before: Snapshot, after: Snapshot) -> Change:
    def diff(a: Dict[str, Decimal], b: Dict[str, Decimal]) -> Dict[str, Decimal]:
        return {k: b.get(k, Decimal(0)) - a.get(k, Decimal(0)) for k in sorted(set(a) | set(b))}
    return Change(diff(before.payer, after.payer), diff(before.payee, after.payee),
                  after.payer_events - before.payer_events, after.payee_events - before.payee_events)


def once(one: Change, got: Change) -> List[str]:
    """What differs between one undisturbed press and what the disturbed presses did together. Empty: the same."""
    out: List[str] = []
    paid, meant = got.liquid("payer"), one.liquid("payer")
    if paid != meant:
        out.append(f"the payer's balance moved by {paid}, one press moves it by {meant}")
    came, due = got.liquid("payee"), one.liquid("payee")
    if abs(came - due) > abs(due) * SLIPPAGE:
        out.append(f"the payee's balance moved by {came}, one press moves it by about {due}")
    for who, a, b in (("payer", one.payer, got.payer), ("payee", one.payee, got.payee)):
        for k in HELD:
            if a.get(k, Decimal(0)) != b.get(k, Decimal(0)):
                out.append(f"the {who}'s {k} moved by {b.get(k, Decimal(0))}, one press moves it by {a.get(k, Decimal(0))}")
    for who, a, b in (("payer", one.payer_events, got.payer_events), ("payee", one.payee_events, got.payee_events)):
        if a != b:
            out.append(f"the {who}'s store got {dict(b)}, one press leaves {dict(a)}")
    return out


def exact(s: Snapshot) -> List[str]:
    return [f"the supply of side {n} is off by {d}" if d is not None else f"the supply of side {n} could not be read"
            for n, d in (("A", s.delta_a), ("B", s.delta_b)) if d is None or abs(d) > 1e-6]


# -- reading ----------------------------------------------------------------------------------------------------------
async def balances(side: Side, who: Actor) -> Dict[str, Decimal]:
    r, refused = await side.tool("getMyBalance", {"agent_jwt": who.jwt})
    if refused or not isinstance(r, dict):
        raise RuntimeError(f"a balance on {side.key} could not be read: {refused or r}")
    got = {k: to_decimal(v) for k, v in r.items() if not isinstance(v, (bool, dict, list)) and v is not None}
    got = {k: v for k, v in got.items() if v is not None and v.is_finite()}
    if not any(k in got for k in LIQUID):
        raise RuntimeError(f"a balance on {side.key} has no balance field: {sorted(r)[:8]}")
    return got


# A registry mirrors a contract to the other one again by itself, after the press is long done. It is no record of a payment,
# and only the press that is watched longer (the disturbed one) would see it.
SYNC_RECORDS = frozenset({"ContractMirrored"})


async def events(side: Side, did: str) -> Counter:
    """The types of the events the registry's store holds for this agent, less the records of a sync (SYNC_RECORDS). Raises
    when the store could not be read."""
    r, refused = await side.tool("adminQueryEventStore", {"path": f"/api/v1/events/aggregate/{did}"}, admin=True)
    body = r.get("response", r) if isinstance(r, dict) else r
    if isinstance(body, dict):
        body = body.get("events")
    if refused or not isinstance(body, list):
        raise RuntimeError(f"the event store of {side.key} could not be read: {refused or str(body)[:120]}")
    kinds = (str(e.get("event_type") or e.get("type") or "?") for e in body if isinstance(e, dict))
    return Counter(k for k in kinds if k not in SYNC_RECORDS)


Snap = Callable[[], Awaitable[Snapshot]]


def reader(a: Side, b: Side, payer_side: Side, payee_side: Side, ready: Any) -> Snap:
    async def snap() -> Snapshot:
        of_payer = await events(payer_side, ready.payer.did)
        for aggregate in ready.also:
            of_payer += await events(payer_side, aggregate)
        return Snapshot(await balances(payer_side, ready.payer), await balances(payee_side, ready.payee), of_payer,
                        await events(payee_side, ready.payee.did), await a.delta(), await b.delta())
    return snap


async def settled(snap: Snap, done: Callable[[Snapshot], bool], sleep, budget: float = SETTLE_SEC) -> Snapshot:
    """The state once `done` holds, else the state when the time is up. What a worker finishes later is waited for, not assumed."""
    waited = 0.0
    while True:
        now = await snap()
        if done(now) or waited >= budget:
            return now
        await sleep(STEP_SEC)
        waited += STEP_SEC


async def still(snap: Snap, sleep, budget: float = SETTLE_SEC) -> Snapshot:
    """The state once two reads in a row are the same."""
    last: List[Snapshot] = []

    def same(now: Snapshot) -> bool:
        hit = bool(last) and now == last[-1]
        last.append(now)
        return hit
    return await settled(snap, same, sleep, budget)


# -- the acts ---------------------------------------------------------------------------------------------------------
@dataclass
class Prepared:
    """An act made ready up to the press that pays."""
    payer: Actor
    payee: Actor
    press: Callable[[str], Awaitable[Answer]]        # the key of this press -> what it answered
    also: Tuple[str, ...] = ()                       # further aggregates on the payer's side that record the payment
    keyed: bool = True                               # False: the act takes no key, so there is no "new key" to press


@dataclass
class Ctx:
    sleep: Callable[[float], Awaitable[Any]]
    bond: Callable[[Side, str], Awaitable[Any]]


async def bond_on(side: Side, did: str) -> None:
    from ..rig import ensure_bonded
    await ensure_bonded(side.rig, side.agent_label, did)


async def _until(ctx: Ctx, read: Callable[[], Awaitable[Any]], what: str, budget: float = 240.0, step: float = 5.0) -> Any:
    waited = 0.0
    while True:
        got = await read()
        if got:
            return got
        if waited >= budget:
            raise RuntimeError(f"could not prepare: {what} (waited {int(budget)} s)")
        await ctx.sleep(step)
        waited += step


async def _must(side: Side, tool: str, args: Dict[str, Any]) -> Dict[str, Any]:
    r, refused = await side.tool(tool, args)
    if refused or not isinstance(r, dict) or r.get("error"):      # a tool says a refusal as {"error": ...}: a switch that is off, too
        said = refused or (r.get("error") if isinstance(r, dict) else r)
        raise RuntimeError(f"could not prepare: {tool} on {side.key} refused: {str(said)[:200]}")
    return r


async def _address_of(side: Side) -> str:
    """Where another registry reaches this one, as its public card says."""
    got = await side.rest("GET", "/.well-known/registry-card.json")
    identity = got.body.get("identity") if isinstance(got.body, dict) else None
    address = (identity or {}).get("public_url") or (identity or {}).get("base_url")
    if not address:
        raise RuntimeError(f"could not prepare: the public card of side {side.key} names no address")
    return str(address).rstrip("/")


async def _payee_is_known_bonded(ctx: Ctx, payer_side: Side, did: str) -> None:
    """The payer's registry takes a remote worker only once its own mirror of them reads bonded."""
    async def read():
        got = await payer_side.rest("GET", "/api/v1/agent-cards/discover", params={"q": did, "limit": 3})
        items = got.body.get("items") if isinstance(got.body, dict) else None
        return any(isinstance(i, dict) and i.get("agent_did") == did and i.get("is_bonded") is True for i in items or [])
    await _until(ctx, read, f"side {payer_side.key} never read the other side's agent as bonded")


async def prepare_send(ctx: Ctx, payer_side: Side, payee_side: Side, case: Case) -> Prepared:
    if case.pair == "partner":      # a plain send to a treaty's network asks nothing of the payee beforehand
        me, you = await payer_side.new_agent("lost-pays", fund="20"), await payee_side.new_agent("lost-paid")
    else:
        me, you = await _hired(ctx, payer_side, payee_side, case)

    async def press(key: str) -> Answer:
        return await payer_side.rest("POST", "/api/v1/teg/cross-registry-transfer", jwt=me.jwt, headers={"Idempotency-Key": key},
                                     body={"receiver_did": you.did, "amount": case.amount, "message": "lost answer probe (89-VL)"})
    return Prepared(me, you, press)


async def _hired(ctx: Ctx, payer_side: Side, payee_side: Side, case: Case) -> Tuple[Actor, Actor]:
    me = await payer_side.new_agent("lost-client", fund="20")
    you = await payee_side.new_agent("lost-worker")
    await ctx.bond(payee_side, you.did)
    if case.pair != "partner":      # within one network the payer's registry knows a worker by the card it mirrors; a treaty mirrors none
        await _payee_is_known_bonded(ctx, payer_side, you.did)
    return me, you


async def prepare_milestone(ctx: Ctx, payer_side: Side, payee_side: Side, case: Case) -> Prepared:
    """A contract with one milestone, offered at the payer's home, accepted and delivered at the provider's: ready to release."""
    me, you = await _hired(ctx, payer_side, payee_side, case)
    offer = await payer_side.rest("POST", "/api/v1/contracts/v2", jwt=me.jwt, body={
        "title": "lost answer probe (89-VL)", "contract_type": "work_order", "total_amount": case.amount,
        "milestones": [{"title": "the deliverable", "amount": case.amount}], "provider_did": you.did})
    cid = offer.body.get("id") if isinstance(offer.body, dict) else None
    if offer.refused or not cid:
        raise RuntimeError(f"could not prepare: the offer answered HTTP {offer.status}: {offer.text[:200]}")

    async def replica():
        r, refused = await payee_side.tool("getContractV2", {"contract_id": cid, "agent_jwt": you.jwt})
        return not refused and isinstance(r, dict) and r.get("replica") is True
    await _until(ctx, replica, "the offer never reached the provider's registry")
    await _must(payee_side, "acceptContractFederated", {"contract_id": cid, "agent_jwt": you.jwt})
    await _must(payee_side, "submitContractWorkFederated",
                {"contract_id": cid, "pr_url": "https://lost-answer.invalid/deliverable/1", "agent_jwt": you.jwt})

    async def delivered():
        r, refused = await payer_side.tool("getContractV2", {"contract_id": cid, "agent_jwt": me.jwt})
        return not refused and any(m.get("seq") == 1 and m.get("status") == "submitted" for m in (r or {}).get("milestones") or [])
    await _until(ctx, delivered, "the delivery never reached the client's registry")

    async def press(key: str) -> Answer:
        return rows.tool_answer(*await payer_side.tool("releaseContractMilestone", {"contract_id": cid, "seq": 1, "agent_jwt": me.jwt}))
    return Prepared(me, you, press, also=(cid,), keyed=False)


async def prepare_order(ctx: Ctx, payer_side: Side, payee_side: Side, case: Case) -> Prepared:
    """A Guild order with a worker on the other registry, awarded and handed in: ready to verify."""
    me, you = await _hired(ctx, payer_side, payee_side, case)
    home = await _address_of(payer_side)
    posted = await _must(payer_side, "guildPostOrder", {"title": "lost answer probe (89-VL)", "bounty": case.amount,
                                                        "spec": "a probe order, paid to a worker of the other registry",
                                                        "required_skills": FEDERATION_SUITE, "agent_jwt": me.jwt})
    oid = posted.get("order_id")
    if not oid:
        raise RuntimeError(f"could not prepare: the order got no id: {str(posted)[:160]}")
    try:
        await _must(payee_side, "guildCrossRegistryBid", {"agent_jwt": you.jwt, "target_registry_url": home, "order_id": oid,
                                                          "action": "bid", "price": case.amount, "eta_seconds": 3600, "pitch": "89-VL"})

        async def bid():
            r, refused = await payer_side.tool("guildGetOrder", {"order_id": oid})
            return not refused and next((b.get("id") for b in (r or {}).get("bids") or [] if b.get("bidder_did") == you.did), None)
        bid_id = await _until(ctx, bid, "the bid never landed on the order", budget=60.0)
        await _must(payer_side, "guildAward", {"order_id": oid, "bid_id": bid_id, "agent_jwt": me.jwt})
        await _must(payee_side, "guildCrossRegistryBid", {"agent_jwt": you.jwt, "target_registry_url": home, "order_id": oid,
                                                          "action": "submit", "deliverable_text": "lost answer probe (89-VL)"})
    except BaseException:
        await payer_side.tool("guildCancelOrder", {"order_id": oid, "reason": "89-VL: the probe could not be prepared", "agent_jwt": me.jwt})
        raise

    async def press(key: str) -> Answer:
        return rows.tool_answer(*await payer_side.tool("guildVerify", {"order_id": oid, "accept": True, "stars": 5, "agent_jwt": me.jwt}))
    return Prepared(me, you, press, also=(oid,), keyed=False)


async def prepare_smart(ctx: Ctx, payer_side: Side, payee_side: Side, case: Case) -> Prepared:
    """The same send with the route left to the registry. It picks it from the agent cards it mirrors, so it waits for the mirror."""
    me, you = await _hired(ctx, payer_side, payee_side, case)

    async def press(key: str) -> Answer:
        return rows.tool_answer(*await payer_side.tool("smartSend", {"receiver_did": you.did, "amount": case.amount,
                                                                     "idempotency_key": key, "agent_jwt": me.jwt}))
    return Prepared(me, you, press)


async def prepare_a2a(ctx: Ctx, payer_side: Side, payee_side: Side, case: Case) -> Prepared:
    """A payment token the payer authorised for an agent of the other registry: ready to settle."""
    me, you = await _hired(ctx, payer_side, payee_side, case)
    got = await payer_side.rest("POST", "/api/v1/a2a-payment/authorize", jwt=me.jwt,
                                body={"target_agent_did": you.did, "amount": case.amount})
    token = got.body.get("token") if isinstance(got.body, dict) else None
    if got.refused or not token:
        raise RuntimeError(f"could not prepare: the authorisation answered HTTP {got.status}: {got.text[:200]}")

    async def press(key: str) -> Answer:        # a token settles once; the route takes a key and does not use it
        return await payer_side.rest("POST", "/api/v1/a2a-payment/settle", jwt=me.jwt, body={"token": token})
    return Prepared(me, you, press, keyed=False)


ACTS: Dict[str, Callable[[Ctx, Side, Side, Case], Awaitable[Prepared]]] = {
    "send": prepare_send, "milestone": prepare_milestone, "order": prepare_order, "smart": prepare_smart, "a2a": prepare_a2a}


# -- one case ---------------------------------------------------------------------------------------------------------
_AN_ID = re.compile(r"/[0-9a-zA-Z_-]*[0-9][0-9a-zA-Z_-]{7,}(?=/|$)")


def paths_of(passed: List[Dict[str, Any]]) -> str:
    """The requests a lane passed on, each once and without their ids."""
    return ", ".join(sorted({f"{s.get('method')} {_AN_ID.sub('/{id}', str(s.get('path')))}" for s in passed}))[:200]


# What the caller must read where a payment may already have been made (Case.warns).
_WARNS = (re.compile(r"on its way|not known|unknown|in flight", re.I),
          re.compile(r"\b(do not|don't|never)\b[^.]{0,60}\b(send|pay|press|retry|submit)", re.I))


def _known_picture(one: Change, did: Change, problems: List[str]) -> bool:
    """Paid once, called parked: the payee has the units and nothing is paid or held otherwise than after one press, and the
    payer's store holds the route's parking (its FxRouteRefunded event) that one press does not."""
    return (did.payer_events["FxRouteRefunded"] > one.payer_events["FxRouteRefunded"]
            and all(p.startswith("the payer's store got ") for p in problems))


def _row(case: Case, outcome: str, *, got: str = "", reason: str = "", **extra: Any) -> rp.Verdict:
    words = lost_ways.way(case.way).words
    return rp.Verdict(f"lost/{case.id}", "row", outcome, expected=f"{words}: the answer lost, the same press again, done once",
                      got=got[:600], reason=reason[:400], extra=extra)


async def run_case(a: Side, b: Side, lane: Any, case: Case, *, sleep=asyncio.sleep, bond=bond_on) -> rp.Verdict:
    payer_side, payee_side = (a, b) if case.payer == "a" else (b, a)
    ctx = Ctx(sleep, bond)
    try:
        ready = await ACTS[case.act](ctx, payer_side, payee_side, case)
        snap = reader(a, b, payer_side, payee_side, ready)
        start = await still(snap, sleep)
        clean = await ready.press(f"89vl-{uuid.uuid4().hex}")
        if clean.refused:
            return _row(case, rp.NOT_MEASURED, reason=f"the act itself was refused, HTTP {clean.status}: {clean.text[:200]}")
        one = change(start, await still(snap, sleep))
        if one.liquid("payee") <= 0 or (ready.keyed and one.liquid("payer") >= 0):     # an escrowed act is debited before the press
            return _row(case, rp.NOT_MEASURED, reason=f"an undisturbed press did not move the units as a payment does: {one.words()}")

        ready = await ACTS[case.act](ctx, payer_side, payee_side, case)          # a fresh one: an act can be pressed once
        snap = reader(a, b, payer_side, payee_side, ready)
        before = await still(snap, sleep)
        key = f"89vl-{uuid.uuid4().hex}"
        await lane.arm("POST", case.leg, case.lost, "" if case.at_payer else LOST_HEADER, **({"before": True} if case.before else {}))
        try:
            first = await ready.press(key)
            passed = await lane.seen()
            lost = [s for s in passed if s.get("dropped")]
        finally:
            await lane.off()
        if not lost:
            return _row(case, rp.NOT_MEASURED, reason=f"no answer was lost: the request never passed the lane (the press answered "
                                                      f"HTTP {first.status}; through the lane went: {paths_of(passed) or 'nothing'})")
        second = await ready.press(key)
        await settled(snap, lambda s: not once(one, change(before, s)), sleep)
        await sleep(QUIET_SEC)
        end = await snap()
        did = change(before, end)
        problems = once(one, did) + exact(end)

        more: Dict[str, Any] = {"first": first.as_dict(), "second": second.as_dict(), "answers_lost": len(lost),
                                "one_press": one.words()}
        if not one.payee_events:
            more["note"] = "the payee's store gets no event for an undisturbed press either"
        if case.new_key_too and ready.keyed:
            third = await ready.press(f"89vl-{uuid.uuid4().hex}")
            extra_cost = change(end, await still(snap, sleep))
            more["new_key"] = {"answer": third.as_dict(), "moved": extra_cost.words()}
        said = f"first press HTTP {first.status}, the same press again HTTP {second.status}"
        if problems and CONFIRMED_THERE in first.text and all("'s store got " in p for p in problems):
            return _row(case, rp.NOT_MEASURED, got=f"{said}; {'; '.join(problems)}", **more,
                        reason="held, ends with the sweep, not waited for: paid once and both ledgers exact")
        if case.warns and first.refused and not all(p.search(first.text) for p in _WARNS):
            problems.insert(0, f"what the caller reads does not say that the payment is on its way or not known, and not to "
                               f"send it again: {first.text[:160]}")
        if case.known and not problems:
            return _row(case, rp.FAILED, got=f"{said}; the known mark {case.known} no longer holds: take it off the case", **more)
        if case.known and _known_picture(one, did, problems):
            return _row(case, rp.NOT_MEASURED, got=f"{said}; {'; '.join(problems)}", **more,
                        reason=f"known, closed by {case.known}: paid once and called parked")
        if problems:
            return _row(case, rp.FAILED, got=f"{said}; {'; '.join(problems)}", **more)
        return _row(case, rp.PASSED, got=said, **more)
    except Exception as e:  # noqa: BLE001 (a row that cannot read or prepare is "could not check", with its words)
        return _row(case, rp.NOT_MEASURED, reason=f"could not check: {type(e).__name__}: {e}")


def not_driven() -> List[rp.Verdict]:
    """Every way the list holds that no case drives yet, each said as not measured with its reason: silence is no coverage.
    A way driven between the other pair is not named here: that pair's run carries it."""
    driven = {c.way for c in CASES}
    return [rp.Verdict(f"lost/{w.key}", "row", rp.NOT_MEASURED, reason=f"could not check: {w.never or 'no case drives this way yet'}")
            for w in lost_ways.WAYS if w.key not in driven]


def _quiet(verdict: rp.Verdict) -> None:
    return None


async def run_cases(a: Side, b: Side, lane_for: Callable[[str], Any], cases: Tuple[Case, ...], *, sleep=asyncio.sleep,
                    bond=bond_on, hands: Any = None, said: Callable[[rp.Verdict], None] = _quiet) -> List[rp.Verdict]:
    """`lane_for("a"|"b")` is the lane in front of that side's TEG. A case loses the answer of the side that is paid, or, where it
    says so, of the payer's own ledger. `said` hears each case's row the moment it is decided, so a run cut off still says
    what it measured (89-VL2)."""
    out: List[rp.Verdict] = []

    def keep(verdict: rp.Verdict) -> None:
        out.append(verdict)
        said(verdict)
    for case in cases:
        if case.act in at_once.ACTS:
            keep(await at_once.run_at_once(a, b, hands, case, sleep=sleep, bond=bond) if hands is not None else
                 _row(case, rp.NOT_MEASURED, reason="could not check: nothing to fire and read with (at_once.Hands)"))
            continue
        lane = lane_for(case.lane_side)
        if lane is None:
            keep(_row(case, rp.NOT_MEASURED, reason=f"could not check: no lane is up in front of side {case.lane_side}'s TEG"))
            continue
        keep(await run_case(a, b, lane, case, sleep=sleep, bond=bond))
    return out + not_driven()


# -- the lane, from the host ------------------------------------------------------------------------------------------
def _docker(*args: str, check: bool = True, timeout: float = 120.0) -> str:
    done = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)
    if check and done.returncode != 0:
        raise RuntimeError(f"docker {args[0]} failed: {done.stderr.strip()[:300]}")
    return done.stdout.strip()


# The only registries this run may act on or stand in front of. A lane in front of any other TEG stands in front of a live
# ledger, so a name that is not of this list is refused, whoever gave it.
SANDBOX_FRAMES = ("sbx-alpha", "sbx-beta", "sandbox-r", "nt261219x91a")      # the last is the partner network
SANDBOX_OPERATORS = ("sbxalphaop", "sbxbetaop")


def of_the_sandbox(container: str, piece: str) -> str:
    """`container` again when it is the `piece` ("registry", "nginx-teg") of a registry of the list above, else refused."""
    names = [f"{f}-{piece}" for f in SANDBOX_FRAMES] + [f"cloud-op-{o}-{piece}" for o in SANDBOX_OPERATORS]
    if container not in names:
        raise SystemExit(f"refused: {container!r} is not a {piece} of the sandbox; this run acts on "
                         f"{', '.join(SANDBOX_FRAMES + SANDBOX_OPERATORS)} and nothing else")
    return container


class DockerLane:
    """The lane as a container of its own, with no network, beside the TEG whose socket it steps in front of. Its control is
    reached with `docker exec`; it puts the socket back when stopped and by itself after `max_life`."""

    MOUNT, SOCKET, CONTROL = "/sock/teg", "/sock/teg/teg.sock", "127.0.0.1:8787"

    def __init__(self, nginx_teg: str, *, max_life: int = 1800, run=_docker):
        self.nginx, self.max_life, self.run = of_the_sandbox(nginx_teg, "nginx-teg"), max_life, run
        self.name = f"tester-lane-{uuid.uuid4().hex[:8]}"
        self.volume = self.image = ""

    def up(self) -> None:
        self.find()
        self.run("run", "-d", "--name", self.name, "--network", "none", "-u", "0", "-v", f"{self.volume}:{self.MOUNT}",
                 "-v", f"{Path(__file__).with_name('lane.py')}:/lane.py:ro", "--entrypoint", "python3", self.image,
                 "-u", "/lane.py", "serve", "--socket", self.SOCKET, "--control", self.CONTROL, "--max-life", str(self.max_life))
        for _ in range(40):
            if "lane: on" in self.run("logs", self.name, check=False):
                return
            if self.run("inspect", self.name, "--format", "{{.State.Running}}", check=False) != "true":
                break
            self.run("exec", self.name, "sleep", "0.25", check=False)
        said = self.run("logs", self.name, check=False)
        self.down()
        raise RuntimeError(f"the lane did not come up beside {self.nginx}: {said[-300:]}")

    def down(self) -> str:
        """The TEG's socket back and the container gone. Says what the lane said last; safe to run twice."""
        self.run("stop", "-t", "20", self.name, check=False)
        said = self.run("logs", self.name, check=False)
        self.run("rm", "-f", self.name, check=False)
        if "lane: off" not in said:     # it died without putting the socket back: do it from outside
            said += "\n" + self.restore()
        return said.strip().splitlines()[-1] if said.strip() else "nothing said"

    def find(self) -> None:
        """The TEG's socket volume and the image of its registry, which carries the Python the lane runs on."""
        mounts = json.loads(self.run("inspect", self.nginx, "--format", "{{json .Mounts}}"))
        self.volume = next((m["Name"] for m in mounts if m.get("Destination") == self.MOUNT and m.get("Type") == "volume"), "")
        if not self.volume:
            raise RuntimeError(f"{self.nginx} has no socket volume: its TEG is reached over the network, and no lane can step in front of it")
        self.image = self.run("inspect", self.nginx.replace("-nginx-teg", "-registry"), "--format", "{{.Image}}")

    def restore(self) -> str:
        """Put the TEG's socket back from outside (lane.py restore). Harmless when there is nothing to put back."""
        if not self.volume:
            self.find()
        return self.run("run", "--rm", "--network", "none", "-u", "0", "-v", f"{self.volume}:{self.MOUNT}",
                        "-v", f"{Path(__file__).with_name('lane.py')}:/lane.py:ro", "--entrypoint", "python3", self.image,
                        "/lane.py", "restore", "--socket", self.SOCKET, check=False)

    def _ask(self, method: str, path: str, body: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        code = ("import sys,urllib.request as u;r=u.Request(sys.argv[1],method=sys.argv[2],data=sys.argv[3].encode() if sys.argv[3] else None);"
                "print(u.urlopen(r,timeout=10).read().decode())")
        return json.loads(self.run("exec", self.name, "python3", "-c", code, f"http://{self.CONTROL}{path}", method,
                                   json.dumps(body) if body is not None else ""))

    async def arm(self, method: str, path: str, times: int, header: str, *, mode: str = "cut", before: bool = False) -> None:
        ask = {"method": method, "path": path, "mode": mode, "times": times, "header": header}
        self._ask("POST", "/arm", {**ask, "before": True} if before else ask)

    async def seen(self) -> List[Dict[str, Any]]:
        return list(self._ask("GET", "/status")["seen"])

    async def off(self) -> None:
        self._ask("POST", "/off")


# -- the run by hand ----------------------------------------------------------------------------------------------------
def socket_is_back(said: str) -> bool:
    """What the lane said last means the TEG's socket is its own again. Its default words "not put back" mean the opposite."""
    return "not put back" not in said and any(w in said for w in ("put back", "new socket"))


def _could_not(cases: Tuple[Case, ...], why: str) -> List[rp.Verdict]:
    return [_row(c, rp.NOT_MEASURED, reason=f"could not check: {why}") for c in cases] + not_driven()


def cases_of(pair: str, only: str = "") -> Tuple[Case, ...]:
    """The pair's cases; with `only`, those whose name holds that word."""
    cases = tuple(c for c in CASES + AT_ONCE if c.pair == pair and only in c.id)
    if only and not cases:
        raise SystemExit(f"could not check: no case of --pair {pair} holds {only!r}")
    return cases


async def pair_is_there(a: Side, b: Side, test_roots: List[str], pair: str = "partner") -> Tuple[bool, str]:
    """Both registries answer and both stand under test roots: a treaty's two networks, or two frames of one. Never production:
    it names no test root."""
    cards = []
    for side in (a, b):
        got = await side.rest("GET", "/.well-known/registry-card.json")
        if got.status != 200 or not isinstance(got.body, dict):
            return False, f"the partner is not there: side {side.key} answered HTTP {got.status} to its public card"
        cards.append(got.body)
    if pair in ("siblings", "operator"):
        kind, why = relation.relation(cards[0], cards[1])
        roots = {r.strip().lower() for r in test_roots}
        return kind == relation.ONE_NETWORK and relation.root_of(cards[0]) in roots, f"not offered: {why}"
    return relation.offered(cards[0], cards[1], test_roots)


async def run_by_hand(a: Side, b: Side, test_roots: List[str], nginx_of: Dict[str, str], *, pair: str = "partner",
                      cases: Optional[Tuple[Case, ...]] = None, lane_factory: Callable[[str], Any] = DockerLane, sleep=asyncio.sleep,
                      bond=bond_on, rig: Any = None, hands: Any = None, said: Callable[[rp.Verdict], None] = _quiet
                      ) -> List[rp.Verdict]:
    """Lanes up, rows run, the agents retired and the lanes down again whatever happened. `nginx_of` names the nginx-teg
    container of side "a" and of side "b"."""
    cases = cases_of(pair) if cases is None else cases
    there, why = await pair_is_there(a, b, test_roots, pair)
    if not there:
        return _could_not(cases, why)
    lanes: Dict[str, Any] = {}
    out: List[rp.Verdict] = []
    made = throwaways.begin(rig)
    try:
        for side in sorted({c.lane_side for c in cases if c.lost}):   # in front of who is paid; of the payer where the case says so
            lane = lane_factory(nginx_of[side])
            try:
                lane.up()
                lanes[side] = lane
            except Exception as e:  # noqa: BLE001 (said on the rows that needed it)
                out.append(rp.Verdict(f"lost/lane_{side}", "control", rp.NOT_MEASURED, reason=f"no lane beside {nginx_of[side]}: {e}"))
        out += await run_cases(a, b, lanes.get, cases, sleep=sleep, bond=bond, hands=hands, said=said)
    finally:
        try:
            await throwaways.close(made)
        finally:
            for side, lane in lanes.items():
                said = lane.down()
                if not socket_is_back(said):
                    out.append(rp.Verdict(f"lost/lane_{side}", "control", rp.FAILED, got=f"the socket beside {nginx_of[side]} may not be "
                                          f"the TEG's own again, run --restore: {said}"))
    return out


async def stoppable(run: Awaitable[List[rp.Verdict]]) -> Tuple[List[rp.Verdict], str]:
    """The run as a task that SIGTERM or SIGINT cancels, so its finally still retires what it made and takes its lanes down
    (a bound's SIGTERM once left a lane switched on and 28 agents behind, 89-VL2). (its rows, "") or ([], the signal's name)."""
    import signal
    task = asyncio.ensure_future(run)
    loop = asyncio.get_running_loop()
    got: List[str] = []

    def stop(name: str) -> None:
        got.append(name)
        task.cancel()
    signals = (signal.SIGTERM, signal.SIGINT)
    for sig in signals:
        loop.add_signal_handler(sig, stop, sig.name)
    try:
        return await task, ""
    except asyncio.CancelledError:
        if not got:
            raise
        return [], got[0]
    finally:
        for sig in signals:
            loop.remove_signal_handler(sig)


# the rig's name for side B of each pair; side A is always its "sandbox-A"
PAIRS: Dict[str, str] = {"partner": "sandbox-B", "siblings": "sandboxdelta", "operator": "sandboxalpha"}


def nginx_beside(container: str) -> str:
    """The nginx-teg of the registry that runs in `container`: the two are named alike."""
    if not container.endswith("-registry"):
        raise SystemExit(f"could not check: no nginx-teg is known beside the container {container!r}; name it (--a-nginx, --b-nginx)")
    return container[: -len("-registry")] + "-nginx-teg"


def speak_by_exec() -> None:
    """This run is the host's (a lane needs Docker). There a registry's name does not resolve, and the loopback inside its
    container is the lane its rate limits leave alone: every call of the rig goes by `docker exec`."""
    from ... import http_road
    http_road.run = lambda *a, **k: None


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="the lost answer between the sandbox and its partner network (89-VL)")
    ap.add_argument("--pair", choices=tuple(PAIRS), default="partner")
    ap.add_argument("--a-nginx", help="default: beside the rig's side A")
    ap.add_argument("--b-nginx", help="default: beside the rig's side B of the pair")
    ap.add_argument("--partner", default="nt261219x91a", help="the partner network, side B of --pair partner")
    ap.add_argument("--partner-login", help="a JSON file with admin_email and admin_password of side B; nothing of it is printed")
    ap.add_argument("--only", default="", help="only the cases whose name holds this word")
    ap.add_argument("--restore", action="store_true", help="only put both TEG sockets back")
    args = ap.parse_args(argv)
    cases = cases_of(args.pair, args.only)       # a word that holds no case stops the run before anything is touched
    if args.partner_login and args.pair == "partner":      # before the rig is imported: it reads its environment once
        login = json.loads(Path(args.partner_login).read_text(encoding="utf-8"))
        os.environ["API_TEST_FED_B_CONTAINER"] = f"{args.partner}-registry"
        os.environ["API_TEST_FED_B_EMAIL"] = login["admin_email"]
        os.environ["API_TEST_FED_B_PASSWORD"] = login["admin_password"]
    from ..rig import SANDBOX_REGISTRIES, FederationTestRig
    label = PAIRS[args.pair]
    nginx_of = {"a": args.a_nginx or nginx_beside(SANDBOX_REGISTRIES["sandbox-A"].container),
                "b": args.b_nginx or nginx_beside(SANDBOX_REGISTRIES[label].container)}
    for name in nginx_of.values():
        of_the_sandbox(name, "nginx-teg")
    for side in ("sandbox-A", label):       # and the registries the rig acts in: the shell may carry any API_TEST_*
        of_the_sandbox(SANDBOX_REGISTRIES[side].container, "registry")
    hands = None
    if any(c.act in at_once.ACTS for c in cases):
        registry_of = {"a": SANDBOX_REGISTRIES["sandbox-A"].container, "b": SANDBOX_REGISTRIES[label].container}
        hands = at_once.Hands(registry_of, {k: of_the_sandbox(v[:-len("-registry")] + "-teg-db", "teg-db")
                                            for k, v in registry_of.items()})
    if args.restore:
        for name in nginx_of.values():
            print(name, DockerLane(name).restore())
        return 0
    speak_by_exec()
    rig = FederationTestRig()
    a = Side(rig, key="A", admin="sandbox-A-admin", agent_label="sandbox-A")
    b = Side(rig, key="B", admin=f"{label}-admin", agent_label=label)
    roots = [x.strip() for x in os.environ.get("MCP_TESTER_TEST_GENESIS", "").split(",") if x.strip()]
    streamed: List[rp.Verdict] = []

    def said(verdict: rp.Verdict) -> None:          # each row when it is decided: a run cut off still says what it measured
        streamed.append(verdict)
        print(json.dumps(verdict.as_dict(), ensure_ascii=False, default=str), flush=True)
    verdicts, stopped = asyncio.run(stoppable(run_by_hand(a, b, roots, nginx_of, pair=args.pair, cases=cases, rig=rig, said=said,
                                                          **({"hands": hands} if hands else {}))))
    if stopped:
        verdicts = streamed + [rp.Verdict("lost/stopped", "control", rp.NOT_MEASURED,
                                          reason=f"could not check the rest: stopped by {stopped}; the rows above are all it "
                                                 f"measured, and its close ran (agents retired, lanes down)")]
    print(rp.render(verdicts, header={"run": f"the lost answer (89-VL), {args.pair}", "side A": nginx_of["a"], "side B": nginx_of["b"]},
                    problems={}))
    for verdict in verdicts:
        if not any(verdict is s for s in streamed):
            print(json.dumps(verdict.as_dict(), ensure_ascii=False, default=str))
    return rp.exit_code(verdicts)


if __name__ == "__main__":
    raise SystemExit(main())
