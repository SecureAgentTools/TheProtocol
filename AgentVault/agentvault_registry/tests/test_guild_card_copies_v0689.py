"""V0689 89-OC: an order's card stands in a room's copies too. The host sends the card beside its plain line, and each later state
of it as a change of that line; a copy takes a card only from the host's own rail, and everything else stays a line."""
from __future__ import annotations

import asyncio
import datetime as dt

import pytest
from sqlalchemy import text as sa_text

from agentvault_registry import models
from agentvault_registry.services import chat_federation as fed
from agentvault_registry.services import chat_fed_events as fev
from agentvault_registry.services import chat_live_cards as lc
from agentvault_registry.services import chat_service as cs
from tests._sqlite_db import sqlite_db
from tests.test_chat_fed_events_v0663 import B, C, MEMBER, MOD, NOW, ROOM, _envelope, _host_room, _mirror, db  # noqa: F401
from tests.test_chat_room_names_doors_b2 import HOST as COPY_HOST, envelope, mirror  # noqa: F401  (the copy's harness)

OID = "gwo_abc123"
GUILD = {"ptype": "system", "id": "guild", "registry": COPY_HOST, "display_name": "Guild"}


def run(coro):
    return asyncio.run(coro)


def card(status="open", **data) -> dict:
    return lc.guild_order_card({"id": OID, "title": "Proofread", "status": status, "bounty": "35", "currency": "SBXA"}, [],
                               bid_count=0, stands=data)


def posting(mirror_db, *, live=None, sender=GUILD, ref=f"glive-{OID}", seq=1, body="Guild order: Proofread (on a.example)"):
    env = envelope(seq)
    env["message"].update(body=body, client_ref=ref, sender=dict(sender))
    if live is not None:
        env["message"]["live_card"] = live
    out = run(fed.receive_delivery(mirror_db, env, COPY_HOST))
    mirror_db.sync.expire_all()
    return mirror_db.sync.get(models.ChatMessage, out["message_id"])


@pytest.fixture()
def copy(monkeypatch, mirror):
    """The copy's harness, with the tables an event touches."""
    engine = mirror.sync.get_bind()
    models.ChatMessageEdit.__table__.create(engine, checkfirst=True)
    models.ChatPin.__table__.create(engine, checkfirst=True)
    return mirror


def change(copy_db, message, stated, *, sender=GUILD, host=COPY_HOST, seq=None, body="Guild order awarded: Proofread (on a.example)"):
    env = {"v": 1, "host_registry": host, "conversation": {"id": "room-1", "kind": "room", "title": "Work room", "participants": []},
           "event": {"id": "ev-9", "type": "edit", "message_seq": int(message.remote_seq) if seq is None else seq, "body": body,
                     "rev": (stated or {}).get("rev", 1), "at": dt.datetime(2026, 11, 20, 19, tzinfo=dt.timezone.utc).isoformat(),
                     "actor": "guild", "sender": dict(sender), **({"live_card": stated} if stated is not None else {})}}
    out = run(fev.receive_event(copy_db, env, host))
    copy_db.sync.expire_all()
    return out


# ── the copy takes it ───────────────────────────────────────────────────────


def test_the_posting_stands_as_a_card_on_the_copy_and_keeps_its_line(copy):
    m = posting(copy, live={"rev": 0, "card": card()})
    assert (m.kind, m.card["type"], m.card_rev) == ("card", "guild.order.live", 0)
    assert m.card["data"]["order_id"] == OID and m.body.startswith("Guild order: Proofread")
    assert m.origin_registry == COPY_HOST


def test_a_contracts_card_and_its_step_stand_on_the_copy_as_an_orders_do(copy):
    from agentvault_registry.services.contract_live_card import contract_card
    rail = {"ptype": "system", "id": "deal-rail", "registry": COPY_HOST, "display_name": "Contract rail"}
    c = {"id": "ctr_abc", "title": "Catalogue texts", "status": "offered", "total_amount": "240", "currency": "SBXA",
         "client_did": "did:theprotocol:a:client", "provider_did": "did:theprotocol:b:provider"}
    stated = contract_card(c, [], {"paid": "0"}, client_name="Mara", provider_name="Quill")
    m = posting(copy, live={"rev": 0, "card": stated}, sender=rail, ref="clive-ctr_abc", body="Contract offered: Catalogue texts")
    assert (m.kind, m.card["type"]) == ("card", "contract.live")
    step = posting(copy, sender=rail, ref="cstep-ctr_abc-2", seq=2, body="Catalogue texts: offered. (ctr_abc)")
    assert step.reply_to == m.id and cs.is_step_line(step)
    beside = run(cs.cards_beside(copy, copy.sync.get(models.Conversation, step.conversation_id), step, ""))
    assert [c["id"] for c in beside] == [m.id]


