"""V0691 91-CH2 (DESIGN_91CH.md sections 6, 9 and 14): the ways out of a Guild order's dispute without a ruling.

The order's twin of services/contract_ways: `facts` gathers what services/work_ways judges, so a read and a route say the same. Every
way out of a dispute closes the dispute's record and claims the order in ONE transaction, the record's row first (`records` with
lock, then the order's row). The units move by the ways an order already has: the accept's payment and the take-back's refund."""
from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Dict, List, Mapping, Optional, Tuple

from sqlalchemy import text

from . import acceptance, contract_ways, held_payout, promise_stop, ruling_parts, work_proposals, work_ways

TEST_RAIL = "guild_work_order"
NOT_DISPUTED = "The order is not in a dispute."
# a payment of the order stopped half way: what is held may be out already, so nobody but an administrator ends it
STUCK = "A payment of this order stopped and an administrator looks at it. Nothing about it can be done from here."
_CLOCK = {"deadline_missed": "clock_deadline", "submitted_timeout": "clock_silence"}
SPLIT_VIA = "signed_split"      # what a claim and a record say of a split both sides signed


def _no(sentence: str, code: int = 409):
    return contract_ways.no(sentence, code)


async def records(db: Any, o: Mapping[str, Any], *, lock: bool = False) -> List[Dict[str, Any]]:
    """The dispute records about this order, oldest first; `lock`: before the order's own row is locked (section 9)."""
    named = str(o.get("dispute_id") or "")
    rows = (await db.execute(text(
        "SELECT id, status, ruling, ruled_at, outcome -> 'money' ->> 'kind' AS kind FROM disputes WHERE guild_order_id = :o OR "
        "(CAST(:d AS BIGINT) IS NOT NULL AND id = CAST(:d AS BIGINT)) ORDER BY id" + (" FOR UPDATE" if lock else "")),
        {"o": o["id"], "d": int(named) if named.isdigit() else None})).mappings().all()
    return [dict(r) for r in rows]


async def dispute_of(db: Any, oid: str) -> Tuple[Optional[str], bool, Optional[dt.datetime]]:
    """(who opened the dispute that stands: payer, clock_deadline or clock_silence; whether a payment stopped half way; since when),
    from the order's newest `disputed` step. An order from before those steps says neither."""
    ev = (await db.execute(text(
        "SELECT actor_did, payload, created_at FROM guild_order_events WHERE order_id = :o AND event_type = 'disputed' "
        "ORDER BY seq DESC LIMIT 1"), {"o": oid})).mappings().first()
    if ev is None:
        return None, False, None
    if ev["actor_did"] != "reaper":
        return "payer", False, ev["created_at"]
    who = _CLOCK.get((ev["payload"] or {}).get("reason"))
    return who, who is None, ev["created_at"]


async def facts(db: Any, o: Mapping[str, Any], *, steps: Tuple[str, ...] = ()) -> Tuple[work_ways.Facts, bool]:
    """(what work_ways judges, whether a payment stopped half way). `steps`: what the worker's registry says it takes, where the worker
    is on another one."""
    disputed = o["status"] == "disputed"
    who, stuck, _since = await dispute_of(db, o["id"]) if disputed else (None, False, None)
    handed = o.get("submitted_at") is not None
    status = "settling" if stuck else o["status"]       # a stopped payment takes none of the ways
    part = ("submitted" if handed else "awarded") if disputed else status
    delivery = int(o.get("delivery_no") or 1) if handed and part == "submitted" else None
    failed = delivery is not None and await acceptance.pay_refused(db, TEST_RAIL, o["id"]) is not None
    from . import work_steps
    used = disputed and (await db.execute(text(
        "SELECT 1 FROM guild_order_events WHERE order_id = :o AND event_type = 'let_go' AND payload ->> 'delivery' = :d LIMIT 1"),
        {"o": o["id"], "d": str(delivery or 0)})).first() is not None
    deadline = o.get("deadline")
    f = work_ways.Facts(
        rail=work_ways.ORDER, status=status, part_status=part, held=o["bounty"], delivery=delivery, amount=o["bounty"],
        disputed_by=who, test_failed=failed, let_go_used=used,
        date_passed=deadline is not None and deadline <= dt.datetime.now(dt.timezone.utc),
        payer_stopped=await promise_stop.payer_stopped(db, o["poster_did"]),
        elsewhere="worker" if (o.get("worker_home_registry") or o.get("cross_root")) else None, elsewhere_steps=steps,
        can_date=work_steps.time_runs(work_steps.ORDER, o))
    return f, stuck


