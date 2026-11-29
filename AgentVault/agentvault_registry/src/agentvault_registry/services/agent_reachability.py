"""V0677 77-HB3 (DESIGN_2026-11-25_AGENT_REACHABILITY.md, core lines 4 and 5): one reading from the two stamps; the ledger
gets the change, not the pulse; a durable list of those changes.

THE TWO STAMPS (77-HB2, services/agent_presence.py), kept apart: when the agent last CALLED US (agents.last_active_at, at
most one stamp a minute) and when WE last REACHED IT (agents.last_reached_at, a probe that read healthy, 77-HB4), with the
latest probe's word and time (agents.last_health, last_health_at).

THE READING, from both, four words and the time it took that state, never a cause (a reading names no reason: no status
code, no timeout, no address):

  reachable      a sign of life inside its window: it called us within `called_window_s`, or we reached it within
                 `reached_window_s`
  quiet          its window ran out and nothing says it is gone: no probe failed after its last sign of life, and it has
                 been silent for less than `silent_for_s`
  not_reachable  its window ran out and a probe failed after its last sign of life, or it has been silent for
                 `silent_for_s` (or it never showed a sign of life and a probe failed)
  unknown        no sign of life and no failed probe: nothing to read

THE THRESHOLDS, in one place (`thresholds()`), from the interval the registry asks of an idle agent (H, 77-HB2's
next_heartbeat_seconds: five minutes) and the probing worker's cadence (P, 77-HB4's PROBE_BASE_S: five minutes, in cycles
of CHECK_INTERVAL):

  called_window_s  = 2H + 60      one missed heartbeat, plus the minute a stamp may lag the call (HB2 stamps once a minute)
  reached_window_s = 2P + cycle   one missed probe, plus the cycle a due probe may wait for
  silent_for_s     = 12H          twelve asked intervals: an hour at five minutes, then silence is the answer
  announce_every_s = 3600         at most one ledger event per agent per hour (the design's hour)

THE STATED READING (agent_reachability, one row per agent this registry holds): what the card states (77-HB5 reads it
through `card_states`, the contract reachability_card imports directly) and what the list records. It follows the
reading: at each cycle of the probing worker the reading is taken again, and a different word is a change, written to
the list (agent_reachability_changes) with the time it took the state; the native card is touched at the change point
(reachability_card.on_reading_changed) so the peers re-fetch it. A first reading is recorded and announces nothing, and
touches no card (a mirror takes a first block once, 77-HB5): on the day this ships every agent gets one, and the ledger
hears none of them. The time a first `reachable` began is not stated (the stamps keep only the latest sign of life).

THE LEDGER GETS THE CHANGE (AgentReachabilityChanged, through the registry's normal emitter; its event_emission_policies
row is written first, by migration 0286: registry yes, TEG never, skipped in projections, it moves no balance). Only two
words reach the ledger, reachable and not_reachable; quiet is the wait between the last sign of life and the verdict and
asserts nothing new, so it is never announced (a silent agent writes ONE event, not two), and unknown is no word at all.
The ledger's first word for an agent is its baseline, set without an event. An event is written when the stated reading
is reachable or not_reachable, differs from the ledger's last word, and the ledger last heard of the agent at least an
hour ago: so a change is announced only if it has STAYED changed until the hour allows it, and a flapping agent writes at
most one event an hour while its card follows it. The event's key names the agent and the change, so a retry, a second
evaluator or the outbox drainer never writes it twice; an announced change the store did not take is sent again next
cycle, under the same key.

It never edits the ledger: nothing here writes, rewrites or backfills an event (the AgentHeartbeat rows stay), and a
first reading writes none. It never shows one registry's guess about another's agent: the rows belong to agents this
registry holds (a foreign key to agents.did), and a mirror is never read.
"""
from __future__ import annotations

import logging
import time
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

