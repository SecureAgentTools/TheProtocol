"""V0692 92-SP2: what the program of an owner's sessions reported is kept for 24 hours (services/agent_sessions).

Every five minutes, in the one worker that holds the lock: rows older than 24 hours go, and those of a revoked agent. A read
never shows an older row in between. Its own tables only; nothing moves."""
import asyncio
import logging

from ..database import AsyncSessionLocal as async_session_factory
from ..services import agent_sessions

logger = logging.getLogger(__name__)

NAME = "agent_sessions_clear"
CYCLE_SECONDS = 300

_running = False


async def clear_once() -> int:
    async with async_session_factory() as db:
        gone = await agent_sessions.clear(db)
        await db.commit()
    if gone:
        logger.info("[SESSIONS] cleared %s rows older than a day", gone)
    return gone


async def agent_sessions_clear_loop():
    """Background loop: 5 min cycle, leader-elected."""
    from .leader import try_acquire_leadership
    from . import vitals as _vitals
    global _running
    _running = True
    await _vitals.register(NAME, module=__name__, pattern="hand-rolled", interval_sec=CYCLE_SECONDS, enabled=True)
    while _running:
        try:
            if await try_acquire_leadership(NAME):
                async with _vitals.cycle(NAME):
                    await clear_once()
        except Exception:
            logger.error("[SESSIONS] clearing cycle error", exc_info=True)
        await asyncio.sleep(CYCLE_SECONDS)


def stop_agent_sessions_clear():
    global _running
    _running = False
