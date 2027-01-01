"""V0683 83-FF: each step of a slash is made once.

A slash drains its steps (services/slash_order) under keys of its own (slash_order.move_key), and a slash can be decided
more than once: a person decides it again after a decision stopped, an approval is retried, the automatic path and an
approval meet. The TEG answers a move to the treasury asked again under its key as it did the first time (its
Idempotency-Key, kept 24 hours); two steps are made on this registry, and they carry no key there: the bond's forfeit
(bookkeeping on the bond's row) and the release of the locks (the TEG's unlock). So each step a slash made is recorded
here, under its move's key, in the transaction that makes it (the slash_steps table, migration 0310):
  bond    with the bond's new amount (reputation_bond.forfeit): a forfeit asked again under the same key finds it, and
          absorbs nothing;
  stake   with the released positions, before their moves to the treasury (services/force_unstake), and marked done
          once both moved: a release asked again under the same key releases nothing, and asks the TEG again only for
          the moves not confirmed, under their own keys;
  liquid  once the TEG confirmed the move, on a connection of its own (a decision that stops or waits later rolls its
          own transaction back; the record of a move the TEG made must stay). V0692 92-CN: a move whose answer was
          lost is recorded as asked and not done (`planned`), so that the next decision asks for exactly it again.
A drain that finds a step made counts what it made and makes it no second time (slash_order._drain_agent).
Steps are recorded on a real database session; a test's stand-in session (not an AsyncSession) holds no table.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

SOURCES = ("bond", "stake", "liquid")


class _Unreadable:
    def __repr__(self) -> str:
        return "UNREADABLE"


UNREADABLE = _Unreadable()


class _Foreign:
    def __repr__(self) -> str:
        return "FOREIGN"


# a record under the key that another slash, agent or source wrote: a key is made from the slash's reference, and a
# reference can carry a peer's own text (its settlement id), so two steps' keys can meet; such a record is no step of
# this slash, and the caller takes nothing for the step
FOREIGN = _Foreign()

_COLUMNS = ("key, slash_ref, agent_did, source, amount, planned, unlocked, penalty, penalty_moved, done, tx_id, detail, "
            "at")


@dataclass
class Step:
    key: str
    slash_ref: str
    agent_did: str
    source: str
    amount: Decimal = Decimal(0)
    planned: Optional[Decimal] = None
    unlocked: Decimal = Decimal(0)
    penalty: Decimal = Decimal(0)
    penalty_moved: Decimal = Decimal(0)
    done: bool = False
    tx_id: str = ""
    detail: Dict[str, Any] = field(default_factory=dict)
    at: Optional[datetime] = None

    @classmethod
    def of(cls, row: Any) -> "Step":
        m = row._mapping
        return cls(key=m["key"], slash_ref=m["slash_ref"], agent_did=m["agent_did"], source=m["source"],
                   amount=Decimal(str(m["amount"] or 0)),
                   planned=None if m["planned"] is None else Decimal(str(m["planned"])),
                   unlocked=Decimal(str(m["unlocked"] or 0)), penalty=Decimal(str(m["penalty"] or 0)),
                   penalty_moved=Decimal(str(m["penalty_moved"] or 0)), done=bool(m["done"]),
                   tx_id=str(m["tx_id"] or ""), detail=dict(m["detail"] or {}), at=m.get("at"))

    @property
    def took(self) -> bool:
        """Whether the step took anything: a bond forfeited, locks the TEG released, units moved to the treasury."""
        return self.amount > 0 or self.unlocked > 0 or self.penalty_moved > 0

    def view(self) -> Dict[str, Any]:
        """The step as a page shows it."""
        return {"source": self.source, "agent_did": self.agent_did, "amount": str(self.amount),
                "unlocked": str(self.unlocked), "penalty": str(self.penalty), "penalty_moved": str(self.penalty_moved),
                "done": self.done, "tx_id": self.tx_id or None, "at": self.at.isoformat() if self.at else None}


def kept(db: Any) -> bool:
    """Whether `db` keeps steps (a real database session)."""
    return isinstance(db, AsyncSession)


async def read(db: Any, key: str, *, lock: bool = False, slash_ref: Optional[str] = None,
               agent_did: Optional[str] = None, source: Optional[str] = None) -> Any:
    """The step recorded under `key`: a Step, None when none was made, UNREADABLE when the record could not be read (the
    caller then takes nothing for that step). `lock` takes the record's row for the rest of the caller's transaction (a
    release of the locks asked again waits while another one of it is moving its units). Read in a savepoint, so a
    failed read leaves the caller's transaction usable. With `slash_ref`, `agent_did` and `source`, a record another
    slash, agent or source wrote under the same key answers FOREIGN (the caller takes nothing for the step)."""
    if not kept(db):
        return None
    sql = f"SELECT {_COLUMNS} FROM slash_steps WHERE key = :k" + (" FOR UPDATE" if lock else "")
    try:
        async with db.begin_nested():     # a row lock taken here stays with the caller's transaction
            row = (await db.execute(text(sql), {"k": key})).first()
    except Exception as e:  # noqa: BLE001
        logger.error("[SlashSteps] the record of step %s could not be read (%s): the step takes nothing", key,
                     type(e).__name__)
        return UNREADABLE
    if row is None:
        return None
    step = Step.of(row)
    if not owns(step, slash_ref, agent_did, source):
        logger.error("[SlashSteps] the record under %s is another step's (slash %s, %s, %s), not slash %s's (%s, %s): "
                     "the step takes nothing", key, step.slash_ref, step.agent_did, step.source, slash_ref, agent_did,
                     source)
        return FOREIGN
    return step


def owns(step: Step, slash_ref: Optional[str] = None, agent_did: Optional[str] = None,
         source: Optional[str] = None) -> bool:
    """Whether `step` was written for this slash, agent and source (each one given is compared)."""
    return ((slash_ref is None or step.slash_ref == str(slash_ref)[:300])
            and (agent_did is None or step.agent_did == agent_did)
            and (source is None or step.source == source))


def _params(key: str, slash_ref: str, agent_did: str, source: str, *, amount: Any = 0, planned: Any = None,
            unlocked: Any = 0, penalty: Any = 0, penalty_moved: Any = 0, done: bool = False, tx_id: str = "",
            detail: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    if source not in SOURCES:
        raise ValueError(f"unknown slash step source {source!r}")
    return {"k": key, "r": str(slash_ref)[:300], "d": agent_did, "s": source, "a": Decimal(str(amount or 0)),
            "p": None if planned is None else Decimal(str(planned)), "u": Decimal(str(unlocked or 0)),
            "pe": Decimal(str(penalty or 0)), "pm": Decimal(str(penalty_moved or 0)), "done": bool(done),
            "tx": (tx_id or None), "j": json.dumps(detail or {}, default=str)}


_INSERT = ("INSERT INTO slash_steps (key, slash_ref, agent_did, source, amount, planned, unlocked, penalty, "
           "penalty_moved, done, tx_id, detail) VALUES (:k, :r, :d, :s, :a, :p, :u, :pe, :pm, :done, :tx, "
           "CAST(:j AS jsonb)) ON CONFLICT (key) DO NOTHING RETURNING key")


async def claim(db: AsyncSession, key: str, slash_ref: str, agent_did: str, source: str, **values: Any) -> bool:
    """Records a step in the caller's transaction. False when a step was already recorded under `key` (the caller then
    makes nothing: the step was made, or is being made, by another decision of the same slash)."""
    got = (await db.execute(text(_INSERT), _params(key, slash_ref, agent_did, source, **values))).scalar()
    return got is not None


async def record_apart(bind: Any, key: str, slash_ref: str, agent_did: str, source: str, **values: Any) -> bool:
    """Records a step the TEG made, on a connection of its own (committed at once, whatever the caller's transaction
    does next). Never raises: a record that could not be written is logged (the TEG still answers the move asked again
    under its key as before for 24 hours)."""
    try:
        async with AsyncSession(bind=bind) as side:
            got = (await side.execute(text(_INSERT), _params(key, slash_ref, agent_did, source, **values))).scalar()
            await side.commit()
            return got is not None
    except Exception as e:  # noqa: BLE001
        logger.error("[SlashSteps] the record of step %s could not be written (%s): a decision asked again after the "
                     "TEG's 24 hours could ask for it again", key, type(e).__name__)
        return False


async def settle_apart(bind: Any, key: str, *, amount: Any = None, tx_id: str = "") -> None:
    """V0692 92-CN: a liquid move asked again, on a connection of its own: with `amount`, it was made and is recorded so;
    without, the ledger refused it, so nothing was made under the key and the record goes. Never raises: a record that
    stays not done is asked for again."""
    try:
        async with AsyncSession(bind=bind) as side:
            if amount is None:
                await side.execute(text("DELETE FROM slash_steps WHERE key = :k AND source = 'liquid' AND NOT done"),
                                   {"k": key})
            else:
                await side.execute(text("UPDATE slash_steps SET amount = :a, done = true, tx_id = :tx, updated_at = now() "
                                        "WHERE key = :k"), {"k": key, "a": Decimal(str(amount)), "tx": tx_id or None})
            await side.commit()
    except Exception as e:  # noqa: BLE001
        logger.error("[SlashSteps] the record of step %s could not be settled (%s)", key, type(e).__name__)


async def finish(db: AsyncSession, key: str, *, amount: Any, penalty_moved: Any, done: bool, tx_id: str = "") -> None:
    """Writes what a release's moves to the treasury moved (in the caller's transaction)."""
    await db.execute(text(
        "UPDATE slash_steps SET amount = :a, penalty_moved = :pm, done = :done, tx_id = COALESCE(:tx, tx_id), "
        "updated_at = now() WHERE key = :k"),
        {"k": key, "a": Decimal(str(amount or 0)), "pm": Decimal(str(penalty_moved or 0)), "done": bool(done),
         "tx": tx_id or None})


# V0683 83-FF: what a person reads when a slash that already took something is to be closed as if it took nothing
STEPS_MADE_WORDS = ("This slash already took {taken} in a decision that stopped before it ended. It is not closed as if "
                    "nothing was taken: approve it again, and the decision makes only the steps not yet made and ends "
                    "the slash.")
STEPS_NOT_KNOWN_WORDS = ("This slash asked the ledger to move {asked} and got no answer, so whether that was made is not "
                         "known. It is not closed as if nothing was taken: approve it again, and the decision asks for "
                         "exactly that move again.")
STEPS_UNREADABLE_WORDS = ("The records of this slash's steps could not be read, so whether it already took something is "
                          "not known. It is not closed now: read it again.")


def settlement_refs(settlement_id: str) -> tuple:
    """The references a cross-registry settlement's slash runs under: an administrator's approval
    (routers/federation_disputes approve_settlement) and the automatic slash of a peer's request."""
    return f"settlement-approve-{settlement_id}", f"dispute-slash-{settlement_id}"


