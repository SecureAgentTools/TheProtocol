"""V0692 92-SP2: what an owner's sessions are at, against a REAL Postgres (ORGS_TEST_DB).

WORKER and AUTHOR are two agents of one owner (developer 2), POSTER is an agent of another (developer 1).
"""
from __future__ import annotations

import datetime as dt
import os
from decimal import Decimal

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

if not os.environ.get("ORGS_TEST_DB"):
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from agentvault_registry import models, security  # noqa: E402
from agentvault_registry.database import get_db  # noqa: E402
from agentvault_registry.routers import agent_sessions as routes  # noqa: E402
from agentvault_registry.services import agent_sessions as sessions  # noqa: E402
from tests.test_mirrored_contract_v0686_db import AUTHOR, POSTER, URL, WORKER, _build, _people  # noqa: E402

TABLES = "agent_sessions, agent_session_hours, agent_session_events"
NOW = dt.datetime(2026, 12, 30, 10, 0, 5, tzinfo=dt.timezone.utc)
OWNER, OTHER = 2, 1


def _at(**kw):
    return NOW + dt.timedelta(**kw)


def _z(moment):
    return moment.isoformat().replace("+00:00", "Z")


def _form(state="works", since=None, opened=None, used=None, **kw):
    form = {"state": state, "since": _z(since or _at(minutes=-5)), "opened": _z(opened) if opened else None, "used": used,
            "keeper": {"next": 60}, **kw}
    return routes.SessionFormIn(**form).model_dump(mode="json")


@pytest.fixture
async def mk():
    engine = create_async_engine(URL)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as c:
        built = (await c.execute(text("SELECT to_regclass('public.agent_session_events') IS NOT NULL "
                                      "AND to_regclass('public.mirrored_contract_v0686') IS NOT NULL"))).scalar()
        if built:
            await c.execute(text(f"TRUNCATE {TABLES} RESTART IDENTITY"))
            await c.execute(text("UPDATE agents SET status = 'active', organization_id = NULL"))
            await c.execute(text("UPDATE agents SET creator_developer_id = 2 WHERE did IN (:w, :a)"), {"w": WORKER, "a": AUTHOR})
            await c.execute(text("UPDATE developers SET deletion_status = NULL"))
        else:
            await _build(c)
    if not built:
        await _people(maker)
    yield maker
    await engine.dispose()


async def _take(mk, form, *, did=WORKER, owner=OWNER, role="writer", now=NOW):
    async with mk() as db:
        answer, message = await sessions.take(db, did, owner, role, form, now=now)
        await db.commit()
        return answer, message


async def _read(mk, owner=OWNER, now=NOW):
    async with mk() as db:
        return await sessions.for_owner(db, owner, now=now)


async def _role(mk, role="writer", did=WORKER, now=NOW):
    (agent,) = [a for a in (await _read(mk, now=now))["agents"] if a["did"] == did]
    (entry,) = [r for r in agent["roles"] if r["role"] == role]
    return entry


async def _sql(mk, statement, **values):
    async with mk() as db:
        out = await db.execute(text(statement), values)
        rows = out.all() if out.returns_rows else []
        await db.commit()
        return rows


def _sum(entry, what="used"):
    return [sum(h[what][i] for h in entry["hours"] if h[what]) for i in range(4)]


async def test_the_owner_alone_reads_and_an_agent_reports_for_itself(mk):
    await _take(mk, _form())
    await _take(mk, _form("idle"), did=AUTHOR)
    mine = await _read(mk)
    assert sorted(a["did"] for a in mine["agents"]) == sorted([WORKER, AUTHOR])
    assert (await _read(mk, OTHER))["agents"] == []
    # an organization that holds the agent, owned by somebody else, sees nothing either
    async with mk() as db:
        if await db.get(models.Organization, "org_s") is None:
            db.add(models.Organization(id="org_s", name="Firm", slug="firm-s", owner_id=1))
            await db.commit()
    await _sql(mk, "UPDATE agents SET organization_id = 'org_s' WHERE did = :d", d=WORKER)
    assert (await _read(mk, OTHER))["agents"] == []


async def test_the_sums_are_the_growth_of_the_counters(mk):
    opened = _at(hours=-1)
    await _take(mk, _form(opened=opened, used=[100, 50, 10, 5], weighed=[100, 62.5, 0.5, 25]))
    await _take(mk, _form(opened=opened, used=[300, 50, 30, 9], weighed=[300, 62.5, 1.5, 45]), now=_at(minutes=1))
    # the next form is lost; the one after carries it all, and coming twice it counts once
    later = _form(opened=opened, used=[900, 80, 90, 20], weighed=[900, 100, 4.5, 100])
    await _take(mk, later, now=_at(hours=1))
    await _take(mk, later, now=_at(hours=1, seconds=5))
    entry = await _role(mk, now=_at(hours=1, seconds=10))
    assert _sum(entry) == [900, 80, 90, 20] and _sum(entry, "weighed") == [900, 100, 4.5, 100]
    assert [h["used"] for h in entry["hours"]] == [[300, 50, 30, 9], [600, 30, 60, 11]]


