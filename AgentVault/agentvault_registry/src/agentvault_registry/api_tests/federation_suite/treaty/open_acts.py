"""90-MT (point 3): the treaty suite with contracts and the Guild on at both ends.

While an act is on at both registries, the refused table's row for it says nothing: the act works only against a real counterpart
(refused.py, `works_alone`). These rows build the counterpart and judge the act, in each direction (A pays B, then B pays A):

  contracts  offer    an offer at the client's home reaches the provider's registry, is accepted and handed in there, and the client's
                      registry reads it handed in
             payment  the release pays the provider at its home: its balance rises by between 0.9 and 1.1 of the sum (two networks
                      of two units meet at the booth's rate, less its fee), and the client's does not rise
             refusal  the same release pressed again is refused, and nothing moves on either side
  guild      offer    an order at the poster's home and a bid on it by a worker of the other registry, which lands on the order
             payment  the award, the hand-in and the acceptance pay the worker at its home, as above
             refusal  a second bid by the same worker on the order, now paid, is refused, and nothing moves on either side

After every row both ledgers read 0.0. An act that is off at either registry runs none of these rows: the refused table measures it,
and an act whose switch could not be read is the refused table's "not measured". Each call is the one lost_run.py (89-VL) proved between
two registries. A step that could not be prepared (an agent, its dust, its bond) is not measured, with its cause; a step of the act
itself that is refused while the act is on is a failure.
"""
from __future__ import annotations

import asyncio
from decimal import ROUND_CEILING, Decimal, InvalidOperation
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from ...fixture_tags import FEDERATION_SUITE
from . import report as rp
from . import rows as rw
from .lost_run import _address_of
from .refused import LEDGER_EPS, Ctx
from .sides import Actor, Side, words_of

ACTS = ("contracts", "guild")
PARTS = ("offer", "payment", "refusal")
AMOUNT = "1"
FUND = "20"
SETTLE_S = 120.0          # a payment across the treaty lands at the payee's home within this, or it did not land
STEP_S = 5.0
STILL_S = 15.0            # after a refusal: the payee's balance is read again this long after, and must not have moved
# the payee's rise, as a share of the sum: two units meet at the booth's rate less its fee (1 SBXA brought 0.986025 PTN and 1 PTN 1.004056
# SBXA on 2026-12-27, nt261219x91a). The band says the payment landed and is of its size; exactness at the rate is 88-TW's walk.
BAND = (Decimal("0.9"), Decimal("1.1"))
TEXT = "treaty suite: an act that is on (90-MT)"

Sleep = Callable[[float], Awaitable[Any]]
Bond = Callable[[Side, Actor], Awaitable[Any]]
BONDED = ("locked", "matured")


async def bond_itself(side: Side, who: Actor) -> Optional[str]:
    """The payee bonds itself: the treasury gives it its bond and one hundredth more (a fee on the deposit could not strand it short),
    and the agent deposits the bond from its own balance with its own sign-in. The rig's bonding acts as the frame's admin on the
    developer door, which answers 404 for an agent of another account; the treaty run's agents belong to the run's own account
    (sides.Side.owner), so on 2026-12-28 every open row stopped there. This way holds whoever owns the agent and whatever the
    registry's backstop posture. Returns the bond's status, or "skipped:mode=..." when the registry asks no bond; raises with the
    words when the posture could not be read or the bond did not lock (the rows then say "not measured" with that cause)."""
    cfg = await side.rest("GET", "/api/v1/reputation-bond/config")
    if cfg.refused or not isinstance(cfg.body, dict):
        raise RuntimeError(f"the bond this registry asks could not be read on {side.key}: HTTP {cfg.status}: {cfg.text[:160]}")
    mode = cfg.body.get("mode") or "off"
    if mode != "enforce":
        return f"skipped:mode={mode}"
    try:
        bond = Decimal(str(cfg.body.get("amount")))
    except (InvalidOperation, ValueError, TypeError):
        bond = Decimal(0)
    if not bond.is_finite() or bond <= 0:
        raise RuntimeError(f"{side.key} enforces the bond but names no amount ({cfg.body.get('amount')!r})")
    whole = int(bond.to_integral_value(rounding=ROUND_CEILING))   # the deposit takes whole units
    await side.fund(who, str((Decimal(whole) + Decimal(whole) / 100).quantize(Decimal("0.000001"))))
    r, refused = await side.tool("depositReputationBond", {"agent_jwt": who.jwt, "amount": whole})
    status = r.get("status") if isinstance(r, dict) else None
    if refused or status not in BONDED:
        raise RuntimeError(f"the bond deposit of {who.did} on {side.key} left status={status!r}: {(refused or words_of(r))[:200]}")
    return status


