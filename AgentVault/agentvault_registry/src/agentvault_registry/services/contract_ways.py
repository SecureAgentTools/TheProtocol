"""V0691 91-CH2 (DESIGN_91CH.md sections 6, 9 and 14): the ways out of a contract's dispute without a ruling.

`facts` gathers what services/work_ways judges, so a read and a route say the same. Every way out of a dispute closes the dispute's record
and claims the contract in ONE transaction, the record's row first: `lock_records` then `contract_settlement.lock_contract`, then
`close_records` and the claim, one commit, and `told` after it."""
from __future__ import annotations

import datetime as dt
import json
import logging
from decimal import Decimal
from typing import Any, Dict, List, Mapping, Optional, Tuple

from fastapi import HTTPException
from sqlalchemy import text

from . import acceptance, contract_change, funds_hold, held_payout, promise_stop, ruling_parts, work_proposals, work_ways
from . import contract_settlement as cs

logger = logging.getLogger(__name__)

PART_RAIL = "contract_milestone"
IN_WORK = ("agreed", "in_progress")       # where a part's date can be moved
NOT_DISPUTED = "The contract is not in a dispute."
RULED = "This dispute is ruled. The ruling is carried out by itself once it can be."


def no(sentence: str, code: int = 409) -> HTTPException:
    return HTTPException(code, detail=sentence)


async def _records(db: Any, c: Mapping[str, Any], *, lock: bool) -> List[Dict[str, Any]]:
    """The dispute records about this contract, oldest first."""
    rows = (await db.execute(text(
        "SELECT id, status, ruling, ruled_at, complainant_did, filed_by FROM disputes WHERE contract_ref = :c OR "
        "(CAST(:l AS BIGINT) IS NOT NULL AND contract_id = CAST(:l AS BIGINT)) ORDER BY id" + (" FOR UPDATE" if lock else "")),
        {"c": c["id"], "l": c.get("legacy_ruc_id")})).mappings().all()
    return [dict(r) for r in rows]


