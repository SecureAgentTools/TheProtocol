"""Batch B P4, order C4 (session-code; design sessionlogs2026/DESIGN_2026-11-20_B_MTLS_ROOMS.md, orders O1 and O2): a room's owner
can ask every AGENT in it for an active IRONHAND mTLS identity (agents.mtls_enabled, not revoked); people are not asked.

O1, the rule and the local gate, over real (SQLite) rows: the owner's `mtls` act (owner only, on or off, the registry's switch, an
agent owner that does not meet it cannot set it), the room's head, and the gate wherever an agent reads (the thread, the sync),
posts (the posting gate; the room's own system rows are not its owner's speech), joins locally and receives (the recipients).
O2, federation, with the federation's transport faked: a remote agent joins only with its home's word (V0674 74-KS: never on this
registry's copy of its card, which follows within hours); turning the rule on invites every remote agent back (its home's next join re-seats it) and its
home receives nothing until then; the relay route asks the word of every relayed agent post; the resident refuses its own lapsed
agent before the host hears of it; a copy follows its host's rule.
The PostgreSQL-only reads (the conversation list, the unread total) are pinned in test_room_agent_mtls_c4_db.py.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import types

import pytest
from fastapi import HTTPException

from agentvault_registry import models
from agentvault_registry.routers import chat as chat_router
from agentvault_registry.routers import chat_federation as rfed
from agentvault_registry.services import chat_federation as fed
from agentvault_registry.services import chat_rooms as rooms
from agentvault_registry.services import chat_service as cs
from tests._sqlite_db import sqlite_db

HOST, B, C = "https://a.example", "https://b.example", "https://c.example"
ON, OFF, REV = "did:theprotocol:a.example:on", "did:theprotocol:a.example:off", "did:theprotocol:a.example:rev"
REVOKED_AT = dt.datetime(2026, 11, 20, 17, 0)
OWNER = cs.Actor("developer", developer_id=1, display_name="owner")
PERSON = cs.Actor("developer", developer_id=3, display_name="person")
A_ON = cs.Actor("agent", agent_did=ON, display_name="enrolled")
A_OFF = cs.Actor("agent", agent_did=OFF, display_name="not enrolled")
A_REV = cs.Actor("agent", agent_did=REV, display_name="revoked")
SZ = f"did:theprotocol:b.example:sz@{B}"          # a remote agent
LENA = f"dev:17304@{C}"                             # a remote person


def run(coro):
    return asyncio.run(coro)


@pytest.fixture()
def host(monkeypatch):
    d = sqlite_db(models.Developer, models.Conversation, models.ConversationParticipant, models.ChatRoomBan,
                  models.ChatMessage, models.ChatBlock, models.ChatReaction, models.ChatPin, models.ChatMessageEdit,
                  models.Agent, models.AgentCard, models.ChatFederationOutbox,
                  models.Organization, models.OrganizationMember,   # V0670 70-C1: room_info reads the owner's organizations
                  models.ChatRoomLogo)                              # V0670 70-C6: and the room's own logo
    for i in (1, 3):
        d.sync.add(models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.org", hashed_password="x"))
    for did, on, rev in ((ON, True, None), (OFF, False, None), (REV, False, REVOKED_AT)):
        d.sync.add(models.Agent(did=did, client_id=f"c-{did[-3:]}", hashed_client_secret="x", creator_developer_id=1,
                                status="active", enforcement_status="active", mtls_enabled=on, mtls_revoked_at=rev))
    d.sync.commit()
    d.sync.connection().connection.dbapi_connection.create_function(
        "now", 0, lambda: dt.datetime(2026, 11, 20, 18, 0).isoformat(sep=" "))
    posted = []

    async def _post(db_, conv, actor, actor_row, action, target_name=None, value=None, **_kw):   # V0670 70-C7: target_key, outcome_for
        await db_.commit()
        posted.append((action, target_name, value))
        return types.SimpleNamespace(seq=len(posted))

    async def _yes(*a, **k):
        return True

    async def _peer(db_, base):
        return base

    async def _names(db_, keys):
        return {k: k for k in (keys or [])}

    async def _owners(db_, dids):
        return {x: 1 for x in dids}
    real_serialize = cs.serialize_message
    monkeypatch.setattr(rooms, "_post_system", _post)
    # the act's row is a stand-in (above); a real message is serialized as ever
    monkeypatch.setattr(cs, "serialize_message", lambda m: real_serialize(m) if isinstance(m, models.ChatMessage) else {"seq": m.seq})
    monkeypatch.setattr(cs, "display_names", _names)          # PostgreSQL-only reads (= ANY): their answers stand in
    monkeypatch.setattr(cs, "agent_owner_map", _owners)
    monkeypatch.setattr(fed, "caller_is", lambda db_, peer, origin: _yes() if peer == origin else _no())
    monkeypatch.setattr(fed, "fed_rate_ok", _yes)
    monkeypatch.setattr(fed, "federation_enabled", lambda: True)
    monkeypatch.setattr(fed, "assert_peer_allowed", _peer)
    monkeypatch.setattr(fed, "self_base_url", lambda: HOST)
    monkeypatch.delenv(cs.ROOM_MTLS_SWITCH, raising=False)
    d.posted = posted
    return d


async def _no(*a, **k):
    return False


def _room(d, owner=OWNER, rule="anyone"):
    return run(rooms.create_room(d, owner, "Work room", "topic", rule)).id


def _conv(d, conv_id):
    d.sync.expire_all()
    return d.sync.query(models.Conversation).filter_by(id=conv_id).one()


def _seat(d, conv_id, actor=None, *, remote=None, state="active", role="member"):
    if remote:
        row = models.ConversationParticipant(conversation_id=conv_id, ptype="remote", remote_key=remote, role=role, state=state)
    elif actor.ptype == "agent":
        row = models.ConversationParticipant(conversation_id=conv_id, ptype="agent", agent_did=actor.agent_did, role=role, state=state)
    else:
        row = models.ConversationParticipant(conversation_id=conv_id, ptype="developer", developer_id=actor.developer_id,
                                             role=role, state=state)
    d.sync.add(row)
    d.sync.commit()
    return row


def _row(d, conv_id, actor):
    d.sync.expire_all()
    return run(cs._my_row(d, conv_id, actor))


def _remote_row(d, conv_id, key):
    d.sync.expire_all()
    return d.sync.query(models.ConversationParticipant).filter_by(conversation_id=conv_id, remote_key=key).one()


def _lines(d, conv_id, n=2):
    for seq in range(1, n + 1):
        d.sync.add(models.ChatMessage(id=f"{conv_id[:8]}-m{seq}", conversation_id=conv_id, seq=seq, sender_ptype="developer",
                                      sender_id="1", kind="text", body=f"line {seq}", client_ref=f"ref-{seq}-0123456789",
                                      created_at=dt.datetime(2026, 11, 20, 18, seq)))
    conv = d.sync.query(models.Conversation).filter_by(id=conv_id).one()
    conv.last_seq = n
    d.sync.commit()


def _rule(d, conv_id, value="on", actor=OWNER):
    return run(rooms.room_action(d, conv_id, actor, "mtls", value=value))


# ─────────────────────────────── O1: the act and the head ───────────────────────────────

def test_the_owner_asks_and_stops_asking_and_the_head_says_so(host):
    rid = _room(host)
    assert _rule(host, rid, "on")["agent_mtls_required"] is True
    assert _conv(host, rid).agent_mtls_required is True
    info = run(rooms.room_info(host, OWNER, rid))
    assert info["agent_mtls_required"] is True
    assert rooms._head(_conv(host, rid), _row(host, rid, OWNER))["agent_mtls_required"] is True
    assert host.posted[-1] == ("mtls", None, "on")                  # the act is the room's own visible row
    assert _rule(host, rid, "off")["agent_mtls_required"] is False
    with pytest.raises(cs.ChatError) as e:
        _rule(host, rid, "maybe")
    assert e.value.status_code == 422


def test_only_the_owner_sets_it_and_a_registry_may_switch_it_off(host, monkeypatch):
    rid, other = _room(host), _room(host)
    _seat(host, rid, PERSON, role="moderator")
    with pytest.raises(cs.ChatError) as e:
        _rule(host, rid, "on", actor=PERSON)
    assert e.value.status_code == 403 and "only the room's owner" in e.value.detail
    _rule(host, rid, "on")
    monkeypatch.setenv(cs.ROOM_MTLS_SWITCH, "false")
    with pytest.raises(cs.ChatError) as e:
        _rule(host, other, "on")
    assert e.value.status_code == 409 and "switched off on this registry" in e.value.detail
    assert _rule(host, rid, "off")["agent_mtls_required"] is False  # stopping asking stays possible


def test_asking_twice_or_stopping_twice_is_refused_and_changes_nothing(host):
    rid = _room(host)
    with pytest.raises(cs.ChatError) as e:
        _rule(host, rid, "off")
    assert e.value.status_code == 409 and "does not ask" in e.value.detail
    _rule(host, rid, "on")
    n = len(host.posted)
    with pytest.raises(cs.ChatError) as e:
        _rule(host, rid, "on")
    assert e.value.status_code == 409 and "already asks" in e.value.detail
    assert len(host.posted) == n                                     # no row for an act that did nothing


def test_an_agent_owner_turns_it_on_only_once_it_meets_it(host):
    rid = _room(host, owner=A_OFF)
    with pytest.raises(cs.ChatError) as e:
        _rule(host, rid, "on", actor=A_OFF)
    assert e.value.status_code == 409 and "yours is not enrolled" in e.value.detail
    rid2 = _room(host, owner=A_ON)
    assert _rule(host, rid2, "on", actor=A_ON)["agent_mtls_required"] is True


def test_the_act_reads_as_a_sentence_on_every_copy():
    on = cs._system_sentence("room.mtls", {"by_name": "Ada", "action": "mtls", "value": "on"})
    off = cs._system_sentence("room.mtls", {"by_name": "Ada", "action": "mtls", "value": "off"})
    assert "Ada" in on and "mTLS" in on and on != off and "Ada" in off


# ─────────────────────────────── O1: the gate, site by site ───────────────────────────────

def test_an_agent_without_an_identity_reads_nothing_of_the_room_and_says_how_to_enroll(host):
    rid = _room(host)
    for a in (A_ON, A_OFF, PERSON):
        _seat(host, rid, a)
    _lines(host, rid)
    assert len(run(cs.list_messages(host, rid, A_OFF))["messages"]) == 2      # before the rule: as today
    _rule(host, rid, "on")
    with pytest.raises(cs.ChatError) as e:
        run(cs.list_messages(host, rid, A_OFF))
    assert e.value.status_code == 403
    assert e.value.detail == "this room needs an active mTLS identity: yours is not enrolled; enroll with POST /api/v1/agent/enable-mtls"
    assert len(run(cs.list_messages(host, rid, A_ON))["messages"]) == 2      # enrolled: reads
    assert len(run(cs.list_messages(host, rid, PERSON))["messages"]) == 2    # a person is not asked


def test_a_revoked_agent_reads_when_and_who_restores_it(host):
    rid = _room(host)
    _seat(host, rid, A_REV)
    _rule(host, rid, "on")
    with pytest.raises(cs.ChatError) as e:
        run(cs.list_messages(host, rid, A_REV))
    assert e.value.status_code == 403 and "was revoked at 2026-11-20 17:00 UTC; an administrator enrolls it again" in e.value.detail


def test_the_agents_sync_leaves_out_the_room_and_keeps_every_other(host):
    rid, other = _room(host), _room(host)
    for r in (rid, other):
        _seat(host, r, A_OFF)
        _lines(host, r)
    _rule(host, rid, "on")
    got = run(cs.sync_since(host, A_OFF, "2026-01-01T00:00:00+00:00"))
    assert {m["conversation_id"] for m in got["messages"]} == {other}
    _seat(host, rid, A_ON)
    got_on = run(cs.sync_since(host, A_ON, "2026-01-01T00:00:00+00:00"))
    assert {m["conversation_id"] for m in got_on["messages"]} == {rid}


def test_the_agents_own_speech_is_refused_and_the_rooms_own_row_is_not(host):
    rid = _room(host)
    _seat(host, rid, A_OFF)
    _rule(host, rid, "on")
    conv, row = _conv(host, rid), _row(host, rid, A_OFF)
    with pytest.raises(cs.ChatError) as e:
        run(cs.room_posting_gate(host, conv, row, A_OFF))
    assert e.value.status_code == 403 and "yours is not enrolled" in e.value.detail
    run(cs.room_posting_gate(host, conv, row, A_OFF, speech=False))    # a system row records an act; it is nobody's speech
    run(cs.room_posting_gate(host, conv, _row(host, rid, OWNER), OWNER))


def test_deliveries_leave_out_an_agent_without_an_identity_and_nobody_else(host):
    rid = _room(host)
    for a in (A_ON, A_OFF, PERSON):
        _seat(host, rid, a)
    keys = lambda: {r["key"] for r in run(cs.recipients_snapshot(host, _conv(host, rid), OWNER))}   # noqa: E731
    before = keys()
    _rule(host, rid, "on")
    assert before - keys() == {A_OFF.key}


def test_a_local_agent_joins_with_its_identity_or_reads_why_not(host):
    rid = _room(host)
    _rule(host, rid, "on")
    with pytest.raises(cs.ChatError) as e:
        run(rooms.join_local(host, A_OFF, rid))
    assert e.value.status_code == 403 and "enable-mtls" in e.value.detail
    assert run(rooms.join_local(host, A_ON, rid))["state"] == "active"
    assert run(rooms.join_local(host, PERSON, rid))["state"] == "active"


def test_the_member_list_marks_each_local_agent(host):
    rid = _room(host)
    for a in (A_ON, A_OFF, PERSON):
        _seat(host, rid, a)
    _rule(host, rid, "on")
    marks = {m["key"]: m.get("mtls") for m in run(rooms.room_info(host, OWNER, rid))["members"]}
    assert marks[f"agt:{ON}"] == "active" and marks[f"agt:{OFF}"] == "lapsed" and marks["dev:3"] is None


def test_control_without_the_rule_nothing_is_asked(host):
    rid = _room(host)
    _seat(host, rid, A_OFF)
    _lines(host, rid)
    assert len(run(cs.list_messages(host, rid, A_OFF))["messages"]) == 2
    run(cs.room_posting_gate(host, _conv(host, rid), _row(host, rid, A_OFF), A_OFF))
    assert {m["conversation_id"] for m in run(cs.sync_since(host, A_OFF, "2026-01-01T00:00:00+00:00"))["messages"]} == {rid}


# ─────────────────────────────── O2: federation ───────────────────────────────

def test_turning_it_on_invites_remote_agents_back_and_leaves_remote_people_seated(host):
    rid = _room(host)
    _seat(host, rid, remote=SZ)
    _seat(host, rid, remote=LENA)
    _rule(host, rid, "on")
    sz, lena = _remote_row(host, rid, SZ), _remote_row(host, rid, LENA)
    assert (sz.state, sz.role) == ("pending", "invited")
    assert (lena.state, lena.role) == ("active", "member")


def test_a_remote_agent_joins_only_with_its_homes_word_never_on_the_hosts_copy_of_its_card(host):
    rid = _room(host, rule="anyone")
    _rule(host, rid, "on")
    join = lambda key, word=None: run(rooms.seat_remote(host, rid, key, "an agent", B, member_mtls=word))  # noqa: E731
    with pytest.raises(cs.ChatError) as e:
        join(f"did:theprotocol:b.example:a1@{B}")
    assert e.value.status_code == 403 and "your registry did not vouch for one" in e.value.detail
    with pytest.raises(cs.ChatError) as e:
        join(f"did:theprotocol:b.example:a2@{B}", {"enrolled": False, "revoked_at": None})
    assert e.value.status_code == 403 and "says yours is not active" in e.value.detail
    host.sync.add(models.AgentCard(agent_did="did:theprotocol:b.example:a3", developer_id=1, name="a3", is_active=True,
                                   card_data={"federation_metadata": {"mtls_enabled": False}}))
    host.sync.commit()
    assert join(f"did:theprotocol:b.example:a3@{B}", {"enrolled": True, "revoked_at": None})["state"] == "active"   # a lagging copy is never read
    assert join(f"did:theprotocol:b.example:a4@{B}", {"enrolled": True, "revoked_at": None})["state"] == "active"  # no copy here
    assert join(f"dev:9@{B}")["state"] == "active"                    # a remote person is not asked


def test_a_parked_agent_is_seated_again_by_its_homes_next_join_in_its_role_and_still_muted(host):
    rid = _room(host, rule="request")                               # a plain pending seat here would wait for an operator
    row = _seat(host, rid, remote=SZ, role="moderator")
    row.can_post = False                                             # muted by an operator before the rule
    host.sync.commit()
    _rule(host, rid, "on")
    assert _remote_row(host, rid, SZ).parked_role == "moderator"
    head = run(rooms.seat_remote(host, rid, SZ, "sz", B, member_mtls={"enrolled": True, "revoked_at": None}))
    assert head["state"] == "active" and head["agent_mtls_required"] is True
    back = _remote_row(host, rid, SZ)
    assert (back.role, bool(back.can_post), back.parked_role) == ("moderator", False, None)


def test_stopping_asking_seats_every_held_agent_again_in_its_role(host):
    rid = _room(host, rule="invited")
    _seat(host, rid, remote=SZ, role="moderator")
    other = f"did:theprotocol:b.example:other@{B}"
    _seat(host, rid, remote=other)
    _seat(host, rid, remote=LENA)
    _rule(host, rid, "on")
    assert {_remote_row(host, rid, k).state for k in (SZ, other)} == {"pending"}
    info = {m["key"]: m for m in run(rooms.room_info(host, OWNER, rid))["members"]}
    assert info[SZ].get("held_for_mtls") is True and info[LENA].get("held_for_mtls") is None
    _rule(host, rid, "off")
    got = {k: (_remote_row(host, rid, k).state, _remote_row(host, rid, k).role, _remote_row(host, rid, k).parked_role)
           for k in (SZ, other, LENA)}
    assert got == {SZ: ("active", "moderator", None), other: ("active", "member", None), LENA: ("active", "member", None)}


def test_a_held_seat_an_operator_removed_is_not_given_back_and_a_new_invitation_starts_fresh(host):
    rid = _room(host, rule="invited")
    _seat(host, rid, remote=SZ, role="moderator")
    _rule(host, rid, "on")
    run(rooms.room_action(host, rid, OWNER, "remove", target_key=SZ))
    assert (_remote_row(host, rid, SZ).state, _remote_row(host, rid, SZ).parked_role) == ("left", None)
    run(rooms.room_action(host, rid, OWNER, "invite", target_key=SZ))
    head = run(rooms.seat_remote(host, rid, SZ, "sz", B, member_mtls={"enrolled": True, "revoked_at": None}))
    assert head["state"] == "active" and _remote_row(host, rid, SZ).role == "member"   # the old role is not handed back
    _rule(host, rid, "off")
    assert _remote_row(host, rid, SZ).role == "member"


def test_the_relay_route_asks_its_homes_word_of_every_agent_post(host):
    rid = _room(host)
    _seat(host, rid, remote=SZ)
    _rule(host, rid, "on")
    run(rooms.seat_remote(host, rid, SZ, "sz", B, member_mtls={"enrolled": True, "revoked_at": None}))
    req = rfed.RelaySend(conversation_ref=rid, sender_key=SZ, sender_display="sz", body="hello", client_ref="ref-relay-0001")
    with pytest.raises(HTTPException) as e:
        run(rfed.relay_send(req, peer=B, db=host))
    assert e.value.status_code == 403 and "your registry did not vouch for one" in e.value.detail
    req.sender_mtls = {"enrolled": False, "revoked_at": "2026-11-20T17:00:00"}
    with pytest.raises(HTTPException) as e:
        run(rfed.relay_send(req, peer=B, db=host))
    assert e.value.status_code == 403 and "says yours is not active" in e.value.detail
    assert (_remote_row(host, rid, SZ).state, _remote_row(host, rid, SZ).parked_role) == ("pending", "member")   # V0674 74-KS: the lapse drops the seat
    run(rooms.vouched_or_raise(host, "did:theprotocol:b.example:sz", {"enrolled": True, "revoked_at": None}, B))


def test_a_parked_seats_relay_reads_why_and_an_invitees_reads_its_own_sentence(host):
    rid = _room(host)
    _seat(host, rid, remote=SZ)
    _rule(host, rid, "on")
    with pytest.raises(cs.ChatError) as e:
        run(rooms.relay_gate(host, _conv(host, rid), _remote_row(host, rid, SZ)))
    assert e.value.status_code == 403 and "join it again so your registry can vouch for yours" in e.value.detail
    invitee = f"did:theprotocol:b.example:new@{B}"
    run(rooms.room_action(host, rid, OWNER, "invite", target_key=invitee))
    with pytest.raises(cs.ChatError) as e:
        run(rooms.relay_gate(host, _conv(host, rid), _remote_row(host, rid, invitee)))
    assert "join it again" not in e.value.detail                      # never seated, so never held


def test_a_parked_agents_home_receives_nothing_and_a_remote_persons_home_does(host, monkeypatch):
    async def _none(*a, **k):
        return None

    async def _wire(*a, **k):
        return []
    monkeypatch.setattr(fed, "participant_wire", _wire)
    monkeypatch.setattr(fed, "room_owner_wire_key", _none)
    monkeypatch.setattr(fed, "mentions_wire", _none)
    monkeypatch.setattr(fed, "wake_after_commit", lambda db_: None)

    async def _wire_id(db_, ptype, pid):
        return f"dev:{pid}"
    monkeypatch.setattr(fed, "local_wire_id", _wire_id)
    rid = _room(host)
    _seat(host, rid, remote=SZ)
    _seat(host, rid, remote=LENA)
    msg = models.ChatMessage(id="m-out", conversation_id=rid, seq=1, sender_ptype="developer", sender_id="1", kind="text",
                             body="hello", client_ref="ref-out-0123456789", created_at=dt.datetime(2026, 11, 20, 18, 1))
    targets = lambda: {o.peer_base_url for o in host.sync.query(models.ChatFederationOutbox).filter_by(conversation_id=rid)}  # noqa: E731
    assert run(fed.enqueue_delivery(host, _conv(host, rid), msg, "owner")) == 2           # before the rule: both homes
    host.sync.query(models.ChatFederationOutbox).delete()
    host.sync.commit()
    _rule(host, rid, "on")
    run(fed.enqueue_delivery(host, _conv(host, rid), msg, "owner"))
    host.sync.commit()
    assert targets() == {C}
    assert fed.message_envelope(_conv(host, rid), msg, "owner", [], "dev:1")["conversation"]["agent_mtls_required"] is True


def test_this_registrys_word_for_its_own_agents(host):
    assert run(rooms.local_vouching(host, A_ON)) == {"enrolled": True, "revoked_at": None}
    assert run(rooms.local_vouching(host, A_OFF)) == {"enrolled": False, "revoked_at": None}
    assert run(rooms.local_vouching(host, A_REV))["enrolled"] is False
    assert run(rooms.local_vouching(host, A_REV))["revoked_at"].startswith("2026-11-20T17:00")
    assert run(rooms.local_vouching(host, PERSON)) is None


@pytest.fixture()
def mirror(monkeypatch):
    d = sqlite_db(models.Developer, models.Agent, models.Conversation, models.ConversationParticipant,
                  models.ChatMessage, models.ChatBlock, models.ChatReaction, models.ChatPin, models.AgentCard,
                  models.PeerRegistry)
    d.sync.add(models.Developer(id=1, name="d1", email="d1@example.org", hashed_password="x"))
    for did, on in ((ON, True), (OFF, False)):
        d.sync.add(models.Agent(did=did, client_id=f"c-{did[-3:]}", hashed_client_secret="x", creator_developer_id=1,
                                status="active", enforcement_status="active", mtls_enabled=on))
    d.sync.commit()
    d.sync.connection().connection.dbapi_connection.create_function(
        "now", 0, lambda: dt.datetime(2026, 11, 20, 18, 0).isoformat(sep=" "))

    async def _yes(*a, **k):
        return True

    async def _peer(db_, base):
        return base
    monkeypatch.setattr(fed, "self_base_url", lambda: B)
    monkeypatch.setattr(fed, "federation_enabled", lambda: True)
    monkeypatch.setattr(fed, "assert_peer_allowed", _peer)
    monkeypatch.setattr(fed, "caller_is", lambda db_, peer, origin: _yes())
    monkeypatch.setattr(fed, "fed_rate_ok", _yes)
    monkeypatch.setattr(fed, "_we_relayed", _no)
    monkeypatch.setattr(cs, "deliver", lambda *a, **k: None)
    monkeypatch.setattr(cs, "spawn", lambda coro, what=None: coro.close())

    async def _names(db_, keys):
        return {k: k for k in (keys or [])}

    async def _owners(db_, dids):
        return {x: 1 for x in dids}
    monkeypatch.setattr(cs, "display_names", _names)          # PostgreSQL-only reads (= ANY): their answers stand in
    monkeypatch.setattr(cs, "agent_owner_map", _owners)
    return d


def envelope(seq, **head):
    conv = {"id": "room-1", "kind": "room", "title": "Work room", "topic": "t", "join_rule": "request",
            "participants": [{"ptype": "remote", "key": f"commander@{HOST}", "state": "active", "role": "member"},
                             {"ptype": "remote", "key": f"{ON}@{B}", "state": "active", "role": "member"},
                             {"ptype": "remote", "key": f"{OFF}@{B}", "state": "active", "role": "member"}]}
    conv.update(head)
    return {"v": 1, "host_registry": HOST, "conversation": conv,
            "message": {"id": f"m{seq}", "seq": seq, "kind": "text", "body": "hello", "card": None, "mentions": None,
                        "client_ref": f"ref-{seq}-0123456789",
                        "sender": {"id": "commander", "registry": HOST, "display_name": "The Commander"},
                        "created_at": dt.datetime(2026, 11, 20, 18, 0, tzinfo=dt.timezone.utc).isoformat()}}


def _mirror_conv(d):
    d.sync.expire_all()
    return d.sync.query(models.Conversation).filter_by(host_registry=HOST, remote_ref="room-1").one()


def test_a_copy_follows_its_hosts_rule_and_an_older_hosts_silence_changes_nothing(mirror):
    run(fed.receive_delivery(mirror, envelope(1, agent_mtls_required=True), HOST))
    assert _mirror_conv(mirror).agent_mtls_required is True
    run(fed.receive_delivery(mirror, envelope(2), HOST))             # a host that states nothing of it
    assert _mirror_conv(mirror).agent_mtls_required is True
    run(fed.receive_delivery(mirror, envelope(3, agent_mtls_required=False), HOST))
    assert _mirror_conv(mirror).agent_mtls_required is False


def test_the_resident_refuses_its_lapsed_agent_before_the_host_hears_of_it(mirror, monkeypatch):
    run(fed.receive_delivery(mirror, envelope(1, agent_mtls_required=True), HOST))
    conv = _mirror_conv(mirror)
    sent = []

    async def _relay(db_, conv_, sender_key, display, kind, body, card, client_ref, reply_to_seq=None):
        sent.append(sender_key)
        return {"seq": 2, "host_seq": 2}

    async def _wire_id(db_, ptype, pid):
        return pid
    monkeypatch.setattr(fed, "relay_to_host", _relay)
    monkeypatch.setattr(fed, "local_wire_id", _wire_id)
    with pytest.raises(cs.ChatError) as e:
        run(chat_router._relay_resident_send(mirror, conv, _row(mirror, conv.id, A_OFF), A_OFF, "text", "hi", None,
                                             "ref-res-0123456789"))
    assert e.value.status_code == 403 and "yours is not enrolled" in e.value.detail
    assert sent == []                                                 # nothing left this registry
    with pytest.raises(cs.ChatError):
        run(cs.list_messages(mirror, conv.id, A_OFF))                 # its copy's reads are gated here as well
    assert len(run(cs.list_messages(mirror, conv.id, A_ON))["messages"]) == 1


# ─────────────────────────────── found on the way: an invitation is the invitee's to take ───────────────────────────────

def test_an_operator_cannot_take_an_invitation_on_the_invitees_behalf(host):
    """An operator's accept seated an INVITED member (pending, role invited: since 0242 a seat the database keeps) without the
    invitee ever joining; in a room that asks agents for mTLS it seated a parked remote agent without its registry's word."""
    rid = _room(host, rule="request")
    run(rooms.room_action(host, rid, OWNER, "invite", target_key=LENA))
    assert (_remote_row(host, rid, LENA).state, _remote_row(host, rid, LENA).role) == ("pending", "invited")
    with pytest.raises(cs.ChatError) as e:
        run(rooms.room_action(host, rid, OWNER, "accept", target_key=LENA))
    assert e.value.status_code == 409 and "its own join seats it" in e.value.detail
    assert _remote_row(host, rid, LENA).state == "pending"
    _seat(host, rid, remote=SZ)
    _rule(host, rid, "on")                                            # parks the remote agent: pending, invited
    with pytest.raises(cs.ChatError):
        run(rooms.room_action(host, rid, OWNER, "accept", target_key=SZ))
    assert _remote_row(host, rid, SZ).state == "pending"


