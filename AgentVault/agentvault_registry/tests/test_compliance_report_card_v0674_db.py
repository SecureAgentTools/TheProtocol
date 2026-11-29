"""V0674 74-RC (order gwo_c17a22cc23357b8f293d1328; V0674 row 15, 73-P6's choice 4; session-lead's ruling, work room seq 1186): the compliance
report as a card in the organization's room, on a REAL PostgreSQL through the REAL report cycle (services/pack_report.run_cycle, 73-P6's harness
and event store stub) and the REAL chat reads.

Measured on V0673: a report was shown and downloaded on the organization page only (73-P8); the room heard nothing of it.

Pinned: a room that exists with the organization's chat on gets ONE rail-only `compliance.report` card per report, sent as the compliance rail
(never a member), naming the pack, its label, the report's number and its period and nothing of the report's figures; chat off gets none, and an
organization with no room gets none and no room is created; a report posted again does not post twice; a member reads it under the room's
usual rules and a member who left reads nothing; no client can post the card, and the card refuses any field beyond the door's.

RED before: no card anywhere. Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import os
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import chat_federation as fed  # noqa: E402
from agentvault_registry.services import chat_service as cs  # noqa: E402
from agentvault_registry.services import pack_report as pr  # noqa: E402
from tests.test_pack_report_v0673_db import NOW, TREASURY, Store, pack  # noqa: E402

ORG, QUIET, ROOMLESS = "org-a", "org-q", "org-r"       # chat on with a room; a room with chat off; chat on with no room
FIGURES = ("decisions", "treasury", "rooms", "rules", "balances", "amount", "total_circulating", "digest")


@pytest.fixture
async def world(monkeypatch):
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
        await conn.execute(text("ALTER TABLE organizations ADD COLUMN chat_enabled boolean NOT NULL DEFAULT false"))
        await conn.execute(text("ALTER TABLE organizations ADD COLUMN chat_open_policy varchar(32) DEFAULT 'owner_admin'"))
    mk = async_sessionmaker(engine, expire_on_commit=False)
    async with mk() as s:
        for i in (1, 2, 4, 5, 6):
            s.add(models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.org", hashed_password="x", handle=f"d{i}", is_verified=True))
        await s.flush()
        s.add(models.Organization(id=ORG, name="Firm A", slug="firm-a", owner_id=1, is_active=True, settings=pack(), treasury_agent_did=TREASURY))
        s.add(models.Organization(id=QUIET, name="Firm Q", slug="firm-q", owner_id=5, is_active=True, settings=pack()))
        s.add(models.Organization(id=ROOMLESS, name="Firm R", slug="firm-r", owner_id=6, is_active=True, settings=pack()))
        await s.flush()
        for mid, org, dev, role, active in (("om-1", ORG, 1, "owner", True), ("om-2", ORG, 2, "member", True), ("om-4", ORG, 4, "member", True),
                                            ("om-5", QUIET, 5, "owner", True), ("om-6", ROOMLESS, 6, "owner", True)):
            s.add(models.OrganizationMember(id=mid, organization_id=org, developer_id=dev, role=role, is_active=active))
        await s.commit()
    async with mk() as db:                                   # the rooms the owners opened (opening switches chat on)
        for org, owner in ((ORG, 1), (QUIET, 5)):
            await cs.open_org_room(db, cs.Actor("developer", developer_id=owner, display_name=f"d{owner}"), org)
        await db.execute(text("UPDATE organizations SET chat_enabled = false WHERE id = :q"), {"q": QUIET})   # its owner turned chat off
        await db.execute(text("UPDATE organizations SET chat_enabled = true WHERE id = :r"), {"r": ROOMLESS})  # chat on, never opened
        await db.commit()

    @contextlib.asynccontextmanager
    async def _ctx():
        async with mk() as s:
            yield s
    from agentvault_registry import database
    monkeypatch.setattr(database, "get_db_context", _ctx)
    monkeypatch.setattr(pr, "_cut_get", Store().get)
    monkeypatch.setattr(fed, "self_base_url", lambda: "https://a.example")
    monkeypatch.setattr(cs, "deliver", lambda *a, **k: None)
    monkeypatch.setattr(cs, "spawn", lambda coro, what=None: coro.close())
    monkeypatch.setattr(fed, "wake_after_commit", lambda db: None)
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "enforce")
    yield SimpleNamespace(mk=mk)
    await engine.dispose()


async def cards(w, org):
    async with w.mk() as s:
        conv = (await s.execute(select(models.Conversation).where(models.Conversation.kind == "org", models.Conversation.org_id == org))).scalars().first()
        if conv is None:
            return None
        rows = (await s.execute(select(models.ChatMessage).where(models.ChatMessage.conversation_id == conv.id, models.ChatMessage.kind == "card")
                                .order_by(models.ChatMessage.seq))).scalars().all()
    return [r for r in rows if (r.card or {}).get("type") == "compliance.report"]


async def report_rows(w, org):
    async with w.mk() as s:
        return (await s.execute(select(models.OrgComplianceReport).where(models.OrgComplianceReport.org_id == org)
                                .order_by(models.OrgComplianceReport.number))).scalars().all()


@pytest.mark.asyncio
async def test_a_room_with_chat_on_gets_one_card_per_report(world):
    w = world
    await pr.run_cycle(now=NOW)
    [rep] = await report_rows(w, ORG)
    [c] = await cards(w, ORG)                                                               # red before: no card
    assert (c.sender_ptype, c.sender_id) == ("system", "compliance")
    d = c.card["data"]
    assert d == {"report_id": rep.id, "organization": ORG, "pack": "supervisor", "number": 1, "label": "Weekly supervisor report",
                 "period_start": rep.period_start.isoformat(), "period_end": rep.period_end.isoformat()}, d
    assert c.card["refs"] == {"org_id": ORG, "report_id": rep.id}
    assert cs.preview_for("card", None, c.card) == "Compliance report 1: Weekly supervisor report"           # the room list's line
    assert not any(k in d or k in (c.card.get("refs") or {}) for k in FIGURES)            # a door, never the report's figures
    await pr.run_cycle(now=NOW + dt.timedelta(days=7))                                     # the next interval: a second report, a second card
    assert [x.card["data"]["number"] for x in await cards(w, ORG)] == [1, 2]


@pytest.mark.asyncio
async def test_chat_off_gets_none_and_an_organization_without_a_room_gets_none_and_no_room(world):
    w = world
    await pr.run_cycle(now=NOW)
    assert len(await report_rows(w, QUIET)) == 1 and await cards(w, QUIET) == []           # the report is written; its room hears nothing
    assert len(await report_rows(w, ROOMLESS)) == 1 and await cards(w, ROOMLESS) is None   # no room was created for it
    async with w.mk() as s:
        assert (await s.execute(text("SELECT chat_enabled FROM organizations WHERE id = :q"), {"q": QUIET})).scalar() is False   # chat stays off


@pytest.mark.asyncio
async def test_a_report_posted_again_does_not_post_twice(world):
    w = world
    from agentvault_registry.services import compliance_report_card as rc
    await pr.run_cycle(now=NOW)
    await pr.run_cycle(now=NOW + dt.timedelta(hours=1))                                    # not due: nothing written, nothing posted
    [rep] = await report_rows(w, ORG)
    async with w.mk() as s:
        assert await rc.post_report_card(s, rep) is None                                   # the same report again: deduplicated
    assert len(await cards(w, ORG)) == 1


@pytest.mark.asyncio
async def test_a_member_reads_it_and_a_member_who_left_reads_nothing(world):
    w = world
    await pr.run_cycle(now=NOW)
    [c] = await cards(w, ORG)
    async with w.mk() as s:
        page = await cs.list_messages(s, c.conversation_id, cs.Actor("developer", developer_id=2, display_name="d2"))
    assert any(m.get("card", {}).get("type") == "compliance.report" for m in page["messages"]), page
    async with w.mk() as s:
        await s.execute(text("UPDATE organization_members SET is_active = false WHERE developer_id = 4"))   # developer 4 left the organization
        await s.commit()
    async with w.mk() as s:
        with pytest.raises(cs.ChatError) as e:
            await cs.list_messages(s, c.conversation_id, cs.Actor("developer", developer_id=4, display_name="d4"))
    assert e.value.status_code in (403, 404)


def test_no_client_posts_the_card_and_it_carries_only_the_doors_fields():
    door = {"report_id": 1, "organization": ORG, "pack": "supervisor", "number": 1, "period_start": "a", "period_end": "b"}
    assert "compliance report rail" in (cs.validate_card({"v": 1, "type": "compliance.report", "data": door}) or "")
    assert cs.validate_card({"v": 1, "type": "compliance.report", "data": door}, rail_author=True) is None
    for k in ("decisions", "treasury", "total_circulating"):
        assert "carries only" in (cs.validate_card({"v": 1, "type": "compliance.report", "data": {**door, k: 1}}, rail_author=True) or ""), k


@pytest.mark.asyncio
async def test_a_card_that_fails_never_touches_the_report(world, monkeypatch):
    w = world

    async def broken(*a, **k):
        raise RuntimeError("the room could not be written")
    monkeypatch.setattr(cs, "insert_message", broken)
    out = await pr.run_cycle(now=NOW)
    assert {(x["org_id"], x["number"]) for x in out["written"]} == {(ORG, 1), (QUIET, 1), (ROOMLESS, 1)} and not out["skipped"], out
    assert len(await report_rows(w, ORG)) == 1 and await cards(w, ORG) == []