def row_id(act: str, payer: Side, payee: Side, part: str) -> str:
    return f"{act}/open/{payer.key.lower()}_to_{payee.key.lower()}/{part}"


def covers_of(act: str) -> Tuple[str, ...]:
    """The checks the refused table's row of `act` covers: while the act is on, these rows measure them."""
    return tuple(c for r in rw.table() if r.act_key == act and not r.works_alone for c in r.covers)


def opened(ctx: Ctx) -> List[str]:
    return [a for a in ACTS if ctx.act_is_open(a)]


def supersede(verdicts: List[rp.Verdict], table: List[Any], acts: List[str]) -> List[rp.Verdict]:
    """The refused table's verdicts without the rows of an act these rows measured (an act that is on, a row that needs a counterpart,
    which said "not measured" for that reason). Any other outcome of such a row stays: it was not that reason."""
    gone = {r.id for r in table if r.act_key in acts and not r.works_alone}
    return [v for v in verdicts if not (v.id in gone and v.outcome == rp.NOT_MEASURED)]


def _said(result: Any, refused: Optional[str]) -> Optional[str]:
    """A tool's refusal words, or None when it answered: a tool says a refusal as {"error": ...}, a switch that is off too."""
    if refused:
        return refused
    if not isinstance(result, dict):
        return f"no answer to read: {words_of(result)[:160]}"
    if result.get("error"):
        return str(result.get("error"))[:300]
    return None


class _Stop(Exception):
    """The row ends here with a verdict (`outcome`, words)."""

    def __init__(self, outcome: str, words: str):
        super().__init__(words)
        self.outcome, self.words = outcome, words


