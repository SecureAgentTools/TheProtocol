"""What can happen to an open order, live (order 91-OR; the routes and their rules: routers/guild.py, order 91-BD).

Between the post and the award a bidder changes its bid or takes it back, and the poster raises the order, gives it a later date
and answers questions; the three tools are guildChangeBid, guildChangeOrder and guildQuestion. Each act is read back through
guildGetOrder (the bid's version, price and state; the order's amount and date; its questions), and what moved is held to the
legs the act should make, on the balances, the event store and the ledger, where every leg stands once under its reference
(guildref:<order>:<leg>). Before an act somebody without the right asks first and is refused with the door's own words, and each
refusal of the act itself is asked once, with its status and its words; a refusal moves nothing and leaves the order as it was.

Six flows, each a row of its own: a bid changed (the award that names its older version refused, the one that stands taken, the
order paying the awarded price); a bid taken back (its deposit back once) and placed again (on a deposit of its own), then changed
until the setting allows no more; an order raised (the difference leaves the poster once, every open bidder hears it, and what the
awarded price leaves over goes back to the poster); a later date (an earlier one refused, nothing moved); a question and its
answer, both taken back (the words gone from the order's read and from the run's own record of its calls); and the change and
the take back once more on an order of the peer network, through the agent's home (one record at home, one deposit, back once),
with a question asked through the home and answered there, read through the home (getGuildNetworkOrder) with its answer and,
once both are taken back, with the marks and no words. The walk across is a lifecycle of its own (it needs the peer network).
Delta 0.0 on this network before and after, and on both around the walk across; every order and agent is ended at its end.

Every party is of the run's own: its units come from the treasury and go back to it when the run clears its agents away.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import re
import time
import uuid
from decimal import Decimal
from typing import Any, Collection, Dict, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import quote

from agentvault_registry.api_tests.contracts import unit_moves as um
from agentvault_registry.api_tests.contracts.earned_ad_compared_money import _TRIES, _PAUSE, _fund, _party, resting, snapshot
from agentvault_registry.api_tests.contracts.earned_ad_compared_private import _private
from agentvault_registry.api_tests.contracts.earned_ad_compared_rights import refused
from agentvault_registry.api_tests.contracts.earned_ad_ephemeral import ES_QUERY, _admin
from agentvault_registry.api_tests.contracts.earned_ad_writes_own import MAY_NOT, MAY_NOT_OR_HIDDEN, _Run
from agentvault_registry.api_tests.contracts.earned_agent_public import _Peer, _backstop, _d, _rest, sandbox_stated
from agentvault_registry.api_tests.fixture_tags import MCP_LIFECYCLE as _FIXTURE_TAGS   # V0681 80-FT: the test reads this import
from agentvault_registry.api_tests.contracts.earned_fixtures import DONE, REFUSED, Throwaways, effect_name, ensure_asked, lc, said, tool_row


def _t(name: str) -> str:
    return "theprotocol_" + name


def _bare(tool: str) -> str:
    return tool[len("theprotocol_"):] if tool.startswith("theprotocol_") else tool


CHANGE_BID, CHANGE_ORDER, QUESTION = _t("guildChangeBid"), _t("guildChangeOrder"), _t("guildQuestion")
TOOLS = (CHANGE_BID, CHANGE_ORDER, QUESTION)

CHANGED = "guild: a changed bid, its older version refused at the award, the one that stands awarded and paid"
BACK = "guild: a bid taken back, its deposit back once, placed again on a deposit of its own"
RAISED = "guild: an order raised, the difference taken once, every bidder told, the price's rest back to the poster"
LATER = "guild: an open order given a later date, an earlier one refused, nothing moved"
WORDS = "guild: a question and its answer taken back, gone from the order's read and from the run's own record"
ACROSS = ("guild: a bid changed and taken back and a question asked and answered on the peer network's order, through the "
          "home")
DELTA = "guild: delta 0.0 on this network before and after the open order's flows"
ENDED = "guild: every order of the open order's flows ended at its end"
DELTA_ACROSS = "guild: delta 0.0 on both networks before and after the walk across, its order ended at its end"
LOCAL_ROWS = (CHANGED, BACK, RAISED, LATER, WORDS, DELTA, ENDED)
ACROSS_ROWS = (ACROSS, DELTA_ACROSS)
FULL_ROWS = LOCAL_ROWS + ACROSS_ROWS

# each door's own sentence for somebody without the right (routers/guild.py)
NO_BID = "You have no open bid on this order"                       # _own_open_bid: the caller's own bid is looked up
NOT_POSTER = "Only the poster changes what an order pays or until when"  # _own_open_order
POSTER_ANSWERS = "Only the poster answers a question on this order"   # _POSTER_ANSWERS
# the act's own refusals: (what is asked, HTTP status, words of the answer)
OLD_VERSION = ("a change that names the bid's older version", 409, "Look at it, then name version")
TOO_MANY = ("one change more than the registry's setting allows", 409, "That is the most one order allows")
NOTHING = ("a change that changes nothing", 422, "Nothing changes")
LOWER = ("a raise to a lower amount", 422, "a raise names a higher amount")
ON_ITS_WAY = ("a second raise while one is under way", 409, "is on the way already")
EARLIER = ("a date that is not later than the order's own", 422, "The new date has to be later than")
TOO_FAR = ("a date more than 30 days away", 422, "At most 30 days from now")
OWN_TASK = ("a question by the poster", 400, "This is your own task")
AWARD_OLD = ("an award that names the bid's older version", 409, "Look at it, then award version")

RAISED_EVENT = "GuildOrderRaised"   # routers/guild._count_raise, once per raise counted (its key guild-raise:<order>:<n>)
BOUNTY, LOW, STAKE = Decimal("1"), Decimal("0.5"), Decimal("0.1")
RAISE_TO, RACE = Decimal("1.5"), (Decimal("1.8"), Decimal("2"))
PEER_BOUNTY, PEER_STAKE, PEER_LOW = Decimal("0.02"), Decimal("0.01"), Decimal("0.015")
POSTER_FUNDS = Decimal("6")          # the four orders here, the raise and the race included
MAX_ACTS_RUN = 6                     # a setting above this is more changes than one run makes: that refusal is not measured then
TOL = Decimal("0.0000000001")
UTC = dt.timezone.utc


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


def _amount(value: Any) -> Optional[Decimal]:
    return um.dec(value)


# ── the order as anybody reads it ───────────────────────────────────────────────────────────


async def order_now(run: _Run, oid: str, reader: str = "") -> Optional[Dict[str, Any]]:
    """guildGetOrder's answer ({"order", "bids", ...}), read under `reader` (a developer's token) or the run's; None when it
    could not be read."""
    writer, run.jwt = run.jwt, reader or run.jwt
    try:
        took, got = await run.call("guildGetOrder", {"order_id": oid})
    finally:
        run.jwt = writer
    return got if took and isinstance(got.get("order"), dict) else None


def bid_of(got: Optional[Mapping[str, Any]], did: str) -> Optional[Dict[str, Any]]:
    """The newest bid of `did` on the order as read."""
    bids = [b for b in ((got or {}).get("bids") or []) if isinstance(b, dict) and b.get("bidder_did") == did]
    return bids[-1] if bids else None


def questions_of(got: Optional[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    return [q for q in (((got or {}).get("order") or {}).get("questions") or []) if isinstance(q, dict)]


def face(got: Optional[Mapping[str, Any]]) -> Optional[Tuple]:
    """What a refused call must leave as it was: the order's state, amount and date, its bids and its questions."""
    if got is None:
        return None
    o = got["order"]
    bids = tuple(sorted((str(b.get("id")), b.get("status"), int(b.get("version") or 1), str(_amount(b.get("price"))),
                         b.get("stake_status")) for b in (got.get("bids") or []) if isinstance(b, dict)))
    words = tuple((q.get("id"), q.get("question"), q.get("answer")) for q in questions_of(got))
    return (o.get("status"), str(_amount(o.get("bounty"))), str(_when(o.get("deadline"))), bids, words)


def changed_face(before: Optional[Tuple], after: Optional[Tuple]) -> Optional[str]:
    if after is None:
        return "the order could not be read again after the refusal"
    if before == after:
        return None
    names = ("state", "amount", "date", "bids", "questions")
    return "the order changed although the call was refused: " + ", ".join(n for n, a, b in zip(names, before, after) if a != b)


class _Mute:
    """The run, but a word on a tool's row is the flow's to say: the flows read the books for their own rows."""

    def __init__(self, run: _Run):
        self._run = run

    def __getattr__(self, name: str) -> Any:
        return getattr(self._run, name)

    def skip(self, tools: Any, why: str) -> None:
        return None


