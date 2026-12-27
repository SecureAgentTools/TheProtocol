"""What a tool that moves units has done, read twice and held to what it should do (order 89-MT6).

A snapshot reads, for every party of the run's own: the registry's balance, the event store's projection of it, the units
held under locks, and the money events that name the party. `judge` compares two snapshots with the legs the call should
have made, to the last digit, and says what differs. A read that failed is never a pass and never a fault: it is said.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from agentvault_registry.core import ledger_names

TRANSFER = "TokensTransferred"
# The events that move a balance (the event store's list, under their older names). Many others carry an "amount" too, a
# payment authorization under its payer's id for one: they speak about units and move none.
MOVING = frozenset({TRANSFER, "TokensIssued", "TokensStaked", "TokensUnstaked", "BalanceCorrected", "DisputeSlash",
                    "DisputeCompensationMinted", "RewardsAutoCompounded", "CrossRegistryTransferCompleted"})
FEE_PLACES = Decimal("0.0000000001")


def dec(value: Any) -> Optional[Decimal]:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return number if number.is_finite() else None


def fee_of(amount: Any, bps: Any) -> Decimal:
    """The fee a settlement keeps: `bps` of the amount, to ten places (the registry's own rounding)."""
    return (Decimal(str(amount)) * Decimal(int(bps)) / Decimal(10000)).quantize(FEE_PLACES)


@dataclass(frozen=True)
class Leg:
    """One movement the call should make. `source` or `target` None: any party outside the run (the treasury)."""

    source: Optional[str]
    target: Optional[str]
    amount: Decimal
    event: str = TRANSFER

    def says(self) -> str:
        return f"{self.event} {_short(self.source)} -> {_short(self.target)} {self.amount}"


def _short(did: Optional[str]) -> str:
    return "the treasury" if did is None else "…" + str(did)[-8:]


@dataclass
class Snapshot:
    registry: Dict[str, Optional[Decimal]] = field(default_factory=dict)
    ledger: Dict[str, Optional[Decimal]] = field(default_factory=dict)
    held: Dict[str, Optional[Decimal]] = field(default_factory=dict)
    events: Optional[Dict[str, dict]] = field(default_factory=dict)      # None: the event store could not be read

    def unread(self) -> str:
        """What could not be read; empty when the whole snapshot was."""
        missing = [f"{what} of {_short(did)}" for what, book in (("the registry's balance", self.registry),
                                                               ("the ledger's projection", self.ledger),
                                                               ("the held units", self.held))
                   for did, value in book.items() if value is None]
        if self.events is None:
            missing.append("the event store")
        return ", ".join(missing)


def money_events(rows: Iterable[Any], parties: Iterable[str]) -> Dict[str, dict]:
    """The events among `rows` that move units of a party: by id, with type, source, target and amount."""
    parties = set(parties)
    out: Dict[str, dict] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        data = row.get("data") if isinstance(row.get("data"), dict) else {}
        kind = ledger_names.old_name(str(row.get("event_type") or ""))
        amount = dec(data.get("amount")) if kind in MOVING else None
        key = str(row.get("id") or row.get("event_id") or "")
        source = data.get("from") or data.get("from_agent")
        target = data.get("to") or data.get("to_agent")
        owner = data.get("agent_id") or row.get("aggregate_id")
        if not key or amount is None or not ({source, target, owner} & parties):
            continue
        out[key] = {"event": kind, "source": source, "target": target, "owner": owner,
                    "amount": amount, "transaction": data.get("transaction_id")}
    return out


def _is(leg: Leg, event: Mapping[str, Any], parties: Iterable[str]) -> bool:
    parties = set(parties)
    if event["event"] != leg.event or event["amount"] != leg.amount:
        return False
    for want, got in ((leg.source, event["source"]), (leg.target, event["target"])):
        if (want is not None and got != want) or (want is None and got in parties):
            return False
    return True


def _owned(leg: Leg, event: Mapping[str, Any]) -> bool:
    """A lock or an unlock names no receiver: it is the owner's own."""
    return (event["event"] == leg.event and event["amount"] == leg.amount and not event["source"]
            and not event["target"] and event["owner"] in (leg.source, leg.target))


def match(legs: Iterable[Leg], events: Iterable[Mapping[str, Any]], parties: Iterable[str]) -> Tuple[List[Leg], List[dict]]:
    """(the legs no event shows, the events no leg explains). One event answers one leg, except for payments from
    outside the run: the registry may take one payment from two accounts (the fee account first, then the treasury), so
    what a party receives from outside is held to the sum of the legs that pay it."""
    parties = set(parties)
    left = [dict(e) for e in events]
    missing, owed = [], {}
    for leg in legs:
        if leg.source is None and leg.target is not None:
            owed.setdefault((leg.target, leg.event), []).append(leg)
    pooled = set()
    for (target, kind), due in owed.items():
        into = [e for e in left if e["event"] == kind and e["target"] == target and e["source"] not in parties]
        if into and sum(e["amount"] for e in into) == sum(leg.amount for leg in due):
            pooled.update(due)
            for event in into:
                left.remove(event)
    for leg in legs:
        if leg in pooled:
            continue
        hit = next((e for e in left if _is(leg, e, parties) or _owned(leg, e)), None)
        if hit is None:
            missing.append(leg)
        else:
            left.remove(hit)
    return missing, left


def judge(before: Snapshot, after: Snapshot, *, moves: Mapping[str, Decimal], legs: Iterable[Leg] = (),
          holds: Optional[Mapping[str, Decimal]] = None) -> Optional[str]:
    """What differs between what the call did and what it should have done; None when nothing does.

    `moves`: the change of each party's spendable balance. `holds`: the change of what is held under its locks (none
    named: none may change). `legs`: the events the call should have written; any other event that moves units of a
    party is a fault too. Call `unread` on both snapshots first: a read that failed cannot be judged."""
    parties = list(after.registry)
    wrong: List[str] = []
    for did in parties:
        want = Decimal(moves.get(did, 0))
        for what, old, new in (("the registry's balance", before.registry, after.registry),
                               ("the ledger's projection", before.ledger, after.ledger)):
            got = new[did] - old[did]
            if got != want:
                wrong.append(f"{what} of {_short(did)} moved {got}, not {want}")
        kept, kept_want = after.held[did] - before.held[did], Decimal((holds or {}).get(did, 0))
        if kept != kept_want:
            wrong.append(f"the held units of {_short(did)} moved {kept}, not {kept_want}")
    new = [e for key, e in after.events.items() if key not in before.events]
    missing, extra = match(legs, new, parties)
    wrong += [f"no event says {leg.says()}" for leg in missing]
    wrong += [f"an event nobody asked for: {e['event']} {_short(e['source'])} -> {_short(e['target'])} {e['amount']}"
              for e in extra]
    return "; ".join(wrong) or None


def settled(snapshot: Snapshot, before: Snapshot, *, moves: Mapping[str, Decimal], legs: Iterable[Leg] = (),
            holds: Optional[Mapping[str, Decimal]] = None) -> bool:
    """Whether the after-reading can be taken: everything read, and nothing still under way that could yet arrive."""
    return not snapshot.unread() and judge(before, snapshot, moves=moves, legs=legs, holds=holds) is None