REACHABLE, QUIET, NOT_REACHABLE, UNKNOWN = "reachable", "quiet", "not_reachable", "unknown"
READING_STATES = (REACHABLE, QUIET, NOT_REACHABLE, UNKNOWN)
LEDGER_STATES = (REACHABLE, NOT_REACHABLE)       # the only words the ledger hears
CHANGE_EVENT_TYPE = "AgentReachabilityChanged"
FAILED_PROBES = ("unhealthy", "unreachable")     # 77-HB4's words for a probe that did not reach the agent
SILENT_HEARTBEATS = 12                           # silent this many asked intervals: not reachable
ANNOUNCE_EVERY_S = 3600                          # at most one ledger event per agent per hour
EMIT_BUDGET_S = 30.0                             # a cycle spends at most this long handing changes to the emitter
EMIT_MAX = 200                                   # ... and hands it at most this many
EMIT_RETRY_FOR = timedelta(days=1)               # an announced change the store did not take is sent again for a day
EMIT_CLAIM_FOR = timedelta(minutes=5)            # a pass's claim on the changes it sends (a pass that dies frees them then)
EMIT_LOSSES_IN_A_ROW = 3                         # three losses in a row end a pass: the store is refusing everything
EVALUATED_OUT = ("revoked", "deleted")           # an agent in these states is not read (its card is gone or enforced)


@dataclass(frozen=True)
class Thresholds:
    heartbeat_s: int
    probe_s: int
    called_window_s: int
    reached_window_s: int
    silent_for_s: int
    announce_every_s: int

    def as_dict(self) -> Dict[str, int]:
        return asdict(self)


def thresholds() -> Thresholds:
    """The reading's thresholds, the one place they are defined (see the module docstring)."""
    from .agent_presence import STAMP_EVERY_S, next_heartbeat_seconds
    from ..background_tasks.agent_health_checker import CHECK_INTERVAL, PROBE_BASE_S
    h, p = int(next_heartbeat_seconds()), int(PROBE_BASE_S)
    return Thresholds(heartbeat_s=h, probe_s=p, called_window_s=2 * h + int(STAMP_EVERY_S),
                      reached_window_s=2 * p + int(CHECK_INTERVAL), silent_for_s=SILENT_HEARTBEATS * h,
                      announce_every_s=ANNOUNCE_EVERY_S)


@dataclass(frozen=True)
class Stamps:
    called: Optional[datetime] = None     # agents.last_active_at: it called us
    reached: Optional[datetime] = None    # agents.last_reached_at: we reached it
    probe: Optional[str] = None           # agents.last_health: the latest probe's word
    probed: Optional[datetime] = None     # agents.last_health_at: when that probe ran


@dataclass(frozen=True)
class Stated:
    state: str
    since: Optional[datetime]
    changed_at: Optional[datetime]
    ledger_state: Optional[str] = None    # the ledger's last word for the agent (its baseline before any event)
    ledger_at: Optional[datetime] = None  # when the ledger last heard of it (None: never an event)


@dataclass(frozen=True)
class Decision:
    state: str                                              # the stated reading after this evaluation
    since: Optional[datetime]
    first: bool = False                                     # this registry's first reading of the agent
    change: Optional[Tuple[str, str, Optional[datetime]]] = None   # (from, to, since): the stated reading changes
    ledger: Optional[str] = None                            # "announce" (one event), "baseline" (no event) or None
    ledger_from: Optional[str] = None
    ledger_to: Optional[str] = None


def _utc(t: Optional[datetime]) -> Optional[datetime]:
    if t is None:
        return None
    return t.replace(tzinfo=timezone.utc) if t.tzinfo is None else t.astimezone(timezone.utc)


def _windows(st: Stamps, th: Thresholds) -> List[Tuple[datetime, datetime]]:
    """(sign of life, the end of its window) for each stamp that is set."""
    out = []
    for t, w in ((st.called, th.called_window_s), (st.reached, th.reached_window_s)):
        t = _utc(t)
        if t is not None:
            out.append((t, t + timedelta(seconds=w)))
    return out