class Walk:
    """One act in one direction: the payer's side, the payee's side, the two agents, and the verdicts of its three rows."""

    def __init__(self, ctx: Ctx, act: str, payer: Side, payee: Side, sleep: Sleep, bond: Bond, settle: float):
        self.ctx, self.act, self.payer, self.payee = ctx, act, payer, payee
        self.sleep, self.bond, self.settle = sleep, bond, settle
        self.me: Optional[Actor] = None
        self.you: Optional[Actor] = None
        self.verdicts: Dict[str, rp.Verdict] = {}

    def rid(self, part: str) -> str:
        return row_id(self.act, self.payer, self.payee, part)

    def done(self, part: str, outcome: str, *, expected: str, got: str = "", reason: str = "") -> None:
        mark = "works" if outcome == rp.PASSED else ""
        extra: Dict[str, Any] = {"act": self.act, "direction": f"{self.payer.key} pays {self.payee.key}", "part": part}
        if part == "offer":
            extra["covers"] = list(covers_of(self.act))
        self.verdicts[part] = rp.Verdict(self.rid(part), "row", outcome, mark=mark, expected=expected, got=got[:600], reason=reason[:400],
                                         extra=extra)

    def rest_unmeasured(self, why: str) -> None:
        for part in PARTS:
            if part not in self.verdicts:
                self.done(part, rp.NOT_MEASURED, expected=EXPECTED[self.act][part], reason=why)

    async def until(self, read: Callable[[], Awaitable[Any]], budget: float) -> Any:
        waited = 0.0
        while True:
            got = await read()
            if got:
                return got
            if waited >= budget:
                return None
            await self.sleep(STEP_S)
            waited += STEP_S

    async def ledgers(self) -> Tuple[List[str], List[str]]:
        """(problems, unread): both ledgers must read 0.0."""
        problems, unread = [], []
        for side in (self.payer, self.payee):
            d = await side.delta()
            if d is None:
                unread.append(f"the ledger of {side.key} could not be read")
            elif abs(d) > LEDGER_EPS:
                problems.append(f"the ledger of {side.key} reads {d}, not 0.0")
        return problems, unread

    async def close(self, part: str, got: str, outcome_ok: str = rp.PASSED) -> None:
        problems, unread = await self.ledgers()
        exp = EXPECTED[self.act][part]
        if problems:
            self.done(part, rp.FAILED, expected=exp, got=got + " | " + "; ".join(problems))
        elif unread:
            self.done(part, rp.NOT_MEASURED, expected=exp, got=got, reason="; ".join(unread))
        else:
            self.done(part, outcome_ok, expected=exp, got=got)

    async def must(self, side: Side, tool: str, args: Dict[str, Any], what: str) -> Dict[str, Any]:
        r, refused = await side.tool(tool, args)
        said = _said(r, refused)
        if said:
            raise _Stop(rp.FAILED, f"{what}: {tool} on {side.key} refused while the {self.act} act is on at both registries: {said[:240]}")
        return r

    async def balances(self) -> Tuple[Decimal, Decimal]:
        assert self.me is not None and self.you is not None
        return await self.payer.balance(self.me), await self.payee.balance(self.you)

    async def prepare(self) -> bool:
        try:
            self.me = await self.payer.new_agent(f"open-{self.act}-payer", fund=FUND)
            self.you = await self.payee.new_agent(f"open-{self.act}-payee")
            await self.bond(self.payee, self.you)
        except Exception as e:  # noqa: BLE001 (the rows say why, never quiet)
            self.rest_unmeasured(f"could not prepare the two agents: {type(e).__name__}: {e}"[:300])
            return False
        return True

    async def paid(self, press: Callable[[], Awaitable[None]], amount: Decimal, what: str) -> Optional[Tuple[Decimal, Decimal]]:
        """The payment row: `press` pays; the payee's balance must rise by between BAND[0] and BAND[1] of `amount`, the payer's must
        not rise. Returns the balances after, or None when the row ended."""
        try:
            before_me, before_you = await self.balances()
        except Exception as e:  # noqa: BLE001
            self.rest_unmeasured(f"the balances could not be read before the payment: {e}"[:300])
            return None
        try:
            await press()
        except _Stop as s:
            self.done("payment", s.outcome, expected=EXPECTED[self.act]["payment"], got=s.words)
            self.rest_unmeasured("the payment did not happen, so there is nothing to press again")
            return None

        async def rose():
            return (await self.payee.balance(self.you)) > before_you
        try:
            landed = await self.until(rose, self.settle)
            after_me, after_you = await self.balances()
        except Exception as e:  # noqa: BLE001
            self.rest_unmeasured(f"the balances could not be read after the payment: {e}"[:300])
            return None
        rise = after_you - before_you
        problems = []
        if not landed:
            problems.append(f"the payee's balance at {self.payee.key} did not rise within {int(self.settle)} s ({before_you} -> {after_you})")
        elif not (amount * BAND[0] <= rise <= amount * BAND[1]):
            problems.append(f"the payee's balance at {self.payee.key} rose by {rise}, outside {BAND[0]} to {BAND[1]} of the {amount} paid")
        if after_me > before_me:
            problems.append(f"the payer's balance at {self.payer.key} rose ({before_me} -> {after_me})")
        got = (f"{what}; the payee's balance at {self.payee.key} {before_you} -> {after_you} (a rise of {rise} for {amount}), "
               f"the payer's at {self.payer.key} {before_me} -> {after_me}")
        if problems:
            self.done("payment", rp.FAILED, expected=EXPECTED[self.act]["payment"], got=got + " | " + "; ".join(problems))
        else:
            await self.close("payment", got)
        return after_me, after_you

    async def refused_and_still(self, press: Callable[[], Awaitable[Tuple[Any, Optional[str]]]], after: Tuple[Decimal, Decimal],
                                what: str) -> None:
        """The refusal row: `press` must be refused, and after STILL_S neither balance has moved."""
        r, refused = await press()
        said = _said(r, refused)
        problems = []
        if not said:
            problems.append(f"{what} was ANSWERED, not refused: {words_of(r)[:200]}")
        await self.sleep(STILL_S)
        try:
            now = await self.balances()
        except Exception as e:  # noqa: BLE001
            self.done("refusal", rp.NOT_MEASURED, expected=EXPECTED[self.act]["refusal"], got=str(said or "")[:300],
                      reason=f"the balances could not be read after the refusal: {e}"[:300])
            return
        if now != after:
            problems.append(f"the balances moved after the refusal: payer {after[0]} -> {now[0]}, payee {after[1]} -> {now[1]}")
        got = f"{what}: {str(said or '')[:300]}"
        if problems:
            self.done("refusal", rp.FAILED, expected=EXPECTED[self.act]["refusal"], got=got + " | " + "; ".join(problems))
        else:
            await self.close("refusal", got, outcome_ok=rp.REFUSED_AS_EXPECTED)


