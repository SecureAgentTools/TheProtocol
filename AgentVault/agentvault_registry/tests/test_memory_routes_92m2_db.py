"""V0692 92-M2: the memory's calls over HTTP, against a REAL Postgres (ORGS_TEST_DB): who the route lets in, and what it commits."""
from __future__ import annotations

import datetime as dt
import os

import httpx
import pytest

if not os.environ.get("ORGS_TEST_DB"):
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import FastAPI  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry import security  # noqa: E402
from agentvault_registry.database import get_db  # noqa: E402
from agentvault_registry.routers import memory  # noqa: E402
from tests.test_memory_store_92m2_db import ME, TWIN, _sql, mk  # noqa: E402,F401


@pytest.fixture
async def call(mk, monkeypatch):
    monkeypatch.setenv("MEMORY_MODE", "on")
    seat = {"actor": {"kind": "agent", "agent_did": ME}, "developer": 2}
    app = FastAPI()
    app.include_router(memory.router)
    app.include_router(memory.admin_router)

    async def db():
        async with mk() as session:
            yield session

    async def developer():
        async with mk() as session:
            return await session.get(models.Developer, seat["developer"])
    app.dependency_overrides[get_db] = db
    app.dependency_overrides[security.get_current_actor_for_read_or_key] = lambda: seat["actor"]
    app.dependency_overrides[security.get_current_developer] = developer
    app.dependency_overrides[security.get_current_admin_developer] = developer
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:

        async def one(method, path, expect=200, **body):
            got = await client.request(method, "/api/v1" + path, json=body or None)
            assert got.status_code == expect, (got.status_code, got.text)
            return got.json()
        one.seat = seat
        yield one


async def test_an_agent_writes_reads_and_starts_and_what_it_did_is_kept(call):
    made = await call("POST", "/memory/write", kind="state", text="Done: 1. Next: 2.", role="writer")
    assert made["status"] == "in force"
    assert (await call("POST", "/memory/read", ids=[made["id"]]))["entries"][0]["text"] == "Done: 1. Next: 2."
    brief = await call("POST", "/memory/start")
    assert brief["state"][0]["id"] == made["id"] and brief["role"] == {"name": "writer"}
    plain = await call("POST", "/memory/start", format="text", max_chars=3000)
    assert "Done: 1. Next: 2." in plain["text"] and plain["mark"] == brief["mark"]
    assert (await call("POST", "/memory/start", mark=brief["mark"]))["changed"] == []
    await call("POST", "/memory/write", 422, kind="state", text="x", confirmed_by="owner")
    await call("POST", "/memory/write", 422, kind="order", text="x")


async def test_the_accounts_key_is_told_how_and_the_owner_needs_a_signed_in_person(call, monkeypatch):
    call.seat["actor"] = {"kind": "developer", "credential": "api_key"}
    for method, path, body in (("POST", "/memory/start", {}), ("POST", "/memory/write", {"kind": "state", "text": "x"}),
                               ("POST", "/memory/read", {"ids": ["e1"]})):
        said = await call(method, path, 403, **body)
        assert said["detail"]["error"] == "sign_in_as_agent" and "getAgentToken" in said["detail"]["message"]
    monkeypatch.setattr(memory, "came_by_api_key", lambda: True)
    for method, path in (("GET", "/memory/lanes"), ("GET", "/memory/waiting"), ("POST", "/memory/entries/e1/unmark"),
                         ("DELETE", "/memory/entries/e1")):
        assert (await call(method, path, 403))["detail"]["error"] == "sign_in"
    await call("POST", "/memory/lanes", 403, name="catalogue")


async def test_off_until_the_operator_turns_it_on(call, monkeypatch):
    monkeypatch.setenv("MEMORY_MODE", "off")
    for method, path, body in (("POST", "/memory/start", {}), ("GET", "/memory/lanes", {}), ("GET", "/admin/memory/accounts/2/lanes", {})):
        assert (await call(method, path, 409, **body))["detail"]["error"] == "memory_off"


