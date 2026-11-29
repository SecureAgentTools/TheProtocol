"""Background Task: agent_requests rolled up and pruned (V0677 77-HB7, DESIGN_2026-11-25_AGENT_REACHABILITY.md).

Every agent call writes a row into `agent_requests` (middleware/metrics_collector.py), and nothing ever removed one: EU held
4.2 million rows (1.28 GB) on 2026-11-28, about 100,000 a day, since 2026-09-07. This worker, hourly and leader-elected:

1. ROLLS UP each whole UTC day into `agent_daily_stats` (one row per agent and day: requests, successes, errors, the mean
   response time, the distinct endpoints), in day order, the last rolled day again each cycle (its late rows), the rest
   never. An upsert on (agent_id, date), so a second run changes nothing. The rollup is kept; nothing here deletes from it.
2. PRUNES, only while AGENT_REQUESTS_PRUNE_ENABLED is set (off by default: it deletes production rows), `agent_requests`
   rows older than AGENT_REQUESTS_RETENTION_DAYS (31: every window the metrics answer reads row by
   row, the 30-day one included, keeps all its rows), and only rows of days the rollup has passed: the cutoff is never later
   than the start of the newest rolled day, so a day is never pruned before it is rolled (a backlog drains in order). In
   bounded batches (one short transaction each) under a cap per cycle; what the cap leaves is counted and said.

What a reading needs stays: `agent_metrics` (one cumulative row per agent: the totals, the success rate, the last request)
is neither rolled nor pruned; the hour and minute windows of /metrics/agent-activity and /metrics/network-health and the
1h to 30d windows of /agent-metrics read rows inside the retention. Only the `all` window of /agent-metrics reads fewer rows
than before (its trend over the retained days); its totals come from agent_metrics as always.

  AGENT_REQUEST_ROLLUP_ENABLED=true|false        (default true: the worker and its rollup)
  AGENT_REQUESTS_PRUNE_ENABLED=true|false        (default FALSE: the prune deletes production rows, about 1.68 million on EU
                                                 the first day; it is turned on by a card, the sandbox first)
  AGENT_REQUESTS_RETENTION_DAYS=31               (floor 8: the week's reading and today always keep their rows)
  AGENT_REQUEST_ROLLUP_INTERVAL_SECONDS=3600
  AGENT_REQUEST_ROLLUP_DAYS_PER_CYCLE=14         (days rolled per cycle; a backlog catches up across cycles)
  AGENT_REQUEST_PRUNE_BATCH=5000                 (rows per DELETE)
  AGENT_REQUEST_PRUNE_MAX_BATCHES=100            (DELETEs per cycle; the rest waits for the next cycle, counted)
"""
from __future__ import annotations

import asyncio
import logging
import os
from datetime import date, datetime, time, timedelta, timezone
from typing import Optional

from sqlalchemy import text

from ..database import get_db_context

logger = logging.getLogger(__name__)

WORKER_ID = "agent_request_rollup"
RETENTION_FLOOR_DAYS = 8

try:  # metrics are best-effort
    from prometheus_client import Counter

    _PRUNED = Counter("agent_requests_pruned_total", "agent_requests rows deleted past the retention, after their day was rolled up")
    _ROLLED = Counter("agent_daily_stats_upserted_total", "agent_daily_stats rows written by the rollup (one per agent and day)")
except Exception:  # pragma: no cover
    _PRUNED = _ROLLED = None


def _int(name: str, default: int, floor: int = 1) -> int:
    try:
        v = int(os.getenv(name, "") or default)
    except ValueError:
        v = default
    return max(floor, v)


def enabled() -> bool:
    return (os.getenv("AGENT_REQUEST_ROLLUP_ENABLED", "true") or "true").strip().lower() in ("true", "1", "yes", "on")


def prune_enabled() -> bool:
    """The prune runs only when AGENT_REQUESTS_PRUNE_ENABLED says so; unset, or any other word, reads off."""
    return (os.getenv("AGENT_REQUESTS_PRUNE_ENABLED", "") or "").strip().lower() in ("true", "1", "yes", "on")