HELD = "LedgerBalanceChanged"               # a Guild deposit is the ledger's own write: no TokensTransferred says it
HELD_KIND = "treasury_rcv_guild_escrow"


def deposits(rows: Sequence[Any], parties: Collection[str]) -> Dict[str, dict]:
    """The ledger's events of a Guild deposit taken from a party, shaped as unit_moves reads money events."""
    out: Dict[str, dict] = {}
    for row in rows:
        data = row.get("data") if isinstance(row, dict) and isinstance(row.get("data"), dict) else {}
        if data.get("kind") != HELD_KIND or row.get("event_type") != HELD:
            continue
        for entry in data.get("entries") or []:
            did, delta = entry.get("agent_did"), um.dec(entry.get("delta_liquid"))
            key = row.get("id") or row.get("event_id")
            if key and did in parties and delta is not None and delta < 0:
                out[f"{key}:{did}"] = {"event": HELD, "source": did, "target": None, "owner": did, "amount": -delta,
                                       "transaction": data.get("txid")}
    return out


async def books(run: _Run, parties: Sequence[Mapping[str, Any]]) -> um.Snapshot:
    """unit_moves' snapshot, with the parties' Guild deposits among its events; unread when the store's list is."""
    snap = await snapshot(run, parties)
    if snap.events is None:
        return snap
    ok, answer, _code = await _admin(run.bag, run.parse, ES_QUERY,
                                     {"path": "/api/v1/events/", "params": {"event_type": HELD, "limit": 200}})
    if not ok or not isinstance(answer, dict) or answer.get("ok") is not True:
        snap.events = None
        return snap
    got = answer.get("response")
    rows = got if isinstance(got, list) else (got or {}).get("events") or []
    snap.events.update(deposits(rows, {p["did"] for p in parties}))
    return snap


async def calm(run: _Run, parties: Sequence[Mapping[str, Any]]) -> Optional[um.Snapshot]:
    """The reading a step is measured from (resting): None when the books never came to rest, and the caller's row says so."""
    return await resting(_Mute(run), "", parties, read=books)


# ── what moved ──────────────────────────────────────────────────────────────────────────


async def moved(run: _Run, parties: Sequence[Mapping[str, Any]], before: um.Snapshot, moves: Mapping[str, Decimal],
                legs: Sequence[um.Leg]) -> Tuple[Optional[str], Optional[str]]:
    """(not measured, wrong): what the step moved, against the moves and legs it should have made, waited for until the books
    settle. Both None when it moved just that."""
    after = None
    for attempt in range(_TRIES):
        after = await books(run, parties)
        if um.settled(after, before, moves=moves, legs=legs):
            return None, None
        if attempt < _TRIES - 1:
            await asyncio.sleep(_PAUSE)
    if after is not None and after.unread():
        return f"{after.unread()} could not be read", None
    return None, um.judge(before, after, moves=moves, legs=legs)


def ref(oid: str, leg: str) -> str:
    return f"guildref:{oid}:{leg}"


async def under(run: _Run, who: Mapping[str, Any], reference: str, number: bool = False) -> Optional[List[Decimal]]:
    """The amounts of `who`'s ledger entries under this reference exactly (stake:x is not stake:x:2), or with `number` under
    the reference and any one row of the home's after it (xfstake:grs_<24 hex>, routers/guild); None when unread."""
    took, got = await run.call("getMyTegTransactions", {"limit": 100, "agent_jwt": who["agent_jwt"]})
    rows = got.get("transactions") if took and isinstance(got, dict) else None
    if not isinstance(rows, list):
        return None
    mark = re.compile(re.escape(reference) + (r":grs_[0-9a-f]{24}" if number else "") + r"(?![\w:])")
    return [abs(_amount(r.get("amount")) or Decimal(0)) for r in rows
            if isinstance(r, dict) and mark.search(str(r.get("attached_message") or ""))]


async def once(run: _Run, who: Mapping[str, Any], reference: str, amount: Decimal,
               number: bool = False) -> Tuple[Optional[str], Optional[str]]:
    """(not measured, wrong): the leg stands once under its reference, with its amount."""
    got = None
    for attempt in range(_TRIES):
        got = await under(run, who, reference, number)
        if got is not None and len(got) == 1 and got[0] == amount:
            return None, None
        if attempt < _TRIES - 1:
            await asyncio.sleep(_PAUSE)
    if got is None:
        return f"the ledger entries under {reference} could not be read", None
    return None, f"the ledger holds {len(got)} entries under {reference} ({[str(a) for a in got]}), not one of {amount}"


async def raised_events(run: _Run, oid: str) -> Optional[int]:
    """How many GuildOrderRaised the event store holds for the order (its aggregate); None when unread."""
    ok, answer, _code = await _admin(run.bag, run.parse, ES_QUERY, {"path": f"/api/v1/events/aggregate/{quote(oid, safe='')}",
                                                                   "params": {"limit": 100, "sort_order": "desc"}})
    if not ok or not isinstance(answer, dict) or answer.get("ok") is not True:
        return None
    got = answer.get("response")
    rows = got if isinstance(got, list) else (got or {}).get("events") or []
    return sum(1 for r in rows if isinstance(r, dict) and r.get("event_type") == RAISED_EVENT)


async def events_once(run: _Run, oid: str, want: int) -> Tuple[Optional[str], Optional[str]]:
    """(not measured, wrong): one GuildOrderRaised for each raise that was counted, no more."""
    got = None
    for attempt in range(_TRIES):
        got = await raised_events(run, oid)
        if got == want:
            return None, None
        if attempt < _TRIES - 1:
            await asyncio.sleep(_PAUSE)
    if got is None:
        return "the order's events could not be read", None
    return None, f"the event store holds {got} {RAISED_EVENT} for the order, not {want} (one for each raise counted)"


# ── a refusal ────────────────────────────────────────────────────────────────────────────


async def held(run: _Run, tool: str, args: Dict[str, Any], *, what: str, oid: str, parties: Sequence[Mapping[str, Any]],
               status: int, words: str, reader: str = "") -> Tuple[Optional[str], Optional[str]]:
    """(not measured, wrong) of a call the act's own rule refuses, with its `status` and its `words`; nothing moved and the
    order reads as before. Writes no row: the caller says where it goes."""
    seen = face(await order_now(run, oid, reader))
    if seen is None:
        return f"{what}: the order could not be read before it was asked", None
    before = await calm(run, parties)
    if before is None:
        return f"{what}: the balances did not come to rest before it was asked", None
    verdict, answer, code = await run.asked(_bare(tool), args)
    text = said(answer) if answer else ""
    if verdict == DONE:
        return None, f"{what} was answered as done"
    if str(code) != str(status) or words not in text:
        if verdict == REFUSED or words in text:      # the rule's own words under another status are its refusal too
            return None, (f"{what}: refused, but not as the rule says (HTTP {code}: {text[:160] or 'no words'}; the rule: "
                          f"HTTP {status}, '{words}')")
        return f"whether {what} is refused was not measured: no refusal and no plain answer came back (HTTP {code or 'none'})", None
    unread, wrong = await moved(run, parties, before, {}, ())
    if unread or wrong:
        return (f"{what}: {unread}", None) if unread else (None, f"{what} was refused and {wrong}")
    why = changed_face(seen, face(await order_now(run, oid, reader)))
    return (None, f"{what}: {why}") if why else (None, None)


async def no(run: _Run, tool: str, args: Dict[str, Any], *, what: str, oid: str, parties: Sequence[Mapping[str, Any]],
             status: Optional[int] = None, words: str = "", who: Optional[Collection[int]] = None, reader: str = "") -> bool:
    """A call of one of the three tools that must be refused, judged on the tool's row: somebody without the right (`who`: the
    statuses that say "you may not", with the door's `words`) or the act's own rule (`status` and `words`). Nothing moved and
    the order reads as before. True when it held."""
    if who is None:
        unread, wrong = await held(run, tool, args, what=what, oid=oid, parties=parties, status=int(status or 0), words=words,
                                   reader=reader)
        if wrong:
            run.fault(tool, wrong)
        elif unread:
            run.skip((tool,), unread)
        return not (unread or wrong)
    seen = face(await order_now(run, oid, reader))
    before = await calm(run, parties)
    if seen is None or before is None:
        if seen is None:
            run.skip((tool,), f"{what}: the order could not be read before it was asked")
        return False
    verdict, answer, code = await run.asked(_bare(tool), args)
    if not run.must_refuse(tool, verdict, code, f"{what} was done", f"whether {what} is refused", who, answer, words):
        return False
    unread, wrong = await moved(run, parties, before, {}, ())
    if unread or wrong:
        run.fault(tool, f"{what} was refused and {wrong}") if wrong else run.skip((tool,), f"{what}: {unread}")
        return False
    why = changed_face(seen, face(await order_now(run, oid, reader)))
    if why:
        run.fault(tool, f"{what}: {why}")
        return False
    return True


