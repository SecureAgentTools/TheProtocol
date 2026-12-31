"""V0691 91-CH: rounds of changes on a delivery, for orders and contracts.

The payer says what should change and until when, up to WORK_CHANGES_MAX rounds for a part (default 3; 0 = off). The word
of the state stays. Two values on the order's or the part's own row say the rest: `again_until` (services/hand_again) and
`again_by`, 'payer' while the date is one a payer set and 'test' while a failed test left the time. Open is
again_until > now, so when a date passes nothing has to run: what lies there is the payer's to answer again. The worker
hands in again (services/hand_again counts the delivery) or says that it stays as it is. While a payer's round is open
nobody ends the work over the other's head: no refusal, no dispute by the payer, no cancel.

The date of a round is at least 24 hours away, not before the work's own date and at most 30 days after it. It becomes the
work's date; a contract's later parts and its deadline move by the days the round costs. The payer can give more time.
The words are read by the two sides and by the rulers; events carry numbers and dates only.

The routers name the work and hold its lock; this module writes, in the caller's transaction.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
import os
import time
from typing import Any, Dict, Mapping, Optional, Tuple

from fastapi import HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select, text

from . import hand_again

logger = logging.getLogger(__name__)

KIND = "changes"
COURIER_STEP = "rounds"          # what a registry says in contract-courier's `steps` when it takes a round for its agent
DEFAULT_ROUNDS = 3
SHORTEST = dt.timedelta(hours=24)        # a round's date is at least this far away
ROUND_LONGEST = dt.timedelta(days=30)    # and at most this far past the work's date
MORE_LONGEST = dt.timedelta(days=90)     # more time, past the date that stands
WORDS_MAX = 2000
ORDER, PART = "guild_work_order", "contract_milestone"


class ChangesIn(BaseModel):
    words: str = Field(..., min_length=1, max_length=WORDS_MAX,
                       description="What should change. The two sides read it, and in a dispute those who rule.")
    until: dt.datetime = Field(..., description="Hand it in again by then: at least 24 hours away, not before the work's date and at most "
                                                "30 days after it. It becomes the work's date.")
    delivery: Optional[int] = Field(None, ge=1, le=1000,
                                    description="The delivery this is about; missing means the first. After a new one it must be named.")


class UntilIn(BaseModel):
    until: dt.datetime = Field(..., description="The new date of the work, later than the one that stands.")


# V0691 91-BD: what the poster of an open order changes, at the agent's door and at both organization doors
class RaiseIn(BaseModel):
    bounty: float = Field(..., gt=0, description="The order's new amount, above what it pays now.")


class ExtendIn(BaseModel):
    until: dt.datetime = Field(..., description="The order's new date: later than the one that stands, at most 30 days from now.")


async def ask_a_worker_elsewhere(db, worker: Optional[str], home: Any) -> None:
    """A round needs both sides to know it. A worker on another registry (`home`: what the row says of where it works) is
    asked for changes only where its registry says that it takes rounds; otherwise nothing changes here and the payer reads
    why. Called before the work's lock is taken: it asks over the network."""
    here = worker and (await db.execute(text("SELECT 1 FROM agents WHERE lower(did) = lower(:d) LIMIT 1"), {"d": worker})).first()
    if here and not home:
        return
    no = "The worker is on another registry, which takes no round of changes yet: accept the delivery or reject it. Nothing was sent."
    if not home:
        raise _no(409, no)
    from .contract_xframe import resolve_peer_name
    from .exchange_passport import peer_request
    code, said = None, None
    try:
        peer = await resolve_peer_name(db, str(home))
        if peer:
            code, said = await peer_request(db, peer, "GET", "/api/v1/federation/contract-courier")
    except Exception as e:  # noqa: BLE001: the ask is refused, never a 500
        logger.info("[91-CH] the courier of %s could not be asked about a round: %s", home, e)
    if code == 200 and isinstance(said, dict) and COURIER_STEP in (said.get("steps") or []):
        return
    if code in (200, 403, 404):
        raise _no(409, no)
    raise _no(503, "The worker's registry could not be asked whether it takes a round of changes. Try again later. Nothing was sent.")


_STEPS_SAID: Dict[str, Tuple[float, Tuple[str, ...]]] = {}      # home -> (until, its steps): a read asks often


