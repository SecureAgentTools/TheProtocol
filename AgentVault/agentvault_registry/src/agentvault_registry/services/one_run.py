"""One run at a time, across the registry's workers, of an act that reads what is missing and then moves it (92-UK2): two
runs at once both read the same gap and both close it."""
from __future__ import annotations

import contextlib
import logging
from typing import AsyncIterator

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)


@contextlib.asynccontextmanager
async def one_run(db: AsyncSession, name: str) -> AsyncIterator[bool]:
    """True for the only run of `name` at this moment, False while another one is going. The lock lives in a session of its
    own, so the act's commits do not end it; that session stays idle in its transaction for the whole run, so the database's
    idle timeout is off for it."""
    if not isinstance(db, AsyncSession):     # a test's stand-in session: no database to hold a lock in
        yield True
        return
    side = AsyncSession(bind=db.bind)
    try:
        await side.execute(text("SET LOCAL idle_in_transaction_session_timeout = 0"))
        yield bool((await side.execute(text("SELECT pg_try_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": name})).scalar())
    finally:
        try:
            await side.close()
        except Exception as e:  # noqa: BLE001  the lock ends with its connection; the act's own answer stands
            logger.warning("[one-run %s] the lock's session did not close cleanly: %s", name, type(e).__name__)