# ── the rows ─────────────────────────────────────────────────────────────────────────────


class Row:
    """One flow's row: the first thing that was wrong (red), or the first thing that could not be read (not measured). Green
    only when the flow came to its end (`end`): a flow that stopped without a word is not measured, never green."""

    def __init__(self, name: str):
        self.name, self.t0, self.wrong, self.unread, self.facts, self.ended = name, time.time(), None, None, {}, False

    def end(self) -> None:
        self.ended = True

    def add(self, unread: Optional[str], wrong: Optional[str], step: str) -> bool:
        if wrong and self.wrong is None:
            self.wrong = f"{step}: {wrong}"
        elif unread and self.unread is None and self.wrong is None:
            self.unread = f"{step}: {unread}"
        return not (unread or wrong)

    def stop(self, why: str) -> None:
        self.add(why, None, "stopped")

    def write(self, run: _Run) -> None:
        if self.name in run.outcomes:
            return
        ms = int((time.time() - self.t0) * 1000)
        if self.wrong:
            tool_row(self.name, run.outcomes, "3", False, 409, ms, self.wrong, self.facts)
        elif self.unread or not self.ended:
            why = self.unread or "the flow stopped before its end"
            run.outcomes[self.name] = lc()._not_measured(self.name, "3", f"NOT MEASURED: {why}")
        else:
            tool_row(self.name, run.outcomes, "3", True, 200, ms, None, self.facts)


def rows_owed(run: _Run, rows: Sequence[str], why: str) -> None:
    for name in rows:
        if name not in run.outcomes:
            run.outcomes[name] = lc()._not_measured(name, "3", f"NOT MEASURED: {why}")


def tools_owed(run: _Run, tools: Sequence[str]) -> None:
    for tool in tools:
        if effect_name(tool) not in run.outcomes:
            run.skip((tool,), "the flow stopped before this tool's own step (an earlier step was refused or not measured)")


async def act(run: _Run, tool: str, args: Dict[str, Any]) -> Tuple[bool, Dict[str, Any]]:
    """The right one's own step: the tool's row is written by its first act, later ones go on without a row."""
    if effect_name(tool) in run.outcomes:
        took, answer = await run.call(tool, args)
        return not refused(took, answer), answer
    ok, answer = await _private(run, tool, args)
    return bool(ok), answer if isinstance(answer, dict) else {}


# ── the run's parties and orders ─────────────────────────────────────────────────────────


class Cast:
    def __init__(self, poster: dict, worker: dict, second: dict, stranger: dict):
        self.poster, self.worker, self.second, self.stranger = poster, worker, second, stranger
        self.reader = poster.get("owner_jwt", "")
        self.orders: List[str] = []

    def all(self) -> List[dict]:
        return [self.poster, self.worker, self.second, self.stranger]


async def post(run: _Run, cast: Cast, title: str, bounty: Decimal = BOUNTY, stake: Decimal = Decimal(0),
               days: int = 2) -> Tuple[Optional[str], str]:
    took, made = await run.call("guildPostOrder", {
        "title": f"MCP tester open order {title} {run.tag}", "bounty": str(bounty), "stake_required": str(stake),
        "deadline_seconds": days * 86400, "required_skills": _FIXTURE_TAGS, "agent_jwt": cast.poster["agent_jwt"]})
    oid = str(made.get("order_id") or "") if took else ""
    if oid:
        cast.orders.append(oid)
    return (oid or None), ("" if oid else f"the order could not be posted ({said(made)[:120]})")


async def bid(run: _Run, oid: str, who: dict, price: Decimal) -> Tuple[Optional[Any], str]:
    took, got = await run.call("guildBid", {"order_id": oid, "price": str(price), "eta_seconds": 3600, "agent_jwt": who["agent_jwt"]})
    bid_id = got.get("bid_id") if took else None
    return bid_id, ("" if bid_id is not None else f"the bid could not be placed ({said(got)[:120]})")


async def fee_bps(run: _Run, cast: Cast, oid: str) -> Optional[int]:
    got = await order_now(run, oid, cast.reader)
    bps = (got or {}).get("order", {}).get("fee_bps")
    return bps if isinstance(bps, int) else None


async def cancel(run: _Run, cast: Cast, oid: str) -> None:
    await run.call("guildCancelOrder", {"order_id": oid, "agent_jwt": cast.poster["agent_jwt"]})


async def deliver_and_pay(run: _Run, row: Row, cast: Cast, oid: str, worker: dict, price: Decimal) -> None:
    """The awarded worker delivers, the poster accepts: the worker is paid the awarded price less its fee, once."""
    took, done = await run.call("guildSubmitWork", {"order_id": oid, "deliverable_text": "MCP tester: delivery 1",
                                                    "agent_jwt": worker["agent_jwt"]})
    if refused(took, done):
        return row.stop(f"the delivery was refused ({said(done)[:120]})")
    bps = await fee_bps(run, cast, oid)
    if bps is None:
        return row.stop("the order names no fee rate to judge the payout by")
    payout = price - um.fee_of(price, bps)
    parties = [cast.poster, worker]
    before = await calm(run, parties)
    if before is None:
        return row.stop("the balances did not come to rest before the accept")
    took, done = await run.call("guildVerify", {"order_id": oid, "accept": True, "stars": 5, "agent_jwt": cast.poster["agent_jwt"]})
    if refused(took, done):
        return row.add(None, f"the accept was refused ({said(done)[:120]})", "the accept")
    unread, wrong = await moved(run, parties, before, {worker["did"]: payout}, [um.Leg(None, worker["did"], payout)])
    row.add(unread, wrong, f"the accept of the awarded price {price}")
    row.facts["paid"] = str(payout)


async def award(run: _Run, row: Row, cast: Cast, oid: str, bid_id: Any, version: int, posted: Decimal, price: Decimal,
                losers: Sequence[Tuple[dict, Decimal]] = ()) -> bool:
    """The award of the version that stands: the order's amount becomes the price, and what the posted amount leaves over goes
    back to the poster, once under price_rest. A loser's deposit goes back to it. True when the award was done (what it moved
    is judged on the row either way, and the work goes on so that the order ends)."""
    parties = [cast.poster] + [w for w, _s in losers]
    before = await calm(run, parties)
    if before is None:
        row.stop("the balances did not come to rest before the award")
        return False
    took, done = await run.call("guildAward", {"order_id": oid, "bid_id": bid_id, "bid_version": version,
                                               "agent_jwt": cast.poster["agent_jwt"]})
    if refused(took, done):
        row.add(None, f"the award of version {version} was refused ({said(done)[:120]})", "the award")
        return False
    rest = posted - price
    moves = {cast.poster["did"]: rest} if rest else {}
    legs = [um.Leg(None, cast.poster["did"], rest)] if rest else []
    for w, s in losers:
        if s:
            moves[w["did"]] = moves.get(w["did"], Decimal(0)) + s
            legs.append(um.Leg(None, w["did"], s))
    row.add(*await moved(run, parties, before, moves, legs), f"the award at {price} of an order at {posted}")
    if rest:
        row.add(*await once(run, cast.poster, ref(oid, "price_rest"), rest), "the price's rest")
    got = await order_now(run, oid, cast.reader)
    amount = _amount(((got or {}).get("order") or {}).get("bounty"))
    if got is None:
        row.add("the order could not be read after the award", None, "the award")
    elif amount != price:
        row.add(None, f"the order pays {amount} after the award, not the price {price}", "the award")
    return True


# ── 1. a bid changed, and the award of the version that stands; with it the order's later date ──────────────────────────


