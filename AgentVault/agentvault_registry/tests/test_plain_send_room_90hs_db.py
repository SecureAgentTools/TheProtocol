"""90-HS on a REAL PostgreSQL: a plain send to a network with a treaty keeps room on the payee's ledger first, so that one whose answer was
lost ends by itself and its sender is told once.

  - the room is exactly what the send takes out of that reserve, without a margin, and the row ends as paid;
  - a partner that keeps no such room (the version before, no such route, the cap, too many open) gets the send as before;
  - a partner that gives no answer to the request gets no send: nothing has moved;
  - a send that is refused gives its room back at once;
  - this registry's copy of the sender's balance does not decide a send, the ledger's debit does;
  - a send that pays a passport order keeps the order's own id, so the order is paid once;
  - a send whose answer was lost: the partner ledger's word ends it as paid and the sender reads it once; its units back ends it once too;
  - a send whose process stopped between its room and its first leg gives the room back.
RED on the base: a plain send keeps no room there, and its held swap is never read again. The world is the one of test_a2a_cross_root_v0686_db.
Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import datetime as dt
import os
import uuid
from decimal import Decimal

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

import httpx  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.routers import teg_integration as ti  # noqa: E402
from agentvault_registry.services import treaty_acts  # noqa: E402
from tests._treaty_ledgers import COLLECTOR, RESERVE  # noqa: E402
from tests.test_a2a_cross_root_v0686_db import (  # noqa: E402,F401  (frame, mk and world are fixtures)
    CREDIT_LOST, MOVE, NOTHING_MOVED, PAID_TEN, PAYEE, PAYER, R, _ask, _letter, _now, _rows, _units, _write, crr, frame, mk, world)

PLACE = "/api/v1/admin/fx/reservation"
D = models.FxRouteDeadLetter


async def _send(w, amount="10", **body):
    return await _ask(w, "/api/v1/teg/send", {"receiver_did": PAYEE, "amount": amount, **body})


async def _only(w):
    rows = await _rows(w)
    assert len(rows) == 1, [(r.act, r.state, r.reason) for r in rows]
    return rows[0]


def _told(w):
    return [kind for kind, dids in w.pushes if kind.startswith("money.send_") and dids == [PAYER]]


async def test_a_send_keeps_exactly_its_room_and_is_paid_from_it(world):
    w = world
    out = await _send(w)
    assert out.status_code == 200, out.text
    assert _units(w) == PAID_TEN
    asked = w.theirs.asked_for(PLACE)
    assert [(a["act"], a["payee_did"], Decimal(a["amount"])) for a in asked] == [("send", PAYEE, Decimal("5"))], asked
    moved = sum(Decimal(m["amount"]) for m in w.theirs.moves.values() if m["from_did"] == RESERVE)
    assert Decimal(asked[0]["amount"]) == moved, "the credit and the fee that leaves the reserve, no margin"
    row = await _only(w)
    assert (row.act, row.state, row.reason) == ("send", "ended", "paid") and row.transaction_id, (row.state, row.reason)
    credit = w.theirs.moved("fx_swap_credit")[0]
    assert credit["reservation_id"] == row.id
    assert treaty_acts.SEND not in treaty_acts.ACTS, "no switch and no line of its own on the partners page"
    assert _told(w) == [], "a send that answered at once needs no notice"


@pytest.mark.parametrize("says_no", ["the version before", "no such route", "the cap", "too many open"])
async def test_a_partner_that_keeps_no_room_gets_the_send_as_before(world, says_no):
    w = world
    if says_no == "the version before":
        w.theirs.takes_sends = False
    elif says_no == "no such route":
        w.theirs.has_route = False
    elif says_no == "the cap":
        w.theirs.script_path = PLACE
        w.theirs.script = [w.theirs.say(429, {"message": "fx/reservation: The cap leaves 0; nothing was reserved"})]
    else:
        w.theirs.send_limit = 0
    out = await _send(w)
    assert out.status_code == 200, out.text
    assert _units(w) == PAID_TEN and w.theirs.moved("fx_swap_credit")[0]["reservation_id"] is None
    row = await _only(w)
    assert row.state == "ended" and row.reason.startswith("that ledger keeps none for it (HTTP ") and row.told_at is not None, row.reason


@pytest.mark.parametrize("silence", ["nothing", "500", "an answer about something else"])
async def test_a_partner_that_gives_no_answer_gets_no_send(world, silence):
    w = world
    w.theirs.script_path = PLACE
    said = {"nothing": httpx.ReadTimeout("no answer"), "500": w.theirs.say(500, {"message": "boom"}),
            "an answer about something else": w.theirs.say(200, {"reservation": {"reservation_id": "crr_other", "state": "open"}})}[silence]
    w.theirs.script = [said] * 4
    out = await _send(w)
    assert out.status_code == 503 and "no funds moved" in out.text.lower() and "request for room" in out.text, out.text
    assert _units(w) == NOTHING_MOVED and not w.theirs.moves and not w.own.moves
    row = await _only(w)
    assert row.state == "ended" and row.swap_id is None, (row.state, row.reason)


async def test_a_refused_send_gives_its_room_back_at_once(world):
    w = world
    w.own.held = {PAYER}
    out = await _send(w)
    assert out.status_code == 423, out.text
    assert _units(w) == NOTHING_MOVED
    row = await _only(w)
    assert (row.state, row.swap_id) == ("ended", None), (row.state, row.reason)
    assert w.theirs.rows[row.id].state == "closed" and row.told_at is not None, "without waiting for the next list"


async def test_the_registrys_copy_of_the_balance_does_not_refuse_a_send(world):
    w = world
    await _write(w, models.Agent, models.Agent.did == PAYER, liquid_balance=Decimal("0"))
    out = await _send(w)
    assert out.status_code == 200, out.text
    assert _units(w) == PAID_TEN, "the ledger holds the units, and it decides"


async def test_a_send_that_pays_a_passport_order_keeps_the_orders_id(world, monkeypatch):
    from agentvault_registry.services import exchange_passport
    w = world
    monkeypatch.setenv("AGORA_PASSPORT_FUNDING_MODE", "enforce")
    order = str(uuid.uuid4())
    swap = exchange_passport.order_swap_id(order, PAYER)
    out = await _send(w, message=f"agdep:{order}")
    assert out.status_code == 200, out.text
    row = await _only(w)
    assert (row.swap_id, row.reason) == (swap, "paid"), (row.swap_id, row.reason)
    keys = ti.swap_leg_keys(swap)
    assert keys["lock"] in w.own.moves and keys["credit"] in w.theirs.moves, "the keys the venue reads the credit by"
    out = await _send(w, message=f"agdep:{order}")
    assert out.status_code == 409 and "already paid" in out.text, out.text
    assert _units(w) == PAID_TEN, "once"
    second = [r for r in await _rows(w) if r.id != row.id]
    assert [(r.state, r.swap_id) for r in second] == [("ended", None)], "the second one's room went back, and nothing ran under it"
    assert w.theirs.open_rows() == []


async def _lose_the_credit(w, *, carried_out):
    from tests._treaty_ledgers import lost_after
    silent = httpx.ReadTimeout("no answer")
    w.theirs.script_path, w.theirs.script = MOVE, [lost_after(w.theirs) if carried_out else silent, silent, silent]
    out = await _send(w)
    assert out.status_code == 502 and "outcome not known" in out.text, out.text
    row = await _only(w)
    assert row.state == "open" and row.swap_id, (row.state, row.reason)
    assert (await _letter(w, D.route_id == row.swap_id)).status == "pending"
    return row


async def test_a_lost_answer_ends_as_paid_on_the_partners_word_and_the_sender_reads_it_once(world):
    w = world
    row = await _lose_the_credit(w, carried_out=True)
    assert _units(w) == CREDIT_LOST and _told(w) == []
    await crr.ledger_pass()
    paid = await _only(w)
    assert (paid.state, paid.reason) == ("ended", "paid"), (paid.state, paid.reason)
    assert (await _letter(w, D.route_id == row.swap_id)).status == "delivered"
    assert _told(w) == ["money.send_arrived"]
    await crr.ledger_pass()
    assert _told(w) == ["money.send_arrived"] and _units(w) == CREDIT_LOST, "once, and nothing sent again"


async def test_units_back_end_the_send_once(world):
    w = world
    row = await _lose_the_credit(w, carried_out=False)
    # what an administrator's close or the pass's reading of the legs writes, once the units are back
    await _write(w, D, D.route_id == row.swap_id, status="refunded")
    await crr.ledger_pass()
    ended = await _only(w)
    assert (ended.state, ended.swap_id) == ("ended", None) and "refunded to the payer" in ended.reason, (ended.state, ended.reason)
    assert _told(w) == ["money.send_not_sent"]
    await crr.ledger_pass()
    assert _told(w) == ["money.send_not_sent"] and w.theirs.open_rows() == []


async def test_a_send_that_stopped_before_its_first_leg_gives_the_room_back(world):
    w = world
    async with w.mk() as db:
        promise = await crr.for_send(db, payee_did=PAYEE, wallet_did=PAYER, amount=Decimal("10"), actor_did=PAYER)
    row = await _only(w)
    assert promise.reference == row.reference and row.state == "open" and w.theirs.open_rows() == [row.id]
    await crr.ledger_pass()
    assert (await _only(w)).state == "open", "a send under way is left alone"
    await _write(w, R, R.id == row.id, created_at=_now() - dt.timedelta(seconds=crr.ASKED_SECONDS + 5))
    await crr.ledger_pass()
    gone = await _only(w)
    assert gone.state == "ended" and gone.reason == "its send stopped before anything left" and gone.told_at is not None, gone.reason
    assert w.theirs.open_rows() == [] and _units(w) == NOTHING_MOVED