def test_control_an_operator_still_accepts_a_request_to_join(host):
    rid = _room(host, rule="request")
    asker = f"dev:21@{C}"
    assert run(rooms.seat_remote(host, rid, asker, "asker", C))["state"] == "pending"
    run(rooms.room_action(host, rid, OWNER, "accept", target_key=asker))
    assert _remote_row(host, rid, asker).state == "active"


def test_the_room_says_whether_this_registry_lets_its_owner_ask(host, monkeypatch):
    rid = _room(host)
    assert run(rooms.room_info(host, OWNER, rid))["agent_mtls_allowed"] is True
    monkeypatch.setenv(cs.ROOM_MTLS_SWITCH, "false")
    assert run(rooms.room_info(host, OWNER, rid))["agent_mtls_allowed"] is False


# ─────────────────────────────── the migration ───────────────────────────────

def test_the_migration_adds_the_column_off_for_every_room_and_takes_it_away_again():
    import ast
    import pathlib
    versions = pathlib.Path(__file__).resolve().parent.parent / "alembic" / "versions"
    found = sorted(versions.glob("*_room_agent_mtls.py"))
    assert len(found) == 1, found
    src = found[0].read_text(encoding="utf-8")
    tree = ast.parse(src)
    names = {t.id: n.value for n in tree.body if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name)}
    rev = ast.literal_eval(names["revision"])
    assert rev == found[0].stem and len(rev) <= 32
    assert ast.literal_eval(names["down_revision"])                   # in the chain (the graph check holds it to one head)
    assert 'add_column("conversations", sa.Column("agent_mtls_required", sa.Boolean(), nullable=False, ' \
           'server_default=sa.false()))' in src
    assert 'drop_column("conversations", "agent_mtls_required")' in src
    col = models.Conversation.__table__.c.agent_mtls_required
    assert col.nullable is False and col.server_default is not None   # the model and the database agree: off unless asked


