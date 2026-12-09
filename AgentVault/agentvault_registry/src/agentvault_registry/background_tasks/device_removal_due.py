"""V0683 83-DW: the waiting device removals' worker (services/device_removal).

A removal no enrolled device confirmed waits 24 hours; carrying it out when its time comes is this worker's act, never
a side effect of a read. Each cycle carries out every removal whose time has come (a revoked key, or the row removed
with the key it was paired with) and tells each account what was removed. V0683 83-DX: it then mails again, with a fresh
link, each waiting removal whose notice mail has not gone out once its retry time has come. Leader-elected like every
worker here, so exactly one instance acts. Status-only writes on device rows: no balance moves, Δ-irrelevant.
"""
import asyncio
import logging

from ..database import AsyncSessionLocal as async_session_factory
from ..services import device_removal

logger = logging.getLogger(__name__)

NAME = "device_removal_due"
CYCLE_SECONDS = 60

_running = False


async def sweep_once() -> dict:
    """One cycle's acts; returns what it did (for the vitals and the tests)."""
    async with async_session_factory() as db:
        done = await device_removal.carry_out_due(db)
        await db.commit()
    by_account: dict = {}
    for d in done:
        by_account.setdefault((d["developer_id"], d.get("id")), []).append(d.get("label"))
    for (dev_id, rid), labels in by_account.items():
        device_removal.announce_done(dev_id, rid, labels)
    if done:
        logger.info("[DEVICE-REMOVAL] carried out %d waiting removal(s) on %d account(s)", len(done),
                    len({k[0] for k in by_account}))
    async with async_session_factory() as db:
        mailed = await device_removal.resend_unmailed(db)
    if mailed:
        logger.info("[DEVICE-REMOVAL] the mail of %d waiting removal(s) sent again: %s", len(mailed),
                    ", ".join(f"{m['removal_id']} {m['outcome']}" for m in mailed))
    return {"carried_out": len(done), "mailed_again": len(mailed)}


async def device_removal_due_loop():
    """Background loop: 60 s cycle, leader-elected."""
    from .leader import try_acquire_leadership
    from . import vitals as _vitals
    global _running
    _running = True
    logger.info("[DEVICE-REMOVAL] worker started (%ds cycle)", CYCLE_SECONDS)
    await _vitals.register(NAME, module=__name__, pattern="hand-rolled", interval_sec=CYCLE_SECONDS, enabled=True)
    while _running:
        try:
            if await try_acquire_leadership(NAME):
                async with _vitals.cycle(NAME):
                    await sweep_once()
        except Exception:
            logger.error("[DEVICE-REMOVAL] cycle error", exc_info=True)
        await asyncio.sleep(CYCLE_SECONDS)


def stop_device_removal_due():
    global _running
    _running = False
