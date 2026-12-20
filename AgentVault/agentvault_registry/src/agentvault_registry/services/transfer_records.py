"""V0686 86-DS: what the records say about a payout that was sent on to another registry and gave no clear answer.

A payout to someone on another registry is staged through its payer, whose own POST /teg/cross-registry-transfer carries it on.
When that call ends without a clear answer the payout is held, and somebody ends it: the payee has the units, or they go back
(services/held_ending). Three records may know which of the two is true, and each is read here:

  the ledger's record of the transfer, found by the message the payout sent along: the payer's account was debited and the
  payee's ledger confirmed the credit, or the transfer ended before either ledger was told to commit it;
  a currency exchange that was set aside (fx_route_dead_letters): its legs, read on the ledgers that ran them
  (services/fx_held_close.py), or its converted units, which wait for their delivery and never return;
  the answer this registry kept for the transfer's key (24 hours).

What they say only refuses the ending it contradicts. It never chooses one: an administrator does. Where no record settles it,
everything that may have carried the units is named, and the administrator looks at the payee's own registry first.

A contract's transfer carries a message of its own, by which the first two records know it. A Guild order's carries none: there the
answer that was kept settles it, and what may have carried the units is named by its amount and its time.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, List, Optional, Sequence, Set, Tuple

from sqlalchemy import select

# How long after its payout was claimed a transfer may have been recorded: the request that sent it ended long before.
WINDOW = timedelta(hours=6)
CLOCKS = timedelta(minutes=5)       # two services' clocks may differ a little
# A transfer the ledger has neither completed nor ended is waited for this long; its own sweep ends it within minutes.
UNDER_WAY = timedelta(hours=1)
ENDED_WITHOUT_A_DEBIT = ("failed", "compensated")
NOTE_LENGTH = 480                   # the note of an exchange that was set aside is cut here (teg_integration._record_fx_dead_letter)
# An exchange whose units were converted and not delivered: the phase its record has, and how its note begins
CONVERTED_PHASE = "post_conversion_remote"
_CONVERTED_FROM = re.compile(r"converted from (\S+) ")
EXCHANGES_READ = 50                 # of the payer's exchanges that were set aside in the window, the oldest
NAMED = 3                           # how many of a kind a sentence names
NO_ANSWER = {"unknown": "What this registry may have kept of its answer cannot be read now.",
             "claimed": "A request under the transfer's key was begun here, and no answer to it is kept."}


@dataclass(frozen=True)
class Said:
    """What the records say of a payout's transfer. `left`: the units left the payer for the payee (True), they did not leave (False),
    or no record settles it (None). `wait`: the transfer has not ended, so nobody can say yet. `why`: what the administrator reads.
    `transfer_id`: the transfer or exchange that settles it, as far as it has a name here. `nothing`: no record names anything that may
    have carried the units. `key`: what this registry holds under the transfer's key (payout_outcome.stored_answer), where no record settles it."""
    left: Optional[bool]
    why: str
    transfer_id: Optional[str] = None
    wait: bool = False
    nothing: bool = False
    key: Optional[str] = None


async def transfer_said(db, *, payer: str, payee: str, amount: Decimal, written: str, message: Optional[str], key: str, since: datetime,
                        again: Sequence[datetime] = ()) -> Said:
    """What the records say of the transfer that should have carried `amount` from `payer` to `payee` after `since`, with `message`
    and under the Idempotency-Key `key`; `written` is the amount as its request wrote it, and `again` every time it was sent once more.
    A record that shows the units leaving outweighs the others; then one that says the transfer has not ended; then one that shows them
    staying. When none does, everything that may have carried them is named. Raises forensic_readers.ReadFailed when the ledger could
    not be asked, which never means that it knows nothing."""
    times = [(at - CLOCKS, at + WINDOW) for at in (since, *again)]
    said = [await _ledger_said(db, payer, payee, amount, message, *time) for time in times if message is not None]
    said += [await _exchange_said(db, payer, payee, amount, message, *time) for time in times]
    state, answer = await _answer_kept(payer, payee, written, message, key)
    said = [s for s in (*said, _answer_said(state, answer)) if s is not None]
    for rule in (lambda s: s.left is True, lambda s: s.wait, lambda s: s.left is False):
        found = next((s for s in said if rule(s)), None)
        if found is not None:
            return found
    sent = await _sent_otherwise(db, payer, payee, amount, times, {s.transfer_id for s in said if s.transfer_id})
    why = [*dict.fromkeys(s.why for s in said)] or ["No record says whether the transfer went through."]
    # no transfer_id: none of them is known to have carried the units
    return Said(None, " ".join(w for w in (*why, NO_ANSWER.get(state), sent) if w), nothing=not said and sent is None, key=state)