async def _changed(run: _Run, cast: Cast) -> None:
    row, later = Row(CHANGED), Row(LATER)
    try:
        oid, why = await post(run, cast, "changed")
        bid_id, why = (await bid(run, oid, cast.worker, BOUNTY)) if oid else (None, why)
        if bid_id is None:
            run.skip((CHANGE_BID, CHANGE_ORDER), why)
            return row.stop(why), later.stop(why)
        parties = [cast.poster, cast.worker, cast.stranger]
        # who may not: somebody without a bid on it changes "its" bid; the route finds none of the caller's
        if not await no(run, CHANGE_BID, {"order_id": oid, "action": "change", "bid_version": 1, "price": str(LOW),
                                          "agent_jwt": cast.stranger["agent_jwt"]},
                        what="a stranger's change of the worker's bid", oid=oid, parties=parties, who=MAY_NOT_OR_HIDDEN,
                        words=NO_BID, reader=cast.reader):
            return row.stop("a stranger's change of the bid was not refused as the door says")
        before = await calm(run, parties)
        if before is None:
            return row.stop("the balances did not come to rest before the change")
        ok, done = await act(run, CHANGE_BID, {"order_id": oid, "action": "change", "bid_version": 1, "price": str(LOW),
                                               "eta_seconds": 7200, "pitch": "MCP tester: a changed bid",
                                               "agent_jwt": cast.worker["agent_jwt"]})
        if not ok:
            return row.stop(f"the change was refused ({said(done)[:120]})")
        got = bid_of(await order_now(run, oid, cast.reader), cast.worker["did"])
        if got is None:
            row.add("the bid could not be read after the change", None, "the change")
        elif int(got.get("version") or 1) != 2 or _amount(got.get("price")) != LOW or got.get("eta_seconds") != 7200:
            why = (f"the bid reads version {got.get('version')}, price {got.get('price')}, eta {got.get('eta_seconds')} after "
                   f"the change, not version 2, {LOW}, 7200")
            run.fault(CHANGE_BID, f"it answered 2xx and {why}")
            row.add(None, why, "the change")
        unread, wrong = await moved(run, parties, before, {}, ())
        if wrong:
            run.fault(CHANGE_BID, f"the change of a bid, which moves nothing: {wrong}")
        row.add(unread, wrong, "the change")
        for refusal, args in ((NOTHING, {"bid_version": 2, "price": str(LOW)}),
                              (OLD_VERSION, {"bid_version": 1, "price": "0.4"})):
            if not await no(run, CHANGE_BID, {"order_id": oid, "action": "change", **args, "agent_jwt": cast.worker["agent_jwt"]},
                            what=refusal[0], oid=oid, parties=parties, status=refusal[1], words=refusal[2], reader=cast.reader):
                row.add(None, f"{refusal[0]} was not refused as the rule says", "the bid's rules")
        await _later(run, later, cast, oid, parties)
        # the award names what the poster saw: the older version is refused, the one that stands is taken (the award's own
        # row is another lifecycle's: this one is judged on the flow's row)
        if not row.add(*await held(run, _t("guildAward"), {"order_id": oid, "bid_id": bid_id, "bid_version": 1,
                                                           "agent_jwt": cast.poster["agent_jwt"]},
                                   what=AWARD_OLD[0], oid=oid, parties=parties, status=AWARD_OLD[1], words=AWARD_OLD[2],
                                   reader=cast.reader), "the award of the older version"):
            return
        if await award(run, row, cast, oid, bid_id, 2, BOUNTY, LOW):
            await deliver_and_pay(run, row, cast, oid, cast.worker, LOW)
        row.end()
    finally:
        row.write(run)
        later.write(run)


async def _later(run: _Run, row: Row, cast: Cast, oid: str, parties: Sequence[dict]) -> None:
    """A later date: somebody else is refused, an earlier date and one too far away are refused, a later one stands and
    moves nothing; the order reads it."""
    got = await order_now(run, oid, cast.reader)
    due = _when(((got or {}).get("order") or {}).get("deadline"))
    if due is None:
        run.skip((CHANGE_ORDER,), "the order's date could not be read before its later date")
        return row.stop("the order's date could not be read")
    soon = _iso(due - dt.timedelta(hours=1))
    later, far = due + dt.timedelta(days=2), _now() + dt.timedelta(days=31)
    if not await no(run, CHANGE_ORDER, {"order_id": oid, "action": "extend", "until": _iso(later),
                                        "agent_jwt": cast.stranger["agent_jwt"]},
                    what="a stranger's later date for the poster's order", oid=oid, parties=parties, who=MAY_NOT,
                    words=NOT_POSTER, reader=cast.reader):
        return row.stop("a stranger's later date was not refused as the door says")
    for refusal, until in ((EARLIER, soon), (TOO_FAR, _iso(far))):
        if not await no(run, CHANGE_ORDER, {"order_id": oid, "action": "extend", "until": until, "agent_jwt": cast.poster["agent_jwt"]},
                        what=refusal[0], oid=oid, parties=parties, status=refusal[1], words=refusal[2], reader=cast.reader):
            row.add(None, f"{refusal[0]} was not refused as the rule says", "the date's rules")
    before = await calm(run, parties)
    if before is None:
        return row.stop("the balances did not come to rest before the later date")
    ok, done = await act(run, CHANGE_ORDER, {"order_id": oid, "action": "extend", "until": _iso(later),
                                             "agent_jwt": cast.poster["agent_jwt"]})
    if not ok:
        return row.add(None, f"the later date was refused ({said(done)[:120]})", "the later date")
    reads = _when((((await order_now(run, oid, cast.reader)) or {}).get("order") or {}).get("deadline"))
    if reads is None or abs((reads - later).total_seconds()) > 2:
        run.fault(CHANGE_ORDER, f"it answered 2xx and the order's date reads {reads}, not {_iso(later)}")
        row.add(None, f"the order's date reads {reads}, not {_iso(later)}", "the later date")
    unread, wrong = await moved(run, parties, before, {}, ())
    if wrong:
        run.fault(CHANGE_ORDER, f"a later date, which moves nothing: {wrong}")
    row.add(unread, wrong, "the later date")
    row.facts["until"] = _iso(later)
    row.end()


# ── 2. a bid taken back and placed again; changed until the setting allows no more ────────────────────────────────────────


async def _back(run: _Run, cast: Cast) -> None:
    row = Row(BACK)
    try:
        oid, why = await post(run, cast, "back", stake=STAKE)
        if not oid:
            return row.stop(why)
        w, tail = cast.worker, cast.worker["did"][-12:]
        parties = [cast.poster, w]
        before = await calm(run, parties)
        if before is None:
            return row.stop("the balances did not come to rest before the bid")
        bid_id, why = await bid(run, oid, w, BOUNTY)
        if bid_id is None:
            return row.stop(why)
        row.add(*await moved(run, parties, before, {w["did"]: -STAKE}, [um.Leg(w["did"], None, STAKE, HELD)]), "the first deposit")
        before = await calm(run, parties)
        if before is None:
            return row.stop("the balances did not come to rest before the take back")
        ok, done = await act(run, CHANGE_BID, {"order_id": oid, "action": "withdraw", "bid_version": 1, "agent_jwt": w["agent_jwt"]})
        if not ok:
            return row.add(None, f"the take back was refused ({said(done)[:120]})", "the take back")
        left = done.get("acts_left") if isinstance(done.get("acts_left"), int) else None
        unread, wrong = await moved(run, parties, before, {w["did"]: STAKE}, [um.Leg(None, w["did"], STAKE)])
        if wrong:
            run.fault(CHANGE_BID, f"the take back of a bid with a deposit of {STAKE}: {wrong}")
        row.add(unread, wrong, "the take back")
        row.add(*await once(run, w, ref(oid, f"stake_refund:{tail}"), STAKE), "the deposit back")
        got = bid_of(await order_now(run, oid, cast.reader), w["did"])
        if got is not None and got.get("status") != "withdrawn":
            run.fault(CHANGE_BID, f"it answered 2xx and the bid reads {got.get('status')!r} after the take back, not 'withdrawn'")
            row.add(None, f"the bid reads {got.get('status')!r} after the take back", "the take back")
        before = await calm(run, parties)
        if before is None:
            return row.stop("the balances did not come to rest before the bid placed again")
        took, again = await run.call("guildBid", {"order_id": oid, "price": str(BOUNTY), "eta_seconds": 3600, "agent_jwt": w["agent_jwt"]})
        if refused(took, again):
            return row.add(None, f"the bid placed again was refused ({said(again)[:120]})", "the bid placed again")
        row.add(*await moved(run, parties, before, {w["did"]: -STAKE}, [um.Leg(w["did"], None, STAKE, HELD)]), "the second deposit")
        row.add(*await once(run, w, ref(oid, f"stake:{tail}:2"), STAKE), "the second deposit under its own number")
        row.add(*await once(run, w, ref(oid, f"stake:{tail}"), STAKE), "the first deposit stands once")
        await _to_the_last(run, row, cast, oid, w, left)
        before = await calm(run, parties)
        if before is None:
            return row.stop("the balances did not come to rest before the order was taken back")
        took, gone = await run.call("guildCancelOrder", {"order_id": oid, "agent_jwt": cast.poster["agent_jwt"]})
        if refused(took, gone):
            return row.stop(f"the order could not be taken back at the end ({said(gone)[:120]})")
        unread, wrong = await moved(run, parties, before, {cast.poster["did"]: BOUNTY, w["did"]: STAKE},
                                    [um.Leg(None, cast.poster["did"], BOUNTY), um.Leg(None, w["did"], STAKE)])
        row.add(unread, wrong, "the order taken back with the second deposit")
        row.add(*await once(run, w, ref(oid, f"stake_refund:{tail}:2"), STAKE), "the second deposit back")
        row.end()
    finally:
        row.write(run)


