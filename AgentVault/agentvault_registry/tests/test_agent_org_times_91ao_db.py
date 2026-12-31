"""91-AO (DESIGN_91AO): since when an agent belongs to an organization, on a REAL PostgreSQL.

The database writes the list itself (migration 0364), so every way an agent changes is one row or none: registered into an
organization, assigned, moved in one step, taken out, given to another owner, its organization dissolved, deleted. A change of
another field writes nothing. The first rows are written by the migration; the day the organization's record names is written into
them once, after the start. Skipped unless MEMBERSHIP_TEST_DB names a throwaway database it may WIPE. Red before: no table, no rule.
"""
from __future__ import annotations

import datetime as dt
import os
import pathlib
import subprocess
import sys
import textwrap

import pytest

URL = os.environ.get("MEMBERSHIP_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set MEMBERSHIP_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import org_times  # noqa: E402

ALEMBIC = pathlib.Path(__file__).resolve().parents[1] / "alembic"
T = models.AgentOrganizationTime
UTC = dt.timezone.utc


def _alembic(script: str):
    code = textwrap.dedent(f"""
        import asyncio
        from sqlalchemy import text
        from sqlalchemy.ext.asyncio import create_async_engine
        from alembic.config import Config
        from alembic import command
        c = Config()
        c.set_main_option("script_location", {str(ALEMBIC)!r})
        async def run(sql):
            e = create_async_engine({URL!r})
            async with e.begin() as conn:
                for one in sql:
                    await conn.execute(text(one))
            await e.dispose()
    """) + textwrap.dedent(script)
    r = subprocess.run([sys.executable, "-c", code], env=dict(os.environ, DATABASE_URL=URL), capture_output=True, text=True, timeout=900)
    assert r.returncode == 0, r.stderr[-3000:]


_SEED = [
    "INSERT INTO developers (id, name, email, hashed_password, handle, is_verified) VALUES (1,'d1','d1@example.org','x','d1',true),"
    " (2,'d2','d2@example.org','x','d2',true)",
    "INSERT INTO organizations (id, name, slug, owner_id, is_active) VALUES ('org-a','A','org-a',1,true), ('org-b','B','org-b',1,true)",
]


@pytest.fixture(scope="module")
def migrated():
    """The schema as it stands one step before, with agents in organizations, then up to the head: the first rows."""
    old = [*_SEED,
           "INSERT INTO agents (did, client_id, hashed_client_secret, creator_developer_id, status, organization_id) VALUES "
           "('did:x:first','c1','x',1,'active','org-a'), ('did:x:asked','c2','x',1,'active','org-a'), ('did:x:none','c3','x',1,'active',NULL)",
           "INSERT INTO organization_agent_requests (id, organization_id, agent_did, requested_by_kind, requested_by_ref, status, "
           "decided_at) VALUES ('oar_1','org-a','did:x:asked','developer','1','accepted', timestamptz '2026-11-05 10:00+00')"]
    _alembic(f"""
        asyncio.run(run(["DROP SCHEMA IF EXISTS public CASCADE", "CREATE SCHEMA public"]))
        command.upgrade(c, "0360_a2a_collect")
        asyncio.run(run({old!r}))
        command.upgrade(c, "head")
    """)


@pytest.fixture
async def db(migrated):
    engine = create_async_engine(URL)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as s:
        yield s
    await engine.dispose()


async def _rows(db, did):
    got = (await db.execute(select(T).where(T.agent_did == did).order_by(T.id).execution_options(populate_existing=True))).scalars().all()
    return [(r.organization_id, r.since is not None, r.until is not None) for r in got]


async def _agent(db, did, org=None):
    agent = models.Agent(did=did, client_id=f"c-{did}", hashed_client_secret="x", creator_developer_id=1, status="active",
                         organization_id=org)
    db.add(agent)
    await db.commit()
    return agent


async def test_the_first_rows_are_the_agents_of_that_day_with_the_day_of_their_accepted_request(db):
    got = {r.agent_did: r for r in (await db.execute(select(T).where(T.first_row.is_(True)))).scalars().all()}
    assert sorted(got) == ["did:x:asked", "did:x:first"]
    assert got["did:x:first"].since is None and got["did:x:first"].until is None and not got["did:x:first"].day_sought
    assert got["did:x:asked"].since == dt.datetime(2026, 11, 5, 10, tzinfo=UTC)
    assert await _rows(db, "did:x:none") == []


async def test_every_way_an_agent_changes_leaves_its_rows(db):
    agent = await _agent(db, "did:x:ways", "org-a")                                  # registered into one
    assert await _rows(db, "did:x:ways") == [("org-a", True, False)]
    agent.status = "inactive"                                                         # another field: nothing
    await db.commit()
    agent.organization_id = "org-a"                                                   # the same organization again: nothing
    await db.commit()
    await db.execute(text("UPDATE agents SET organization_id = organization_id WHERE did = 'did:x:ways'"))
    await db.commit()
    assert await _rows(db, "did:x:ways") == [("org-a", True, False)]
    agent.organization_id = "org-b"                                                   # moved in one step
    await db.commit()
    assert await _rows(db, "did:x:ways") == [("org-a", True, True), ("org-b", True, False)]
    a, b = (await db.execute(select(T).where(T.agent_did == "did:x:ways").order_by(T.id))).scalars().all()
    assert a.until == b.since, "out of one at the moment it is in the other"
    agent.organization_id = None                                                      # taken out
    await db.commit()
    agent.organization_id = "org-a"                                                   # assigned (or its request accepted)
    await db.commit()
    assert await _rows(db, "did:x:ways") == [("org-a", True, True), ("org-b", True, True), ("org-a", True, False)]
    await db.delete(agent)                                                            # deleted: the list stays
    await db.commit()
    assert await _rows(db, "did:x:ways") == [("org-a", True, True), ("org-b", True, True), ("org-a", True, True)]


async def test_dissolving_and_a_new_owner_close_the_rows(db, monkeypatch):
    await _agent(db, "did:x:dissolved", "org-b")
    # the statement routers/organizations dissolves with
    await db.execute(text("UPDATE agents SET organization_id = NULL, team_id = NULL WHERE organization_id = :o"), {"o": "org-b"})
    await db.commit()
    assert await _rows(db, "did:x:dissolved") == [("org-b", True, True)]
    from agentvault_registry.services import owner_change
    agent = await _agent(db, "did:x:handed", "org-a")
    await owner_change.end_what_the_old_owner_holds(db, agent, new_developer_id=2)    # not a member of org-a
    await db.commit()
    assert await _rows(db, "did:x:handed") == [("org-a", True, True)]


async def test_which_agents_belonged_between_two_moments(db):
    for did, org, since, until in (("did:w:before", "org-w", None, "2026-12-01"), ("did:w:in", "org-w", "2026-12-05", None),
                                   ("did:w:after", "org-w", "2026-12-20", None), ("did:w:twice", "org-w", "2026-12-01", "2026-12-03"),
                                   ("did:w:twice", "org-w", "2026-12-08", "2026-12-09"), ("did:w:other", "org-x", None, None)):
        db.add(T(agent_did=did, organization_id=org, since=since and dt.datetime.fromisoformat(since + "T00:00:00+00:00"),
                 until=until and dt.datetime.fromisoformat(until + "T00:00:00+00:00")))
    await db.commit()
    got = await org_times.agents_of_organization(db, "org-w", "2026-12-02T00:00:00+00:00", "2026-12-10T00:00:00+00:00")
    assert sorted(got) == ["did:w:in", "did:w:twice"] and len(got["did:w:twice"]) == 2
    day = lambda d: dt.datetime(2026, 12, d, 12, tzinfo=UTC)
    assert [org_times.holds(got["did:w:twice"], day(d)) for d in (2, 4, 8)] == [True, False, True]
    assert sorted(await org_times.agents_of_organization(db, "org-w")) == ["did:w:after", "did:w:before", "did:w:in", "did:w:twice"]


class _Store:
    """The store's search as org_times asks it: the events of one organization in a window."""

    def __init__(self, events, up=True):
        self.events, self.up, self.asked = events, up, []

    async def get(self, path, params=None, **_how):
        self.asked.append(params)
        if not self.up:
            return None
        start, end = dt.datetime.fromisoformat(params["start"]), dt.datetime.fromisoformat(params["end"])
        assert path == "/api/v1/forensics/search" and end - start <= dt.timedelta(days=31)
        rows = [e for e in self.events if e["aggregate_id"] == params["aggregate_id"] and e["event_type"] == params["event_type"]
                and start <= dt.datetime.fromisoformat(e["timestamp"]) <= end]
        return {"events": rows[int(params["offset"]):][:int(params["limit"])]}


async def test_the_day_the_record_names_is_written_into_the_first_rows_once(db, monkeypatch):
    from agentvault_registry.routers import teg_transactions as tt
    now = dt.datetime(2026, 12, 29, tzinfo=UTC)
    event = lambda did, day: {"event_type": "OrganizationAgentAssigned", "aggregate_id": "org-a", "timestamp": day + "T09:00:00+00:00",
                              "data": {"agent_did": did}}
    down = _Store([], up=False)
    monkeypatch.setattr(tt, "_es_get", down.get)
    assert await org_times.seek_first_days(db, now) == 2, "the store did not answer: still to be looked for"
    store = _Store([event("did:x:first", "2026-08-02"), event("did:x:first", "2026-09-03"), event("did:x:asked", "2026-10-01")])
    monkeypatch.setattr(tt, "_es_get", store.get)
    assert await org_times.seek_first_days(db, now) == 0
    got = {r.agent_did: (r.since, r.day_sought) for r in (await db.execute(
        select(T).where(T.first_row.is_(True)).execution_options(populate_existing=True))).scalars().all()}
    assert got["did:x:first"] == (dt.datetime(2026, 9, 3, 9, tzinfo=UTC), True), "the latest assignment"
    assert got["did:x:asked"] == (dt.datetime(2026, 11, 5, 10, tzinfo=UTC), True), "a later accepted request stands"
    asked = len(store.asked)
    assert await org_times.seek_first_days(db, now) == 0 and len(store.asked) == asked, "looked for once"
