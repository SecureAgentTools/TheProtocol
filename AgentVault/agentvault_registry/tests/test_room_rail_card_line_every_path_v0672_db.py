"""V0672 72-CF1 (order gwo_0eae593d6294b469e4508bd6): in a room this registry hosts, a rail-only card reaches every other registry's
copy as its plain line (70-C1's rail_card_line), whatever path writes it; an ordinary card still goes as itself. Widened on session-lead's call
(work room seq 563): every thread hosted here, a direct thread with someone on another registry too (a holding certificate posted there).

70-C1 queued the line from insert_message, AFTER the send path's own before-commit hook had queued the message: every
`_send_and_fan_out(..., rail_author=True)` caller (an approval request, a service call and its answer, a holding certificate)
queued the RAW card first, so the line found a row for its seq and stood aside. The copy refuses a rail-only card from a host
(validate_card with rail_author=False, which stays: a host could forge one into a resident's thread), so that row failed for
ever and held every later line of the room to that registry behind it: the work room's approval cards stalled Shenzhen's copy.
The rule now lives where every path queues (chat_federation.enqueue_delivery), so no caller has to remember it.

On a REAL Postgres, 70-C7's two registries side by side (host a.example, home b.example) with federation ENABLED: the approval
route's own function, the send path every rail caller shares, and the queue itself; then the outbox delivered to the home's
real route and the copy read back. RED before: the outbox carried the card, the home refused it (422) and nothing reached it.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import os
import uuid
from types import SimpleNamespace

import pytest

if not os.environ.get("ORGS_TEST_DB"):
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

from sqlalchemy import select, text  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import chat_federation as fed  # noqa: E402
from agentvault_registry.services import chat_service as cs  # noqa: E402
from tests import test_room_join_states_v0670_db as _c7  # noqa: E402
from tests.test_room_join_states_v0670_db import (  # noqa: E402
    ADA, ADA_KEY, HOME, HOST, LEAD_AGENT, MAX, MOD, WHO, _ask_from_home, _call, _drain, _lines, _say)
from tests.test_room_rail_card_lines_v0670 import ASK, DECIDED, ORDER  # noqa: E402

two = _c7.two       # 70-C7's fixture: two registries, real routes, one throwaway database


async def _ada_in(w):
    """Ada, on the other registry, asks to join; a moderator accepts; her copy reads active. Returns her copy's id."""
    copy_id = (await _ask_from_home(w))["conversation_id"]
    r = await _call(w, "host", MOD, "POST", f"/api/v1/chat/rooms/{w.room}/act", json={"action": "accept", "member": ADA_KEY})
    assert r.status_code == 200, r.text
    out = await _drain(w)
    assert (out["delivered"], out["failed"]) == (1, 0), out
    return copy_id


async def _queued(w):
    async with w.host() as db:
        rows = (await db.execute(select(models.ChatFederationOutbox).where(
            models.ChatFederationOutbox.conversation_id == w.room,
            models.ChatFederationOutbox.peer_base_url == HOME).order_by(models.ChatFederationOutbox.seq))).scalars().all()
    return [r.payload["message"] for r in rows]


async def _as_host(coro_fn):
    token = WHO.set(HOST)
    try:
        return await coro_fn()
    finally:
        WHO.reset(token)