async def read_records(db: Any, c: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """The records of this contract's disputes, for a question that claims nothing."""
    return await _records(db, c, lock=False)


async def lock_records(db: Any, c: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """Lock the records of this contract's disputes, before its own row is locked (DESIGN_91CH.md section 9)."""
    return await _records(db, c, lock=True)


def is_ruled(records: List[Dict[str, Any]], since: Optional[dt.datetime]) -> bool:
    """Whether the dispute that stands is ruled. Where the contract's record does not say when it began, any ruling counts."""
    return any(r.get("kind") != "signed_split"      # both signed it and it was not paid: no ruling, and they may agree anew
               and r["ruling"] is not None and (since is None or (r["ruled_at"] is not None and r["ruled_at"] >= since))
               for r in records)


def refuse_ruled(records: List[Dict[str, Any]], since: Optional[dt.datetime]) -> None:
    """409 once the dispute that stands is ruled: the ruling decides it, also while it waits to be carried out."""
    if is_ruled(records, since):
        raise no(RULED)


async def opened_by(db: Any, c: Mapping[str, Any]) -> Optional[str]:
    """Who opened the dispute that stands: payer, worker or clock_deadline; None where the record of the contract does not say."""
    row = (await db.execute(text(
        "SELECT actor_did FROM contract_events WHERE contract_id = :c AND event_type = 'disputed' AND seq > COALESCE("
        "(SELECT MAX(seq) FROM contract_events WHERE contract_id = :c AND event_type = ANY(:left)), 0) ORDER BY seq LIMIT 1"),
        {"c": c["id"], "left": list(ruling_parts.LEFT_DISPUTE)})).first()
    if row is None:
        return None
    if row[0] == "reaper":
        return "clock_deadline"
    return "worker" if row[0] == c.get("provider_did") else "payer"


async def open_rows(db: Any, cid: str) -> List[Dict[str, Any]]:
    rows = (await db.execute(text(
        "SELECT seq, title, amount, status, due_at, delivery_no, again_until FROM contract_milestones WHERE contract_id = :c "
        "AND status NOT IN ('released', 'cancelled') ORDER BY seq"), {"c": cid})).mappings().all()
    return [dict(r) for r in rows]


def at_hand(rows: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The part a dispute is about: one being paid, else the first rejected, else the first handed in, else the first not begun."""
    for status in ("releasing", "rejected", "submitted"):
        for r in rows:
            if r["status"] == status:
                return r
    return rows[0] if rows else None


async def facts(db: Any, c: Mapping[str, Any], *, steps: Tuple[str, ...] = ()
                ) -> Tuple[work_ways.Facts, Optional[Dict[str, Any]], Dict[str, Any]]:
    """(what work_ways judges, the part at hand, the dates if the dispute ended now). `steps`: what the provider's registry says it takes,
    where the provider is on another one."""
    from . import work_steps
    rows = await open_rows(db, c["id"])
    part = at_hand(rows)
    disputed = c["status"] == "disputed"
    since = await ruling_parts.disputed_since(db, c["id"]) if disputed else None
    dates = ruling_parts.moved(deadline=c.get("deadline"), rows=rows, staying=[r["seq"] for r in rows], since=since,
                               now=dt.datetime.now(dt.timezone.utc), until=None)
    delivery, failed, used = None, False, False
    if part is not None and part["status"] in ("submitted", "rejected"):
        delivery = int(part["delivery_no"] or 1)
        failed = await acceptance.pay_refused(db, PART_RAIL, c["id"], int(part["seq"])) is not None
    if part is not None and disputed:
        used = (await db.execute(text(
            "SELECT 1 FROM contract_events WHERE contract_id = :c AND event_type = 'let_go' AND payload ->> 'seq' = :s "
            "AND payload ->> 'delivery' = :d LIMIT 1"),
            {"c": c["id"], "s": str(int(part["seq"])), "d": str(delivery or 0)})).first() is not None
    f = work_ways.Facts(
        rail=work_ways.CONTRACT, status=c["status"], part_status=part["status"] if part else "none", held=await cs.still_held(db, c),
        seq=int(part["seq"]) if part else None, delivery=delivery, amount=part["amount"] if part else None,
        disputed_by=await opened_by(db, c) if disputed else None, test_failed=failed, date_passed=dates["needs_until"],
        later_parts=len(rows) > 1, let_go_used=used, payer_stopped=await promise_stop.payer_stopped(db, c["client_did"]),
        elsewhere="worker" if cs.provider_home(c) is not None else None, elsewhere_steps=steps, older=c.get("legacy_ruc_id") is not None,
        can_date=c["status"] in IN_WORK and any(work_steps.time_runs(work_steps.PART, {**c, "_milestone": p}) for p in rows))
    return f, part, dates


def new_deadline(dates: Mapping[str, Any], needs: bool, until: Any) -> Optional[dt.datetime]:
    """The new deadline the client names with its act: 422 where one is needed and none is given, where it cannot be one, or where it
    lies before the deadline that stands (the provider has that one)."""
    named = ruling_parts.named_until(until, dt.datetime.now(dt.timezone.utc))
    if needs and named is None:
        raise no("The deadline has passed: name a new one (`until`).", 422)
    standing = dates["deadline"]["to"]
    if named is not None and standing is not None and named < standing:
        raise no("The new deadline cannot lie before the one that stands.", 422)
    return named


def others_complaint(c: Mapping[str, Any], records: List[Dict[str, Any]], side: str) -> bool:
    """Whether a record is open that the other side filed: then neither side lets the dispute go by itself."""
    did = c.get("client_did") if side == "payer" else c.get("provider_did")
    return any(r["status"] != "CLOSED" and r["filed_by"] != "system" and r["complainant_did"] != did for r in records)


async def close_records(db: Any, records: List[Dict[str, Any]], *, kind: str, by: str, cid: str) -> List[Any]:
    """Close every open record of this contract's disputes, in the caller's transaction, which holds the contract's row. Also one that
    was filed after the caller locked `records` (one whose own step holds it closes itself: attach_record). Returns them for `told`."""
    from agentvault_registry.crud import crud_disputes
    late = (await db.execute(text("SELECT id, status FROM disputes WHERE contract_ref = :c AND status <> 'CLOSED' "
                                  "AND NOT (id = ANY(:known)) ORDER BY id FOR UPDATE SKIP LOCKED"),
                             {"c": cid, "known": [int(r["id"]) for r in records]})).mappings().all()
    closed = []
    for r in [*records, *map(dict, late)]:
        if r["status"] != "CLOSED":
            row = await crud_disputes.close_alone(db, int(r["id"]), money={"kind": kind, "contract_id": cid, "by": by})
            if row is not None:
                closed.append(row)
    return closed


async def told(closed: List[Any]) -> None:
    """After the commit: each closed record's event."""
    from agentvault_registry.crud import crud_disputes
    for d in closed:
        await crud_disputes.emit_resolved(d, "DISMISSED", ruled_by=None, now=d.ruled_at)


# the step by which a work left its dispute -> what its record says of it
_LEFT_BY = {"let_go": "let_go", "pay_after_all": "pay_after_all", "split_signed": "signed_split", "cancelled": "given_back"}
_WORK = {"guild": ("guild_work_orders", "guild_order_events", "order_id", "guild_order_id"),
         "contract": ("contracts", "contract_events", "contract_id", "contract_id")}


async def attach_record(db: Any, kind: str, ref: str, record: Any, *, step: Optional[int] = None) -> List[Any]:
    """A dispute's record is filed after the commit that says disputed, and a side may have left the dispute in between. Still disputed:
    the work carries the record's number. Else the record closes without a ruling, with the way by which the work left (returned, for
    `told` after the commit). `step`: the `disputed` step, which then names the record. The record's row is locked first, then the
    work's. Nothing is committed."""
    from agentvault_registry.crud import crud_disputes
    table, events, column, money_key = _WORK[kind]
    rid = int(str(record))
    await db.execute(text("SELECT 1 FROM disputes WHERE id = :i FOR UPDATE"), {"i": rid})
    status = (await db.execute(text(f"SELECT status FROM {table} WHERE id = :w FOR UPDATE"), {"w": ref})).scalar()
    if step is not None:
        await db.execute(text(f"UPDATE {events} SET payload = payload || CAST(:p AS JSONB) WHERE {column} = :w AND seq = :q"),
                         {"p": json.dumps({"ddr_dispute": str(rid)}), "w": ref, "q": step})
    if status == "disputed":      # a record that is still open keeps the place: this one is a further complaint beside it
        await db.execute(text(f"UPDATE {table} SET dispute_id = :d WHERE id = :w AND NOT EXISTS (SELECT 1 FROM disputes o WHERE "
                              f"CAST(o.id AS TEXT) = {table}.dispute_id AND o.status <> 'CLOSED')"), {"d": str(rid), "w": ref})
        return []
    left = (await db.execute(text(f"SELECT event_type FROM {events} WHERE {column} = :w AND event_type IN "
                                  "('let_go', 'pay_after_all', 'split_signed', 'cancelled') ORDER BY seq DESC LIMIT 1"), {"w": ref})).scalar()
    row = await crud_disputes.close_alone(db, rid, money={"kind": _LEFT_BY.get(left, "left"), money_key: ref, "by": "registry"})
    return [row] if row is not None else []


async def back_to_work(db: Any, c: Mapping[str, Any], dates: Mapping[str, Any], named: Optional[dt.datetime]) -> Dict[str, Any]:
    """The contract leaves its dispute and goes on, in the caller's transaction, which holds its row: the dates move by the days of the
    dispute, or to the new deadline named. Returns the contract as it is now."""
    cs.refuse_mirrored(c)
    deadline = c.get("deadline")
    if deadline is not None:
        deadline = named or dates["deadline"]["to"] or deadline
    started = (await db.execute(text(
        "SELECT COUNT(*) FROM contract_milestones WHERE contract_id = :c AND status NOT IN ('pending', 'cancelled')"),   # a dropped part is not work
        {"c": c["id"]})).scalar() or 0
    status = "in_progress" if started else "agreed"
    took = await db.execute(text(
        "UPDATE contracts SET status = :s, deadline = :d, updated_at = now() WHERE id = :c AND status = 'disputed'"),
        {"c": c["id"], "s": status, "d": deadline})
    if getattr(took, "rowcount", 0) == 0:
        raise no(NOT_DISPUTED)
    for d in dates["dates"]:
        await db.execute(text("UPDATE contract_milestones SET due_at = :t WHERE contract_id = :c AND seq = :s"),
                         {"c": c["id"], "s": d["seq"], "t": d["to"] if named is None else min(d["to"], named)})
    return {**c, "status": status, "deadline": deadline}


# ── pay after all, and let it go (DESIGN_91CH.md section 6) ─────────────────────────────────────�

async def _offered(db: Any, c: Mapping[str, Any], records: List[Dict[str, Any]], steps: Tuple[str, ...] = ()
                   ) -> Tuple[work_ways.Facts, Dict[str, Dict[str, Any]], Dict[str, Any]]:
    """(facts, ways, dates) of a contract whose dispute a side wants to end: 409 where there is no dispute, or it is ruled."""
    if c["status"] != "disputed":
        raise no(NOT_DISPUTED)
    refuse_ruled(records, await ruling_parts.disputed_since(db, c["id"]))
    f, _part, dates = await facts(db, c, steps=steps)
    return f, work_ways.ways(f), dates


async def pay_after_all(db: Any, c: Mapping[str, Any], records: List[Dict[str, Any]], *, seq: int, delivery: int, until: Any
                        ) -> Dict[str, Any]:
    """Whether the client may pay this delivery after all, asked under the locks before the release is claimed. Returns what `paid` needs.
    Another rejected part keeps the contract in its dispute."""
    f, offer, dates = await _offered(db, c, records)
    pay = offer["payer"].get("pay")
    if pay is None:
        raise no("The agreed test failed, so this delivery is not paid. You can still end it together." if f.test_failed
                 else "The client cannot commit units at the moment." if f.payer_stopped
                 else "Nothing was handed in, so there is nothing to pay." if f.delivery is None
                 else "This cannot be paid now.")
    if pay["seq"] != seq:
        raise no(f"The dispute is about part {pay['seq']}.")
    if pay["delivery"] != delivery:
        raise no("A newer delivery came. Look at it first.")
    goes_on = not any(r["status"] == "rejected" and int(r["seq"]) != seq for r in await open_rows(db, c["id"]))
    named = new_deadline(dates, pay["needs_until"] and goes_on, until)
    return {"goes_on": goes_on, "dates": dates, "named": named}


async def paid(db: Any, c: Mapping[str, Any], records: List[Dict[str, Any]], plan: Mapping[str, Any], *, seq: int, delivery: int,
               actor: str) -> Tuple[Dict[str, Any], List[Any]]:
    """After the claim, in its transaction: the contract leaves its dispute, unless another part is still rejected. Returns the contract
    as it is now and the records that were closed."""
    cs.refuse_mirrored(c)
    if not plan["goes_on"]:
        return dict(c), []
    now = await back_to_work(db, c, plan["dates"], plan["named"])
    closed = await close_records(db, records, kind="pay_after_all", by="payer", cid=c["id"])
    await cs.audit(db, c["id"], await cs.next_seq(db, c["id"]), "pay_after_all", actor, {"seq": seq, "delivery": delivery})
    return now, closed


async def last_part_paid(db: Any, c: Mapping[str, Any], records: List[Dict[str, Any]], *, seq: int, delivery: int, actor: str
                         ) -> Tuple[Dict[str, Any], List[Any]]:
    """An ordinary release in a dispute, after its claim: where it pays the last part that was open, nothing is left to rule about, so the
    contract goes on to complete and the record closes without a ruling. A ruling that stands is left to be carried out."""
    cs.refuse_mirrored(c)
    left = (await db.execute(text(
        "SELECT 1 FROM contract_milestones WHERE contract_id = :c AND seq <> :s AND status NOT IN ('released', 'cancelled', 'releasing') "
        "LIMIT 1"), {"c": c["id"], "s": seq})).first()
    if left is not None or is_ruled(records, await ruling_parts.disputed_since(db, c["id"])):
        return dict(c), []
    await db.execute(text("UPDATE contracts SET status = 'in_progress', updated_at = now() WHERE id = :c AND status = 'disputed'"),
                     {"c": c["id"]})
    closed = await close_records(db, records, kind="pay_after_all", by="payer", cid=c["id"])
    await cs.audit(db, c["id"], await cs.next_seq(db, c["id"]), "pay_after_all", actor, {"seq": seq, "delivery": delivery})
    return {**c, "status": "in_progress"}, closed


async def paid_before(db: Any, cid: str, seq: int, delivery: int) -> bool:
    """Whether this delivery was paid after all already and waits again, its payment not having gone through: the same act finishes it."""
    return (await db.execute(text(
        "SELECT 1 FROM contract_events e JOIN contract_milestones m ON m.contract_id = e.contract_id AND m.seq = :s "
        "WHERE e.contract_id = :c AND e.event_type = 'pay_after_all' AND e.payload ->> 'seq' = :t AND e.payload ->> 'delivery' = :d "
        "AND m.status = 'submitted' AND m.delivery_no = :n LIMIT 1"),
        {"c": cid, "s": seq, "t": str(seq), "d": str(delivery), "n": delivery})).first() is not None


async def let_go(db: Any, c: Mapping[str, Any], records: List[Dict[str, Any]], *, side: str, actor: str, until: Any,
                 steps: Tuple[str, ...]) -> Tuple[Dict[str, Any], List[Any], Optional[dt.datetime]]:
    """The side the dispute protects lets it go, in the caller's transaction, which holds the locks: every rejected part is handed in
    again, the record closes and the contract goes on. Returns (the contract now, the closed records, the new deadline named)."""
    cs.refuse_mirrored(c)
    records = await read_records(db, c)      # again, now that the work is locked: one filed a moment ago counts
    f, offer, dates = await _offered(db, c, records, steps)
    way = offer[side].get("let_go")
    if way is None:
        raise no("This delivery was let go once already." if f.let_go_used
                 else "Both sides have complained here, the provider and then the client, so neither lets it go."
                 if f.disputed_by == "worker" and f.part_status == "rejected"
                 else "Only the side the dispute protects can let it go.")
    if others_complaint(c, records, side):
        raise no("The other side has a complaint open here too, so one side does not let the dispute go by itself.")
    if side != "payer" and until is not None:
        raise no("Only the client names a new date.", 422)
    named = new_deadline(dates, way["needs_until"], until)
    await db.execute(text("UPDATE contract_milestones SET status = 'submitted' WHERE contract_id = :c AND status = 'rejected'"),
                     {"c": c["id"]})
    now = await back_to_work(db, c, dates, named)
    closed = await close_records(db, records, kind="let_go", by=side, cid=c["id"])
    await cs.audit(db, c["id"], await cs.next_seq(db, c["id"]), "let_go", actor,
                   {"seq": f.seq, "delivery": f.delivery or 0, "by": side})
    return now, closed, named


# ── a split both sides sign (DESIGN_91CH.md sections 6 and 9; services/work_proposals) ─────────────�

async def read(db: Any, c: Mapping[str, Any], *, steps: Optional[Tuple[str, ...]] = None) -> Dict[str, Any]:
    """`proposals` and `ways` of a contract held here, for its two sides and those who rule (DESIGN section 14.3): what the routes would
    say at this moment. `steps`: what the asking registry takes, where the provider's own registry asks; None: its home is asked."""
    from . import work_steps
    if cs.mirror_refusal(c) is not None:      # a contract that mirrors an order is decided on the order
        return {"proposals": [], "ways": work_ways.nothing()}
    offer, ruled, stopped = work_ways.nothing(), False, False
    live = c["status"] in ("agreed", "in_progress", "disputed")
    if live:
        records = await read_records(db, c)
        ruled = c["status"] == "disputed" and is_ruled(records, await ruling_parts.disputed_since(db, c["id"]))
        changing = await contract_change.being_set_aside(db, c["id"])      # 91-CH3: a raise: every route waits
        if steps is None:
            home = cs.provider_home(c)
            steps = (await work_steps.steps_for_read([home])).get(str(home), ()) if home else ()
        f, _part, _dates = await facts(db, c, steps=steps)
        stopped = f.payer_stopped
        if not ruled and not changing:
            offer = work_ways.ways(f)
            for side in ("payer", "worker"):
                if others_complaint(c, records, side):
                    offer[side].pop("let_go", None)
    ended = "ruled" if ruled else None if live else "ended"
    parts = {int(p["seq"]): p for p in await open_rows(db, c["id"])}

    def dated(r: Mapping[str, Any]) -> bool:
        p = parts.get(r["terms"].get("part"))
        return c["status"] in IN_WORK and p is not None and work_steps.time_runs(work_steps.PART, {**c, "_milestone": dict(p)})
    made_on = contract_change.basis(list(parts.values()), c.get("deadline"))

    def stands(r: Mapping[str, Any]) -> bool:
        return c["status"] in IN_WORK and r["terms"].get("from") == made_on
    return {"proposals": await work_proposals.listing(db, PART_RAIL, c["id"], ended=ended, stopped=stopped, dated=dated,
                                                      stands=stands), "ways": offer}


async def split_now(db: Any, c: Mapping[str, Any], records: List[Dict[str, Any]], *, side: str, steps: Tuple[str, ...] = ()) -> None:
    """Whether this side may propose or sign a split of this contract now; 409 with the reason where not."""
    if c["status"] not in ("agreed", "in_progress", "disputed"):
        raise no(f"The contract is {c['status']}: nothing is left to divide.")
    if c["status"] == "disputed":
        refuse_ruled(records, await ruling_parts.disputed_since(db, c["id"]))
    f, _part, _dates = await facts(db, c, steps=steps)
    if not work_ways.may_split(work_ways.ways(f)[side]):
        raise no("The client cannot commit units at the moment." if side == "payer" and f.payer_stopped
                 else "There is nothing to divide here.")


async def split_claim(db: Any, c: Mapping[str, Any], records: List[Dict[str, Any]], *, number: int, digest: str, side: str, by: str
                      ) -> Tuple[Dict[str, Any], List[Any]]:
    """The second signature, in the caller's transaction, which holds the records and the contract's row: the contract is claimed for
    the split, what each side gets is written down with the claim, the record closes and the proposal reads signed. Returns (what the
    claim says, for the payment; the closed records)."""
    cs.refuse_mirrored(c)
    await split_now(db, c, records, side=side, steps=work_ways.FROM_HOME)
    if await promise_stop.payer_stopped(db, c["client_did"]):     # a proposal is a promise, not yet a right
        raise no("The client cannot commit units at the moment.")
    row = await work_proposals.to_sign(db, PART_RAIL, c["id"], number, digest, await cs.still_held(db, c), side=side)
    to_worker, to_payer = Decimal(row["terms"]["to_worker"]), Decimal(row["terms"]["to_payer"])
    fee, legs = await cs.compute_release_legs(db, c, {"amount": to_worker, "seq": 0})     # parts count from 1: `m0` is the split's
    claimed = await db.execute(text(
        "UPDATE contracts SET status = 'completed', completed_at = now(), updated_at = now(), fee_charged = COALESCE(fee_charged, 0) + :f "
        "WHERE id = :c AND status = :s"), {"c": c["id"], "s": c["status"], "f": fee})
    if getattr(claimed, "rowcount", 0) == 0:
        raise no("The contract changed in this moment. Read it again.")
    signed = {"number": number, "digest": digest, "to_worker": work_ways.amount_text(to_worker),
              "to_payer": work_ways.amount_text(to_payer), "fee": work_ways.amount_text(fee),
              "legs": [[did, str(amount), name] for did, amount, name in legs]}
    await cs.claim_end(db, c["id"], "resolving", by, {"provider_amt": str(to_worker), "signed": signed})
    closed = await close_records(db, records, kind="signed_split", by="both", cid=c["id"]) if c["status"] == "disputed" else []
    await work_proposals.answer(db, row, "signed", by)
    await cs.audit(db, c["id"], await cs.next_seq(db, c["id"]), "split_signed", by,
                   {"number": number, "to_worker": signed["to_worker"], "to_payer": signed["to_payer"]})
    return signed, closed


async def pay_signed(db: Any, c: Mapping[str, Any], signed: Dict[str, Any], *, actor: str, ask_first: bool = False) -> Dict[str, Any]:
    """Pay the split both signed, after the claim is committed. EscrowError 502 where a leg is not confirmed: it stays owed, and the reaper
    or the same signature finishes it."""
    row = dict((await db.execute(text("SELECT * FROM contracts WHERE id = :c"), {"c": c["id"]})).mappings().one())
    cs.refuse_mirrored(row)
    out = await cs.resolve_split(db, row, None, actor=actor, ask_first=ask_first,
                                 provider_amt=Decimal(signed["to_worker"]), signed=signed)
    cs.webhook("contract.completed", {**c, "status": "completed"}, {"resolution": out})
    return out


async def signed_before(db: Any, c: Mapping[str, Any], number: int, digest: str, *, actor: str) -> Optional[Dict[str, Any]]:
    """For a signature that is repeated: None where proposal `number` was never signed (the signature goes on as a first one); else what it
    says, with its payment finished first where that is owed. 409 while an attempt may still be running."""
    claim = (await db.execute(text(
        "SELECT id, payload, created_at < now() - make_interval(mins => :m) AS old FROM contract_events WHERE contract_id = :c "
        "AND event_type = 'resolving' AND payload -> 'signed' ->> 'digest' = :d ORDER BY id DESC LIMIT 1"),
        {"c": c["id"], "d": digest, "m": cs.stuck_minutes()})).mappings().first()
    signed = held_payout.doc(claim["payload"])["signed"] if claim is not None else None
    if signed is None or int(signed["number"]) != number:
        return None
    after = {r[0] for r in (await db.execute(text("SELECT event_type FROM contract_events WHERE contract_id = :c AND id > :i"),
                                             {"c": c["id"], "i": claim["id"]})).all()}
    if "resolved" not in after:
        if not (claim["old"] or after & {"payout_failed", "payout_held"}):
            raise no("The split is being paid. Try again in a few minutes.")
        await funds_hold.payout_gate(db, c["client_did"], c.get("payee_did") or c["provider_did"], "contract_split")
        await pay_signed(db, c, signed, actor=actor, ask_first=True)
    return signed


async def propose(db: Any, c: Mapping[str, Any], records: List[Dict[str, Any]], *, side: str, by: str, terms: Any, words: Optional[str],
                  steps: Tuple[str, ...] = (), mandate_id: Optional[str] = None, permit_id: Optional[int] = None) -> Dict[str, Any]:
    """A side proposes a split, in the caller's transaction, which holds the records and the contract's row."""
    cs.refuse_mirrored(c)
    await split_now(db, c, records, side=side, steps=steps)
    made = await work_proposals.propose(db, PART_RAIL, c["id"], side=side, by=by, terms=terms, words=words,
                                        held=await cs.still_held(db, c), mandate_id=mandate_id, permit_id=permit_id)
    await cs.audit(db, c["id"], await cs.next_seq(db, c["id"]), "proposed", by, {"number": made["number"], "kind": work_ways.SPLIT, "by": side})
    return made


async def _part(db: Any, cid: str, seq: int) -> Dict[str, Any]:
    row = (await db.execute(text("SELECT * FROM contract_milestones WHERE contract_id = :c AND seq = :s FOR UPDATE"),
                            {"c": cid, "s": seq})).mappings().first()
    if row is None:
        raise HTTPException(404, detail="Contract milestone not found")
    return dict(row)


def _in_work(c: Mapping[str, Any]) -> None:
    if c["status"] not in IN_WORK:
        raise HTTPException(409, detail=f"Contract is {c['status']}")


async def propose_date(db: Any, c: Mapping[str, Any], *, side: str, by: str, terms: Any, words: Optional[str],
                       permit_id: Optional[int] = None) -> Dict[str, Any]:
    """The provider asks for a later date of a part, in the caller's transaction, which holds the records and the contract's row."""
    from . import work_steps
    cs.refuse_mirrored(c)
    if side != "worker":
        raise HTTPException(403, detail="Only the provider asks for a later date: the client gives more time.")
    clean = work_proposals.date_terms(terms, part=True)
    _in_work(c)
    part = await _part(db, c["id"], clean["part"])
    await work_steps.check_time(db, work_steps.PART, c["id"], clean["part"], until=work_proposals.date_of({"terms": clean}),
                                row={**c, "_milestone": part})
    made = await work_proposals.propose(db, PART_RAIL, c["id"], side=side, by=by, terms=clean, words=words, held=None,
                                        kind=work_ways.DATE, permit_id=permit_id)
    await cs.audit(db, c["id"], await cs.next_seq(db, c["id"]), "proposed", by,
                   {"number": made["number"], "kind": work_ways.DATE, "by": side, "seq": clean["part"]})
    return made


async def sign_date(db: Any, c: Mapping[str, Any], number: int, *, digest: str, side: str, by: str) -> Dict[str, Any]:
    """The client's signature of a later date, in the caller's transaction, which holds the records and the contract's row: the date
    holds from now, the later parts and the deadline move as with "more time", and nothing else does."""
    from . import work_steps
    cs.refuse_mirrored(c)
    row = await work_proposals.read_one(db, PART_RAIL, c["id"], number, lock=True)
    if not work_proposals.signed_again(row, side=side, digest=digest):
        await work_proposals.to_sign(db, PART_RAIL, c["id"], number, digest, None, side=side)
        _in_work(c)
        seq = int(row["terms"]["part"])
        part = await _part(db, c["id"], seq)
        done = await work_steps.more_time(db, work_steps.PART, c["id"], seq, until=work_proposals.date_of(row),
                                          row={**c, "_milestone": part})
        await work_proposals.answer(db, row, "signed", by)
        await cs.audit(db, c["id"], await cs.next_seq(db, c["id"]), "more_time", by,
                       {"seq": seq, "until": done["until"], "proposal": number})
    return await work_proposals.read_proposal(db, PART_RAIL, c["id"], number)


async def answer_proposal(db: Any, c: Mapping[str, Any], number: int, *, side: str, by: str, said: str, words: Optional[str] = None) -> None:
    """The other side declines the proposal (`said` 'declined'), or its maker takes it back ('taken_back'); the caller holds the locks."""
    cs.refuse_mirrored(c)
    act = work_proposals.decline if said == "declined" else work_proposals.take_back
    await act(db, PART_RAIL, c["id"], number, side=side, by=by)
    await cs.audit(db, c["id"], await cs.next_seq(db, c["id"]), f"proposal_{said}", by,
                   {"number": number, "by": side, **({"words": words} if words else {})})
