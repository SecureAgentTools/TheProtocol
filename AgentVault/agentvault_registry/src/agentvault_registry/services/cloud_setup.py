"""89-OP: a cloud operator's set-up is marked before its host work, and runs under a lock that ends by itself.

THE MARK: `cloud_stack_dir` and `cloud_port_base` on an application that is not `cloud_hosted` and not torn down say
that a set-up began and did not finish. The console lists it, and a teardown takes it.

RUNNING: a key with an end time, renewed by the worker that sets the operator up or takes it down. A worker that dies
stops renewing, and the key lapses by itself. The key is the stack's (the operator's short name), because two
applications of one name share one stack.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from fastapi import HTTPException
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry import models
from agentvault_registry.background_tasks.leader import get_redis

logger = logging.getLogger(__name__)

SETUP = "setup"
TEARDOWN = "teardown"
TTL_SECONDS = 180        # longer than any step of the socket route that holds the event loop
RENEW_SECONDS = 30

_KEY = "cloud:operator:busy:{}"
_local: Dict[str, Tuple[str, float]] = {}   # only where no Redis is configured (one worker): safe -> (value, ends at)


class StackBusy(Exception):
    """A set-up or a teardown of this stack is running."""

    def __init__(self, kind: str):
        super().__init__(kind)
        self.kind = kind


class BusyUnknown(Exception):
    """Redis is configured and cannot be asked: nothing is started on a guess."""


async def _redis():
    if not os.getenv("REDIS_URL"):
        return None
    client = await get_redis()
    if client is None:
        raise BusyUnknown()
    return client


async def _read(client, safe: str) -> Optional[str]:
    if client is None:
        value, ends = _local.get(safe, (None, 0.0))
        return value if ends > time.monotonic() else None
    return await client.get(_KEY.format(safe))


async def _take(client, safe: str, value: str) -> bool:
    if client is None:
        if await _read(None, safe):
            return False
        _local[safe] = (value, time.monotonic() + TTL_SECONDS)
        return True
    return bool(await client.set(_KEY.format(safe), value, nx=True, ex=TTL_SECONDS))


async def _renew(client, safe: str, value: str) -> None:
    while True:
        await asyncio.sleep(RENEW_SECONDS)
        try:
            if client is None:
                _local[safe] = (value, time.monotonic() + TTL_SECONDS)
            elif await client.get(_KEY.format(safe)) == value:
                await client.expire(_KEY.format(safe), TTL_SECONDS)
            else:
                await client.set(_KEY.format(safe), value, nx=True, ex=TTL_SECONDS)
        except Exception as exc:  # noqa: BLE001 - the next beat tries again; the key has its end time either way
            logger.warning("[CLOUD-SETUP] %s: the running mark could not be renewed (%s)", safe, type(exc).__name__)


async def _release(client, safe: str, value: str) -> None:
    try:
        if client is None:
            if _local.get(safe, ("", 0.0))[0] == value:
                _local.pop(safe, None)
        elif await client.get(_KEY.format(safe)) == value:
            await client.delete(_KEY.format(safe))
    except Exception as exc:  # noqa: BLE001
        logger.warning("[CLOUD-SETUP] %s: the running mark stays for at most %ss (%s)",
                       safe, TTL_SECONDS, type(exc).__name__)


async def running_kind(safe: str) -> Optional[str]:
    """SETUP, TEARDOWN or None."""
    value = await _read(await _redis(), safe)
    return value.split(":", 1)[0] if value else None


@contextlib.asynccontextmanager
async def stack_busy(safe: str, kind: str):
    """Hold the stack while it is set up or taken down; StackBusy when another holds it."""
    client = await _redis()
    value = f"{kind}:{uuid.uuid4().hex}"
    if not await _take(client, safe, value):
        current = await _read(client, safe)
        raise StackBusy((current or SETUP).split(":", 1)[0])
    beat = asyncio.create_task(_renew(client, safe, value))
    try:
        yield
    finally:
        beat.cancel()
        await _release(client, safe, value)


def refusal(exc: Exception) -> HTTPException:
    """The answer to a set-up or a teardown that may not start now."""
    if isinstance(exc, BusyUnknown):
        return HTTPException(503, "Whether this operator is being set up cannot be read (Redis does not answer). "
                                  "Nothing was started.")
    if exc.kind == TEARDOWN:
        return HTTPException(409, "This operator is being taken down. Try again when that has ended.")
    return HTTPException(409, "A set-up of this operator is running. Try again when it has ended.")


def failed_label(application: Any, safe: str) -> str:
    """What a failed set-up answers: whether anything is left that a teardown takes."""
    if unfinished(application):
        return (f"Provisioning failed after cloud-op-{safe} was partly set up. An administrator can take it down "
                f"from the cloud operator list")
    return "Provisioning failed"


# ── The mark ─────────────────────────────────────────────────────────────

_MARKED = ("cloud_stack_dir", "cloud_port_base", "cloud_hosted", "cloud_torn_down_at")


def unfinished(application: Any) -> bool:
    """A set-up that began and did not finish, not torn down."""
    return bool(application.cloud_stack_dir) and not application.cloud_hosted and not application.cloud_torn_down_at


def holds_stack_clause():
    """SQL: hosted or set up so far, and not torn down."""
    app = models.OperatorApplication
    return and_(app.cloud_torn_down_at.is_(None), or_(app.cloud_hosted.is_(True), app.cloud_stack_dir.isnot(None)))


async def mark_started(db: AsyncSession, application: Any, stack_dir: str, port_base: int) -> List[tuple]:
    """Mark the application before its host work, and commit. An unfinished mark another application holds on the
    same stack moves here. Returns what was there, for restore()."""
    app = models.OperatorApplication
    others = (await db.execute(select(app).where(
        app.id != application.id, app.cloud_stack_dir == stack_dir,
        app.cloud_hosted.isnot(True), app.cloud_torn_down_at.is_(None)))).scalars().all()
    before = [(row, {key: getattr(row, key) for key in _MARKED}) for row in (application, *others)]
    for row in others:
        row.cloud_stack_dir = None
        row.cloud_port_base = None
    application.cloud_stack_dir = stack_dir
    application.cloud_port_base = port_base
    application.cloud_hosted = False
    application.cloud_torn_down_at = None
    await db.commit()
    return before


async def restore(db: AsyncSession, before: List[tuple]) -> None:
    """Nothing was done after all: put back what mark_started changed."""
    for row, values in before:
        for key, value in values.items():
            setattr(row, key, value)
    await db.commit()


async def runs_elsewhere(db: AsyncSession, application: Any, safe: str) -> bool:
    """Another application's operator is hosted in this application's stack."""
    from agentvault_registry.services.cloud_provisioner import _safe_name
    app = models.OperatorApplication
    rows = await db.execute(select(app.name, app.cloud_stack_dir).where(
        app.id != application.id, app.cloud_hosted.is_(True), app.cloud_torn_down_at.is_(None)))
    return any((stack_dir and stack_dir == application.cloud_stack_dir) or _safe_name(name or "") == safe
               for name, stack_dir in rows.all())