def reading(st: Stamps, now: datetime, th: Thresholds) -> Tuple[str, Optional[datetime]]:
    """The reading of these stamps at `now`, and the moment the stamps say it took that state. For `reachable` that
    moment is not known from the stamps alone (they keep only the latest sign of life): None, filled at a change by
    `reachable_since`."""
    now = _utc(now)
    probed = _utc(st.probed)
    failed = st.probe in FAILED_PROBES and probed is not None
    wins = _windows(st, th)
    if not wins:
        return (NOT_REACHABLE, probed) if failed else (UNKNOWN, None)
    last = max(t for t, _u in wins)
    until = max(u for _t, u in wins)
    if now < until:
        return REACHABLE, None
    turned = []
    silent_at = max(until, last + timedelta(seconds=th.silent_for_s))
    if now >= silent_at:
        turned.append(silent_at)
    if failed and probed > last:
        turned.append(max(until, probed))
    if turned:
        return NOT_REACHABLE, min(turned)
    return QUIET, until


def reachable_since(st: Stamps, now: datetime, th: Thresholds, after: Optional[datetime]) -> Optional[datetime]:
    """At a change into reachable: the earliest sign of life that still counts and is newer than `after` (when the
    previous reading began), else the latest one that counts."""
    now, after = _utc(now), _utc(after)
    live = [t for t, u in _windows(st, th) if now < u]
    if not live:
        return None
    newer = [t for t in live if after is None or t > after]
    return min(newer) if newer else max(live)


def decide(st: Stamps, stated: Optional[Stated], now: datetime, th: Thresholds) -> Decision:
    """What one evaluation does for one agent: its first reading, a change of its stated reading, and the ledger's word."""
    now = _utc(now)
    live, live_since = reading(st, now, th)
    if stated is None:
        known = live in LEDGER_STATES
        return Decision(state=live, since=live_since, first=True, ledger="baseline" if known else None,
                        ledger_to=live if known else None)
    change = None
    current, since = stated.state, stated.since
    if live != stated.state:
        since = live_since
        if live == REACHABLE:
            since = reachable_since(st, now, th, after=stated.since or stated.changed_at)
        change = (stated.state, live, since)
        current = live
    ledger = None
    if current in LEDGER_STATES:
        if stated.ledger_state is None:
            ledger = "baseline"
        elif stated.ledger_state != current:
            last = _utc(stated.ledger_at)
            if last is None or (now - last).total_seconds() >= th.announce_every_s:
                ledger = "announce"
    return Decision(state=current, since=since, change=change, ledger=ledger,
                    ledger_from=stated.ledger_state if ledger else None, ledger_to=current if ledger else None)


def event_key(did: str, change_id: int, nonce: Optional[str] = None) -> str:
    """One key per announced change, stored on the change and sent again under it (a retry is the same key). The DID is
    the home's own, so two registries writing to one store (an operator and its frame) never share a key; the random part
    keeps a change numbered again (the registry's database restored from a backup, or 0286 downgraded and applied again)
    from reusing a key the store already holds, which the store would take as done while the ledger never heard it."""
    return f"agent_reachability:{did}:{int(change_id)}:{nonce or uuid.uuid4().hex[:12]}"


def _iso(t: Optional[datetime]) -> Optional[str]:
    t = _utc(t)
    return t.isoformat() if t is not None else None


def event_data(did: str, from_state: Optional[str], to_state: str, since: Optional[datetime]) -> Dict[str, Any]:
    """The event's whole body: the agent, the ledger's previous word, the new one, and when the reading took it. No
    cause, no address, no probe detail."""
    if from_state not in LEDGER_STATES or to_state not in LEDGER_STATES or from_state == to_state:
        raise ValueError(f"the ledger hears reachable <-> not_reachable only, not {from_state!r} -> {to_state!r}")
    return {"agent_did": did, "from_state": from_state, "to_state": to_state, "since": _iso(since)}