def retention_days() -> int:
    """The raw rows' retention in days, never under the floor (a lower value reads as the floor)."""
    return _int("AGENT_REQUESTS_RETENTION_DAYS", 31, floor=RETENTION_FLOOR_DAYS)


def day_start(d: date) -> datetime:
    return datetime.combine(d, time(0), tzinfo=timezone.utc)


def utc_today(now: Optional[datetime] = None) -> date:
    return (now or datetime.now(timezone.utc)).astimezone(timezone.utc).date()


ROLLUP_SQL = text("""
INSERT INTO agent_daily_stats (agent_id, date, requests_count, success_count, error_count, avg_response_time_ms,
                               unique_endpoints, created_at)
SELECT agent_id, (created_at AT TIME ZONE 'UTC')::date, count(*), count(*) FILTER (WHERE status_code < 400),
       count(*) FILTER (WHERE status_code >= 400), COALESCE(avg(response_time_ms), 0), count(DISTINCT endpoint), now()
  FROM agent_requests
 WHERE created_at >= :d0 AND created_at < :d1
 GROUP BY agent_id, (created_at AT TIME ZONE 'UTC')::date
ON CONFLICT (agent_id, date) DO UPDATE SET
       requests_count = EXCLUDED.requests_count, success_count = EXCLUDED.success_count,
       error_count = EXCLUDED.error_count, avg_response_time_ms = EXCLUDED.avg_response_time_ms,
       unique_endpoints = EXCLUDED.unique_endpoints
""")

PRUNE_SQL = text("""
DELETE FROM agent_requests WHERE id IN (
  SELECT id FROM agent_requests WHERE created_at < :cutoff ORDER BY created_at ASC LIMIT :batch)
""")


async def rollup_once(db, today: date) -> dict:
    """Roll whole UTC days before `today` into agent_daily_stats, in order: from the newest rolled day (again) or the oldest
    row's day, at most DAYS_PER_CYCLE days. Returns the range rolled and the rows written."""
    newest = (await db.execute(text("SELECT max(date) FROM agent_daily_stats"))).scalar_one()
    if newest is None:
        oldest = (await db.execute(text("SELECT min(created_at) FROM agent_requests"))).scalar_one()
        if oldest is None:
            return {"rolled_from": None, "rolled_to": None, "rows": 0}
        start = oldest.astimezone(timezone.utc).date()
    else:
        start = newest
    span = timedelta(days=_int("AGENT_REQUEST_ROLLUP_DAYS_PER_CYCLE", 14))
    end = start + span                                                                             # exclusive
    # A quiet stretch longer than the span (no rows at all) must not hold the rollup at `start` forever: the range reaches
    # past it to the next day that has rows, and a span beyond that.
    nxt = (await db.execute(text("SELECT min(created_at) FROM agent_requests WHERE created_at >= :d"),
                            {"d": day_start(start + timedelta(days=1))})).scalar_one()
    if nxt is not None:
        end = max(end, nxt.astimezone(timezone.utc).date() + span)
    end = min(today, end)
    if start >= end:
        return {"rolled_from": None, "rolled_to": None, "rows": 0}
    res = await db.execute(ROLLUP_SQL, {"d0": day_start(start), "d1": day_start(end)})
    await db.commit()
    n = res.rowcount if res.rowcount is not None and res.rowcount >= 0 else 0
    if _ROLLED is not None and n:
        _ROLLED.inc(n)
    return {"rolled_from": start.isoformat(), "rolled_to": (end - timedelta(days=1)).isoformat(), "rows": n}


async def prune_cutoff(db, today: date) -> Optional[datetime]:
    """The time before which rows may go: the retention's cutoff, never later than the start of the newest rolled day (a day
    not yet rolled, and the newest rolled day itself, which the next cycle rolls again, keep their rows). None: nothing
    rolled yet, so nothing may go."""
    newest = (await db.execute(text("SELECT max(date) FROM agent_daily_stats"))).scalar_one()
    if newest is None:
        return None
    return min(day_start(today - timedelta(days=retention_days())), day_start(newest))


