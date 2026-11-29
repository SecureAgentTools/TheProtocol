"""V0673 73-P4 (order gwo_1b35cfe921760e0e59a34b45; design 2 section 3.3, his answer 1, amendment 2), on a REAL PostgreSQL through the REAL daily
audit retention (background_tasks/audit_retention_worker.purge_once): an organization's retention.audit_log_days is a MAXIMUM for its own records.

Pinned (the order's list): its rows go sooner; every other row is unchanged. Its own: the security audit rows its agents wrote, the rows its active
members wrote (as developers) on the organization itself, and its org_compliance_events. Not its own, so kept to the frame's 365 days: another
agent's rows, a platform admin's act on the organization, a member's rows about anything else, rows inside its window. Beside them: shadow counts and
deletes nothing; the frame's off reads no pack; a window at the cap is the cap's work; a pack stored above the cap reads at the cap.

RED before: the worker knew only the frame's cap (every row kept 365 days). Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import os

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.background_tasks import audit_retention_worker as arw  # noqa: E402
from agentvault_registry.security_oauth import audit_logger as al  # noqa: E402

ORG, OTHER_ORG = "org-a", "org-b"
MINE = "did:theprotocol:a.example:0000000a-0000-4000-8000-0000000000a1"     # an agent of the organization
THEIRS = "did:theprotocol:a.example:0000000a-0000-4000-8000-0000000000b1"   # an agent of another organization
NOW = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


def pack(days, mode="enforce"):
    return {"compliance_packs": {"supervisor": {"retention": {"audit_log_days": days, "mode": mode}}}}


@pytest.fixture
async def world(monkeypatch):
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
        values = ", ".join(f"'{e.value}'" for e in al.SecurityEventType)
        await conn.execute(text(f"CREATE TYPE security_event_type AS ENUM ({values})"))
        await conn.run_sync(al.Base.metadata.create_all)                     # the audit table's own declarative base
    mk = async_sessionmaker(engine, expire_on_commit=False)
    async with mk() as s:
        for i in (1, 2, 9):
            s.add(models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.org", hashed_password="x", handle=f"d{i}", is_verified=True))
        await s.flush()
        s.add(models.Organization(id=ORG, name="Firm A", slug="firm-a", owner_id=1, is_active=True, settings=pack(90)))
        s.add(models.Organization(id=OTHER_ORG, name="Firm B", slug="firm-b", owner_id=2, is_active=True, settings={}))
        await s.flush()
        s.add(models.OrganizationMember(id="om-1", organization_id=ORG, developer_id=1, role="owner", is_active=True))
        s.add(models.OrganizationMember(id="om-2", organization_id=OTHER_ORG, developer_id=2, role="owner", is_active=True))
        for did, org in ((MINE, ORG), (THEIRS, OTHER_ORG)):
            s.add(models.Agent(did=did, client_id=f"c-{did[-2:]}", hashed_client_secret="x", creator_developer_id=1, status="active",
                               enforcement_status="active", organization_id=org))
        await s.commit()

    @contextlib.asynccontextmanager
    async def _ctx():
        async with mk() as s:
            yield s
    monkeypatch.setattr(arw, "get_db_context", _ctx)
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "enforce")
    monkeypatch.delenv("AUDIT_LOG_RETENTION_DAYS", raising=False)
    yield mk
    await engine.dispose()


ROWS = {   # name: (days ago, actor_type, actor_id, target_type, target_id)
    "mine_old": (100, "agent", MINE, "transfer", "x"),
    "mine_recent": (30, "agent", MINE, "transfer", "x"),
    "theirs_old": (100, "agent", THEIRS, "transfer", "x"),
    "member_on_org_old": (100, "developer", "1", "organization", ORG),
    "member_dev_on_org_old": (100, "dev", "1", "organization", ORG),
    "admin_on_org_old": (100, "admin", "9", "organization", ORG),            # a platform admin, not a member: the frame's record
    "member_elsewhere_old": (100, "developer", "1", "agent", "did:x"),
    "theirs_past_cap": (400, "agent", THEIRS, "transfer", "x"),               # the control: the frame's cap still does its own work
}


async def seed(mk):
    async with mk() as s:
        for name, (days, atype, aid, ttype, tid) in ROWS.items():
            await s.execute(text(
                "INSERT INTO security_audit_logs (id, timestamp, event_type, actor_type, actor_id, target_type, target_id, action, outcome, "
                "severity) VALUES (:id, :ts, 'token_exchange_request', :at, :ai, :tt, :ti, 'test', 'success', 'info')"),
                {"id": name, "ts": NOW - dt.timedelta(days=days), "at": atype, "ai": aid, "tt": ttype, "ti": tid})
        for days in (100, 30):
            s.add(models.OrgComplianceEvent(org_id=ORG, rule="approval_thresholds", pack="supervisor", outcome="held",
                                            at=dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)))
        s.add(models.OrgComplianceEvent(org_id=OTHER_ORG, rule="approval_thresholds", pack="p", outcome="held",
                                        at=dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=100)))
        await s.commit()


async def left(mk):
    async with mk() as s:
        audit = sorted(r[0] for r in (await s.execute(text("SELECT id FROM security_audit_logs"))).all())
        events = sorted((r[0], int(r[1])) for r in (await s.execute(text(
            "SELECT org_id, round(extract(epoch FROM now() - at) / 86400) FROM org_compliance_events"))).all())
    return audit, events


@pytest.mark.asyncio
async def test_the_organizations_own_rows_go_on_its_window_and_every_other_row_is_unchanged(world):
    await seed(world)
    summary = await arw.purge_once()
    audit, events = await left(world)
    assert audit == sorted(["mine_recent", "theirs_old", "admin_on_org_old", "member_elsewhere_old"]), audit
    assert events == [(ORG, 30), (OTHER_ORG, 100)], events
    assert summary["deleted"] == 1                                                   # the cap's own row (theirs_past_cap)
    assert summary["org_windows"] == {ORG: {"mode": "enforce", "days": 90, "pack": "supervisor", "audit": 3, "events": 1, "exports": 0}}


@pytest.mark.asyncio
async def test_shadow_counts_and_deletes_nothing_of_the_organizations(world, monkeypatch):
    await seed(world)
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "shadow")
    summary = await arw.purge_once()
    audit, events = await left(world)
    assert len(audit) == len(ROWS) - 1 and len(events) == 3                          # only the cap's row went
    assert summary["org_windows"][ORG] == {"mode": "shadow", "days": 90, "pack": "supervisor", "audit": 3, "events": 1, "exports": 0}


@pytest.mark.asyncio
async def test_the_frames_off_reads_no_pack(world, monkeypatch):
    await seed(world)
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "off")
    summary = await arw.purge_once()
    assert summary["org_windows"] == {} and len((await left(world))[0]) == len(ROWS) - 1


@pytest.mark.asyncio
@pytest.mark.parametrize("days", [365, 2555])                                        # at the cap; stored above it before P1's cap
async def test_a_window_at_or_above_the_cap_is_the_caps_work(world, days):
    async with world() as s:
        await s.execute(text("UPDATE organizations SET settings = CAST(:v AS json) WHERE id = :o"),
                        {"v": '{"compliance_packs": {"old": {"retention": {"audit_log_days": %d, "mode": "enforce"}}}}' % days, "o": ORG})
        await s.commit()
    await seed(world)
    summary = await arw.purge_once()
    assert summary["org_windows"] == {} and len((await left(world))[0]) == len(ROWS) - 1


@pytest.mark.asyncio
async def test_the_shortest_enforced_window_wins_and_a_shadow_rule_beside_it_does_not_widen_it(world):
    async with world() as s:
        await s.execute(text("UPDATE organizations SET settings = CAST(:v AS json) WHERE id = :o"), {"o": ORG, "v": (
            '{"compliance_packs": {"a": {"retention": {"audit_log_days": 200, "mode": "enforce"}}, '
            '"b": {"retention": {"audit_log_days": 120, "mode": "enforce"}}, "c": {"retention": {"audit_log_days": 95, "mode": "shadow"}}}}')})
        await s.commit()
    await seed(world)
    summary = await arw.purge_once()
    assert summary["org_windows"][ORG]["days"] == 120 and summary["org_windows"][ORG]["mode"] == "enforce"
    assert "mine_old" in (await left(world))[0]                                       # 100 days < 120: kept