async def home_steps(db, home: Any) -> Tuple[str, ...]:
    """What the registry at `home` says it takes (contract-courier's `steps`); () where it names none or can not be asked. An answer is kept
    for ten minutes, none for one. Asks over the network: before the work's lock is taken."""
    from .contract_xframe import resolve_peer_name
    from .exchange_passport import peer_request
    if not home:
        return ()
    key = str(home)
    hit = _STEPS_SAID.get(key)
    if hit and hit[0] > time.time():
        return hit[1]
    steps: Tuple[str, ...] = ()
    try:
        peer = await resolve_peer_name(db, key)
        if peer:
            code, said = await peer_request(db, peer, "GET", "/api/v1/federation/contract-courier")
            if code == 200 and isinstance(said, dict):
                steps = tuple(str(s) for s in said.get("steps") or ())
    except Exception as e:  # noqa: BLE001: no steps, so the act is not offered
        logger.info("[91-CH2] the courier of %s could not be asked what it takes: %s", home, e)
    _STEPS_SAID[key] = (time.time() + (600 if steps else 60), steps)
    return steps


READ_WAIT = 2.0                     # seconds a read waits for the registries of the other sides, all of them together
_ASKING: Dict[str, "asyncio.Task"] = {}


async def _ask_apart(home: str) -> Tuple[str, ...]:
    """home_steps on a session of its own, so the read that started it may answer and close its own."""
    from ..database import AsyncSessionLocal
    async with AsyncSessionLocal() as db:
        return await home_steps(db, home)


def _asked(key: str, task: "asyncio.Task") -> None:
    if _ASKING.get(key) is task:
        _ASKING.pop(key)
    if not task.cancelled() and task.exception() is not None:
        logger.info("[91-CH2] the courier of %s could not be asked what it takes: %s", key, task.exception())


async def steps_for_read(homes: Any) -> Dict[str, Tuple[str, ...]]:
    """What the registry at each of `homes` takes, for a read: asked at once, and at most READ_WAIT for all of them together. One that
    has not answered by then is left out, so the read shows no way that needs it; the asking goes on and a later read finds its answer.
    An act asks home_steps itself and waits."""
    out: Dict[str, Tuple[str, ...]] = {}
    waiting: Dict[str, asyncio.Task] = {}
    for key in {str(h) for h in homes if h}:
        hit = _STEPS_SAID.get(key)
        if hit and hit[0] > time.time():
            out[key] = hit[1]
            continue
        task = _ASKING.get(key)
        if task is None or task.done() or task.get_loop() is not asyncio.get_running_loop():
            task = _ASKING[key] = asyncio.ensure_future(_ask_apart(key))
            task.add_done_callback(lambda t, k=key: _asked(k, t))
        waiting[key] = task
    if waiting:
        done, _ = await asyncio.wait(set(waiting.values()), timeout=READ_WAIT)
        out.update({key: task.result() for key, task in waiting.items() if task in done and task.exception() is None})
    return out


def max_rounds() -> int:
    """WORK_CHANGES_MAX: the rounds of changes a payer may ask for one part; 0 means none."""
    try:
        return max(0, int(str(os.getenv("WORK_CHANGES_MAX", DEFAULT_ROUNDS)).strip()))
    except ValueError:
        return DEFAULT_ROUNDS


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def stamp(when: Any) -> str:
    return hand_again._aware(when).astimezone(dt.timezone.utc).strftime("%d %b %H:%M UTC")


def asked_open(again_by: Any, again_until: Any, now: Optional[dt.datetime] = None) -> bool:
    """A round the payer asked for is open."""
    return again_by == "payer" and hand_again.is_open(again_until, now)


def waits_sentence(again_until: Any) -> str:
    return f"Changes are asked until {stamp(again_until)}: wait for the new delivery, or for that date."


def tell_phone(type_key: str, did: Optional[str], title: str, message: str, click: str) -> None:
    """A push to the owner of the agent a step concerns, after the commit; fire-and-forget (never blocks the act)."""
    if not did:
        return
    try:
        from ..background_tasks.push_notify import notify_agent_owners
        asyncio.create_task(notify_agent_owners(type_key, [did], title=title, message=message[:180], tags="memo", click=click))
    except Exception:  # noqa: BLE001 - a notice beside an act that is already recorded
        logger.debug("[WORK] %s notice skipped", type_key, exc_info=True)


def refuse_while_asked(again_by: Any, again_until: Any) -> None:
    """409 for an act that would end the work over the other side's head while a round is open."""
    if asked_open(again_by, again_until):
        raise HTTPException(status.HTTP_409_CONFLICT, detail=waits_sentence(again_until))


