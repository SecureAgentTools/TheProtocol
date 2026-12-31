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
import time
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
from .sides import Actor, Answer, Side, to_decimal, words_of

LOST_HEADER = "X-SSL-Client-Verify: SUCCESS"     # only what came in from another registry, never the asked registry's own calls
ALL = 20                        # more lost answers than any sender asks again: the person sees it
SLIPPAGE = Decimal("0.05")      # a second payment meets the pool a little further along; paid twice differs by the whole amount
SETTLE_SEC, STEP_SEC = 120.0, 3.0
# 90-VL: a press that answers before its act reaches the ledger (Prepared.answers_first) is followed at the lane this long
LATE_SEC = 30.0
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
    waits: float = 0.0          # 90-VL: how long the run waits for what the ledger and the registry finish by themselves after
                                # the second press (0: SETTLE_SEC); the time it took stands in the row
    door: str = "teg"           # "teg": the lane stands in front of a ledger's socket. "front" (90-VL): at a registry's front door,
                                # so the answer of one registry to another is lost (HostFrontLane)

    @property
    def lane_side(self) -> str:
        """"a" or "b": in front of whose ledger (or front door) the lane stands."""
        return self.payer if self.at_payer else ("b" if self.payer == "a" else "a")

    @property
    def lane_key(self) -> str:
        """The lane this case needs: "a" or "b" for a ledger's, "a:front" or "b:front" for a registry's front door."""
        return self.lane_side if self.door == "teg" else f"{self.lane_side}:{self.door}"


_MOVE = r"/admin/fx/move$"
_ROOM = r"/admin/fx/reservation$"   # 90-VL: the partner ledger's room for one payout (services/cross_root_reservations.reserve)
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
    Case("contract_milestone/every_answer_lost", "contract_milestone", "a", _COMMIT, ALL, act="milestone", pair="siblings"),
    Case("order_payout/one_answer_lost", "order_payout", "a", _COMMIT, 1, act="order", pair="siblings"),
    Case("order_payout/every_answer_lost", "order_payout", "a", _COMMIT, ALL, act="order", pair="siblings"),
    Case("smart_send/one_answer_lost", "smart_send", "a", _COMMIT, 1, act="smart", pair="siblings", warns=True),
    Case("smart_send/every_answer_lost", "smart_send", "a", _COMMIT, ALL, new_key_too=True, act="smart", pair="siblings",
         warns=True),
    Case("a2a_payment/one_answer_lost", "a2a_payment", "a", _COMMIT, 1, act="a2a", pair="siblings"),
    Case("a2a_payment/every_answer_lost", "a2a_payment", "a", _COMMIT, ALL, act="a2a", pair="siblings"),
    Case("send/two_phase_accept_lost", "send", "a", r"/cross-teg/accept$", ALL, new_key_too=True, pair="operator"),
    Case("send/two_phase_prepare_lost", "send", "a", r"/cross-teg/prepare/", ALL, new_key_too=True, pair="operator"),
    Case("send/two_phase_one_commit_answer_lost", "send", "a", r"/cross-teg/commit/", 1, pair="operator"),
    Case("send/two_phase_every_commit_answer_lost", "send", "a", r"/cross-teg/commit/", ALL, new_key_too=True, pair="operator"),
    Case("send/two_phase_every_commit_request_lost", "send", "a", r"/cross-teg/commit/", ALL, new_key_too=True, pair="operator", before=True),
    # 90-MU point 6: every commit request lost, so the paid ledger never credits it, and an administrator has it given back
    Case("send_given_back/every_commit_request_lost_then_given_back", "send_given_back", "a", r"/cross-teg/commit/", ALL,
         pair="operator", before=True),
    Case("send_given_back/one_commit_request_lost_then_pressed", "send_given_back", "a", r"/cross-teg/commit/", 1,
         pair="operator", before=True),
    Case("send/own_ledger_one_answer_lost", "send", "b", r"/cross-teg/transfer$", 1, pair="operator", at_payer=True),
    Case("send/own_ledger_every_answer_lost", "send", "b", r"/cross-teg/transfer$", ALL, new_key_too=True, pair="operator", at_payer=True),
    # 90-VL: the award asks the partner's ledger for room; with every answer lost the award is refused and that room is given back
    # by the passes (the registry's list every 10 minutes, the ledger's own end after 10 minutes): its time stands in the row
    Case("treaty_room/one_answer_lost", "treaty_room", "a", _ROOM, 1, act="room"),
    Case("treaty_room/every_answer_lost", "treaty_room", "a", _ROOM, ALL, act="room", waits=1500.0),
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
    room: Dict[str, Decimal] = field(default_factory=dict)      # 90-VL: what the other side holds for the act (a treaty's room)


