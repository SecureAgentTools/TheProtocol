"""V0673 73-P8 (order gwo_841bc55bb8992cf5b34ad14e; design 2 amendment 2, the lead's ruling in the work room: no new table, the decisions are P2's
org_compliance_events rows): the organization's members read what its compliance packs do, on a REAL PostgreSQL through the REAL route.

  GET /api/v1/organizations/{org_id}/compliance-pack     members only (an owner, an admin, a member, a guest; never a stranger)

Pinned: every rule of the closed vocabulary is listed with the packs that carry it, each with its own mode and its EFFECTIVE mode (the lower of the frame's and
the rule's: off, shadow, enforce); the frame's switch is named; the five outcomes (would_hold, held, released, would_refuse, refused) are counted BY RULE over
the last 30 days and only this organization's and only inside the window; the holds list shows each hold with its approval, held or released (a hold IS
the approval it asked: held = requested, released = consumed), newest first, and an act's facts are an allow-list (never the whole detail). A stranger is
refused; the route writes nothing. RED before: no route, no view.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import datetime as dt
import os

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

import httpx  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from sqlalchemy import func, select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import pack_rules as pr  # noqa: E402

ORG, OTHER = "org-a", "org-b"
PACKS = {
    "board": {"approval_thresholds": {"payment_amount": 100, "contract_amount": 1000, "mode": "enforce"},
              "retention": {"chat_message_days": 30, "mode": "shadow"}},
    "region": {"data_residency": {"regions": ["EU"]}},                  # no mode: reads as shadow
}


@pytest.fixture
async def world(monkeypatch):
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    async with mk() as s:
        for i in (1, 2, 3, 4, 9):
            s.add(models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.org", hashed_password="x", handle=f"d{i}", is_verified=True))
        await s.flush()
        s.add(models.Organization(id=ORG, name="Sessions", slug="sessions", owner_id=1, is_active=True, settings={"compliance_packs": PACKS}))
        s.add(models.Organization(id=OTHER, name="Others", slug="others", owner_id=9, is_active=True, settings={}))
        await s.flush()
        for n, (dev, role) in enumerate(((1, "owner"), (2, "admin"), (3, "member"), (4, "guest")), 1):
            s.add(models.OrganizationMember(id=f"om-{n}", organization_id=ORG, developer_id=dev, role=role, is_active=True))
        s.add(models.OrganizationMember(id="om-9", organization_id=OTHER, developer_id=9, role="owner", is_active=True))
        await s.commit()
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "shadow")
    yield mk
    await engine.dispose()


class Caller:
    def __init__(self, mk):
        from fastapi import FastAPI
        from agentvault_registry import database
        from agentvault_registry.errors import register_error_handlers
        from agentvault_registry.routers import org_compliance_pack as route
        from agentvault_registry.security import get_current_actor_for_read_or_key
        self.who = None
        app = FastAPI()
        register_error_handlers(app)
        app.include_router(route.router)

        async def get_db():
            async with mk() as s:
                yield s
        app.dependency_overrides[database.get_db] = get_db
        app.dependency_overrides[get_current_actor_for_read_or_key] = lambda: self.who
        self.app = app

    def as_dev(self, dev_id):
        dev = SimpleNamespace(id=dev_id, name=f"d{dev_id}", handle=f"d{dev_id}", email=f"d{dev_id}@example.org")
        self.who = {"kind": "developer", "developer": dev}
        return self

    async def get(self, org=ORG):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://reg.test") as c:
            return await c.get(f"/api/v1/organizations/{org}/compliance-pack")


async def _event(mk, *, org=ORG, rule="approval_thresholds", pack="board", outcome="held", approval=None, days_ago=0, detail=None):
    async with mk() as s:
        await pr.record_event(s, org_id=org, rule=rule, pack=pack, outcome=outcome, approval_id=approval, rail="POST /api/v1/teg/transfer",
                              actor="did:theprotocol:a.example:p1", act_sha256="a" * 64, detail=detail or {"kind": "payment", "amount": "500", "currency": "AVT"})
        if days_ago:
            await s.execute(text("UPDATE org_compliance_events SET at = now() - make_interval(days => :d) WHERE id = (SELECT max(id) FROM org_compliance_events)"),
                            {"d": days_ago})
        await s.commit()


async def test_every_member_reads_it_and_a_stranger_does_not(world):
    c = Caller(world)
    for dev in (1, 2, 3, 4):                                            # owner, admin, member, guest
        r = await c.as_dev(dev).get()
        assert r.status_code == 200, (dev, r.text)
    r = await c.as_dev(9).get()                                         # an owner of another organization
    assert r.status_code in (403, 404), r.text


async def test_each_rule_is_listed_with_its_own_and_its_effective_mode(world):
    r = (await Caller(world).as_dev(3).get()).json()
    assert r["org_id"] == ORG and r["frame_mode"] == "shadow" and r["active"] is True
    by = {x["rule"]: x for x in r["rules"]}
    assert list(by) == ["data_residency", "retention", "approval_thresholds", "reporting"]        # the closed vocabulary, in the module's order
    hold = by["approval_thresholds"]["packs"]
    assert [(p["pack"], p["own_mode"], p["effective_mode"]) for p in hold] == [("board", "enforce", "shadow")]      # the frame is shadow: the lower wins
    assert hold[0]["values"] == {"payment_amount": 100, "contract_amount": 1000}                    # the rule's fields, never its mode
    assert [(p["pack"], p["own_mode"], p["effective_mode"]) for p in by["retention"]["packs"]] == [("board", "shadow", "shadow")]
    assert [(p["pack"], p["own_mode"]) for p in by["data_residency"]["packs"]] == [("region", "shadow")]     # no mode of its own reads as shadow
    assert by["reporting"]["packs"] == []                                                          # no pack carries it


async def test_the_frames_switch_lowers_every_rule_and_off_acts_on_nothing(world, monkeypatch):
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "enforce")
    by = {x["rule"]: x for x in (await Caller(world).as_dev(3).get()).json()["rules"]}
    assert by["approval_thresholds"]["packs"][0]["effective_mode"] == "enforce"                     # frame enforce + rule enforce
    assert by["retention"]["packs"][0]["effective_mode"] == "shadow"                                # the rule's own mode is lower
    monkeypatch.delenv("COMPLIANCE_PACKS_MODE", raising=False)
    r = (await Caller(world).as_dev(3).get()).json()
    assert r["frame_mode"] == "off" and r["active"] is False
    assert {p["effective_mode"] for x in r["rules"] for p in x["packs"]} == {"off"}                 # the packs are still listed: nothing acts
    assert {p["own_mode"] for x in r["rules"] for p in x["packs"]} == {"enforce", "shadow"}


async def test_the_five_outcomes_are_counted_by_rule_over_thirty_days_for_this_organization_only(world):
    for outcome in ("would_hold", "would_hold", "held", "released"):
        await _event(world, outcome=outcome)
    await _event(world, rule="data_residency", pack="region", outcome="would_refuse")
    await _event(world, rule="data_residency", pack="region", outcome="refused")
    await _event(world, outcome="held", days_ago=40)                                                 # outside the window
    await _event(world, org=OTHER, outcome="held")                                                   # another organization's
    r = (await Caller(world).as_dev(4).get()).json()
    assert r["window_days"] == 30
    c = r["counts"]
    assert c["approval_thresholds"] == {"would_hold": 2, "held": 1, "released": 1, "would_refuse": 0, "refused": 0}
    assert c["data_residency"] == {"would_hold": 0, "held": 0, "released": 0, "would_refuse": 1, "refused": 1}
    assert c["retention"] == {k: 0 for k in ("would_hold", "held", "released", "would_refuse", "refused")}       # every rule is present, with zeros
    assert set(c) == {"data_residency", "retention", "approval_thresholds", "reporting"}


async def test_a_hold_is_its_approval_held_until_it_is_released_newest_first_and_facts_are_an_allow_list(world):
    await _event(world, outcome="held", approval="apr_old", days_ago=3, detail={"kind": "payment", "amount": "500", "currency": "AVT", "threshold": "100", "secret": "x"})
    await _event(world, outcome="released", approval="apr_old", days_ago=2)
    await _event(world, outcome="held", approval="apr_new", detail={"kind": "contract", "amount": "5000", "currency": "AVT", "threshold": "1000",
                                                                   "counterparty": "did:theprotocol:a.example:p2", "not_asked": "no owner room"})
    await _event(world, outcome="would_hold", approval=None)                                         # a shadow decision is not a hold
    r = (await Caller(world).as_dev(3).get()).json()
    holds = r["holds"]
    assert [h["approval_id"] for h in holds] == ["apr_new", "apr_old"]                                # newest first
    assert [h["status"] for h in holds] == ["held", "released"]
    assert holds[1]["released_at"] is not None and holds[0]["released_at"] is None
    assert holds[0]["rule"] == "approval_thresholds" and holds[0]["pack"] == "board" and holds[0]["rail"] == "POST /api/v1/teg/transfer"
    assert holds[0]["act"] == {"kind": "contract", "amount": "5000", "currency": "AVT", "threshold": "1000",
                               "counterparty": "did:theprotocol:a.example:p2", "not_asked": "no owner room"}
    assert "secret" not in holds[1]["act"] and holds[1]["act"]["amount"] == "500"                     # an allow-list of keys, not the detail
    assert "act_sha256" not in holds[0] and "actor" not in holds[0]


async def test_the_route_writes_nothing(world):
    await _event(world, outcome="held", approval="apr_1")
    async with world() as s:
        before = (await s.execute(select(func.count()).select_from(models.OrgComplianceEvent))).scalar_one()
    await Caller(world).as_dev(3).get()
    async with world() as s:
        assert (await s.execute(select(func.count()).select_from(models.OrgComplianceEvent))).scalar_one() == before
