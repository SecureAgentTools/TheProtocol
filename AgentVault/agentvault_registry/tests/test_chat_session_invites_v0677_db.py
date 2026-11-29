"""V0677 77-SI (order gwo_d29abaeaa6f42c89cf63ff57; sessionlogs2026/DESIGN_2026-11-25_CHAT_LINK.md, part 4 "Add a session", rules 2 and 4):
session invites on a REAL PostgreSQL, through the routes (the registry's error handlers, its real token checks).

  - the four refusals, each by name: an invite used twice, an expired one, one for someone else's agent (one answer for a DID with no
    agent), one for a room the issuer cannot seat the agent into (another organization's room, a room it has not joined, a conversation
    that is no room, a room that is not here, a seat that left or waits, an archived room), and an agent that cannot act;
  - the contract with the two doubles: the body the console's "Add a session" sends (77-LA, chatApi.sessionInvite) and what it reads, and
    the runner's init --invite (77-LR1, 77-LR2): the agent's own token, the invite, and the rooms its session.yaml takes;
  - the redeem seats the agent it names, in the rooms it names, once, with the role's wake mode on a seat it makes (a seat the agent held
    keeps its mode, chosen or not), each change one room.wake line delivered as the route delivers it; two redeems held at the claim
    until both have read the invite seat once; a room that goes between the redeem's check and its act is that room's refusal;
  - only the agent's own token redeems it (a developer's, an owner's session and another agent's are refused, and the invite stays unused);
  - the owner's authority is read again at the redeem (the owner, the account, the session, the room's rule);
  - the invite is kept as its sha256 only, its audit rows name its row id and never the invite, a failed audit write takes back nothing,
    and an owner holds 20 open invites at most;
  - an agent seated by an invite decides no approval (the decide route refuses its token, the approval stays pending);
  - migration 0281 builds the model's table and takes it back (downgraded to the revision it is chained on, wherever the cut puts it).
Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE. Red before: no module chat_session_invites, no table.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

import httpx  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models, security  # noqa: E402
from agentvault_registry.database import get_db  # noqa: E402
from agentvault_registry.errors import register_error_handlers  # noqa: E402
from agentvault_registry.routers import chat as chat_routes  # noqa: E402
from agentvault_registry.routers import chat_session_invites as R  # noqa: E402
from agentvault_registry.services import chat_service as cs  # noqa: E402
from agentvault_registry.services import chat_session_invites as svc  # noqa: E402

REG = "https://eu.invites.example"
ALEMBIC = pathlib.Path(__file__).resolve().parents[1] / "alembic"
#: the revision 0281 is chained on (read from the file: the V0677 cut re-chains it, and later revisions may follow it)
DOWN_REV = re.search(r'^down_revision = "([^"]+)"$', (ALEMBIC / "versions" / "0281_chat_session_invites.py").read_text(), re.M).group(1)
THEN = dt.datetime(2026, 11, 1, tzinfo=dt.timezone.utc)
# DIDs and room ids without "_" or "%": the seat lookup compares DIDs with ILIKE
CODE, LEAD, SET, THEIRS, LONER = ("did:theprotocol:si-code", "did:theprotocol:si-lead", "did:theprotocol:si-set",
                                  "did:theprotocol:si-theirs", "did:theprotocol:si-loner")
ROOM_S, ROOM_X, ROOM_R, ROOM_R2, DM = "room-s", "room-x", "room-r", "room-r2", "dm-1-3"
CONSOLE_INVITE = re.compile(r"^[A-Za-z0-9._~-]{8,200}$")         # 77-LA's runnerCommand rule (services/chat/addSession.ts)
RUNNER_ROOM = re.compile(r"^room:[^@\s]+@https?://[^\s]+$")      # 77-LR1's session.yaml rooms[] (theprotocol/chat/spec.py SCHEMA)


@pytest.fixture
async def w(monkeypatch):
    monkeypatch.setenv(svc.SWITCH, "true")
    monkeypatch.setenv("PUBLIC_BASE_URL", REG)
    delivered = []
    monkeypatch.setattr(cs, "deliver", lambda conv_id, kind, message, recipients, name, **k: delivered.append((conv_id, message)))
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
        from agentvault_registry.security_oauth import audit_logger as al
        values = ", ".join(f"'{e.value}'" for e in al.SecurityEventType)
        await conn.execute(text(f"CREATE TYPE security_event_type AS ENUM ({values})"))
        await conn.run_sync(al.Base.metadata.create_all)                     # the audit trail, as production has it
    mk = async_sessionmaker(engine, expire_on_commit=False)
    async with mk() as s:
        for i in (1, 2, 3):
            s.add(models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.org", hashed_password="x", handle=f"d{i}", is_verified=True))
        await s.flush()
        for oid, owner in (("org-s", 1), ("org-x", 3)):
            s.add(models.Organization(id=oid, name=oid, slug=oid, owner_id=owner, created_at=THEN, updated_at=THEN))
        await s.flush()
        for oid, dev, role in (("org-s", 1, "owner"), ("org-s", 2, "member"), ("org-x", 3, "owner")):
            s.add(models.OrganizationMember(id=f"m-{oid}-{dev}", organization_id=oid, developer_id=dev, role=role, is_active=True))
        for did, dev, org in ((CODE, 1, "org-s"), (LEAD, 1, "org-s"), (SET, 1, "org-s"), (THEIRS, 2, "org-s"), (LONER, 1, None)):
            s.add(models.Agent(did=did, client_id="client-" + did.split(":")[-1], hashed_client_secret="x", creator_developer_id=dev, status="active",
                               created_at=THEN, organization_id=org))
        await s.flush()
        C = models.Conversation
        s.add_all([C(id=ROOM_S, kind="org", org_id="org-s", title="org-s", created_by_ptype="developer", created_by_id="1",
                     dm_pair_key="org|org-s"),
                   C(id=ROOM_X, kind="org", org_id="org-x", title="org-x", created_by_ptype="developer", created_by_id="3",
                     dm_pair_key="org|org-x"),
                   C(id=ROOM_R, kind="room", title="work", join_rule="invited", created_by_ptype="developer", created_by_id="1"),
                   C(id=ROOM_R2, kind="room", title="other", join_rule="invited", created_by_ptype="developer", created_by_id="1"),
                   C(id=DM, kind="dm", created_by_ptype="developer", created_by_id="1", dm_pair_key="dm|dev:1|dev:3")])
        await s.flush()
        P = models.ConversationParticipant
        s.add_all([P(conversation_id=ROOM_S, ptype="developer", developer_id=1, role="owner"),
                   P(conversation_id=ROOM_S, ptype="agent", agent_did=LEAD), P(conversation_id=ROOM_S, ptype="agent", agent_did=SET),
                   P(conversation_id=ROOM_R, ptype="developer", developer_id=1, role="owner"),
                   P(conversation_id=ROOM_R, ptype="agent", agent_did=CODE),
                   P(conversation_id=ROOM_R2, ptype="developer", developer_id=1, role="owner"),
                   P(conversation_id=DM, ptype="developer", developer_id=1), P(conversation_id=DM, ptype="developer", developer_id=3)])
        await s.commit()
        # SET's wake mode is chosen by the room's owner, signed in: the room records it (a room.wake line naming SET)
        await cs.set_wake_mode(s, ROOM_S, cs.Actor("developer", developer_id=1, display_name="d1", sent_with="session"), "off",
                               "agt:" + SET)
        agents = {a.did: a for a in (await s.execute(select(models.Agent))).scalars().all()}
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(R.router)
    app.include_router(chat_routes.router)

    async def db():
        async with mk() as s:
            yield s
    app.dependency_overrides[get_db] = db
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://registry.test")
    yield SimpleNamespace(mk=mk, c=client, agents=agents, delivered=delivered)
    await client.aclose()
    await engine.dispose()


def _dev(i: int) -> str:
    return security.create_access_token(data={"sub": str(i)})


def _agent(w, did: str) -> str:
    return security.create_access_token(data=security.agent_token_claims(w.agents[did]))   # what POST /auth/agent/token mints


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


async def _issue(w, did=CODE, role="code", rooms=(ROOM_S,), dev=1):
    return await w.c.post("/api/v1/chat/session-invites", json={"agent_did": did, "role": role, "rooms": list(rooms)}, headers=_h(_dev(dev)))


async def _redeem(w, invite, did=CODE, token=None):
    return await w.c.post("/api/v1/chat/session-invites/redeem", json={"invite": invite}, headers=_h(token or _agent(w, did)))


async def _seats(w):
    async with w.mk() as s:
        rows = (await s.execute(text(
            "SELECT conversation_id, coalesce(developer_id::text, agent_did), state, wake_mode, role, guest_seat "
            "FROM conversation_participants"))).all()
    return {(r[0], r[1]): tuple(r[2:]) for r in rows}


async def _one(w, sql, **params):
    async with w.mk() as s:
        return (await s.execute(text(sql), params)).first()


def _detail(r) -> str:
    return str(r.json().get("detail"))


async def test_the_four_refusals_each_by_name(w):
    # 1. an invite for someone else's agent (its owner is developer 2; and developer 2 cannot issue for developer 1's agent), and the
    #    same answer, word for word, for a DID no agent has: the refusal never tells whose agent a DID is
    for did, dev in ((THEIRS, 1), (CODE, 2), ("did:theprotocol:si-nobody", 1)):
        r = await _issue(w, did=did, dev=dev)
        assert r.status_code == 403 and _detail(r) == f"not_your_agent: {svc.NOT_YOURS}", r.text
    # 2. a room the issuer cannot seat the agent into: another organization's room, a room it has not joined, a conversation that is no
    #    room, a room not on this registry; and an agent of no organization in the organization's room
    for did, rooms, status, code, room in ((CODE, (ROOM_S, ROOM_X), 403, "cannot_seat", ROOM_X),
                                           (CODE, (ROOM_S, ROOM_R2), 403, "cannot_seat", ROOM_R2),
                                           (CODE, (ROOM_S, DM), 409, "not_a_room", DM),
                                           (CODE, (ROOM_S, "room-elsewhere"), 404, "no_such_room", "room-elsewhere"),
                                           (LONER, (ROOM_S,), 403, "cannot_seat", ROOM_S)):
        r = await _issue(w, did=did, rooms=rooms)
        assert r.status_code == status and _detail(r).startswith(f"{code}: room {room}: "), (room, r.text)
    assert "you are not an active member of this organization" in _detail(await _issue(w, rooms=(ROOM_X,)))   # the room's own sentence
    assert (await _one(w, "SELECT count(*) FROM chat_session_invites"))[0] == 0         # nothing of a refused issue is kept
    # 3. an invite used twice
    inv = (await _issue(w)).json()["invite"]
    assert (await _redeem(w, inv)).status_code == 200
    r = await _redeem(w, inv)
    assert r.status_code == 409 and _detail(r).startswith("already_used: this invite was used at "), r.text
    # 4. an expired invite
    inv = (await _issue(w, rooms=(ROOM_R,))).json()["invite"]
    async with w.mk() as s:
        await s.execute(text("UPDATE chat_session_invites SET expires_at = now() - interval '1 second' WHERE token_sha256 = :h"),
                        {"h": svc.invite_hash(inv)})
        await s.commit()
    r = await _redeem(w, inv)
    assert r.status_code == 410 and _detail(r).startswith("expired: this invite expired at "), r.text
    assert (await _one(w, "SELECT redeemed_at FROM chat_session_invites WHERE token_sha256 = :h", h=svc.invite_hash(inv)))[0] is None
    # and an invite this registry never gave out
    r = await _redeem(w, svc.new_invite())
    assert r.status_code == 404 and _detail(r) == "no_such_invite: this registry gave out no such invite"


async def test_a_seat_not_active_an_archived_room_and_an_agent_that_cannot_act_are_refused_by_name(w):
    async def sql(q, **p):
        async with w.mk() as s:
            await s.execute(text(q), p)
            await s.commit()
    seat = "UPDATE conversation_participants SET state = :s WHERE conversation_id = :c AND agent_did = :d"
    # the agent's seat in the room is not active: it left or was removed (left), or waits to be let in (pending)
    for state in ("left", "pending"):
        await sql(seat, s=state, c=ROOM_R, d=CODE)
        r = await _issue(w, rooms=(ROOM_R,))
        assert r.status_code == 409 and _detail(r).startswith(f"seat_not_active: room {ROOM_R}: the agent's seat here is {state}"), r.text
    # and at the redeem: a seat that left after the issue is not taken back by the invite (refused, the claim given back, still left)
    await sql(seat, s="active", c=ROOM_R, d=CODE)
    inv = (await _issue(w, rooms=(ROOM_R,))).json()["invite"]
    await sql(seat, s="left", c=ROOM_R, d=CODE)
    r = await _redeem(w, inv)
    assert r.status_code == 409 and _detail(r).startswith(f"seat_not_active: room {ROOM_R}: "), r.text
    assert (await _one(w, "SELECT redeemed_at FROM chat_session_invites WHERE token_sha256 = :h", h=svc.invite_hash(inv)))[0] is None
    assert (await _seats(w))[(ROOM_R, CODE)][0] == "left"
    await sql(seat, s="active", c=ROOM_R, d=CODE)
    # an archived room
    await sql("UPDATE conversations SET archived_at = now() WHERE id = :c", c=ROOM_R)
    r = await _issue(w, rooms=(ROOM_R,))
    assert r.status_code == 409 and _detail(r) == f"room_archived: room {ROOM_R}: {cs.ARCHIVED_POST}", r.text
    await sql("UPDATE conversations SET archived_at = NULL WHERE id = :c", c=ROOM_R)
    # an agent that cannot act
    await sql("UPDATE agents SET status = 'suspended' WHERE did = :d", d=CODE)
    r = await _issue(w, rooms=(ROOM_R,))
    assert r.status_code == 409 and _detail(r) == "agent_not_active: the agent is suspended: an invite seats an active agent only", r.text
    assert (await _one(w, "SELECT count(*) FROM chat_session_invites"))[0] == 1         # only the one the redeem leg issued


async def test_the_contract_the_console_and_the_runner_read(w):
    # 77-LA: chatApi.sessionInvite(token, {agent_did, role, rooms}) with the owner's own session token; it reads `invite` alone
    r = await w.c.post("/api/v1/chat/session-invites", json={"agent_did": CODE, "role": "code", "rooms": [ROOM_S, ROOM_R]},
                       headers=_h(_dev(1)))
    assert r.status_code == 201, r.text
    issued = r.json()
    assert set(issued) == {"invite", "expires_at"}                       # the double's answer, and nothing else
    assert CONSOLE_INVITE.fullmatch(issued["invite"])                    # so the console writes the runner's command around it
    assert f"tp-chat init --invite {issued['invite']}".split() == ["tp-chat", "init", "--invite", issued["invite"]]
    left = dt.datetime.fromisoformat(issued["expires_at"]) - dt.datetime.now(dt.timezone.utc)
    assert dt.timedelta(minutes=14) < left <= dt.timedelta(minutes=15, seconds=5)
    # 77-LR1/LR2: init --invite, with the agent's own token (the one POST /auth/agent/token mints from its credential)
    r = await w.c.post("/api/v1/chat/session-invites/redeem", json={"invite": issued["invite"]}, headers=_h(_agent(w, CODE)))
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["agent_did"] == CODE and got["role"] == "code"           # session.yaml's agent.agent_did (public, may be written out)
    assert [x["conversation_id"] for x in got["rooms"]] == [ROOM_S, ROOM_R]      # the ids the sync's lines carry
    for_the_file = [f"room:{x['conversation_id']}@{REG}" for x in got["rooms"]]
    assert all(RUNNER_ROOM.fullmatch(a) for a in for_the_file)
    assert [x["address"] for x in got["rooms"]] == for_the_file        # rooms hosted here: their address is that form
    by = {x["conversation_id"]: x for x in got["rooms"]}
    assert (by[ROOM_S]["seat"], by[ROOM_S]["wake_mode"]) == ("made", "on-call")                   # a seat it made: the role's mode
    assert (by[ROOM_R]["seat"], by[ROOM_R]["wake_mode"], by[ROOM_R]["wake_mode_kept"]) == ("held", "listen", svc.KEPT)   # held: kept
    assert got["wake_rules_waiting"] == {"gather_seconds": 60, "budget_per_hour": 12, "quiet_hours": None,
                                         "waits_for": svc.RULES_WAIT_FOR}
    flat = json.dumps(got)                                               # never a credential, the invite included
    for needle in (issued["invite"], svc.invite_hash(issued["invite"]), "inv_", "avreg_", "eyJ", "client_id", "client_secret",
                   w.agents[CODE].client_id, "hashed", "password"):
        assert needle not in flat, needle


async def test_the_redeem_seats_the_agent_it_names_in_the_rooms_it_names_once(w):
    before = await _seats(w)
    inv = (await _issue(w, rooms=(ROOM_S, ROOM_R))).json()["invite"]
    r = await _redeem(w, inv)
    assert r.status_code == 200, r.text
    rooms = {x["conversation_id"]: x for x in r.json()["rooms"]}
    assert (rooms[ROOM_S]["seat"], rooms[ROOM_S]["wake_mode"], rooms[ROOM_S]["wake_mode_set"]) == ("made", "on-call", True)
    assert (rooms[ROOM_R]["seat"], rooms[ROOM_R]["wake_mode"], rooms[ROOM_R]["wake_mode_set"]) == ("held", "listen", False)
    after = await _seats(w)
    assert {k for k in set(before) | set(after) if before.get(k) != after.get(k)} == {(ROOM_S, CODE)}   # the one seat it made
    assert after[(ROOM_S, CODE)] == ("active", "on-call", "member", False) and after[(ROOM_R, CODE)] == before[(ROOM_R, CODE)]
    lines = await _one(w, "SELECT count(*) FROM chat_messages WHERE body = 'room.wake' AND card->>'target' = :k", k="agt:" + CODE)
    assert lines[0] == 1                                                 # one line for the one change
    assert [conv for conv, _m in w.delivered] == [ROOM_S]                # delivered, as PUT .../wake delivers it


async def test_a_seat_the_agent_held_keeps_its_mode_and_a_seat_the_redeem_makes_takes_the_roles(w):
    # SET's mode was chosen by the room's owner (off), and SET holds its seat: kept
    inv = (await _issue(w, did=SET, role="lead", rooms=(ROOM_S,))).json()["invite"]
    x = (await _redeem(w, inv, did=SET)).json()["rooms"][0]
    assert (x["seat"], x["wake_mode"], x["wake_mode_set"], x["wake_mode_kept"]) == ("held", "off", False, svc.KEPT)
    # 77-LA's pass sets the mode its owner chose on each seat the agent holds, then asks for the invite: here listen for LEAD, whose seat
    # reads listen already, so the route changes nothing and writes no line; the redeem of a code invite still keeps it
    r = await w.c.put(f"/api/v1/chat/conversations/{ROOM_S}/wake", json={"mode": "listen", "member": "agt:" + LEAD}, headers=_h(_dev(1)))
    assert r.status_code == 200 and r.json()["changed"] is False, r.text
    inv = (await _issue(w, did=LEAD, role="code", rooms=(ROOM_S,))).json()["invite"]
    x = (await _redeem(w, inv, did=LEAD)).json()["rooms"][0]
    assert (x["seat"], x["wake_mode"], x["wake_mode_set"], x["wake_mode_kept"]) == ("held", "listen", False, svc.KEPT)
    # a seat the redeem makes takes the role's mode, in one line
    inv = (await _issue(w, did=CODE, role="code", rooms=(ROOM_S,))).json()["invite"]
    x = (await _redeem(w, inv)).json()["rooms"][0]
    assert (x["seat"], x["wake_mode"], x["wake_mode_was"], x["wake_mode_set"]) == ("made", "on-call", "listen", True)
    seats = await _seats(w)
    assert (seats[(ROOM_S, SET)][1], seats[(ROOM_S, LEAD)][1], seats[(ROOM_S, CODE)][1]) == ("off", "listen", "on-call")
    assert [conv for conv, _m in w.delivered] == [ROOM_S]                # the one change, the made seat's


async def test_only_the_agents_own_token_redeems_it(w):
    inv = (await _issue(w)).json()["invite"]
    r = await _redeem(w, inv, token=_dev(1))                             # the owner's developer token
    assert r.status_code == 401, r.text
    r = await _redeem(w, inv, token="avreg_" + "k" * 40)                 # a key
    assert r.status_code == 401, r.text
    session, _ttl = security.create_owner_session_token(w.agents[CODE], SimpleNamespace(id=1, token_version=0))
    r = await _redeem(w, inv, token=session)                             # the owner's session token for this very agent
    assert r.status_code == 403 and _detail(r) == R.OWNER_SESSION_REFUSED, r.text
    r = await _redeem(w, inv, did=THEIRS)                                # another agent's own token
    assert r.status_code == 403 and _detail(r).startswith("not_this_agent: "), r.text
    assert (await _one(w, "SELECT redeemed_at FROM chat_session_invites"))[0] is None       # none of them used it
    assert (await _seats(w)).get((ROOM_S, THEIRS)) is None
    assert (await _redeem(w, inv)).status_code == 200                    # the agent it names still can


async def test_two_redeems_at_once_seat_once(w, monkeypatch):
    # Both redeems are held at the claim until both have read the invite (and found it unused): without the hold the two can run one
    # after the other, and a claim that only refuses a LATER redeem passes too (test_dispute_correction_race_db.py's lesson)
    inv = (await _issue(w)).json()["invite"]
    real, arrived, both = svc._claim, [], asyncio.Event()

    async def held(db, invite_id):
        arrived.append(invite_id)
        if len(arrived) == 2:
            both.set()
        await asyncio.wait_for(both.wait(), 30)
        return await real(db, invite_id)
    monkeypatch.setattr(svc, "_claim", held)
    a, b = await asyncio.gather(_redeem(w, inv), _redeem(w, inv))
    assert len(arrived) == 2, arrived                                    # both were at the claim at once
    assert sorted([a.status_code, b.status_code]) == [200, 409], (a.text, b.text)
    assert _detail(a if a.status_code == 409 else b).startswith("already_used: "), (a.text, b.text)
    # and only one redeem's seat, line and record
    assert (await _one(w, "SELECT count(*) FROM conversation_participants WHERE conversation_id = :c AND agent_did = :d",
                       c=ROOM_S, d=CODE))[0] == 1
    assert (await _one(w, "SELECT count(*) FROM chat_messages WHERE body = 'room.wake' AND card->>'target' = :k", k="agt:" + CODE))[0] == 1
    assert [conv for conv, _m in w.delivered] == [ROOM_S]
    assert (await _one(w, "SELECT count(*) FROM security_audit_logs WHERE action = 'chat.session_invite_redeemed'"))[0] == 1


async def test_a_room_that_goes_between_the_check_and_the_act_is_that_rooms_refusal(w, monkeypatch):
    # The invite is claimed before its rooms are seated, so a room that changes or goes after the redeem's check answers in its own
    # entry: never a 500 over a spent invite
    inv = (await _issue(w, rooms=(ROOM_S, ROOM_R))).json()["invite"]
    real = svc.seat_check

    async def then_the_room_goes(db, rid, agent):
        got = await real(db, rid, agent)
        if rid == ROOM_R:                                                # the redeem's last check passed: now the room is deleted
            async with w.mk() as s:
                await s.execute(text("DELETE FROM conversations WHERE id = :c"), {"c": ROOM_R})
                await s.commit()
        return got
    monkeypatch.setattr(svc, "seat_check", then_the_room_goes)
    r = await _redeem(w, inv)
    assert r.status_code == 200, r.text
    rooms = {x["conversation_id"]: x for x in r.json()["rooms"]}
    assert (rooms[ROOM_S]["seat"], rooms[ROOM_S]["wake_mode"]) == ("made", "on-call")
    assert (rooms[ROOM_R]["seat"], rooms[ROOM_R]["refused"]) == ("refused", "conversation not found")
    assert (await _seats(w))[(ROOM_S, CODE)][:2] == ("active", "on-call")
    assert (await _one(w, "SELECT redeemed_at FROM chat_session_invites"))[0] is not None    # used: it seated the agent in ROOM_S


async def test_the_invite_is_kept_as_its_hash_and_shown_once(w):
    inv = (await _issue(w)).json()["invite"]
    async with w.mk() as s:
        row = (await s.execute(text("SELECT * FROM chat_session_invites"))).mappings().one()
    assert row["token_sha256"] == hashlib.sha256(inv.encode()).hexdigest()
    assert all(inv not in str(v) for v in row.values())
    assert (row["agent_did"], row["issuer_developer_id"], row["role"], row["rooms"]) == (CODE, 1, "code", [ROOM_S])
    assert row["redeemed_at"] is None and row["expires_at"] - row["created_at"] == dt.timedelta(seconds=svc.TTL_S)


async def test_the_audit_rows_name_the_invites_row_never_the_invite(w):
    inv = (await _issue(w, rooms=(ROOM_S, ROOM_R))).json()["invite"]
    assert (await _redeem(w, inv)).status_code == 200
    invite_id = (await _one(w, "SELECT id FROM chat_session_invites"))[0]
    async with w.mk() as s:
        rows = (await s.execute(text("SELECT action, actor_type, actor_id, target_type, target_id, CAST(details AS TEXT) "
                                     "FROM security_audit_logs ORDER BY timestamp"))).all()
    by = [(r[0], r[1], r[2], r[3], r[4]) for r in rows]
    assert ("chat.session_invite_issued", "developer", "1", "chat_session_invite", invite_id) in by
    assert ("chat.session_invite_redeemed", "agent", CODE, "chat_session_invite", invite_id) in by
    assert sum(1 for b in by if b[0] == "chat.chat.wake_mode" and b[4] == "agt:" + CODE) == 1   # the wake line, as the route writes it
    text_of_all = json.dumps([list(map(str, r)) for r in rows])
    assert inv not in text_of_all and svc.invite_hash(inv) not in text_of_all


async def test_a_failed_audit_write_takes_back_nothing_the_invite_did(w):
    async with w.mk() as s:                       # the audit writer then fails and rolls its session back (it never raises)
        await s.execute(text("DROP TABLE security_audit_logs"))
        await s.commit()
    r = await _issue(w, rooms=(ROOM_S, ROOM_R))
    assert r.status_code == 201 and set(r.json()) == {"invite", "expires_at"}, r.text
    r = await _redeem(w, r.json()["invite"])
    assert r.status_code == 200, r.text
    assert [(x["conversation_id"], x["seat"], x["wake_mode"]) for x in r.json()["rooms"]] == [(ROOM_S, "made", "on-call"),
                                                                                             (ROOM_R, "held", "listen")]
    after = await _seats(w)
    assert after[(ROOM_S, CODE)][:2] == ("active", "on-call") and after[(ROOM_R, CODE)][:2] == ("active", "listen")
    assert (await _one(w, "SELECT redeemed_at FROM chat_session_invites"))[0] is not None


async def test_an_owner_holds_twenty_open_invites_at_most(w):
    for _ in range(svc.MAX_OPEN_PER_ISSUER):
        assert (await _issue(w, rooms=(ROOM_R,))).status_code == 201
    r = await _issue(w, rooms=(ROOM_R,))
    assert r.status_code == 429 and _detail(r).startswith("too_many_open: "), r.text


async def test_the_owners_authority_is_read_again_at_the_redeem(w):
    async def sql(q, **p):
        async with w.mk() as s:
            await s.execute(text(q), p)
            await s.commit()
    inv = (await _issue(w)).json()["invite"]                             # the agent changed owners
    await sql("UPDATE agents SET creator_developer_id = 2 WHERE did = :d", d=CODE)
    r = await _redeem(w, inv)
    assert r.status_code == 409 and _detail(r).startswith("owner_changed: "), r.text
    await sql("UPDATE agents SET creator_developer_id = 1 WHERE did = :d", d=CODE)
    inv = (await _issue(w)).json()["invite"]                             # the session it was issued from ended
    await sql("UPDATE developers SET token_version = token_version + 1 WHERE id = 1")
    r = await _redeem(w, inv)
    assert r.status_code == 409 and _detail(r).startswith("issuer_session_ended: "), r.text
    inv = (await _issue(w)).json()["invite"]                             # the issuing account was suspended
    await sql("UPDATE developers SET is_suspended = true WHERE id = 1")
    r = await _redeem(w, inv)
    assert r.status_code == 409 and _detail(r).startswith("issuer_inactive: "), r.text
    await sql("UPDATE developers SET is_suspended = false WHERE id = 1")
    inv = (await _issue(w)).json()["invite"]                             # the room no longer seats the agent: it left the organization
    await sql("UPDATE agents SET organization_id = NULL WHERE did = :d", d=CODE)
    r = await _redeem(w, inv)
    assert r.status_code == 403 and _detail(r).startswith(f"cannot_seat: room {ROOM_S}: "), r.text
    assert (await _one(w, "SELECT redeemed_at FROM chat_session_invites WHERE token_sha256 = :h", h=svc.invite_hash(inv)))[0] is None
    assert (await _seats(w)).get((ROOM_S, CODE)) is None


async def test_an_agent_seated_by_an_invite_decides_no_approval(w):
    inv = (await _issue(w)).json()["invite"]
    assert (await _redeem(w, inv)).status_code == 200
    async with w.mk() as s:
        s.add(models.ChatApproval(id="apr_si_1", conversation_id=ROOM_S, org_id="org-s", requester_agent_did=LEAD, client_ref="si-ask-1",
                                  title="Publish it", facts={"what": "publish"}, facts_digest="0" * 64, status="pending",
                                  expires_at=dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1)))
        await s.commit()
    own = _agent(w, CODE)
    session, _ttl = security.create_owner_session_token(w.agents[CODE], SimpleNamespace(id=1, token_version=0))
    for token in (own, session):
        r = await w.c.post(f"/api/v1/chat/conversations/{ROOM_S}/approvals/decide",
                           json={"decision": "approve", "approval_ids": ["apr_si_1"]}, headers=_h(token))
        assert r.status_code == 401, r.text
    assert tuple(await _one(w, "SELECT status, decided_by_developer_id FROM chat_approvals WHERE id = 'apr_si_1'")) == ("pending", None)
    r = await w.c.get(f"/api/v1/chat/conversations/{ROOM_S}/members", headers=_h(own))     # the same token holds the seat it was given
    assert r.status_code == 200 and any(m["key"] == "agt:" + CODE for m in r.json()["members"]), r.text


def _alembic(*args: str) -> None:
    code = ("from alembic.config import Config; from alembic import command; c = Config(); "
            f"c.set_main_option('script_location', {str(ALEMBIC)!r}); command.{args[0]}(c, {args[1]!r})")
    r = subprocess.run([sys.executable, "-c", code], env=dict(os.environ, DATABASE_URL=URL), capture_output=True, text=True, timeout=900)
    assert r.returncode == 0, r.stderr[-3000:]


def test_the_migration_builds_the_models_table_and_takes_it_back():
    async def wipe():
        engine = create_async_engine(URL)
        async with engine.begin() as conn:
            await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
            await conn.execute(text("CREATE SCHEMA public"))
        await engine.dispose()

    async def read():
        engine = create_async_engine(URL)
        async with engine.connect() as conn:
            cols = (await conn.execute(text(
                "SELECT column_name, is_nullable = 'YES', data_type FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = 'chat_session_invites'"))).all()
            idx = (await conn.execute(text(
                "SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'public' AND tablename = 'chat_session_invites'"))).all()
            there = (await conn.execute(text("SELECT to_regclass('public.chat_session_invites')"))).scalar()
        await engine.dispose()
        return {c[0]: (c[1], c[2]) for c in cols}, {i[0]: i[1] for i in idx}, there

    asyncio.run(wipe())
    _alembic("upgrade", "head")
    cols, idx, there = asyncio.run(read())
    table = models.ChatSessionInvite.__table__
    assert there is not None and {c.name: c.nullable for c in table.columns} == {k: v[0] for k, v in cols.items()}
    assert cols["rooms"][1] == "jsonb" and cols["expires_at"][1] == "timestamp with time zone"
    assert "UNIQUE" in idx["uq_chat_session_invites_token"] and "(token_sha256)" in idx["uq_chat_session_invites_token"]
    assert "(issuer_developer_id)" in idx["ix_chat_session_invites_issuer"]
    _alembic("downgrade", DOWN_REV)                                        # back to the revision it is chained on, not "-1": the
    assert asyncio.run(read())[2] is None                                  # cut puts other revisions after it
