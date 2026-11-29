"""V0677 77-S1 (the seam, part 1): the idempotency keys an FX swap's legs carry, derived from the swap id.

The booth (routers/teg_integration._fx_cross_currency_swap) gives each leg of swap <swap_id> the key
uuid5(uuid.NAMESPACE_URL, "fx:<swap_id>:<leg>") and sends it to the TEG's POST /api/v1/admin/fx/move. The TEG's fx mover
stamps that key as the balance journal's entry_ref in the leg's own transaction (TransferService.execute_transfer's
entry_ref), so the leg's LedgerBalanceChanged carries it as `ref` on the ledger of the TEG that moved it. Whoever holds
the swap id (FxSwapSettled, on the source frame's ledger) derives the keys and finds each leg's own balance event on each
frame's own ledger: no record of one frame is taken from the other.

The legs the booth uses today:
  leg1-lock    the source TEG: the sender -> the source frame's @fx_reserve
  leg2-credit  the destination TEG: the destination frame's @fx_reserve -> the receiver
  leg2-fee     the destination TEG: @fx_reserve -> @fee_collector, only when a share of the fee leaves the reserve
  refund       the source TEG: @fx_reserve -> the sender, only when the credit provably never ran

The booth keeps its own derivation (its keys are money-path idempotency keys and must never move);
tests/test_fx_leg_keys_and_reserves_v0677.py reads the booth's source and fails the day the two differ.
"""
from __future__ import annotations

import uuid

LEGS = ("leg1-lock", "leg2-credit", "leg2-fee", "refund")


def leg_key(swap_id: str, leg: str) -> str:
    """The fx/move idempotency key (and so the journal's entry_ref) of leg `leg` of swap `swap_id`."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"fx:{swap_id}:{leg}"))