# ─────────────────────────────── every seat a read resolves asks it ───────────────────────────────

def _line(d, conv_id):
    d.sync.add(models.ChatMessage(id=f"{conv_id[:8]}-x1", conversation_id=conv_id, seq=1, sender_ptype="developer",
                                  sender_id="1", kind="text", body="the line", client_ref="ref-x1-0123456789",
                                  created_at=dt.datetime(2026, 11, 20, 18, 1)))
    conv = d.sync.query(models.Conversation).filter_by(id=conv_id).one()
    conv.last_seq = 1
    d.sync.commit()
    return f"{conv_id[:8]}-x1"


def test_a_messages_history_and_a_cards_history_ask_it_too(host):
    rid = _room(host)
    _seat(host, rid, A_OFF)
    _seat(host, rid, A_ON)
    mid = _line(host, rid)
    _rule(host, rid, "on")
    for read in (cs.message_history, cs.card_history):
        with pytest.raises(cs.ChatError) as e:
            run(read(host, rid, mid, A_OFF))
        assert e.value.status_code == 403 and "enable-mtls" in e.value.detail, read.__name__
    run(cs.message_history(host, rid, mid, A_ON))                     # control: enrolled, it reads the history


def test_an_agent_without_an_identity_can_still_leave_mute_and_set_its_wake_but_not_accept(host):
    rid, other = _room(host), _room(host)
    _seat(host, rid, A_OFF)
    _seat(host, other, A_OFF, state="pending", role="invited")
    _rule(host, rid, "on")
    _rule(host, other, "on")
    run(cs.set_muted(host, rid, A_OFF, True))
    assert run(cs.set_state(host, rid, A_OFF, "leave"))["my_state"] == "left"
    with pytest.raises(cs.ChatError) as e:
        run(cs.set_state(host, other, A_OFF, "accept"))              # an accept seats it: the rule asks
    assert e.value.status_code == 403
    assert run(cs.set_state(host, other, A_OFF, "decline"))["my_state"] == "left"