async def _offered(db: Any, o: Mapping[str, Any], recs: List[Dict[str, Any]], steps: Tuple[str, ...] = ()
                   ) -> Tuple[work_ways.Facts, Dict[str, Dict[str, Any]]]:
    """(facts, ways) of an order whose dispute a side wants to end: 409 where there is no dispute, it is ruled, or a payment stopped."""
    if o["status"] != "disputed":
        raise _no(NOT_DISPUTED)
    contract_ways.refuse_ruled(recs, (await dispute_of(db, o["id"]))[2])
    f, stuck = await facts(db, o, steps=steps)
    if stuck:
        raise _no(STUCK)
    return f, work_ways.ways(f)


async def pay_asked(db: Any, o: Mapping[str, Any], recs: List[Dict[str, Any]], *, delivery: int) -> None:
    """Whether the poster may pay this delivery after all; 409 with the reason where not."""
    f, offer = await _offered(db, o, recs)
    pay = offer["payer"].get("pay")
    if pay is None:
        raise _no("The agreed test failed, so this delivery is not paid." if f.test_failed
                  else "The poster cannot commit units at the moment." if f.payer_stopped
                  else "Nothing was handed in, so there is nothing to pay." if f.delivery is None
                  else "This cannot be paid now.")
    if pay["delivery"] != delivery:
        raise _no("A newer delivery came. Look at it first.")


async def paid_before(db: Any, o: Mapping[str, Any], delivery: int) -> bool:
    """Whether this delivery was paid after all already and waits again, its payment not having gone through: the same act finishes it."""
    return (o["status"] == "submitted" and int(o.get("delivery_no") or 1) == delivery and (await db.execute(text(
        "SELECT 1 FROM guild_order_events WHERE order_id = :o AND event_type = 'pay_after_all' AND payload ->> 'delivery' = :d LIMIT 1"),
        {"o": o["id"], "d": str(delivery)})).first() is not None)


async def _close(db: Any, recs: List[Dict[str, Any]], *, kind: str, by: str, oid: str) -> List[Any]:
    """Close every open record of this order's disputes, in the caller's transaction. Returns them for contract_ways.told."""
    from agentvault_registry.crud import crud_disputes
    closed = []
    for r in recs:
        if r["status"] != "CLOSED":
            row = await crud_disputes.close_alone(db, int(r["id"]), money={"kind": kind, "guild_order_id": oid, "by": by})
            if row is not None:
                closed.append(row)
    return closed


async def locked(db: Any, oid: str) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """(the order, its records), both held until the caller's transaction ends: the records first."""
    from agentvault_registry.routers import guild
    recs = await records(db, await guild._load(db, oid), lock=True)
    await guild._lock_order(db, oid)
    return await guild._load(db, oid), recs


async def leave_for_payment(db: Any, oid: str, *, delivery: int, actor: str) -> List[Any]:
    """In the transaction that claims the payment, before the claim: asked again under the locks, the record closes and the order is
    handed in again, so the claim takes it as at an accept. A payment that does not go through leaves it handed in."""
    from agentvault_registry.routers import guild
    o, recs = await locked(db, oid)
    await pay_asked(db, o, recs, delivery=delivery)
    took = await db.execute(text(
        "UPDATE guild_work_orders SET status = 'submitted', dispute_id = NULL, again_by = NULL, again_until = now() "
        "WHERE id = :o AND status = 'disputed'"), {"o": oid})
    if getattr(took, "rowcount", 0) == 0:
        raise _no(NOT_DISPUTED)
    closed = await _close(db, recs, kind="pay_after_all", by="payer", oid=oid)
    await guild._audit(db, oid, await guild._next_seq(db, oid), "pay_after_all", actor, {"delivery": delivery})
    return closed


