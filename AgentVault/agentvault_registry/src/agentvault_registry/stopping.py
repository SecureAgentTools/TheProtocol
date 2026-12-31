"""The mark a registry sets when it is told to stop, and the waits that sleep on it (DESIGN_90TA, order
gwo_ecb6e5f5e1f0452b315e3ac4).

gunicorn_worker.RegistryServer sets it in the first line of shutdown(), before uvicorn waits for the requests under
way. An endless stream ends on it; a bounded wait answers what it answers at its own time limit, so no caller meets
a new answer. No imports from the package: the worker class loads this module before the application exists.
"""
import asyncio
from typing import Any, Awaitable, Iterable, Optional

_stopping = False
_marks: set = set()


def is_stopping() -> bool:
    return _stopping


def set_stopping() -> None:
    """Set the mark and wake everything that sleeps on it. Call it from the event loop."""
    global _stopping
    _stopping = True
    for mark in list(_marks):
        if not mark.done():
            mark.set_result(None)


def reset_for_tests() -> None:
    global _stopping
    _stopping = False
    _marks.clear()


async def wait(futures: Iterable["asyncio.Future"], timeout: Optional[float] = None) -> set:
    """asyncio.wait for the first of `futures`, the time limit or the mark: the done ones of `futures`, empty when the
    time or the mark came first."""
    futures = set(futures)
    mark = asyncio.get_running_loop().create_future()
    if _stopping:
        mark.set_result(None)
    _marks.add(mark)
    try:
        done, _ = await asyncio.wait(futures | {mark}, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
    finally:
        _marks.discard(mark)
    return done - {mark}


async def sleep(seconds: float) -> bool:
    """Sleep `seconds`, or until the mark: True when the mark is set."""
    await wait((), seconds)
    return _stopping


async def or_stop(awaitable: Awaitable[Any], timeout: Optional[float]) -> Any:
    """The awaitable's result. asyncio.TimeoutError at the time limit and at the mark alike, the awaitable cancelled."""
    task = asyncio.ensure_future(awaitable)
    try:
        if task in await wait({task}, timeout):
            return task.result()
    finally:
        if not task.done():
            task.cancel()
            await asyncio.wait({task})
    raise asyncio.TimeoutError