async def prune_once(db, today: date) -> dict:
    cutoff = await prune_cutoff(db, today)
    if cutoff is None:
        return {"cutoff": None, "deleted": 0, "batches": 0, "remaining_past_cutoff": 0}
    batch = _int("AGENT_REQUEST_PRUNE_BATCH", 5000, floor=10)
    max_batches = _int("AGENT_REQUEST_PRUNE_MAX_BATCHES", 100)
    deleted = batches = 0
    while batches < max_batches:
        res = await db.execute(PRUNE_SQL, {"cutoff": cutoff, "batch": batch})
        await db.commit()
        n = res.rowcount if res.rowcount is not None and res.rowcount >= 0 else 0
        batches += 1
        deleted += n
        if _PRUNED is not None and n:
            _PRUNED.inc(n)
        if n < batch:
            break
    remaining = (await db.execute(text("SELECT count(*) FROM agent_requests WHERE created_at < :cutoff"),
                                  {"cutoff": cutoff})).scalar_one()
    return {"cutoff": cutoff.isoformat(), "deleted": deleted, "batches": batches, "remaining_past_cutoff": int(remaining or 0)}


async def cycle_once(now: Optional[datetime] = None, db=None) -> dict:
    """One cycle: the rollup, then the prune. `db`: a session (the tests'), else the registry's own."""
    today = utc_today(now)

    async def run(s):
        rolled = await rollup_once(s, today)
        if prune_enabled():
            pruned = await prune_once(s, today)
        else:   # off unless set: nothing is deleted, and nothing is counted as if it were
            pruned = {"enabled": False, "cutoff": None, "deleted": 0, "batches": 0, "remaining_past_cutoff": 0}
        return {"today": today.isoformat(), "retention_days": retention_days(), "rollup": rolled, "prune": pruned}
    if db is not None:
        return await run(db)
    async with get_db_context() as s:
        return await run(s)


class AgentRequestRollupWorker:
    def __init__(self) -> None:
        self.task: Optional[asyncio.Task] = None
        self.running = False

    async def run_forever(self) -> None:
        interval = _int("AGENT_REQUEST_ROLLUP_INTERVAL_SECONDS", 3600, floor=60)
        on = enabled()
        logger.info("[AgentRequestRollup] Started (interval=%ds, enabled=%s, prune=%s, retention=%dd)", interval, on,
                    prune_enabled(), retention_days())
        if not on:
            logger.info("[AgentRequestRollup] Disabled by env; exiting loop.")
            return
        from .leader import try_acquire_leadership
        from . import vitals as _vitals
        await _vitals.register(WORKER_ID, module=__name__, pattern="hand-rolled", interval_sec=interval, enabled=True)
        self.running = True
        while self.running:
            try:
                if await try_acquire_leadership(WORKER_ID):
                    async with _vitals.cycle(WORKER_ID) as ctx:
                        summary = await cycle_once()
                        ctx.note(**{"rolled": summary["rollup"]["rows"], "pruned": summary["prune"]["deleted"],
                                    "remaining": summary["prune"]["remaining_past_cutoff"]})
                        if summary["prune"]["remaining_past_cutoff"]:
                            logger.warning("[AgentRequestRollup] %d rows still past the cutoff after %d batches",
                                           summary["prune"]["remaining_past_cutoff"], summary["prune"]["batches"])
                        logger.info("[AgentRequestRollup] cycle: %s", summary)
            except asyncio.CancelledError:
                break
            except Exception as exc:  # vitals stamps the failure; the loop survives
                logger.error("[AgentRequestRollup] Unexpected error: %s", exc, exc_info=True)
            try:
                await asyncio.sleep(interval)
            except asyncio.CancelledError:
                break
        logger.info("[AgentRequestRollup] Stopped.")

    async def start(self) -> None:
        if self.task and not self.task.done():
            return
        self.task = asyncio.create_task(self.run_forever())

    async def stop(self) -> None:
        self.running = False
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
            self.task = None


_worker: Optional[AgentRequestRollupWorker] = None


def get_agent_request_rollup_worker() -> AgentRequestRollupWorker:
    global _worker
    if _worker is None:
        _worker = AgentRequestRollupWorker()
    return _worker


async def start_agent_request_rollup_worker() -> None:
    await get_agent_request_rollup_worker().start()


async def stop_agent_request_rollup_worker() -> None:
    await get_agent_request_rollup_worker().stop()
