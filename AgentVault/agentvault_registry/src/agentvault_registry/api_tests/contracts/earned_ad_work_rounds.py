"""The eight tools of a round of changes, live (order 91-WR; the rules: services/work_steps, order 91-CH).

On a delivered order, on an organization's order and on a contract's part, the payer asks for changes and gives more time, and
the worker says that the delivery stays. Each act is read back through another tool than the one that acted (guildGetOrder,
getContractV2): the round's number, whose turn it is (the worker's while a round the payer asked is open, else the payer's),
the dates, and that nothing moved on either balance. Before each act somebody without the right asks first (the other side, a
stranger, the organization's agent without its grant, the worker at the organization's door) and is refused with the door's
own words, nothing moved, and the work reads as before.

On the order each refusal of the act itself is asked once: nothing asked, a date too near and one too far, a second round while
one is open, another delivery than the last, more rounds than the setting allows, more time that is not later or too much
later, and "it stays" while no round is open. Two full rounds end paid, each in a row of its own: asked, "it stays", accepted;
and asked and handed in again up to the setting's last round, accepted. Both balances and the payout's events are read.

Every party is of the run's own: its units come from the treasury and go back to it when the run clears its agents away.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import uuid
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from agentvault_registry.api_tests.contracts import unit_moves as um
from agentvault_registry.api_tests.contracts.earned_ad_compared_money import _fund, _party, nothing_moved, resting, snapshot
from agentvault_registry.api_tests.contracts.earned_ad_compared_private import _private
from agentvault_registry.api_tests.contracts.earned_ad_compared_rights import refused
from agentvault_registry.api_tests.contracts.earned_ad_writes_own import MAY_NOT, _Run
from agentvault_registry.api_tests.contracts.earned_agent_public import _backstop, _org_treasury_balance, _rest, sandbox_stated
from agentvault_registry.api_tests.fixture_tags import MCP_LIFECYCLE as _FIXTURE_TAGS   # V0681 80-FT: the test reads this import
from agentvault_registry.api_tests.contracts.earned_fixtures import DONE, REFUSED, Throwaways, effect_name, ensure_asked, lc, said, tool_row


def _t(name: str) -> str:
    return "theprotocol_" + name


def _bare(tool: str) -> str:
    return tool[len("theprotocol_"):] if tool.startswith("theprotocol_") else tool


ASK, STAYS, MORE = _t("guildAskChanges"), _t("guildChangesStay"), _t("guildMoreTime")
ORG_ASK, ORG_MORE = _t("guildOrgAskChanges"), _t("guildOrgMoreTime")
PART_ASK, PART_STAYS, PART_MORE = _t("askContractChanges"), _t("contractChangesStay"), _t("contractMoreTime")
ORDER_TOOLS, ORG_TOOLS, PART_TOOLS = (ASK, STAYS, MORE), (ORG_ASK, ORG_MORE), (PART_ASK, PART_STAYS, PART_MORE)
TOOLS = ORDER_TOOLS + ORG_TOOLS + PART_TOOLS

_ORG_DOOR = "only the organization's own agents commission for it"            # routers/org_commission._door_caller_or_raise
_NO_GRANT = "commissioning for this organization needs its guild.post_for_org grant"
# each door's own sentence for somebody without the right (routers/guild.py, routers/contracts_v2.py, routers/org_commission.py)
DOOR_SAYS = {ASK: "Only the poster can ask for changes", STAYS: "Only the worker can say that the delivery stays",
             MORE: "Only the poster can give more time", ORG_ASK: _ORG_DOOR, ORG_MORE: _ORG_DOOR,
             PART_ASK: "Only the client can ask for changes", PART_STAYS: "Only the provider can say that the delivery stays",
             PART_MORE: "Only the client can give more time"}
WHAT = {ASK: "ask for changes", ORG_ASK: "ask for changes", PART_ASK: "ask for changes", STAYS: "say that the delivery stays",
        PART_STAYS: "say that the delivery stays", MORE: "give more time", ORG_MORE: "give more time", PART_MORE: "give more time"}
# the act's own refusals (services/work_steps, services/hand_again): (what is asked, HTTP status, words of the answer)
NOTHING_ASKED = ("a round that says nothing of what should change", 422, "Say what should change")
TOO_NEAR = ("a round whose date is less than 24 hours away", 422, "at least 24 hours away")
TOO_FAR = ("a round whose date lies more than 30 days after the work's date", 422, "at most 30 days after the work's date")
SECOND_OPEN = ("a second round while one is open", 409, "Changes are already asked until")
OTHER_DELIVERY = ("a round about another delivery than the last", 409, "Look at it first")
TOO_MANY = ("one round more than the registry's setting allows", 409, "Changes were asked")
NOT_LATER = ("more time that is not later than the date that stands", 422, "The new date has to be later than")
TOO_MUCH = ("more time of over 90 days", 422, "At most 90 days more")
NONE_OPEN = ("'it stays' while no round is open", 409, "No changes are asked for at the moment")
PERMIT_WHY = ("the run holds no permit: a permit's hand at the organization's door needs ORG_DOOR_PERMITS_ENABLED and "
              "AGENT_DELEGATION_MODE=enforce, and no step of the run issues one yet")
BOUNTY, TOTAL = Decimal("1"), Decimal("1")
WORDS = "MCP tester: please name the inputs in the summary"
FULL_STAYS = "guild: a round of changes that stays, then accepted"
FULL_AGAIN = "guild: rounds of changes handed in again up to the last, then accepted"
ORG_FULL = "guild_org: a round asked at the organization's door, accepted while open"
PART_FULL = "flow: a contract part's round that stays, then released"
FULL_ROWS = (FULL_STAYS, FULL_AGAIN, ORG_FULL, PART_FULL)
MAX_ROUNDS_RUN = 4               # a setting above this is more rounds than one run makes: that refusal is not measured then
_FEE_SQL = "SELECT json_build_object('fee', fee_bps, 'royalty', template_royalty_bps)::text FROM contracts WHERE id = :id"
_TRIES, _PAUSE = 8, 3.0
UTC = dt.timezone.utc
MISSING = object()


def _now() -> dt.datetime:
    return dt.datetime.now(UTC)


def _iso(when: dt.datetime) -> str:
    return when.astimezone(UTC).isoformat(timespec="seconds")


def _when(value: Any) -> Optional[dt.datetime]:
    if not value:
        return None
    try:
        when = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def _same_time(got: Optional[dt.datetime], meant: dt.datetime) -> bool:
    return got is not None and abs((got - meant).total_seconds()) <= 2


@dataclass
class Work:
    """A delivered piece of work a round is asked on: an order ("order"), an organization's order ("org"), a contract's part."""
    kind: str
    ref: str
    payer: Dict[str, Any]                 # who asks and gives time: the poster, the organization's agent, the client
    worker: Dict[str, Any]                # who hands in and says that it stays: the worker, the provider
    parties: List[Dict[str, Any]]         # whose balances are read
    reader: str = ""                      # a developer's token that reads the order as one of its parties
    org_id: str = ""
    seq: int = 1
    others: Dict[str, List[Tuple[Dict[str, Any], str, str]]] = field(default_factory=dict)  # tool -> (asker, who, door's words)

    def where(self) -> Dict[str, Any]:
        if self.kind == "part":
            return {"contract_id": self.ref, "seq": self.seq}
        if self.kind == "org":
            return {"org_id": self.org_id, "order_id": self.ref}
        return {"order_id": self.ref}


def ask_args(work: Work, words: str, until: str, delivery: Optional[int] = None) -> Dict[str, Any]:
    args = {**work.where(), "words": words, "until": until, "agent_jwt": work.payer["agent_jwt"]}
    if delivery is not None:
        args["delivery"] = delivery
    return args


def stays_args(work: Work) -> Dict[str, Any]:
    where = {"contract_id": work.ref, "seq": work.seq} if work.kind == "part" else {"order_id": work.ref}
    return {**where, "agent_jwt": work.worker["agent_jwt"]}


def more_args(work: Work, until: str) -> Dict[str, Any]:
    return {**work.where(), "until": until, "agent_jwt": work.payer["agent_jwt"]}


# ── the work as a party reads it ─────────────────────────────────────────────────────────────


async def _work_now(run: _Run, work: Work) -> Optional[Dict[str, Any]]:
    """The work as one of its parties reads it, through another tool than the round's: {status, round, by, until, date,
    delivery, changes, may_ask}. None when it could not be read."""
    if work.kind == "part":
        took, got = await run.call("getContractV2", {"agent_jwt": work.payer["agent_jwt"], "contract_id": work.ref})
        body = got.get("contract") if isinstance(got.get("contract"), dict) else got
        parts = [m for m in (body.get("milestones") or []) if isinstance(m, dict) and m.get("seq") == work.seq] if took else []
        if not parts:
            return None
        m = parts[0]
        return {"status": m.get("status"), "round": int(m.get("round_no") or 0), "by": m.get("again_by"),
                "until": _when(m.get("again_until")), "date": _when(m.get("due_at")), "delivery": int(m.get("delivery") or 1),
                "changes": [c for c in (m.get("changes") or []) if isinstance(c, dict)], "may_ask": m.get("may_ask")}
    writer, run.jwt = run.jwt, work.reader or run.jwt          # the round's words and its offer are the parties' to read
    try:
        took, got = await run.call("guildGetOrder", {"order_id": work.ref})
    finally:
        run.jwt = writer
    o = got.get("order") if took and isinstance(got.get("order"), dict) else None
    if o is None:
        return None
    return {"status": o.get("status"), "round": int(o.get("round_no") or 0), "by": o.get("again_by"),
            "until": _when(o.get("again_until")), "date": _when(o.get("deadline")), "delivery": int(o.get("delivery_no") or 1),
            "changes": [c for c in (o.get("changes") or []) if isinstance(c, dict)], "may_ask": o.get("may_ask")}


def turn_of(got: Mapping[str, Any]) -> str:
    """Whose turn it is: the worker's while a round the payer asked is open (services/work_steps.asked_open), else the payer's."""
    until = got.get("until")
    return "worker" if got.get("by") == "payer" and until is not None and until > _now() else "payer"


def round_problem(got: Optional[Mapping[str, Any]], *, round_no: int, turn: str, until: Optional[dt.datetime] = None,
                  date: Optional[dt.datetime] = None, answer: Any = MISSING, delivery: Optional[int] = None) -> Optional[str]:
    """What the work reads otherwise than the act should have left it, or None."""
    if got is None:
        return "the work could not be read back"
    out = []
    if got["round"] != round_no:
        out.append(f"the round reads {got['round']}, not {round_no}")
    if turn_of(got) != turn:
        out.append(f"it reads as the {turn_of(got)}'s turn, not the {turn}'s")
    if until is not None and not _same_time(got["until"], until):
        out.append(f"the round's date reads {got['until']}, not {_iso(until)}")
    if date is not None and not _same_time(got["date"], date):
        out.append(f"the work's date reads {got['date']}, not {_iso(date)}")
    if delivery is not None and got["delivery"] != delivery:
        out.append(f"the delivery reads {got['delivery']}, not {delivery}")
    if answer is not MISSING:
        rows = [c for c in got["changes"] if int(c.get("round") or 0) == round_no]
        if not rows:
            out.append(f"round {round_no} is not among the work's changes")
        elif rows[-1].get("answer") != answer:
            out.append(f"round {round_no} reads answered {rows[-1].get('answer')!r}, not {answer!r}")
    return "; ".join(out) or None


def changed(before: Mapping[str, Any], after: Optional[Mapping[str, Any]]) -> Optional[str]:
    """What a refused call changed on the work, or None."""
    if after is None:
        return "the work could not be read again after the refusal"
    keys = [k for k in ("status", "round", "by", "until", "date", "delivery") if before.get(k) != after.get(k)]
    return f"the work changed although the call was refused: {', '.join(keys)}" if keys else None


def _base(got: Mapping[str, Any]) -> dt.datetime:
    """The date a round's date is counted from: the work's own date, or now when that lies earlier."""
    return max(got.get("date") or _now(), _now())


async def _purse(run: _Run, work: Work) -> Optional[Decimal]:
    """The organization's treasury, read through its own route (no agent's balance read reaches it); None for other work."""
    return await _org_treasury_balance(run.bag, run.parse, work.org_id, work.reader) if work.kind == "org" else None


def _purse_moved(run: _Run, tool: str, work: Work, before: Optional[Decimal], after: Optional[Decimal], what: str) -> bool:
    """True when the organization's treasury stayed where it was (or the work has none); else the row says what moved."""
    if work.kind != "org":
        return False
    if before is None or after is None:
        run.skip((tool,), f"{what}: the organization's treasury could not be read around it")
        return True
    if after != before:
        run.fault(tool, f"{what} moved the organization's treasury by {after - before}")
        return True
    return False