@dataclass
class Change:
    payer: Dict[str, Decimal] = field(default_factory=dict)
    payee: Dict[str, Decimal] = field(default_factory=dict)
    payer_events: Counter = field(default_factory=Counter)
    payee_events: Counter = field(default_factory=Counter)
    room: Dict[str, Decimal] = field(default_factory=dict)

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
                  after.payer_events - before.payer_events, after.payee_events - before.payee_events, diff(before.room, after.room))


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
    for k in sorted(set(one.room) | set(got.room)):        # what the other side holds: as many rooms as one press leaves
        a, b = one.room.get(k, Decimal(0)), got.room.get(k, Decimal(0))
        # 90-VL: a room's amount is the payout in the partner's unit at the rate of its moment, so it is one press's within SLIPPAGE
        # (sbx-alpha 2026-12-27: 1.035349 for the undisturbed probe, 1.035329 a minute later); two rooms differ by the whole amount
        if (abs(b - a) > abs(a) * SLIPPAGE) if k == "room_reserved" else a != b:
            out.append(f"the other side's {k} moved by {b}, one press moves it by {'about ' if k == 'room_reserved' else ''}{a}")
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
                        await events(payee_side, ready.payee.did), await a.delta(), await b.delta(),
                        await ready.observe() if ready.observe is not None else {})
    return snap


def step_for(budget: float) -> float:
    """How often a wait reads: every STEP_SEC, and for a long wait (a pass every ten minutes) 150 reads over it at most."""
    return STEP_SEC if budget <= SETTLE_SEC else max(STEP_SEC, round(budget / 150, 1))


async def settled(snap: Snap, done: Callable[[Snapshot], bool], sleep, budget: float = SETTLE_SEC) -> Snapshot:
    """The state once `done` holds, else the state when the time is up. What a worker finishes later is waited for, not assumed."""
    waited, step = 0.0, step_for(budget)
    while True:
        now = await snap()
        if done(now) or waited >= budget:
            return now
        await sleep(step)
        waited += step


async def timed(snap: Snap, done: Callable[[Snapshot], bool], sleep, budget: float, clock: Callable[[], float]
                ) -> Tuple[Snapshot, Optional[float]]:
    """As `settled`, and how many seconds it took until `done` held (None: not within the budget). 90-VL point 4: what a
    worker or a sweep finishes by itself is waited for and its time said, not assumed."""
    start = clock()
    now = await settled(snap, done, sleep, budget)
    return now, (round(clock() - start, 1) if done(now) else None)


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
    observe: Optional[Callable[[], Awaitable[Dict[str, Decimal]]]] = None   # 90-VL: what the other side holds for the act
    moves: bool = True                               # False: the press moves no units (it holds room): `observe` must change
    cleanup: Optional[Callable[[], Awaitable[Any]]] = None   # what gives back what the act still holds once it is measured
    # 90-VL: True when the press answers before its act reaches the ledger (an A2A settlement answers "settling" and pays in a
    # task of its own): the lane is read until the armed request has passed it, LATE_SEC at most, before it is switched off
    answers_first: bool = False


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


async def _bid_on_order(ctx: Ctx, payer_side: Side, payee_side: Side, case: Case) -> Tuple[Actor, Actor, str, str, str]:
    """A Guild order posted at the payer's home and a bid on it by a worker of the other registry: (poster, worker, order, bid,
    the poster's home address). The order is cancelled again when this cannot finish."""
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
    except BaseException:
        await _cancel(payer_side, me, oid, "89-VL: the probe could not be prepared")
        raise
    return me, you, oid, bid_id, home


async def _cancel(side: Side, poster: Actor, oid: str, reason: str) -> Any:
    return await side.tool("guildCancelOrder", {"order_id": oid, "reason": reason, "agent_jwt": poster.jwt})


async def prepare_order(ctx: Ctx, payer_side: Side, payee_side: Side, case: Case) -> Prepared:
    """A Guild order with a worker on the other registry, awarded and handed in: ready to verify."""
    me, you, oid, bid_id, home = await _bid_on_order(ctx, payer_side, payee_side, case)
    try:
        await _must(payer_side, "guildAward", {"order_id": oid, "bid_id": bid_id, "agent_jwt": me.jwt})
        await _must(payee_side, "guildCrossRegistryBid", {"agent_jwt": you.jwt, "target_registry_url": home, "order_id": oid,
                                                          "action": "submit", "deliverable_text": "lost answer probe (89-VL)"})
    except BaseException:
        await _cancel(payer_side, me, oid, "89-VL: the probe could not be prepared")
        raise

    async def press(key: str) -> Answer:
        return rows.tool_answer(*await payer_side.tool("guildVerify", {"order_id": oid, "accept": True, "stars": 5, "agent_jwt": me.jwt}))
    return Prepared(me, you, press, also=(oid,), keyed=False)