async def emit_change(emitter, row) -> bool:
    """Hand one announced change to the registry's emitter (its policy gate decides, as for every event). True when the
    emitter took it: written, deferred to its outbox, or refused by this registry's policy row; False when it was lost
    (logged and counted by emit_or_report, and sent again next cycle under the same key)."""
    from ..event_emitter import emit_or_report
    return await emit_or_report(
        emitter, event_type="AgentReachabilityChanged", aggregate_id=row.agent_did,
        data=event_data(row.agent_did, row.event_from, row.to_state, row.since),
        idempotency_key=row.event_key, aggregate_type="Agent", where="agent_reachability.change")


# ---------------------------------------------------------------------------------------------- the reads

_STATES_SQL = text(
    "SELECT r.agent_did, r.state, r.since FROM agent_reachability r JOIN agents a ON a.did = r.agent_did "
    "WHERE r.agent_did IN :dids AND a.status NOT IN ('revoked', 'deleted')"
).bindparams(bindparam("dids", expanding=True))


async def card_states(db: AsyncSession, dids: Sequence[str]) -> Dict[str, Dict[str, Any]]:
    """77-HB5's contract: {did: {"state", "since"}} for the agents among `dids` this registry holds and reads (a DID with
    no reading is left out; a mirror has none). `since` is ISO 8601, or None where it is not known."""
    ids = sorted({d for d in dids if d})
    if not ids:
        return {}
    rows = (await db.execute(_STATES_SQL, {"dids": ids})).fetchall()
    return {r[0]: {"state": r[1], "since": _iso(r[2])} for r in rows if r[1] in READING_STATES}


def _change_out(r) -> Dict[str, Any]:
    """`announced`: the change was given its ledger event; `emitted`: the emitter took it (an announced change given up
    after a day reads announced and not emitted: the ledger never heard it)."""
    return {"id": int(r.id), "agent_did": r.agent_did, "from_state": r.from_state, "to_state": r.to_state,
            "since": _iso(r.since), "recorded_at": _iso(r.recorded_at), "announced": bool(r.announced),
            "emitted": bool(r.emitted)}


async def _changes(db: AsyncSession, *, did: Optional[str], limit: int, before_id: Optional[int]) -> Tuple[List[Dict[str, Any]], Optional[int]]:
    where, params = [], {"n": int(limit) + 1}
    if did:
        where.append("agent_did = :did")
        params["did"] = did
    if before_id:
        where.append("id < :before")
        params["before"] = int(before_id)
    sql = ("SELECT id, agent_did, from_state, to_state, since, recorded_at, (event_key IS NOT NULL) AS announced, "
           "(emitted_at IS NOT NULL) AS emitted "
           "FROM agent_reachability_changes" + (" WHERE " + " AND ".join(where) if where else "")
           + " ORDER BY id DESC LIMIT :n")
    rows = (await db.execute(text(sql), params)).fetchall()
    more = len(rows) > limit
    out = [_change_out(r) for r in rows[:limit]]
    return out, (out[-1]["id"] if more and out else None)


async def reading_and_changes(db: AsyncSession, did: str, *, limit: int = 50,
                              before_id: Optional[int] = None) -> Dict[str, Any]:
    """The owner's read: the agent's reading now, the list of its changes newest first, and the thresholds."""
    changes, nxt = await _changes(db, did=did, limit=limit, before_id=before_id)
    return {"agent_did": did, "reading": (await card_states(db, [did])).get(did), "changes": changes,
            "next_before_id": nxt, "thresholds": thresholds().as_dict()}