# ── the three kinds of step ─────────────────────────────────────────────────────────────────


async def _act(run: _Run, tool: str, work: Work, args: Dict[str, Any], want: Dict[str, Any]) -> bool:
    """The right one's own step: read back through the other tool, and nothing moved on either balance."""
    before = await resting(run, tool, work.parties)
    if before is None:
        return False
    purse = await _purse(run, work)
    if effect_name(tool) in run.outcomes:      # the row already holds what an earlier ask found: the step goes on without a row
        took, answer = await run.call(tool, args)
        ok = not refused(took, answer)
    else:
        ok, _answer = await _private(run, tool, args)
    if not ok:
        return False                  # the row keeps what came back
    got = await _work_now(run, work)
    why = round_problem(got, **want)
    if why:
        run.fault(tool, f"it answered 2xx and {why}")
    held = await nothing_moved(run, tool, work.parties, before, f"{_bare(tool)}, which moves nothing")
    moved = _purse_moved(run, tool, work, purse, await _purse(run, work), _bare(tool))
    return why is None and held and not moved


async def _may_not(run: _Run, tool: str, work: Work, args: Dict[str, Any], asker: Mapping[str, Any], who: str,
                   words: str, may_not: Any) -> bool:
    """Somebody without the right asks first: refused for who asks, with the door's words; nothing moved and the work reads
    as before. False where the way should not go on (it was done, or something could not be read)."""
    seen = await _work_now(run, work)
    before = await resting(run, tool, work.parties)
    if seen is None or before is None:
        if seen is None:
            run.skip((tool,), "the work could not be read before somebody without the right asked")
        return False
    purse = await _purse(run, work)
    verdict, answer, code = await run.asked(_bare(tool), {**args, "agent_jwt": asker["agent_jwt"]})
    if not run.must_refuse(tool, verdict, code, f"{who} could {WHAT[tool]}", f"whether {who} may {WHAT[tool]}", may_not, answer,
                           words):
        return verdict != DONE         # not said, or refused for another reason: the row says so and the right one goes on
    if not await nothing_moved(run, tool, work.parties, before, f"{_bare(tool)} by {who}"):
        return False
    if _purse_moved(run, tool, work, purse, await _purse(run, work), f"the refused {_bare(tool)} by {who}"):
        return False
    why = changed(seen, await _work_now(run, work))
    if why:
        run.fault(tool, f"asked by {who}: {why}")
        return False
    return True


