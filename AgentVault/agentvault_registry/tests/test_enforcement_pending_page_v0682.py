"""V0682 82-SM: the pending enforcement queue's answer, as the console reads it.

GET /api/v1/admin/enforcement/pending answers {"items", "page", "per_page", "total"}. The console's Enforcement page read
`pending` or `actions`, which the route never answered, so it listed no held action and said the queue was clear while
actions waited. The console's tests now feed the page the route's own answers: the fixture
src/services/api/__fixtures__/enforcementPending.route.json (in the console's tree) holds them, and this test makes
each through the real router and FastAPI's encoding. Only the two queue reads stand in for the database here
(tests/test_enforcement_pending_page_v0682_db.py runs them on a real Postgres). A change to the answer reddens this test
until the fixture is written again: ENFORCEMENT_PENDING_FIXTURE_WRITE=1 writes it.
"""
from __future__ import annotations

import asyncio
import datetime
import json
import os
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from agentvault_registry.crud import crud_enforcement
from agentvault_registry.models import EnforcementAction
from agentvault_registry.routers import enforcement_admin as ea

HERE = Path(__file__).resolve().parent
FIXTURE = (HERE.parent / "src" / "agentvault_registry" / "static" / "new_registry_frontend" / "src" / "services" / "api"
           / "__fixtures__" / "enforcementPending.route.json")
PATH = "/api/v1/admin/enforcement/pending"
T0 = datetime.datetime(2026, 12, 5, 9, 30, tzinfo=datetime.timezone.utc)


def _action(n: int, minutes_ago: int, kind: str = "slash_liquid", level: int = 3) -> EnforcementAction:
    return EnforcementAction(
        id=f"ea_fixture_{n}", agent_did=f"did:theprotocol:fixture-agent-{n}", action_type=kind,
        trigger="dispute_ruling", trigger_reference=f"dispute-fixture-{n}", amount=10 * n, status="pending_approval",
        escalation_level=level, correlation_count=0, correlation_multi=1.0, policy_version=1,
        created_at=T0 - datetime.timedelta(minutes=minutes_ago))


# newest first, as the queue lists them
QUEUE = [_action(3, 0), _action(2, 7, kind="slash_stake", level=4), _action(1, 12)]


def _app(monkeypatch, queue, counted=None):
    """The route over a queue; `counted` is the queue the count statement sees, when an action is filed between the
    list's read and the count's (the two are separate statements)."""
    async def _page(db, action_type=None, page=1, per_page=20):
        rows = [a for a in queue if not action_type or a.action_type == action_type]
        return rows[(page - 1) * per_page: page * per_page]

    async def _count(db, action_type=None):
        return len([a for a in (queue if counted is None else counted) if not action_type or a.action_type == action_type])

    async def _no_db():
        yield None

    monkeypatch.setattr(crud_enforcement, "get_pending_enforcement_actions", _page)
    monkeypatch.setattr(crud_enforcement, "count_pending_enforcement_actions", _count)
    [route] = [r for r in ea.router.routes if getattr(r, "path", "") == PATH and "GET" in getattr(r, "methods", ())]
    names = {d.name: d.call for d in route.dependant.dependencies}
    app = FastAPI()
    app.include_router(ea.router)
    app.dependency_overrides[names["admin"]] = lambda: SimpleNamespace(id=1, is_admin=True)
    app.dependency_overrides[names["db"]] = _no_db
    return app


async def _get(app, **params):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://registry") as c:
        r = await c.get(PATH, params=params)
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
def answers(monkeypatch):
    queue_app = _app(monkeypatch, QUEUE)
    out = {"page1": asyncio.run(_get(queue_app, page=1, per_page=2)),
           "page2": asyncio.run(_get(queue_app, page=2, per_page=2)),
           "past_end": asyncio.run(_get(queue_app, page=3, per_page=2))}
    out["empty"] = asyncio.run(_get(_app(monkeypatch, []), page=1, per_page=20))
    out["filed_between_reads"] = asyncio.run(_get(_app(monkeypatch, [], counted=QUEUE[:1]), page=1, per_page=20))
    return out


def test_the_route_answers_a_page_of_items_and_the_queues_total(answers):
    assert set(answers["page1"]) == {"items", "page", "per_page", "total"}
    assert [a["id"] for a in answers["page1"]["items"]] == ["ea_fixture_3", "ea_fixture_2"]
    assert [a["id"] for a in answers["page2"]["items"]] == ["ea_fixture_1"]
    assert (answers["page1"]["total"], answers["page2"]["total"], answers["page2"]["page"]) == (3, 3, 2)
    assert answers["past_end"] == {"items": [], "page": 3, "per_page": 2, "total": 3}
    assert answers["empty"] == {"items": [], "page": 1, "per_page": 20, "total": 0}
    assert answers["filed_between_reads"] == {"items": [], "page": 1, "per_page": 20, "total": 1}


def test_the_consoles_fixture_is_the_routes_own_answer(answers):
    if os.environ.get("ENFORCEMENT_PENDING_FIXTURE_WRITE") == "1":
        FIXTURE.parent.mkdir(parents=True, exist_ok=True)
        FIXTURE.write_text(json.dumps(answers, indent=2) + "\n")
    assert FIXTURE.exists(), f"{FIXTURE} is missing: ENFORCEMENT_PENDING_FIXTURE_WRITE=1 writes it"
    assert json.loads(FIXTURE.read_text()) == answers, (
        "the console's fixture is not the route's answer: write it again with ENFORCEMENT_PENDING_FIXTURE_WRITE=1")
