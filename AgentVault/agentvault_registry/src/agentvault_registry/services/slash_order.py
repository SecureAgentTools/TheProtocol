"""V0658 (k): ONE slash order for every slash, read from the TEG, with a cascade to the owner's other agents.

Every slash this registry makes drains the same configured order, through `drain` below:
  * a local ruling (services/enforcement_engine, under ENFORCEMENT_SLASH_MODE shadow or enforce);
  * a peer's slash request taken automatically (routers/federation_disputes.receive_slash_request);
  * an administrator's approval of a peer's request (routers/federation_disputes.approve_settlement).
Before V0658 a peer's request took only the defendant's cached liquid balance, whatever the order said.

The order is the enforcement policy's `slash_waterfall` (the factory default: bond, then locks, then liquid, each
capped at a share of the requested amount, `max_percent`). What each step can take is read from the TEG
(GET /admin/agent-locked-balance answers the liquid and the locked balance), never from the registry's cached balances:
  bond     the reputation bond the registry holds in escrow, from its row. The treasury already holds the units, so a
           forfeit moves nothing on the ledger: it records how much the treasury keeps (reputation_bond.forfeit).
  stake    the TEG's locked units, released by force_unstake_for_slash. The slashed units go to the treasury
           (D6-460: before V0658 only the 10% lock-break penalty did, and the slash itself was a cached number);
           the penalty comes on top of the slash, so releasing L units gives the slash at most L minus its 10%.
  liquid   the TEG's liquid units, to the treasury (/admin/treasury/receive).
  cascade  what the agent cannot cover moves on to the same developer's other agents on this registry, each through
           the same steps in the order's sequence, never past the slash amount (`max_percent` caps the whole cascade).
           Off unless the order lists it (the factory default does not), and always the last step. Those agents are
           asked in a stated order: the most held first (the registry's cached liquid, locked and bonded units; what
           each can give is then read from the TEG), then the oldest, at most CASCADE_MAX_AGENTS of them. A service
           account is never part of a cascade: the developer's `agents_unlisted_by_default`, the service-account mark
           of migration 0176, which only an administrator sets (PUT /admin/developers/{id}/admin-flags). Neither is an
           administrator's account (`is_admin` or an admin_* flag: its agents are the frame's own), a federation shadow
           or a deleted account; a deleted agent (status revoked) and a system DID are never asked.

Every move keeps delta at 0: the units go agent -> treasury on the existing rails (the TEG's unlock and its treasury
receive, fee-free), each under its own Idempotency-Key, so a repeat moves nothing twice; a lost answer is asked once more
under the same key (D6-441), and a move the TEG did not confirm is never counted. Each move is recorded once on the
ledger as SlashMoved, an audit record (skip_in_projection: the TEG's own LedgerBalanceChanged counts the units). A
slash amount is a whole number of units on an enforcement action's and an administrator's path, so every step takes
whole units. A dispute's claim another registry asks for is taken with its parts of a unit where that registry reads them
(V0692 92-CN, `takes_parts`): the liquid step, the cascade's too, then takes parts; the bond and the locked units stay whole. What no step could
cover is the shortfall, which the caller records.

V0692 92-CN: what a step asked for and got no answer on may have moved, so it counts against what the slash still takes
and is not taken again from the next source. The slash's next decision asks for the same move again, under its key.
"""
from __future__ import annotations

import asyncio
import contextvars
import copy
import hashlib
import logging
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_FLOOR
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import httpx
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..crud.crud_enforcement import DEFAULT_POLICY_JSON
from ..es_ssl_helper import get_httpx_verify
from ..event_emitter import get_event_emitter
from ..identifiers import is_kept_account, not_a_kept_account
from ..models import Agent, Developer
from ..teg_client import get_teg_client
from . import ruling_amount, slash_steps

logger = logging.getLogger(__name__)

OWN_SOURCES = ("bond", "stake", "liquid")
CASCADE = "cascade"
CASCADE_MAX_AGENTS = 25
ASK_AGAIN_WITHIN = timedelta(hours=23)     # the ledger keeps a key for a day (V0692 92-CN)
SYSTEM_DID_PREFIX = "did:theprotocol:teg_system_"
ADMIN_FLAGS = ("admin_treasury", "admin_support", "admin_enforcement", "admin_federation", "admin_platform")
SOURCE_WORDS = {"bond": "bond", "stake": "locks", "liquid": "liquid", CASCADE: "the owner's other agents"}
_KEY_MAX = 200   # the TEG keeps an Idempotency-Key in 255 characters; the ledger's event key adds a prefix

try:
    from prometheus_client import Counter as _Counter
    ENFORCEMENT_SLASH_WATERFALL = _Counter(
        "registry_enforcement_slash_waterfall_total",
        "Slash waterfall steps that absorbed value (shadow = would have; enforce = did)",
        ["mode", "source"],
    )
    ENFORCEMENT_SLASH_WATERFALL_DEFAULTED = _Counter(
        "registry_enforcement_slash_waterfall_defaulted_total",
        "Slashes that drained in the factory-default order because the resolved policy carried no waterfall",
        ["reason"],
    )
except Exception:  # noqa: BLE001 — metrics never break enforcement
    ENFORCEMENT_SLASH_WATERFALL = None
    ENFORCEMENT_SLASH_WATERFALL_DEFAULTED = None


# ── the order ────────────────────────────────────────────────────────────────────────────────────────────────────────