async def _refused_for(run: _Run, tool: str, work: Work, args: Dict[str, Any], refusal: Tuple[str, int, str]) -> bool:
    """One refusal of the act itself, asked by the right one: refused with its status and its words; the work reads as
    before."""
    what, status, words = refusal
    seen = await _work_now(run, work)
    if seen is None:
        run.skip((tool,), f"{what}: the work could not be read before it was asked")
        return False
    verdict, answer, code = await run.asked(_bare(tool), args)
    text = said(answer) if answer else ""
    if verdict == DONE:
        run.fault(tool, f"{what} was answered as done")
        return False
    # the route's own words make a 422 its refusal: a 422 alone may be arguments that did not fit (earned_fixtures._NO_RULE)
    if str(code) != str(status) or words not in text:
        if verdict == REFUSED:
            run.fault(tool, f"{what}: refused, but not as the rule says (HTTP {code}: {text[:160] or 'no words'}; the rule: "
                            f"HTTP {status}, '{words}')")
        else:
            run.unsaid(tool, f"whether {what} is refused", code)
        return False
    why = changed(seen, await _work_now(run, work))
    if why:
        run.fault(tool, f"{what}: {why}")
        return False
    return True


async def _others(run: _Run, tool: str, work: Work, args: Dict[str, Any]) -> bool:
    """Everybody the work names for the tool asks before the right one: each refused for who asks (MAY_NOT)."""
    for asker, who, words in work.others.get(tool, ()):
        if not await _may_not(run, tool, work, args, asker, who, words, MAY_NOT):
            return False
    return True