async def _trust_domain_of(side: Side) -> str:
    got = await side.rest("GET", "/.well-known/registry-card.json")
    td = ((got.body.get("identity") or {}) if isinstance(got.body, dict) else {}).get("trust_domain")
    if not td:
        raise RuntimeError(f"could not prepare: the public card of side {side.key} names no trust domain")
    return str(td).strip().lower()


async def room_held(holder: Side, for_frame: str, payee_did: str) -> Dict[str, Decimal]:
    """What the holder's ledger keeps open for payouts to this payee from that frame, as its administrators' partners page says:
    {"room_open": how many reservations, "room_reserved": their amounts}. Raises when the page does not say it."""
    got = await holder.rest("GET", "/api/v1/admin/federation/partners")
    if got.refused or not isinstance(got.body, dict):
        raise RuntimeError(f"the partners page of side {holder.key} answered HTTP {got.status}: {got.text[:160]}")
    frames = [f for t in got.body.get("opt_ins") or [] if isinstance(t, dict) for f in t.get("frames") or [] if isinstance(f, dict)]
    inbound = next((f.get("inbound") for f in frames if str(f.get("trust_domain") or "").strip().lower() == for_frame), None)
    if not isinstance(inbound, dict) or not isinstance(inbound.get("open"), list):
        why = (inbound or {}).get("error") if isinstance(inbound, dict) else "no entry for that frame"
        raise RuntimeError(f"the room side {holder.key} holds for {for_frame} could not be read: {why}")
    mine = [o for o in inbound["open"] if isinstance(o, dict) and o.get("payee_did") == payee_did]
    return {"room_open": Decimal(len(mine)),
            "room_reserved": sum((to_decimal(o.get("amount")) or Decimal(0) for o in mine), Decimal(0))}


async def prepare_room(ctx: Ctx, payer_side: Side, payee_side: Side, case: Case) -> Prepared:
    """90-VL: a Guild order across a treaty with a bid from the partner's worker: the award asks the partner's ledger to hold room for
    its payout (services/cross_root_reservations.reserve). No units move at the award, so what is measured is that room: one award
    holds it once, and what a lost answer left there is given back."""
    me, you, oid, bid_id, home = await _bid_on_order(ctx, payer_side, payee_side, case)
    frame = await _trust_domain_of(payer_side)

    async def press(key: str) -> Answer:
        return rows.tool_answer(*await payer_side.tool("guildAward", {"order_id": oid, "bid_id": bid_id, "agent_jwt": me.jwt}))

    async def observe() -> Dict[str, Decimal]:
        return await room_held(payee_side, frame, you.did)

    async def cleanup() -> Any:
        """An order never awarded is cancelled; an awarded one cannot be before its deadline, so it is handed in and paid, which
        ends its room the usual way."""
        got, refused = await payer_side.tool("guildGetOrder", {"order_id": oid})
        # the route answers {"order": {...}, "bids": [...], ...} (routers/guild.py, order detail): the status is the order's
        order = got.get("order") if isinstance(got, dict) else None
        state = order.get("status") if isinstance(order, dict) else None
        if refused or state is None:
            return got, refused or "the order could not be read"
        if state == "open":
            return await _cancel(payer_side, me, oid, "90-VL: the probe is measured")
        if state == "awarded":
            _, refused = await payee_side.tool("guildCrossRegistryBid", {"agent_jwt": you.jwt, "target_registry_url": home,
                                                                         "order_id": oid, "action": "submit",
                                                                         "deliverable_text": "room probe (90-VL)"})
            if refused:
                return None, refused
        if state in ("awarded", "submitted"):
            return await payer_side.tool("guildVerify", {"order_id": oid, "accept": True, "stars": 5, "agent_jwt": me.jwt})
        return got, None
    return Prepared(me, you, press, also=(oid,), keyed=False, observe=observe, moves=False, cleanup=cleanup)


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
    # the route marks the token settling and answers; the transfer runs after the answer (routers/a2a_payment.settle_payment)
    return Prepared(me, you, press, keyed=False, answers_first=True)