async def _ledger_said(db, payer: str, payee: str, due: Decimal, message: str, since: datetime, until: datetime) -> Optional[Said]:
    """The sending ledger's record. Both ledgers commit a transfer side by side, so a debit says that the units left, and only the other
    ledger's word that the payee has them (`confirmed`); and a transfer that ended without a debit moved nothing only if neither ledger
    had been told to commit it (`commit_decided`). Anyone may write any text on a transfer of their own, so the receiver and the amount
    must be this payout's too."""
    from .forensic_readers import FrameReaders
    sent, rows, truncated = await FrameReaders(db).sent_with_memo(payer, since, until, [message])
    ours = [t for t in sent if t.get("receiver") == payee and Decimal(str(t.get("amount") or 0)) == due]
    debited = {r.get("transaction_id") for r in rows if r.get("sender") == payer and r.get("receiver") == payee
               and str(r.get("status") or "").lower() == "completed"}
    left = sorted((t for t in ours if t["transfer_id"] in debited), key=lambda t: t.get("confirmed") is not True)
    if left:
        tid, sure = left[0]["transfer_id"], left[0].get("confirmed") is True
        if sure:
            return Said(True, f"The ledger debited the payer for transfer {tid}, and the payee's ledger confirmed the credit.", transfer_id=tid)
        return Said(None, f"The ledger debited the payer for transfer {tid} and does not say that the payee's ledger confirmed the credit. If it "
                          f"is missing there, either it is made there, or the payer is given the units back first.", transfer_id=tid)
    if truncated:
        return Said(None, "The ledger holds more transfers with this message than one answer carries.")
    for t in ours:
        if t.get("status") not in ENDED_WITHOUT_A_DEBIT:
            if _age(t.get("initiated_at")) < UNDER_WAY:
                return Said(None, f"Transfer {t['transfer_id']} has not ended on the ledger yet.", wait=True)
            return Said(None, f"The ledger shows transfer {t['transfer_id']} as {t.get('status')}, without a debit.")
    told = next((t["transfer_id"] for t in ours if t.get("commit_decided") is not False), None)
    if told is not None:
        return Said(None, f"The ledger ended transfer {told} without a debit, but the payee's ledger may have been told to commit it before and "
                          f"may have credited the payee.", transfer_id=told)
    return Said(False, f"The ledger ended transfer {ours[-1]['transfer_id']} without a debit.", transfer_id=ours[-1]["transfer_id"]) if ours else None


def _age(at: Optional[str]) -> timedelta:
    """How long ago the ledger started a transfer; a time it did not give counts as now."""
    try:
        started = datetime.fromisoformat(str(at))
    except ValueError:
        return timedelta(0)
    return datetime.now(timezone.utc) - (started if started.tzinfo else started.replace(tzinfo=timezone.utc))


async def _exchange_said(db, payer: str, payee: str, due: Decimal, message: Optional[str], since: datetime, until: datetime) -> Optional[Said]:
    """An exchange into the payee's currency that this registry set aside names the transfer's message in its note. Where its outcome is
    not known its legs are read where they ran. Where its units were converted and not delivered they wait at the gateway of the
    payee's side, are delivered from there and never return to the payer. One that may be this payout's and does not say so (its transfer
    carried no message, its note was cut off or written over, or it was one step of a longer route and names that) is named and decides
    nothing."""
    from agentvault_registry import models
    from . import fx_held_close as held
    L = models.FxRouteDeadLetter
    rows = (await db.execute(select(L).where(L.origin_did == payer, L.created_at >= since, L.created_at <= until)
                             .order_by(L.created_at, L.route_id).limit(EXCHANGES_READ + 1))).scalars().all()
    maybe: List[Any] = []
    for row in rows[:EXCHANGES_READ]:
        note = str(row.last_error or "")
        named, ours = _names(note, message), row.receiver_did == payee
        if row.phase == CONVERTED_PHASE:        # its amount is what came out: its note says what was given for that
            gave = _converted_from(note)
            if named and ours and gave == due:
                return Said(True, f"Exchange {row.route_id} converted the units into {row.amount.normalize():f} {row.currency}. They wait at the gateway "
                                  f"of the payee's side, are delivered from there and never return to the payer.", transfer_id=str(row.route_id))
            if named is not False and ours and gave in (None, due):
                maybe.append(row)
        elif row.amount == due and (ours if named else named is None):
            if named and row.phase == held.HELD_PHASE:
                said = await _held_exchange(row)
                if said is not None:
                    return said
            maybe.append(row)
    names = [f"{row.route_id} ({row.status}, {row.phase})" for row in maybe]
    told = [f"An exchange of the payer that may be this one was set aside: {_some(names)}."] if names else []
    if any(row.phase == CONVERTED_PHASE for row in maybe):
        told.append("What an exchange converted is delivered from the gateway of the payee's side and never returns to the payer. Until then the "
                    "payee's account does not show it.")
    if len(rows) > EXCHANGES_READ:
        told.append("More of the payer's exchanges were set aside then than are read here.")
    return Said(None, " ".join(told)) if told else None