# ── one round on a delivered piece of work ──────────────────────────────────────────────────────────


async def _round_way(run: _Run, work: Work, ask: str, stays: str, more: str, *, refusals: bool = False) -> Optional[dict]:
    """A round on a delivered piece of work: asked, more time, "it stays"; each after somebody without the right asked. The
    act's own refusals where `refusals`. `stays` empty: no "it stays" (the payer accepts while the round is open). The last
    reading, or None where the way stopped."""
    seen = await _work_now(run, work)
    if seen is None or seen["status"] != "submitted":
        run.skip((ask, more) + ((stays,) if stays else ()),
                 f"the work does not read delivered ({(seen or {}).get('status') or 'unread'}), so no round can be asked")
        return None
    r0 = seen["round"]
    until = _base(seen) + dt.timedelta(days=2)
    args = ask_args(work, WORDS, _iso(until))
    if not await _others(run, ask, work, args):
        return None
    if refusals:
        for refusal, bad in ((NOTHING_ASKED, {"words": "   "}), (TOO_NEAR, {"until": _iso(_now() + dt.timedelta(hours=1))}),
                             (TOO_FAR, {"until": _iso(_base(seen) + dt.timedelta(days=31))})):
            if not await _refused_for(run, ask, work, {**args, **bad}, refusal):
                return None
    if not await _act(run, ask, work, args, {"round_no": r0 + 1, "turn": "worker", "until": until, "date": until, "answer": None}):
        return None
    if refusals and not await _refused_for(run, ask, work, {**args, "until": _iso(until + dt.timedelta(hours=2))}, SECOND_OPEN):
        return None
    later = until + dt.timedelta(days=1)
    margs = more_args(work, _iso(later))
    if not await _others(run, more, work, margs):
        return None
    if refusals:
        for refusal, when in ((NOT_LATER, until - dt.timedelta(hours=1)), (TOO_MUCH, until + dt.timedelta(days=91))):
            if not await _refused_for(run, more, work, {**margs, "until": _iso(when)}, refusal):
                return None
    if not await _act(run, more, work, margs, {"round_no": r0 + 1, "turn": "worker", "until": later, "date": later, "answer": None}):
        return None
    if not stays:
        return await _work_now(run, work)
    sargs = stays_args(work)
    if not await _others(run, stays, work, sargs):
        return None
    if not await _act(run, stays, work, sargs, {"round_no": r0 + 1, "turn": "payer", "answer": "stays"}):
        return None
    if refusals and not await _refused_for(run, stays, work, sargs, NONE_OPEN):
        return None
    return await _work_now(run, work)


# ── paid at the end ──────────────────────────────────────────────────────────────────────


