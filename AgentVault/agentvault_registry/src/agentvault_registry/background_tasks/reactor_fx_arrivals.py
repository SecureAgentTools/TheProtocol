"""
Reactor: FxSwapSettled (a peer's copy) → fx_arrivals
=====================================================
V0692 92-FX. The registry that receives a payment through the currency exchange takes no part in the exchange: its ledger
keeps the credit without a payer. The paying network's FxSwapSettled, copied here, says who paid, what was sent and at
what rate; this reactor files it (services/fx_arrivals), so the books and the agent's list can show it.

Its first run reads every copy the store still holds, so payments from before this release get their payer too. A repeat
changes nothing (one record per swap), so it sees every delivery, replays included.
"""
from __future__ import annotations

import logging
from typing import Optional

from .reactor_base import EventStoreReactor

logger = logging.getLogger(__name__)


class FxArrivalsReactor(EventStoreReactor):
    event_type = "FxSwapSettled"
    leader_key = "reactor_fx_arrivals"
    name = "FxArrivals"
    reads_foreign = True  # 87-ES2: the paying network's event is the only place the payer stands
    dedup_disabled = True
    dedup_disabled_reason = "one record is kept per swap, so a repeat changes nothing"
    polling_backstop_initial_lookback_seconds = 10 * 366 * 86400   # no cursor yet: from the oldest copy the store has

    async def handle_event(self, event_data: dict) -> None:
        sender = event_data.get("_foreign_frame_id")
        if not sender:
            return  # this registry's own exchange pays somebody elsewhere
        from .. import database
        from ..services import fx_arrivals
        async with database.AsyncSessionLocal() as db:
            if await fx_arrivals.file_swap(db, event_data, str(sender)):
                logger.info("[Reactor:%s] payer of swap %s written down", self.name, event_data.get("swap_id"))


_instance: Optional[FxArrivalsReactor] = None


async def start() -> None:
    global _instance
    if _instance is None:
        _instance = FxArrivalsReactor()
    await _instance.start()


async def stop() -> None:
    global _instance
    if _instance is not None:
        await _instance.stop()
        _instance = None