async def asked_on_contract(db, cid: str) -> Optional[dt.datetime]:
    """Until when a round the client asked for is open on a part of the contract, or None."""
    return hand_again._aware((await db.execute(text(
        "SELECT again_until FROM contract_milestones WHERE contract_id = :c AND status = 'submitted' AND again_by = 'payer' "
        "AND again_until > now() ORDER BY seq LIMIT 1"), {"c": cid})).scalar())


async def refuse_while_asked_on_contract(db, cid: str) -> None:
    """The client's dispute, cancel and failing of a contract wait for an open round of any part."""
    until = await asked_on_contract(db, cid)
    if until is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=waits_sentence(until))


def _no(code: int, sentence: str) -> HTTPException:
    return HTTPException(code, detail=sentence)


def _where(rail: str) -> str:
    return "guild_work_orders WHERE id = :ref" if rail == ORDER else "contract_milestones WHERE contract_id = :ref AND seq = :seq"


def _update(rail: str, sets: str, extra: str = "") -> str:
    table, key = ("guild_work_orders", "id = :ref") if rail == ORDER else ("contract_milestones", "contract_id = :ref AND seq = :seq")
    return f"UPDATE {table} SET {sets} WHERE {key}{extra}"


_MIRRORED = "(SELECT contract_id FROM guild_work_orders WHERE id = :ref)"      # the contract an order is shown as


async def _mirror(db, rail: str, ref: str, sets: str, values: Mapping[str, Any]) -> None:
    """An order shown among the contracts has its one part there, which says the same, waiting or delivered."""
    if rail == ORDER:
        await db.execute(text(
            f"UPDATE contract_milestones SET {sets} WHERE seq = 1 AND status IN ('pending', 'submitted') AND contract_id = {_MIRRORED}"),
            {**values, "ref": ref})


async def _mirror_date(db, rail: str, ref: str, until: dt.datetime) -> None:
    """And the date of that contract is the order's."""
    if rail == ORDER:
        await db.execute(text(
            f"UPDATE contracts SET deadline = :until, updated_at = now() WHERE origin_surface = 'guild' AND id = {_MIRRORED}"),
            {"ref": ref, "until": until})


async def treaty_end(db, rail: str, ref: str, seq: Optional[int]) -> Optional[dt.datetime]:
    """Where the work stands under a treaty that is winding down: its end, else None. Nothing is dialled."""
    from ..models import CrossRootReservation as R
    from . import cross_root_reservations as crr
    from .treaty_acts import CONTRACTS, GUILD
    act, reference = (GUILD, ref) if rail == ORDER else (CONTRACTS, f"{ref}:m{int(seq)}")
    row = (await db.execute(select(R).where(R.act == act, R.reference == reference, R.state != "ended").limit(1))).scalars().first()
    if row is None:
        return None
    treaty, _ended = await crr.treaty_of(db, row, "", crr.utc_now())
    return hand_again._aware(treaty.get("until")) if treaty.get("until") else None


async def _move_later_parts(db, ref: str, seq: int, cost: dt.timedelta, until: dt.datetime) -> None:
    """The later parts and the contract's deadline move by what the round costs, and none may lie before the new date."""
    values = {"ref": ref, "seq": seq, "cost": cost, "until": until}
    await db.execute(text(
        "UPDATE contract_milestones SET due_at = GREATEST(due_at + CAST(:cost AS INTERVAL), CAST(:until AS TIMESTAMPTZ)) "
        "WHERE contract_id = :ref AND seq > :seq AND due_at IS NOT NULL"), values)
    await db.execute(text(
        "UPDATE contracts SET deadline = GREATEST(deadline + CAST(:cost AS INTERVAL), CAST(:until AS TIMESTAMPTZ)), updated_at = now() "
        "WHERE id = :ref AND deadline IS NOT NULL"), values)


