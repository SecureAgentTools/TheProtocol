"""Background Task: audit-record retention (§LEGALKIT, 2026-09-20).

Privacy Policy § 4.2 promises: "security and API audit records at most 12 months, then deleted or
anonymized". Nothing enforced it (README follow-up F5, open since July); registry-a's oldest row dates
from 2026-05-19, so the sentence would have become false on 2027-05-19 with nothing to notice.

Cycles daily, leader-elected, stamped by vitals. Deletes `security_audit_logs` rows (the table holds both
the security events and the MCP tool invocations, `target_type='mcp_tool'`) whose `timestamp` is older
than the cap, in bounded batches so a year of rows never holds a lock for long.

  AUDIT_RETENTION_ENABLED=true|false          (default true)
  AUDIT_LOG_RETENTION_DAYS=365                (the cap the policy publishes)
  AUDIT_RETENTION_INTERVAL_SECONDS=86400      (daily)
  AUDIT_RETENTION_BATCH=5000                  (rows per DELETE)
  AUDIT_RETENTION_MAX_BATCHES=200             (per cycle; the rest waits for tomorrow, counted)

V0673 73-P4 (design 2 section 3.3, his answer 1): an organization's compliance pack may SHORTEN this for its own records (retention.audit_log_days,
a maximum, never past the cap above): the security audit rows its agents wrote, the rows its active members wrote on the organization, and its
org_compliance_events go on its window (purge_org_windows; read through services/pack_rules, COMPLIANCE_PACKS_MODE); every other row keeps the cap.

V0671 71-A1: the read log of the audit grants (`audit_grant_reads`, every read served under a grant) is an audit record under the same rule, so the
same cycle deletes its rows past the same cap (EXTRA_TABLES; its `read_at` is timezone-aware, so its cutoff is bound aware).
"""
from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Tuple

from sqlalchemy import text

from ..database import get_db_context

logger = logging.getLogger(__name__)

WORKER_ID = "audit_retention_worker"
TABLE = "security_audit_logs"
TIMESTAMP_COLUMN = "timestamp"
# (table, timestamp column, whether the column is timezone-aware): the other audit records under the same 12-month rule
EXTRA_TABLES = (("audit_grant_reads", "read_at", True), ("audit_openings", "requested_at", True),   # V0671 71-A7: sealed openings too
                ("org_card_exports", "at", True))                                                   # V0674 74-X25: the card feed's served-log


def _enabled() -> bool:
    return os.getenv("AUDIT_RETENTION_ENABLED", "true").lower() in ("true", "1", "yes")


def _int(name: str, default: int, floor: int = 1) -> int:
    try:
        return max(floor, int(os.getenv(name, str(default))))
    except (ValueError, TypeError):
        return default


def retention_days() -> int:
    return _int("AUDIT_LOG_RETENTION_DAYS", 365)


def purge_statement_for(table: str, column: str):
    """The same bounded DELETE for another audit table of EXTRA_TABLES (its names are constants of this module, never input)."""
    return text(
        f'DELETE FROM {table} WHERE id IN ('
        f'SELECT id FROM {table} WHERE "{column}" < :cutoff '
        f'ORDER BY "{column}" ASC LIMIT :batch)'
    )


def purge_statement():
    """The one DELETE, bounded by a batch: the test pins its shape, the worker runs it in a loop.

    The subselect picks the oldest rows first so a long backlog drains in order, and the cutoff is
    bound as a parameter (never formatted in), so the cap the policy states is the cap that runs.
    """
    return text(
        f'DELETE FROM {TABLE} WHERE id IN ('
        f'SELECT id FROM {TABLE} WHERE "{TIMESTAMP_COLUMN}" < :cutoff '
        f'ORDER BY "{TIMESTAMP_COLUMN}" ASC LIMIT :batch)'
    )


def cutoff_for(now: Optional[datetime] = None, days: Optional[int] = None) -> datetime:
    """The cutoff in the COLUMN's shape. `security_audit_logs.timestamp` is `timestamp without time zone` (UTC by
    convention, written naive), and asyncpg refuses to bind an aware datetime into it: the first V0412 cycle on EU
    died on `can't subtract offset-naive and offset-aware datetimes` and the cap stayed unenforced. UTC is the clock,
    naive is the wire shape; a test pins this to the model's column so a future `timezone=True` moves both."""
    base = now or datetime.now(timezone.utc)
    if base.tzinfo is not None:
        base = base.astimezone(timezone.utc).replace(tzinfo=None)
    return base - timedelta(days=days if days is not None else retention_days())


