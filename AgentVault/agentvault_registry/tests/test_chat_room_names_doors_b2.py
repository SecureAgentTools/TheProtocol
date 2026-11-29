"""Batch B P2, order C3 (session-code, 2026-11-20; design sessionlogs2026/DESIGN_2026-11-20_B0_ROOM_FIXES.md, orders R1 and
R4, with session-lead's four finds in the work room and V2's walk): a cross-frame room names its members and lets people
in, on its host and on every copy.

Pinned here over real (SQLite) rows, the host's half and the resident's (the mirror's):
  * names: a remote member's name, as its home states it on a join, a relayed line or a delivery's participant list, is kept
    on its seat; the thread read, the room panel and an action's row name it so; a member nobody named yet reads as its
    handle (or an agent, or a member) on its registry's host, never as its raw address;
  * the mirror follows the host's head (title, topic, join rule) on every delivery, and keeps the developer behind the
    room's owner (only one the host vouches for);
  * the owner rule: that developer's lines reach every member, on the host by its developer id, on a mirror by its key;
  * mentions: a remote member is addressable (its DID; its handle and name rank as a card name does), a relayed line keeps
    whom it names, and a delivery carries them to the mirror as the mirror's own keys;
  * a line's number on its host (`host_seq`) on every copy;
  * the way in: the act route takes `invite`, a local join answers its conversation, a non-member's refusal names the
    room's address;
  * wake modes: a member sets its own on a mirror (another's stays the host's), and a room's page serves remote members'.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import types

import pytest
from pydantic import ValidationError

from agentvault_registry import models
from agentvault_registry.services import chat_federation as fed
from agentvault_registry.services import chat_mentions as cm
from agentvault_registry.services import chat_rooms as rooms
from agentvault_registry.services import chat_service as cs
from tests._sqlite_db import sqlite_db

HOST, B = "https://a.example", "https://b.example"
OWNER = cs.Actor("developer", developer_id=1, display_name="owner")
LOCAL = cs.Actor("developer", developer_id=3, display_name="local member")
STRANGER = cs.Actor("developer", developer_id=4, display_name="stranger")
LENA = f"dev:17304@{B}"
SZ = f"did:theprotocol:b.example:1d1dbcaa@{B}"


def run(coro):
    return asyncio.run(coro)


# ─────────────────────────────── pure ───────────────────────────────

def test_the_act_route_takes_every_action_the_service_takes_invite_included():
    from agentvault_registry.routers.chat import RoomMemberAct
    for action in rooms.ROOM_ACTIONS:
        assert RoomMemberAct(action=action).action == action
    with pytest.raises(ValidationError):
        RoomMemberAct(action="promote")


@pytest.mark.parametrize("rid, want", [
    ("alice@https://b.example", "alice on b.example"),
    ("did:theprotocol:b.example:1d1d@https://b.example", "an agent on b.example"),
    ("dev:17304@https://b.example", "a member on b.example"),
])
def test_a_member_nobody_named_reads_as_its_handle_or_kind_on_its_registry(rid, want):
    assert cs.remote_fallback_name(rid) == want


def test_a_wire_name_is_kept_as_one_short_line():
    assert cs.clean_display_name("  Lena\n\tBrandt\x00 ") == "Lena Brandt"
    assert cs.clean_display_name("x" * 300) == "x" * 120
    assert cs.clean_display_name("   ") is None and cs.clean_display_name(None) is None and cs.clean_display_name(7) is None


def test_a_line_names_its_number_on_the_host():
    m = types.SimpleNamespace(id="m", conversation_id="c", seq=17, remote_seq=18, sender_ptype="remote", sender_id=LENA,
                              kind="text", body="hi", card=None, reply_to=None, client_ref="r", mentions=None,
                              created_at=None, edited_at=None, deleted_at=None, card_updated_at=None)
    assert cs.serialize_message(m)["host_seq"] == 18 and cs.serialize_message(m)["seq"] == 17
    m.remote_seq = None
    assert cs.serialize_message(m)["host_seq"] == 17
    m.deleted_at = dt.datetime(2026, 11, 20, tzinfo=dt.timezone.utc)
    assert cs.serialize_message(m)["host_seq"] == 17


def _row(ptype, sid, body="a line"):
    return {"sender_ptype": ptype, "sender_id": sid, "body": body, "mentions": None, "kind": "text"}


def test_the_rooms_owner_developer_reaches_every_member_on_the_host_and_on_a_mirror():
    me = cs.Actor("agent", agent_did="did:theprotocol:b.example:me")
    host_conv = {"kind": "room", "owner_id": None, "owner_key": "dev:6"}
    mirror_conv = {"kind": "room", "owner_id": None, "owner_key": "rem:commander@https://a.example"}
    assert cs.reaches_me(me, _row("developer", "6"), host_conv, None, set())
    assert cs.reaches_me(me, _row("remote", "commander@https://a.example"), mirror_conv, None, set())
    assert cs.reaches_me(me, _row("remote", "Commander@https://a.example"), mirror_conv, None, set())   # case
    assert not cs.reaches_me(me, _row("remote", "someone@https://a.example"), mirror_conv, None, set())
    assert not cs.reaches_me(me, _row("developer", "7"), host_conv, None, set())


def test_control_an_org_rooms_owner_rule_is_unchanged():
    me = cs.Actor("agent", agent_did="did:theprotocol:b.example:me")
    org = {"kind": "org", "owner_id": 6}
    assert cs.reaches_me(me, _row("developer", "6"), org, None, set())
    assert not cs.reaches_me(me, _row("developer", "7"), org, None, set())


def test_an_on_call_member_wakes_for_the_rooms_owner_all_by_its_key():
    row = _row("remote", "commander@https://a.example", body="@all please read")
    assert cs.wake_mode_lets_through("on-call", me_key="agt:x", me_did="x", row=row, conv_kind="room", owner_id=None,
                                     decided_for=None, owner_key="rem:commander@https://a.example") is True
    assert cs.wake_mode_lets_through("on-call", me_key="agt:x", me_did="x", row=row, conv_kind="room", owner_id=None,
                                     decided_for=None, owner_key=None) is False


# ─────────────────────────────── the host ───────────────────────────────

@pytest.fixture()
def host(monkeypatch):
    # V0670 70-C1: room_info reads, for the room's owner, the organizations it may name as the room's (organizations,
    # organization_members), and a rail card in a hosted room queues its line (chat_federation_outbox)
    d = sqlite_db(models.Developer, models.Conversation, models.ConversationParticipant, models.ChatRoomBan,
                  models.ChatMessage, models.Agent, models.AgentCard, models.Organization, models.OrganizationMember,
                  models.ChatFederationOutbox, models.ChatRoomLogo)   # V0670 70-C6: room_info reads the room's own logo
    for i in (1, 3, 4):
        d.sync.add(models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.org", hashed_password="x"))
    d.sync.add(models.Agent(did="did:theprotocol:a.example:lead", client_id="c-lead", hashed_client_secret="x",
                            creator_developer_id=1, status="active", enforcement_status="active"))
    d.sync.commit()
    d.sync.connection().connection.dbapi_connection.create_function(
        "now", 0, lambda: dt.datetime(2026, 11, 20, 18, 0).isoformat(sep=" "))
    posted = []

    async def _post(db_, conv, actor, actor_row, action, target_name=None, value=None, **_kw):   # V0670 70-C7: target_key, outcome_for
        await db_.commit()
        posted.append((action, target_name, value))
        return types.SimpleNamespace(seq=len(posted))

    async def _caller_is(db_, peer, origin):
        return peer == origin

    async def _ok(*a, **k):
        return True
    monkeypatch.setattr(rooms, "_post_system", _post)
    monkeypatch.setattr(cs, "serialize_message", lambda m: {"seq": m.seq})   # the posted row is recorded, not written
    monkeypatch.setattr(fed, "caller_is", _caller_is)
    monkeypatch.setattr(fed, "fed_rate_ok", _ok)
    monkeypatch.setattr(fed, "self_base_url", lambda: HOST)
    # PostgreSQL's `= ANY(...)` reads (a local developer's name, an agent's creator) cannot run on SQLite: their answers
    # for this fixture stand in; the remote half of display_names (the stored names, the subject here) runs for real
    real_names = cs.display_names

    async def _names(db_, keys):
        keys = list(keys or [])
        out = {k: f"d{k[4:]}" for k in keys if k.startswith("dev:")}
        rem = [k for k in keys if k.startswith("rem:")]
        if rem:
            out.update(await real_names(db_, rem))
        return out

    async def _owners(db_, dids):
        return {x: 1 for x in dids}
    monkeypatch.setattr(cs, "display_names", _names)
    monkeypatch.setattr(cs, "agent_owner_map", _owners)
    d.posted = posted
    return d


def _room(db, rule="anyone"):
    """The room's conversation (create_room answers it)."""
    return run(rooms.create_room(db, OWNER, "Work room", "topic", rule))