async def no_round_why(db, rail: str, ref: str, seq: Optional[int], row: Mapping[str, Any]) -> Optional[str]:
    """Why this work takes no round of changes at all, or None: its delivery is judged once, or something else judges it."""
    once = "This work is judged by a test that runs once, so no changes can be asked for: accept or reject the delivery."
    if rail == ORDER:
        from ..routers.guild import _parse_eval_bounty
        from .code_changes import SWEEP_OWNED_STATES
        if _parse_eval_bounty(row.get("spec") or ""):
            return once
        states = (await db.execute(text("SELECT state FROM code_changes WHERE order_id = :o"), {"o": ref})).scalars().all()
        if any(state in SWEEP_OWNED_STATES for state in states):
            return "The code rail decides about this order, so no changes can be asked for."
        judged = await db.execute(text(
            "SELECT 1 FROM guild_order_events WHERE order_id = :r AND event_type = 'quantum_verdict' LIMIT 1"), {"r": ref})
    else:
        judged = await db.execute(text(
            "SELECT 1 FROM contract_events WHERE contract_id = :r AND event_type = 'quantum_verdict' "
            "AND payload->>'milestone' = :s LIMIT 1"), {"r": ref, "s": str(seq)})
    if judged.first() is not None:
        return once
    from . import acceptance, acceptance_tolerance
    agreement, verdicts = await acceptance.recorded(db, rail, ref, seq)
    agreed = (agreement or {}).get("agreement") or {}
    if agreed.get("kind") == "tolerance" and acceptance_tolerance.spent(agreed.get("params") or {}, verdicts):
        return once
    return None


async def why_no_ask(db, rail: str, ref: str, seq: Optional[int], row: Mapping[str, Any]) -> Optional[str]:
    """Why the payer cannot ask for changes to the delivery that stands, or None. `ask` answers with it, and a read offers the
    round only where there is none, so no page shows a button that the registry refuses."""
    part = row if rail == ORDER else (row.get("_milestone") or {})
    limit, asked = max_rounds(), int(part.get("round_no") or 0)
    if limit < 1:
        return "This registry takes no round of changes: accept the delivery or reject it."
    if part.get("status") != "submitted":
        return "Changes are asked about a delivery that waits for you, and none does."
    if asked_open(part.get("again_by"), part.get("again_until")):
        return f"Changes are already asked until {stamp(part.get('again_until'))}."
    if asked >= limit:
        return f"Changes were asked {asked} times: accept the delivery or reject it."
    if int(part.get("delivery_no") or 1) >= hand_again.max_deliveries():
        return "This registry takes no further delivery: accept the delivery or reject it."
    return await no_round_why(db, rail, ref, seq, row)


async def offer_round(db, rail: str, ref: str, seq: Optional[int] = None) -> Optional[Dict[str, int]]:
    """`may_ask` of a read: {"left": the rounds still free, "of": the setting} while the payer may ask, else None. An extra of
    the read, so it never fails it: where the work cannot be judged, nothing is offered."""
    from .acceptance import AcceptanceRefusal, work_row
    try:
        row = await work_row(db, rail, ref, seq)
        if await why_no_ask(db, rail, ref, seq, row):
            return None
    except AcceptanceRefusal:
        return None
    except Exception:  # noqa: BLE001: a read stays a read
        logger.warning("[WORK STEPS] %s %s: whether changes can be asked could not be read", rail, ref, exc_info=True)
        return None
    part = row if rail == ORDER else (row.get("_milestone") or {})
    limit = max_rounds()
    return {"left": limit - int(part.get("round_no") or 0), "of": limit}


