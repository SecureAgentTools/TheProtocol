"""V0677 77-L1 (session-release, order gwo_a2dd68e606315fd71759732c; DESIGN_2026-11-25_CHAT_LINK.md part L1, the planner's find A4):
a room line copied to another registry arrives as a room line, not a direct message.

Found: routers/chat_federation.py's /deliver handed EVERY copied line to the live delivery as kind "dm", a room's included. So on the copy
`live_wakes` read each line as a direct message (PAIR_KINDS): an on-call agent homed there had its hook fired and its waiting sync woken
by every line of the room, which is model usage for a session on another registry; and `notice_type_for` made every room line a
`chat.direct` notice (pushed by default) for the developers homed there. Now:

  * a copied line is delivered under the copy's own kind (a room stays a room), so an on-call member is woken only by its room rule (a
    mention, @all from the owner, a decision about its own approval), and a room line is never a direct-message notice;
  * the decided card names its requester as the request does, and reaches_me reads it from the card where the approval's record does
    not live. (The design's "an approval card reaches a copy as a card" is NOT done: a copy validates a card as a peer, never as a
    rail (§TWOAGENT, tests/test_twoagent_chatfed_binding.py), so every rail card still travels to a copy as a line);
  * an agent gets its seat in its organization's room when it is assigned, not at its first touch of the room.

Over real (SQLite) rows with the copy's harness (tests/test_chat_room_names_doors_b2.py). RED before: the route delivered "dm", the decided
card named no requester and seat_agent_in_org_rooms did not exist.
"""
from __future__ import annotations

import ast
import asyncio
import datetime as dt
import inspect
import types

import pytest

from agentvault_registry import models
from agentvault_registry.routers import chat_federation as R
from agentvault_registry.routers import organizations as orgs
from agentvault_registry.services import chat_approvals as ca
from agentvault_registry.services import chat_federation as fed
from agentvault_registry.services import chat_service as cs
from tests._sqlite_db import sqlite_db
from tests.test_chat_room_names_doors_b2 import HOST, OURS, SZ_C, envelope, mirror  # noqa: F401  (the copy's harness and fixture)

ME_DID = "did:theprotocol:b.example:oncall"
OTHER_DID = "did:theprotocol:b.example:someone-else"


def run(coro):
    return asyncio.run(coro)


def _capture(monkeypatch):
    seen = []
    monkeypatch.setattr(cs, "deliver", lambda conv_id, conv_kind, message, recipients, name, **kw: seen.append(
        {"kind": conv_kind, "message": message, "recipients": recipients}))
    return seen


def _on_call(did=ME_DID):
    return {"ptype": "agent", "wake_mode": "on-call", "key": cs.principal_key("agent", did), "agent_did": did,
            "room_owner_id": None, "room_owner_key": f"rem:commander@{HOST}"}


# ─────────────────────────────── the line's kind ───────────────────────────────

def test_a_copied_room_line_is_delivered_as_a_room_line(mirror, monkeypatch):
    seen = _capture(monkeypatch)                     # the copy's resident is the harness's developer (OURS, ada)
    out = run(R.deliver(envelope(1), HOST, mirror))
    assert not out.get("duplicate")
    assert [s["kind"] for s in seen] == ["room"], seen


def test_an_on_call_member_of_the_copy_wakes_only_by_its_room_rule(mirror, monkeypatch):
    """The kind is the route's; whom a line names is the delivery's own (tests of the mentions on a copy): a line that names the
    member, under the kind the route chose, wakes it, and one that names nobody does not."""
    seen = _capture(monkeypatch)
    run(R.deliver(envelope(1), HOST, mirror))                                         # a line that names nobody
    plain = seen[0]
    named = {"kind": plain["kind"], "message": {**plain["message"],
                                                "mentions": [{"key": cs.principal_key("agent", ME_DID), "token": "oncall"}]}}
    assert cs.live_wakes(_on_call(), plain["message"], plain["kind"]) is False
    assert cs.live_wakes(_on_call(), named["message"], named["kind"]) is True
    assert cs.live_wakes(_on_call(OTHER_DID), named["message"], named["kind"]) is False


def test_a_copied_room_line_is_never_a_direct_message_notice(mirror, monkeypatch):
    seen = _capture(monkeypatch)
    run(R.deliver(envelope(1), HOST, mirror))
    assert cs.notice_type_for(5, seen[0]["message"], seen[0]["kind"], (), False) == "chat.message"


def test_control_a_copied_direct_message_still_wakes_and_notifies_as_one():
    line = {"kind": "text", "body": "hi", "mentions": None, "sender_ptype": "remote", "sender_id": "x@https://a.example"}
    assert cs.live_wakes(_on_call(), line, "dm") is True
    assert cs.notice_type_for(5, line, "dm", (), False) == "chat.direct"


def test_the_route_reads_the_kind_from_the_copy_never_a_literal():
    """Both live pushes of /deliver (the members, the agents asked in) take the copy's kind."""
    src = inspect.getsource(R.deliver)
    tree = ast.parse(src.lstrip())
    for call in [n for n in ast.walk(tree) if isinstance(n, ast.Call)]:
        name = getattr(call.func, "attr", None)
        if name in ("deliver", "notify_request_received") and len(call.args) >= 2:
            assert not (isinstance(call.args[1], ast.Constant) and call.args[1].value == "dm"), ast.unparse(call)


# ─────────────────────────────── a rail card on the way to a copy ───────────────────────────────