async def let_go(db: Any, oid: str, *, side: str, actor: str, until: Any, steps: Tuple[str, ...] = ()
                 ) -> Tuple[str, List[Any], Optional[dt.datetime]]:
    """The side the dispute protects lets it go, in the caller's transaction: the order is handed in again, or in work where nothing was
    handed in, and the record closes. A poster that stayed silent has its days anew from now. Returns (the status, the closed records,
    the new date named)."""
    from agentvault_registry.routers import guild
    o, recs = await locked(db, oid)
    f, offer = await _offered(db, o, recs, steps)
    way = offer[side].get("let_go")
    if way is None:
        raise _no("This delivery was let go once already." if f.let_go_used else "Only the side the dispute protects can let it go.")
    if side != "payer" and until is not None:
        raise _no("Only the poster names a new date.", 422)
    named = ruling_parts.named_until(until, dt.datetime.now(dt.timezone.utc))
    if way["needs_until"] and named is None:
        raise _no("The date has passed: name a new one (`until`).", 422)
    if named is not None and o.get("deadline") is not None and named < o["deadline"]:
        raise _no("The new date cannot lie before the one that stands.", 422)
    handed = o.get("submitted_at") is not None
    status = "submitted" if handed else "awarded"
    took = await db.execute(text(
        "UPDATE guild_work_orders SET status = :s, dispute_id = NULL, again_by = NULL, "
        "again_until = CASE WHEN CAST(:h AS BOOLEAN) THEN now() ELSE NULL END, deadline = COALESCE(CAST(:d AS TIMESTAMPTZ), deadline) "
        "WHERE id = :o AND status = 'disputed'"), {"o": oid, "s": status, "h": handed, "d": named})
    if getattr(took, "rowcount", 0) == 0:
        raise _no(NOT_DISPUTED)
    closed = await _close(db, recs, kind="let_go", by=side, oid=oid)
    await guild._audit(db, oid, await guild._next_seq(db, oid), "let_go", actor,
                       {"delivery": f.delivery or 0, "by": side, **({"until": named.isoformat()} if named else {})})
    return status, closed, named


async def leave_for_return(db: Any, oid: str, *, steps: Tuple[str, ...] = ()) -> List[Any]:
    """In the transaction that claims the refund, before the claim: whether the worker may give this work back, asked under the locks;
    the record of a dispute closes."""
    o, recs = await locked(db, oid)
    if o["status"] == "disputed":
        contract_ways.refuse_ruled(recs, (await dispute_of(db, oid))[2])
    f, stuck = await facts(db, o, steps=steps)
    if stuck:
        raise _no(STUCK)
    if "give_back" not in work_ways.ways(f)["worker"]:
        raise _no("The work can be given back while it is in work or in a dispute.")
    return await _close(db, recs, kind="given_back", by="worker", oid=oid) if o["status"] == "disputed" else []


# ── a split both sides sign (DESIGN_91CH.md sections 6 and 9; services/work_proposals) ──────────────

