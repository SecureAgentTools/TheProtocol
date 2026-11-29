"""V0677 77-H3 (DESIGN_2026-11-25_WAVE_WORKFLOW_AND_HANDS.md, part H3, with session-lead's four additions, work room seq 2758): a hand in
the room, on a REAL PostgreSQL, through the routes.

A hand (an agent of an organization agent's developer, holding that agent's permit for the organization's door, 77-H1) sits in the
organization's room by presenting the permit: POST /api/v1/chat/org-rooms/{org_id}/hand. It is shown under its parent (the permit's
issuer) with the permit's scope and end; it posts lines like any seat and under the same rules (a muted seat posts nothing); it asks for
no approval, and it seats no guest, sets no other seat's wake mode, pins nothing and runs none of the room's acts. Its own wake mode it sets.

At every touch, reads included (the thread, the sync, a file), its permit is read again by its id: revoked, expired, its issuer no longer
the organization's agent with the grant and its consent, its holder no longer a hand of the issuer. Then the seat ENDS (marked ended, its
row left, out of the member sheet) and every read and post is refused; a revoke ends its hands' seats at once. Where permits are not served
(ORG_DOOR_PERMITS_ENABLED off), a seat is refused and kept: nothing of the permit ended.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE. RED before: no route, no columns (0298), no rule.
"""
from __future__ import annotations

import datetime as dt
import os
import uuid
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
from agentvault_registry.routers import agent_delegation_api  # noqa: E402
from agentvault_registry.routers import chat as chat_routes  # noqa: E402
from agentvault_registry.routers import org_commission as oc  # noqa: E402
from agentvault_registry.services import chat_service as cs  # noqa: E402

THEN = dt.datetime(2026, 11, 1, tzinfo=dt.timezone.utc)
ORG, ROOM = "org-h", "room-h"
# DIDs without "_" or "%": the seat lookup compares DIDs with ILIKE
LEAD, HAND, HAND2, MEMBER, STRANGER, TREASURY = ("did:theprotocol:h3-lead", "did:theprotocol:h3-hand", "did:theprotocol:h3-hand2",
                                                 "did:theprotocol:h3-member", "did:theprotocol:h3-stranger", "did:theprotocol:h3-treasury")