async def test_the_owner_gives_a_right_answers_a_proposal_and_sees_every_look(call):
    lane = await call("POST", "/memory/lanes", 201, name="catalogue")
    await call("PUT", f"/memory/lanes/{lane['id']}/rights/{TWIN}", read=True, add=True)
    (shown,) = (await call("GET", "/memory/lanes"))["lanes"]
    assert shown["rights"] == [{"agent": TWIN, "read": True, "add": True, "change": False, "confirms": [], "until": None,
                                "yes_until": None}]
    wrote = await call("POST", "/memory/entries", 201, kind="rule", text="dates on every price", lane="catalogue")
    assert (wrote["status"], wrote["by"]) == ("in force", "owner")
    proposal = await call("POST", "/memory/write", kind="rule", text="a rule of the agent")
    (waits,) = (await call("GET", "/memory/waiting"))["waiting"]
    assert waits["id"] == proposal["id"] and waits["old"] is None
    done = await call("POST", f"/memory/entries/{proposal['id']}/confirm", seen_version=1, answer="yes")
    assert done["status"] == "in force"
    assert len((await call("GET", f"/memory/lanes/{lane['id']}/entries"))["entries"]) == 1
    call.seat["developer"] = 3                                   # an administrator of the network
    assert len((await call("GET", f"/admin/memory/accounts/2/lanes/{lane['id']}/entries"))["entries"]) == 1
    names = (await call("GET", "/admin/memory/accounts/2/lanes"))["lanes"]      # the names alone are a look too
    call.seat["developer"] = 2
    looks = (await call("GET", "/memory/looks"))["looks"]
    assert sorted((x["by"], x["lane"] or "", x["names_only"]) for x in looks) == [("admin:3", "", True), ("admin:3", "catalogue", False)]
    assert names
    await call("DELETE", f"/memory/lanes/{lane['id']}/rights/{TWIN}")
    assert (await call("DELETE", f"/memory/entries/{wrote['id']}"))["status"] == "erased"


async def test_an_administrator_never_looks_with_a_key(call, monkeypatch):
    lane = await call("POST", "/memory/lanes", 201, name="catalogue")
    monkeypatch.setattr(memory, "came_by_api_key", lambda: True)
    for path in ("/admin/memory/accounts/2/lanes", f"/admin/memory/accounts/2/lanes/{lane['id']}/entries"):
        assert (await call("GET", path, 403))["detail"]["error"] == "sign_in"
    monkeypatch.setattr(memory, "came_by_api_key", lambda: False)
    assert (await call("GET", "/memory/looks"))["looks"] == []


async def test_the_owner_names_takes_one_entry_back_and_deletes_a_lane(call):
    lane = await call("POST", "/memory/lanes", 201, name="catalogue")
    until = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=20)).isoformat()
    named = await call("PUT", "/memory/named", agent=TWIN, lanes=[lane["id"]], kinds=["rule"], until=until)
    assert named["lanes"] == ["catalogue"]
    (row,) = (await call("GET", "/memory/lanes"))["lanes"]
    assert row["rights"][0]["confirms"] == ["rule"] and row["rights"][0]["read"] is False
    e = await call("POST", "/memory/entries", 201, kind="rule", text="one", lane="catalogue")
    await call("POST", "/memory/entries", 201, kind="rule", text="two", replaces=e["id"], seen_version=1)
    assert (await call("POST", f"/memory/entries/{e['id']}/take-back", seen_version=2))["restored"] == [e["id"]]
    assert (await call("DELETE", "/memory/named"))["stopped"] == [TWIN]
    assert await call("DELETE", f"/memory/lanes/{lane['id']}") == {"lane": "catalogue", "entries": 1}
    call.seat["actor"] = {"kind": "developer", "credential": "api_key"}
