"""The registry's ending, after the requests under way (DESIGN_90TA section 2, order gwo_ecb6e5f5e1f0452b315e3ac4).

The jobs and the payments end side by side, each inside its own limit, then the sends still open, then the clients, all
of it inside TOTAL_S. What ends by itself (a PIECE: a handler, a notice, a webhook) gets the jobs' time and is cut only
near its end; what goes round (a loop) is cut at once, so that nothing new begins. A step that raises or hangs stops no
other. It was one await after another with no limit, where one error skipped everything that followed.
"""
import asyncio
import inspect
import logging
import os
import sys
from typing import Any, Callable, Iterable, Set, Tuple

logger = logging.getLogger(__name__)

TOTAL_S = 8.0           # gunicorn allows 30 s from the signal, the requests under way at most 20 (gunicorn_worker.py)
JOBS_S = 3.5
PIECE_MARGIN_S = 0.3    # a piece still running this long before the jobs' limit is cut like the rest
PAYMENTS_S = 5.0        # beside the jobs, their own limit: the queue's own 4.0 s always fit
SENDS_S = 1.5           # the most for waiting, never more than half of what is left: the rest is for the rows
LAST_S = 0.5
JOB_FOLDERS = ("/agentvault_registry/background_tasks/", "/agentvault_registry/tasks/")
# The coroutines that end by themselves, as (file, name). tests/test_clean_stop_90ta.py reads the source: every task
# started with a coroutine of the job folders is named here or is in the test's list of loops.
PIECES = frozenset({
    ("reactor_base.py", "_dispatch"), ("reactor_store.py", "_flush_in_a_moment"),
    ("reactor_cross_frame_initiated.py", "_flush"), ("reactor_helpers.py", "dispatch_webhook_event"),
    ("reactor_helpers.py", "dispatch_webhook_for_agents"), ("push_notify.py", "notify"),
    ("push_notify.py", "notify_agent_owners"), ("push_notify.py", "notify_audience"),
    ("directory_push.py", "push_once"), ("eigentrust_worker.py", "trigger_manual_epoch"),
    ("a2a_payment.py", "_process_settlement_async"), ("fiat_onramp.py", "_process_webhook_event"),
})
# and the tasks a starter holds in a set of its own
HELD = (("agentvault_registry.background_tasks.push_notify", "_NOTICE_TASKS"),
        ("agentvault_registry.routers.guild", "_AFTER_THE_ANSWER"),
        ("agentvault_registry.services.workflows", "_WAKES"))

Step = Tuple[str, Callable[[], Any]]        # a name, and a function that returns None or an awaitable


async def _one(name: str, step: Callable[[], Any]) -> None:
    try:
        out = step()
        if inspect.isawaitable(out):
            await out
    except Exception as exc:  # noqa: BLE001: one step's error must not cost the others
        logger.warning("[ENDING] %s failed: %s: %s", name, type(exc).__name__, exc)


def background_jobs() -> Set["asyncio.Task"]:
    """Every task whose coroutine lies in the job folders. The startup starts about a hundred and the ending had no list
    of them all (the reactors, the Guild's reaper and the sweep of the open sends were missing), so there is no list."""
    me = asyncio.current_task()
    found = set()
    for task in asyncio.all_tasks():
        code = getattr(task.get_coro(), "cr_code", None)
        if task is not me and code is not None and any(f in code.co_filename.replace("\\", "/") for f in JOB_FOLDERS):
            found.add(task)
    return found


def pieces() -> Set["asyncio.Task"]:
    """The tasks under way that end by themselves: known by their coroutine's name, or held in their starter's set."""
    found = set()
    for task in asyncio.all_tasks():
        code = getattr(task.get_coro(), "cr_code", None)
        if code is not None and (os.path.basename(code.co_filename), code.co_name) in PIECES:
            found.add(task)
    for module, held in HELD:
        found.update(getattr(sys.modules.get(module), held, ()))
    found.discard(asyncio.current_task())
    return {task for task in found if not task.done()}


async def side_by_side(steps: Iterable[Step], limit: float) -> None:
    """The stop functions and, beside them, every other job, at most `limit` seconds: a loop is cancelled at once, a
    piece (and what a piece starts) has until PIECE_MARGIN_S before the limit."""
    loop = asyncio.get_running_loop()
    until = loop.time() + limit
    running = {asyncio.ensure_future(_one(name, step)): name for name, step in steps}
    await asyncio.sleep(0)                  # a task created just now takes its first step, and is then known here
    loops = background_jobs() - set(running) - pieces()
    for job in loops:
        job.cancel()
    others = set(running) | loops
    while loop.time() < until - PIECE_MARGIN_S:
        open_now = {task for task in others if not task.done()} | pieces()
        if not open_now:
            return
        await asyncio.wait(open_now, timeout=min(0.05, max(0.0, until - PIECE_MARGIN_S - loop.time())),
                           return_when=asyncio.FIRST_COMPLETED)
    cut = (pieces() | background_jobs()) - set(running)
    for task in cut:
        task.cancel()
    waiting = {task for task in others | cut if not task.done()}
    if not waiting:
        return
    _done, late = await asyncio.wait(waiting, timeout=max(0.0, until - loop.time()))
    for task in late:
        name = running.get(task) or getattr(task.get_coro(), "__qualname__", "a job")
        logger.warning("[ENDING] %s did not end within %.1f s", name, limit)
        task.cancel()


async def in_turn(steps: Iterable[Step], limit: float) -> None:
    """One after the other, inside one limit."""
    loop = asyncio.get_running_loop()
    until = loop.time() + limit
    for name, step in steps:
        task = asyncio.ensure_future(_one(name, step))
        done, _late = await asyncio.wait({task}, timeout=max(0.05, until - loop.time()))
        if not done:
            logger.warning("[ENDING] %s did not end within its %.1f s", name, limit)
            task.cancel()


async def run_ending(jobs: Iterable[Step], payments: Iterable[Step], last: Iterable[Step]) -> None:
    from .event_emitter import finish_open_sends
    loop = asyncio.get_running_loop()
    until = loop.time() + TOTAL_S
    await asyncio.gather(side_by_side(jobs, min(JOBS_S, TOTAL_S)), in_turn(payments, min(PAYMENTS_S, TOTAL_S - LAST_S)))
    # what is left belongs to the background sends and their rows, the clients' time kept back: wait, then cut; what is
    # cut writes its own row
    rest = max(0.0, until - loop.time() - LAST_S)
    wait_s = min(SENDS_S, rest / 2)
    cut, unwritten = await finish_open_sends(wait_s, max(0.3, rest - wait_s))
    if cut:
        logger.warning("[ENDING] %d event send(s) still open were cut; %d of them had not finished their outbox row in time",
                       cut, unwritten)
    await in_turn(last, max(0.1, min(LAST_S, until - loop.time())))