async def test_a_late_form_changes_no_last_word_and_no_sum(mk):
    opened = _at(hours=-1)
    await _take(mk, _form("works", _at(minutes=-9), opened, [100, 0, 0, 0]))
    await _take(mk, _form("idle", _at(minutes=-1), opened, [500, 0, 0, 0]))
    answer, message = await _take(mk, _form("works", _at(minutes=-9), opened, [100, 0, 0, 0]), now=_at(seconds=5))
    assert answer["late"] and message is None
    answer, _ = await _take(mk, _form("idle", _at(minutes=-1), opened, [400, 0, 0, 0]), now=_at(seconds=6))     # same state, lower
    assert answer["late"]
    entry = await _role(mk)
    assert entry["form"]["state"] == "idle" and entry["form"]["used"] == [500, 0, 0, 0] and _sum(entry) == [500, 0, 0, 0]


async def test_a_new_session_counts_from_nought_and_never_below(mk):
    await _take(mk, _form(opened=_at(hours=-2), used=[1000, 100, 0, 0], weighed=[1000, 100, 0, 0]))
    await _take(mk, _form("closed", _at(minutes=-4), None, None), now=_at(seconds=5))
    await _take(mk, _form("works", _at(minutes=-3), _at(minutes=-3), [40, 4, 0, 0], weighed=[10, 1, 0, 0]), now=_at(seconds=10))
    # other weights from here on: the weighed numbers fall, the sum does not
    await _take(mk, _form("works", _at(minutes=-3), _at(minutes=-3), [50, 4, 0, 0], weighed=[5, 1, 0, 0]), now=_at(seconds=15))
    await _take(mk, _form("works", _at(minutes=-3), _at(minutes=-3), [60, 4, 0, 0], weighed=[7, 1, 0, 0]), now=_at(seconds=20))
    entry = await _role(mk)
    assert _sum(entry) == [1060, 104, 0, 0] and _sum(entry, "weighed") == [1012, 101, 0, 0]
    assert all(n >= 0 for h in entry["hours"] for n in h["used"] + h["weighed"])


async def test_a_session_older_than_a_day_that_is_new_here_adds_only_its_growth(mk):
    opened = _at(hours=-30)
    await _take(mk, _form(opened=opened, used=[5000, 0, 0, 0]))
    await _take(mk, _form(opened=opened, used=[5100, 0, 0, 0]), now=_at(seconds=30))
    assert _sum(await _role(mk)) == [100, 0, 0, 0]


async def test_calls_are_kept_once_and_the_answer_names_the_last(mk):
    call = {"n": 3, "at": _z(_at(minutes=-2)), "by": AUTHOR}
    first = await _take(mk, _form(calls=[call]))
    again = await _take(mk, _form(calls=[call, {"n": 4, "at": _z(_at(minutes=-1)), "by": "other"}]), now=_at(seconds=5))
    assert (first[0]["last_call"], again[0]["last_call"]) == (3, 4)
    assert (await _take(mk, _form(), now=_at(seconds=10)))[0]["last_call"] == 4
    # the program started anew and counts from one again: a call is its number and its time
    assert (await _take(mk, _form(calls=[{"n": 3, "at": _z(_at(seconds=-1)), "by": "order"}]), now=_at(seconds=15)))[0]["last_call"] == 3
    assert [(c["n"], c["by"]) for c in (await _role(mk, now=_at(seconds=20)))["calls"]] == [(3, AUTHOR), (4, "other"), (3, "order")]


async def test_a_name_that_is_no_agent_of_the_owner_is_refused_and_nothing_is_kept(mk):
    for form in (_form(by=POSTER), _form(calls=[{"n": 1, "at": _z(NOW), "by": "did:theprotocol:there:guest"}])):
        with pytest.raises(HTTPException) as e:
            await _take(mk, form)
        assert e.value.status_code == 422
    assert (await _read(mk))["agents"] == []
    await _take(mk, _form(by=AUTHOR))