def _conv(db, conv_id):
    db.sync.expire_all()
    return db.sync.query(models.Conversation).filter_by(id=conv_id).one()


def _seat(db, conv_id, key):
    db.sync.expire_all()
    return db.sync.query(models.ConversationParticipant).filter_by(conversation_id=conv_id, remote_key=key).one()


def test_a_remote_joiner_is_named_as_its_home_states_it(host):
    room = _room(host)
    run(rooms.seat_remote(host, room.id, LENA, "Lena Brandt", B))
    assert _seat(host, room.id, LENA).display_name == "Lena Brandt"
    assert run(cs.display_names(host, [f"rem:{LENA}"])) == {f"rem:{LENA}": "Lena Brandt"}
    assert host.posted[-1] == ("join", "Lena Brandt", None)
    info = run(rooms.room_info(host, OWNER, room.id))
    assert {m["key"]: m["name"] for m in info["members"]}[LENA] == "Lena Brandt"


def test_an_operators_act_on_a_remote_member_names_it(host):
    room = _room(host)
    run(rooms.seat_remote(host, room.id, LENA, "Lena Brandt", B))
    run(rooms.room_action(host, room.id, OWNER, "mute", LENA))
    assert host.posted[-1][:2] == ("mute", "Lena Brandt")


def test_a_relayed_line_keeps_the_senders_name_and_whom_it_names(host):
    room = _room(host)
    run(rooms.seat_remote(host, room.id, LENA, "Lena B", B))
    run(rooms.seat_remote(host, room.id, SZ, "session-code-sz", B))
    conv = _conv(host, room.id)
    part = _seat(host, room.id, LENA)
    msg, dup = run(cs.insert_remote_message(host, conv, part, LENA, "Lena Brandt", "text",
                                            "@session-code-sz please look", None, "ref-0123456789abcd"))
    assert not dup and _seat(host, room.id, LENA).display_name == "Lena Brandt"
    assert [m["key"] for m in msg.mentions] == [f"rem:{SZ}"]