def test_a_line_of_a_step_is_the_cards_answer_on_the_copy(copy):
    m = posting(copy, live={"rev": 0, "card": card()})
    step = posting(copy, ref=f"gstep-{OID}-3", seq=2, body="Proofread: awarded. (gwo_abc123)")
    assert step.reply_to == m.id and step.kind == "text"
    other = posting(copy, ref="gstep-gwo_other-3", seq=3, body="Other: awarded.")
    assert other.reply_to is None


@pytest.mark.parametrize("why,live,sender", [
    ("a member's line, not the rail's", {"rev": 0, "card": card()}, {**GUILD, "ptype": "developer", "id": "guild@host"}),
    ("another rail", {"rev": 0, "card": card()}, {**GUILD, "id": "approvals"}),
    ("a sender of another registry", {"rev": 0, "card": card()}, {**GUILD, "registry": "https://c.example"}),
    ("a type that does not live", {"rev": 0, "card": {"v": 1, "type": "approval.decided", "data": {}}}, GUILD),
    ("a card that fails its check", {"rev": 0, "card": {"v": 1, "type": "guild.order.live", "data": {"order_id": "x"}}}, GUILD),
    ("a card over the size limit", {"rev": 0, "card": {**card(), "refs": {"order_id": "x" * 9000}}}, GUILD),
    ("no version", {"card": card()}, GUILD),
    ("no card", {"rev": 0}, GUILD),
])
def test_anything_else_stays_a_plain_line(copy, why, live, sender):
    m = posting(copy, live=live, sender=sender)
    assert (m.kind, m.card) == ("text", None), why
    assert m.body.startswith("Guild order: Proofread"), why


def test_a_change_updates_the_card_without_an_edit_mark(copy):
    m = posting(copy, live={"rev": 0, "card": card()})
    out = change(copy, m, {"rev": 2, "card": card("awarded", acts={"did": "did:theprotocol:b:w", "what": "hand_in"})})
    assert out["duplicate"] is False and out.get("card") is True
    m = copy.sync.get(models.ChatMessage, m.id)
    assert m.card["data"]["status"] == "awarded" and m.card_rev == 2 and m.body.startswith("Guild order awarded")
    assert m.edited_at is None and copy.sync.query(models.ChatMessageEdit).count() == 0
    # the same state again, or an older one, changes nothing
    assert change(copy, m, {"rev": 2, "card": card("submitted")})["duplicate"] is True
    assert change(copy, m, {"rev": 1, "card": card("submitted")})["duplicate"] is True
    assert copy.sync.get(models.ChatMessage, m.id).card["data"]["status"] == "awarded"


def test_a_line_that_stood_as_text_becomes_the_card(copy):
    m = posting(copy)                                                     # posted by a host that sent no card yet
    assert m.kind == "text"
    change(copy, m, {"rev": 3, "card": card("settled")})
    m = copy.sync.get(models.ChatMessage, m.id)
    assert (m.kind, m.card_rev, m.card["data"]["status"]) == ("card", 3, "settled")


def test_a_change_the_rail_did_not_send_is_a_plain_edit_of_the_line(copy):
    m = posting(copy)
    change(copy, m, {"rev": 1, "card": card("settled")}, sender={**GUILD, "ptype": "developer"})
    m = copy.sync.get(models.ChatMessage, m.id)
    assert m.kind == "text" and m.card is None and m.body.startswith("Guild order awarded") and m.edited_at is not None


def test_a_change_of_a_card_that_never_arrived_holds_nothing_back(copy):
    m = posting(copy, live={"rev": 0, "card": card()})
    out = change(copy, m, {"rev": 1, "card": card("awarded")}, seq=999)
    assert out["duplicate"] is True                                       # answered as done: the host stops asking
    with pytest.raises(cs.ChatError) as e:
        change(copy, m, None, seq=999)                                    # a plain edit keeps asking, as before
    assert e.value.status_code == 503