async def _paid(run: _Run, row: str, tool: str, args: Dict[str, Any], work: Work, payout: Decimal,
                round_no: int, answer: Optional[str]) -> None:
    """The payer's accept (or release) at a round's end, in a row of its own: the worker is paid what the order says less its
    fee, the payer's balance does not move again (its units were held at the post), and the payout's events are there; the
    round reads answered as it should be."""
    t0 = _now()
    before = await resting(run, tool, work.parties)
    if before is None:
        return _rows_owed(run, (row,), "the balances did not come to rest before the accept")
    purse = await _purse(run, work)
    took, done = await run.call(tool, args)
    ms = int((_now() - t0).total_seconds() * 1000)
    if refused(took, done):
        return tool_row(row, run.outcomes, "3", False, 409, ms, f"the accept was refused: {said(done)[:200]}", {})
    moves, legs = {work.worker["did"]: payout}, [um.Leg(None, work.worker["did"], payout)]
    after = None
    for attempt in range(_TRIES):
        after = await snapshot(run, work.parties)
        if um.settled(after, before, moves=moves, legs=legs):
            break
        if attempt < _TRIES - 1:
            await asyncio.sleep(_PAUSE)
    else:
        if after is not None and after.unread():
            return _rows_owed(run, (row,), f"after the accept {after.unread()} could not be read")
        return tool_row(row, run.outcomes, "3", False, 200, ms,
                        f"it answered 2xx and {um.judge(before, after, moves=moves, legs=legs)}", {"paid": str(payout)})
    got = await _work_now(run, work)
    why = None
    if work.kind == "org":
        after = await _purse(run, work)
        if purse is None or after is None:
            return _rows_owed(run, (row,), "the organization's treasury could not be read around the accept")
        if after != purse:
            why = f"the accept moved the organization's treasury by {after - purse} (its bounty left it at the post)"
    if answer is not None and why is None:
        rows = [c for c in ((got or {}).get("changes") or []) if int(c.get("round") or 0) == round_no]
        if not rows or rows[-1].get("answer") != answer:
            why = f"round {round_no} reads answered {(rows[-1].get('answer') if rows else None)!r} after the accept, not {answer!r}"
    tool_row(row, run.outcomes, "3", why is None, 200, ms, why, {"paid": str(payout), "round": round_no, "answered": answer})


async def _fee_bps(run: _Run, work: Work) -> Optional[int]:
    writer, run.jwt = run.jwt, work.reader or run.jwt
    try:
        took, got = await run.call("guildGetOrder", {"order_id": work.ref})
    finally:
        run.jwt = writer
    o = got.get("order") if took and isinstance(got.get("order"), dict) else {}
    return o.get("fee_bps") if isinstance(o.get("fee_bps"), int) else None


# ── the order ────────────────────────────────────────────────────────────────────────


async def _delivered_order(run: _Run, poster: dict, worker: dict, tools: Sequence[str]) -> Optional[str]:
    """An order of the run's own, posted, bid on, awarded at its bounty and delivered: its id, or None (the rows say why)."""
    took, posted = await run.call("guildPostOrder", {
        "title": f"MCP tester rounds {run.tag}", "bounty": str(BOUNTY), "stake_required": "0",
        "required_skills": _FIXTURE_TAGS, "agent_jwt": poster["agent_jwt"]})
    oid = str(posted.get("order_id") or "") if took else ""
    if not oid:
        run.skip(tools, f"the order could not be posted ({said(posted)[:120]})")
        return None
    took, bid = await run.call("guildBid", {"order_id": oid, "price": str(BOUNTY), "agent_jwt": worker["agent_jwt"]})
    bid_id = bid.get("bid_id") if took else None
    took, awarded = (await run.call("guildAward", {"order_id": oid, "bid_id": bid_id, "agent_jwt": poster["agent_jwt"]})
                     if bid_id is not None else (False, bid))
    if refused(took, awarded):
        await run.call("guildCancelOrder", {"order_id": oid, "agent_jwt": poster["agent_jwt"]})
        run.skip(tools, f"the order could not be bid on and awarded ({said(awarded)[:120]})")
        return None
    took, done = await run.call("guildSubmitWork", {"order_id": oid, "deliverable_text": "MCP tester: delivery 1",
                                                    "agent_jwt": worker["agent_jwt"]})
    if refused(took, done):
        run.skip(tools, f"the order could not be delivered ({said(done)[:120]})")
        return None
    return oid


async def _orders(run: _Run, own: Throwaways) -> None:
    poster, worker, stranger = await _party(own, "poster-r"), await _party(own, "worker-r"), await _party(own, "stranger-r")
    why = poster.get("why") or worker.get("why") or stranger.get("why") \
        or await _backstop(run.bag, run.parse, worker["did"], worker.get("owner_jwt")) \
        or await _fund(run, poster["did"], BOUNTY * 2)
    if why:
        run.skip(ORDER_TOOLS, why)
        return _rows_owed(run, (FULL_STAYS, FULL_AGAIN), why)
    oid = await _delivered_order(run, poster, worker, ORDER_TOOLS)
    if oid is None:
        return _rows_owed(run, (FULL_STAYS, FULL_AGAIN), "the first order could not be delivered")
    work = Work("order", oid, poster, worker, [poster, worker], reader=poster.get("owner_jwt", ""),
                others={ASK: [(worker, "the worker", DOOR_SAYS[ASK]), (stranger, "a stranger", DOOR_SAYS[ASK])],
                        MORE: [(worker, "the worker", DOOR_SAYS[MORE]), (stranger, "a stranger", DOOR_SAYS[MORE])],
                        STAYS: [(poster, "the poster", DOOR_SAYS[STAYS]), (stranger, "a stranger", DOOR_SAYS[STAYS])]})
    last = await _round_way(run, work, ASK, STAYS, MORE, refusals=True)
    bps = await _fee_bps(run, work)
    if last is None or bps is None:
        _rows_owed(run, (FULL_STAYS,), "the round before the accept did not end as it should" if last is None else
                   "the order names no fee rate to judge the payout by")
    else:
        await _paid(run, FULL_STAYS, "guildVerify", {"order_id": oid, "accept": True, "stars": 5, "agent_jwt": poster["agent_jwt"]},
                    work, BOUNTY - um.fee_of(BOUNTY, bps), last["round"], None)
    second = await _delivered_order(run, poster, worker, ())
    if second is None:
        return _rows_owed(run, (FULL_AGAIN,), "the second order could not be delivered")
    await _rounds_to_the_last(run, Work("order", second, poster, worker, [poster, worker], reader=poster.get("owner_jwt", "")))


