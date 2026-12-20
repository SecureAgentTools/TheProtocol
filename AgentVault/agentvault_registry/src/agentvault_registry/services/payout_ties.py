"""V0677 77-S1 (the seam, part 1): a payout to a worker on another registry records the transfer that paid it.

A Guild order's or a contract milestone's payout to a worker homed on another registry has no rail of its own: the escrow
stages the share through the poster (or the client, or the organization's agent), whose own
POST /api/v1/teg/cross-registry-transfer moves it on a stable Idempotency-Key. That answer names the transfer (a 2PC or
saga transfer id, an FX swap id, an FX route id), and nothing kept it, so the tie order <-> transfer lived only in the
idempotency cache for 24 hours. guild_work_orders.payout_transfer_id and contract_milestones.payout_transfer_id
(migration 0268_payout_transfer_ties) keep it, written in the payout's own transaction where the answer is read. The
first id written stays: a replay under the same key answers the same id, and a later write never overwrites a tie.
Bookkeeping only: nothing here reads or moves a balance.

A tie is written inside a SAVEPOINT of that transaction (_write_tie). By the time it is written the money has moved,
so a write that fails is rolled back to the savepoint and logged, and the settle it rides in goes on: a column that
only names a transfer must never be able to leave an order unsettled.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from sqlalchemy import text

WIDTH = 160   # the columns' width (VARCHAR(160))

logger = logging.getLogger(__name__)

_ORDER_SQL = ("UPDATE guild_work_orders SET payout_transfer_id = :t WHERE id = :o "
              "AND payout_transfer_id IS NULL")
_MILESTONE_SQL = ("UPDATE contract_milestones SET payout_transfer_id = :t WHERE contract_id = :c "
                  "AND seq = :s AND payout_transfer_id IS NULL")


async def _write_tie(db: Any, sql: str, params: dict, what: str) -> bool:
    """Write one tie inside a SAVEPOINT of the caller's transaction; True when it was written. A failure is rolled back
    to the savepoint and logged, never raised: without the savepoint a failed statement aborts the whole transaction,
    and the settle that follows would fail after the money has moved."""
    try:
        async with db.begin_nested():
            await db.execute(text(sql), params)
        return True
    except Exception as e:  # noqa: BLE001 -- bookkeeping must not fail the payout it rides in
        logger.warning("[payout-tie] %s: the paying transfer was not recorded (%s: %s); the payout itself is not affected",
                       what, type(e).__name__, e)
        return False


def transfer_id_of(response: Any) -> Optional[str]:
    """The transfer a cross-registry transfer's answer names (`transfer_id`, else `route_id`), or None."""
    if response is None:
        return None
    try:
        body = response.json()
    except Exception:  # noqa: BLE001: an answer that is not JSON names nothing
        return None
    if not isinstance(body, dict):
        return None
    for k in ("transfer_id", "route_id"):
        v = body.get(k)
        if v:
            return str(v)[:WIDTH]
    return None


async def record_order_payout(db: Any, order_id: str, response: Any) -> Optional[str]:
    """Tie a Guild order to the transfer that paid its remote worker (the caller commits with the payout)."""
    return await tie_order(db, order_id, transfer_id_of(response))


async def tie_order(db: Any, order_id: str, transfer_id: Optional[str]) -> Optional[str]:
    """The same, for a transfer its records named (services/held_payout; V0687 87-SP)."""
    tx = transfer_id and str(transfer_id)[:WIDTH]
    if tx and await _write_tie(db, _ORDER_SQL, {"t": tx, "o": order_id}, f"order {order_id}"):
        return tx
    return None


async def record_milestone_payout(db: Any, contract_id: str, seq: int, response: Any) -> Optional[str]:
    """Tie a contract milestone to the transfer that paid its remote provider (the caller commits with the release)."""
    return await tie_milestone(db, contract_id, seq, transfer_id_of(response))


async def tie_milestone(db: Any, contract_id: str, seq: int, transfer_id: Optional[str]) -> Optional[str]:
    """The same, for a transfer its records named (services/held_release; V0686 86-DS)."""
    tx = transfer_id and str(transfer_id)[:WIDTH]
    if tx and await _write_tie(db, _MILESTONE_SQL, {"t": tx, "c": contract_id, "s": seq},
                               f"milestone {contract_id}/{seq}"):
        return tx
    return None
