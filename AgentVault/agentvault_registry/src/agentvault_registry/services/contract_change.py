"""V0691 91-CH3: a change of a contract's parts, sums and deadline that both sides sign (a proposal of kind `terms`, DESIGN_91CH.md
section 8).

The proposal names the whole new list of the parts that are not handed in, and may name a deadline. It keeps what it was made on
(`from`), so a signature counts only while those parts, their sums and their dates stand as they were read. Handed-in and paid parts,
the two sides and the currency never change. A kept part keeps its words, so an agreed test stays with it; other words are one part
less and one more.

Units go as everywhere in a contract: the claim first, the ledger second, and the reaper asks the ledger where an answer got lost.
More units: the change is written down (`sent`), the difference is set aside under `change<n>`, then the new terms hold. Until then
no release and no end starts (contract_settlement.Standing). Fewer units: the new terms hold with the claim, and the difference is
owed to the client (`returning`) until `change_back<n>` is in the ledger. A proposal's number is used for one deposit only: where it
took nothing, the proposal has ended and the change is proposed anew."""
from __future__ import annotations

import datetime as dt
import json
import logging
import secrets
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Mapping, Optional

from fastapi import HTTPException
from sqlalchemy import text

from . import acceptance, escrow, promise_stop, spend_taken, work_proposals, work_ways
from . import contract_settlement as cs
from .escrow_end import Leg
from .payout_outcome import deposit_took_nothing

logger = logging.getLogger(__name__)

PART_RAIL = "contract_milestone"
IN_WORK = ("agreed", "in_progress")
MOST_PARTS = 50                  # as at a contract's start (routers/contracts_v2)
LONGEST = dt.timedelta(days=366)
_HAND = "{} WHERE rail = :r AND work = :w AND part = 0 AND kind = :k AND number = :n"
TERMS_MAX = 32 * 1024            # one proposal's terms as stored: the block that goes to the other registry holds 64 KB in all
TOO_LONG = "The new terms are too long: at most 32 KB with their words. Shorten the words of the new parts."
NOTHING_NEW = "Nothing would change."
CHANGED = "The work changed since this was proposed: propose again."
PASSED = "A date of this proposal has passed: propose again."
STILL = "The change is signed and its units are still being set aside. Look again in a minute."
UNKNOWN = ("The ledger gave no answer (outcome not known). The registry asks it: the new terms hold then, or not at all. "
           "Do not send it again.")
STOPPED = "The client cannot commit units at the moment."
DATES_ONLY = "With a partner network only the dates of a contract can be changed."
FORM = "`terms` names `parts`, the whole new list of the parts that are not handed in, and may name `deadline`."


class NotTaken(Exception):
    """The deposit of a raise is proven to have taken nothing. The router says it to whoever signed."""

    def __init__(self, error: BaseException, more: Decimal):
        super().__init__(str(error))
        self.error, self.more = error, more


def _no(sentence: str, code: int = 409) -> HTTPException:
    return HTTPException(code, detail=sentence)


def _iso(value: Any) -> Optional[str]:
    return value.astimezone(dt.timezone.utc).isoformat() if value is not None else None


def _amount(value: Any, what: str) -> Decimal:
    try:
        amount = Decimal(str(value))
        fine = amount.is_finite() and 0 <= amount < work_proposals.TOO_MUCH and amount == amount.quantize(work_proposals.PLACES)
    except (InvalidOperation, TypeError, ValueError):
        fine = False
    if not fine:
        raise _no(f"{what}: `amount` is a number of at least 0 with no more than ten places.", 422)
    return amount


def _date(value: Any, what: str, *, standing: Optional[str], now: dt.datetime) -> str:
    """A date the change names: a time with its zone that lies ahead, or the one that stands."""
    try:
        when = dt.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        if when.tzinfo is None:
            raise ValueError
    except (AttributeError, ValueError):
        raise _no(f"{what} is not a time with its zone. Write it as 2027-01-31T18:00:00Z.", 422)
    if _iso(when) != standing and not now < when <= now + LONGEST:
        raise _no(f"{what} lies ahead, at most a year.", 422)
    return _iso(when)