async def changes_page(db: AsyncSession, *, did: Optional[str] = None, limit: int = 100,
                       before_id: Optional[int] = None) -> Dict[str, Any]:
    """The admin's read: every agent's changes newest first (or one agent's), and how many agents read each state now."""
    changes, nxt = await _changes(db, did=did, limit=limit, before_id=before_id)
    counts = (await db.execute(text(
        "SELECT r.state, count(*) FROM agent_reachability r JOIN agents a ON a.did = r.agent_did "
        "WHERE a.status NOT IN ('revoked', 'deleted') GROUP BY r.state"))).fetchall()
    return {"changes": changes, "next_before_id": nxt, "readings": {s: int(n) for s, n in counts},
            "thresholds": thresholds().as_dict()}


# ---------------------------------------------------------------------------------------------- the evaluation

_EVAL_SQL = text(
    "SELECT a.did, a.last_active_at, a.last_reached_at, a.last_health, a.last_health_at, "
    "r.state, r.since, r.changed_at, r.ledger_state, r.ledger_at "
    "FROM agents a LEFT JOIN agent_reachability r ON r.agent_did = a.did "
    "WHERE a.status NOT IN ('revoked', 'deleted') ORDER BY a.did"
)

# a first reading: the stated row (nothing if another evaluator wrote one first), then its list row
_FIRST_STATED_SQL = text(
    "INSERT INTO agent_reachability (agent_did, state, since, changed_at, ledger_state) "
    "SELECT u.d, u.s, u.si, CAST(:now AS timestamptz), u.l FROM unnest(CAST(:dids AS text[]), CAST(:states AS text[]), "
    "CAST(:sinces AS timestamptz[]), CAST(:ledgers AS text[])) AS u(d, s, si, l) "
    "ON CONFLICT (agent_did) DO NOTHING RETURNING agent_did")
_FIRST_LIST_SQL = text(
    "INSERT INTO agent_reachability_changes (agent_did, from_state, to_state, since, recorded_at) "
    "SELECT u.d, NULL, u.s, u.si, CAST(:now AS timestamptz) FROM unnest(CAST(:dids AS text[]), CAST(:states AS text[]), "
    "CAST(:sinces AS timestamptz[])) AS u(d, s, si)")
# a change: compare and set on the stated row, so a second evaluator in the same cycle records nothing twice
_CHANGE_SQL = text(
    "UPDATE agent_reachability SET state = :to, since = :since, changed_at = :now "
    "WHERE agent_did = :did AND state = :frm AND changed_at = :was RETURNING agent_did")
_CHANGE_LIST_SQL = text(
    "INSERT INTO agent_reachability_changes (agent_did, from_state, to_state, since, recorded_at) "
    "VALUES (:did, :frm, :to, :since, :now) RETURNING id")
# the ledger's first word is a compare on the stated row as the decision read it (its state and when it took it): a
# baseline taken from a row another evaluator has since changed writes nothing (the review of 33c551f3b). A later word
# needs no such compare: _apply announces only the list's latest change and only when it is the word announced, and the
# latest change is always the stated row's state (both are written in one transaction), so a stale announcement is
# refused there; its own compare is on the ledger's word and when the ledger heard it
_BASELINE_SQL = text(
    "UPDATE agent_reachability SET ledger_state = :to WHERE agent_did = :did AND ledger_state IS NULL "
    "AND state = :state AND changed_at = :changed RETURNING agent_did")
_LEDGER_SQL = text(
    "UPDATE agent_reachability SET ledger_state = :to, ledger_at = :now WHERE agent_did = :did "
    "AND ledger_state IS NOT DISTINCT FROM :frm AND ledger_at IS NOT DISTINCT FROM :was RETURNING agent_did")
_ANNOUNCE_SQL = text(
    "UPDATE agent_reachability_changes SET event_key = :key, event_from = :frm, announced_at = :now "
    "WHERE id = :id AND event_key IS NULL")