async def read(db: Any, o: Mapping[str, Any], *, steps: Optional[Tuple[str, ...]] = None) -> Dict[str, Any]:
    """`proposals` and `ways` of an order, for its two sides and those who rule (DESIGN section 14.3): what the routes would say at this
    moment. `steps`: what the asking registry takes, where the worker's own registry asks; None: the worker's home is asked."""
    from . import work_steps
    offer, ruled, stopped = work_ways.nothing(), False, False
    live = o["status"] in ("awarded", "submitted", "disputed")
    if live:
        recs = await records(db, o)
        ruled = o["status"] == "disputed" and contract_ways.is_ruled(recs, (await dispute_of(db, o["id"]))[2])
        if steps is None:
            home = o.get("worker_home_registry")
            steps = (await work_steps.steps_for_read([home])).get(str(home), ()) if home else ()
        f, stuck = await facts(db, o, steps=steps)
        stopped = f.payer_stopped
        if not (ruled or stuck or await held_payout.read(db, o["id"]) is not None):
            offer = work_ways.ways(f)
    ended = "ruled" if ruled else None if live else "ended"
    return {"proposals": await work_proposals.listing(db, TEST_RAIL, o["id"], ended=ended, stopped=stopped,
                                                      dated=lambda _r: work_steps.time_runs(work_steps.ORDER, o)), "ways": offer}


async def ended_as(db: Any, o: Mapping[str, Any]) -> Optional[str]:
    """How an ended order ended: paid, decided (a ruling), both (a split both signed), given_back, taken_back (the units went back to the
    poster otherwise); None while it has not ended."""
    status = o.get("status")
    if status == "resolved":
        return "decided"
    if status not in ("settled", "cancelled", "expired"):
        return None
    row = (await db.execute(text(
        "SELECT payload FROM guild_order_events WHERE order_id = :o AND event_type = :e ORDER BY seq DESC LIMIT 1"),
        {"o": o["id"], "e": "settled" if status == "settled" else "cancelled"})).first()
    said = (held_payout.doc(row[0]) if row is not None else None) or {}
    if status == "settled":
        return "both" if said.get("resolution") == "signed_split" else "decided" if said.get("resolution") else "paid"
    return "given_back" if said.get("given_back") else "taken_back"


async def split_now(db: Any, o: Mapping[str, Any], recs: List[Dict[str, Any]], *, side: str, steps: Tuple[str, ...] = ()) -> None:
    """Whether this side may propose or sign a split of this order now; 409 with the reason where not."""
    if o["status"] not in ("awarded", "submitted", "disputed"):
        raise _no(f"Order is {o['status']}: nothing is left to divide.")
    if o["status"] == "disputed":
        contract_ways.refuse_ruled(recs, (await dispute_of(db, o["id"]))[2])
    f, stuck = await facts(db, o, steps=steps)
    if stuck or await held_payout.read(db, o["id"]) is not None:
        raise _no(STUCK)
    if not work_ways.may_split(work_ways.ways(f)[side]):
        raise _no("The poster cannot commit units at the moment." if side == "payer" and f.payer_stopped
                  else "An order in work takes no split: nothing was handed in, and the worker can give it back." if o["status"] == "awarded"
                  else "This order takes no proposal from your side now.")


async def propose(db: Any, oid: str, *, side: str, actor: str, kind: str, terms: Any, words: Optional[str],
                  permit_id: Optional[int] = None, steps: Tuple[str, ...] = ()) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """A side proposes a split, in the caller's transaction. Returns (the order, the proposal as a read shows it)."""
    from agentvault_registry.routers import guild
    if kind == work_ways.DATE:
        return await _propose_date(db, oid, side=side, actor=actor, terms=terms, words=words, permit_id=permit_id)
    if kind != work_ways.SPLIT:
        raise _no('This registry takes a proposal of `kind` "split" or "date".', 422)
    if side == "payer" and not steps:
        steps = await worker_steps(db, await guild._load(db, oid))
    o, recs = await locked(db, oid)
    await split_now(db, o, recs, side=side, steps=steps)
    made = await work_proposals.propose(db, TEST_RAIL, oid, side=side, by=actor, terms=terms, words=words,
                                        held=await _still_held(db, o), permit_id=permit_id)
    await guild._audit(db, oid, await guild._next_seq(db, oid), "proposed", actor, {"number": made["number"], "kind": kind, "by": side})
    return o, made