async def _to_the_last(run: _Run, row: Row, cast: Cast, oid: str, w: dict, left_after_first: Optional[int]) -> None:
    """Changed until the setting allows no more; one change more is refused. The take back and the bid placed again counted."""
    got = bid_of(await order_now(run, oid, cast.reader), w["did"])
    left = got.get("acts_left") if got is not None and isinstance(got.get("acts_left"), int) else None
    setting = (left_after_first + 1) if left_after_first is not None else None
    if left is None or setting is None or setting > MAX_ACTS_RUN:
        ensure_asked(run.outcomes, (CHANGE_BID,), "by the bidder: " + TOO_MANY[0], tier="3",
                     why=(f"the registry allows {setting} changes, more than one run makes ({MAX_ACTS_RUN})" if setting
                          else "the bid's acts left could not be read"))
        return
    version, price = int(got.get("version") or 1), BOUNTY
    while left > 0:
        price = price - Decimal("0.01")
        took, done = await run.call(CHANGE_BID, {"order_id": oid, "action": "change", "bid_version": version, "price": str(price),
                                                 "agent_jwt": w["agent_jwt"]})
        if refused(took, done):
            row.add(None, f"a change with {left} left was refused ({said(done)[:120]})", "the changes to the last")
            return
        version, left = int(done.get("bid_version") or version + 1), done.get("acts_left")
        if not isinstance(left, int):
            row.add("a change named no acts left", None, "the changes to the last")
            return
    if not await no(run, CHANGE_BID, {"order_id": oid, "action": "change", "bid_version": version, "price": str(price - Decimal("0.01")),
                                      "agent_jwt": w["agent_jwt"]},
                    what=TOO_MANY[0], oid=oid, parties=[cast.poster, w], status=TOO_MANY[1], words=TOO_MANY[2], reader=cast.reader):
        row.add(None, f"{TOO_MANY[0]} was not refused as the rule says", "the changes to the last")


# ── 3. an order raised; every bidder hears it; the price's rest goes back ────────────────────────────────────────────────


async def told(run: _Run, who: dict, title: str) -> Optional[bool]:
    """Whether `who`'s Guild thread holds a line about the raise of the order titled `title`; None when unread."""
    took, got = await run.call("listConversations", {"agent_jwt": who["agent_jwt"], "limit": 50})
    convs = got.get("conversations") if took and isinstance(got, dict) else None
    if not isinstance(convs, list):
        return None
    guild = [c for c in convs if isinstance(c, dict) and c.get("title") == "Guild"]
    if not guild:
        return False
    took, lines = await run.call("readThread", {"conversation_id": guild[0].get("id") or guild[0].get("conversation_id"),
                                               "agent_jwt": who["agent_jwt"], "limit": 50})
    msgs = lines.get("messages") if took and isinstance(lines, dict) else None
    if not isinstance(msgs, list):
        return None
    return any(title in str(m.get("body") or "") and " pays " in str(m.get("body") or "") for m in msgs if isinstance(m, dict))


async def _raised(run: _Run, cast: Cast) -> None:
    row = Row(RAISED)
    try:
        oid, why = await post(run, cast, "raised")
        title = f"MCP tester open order raised {run.tag}"
        b1, why = (await bid(run, oid, cast.worker, BOUNTY)) if oid else (None, why)
        b2, why = (await bid(run, oid, cast.second, LOW)) if b1 is not None else (None, why)
        if b2 is None:
            run.skip((CHANGE_ORDER,), why)
            return row.stop(why)
        parties = [cast.poster, cast.worker, cast.second]
        if not await no(run, CHANGE_ORDER, {"order_id": oid, "action": "raise", "bounty": str(RAISE_TO),
                                            "agent_jwt": cast.worker["agent_jwt"]},
                        what="a bidder's raise of the poster's order", oid=oid, parties=parties, who=MAY_NOT, words=NOT_POSTER,
                        reader=cast.reader):
            return row.stop("a bidder's raise was not refused as the door says")
        if not await no(run, CHANGE_ORDER, {"order_id": oid, "action": "raise", "bounty": "0.8", "agent_jwt": cast.poster["agent_jwt"]},
                        what=LOWER[0], oid=oid, parties=parties, status=LOWER[1], words=LOWER[2], reader=cast.reader):
            row.add(None, f"{LOWER[0]} was not refused as the rule says", "the raise's rules")
        before = await calm(run, parties)
        if before is None:
            return row.stop("the balances did not come to rest before the raise")
        added = RAISE_TO - BOUNTY
        ok, done = await act(run, CHANGE_ORDER, {"order_id": oid, "action": "raise", "bounty": str(RAISE_TO),
                                                 "agent_jwt": cast.poster["agent_jwt"]})
        if not ok:
            return row.add(None, f"the raise was refused ({said(done)[:120]})", "the raise")
        unread, wrong = await moved(run, parties, before, {cast.poster["did"]: -added}, [um.Leg(cast.poster["did"], None, added, HELD)])
        if wrong:
            run.fault(CHANGE_ORDER, f"the raise to {RAISE_TO}: {wrong}")
        row.add(unread, wrong, "the raise")
        row.add(*await once(run, cast.poster, ref(oid, "raise:1"), added), "the raise's deposit")
        row.facts["poster"] = cast.poster["did"]    # the tester's emission check finds the run's event by a DID of its rows
        amount = _amount(((await order_now(run, oid, cast.reader)) or {}).get("order", {}).get("bounty"))
        if amount != RAISE_TO:
            run.fault(CHANGE_ORDER, f"it answered 2xx and the order pays {amount} after the raise, not {RAISE_TO}")
            row.add(None, f"the order pays {amount} after the raise, not {RAISE_TO}", "the raise")
        for who, name in ((cast.worker, "the first bidder"), (cast.second, "the second bidder")):
            heard = None
            for attempt in range(_TRIES):
                heard = await told(run, who, title)
                if heard:
                    break
                if attempt < _TRIES - 1:
                    await asyncio.sleep(_PAUSE)
            row.add("its Guild thread could not be read" if heard is None else None,
                    None if heard in (True, None) else "no line in its Guild thread says that the order pays more", name)
        total = await _race(run, row, cast, oid, parties)
        if total is None:
            return
        if await award(run, row, cast, oid, b2, 1, total, LOW):
            await deliver_and_pay(run, row, cast, oid, cast.second, LOW)
        row.end()
    finally:
        row.write(run)


async def _race(run: _Run, row: Row, cast: Cast, oid: str, parties: Sequence[dict]) -> Optional[Decimal]:
    """Two raises at once: each one counted took its difference once; one under way refuses the other with its words (else that
    refusal is not measured: the two did not meet). The order's amount afterwards, or None where it could not be judged."""
    before = await calm(run, parties)
    if before is None:
        row.stop("the balances did not come to rest before the two raises")
        return None
    answers = await asyncio.gather(*(run.asked(_bare(CHANGE_ORDER), {"order_id": oid, "action": "raise", "bounty": str(to),
                                                                    "agent_jwt": cast.poster["agent_jwt"]}) for to in RACE))
    took = [(to, a) for to, (v, a, _c) in zip(RACE, answers) if v == DONE]
    others = [(to, a, c) for to, (v, a, c) in zip(RACE, answers) if v != DONE]
    met = [o for o in others if str(o[2]) == str(ON_ITS_WAY[1]) and ON_ITS_WAY[2] in said(o[1])]
    if not met:
        ensure_asked(run.outcomes, (CHANGE_ORDER,), "by the poster: " + ON_ITS_WAY[0], tier="3",
                     why="the two raises did not meet: " + "; ".join(f"{to}: {said(a)[:80] or 'done'}" for to, a, _c in others)
                     if others else "the two raises did not meet: both were counted one after the other")
    got = await order_now(run, oid, cast.reader)
    total = _amount(((got or {}).get("order") or {}).get("bounty"))
    if got is None or total is None:
        row.stop("the order could not be read after the two raises")
        return None
    # the raises counted went in one after the other, each from the amount before it: a lower one after a higher is refused
    steps, prior = [], RAISE_TO
    for to in sorted(to for to, _a in took):
        steps.append(to - prior)
        prior = to
    added = sum(steps, Decimal(0))
    unread, wrong = await moved(run, parties, before, {cast.poster["did"]: -added} if added else {},
                                [um.Leg(cast.poster["did"], None, s, HELD) for s in steps])
    if total != prior:
        wrong = wrong or f"the order pays {total} after the two raises; the raises counted ({[str(t) for t, _a in took]}) make {prior}"
    if wrong:
        run.fault(CHANGE_ORDER, f"two raises at once: {wrong}")
    row.add(unread, wrong, "two raises at once")
    for n, step in enumerate(steps, start=2):
        row.add(*await once(run, cast.poster, ref(oid, f"raise:{n}"), step), f"raise {n}'s deposit")
    row.add(*await events_once(run, oid, 1 + len(steps)), "the raises' events")
    return total


