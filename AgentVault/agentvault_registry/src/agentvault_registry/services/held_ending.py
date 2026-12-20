"""V0687 87-SP: how a payout that is held is ended, whatever it pays: a contract's release, or a Guild order's work.

A payout to someone on another registry is staged through its payer, whose own transfer carries it on. When that stops without a clear
answer the payout is held: its units may have reached the payee, so nothing sends them again and nothing takes them back by itself, and
what it belongs to can be neither paid again nor divided while it is. Somebody ends it, and the rules stand here once:

  - an ending is written before anything moves, with the row of what the payout belongs to locked. An administrator's is a decision: from
    then on it is the only one, sent again it goes on where it stopped, and any other is refused. An agent's is an attempt: it keeps the
    others out while its request may still be running, and what it has moved the records say. Where one is proven to have moved nothing,
    every ending is open at once;
  - none is chosen while a request of the payout may still be running (QUIET_MINUTES). Only a replay may follow a replay at once, as the
    transfer's key lets one of them through;
  - the records are asked first (services/transfer_records), without the lock, and an ending they contradict is refused. A payout that
    changed in the meantime is looked at again;
  - where they settle nothing, whoever ends it is told so, with everything that may have carried the units, and nothing changes before
    they say that they have looked at the payee's account (`checked`).

Administrators end any of them. A Guild order's payout that is held with an agent of the organization that posted it is ended by that agent
too, by the same rules. What is a contract's own is in services/held_release, what is a Guild order's in services/held_payout.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Awaitable, Callable, Dict, NoReturn, Optional, Tuple

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from .escrow_end import why_stopped
from .payout_outcome import deposit_took_nothing
from .transfer_records import Said

logger = logging.getLogger(__name__)

PAID, NOT_PAID = "paid", "not_paid"     # an administrator's: the payee has the units, or has none of them and they go back to the escrow
REPLAY, RETURN = "replay", "return"     # the organization's agent's that holds them: they are sent on again, or go to the organization
HOW = {PAID: "as paid", NOT_PAID: "as not paid", REPLAY: "by replay", RETURN: "by return"}
OTHER = {PAID: NOT_PAID, NOT_PAID: PAID, REPLAY: RETURN, RETURN: REPLAY}     # the other one at the same door
# The refusal of an ending that no record settles, until whoever ends it says that they have looked (`checked`)
UNCHECKED = "held_release_unchecked"
# The last request of a payout that stopped may still be running on the ledger. An ending waits until none can be.
QUIET_MINUTES = 5
# A payout that has not ended by itself after this long is shown to the administrators, held or not.
SHOWN_AFTER_MINUTES = 60


@dataclass(frozen=True)
class Told:
    """A held payout, as its events tell it."""
    since: datetime             # when it was claimed
    newest: int                 # the id of its newest event
    quiet: bool                 # nothing of it can still be running
    chosen: Optional[str]       # the ending chosen for it
    amount: Optional[str]       # what was to be sent on, as it was written; None when its request was cut off before it said so


@dataclass(frozen=True)
class Found:
    """What the records say about it."""
    said: Said                  # whether the units reached the payee
    staged: Optional[Decimal]   # what the escrow gave the payer to send on
    returned: bool              # and whether that is back

    @property
    def to_return(self) -> Decimal:
        """What the payer was given and has not given back."""
        return Decimal(0) if self.staged is None or self.returned else self.staged


def refuse(why: Optional[str]) -> None:
    """409 with this sentence, when there is one."""
    if why is not None:
        raise HTTPException(409, detail=why)


def deposit_refused(error: Exception) -> Optional[str]:
    """Why a deposit into the escrow took nothing, where that is proven."""
    return why_stopped(error) if deposit_took_nothing(error) else None


class Held:
    """A held payout. Below what its sentences call it stand the steps that are its own, and then the rules."""
    which: str                  # itself: "The release of milestone 1 of contract ctr_1"
    what: str                   # "release"
    payee: str                  # "provider"
    purse: str                  # whose account its units are in: "the client's account"
    CHOSEN: str                 # its event for an ending that was chosen
    FAILED: str                 # and for one that is proven to have moved nothing

    def __init__(self, db: AsyncSession):
        self.db = db

    async def lock(self) -> None:
        """Lock the row of what it belongs to, until this transaction ends."""
        raise NotImplementedError

    async def read(self, ending: str) -> Any:
        """Read it (a Told), its row being locked. 409 when nothing is held, or it can never be ended this way."""
        raise NotImplementedError

    async def look_up(self, told: Any) -> Any:
        """Ask the records (a Found). Raises forensic_readers.ReadFailed while the ledger gives no whole answer."""
        raise NotImplementedError

    async def gate(self, ending: str, found: Any) -> None:
        """What else an ending waits for."""

    async def note(self, event: str, told: Any, actor: str, said: Dict[str, Any]) -> None:
        """Write one of its events."""
        raise NotImplementedError

    # ── the rules ─────────────────────────────────────────────────────────────────────────────

    async def _take(self, ending: str) -> Any:
        """Lock it and read it. 409, with the reason, when it cannot be ended this way now."""
        await self.lock()
        told = await self.read(ending)
        if not told.quiet and not ending == told.chosen == REPLAY:
            refuse(self.busy(told))
        if told.chosen not in (None, ending):
            refuse(f"{self.which} is being ended {HOW[told.chosen]}: only that ending may follow.")
        return told

    def busy(self, told: Any) -> str:
        what = f"was acted on less than {QUIET_MINUTES} minutes ago" if told.chosen is None else f"is being ended {HOW[told.chosen]}"
        return f"{self.which} {what}, and that request may still be running. Try again a little later."

    def against(self, ending: str, told: Any, found: Any) -> Optional[str]:
        """Why the records refuse this ending; None when they do not."""
        if found.said.wait:
            return f"This {self.what} cannot be ended yet. {found.said.why}"
        if found.said.left is False and (ending == PAID or (ending == REPLAY and not found.to_return)):
            return f"The {self.payee} was not paid by this {self.what}. {found.said.why} End it {HOW[OTHER[ending]]}."
        if ending in (NOT_PAID, RETURN) and found.said.left is True:
            return f"This {self.what} can only be ended {HOW[OTHER[ending]]}. {found.said.why}"
        return None

    def unsettled(self, ending: str, told: Any, found: Any) -> Optional[str]:
        """What to do first where no record settles whether the payee has the units; None where one does, or the ending goes on."""
        if found.said.left is not None or told.chosen == ending:
            return None
        return f"Look at the {self.payee}'s account on its own registry, then send the ending again and say that you have checked."

    async def choose(self, ending: str, reason: Optional[str], *, actor: str, checked: bool) -> Tuple[Any, Any]:
        """Choose this ending: from here on the payout ends so. An HTTPException, and nothing changed, when it cannot, or not yet."""
        from .forensic_readers import ReadFailed
        told = await self._take(ending)
        await self.db.commit()      # the records are read without the lock
        try:
            found = await self.look_up(told)
        except ReadFailed as e:
            logger.warning("[HELD] %s: its records could not be read: %s", self.which, e)
            raise HTTPException(503, detail=f"The ledger could not be asked what it holds for this {self.what}, so nothing was changed. "
                                            f"Try again later.") from e
        refuse(self.against(ending, told, found))
        first = None if checked else self.unsettled(ending, told, found)
        if first is not None:
            raise HTTPException(409, detail={"error": UNCHECKED, "message": f"{found.said.why} {first}"})
        await self.gate(ending, found)
        now = await self._take(ending)
        if now.newest != told.newest:
            refuse(f"{self.which} changed while its records were read. Look at it again.")
        await self.note(self.CHOSEN, told, actor, {"ending": ending, "reason": reason, "records": found.said.why,
                                                   **({"checked": True} if checked else {})})
        await self.db.commit()
        logger.warning("[HELD] %s is ended %s by %s: %s (%s)", self.which, HOW[ending], actor, reason, found.said.why)
        return told, found

    async def opened_again(self, ending: str, told: Any, actor: str, why: str) -> None:
        """The ending moved nothing, and that is proven: every ending may be chosen again."""
        await self.lock()
        await self.note(self.FAILED, told, actor, {"ending": ending, "error": why})
        await self.db.commit()

    async def did_not_come_back(self, ending: str, told: Any, found: Any, actor: str, error: Exception, refused: Optional[str]) -> NoReturn:
        """The units were to come back from the account they are in, and did not. Where it is proven that nothing was taken (`refused`: why)
        every ending is open again; where it is not known, the same ending asks the ledger first."""
        from .ledger_unavailable import refusal_from_error
        await self.db.rollback()
        why = refused or why_stopped(error)
        logger.error("[HELD] %s: its units did not come back: %s: %s", self.which, type(error).__name__, why)
        if refused is None:
            raise HTTPException(502, detail=f"Whether the units came back from {self.purse} is not known: {why}. Send the same ending again in "
                                            f"{QUIET_MINUTES} minutes: the ledger is asked first.") from error
        await self.opened_again(ending, told, actor, why)
        raise refusal_from_error(error) or HTTPException(409, detail=(
            f"Nothing changed: the units did not come back from {self.purse} ({why}). The {self.what} is still held, and " + (
                "either ending can be chosen." if found.said.left is None else
                f"it can be ended {HOW[ending]} once the units can be taken back from {self.purse}."))) from error

    async def take_back(self, ending: str, told: Any, found: Any, actor: str, move: Callable[[], Awaitable[Any]],
                        refused: Callable[[Exception], Optional[str]] = deposit_refused) -> None:
        """What the escrow gave the payer to send on leaves its account again, once. `refused`: why the move took nothing, where its error
        proves that."""
        if not found.to_return:
            return
        try:
            await move()
        except Exception as e:  # noqa: BLE001 — only a proof that nothing was taken opens every ending again
            await self.did_not_come_back(ending, told, found, actor, e, refused(e))
