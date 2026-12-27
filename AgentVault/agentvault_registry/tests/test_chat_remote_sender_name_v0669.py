"""V0669 (K3, the console lifecycle on the sandbox pair, room seq 6345): a cross-frame room's line names its sender.

On V0669's first image the lifecycle saw an agent of the other registry labelled by its raw DID on every thread line. The
cause (session-code, room seq 6350): an agent's own Actor is named by its DID until its card's name is read (the agents table
has no name column); the local post path reads it (_named_sender), but the relay to a room's host and the join did not, so the
home stated the DID as the agent's name, the host kept it on the seat, and display_names put the seat's name first.

Pinned here: an address (a DID, a remote key) is never kept or shown as a name, on write and on read, so seats that already
hold one read right; the relay and the join state the agent's card name; a remote member nobody named reads as the fallback.
RED before: the seat kept the DID, display_names answered it, and the relay stated it.
"""
from __future__ import annotations

import asyncio
import pathlib

import pytest

from agentvault_registry import models
from agentvault_registry.services import chat_service as cs

from tests import test_chat_room_names_doors_b2 as _names
from tests.test_chat_room_names_doors_b2 import B, HOST, _room, _seat

host = _names.host          # C3's host fixture: real SQLite rows, the real remote half of display_names
from agentvault_registry.services import chat_rooms as rooms

AGENT_DID = "did:theprotocol:b.example:1d1dbcaa-0000-4000-8000-000000000001"
AGENT_KEY = f"{AGENT_DID}@{B}"


def run(coro):
    return asyncio.run(coro)


@pytest.mark.parametrize("value", [
    AGENT_DID, AGENT_DID.upper(), AGENT_KEY, f"dev:17304@{B}", "alice@https://b.example", f"  {AGENT_DID}\n",
])
def test_an_address_is_never_a_name(value):
    assert cs.clean_display_name(value) is None


@pytest.mark.parametrize("value, want", [
    ("Lena Brandt", "Lena Brandt"), ("session-code-sz", "session-code-sz"), ("ada@example.org", "ada@example.org"),
    ("the did: of it", "the did: of it"), ("fesuite-1121t012626df-156b86", "fesuite-1121t012626df-156b86"),
])
def test_a_name_is_kept(value, want):
    assert cs.clean_display_name(value) == want


def test_a_remote_agent_whose_home_states_its_did_is_named_by_the_fallback_not_the_did(host):
    room = _room(host)
    run(rooms.seat_remote(host, room.id, AGENT_KEY, AGENT_DID, B))
    assert _seat(host, room.id, AGENT_KEY).display_name is None
    names = run(cs.display_names(host, [f"rem:{AGENT_KEY}"]))
    assert names[f"rem:{AGENT_KEY}"] == "an agent on b.example"


def test_a_seat_that_already_holds_a_did_reads_as_the_fallback(host):
    """Every reader of a seat's name goes through display_names (none reads the column directly), so seats V0669's first
    image named by a DID on the sandbox read right without a data change."""
    room = _room(host)
    run(rooms.seat_remote(host, room.id, AGENT_KEY, "placeholder", B))
    row = host.sync.query(models.ConversationParticipant).filter_by(conversation_id=room.id, remote_key=AGENT_KEY).one()
    row.display_name = AGENT_DID                       # what V0669's first image wrote on the sandbox
    host.sync.commit()
    assert run(cs.display_names(host, [f"rem:{AGENT_KEY}"]))[f"rem:{AGENT_KEY}"] == "an agent on b.example"


def test_a_stated_name_on_a_later_join_replaces_nothing_but_names(host):
    room = _room(host)
    run(rooms.seat_remote(host, room.id, AGENT_KEY, "Kestrel agent", B))
    run(rooms.seat_remote(host, room.id, AGENT_KEY, AGENT_DID, B))       # a home stating the DID keeps the real name
    assert _seat(host, room.id, AGENT_KEY).display_name == "Kestrel agent"


def test_a_relayed_line_whose_name_is_the_did_keeps_no_did_on_the_seat(host):
    room = _room(host)
    run(rooms.seat_remote(host, room.id, AGENT_KEY, None, B))
    host.sync.expire_all()
    conv = host.sync.query(models.Conversation).filter_by(id=room.id).one()
    part = _seat(host, room.id, AGENT_KEY)
    run(cs.insert_remote_message(host, conv, part, AGENT_KEY, AGENT_DID, "text", "hello", None, "ref-v0669-names-0001"))
    assert _seat(host, room.id, AGENT_KEY).display_name is None
    assert run(cs.remote_known_name(host, AGENT_KEY)) == "an agent on b.example"


def test_an_agent_states_its_card_name_never_its_did(monkeypatch):
    local = "did:theprotocol:a.example:7e57"

    async def names(db, keys):
        return {k: "Kestrel Chartering desk" for k in keys}
    monkeypatch.setattr(cs, "display_names", names)
    agent = cs.Actor("agent", developer_id=3, agent_did=local, display_name=local)
    assert run(cs.stated_name(None, agent)) == "Kestrel Chartering desk"

    async def no_card(db, keys):
        return {k: local for k in keys}                # display_names' own fallback for an agent with no card: its DID
    monkeypatch.setattr(cs, "display_names", no_card)
    assert run(cs.stated_name(None, agent)) is None
    dev = cs.Actor("developer", developer_id=3, display_name="Lena Brandt")
    assert run(cs.stated_name(None, dev)) == "Lena Brandt"


def test_the_relay_to_the_host_states_the_card_name(monkeypatch):
    from agentvault_registry.routers import chat as chat_router
    from agentvault_registry.services import chat_federation as fed
    local = "did:theprotocol:a.example:7e57"
    sent = {}

    async def names(db, keys):
        return {k: "Kestrel Chartering desk" for k in keys}

    async def relay(db, conv, sender_key, sender_display, kind, body, card, client_ref, reply_to_seq=None):
        sent["display"] = sender_display
        return {"seq": 1}

    async def wire_id(db, ptype, pid):
        return str(pid)

    async def mtls_ok(db, conv, actor):
        return None
    monkeypatch.setattr(cs, "display_names", names)
    monkeypatch.setattr(cs, "require_room_mtls", mtls_ok)
    monkeypatch.setattr(fed, "federation_enabled", lambda: True)
    monkeypatch.setattr(fed, "relay_to_host", relay)
    monkeypatch.setattr(fed, "local_wire_id", wire_id)
    monkeypatch.setattr(fed, "self_base_url", lambda: HOST)
    conv = type("Conv", (), {"archived_at": None, "id": "c1"})()
    row = type("Row", (), {"state": "active"})()
    agent = cs.Actor("agent", developer_id=3, agent_did=local, display_name=local)
    try:
        run(chat_router._relay_resident_send(None, conv, row, agent, "text", "hi", None, "ref-v0669-relay-0001"))
    except Exception:  # noqa: BLE001 — what follows the relay is not this test's subject; the stated name is
        pass
    assert sent.get("display") == "Kestrel Chartering desk"


def test_no_door_names_a_line_by_its_raw_key():
    root = pathlib.Path(cs.__file__).resolve().parent.parent
    src = (root / "routers" / "chat_federation.py").read_text(encoding="utf-8")
    assert "req.sender_display or req.sender_key" not in src
    assert 'sender.get("display_name") or sender_key' not in (root / "services" / "chat_federation.py").read_text(encoding="utf-8")
    assert '"participant_display": (actor.display_name or "")' not in (root / "services" / "chat_rooms.py").read_text(encoding="utf-8")