async def purge_once() -> dict:
    """Delete rows past the cap in batches; report what moved and what is left for tomorrow."""
    batch = _int("AUDIT_RETENTION_BATCH", 5000, floor=100)
    max_batches = _int("AUDIT_RETENTION_MAX_BATCHES", 200)
    cutoff = cutoff_for()
    deleted = 0
    batches = 0
    async with get_db_context() as db:
        while batches < max_batches:
            res = await db.execute(purge_statement(), {"cutoff": cutoff, "batch": batch})
            await db.commit()
            n = res.rowcount if res.rowcount is not None and res.rowcount >= 0 else 0
            batches += 1
            deleted += n
            if n < batch:
                break
        remaining = (await db.execute(
            text(f'SELECT count(*) FROM {TABLE} WHERE "{TIMESTAMP_COLUMN}" < :cutoff'),
            {"cutoff": cutoff},
        )).scalar_one()
        extra: dict = {}
        aware_cutoff = cutoff.replace(tzinfo=timezone.utc)
        for table, column, is_aware in EXTRA_TABLES:
            n_table, n_batches = 0, 0
            try:
                while n_batches < max_batches:
                    res = await db.execute(purge_statement_for(table, column),
                                           {"cutoff": aware_cutoff if is_aware else cutoff, "batch": batch})
                    await db.commit()
                    n = res.rowcount if res.rowcount is not None and res.rowcount >= 0 else 0
                    n_batches += 1
                    n_table += n
                    if n < batch:
                        break
            except Exception as e:  # noqa: BLE001 — a registry before its migration has no such table: the main purge stands
                await db.rollback()
                logger.warning("[AuditRetentionWorker] %s not purged: %s", table, type(e).__name__)
                n_table = -1
            extra[table] = n_table
        try:  # V0673 73-P4: the organizations' shorter windows, after the cap (a failure here never undoes the cap's work)
            org_windows = await purge_org_windows(db, batch=batch, max_batches=max_batches)
        except Exception as e:  # noqa: BLE001
            await db.rollback()
            logger.warning("[AuditRetentionWorker] organization windows not purged: %s", type(e).__name__)
            org_windows = {"error": type(e).__name__}
    return {"deleted": deleted, "batches": batches, "remaining_past_cap": int(remaining or 0),
            "retention_days": retention_days(), "cutoff": cutoff.isoformat(), "also_deleted": extra, "org_windows": org_windows}


# V0673 73-P4: the rows that are an organization's own: its agents', and its active members' (as developers, never as platform admins: an
# admin's act on the organization is the frame's record and keeps the cap) on the organization itself
ORG_ROWS = ('"timestamp" < :cutoff AND ((actor_type = \'agent\' AND lower(actor_id) = ANY(:dids)) '
            'OR (target_type = \'organization\' AND target_id = :org AND actor_type IN (\'dev\', \'developer\') '
            'AND actor_id = ANY(:members)))')


def org_purge_statement():
    """The same bounded DELETE, for one organization's own rows past its pack's window (the test pins its shape)."""
    return text(f'DELETE FROM {TABLE} WHERE id IN (SELECT id FROM {TABLE} WHERE {ORG_ROWS} ORDER BY "{TIMESTAMP_COLUMN}" ASC LIMIT :batch)')


# V0674 74-RB: the organization's own tables its window also covers, (table, its timezone-aware time column, the summary's key). Each is keyed
# by org_id and indexed on (org_id, time) and has an id; the names are constants of this module, never input.
ORG_TABLES = (("org_compliance_events", "at", "events"),
              ("org_card_exports", "at", "exports"))      # V0674 74-X25: the card feed's served-log, in the same batches (74-RB)


def org_table_purge_statement(table: str, column: str):
    """The same bounded DELETE for one organization's rows of an ORG_TABLES table past its window, oldest first."""
    return text(f'DELETE FROM {table} WHERE id IN (SELECT id FROM {table} WHERE org_id = :o AND "{column}" < :cutoff '
                f'ORDER BY "{column}" ASC LIMIT :batch)')


async def capped_delete(db, statement, params: Dict[str, Any], *, batch: int, max_batches: int) -> Tuple[int, bool]:
    """V0674 74-RB: one bounded DELETE run in batches, each its own short transaction, at most max_batches a run. Answers (rows deleted, whether
    the cap stopped it: the next run continues where this one stopped)."""
    deleted, batches = 0, 0
    while batches < max_batches:
        res = await db.execute(statement, {**params, "batch": batch})
        await db.commit()
        n = res.rowcount if res.rowcount is not None and res.rowcount >= 0 else 0
        deleted += n
        batches += 1
        if n < batch:
            return deleted, False
    return deleted, True