async def test_an_approval_asked_in_the_room_reaches_the_other_registry_as_its_line(two, monkeypatch):
    """The work room's case: an agent asks for an approval through the real route; Ada's registry gets the line, stores it, and
    the room's next line follows it (nothing stalls behind a card the copy cannot take)."""
    from agentvault_registry.routers import chat as R
    monkeypatch.setenv("CHAT_APPROVALS_ENABLED", "true")
    copy_id = await _ada_in(two)
    org_id = str(uuid.uuid4())
    async with two.host() as db:          # the room's owner named the organization that owns it (70-C1, design B0b)
        db.add(models.Organization(id=org_id, name="TheProtocol Sessions", slug=f"sessions-{org_id[:8]}", owner_id=1))
        await db.flush()
        await db.execute(text("UPDATE conversations SET org_id = :o WHERE id = :c"), {"o": org_id, "c": two.room})
        await db.commit()
    before = len(await _queued(two))

    async def ask():
        async with two.host() as db:
            body = R.ApprovalRequestBody(client_ref="ref-cf1-approval-0001", title="Roll V0672 to production",
                                         expires_in_seconds=3600)
            return await R.request_approval(two.room, body, SimpleNamespace(did=LEAD_AGENT, name="session-lead"), db)
    out = await _as_host(ask)
    apr_id = out["approval"]["id"]
    async with two.host() as db:
        card_msg = (await db.execute(select(models.ChatMessage).where(
            models.ChatMessage.conversation_id == two.room, models.ChatMessage.kind == "card")
            .order_by(models.ChatMessage.seq.desc()))).scalars().first()
    assert card_msg.card["type"] == "approval.request" and card_msg.card["data"]["approval_id"] == apr_id
    rows = (await _queued(two))[before:]
    line = fed.rail_card_line(card_msg.card, "a.example")
    assert [(m["kind"], m["card"], m["body"], m["seq"]) for m in rows] == [("text", None, line, int(card_msg.seq))]
    assert apr_id in line and "decided on a.example" in line
    await _say(two, MAX, "the line after the approval")
    out = await _drain(two)
    assert (out["delivered"], out["failed"]) == (2, 0), out
    got = [(m.kind, m.body, m.card) for m in await _lines(two.home, copy_id)][-2:]
    assert got == [("text", line, None), ("text", "the line after the approval", None)]


@pytest.mark.parametrize("card", [ASK, DECIDED, ORDER], ids=["ask", "decision", "guild order"])
async def test_every_rail_send_in_the_room_goes_as_its_line(two, card):
    """The send path the approval, the service call and its answer, and the holding certificate share
    (`_send_and_fan_out(..., rail_author=True)`): each rail-only card goes as its line, delivered and stored."""
    from agentvault_registry.routers import chat as R
    copy_id = await _ada_in(two)
    before = len(await _queued(two))

    async def send():
        async with two.host() as db:
            conv = await cs._get_conversation(db, two.room)
            actor = cs.Actor("agent", agent_did=LEAD_AGENT, display_name="session-lead")
            row = await cs.resolve_membership(db, conv, actor, announce_ok=True)
            return await R._send_and_fan_out(db, conv, row, actor, "card", None, card, f"ref-cf1-{uuid.uuid4().hex[:20]}",
                                             rail_author=True)
    msg = await _as_host(send)
    rows = (await _queued(two))[before:]
    assert [(m["kind"], m["card"], m["body"], m["seq"]) for m in rows] == [
        ("text", None, fed.rail_card_line(card, "a.example"), int(msg["seq"]))]
    out = await _drain(two)
    assert (out["delivered"], out["failed"]) == (1, 0), out
    last = (await _lines(two.home, copy_id))[-1]
    assert (last.kind, last.body, last.card) == ("text", fed.rail_card_line(card, "a.example"), None)


async def test_an_ordinary_card_still_goes_as_itself_and_the_queue_carries_the_rule(two):
    """The control: a card anyone may post reaches the copy as the card. And the queue itself turns a rail-only card into its
    line, so the other paths that queue a hosted room's message (a relayed send, a household join) cannot send one raw."""
    from agentvault_registry.routers import chat as R
    copy_id = await _ada_in(two)
    share = {"v": 1, "type": "agent.card",
             "data": {"did": "did:theprotocol:a.example:0000000a-0000-4000-8000-000000000009", "name": "a shared agent"}}
    assert "agent.card" in cs.CLIENT_POSTABLE_CARDS and "agent.card" not in cs.RAIL_ONLY_CARDS
    before = len(await _queued(two))

    async def send():
        async with two.host() as db:
            conv = await cs._get_conversation(db, two.room)
            actor = cs.Actor("developer", developer_id=3, display_name="max")
            row = await cs.resolve_membership(db, conv, actor)
            return await R._send_and_fan_out(db, conv, row, actor, "card", None, share, "ref-cf1-share-0001")
    await _as_host(send)
    rows = (await _queued(two))[before:]
    assert [(m["kind"], m["card"]["type"]) for m in rows] == [("card", "agent.card")]
    out = await _drain(two)
    assert (out["delivered"], out["failed"]) == (1, 0), out
    last = (await _lines(two.home, copy_id))[-1]
    assert (last.kind, last.card["type"]) == ("card", "agent.card")

    captured = []

    async def queue_and_capture():
        async with two.host() as db:
            orig_add = db.add

            def add(o):
                if isinstance(o, models.ChatFederationOutbox):
                    captured.append(o.payload["message"])
                return orig_add(o)
            db.add = add
            conv = await cs._get_conversation(db, two.room)
            m = models.ChatMessage(id=str(uuid.uuid4()), conversation_id=conv.id, seq=9999, sender_ptype="agent",
                                   sender_id=LEAD_AGENT, kind="card", body=None, card=ORDER, client_ref="ref-cf1-direct-02")
            await fed.enqueue_delivery(db, conv, m, "session-lead")
            await db.rollback()
    await _as_host(queue_and_capture)
    assert [(m["kind"], m["card"], m["body"]) for m in captured] == [("text", None, fed.rail_card_line(ORDER, "a.example"))]


