"""77-L5 (DESIGN_2026-11-25_CHAT_LINK.md, part L5; decision 3 as decided): roles in a room.

A role label is one more kind of name in a room's mention roster, set by the room's owner (signed in, on the host). A line
that @-names a role mentions its holders at posting, as ordinary mentions that keep the role as their token, so the wake
modes, the sync's for=me, the inbox and the copies of the room read them unchanged. Several holders: every holder in
listen, else the first holder on call (in the owner's order); a holder in off is never named, the sender never. A person's
DID, handle or card name always beats a role of the same word.

Cases marked BASE fail on the V0677 cut (cd7bac01b), where no role exists; test_control_* cases pass on both trees.
"""
from __future__ import annotations

import types
import uuid

import pytest

from agentvault_registry import models
from agentvault_registry.services import chat_service as cs
from tests._sqlite_db import sqlite_db

REL = "did:theprotocol:eu.test:release-agent"
REL2 = "did:theprotocol:eu.test:release-sz-agent"
CODE = "did:theprotocol:eu.test:code-agent"
LEAD = "did:theprotocol:eu.test:lead-agent"


def _agent(did, *names, mode=None, ptype="agent"):
    return {"key": cs.principal_key("agent", did), "ptype": ptype, "developer_id": None, "agent_did": did,
            "aliases": [("did", did)] + [("name", n) for n in names], "wake_mode": mode}


def _role(label, *holders):
    return {"key": f"role:{label}", "ptype": "role", "role": label, "aliases": [("role", label)], "holders": list(holders)}


def _keys(found):
    return [m["key"] for m in found]


# ─────────────────────────────── the holder rule (decision 3) ───────────────────────────────

def test_every_holder_in_listen_is_chosen_in_the_owners_order():
    # BASE: no rule
    from agentvault_registry.services.chat_room_roles import chosen_holders
    hs = [_agent(REL, mode="on-call"), _agent(REL2, mode="listen"), _agent(CODE, mode=None), _agent(LEAD, mode="off")]
    assert _keys(chosen_holders(hs)) == [cs.principal_key("agent", REL2), cs.principal_key("agent", CODE)]   # no mode = listen


def test_with_nobody_in_listen_the_first_holder_on_call_is_chosen_and_off_never():
    # BASE: no rule
    from agentvault_registry.services.chat_room_roles import chosen_holders
    hs = [_agent(LEAD, mode="off"), _agent(REL, mode="on-call"), _agent(REL2, mode="on-call")]
    assert _keys(chosen_holders(hs)) == [cs.principal_key("agent", REL)]
    assert chosen_holders([_agent(LEAD, mode="off")]) == []
    assert chosen_holders([]) == []


def test_a_remote_holder_whose_mode_the_host_does_not_know_counts_as_on_call():
    # BASE: no rule
    from agentvault_registry.services.chat_room_roles import chosen_holders
    remote = _agent(REL2, mode=None, ptype="remote")
    local_on_call = _agent(REL, mode="on-call")
    assert _keys(chosen_holders([remote, local_on_call])) == [remote["key"]]       # the first on call: the remote one
    assert _keys(chosen_holders([remote, _agent(CODE, mode="listen")])) == [cs.principal_key("agent", CODE)]
    assert _keys(chosen_holders([_agent(REL2, mode="listen", ptype="remote")])) == [remote["key"]]   # a mode the host was told


# ─────────────────────────────── a role in a line ───────────────────────────────

def test_a_role_resolves_to_its_chosen_holders_each_keeping_the_role_as_its_token():
    # BASE: a role is no name
    from agentvault_registry.services.chat_mentions import resolve_mentions
    rel, rel2 = _agent(REL, "Scribe", mode="on-call"), _agent(REL2, "Scribe SZ", mode="on-call")
    roster = [rel, rel2, _agent(LEAD, "Lead"), _role("release", rel, rel2)]
    found = resolve_mentions("@release the card is up", roster, cs.principal_key("agent", LEAD))
    assert found == [{"key": rel["key"], "ptype": "agent", "developer_id": None, "agent_did": REL, "token": "release",
                      "role": "release"}]


def test_the_sender_holding_the_role_is_left_out_before_the_rule_so_the_next_on_call_is_named():
    # BASE: a role is no name
    from agentvault_registry.services.chat_mentions import resolve_mentions
    rel, rel2 = _agent(REL, mode="on-call"), _agent(REL2, mode="on-call")
    found = resolve_mentions("@release over to you", [rel, rel2, _role("release", rel, rel2)], rel["key"])
    assert _keys(found) == [rel2["key"]]


