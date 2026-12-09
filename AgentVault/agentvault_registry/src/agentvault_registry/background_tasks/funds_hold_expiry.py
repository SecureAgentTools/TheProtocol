"""V0682 82-FH: the funds hold's worker (services/funds_hold).

Every hold ends unless a person renews it, and ending it is this worker's act, never a side effect of a read. Each cycle:
  * ends the holds whose term has passed (the record first, the TEG last);
  * sends again a release the TEG has not confirmed (the money stays held there until it does);
  * tells a hold's placer and the frame's admins 24 hours before it ends, once per term;
  * V0683 83-FF: finds a hold in force here that the TEG no longer has (its payouts keep waiting, its page says so, the
    admins and its placer are told once, urgently; nothing is placed again without a person);
  * every tenth cycle, releases at the TEG a hold this registry placed and never recorded (its record failed and the
    release that should have followed did too);
  * makes again the payouts that waited for a hold and that nothing else drives: an eval bounty's auto-settle and a
    ruling's split (services/funds_hold.redrive_waiting).
Leader-elected like every worker here, so exactly one instance acts. V0683 83-FE: in every mode, FUNDS_HOLD_MODE off
included: a hold placed before the switch went off (or before a rollback) still ends at its term, and its release still
reaches the TEG, which keeps holding the money until it does. Status-only writes: no balance moves, Δ-irrelevant.
"""
import asyncio
import logging

from ..database import AsyncSessionLocal as async_session_factory
from ..services import funds_hold

logger = logging.getLogger(__name__)

NAME = "funds_hold_expiry"
CYCLE_SECONDS = 60
ORPHAN_EVERY = 10

_running = False
_cycles = 0


async def sweep_once() -> dict:
    """One cycle's acts; returns what it did (for the vitals and the tests)."""
    global _cycles
    out = {"expired": 0, "teg_released": 0, "end_alerts": 0, "teg_gone": 0, "orphans_released": 0, "redriven": 0}
    _cycles += 1
    async with async_session_factory() as db:
        out["expired"] = await funds_hold.expire_due(db)
        out["teg_released"] = await funds_hold.resend_teg_releases(db)
        out["end_alerts"] = await funds_hold.send_end_alerts(db)
        out["teg_gone"] = await funds_hold.find_teg_gone(db)
        if _cycles % ORPHAN_EVERY == 1:
            out["orphans_released"] = await funds_hold.release_orphans(db)
        out["redriven"] = sum((await funds_hold.redrive_waiting(db)).values())
    if any(out.values()):
        logger.info("[FUNDS-HOLD] worker: %s", out)
    return out


async def funds_hold_expiry_loop():
    """Background loop: 60 s cycle, leader-elected."""
    from .leader import try_acquire_leadership
    from . import vitals as _vitals
    global _running
    _running = True
    logger.info("[FUNDS-HOLD] expiry worker started (%ds cycle, mode %s)", CYCLE_SECONDS, funds_hold.mode())
    await _vitals.register(NAME, module=__name__, pattern="hand-rolled", interval_sec=CYCLE_SECONDS, enabled=True)
    while _running:
        try:
            if await try_acquire_leadership(NAME):
                async with _vitals.cycle(NAME):
                    await sweep_once()
        except Exception:
            logger.error("[FUNDS-HOLD] expiry cycle error", exc_info=True)
        await asyncio.sleep(CYCLE_SECONDS)


def stop_funds_hold_expiry():
    global _running
    _running = False
