"""V0691 91-CH2 (DESIGN_91CH.md sections 6, 9, 10 and 14): a split both sides sign, for orders and contracts.

One side proposes two exact amounts that together are what is held; the other signs that number and that digest, or declines. A
proposal stands seven days, a new one replaces it, and it says nothing once the work went another way. The routers hold the work's
lock and move the units; this module writes work_steps (kind 'split', part 0: the whole work), in the caller's transaction."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import text

from . import promise_stop, work_ways

KINDS = [work_ways.SPLIT, work_ways.DATE, work_ways.TERMS]      # one numbering and one open proposal across them
DAYS = 7
MOST = 20               # proposals of one side for one work
TOO_MUCH = Decimal(10) ** 18
PLACES = Decimal("0.0000000001")     # the ledger's ten places
LESS = "Less is held now: propose again."
OTHER = "Another proposal stands. Read it again."
WITHDRAWN = "The permission this proposal was made under was withdrawn. Propose again."


class ProposeIn(BaseModel):
    kind: str = Field(..., max_length=16, description='"split": two exact amounts that together are what is held. "date": a later '
                                                     'date, which the worker proposes. "terms" (a contract in work): its open parts, '
                                                     'their sums and the deadline anew')
    terms: Dict[str, Any] = Field(..., description='For a split: {"to_worker": "25", "to_payer": "10"}, amounts as text. For a later '
                                                  'date: {"until": "2027-01-05T12:00:00Z"}, on a contract with "part": 2. For new terms: '
                                                  '{"parts": [{"seq": 2, "amount": "10"}, {"title": "...", "amount": "5"}], "deadline": "..."}, '
                                                  'the whole new list of the parts that are not handed in')
    words: Optional[str] = Field(None, max_length=2000, description="Why, for the other side")


class SignIn(BaseModel):
    digest: str = Field(..., max_length=80, description="The proposal's digest as you read it")


class DeclineIn(BaseModel):
    words: Optional[str] = Field(None, max_length=500)


def _no(sentence: str, code: int = 409) -> HTTPException:
    return HTTPException(code, detail=sentence)


def _number(value: Any, name: str) -> Decimal:
    if not isinstance(value, str):
        raise _no(f"`terms.{name}` is an amount written as text, like \"25\" or \"0.5\".", 422)
    try:
        n = Decimal(value.strip())
    except InvalidOperation:
        raise _no(f"`terms.{name}` is not an amount.", 422)
    if not n.is_finite() or n < 0 or n >= TOO_MUCH or n != n.quantize(PLACES):     # past TOO_MUCH quantize itself fails
        raise _no(f"`terms.{name}` is an amount of 0 or more with at most 10 decimals.", 422)
    return n


def form(terms: Any) -> Tuple[Decimal, Decimal]:
    """Both amounts of a split, read by their form alone (422): what is asked before anything else sees them."""
    if not isinstance(terms, Mapping) or set(terms) != {"to_worker", "to_payer"}:
        raise _no("A split names `to_worker` and `to_payer`.", 422)
    return _number(terms["to_worker"], "to_worker"), _number(terms["to_payer"], "to_payer")


def amounts(terms: Any, held: Any) -> Tuple[Decimal, Decimal]:
    """(the worker's amount, the payer's), which together are what is held: both are sent, so that a sum that changed under the page
    is seen. 409 where they add up to more than is held now, 422 where they are wrong in any other way."""
    worker, payer = form(terms)
    have = Decimal(str(held))
    if worker + payer > have:
        raise _no(LESS)
    if worker + payer != have:
        raise _no(f"The two amounts together are what is held: {work_ways.amount_text(have)}.", 422)
    if worker <= 0:
        raise _no("The worker's amount is more than 0. To get all of it back, the worker gives the work back.", 422)
    return worker, payer


def _sha(said: Mapping[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(json.dumps(said, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def digest_of(rail: str, work: str, number: int, terms: Mapping[str, Any], held: Any) -> str:
    """What a signature of a split names: the work, the number, both amounts and what was held, so no other proposal can be signed by
    it."""
    return _sha({"rail": rail, "work": work, "number": number, "to_worker": work_ways.amount_text(terms["to_worker"]),
                 "to_payer": work_ways.amount_text(terms["to_payer"]), "held": work_ways.amount_text(held)})


def date_terms(terms: Any, *, part: bool) -> Dict[str, Any]:
    """The terms of a later date: {"until"}, a contract's with the `part` it is for. The date in UTC; 422 where they are wrong."""
    names = {"part", "until"} if part else {"until"}
    if not isinstance(terms, Mapping) or set(terms) != names:
        raise _no("A later date names " + " and ".join(f"`{n}`" for n in sorted(names)) + ".", 422)
    if part and (type(terms["part"]) is not int or not 0 < terms["part"] < 2 ** 31):
        raise _no("`terms.part` is the number of the part.", 422)
    try:
        when = dt.datetime.fromisoformat(str(terms["until"]).replace("Z", "+00:00"))
    except ValueError:
        when = None
    if when is None or when.tzinfo is None:
        raise _no("`terms.until` is a date and time with its zone, like \"2027-01-05T12:00:00Z\".", 422)
    return {**({"part": terms["part"]} if part else {}), "until": when.astimezone(dt.timezone.utc).isoformat()}