def test_a_member_named_twice_once_by_role_once_by_name_is_mentioned_once():
    # BASE: a role is no name
    from agentvault_registry.services.chat_mentions import resolve_mentions
    rel = _agent(REL, "Scribe", mode="listen")
    found = resolve_mentions("@Scribe and @release", [rel, _role("release", rel)], None)
    assert _keys(found) == [rel["key"]] and found[0]["token"] == "Scribe" and "role" not in found[0]


def test_a_persons_name_beats_a_role_of_the_same_word_even_an_ambiguous_one():
    # BASE: a role is no name
    from agentvault_registry.services.chat_mentions import resolve_mentions
    rel, a, b = _agent(REL, mode="listen"), _agent(CODE, "release"), _agent(LEAD, "release")
    assert resolve_mentions("@release", [rel, a, b, _role("release", rel)], None) == []          # two cards share it
    assert _keys(resolve_mentions("@release", [rel, a, _role("release", rel)], None)) == [a["key"]]


def test_control_without_roles_a_line_resolves_as_before():
    from agentvault_registry.services.chat_mentions import resolve_mentions
    rel = _agent(REL, "Release")
    assert _keys(resolve_mentions("@Release hi @all", [rel], None)) == [rel["key"]]


# ─────────────────────────────── set by the owner, read by members (real rows) ───────────────────────────────

def _db(kind="org", host=None):
    db = sqlite_db(models.Developer, models.Agent, models.AgentCard, models.Organization, models.OrganizationMember,
                   models.Conversation, models.ConversationParticipant, models.ChatRoomRole)
    s = db.sync
    for i, handle in ((4, "owner"), (5, "member")):
        s.add(models.Developer(id=i, name=f"Dev {i}", email=f"d{i}@example.invalid", hashed_password="x", handle=handle))
    s.add(models.Organization(id="o1", name="Sessions", slug="sessions", owner_id=4))
    for i, role in ((4, "owner"), (5, "member")):                 # the LIVE membership an org room reads
        s.add(models.OrganizationMember(id=f"m{i}", organization_id="o1", developer_id=i, role=role, is_active=True))
    for did, name in ((REL, "Releaser"), (REL2, "Releaser SZ"), (CODE, "Coder")):
        s.add(models.AgentCard(id=uuid.uuid4(), developer_id=4, card_data={}, name=name, agent_did=did))
    s.add(models.Conversation(id="c1", kind=kind, org_id="o1" if kind == "org" else None, created_by_ptype="developer",
                              created_by_id="4", host_registry=host))
    rows = [("developer", 4, None, "active", None, "owner"), ("developer", 5, None, "active", None, "member"),
            ("agent", None, REL, "active", "on-call", "member"), ("agent", None, REL2, "active", "on-call", "member"),
            ("agent", None, CODE, "left", None, "member")]
    for n, (ptype, dev, did, state, mode, role) in enumerate(rows):
        s.add(models.ConversationParticipant(id=f"p{n}", conversation_id="c1", ptype=ptype, developer_id=dev, agent_did=did,
                                             state=state, wake_mode=mode, role=role))
    s.commit()
    return db


def _dev_actor(dev_id, sent_with="session"):
    return cs.Actor(ptype="developer", developer_id=dev_id, agent_did=None, display_name=f"Dev {dev_id}", sent_with=sent_with)


async def test_the_owner_signed_in_sets_a_role_and_a_line_then_names_its_holder(monkeypatch):
    # BASE: no table, no service
    from agentvault_registry.services import chat_room_roles as rr

    async def _names(_db, keys):                 # display_names reads with Postgres's ANY, which SQLite lacks
        return {k: k.upper() for k in keys}
    monkeypatch.setattr(cs, "display_names", _names)
    from agentvault_registry.services.chat_mentions import mentions_for
    db = _db()
    rel, rel2 = cs.principal_key("agent", REL), cs.principal_key("agent", REL2)
    out = await rr.set_role(db, "c1", _dev_actor(4), "@Release", [rel, rel2, rel])
    assert out["role"] == "release" and out["holders"] == [rel, rel2] and out["changed"] is True
    sender = types.SimpleNamespace(key="dev:5")
    found = await mentions_for(db, "c1", sender, "text", "@release please", rail_author=False)
    assert _keys(found) == [rel] and found[0]["role"] == "release"           # both on call: the first
    again = await rr.set_role(db, "c1", _dev_actor(4), "release", [rel, rel2])
    assert again["changed"] is False
    read = await rr.read_roles(db, "c1", _dev_actor(5, sent_with="key"))       # any member reads, a key too
    assert [r["role"] for r in read["roles"]] == ["release"]
    assert [h["key"] for h in read["roles"][0]["holders"]] == [rel, rel2] and read["roles"][0]["reaches"] == [rel]