@pytest.fixture
async def w(monkeypatch):
    for k, v in (("ORG_AGENT_COMMISSION_ENABLED", "true"), ("ORG_DOOR_PERMITS_ENABLED", "true"), ("AGENT_DELEGATION_MODE", "enforce"),
                 ("AGENT_RBAC_MODE", "off"), ("CHAT_APPROVALS_ENABLED", "true")):
        monkeypatch.setenv(k, v)
    delivered = []
    monkeypatch.setattr(cs, "deliver", lambda conv_id, kind, message, recipients, name, **k: delivered.append((conv_id, message)))

    async def _nothing(*a, **k):
        return None

    received: list = []     # what the emitter double was handed (tests/test_doubles_assert_receipt.py: a double asserts receipt)

    class _Emitter:
        def emit_background(self, **k):
            received.append(k)

        async def emit(self, **k):
            received.append(k)
    from agentvault_registry import event_emitter
    from agentvault_registry.services import admin_audit, organization_service
    monkeypatch.setattr(agent_delegation_api, "log_ironkey_action", _nothing)
    monkeypatch.setattr(admin_audit, "log_admin_action", _nothing)
    monkeypatch.setattr(organization_service, "_emit_org_event", _nothing)
    monkeypatch.setattr(event_emitter, "get_event_emitter", lambda: _Emitter())

    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
        from agentvault_registry.security_oauth import audit_logger as al
        values = ", ".join(f"'{e.value}'" for e in al.SecurityEventType)
        await conn.execute(text(f"CREATE TYPE security_event_type AS ENUM ({values})"))
        await conn.run_sync(al.Base.metadata.create_all)
        # what the migrations add and the models do not declare, read by the room's and the approvals' reads
        await conn.execute(text("ALTER TABLE organizations ADD COLUMN IF NOT EXISTS chat_enabled BOOLEAN DEFAULT true"))
        await conn.execute(text("ALTER TABLE organizations ADD COLUMN IF NOT EXISTS chat_open_policy VARCHAR(16) DEFAULT 'members'"))
    mk = async_sessionmaker(engine, expire_on_commit=False)
    # the seat's end is written in a session of its own (the refusal that finds it rolls its request back)
    from agentvault_registry.services import chat_hands
    monkeypatch.setattr(chat_hands, "_own_session", mk)
    async with mk() as s:
        for i in (1, 2):
            s.add(models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.org", hashed_password="x", handle=f"d{i}", is_verified=True))
        await s.flush()
        s.add(models.Agent(did=TREASURY, client_id="client-h3-treasury", hashed_client_secret="x", creator_developer_id=1,
                           status="active", enforcement_status="active", created_at=THEN))
        await s.flush()
        s.add(models.Organization(id=ORG, name="Hands", slug=ORG, owner_id=1, is_active=True, treasury_agent_did=TREASURY,
                                  created_at=THEN, updated_at=THEN))
        await s.flush()
        s.add(models.OrganizationMember(id="m-h-1", organization_id=ORG, developer_id=1, role="owner", is_active=True))
        for did, dev, org in ((LEAD, 1, ORG), (HAND, 1, None), (HAND2, 1, None), (MEMBER, 1, ORG), (STRANGER, 2, None)):
            s.add(models.Agent(did=did, client_id="client-" + did.split(":")[-1], hashed_client_secret="x", creator_developer_id=dev,
                               status="active", enforcement_status="active", created_at=THEN, organization_id=org))
        await s.flush()
        s.add(models.AgentDelegationGrant(principal_type="org", principal_ref=f"org:{ORG}", delegate_agent_did=LEAD,
                                          permissions=["guild.post_for_org"], may_redelegate=True))
        s.add(models.Conversation(id=ROOM, kind="org", org_id=ORG, title="Hands", created_by_ptype="developer", created_by_id="1",
                                  dm_pair_key=f"org|{ORG}"))
        await s.flush()
        P = models.ConversationParticipant
        s.add_all([P(conversation_id=ROOM, ptype="developer", developer_id=1, role="owner"),
                   P(conversation_id=ROOM, ptype="agent", agent_did=LEAD)])
        await s.commit()
        agents = {a.did: a for a in (await s.execute(select(models.Agent))).scalars().all()}
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(chat_routes.router)
    app.include_router(agent_delegation_api.router, prefix="/api/v1")

    async def db():
        async with mk() as s:
            yield s
    app.dependency_overrides[get_db] = db
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://registry.test")
    yield SimpleNamespace(mk=mk, c=client, agents=agents, delivered=delivered, received=received)
    await client.aclose()
    await engine.dispose()


def _dev(i: int) -> dict:
    return {"Authorization": f"Bearer {security.create_access_token(data={'sub': str(i)})}"}


def _agt(w, did: str, permit: str | None = None) -> dict:
    h = {"Authorization": f"Bearer {security.create_access_token(data=security.agent_token_claims(w.agents[did]))}"}
    if permit:
        h["X-Capability-Token"] = permit
    return h


async def _permit(w, holder=HAND, rights=("read", "post"), **kw) -> dict:
    async with w.mk() as db:
        return await oc.issue_door_permit(oc.DoorPermitIn(holder_agent_did=holder, rights=list(rights), **kw), org_id=ORG,
                                          agent=SimpleNamespace(did=LEAD, organization_id=ORG), db=db)


async def _seat(w, permit: dict | None, did=HAND):
    return await w.c.post(f"/api/v1/chat/org-rooms/{ORG}/hand", headers=_agt(w, did, permit["token"] if permit else None))


async def _post(w, headers, body="a line from the hand"):
    return await w.c.post(f"/api/v1/chat/conversations/{ROOM}/messages", headers=headers,
                          json={"body": body, "client_ref": "h3-" + uuid.uuid4().hex[:12]})


async def _read(w, headers):
    return await w.c.get(f"/api/v1/chat/conversations/{ROOM}/messages", headers=headers)


async def _sync_bodies(w, headers) -> list:
    r = await w.c.get("/api/v1/chat/sync", headers=headers, params={"since": "2020-01-01T00:00:00+00:00"})
    assert r.status_code == 200, r.text
    return [m.get("body") for m in r.json().get("messages", []) if m.get("conversation_id") == ROOM]


async def _seat_row(w, did=HAND):
    async with w.mk() as s:
        return (await s.execute(text(
            "SELECT state, hand_of_did, hand_permit_id, hand_ended_at, guest_seat FROM conversation_participants "
            "WHERE conversation_id = :c AND agent_did = :d"), {"c": ROOM, "d": did})).first()


async def _members(w) -> list:
    r = await w.c.get(f"/api/v1/chat/conversations/{ROOM}/members", headers=_dev(1))
    assert r.status_code == 200, r.text
    return r.json()["members"]


def _detail(r) -> str:
    return str(r.json().get("detail"))


# ─────────────────────────────────────────── the design's proof ───────────────────────────────────────────

async def test_a_hand_sits_on_its_permit_and_is_shown_under_its_parent_with_its_scope_and_end(w):
    permit = await _permit(w, run="wf_run1")
    r = await _seat(w, permit)
    assert r.status_code == 201, r.text
    assert r.json()["conversation_id"] == ROOM and r.json()["hand"]["of"] == LEAD
    row = await _seat_row(w)
    assert (row.state, row.hand_of_did, row.hand_permit_id, row.hand_ended_at, row.guest_seat) == ("active", LEAD, permit["id"], None, False)
    members = await _members(w)
    keys = [m["key"] for m in members]
    assert keys.index("agt:" + HAND) == keys.index("agt:" + LEAD) + 1                 # under its parent
    hand = next(m for m in members if m["key"] == "agt:" + HAND)
    assert hand["hand"]["of"] == LEAD and hand["hand"]["permit_id"] == permit["id"]
    assert sorted(hand["hand"]["rights"]) == ["post", "read"] and hand["hand"]["run"] == "wf_run1" and hand["hand"]["orders"] == []
    assert hand["hand"]["ends_at"]                                                     # the permit's end
    assert all(m.get("hand") is None for m in members if m["key"] != "agt:" + HAND)
    # it posts and reads like any seat, and its sync carries the room
    assert (await _post(w, _agt(w, HAND))).status_code == 201
    assert (await _read(w, _agt(w, HAND))).status_code == 200
    assert "a line from the hand" in await _sync_bodies(w, _agt(w, HAND))
    # seated again on the same permit: the same seat
    assert (await _seat(w, permit)).status_code == 201
    async with w.mk() as s:
        n = (await s.execute(text("SELECT count(*) FROM conversation_participants WHERE agent_did = :d"), {"d": HAND})).scalar()
    assert n == 1


async def test_no_seat_without_a_live_permit_of_this_organization_and_none_for_a_member(w):
    assert (await _seat(w, None)).status_code == 403                                   # no permit presented
    assert (await w.c.post(f"/api/v1/chat/org-rooms/{ORG}/hand", headers=_agt(w, HAND, "att_" + "0" * 40))).status_code == 403
    permit = await _permit(w, holder=HAND)
    assert (await _seat(w, permit, did=HAND2)).status_code == 403                      # another agent's permit
    r = await w.c.post(f"/api/v1/chat/org-rooms/{ORG}/hand", headers=_dev(1))
    assert r.status_code in (401, 403)                                                 # a developer is no hand
    assert await _seat_row(w) is None and await _seat_row(w, HAND2) is None
    # without a seat, the room stays closed to the hand
    assert (await _read(w, _agt(w, HAND))).status_code == 403


async def test_a_revoked_permit_ends_the_seat_at_once_and_every_read_is_refused(w):
    permit = await _permit(w)
    assert (await _seat(w, permit)).status_code == 201
    assert (await _post(w, _agt(w, HAND), "before the revoke")).status_code == 201
    r = await w.c.delete(f"/api/v1/agents/capabilities/{permit['id']}", headers=_agt(w, LEAD))
    assert r.status_code == 200, r.text
    revoked = [e["data"] for e in w.received if e.get("event_type") == "AgentCapabilityRevoked"]   # the revoke reached the emitter
    assert [(d["token_id"], d["holder_did"]) for d in revoked] == [(permit["id"], HAND)], w.received
    row = await _seat_row(w)
    assert row.state == "left" and row.hand_ended_at is not None                      # ended by the revoke itself
    assert (await _post(w, _dev(1), "after the revoke")).status_code == 201
    for r in (await _read(w, _agt(w, HAND)), await _post(w, _agt(w, HAND), "still here?")):
        assert r.status_code == 403 and "ended" in _detail(r), r.text
    assert await _sync_bodies(w, _agt(w, HAND)) == []                                 # nothing of the room, before or after
    assert all(m["key"] != "agt:" + HAND for m in await _members(w))
    r = await _seat(w, permit)                                                         # the revoked permit seats nothing again
    assert r.status_code == 403


async def test_a_permit_revoked_past_the_routes_is_refused_at_the_next_read_and_send_and_its_seat_ends(w):
    # session-lead's review (work room seq 2794): the circuit breaker (agent_delegation.circuit_breaker_check) and a parent's cascade
    # revoke through agent_delegation.revoke_subtree, which ends no seat; for them the next touch's own check is the only guard
    from agentvault_registry import agent_delegation as capmod
    permit = await _permit(w)
    assert (await _seat(w, permit)).status_code == 201
    async with w.mk() as s:
        assert await capmod.revoke_subtree(s, permit["id"], "circuit_breaker:5_denials") == 1
        await s.commit()
    row = await _seat_row(w)
    assert row.state == "active" and row.hand_ended_at is None                         # nothing ended it yet: the touch must
    r = await _read(w, _agt(w, HAND))
    assert r.status_code == 403 and "revoked" in _detail(r), r.text
    row = await _seat_row(w)
    assert row.state == "left" and row.hand_ended_at is not None                      # the read's refusal ended the seat
    r = await _post(w, _agt(w, HAND), "after the breaker")
    assert r.status_code == 403 and "ended" in _detail(r), r.text
    async with w.mk() as s:
        n = (await s.execute(text("SELECT count(*) FROM chat_messages WHERE body = 'after the breaker'"))).scalar()
    assert n == 0


async def test_a_permit_revoked_past_the_routes_is_refused_at_the_next_send_first(w):
    from agentvault_registry import agent_delegation as capmod
    permit = await _permit(w)
    assert (await _seat(w, permit)).status_code == 201
    async with w.mk() as s:
        assert await capmod.revoke_subtree(s, permit["id"], "cascade:parent") == 1
        await s.commit()
    r = await _post(w, _agt(w, HAND), "the send comes first")
    assert r.status_code == 403 and "revoked" in _detail(r), r.text
    assert (await _seat_row(w)).hand_ended_at is not None
    assert (await _read(w, _agt(w, HAND))).status_code == 403


async def test_a_revoke_time_alone_refuses_the_seat(w):
    # revoke_subtree writes status and revoked_at together, so the status check refuses its revokes too; a row whose revoke time is
    # set while its status was not moved is refused by the revoke time alone (permit_standing's first check: its only guard)
    permit = await _permit(w)
    assert (await _seat(w, permit)).status_code == 201
    async with w.mk() as s:
        await s.execute(text("UPDATE agent_capability_tokens SET revoked_at = now() WHERE id = :i"), {"i": permit["id"]})
        await s.commit()
    r = await _read(w, _agt(w, HAND))
    assert r.status_code == 403 and "revoked" in _detail(r), r.text
    assert (await _seat_row(w)).hand_ended_at is not None


# ── session-tester's finding (work room seq 2891) and session-lead's three points (seq 2804): a kick binds a hand ──

async def test_a_kick_ends_the_hands_seat_and_the_permit_it_sat_on_seats_it_no_more(w):
    permit = await _permit(w)
    assert (await _seat(w, permit)).status_code == 201
    r = await w.c.post(f"/api/v1/chat/conversations/{ROOM}/room", headers=_dev(1),
                       json={"action": "kick", "target": {"ptype": "agent", "agent_did": HAND}})
    assert r.status_code == 200, r.text
    row = await _seat_row(w)
    assert row.state == "left" and row.hand_ended_at is not None                       # the kick ended the seat
    for r in (await _read(w, _agt(w, HAND)), await _post(w, _agt(w, HAND), "kicked, and still talking")):
        assert r.status_code == 403, r.text
    assert await _sync_bodies(w, _agt(w, HAND)) == []
    assert all(m["key"] != "agt:" + HAND for m in await _members(w))
    r = await _seat(w, permit)                                                          # the permit the kick ended seats nothing
    assert r.status_code == 403 and "new permit" in _detail(r), r.text
    assert (await _seat_row(w)).state == "left"
    fresh = await _permit(w)                                                            # a new permit from its parent does
    assert (await _seat(w, fresh)).status_code == 201
    assert (await _read(w, _agt(w, HAND))).status_code == 200
    row = await _seat_row(w)
    assert (row.state, row.hand_permit_id, row.hand_ended_at) == ("active", fresh["id"], None)


async def test_a_hand_that_left_reads_nothing_until_it_sits_again(w):
    permit = await _permit(w)
    assert (await _seat(w, permit)).status_code == 201
    assert (await w.c.post(f"/api/v1/chat/conversations/{ROOM}/leave", headers=_agt(w, HAND))).status_code == 200
    row = await _seat_row(w)
    assert row.state == "left" and row.hand_ended_at is None                            # a leave is not an end
    for r in (await _read(w, _agt(w, HAND)), await _post(w, _agt(w, HAND), "left, and still talking")):
        assert r.status_code == 403, r.text
    assert (await _seat(w, permit)).status_code == 201                                  # its own permit seats it again
    assert (await _read(w, _agt(w, HAND))).status_code == 200


async def test_a_hand_moved_to_another_developer_is_refused_at_the_touch_and_its_seat_ends(w):
    permit = await _permit(w)
    assert (await _seat(w, permit)).status_code == 201
    async with w.mk() as s:
        await s.execute(text("UPDATE agents SET creator_developer_id = 2 WHERE did = :d"), {"d": HAND})
        await s.commit()
    r = await _read(w, _agt(w, HAND))
    assert r.status_code == 403 and "issuer's own developer" in _detail(r), r.text
    row = await _seat_row(w)
    assert row.state == "left" and row.hand_ended_at is not None


async def test_a_file_of_the_room_is_refused_once_the_permit_has_ended(w, monkeypatch):
    from agentvault_registry.services import chat_media
    permit = await _permit(w)
    assert (await _seat(w, permit)).status_code == 201

    async def _fetch(db, attachment_id):
        return {"id": attachment_id, "conversation_id": ROOM, "deleted_at": None, "storage_path": "/nonexistent/h3", "filename": "f.txt",
                "mime": "text/plain", "size": 1, "message_id": None, "uploader_key": "dev:1", "created_at": THEN}
    monkeypatch.setattr(chat_media, "fetch", _fetch)

    async def _reads(db, conv, row, attachment_id):
        return True
    monkeypatch.setattr(cs, "seat_reads_file", _reads)
    async with w.mk() as s:
        await s.execute(text("UPDATE agent_capability_tokens SET expires_at = now() - interval '1 minute' WHERE id = :i"), {"i": permit["id"]})
        await s.commit()
    r = await w.c.get("/api/v1/chat/attachments/att-h3", headers=_agt(w, HAND))
    assert r.status_code == 403 and "ended" in _detail(r), r.text
    row = await _seat_row(w)
    assert row.hand_ended_at is not None and row.state == "left"                       # kept, though the read was refused


async def test_an_expired_permit_or_an_issuer_without_its_grant_ends_the_seat_at_the_next_touch(w):
    p1, p2 = await _permit(w, holder=HAND), await _permit(w, holder=HAND2)
    assert (await _seat(w, p1)).status_code == 201 and (await _seat(w, p2, did=HAND2)).status_code == 201
    assert (await _post(w, _dev(1), "for both hands")).status_code == 201
    async with w.mk() as s:
        await s.execute(text("UPDATE agent_capability_tokens SET expires_at = now() - interval '1 minute' WHERE id = :i"), {"i": p1["id"]})
        await s.commit()
    r = await _read(w, _agt(w, HAND))
    assert r.status_code == 403 and "expired" in _detail(r), r.text
    assert (await _seat_row(w)).hand_ended_at is not None                              # the end outlives the refused request
    # the parent's grant taken away: the other hand's sync no longer carries the room, and its seat ends
    async with w.mk() as s:
        await s.execute(text("UPDATE agent_delegation_grants SET revoked_at = now() WHERE delegate_agent_did = :d"), {"d": LEAD})
        await s.commit()
    assert await _sync_bodies(w, _agt(w, HAND2)) == []
    row = await _seat_row(w, HAND2)
    assert row.hand_ended_at is not None and row.state == "left"
    assert all(m["key"] not in ("agt:" + HAND, "agt:" + HAND2) for m in await _members(w))


async def test_permits_switched_off_refuse_the_seat_and_keep_it(w, monkeypatch):
    permit = await _permit(w)
    assert (await _seat(w, permit)).status_code == 201
    monkeypatch.setenv("ORG_DOOR_PERMITS_ENABLED", "false")
    r = await _read(w, _agt(w, HAND))
    assert r.status_code == 403 and "not served" in _detail(r), r.text
    assert await _sync_bodies(w, _agt(w, HAND)) == []
    row = await _seat_row(w)
    assert row.hand_ended_at is None and row.state == "active"                         # nothing of the permit ended
    monkeypatch.setenv("ORG_DOOR_PERMITS_ENABLED", "true")
    assert (await _read(w, _agt(w, HAND))).status_code == 200


async def test_a_hand_asks_for_no_approval_and_runs_none_of_the_rooms_acts_but_its_own_wake(w):
    permit = await _permit(w)
    assert (await _seat(w, permit)).status_code == 201
    r = await w.c.post(f"/api/v1/chat/conversations/{ROOM}/approvals", headers=_agt(w, HAND),
                       json={"client_ref": "h3-ask-" + uuid.uuid4().hex[:8], "title": "may I"})
    assert r.status_code == 403 and "approval" in _detail(r), r.text
    async with w.mk() as s:
        assert (await s.execute(text("SELECT count(*) FROM chat_approvals"))).scalar() == 0
    line = (await _post(w, _dev(1), "pin me")).json()
    mid = line.get("id") or line.get("message", {}).get("id")
    assert (await w.c.put(f"/api/v1/chat/conversations/{ROOM}/messages/{mid}/pin", headers=_agt(w, HAND))).status_code == 403
    r = await w.c.put(f"/api/v1/chat/conversations/{ROOM}/wake", headers=_agt(w, HAND), json={"mode": "off", "member": "agt:" + LEAD})
    assert r.status_code == 403, r.text
    r = await w.c.post(f"/api/v1/chat/conversations/{ROOM}/room", headers=_agt(w, HAND),
                       json={"action": "mute", "target": {"ptype": "agent", "agent_did": LEAD}})
    assert r.status_code == 403, r.text
    r = await w.c.post(f"/api/v1/chat/conversations/{ROOM}/guests", headers=_agt(w, HAND), json={"agent_did": STRANGER})
    assert r.status_code in (401, 403), r.text
    r = await w.c.put(f"/api/v1/chat/conversations/{ROOM}/wake", headers=_agt(w, HAND), json={"mode": "on-call"})
    assert r.status_code == 200, r.text                                                # its own wake mode it sets
    assert (await _seat_row(w)).state == "active"


async def test_the_rooms_rules_bind_a_hands_lines_like_anyones(w):
    permit = await _permit(w)
    assert (await _seat(w, permit)).status_code == 201
    r = await w.c.post(f"/api/v1/chat/conversations/{ROOM}/room", headers=_dev(1),
                       json={"action": "mute", "target": {"ptype": "agent", "agent_did": HAND}})
    assert r.status_code == 200, r.text
    r = await _post(w, _agt(w, HAND), "muted, and still talking")
    assert r.status_code == 403 and "muted" in _detail(r), r.text
    assert (await _read(w, _agt(w, HAND))).status_code == 200                         # a muted seat still reads