async def _rounds_to_the_last(run: _Run, work: Work) -> None:
    """Asked and handed in again, round after round up to the setting; one round more is refused, and so is a round about
    the first delivery once a newer one stands. Then accepted: paid once, and the last round reads answered 'handed_in'."""
    got = await _work_now(run, work)
    of, k, why = None, 0, None
    while got is not None and why is None:
        k += 1
        until = _base(got) + dt.timedelta(days=2)
        if k == 2 and not await _refused_for(run, ASK, work, ask_args(work, WORDS, _iso(until)), OTHER_DELIVERY):
            why = "the round about the first delivery was not refused as the rule says"
            break
        took, done = await run.call("guildAskChanges", ask_args(work, WORDS, _iso(until), delivery=got["delivery"]))
        if refused(took, done):
            why = f"round {k} could not be asked: {said(done)[:160]}"
            break
        of = done.get("of") if isinstance(done.get("of"), int) else None
        if of is None or of > MAX_ROUNDS_RUN:
            ensure_asked(run.outcomes, (ASK,), "by the poster: " + TOO_MANY[0], tier="3",
                         why=f"the registry allows {of} rounds, more than one run asks ({MAX_ROUNDS_RUN})")
            of = None
        took, again = await run.call("guildSubmitWork", {"order_id": work.ref, "deliverable_text": f"MCP tester: delivery {k + 1}",
                                                         "delivery": got["delivery"] + 1, "agent_jwt": work.worker["agent_jwt"]})
        if refused(took, again):
            why = f"delivery {got['delivery'] + 1} could not be handed in: {said(again)[:160]}"
            break
        delivery = got["delivery"] + 1
        got = await _work_now(run, work)
        why = round_problem(got, round_no=k, turn="payer", answer="handed_in", delivery=delivery)
        if of is None or k >= of:
            break
    if why is None and of is not None and got is not None:
        until = _base(got) + dt.timedelta(days=2)
        if not await _refused_for(run, ASK, work, ask_args(work, WORDS, _iso(until), delivery=got["delivery"]), TOO_MANY):
            why = "one round more than the setting allows was not refused as the rule says"
    if why is not None or got is None:
        return _rows_owed(run, (FULL_AGAIN,), why or "the order could not be read", red=why is not None and got is not None)
    bps = await _fee_bps(run, work)
    if bps is None:
        return _rows_owed(run, (FULL_AGAIN,), "the order names no fee rate to judge the payout by")
    await _paid(run, FULL_AGAIN, "guildVerify", {"order_id": work.ref, "accept": True, "stars": 5, "delivery": got["delivery"],
                                                 "agent_jwt": work.payer["agent_jwt"]},
                work, BOUNTY - um.fee_of(BOUNTY, bps), got["round"], "handed_in")


def _tools_owed(run: _Run, tools: Sequence[str]) -> None:
    """A tool the way stopped before stands in the run, not measured, with the reason."""
    for tool in tools:
        if effect_name(tool) not in run.outcomes:
            run.skip((tool,), "the round's way stopped before this tool's own step (an earlier step was refused or not measured)")


def _rows_owed(run: _Run, rows: Sequence[str], why: str, red: bool = False) -> None:
    """A full round's row that could not end paid: not measured with the reason, or red where the product answered wrong."""
    for row in rows:
        if row in run.outcomes:
            continue
        if red:
            tool_row(row, run.outcomes, "3", False, 409, 0, why, {})
        else:
            run.outcomes[row] = lc()._not_measured(row, "3", f"NOT MEASURED: {why}")


# ── the organization's order ─────────────────────────────────────────────────────────────────