def test_a_local_join_answers_the_conversation_it_opens(host):
    room = _room(host)
    address = rooms.room_address(_conv(host, room.id))
    first = run(rooms.join_by_address(host, LOCAL, address))
    again = run(rooms.join_by_address(host, LOCAL, address))          # opening it again by its link
    assert first["conversation_id"] == room.id == again["conversation_id"]


def test_a_non_members_refusal_names_the_rooms_address(host):
    room = _room(host, "request")
    conv = _conv(host, room.id)
    with pytest.raises(cs.ChatError) as e:
        run(cs.resolve_membership(host, conv, STRANGER))
    assert e.value.status_code == 403
    assert e.value.detail == f"you are not a member of this room: join it by its address room:{conv.id}@{HOST}"


def test_a_room_hosted_here_names_the_developer_behind_its_owner_seat(host):
    room = _room(host)
    conv = _conv(host, room.id)
    assert run(cs.room_owner_key(host, conv)) == "dev:1"
    owner = host.sync.query(models.ConversationParticipant).filter_by(conversation_id=conv.id, role="owner").one()
    owner.ptype, owner.developer_id, owner.agent_did = "agent", None, "did:theprotocol:a.example:lead"
    host.sync.commit()
    assert run(cs.room_owner_key(host, _conv(host, room.id))) == "dev:1"   # the agent's creator
    assert run(fed.room_owner_wire_key(host, _conv(host, room.id))) == f"dev:1@{HOST}"