async def parts_of(db: Any, cid: str) -> List[Dict[str, Any]]:
    """Every part that is not dropped."""
    return [dict(r) for r in (await db.execute(text(
        "SELECT seq, title, terms, amount, status, due_at FROM contract_milestones WHERE contract_id = :c AND status <> 'cancelled' "
        "ORDER BY seq"), {"c": cid})).mappings().all()]


def basis(parts: List[Dict[str, Any]], deadline: Any) -> Dict[str, Any]:
    """What a change is made on: the parts that are not handed in, each with its sum and date, and the deadline."""
    return {"parts": [[int(p["seq"]), work_ways.amount_text(p["amount"]), _iso(p["due_at"])] for p in parts if p["status"] == "pending"],
            "deadline": _iso(deadline)}


def read_terms(terms: Any, *, parts: List[Dict[str, Any]], deadline: Any, crossing: bool) -> Dict[str, Any]:
    """The proposal's terms in full: every part of the new list with its words, sum and date, the deadline, and what it was made on."""
    from agentvault_registry.input_validators import validate_safe_text
    if not isinstance(terms, Mapping) or not set(terms) <= {"parts", "deadline"} or not isinstance(terms.get("parts"), list):
        raise _no(FORM, 422)
    if len(terms["parts"]) > MOST_PARTS:
        raise _no(f"A contract has at most {MOST_PARTS} parts.", 422)
    now = dt.datetime.now(dt.timezone.utc)
    open_now = {int(p["seq"]): p for p in parts if p["status"] == "pending"}
    named, seen = [], set()
    for i, item in enumerate(terms["parts"]):
        what = f"parts[{i}]"
        if not isinstance(item, Mapping) or not set(item) <= {"seq", "title", "amount", "due_at", "terms", "test"}:
            raise _no(f"{what} has `seq` (a part that stays), `title`, `amount`, `due_at`, `terms` and `test`.", 422)
        amount = work_ways.amount_text(_amount(item.get("amount"), what))
        seq = item.get("seq")
        if seq is not None:
            old = open_now.get(seq) if type(seq) is int else None
            if old is None or seq in seen:
                raise _no(f"{what}: `seq` names a part that is not handed in, once.", 422)
            seen.add(seq)
            if ("title" in item and item["title"] != old["title"]) or ("terms" in item and (item["terms"] or None) != (old["terms"] or None)) \
                    or item.get("test") is not None:
                raise _no(f"{what}: a part keeps its words and its test. For other ones leave it out and name a new part.", 422)
            due = _iso(old["due_at"])
            if item.get("due_at") is not None:
                due = _date(item["due_at"], f"{what}.due_at", standing=due, now=now)
            named.append({"seq": seq, "title": old["title"], "amount": amount, "due_at": due, "terms": old["terms"]})
            continue
        title = item.get("title")
        if not isinstance(title, str) or not title.strip():
            raise _no(f"{what}: a new part has a `title`.", 422)
        words = item.get("terms")
        if words is not None and not isinstance(words, dict):
            raise _no(f"{what}: `terms` is an object.", 422)
        part = {"title": validate_safe_text(title, "part.title")[:200], "amount": amount, "terms": words,
                "due_at": None if item.get("due_at") is None else _date(item["due_at"], f"{what}.due_at", standing=None, now=now)}
        if item.get("test") is not None:
            if acceptance.mode() == "off":
                raise _no("Agreed tests are switched off on this registry.", 403)
            problems = acceptance.check_agreement(item["test"])
            if problems:
                raise _no(f"{what}.test: " + "; ".join(problems), 422)
            part["test"] = item["test"]
        named.append(part)
    fixed = [p for p in parts if p["status"] != "pending"]
    if not named and not any(p["status"] != "released" for p in fixed):
        raise _no("At least one open part stays. To end the contract, propose a split.", 422)
    if len(fixed) + len(named) > MOST_PARTS:
        raise _no(f"A contract has at most {MOST_PARTS} parts.", 422)
    made_on = basis(parts, deadline)
    until = made_on["deadline"]
    if terms.get("deadline") is not None:
        until = _date(terms["deadline"], "deadline", standing=until, now=now)
    new = [[p.get("seq"), p["amount"], p["due_at"]] for p in named]
    if sorted(new, key=str) == sorted(made_on["parts"], key=str) and until == made_on["deadline"]:
        raise _no(NOTHING_NEW, 422)
    if crossing and sorted([p[:2] for p in new], key=str) != sorted([p[:2] for p in made_on["parts"]], key=str):
        raise _no(DATES_ONLY)      # its rooms are kept per part and amount
    out = {"parts": named, "deadline": until, "from": made_on}
    if len(json.dumps(out)) > TERMS_MAX:
        raise _no(TOO_LONG, 422)
    return out


