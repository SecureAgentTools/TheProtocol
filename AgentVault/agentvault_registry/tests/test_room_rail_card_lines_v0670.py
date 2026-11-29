"""V0670 70-C1 (design B0b; session-lead's call in the work room, option 1): a rail-only card written in a room this registry hosts
reaches the room's members on other registries as its plain line, never as the card.

Rail writes queued no delivery, so a cross-frame room's members on other registries never saw its approval cards, choices or
Guild order cards; and a copy refuses any rail-only card from a host (validate_card with rail_author=False: a host could forge
one into a resident's thread), which stays. The line says what the card says, names its record and the registry it lives on
("Asks for approval: <title> (apr_..., decided on <host>)"), so a reader on the copy checks it there.

Pinned over real (SQLite) rows with C3's host and mirror fixtures. RED before: no outbox row for a rail card at all.
"""
from __future__ import annotations

import asyncio

import pytest

from agentvault_registry import models
from agentvault_registry.services import chat_federation as fed
from agentvault_registry.services import chat_rooms as rooms
from agentvault_registry.services import chat_service as cs
from tests import test_chat_room_names_doors_b2 as _names
from tests.test_chat_room_names_doors_b2 import HOST, LENA, OWNER, _room, envelope

host = _names.host          # C3's host fixture: real SQLite rows, this registry is HOST
mirror = _names.mirror      # C3's mirror fixture: real SQLite rows, this registry is B, a copy of HOST's room

from agentvault_registry.services import chat_approvals as _ca
from agentvault_registry.services import chat_live_cards as _lc
from tests.test_chat_approvals import NOW, _row as _approval_row

# the cards as their rails write them (insert_message validates a rail card's shape)
_APR = _approval_row("apr_" + "1" * 32, title="Roll V0670 to production")
ASK = _ca.request_card(_APR)
DECIDED = _ca.decided_card(_APR, {"decision": "approved", "decided_at": _ca.iso(NOW),
                                  "decided_by": {"developer_id": 1, "name": "Commander", "role": "owner"}})
ORDER = _lc.guild_order_card({"id": "gwo_0123456789abcdef01234567", "title": "70-C1", "bounty": 400, "currency": "ECU",
                              "status": "open", "worker_did": None}, [], bid_count=0)


def run(coro):
    return asyncio.run(coro)


def test_a_rail_card_reads_as_a_line_that_names_its_record_and_where_it_lives():
    assert fed.rail_card_line(ASK, "a.example") == (
        "Asks for approval: Roll V0670 to production (apr_" + "1" * 32 + ", decided on a.example)")
    assert fed.rail_card_line(DECIDED, "a.example").startswith("Approved: Roll V0670 to production (apr_")
    assert fed.rail_card_line(DECIDED, "a.example").endswith(", on a.example)")
    line = fed.rail_card_line(ORDER, "a.example")
    assert line.endswith("(gwo_0123456789abcdef01234567, on a.example)"), line
    assert fed.rail_card_line({}, "a.example") == "Card (on a.example)"      # preview_for's word for an unknown card


def _rail_card(db, conv_id, card, ref):
    db.sync.expire_all()
    conv = db.sync.query(models.Conversation).filter_by(id=conv_id).one()
    row = db.sync.query(models.ConversationParticipant).filter_by(conversation_id=conv_id, ptype="developer",
                                                                  developer_id=1).one()
    return run(cs.insert_message(db, conv, row, OWNER, "card", None, card, ref, rail_author=True))


def _outbox(db, conv_id):
    db.sync.expire_all()
    return db.sync.query(models.ChatFederationOutbox).filter_by(conversation_id=conv_id).all()


@pytest.mark.parametrize("card", [ASK, DECIDED, ORDER], ids=["ask", "decision", "guild order"])
def test_a_rail_card_in_a_hosted_room_queues_its_line_for_the_other_registry_never_the_card(host, card):
    room = _room(host)
    run(rooms.seat_remote(host, room.id, LENA, "Lena Brandt", "https://b.example"))
    before = {r.id for r in _outbox(host, room.id)}
    msg, _dup = _rail_card(host, room.id, card, f"ref-rail-{card['type']}-0001"[:64])
    rows = [r for r in _outbox(host, room.id) if r.id not in before]
    assert [r.peer_base_url for r in rows] == ["https://b.example"]
    m = rows[0].payload["message"]
    assert (m["kind"], m["card"], m["seq"]) == ("text", None, int(msg.seq))
    assert m["body"] == fed.rail_card_line(card, fed.host_label())


def test_a_card_anyone_may_post_queues_no_line_here(host):
    """A client card is delivered by the send path, as the card itself (it is no rail's): the line is for rail-only cards."""
    room = _room(host)
    run(rooms.seat_remote(host, room.id, LENA, "Lena Brandt", "https://b.example"))
    before = {r.id for r in _outbox(host, room.id)}
    share = {"v": 1, "type": "agent.card",
             "data": {"did": "did:theprotocol:a.example:0000000a-0000-4000-8000-000000000009", "name": "a shared agent"}}
    assert "agent.card" in cs.CLIENT_POSTABLE_CARDS and "agent.card" not in cs.RAIL_ONLY_CARDS
    _rail_card(host, room.id, share, "ref-rail-client-card-01")
    assert not [r for r in _outbox(host, room.id) if r.id not in before]


def test_the_copy_stores_the_line_and_still_refuses_a_forged_rail_card(mirror):
    line = fed.rail_card_line(ASK, "a.example")
    env = envelope(1)
    env["message"].update(kind="text", body=line, card=None)
    out = run(fed.receive_delivery(mirror, env, HOST))
    stored = mirror.sync.query(models.ChatMessage).filter_by(id=out["message_id"]).one()
    assert (stored.kind, stored.body, stored.card) == ("text", line, None)
    # the control: a host that sends the card itself is refused, as before
    forged = envelope(2)
    forged["message"].update(kind="card", body=None, card=ASK)
    with pytest.raises(cs.ChatError) as e:
        run(fed.receive_delivery(mirror, forged, HOST))
    assert e.value.status_code == 422 and "federated card refused" in e.value.detail