async def made_for(db: Any, *refs: str) -> Any:
    """V0683 83-FF: the steps recorded for the slash the references name (each reference a slash of it ran under), oldest
    first: a list (empty when none was recorded), or UNREADABLE when the records could not be read (the caller then
    closes nothing as if nothing was taken). Read in a savepoint, so a failed read leaves the caller's transaction
    usable."""
    if not kept(db) or not refs:
        return []
    try:
        async with db.begin_nested():
            rows = (await db.execute(text(
                f"SELECT {_COLUMNS} FROM slash_steps WHERE slash_ref = ANY(CAST(:r AS text[])) ORDER BY at, key"),
                {"r": [str(r)[:300] for r in refs]})).all()
    except Exception as e:  # noqa: BLE001
        logger.error("[SlashSteps] the records of slash %s could not be read (%s)", ", ".join(refs), type(e).__name__)
        return UNREADABLE
    return [Step.of(r) for r in rows]


def taken(steps: List[Step]) -> List[Step]:
    """The steps that took something."""
    return [s for s in steps if s.took]


def words(steps: List[Step]) -> str:
    """What the steps took, in a few words (each step on the agent it took from)."""
    parts = []
    for s in steps:
        if s.source == "bond":
            parts.append(f"{s.amount} of {s.agent_did}'s reputation bond, forfeited")
        elif s.source == "stake":
            moved = s.amount + s.penalty_moved
            parts.append(f"{s.unlocked} of {s.agent_did}'s locked units, released"
                         + (f", {moved} of them moved to the treasury" if moved > 0 else ""))
        else:
            parts.append(f"{s.amount} of {s.agent_did}'s units, moved to the treasury")
    return "; ".join(parts) or "nothing"


def refusal(steps: Any) -> Optional[str]:
    """Why a slash may not be closed as if nothing was taken (`steps`: made_for's answer), or None when it may."""
    if steps is UNREADABLE:
        return STEPS_UNREADABLE_WORDS
    took = taken(steps)
    if took:
        return STEPS_MADE_WORDS.format(taken=words(took))
    # V0692 92-CN: a move whose answer was lost may have been made
    open_moves = [f"{s.planned} of {s.agent_did}'s units" for s in steps if s.source == "liquid" and not s.done]
    return STEPS_NOT_KNOWN_WORDS.format(asked="; ".join(open_moves)) if open_moves else None