def difference(terms: Mapping[str, Any]) -> Decimal:
    """What the change adds to the units set aside; less than 0 goes back to the client."""
    return sum((Decimal(p["amount"]) for p in terms["parts"]), Decimal(0)) - sum((Decimal(a) for _s, a, _d in terms["from"]["parts"]),
                                                                              Decimal(0))


def dates_set(terms: Mapping[str, Any]) -> List[dt.datetime]:
    """The dates the terms set anew: another date of a part, a new part's, another deadline."""
    was = {seq: due for seq, _amount, due in terms["from"]["parts"]}
    named = [p.get("due_at") for p in terms["parts"] if p.get("seq") is None or p.get("due_at") != was.get(p["seq"])]
    if terms.get("deadline") != terms["from"]["deadline"]:
        named.append(terms.get("deadline"))
    return [_when(d) for d in named if d]


async def provider_gates(db: Any, did: str) -> None:
    """As at an accept: the provider who takes on more work meets the bond gate and the enforcement gate."""
    from . import enforcement_propagation as _ep, reputation_bond as _rb
    await _rb.gate(db, did, site="contract_accept")
    await _ep.gate(db, did, site="contract_accept")


def may_change(c: Mapping[str, Any]) -> None:
    cs.refuse_mirrored(c)
    if c.get("legacy_ruc_id") is not None:
        raise _no("A contract of this older kind takes no change of terms.")
    if c["status"] not in IN_WORK:
        raise _no(f"Terms are changed while the contract is in work. It is {c['status']}.")


async def check(db: Any, c: Mapping[str, Any], terms: Any) -> Dict[str, Any]:
    """The terms as they would be proposed now, or why not. Writes nothing."""
    from . import contract_cross_root as _cx
    may_change(c)
    clean = read_terms(terms, parts=await parts_of(db, c["id"]), deadline=c.get("deadline"), crossing=bool(_cx.crossing(c)))
    await _before_the_treaty_ends(db, c["id"], clean)
    return clean


async def _before_the_treaty_ends(db: Any, cid: str, terms: Mapping[str, Any]) -> None:
    """No date the terms set lies after the end of a treaty that is winding down over a part (work_steps.treaty_end)."""
    from .work_steps import PART, stamp, treaty_end
    was = {seq: due for seq, _amount, due in terms["from"]["parts"]}
    set_now = {p["seq"]: p["due_at"] for p in terms["parts"] if p.get("seq") is not None and p.get("due_at") != was.get(p["seq"])}
    deadline = terms["deadline"] if terms["deadline"] != terms["from"]["deadline"] else None
    if not set_now and deadline is None:
        return
    for seq in was:
        end = await treaty_end(db, PART, cid, seq)
        if end is not None and any(_when(d) > end for d in (set_now.get(seq), deadline) if d):
            raise _no(f"The treaty with the other network ends on {stamp(end)}: the date may not lie after it.")


async def total_after(db: Any, cid: str, terms: Mapping[str, Any]) -> Decimal:
    """What the contract's total is once the change holds."""
    total = Decimal(str((await db.execute(text("SELECT total_amount FROM contracts WHERE id = :c"), {"c": cid})).scalar() or 0))
    return total + difference(terms)