ACTS: Dict[str, Callable[[Ctx, Side, Side, Case], Awaitable[Prepared]]] = {
    "send": prepare_send, "milestone": prepare_milestone, "order": prepare_order, "smart": prepare_smart, "a2a": prepare_a2a,
    "room": prepare_room}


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
    payer's store holds the route's parking that one press does not (its FxRouteDeadLettered event, or FxRouteRefunded from an
    older side)."""
    def parked(change: Change) -> int:
        return change.payer_events["FxRouteDeadLettered"] + change.payer_events["FxRouteRefunded"]
    return parked(did) > parked(one) and all(p.startswith("the payer's store got ") for p in problems)


def _row(case: Case, outcome: str, *, got: str = "", reason: str = "", **extra: Any) -> rp.Verdict:
    words = lost_ways.way(case.way).words
    meant = GIVEN_BACK_MEANT if case.way == "send_given_back" else "the answer lost, the same press again, done once"
    return rp.Verdict(f"lost/{case.id}", "row", outcome, expected=f"{words}: {meant}",
                      got=got[:600], reason=reason[:400], extra=extra)


async def _tidy(ready: Optional["Prepared"]) -> str:
    """Give back what a measured act still holds (Prepared.cleanup): "" when done or nothing to do, else what was left."""
    if ready is None or ready.cleanup is None:
        return ""
    try:
        got = await ready.cleanup()
    except Exception as e:  # noqa: BLE001 - said in the row: something may be held behind
        return f"{type(e).__name__}: {e}"[:300]
    refused = got[1] if isinstance(got, tuple) and len(got) == 2 else None
    return f"refused: {str(refused)[:300]}" if refused else ""


def _keep(row: rp.Verdict, ready: "Prepared", left: str) -> rp.Verdict:
    """90-VL: the act first, its agents last: a probe that could not be given back keeps the agents that can still end it (an
    awarded order needs its poster, and its worker to hand in). The run's close leaves them alone (throwaways.kept) and the
    row names them with what they hold, so that somebody can end it by hand."""
    why = f"its probe could not be given back ({left[:160]})"
    for actor in (ready.payer, ready.payee):
        throwaways.kept(actor.did, why)
    row.extra["kept"] = {"holds": list(ready.also), "payer": ready.payer.did, "payee": ready.payee.did, "left": left[:300]}
    named = f"kept, not retired: the payer {ready.payer.did} and the payee {ready.payee.did}" + (
        f", for {', '.join(ready.also)}" if ready.also else "")
    row.reason = (row.reason + "; " if row.reason else "") + named
    return row


# -- 90-MU point 6: a send given back by an administrator ---------------------------------------------------------------
GIVEN_BACK_MEANT = ("commit requests lost, the administrator's press: given back once where the paid ledger never credited it, "
                    "nothing taken back where it arrived; a second press gives nothing")
GIVEN_BACK_REASON = "MCP tester (90-MU point 6): its own send, every commit request lost on the way"
_TRANSFER_ID = re.compile(r"transfer_id=([0-9A-Za-z_-]{8,})")


def give_back_path(transfer_id: str) -> str:
    return f"/api/v1/teg/open-transfers/{transfer_id}/return"


def back_problems(sent: Change, back: Change, again: Change, one: Optional[Change] = None) -> List[str]:
    """What is wrong after the administrator's press, or nothing: `sent` the send's own move (before it, to after it), `back`
    from before the send to after the first press, `again` what the second press moved. Given back (`one` None): the payer
    exactly where it stood, the payee untouched, nothing left held. Arrived (`one` the undisturbed press): paid once, as one
    press pays. Either way the second press moves nothing."""
    out: List[str] = []
    if one is not None:
        out += [f"after the press on a send that arrived: {p}" for p in once(one, back)]
    elif sent.liquid("payer") >= 0:
        out.append(f"the send whose commit was lost did not debit the payer ({sent.liquid('payer')}), so nothing was given back")
    if one is not None:
        pass
    elif back.liquid("payer") != 0:
        out.append(f"after the give-back the payer's balance stands {back.liquid('payer')} from before the send, not 0")
    if one is None and back.liquid("payee") != 0:
        out.append(f"after the give-back the payee's balance stands {back.liquid('payee')} from before the send, not 0")
    for k in (HELD if one is None else ()):
        if back.payer.get(k, Decimal(0)) != 0:
            out.append(f"after the give-back the payer's {k} stands {back.payer[k]} from before the send")
    if again.liquid("payer") != 0 or again.liquid("payee") != 0:
        out.append(f"the second press moved the payer by {again.liquid('payer')} and the payee by {again.liquid('payee')}")
    return out


async def _given_back(ctx: Ctx, a: Side, b: Side, lane: Any, case: Case, payer_side: Side, payee_side: Side,
                      measured: List[Prepared], sleep, one: Change) -> rp.Verdict:
    """90-MU point 6 (routers/teg_integration.open_transfer_return; the ledger's coordinator.return_refused and the paid
    ledger's refuse_for_good): a send whose every commit request the lane drops is debited at the payer and never credited.
    The lane stays armed while the administrator presses the give-back, so the coordinator cannot get a commit through first;
    the paid ledger's "never" passes it (it drops only commits). The units are back with the payer once, the payee untouched,
    and the same press again gives nothing; both ledgers stay exact. The transfer id is the one the send's own answer names
    (a list of open sends shows one only after an hour)."""
    ready = await ACTS[case.act](ctx, payer_side, payee_side, case)
    measured.append(ready)
    snap = reader(a, b, payer_side, payee_side, ready)
    before = await still(snap, sleep)
    await lane.arm("POST", case.leg, case.lost, LOST_HEADER, before=True)
    back, tid = None, None
    try:
        first = await ready.press(f"89vl-{uuid.uuid4().hex}")
        lost = [s for s in await lane.seen() if s.get("dropped")]
        found = _TRANSFER_ID.search(first.text or "")
        tid = found.group(1) if found else (str((first.body or {}).get("transfer_id") or "") if isinstance(first.body, dict) else "") or None
        if lost and tid:
            sent = change(before, await snap())
            back = await payer_side.rest("POST", give_back_path(tid), body={"reason": GIVEN_BACK_REASON})
    finally:
        await lane.off()
    if not lost:
        return _row(case, rp.NOT_MEASURED, reason=f"no commit request was lost: the send answered HTTP {first.status}")
    if not tid:
        return _row(case, rp.NOT_MEASURED, reason=f"the send's answer names no transfer id to give back (HTTP {first.status}: "
                                                  f"{first.text[:160]})")
    outcome = (back.body or {}).get("outcome") if back is not None and back.status == 200 and isinstance(back.body, dict) else None
    if outcome not in ("returned", "arrived"):
        status = back.status if back is not None else -1
        words = back.text[:200] if back is not None else "no answer"
        if status == 409 and sent.liquid("payer") < 0:       # the ledger debited it: such a send is open, or ended and says how
            return _row(case, rp.FAILED, got=f"the payer was debited {sent.liquid('payer')} and the give-back of {tid} answered 409: "
                                             f"{words}", first=first.as_dict())
        return _row(case, rp.NOT_MEASURED, reason=f"the give-back of {tid} answered HTTP {status}: {words}")
    arrived = outcome == "arrived"
    middle = await still(snap, sleep)
    second = await payer_side.rest("POST", give_back_path(tid), body={"reason": GIVEN_BACK_REASON})   # pressed again: the same answer
    await sleep(QUIET_SEC)
    end = await snap()
    problems = back_problems(sent, change(before, middle), change(middle, end), one if arrived else None) + exact(end)
    if not arrived:
        measured.remove(ready)                   # given back by the press itself: nothing for the tidy to do
    said = (f"the send answered HTTP {first.status} with {len(lost)} commit request(s) lost; the administrator's press answered "
            f"{outcome}, the same press again HTTP {second.status} {words_of(second.body) if second.body else second.text}"[:400])
    more = {"transfer_id": tid, "first": first.as_dict(), "give_back": back.as_dict(), "again": second.as_dict(),
            "sent": sent.words()}
    if problems:
        return _row(case, rp.FAILED, got=f"{said}; {'; '.join(problems)}", **more)
    if arrived and case.lost == ALL:
        return _row(case, rp.NOT_MEASURED, reason=f"the paid ledger had credited it after all, so nothing was given back "
                                                  f"(paid once): {said}", **more)
    return _row(case, rp.PASSED, got=said, **more)


async def run_case(a: Side, b: Side, lane: Any, case: Case, *, sleep=asyncio.sleep, bond=bond_on,
                   clock: Callable[[], float] = time.monotonic, max_wait: Optional[float] = None) -> rp.Verdict:
    measured: List[Prepared] = []
    row = await _run_case(a, b, lane, case, sleep=sleep, bond=bond, clock=clock, max_wait=max_wait, measured=measured)
    for ready in measured:
        left = await _tidy(ready)
        if left:
            row.extra["not_given_back"] = left
            row.reason = (row.reason + "; " if row.reason else "") + f"the probe could not be given back: {left}"[:200]
            _keep(row, ready, left)
    return row


async def _run_case(a: Side, b: Side, lane: Any, case: Case, *, sleep, bond, clock, max_wait, measured: List["Prepared"]) -> rp.Verdict:
    payer_side, payee_side = (a, b) if case.payer == "a" else (b, a)
    ctx = Ctx(sleep, bond)
    try:
        ready = await ACTS[case.act](ctx, payer_side, payee_side, case)
        measured.append(ready)
        snap = reader(a, b, payer_side, payee_side, ready)
        start = await still(snap, sleep)
        clean = await ready.press(f"89vl-{uuid.uuid4().hex}")
        if clean.refused:
            return _row(case, rp.NOT_MEASURED, reason=f"the act itself was refused, HTTP {clean.status}: {clean.text[:200]}")
        one = change(start, await still(snap, sleep))
        if ready.moves and (one.liquid("payee") <= 0 or (ready.keyed and one.liquid("payer") >= 0)):  # an escrowed act is debited before
            return _row(case, rp.NOT_MEASURED, reason=f"an undisturbed press did not move the units as a payment does: {one.words()}")
        if not ready.moves and (one.room.get("room_open") != 1 or one.room.get("room_reserved", Decimal(0)) <= 0):
            return _row(case, rp.NOT_MEASURED, reason=f"an undisturbed press did not hold room once on the other side: "
                                                      f"{ {k: str(v) for k, v in one.room.items()} }")
        measured.remove(ready)
        left = await _tidy(ready)                # the undisturbed one is given back before the disturbed one is measured
        if left:
            return _keep(_row(case, rp.NOT_MEASURED, reason=f"the undisturbed probe could not be given back: {left}"), ready, left)
        if case.way == "send_given_back":
            return await _given_back(ctx, a, b, lane, case, payer_side, payee_side, measured, sleep, one)

        ready = await ACTS[case.act](ctx, payer_side, payee_side, case)          # a fresh one: an act can be pressed once
        measured.append(ready)
        snap = reader(a, b, payer_side, payee_side, ready)
        before = await still(snap, sleep)
        key = f"89vl-{uuid.uuid4().hex}"
        await lane.arm("POST", case.leg, case.lost, "" if case.at_payer else LOST_HEADER, **({"before": True} if case.before else {}))
        try:
            first = await ready.press(key)
            passed = await lane.seen()
            lost = [s for s in passed if s.get("dropped")]
            followed = 0.0
            while ready.answers_first and not lost and not first.refused and followed < LATE_SEC:
                await sleep(STEP_SEC)
                followed += STEP_SEC
                passed = await lane.seen()
                lost = [s for s in passed if s.get("dropped")]
        finally:
            await lane.off()
        if not lost:
            return _row(case, rp.NOT_MEASURED, reason=f"no answer was lost: the request never passed the lane (the press answered "
                                                      f"HTTP {first.status}; through the lane went: {paths_of(passed) or 'nothing'}"
                                                      + (f", followed {int(followed)} s after the answer" if ready.answers_first else "")
                                                      + ")")
        second = await ready.press(key)
        budget = min(case.waits or SETTLE_SEC, max_wait) if max_wait else (case.waits or SETTLE_SEC)
        _, took = await timed(snap, lambda s: not once(one, change(before, s)), sleep, budget, clock)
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
        more["settled_after_s"] = took
        more["waited_up_to_s"] = budget
        more["read_every_s"] = step_for(budget)
        said = (f"first press HTTP {first.status}, the same press again HTTP {second.status}; "
                + (f"done once {took} s after the second press" if took is not None else f"not done once within {int(budget)} s"))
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
                    bond=bond_on, hands: Any = None, said: Callable[[rp.Verdict], None] = _quiet,
                    max_wait: Optional[float] = None, clock: Callable[[], float] = time.monotonic) -> List[rp.Verdict]:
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
        lane = lane_for(case.lane_key)
        if lane is None:
            where = f"side {case.lane_side}'s TEG" if case.door == "teg" else f"side {case.lane_side}'s front door"
            keep(_row(case, rp.NOT_MEASURED, reason=f"could not check: no lane is up in front of {where}"))
            continue
        keep(await run_case(a, b, lane, case, sleep=sleep, bond=bond, max_wait=max_wait, clock=clock))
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
        if self.run("inspect", self.name, "--format", "{{.State.Running}}", check=False).strip() != "true":
            raise RuntimeError(f"the lane {self.name} is gone: it puts the socket back by itself after {self.max_life} s "
                               f"(--lane-life), and the run went on longer")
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


def _nsenter(pid: str, *args: str, timeout: float = 60.0) -> str:
    """A command of this host run inside the network namespace of process `pid` (a registry container's), nothing else of it."""
    done = subprocess.run(["nsenter", "-t", pid, "-n", *args], capture_output=True, text=True, timeout=timeout)
    if done.returncode != 0:
        raise RuntimeError(f"nsenter failed: {done.stderr.strip()[:300]}")
    return done.stdout.strip()


class HostFrontLane:
    """90-VL: the lane at a registry's front door (lane.py front), a process of this host that stands in the registry container's
    own network namespace and nowhere else. A registry is reached over TCP, so one NAT rule of that namespace brings the
    connections arriving at its port to the lane, which passes them on over the namespace's loopback. The rule goes when the lane
    is stopped, on a signal and by itself after `max_life`; `restore` takes it away from outside. Its control is a unix socket in
    a folder only root may open. Never the host's own tables: the lane refuses to run in the host's namespace."""

    PORT, LISTEN = 8000, 18787

    def __init__(self, registry: str, *, max_life: int = 1800, run=_docker, spawn=subprocess.Popen, ns=_nsenter,
                 sleep=None):
        import time
        self.registry, self.max_life = of_the_sandbox(registry, "registry"), max_life
        self.run, self.spawn, self.ns, self.sleep = run, spawn, ns, sleep or time.sleep
        self.proc: Any = None
        self.folder = self.log = self.control = ""

    def pid(self) -> str:
        pid = self.run("inspect", self.registry, "--format", "{{.State.Pid}}", check=False)
        if not pid.isdigit() or pid == "0":
            raise RuntimeError(f"{self.registry} is not running")
        return pid

    def command(self, pid: str) -> List[str]:
        import sys
        return ["nsenter", "-t", pid, "-n", sys.executable, "-I", "-u", str(Path(__file__).with_name("lane.py")), "front",
                "--port", str(self.PORT), "--listen", str(self.LISTEN), "--control", f"unix:{self.control}",
                "--max-life", str(self.max_life)]

    def said(self) -> str:
        try:
            return Path(self.log).read_text(encoding="utf-8", errors="replace") if self.log else ""
        except OSError:
            return ""

    def up(self) -> None:
        import tempfile
        pid = self.pid()
        self.folder = tempfile.mkdtemp(prefix="tfl", dir="/tmp")       # 0700: the control is for root alone
        self.log, self.control = f"{self.folder}/lane.log", f"{self.folder}/c.sock"
        with open(self.log, "w", encoding="utf-8") as out:
            self.proc = self.spawn(self.command(pid), stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                   start_new_session=True)
        for _ in range(60):
            if "lane: on" in self.said():
                return
            if self.proc.poll() is not None:
                break
            self.sleep(0.25)
        said = self.said()
        self.down()
        raise RuntimeError(f"the front lane did not come up in {self.registry}: {said.strip()[-300:]}")

    def down(self) -> str:
        """The rule away and the process ended. Says what the lane said last; safe to run twice."""
        if self.proc is not None and self.proc.poll() is None:
            try:
                self._ask("POST", "/stop")
            except Exception:  # noqa: BLE001 (a signal ends it as well)
                pass
            for signal_it in (None, "terminate", "kill"):
                if signal_it:
                    getattr(self.proc, signal_it)()
                try:
                    self.proc.wait(timeout=20)
                    break
                except subprocess.TimeoutExpired:
                    continue
        for _ in range(20):         # the watchdog speaks once the lane has ended, whatever ended it
            if self.proc is None or "lane: watchdog:" in self.said():
                break
            self.sleep(0.25)
        said = self.said().strip()
        last = said.splitlines()[-1] if said else "nothing said"
        if self.proc is not None and not socket_is_back(last):     # neither the lane nor its watchdog took the rule away
            last += "; " + self.restore()
        if self.folder:
            import shutil
            shutil.rmtree(self.folder, ignore_errors=True)
            self.folder = ""
        return last

    def restore(self) -> str:
        """Every front lane rule taken away in the registry's namespace (lane.py restore-front). Harmless when there is none."""
        try:
            pid = self.pid()
        except RuntimeError as e:
            return f"{e}: its namespace and any rule in it are gone with it"
        import sys
        return self.ns(pid, sys.executable, "-I", str(Path(__file__).with_name("lane.py")), "restore-front")

    def _ask(self, method: str, path: str, body: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        import socket
        data = json.dumps(body).encode() if body is not None else b""
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(10)
        try:
            s.connect(self.control)
            s.sendall(f"{method} {path} HTTP/1.1\r\nHost: lane\r\nContent-Length: {len(data)}\r\n\r\n".encode() + data)
            got = b""
            while True:
                piece = s.recv(65536)
                if not piece:
                    break
                got += piece
        finally:
            s.close()
        return json.loads(got.split(b"\r\n\r\n", 1)[1] or b"{}")

    async def arm(self, method: str, path: str, times: int, header: str, *, mode: str = "cut", before: bool = False) -> None:
        ask = {"method": method, "path": path, "mode": mode, "times": times, "header": header}
        self._ask("POST", "/arm", {**ask, "before": True} if before else ask)

    async def seen(self) -> List[Dict[str, Any]]:
        return list(self._ask("GET", "/status")["seen"])

    async def off(self) -> None:
        self._ask("POST", "/off")


# the host's queue, a fixed path of the tester's host (not a registry setting, so no environment name: config/switches.json
# declares the names the registry reads)
HEAVY_QUEUE = "/opt/theprotocol/stack/Agentvault2/scripts/suites/heavy_queue.py"
_HOLDING = re.compile(r"\b(proof|proofs|roll|rolls|rollout|release)\b", re.I)


def heavy_queue_holds() -> str:
    """What in the host's heavy queue forbids a lane now: a release or proof job, or a job whose label names a proof or a roll,
    running or waiting. "" when nothing does. A queue that cannot be read forbids it too: a lane never starts blind (90-VL)."""
    try:
        done = subprocess.run(["python3", "-I", HEAVY_QUEUE, "status", "--json"], capture_output=True, text=True, timeout=30)
        st = json.loads(done.stdout)
    except Exception as e:  # noqa: BLE001
        return f"the heavy queue could not be read ({type(e).__name__})"
    for ticket in list(st.get("running") or []) + list(st.get("waiting") or []):
        if ticket.get("class") in ("release", "proof") or _HOLDING.search(str(ticket.get("label") or "")):
            return f"{ticket.get('session')}: {ticket.get('label')} ({ticket.get('class')}, {ticket.get('state')})"
    return ""


def utc_now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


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
                      bond=bond_on, rig: Any = None, hands: Any = None, said: Callable[[rp.Verdict], None] = _quiet,
                      registry_of: Optional[Dict[str, str]] = None, front_factory: Callable[[str], Any] = HostFrontLane,
                      max_wait: Optional[float] = None) -> List[rp.Verdict]:
    """Lanes up, rows run, the agents retired and the lanes down again whatever happened. `nginx_of` names the nginx-teg
    container of side "a" and of side "b"; `registry_of` their registry containers, for a case at a front door (90-VL)."""
    cases = cases_of(pair) if cases is None else cases
    there, why = await pair_is_there(a, b, test_roots, pair)
    if not there:
        return _could_not(cases, why)
    held = heavy_queue_holds() if any(c.lost for c in cases) else ""
    if held:
        return _could_not(cases, f"no lane starts while the heavy queue holds a proof or a roll: {held}")
    lanes: Dict[str, Any] = {}
    out: List[rp.Verdict] = []
    made = throwaways.begin(rig)
    try:
        for key in sorted({c.lane_key for c in cases if c.lost}):   # in front of who is paid; of the payer where the case says so
            side, _, door = key.partition(":")
            beside = nginx_of[side] if not door else (registry_of or {}).get(side, "")
            try:
                if not beside:
                    raise RuntimeError("no registry container is named for this side")
                lane = lane_factory(beside) if not door else front_factory(beside)
                lane.up()
                lanes[key] = lane
                stamp = rp.Verdict(f"lost/lane_{key.replace(':', '_')}/up", rp.DATA, rp.PASSED,
                                   extra={"utc": utc_now(), "where": beside})
                out.append(stamp)
                said(stamp)
            except Exception as e:  # noqa: BLE001 (said on the rows that needed it)
                out.append(rp.Verdict(f"lost/lane_{key.replace(':', '_')}", "control", rp.NOT_MEASURED,
                                      reason=f"no lane {'at the front door of' if door else 'beside'} {beside or 'side ' + side}: {e}"))
        out += await run_cases(a, b, lanes.get, cases, sleep=sleep, bond=bond, hands=hands, said=said, max_wait=max_wait)
    finally:
        try:
            await throwaways.close(made)
        finally:
            for key, lane in lanes.items():
                words = lane.down()
                gone = rp.Verdict(f"lost/lane_{key.replace(':', '_')}/down", rp.DATA, rp.PASSED,
                                  extra={"utc": utc_now(), "said": str(words)[:200]})
                out.append(gone)
                said(gone)
                if not socket_is_back(words):
                    side, _, door = key.partition(":")
                    what = (f"the socket beside {nginx_of[side]} may not be the TEG's own again" if not door else
                            f"the front door of {(registry_of or {}).get(side)} may still be redirected")
                    out.append(rp.Verdict(f"lost/lane_{key.replace(':', '_')}", "control", rp.FAILED, got=f"{what}, run --restore: {words}"))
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
    ap.add_argument("--restore", action="store_true", help="only put both TEG sockets and both front doors back")
    ap.add_argument("--max-wait", type=float, default=None,
                    help="at most this many seconds for what finishes by itself after a press (a case's own wait otherwise)")
    ap.add_argument("--lane-life", type=int, default=1800,
                    help="seconds a lane stays in front of a TEG socket before it puts it back by itself; at least the run's own bound")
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
    registry_of = {"a": SANDBOX_REGISTRIES["sandbox-A"].container, "b": SANDBOX_REGISTRIES[label].container}
    hands = None
    if any(c.act in at_once.ACTS for c in cases):
        hands = at_once.Hands(registry_of, {k: of_the_sandbox(v[:-len("-registry")] + "-teg-db", "teg-db")
                                            for k, v in registry_of.items()})
    if args.restore:
        for name in nginx_of.values():
            print(name, DockerLane(name).restore())
        for name in registry_of.values():
            print(name, HostFrontLane(name).restore())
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
    def lane(nginx: str) -> DockerLane:             # a lane that outlives the run's bound, or the last cases find it gone (live, 2026-12-26)
        return DockerLane(nginx, max_life=args.lane_life)
    verdicts, stopped = asyncio.run(stoppable(run_by_hand(a, b, roots, nginx_of, pair=args.pair, cases=cases, rig=rig, said=said,
                                                          registry_of=registry_of, lane_factory=lane,
                                                          **({"hands": hands} if hands else {}),
                                                          **({"max_wait": args.max_wait} if args.max_wait else {}))))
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