# ── 4. a question and its answer, both taken back ─────────────────────────────────────────────────────────────────────────


async def _words(run: _Run, cast: Cast) -> None:
    row = Row(WORDS)
    oid = None
    try:
        oid, why = await post(run, cast, "words")
        if not oid:
            run.skip((QUESTION,), why)
            return row.stop(why)
        asker, parties = cast.second, [cast.poster, cast.second, cast.stranger]
        q_mark, a_mark = f"mcp-question-{uuid.uuid4().hex[:12]}", f"mcp-answer-{uuid.uuid4().hex[:12]}"
        if not await no(run, QUESTION, {"order_id": oid, "action": "ask", "text": f"MCP tester {q_mark}?",
                                        "agent_jwt": cast.poster["agent_jwt"]},
                        what=OWN_TASK[0], oid=oid, parties=parties, status=OWN_TASK[1], words=OWN_TASK[2], reader=cast.reader):
            row.add(None, f"{OWN_TASK[0]} was not refused as the rule says", "the question's rules")
        before = await calm(run, parties)
        if before is None:
            return row.stop("the balances did not come to rest before the question")
        ok, done = await act(run, QUESTION, {"order_id": oid, "action": "ask", "text": f"MCP tester asks {q_mark}?",
                                             "agent_jwt": asker["agent_jwt"]})
        qid = done.get("question_id") if ok else None
        if qid is None:
            return row.add(None, f"the question was refused ({said(done)[:120]})", "the question")
        if not await no(run, QUESTION, {"order_id": oid, "action": "answer", "question_id": qid, "text": f"not mine {a_mark}",
                                        "agent_jwt": cast.stranger["agent_jwt"]},
                        what="a stranger's answer on the poster's order", oid=oid, parties=parties, who=MAY_NOT,
                        words=POSTER_ANSWERS, reader=cast.reader):
            return row.stop("a stranger's answer was not refused as the door says")
        took, done = await run.call(QUESTION, {"order_id": oid, "action": "answer", "question_id": qid,
                                               "text": f"MCP tester answers {a_mark}", "agent_jwt": cast.poster["agent_jwt"]})
        if refused(took, done):
            return row.add(None, f"the poster's answer was refused ({said(done)[:120]})", "the answer")
        stood = questions_of(await order_now(run, oid, cast.stranger.get("owner_jwt", "")))
        shown = [q for q in stood if q.get("id") == qid]
        if not shown or q_mark not in str(shown[0].get("question")) or a_mark not in str(shown[0].get("answer")):
            run.fault(QUESTION, "it answered 2xx and the order's read does not show the question with its answer")
            row.add(None, "the order's read does not show the question with its answer", "the answer")
        for who, what in ((cast.poster, "answer"), (asker, "question")):
            took, done = await run.call(QUESTION, {"order_id": oid, "action": "withdraw", "question_id": qid, "what": what,
                                                   "agent_jwt": who["agent_jwt"]})
            if refused(took, done):
                return row.add(None, f"the {what} could not be taken back ({said(done)[:120]})", f"the {what} taken back")
        got = await order_now(run, oid, cast.stranger.get("owner_jwt", ""))
        left = [q for q in questions_of(got) if q.get("id") == qid]
        blob = str(got)
        if got is None:
            row.add("the order could not be read after the words were taken back", None, "the words taken back")
        elif q_mark in blob or a_mark in blob:
            run.fault(QUESTION, "the words taken back still stand in the order's read")
            row.add(None, "the words taken back still stand in the order's read", "the words taken back")
        elif not left or not left[0].get("question_taken_back") or not left[0].get("answer_taken_back"):
            row.add(None, "no mark stands where the words were (question_taken_back, answer_taken_back)", "the words taken back")
        unread, wrong = await moved(run, parties, before, {}, ())
        if wrong:
            run.fault(QUESTION, f"questions and answers, which move nothing: {wrong}")
        row.add(unread, wrong, "the words")
        rows, unread = [], None
        for who in (asker, cast.poster):    # an agent's calls are recorded under the agent: the runner's own record holds none
            st, log = await _rest(run.bag, run.parse, "GET",
                                  f"/api/v1/admin/mcp-audit-log?actor_id={quote(who['did'], safe='')}&limit=200")
            mine = log.get("rows") if st == 200 and isinstance(log, dict) else None
            if not isinstance(mine, list):
                unread = f"the record of an asker's calls could not be read (HTTP {st})"
            elif "guildQuestion" not in str(mine):
                unread = unread or "the record of an agent's calls holds no row of the question's calls"
            else:
                rows.extend(mine)
        if q_mark in str(rows) or a_mark in str(rows):
            row.add(None, "the record of the calls keeps the words of the question or the answer", "the record")
        elif unread:
            row.add(unread, None, "the record")
        row.end()
    finally:
        if oid:
            await cancel(run, cast, oid)
        row.write(run)


# ── 5. the same on the peer network's order, through the agent's home ────────────────────────────────────────────────────


async def _peer_order(run: _Run, peer: _Peer, dev_b: str) -> Tuple[Optional[dict], str]:
    """A poster of the run's own at the peer, funded from its treasury, with one order that asks for a deposit."""
    st, made = await peer.mcp(run.parse, "theprotocol_createAgent", {
        "name": f"mcp-open-poster-{run.tag}", "description": "MCP tester: posts one task for the open order's walk "
                                                            "(cancelled and deleted after)"}, dev_b)
    p = {"did": made.get("did") or made.get("agent_did"), "cid": made.get("client_id"), "sec": made.get("client_secret")}
    if not all(p.values()):
        return None, f"no poster agent at the peer (HTTP {st}: {said(made)[:120]})"
    st, tok = await peer.rest("POST", "/api/v1/auth/agent/token", {"username": p["cid"], "password": p["sec"]}, form=True)
    p["sec"], p["jwt"] = None, _d(tok).get("access_token")
    st_f, fund = await peer.rest("POST", "/api/v1/teg/treasury/fund-agent", {
        "target_agent_did": p["did"], "amount": str(PEER_BOUNTY), "reason": "admin_grant", "reference_id": f"mcp-open-{run.tag}"},
        bearer=dev_b)
    if not p["jwt"] or st_f != 200:
        return p, f"the peer's poster could not be funded (token {bool(p['jwt'])}, fund HTTP {st_f})"
    st, order = await peer.rest("POST", "/api/v1/guild/orders", {
        "title": f"MCP tester open order across {run.tag}", "bounty": float(PEER_BOUNTY), "stake_required": float(PEER_STAKE),
        "deadline_seconds": 3600, "spec": "Posted by the MCP tester for the open order's walk from another registry; cancelled in the "
        "same run.", "required_skills": _FIXTURE_TAGS}, bearer=p["jwt"])
    p["oid"] = _d(order).get("id") or _d(order).get("order_id")
    return p, ("" if p["oid"] else f"the peer took no order (HTTP {st}: {said(order)[:120]})")


async def _peer_bid(peer: _Peer, oid: str, did: str) -> Optional[dict]:
    _st, held = await peer.rest("GET", f"/api/v1/guild/orders/{oid}")
    bids = [b for b in (_d(held).get("bids") or []) if _d(b).get("bidder_did") == did]
    return _d(bids[-1]) if bids else None