async def propose(db: Any, c: Mapping[str, Any], *, side: str, by: str, terms: Any, words: Optional[str], steps: tuple = (),
                  mandate_id: Optional[str] = None, permit_id: Optional[int] = None,
                  judged: Optional[Mapping[str, Any]] = None, hand: Optional[str] = None) -> Dict[str, Any]:
    """A side proposes new terms, in the caller's transaction, which holds the records and the contract's row. `judged`: what the
    terms were made on when the client's limits and mandate were asked, before the lock: they count only while that still stands."""
    cs.refuse_mirrored(c)
    clean = await check(db, c, terms)
    if judged is not None and clean["from"] != judged:
        raise _no(CHANGED)
    if side == "worker" and difference(clean) > 0:
        await provider_gates(db, c["provider_did"])
    if side == "payer":
        if await promise_stop.payer_stopped(db, c["client_did"]):
            raise _no(STOPPED)
        if cs.provider_home(c) is not None and work_ways.TERMS_STEP not in steps:
            raise _no("The provider is on another registry, which takes no change of terms yet. Nothing was sent.")
    made = await work_proposals.propose(db, PART_RAIL, c["id"], side=side, by=by, terms=clean, words=words, held=None,
                                        kind=work_ways.TERMS, mandate_id=mandate_id, permit_id=permit_id)
    if hand is not None:
        await db.execute(text(_HAND.format("UPDATE work_steps SET hand_did = :h")),
                         {"h": hand, "r": PART_RAIL, "w": c["id"], "k": work_ways.TERMS, "n": made["number"]})
    await cs.audit(db, c["id"], await cs.next_seq(db, c["id"]), "proposed", by,
                   {"number": made["number"], "kind": work_ways.TERMS, "by": side})
    return made


async def _check_tests(db: Any, c: Mapping[str, Any], terms: Mapping[str, Any]) -> None:
    """Every test a new part names can be agreed, asked before anything is claimed or set aside."""
    for p in terms["parts"]:
        if p.get("test") is None:
            continue
        row = {**c, "_milestone": {"title": p["title"], "terms": p["terms"], "status": "pending"}}
        try:
            await acceptance.check_for(db, PART_RAIL, row, p["test"])
        except acceptance.AcceptanceRefusal as e:
            raise _no(f"{p['title']}: {e.sentence}", e.status_code) from None


async def _apply(db: Any, c: Mapping[str, Any], terms: Mapping[str, Any], *, number: int, by: str) -> None:
    """The new terms hold, in the caller's transaction, which holds the contract's row."""
    cs.refuse_mirrored(c)
    cid = c["id"]
    kept = {p["seq"]: p for p in terms["parts"] if p.get("seq") is not None}
    for seq, _amount_was, _due_was in terms["from"]["parts"]:
        if seq not in kept:
            await db.execute(text("UPDATE contract_milestones SET status = 'cancelled' WHERE contract_id = :c AND seq = :s "
                                  "AND status = 'pending'"), {"c": cid, "s": seq})
            continue
        await db.execute(text("UPDATE contract_milestones SET amount = :a, due_at = :d WHERE contract_id = :c AND seq = :s "
                              "AND status = 'pending'"),
                         {"c": cid, "s": seq, "a": Decimal(kept[seq]["amount"]), "d": _when(kept[seq]["due_at"])})
    last = int((await db.execute(text("SELECT COALESCE(MAX(seq), 0) FROM contract_milestones WHERE contract_id = :c"),
                                 {"c": cid})).scalar() or 0)
    for p in (p for p in terms["parts"] if p.get("seq") is None):
        last += 1
        await db.execute(text(
            "INSERT INTO contract_milestones (id, contract_id, seq, title, terms, amount, status, due_at) "
            "VALUES (:i, :c, :s, :t, CAST(:tm AS JSONB), :a, 'pending', :d)"),
            {"i": "ctm_" + secrets.token_hex(12), "c": cid, "s": last, "t": p["title"], "a": Decimal(p["amount"]), "d": _when(p["due_at"]),
             "tm": json.dumps(p["terms"]) if p["terms"] else None})
        if p.get("test") is not None:
            try:
                await acceptance.agree(db, rail=PART_RAIL, ref=cid, seq=last, actor_did=c["client_did"], doc=p["test"], added=True)
            except acceptance.AcceptanceRefusal as e:
                raise _no(f"{p['title']}: {e.sentence}", e.status_code) from None
    before = c.get("total_amount")
    # a contract agreed for 0 units names no escrow yet: without the name, what a raise set aside is not held for it
    total = (await db.execute(text(
        "UPDATE contracts SET total_amount = (SELECT COALESCE(SUM(amount), 0) FROM contract_milestones WHERE contract_id = :c "
        "AND status <> 'cancelled'), escrow_ref = COALESCE(escrow_ref, CAST(:r AS TEXT)), deadline = :d, updated_at = now() "
        "WHERE id = :c RETURNING total_amount"),
        {"c": cid, "d": _when(terms["deadline"]), "r": f"ctrref:{cid}" if difference(terms) > 0 else None})).scalar()
    await cs.audit(db, cid, await cs.next_seq(db, cid), "terms_changed", by,
                   {"number": number, "before": work_ways.amount_text(before or 0), "total": work_ways.amount_text(total or 0)})