def _approval_card(kind="approval.request", requester=ME_DID):
    data = {"approval_id": "apr_1", "title": "Roll the sandbox", "expires_at": "2026-11-27T20:00:00Z", "production_impact": False}
    if kind.endswith(".request"):
        data["requester_did"] = requester
    else:
        data.update(decision="approved", decided_at="2026-11-27T19:00:00Z", decided_by_developer_id=6,
                    decided_by_name="The Commander", role="owner", requester_did=requester)
    return {"v": 1, "type": kind, "data": data, "refs": {"approval_id": "apr_1"}}


@pytest.mark.parametrize("ctype", ["approval.request", "approval.decided", "guild.order.live"])
def test_every_rail_card_travels_to_a_copy_as_a_line(ctype):
    """The design asked for an approval card to reach a copy as a card; that would make the copy validate it as a rail, which
    §TWOAGENT forbids (a host could place a rail's record in a resident's thread): it stays a line, as before."""
    card = _approval_card(ctype) if ctype.startswith("approval") else {
        "v": 1, "type": ctype, "data": {"order_id": "gwo_1", "title": "x", "status": "open"}, "refs": {"order_id": "gwo_1"}}
    kind, body, out = fed.copy_shape("card", card, None, host_label="a.example")
    assert kind == "text" and out is None and body
    assert fed.copy_shape("text", None, None, host_label="a.example") == ("text", None, None)       # a line stays as it is
    assert fed.copy_shape("card", {"v": 1, "type": "progress", "data": {}}, None, host_label="a.example")[0] == "card"


def test_control_the_copy_still_refuses_a_rail_card(mirror, monkeypatch):
    _capture(monkeypatch)
    for card in (_approval_card(), {"v": 1, "type": "service.result", "data": {"x": 1}, "refs": {}}):
        env = envelope(1)
        env["message"].update(kind="card", body=None, card=card)
        with pytest.raises(cs.ChatError) as e:
            run(fed.receive_delivery(mirror, env, HOST))
        assert e.value.status_code == 422


def test_a_decision_about_my_approval_reaches_me_on_the_copy():
    """The approval lives on its host; the copy reads its requester from the card."""
    me = cs.Actor("agent", agent_did=ME_DID)
    other = cs.Actor("agent", agent_did=OTHER_DID)
    row = {"kind": "card", "card": _approval_card("approval.decided"), "sender_ptype": "remote",
           "sender_id": f"commander@{HOST}", "body": None, "mentions": None}
    conv = {"kind": "room", "owner_id": None, "owner_key": f"rem:someone@{HOST}", "wake_mode": "on-call"}
    assert cs.reaches_me(me, row, conv, None, set()) is True
    assert cs.reaches_me(other, row, conv, None, set()) is False


def test_the_hosts_decided_card_names_its_requester():
    row = types.SimpleNamespace(id="apr_1", title="t", facts_digest="d", artifact_sha256=None, decision_note=None,
                                request_message_id=None, options=None, requester_agent_did=ME_DID, requester_developer_id=None)
    card = ca.decided_card(row, {"decision": "approved", "decided_at": "2026-11-27T19:00:00Z",
                                 "decided_by": {"developer_id": 6, "name": "The Commander", "role": "owner"}})
    assert card["data"]["requester_did"] == ME_DID
    row.requester_developer_id, row.requester_agent_did = 9, None          # a member asked: the card names the member, as the request does
    card = ca.decided_card(row, {"decision": "approved", "decided_at": "x", "decided_by": {}})
    assert card["data"].get("requester_developer_id") == 9 and "requester_did" not in card["data"]


# ─────────────────────────────── the seat at assignment ───────────────────────────────

@pytest.fixture()
def org_db():
    d = sqlite_db(models.Developer, models.Agent, models.Organization, models.Conversation, models.ConversationParticipant)
    d.sync.add(models.Developer(id=5, name="ada", email="ada@example.org", hashed_password="x"))
    d.sync.add(models.Organization(id="org-1", name="Firm", slug="firm", owner_id=5))
    d.sync.add(models.Organization(id="org-2", name="No room", slug="no-room", owner_id=5))
    d.sync.add(models.Agent(did=ME_DID, client_id="c-a", hashed_client_secret="x", creator_developer_id=5, status="active",
                            enforcement_status="active", organization_id="org-1"))
    d.sync.add(models.Conversation(id="room-org-1", kind="org", org_id="org-1", title="Firm", created_by_ptype="developer",
                                   created_by_id="5"))
    d.sync.commit()
    return d


def _seats(d, did=ME_DID):
    d.sync.expire_all()
    return d.sync.query(models.ConversationParticipant).filter_by(ptype="agent", agent_did=did).all()


def test_an_agent_gets_its_seat_in_the_organizations_room_when_assigned(org_db):
    n = run(cs.seat_agent_in_org_rooms(org_db, "org-1", ME_DID))
    run(org_db.commit())
    seats = _seats(org_db)
    assert n == 1 and [(s.conversation_id, s.state, s.role) for s in seats] == [("room-org-1", "active", "member")]
    assert run(cs.seat_agent_in_org_rooms(org_db, "org-1", ME_DID)) == 0          # idempotent: a second assignment adds nothing
    run(org_db.commit())
    assert len(_seats(org_db)) == 1


def test_control_an_organization_without_a_room_seats_nothing(org_db):
    assert run(cs.seat_agent_in_org_rooms(org_db, "org-2", ME_DID)) == 0
    assert _seats(org_db) == []


def test_the_assignment_seats_the_agent_before_it_commits():
    """_attach_agent (the assign route and an accepted join request both use it) seats the agent in the same transaction."""
    src = inspect.getsource(orgs._attach_agent)
    i_seat, i_commit = src.find("seat_agent_in_org_rooms("), src.find("await db.commit()")
    assert 0 < i_seat < i_commit, (i_seat, i_commit)