def test_an_agent_whose_did_is_stored_with_capitals_reads_as_enrolled(host):
    """session-lead's note (seq 6254): the gate lowercased the DID before a lookup that matches it as given or in lower case,
    so a DID stored with capitals read as not enrolled (0 of 103 EU and 0 of 33 ASIA agents have one today)."""
    caps = "did:theprotocol:a.example:CapsAgent"
    host.sync.add(models.Agent(did=caps, client_id="c-caps", hashed_client_secret="x", creator_developer_id=1,
                               status="active", enforcement_status="active", mtls_enabled=True))
    host.sync.commit()
    rid = _room(host)
    agent = cs.Actor("agent", agent_did=caps, display_name="caps")
    _seat(host, rid, agent)
    _rule(host, rid, "on")
    run(cs.require_room_mtls(host, _conv(host, rid), agent))           # enrolled: no refusal
    assert run(rooms.local_vouching(host, agent)) == {"enrolled": True, "revoked_at": None}


# V0688 88-WA: this test drives a door with an identity no peer row stands for (or with a stand-in database); the home rule has its own tests
# (test_agent_home_88wa.py, test_agent_home_88wa_db.py, test_agent_home_routes_88wa.py), so here it only counts.
import pytest as _pytest_88wa  # noqa: E402


@_pytest_88wa.fixture(autouse=True)
def _home_rule_in_shadow_88wa(monkeypatch):
    monkeypatch.setenv("AGENT_HOME_MODE", "shadow")