_LATEST_SQL = text("SELECT id, to_state FROM agent_reachability_changes WHERE agent_did = :did ORDER BY id DESC LIMIT 1")
# one evaluator at a time on a registry's database: the probing worker's 30 s leader lock is not renewed while its cycle
# runs, so a cycle past 30 s lets a second worker start one; a second evaluator finds this lock held and reads nothing
_EVAL_LOCK_SQL = text("SELECT pg_try_advisory_xact_lock(hashtextextended('agent_reachability.evaluate', 0))")
# the emit pass: a change refused for a day is given up (once, loudly); the rest are claimed by one pass at a time
_SENDABLE = ("event_key IS NOT NULL AND emitted_at IS NULL AND emit_gave_up_at IS NULL "
             "AND (emit_claimed_until IS NULL OR emit_claimed_until < :now)")
_GIVE_UP_SQL = text(
    f"UPDATE agent_reachability_changes SET emit_gave_up_at = :now, emit_claimed_until = NULL "
    f"WHERE {_SENDABLE} AND announced_at <= :floor RETURNING id, agent_did, emit_attempts")
_CLAIM_SQL = text(
    f"UPDATE agent_reachability_changes SET emit_claimed_until = :until WHERE id IN ("
    f"SELECT id FROM agent_reachability_changes WHERE {_SENDABLE} ORDER BY emit_attempts, id LIMIT :n FOR UPDATE SKIP LOCKED) "
    f"RETURNING id, agent_did, event_from, to_state, since, event_key, emit_attempts")
_EMITTED_SQL = text(
    "UPDATE agent_reachability_changes SET emitted_at = :now, emit_claimed_until = NULL WHERE id IN :ids AND emitted_at IS NULL"
).bindparams(bindparam("ids", expanding=True))
_LOST_SQL = text(
    "UPDATE agent_reachability_changes SET emit_attempts = emit_attempts + 1, emit_claimed_until = NULL WHERE id IN :ids"
).bindparams(bindparam("ids", expanding=True))
_RELEASE_SQL = text(
    "UPDATE agent_reachability_changes SET emit_claimed_until = NULL WHERE id IN :ids"
).bindparams(bindparam("ids", expanding=True))
_REFUSED_NOW_SQL = text(
    "UPDATE agent_reachability_changes SET emit_gave_up_at = :now, emit_claimed_until = NULL WHERE id IN :ids"
).bindparams(bindparam("ids", expanding=True))


def _session_factory():
    from ..database import AsyncSessionLocal
    return AsyncSessionLocal


def _counts() -> Dict[str, int]:
    return dict.fromkeys(("evaluated", "first", "first_deferred", "changed", "announced", "baselined", "raced", "skipped",
                          "busy", "emitted", "emit_lost", "emit_gave_up"), 0)


async def _write_first(db: AsyncSession, firsts: List[Tuple[str, Decision]], now: datetime) -> int:
    if not firsts:
        return 0
    won = (await db.execute(_FIRST_STATED_SQL, {
        "now": now, "dids": [d for d, _x in firsts], "states": [x.state for _d, x in firsts],
        "sinces": [x.since for _d, x in firsts], "ledgers": [x.ledger_to for _d, x in firsts]})).scalars().all()
    won = set(won)
    mine = [(d, x) for d, x in firsts if d in won]
    if mine:
        await db.execute(_FIRST_LIST_SQL, {"now": now, "dids": [d for d, _x in mine],
                                           "states": [x.state for _d, x in mine], "sinces": [x.since for _d, x in mine]})
    return len(mine)