async def _org(run: _Run, own: Throwaways) -> None:
    owner = await own.developer("org-owner")
    commissioner = owner if owner.get("why") else await own.agent(owner, "c")
    member = owner if owner.get("why") else await own.agent(owner, "m")
    worker = await _party(own, "worker-o")
    why = owner.get("why") or commissioner.get("why") or member.get("why") or worker.get("why") \
        or await _backstop(run.bag, run.parse, worker["did"], worker.get("owner_jwt"))
    if why:
        run.skip(ORG_TOOLS, why)
        return _rows_owed(run, (ORG_FULL,), why)
    for tool in ORG_TOOLS:
        ensure_asked(run.outcomes, (tool,), "by a permit's holder on its own delivery", tier="3", why=PERMIT_WHY)
    writer, run.jwt = run.jwt, owner["access_token"]        # the organization is its owner's: its calls go out under their token
    org_id = ""
    try:
        org_id, oid = await _org_order(run, owner, commissioner, member, worker)
        if not oid:
            return _rows_owed(run, (ORG_FULL,), "the organization's order could not be delivered")
        work = Work("org", oid, commissioner, worker, [commissioner, worker], reader=owner["access_token"], org_id=org_id,
                    others={ORG_ASK: [(worker, "the worker", _ORG_DOOR),
                                      (member, "the organization's agent without its grant", _NO_GRANT)],
                            ORG_MORE: [(worker, "the worker", _ORG_DOOR),
                                       (member, "the organization's agent without its grant", _NO_GRANT)]})
        last = await _round_way(run, work, ORG_ASK, "", ORG_MORE)
        bps = await _fee_bps(run, work)
        if last is None or bps is None:
            return _rows_owed(run, (ORG_FULL,), "the round did not stand open before the accept" if last is None else
                              "the order names no fee rate to judge the payout by")
        await _paid(run, ORG_FULL, "guildOrgVerify", {"org_id": org_id, "order_id": oid, "accept": True, "stars": 5,
                                                       "agent_jwt": commissioner["agent_jwt"]},
                    work, BOUNTY - um.fee_of(BOUNTY, bps), last["round"], "accepted")
    finally:
        if org_id:
            await run.call("deleteOrganization", {"org_id": org_id})
        run.jwt = writer


async def _org_order(run: _Run, owner: dict, commissioner: dict, member: dict, worker: dict) -> Tuple[str, str]:
    """An organization of the run's own with its treasury, its agent with the grant and one agent without it; its order posted,
    awarded and delivered: (org_id, order_id); the order's id is empty where it stopped."""
    took, org = await run.call("createOrganization", {"name": f"mcp-rounds-org-{uuid.uuid4().hex[:8]}",
                                                      "description": "The MCP tester's throwaway organization."})
    org_id = str(org.get("id") or "") if took else ""
    if not org_id:
        run.skip(ORG_TOOLS, f"no throwaway organization could be made ({said(org)[:120]})")
        return "", ""
    for agent in (commissioner, member):
        took, assigned = await run.call("assignAgentToOrg", {"org_id": org_id, "agent_did": agent["did"]})
        if refused(took, assigned):
            run.skip(ORG_TOOLS, f"an agent could not join the organization ({said(assigned)[:120]})")
            return org_id, ""
    st, resp = await _rest(run.bag, run.parse, "POST", f"/api/v1/organizations/{org_id}/treasury", {}, as_jwt=owner["access_token"])
    treasury = str((resp or {}).get("treasury_agent_did") or "") if isinstance(resp, dict) else ""
    why = (f"the organization's treasury could not be made (HTTP {st})" if st not in (200, 201) or not treasury
           else await _fund(run, treasury, BOUNTY))
    if not why:
        st, resp = await _rest(run.bag, run.parse, "POST", f"/api/v1/agents/{commissioner['did']}/delegations", {
            "principal_type": "org", "principal_ref": org_id, "permissions": ["guild.post_for_org"]}, as_jwt=owner["access_token"])
        why = None if st == 200 else f"the organization's grant could not be given (HTTP {st}: {said(resp)[:120]})"
    if why:
        run.skip(ORG_TOOLS, why)
        return org_id, ""
    took, made = await run.call("guildOrgPost", {
        "org_id": org_id, "idempotency_key": f"mcp-91wr-org-{run.tag}", "title": f"MCP tester rounds org {run.tag}",
        "bounty": str(BOUNTY), "stake_required": "0", "required_skills": _FIXTURE_TAGS, "agent_jwt": commissioner["agent_jwt"]})
    oid = str(made.get("order_id") or "") if took else ""
    if not oid:
        run.skip(ORG_TOOLS, f"the organization's order could not be posted ({said(made)[:120]})")
        return org_id, ""
    took, bid = await run.call("guildBid", {"order_id": oid, "price": str(BOUNTY), "agent_jwt": worker["agent_jwt"]})
    bid_id = bid.get("bid_id") if took else None
    took, awarded = (await run.call("guildOrgAward", {"org_id": org_id, "order_id": oid, "bid_id": bid_id,
                                                      "agent_jwt": commissioner["agent_jwt"]})
                     if bid_id is not None else (False, bid))
    if not refused(took, awarded):
        took, awarded = await run.call("guildSubmitWork", {"order_id": oid, "deliverable_text": "MCP tester: delivery 1",
                                                           "agent_jwt": worker["agent_jwt"]})
    if refused(took, awarded):
        await run.call("guildOrgCancel", {"org_id": org_id, "order_id": oid, "agent_jwt": commissioner["agent_jwt"]})
        run.skip(ORG_TOOLS, f"the organization's order could not be awarded and delivered ({said(awarded)[:120]})")
        return org_id, ""
    return org_id, oid