async def ask(db, rail: str, ref: str, seq: Optional[int], *, by: str, words: str, until: Any,
              row: Mapping[str, Any]) -> Dict[str, Any]:
    """The payer asks for changes to the delivery that stands. `row` is the order, or the contract with its part under
    `_milestone`, read under its lock (services/acceptance.work_row)."""
    part = row if rail == ORDER else (row.get("_milestone") or {})
    why = await why_no_ask(db, rail, ref, seq, row)
    if why:
        raise _no(409, why)
    limit, asked, delivery = max_rounds(), int(part.get("round_no") or 0), int(part.get("delivery_no") or 1)
    words = (words or "").strip()
    if not words or len(words) > WORDS_MAX:
        raise _no(422, f"Say what should change, in at most {WORDS_MAX} characters.")
    now, when = _now(), hand_again._aware(until)
    if when is None or when < now + SHORTEST:
        raise _no(422, "The date has to be at least 24 hours away.")
    date = hand_again.work_date(rail, row)
    if date is not None and when < date:
        raise _no(422, f"The date may not lie before the work's own date, {stamp(date)}.")
    latest = max(date or now, now) + ROUND_LONGEST
    if when > latest:
        raise _no(422, f"The date may be at most 30 days after the work's date: {stamp(latest)} at the latest.")
    end = await treaty_end(db, rail, ref, seq)
    if end is not None and when > end:
        raise _no(409, f"The treaty with the other network ends on {stamp(end)}: the date may not lie after it.")
    number = asked + 1
    sets = "round_no = :n, again_by = 'payer', again_until = :until, " + ("deadline = :until" if rail == ORDER else "due_at = :until")
    values = {"ref": ref, "seq": seq, "n": number, "until": when, "delivery": delivery, "asked": asked}
    claimed = await db.execute(text(_update(rail, sets, " AND status = 'submitted' AND delivery_no = :delivery AND round_no = :asked")),
                               values)
    if getattr(claimed, "rowcount", 0) == 0:
        raise _no(409, "The work changed while you asked. Read it again.")
    if rail == ORDER:
        await _mirror(db, rail, ref, "round_no = :n, again_by = 'payer', again_until = :until, due_at = :until", values)
        await _mirror_date(db, rail, ref, when)
    elif date is not None:
        await _move_later_parts(db, ref, int(seq), when - max(now, date), when)
    from .acceptance import delivery_digest
    held = row.get("bounty") if rail == ORDER else part.get("amount")
    await db.execute(text(
        "INSERT INTO work_steps (rail, work, part, kind, number, by_did, words, digest, held, until) "
        "VALUES (:rail, :ref, :part, :kind, :n, :by, :words, :digest, :held, :until)"),
        {"rail": rail, "ref": ref, "part": int(seq or 0), "kind": KIND, "n": number, "by": by, "words": words,
         "digest": delivery_digest(rail, row), "held": held, "until": when})
    return {"round": number, "of": limit, "until": when.isoformat(), "delivery": delivery}


async def answer(db, rail: str, ref: str, seq: Optional[int], said: str, by: str) -> None:
    """The open round of the work is answered ('handed_in', 'stays' or 'accepted'; 'disputed' by end_for_dispute); in the
    caller's transaction. A round
    whose date has passed stays unanswered."""
    await db.execute(text(
        "UPDATE work_steps SET answer = :said, answered_by = :by, answered_at = now() "
        "WHERE rail = :rail AND work = :ref AND part = :part AND kind = :kind AND answer IS NULL AND until > now()"),
        {"said": said, "by": by, "rail": rail, "ref": ref, "part": int(seq or 0), "kind": KIND})


async def end_for_dispute(db, rail: str, ref: str, by: str) -> None:
    """A dispute takes no further delivery: every time that runs on the work ends, a failed test's too, and an open round
    is answered 'disputed' by whoever opened it. In the caller's transaction."""
    ends = "SET again_until = now(), again_by = NULL WHERE again_until > now() AND "
    if rail == ORDER:
        await db.execute(text(f"UPDATE guild_work_orders {ends} id = :ref"), {"ref": ref})
        await db.execute(text(f"UPDATE contract_milestones {ends} seq = 1 AND contract_id = {_MIRRORED}"), {"ref": ref})
    else:
        await db.execute(text(f"UPDATE contract_milestones {ends} contract_id = :ref"), {"ref": ref})
    await db.execute(text(
        "UPDATE work_steps SET answer = 'disputed', answered_by = :by, answered_at = now() "
        "WHERE rail = :rail AND work = :ref AND kind = :kind AND answer IS NULL AND until > now()"),
        {"by": by, "rail": rail, "ref": ref, "kind": KIND})


async def stays(db, rail: str, ref: str, seq: Optional[int], *, by: str, row: Mapping[str, Any]) -> Dict[str, Any]:
    """The worker says the delivery stays as it is: the payer has to answer, and the days of its silence start anew."""
    part = row if rail == ORDER else (row.get("_milestone") or {})
    if not asked_open(part.get("again_by"), part.get("again_until")):
        raise _no(409, "No changes are asked for at the moment.")
    claimed = await db.execute(text(_update(rail, "again_until = now(), again_by = NULL",
                                            " AND status = 'submitted' AND again_by = 'payer' AND again_until > now()")),
                               {"ref": ref, "seq": seq})
    if getattr(claimed, "rowcount", 0) == 0:
        raise _no(409, "No changes are asked for at the moment.")
    await _mirror(db, rail, ref, "again_until = now(), again_by = NULL", {})
    await answer(db, rail, ref, seq, "stays", by)
    return {"round": int(part.get("round_no") or 0), "delivery": int(part.get("delivery_no") or 1), "answer": "stays"}