def test_the_participant_list_carries_names_and_roles(host):
    room = _room(host)
    run(rooms.seat_remote(host, room.id, LENA, "Lena Brandt", B))
    wire = run(fed.participant_wire(host, _conv(host, room.id)))
    by_key = {p["key"]: p for p in wire}
    assert by_key[LENA]["name"] == "Lena Brandt" and by_key[LENA]["role"] == "member"
    owner = next(p for p in wire if p["role"] == "owner")
    assert owner["name"] == "d1"


def test_the_mention_roster_holds_a_remote_member_without_shadowing_a_local_handle(host):
    room = _room(host)
    run(rooms.seat_remote(host, room.id, SZ, "session-code-sz", B))
    run(rooms.seat_remote(host, room.id, f"ada@{B}", "Ada", B))
    roster = run(cm.mention_roster(host, room.id))
    found = cm.resolve_mentions("@session-code-sz and @did:theprotocol:b.example:1d1dbcaa and @ada", roster, None)
    assert [m["key"] for m in found] == [f"rem:{SZ}", f"rem:ada@{B}"]
    local = [{"key": "dev:9", "ptype": "developer", "developer_id": 9, "agent_did": None, "aliases": [("handle", "ada")]}]
    assert [m["key"] for m in cm.resolve_mentions("@ada", roster + local, None)] == ["dev:9"]   # a local handle wins


# ─────────────────────────────── the mirror ───────────────────────────────

OURS = f"dev:5@{B}"
C = "https://c.example"
SZ_C = f"did:theprotocol:c.example:1d1dbcaa@{C}"


@pytest.fixture()
def mirror(monkeypatch):
    d = sqlite_db(models.Developer, models.Agent, models.Conversation, models.ConversationParticipant,
                  models.ChatMessage, models.ChatBlock, models.AgentCard)
    d.sync.add(models.Developer(id=5, name="ada", email="ada@example.org", hashed_password="x", handle="ada"))
    d.sync.commit()
    d.sync.connection().connection.dbapi_connection.create_function(
        "now", 0, lambda: dt.datetime(2026, 11, 20, 18, 0).isoformat(sep=" "))

    async def _yes(*a, **k):
        return True

    async def _no(*a, **k):
        return False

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
    return d


def envelope(seq, *, topic="first topic", rule="request", owner_key=f"commander@{HOST}", mentions=None,
             sender=("commander", HOST, "The Commander")):
    return {
        "v": 1, "host_registry": HOST,
        "conversation": {"id": "room-1", "kind": "room", "title": "Work room", "topic": topic, "join_rule": rule,
                         "owner_key": owner_key,
                         "participants": [{"ptype": "remote", "key": f"commander@{HOST}", "state": "active",
                                           "role": "member", "name": "The Commander"},
                                          {"ptype": "remote", "key": SZ_C, "state": "active", "role": "member",
                                           "name": "session-code-sz"},
                                          {"ptype": "remote", "key": OURS, "state": "active", "role": "member",
                                           "name": "ada"}]},
        "message": {"id": f"m{seq}", "seq": seq, "kind": "text", "body": "hello", "card": None, "mentions": mentions,
                    "client_ref": f"ref-{seq}-0123456789",
                    "sender": {"id": sender[0], "registry": sender[1], "display_name": sender[2]},
                    "created_at": dt.datetime(2026, 11, 20, 18, 0, tzinfo=dt.timezone.utc).isoformat()},
    }


def _mirror_conv(d):
    d.sync.expire_all()
    return d.sync.query(models.Conversation).filter_by(host_registry=HOST, remote_ref="room-1").one()


def test_the_mirror_follows_the_hosts_head_on_every_delivery(mirror):
    run(fed.receive_delivery(mirror, envelope(1), HOST))
    run(fed.receive_delivery(mirror, envelope(2, topic="Release work, V0668 and after", rule="anyone"), HOST))
    conv = _mirror_conv(mirror)
    assert (conv.topic, conv.join_rule) == ("Release work, V0668 and after", "anyone")


