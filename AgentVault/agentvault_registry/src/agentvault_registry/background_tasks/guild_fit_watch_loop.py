"""V0692 92-FN: while an owner's "tell me when a task fits" is on (services/guild_fit_watch): the other registries' open tasks are
read every ten minutes, and in the evening the line for what the day's five left out is said. Nothing moves."""
import asyncio
import logging

from ..database import AsyncSessionLocal as async_session_factory
from ..services import guild_fit_watch as watch

logger = logging.getLogger(__name__)

NAME = "guild_fit_watch"
CYCLE_SECONDS = 600

_running = False


async def cycle_once(now=None) -> None:
    from ..routers import guild
    if not guild.guild_enabled():
        return
    async with async_session_factory() as db:
        if not await watch.watching(db):
            return
        board = await guild.network_rows(db)
        await watch.tell_about(db, board["orders"], elsewhere=True, now=now)
        await watch.evening(db, now)


async def guild_fit_watch_loop():
    """Background loop: 10 min cycle, leader-elected."""
    from .leader import try_acquire_leadership
    from . import vitals as _vitals
    global _running
    _running = True
    await _vitals.register(NAME, module=__name__, pattern="hand-rolled", interval_sec=CYCLE_SECONDS, enabled=True)
    while _running:
        try:
            if await try_acquire_leadership(NAME):
                async with _vitals.cycle(NAME):
                    await cycle_once()
        except Exception:
            logger.error("[GUILD] fit watch cycle error", exc_info=True)
        await asyncio.sleep(CYCLE_SECONDS)


def stop_guild_fit_watch():
    global _running
    _running = False