def time_runs(rail: str, row: Mapping[str, Any]) -> bool:
    """Whether a date of this work can still be extended: it is not handed in yet, or its delivery may still be replaced, and it has
    a date."""
    part = row if rail == ORDER else (row.get("_milestone") or {})
    open_again = part.get("status") == "submitted" and hand_again.is_open(part.get("again_until"))
    if not (open_again or part.get("status") == ("awarded" if rail == ORDER else "pending")):
        return False
    return (hand_again.work_date(rail, row) or (hand_again._aware(part.get("again_until")) if open_again else None)) is not None


async def check_time(db, rail: str, ref: str, seq: Optional[int], *, until: Any, row: Mapping[str, Any]) -> Tuple[dt.datetime, dt.datetime]:
    """(the new date, the date it moves from), or why more time cannot be given now. Writes nothing."""
    part = row if rail == ORDER else (row.get("_milestone") or {})
    open_again = part.get("status") == "submitted" and hand_again.is_open(part.get("again_until"))
    waiting = part.get("status") == ("awarded" if rail == ORDER else "pending")
    if not (waiting or open_again):
        raise _no(409, "There is no time running that could be extended.")
    date = hand_again.work_date(rail, row) or (hand_again._aware(part.get("again_until")) if open_again else None)
    if date is None:
        raise _no(409, "This work has no date: there is nothing to give more time on.")
    now, when = _now(), hand_again._aware(until)
    base = max(date, now)
    if when is None or when <= base:
        raise _no(422, f"The new date has to be later than {stamp(base)}.")
    if when > base + MORE_LONGEST:
        raise _no(422, f"At most 90 days more: {stamp(base + MORE_LONGEST)} at the latest.")
    end = await treaty_end(db, rail, ref, seq)
    if end is not None and when > end:
        raise _no(409, f"The treaty with the other network ends on {stamp(end)}: the date may not lie after it.")
    return when, base


async def more_time(db, rail: str, ref: str, seq: Optional[int], *, until: Any, row: Mapping[str, Any]) -> Dict[str, Any]:
    """The payer gives the worker more time: on work not yet handed in, or while a delivery may still be replaced."""
    when, base = await check_time(db, rail, ref, seq, until=until, row=row)
    part = row if rail == ORDER else (row.get("_milestone") or {})
    own = "deadline = :until" if rail == ORDER else "due_at = :until"
    values = {"ref": ref, "seq": seq, "until": when}
    done = await db.execute(text(_update(
        rail, own + ", again_until = CASE WHEN again_until > now() THEN CAST(:until AS TIMESTAMPTZ) ELSE again_until END",
        " AND status IN ('awarded','pending','submitted')")), values)
    if getattr(done, "rowcount", 0) == 0:
        raise _no(409, "The work changed while you gave more time. Read it again.")
    if rail == ORDER:
        await _mirror(db, rail, ref, "due_at = :until, again_until = CASE WHEN again_until > now() "
                                     "THEN CAST(:until AS TIMESTAMPTZ) ELSE again_until END", {"until": when})
        await _mirror_date(db, rail, ref, when)
    else:
        await _move_later_parts(db, ref, int(seq), when - base, when)
    if asked_open(part.get("again_by"), part.get("again_until")):
        await db.execute(text("UPDATE work_steps SET until = :until WHERE rail = :rail AND work = :ref AND part = :part "
                              "AND kind = :kind AND answer IS NULL AND until > now()"),     # a round whose date passed keeps its own
                         {"until": when, "rail": rail, "ref": ref, "part": int(seq or 0), "kind": KIND})
    return {"until": when.isoformat()}


async def rounds(db, rail: str, ref: str, seq: Optional[int] = None) -> list:
    """The rounds of the work, oldest first, words included: for the two sides and the rulers."""
    rows = (await db.execute(text(
        "SELECT part, number, by_did, words, until, answer, answered_by, answered_at, created_at FROM work_steps "
        "WHERE rail = :rail AND work = :ref AND kind = :kind AND (CAST(:part AS INTEGER) IS NULL OR part = :part) "
        "ORDER BY part, number"), {"rail": rail, "ref": ref, "kind": KIND, "part": seq})).mappings().all()

    def _iso(v):
        v = hand_again._aware(v)
        return v.isoformat() if v else None
    return [{"part": int(r["part"]), "round": int(r["number"]), "words": r["words"], "until": _iso(r["until"]), "answer": r["answer"],
             "asked_at": _iso(r["created_at"]), "answered_at": _iso(r["answered_at"])} for r in rows]