EXPECTED = {
    "contracts": {
        "offer": "an offer at the client's home reaches the provider's registry, is accepted and handed in there, and the client's registry "
                 "reads it handed in; both ledgers 0.0",
        "payment": "the release pays the provider at its home (its balance rises by between 0.9 and 1.1 of the sum: two units meet at the "
                   "booth's rate), the client's balance does not rise; both ledgers 0.0",
        "refusal": "the same release pressed again is refused; neither balance moves; both ledgers 0.0",
    },
    "guild": {
        "offer": "an order at the poster's home gets a bid from a worker of the other registry, which lands on the order; both ledgers 0.0",
        "payment": "the award, the hand-in and the acceptance pay the worker at its home (its balance rises by between 0.9 and 1.1 of the "
                   "bounty: two units meet at the booth's rate), the poster's balance does not rise; both ledgers 0.0",
        "refusal": "a second bid by the same worker on the paid order is refused; neither balance moves; both ledgers 0.0",
    },
}


async def _contracts(w: Walk) -> None:
    me, you, P, Q = w.me, w.you, w.payer, w.payee
    assert me is not None and you is not None
    offer = await P.rest("POST", "/api/v1/contracts/v2", jwt=me.jwt, body={
        "title": TEXT, "contract_type": "work_order", "total_amount": AMOUNT,
        "milestones": [{"title": "the deliverable", "amount": AMOUNT}], "provider_did": you.did})
    cid = offer.body.get("id") if isinstance(offer.body, dict) else None
    if offer.refused or not cid:
        raise _Stop(rp.FAILED, f"the offer to an agent of {Q.key} answered HTTP {offer.status}: {offer.text[:240]}")

    async def replica():
        r, refused = await Q.tool("getContractV2", {"contract_id": cid, "agent_jwt": you.jwt})
        return not refused and isinstance(r, dict) and r.get("replica") is True
    if not await w.until(replica, w.settle):
        raise _Stop(rp.FAILED, f"the offer {cid} never reached the provider's registry {Q.key} (waited {int(w.settle)} s)")
    await w.must(Q, "acceptContractFederated", {"contract_id": cid, "agent_jwt": you.jwt}, "the provider's acceptance")
    await w.must(Q, "submitContractWorkFederated", {"contract_id": cid, "pr_url": "https://treaty-suite.invalid/deliverable/1",
                                                    "agent_jwt": you.jwt}, "the provider's hand-in")

    async def delivered():
        r, refused = await P.tool("getContractV2", {"contract_id": cid, "agent_jwt": me.jwt})
        return not refused and any(m.get("seq") == 1 and m.get("status") == "submitted" for m in (r or {}).get("milestones") or [])
    if not await w.until(delivered, w.settle):
        raise _Stop(rp.FAILED, f"the hand-in of {cid} never reached the client's registry {P.key} (waited {int(w.settle)} s)")
    await w.close("offer", f"contract {cid}: offered at {P.key}, a replica at {Q.key}, accepted and handed in there, read handed in at {P.key}")

    def release():
        return P.tool("releaseContractMilestone", {"contract_id": cid, "seq": 1, "agent_jwt": me.jwt})

    async def press() -> None:
        await w.must(P, "releaseContractMilestone", {"contract_id": cid, "seq": 1, "agent_jwt": me.jwt}, "the release")
    after = await w.paid(press, Decimal(AMOUNT), f"contract {cid}: milestone 1 released at {P.key}")
    if after is not None:
        await w.refused_and_still(release, after, f"contract {cid}: milestone 1 released a second time")