def _when(value: Optional[str]) -> Optional[dt.datetime]:
    return dt.datetime.fromisoformat(value) if value else None


async def being_set_aside(db: Any, cid: str) -> bool:
    """Whether a raise both sides signed is still being set aside (what contract_settlement.Standing.changing says)."""
    return (await db.execute(text("SELECT 1 FROM contract_changes WHERE contract_id = :c AND state = 'sent' LIMIT 1"),
                             {"c": cid})).first() is not None


async def state_of(db: Any, cid: str, number: int) -> Optional[str]:
    return (await db.execute(text("SELECT state FROM contract_changes WHERE contract_id = :c AND number = :n"),
                             {"c": cid, "n": number})).scalar()


async def _write(db: Any, cid: str, number: int, amount: Decimal, state: str, by: str) -> None:
    await db.execute(text("INSERT INTO contract_changes (contract_id, number, amount, state, by_did, created_at) "
                          "VALUES (:c, :n, :a, :s, :b, clock_timestamp())"), {"c": cid, "n": number, "a": amount, "s": state, "b": by})


async def _move(db: Any, cid: str, number: int, to: str, *, was: tuple) -> None:
    await db.execute(text("UPDATE contract_changes SET state = CAST(:to AS VARCHAR), "
                          "resolved_at = CASE WHEN CAST(:to AS VARCHAR) = 'returning' THEN NULL ELSE clock_timestamp() END "
                          "WHERE contract_id = :c AND number = :n AND state = ANY(:was)"), {"c": cid, "n": number, "to": to, "was": list(was)})