async def _apply(db: AsyncSession, did: str, stated: Stated, d: Decision, now: datetime, stats: Dict[str, int]) -> None:
    """One agent's change and ledger word, inside the caller's savepoint. Every write is a compare on the stated row as
    this decision read it: when another evaluator changed the row since, the decision is stale and writes nothing of
    itself (counted as raced), neither its change, nor a ledger word, nor a key on a change it does not carry."""
    change_id = None
    state, changed = stated.state, stated.changed_at
    if d.change is not None:
        frm, to, since = d.change
        if (await db.execute(_CHANGE_SQL, {"to": to, "since": since, "now": now, "did": did, "frm": frm,
                                           "was": stated.changed_at})).first() is None:
            stats["raced"] += 1           # another evaluator recorded this agent's change first
            return
        change_id = (await db.execute(_CHANGE_LIST_SQL, {"did": did, "frm": frm, "to": to, "since": since,
                                                         "now": now})).scalar_one()
        # the change point: the native card moves, so every peer's incremental pull re-fetches it (77-HB5)
        from . import reachability_card
        await reachability_card.on_reading_changed(db, did)
        stats["changed"] += 1
        state, changed = to, now          # the row as this apply has just left it
    if d.ledger == "baseline":
        if (await db.execute(_BASELINE_SQL, {"to": d.ledger_to, "did": did, "state": state,
                                             "changed": changed})).first() is None:
            stats["raced"] += 1
            return
        stats["baselined"] += 1
    elif d.ledger == "announce":
        if change_id is None:     # announced now that the hour allows it: the change still in effect, and only that one
            latest = (await db.execute(_LATEST_SQL, {"did": did})).first()
            if latest is None or latest.to_state != d.ledger_to:
                stats["raced"] += 1       # the list's latest change is not the word announced: a stale decision
                return
            change_id = int(latest.id)
        if (await db.execute(_LEDGER_SQL, {"to": d.ledger_to, "now": now, "did": did, "frm": d.ledger_from,
                                           "was": stated.ledger_at})).first() is None:
            stats["raced"] += 1
            return
        await db.execute(_ANNOUNCE_SQL, {"key": event_key(did, change_id), "frm": d.ledger_from, "now": now,
                                         "id": change_id})
        stats["announced"] += 1


async def emit_announced(*, session_factory, emitter=None, now: Optional[datetime] = None,
                         budget_s: float = EMIT_BUDGET_S, max_n: int = EMIT_MAX) -> Tuple[int, int, int]:
    """Hand the announced changes the emitter has not taken to it, within the budget: (taken, lost, given up).

    A change refused for a day is given up first, logged at ERROR with its agent and never sent again (the list says the
    ledger never took it). The rest are claimed by this pass (FOR UPDATE SKIP LOCKED, until EMIT_CLAIM_FOR), so a second
    pass at once sends none of them; the untried go first. A lost change (the store refused it, or did not answer) costs
    that change one send and never the changes after it; three losses in a row end the pass. Each is sent again next
    cycle under its stored key."""
    now = _utc(now) or datetime.now(timezone.utc)
    if emitter is None:
        from ..event_emitter import get_event_emitter
        emitter = get_event_emitter()
    async with session_factory() as db:
        gave = (await db.execute(_GIVE_UP_SQL, {"now": now, "floor": now - EMIT_RETRY_FOR})).fetchall()
        rows = (await db.execute(_CLAIM_SQL, {"now": now, "until": now + EMIT_CLAIM_FOR, "n": int(max_n)})).fetchall()
        await db.commit()
    for g in gave:
        logger.error("[REACH] change %s of %s given up: the store did not take it for a day (%d sends); the ledger "
                     "never heard it", g.id, g.agent_did, int(g.emit_attempts or 0))
    rows = sorted(rows, key=lambda r: (int(r.emit_attempts or 0), int(r.id)))
    taken, lost, refused, in_a_row, t0 = [], [], [], 0, time.monotonic()
    for r in rows:
        if time.monotonic() - t0 > budget_s or in_a_row >= EMIT_LOSSES_IN_A_ROW:
            break
        try:
            ok = await emit_change(emitter, r)
        except ValueError as e:   # a row no announcement writes (the ledger's words are checked): given up, never sent
            logger.error("[REACH] change %s of %s is not an announcement the ledger takes (%s); given up", r.id,
                         r.agent_did, e)
            refused.append(int(r.id))
            continue
        if ok:
            taken.append(int(r.id))
            in_a_row = 0
        else:
            lost.append(int(r.id))
            in_a_row += 1
    done = set(taken) | set(lost) | set(refused)
    rest = [int(r.id) for r in rows if int(r.id) not in done]
    if rows:
        async with session_factory() as db:
            if taken:
                await db.execute(_EMITTED_SQL, {"now": now, "ids": taken})
            if lost:
                await db.execute(_LOST_SQL, {"ids": lost})
            if refused:
                await db.execute(_REFUSED_NOW_SQL, {"now": now, "ids": refused})
            if rest:
                await db.execute(_RELEASE_SQL, {"ids": rest})
            await db.commit()
    return len(taken), len(lost), len(gave) + len(refused)


