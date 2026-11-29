"""V0674 74-X4 (design 3, section 3.4): the worker that sends this registry's signed "my card changed" ping (services/directory_ping.run_cycle).

Started only when DIRECTORY_CARD_PING_ENABLED is on at boot (main.py): an env switch, so a change needs a recreate either way. Each check
(DIRECTORY_CARD_PING_CHECK_SECONDS, default 30, at least 10) the leader reads the card's epoch from the builder's cheap path (one singleton
row and the active policy) and pings every configured index it has changed for, one ping a minute per index. The per-index state lives in
this process; a leadership move takes a fresh baseline and the index's cadence covers the gap.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time

logger = logging.getLogger(__name__)

WORKER_ID = "directory_card_ping_worker"
_running = False


def check_seconds() -> int:
    try:
        return max(10, int(os.getenv("DIRECTORY_CARD_PING_CHECK_SECONDS", "30")))
    except ValueError:
        return 30


async def directory_card_ping_loop() -> None:
    from .leader import try_acquire_leadership
    from . import vitals as _vitals
    from ..database import AsyncSessionLocal
    from ..services import directory_ping
    global _running
    _running = True
    interval = check_seconds()
    state: dict = {}
    logger.info("[directory-ping] card ping worker started (%ds check)", interval)
    await _vitals.register(WORKER_ID, module=__name__, pattern="hand-rolled", interval_sec=interval, enabled=True)
    while _running:
        try:
            if await try_acquire_leadership(WORKER_ID):
                async with _vitals.cycle(WORKER_ID) as ctx:
                    async with AsyncSessionLocal() as db:
                        out = await directory_ping.run_cycle(db, state=state, now=time.time())
                    ctx.note(sent=len(out.get("sent") or []), held=len(out.get("held") or []), failed=len(out.get("failed") or []))
                if out.get("sent") or out.get("failed"):
                    logger.info("[directory-ping] epoch %s: sent %s, held %s, failed %s", out.get("card_etag"), out.get("sent"),
                                out.get("held"), out.get("failed"))
            else:
                state.clear()          # not the leader: the next leadership starts from a fresh baseline
        except asyncio.CancelledError:
            break
        except Exception:  # vitals stamps the failure; the loop survives
            logger.error("[directory-ping] cycle error", exc_info=True)
        try:
            await asyncio.sleep(interval)
        except asyncio.CancelledError:
            break


def stop_directory_card_ping_worker() -> None:
    global _running
    _running = False