async def sign(db: Any, c: Mapping[str, Any], number: int, *, digest: str, side: str, by: str,
               taken: Optional[spend_taken.Taken] = None, hand: Optional[str] = None) -> Dict[str, Any]:
    """The second signature, at the contract's home: the new terms hold, at once or as soon as the raise is set aside. `taken`: what
    the payer's limits counted for this signature, given back where nothing moved. Returns the proposal as it reads now."""
    cid = c["id"]
    row = await work_proposals.read_one(db, PART_RAIL, cid, number)
    if work_proposals.signed_again(row, side=side, digest=digest):
        state = await state_of(db, cid, number)
        if state == "sent":
            raise _no(STILL)
        if state == "returning":
            await finish_returned(db, cid, number, ask_first=True)
        return await work_proposals.read_proposal(db, PART_RAIL, cid, number)
    try:
        at = await cs.lock_contract(db, cid)
        cs.refuse(at.no_exit())
        now = at.row
        may_change(now)
        if await promise_stop.payer_stopped(db, now["client_did"]):     # a proposal is a promise, not yet a right
            raise _no(STOPPED)
        row = await work_proposals.to_sign(db, PART_RAIL, cid, number, digest, None, side=side)
        terms = row["terms"]
        proposed_by = (await db.execute(text(_HAND.format("SELECT hand_did FROM work_steps")),
                                        {"r": PART_RAIL, "w": cid, "k": work_ways.TERMS, "n": number})).scalar()
        hands = [d for d in (proposed_by, hand) if d]      # whoever acted for the client is asked about again
        if hands and await promise_stop.payer_stopped(db, *hands):
            raise _no(STOPPED)
        if basis(await parts_of(db, cid), now.get("deadline")) != terms["from"]:
            raise _no(CHANGED)
        if any(d <= dt.datetime.now(dt.timezone.utc) for d in dates_set(terms)):     # proposed days ago: it lay ahead then
            raise _no(PASSED)
        await _before_the_treaty_ends(db, cid, terms)
        more = difference(terms)
        if more > 0 and side == "worker":
            await provider_gates(db, now["provider_did"])
            from agentvault_registry.security import spend_receiver_refusal
            local = cs.provider_home(now) is None
            if await spend_receiver_refusal(db, now["client_did"], now["provider_did"], same_registry=local):
                raise _no("The client cannot commit units to this provider.", 403)
        await _check_tests(db, now, terms)
        await work_proposals.answer(db, row, "signed", by)
        if more > 0:
            await _write(db, cid, number, more, "sent", by)
        else:
            await _apply(db, now, terms, number=number, by=by)
            await _write(db, cid, number, -more, "returning" if more < 0 else "counted", by)
        await db.commit()      # the claim stands before a unit moves
    except Exception:
        await db.rollback()
        if taken:
            await spend_taken.uncount(taken)
            spend_taken.empty(taken)
        raise
    if more < 0:
        await finish_returned(db, cid, number)
    elif more > 0:
        try:
            await escrow.escrow_deposit(now["client_did"], more, f"ctrref:{cid}:change{number}", reason="contract_escrow")
        except Exception as e:  # noqa: BLE001 - only a proof that nothing was taken ends the change
            if not deposit_took_nothing(e):
                logger.warning("[CONTRACT] the raise %s of %s: the ledger gave no answer: %s: %s", number, cid, type(e).__name__, e)
                raise HTTPException(502, detail=UNKNOWN) from e
            await drop(db, cid, number)
            await spend_taken.give_back_if_nothing_moved(taken, e)
            raise NotTaken(e, more) from e
        if await count(db, cid, number) != "counted":
            raise _no("The new terms could not take hold once the units were set aside, so the old terms hold and the units go back.")
    return await work_proposals.read_proposal(db, PART_RAIL, cid, number)


async def _over(db: Any, cid: str, number: int) -> None:
    """A signed change that does not come to hold: its proposal reads ended, and the contract's record says so."""
    await db.execute(text("UPDATE work_steps SET answer = 'ended' WHERE rail = :r AND work = :w AND part = 0 AND number = :n "
                          "AND kind = :k AND answer = 'signed'"), {"r": PART_RAIL, "w": cid, "n": number, "k": work_ways.TERMS})
    await cs.audit(db, cid, await cs.next_seq(db, cid), "terms_not_set_aside", "registry", {"number": number})


async def drop(db: Any, cid: str, number: int) -> None:
    """A raise that took nothing: the old terms hold, and the proposal has ended."""
    await cs.lock_contract(db, cid)
    if await state_of(db, cid, number) == "sent":
        await _move(db, cid, number, "closed", was=("sent",))
        await _over(db, cid, number)
    await db.commit()


