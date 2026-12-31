"""91-CA (A3), on a REAL PostgreSQL through the REAL routes and the REAL fan-out: a card rings those who decide.

RED before: in a room an organization owns, the deciders of a request were read for the organization's own room only, so the
owner got the plain, silent notice.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import os

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

from sqlalchemy import text  # noqa: E402

from agentvault_registry import database, models  # noqa: E402
from agentvault_registry.background_tasks import push_notify  # noqa: E402
from agentvault_registry.services import chat_approvals as ca  # noqa: E402
from agentvault_registry.services import chat_service as cs  # noqa: E402
from tests.test_room_org_approvals_v0670_db import ASKER, ORG_A, Caller, _room, maker  # noqa: E402,F401

OWNER, APPROVER, MEMBER = 1, 3, 5
DELIVER = cs.deliver                                        # taken before the room's fixture stubs it


@pytest.fixture
async def w(maker, monkeypatch):
    """The work room of organization A: its owner (developer 1), a named approver (3) and a plain member (5), all seated."""
    async with maker() as s:
        s.add(models.Developer(id=MEMBER, name="d5", email="d5@example.org", hashed_password="x", handle="d5", is_verified=True))
        await s.flush()
        for i, (dev, can) in enumerate(((APPROVER, True), (MEMBER, False))):
            s.add(models.OrganizationMember(id=f"om-a-{i + 2}", organization_id=ORG_A, developer_id=dev, role="member",
                                            is_active=True, can_approve=can))
        await s.commit()
    cid = await _room(maker)
    async with maker() as s:
        s.add(models.ConversationParticipant(conversation_id=cid, ptype="developer", developer_id=MEMBER, role="member",
                                             state="active"))
        await s.execute(text("UPDATE conversations SET org_id = :o WHERE id = :c"), {"o": ORG_A, "c": cid})
        await s.commit()

    rung, waiting = [], []

    async def _notify(event, devs, **kw):
        rung.extend((d, event) for d in devs)

    async def _nothing(*a, **k):
        return 0
    monkeypatch.setattr(database, "AsyncSessionLocal", maker)
    monkeypatch.setattr(cs, "deliver", DELIVER)
    monkeypatch.setattr(push_notify, "notify", _notify)
    monkeypatch.setattr(cs, "_tell_agent_owners", _nothing)
    monkeypatch.setattr(cs, "spawn", lambda coro, what=None: waiting.append(coro))

    async def ask(ref, **over):
        r = await Caller(maker).as_agent(ASKER).call("POST", f"/conversations/{cid}/approvals",
                                                     {"client_ref": ref, "title": "Roll to production", **over})
        assert r.status_code == 201, r.text
        while waiting:                                       # the offline notices go after the answer
            await waiting.pop(0)
        return r.json()

    async def sql(query, **values):
        async with maker() as s:
            await s.execute(text(query), values)
            await s.commit()

    yield type("World", (), {"mk": maker, "cid": cid, "ask": staticmethod(ask), "sql": staticmethod(sql), "rung": rung})


async def test_the_owner_and_an_approver_are_asked_and_a_plain_member_is_told(w):
    await w.ask("ref-91ca-ring-001")
    assert sorted(w.rung) == [(OWNER, "chat.approval_requested"), (APPROVER, "chat.approval_requested"), (MEMBER, "chat.message")]


async def test_a_choice_asks_them_with_its_own_type(w):
    await w.ask("ref-91ca-choice-01", options=["one", "two"])
    assert (OWNER, "chat.choice_requested") in w.rung and (APPROVER, "chat.choice_requested") in w.rung, w.rung


async def test_a_muted_room_still_rings_the_owner_and_nobody_else(w):
    await w.sql("UPDATE conversation_participants SET muted = true")
    await w.ask("ref-91ca-muted-001")
    assert sorted(w.rung) == [(OWNER, "chat.approval_requested"), (APPROVER, "chat.approval_requested")]


async def test_a_decider_without_a_seat_is_not_asked_and_a_room_hosted_elsewhere_asks_nobody(w):
    everyone = [OWNER, APPROVER, MEMBER]
    async with w.mk() as s:
        assert await ca.deciders_among(w.cid, everyone, db=s) == {OWNER, APPROVER}
    await w.sql("UPDATE conversation_participants SET state = 'left' WHERE developer_id = :d", d=APPROVER)
    async with w.mk() as s:
        assert await ca.deciders_among(w.cid, everyone, db=s) == {OWNER}
    await w.sql("UPDATE conversations SET host_registry = 'https://b.example' WHERE id = :c", c=w.cid)
    async with w.mk() as s:
        assert await ca.deciders_among(w.cid, everyone, db=s) == set()


async def test_the_answer_says_how_many_of_the_room_can_decide_and_says_when_it_is_nobody(w):
    first = await w.ask("ref-91ca-count-001")
    assert first["deciders_here"] == 2 and "note" not in first, first
    assert (await w.ask("ref-91ca-count-001"))["deciders_here"] == 2                    # the same ask again
    await w.sql("UPDATE conversation_participants SET state = 'left' WHERE developer_id IN (1, 3)")
    nobody = await w.ask("ref-91ca-count-002")                                           # asked all the same
    assert nobody["deciders_here"] == 0 and nobody["note"] == "Nobody in this room can decide this", nobody


async def test_the_rooms_list_says_it_for_every_waiting_request(w):
    await w.ask("ref-91ca-list-0001")

    async def listed():
        r = await Caller(w.mk).as_dev(MEMBER).call("GET", f"/conversations/{w.cid}/approvals")
        assert r.status_code == 200, r.text
        return [i["deciders_here"] for i in r.json()["items"]]
    assert await listed() == [2]
    await w.sql("UPDATE organization_members SET can_approve = false")
    assert await listed() == [1]                                                         # the owner, live
    await w.sql("UPDATE conversation_participants SET state = 'left' WHERE developer_id = 1")
    assert await listed() == [0]


async def test_in_the_organizations_own_room_its_members_count_seated_or_not(w):
    async with w.mk() as s:
        s.add(models.Conversation(id="org-room-a", kind="org", title="TheProtocol Sessions", org_id=ORG_A,
                                  created_by_ptype="system", created_by_id="genesis"))
        await s.commit()
    async with w.mk() as s:
        conv = await s.get(models.Conversation, "org-room-a")
        assert await ca.deciders_here(s, conv) == {OWNER, APPROVER}
    await w.sql("UPDATE organization_members SET is_active = false WHERE developer_id = :d", d=APPROVER)
    async with w.mk() as s:
        conv = await s.get(models.Conversation, "org-room-a")
        assert await ca.deciders_here(s, conv) == {OWNER}


def test_a_member_who_asked_does_not_count_for_their_own_ask():
    assert ca.who_can_decide({1, 3}, 3) == {"deciders_here": 1}
    assert ca.who_can_decide({3}, 3) == {"deciders_here": 0, "note": ca.NOBODY_DECIDES}
    assert ca.who_can_decide({1, 3}) == {"deciders_here": 2}


async def test_a_count_that_cannot_be_read_never_turns_a_stored_request_into_an_error(w, monkeypatch):
    async def broken(db, conv):
        raise RuntimeError("the database went away")
    monkeypatch.setattr(ca, "deciders_here", broken)
    answer = await w.ask("ref-91ca-broken-01")
    assert answer["approval"]["status"] == "pending" and "deciders_here" not in answer and "note" not in answer, answer