_COLUMNS = "id, kind, number, by_did, side, words, terms, digest, held, until, answer, answered_at, created_at, mandate_id, permit_id"


async def _all(db: Any, rail: str, work: str) -> List[Dict[str, Any]]:
    rows = (await db.execute(text(f"SELECT {_COLUMNS} FROM work_steps WHERE rail = :r AND work = :w AND part = 0 AND kind = ANY(:k) "
                                  "ORDER BY number"), {"r": rail, "w": work, "k": KINDS})).mappings().all()
    return [dict(r) for r in rows]


def is_open(row: Mapping[str, Any], now: Optional[dt.datetime] = None) -> bool:
    return row["answer"] is None and row["until"] > (now or dt.datetime.now(dt.timezone.utc))


async def propose(db: Any, rail: str, work: str, *, side: str, by: str, terms: Any, words: Optional[str], held: Any,
                  kind: str = work_ways.SPLIT, mandate_id: Optional[str] = None, permit_id: Optional[int] = None) -> Dict[str, Any]:
    """A new proposal, which replaces the one that stands. Returns it as a read shows it. `held`: what is still held, for a split;
    None for a date, whose `terms` the rail has read (date_terms)."""
    if kind == work_ways.SPLIT:
        worker, payer = amounts(terms, held)
        terms = {"to_worker": work_ways.amount_text(worker), "to_payer": work_ways.amount_text(payer)}
    rows = await _all(db, rail, work)
    if sum(1 for r in rows if r["side"] == side) >= MOST:       # each is a row for good, an event and a notice to the other side
        raise _no(f"Your side has made {MOST} proposals for this work, which is the most. The other side can still propose one.")
    number = (rows[-1]["number"] + 1) if rows else 1
    await db.execute(text(
        "UPDATE work_steps SET answer = 'replaced', answered_by = :b, answered_at = now() WHERE rail = :r AND work = :w AND part = 0 "
        "AND kind = ANY(:k) AND answer IS NULL AND until > now()"), {"b": by, "r": rail, "w": work, "k": KINDS})
    until = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=DAYS)
    digest = (digest_of(rail, work, number, terms, held) if kind == work_ways.SPLIT
              else _sha({"rail": rail, "work": work, "number": number, "kind": kind, **terms}))
    await db.execute(text(
        "INSERT INTO work_steps (rail, work, part, kind, number, by_did, side, words, terms, digest, held, until, mandate_id, permit_id) "
        "VALUES (:r, :w, 0, :k, :n, :by, :side, :words, CAST(:terms AS JSONB), :digest, :held, :until, :mandate, :permit)"),
        {"r": rail, "w": work, "k": kind, "n": number, "by": by, "side": side, "words": words, "terms": json.dumps(terms),
         "digest": digest, "held": None if held is None else Decimal(str(held)), "until": until, "mandate": mandate_id,
         "permit": permit_id})
    return read_of((await _all(db, rail, work))[-1])


async def read_one(db: Any, rail: str, work: str, number: int, *, lock: bool = False) -> Dict[str, Any]:
    row = (await db.execute(text(f"SELECT {_COLUMNS} FROM work_steps WHERE rail = :r AND work = :w AND part = 0 AND kind = ANY(:k) "
                                 "AND number = :n" + (" FOR UPDATE" if lock else "")), {"r": rail, "w": work, "k": KINDS, "n": number})
           ).mappings().first()
    if row is None:
        raise _no("This work has no proposal with that number.", 404)
    return dict(row)


async def kind_of(db: Any, rail: str, work: str, number: int) -> Optional[str]:
    return (await db.execute(text("SELECT kind FROM work_steps WHERE rail = :r AND work = :w AND part = 0 AND kind = ANY(:k) "
                                  "AND number = :n"), {"r": rail, "w": work, "k": KINDS, "n": number})).scalar()


async def read_proposal(db: Any, rail: str, work: str, number: int) -> Dict[str, Any]:
    return read_of(await read_one(db, rail, work, number))


def date_of(row: Mapping[str, Any]) -> dt.datetime:
    return dt.datetime.fromisoformat(row["terms"]["until"])


def signed_again(row: Mapping[str, Any], *, side: str, digest: str) -> bool:
    """Whether this is the signature that was taken already, so it answers as it did."""
    return row["answer"] == "signed" and row["side"] != side and row["digest"] == digest


def _stands(row: Mapping[str, Any]) -> None:
    if row["answer"] is not None:
        raise _no(OTHER if row["answer"] == "replaced" else "This proposal was answered already.")
    if not is_open(row):
        raise _no("This proposal ran out. Propose again.")


def may_sign(row: Mapping[str, Any], *, side: str, digest: str) -> None:
    """What a signature asks of the proposal itself: open, made by the other side, the digest as read."""
    _stands(row)
    if row["side"] == side:
        raise _no("Your side proposed this: the other side signs it.", 403)
    if row["digest"] != digest:
        raise _no(OTHER)