async def count(db: Any, cid: str, number: int) -> str:
    """A raise whose units the ledger has: the new terms hold, once; where they cannot any more, the units go back. Also for a change
    the reaper closed while its deposit was still under way. Returns the change's state afterwards."""
    at = await cs.lock_contract(db, cid)
    change = (await db.execute(text("SELECT state, by_did FROM contract_changes WHERE contract_id = :c AND number = :n FOR UPDATE"),
                               {"c": cid, "n": number})).first()
    if change is None or change.state not in ("sent", "closed"):
        await db.rollback()
        return change.state if change else "closed"
    terms = (await work_proposals.read_one(db, PART_RAIL, cid, number))["terms"]
    if change.state == "sent" and at.row["status"] in (*IN_WORK, "disputed") \
            and basis(await parts_of(db, cid), at.row.get("deadline")) == terms["from"]:
        try:
            await _apply(db, at.row, terms, number=number, by=change.by_did)
            await _move(db, cid, number, "counted", was=("sent",))
            await db.commit()
            return "counted"
        except HTTPException as e:      # a new part's test can no longer be agreed: trying again would leave the units set aside
            await db.rollback()
            logger.warning("[CONTRACT] the change %s of %s does not hold: %s", number, cid, e.detail)
            await cs.lock_contract(db, cid)
            if await state_of(db, cid, number) != "sent":
                await db.rollback()
                return await state_of(db, cid, number) or "closed"
    await _move(db, cid, number, "returning", was=("sent", "closed"))
    if change.state == "sent":
        await _over(db, cid, number)
    await db.commit()      # claim first, units second
    return await finish_returned(db, cid, number)


async def finish_returned(db: Any, cid: str, number: int, *, ask_first: bool = False) -> str:
    """What a change owes the client goes back. `ask_first` (the reaper, a repeat): what the ledger shows is not sent again."""
    owed = (await db.execute(text(
        "SELECT ch.amount, c.client_did FROM contract_changes ch JOIN contracts c ON c.id = ch.contract_id "
        "WHERE ch.contract_id = :c AND ch.number = :n AND ch.state = 'returning'"), {"c": cid, "n": number})).first()
    if owed is None:
        return "returned"
    try:
        await cs._pay_legs(db, cid, [Leg(owed.client_did, Decimal(str(owed.amount)), f"change_back{number}", "contract_refund")],
                           ask_first=ask_first)
        await _move(db, cid, number, "returned", was=("returning",))
        await db.commit()
        return "returned"
    except Exception as e:  # noqa: BLE001 - it stays `returning`; the reaper asks the ledger again
        await db.rollback()
        logger.warning("[CONTRACT] what the change %s of %s owes is not back yet: %s: %s", number, cid, type(e).__name__, e)
        return "returning"


async def settle_left(db: Any) -> int:
    """For the reaper: a change the request left behind. The ledger is asked after two minutes; what it holds is counted or sent back,
    and only after ten minutes with nothing under the deposit's name has the change ended."""
    due = "state IN ('sent', 'returning') AND COALESCE(checked_at, created_at) <= now() - interval '2 minutes'"
    rows = (await db.execute(text(f"SELECT contract_id, number, amount, state FROM contract_changes WHERE {due} LIMIT 20"))).mappings().all()
    n = 0
    for r in rows:
        cid, number = r["contract_id"], r["number"]
        claimed = (await db.execute(text(
            f"UPDATE contract_changes SET checked_at = clock_timestamp() WHERE contract_id = :c AND number = :n AND {due} "
            "RETURNING state"), {"c": cid, "n": number})).first()
        await db.commit()
        if not claimed:
            continue
        try:
            if claimed[0] == "returning":
                n += int(await finish_returned(db, cid, number, ask_first=True) == "returned")
                continue
            ref = f"ctrref:{cid}:change{number}"
            moved = await escrow.moved_under(db, [ref])
            if ref in moved:
                if moved[ref] != Decimal(str(r["amount"])):
                    logger.error("[CONTRACT] the ledger holds %s under %s, the change says %s", moved[ref], ref, r["amount"])
                    continue
                n += int(await count(db, cid, number) in ("counted", "returned"))
                continue
            old = (await db.execute(text("SELECT created_at <= now() - interval '10 minutes' FROM contract_changes "
                                         "WHERE contract_id = :c AND number = :n"), {"c": cid, "n": number})).scalar()
            if old:
                await drop(db, cid, number)
                n += 1
        except Exception as e:  # noqa: BLE001 - it is asked again
            await db.rollback()
            logger.warning("[CONTRACT] the change %s of %s is not settled yet: %s: %s", number, cid, type(e).__name__, e)
    return n
