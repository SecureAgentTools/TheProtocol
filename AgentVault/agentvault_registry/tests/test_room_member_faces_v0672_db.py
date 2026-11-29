"""V0672 72-W2 (order gwo_a420167ad4815d2fdf12bdd0; the report in the work room, seq 627): a room's member list (GET /chat/rooms/{id}, chat_rooms.room_info)
carries what the side panel draws for each member: its kind and id (the face every view draws), a person's handle (its profile and a mention), a member
homed elsewhere's home (its mark and the link to it there), and for an agent of this registry assigned to the room's organization the presence that
organization's room reads (live or away), to a reader that presence admits anyway.

On a REAL Postgres, 70-C7's two registries (host a.example, home b.example) through the real routes. RED before: a member row carried key, name, role,
state and can_post only.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import datetime as dt
import os
import uuid

import pytest

if not os.environ.get("ORGS_TEST_DB"):
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

from sqlalchemy import text  # noqa: E402

from agentvault_registry import models  # noqa: E402
from tests import test_room_join_states_v0670_db as _c7  # noqa: E402
from tests.test_room_join_states_v0670_db import (  # noqa: E402
    ADA, ADA_KEY, HOME, LEAD, LEAD_AGENT, MAX, MOD, _ask_from_home, _call, _drain)

two = _c7.two       # 70-C7's fixture: two registries, real routes, one throwaway database
QUIET_AGENT = "did:theprotocol:a.example:0000000a-0000-4000-8000-00000000a11e"


async def _org_room(w, *, line_for_lead=True):
    """The room belongs to an organization the lead owns; the lead's agent and a second agent are assigned to it, the lead's with a live line."""
    org_id = str(uuid.uuid4())
    now = dt.datetime.now(dt.timezone.utc)
    async with w.host() as db:
        db.add(models.Organization(id=org_id, name="TheProtocol Sessions", slug=f"sessions-{org_id[:8]}", owner_id=1))
        await db.flush()
        db.add(models.OrganizationMember(id=str(uuid.uuid4()), organization_id=org_id, developer_id=1, role="owner"))
        db.add(models.Agent(did=QUIET_AGENT, client_id="quiet-agent", hashed_client_secret="x", creator_developer_id=1, status="active"))
        await db.flush()
        await db.execute(text("UPDATE agents SET organization_id = :o WHERE did IN (:a, :b)"), {"o": org_id, "a": LEAD_AGENT, "b": QUIET_AGENT})
        if line_for_lead:
            db.add(models.AgentStatusLine(agent_did=LEAD_AGENT, status_text="reviewing 72-W2", set_at=now,
                                          expires_at=now + dt.timedelta(hours=1)))
        await db.execute(text("UPDATE conversations SET org_id = :o WHERE id = :c"), {"o": org_id, "c": w.room})
        db.add(models.ConversationParticipant(conversation_id=w.room, ptype="agent", agent_did=QUIET_AGENT, role="member", state="active"))
        await db.commit()
    return org_id


async def _members(w, who):
    r = await _call(w, "host", who, "GET", f"/api/v1/chat/rooms/{w.room}")
    assert r.status_code == 200, r.text
    return {m["key"]: m for m in r.json()["members"]}


async def test_each_member_says_its_kind_its_id_its_handle_or_its_home(two):
    await _ask_from_home(two)
    r = await _call(two, "host", MOD, "POST", f"/api/v1/chat/rooms/{two.room}/act", json={"action": "accept", "member": ADA_KEY})
    assert r.status_code == 200, r.text
    await _drain(two)
    ms = await _members(two, LEAD)
    assert {k: (m["ptype"], m["pid"]) for k, m in ms.items()} == {
        "dev:1": ("developer", 1), "dev:3": ("developer", 3), f"agt:{LEAD_AGENT}": ("agent", LEAD_AGENT), ADA_KEY: ("remote", ADA_KEY)}
    assert (ms["dev:1"]["handle"], ms["dev:3"]["handle"]) == ("lead", "max")
    assert ms[ADA_KEY]["home"] == HOME and ms[ADA_KEY]["remote"] is True
    assert "home" not in ms["dev:1"] and "handle" not in ms[ADA_KEY]
    assert all("presence" not in m for m in ms.values())                      # the room belongs to no organization: no presence
    # the copy on Ada's registry: the host's members as remote addresses, each with its home
    async with two.home() as db:
        copy_id = (await db.execute(text("SELECT id FROM conversations WHERE remote_ref = :r"), {"r": two.room})).scalar()
    r = await _call(two, "home", ADA, "GET", f"/api/v1/chat/rooms/{copy_id}")
    assert r.status_code == 200, r.text
    copy = {m["key"]: m for m in r.json()["members"]}
    lead_there = [m for m in copy.values() if m["ptype"] == "remote" and str(m["pid"]).startswith(f"{LEAD_AGENT}@")]
    assert lead_there and lead_there[0]["home"] == "https://a.example"


async def test_an_agent_of_the_rooms_organization_shows_its_presence_to_a_reader_that_presence_admits(two):
    await _org_room(two)
    ms = await _members(two, LEAD)                                              # the organization's owner
    lead = ms[f"agt:{LEAD_AGENT}"]["presence"]
    assert lead["status"]["text"] == "reviewing 72-W2" and lead["last_active_at"] is None
    assert ms[f"agt:{QUIET_AGENT}"]["presence"] == {"status": None, "last_active_at": None}      # assigned, no live line: away
    assert "presence" not in ms["dev:1"] and "presence" not in ms["dev:3"]
    # a member of the room the organization does not admit reads the members, never the organization's presence
    others = await _members(two, MAX)
    assert set(others) == set(ms)
    assert all("presence" not in m for m in others.values())
