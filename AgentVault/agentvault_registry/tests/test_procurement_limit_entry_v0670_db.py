"""V0670 70-C2 (order gwo_4ae2c115): two owners saving a procurement limit at the same moment no longer lose one write, on a REAL
Postgres through the REAL routes.

The settings PUT replaced `procurement_limits` whole, merged onto the copy of the settings it read with the caller's authority,
so two saves at the same moment (both read before either wrote) kept only the second (found at T17's review). Now:
  1. PUT/DELETE /api/v1/organizations/{org}/settings/procurement-limits/{key} writes ONE entry in one UPDATE of the row: two
     saves of different entries both land; two saves of the same entry leave one of them whole and touch no other entry;
  2. the whole settings PUT merges onto the row as it stands under its lock (SELECT ... FOR UPDATE), so two saves of different
     keys both land; it still replaces the map when the map is what it names (this release keeps it).

The race is forced, never left to timing: each request is held after its authority read until both have read (the moment a
lost update needs). RED before (main 5d5169dcb): the entry routes did not exist, and the whole PUT kept one of two keys; with
the entry route written as the old read, merge and write, the different-entries test loses an entry (the hand-in shows it).

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import asyncio
import os
from types import SimpleNamespace
from urllib.parse import quote

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

import httpx  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402

ORG = "org-limits"
AGENT_A = "did:theprotocol:eu.theprotocol.cloud:aaaaaaaa-0000-4000-8000-00000000000a"
AGENT_B = "did:theprotocol:eu.theprotocol.cloud:bbbbbbbb-0000-4000-8000-00000000000b"
START = {"procurement_limit_default": "20", "procurement_limits": {"5": "50", AGENT_A: "9"}}


@pytest.fixture
async def maker(monkeypatch):
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    async with mk() as s:
        for i in (1, 2, 3):
            s.add(models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.org", hashed_password="x", handle=f"d{i}",
                                   is_verified=True))
        await s.flush()
        s.add(models.Organization(id=ORG, name="Limits", slug="limits", owner_id=1, is_active=True, settings=START))
        await s.flush()
        for i, role in ((1, "owner"), (2, "admin"), (3, "member")):
            s.add(models.OrganizationMember(id=f"om-{i}", organization_id=ORG, developer_id=i, role=role, is_active=True))
        await s.commit()
    from agentvault_registry.services import organization_service

    async def _no_event(*a, **k):        # the audit decorator's emit (its own tests: test_org_audit_*)
        return None
    monkeypatch.setattr(organization_service, "_emit_org_event", _no_event)
    yield mk
    await engine.dispose()


class Both:
    """Holds each request after its authority read until both have read."""

    def __init__(self, monkeypatch):
        from agentvault_registry.routers import organizations as orgs
        self.arrived, self.ready = 0, asyncio.Event()
        real = orgs._authority

        async def held(*a, **k):
            out = await real(*a, **k)
            self.arrived += 1
            if self.arrived >= 2:
                self.ready.set()
            await asyncio.wait_for(self.ready.wait(), timeout=15)
            return out
        monkeypatch.setattr(orgs, "_authority", held)


def app_for(mk, who):
    """The real organizations router over the real database; `who["dev"]` chooses the developer that calls."""
    from fastapi import FastAPI
    from agentvault_registry import database
    from agentvault_registry.errors import register_error_handlers
    from agentvault_registry.routers import organizations as orgs
    from agentvault_registry.security import get_current_actor_for_read_or_key
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(orgs.router)

    async def get_db():
        async with mk() as s:
            yield s
    app.dependency_overrides[database.get_db] = get_db
    app.dependency_overrides[get_current_actor_for_read_or_key] = lambda: who["actor"]
    return app


async def call(mk, dev, method, path, json=None):
    who = {"actor": {"kind": "developer", "developer": SimpleNamespace(id=dev, name=f"d{dev}", is_admin=False)}}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app_for(mk, who)), base_url="http://reg.test") as c:
        return await c.request(method, f"/api/v1/organizations/{ORG}" + path, json=json)


def entry(key):
    return f"/settings/procurement-limits/{quote(key, safe='')}"


async def stored(mk):
    async with mk() as s:
        return (await s.get(models.Organization, ORG)).settings


# --- 1. one entry per call ------------------------------------------------------------------------------------------------

async def test_two_concurrent_saves_of_different_entries_both_land(maker, monkeypatch):
    Both(monkeypatch)
    a, b = await asyncio.gather(call(maker, 1, "PUT", entry("7"), {"amount": "70"}),
                                call(maker, 2, "PUT", entry(AGENT_B), {"amount": "8"}))
    assert (a.status_code, b.status_code) == (200, 200), (a.text, b.text)
    assert (await stored(maker))["procurement_limits"] == {"5": "50", AGENT_A: "9", "7": "70", AGENT_B: "8"}


async def test_two_concurrent_saves_of_the_same_entry_leave_one_of_them_and_touch_no_other(maker, monkeypatch):
    Both(monkeypatch)
    a, b = await asyncio.gather(call(maker, 1, "PUT", entry("7"), {"amount": "70"}),
                                call(maker, 2, "PUT", entry("7"), {"amount": "77"}))
    assert (a.status_code, b.status_code) == (200, 200), (a.text, b.text)
    limits = (await stored(maker))["procurement_limits"]
    assert limits["7"] in ("70", "77")
    assert {k: v for k, v in limits.items() if k != "7"} == {"5": "50", AGENT_A: "9"}
    assert (await stored(maker))["procurement_limit_default"] == "20"


async def test_a_save_answers_the_stored_settings_and_a_number_is_kept_as_its_text(maker):
    r = await call(maker, 1, "PUT", entry(AGENT_B), {"amount": 12})
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["key"], body["amount"]) == (AGENT_B, "12")
    assert body["settings"] == await stored(maker) and body["settings"]["procurement_limits"][AGENT_B] == "12"


async def test_remove_takes_one_entry_and_only_it_and_a_retry_is_safe(maker):
    r = await call(maker, 2, "DELETE", entry(AGENT_A))
    assert r.status_code == 200 and r.json()["removed"] is True, r.text
    assert (await stored(maker))["procurement_limits"] == {"5": "50"}
    again = await call(maker, 2, "DELETE", entry(AGENT_A))
    assert again.status_code == 200 and again.json()["removed"] is False, again.text
    assert (await stored(maker))["procurement_limits"] == {"5": "50"}


async def test_a_bad_key_or_amount_is_refused_in_the_maps_own_words_and_nothing_changes(maker):
    r = await call(maker, 1, "PUT", entry("not-a-key"), {"amount": "5"})
    assert r.status_code == 422 and "must be a member's developer id" in r.text, r.text
    r = await call(maker, 1, "PUT", entry("7"), {"amount": "-1"})
    assert r.status_code == 422 and "must be a decimal >= 0" in r.text, r.text
    r = await call(maker, 1, "PUT", entry("7"), {"amount": "lots"})
    assert r.status_code == 422, r.text
    assert await stored(maker) == START


async def test_a_member_who_is_not_an_admin_is_refused(maker):
    assert (await call(maker, 3, "PUT", entry("7"), {"amount": "70"})).status_code == 403
    assert (await call(maker, 3, "DELETE", entry(AGENT_A))).status_code == 403
    assert await stored(maker) == START


async def test_a_value_that_is_not_a_map_is_read_as_an_empty_one(maker):
    async with maker() as s:
        await s.execute(text("UPDATE organizations SET settings = CAST(:j AS json) WHERE id = :o"),
                        {"j": '{"procurement_limits": "broken", "procurement_limit_default": "20"}', "o": ORG})
        await s.commit()
    r = await call(maker, 1, "PUT", entry("7"), {"amount": "70"})
    assert r.status_code == 200, r.text
    assert await stored(maker) == {"procurement_limits": {"7": "70"}, "procurement_limit_default": "20"}


# --- 2. the whole settings PUT ---------------------------------------------------------------------------------------------

async def test_two_concurrent_whole_puts_of_different_keys_both_land(maker, monkeypatch):
    """RED before: the PUT merged onto the copy read with the authority, so the second commit dropped the first's key."""
    Both(monkeypatch)
    a, b = await asyncio.gather(call(maker, 1, "PUT", "/settings", {"procurement_limit_day": "100"}),
                                call(maker, 2, "PUT", "/settings", {"procurement_limit_default": "30"}))
    assert (a.status_code, b.status_code) == (200, 200), (a.text, b.text)
    now = await stored(maker)
    assert (now["procurement_limit_day"], now["procurement_limit_default"]) == ("100", "30")
    assert now["procurement_limits"] == START["procurement_limits"]


async def test_the_whole_put_still_replaces_the_map_it_names(maker):
    r = await call(maker, 1, "PUT", "/settings", {"procurement_limits": {"7": "1"}})
    assert r.status_code == 200, r.text
    assert (await stored(maker))["procurement_limits"] == {"7": "1"}