async def test_ten_forms_a_minute_for_a_role_and_ten_roles_for_an_agent(mk):
    for i in range(10):
        await _take(mk, _form(), now=_at(seconds=i))
    with pytest.raises(HTTPException) as e:
        await _take(mk, _form(), now=_at(seconds=20))
    assert e.value.status_code == 429
    await _take(mk, _form(), role="other-role", now=_at(seconds=20))
    await _take(mk, _form(), now=_at(minutes=1))
    for i in range(8):
        await _take(mk, _form(), role=f"r{i}", now=_at(minutes=1))
    with pytest.raises(HTTPException) as e:
        await _take(mk, _form(), role="one-too-many", now=_at(minutes=1))
    assert e.value.status_code == 409
    await _take(mk, _form(), did=AUTHOR, role="one-too-many", now=_at(minutes=1))
    await _take(mk, _form(), role="one-too-many", now=_at(hours=25))          # the old ones count no more


async def test_a_push_for_what_changed_and_for_the_sign_of_life(mk):
    form = _form()
    _, first = await _take(mk, form)
    assert first["type"] == "sessions.changed" and first["data"]["did"] == WORKER and first["data"]["role"]["role"] == "writer"
    assert (await _take(mk, form, now=_at(seconds=5)))[1] is None
    assert (await _take(mk, form, now=_at(seconds=35)))[1] is not None          # half of `next` has passed
    assert (await _take(mk, _form("idle", _at(seconds=36)), now=_at(seconds=36)))[1]["data"]["role"]["form"]["state"] == "idle"
    assert [c["state"] for c in (await _role(mk, now=_at(seconds=40)))["changes"]] == ["works", "idle"]


async def test_nothing_older_than_a_day_is_left_and_a_revoked_agents_rows_go(mk):
    await _take(mk, _form(opened=_at(hours=-1), used=[10, 0, 0, 0], calls=[{"n": 1, "at": _z(NOW), "by": "owner"}]))
    await _take(mk, _form(), did=AUTHOR, now=_at(hours=20))
    assert (await _read(mk, now=_at(hours=25)))["agents"][0]["did"] == AUTHOR           # a read shows no older row before the clearing
    async with mk() as db:
        assert await sessions.clear(db, now=_at(hours=25)) >= 3
        await db.commit()
    for table in ("agent_sessions", "agent_session_hours", "agent_session_events"):
        assert (await _sql(mk, f"SELECT count(*) FROM {table} WHERE agent_did = :d", d=WORKER))[0][0] == 0, table
    await _sql(mk, "UPDATE agents SET status = 'revoked' WHERE did = :d", d=AUTHOR)
    assert (await _read(mk, now=_at(hours=21)))["agents"] == []
    async with mk() as db:
        await sessions.clear(db, now=_at(hours=21))
        await db.commit()
    assert (await _sql(mk, "SELECT count(*) FROM agent_sessions"))[0][0] == 0


async def test_in_the_download_and_gone_with_the_account_and_with_the_agent(mk):
    await _take(mk, _form(opened=_at(hours=-1), used=[10, 0, 0, 0], calls=[{"n": 1, "at": _z(NOW), "by": "owner"}]))
    async with mk() as db:
        mine, other = await sessions.export(db, OWNER), await sessions.export(db, OTHER)
    assert [r["role"] for r in mine["roles"]] == ["writer"] and mine["hours"] and mine["changes_and_calls"]
    assert other == {"roles": [], "hours": [], "changes_and_calls": []}
    await _sql(mk, "UPDATE developers SET deletion_status = 'anonymized' WHERE id = 2")
    async with mk() as db:
        assert await sessions.forget_accounts(db) >= 3
        await db.commit()
    for table in ("agent_sessions", "agent_session_hours", "agent_session_events"):
        assert (await _sql(mk, f"SELECT count(*) FROM {table}"))[0][0] == 0, table
    # and with the agent: a deleted agent takes its rows with it
    async with mk() as db:
        db.add(models.Agent(did="did:theprotocol:here:gone", client_id="c-gone-92sp2", hashed_client_secret="x",
                            creator_developer_id=OTHER, status="active", liquid_balance=Decimal(0), staked_balance=Decimal(0)))
        await db.commit()
    await _take(mk, _form(), did="did:theprotocol:here:gone", owner=OTHER)
    await _sql(mk, "DELETE FROM agents WHERE did = 'did:theprotocol:here:gone'")
    assert (await _sql(mk, "SELECT count(*) FROM agent_sessions"))[0][0] == 0