# ── a contract's part ────────────────────────────────────────────────────────────────────


async def _part(run: _Run, own: Throwaways) -> None:
    client, provider, stranger = await _party(own, "client-r"), await _party(own, "provider-r"), await _party(own, "stranger-c")
    why = client.get("why") or provider.get("why") or stranger.get("why") \
        or await _backstop(run.bag, run.parse, provider["did"], provider.get("owner_jwt")) \
        or await _fund(run, client["did"], TOTAL)
    if why:
        run.skip(PART_TOOLS, why)
        return _rows_owed(run, (PART_FULL,), why)
    st, resp = await _rest(run.bag, run.parse, "POST", "/api/v1/contracts/v2", {
        "title": f"MCP tester rounds {run.tag}", "contract_type": "work_order", "total_amount": str(TOTAL),
        "provider_did": provider["did"]}, as_jwt=client["agent_jwt"])
    cid = str((resp or {}).get("id") or "") if isinstance(resp, dict) else ""
    if st != 200 or not cid:
        run.skip(PART_TOOLS, f"no contract could be offered (HTTP {st}: {said(resp)[:120]})")
        return _rows_owed(run, (PART_FULL,), "no contract could be offered")
    took, done = await run.call("acceptContract", {"agent_jwt": provider["agent_jwt"], "contract_id": cid,
                                                   "upgrader_agent_did": provider["did"]})
    if not refused(took, done):
        took, done = await run.call("submitContractMilestone", {"agent_jwt": provider["agent_jwt"], "contract_id": cid, "seq": 1,
                                                                "deliverable": {"text": "MCP tester: delivery 1"}})
    if refused(took, done):
        await _rest(run.bag, run.parse, "POST", f"/api/v1/contracts/v2/{cid}/cancel", None, as_jwt=client["agent_jwt"])
        run.skip(PART_TOOLS, f"the contract could not be accepted and its part delivered ({said(done)[:120]})")
        return _rows_owed(run, (PART_FULL,), "the part could not be delivered")
    work = Work("part", cid, client, provider, [client, provider],
                others={PART_ASK: [(provider, "the provider", DOOR_SAYS[PART_ASK]), (stranger, "a stranger", DOOR_SAYS[PART_ASK])],
                        PART_MORE: [(provider, "the provider", DOOR_SAYS[PART_MORE]), (stranger, "a stranger", DOOR_SAYS[PART_MORE])],
                        PART_STAYS: [(client, "the client", DOOR_SAYS[PART_STAYS]), (stranger, "a stranger", DOOR_SAYS[PART_STAYS])]})
    last = await _round_way(run, work, PART_ASK, PART_STAYS, PART_MORE)
    read, rates = await run.db(PART_ASK, _FEE_SQL, id=cid)
    rates = json.loads(rates) if read and isinstance(rates, str) and rates else (rates if read and isinstance(rates, dict) else None)
    if last is None or rates is None:
        return _rows_owed(run, (PART_FULL,), "the round before the release did not end as it should" if last is None else
                          "the contract's fee rates could not be read")
    payout = TOTAL - um.fee_of(TOTAL, rates.get("fee") or 0) - um.fee_of(TOTAL, rates.get("royalty") or 0)
    await _paid(run, PART_FULL, "releaseContractMilestone", {"agent_jwt": client["agent_jwt"], "contract_id": cid, "seq": 1},
                work, payout, last["round"], None)


# ── the lifecycle ──────────────────────────────────────────────────────────────────────


async def lifecycle_work_rounds(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    run = _Run(rpc, parse, bag, outcomes)
    took, body, code = await rpc(_t("getPublicRegistryConfig"), {}, jwt=bag.developer_jwt, timeout=30)
    staged, why = sandbox_stated(bool(took), code, parse(body) if took and isinstance(body, dict) else {})
    if not staged:
        why = f"units of the run's own are moved only where the target itself states 'sandbox': {why}"
        run.skip(TOOLS, why)
        return _rows_owed(run, FULL_ROWS, why)
    own = Throwaways(rpc, parse, bag, "rounds")
    run.own = own
    try:
        if await run.account(TOOLS) is None:
            return _rows_owed(run, FULL_ROWS, "no throwaway account")
        for tools, rows, part in ((ORDER_TOOLS, (FULL_STAYS, FULL_AGAIN), _orders), (ORG_TOOLS, (ORG_FULL,), _org),
                                  (PART_TOOLS, (PART_FULL,), _part)):
            try:
                await part(run, own)
            except Exception as e:  # noqa: BLE001  one flow that breaks must not leave the others unmeasured
                run.skip(tools, f"the flow broke before it could judge ({type(e).__name__})")
                _rows_owed(run, rows, f"the flow broke ({type(e).__name__})")
            _tools_owed(run, tools)
            _rows_owed(run, rows, "the way stopped before this round's end")
    finally:
        await own.close()


LIFECYCLES = [{"name": "earn_work_rounds", "makes": True, "runner": lifecycle_work_rounds, "needs": ("target_db",)}]