CERT = {"v": 1, "type": "share.certificate",
        "data": {"certificate_id": "cert_0123456789abcdef", "symbol": "TPSX", "display_name": "TheProtocol Sessions", "qty": "3",
                 "avg_cost": "12.5", "currency": "ECU", "total_shares": "1000", "venue_registry": "a.example", "as_of": "2026-11-22T11:30:00Z",
                 "digest": "0" * 64, "signature": None, "signature_alg": None, "signature_pubkey_id": None, "unsigned_reason": "a test"},
        "refs": {"listing_id": "lst_1", "holder_did": LEAD_AGENT}}


async def test_a_holding_certificate_in_a_direct_thread_with_another_registry_goes_as_its_line(two):
    """Session-lead's widening (seq 563): the holding-certificate rail posts into any thread, a direct one with someone on another registry
    included, whose copy refuses the raw card as a room's does. It goes as its line, is delivered and stored, and the thread's next line follows."""
    from agentvault_registry.routers import chat as R
    LEAD_DEV = _c7.LEAD
    r = await _call(two, "host", LEAD_DEV, "POST", "/api/v1/chat/conversations",
                    json={"kind": "dm", "target": {"ptype": "developer", "remote_key": ADA_KEY},
                          "first_message": {"kind": "text", "body": "hello Ada", "client_ref": "ref-cf1-dm-hello-01"}})
    assert r.status_code in (200, 201), r.text
    dm = r.json()["conversation_id"]
    out = await _drain(two)
    assert out["failed"] == 0, out
    async with two.home() as db:
        copy_id = (await db.execute(text("SELECT id FROM conversations WHERE remote_ref = :r"), {"r": dm})).scalar()
    assert copy_id, "Ada's registry keeps a copy of the direct thread"

    async def certify():
        async with two.host() as db:
            conv = await cs._get_conversation(db, dm)
            actor = cs.Actor("developer", developer_id=1, display_name="lead")
            row = await cs.resolve_membership(db, conv, actor)
            return await R._send_and_fan_out(db, conv, row, actor, "card", None, CERT, "ref-cf1-cert-0001", rail_author=True)
    msg = await _as_host(certify)
    async with two.host() as db:
        rows = (await db.execute(select(models.ChatFederationOutbox).where(
            models.ChatFederationOutbox.conversation_id == dm, models.ChatFederationOutbox.seq == int(msg["seq"])))).scalars().all()
    line = fed.rail_card_line(CERT, "a.example")
    assert [(o.peer_base_url, o.payload["message"]["kind"], o.payload["message"]["card"], o.payload["message"]["body"]) for o in rows] == [
        (HOME, "text", None, line)]
    assert "cert_0123456789abcdef" in line
    r = await _call(two, "host", LEAD_DEV, "POST", f"/api/v1/chat/conversations/{dm}/messages",
                    json={"kind": "text", "body": "the line after the certificate", "client_ref": "ref-cf1-dm-after-01"})
    assert r.status_code == 201, r.text
    out = await _drain(two)
    assert (out["delivered"], out["failed"]) == (2, 0), out
    got = [(m.kind, m.body, m.card) for m in await _lines(two.home, copy_id)][-2:]
    assert got == [("text", line, None), ("text", "the line after the certificate", None)]
