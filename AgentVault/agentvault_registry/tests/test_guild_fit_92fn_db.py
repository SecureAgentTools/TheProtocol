"""92-FN: why a task fits an agent and who could do it, on a REAL PostgreSQL: the reasons and their order; work finished for others counts
and work in house does not; a word many agents carry finds nobody; the lists say it to the agent and its owner only; "who could do this" is
for the poster and names only agents the bid would take.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import datetime as dt
import os
import types
import uuid
from decimal import Decimal

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from sqlalchemy import event, text

# its own skip first: else CI counts it under the file whose database it imports
if not os.environ.get("ORGS_TEST_DB"):
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from tests.test_bid_rules_92fn_db import _BUILT, _bid_row, _order, _sql, _world, mk  # noqa: F401  (mk is the fixture)

from agentvault_registry import models
from agentvault_registry.database import get_db
from agentvault_registry.routers import guild as G
from agentvault_registry.routers import work_items as WR
from agentvault_registry.security import get_current_developer_optional
from agentvault_registry.services import guild_fit as gf
from agentvault_registry.services import reputation_bond as _rb


@pytest.fixture(scope="module", autouse=True)
def _own_schema():
    _BUILT.clear()


@pytest.fixture(autouse=True)
async def _alone(mk, monkeypatch):
    """How common a word is depends on every agent and finished task in the database: each test starts without any."""
    await _sql(mk, "DELETE FROM agent_cards")
    await _sql(mk, "UPDATE guild_work_orders SET status = 'cancelled'")

    async def actor(*, request, db, token):
        kind, _, who = token.partition("=")
        if kind == "agent":
            return {"kind": "agent", "agent_did": who}
        return {"kind": "developer", "developer": types.SimpleNamespace(id=int(who), is_admin=True)}
    monkeypatch.setattr(G, "get_current_actor_for_read_or_key", actor)
    gf.forget()
    yield
    gf.forget()


def _asks(token=None):
    return types.SimpleNamespace(headers={"authorization": f"Bearer {token}"} if token else {})


async def _card(mk, did: str, dev: int, skills) -> None:
    async with mk() as db:
        db.add(models.AgentCard(developer_id=dev, agent_did=did, name=f"Agent {did.split(':')[-1]}", is_active=True,
                                card_data={"name": "x", "skills": [{"id": s, "name": s} for s in skills]}))
        await db.commit()


async def _agent(mk, w, name: str, *, skills=(), bonded=True, done=(), relation="unrelated") -> str:
    """An agent of its own developer, with a card naming `skills` and a settled task per title in `done`."""
    did, dev = f"did:theprotocol:here:{name}-{w.n}", 1 + uuid.uuid4().int % 2_000_000_000
    async with mk() as db:
        db.add(models.Developer(id=dev, name=f"{name}{w.n}", email=f"{name}{w.n}@example.org", hashed_password="x",
                                handle=f"{name}{w.n}", is_verified=True))
        await db.flush()
        db.add(models.Agent(did=did, client_id=f"c-{uuid.uuid4().hex[:12]}", hashed_client_secret="x", creator_developer_id=dev,
                            status="active", reputation_score=3, liquid_balance=Decimal(0), staked_balance=Decimal(0),
                            reputation_bond_status=_rb.BONDED[0] if bonded else "none"))
        await db.commit()
    if skills:
        await _card(mk, did, dev, skills)
    for title in done:
        await _order(mk, w, f"gwo_{uuid.uuid4().hex[:16]}", status="settled", worker_did=did, title=title, party_relation=relation)
    return did


async def _list(mk, w, **kw) -> dict:
    async with mk() as db:
        got = await G.list_orders(db=db, fits=w.worker, request=_asks(f"agent={w.worker}"), **kw)
    return {o["id"]: o["fit"] for o in got["orders"]}


async def _who(mk, order_id: str, actor: dict) -> list:
    async with mk() as db:
        return (await G.who_could_do(order_id, request=_asks(), db=db, actor=actor))["agents"]


async def test_the_reasons_stand_in_their_order(mk):
    w = await _world(mk)
    await _card(mk, w.worker, w.dev_worker, ["translation", "Portuguese letters"])
    for i, title in enumerate(("Translate the delivery terms", "Translate our menu")):
        await _order(mk, w, f"{w.order}d{i}", status="settled", worker_did=w.worker, title=title, party_relation="unrelated")
    await _order(mk, w, f"{w.order}a", title="Translate the manual", spec="Into Portuguese.", required_skills=["Translation"])
    await _order(mk, w, f"{w.order}b", title="Count the boxes")
    got = await _list(mk, w)
    assert got[f"{w.order}a"]["because"] == [{"kind": "skill", "skills": ["Translation"]}, {"kind": "done", "times": 2},
                                             {"kind": "card", "words": ["portuguese"]}]
    assert (got[f"{w.order}a"]["can"], got[f"{w.order}a"]["refusals"], got[f"{w.order}a"]["meant_for"]) == (True, [], None)
    assert got[f"{w.order}b"]["because"] == []


async def test_work_for_others_stands_above_a_word_on_a_card_and_work_in_house_counts_for_nothing(mk):
    w = await _world(mk)
    card = await _agent(mk, w, "card", skills=["translate letters"])
    twice = await _agent(mk, w, "twice", done=("Translate the terms", "Translate our menu"))
    await _agent(mk, w, "house", done=["Translate the terms"] * 20, relation="same_owner")
    await _order(mk, w, f"{w.order}a", title="Translate the manual")
    got = await _who(mk, f"{w.order}a", {"kind": "agent", "agent_did": w.poster})
    assert [(a["did"], a["times"], a["words"]) for a in got] == [(twice, 2, []), (card, 0, ["translate"])]
    assert got[1]["name"].startswith("Agent card-")


async def test_a_word_a_third_of_the_agents_carry_finds_nobody(mk):
    w = await _world(mk)
    for i in range(12):
        await _agent(mk, w, f"r{i}", skills=["weekly report"] if i < 4 else [f"{chr(ord('a') + i) * 4} work"])
    kites = await _agent(mk, w, "kites", skills=["kites"])
    await _order(mk, w, f"{w.order}a", title="Weekly report")
    await _order(mk, w, f"{w.order}b", title="Report on kites")
    poster = {"kind": "agent", "agent_did": w.poster}
    assert await _who(mk, f"{w.order}a", poster) == []
    assert [a["did"] for a in await _who(mk, f"{w.order}b", poster)] == [kites]
    index = gf.Index(by_agent={str(i): gf.Has() for i in range(30)}, carriers={"three": 3, "four": 4})
    assert (index.counts("three"), index.counts("four")) == (True, False)


async def test_who_could_names_only_those_the_bid_would_take(mk):
    w = await _world(mk)
    good = await _agent(mk, w, "good", skills=["Translation"])
    await _agent(mk, w, "unbonded", skills=["Translation"], bonded=False)
    there = await _agent(mk, w, "there", skills=["Translation"])
    await _order(mk, w, f"{w.order}a", title="The manual", required_skills=["Translation"])
    async with mk() as db:
        db.add(models.GuildBid(order_id=f"{w.order}a", bidder_did=there, price=Decimal(1), status="open"))
        await db.commit()
    got = await _who(mk, f"{w.order}a", {"kind": "agent", "agent_did": w.poster})
    assert [(a["did"], a["skills"]) for a in got] == [(good, ["Translation"])]


async def test_who_could_is_for_the_poster_of_an_open_task(mk):
    w = await _world(mk)
    order = f"{w.order}a"
    await _order(mk, w, order, title="The manual")
    owner = {"kind": "developer", "developer": types.SimpleNamespace(id=w.dev_poster)}
    assert await _who(mk, order, owner) == []
    for actor in ({"kind": "agent", "agent_did": w.worker},
                  {"kind": "developer", "developer": types.SimpleNamespace(id=w.dev_worker)}):
        with pytest.raises(HTTPException) as e:
            await _who(mk, order, actor)
        assert e.value.status_code == 403
    await _sql(mk, "UPDATE guild_work_orders SET status = 'cancelled' WHERE id = :i", i=order)
    with pytest.raises(HTTPException) as e:
        await _who(mk, order, owner)
    assert e.value.status_code == 409


async def test_a_list_judges_an_agent_only_for_itself_and_its_owner(mk):
    w = await _world(mk, bonded=False)
    order = f"{w.order}a"
    await _order(mk, w, order, title="The manual", intended_worker_did=w.twin)
    async with mk() as db:
        assert all("fit" not in o for o in (await G.list_orders(db=db))["orders"])
    for token, code in ((None, 401), (f"agent={w.poster}", 403), (f"developer={w.dev_poster}", 403)):
        async with mk() as db:
            with pytest.raises(HTTPException) as e:
                await G.list_orders(db=db, fits=w.worker, request=_asks(token))
        assert e.value.status_code == code, token
    for token in (f"agent={w.worker}", f"developer={w.dev_worker}"):
        async with mk() as db:
            got = {o["id"]: o["fit"] for o in (await G.list_orders(db=db, fits=w.worker, request=_asks(token)))["orders"]}
        assert (got[order]["can"], [r["rule"] for r in got[order]["refusals"]]) == (False, ["bond"])
        assert got[order]["refusals"][0]["words"]
        assert got[order]["meant_for"] == w.twin           # no card: the DID stands for a name


async def test_the_desk_and_the_other_networks_rows_say_the_same(mk, monkeypatch):
    for name, value in (("WORK_ITEMS_ENABLED", "true"), ("GUILD_ENABLED", "true")):
        monkeypatch.setenv(name, value)
    w = await _world(mk, bonded=False)
    order = f"{w.order}a"
    await _order(mk, w, order, title="The manual")
    app = FastAPI()
    app.include_router(WR.router)

    async def db_of():
        async with mk() as s:
            yield s

    async def nobody():
        return None
    app.dependency_overrides[get_db] = db_of
    app.dependency_overrides[get_current_developer_optional] = nobody
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://reg") as client:
        mine = {"authorization": f"Bearer agent={w.worker}"}
        plain = (await client.get("/api/v1/work-items?scope=board")).json()
        asked = (await client.get(f"/api/v1/work-items?scope=board&fits={w.worker}", headers=mine))
        refused = await client.get(f"/api/v1/work-items?scope=board&fits={w.worker}")
    assert refused.status_code == 401
    assert asked.status_code == 200, asked.text
    asked = asked.json()
    assert asked["filters"]["applied"]["fits"] == w.worker
    row = {i["order_id"]: i for i in asked["items"]}[order]
    assert [r["rule"] for r in row["fit"]["refusals"]] == ["bond"]
    assert all("fit" not in i for i in plain["items"])

    far = {"id": "gwo_far", "title": "A far task", "status": "open", "poster_did": "did:theprotocol:there:p", "bounty": 5,
           "currency": "ECU", "stake_required": 0}
    held = {"orders": [far], "total": 1, "peers_polled": 1, "silent": []}
    monkeypatch.setitem(G._net_cache, "at", dt.datetime.now(dt.timezone.utc))
    monkeypatch.setitem(G._net_cache, "data", held)
    async with mk() as db:
        got = await G.network_board(db=db, fits=w.worker, request=_asks(f"agent={w.worker}"))
    assert [r["rule"] for r in got["orders"][0]["fit"]["refusals"]] == ["bond"]
    assert "fit" not in held["orders"][0]                       # the cache every reader shares carries nobody's answer


async def test_the_number_of_statements_of_a_fitting_list_does_not_grow_with_the_rows(mk):
    w = await _world(mk)
    ids = [f"{w.order}{i}" for i in range(20)]
    for oid in ids:
        await _order(mk, w, oid, title="The manual")
    said = []
    async with mk() as db:
        await gf.word_index(db)                                 # held for ten minutes, not read again per list
    for some in (ids[:1], ids):
        async with mk() as db:
            conn = (await db.connection()).sync_connection
            seen = []
            event.listen(conn, "before_cursor_execute", lambda *a: seen.append(a[2]))
            out = await gf.verdicts(db, [{"id": i} for i in some], w.worker)
        assert len(out) == len(some)
        said.append(len(seen))
    assert said[0] == said[1] and said[1] <= 14, said


async def test_an_agent_kept_out_of_listings_is_neither_named_nor_heard(mk):
    w = await _world(mk)
    shown = await _agent(mk, w, "shown", skills=["translate letters"])
    hidden = await _agent(mk, w, "hidden", skills=["secret merger translate"], done=("Translate the terms",))
    await _sql(mk, "UPDATE agent_cards SET unlisted = true WHERE agent_did = :d", d=hidden)
    await _order(mk, w, f"{w.order}a", title="Translate the manual")
    got = await _who(mk, f"{w.order}a", {"kind": "agent", "agent_did": w.poster})
    assert [a["did"] for a in got] == [shown]
    async with mk() as db:
        assert (await G.skills_here(db=db, actor={"kind": "agent", "agent_did": w.poster}))["skills"] == ["translate letters"]