async def _propose_date(db: Any, oid: str, *, side: str, actor: str, terms: Any, words: Optional[str],
                        permit_id: Optional[int]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """The worker asks for a later date: asked here what the poster's "more time" asks, so none waits that cannot be given."""
    from agentvault_registry.routers import guild
    from . import work_steps
    if side != "worker":
        raise _no("Only the worker asks for a later date: the poster gives more time.", 403)
    o, _recs = await locked(db, oid)
    clean = work_proposals.date_terms(terms, part=False)
    await work_steps.check_time(db, work_steps.ORDER, oid, None, until=work_proposals.date_of({"terms": clean}), row=o)
    made = await work_proposals.propose(db, TEST_RAIL, oid, side=side, by=actor, terms=clean, words=words, held=None,
                                        kind=work_ways.DATE, permit_id=permit_id)
    await guild._audit(db, oid, await guild._next_seq(db, oid), "proposed", actor,
                       {"number": made["number"], "kind": work_ways.DATE, "by": side})
    return o, made


async def sign_date(db: Any, oid: str, number: int, *, digest: str, side: str, actor: str
                    ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """The poster's signature of a later date, in the caller's transaction: the date holds from now, and nothing moves. Returns (the
    order, the proposal). The same signature again answers as the first did."""
    from agentvault_registry.routers import guild
    from . import work_steps
    o, _recs = await locked(db, oid)
    row = await work_proposals.read_one(db, TEST_RAIL, oid, number, lock=True)
    if not work_proposals.signed_again(row, side=side, digest=digest):
        await work_proposals.to_sign(db, TEST_RAIL, oid, number, digest, None, side=side)
        done = await work_steps.more_time(db, work_steps.ORDER, oid, None, until=work_proposals.date_of(row), row=o)
        await work_proposals.answer(db, row, "signed", actor)
        await guild._audit(db, oid, await guild._next_seq(db, oid), "more_time", actor, {"until": done["until"], "proposal": number})
    return o, await work_proposals.read_proposal(db, TEST_RAIL, oid, number)


async def worker_steps(db: Any, o: Mapping[str, Any]) -> Tuple[str, ...]:
    """What the registry of a worker elsewhere takes, for the poster's proposal: refused where it takes none. () for a worker here."""
    from . import work_steps
    home = o.get("worker_home_registry") or o.get("cross_root")
    if not home:
        return ()
    steps = await work_steps.home_steps(db, o.get("worker_home_registry"))
    if work_ways.PROPOSALS_STEP not in steps:
        raise _no("The worker is on another registry, which takes no proposal yet. Nothing was sent.")
    return steps


async def answer(db: Any, oid: str, number: int, *, side: str, actor: str, said: str, words: Optional[str] = None) -> None:
    """The other side declines the proposal (`said` 'declined'), or its maker takes it back ('taken_back'). Nothing moves."""
    from agentvault_registry.routers import guild
    await locked(db, oid)
    act = work_proposals.decline if said == "declined" else work_proposals.take_back
    await act(db, TEST_RAIL, oid, number, side=side, by=actor)
    await guild._audit(db, oid, await guild._next_seq(db, oid), f"proposal_{said}", actor,
                       {"number": number, "by": side, **({"words": words} if words else {})})


async def claim_of_split(db: Any, oid: str) -> Optional[Dict[str, Any]]:
    """What the order's newest claim of a split says, or None."""
    row = (await db.execute(text(
        "SELECT payload FROM guild_order_events WHERE order_id = :o AND event_type = 'resolving' ORDER BY seq DESC LIMIT 1"),
        {"o": oid})).first()
    return None if row is None else held_payout.doc(row[0])


async def _still_held(db: Any, o: Mapping[str, Any]) -> Decimal:
    from agentvault_registry.services import guild_settlement as gs
    try:
        return await gs.still_held(db, dict(o))
    except gs.Waits as w:
        raise _no(w.why, w.status_code)


def worker_gets(o: Mapping[str, Any], to_worker: Decimal) -> Tuple[Decimal, Decimal]:
    """(what the worker's side is paid, the fee) of the amount a split gives the worker: the fee of an accept of that amount."""
    from agentvault_registry.routers import guild
    fee = (to_worker * Decimal(guild._order_fee_bps(o)) / Decimal(10000)).quantize(work_proposals.PLACES)
    return to_worker - fee, fee


async def split_claim(db: Any, oid: str, *, number: int, digest: str, side: str, actor: str, new_room: bool = False
                      ) -> Tuple[Dict[str, Any], Dict[str, Any], List[Any]]:
    """The second signature, in the caller's transaction: everything is asked under the locks, the order is claimed for the split
    ('resolving', owed), what each side gets is written with the claim, the record closes and the proposal reads signed. Returns (the
    order as it was, the claim for the payment, the closed records)."""
    from agentvault_registry.routers import guild
    from agentvault_registry.services import guild_cross_root as gcr, guild_settlement as gs
    from agentvault_registry.services.escrow_end import travel_waits
    o, recs = await locked(db, oid)
    await split_now(db, o, recs, side=side, steps=work_ways.FROM_HOME)     # the other side's proposal is there, so both know the step
    if await promise_stop.payer_stopped(db, o["poster_did"]):      # a proposal is a promise, not yet a right
        raise _no("The poster cannot commit units at the moment.")
    held = await _still_held(db, o)
    row = await work_proposals.to_sign(db, TEST_RAIL, oid, number, digest, held, side=side)
    to_worker, to_payer = Decimal(row["terms"]["to_worker"]), Decimal(row["terms"]["to_payer"])
    payout, fee = worker_gets(o, to_worker)
    if o.get("payee_org_id"):       # the right that bound the organization at the bid is asked again
        try:
            await guild._validate_firm_bid(db, o["worker_did"], o["payee_org_id"])
        except guild.HTTPException:
            raise _no("The worker may not act for the organization it is paid to any more.")
    payee, home = gs.payee_of(o), gs.home_of(o)
    if home and not new_room:      # with new room asked for, the caller asked this before it: that room is opened with the claim
        why = (await gcr.split_waits(db, o, payout) if gcr.crosses(o) else
               await travel_waits(db, who="worker", of=f"Guild order {oid}", what="order", payee=payee, home=home, share=payout))
        if why is not None:
            raise _no(why)
    legs = ([(payee, payout, "split_worker")] if home or gcr.crosses(o)
            else await guild._royalty_split(db, payee, payout, first="split_worker", others="split_worker_roy"))
    took = await db.execute(text(
        "UPDATE guild_work_orders SET status = 'resolving', again_by = NULL, again_until = now() WHERE id = :o AND status = :s"),
        {"o": oid, "s": o["status"]})
    if getattr(took, "rowcount", 0) == 0:
        raise _no("The order changed in this moment. Read it again.")
    signed = {"number": number, "digest": digest, "to_worker": work_ways.amount_text(to_worker),
              "to_payer": work_ways.amount_text(to_payer), "fee": work_ways.amount_text(fee),
              "legs": [[did, str(amount), name] for did, amount, name in legs if amount > 0]}
    claim = {"via": SPLIT_VIA, "from": o["status"], "worker_share": str((to_worker / held).quantize(work_proposals.PLACES)),
             "worker": str(payout), "poster": str(to_payer), "held": str(held), "stake": gs.RELEASE, "note": None, "owed": True,
             "fee": signed["fee"], "signed": signed}
    closed = await _close(db, recs, kind=SPLIT_VIA, by="both", oid=oid) if o["status"] == "disputed" else []
    await work_proposals.answer(db, row, "signed", actor)
    await guild._audit(db, oid, await guild._next_seq(db, oid), "resolving", actor, claim)
    await guild._audit(db, oid, await guild._next_seq(db, oid), "split_signed", actor,
                       {"number": number, "to_worker": signed["to_worker"], "to_payer": signed["to_payer"]})
    return o, claim, closed