async def test_over_http_the_form_is_taken_and_the_owner_reads_signed_in(mk, monkeypatch):
    app = FastAPI()
    app.include_router(routes.router)

    async def db():
        async with mk() as session:
            yield session

    async def agent():
        async with mk() as session:
            return (await session.execute(select(models.Agent).where(models.Agent.did == WORKER))).scalars().one()

    async def developer():
        async with mk() as session:
            return await session.get(models.Developer, OWNER)
    app.dependency_overrides[get_db] = db
    app.dependency_overrides[security.get_current_agent] = agent
    app.dependency_overrides[security.get_current_developer] = developer
    pushed = []

    async def heard(owner, message):
        pushed.append((owner, message["type"]))
    monkeypatch.setattr(routes, "_push", heard)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        now = dt.datetime.now(dt.timezone.utc)
        body = {"state": "works", "since": _z(now), "opened": _z(now), "used": [1, 2, 3, 4], "keeper": {"next": 60}}
        got = await client.put("/api/v1/agents/me/sessions/writer", json=body)
        assert got.status_code == 200 and got.json() == {"last_call": None, "late": False}, got.text
        for path, sent in (("/api/v1/agents/me/sessions/writer", {**body, "title": "x"}), ("/api/v1/agents/me/sessions/Writer", body)):
            assert (await client.put(path, json=sent)).status_code == 422
        got = (await client.get("/api/v1/agents/mine/sessions")).json()
        assert got["agents"][0]["roles"][0]["form"]["used"] == [1, 2, 3, 4] and "calls" not in got["agents"][0]["roles"][0]["form"]
        assert pushed == [(OWNER, "sessions.changed")]
        monkeypatch.setattr(routes, "came_by_api_key", lambda: True)
        assert (await client.get("/api/v1/agents/mine/sessions")).status_code == 403


# ── the lead's read: three things ────────────────────────────────────────────

async def test_an_agent_with_a_new_owner_shows_nothing_of_the_old_one(mk):
    await _take(mk, _form(opened=_at(hours=-1), used=[10, 0, 0, 0], calls=[{"n": 1, "at": _z(NOW), "by": AUTHOR}]))
    await _take(mk, _form(), role="reader")
    await _sql(mk, "UPDATE agents SET creator_developer_id = 1 WHERE did = :d", d=WORKER)
    assert (await _read(mk, OTHER, now=_at(seconds=5)))["agents"] == []
    async with mk() as db:
        assert await sessions.export(db, OTHER) == {"roles": [], "hours": [], "changes_and_calls": []}
    await _take(mk, _form("idle", _at(seconds=6)), owner=OTHER, now=_at(seconds=6))
    (agent,) = (await _read(mk, OTHER, now=_at(seconds=7)))["agents"]
    (entry,) = agent["roles"]                                                  # the old "reader" is gone with the rest
    assert (entry["role"], entry["hours"], entry["calls"]) == ("writer", [], [])
    assert [c["state"] for c in entry["changes"]] == ["idle"]


async def test_a_clock_that_ran_ahead_holds_nothing_back_and_counts_once(mk):
    ahead = _form("works", _at(hours=1), _at(hours=1), [100, 0, 0, 0], calls=[{"n": 1, "at": _z(_at(hours=1)), "by": "owner"}])
    await _take(mk, ahead)
    await _take(mk, ahead, now=_at(seconds=30))
    entry = await _role(mk, now=_at(seconds=31))
    assert entry["form"]["since"] == _z(NOW) and entry["form"]["opened"] == _z(NOW)
    assert _sum(entry) == [100, 0, 0, 0] and len(entry["changes"]) == 1 and len(entry["calls"]) == 1
    # the clock is set right: the next form is not late
    answer, _ = await _take(mk, _form("idle", _at(seconds=50), _at(hours=1), [150, 0, 0, 0]), now=_at(seconds=60))
    assert not answer["late"]
    answer, _ = await _take(mk, _form("works", _at(seconds=80), _at(seconds=80), [7, 0, 0, 0]), now=_at(seconds=90))
    assert not answer["late"]
    entry = await _role(mk, now=_at(seconds=91))
    assert entry["form"]["state"] == "works" and _sum(entry) == [157, 0, 0, 0]


async def test_an_account_has_its_own_limit_of_roles(mk, monkeypatch):
    assert sessions.ROLES_AN_ACCOUNT == 50
    monkeypatch.setattr(sessions, "ROLES_AN_ACCOUNT", 3)
    await _take(mk, _form())
    await _take(mk, _form(), role="two")
    await _take(mk, _form(), did=AUTHOR)
    with pytest.raises(HTTPException) as e:
        await _take(mk, _form(), did=AUTHOR, role="two")
    assert (e.value.status_code, e.value.detail["error"]) == (409, "too_many_roles_account")
    await _take(mk, _form(), now=_at(seconds=30))                         # a role already reported goes on
    await _take(mk, _form(), did=POSTER, owner=OTHER)                     # another account counts for itself
    await _take(mk, _form(), did=AUTHOR, role="two", now=_at(hours=25))