def test_the_mirror_keeps_the_owner_the_host_vouches_for_and_no_other(mirror):
    run(fed.receive_delivery(mirror, envelope(1), HOST))
    assert _mirror_conv(mirror).owner_key == f"rem:commander@{HOST}"
    run(fed.receive_delivery(mirror, envelope(2, owner_key="mallory@https://c.example"), HOST))
    assert _mirror_conv(mirror).owner_key is None


def test_the_mirror_names_every_member_as_the_host_states_it(mirror):
    run(fed.receive_delivery(mirror, envelope(1), HOST))
    conv = _mirror_conv(mirror)
    names = run(cs.display_names(mirror, [f"rem:commander@{HOST}", f"rem:{SZ_C}"]))
    assert names == {f"rem:commander@{HOST}": "The Commander", f"rem:{SZ_C}": "session-code-sz"}
    assert run(cs.room_owner_key(mirror, conv)) == f"rem:commander@{HOST}"


def test_a_deliverys_mentions_reach_the_mirrors_own_keys(mirror):
    out = run(fed.receive_delivery(mirror, envelope(1, mentions=[OURS, SZ_C, "garbage"]), HOST))
    keys = [m["key"] for m in out["mentions"]]
    assert keys == ["dev:5", f"rem:{SZ_C}"]
    stored = mirror.sync.query(models.ChatMessage).filter_by(id=out["message_id"]).one()
    assert [m["key"] for m in stored.mentions] == ["dev:5", f"rem:{SZ_C}"]


def test_a_mirror_line_answers_the_hosts_number(mirror):
    run(fed.receive_delivery(mirror, envelope(18), HOST))
    msg = mirror.sync.query(models.ChatMessage).one()
    assert msg.seq == 1 and cs.serialize_message(msg)["host_seq"] == 18


def test_a_member_sets_its_own_wake_mode_on_the_mirror_but_not_anothers(mirror):
    run(fed.receive_delivery(mirror, envelope(1), HOST))
    conv = _mirror_conv(mirror)
    me = cs.Actor("developer", developer_id=5, display_name="ada")
    answer, line, _ = run(cs.set_wake_mode(mirror, conv.id, me, "on-call"))
    assert answer["changed"] and line is None
    row = mirror.sync.query(models.ConversationParticipant).filter_by(conversation_id=conv.id, developer_id=5).one()
    mirror.sync.refresh(row)
    assert row.wake_mode == "on-call"
    with pytest.raises(cs.ChatError) as e:
        run(cs.set_wake_mode(mirror, conv.id, me, "off", member_key=f"rem:{SZ_C}"))
    assert e.value.status_code == 409


def test_a_non_members_refusal_on_a_mirror_names_the_hosts_room(mirror):
    run(fed.receive_delivery(mirror, envelope(1), HOST))
    stranger = cs.Actor("developer", developer_id=77, display_name="x")
    with pytest.raises(cs.ChatError) as e:
        run(cs.resolve_membership(mirror, _mirror_conv(mirror), stranger))
    assert e.value.detail.endswith(f"join it by its address room:room-1@{HOST}")


def test_mentions_cross_the_wire_as_addresses(mirror, monkeypatch):
    async def _wire(db, ptype, pid):
        return "ada" if ptype == "developer" else str(pid)
    monkeypatch.setattr(fed, "local_wire_id", _wire)
    msg = types.SimpleNamespace(mentions=[{"key": "dev:5", "ptype": "developer", "developer_id": 5},
                                          {"key": f"rem:{SZ_C}", "ptype": "remote"},
                                          {"key": "agt:did:theprotocol:b.example:x", "ptype": "agent",
                                           "agent_did": "did:theprotocol:b.example:X"}])
    assert run(fed.mentions_wire(mirror, msg)) == [f"ada@{B}", SZ_C, f"did:theprotocol:b.example:x@{B}"]   # keys are lower-case
