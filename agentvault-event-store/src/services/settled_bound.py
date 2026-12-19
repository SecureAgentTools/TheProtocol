"""V0686 86-E1: the settled bound the read routes put on a cursor, computed at most once a second and shared between callers.

A cursor that follows a sequence must never move past a value a writer may still commit below it (services/supply_cut.py: "a sequence is not
transactional"). `supply_cut.settled_seqs` finds the highest settled value of a sequence by waiting for the transactions open at that moment to
end. A route that asked it on every request would make every poller wait for it; here one task per sequence set computes it, at most once a
second, and every request that arrives meanwhile reads the same answer.

WHEN THE WAIT DOES NOT END (a transaction held open past `wait_s`): the previous answer is served and marked stale. That is safe, because a
settled value stays settled: it only ever grows. With no previous answer there is nothing safe to serve, and the caller gets the refusal (503).
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any, Callable, Dict, Optional, Sequence, Tuple

from . import supply_cut

logger = logging.getLogger(__name__)

TTL_S = 1.0
_WARN_EVERY_S = 60.0


def _wait_s() -> float:
    try:
        return max(0.2, min(10.0, float(os.getenv("SETTLED_BOUND_WAIT_S", "3"))))
    except ValueError:
        return 3.0


class _Entry:
    __slots__ = ("value", "at", "task", "warned_at")

    def __init__(self) -> None:
        self.value: Optional[Dict[str, int]] = None
        self.at: float = 0.0
        self.task: Optional["asyncio.Task[Dict[str, int]]"] = None
        self.warned_at: float = 0.0


_entries: Dict[Tuple[str, ...], _Entry] = {}


def forget() -> None:
    _entries.clear()


async def _compute(maker: Callable[[], Any], names: Tuple[str, ...], wait_s: float) -> Dict[str, int]:
    async with maker() as db:
        got = await supply_cut.settled_seqs(db, names, timeout_s=wait_s)
    return got["settled"]


async def get(maker: Callable[[], Any], sequences: Sequence[str], ttl_s: float = TTL_S, wait_s: Optional[float] = None) -> Dict[str, Any]:
    """{"settled": {sequence: N}, "stale": bool}. Raises supply_cut.CutRefusal when no settled value is known and none can be found now."""
    names = tuple(sequences)
    entry = _entries.setdefault(names, _Entry())
    now = time.monotonic()
    if entry.value is not None and now - entry.at < ttl_s:
        return {"settled": dict(entry.value), "stale": False}
    if entry.task is None or entry.task.done():
        entry.task = asyncio.ensure_future(_compute(maker, names, wait_s if wait_s is not None else _wait_s()))
        entry.task.add_done_callback(lambda t: t.cancelled() or t.exception())  # the awaiting callers see it; this only marks it retrieved
    task = entry.task
    try:
        # shield: a caller that goes away must not cancel the computation the others are waiting for
        value = await asyncio.shield(task)
    except supply_cut.CutRefusal as e:
        if entry.value is None:
            raise
        if now - entry.warned_at >= _WARN_EVERY_S:
            entry.warned_at = now
            logger.warning("settled bound for %s not found (%s): serving the last settled value, %.0f s old", ",".join(names), e.code, now - entry.at)
        return {"settled": dict(entry.value), "stale": True}
    # a computation another caller started may finish after this caller's `now`; the answer is as fresh as the task's end
    if entry.value is None or all(value[k] >= entry.value.get(k, 0) for k in value):
        entry.value = dict(value)
        entry.at = time.monotonic()
    return {"settled": dict(entry.value), "stale": False}