async def purge_org_windows(db, *, now: Optional[datetime] = None, batch: int = 5000, max_batches: int = 200) -> dict:
    """Each organization whose pack keeps its audit records shorter than the cap: enforce deletes its own rows past its window, shadow counts
    them. {org_id: {mode, days, pack, audit, events}}; a window at or past the cap is the cap's work and is left to it.
    V0674 74-RB: every delete runs in bounded batches, one short transaction each, at most max_batches a run (capped_delete); a run that stopped
    at the cap names which of its deletes did (`capped`) and the next run continues them. Shadow counts every row past the window, uncapped."""
    from ..services import pack_rules
    out: dict = {}
    cap = retention_days()
    for w in await pack_rules.audit_windows(db):
        if w["days"] >= cap:
            continue
        cutoff = cutoff_for(now, w["days"])
        org = w["org_id"]
        dids = [str(r[0]).lower() for r in (await db.execute(
            text("SELECT did FROM agents WHERE organization_id = :o"), {"o": org})).all()]
        members = [str(r[0]) for r in (await db.execute(
            text("SELECT developer_id FROM organization_members WHERE organization_id = :o AND is_active = true"), {"o": org})).all()]
        p = {"cutoff": cutoff, "dids": dids, "org": org, "members": members}
        aware = {"o": org, "cutoff": cutoff.replace(tzinfo=timezone.utc)}
        if w["mode"] != "enforce":
            row: Dict[str, Any] = {"mode": "shadow", "days": w["days"], "pack": w["pack"],
                                   "audit": int((await db.execute(text(f"SELECT count(*) FROM {TABLE} WHERE {ORG_ROWS}"), p)).scalar_one() or 0)}
            for table, column, key in ORG_TABLES:
                row[key] = int((await db.execute(text(f'SELECT count(*) FROM {table} WHERE org_id = :o AND "{column}" < :cutoff'),
                                                 aware)).scalar_one() or 0)
            out[org] = row
            logger.warning("[AuditRetentionWorker] would delete org=%s days=%d %s (shadow)", org, w["days"],
                           " ".join(f"{k}={row[k]}" for k in row if k not in ("mode", "days", "pack")))
            continue
        row = {"mode": "enforce", "days": w["days"], "pack": w["pack"]}
        capped = []
        row["audit"], hit = await capped_delete(db, org_purge_statement(), p, batch=batch, max_batches=max_batches)
        if hit:
            capped.append("audit")
        for table, column, key in ORG_TABLES:
            row[key], hit = await capped_delete(db, org_table_purge_statement(table, column), aware, batch=batch, max_batches=max_batches)
            if hit:
                capped.append(key)
        if capped:
            row["capped"] = capped
            logger.warning("[AuditRetentionWorker] org=%s stopped at the per-run cap (%d batches of %d) for %s: the next run continues",
                           org, max_batches, batch, ", ".join(capped))
        out[org] = row
    return out


class AuditRetentionWorker:
    def __init__(self) -> None:
        self.task: Optional[asyncio.Task] = None
        self.running = False

    async def run_forever(self) -> None:
        interval = _int("AUDIT_RETENTION_INTERVAL_SECONDS", 86400, floor=60)
        enabled = _enabled()
        logger.info("[AuditRetentionWorker] Started (interval=%ds, enabled=%s, cap=%dd)",
                    interval, enabled, retention_days())
        self.running = True
        if not enabled:
            logger.info("[AuditRetentionWorker] Disabled by env; exiting loop.")
            self.running = False
            return
        from .leader import try_acquire_leadership
        from . import vitals as _vitals
        await _vitals.register(WORKER_ID, module=__name__, pattern="hand-rolled",
                               interval_sec=interval, enabled=True)
        while self.running:
            try:
                if not await try_acquire_leadership(WORKER_ID):
                    await asyncio.sleep(interval)
                    continue
                async with _vitals.cycle(WORKER_ID) as ctx:
                    summary = await purge_once()
                    ctx.note(**summary)
                    if summary["remaining_past_cap"]:
                        # Not a failure of the cycle, but a fact the operator must see: the cap is not
                        # yet true on this frame, and it will be tomorrow only if the backlog shrinks.
                        logger.warning("[AuditRetentionWorker] %d rows still past the cap after %d batches",
                                       summary["remaining_past_cap"], summary["batches"])
                    logger.info("[AuditRetentionWorker] cycle: %s", summary)
            except asyncio.CancelledError:
                break
            except Exception as exc:  # vitals stamps the failure; the loop survives
                logger.error("[AuditRetentionWorker] Unexpected error: %s", exc, exc_info=True)
            try:
                await asyncio.sleep(interval)
            except asyncio.CancelledError:
                break
        logger.info("[AuditRetentionWorker] Stopped.")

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


_worker: Optional[AuditRetentionWorker] = None


def get_audit_retention_worker() -> AuditRetentionWorker:
    global _worker
    if _worker is None:
        _worker = AuditRetentionWorker()
    return _worker


async def start_audit_retention_worker() -> None:
    await get_audit_retention_worker().start()


async def stop_audit_retention_worker() -> None:
    await get_audit_retention_worker().stop()