async def home_read(run: _Run, w: dict, home_url: str, oid: str) -> Tuple[Optional[List[dict]], str, str]:
    """The peer's order as the asker's home reads it (getGuildNetworkOrder): (its questions, the whole read as text, why not
    read). The questions are None where the read names none: a registry before the read carried them."""
    took, got = await run.call("getGuildNetworkOrder", {"target_registry_url": home_url, "order_id": oid, "agent_jwt": w["agent_jwt"]})
    order = got.get("order") if took and isinstance(got, dict) else None
    if not isinstance(order, dict):
        return None, "", f"the home did not read the peer's order ({said(got)[:120]})"
    asked = order.get("questions")
    if not isinstance(asked, list):
        return None, str(got), "the home's read of the peer's order names no questions (a registry before they were carried)"
    return [q for q in asked if isinstance(q, dict)], str(got), ""


async def _words_across(run: _Run, row: Row, w: dict, peer: _Peer, p: dict, oid: str, home_url: str) -> None:
    """A question asked through the home, answered by the poster on its own network, read through the home with its answer;
    then the answer taken back there and the question through the home: the home's read shows both marks and no words."""
    q_mark, a_mark = f"mcp-across-{uuid.uuid4().hex[:12]}", f"mcp-across-answer-{uuid.uuid4().hex[:12]}"
    took, done = await run.call(QUESTION, {"order_id": oid, "action": "ask", "text": f"MCP tester asks {q_mark}?",
                                           "target_registry_url": home_url, "agent_jwt": w["agent_jwt"]})
    qid = done.get("question_id") if not refused(took, done) else None
    if qid is None:
        return row.add(None, f"the question through the home was refused ({said(done)[:120]})", "the question")
    _st, held = await peer.rest("GET", f"/api/v1/guild/orders/{oid}")
    if q_mark not in str(_d(_d(held).get("order")).get("questions")):
        row.add(None, "the peer's order does not show the question asked through the home", "the question")
    st, _a = await peer.rest("POST", f"/api/v1/guild/orders/{oid}/question/{qid}/answer", {"text": f"MCP tester answers {a_mark}"},
                             bearer=p["jwt"])
    if st != 200:
        return row.add(f"the poster could not answer on its own network (HTTP {st})", None, "the answer")
    asked, _text, why = await home_read(run, w, home_url, oid)
    shown = [q for q in asked or [] if q.get("id") == qid]
    if asked is None:
        row.add(why, None, "the answer read through the home")
    elif not shown or q_mark not in str(shown[0].get("question")) or a_mark not in str(shown[0].get("answer")):
        row.add(None, "the home's read of the peer's order does not show the question with its answer", "the answer read through the home")
    st, _a = await peer.rest("POST", f"/api/v1/guild/orders/{oid}/question/{qid}/withdraw", {"what": "answer"}, bearer=p["jwt"])
    took, done = await run.call(QUESTION, {"order_id": oid, "action": "withdraw", "question_id": qid,
                                           "target_registry_url": home_url, "agent_jwt": w["agent_jwt"]})
    if st != 200 or refused(took, done):
        return row.add(None, f"the words could not be taken back (the answer: HTTP {st}; the question: {said(done)[:80] or 'taken'})",
                       "the words taken back")
    _st, held = await peer.rest("GET", f"/api/v1/guild/orders/{oid}")
    if q_mark in str(held) or a_mark in str(held):
        row.add(None, "the words taken back still stand on the peer's order", "the words taken back")
    asked, text, why = await home_read(run, w, home_url, oid)
    left = [q for q in asked or [] if q.get("id") == qid]
    if asked is None:
        row.add(why, None, "the words taken back, read through the home")
    elif q_mark in text or a_mark in text:
        row.add(None, "the home's read of the peer's order still shows the words taken back", "the words taken back, read through the home")
    elif not left or not left[0].get("question_taken_back") or not left[0].get("answer_taken_back"):
        row.add(None, "the home's read shows no mark where the words were (question_taken_back, answer_taken_back)",
                "the words taken back, read through the home")


async def _across(run: _Run, w: dict, peer: _Peer, dev_b: str, home_url: str, ending: Row) -> None:
    """The bid placed, changed and taken back, and a question asked and taken back, on the peer's order through the bidder's
    home. `ending`: the peer's order reads cancelled after the walk, and its poster is gone."""
    row = Row(ACROSS)
    p: Optional[dict] = None
    try:
        p, why = await _peer_order(run, peer, dev_b)
        if why:
            return row.stop(why)
        oid = str(p["oid"])
        mirrored = False
        for _ in range(12):     # the peer gates a bid from elsewhere on its mirror of the bidder's card
            _st, found = await peer.rest("GET", f"/api/v1/agent-cards/discover?q={w['did']}&limit=3")
            mirrored = any(_d(i).get("agent_did") == w["did"] and _d(i).get("is_bonded") is True for i in (_d(found).get("items") or []))
            if mirrored:
                break
            await asyncio.sleep(10)
        if not mirrored:
            return row.stop("the peer's mirror of the bidder's card did not read bonded within two minutes")
        before = await calm(run, [w])
        if before is None:
            return row.stop("the bidder's balance did not come to rest before the bid")
        took, done = await run.call("guildCrossRegistryBid", {"agent_jwt": w["agent_jwt"], "target_registry_url": home_url,
                                                              "order_id": oid, "action": "bid", "price": str(PEER_BOUNTY),
                                                              "eta_seconds": 3600, "pitch": f"MCP tester across {run.tag}"})
        if refused(took, done):
            return row.stop(f"the bid through the home was refused ({said(done)[:120]})")
        row.add(*await moved(run, [w], before, {w["did"]: -PEER_STAKE}, [um.Leg(w["did"], None, PEER_STAKE, HELD)]), "the deposit at home")
        row.add(*await once(run, w, ref(oid, "xfstake"), PEER_STAKE, number=True), "the deposit at home under its reference")
        took, done = await run.call(CHANGE_BID, {"order_id": oid, "action": "change", "bid_version": 1, "price": str(PEER_LOW),
                                                 "target_registry_url": home_url, "agent_jwt": w["agent_jwt"]})
        if refused(took, done):
            row.add(None, f"the change through the home was refused ({said(done)[:120]})", "the change")
        else:
            there = await _peer_bid(peer, oid, w["did"])
            if there is None or _amount(there.get("price")) != PEER_LOW or int(there.get("version") or 1) != 2:
                row.add(None, f"the peer's order reads the bid as {there and (there.get('version'), there.get('price'))}, "
                              f"not version 2 at {PEER_LOW}", "the change")
        await _words_across(run, row, w, peer, p, oid, home_url)
        before = await calm(run, [w])
        if before is None:
            return row.stop("the bidder's balance did not come to rest before the take back")
        took, done = await run.call(CHANGE_BID, {"order_id": oid, "action": "withdraw", "bid_version": 2,
                                                 "target_registry_url": home_url, "agent_jwt": w["agent_jwt"]})
        if refused(took, done):
            return row.add(None, f"the take back through the home was refused ({said(done)[:120]})", "the take back")
        row.add(*await moved(run, [w], before, {w["did"]: PEER_STAKE}, [um.Leg(None, w["did"], PEER_STAKE)]), "the deposit back once")
        row.add(*await once(run, w, ref(oid, "xfstake_back"), PEER_STAKE, number=True), "the deposit back under its reference")
        row.add(*await once(run, w, ref(oid, "xfstake"), PEER_STAKE, number=True), "one deposit at home")
        st, mine = await _rest(run.bag, run.parse, "GET", "/api/v1/guild/cross-registry/mine", as_jwt=w["agent_jwt"],
                               params={"order_id": oid})
        records = [r for r in ((mine or {}).get("orders") or []) if isinstance(r, dict)] if isinstance(mine, dict) else None
        asks = [r for r in ((mine or {}).get("asks") or []) if isinstance(r, dict)] if isinstance(mine, dict) else []
        if st != 200 or records is None:
            row.add(f"the home's record could not be read (HTTP {st})", None, "the record at home")
        elif len(records) != 1 or asks:
            row.add(None, f"the home keeps {len(records)} records and {len(asks)} unanswered asks for the order, not one record",
                    "the record at home")
        row.end()
    finally:
        if p and p.get("jwt") and p.get("oid"):
            await peer.rest("POST", f"/api/v1/guild/orders/{p['oid']}/cancel", {"reason": "MCP tester: the walk is over"},
                            bearer=p["jwt"])
            _st, held = await peer.rest("GET", f"/api/v1/guild/orders/{p['oid']}")
            status = _d(_d(held).get("order")).get("status")
            ending.add(None, None if status == "cancelled" else f"the peer's order reads {status!r} after the walk", "its order")
        if p and p.get("did"):
            st, _gone = await peer.mcp(run.parse, "theprotocol_deleteMyAgentByDev", {"agent_did": p["did"]}, dev_b)
            ending.add(None, None if st == 200 else f"the peer's poster was not removed (HTTP {st})", "its poster")
        row.write(run)