def order_for(policy: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The ORDER a slash drains from: the frame's resolved `slash_waterfall`, else THE factory default.

    §BATCH0911 (2026-09-11) — this was a second inline literal of the default, named at §FRAMEPOLICY
    and left because it sits on a money path. Measured before removing it: the literal equalled
    `DEFAULT_POLICY_JSON["slash_waterfall"]` byte for byte, and it was still REACHABLE — admission
    skips a stored `null` (`validate_policy_json` checks only a present value), `frame_policy.resolve`
    lets that null replace the default, and in exactly that state `explain()` reports the frame as
    running the default. The readout and the engine agreed only because two copies were equal.

    The fallback stays: a row written around the validator must not silently switch off the money
    half of enforcement. But it is now the same object the readout reports, and it says when it fires.
    Falsy-only, exactly the `or` it replaces, so every state behaves as it did.
    (V0658 (k): moved here from enforcement_engine, which every slash now drains through.)
    """
    wf = policy.get("slash_waterfall") if isinstance(policy, dict) else None
    if wf:
        return copy.deepcopy(wf)
    reason = "null" if wf is None else ("empty" if isinstance(wf, list) else type(wf).__name__)
    logger.warning(
        "[SlashOrder] the resolved policy carries no slash_waterfall (%s): draining in the "
        "factory-default order, the order the policy readout reports for this frame", reason)
    if ENFORCEMENT_SLASH_WATERFALL_DEFAULTED is not None:
        try:
            ENFORCEMENT_SLASH_WATERFALL_DEFAULTED.labels(reason=reason).inc()
        except Exception:  # noqa: BLE001 — metrics never break enforcement
            pass
    return copy.deepcopy(DEFAULT_POLICY_JSON["slash_waterfall"])


async def load_order(db) -> List[Dict[str, Any]]:
    """The order this registry runs, from its resolved policy; the factory default when the policy cannot be read
    (said and counted by order_for), so an unreadable row never switches the money half of enforcement off."""
    from . import reputation_bond as rb
    try:
        policy = await rb.policy_json(db)
    except Exception as e:  # noqa: BLE001
        logger.error("[SlashOrder] the enforcement policy could not be read (%s): the factory-default order", e)
        policy = {}
    return order_for(policy)


def enabled(step: Any) -> bool:
    """A step drains unless it says `"enabled": false` (a frame can keep a step configured and switched off)."""
    return isinstance(step, dict) and step.get("enabled", True) is not False


def units(value: Any) -> Decimal:
    """Whole units, never below zero (a slash amount is a whole number of units on every path)."""
    try:
        d = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal(0)
    if not d.is_finite() or d <= 0:
        return Decimal(0)
    return d.to_integral_value(rounding=ROUND_FLOOR)


def parts(value: Any) -> Decimal:
    """`value` at the ledger's scale, in plain digits, never below zero: a claim with a part of a unit."""
    return Decimal(ruling_amount.words(value))


def cap(requested: Decimal, step: Dict[str, Any], unit: Callable[[Any], Decimal] = units) -> Decimal:
    """What a step may take: its `max_percent` of the requested amount, in whole units (`unit`: parts for the liquid
    step of a claim with a part)."""
    try:
        pct = Decimal(str(step.get("max_percent", 100)))
    except (InvalidOperation, TypeError, ValueError):
        pct = Decimal(100)
    pct = min(max(pct, Decimal(0)), Decimal(100))
    return unit(requested * pct / Decimal(100))


def lock_break(take: Decimal, locked: Decimal) -> Tuple[Decimal, Decimal, Decimal]:
    """(released, penalty, net) to give `take` to a slash from `locked` units: force_unstake_for_slash's arithmetic in
    whole units. The penalty (10% of what is released) comes on top of the slash, so `net` covers `take` whenever
    lock_capacity(locked) does."""
    from .force_unstake import FORCE_UNSTAKE_PENALTY_RATE as rate
    released = min(units(Decimal(str(take)) / (1 - rate)), units(locked))
    penalty = units(released * rate)
    return released, penalty, released - penalty


def lock_capacity(locked: Decimal) -> Decimal:
    """The most `locked` units can give a slash: all of them released, less the penalty on them."""
    whole = units(locked)
    return lock_break(whole, whole)[2] if whole > 0 else Decimal(0)


def move_key(ref: str, *parts: str) -> str:
    """One Idempotency-Key per move, deterministic, so a repeat of the slash moves nothing twice. A key that would not
    fit keeps its start and a digest of the whole."""
    key = "-".join([ref, *[p for p in parts if p]])
    if len(key) <= _KEY_MAX:
        return key
    return f"{ref[:60]}-h{hashlib.sha256(key.encode()).hexdigest()[:48]}"


# ── the TEG ──────────────────────────────────────────────────────────────────────────────────────────────────────────

async def read_balances(did: str) -> Tuple[Decimal, Decimal]:
    """(liquid, locked) as the TEG holds them. Raises when the TEG cannot be read: the step then takes nothing."""
    return await get_teg_client().get_balances_admin(did)


@dataclass
class Receive:
    ok: bool
    unknown: bool = False
    error: str = ""
    tx_id: str = ""
    new_source_balance: Optional[Decimal] = None


def _never_sent(e: BaseException) -> bool:
    from .payout_outcome import never_sent
    return never_sent(e)


async def move_to_treasury(source_did: str, amount: Decimal, *, key: str, reason: str, reference_id: str,
                           escalation_id: Optional[str] = None, slash_ref: Optional[str] = None) -> Receive:
    """`amount` from `source_did` to the treasury through the TEG's /admin/treasury/receive (fee-free, delta 0), under
    `key`. §DOCSFIX D6-441: an answer other than a confirmation does not say the move failed once the request reached
    the TEG (a timeout after the request went out, a 5xx, the key still held by the first request, a 400 "Treasury
    receive failed" for an error after its transfer committed). The TEG is asked once more under the same key: its
    record answers a move it already made (it never debits twice), refuses again what it refused, and makes a move that
    never ran. A move still unconfirmed after that is not counted, and a lost answer says its outcome is not known. A
    request that never reached the TEG (no connection) is not asked again.
    V0683 83-FE: out of an account a funds hold covers, the move names the escalation a person gave for this slash
    (`escalation_id`, from funds_hold.slash_gate) and the slash (`slash_ref`); the TEG lets it through only for that
    slash and within the escalation's maximum, and refuses it otherwise (423, nothing moved)."""
    from .ledger_unavailable import ledger_refusal
    url = f"{settings.TEG_API_BASE_URL.rstrip('/')}/api/v1/admin/treasury/receive"
    body = {"source_agent_id": source_did, "amount": format(amount, "f"), "reason": reason, "reference_id": reference_id}
    if escalation_id:
        body["funds_hold_escalation_id"] = escalation_id
        body["funds_hold_slash_ref"] = slash_ref
    headers = {"Authorization": f"Bearer {settings.TEG_ADMIN_API_KEY}", "Content-Type": "application/json",
               "Idempotency-Key": key}
    error, unknown = "", False
    for ask in (1, 2):
        reached = True
        try:
            async with httpx.AsyncClient(timeout=15.0, verify=get_httpx_verify()) as client:
                resp = await client.post(url, json=body, headers=headers)
        except Exception as e:  # noqa: BLE001
            reached = not _never_sent(e)
            if reached or ask == 1:
                error = type(e).__name__
            if reached:
                unknown = True
            # a second ask that never reached the TEG learns nothing: a first answer that was lost stays unknown
            logger.error("[SlashOrder] treasury receive of %s from %s (ask %s): %s", amount, source_did, ask, e)
        else:
            if resp.status_code in (200, 201):
                data: Dict[str, Any] = {}
                try:
                    data = resp.json() or {}
                except Exception:  # noqa: BLE001 — the TEG moved the units; the cached balance can wait
                    pass
                nsb = None
                try:
                    if data.get("new_source_balance") is not None:
                        nsb = Decimal(str(data.get("new_source_balance")))
                except (InvalidOperation, TypeError, ValueError):
                    nsb = None
                return Receive(ok=True, tx_id=str(data.get("transaction_id") or ""), new_source_balance=nsb)
            error = f"HTTP {resp.status_code}"
            if resp.status_code == 423:
                # V0682 82-FH: the account's funds are held and no escalation covers this move; nothing moved
                logger.warning("[SlashOrder] treasury receive of %s from %s refused: the account's funds are held",
                               amount, source_did)
                return Receive(ok=False, unknown=False,
                               error="HTTP 423 (the account's funds are held and no escalation of the hold for this "
                                     "slash covers the move; nothing moved)")
            if ledger_refusal(resp) is not None:
                error += " (the ledger cannot record it right now; nothing moved)"
                unknown = False
            else:
                unknown = resp.status_code >= 500 or resp.status_code == 409
            logger.error("[SlashOrder] treasury receive of %s from %s refused (ask %s): %s %s", amount, source_did,
                         ask, resp.status_code, str(getattr(resp, "text", ""))[:200])
        if not reached:
            break
    if unknown:
        error = f"{error}; outcome not known, it may have moved the units"
    return Receive(ok=False, unknown=unknown, error=error)


# ── the cascade ──────────────────────────────────────────────────────────────────────────────────────────────────────

def cascade_refusal(developer: Any) -> Optional[str]:
    """Why a developer's other agents are not part of a cascade, or None when they are."""
    if developer is None:
        return "its developer is not on this registry"
    if getattr(developer, "agents_unlisted_by_default", False):
        return "a service account (developers.agents_unlisted_by_default)"
    if getattr(developer, "is_admin", False) or any(getattr(developer, f, False) for f in ADMIN_FLAGS):
        return "an administrator's account (its agents are the frame's own)"
    if getattr(developer, "is_federation_shadow", False):
        return "a federation shadow (a foreign developer's mirror)"
    if getattr(developer, "deleted_at", None) is not None:
        return "a deleted account"
    return None


def _held(agent: Any) -> Decimal:
    """The registry's cached holding of an agent, used only to ORDER the cascade (what it can give is read from the TEG)."""
    total = Decimal(0)
    for attr in ("liquid_balance", "staked_balance", "reputation_bond_amount"):
        try:
            total += Decimal(str(getattr(agent, attr, 0) or 0))
        except (InvalidOperation, TypeError, ValueError):
            pass
    return total


_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _created(agent: Any) -> datetime:
    c = getattr(agent, "created_at", None)
    if not isinstance(c, datetime):
        return _EPOCH
    return c if c.tzinfo else c.replace(tzinfo=timezone.utc)


def cascade_statement(agent: Any):
    """The defendant's developer's other agents on this registry, in the cascade's order (the most held first, then
    the oldest), not deleted and no system DID, at most CASCADE_MAX_AGENTS."""
    held = (func.coalesce(Agent.liquid_balance, 0) + func.coalesce(Agent.staked_balance, 0)
            + func.coalesce(Agent.reputation_bond_amount, 0))
    return (select(Agent)
            .where(Agent.creator_developer_id == agent.creator_developer_id,
                   Agent.did != agent.did,
                   Agent.status != "revoked",
                   Agent.did.notlike(SYSTEM_DID_PREFIX + "%"),
                   not_a_kept_account(Agent.did))               # V0688 88-LN: an organization's or a listing's treasury is no one's agent
            .order_by(held.desc(), Agent.created_at.asc(), Agent.id.asc())
            .limit(CASCADE_MAX_AGENTS))


async def cascade_agents(db, agent: Any) -> Tuple[Optional[str], List[Any]]:
    """(why there is no cascade, or None; the agents it asks, in order)."""
    res = await db.execute(select(Developer).where(Developer.id == agent.creator_developer_id))
    refusal = cascade_refusal(res.scalar_one_or_none())
    if refusal:
        return refusal, []
    rows = list((await db.execute(cascade_statement(agent))).scalars().all())
    # the statement's rule, applied again where it is read: the order is part of the rule, whatever answered the query
    rows = [a for a in rows
            if a.did != agent.did and (getattr(a, "status", None) or "active") != "revoked"
            and not str(a.did).startswith(SYSTEM_DID_PREFIX) and not is_kept_account(a.did)
            and getattr(a, "creator_developer_id", None) == agent.creator_developer_id]
    rows.sort(key=lambda a: (-_held(a), _created(a), getattr(a, "id", 0) or 0))
    return None, rows[:CASCADE_MAX_AGENTS]


# ── the drain ────────────────────────────────────────────────────────────────────────────────────────────────────────

@dataclass
class Move:
    """One step's part in a slash: what it was asked, what it moved (units the slash counts), and why not."""
    agent_did: str
    source: str
    asked: Decimal
    key: str
    cascade: bool = False
    sent: Decimal = Decimal(0)        # what the step asked the TEG to move (its capacity read from the TEG)
    moved: Decimal = Decimal(0)
    penalty: Decimal = Decimal(0)     # stake: the lock-break penalty that went to the treasury on top of the slash
    tx_id: str = ""
    note: str = ""
    failed: bool = False              # a move the TEG did not confirm (refused, or its answer was lost)
    unknown: bool = False             # its answer was lost: it may have moved the units
    made_before: bool = False         # V0683 83-FF: an earlier decision of this slash made it (services/slash_steps)

    @property
    def held(self) -> Decimal:
        """What the step holds of the slash: what it moved, or, where its answer was lost, what it asked the ledger to
        move (V0692 92-CN): that may have moved, so no other step takes it again."""
        return (self.sent or self.asked) if self.unknown and self.moved <= 0 else self.moved

    def plan_entry(self) -> Dict[str, Any]:
        entry: Dict[str, Any] = {"source": CASCADE if self.cascade else self.source,
                                 "requested": str(self.asked), "absorbed": str(self.moved)}
        if self.cascade:
            entry["agent_did"] = self.agent_did
            entry["via"] = self.source
        if self.penalty:
            entry["penalty"] = str(self.penalty)
        if self.note:
            entry["note"] = self.note
        return entry


@dataclass
class Drained:
    requested: Decimal
    mode: str
    order: List[Dict[str, Any]]
    moves: List[Move] = field(default_factory=list)
    cascade_on: bool = False
    cascade_refused: Optional[str] = None
    cascade_asked: int = 0
    # V0683 83-FE: the funds hold that made the whole slash wait (funds_hold.SlashGate): nothing was taken, from anyone
    waited: Any = None
    # V0683 83-FF: why the decision stopped before its next step (its lock ended, one_decision): what it made stays
    # made, nothing more was taken, and a person decides the slash again
    stopped: Optional[str] = None

    @property
    def moved(self) -> Decimal:
        return sum((m.moved for m in self.moves), Decimal(0))

    @property
    def shortfall(self) -> Decimal:
        return max(self.requested - self.moved, Decimal(0))

    @property
    def failed(self) -> List[Move]:
        return [m for m in self.moves if m.failed]

    @property
    def teg_error(self) -> str:
        return "; ".join(m.note for m in self.failed if m.note)

    @property
    def unconfirmed(self) -> Decimal:
        """The units the TEG was asked to move and did not confirm."""
        return sum((m.sent - m.moved for m in self.failed), Decimal(0))

    def plan(self) -> List[Dict[str, Any]]:
        return [m.plan_entry() for m in self.moves]

    def sources(self) -> str:
        """The steps this slash drained, in words, for the record."""
        names = [SOURCE_WORDS.get(s.get("source"), str(s.get("source"))) for s in self.order
                 if enabled(s) and (s.get("source") in OWN_SOURCES or (s.get("source") == CASCADE))]
        return ", ".join(names) or "no step"


@dataclass
class _Ctx:
    db: Any
    ref: str
    reason: str
    reference_id: str
    why: str
    actor: str
    mode: str
    slash_of: str
    liquid_key: Optional[str]
    enforcement_action_id: Any
    emitter: Any
    # V0683 83-FE: what each escalation of a funds hold still lets this slash take (by escalation id: agents spending
    # one purse share it)
    allowances: Dict[str, Decimal] = field(default_factory=dict)
    stopped: Optional[str] = None     # V0683 83-FF
    takes_parts: bool = False         # V0692 92-CN: the liquid step takes a part of a unit

    def unit(self, source: str) -> Callable[[Any], Decimal]:
        """What a step of `source` counts in."""
        return parts if self.takes_parts and source == "liquid" else units

    def key(self, did: str, source: str, cascade: bool) -> str:
        if cascade:
            return move_key(self.ref, "cascade", did, source)
        if source == "liquid" and self.liquid_key:
            return self.liquid_key
        return move_key(self.ref, source)


class DecisionRunning(Exception):
    """V0683 83-FE: another decision on the same slash runs now (one_decision)."""


class DecisionStopped(Exception):
    """V0683 83-FF: the decision's lock ended before the decision did (one_decision): it stopped before its next step
    that forfeits or moves units. Not a ForceUnstakeError: no caller reads it as a refusal of the release."""


STOPPED_WORDS = ("This slash's decision stopped before its next step: the lock that keeps a second decision out ended "
                 "before the decision did. What it made stays made and nothing more was taken. Decide the slash again: a "
                 "decision makes only the steps not yet made.")


@dataclass
class _Held:
    key: str
    pid: Optional[int]
    lost: bool = False


# V0683 83-FF: the decision this task runs (set by one_decision), asked by decision_holds
_HELD: contextvars.ContextVar[Optional[_Held]] = contextvars.ContextVar("slash_decision_held", default=None)

_LOCK_HELD_SQL = ("SELECT count(*) FROM pg_locks l WHERE l.locktype = 'advisory' AND l.granted AND l.objsubid = 1 "
                  "AND l.pid = :p AND ((l.classid::bigint << 32) | l.objid::bigint) = hashtextextended(:k, 0)")


async def decision_holds(db) -> bool:
    """V0683 83-FF: whether the decision this task runs still holds its lock (one_decision), asked right before each
    step that forfeits or moves units: a decision whose lock ended stops there, and a person decides the slash again
    (its steps made stay made: services/slash_steps). True outside a decision (the paths no decision lock covers) and
    on a test's stand-in session. False once the lock's connection ended, or when the database cannot say."""
    held = _HELD.get()
    if held is None or not isinstance(db, AsyncSession):
        return True
    if held.lost or held.pid is None:
        return False
    try:
        async with db.begin_nested():
            n = (await db.execute(text(_LOCK_HELD_SQL), {"p": held.pid, "k": f"slash-decision:{held.key}"})).scalar()
    except Exception as e:  # noqa: BLE001
        logger.error("[SlashOrder] whether decision %s still holds its lock could not be read (%s): it stops",
                     held.key, type(e).__name__)
        return False
    if not n:
        held.lost = True
        logger.error("[SlashOrder] the lock on decision %s ended before the decision did: it stops before its next "
                     "step", held.key)
        return False
    return True


async def _still_decides(ctx: "_Ctx") -> bool:
    """Before a step that forfeits or moves units (enforce only): False, with ctx.stopped set, when the decision stopped."""
    if ctx.stopped:
        return False
    if ctx.mode != "enforce" or await decision_holds(ctx.db):
        return True
    ctx.stopped = STOPPED_WORDS
    return False


# V0683 83-FE: how often the decision lock's connection says something while its decision runs. A transaction left idle
# is ended by the database (postgresql.conf idle_in_transaction_session_timeout, 60 s where it is set) and by this
# registry's own janitor (background_tasks/idle_txn_reaper, 120 s by default), and the lock ends with it; one statement
# every 20 s keeps the lock's transaction from ever looking idle for that long.
DECISION_LOCK_BEAT = 20.0


async def _keep_decision_lock(side: AsyncSession, key: str, stop: asyncio.Event, held: Optional[_Held] = None) -> None:
    """Keeps the decision lock's transaction from looking idle until `stop` is set; says so if it ended anyway (and, V0683
    83-FF, marks the decision's handle: its next step stops)."""
    while True:
        try:
            await asyncio.wait_for(stop.wait(), timeout=DECISION_LOCK_BEAT)
            return
        except asyncio.TimeoutError:
            pass
        try:
            await side.execute(text("SELECT 1"))
        except Exception as e:  # noqa: BLE001
            if held is not None:
                held.lost = True
            logger.error("[SlashOrder] the lock on decision %s ended before the decision did (%s): a second decision "
                         "on it is no longer kept out while this one runs; this one stops before its next step", key,
                         type(e).__name__)
            return


@asynccontextmanager
async def one_decision(db, key: str):
    """V0683 83-FE: one decision on a slash at a time (its approval, its rejection, its timeout). A drain commits
    between its steps (the bond's forfeit, the release of the locks), which ends the row lock its caller took, so a
    second decision made meanwhile would find the slash still pending and decide it again. This holds a lock named for
    the slash on a connection of its own for the whole decision (released at its end, or when that connection ends); a
    decision that finds it taken raises DecisionRunning at once, and never waits for it (so it cannot wait on a lock
    whose holder waits on it). The lock's transaction says something every DECISION_LOCK_BEAT seconds, so neither the
    database's idle-in-transaction timeout nor the registry's idle-transaction janitor ends it while the decision runs;
    and the end of the lock never turns the decision's own answer into an error (a lock whose connection ended is
    logged). V0683 83-FF: a decision whose lock ended stops before its next step that forfeits or moves units
    (decision_holds, DecisionStopped): with the lock gone, a second decision could run the same steps."""
    if not isinstance(db, AsyncSession):     # a test's stand-in session: no database to hold a lock in
        yield
        return
    side = AsyncSession(bind=db.bind)
    token = None
    try:
        row = (await side.execute(text("SELECT pg_try_advisory_xact_lock(hashtextextended(:k, 0)), pg_backend_pid()"),
                                  {"k": f"slash-decision:{key}"})).first()
        if row is None or not row[0]:
            raise DecisionRunning(key)
        held = _Held(key=key, pid=row[1])
        token = _HELD.set(held)
        stop = asyncio.Event()
        beat = asyncio.create_task(_keep_decision_lock(side, key, stop, held))
        try:
            yield
        finally:
            stop.set()
            await asyncio.gather(beat, return_exceptions=True)
    finally:
        if token is not None:
            try:
                _HELD.reset(token)
            except ValueError:      # ended in another context than it began in
                _HELD.set(None)
        try:
            await side.close()      # ends the lock's transaction (it wrote nothing), and the lock with it
        except Exception as e:  # noqa: BLE001
            logger.error("[SlashOrder] the lock on decision %s could not be ended cleanly (%s): it ends with its "
                         "connection", key, type(e).__name__)


async def drain(db, agent: Any, amount: Any, *, ref: str, reason: str, reference_id: str, actor: str,
                why: str = "", mode: str = "enforce", liquid_key: Optional[str] = None,
                enforcement_action_id: Any = None, emitter: Any = None, takes_parts: bool = False) -> Drained:
    """Drain `amount` from `agent` in this registry's slash order (see the module's text). mode "enforce" moves the
    units; "shadow" reads the same capacities and moves nothing. Never raises for a step: a step that cannot be read or
    is refused takes nothing and says why, and the next step drains.
    V0683 83-FE: a funds hold first (services/funds_hold.slash_gate, under `ref`): while a hold placed in enforce covers
    the slashed agent and no escalation of it for this slash allows anything, the slash takes nothing at all (no bond,
    no locks, no units, no cascade) and `waited` says why; a person escalates the hold for this slash, or the slash runs
    again once the hold ends. With an escalation, the agent's whole take (bond, locks with their penalty, units) stays
    within what it allows. A held agent of the cascade without an escalation for this slash is passed over.
    V0692 92-CN, `takes_parts`: a dispute's claimant reads a part of a unit, so the claim is taken as claimed and the
    liquid step takes what is there, parts included."""
    from . import funds_hold
    order = await load_order(db)
    requested = parts(amount) if takes_parts else units(amount)
    out = Drained(requested=requested, mode=mode, order=order)
    gate = await funds_hold.slash_gate(db, agent.did, ref, "slash")
    if gate is not None and gate.waits:
        out.waited = gate
        logger.warning("[SlashOrder] %s (%s): %s waits for its funds hold, nothing taken: %s", ref, mode, agent.did,
                       gate.message)
        return out
    own = [s for s in order if enabled(s) and s.get("source") in OWN_SOURCES]
    cascade = next((s for s in order if enabled(s) and s.get("source") == CASCADE), None)
    out.cascade_on = cascade is not None
    ctx = _Ctx(db=db, ref=ref, reason=reason, reference_id=reference_id, why=why or reason, actor=actor, mode=mode,
               slash_of=agent.did, liquid_key=liquid_key, enforcement_action_id=enforcement_action_id,
               emitter=emitter if emitter is not None else get_event_emitter(), takes_parts=takes_parts)
    left = await _drain_agent(ctx, agent, own, requested, requested, out, cascade=False, gate=gate)
    if ctx.stopped:
        out.stopped = ctx.stopped
        logger.error("[SlashOrder] %s: %s stopped before its next step (%s made): %s", ref, agent.did, out.moved,
                     ctx.stopped)
        return out
    if cascade is not None and left > 0:
        budget = min(left, cap(requested, cascade, ctx.unit("liquid")))
        try:
            out.cascade_refused, others = await cascade_agents(db, agent)
        except Exception as e:  # noqa: BLE001
            out.cascade_refused, others = f"the owner's other agents could not be read: {type(e).__name__}", []
            logger.error("[SlashOrder] %s: the cascade's agents could not be read: %s", ref, e)
        for other in others:
            if budget <= 0 or ctx.stopped:
                break
            out.cascade_asked += 1
            held = await funds_hold.slash_gate(db, other.did, ref, "slash_cascade")
            if held is not None and held.waits:
                out.moves.append(Move(agent_did=other.did, source=CASCADE, asked=budget,
                                      key=ctx.key(other.did, CASCADE, True), cascade=True,
                                      note=f"passed over: {held.message}"[:500]))
                continue
            budget = await _drain_agent(ctx, other, own, requested, budget, out, cascade=True, gate=held)
        out.stopped = ctx.stopped
    logger.log(logging.INFO if mode == "enforce" else logging.WARNING,
               "[SlashOrder] %s (%s) %s: %s of %s from %s, shortfall %s, plan=%s", ref, mode,
               "TOOK" if mode == "enforce" else "WOULD TAKE", out.moved, requested, agent.did, out.shortfall, out.plan())
    return out


def _allowed(ctx: _Ctx, gate: Any) -> Optional[Decimal]:
    """What the funds hold still lets this slash take from an agent: None when no escalation bounds it."""
    if gate is None or not getattr(gate, "escalation_id", None) or gate.allowance is None:
        return None
    return ctx.allowances.setdefault(gate.escalation_id, Decimal(str(gate.allowance)))


async def _drain_agent(ctx: _Ctx, agent: Any, steps: Sequence[Dict[str, Any]], requested: Decimal, budget: Decimal,
                       out: Drained, *, cascade: bool, gate: Any = None) -> Decimal:
    """Drain one agent through `steps`; returns the budget left. `gate`: funds_hold.slash_gate's answer for the agent
    (with an escalation, its take stays within what the escalation allows).
    V0683 83-FF: a step this slash made before (services/slash_steps, under the step's key) is counted as it was made
    and made no second time; a release of the locks whose moves to the treasury were not all confirmed asks the TEG
    again for those only. Before each step that forfeits or moves units the decision is asked whether it still holds
    its lock (decision_holds): one that does not stops there (ctx.stopped)."""
    balances: Optional[Tuple[Decimal, Decimal]] = None
    for step in steps:
        if budget <= 0 or ctx.stopped:
            break
        source = step.get("source")
        key = ctx.key(agent.did, source, cascade)
        allow = _allowed(ctx, gate)
        unit = ctx.unit(source)
        if ctx.mode == "enforce":
            made = await slash_steps.read(ctx.db, key, slash_ref=ctx.ref, agent_did=agent.did, source=source)
            if made is slash_steps.UNREADABLE or made is slash_steps.FOREIGN:
                out.moves.append(Move(agent_did=agent.did, source=source,
                                      asked=unit(min(budget, cap(requested, step, unit))),
                                      key=key, cascade=cascade,
                                      note=("this step's record could not be read: it takes nothing"
                                            if made is slash_steps.UNREADABLE else
                                            "this step's key names another slash's step: it takes nothing")))
                continue
            if made is not None:
                move = await _made_before(ctx, agent, made, source, key, cascade, gate)
                if move is None:
                    break           # the decision stopped
                out.moves.append(move)
                _spend(ctx, gate, allow, move)
                budget -= move.held
                balances = None     # read again for the next step
                if move.moved > 0 and not move.made_before:
                    await _count_and_record(ctx, move, cascade)
                continue
        take = unit(min(budget, cap(requested, step, unit)))
        if allow is not None:
            take = min(take, unit(allow))
        if take <= 0:
            continue
        move = Move(agent_did=agent.did, source=source, asked=take, key=key, cascade=cascade)
        if source == "bond":
            if not await _still_decides(ctx):
                break
            out.moves.append(move)
            await _take_bond(ctx, agent, move)
        else:
            if balances is None:
                try:
                    balances = await read_balances(agent.did)
                except Exception as e:  # noqa: BLE001
                    out.moves.append(move)
                    move.note = f"the TEG's balance could not be read ({type(e).__name__})"
                    logger.error("[SlashOrder] %s: %s's balance could not be read: %s", ctx.ref, agent.did, e)
                    continue
            if not await _still_decides(ctx):
                break
            out.moves.append(move)
            if source == "stake":
                balances = await _take_stake(ctx, agent, move, balances, gate=gate, allow=allow)
            else:
                await _take_liquid(ctx, agent, move, balances, gate=gate)
                if balances is not None:
                    balances = (balances[0] - move.held, balances[1])
        _spend(ctx, gate, allow, move)
        budget -= move.held
        if move.moved > 0 and not move.made_before:
            await _count_and_record(ctx, move, cascade)
    return budget


def _spend(ctx: _Ctx, gate: Any, allow: Optional[Decimal], move: Move) -> None:
    """What a step leaves of the funds hold's escalation for this slash: the escalation counts every unit that left the
    held account for it, the penalty included. A step made before by an earlier decision of the slash spends nothing
    more, unless it is the bond: the TEG counts the moves it made (the escalation's room read at the gate already lacks
    them) and never the bond's forfeit, which is this registry's own record."""
    if allow is None:
        return
    if move.made_before and move.source != "bond":
        return
    ctx.allowances[gate.escalation_id] = max(allow - move.held - move.penalty, Decimal(0))


async def _count_and_record(ctx: _Ctx, move: Move, cascade: bool) -> None:
    if ENFORCEMENT_SLASH_WATERFALL is not None:
        try:
            ENFORCEMENT_SLASH_WATERFALL.labels(mode=ctx.mode, source=CASCADE if cascade else str(move.source)).inc()
        except Exception:  # noqa: BLE001
            pass
    if ctx.mode == "enforce":
        await _record(ctx, move)


MADE_BEFORE = "made before by this slash: not made again"


async def _made_before(ctx: _Ctx, agent: Any, made: Any, source: str, key: str, cascade: bool,
                       gate: Any) -> Optional[Move]:
    """V0683 83-FF: the part of a step an earlier decision of this slash made (`made`, its record). A release of the
    locks whose moves to the treasury were not all confirmed asks the TEG again for those, under their own keys
    (services/force_unstake releases nothing again); every other step is counted as it was made. None when the decision
    stopped before asking."""
    unit = ctx.unit(source)
    asked = unit(made.planned if made.planned is not None else made.amount)
    move = Move(agent_did=agent.did, source=source, asked=asked, key=key, cascade=cascade)
    if source == "liquid" and not made.done:
        if not await _still_decides(ctx):
            return None
        await _ask_again(ctx, agent, made, move)
        return move
    if source == "stake" and not made.done:
        if not await _still_decides(ctx):
            return None
        await _release_locks(ctx, agent, move, max(int(asked), 1), gate=gate)
        if ctx.stopped:
            return None
        return move
    move.moved, move.penalty, move.tx_id = unit(made.amount), units(made.penalty_moved), made.tx_id
    move.made_before, move.note = True, MADE_BEFORE
    return move


async def _ask_again(ctx: _Ctx, agent: Any, made: Any, move: Move) -> None:
    """V0692 92-CN: a liquid move whose answer was lost, asked again as it was, under its key: the ledger answers a move
    it made and makes one it never saw. Only while the ledger still knows the key (under a day): an older one stays not
    known, and a person reads the ledger."""
    amount = parts(made.planned or 0)
    move.sent = move.asked = amount
    if made.at is not None and datetime.now(timezone.utc) - made.at > ASK_AGAIN_WITHIN:
        move.note = ("outcome not known: the move was asked more than a day ago and cannot be asked again under its "
                     "key; read the account's rows on the ledger")
        move.failed = move.unknown = True
        return
    detail = made.detail or {}
    got = await move_to_treasury(agent.did, amount, key=move.key, reason=detail.get("reason") or ctx.reason,
                                 reference_id=detail.get("reference_id") or ctx.reference_id,
                                 escalation_id=detail.get("escalation_id"), slash_ref=detail.get("slash_ref"))
    if not got.ok:
        move.note, move.failed, move.unknown = got.error, True, got.unknown
        if not got.unknown:
            await slash_steps.settle_apart(ctx.db.bind, move.key)     # refused: nothing was made under the key
        return
    move.moved, move.tx_id = amount, got.tx_id
    await slash_steps.settle_apart(ctx.db.bind, move.key, amount=amount, tx_id=got.tx_id)


async def _take_bond(ctx: _Ctx, agent: Any, move: Move) -> None:
    from . import reputation_bond as rb
    try:
        bond = await rb.load_bond(ctx.db, agent.did)
    except Exception as e:  # noqa: BLE001
        move.note = f"the bond could not be read ({type(e).__name__})"
        return
    held = units(bond.amount) if bond is not None and bond.status in rb.BONDED else Decimal(0)
    give = min(move.asked, held)
    if give <= 0:
        move.note = "no reputation bond held"
        return
    if ctx.mode != "enforce":
        move.moved = give
        return
    try:
        move.moved = units(await rb.forfeit(ctx.db, agent, amount=give, reason=ctx.why, ref=move.key, actor=ctx.actor,
                                            slash_ref=ctx.ref))
    except Exception as e:  # noqa: BLE001
        move.note = f"the bond was not forfeited ({type(e).__name__})"
        logger.error("[SlashOrder] %s: forfeit of %s from %s failed: %s", ctx.ref, give, agent.did, e)
        return
    if move.moved <= 0:
        # V0683 83-FF: a forfeit under this key absorbs once: one made meanwhile by another decision of the slash is
        # counted as it was made
        made = await slash_steps.read(ctx.db, move.key, slash_ref=ctx.ref, agent_did=agent.did, source="bond")
        if isinstance(made, slash_steps.Step):
            move.moved, move.made_before, move.note = units(made.amount), True, MADE_BEFORE
        elif made is slash_steps.FOREIGN:
            move.note = "this step's key names another slash's step: nothing was forfeited"


def hold_lock_cap(allow: Decimal) -> Decimal:
    """V0683 83-FE: the most the lock step may give a slash when a funds hold's escalation allows `allow` in all: the
    released units' penalty comes on top of what the slash gets, and both leave the held account."""
    from .force_unstake import FORCE_UNSTAKE_PENALTY_RATE as rate
    return units(Decimal(str(allow)) * (1 - rate))


async def _take_stake(ctx: _Ctx, agent: Any, move: Move, balances: Tuple[Decimal, Decimal], *, gate: Any = None,
                      allow: Optional[Decimal] = None) -> Optional[Tuple[Decimal, Decimal]]:
    """The lock step; returns the balances after it (None when they must be read again)."""
    import dataclasses
    liquid, locked = balances
    give = min(move.asked, lock_capacity(locked))
    if allow is not None:
        give = min(give, hold_lock_cap(allow))
    if give <= 0:
        move.note = "nothing locked on the TEG" if allow is None or allow > 0 else "the funds hold's escalation allows no more"
        return balances
    released, penalty, net = lock_break(give, locked)
    move.sent = give
    if ctx.mode != "enforce":
        keep = Decimal(str(getattr(gate, "keep", 0) or 0))
        if keep > 0 and Decimal(str(liquid)) < keep:
            # V0683 83-FE: as services/force_unstake refuses it: below what other holds of stated amounts keep in
            # the liquid balance, no lock is released (the TEG would refuse the slash after the penalty was taken)
            kept = ", ".join(getattr(gate, "keep_ids", None) or [])
            move.note = (f"the locks would not be released: the funds holds {kept} keep {keep} in the account's "
                         f"liquid balance, which holds {liquid}. Nothing would be released.")
            return balances
        move.moved, move.penalty = give, penalty
        return liquid + (net - give), locked - released
    hold_gate = gate if gate is None or allow is None else dataclasses.replace(gate, allowance=allow)
    await _release_locks(ctx, agent, move, int(give), gate=hold_gate)
    return None


async def _release_locks(ctx: _Ctx, agent: Any, move: Move, required: int, *, gate: Any) -> None:
    """The release of the locks for this step (services/force_unstake, under the step's key: a release made before is
    not made again, and its moves not yet confirmed are asked again under their own keys)."""
    from .force_unstake import ForceUnstakeError, FundsHeldError, get_force_unstake_service
    try:
        res = await get_force_unstake_service().force_unstake_for_slash(
            db=ctx.db, agent_did=agent.did, required_amount=required,
            enforcement_action_id=ctx.enforcement_action_id, slash_ref=ctx.ref,
            reason=ctx.why, slash_key=move.key, treasury_reason=ctx.reason, reference_id=ctx.reference_id,
            hold_gate=gate)
    except DecisionStopped:
        ctx.stopped = STOPPED_WORDS
        return
    except FundsHeldError as e:
        move.note = f"the locks were not released: {e}"
        return
    except ForceUnstakeError as e:
        move.note = f"the locks were not released: {e}"
        move.failed = True
        return
    except Exception as e:  # noqa: BLE001
        move.note = f"the locks were not released ({type(e).__name__})"
        move.failed = True
        logger.error("[SlashOrder] %s: force-unstake of %s failed: %s", ctx.ref, agent.did, e)
        return
    move.moved = units(res.get("slashed") or 0)
    move.penalty = units(res.get("penalty_moved") or 0)
    move.tx_id = str(res.get("slash_transaction_id") or "")
    if res.get("replayed") and not res.get("asked_again"):
        move.made_before, move.note = True, MADE_BEFORE
    if res.get("slash_error"):
        move.note = str(res["slash_error"])
        move.failed = move.moved <= 0
        move.unknown = bool(res.get("slash_unknown"))


async def _take_liquid(ctx: _Ctx, agent: Any, move: Move, balances: Tuple[Decimal, Decimal], *,
                       gate: Any = None) -> None:
    unit = ctx.unit("liquid")
    give = min(move.asked, unit(balances[0]))
    keep = Decimal(str(getattr(gate, "keep", 0) or 0))
    if keep > 0:
        # V0683 83-FE: other holds of stated amounts keep those amounts in the liquid balance (the TEG refuses less)
        give = min(give, unit(Decimal(str(balances[0])) - keep))
        if give <= 0:
            move.note = (f"the funds holds {', '.join(getattr(gate, 'keep_ids', None) or [])} keep {keep} in the "
                         "account: nothing liquid lies above it")
            return
    if give <= 0:
        move.note = "nothing liquid on the TEG"
        return
    move.sent = give
    if ctx.mode != "enforce":
        move.moved = give
        return
    esc = getattr(gate, "escalation_id", None)
    hold_ref = gate.slash_ref if esc else None
    give = parts(give)         # the digits the move is sent in, so a repeat of it has the same body
    got = await move_to_treasury(agent.did, give, key=move.key, reason=ctx.reason, reference_id=ctx.reference_id,
                                 escalation_id=esc, slash_ref=hold_ref)
    detail = {"slash_of": ctx.slash_of, "reason": ctx.reason, "reference_id": ctx.reference_id, "escalation_id": esc,
              "slash_ref": hold_ref}
    if not got.ok:
        move.note, move.failed, move.unknown = got.error, True, got.unknown
        if got.unknown and slash_steps.kept(ctx.db):
            # V0692 92-CN: asked and not answered: the next decision asks for exactly this again
            await slash_steps.record_apart(ctx.db.bind, move.key, ctx.ref, agent.did, "liquid", amount=0,
                                           planned=give, done=False, detail=detail)
        return
    move.moved, move.tx_id = give, got.tx_id
    if slash_steps.kept(ctx.db):
        # V0683 83-FF: on a connection of its own: a decision that stops or waits later rolls its own transaction back
        await slash_steps.record_apart(ctx.db.bind, move.key, ctx.ref, agent.did, "liquid", amount=give,
                                       planned=give, done=True, tx_id=got.tx_id, detail=detail)
    try:
        if got.new_source_balance is not None:
            agent.liquid_balance = got.new_source_balance
        else:
            agent.liquid_balance = max(Decimal(str(agent.liquid_balance or 0)) - give, Decimal(0))
    except Exception:  # noqa: BLE001 — the cached balance can wait for the next sync
        pass


async def _record(ctx: _Ctx, move: Move) -> None:
    """One SlashMoved per move: an audit record of which slash moved whose units from which step (the TEG's own
    ledger record counts the units: the policy row skips it in the projection)."""
    if ctx.emitter is None:
        return
    from ..core.frame_currency import frame_currency
    data = {"slash_ref": ctx.ref, "slash_of": ctx.slash_of, "agent_did": move.agent_did, "source": move.source,
            "cascade": move.cascade, "amount": str(move.moved), "penalty": str(move.penalty), "key": move.key,
            "transaction_id": move.tx_id, "reason": ctx.reason, "reference_id": ctx.reference_id, "actor": ctx.actor,
            "currency": frame_currency(),
            "note": "audit only: the TEG's own ledger record of the move counts the units"}
    try:
        ok = await ctx.emitter.emit(event_type="SlashMoved", aggregate_id=move.agent_did, data=data,
                                    idempotency_key=f"slashmoved-{move.key}")
        if not ok:   # V0679 79-EM: the answer is an EmitResult (an int): `not ok` is what `is False` asked of a bool
            logger.error("[SlashOrder] SlashMoved emit returned False (key %s)", move.key)
    except Exception as e:  # noqa: BLE001 — the units moved; the audit record must not undo the slash
        logger.error("[SlashOrder] SlashMoved emit failed (key %s): %s", move.key, e)