@pytest.mark.parametrize("actor,why", [(_dev_actor(5), "owner"), (_dev_actor(4, sent_with="key"), "signed-in"),
                                       (cs.Actor(ptype="agent", developer_id=None, agent_did=REL, display_name="R"), "owner")])
async def test_nobody_but_the_owner_signed_in_sets_a_role(actor, why):
    # BASE: no service
    from agentvault_registry.services import chat_room_roles as rr
    with pytest.raises(cs.ChatError) as e:
        await rr.set_role(_db(), "c1", actor, "release", [cs.principal_key("agent", REL)])
    assert e.value.status_code == 403 and why in str(e.value.detail)


@pytest.mark.parametrize("label,holders,status", [
    ("all", "rel", 422), ("x" * 33, "rel", 422), ("9lives", "rel", 422), ("re lease", "rel", 422),
    ("owner", "rel", 409),                                     # a member developer's handle: a role never shadows a person
    ("releaser", "rel", 409),                                  # an active agent's card name
    ("coder", "rel", 201),                                     # the card name of a member who left is free
    ("release", "code", 404),                                  # a holder who left the room
    ("release", "dev:99", 404)])
async def test_a_bad_label_a_name_taken_or_a_holder_not_in_the_room_is_refused(label, holders, status):
    # BASE: no service
    from agentvault_registry.services import chat_room_roles as rr
    keys = {"rel": [cs.principal_key("agent", REL)], "code": [cs.principal_key("agent", CODE)], "dev:99": ["dev:99"]}[holders]
    try:
        await rr.set_role(_db(), "c1", _dev_actor(4), label, keys)
        got = 201
    except cs.ChatError as e:
        got = e.status_code
    assert got == status


async def test_a_copy_of_a_room_hosted_elsewhere_refuses_a_role_change_the_host_keeps_them():
    # BASE: no service
    from agentvault_registry.services import chat_room_roles as rr
    with pytest.raises(cs.ChatError) as e:
        await rr.set_role(_db(kind="room", host="https://asia.example"), "c1", _dev_actor(4), "release",
                          [cs.principal_key("agent", REL)])
    assert e.value.status_code == 409 and "host" in str(e.value.detail)


async def test_an_empty_list_removes_the_role_and_the_word_names_nobody_again():
    # BASE: no service
    from agentvault_registry.services import chat_room_roles as rr
    from agentvault_registry.services.chat_mentions import mentions_for
    db = _db()
    rel = cs.principal_key("agent", REL)
    await rr.set_role(db, "c1", _dev_actor(4), "release", [rel])
    out = await rr.set_role(db, "c1", _dev_actor(4), "release", [])
    assert out["holders"] == [] and out["previous"] == [rel] and out["changed"] is True
    assert await mentions_for(db, "c1", types.SimpleNamespace(key="dev:5"), "text", "@release", rail_author=False) is None


# ─────────────────────────────── the route and the MCP tool ───────────────────────────────

def test_the_routes_and_the_read_tool_exist_and_the_write_route_takes_no_key():
    # BASE: no routes, no tool
    from agentvault_registry.routers import chat
    paths = {(r.path, tuple(sorted(r.methods))) for r in chat.router.routes if hasattr(r, "methods")}
    assert ("/api/v1/chat/conversations/{conversation_id}/roles", ("GET",)) in paths
    assert ("/api/v1/chat/conversations/{conversation_id}/roles/{role}", ("PUT",)) in paths
    assert ("/api/v1/chat/conversations/{conversation_id}/roles/{role}", ("DELETE",)) in paths
    put = next(r for r in chat.router.routes if getattr(r, "path", "") == "/api/v1/chat/conversations/{conversation_id}/roles/{role}"
               and "PUT" in r.methods)
    deps = {getattr(d.call, "__name__", "") for d in put.dependant.dependencies}
    assert "get_current_actor_for_read" in deps and "get_current_actor_for_read_or_key" not in deps
    from agentvault_registry.mcp import server, audit
    assert "theprotocol_getChatRoomRoles" in server.TOOL_DISPATCH
    assert "theprotocol_getChatRoomRoles" in audit._TIER_2_TOOLS
    assert any(s["name"] == "theprotocol_getChatRoomRoles" for s in server.ALL_TOOL_SCHEMAS)


def test_the_table_is_migrated_once_and_modelled():
    # BASE: no table
    import pathlib
    assert {"conversation_id", "role", "member_key", "position"} <= set(models.ChatRoomRole.__table__.columns.keys())
    versions = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions"
    adds = [p.name for p in versions.glob("*.py") if 'create_table(\n        "chat_room_roles"' in p.read_text()]
    assert len(adds) == 1, adds
