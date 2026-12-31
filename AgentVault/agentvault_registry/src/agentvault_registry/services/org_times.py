"""Since when an agent belongs to an organization (V0691 91-AO).

The database writes the list itself (migration 0364: models.AgentOrganizationTime). Here: the one question for whoever needs it, and
the one step after the start that writes into a first row the day the organization's own record names.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import select, update

from .. import models

logger = logging.getLogger(__name__)

T = models.AgentOrganizationTime
Span = Tuple[Optional[dt.datetime], Optional[dt.datetime]]     # (from, until); None: before the list began / still there


def aware(when: Any) -> Optional[dt.datetime]:
    """A time of the database or of the event store (ISO, with or without a zone) as one with a zone; None stays None."""
    if when is None or when == "":
        return None
    if isinstance(when, str):
        when = dt.datetime.fromisoformat(when.replace("Z", "+00:00"))
    return when if when.tzinfo else when.replace(tzinfo=dt.timezone.utc)


def holds(spans: List[Span], at: Optional[dt.datetime]) -> bool:
    """Whether one of the spans holds this moment; a moment that is not known is held by none."""
    return at is not None and any((since is None or since <= at) and (until is None or at < until) for since, until in spans)


async def agents_of_organization(db: Any, organization_id: str, start: Optional[dt.datetime] = None,
                                 end: Optional[dt.datetime] = None) -> Dict[str, List[Span]]:
    """Which agents belonged to this organization between two moments, and from when to when: for each agent its spans that touch
    [start, end] (None: open that way)."""
    rows = (await db.execute(select(T.agent_did, T.since, T.until).where(T.organization_id == organization_id))).all()
    start, end = aware(start), aware(end)
    found: Dict[str, List[Span]] = {}
    for did, since, until in rows:
        since, until = aware(since), aware(until)
        if (start is not None and until is not None and until <= start) or (end is not None and since is not None and since > end):
            continue
        found.setdefault(did, []).append((since, until))
    return found


# ── the day the record names, once, after the start ──────────────────────────────────────────────

EVENT = "OrganizationAgentAssigned"
WINDOW = dt.timedelta(days=31)          # the store's widest search
WINDOWS = 24                            # how far back it is read: two years
PAGE = 1000


async def _assigned(organization_id: str, wanted: set, now: dt.datetime) -> Optional[Dict[str, dt.datetime]]:
    """The latest day each wanted agent was assigned to the organization, as its record names it; None: the store did not answer. StoreRefused: it refuses this registry."""
    from ..routers import teg_transactions as tt
    found: Dict[str, dt.datetime] = {}
    end = now
    for _ in range(WINDOWS):
        start = end - WINDOW
        offset = 0
        while True:
            body = await tt._es_get("/api/v1/forensics/search", params={
                "start": start.isoformat(), "end": end.isoformat(), "event_type": EVENT, "aggregate_id": str(organization_id),
                "order": "desc", "limit": PAGE, "offset": offset}, tell_refusal=True)
            if not isinstance(body, dict):
                return None
            page = [e for e in (body.get("events") or []) if isinstance(e, dict)]
            for event in page:
                did = (event.get("data") or {}).get("agent_did")
                if (event.get("event_type") == EVENT and str(event.get("aggregate_id")) == str(organization_id) and did in wanted
                        and event.get("timestamp")):
                    when = aware(event["timestamp"])
                    found[did] = max(found.get(did, when), when)
            if len(page) < PAGE:
                break
            offset += PAGE
        if wanted <= set(found):
            break
        end = start
    return found


async def seek_first_days(db: Any, now: Optional[dt.datetime] = None) -> int:
    """Write into the first rows the day the record names, where it is later than the one they have. A row is looked for once; how
    many are still to be looked for is returned (0: done).

    A refusal is an answer too: an operator's store is its parent frame's, which searches only for its own services. The rows
    keep the day they have and count as looked for."""
    from ..routers import teg_transactions as tt
    now = now or dt.datetime.now(dt.timezone.utc)
    rows = (await db.execute(select(T.id, T.agent_did, T.organization_id, T.since)
                             .where(T.first_row.is_(True), T.day_sought.is_(False)))).all()
    await db.commit()
    left = refused = kept = 0
    by_org: Dict[str, list] = {}
    for row in rows:
        by_org.setdefault(row.organization_id, []).append(row)
    for organization_id, of_org in by_org.items():
        found = {}
        if not refused:      # the refusal is about who asks, so one is enough
            try:
                found = await _assigned(organization_id, {r.agent_did for r in of_org}, now)
            except tt.StoreRefused as no:
                refused = no.status
        if refused:
            kept += len(of_org)
        if found is None:
            left += len(of_org)
            continue
        for row in of_org:
            since, named = aware(row.since), found.get(row.agent_did)
            if named is not None and (since is None or named > since):
                since = named
            await db.execute(update(T).where(T.id == row.id, T.day_sought.is_(False)).values(since=since, day_sought=True)
                             .execution_options(synchronize_session=False))
        await db.commit()
    if refused:
        logger.warning("[OrgTimes] the record refuses this registry (%s): %s row(s) keep the day they have", refused, kept)
    return left


async def first_days_once() -> None:
    """After the start: look for the days until every first row was looked for (the store may not answer yet)."""
    from ..database import AsyncSessionLocal
    wait = 60
    while True:
        await asyncio.sleep(wait)
        try:
            from ..background_tasks import vitals
            from ..background_tasks.leader import try_acquire_leadership
            async with AsyncSessionLocal() as db:
                open_row = select(T.id).where(T.first_row.is_(True), T.day_sought.is_(False)).limit(1)
                if (await db.execute(open_row)).first() is None:
                    return
                await db.commit()
                if await try_acquire_leadership("org_times_first_days"):
                    async with vitals.cycle("org_times_first_days") as turn:      # a pass that leaves rows is not a healthy one
                        left = await seek_first_days(db)
                        turn.note(rows_left=left)
                        if left:
                            turn.fail(f"the record did not answer for {left} row(s)")
                    if not left:
                        return
        except Exception as exc:  # noqa: BLE001  asked again later
            logger.warning("[OrgTimes] the first days could not be looked for: %s: %s", type(exc).__name__, exc)
        wait = 600