async def evaluate_cycle(*, now: Optional[datetime] = None, session_factory=None, emitter=None) -> Dict[str, int]:
    """One reading of every agent this registry holds (run by the probing worker after its probes): first readings,
    changes and the ledger's words in one transaction, then the announced changes handed to the emitter."""
    th = thresholds()
    now = _utc(now) or datetime.now(timezone.utc)
    mk = session_factory or _session_factory()
    stats = _counts()
    async with mk() as db:
        await db.execute(text("SET LOCAL lock_timeout = '2s'"))
        if not (await db.execute(_EVAL_LOCK_SQL)).scalar():
            stats["busy"] = 1
            logger.info("[REACH] another evaluator holds the evaluation lock: this one reads and sends nothing this cycle")
            await db.rollback()
            return stats
        firsts = []
        for r in (await db.execute(_EVAL_SQL)).fetchall():
            stats["evaluated"] += 1
            st = Stamps(called=r[1], reached=r[2], probe=r[3], probed=r[4])
            stated = (Stated(state=r[5], since=_utc(r[6]), changed_at=r[7], ledger_state=r[8], ledger_at=r[9])
                      if r[5] is not None else None)
            d = decide(st, stated, now, th)
            if d.first:
                firsts.append((r[0], d))
                continue
            if d.change is None and d.ledger is None:
                continue
            try:
                async with db.begin_nested():
                    await _apply(db, r[0], stated, d, now, stats)
            except Exception as e:  # noqa: BLE001  one agent's write never costs the others theirs; read again next cycle
                stats["skipped"] += 1
                logger.warning("[REACH] %s: the reading's change was not recorded this cycle (%s: %s)", r[0],
                               type(e).__name__, e)
        if firsts:
            # written last, in a savepoint of their own: a failure here never costs the cycle its changes, and the first
            # readings are taken again next cycle
            try:
                async with db.begin_nested():
                    stats["first"] = await _write_first(db, firsts, now)
            except Exception as e:  # noqa: BLE001
                stats["first_deferred"] = len(firsts)
                logger.warning("[REACH] %d first readings were not written this cycle (%s: %s); taken again next cycle",
                               len(firsts), type(e).__name__, e)
        await db.commit()
    stats["emitted"], stats["emit_lost"], stats["emit_gave_up"] = await emit_announced(
        session_factory=mk, emitter=emitter, now=now)
    if stats["changed"] or stats["announced"] or stats["first"]:
        logger.info("[REACH] %d agents read: %d first readings, %d changes, %d announced, %d emitted",
                    stats["evaluated"], stats["first"], stats["changed"], stats["announced"], stats["emitted"])
    return stats


__all__ = ["READING_STATES", "LEDGER_STATES", "CHANGE_EVENT_TYPE", "Thresholds", "thresholds", "Stamps", "Stated",
           "Decision", "reading", "reachable_since", "decide", "event_key", "event_data", "emit_change", "card_states",
           "reading_and_changes", "changes_page", "evaluate_cycle", "emit_announced"]
