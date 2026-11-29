"""The cross-frame audit's FX checks I1 and I2, as rules that can fail (V0677 77-S2).

Read by GET /api/v1/projections/cross-frame-audit (routers/projections.py). Before V0677 neither could fail:
- I1 read `delta` from the projection service's supply dict, which no path fills with a `delta` key, so it read 0. It
  now takes the delta the store's own supply audit computes (one statement: issued - destroyed + transit_net against
  the sum of every projected balance, the numbers GET /api/v1/projections/supply-audit answers).
- I2 looked for the reserve as `did:theprotocol:teg_system_fx_reserve`, but the projection keeps every system account
  per emitting TEG as `<id>@<TEG_ID>` (§MONEY-NS, migrations/materialized_balances.sql), so it never found one and
  called the frame "vacuously solvent". It now reads every reserve account this store projects (the bare id, from
  events before §MONEY-NS, and each `@<TEG_ID>`), and each must hold at least the floor.

Pure on purpose: no database and no environment read, so both can be tested without a store.
"""
from decimal import Decimal
from typing import Dict, Iterable, Optional, Tuple

RESERVE_DID = "did:theprotocol:teg_system_fx_reserve"


def is_reserve_account(did) -> bool:
    """The FX reserve's projected account: the bare id or the id of one emitting TEG (`<id>@<TEG_ID>`)."""
    return isinstance(did, str) and (did == RESERVE_DID or did.startswith(RESERVE_DID + "@"))


def i1_verdict(delta: Optional[Decimal], eps: Decimal) -> dict:
    """I1: the frame's own supply delta is within eps. delta None (the audit could not be read): not measured, which
    reads neither OK nor a breach (ok None)."""
    if delta is None:
        return {"ok": None, "delta": None}
    d = abs(Decimal(delta))
    return {"ok": d <= eps, "delta": float(d)}


def i2_verdict(accounts: Iterable[Tuple[str, Decimal]], floor: Decimal, currency: str) -> dict:
    """I2: every projected FX reserve account holds at least the floor.

    `accounts` are (agent_did, liquid + staked) of the reserve accounts the projection lists. The projection lists no
    account whose balance is 0, so a drained reserve has no row: with a floor above 0 that reads as 0 and fails. With
    no row and no floor the frame is not an FX participant and passes (reserve_balance None, as before V0677). A
    negative reserve account fails even with no floor: no real account goes below zero.
    """
    held: Dict[str, Decimal] = {}
    for did, balance in accounts or ():
        held[did] = held.get(did, Decimal("0")) + Decimal(str(balance))
    floor = Decimal(str(floor))
    if not held:
        ok = floor <= 0
        reserve_balance = None if ok else 0.0
    else:
        ok = all(b >= floor for b in held.values())
        reserve_balance = float(sum(held.values(), Decimal("0")))
    return {
        "ok": bool(ok),
        "currency": currency,
        "reserve_balance": reserve_balance,
        "floor": float(floor),
        "reserve_accounts": {did: float(b) for did, b in sorted(held.items())},
    }