async def to_sign(db: Any, rail: str, work: str, number: int, digest: str, held: Any, *, side: str) -> Dict[str, Any]:
    """The proposal a signature names, asked under the work's lock: open, made by the other side, the same digest, and what it divides
    is still held."""
    row = await read_one(db, rail, work, number, lock=True)
    may_sign(row, side=side, digest=digest)
    if held is not None and Decimal(str(row["held"])) != Decimal(str(held)):
        raise _no(LESS)
    if await promise_stop.revoked_under(db, row["mandate_id"], row["permit_id"]):
        raise _no(WITHDRAWN)
    return row


async def answer(db: Any, row: Mapping[str, Any], said: str, by: str) -> None:
    await db.execute(text("UPDATE work_steps SET answer = :a, answered_by = :b, answered_at = now() WHERE id = :i"),
                     {"a": said, "b": by, "i": row["id"]})


async def decline(db: Any, rail: str, work: str, number: int, *, side: str, by: str) -> Dict[str, Any]:
    row = await read_one(db, rail, work, number, lock=True)
    _stands(row)
    if row["side"] == side:
        raise _no("Your side proposed this: take it back instead.", 403)
    await answer(db, row, "declined", by)
    return row


async def take_back(db: Any, rail: str, work: str, number: int, *, side: str, by: str) -> Dict[str, Any]:
    row = await read_one(db, rail, work, number, lock=True)
    _stands(row)
    if row["side"] != side:
        raise _no("Only the side that proposed it takes it back.", 403)
    await answer(db, row, "taken_back", by)
    return row


def waits_for(events: Any, now: dt.datetime, *, only: Optional[str] = None) -> Optional[str]:
    """The side whose signature a proposal waits for, read from a work's steps ('payer' or 'worker'); None where none does. For the
    cards: a new proposal replaces the one before, so the newest step that makes or ends one says it. A later date says nothing more
    once the work is handed in or in a dispute. `only`: a proposal of this kind, else None. Pure."""
    moved_on = False
    for e in reversed(list(events)):
        kind = e.get("event_type")
        if kind in ("submitted", "milestone_submitted", "disputed"):
            moved_on = True
        if kind in ("proposal_declined", "proposal_taken_back", "split_signed", "terms_changed", "terms_not_set_aside"):
            return None
        if kind == "more_time":      # a signed date; more time the payer gives by itself ends no proposal
            said = e.get("payload")
            if (json.loads(said) if isinstance(said, str) else said or {}).get("proposal"):
                return None
        if kind == "proposed":
            at, said = e.get("at"), e.get("payload")
            if isinstance(at, str):
                at = dt.datetime.fromisoformat(at.replace("Z", "+00:00"))
            if isinstance(said, str):
                said = json.loads(said)
            if at is None or now >= (at if at.tzinfo else at.replace(tzinfo=dt.timezone.utc)) + dt.timedelta(days=DAYS):
                return None
            asked = (said or {}).get("kind") or work_ways.SPLIT
            if (only and asked != only) or (moved_on and asked in (work_ways.DATE, work_ways.TERMS)):
                return None
            return "worker" if (said or {}).get("by") == "payer" else "payer"
    return None


def read_of(row: Mapping[str, Any], *, ended: Optional[str] = None, stopped: bool = False) -> Dict[str, Any]:
    """A proposal as the two sides and the rulers read it (section 14.3). `ended`: why an open one says nothing any more
    ('ruled' or 'ended'); `stopped`: the payer's units are stopped, so a signature does not count now."""
    said = row["answer"]
    waiting = is_open(row)
    if waiting and ended:
        said, waiting = ended, False
    out = {"number": row["number"], "kind": row["kind"], "by": row["side"],
           "waits_for": ("worker" if row["side"] == "payer" else "payer") if waiting else None,
           "terms": row["terms"], "held": None if row["held"] is None else work_ways.amount_text(row["held"]), "words": row["words"], "digest": row["digest"],
           "made_at": row["created_at"].isoformat(), "until": row["until"].isoformat(), "answer": said,
           "answered_at": row["answered_at"].isoformat() if row["answered_at"] else None}
    if waiting and stopped and row["kind"] != work_ways.DATE:      # a date moves no units
        out["stopped"] = True
    return out


async def listing(db: Any, rail: str, work: str, *, ended: Optional[str] = None, stopped: bool = False,
                  dated: Optional[Callable[[Mapping[str, Any]], bool]] = None,
                  stands: Optional[Callable[[Mapping[str, Any]], bool]] = None) -> List[Dict[str, Any]]:
    """All proposals of a work, oldest first. `dated`: whether the date an open later date is about can still be moved. `stands`:
    whether what an open change of terms was made on still stands."""
    out = []
    for r in await _all(db, rail, work):
        over = (dated is not None and r["kind"] == work_ways.DATE and not dated(r)) \
            or (stands is not None and r["kind"] == work_ways.TERMS and not stands(r))
        gone = ended or ("ended" if is_open(r) and (over or await promise_stop.revoked_under(db, r["mandate_id"], r["permit_id"]))
                         else None)
        out.append(read_of(r, ended=gone, stopped=stopped))
    return out