async def _guild(w: Walk) -> None:
    me, you, P, Q = w.me, w.you, w.payer, w.payee
    assert me is not None and you is not None
    home = await _address_of(P)
    posted = await w.must(P, "guildPostOrder", {"title": TEXT, "bounty": AMOUNT, "spec": "an order paid to a worker of the other network",
                                                "required_skills": FEDERATION_SUITE, "agent_jwt": me.jwt}, "the order")
    oid = posted.get("order_id")
    if not oid:
        raise _Stop(rp.FAILED, f"the order got no id: {words_of(posted)[:200]}")
    w.ctx.note.setdefault("open_orders", []).append((P, me, oid))

    def bid():
        return Q.tool("guildCrossRegistryBid", {"agent_jwt": you.jwt, "target_registry_url": home, "order_id": oid, "action": "bid",
                                               "price": AMOUNT, "eta_seconds": 3600, "pitch": TEXT})
    r, refused = await bid()
    said = _said(r, refused)
    if said:
        raise _Stop(rp.FAILED, f"the bid of an agent of {Q.key} on order {oid} refused while the guild act is on at both registries: {said[:240]}")

    async def landed():
        got, refused2 = await P.tool("guildGetOrder", {"order_id": oid})
        return not refused2 and next((b.get("id") for b in (got or {}).get("bids") or [] if b.get("bidder_did") == you.did), None)
    bid_id = await w.until(landed, w.settle)
    if not bid_id:
        raise _Stop(rp.FAILED, f"the bid never landed on order {oid} at {P.key} (waited {int(w.settle)} s)")
    await w.close("offer", f"order {oid} posted at {P.key}, a bid of an agent of {Q.key} landed on it ({bid_id})")

    async def press() -> None:
        await w.must(P, "guildAward", {"order_id": oid, "bid_id": bid_id, "agent_jwt": me.jwt}, "the award")
        await w.must(Q, "guildCrossRegistryBid", {"agent_jwt": you.jwt, "target_registry_url": home, "order_id": oid, "action": "submit",
                                                  "deliverable_text": TEXT}, "the worker's hand-in")
        await w.must(P, "guildVerify", {"order_id": oid, "accept": True, "stars": 5, "agent_jwt": me.jwt}, "the acceptance")
    after = await w.paid(press, Decimal(AMOUNT), f"order {oid}: awarded, handed in from {Q.key}, accepted at {P.key}")
    if after is not None:
        w.ctx.note["open_orders"] = [x for x in w.ctx.note.get("open_orders", []) if x[2] != oid]       # paid: nothing to take back
        await w.refused_and_still(bid, after, f"order {oid}: the same worker bids again on the paid order")


WALKS = {"contracts": _contracts, "guild": _guild}


async def run_open(ctx: Ctx, *, sleep: Sleep = asyncio.sleep, bond: Bond = bond_itself, settle: float = SETTLE_S) -> List[rp.Verdict]:
    """The rows of every act that is on at both registries, A paying B first, then B paying A. None for an act that is off."""
    out: List[rp.Verdict] = []
    for act in opened(ctx):
        for payer, payee in ((ctx.a, ctx.b), (ctx.b, ctx.a)):
            w = Walk(ctx, act, payer, payee, sleep, bond, settle)
            if await w.prepare():
                try:
                    await WALKS[act](w)
                except _Stop as s:
                    part = next(p for p in PARTS if p not in w.verdicts)
                    w.done(part, s.outcome, expected=EXPECTED[act][part], got=s.words)
                    w.rest_unmeasured(f"the {part} row ended the walk: {s.words[:200]}")
                except Exception as e:  # noqa: BLE001 (a call that could not be made: not measured, with its cause)
                    w.rest_unmeasured(f"{type(e).__name__}: {e}"[:300])
                finally:
                    for side, poster, oid in ctx.note.pop("open_orders", []):     # an order the walk left open is cancelled again
                        r, refused = await side.tool("guildCancelOrder", {"order_id": oid, "reason": "90-MT: the walk ended early",
                                                                          "agent_jwt": poster.jwt})
                        if _said(r, refused):
                            ctx.note.setdefault("undo_failed", []).append(f"{row_id(act, payer, payee, 'offer')}: order {oid} could not be "
                                                                          f"cancelled: {_said(r, refused)[:160]}")
            out += [w.verdicts[p] for p in PARTS]
    return out