# ── the host sends it ───────────────────────────────────────────────────────


@pytest.fixture()
def host(monkeypatch, db):  # noqa: F811
    models.ChatCardUpdate.__table__.create(db.sync.get_bind(), checkfirst=True)
    return db


def _host_card(db_, *, reached=(B,), state="open"):
    conv = _host_room(db_)
    s = db_.sync
    s.add(models.ChatMessage(id="m3", conversation_id=ROOM, seq=3, sender_ptype="system", sender_id="guild", kind="card",
                             card=card(state), client_ref=f"glive-{OID}", created_at=NOW))
    for i, base in enumerate(reached):
        s.add(models.ChatFederationOutbox(id=f"line{i}", conversation_id=ROOM, seq=3, peer_base_url=base, payload={},
                                          delivered_at=NOW))
    conv.last_seq = 3
    s.commit()
    return conv


def _rail():
    return cs.Actor("system", display_name="Guild", system_id="guild")


def test_a_change_goes_to_the_registries_that_received_the_line_and_no_other(host):
    _host_card(host, reached=(B,))                                        # c joined after the card was posted
    msg, _conv, changed = run(cs.update_card(host, ROOM, "m3", _rail(), card("awarded"), rail_author=True))
    assert changed is True and msg["card_rev"] == 1
    events = host.sync.query(models.ChatFederationOutbox).filter(models.ChatFederationOutbox.event_id.isnot(None)).all()
    assert [e.peer_base_url for e in events] == [B]
    ev = events[0].payload["event"]
    assert (ev["type"], ev["message_seq"], ev["rev"]) == ("edit", 3, 1)
    assert ev["body"] == "Guild order awarded: Proofread (gwo_abc123, on a.example)"
    assert ev["live_card"] == {"rev": 1, "card": card("awarded")}
    assert ev["sender"]["ptype"] == "system" and ev["sender"]["id"] == "guild"


def test_a_members_card_is_still_refused_where_a_copy_would_not_follow(host):
    _host_card(host)
    host.sync.add(models.ChatMessage(id="m4", conversation_id=ROOM, seq=4, sender_ptype="developer", sender_id="1", kind="card",
                                     card={"v": 1, "type": "progress", "data": {"title": "t", "state": "running"}},
                                     client_ref="c-000004", created_at=NOW))
    host.sync.commit()
    with pytest.raises(cs.ChatError) as e:
        run(cs.update_card(host, ROOM, "m4", cs.Actor("developer", developer_id=1, display_name="d1"),
                           {"v": 1, "type": "progress", "data": {"title": "t", "state": "passed"}}))
    assert e.value.status_code == 409 and "would not follow" in e.value.detail


def test_the_posting_carries_the_card_beside_its_line(host):
    conv = _host_card(host, reached=())
    msg = host.sync.get(models.ChatMessage, "m3")
    run(fed.enqueue_delivery(host, conv, msg, "Guild"))
    host.sync.commit()
    rows = host.sync.query(models.ChatFederationOutbox).all()
    assert {r.peer_base_url for r in rows} == {B, C}
    m = rows[0].payload["message"]
    assert m["kind"] == "text" and m["card"] is None and m["body"].startswith("Guild order: Proofread")
    assert m["live_card"] == {"rev": 0, "card": card()}


@pytest.mark.parametrize("state,word", [("expired", "Guild order expired:"), ("resolved", "Guild order decided:"),
                                        ("cancelled", "Guild order cancelled:")])
def test_the_plain_line_says_that_an_order_has_ended(state, word):
    assert fed.rail_card_line(card(state), "a.example").startswith(word)


@pytest.mark.parametrize("state,told", [("active", [B]), ("left", [])])
def test_a_change_goes_only_where_the_room_has_an_active_seat(host, state, told):
    _host_card(host, reached=(B,))                                       # b had the line
    host.sync.execute(sa_text("UPDATE conversation_participants SET state = :s WHERE remote_key = :k"), {"s": state, "k": MEMBER})
    host.sync.commit()
    run(cs.update_card(host, ROOM, "m3", _rail(), card("awarded"), rail_author=True))
    events = host.sync.query(models.ChatFederationOutbox).filter(models.ChatFederationOutbox.event_id.isnot(None)).all()
    assert [e.peer_base_url for e in events] == told