async def _held_exchange(row: Any) -> Optional[Said]:
    """What the legs of an exchange whose outcome is not known say; None when nothing tells where it stopped."""
    from . import fx_held_close as held
    placed = held.place(row)
    if placed is None:
        return None
    placed["dest_partner"] = held.dest_is_partner(row)
    outcome, sentence, _leg = held.decide(placed["stage"], await held.read_legs(row, placed))
    if outcome == "moved":
        return Said(True, f"Exchange {row.route_id} paid the payee.", transfer_id=str(row.route_id))
    if outcome == "nothing_owed":
        return Said(False, f"Exchange {row.route_id} left the units with the payer.")
    if outcome == "refundable":
        return Said(None, f"Exchange {row.route_id} still holds the units: close it first, and they return to the payer.", wait=True)
    return Said(None, f"Exchange {row.route_id} is held: {sentence}.")


def _converted_from(note: str) -> Optional[Decimal]:
    """What the payer gave for the units that were converted, as the exchange's note tells it."""
    told = _CONVERTED_FROM.match(note)
    try:
        return Decimal(told.group(1)) if told else None
    except InvalidOperation:
        return None


def _some(names: List[str]) -> str:
    return ", ".join(names[:NAMED]) + (f" and {len(names) - NAMED} more" if len(names) > NAMED else "")


def _names(note: str, message: Optional[str]) -> Optional[bool]:
    """Whether an exchange's note names this message; None when it holds no message, only the start of this one, or a route's own
    (teg_integration._fx_route_origin_reserve), which does not say what the route carried. A transfer that carried no message may be
    any whose note ends without one."""
    _before, named, written = note.partition("; memo ")
    if not named or written.startswith("fxroute:") or (message is None and not written):
        return None
    if message is None:
        return False
    if written == message:
        return True
    return None if len(note) >= NOTE_LENGTH and message.startswith(written) else False


async def _answer_kept(payer: str, payee: str, written: str, message: Optional[str], key: str) -> Tuple[str, Optional[dict]]:
    """What this registry holds under the transfer's key. The payer can derive the key and use it for a transfer of their own, so the
    request must be ours."""
    from agentvault_registry.routers.teg_integration import CrossRegistryTransferRequest
    from .idempotency.cache import agent_caller
    from .payout_outcome import stored_answer
    request = CrossRegistryTransferRequest(receiver_did=payee, amount=written, message=message).model_dump(mode="json")
    return await stored_answer(key, scopes=("teg.cross-registry-transfer",), callers=(agent_caller(payer),), bodies=({**request, "backend": None},))


def _answer_said(state: str, answer: Optional[dict]) -> Optional[Said]:
    """The answer this registry kept for it; one that proved nothing moved is not kept. A completed transfer and converted units settle it,
    any other answer is named."""
    if state == "stored":
        status, transfer_id = str((answer or {}).get("status") or "").lower(), str((answer or {}).get("transfer_id") or "") or None
        if status == "completed":
            return Said(True, f"This registry kept the transfer's answer: {transfer_id or 'the transfer'} went through.", transfer_id=transfer_id)
        return Said(None, f"This registry kept the transfer's answer: {transfer_id or 'the transfer'} was {status or 'without a status'}.")
    if state != "held":
        return None
    return refusal_said((answer or {}).get("detail"))


def refusal_said(detail: Any) -> Said:
    """What an answer says that was neither a success nor a proof that nothing moved. Where it tells of converted units, at whichever
    place, it settles the payout: they are delivered to the payee and never return."""
    from .payout_outcome import CONVERTED, route_named
    words = str(detail or "a refusal without a sentence")
    shown = words[:300].rstrip(". ")
    if CONVERTED in words:
        return Said(True, f"This registry kept the transfer's answer, and the units are delivered from the gateway of the payee's side: {shown}.",
                    transfer_id=route_named(words))
    return Said(None, f"This registry kept the transfer's answer: {shown}.")


async def _sent_otherwise(db, payer: str, payee: str, due: Decimal, times: List[Tuple[datetime, datetime]], known: Set[str]) -> Optional[str]:
    """What else left the payer's account then with exactly this amount. An exchange that went through, the first step of a route through a
    gateway, a transfer on the asynchronous rail and one that carried no message name the payout nowhere on the ledger, so nothing tells
    them from the payer's own: they are named, for an administrator to look at."""
    from agentvault_registry.config import settings
    from .forensic_readers import FrameReaders, ReadFailed
    out = (await FrameReaders(db).outflows([{"agent_id": payer, "since": since.isoformat(), "until": until.isoformat()} for since, until in times])).values()
    for answer in out:
        if "error" in answer:
            raise ReadFailed(f"TEG outflows: {answer['error']}")
    sent = {f"{r.get('transaction_id')} to {r.get('receiver')} at {str(r.get('at') or '')[:19]}": r.get("receiver") for answer in out
            for r in answer.get("rows") or [] if r.get("transaction_id") not in known and r.get("receiver") != settings.TEG_SYSTEM_TREASURY_DID
            and str(r.get("status") or "").lower() == "completed" and Decimal(str(r.get("amount") or 0)) == due}
    if sent:
        return f"The payer's account sent the same amount in that time: {_some(list(sent))}." + (
            " What did not go to the payee itself may be a step of an exchange, whose units can still wait at a gateway."
            if set(sent.values()) != {payee} else "")
    return "The payer's account sent more in that time than one answer carries." if any(answer.get("truncated") for answer in out) else None