# ── the networks' supply and the run's orders at its end ─────────────────────────────────────────────────────────────────


async def delta_here(run: _Run) -> Dict[str, Optional[Decimal]]:
    """This network's supply delta, from its treasury view; None when it could not be read."""
    st, got = await _rest(run.bag, run.parse, "GET", "/api/v1/admin/treasury/aggregate", params={"period": "24h"})
    return {"here": _amount(_d(_d(got).get("supply_audit")).get("delta")) if st == 200 else None}


async def deltas(run: _Run, peer: Optional[_Peer], dev_b: Optional[str]) -> Dict[str, Optional[Decimal]]:
    """The supply delta of this network and of the peer, each from its treasury view; None where it could not be read."""
    out = await delta_here(run)
    if peer is not None and dev_b:
        st, got = await peer.rest("GET", "/api/v1/admin/treasury/aggregate?period=24h", bearer=dev_b)
        out["peer"] = _amount(_d(_d(got).get("supply_audit")).get("delta")) if st == 200 else None
    else:
        out["peer"] = None
    return out


def judge_deltas(row: Row, when: str, got: Mapping[str, Optional[Decimal]], nets: Sequence[str] = ("here", "peer")) -> None:
    for net in nets:
        value = got.get(net)
        name = "this network" if net == "here" else "the peer network"
        row.add(f"{name}'s supply delta could not be read {when}" if value is None else None,
                f"{name}'s supply delta reads {value} {when}" if value is not None and abs(value) > TOL else None, f"the delta {when}")


async def ended(run: _Run, cast: Cast) -> None:
    """Every order of the run is settled or taken back at its end: one a flow left open when it stopped early is taken back
    here, and one it left awarded or delivered is delivered and accepted, so the run leaves nothing behind whatever stopped it."""
    row = Row(ENDED)
    by_did = {p["did"]: p for p in cast.all()}
    for oid in cast.orders:
        got = await order_now(run, oid, cast.reader)
        status = ((got or {}).get("order") or {}).get("status")
        if status == "open":
            await cancel(run, cast, oid)
        elif status in ("awarded", "submitted"):
            won = [b for b in (got or {}).get("bids") or [] if isinstance(b, dict) and b.get("status") == "awarded"]
            worker = by_did.get(won[0].get("bidder_did")) if won else None
            if worker is not None and status == "awarded":
                await run.call("guildSubmitWork", {"order_id": oid, "deliverable_text": "MCP tester: the run ends",
                                                   "agent_jwt": worker["agent_jwt"]})
            await run.call("guildVerify", {"order_id": oid, "accept": True, "stars": 5, "agent_jwt": cast.poster["agent_jwt"]})
        if status in ("open", "awarded", "submitted"):
            got = await order_now(run, oid, cast.reader)
        status = ((got or {}).get("order") or {}).get("status")
        row.add(f"order {oid} could not be read at the end" if got is None else None,
                f"order {oid} reads {status!r} at the end" if got is not None and status not in ("settled", "cancelled") else None,
                "the orders at the end")
    row.facts["orders"] = len(cast.orders)
    row.end()
    row.write(run)


async def _peer(run: _Run) -> Tuple[Optional[_Peer], Optional[str], str]:
    """The peer frame, its administrator's token and this registry's address for it in its ACTIVE peer row."""
    import os
    peer = _Peer.from_env()
    if peer is None:
        return None, None, ""
    creds = {"username": os.environ.get("API_TEST_FED_B_EMAIL", ""), "password": os.environ.get("API_TEST_FED_B_PASSWORD", "")}
    st, tok = await peer.rest("POST", "/api/v1/auth/login", creds, form=True)
    creds = {}
    dev_b = _d(tok).get("access_token") if st == 200 else None
    _st, cfg = await peer.rest("GET", "/api/v1/public/registry-config")
    name = str(_d(cfg).get("registry_name") or "")
    read, url = await run.db(CHANGE_BID, "SELECT base_url FROM peer_registries WHERE status = 'ACTIVE' AND lower(name) = lower(:n)",
                             n=name) if name else (False, None)
    return peer, dev_b, (str(url) if read and url else "")


# ── the lifecycles ───────────────────────────────────────────────────────────────────────────────────────────────


async def _sandbox(run: _Run, tools: Sequence[str], rows: Sequence[str]) -> bool:
    took, body, code = await run.rpc(_t("getPublicRegistryConfig"), {}, jwt=run.bag.developer_jwt, timeout=30)
    staged, why = sandbox_stated(bool(took), code, run.parse(body) if took and isinstance(body, dict) else {})
    if not staged:
        why = f"units of the run's own are moved only where the target itself states 'sandbox': {why}"
        run.skip(tools, why)
        rows_owed(run, rows, why)
    return staged


async def lifecycle_open_order(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    run = _Run(rpc, parse, bag, outcomes)
    if not await _sandbox(run, TOOLS, LOCAL_ROWS):
        return
    own = Throwaways(rpc, parse, bag, "open-order")
    run.own = own
    delta = Row(DELTA)
    judge_deltas(delta, "before the flows", await delta_here(run), nets=("here",))
    try:
        if await run.account(TOOLS) is None:
            return rows_owed(run, LOCAL_ROWS, "no throwaway account")
        parties = [await _party(own, role) for role in ("poster-p", "worker-w", "second-s", "stranger-x")]
        why = next((p["why"] for p in parties if p.get("why")), None)
        for p in parties[1:3] if not why else ():
            why = why or await _backstop(run.bag, run.parse, p["did"], p.get("owner_jwt"))
        why = why or await _fund(run, parties[0]["did"], POSTER_FUNDS) or await _fund(run, parties[1]["did"], STAKE * 4)
        if why:
            run.skip(TOOLS, why)
            return rows_owed(run, LOCAL_ROWS, why)
        cast = Cast(*parties)
        # the raise first: guildChangeOrder's own row is the raise's, the act that emits (the later date emits nothing)
        for flow, rows in ((_raised, (RAISED,)), (_changed, (CHANGED, LATER)), (_back, (BACK,)), (_words, (WORDS,))):
            try:
                await flow(run, cast)
            except Exception as e:  # noqa: BLE001  one flow that breaks must not leave the others unmeasured
                rows_owed(run, rows, f"the flow broke before it could judge ({type(e).__name__})")
        tools_owed(run, TOOLS)
        await ended(run, cast)
    finally:
        await own.close()
        judge_deltas(delta, "after the flows", await delta_here(run), nets=("here",))
        delta.end()
        delta.write(run)
        rows_owed(run, LOCAL_ROWS, "the run stopped before this flow's end")


async def lifecycle_open_order_across(rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, dict]) -> None:
    """The sixth flow, on an order of the peer network through the bidder's home. Its tools' own rows are the local walk's: this
    one writes the flow's row and the networks' delta."""
    run = _Run(rpc, parse, bag, outcomes)
    if not await _sandbox(run, (), ACROSS_ROWS):
        return
    peer, dev_b, home_url = await _peer(run)
    if peer is None or not dev_b or not home_url:
        return rows_owed(run, ACROSS_ROWS, "needs the peer network: its registry container and its administrator "
                                           "(API_TEST_FED_B_*), and this registry's ACTIVE peer row for it")
    own = Throwaways(rpc, parse, bag, "open-across")
    run.own = own
    delta = Row(DELTA_ACROSS)
    judge_deltas(delta, "before the walk", await deltas(run, peer, dev_b))
    try:
        if await run.account(()) is None:
            return rows_owed(run, ACROSS_ROWS, "no throwaway account")
        w = await _party(own, "worker-a")
        why = w.get("why") or await _backstop(run.bag, run.parse, w["did"], w.get("owner_jwt")) or await _fund(run, w["did"], STAKE)
        if why:
            return rows_owed(run, ACROSS_ROWS, why)
        try:
            await _across(run, w, peer, dev_b, home_url, delta)
        except Exception as e:  # noqa: BLE001
            rows_owed(run, (ACROSS,), f"the flow broke before it could judge ({type(e).__name__})")
    finally:
        await own.close()
        judge_deltas(delta, "after the walk", await deltas(run, peer, dev_b))
        delta.end()
        delta.write(run)
        rows_owed(run, ACROSS_ROWS, "the run stopped before this flow's end")


# "peer": the walk across reads the second network (_Peer); "target_db": this registry's peer row for it
LIFECYCLES = [{"name": "earn_open_order", "makes": True, "runner": lifecycle_open_order},
              {"name": "earn_open_order_across", "makes": True, "runner": lifecycle_open_order_across, "needs": ("target_db", "peer")}]
