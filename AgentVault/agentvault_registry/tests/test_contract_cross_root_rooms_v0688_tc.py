"""V0688 87-TC (3): the accept of a contract whose provider is homed on a frame of a partner root keeps room for EVERY milestone at once
(services/contract_cross_root.Rooms).

One reservation per milestone, each under `{contract id}:m{seq}`, asked of the provider's home ledger before anything is claimed; a milestone that
does not fit leaves no contract and no reservation behind (what was asked is given back), and the refusal names the milestone, the numbers that ledger
named and what the whole contract needs. The rooms open in the claim's own transaction, and the treaty is written on the contract there.

The statements run in the Postgres tests of the order; here the reservations, the treaty's stamp and the database are stood in for.
"""
from __future__ import annotations

import asyncio
import types
from decimal import Decimal

import pytest
from fastapi import HTTPException

from agentvault_registry.services import contract_cross_root as cx
from agentvault_registry.services import cross_root_reservations as crr

CID = "ctr_0123456789abcdef01234567"
PAYEE = "did:theprotocol:partner.example:0a1b2c3d-0000-4000-8000-000000000001"
FRAME = "partner.example"


class Db:
    def __init__(self):
        self.executed, self.rolled_back = [], 0

    async def execute(self, stmt, params=None):
        self.executed.append((str(stmt), params))
        return types.SimpleNamespace(rowcount=1)

    async def rollback(self):
        self.rolled_back += 1


@pytest.fixture()
def led(monkeypatch):
    """A ledger of reservations the test controls: `room` is what that ledger still has."""
    st = types.SimpleNamespace(room=Decimal("100"), asked=[], ended=[], opened=[], stamps=[], taken_back=[], against=None)

    async def stamp(db, frame, *, held=False):
        st.stamps.append((frame, held))
        return {"home_root": "partner-root.example", "host_root": "host-root.example", "treaty": "t1", "governing_policy": "p1"}
    monkeypatch.setattr(cx, "_stamp", stamp)
    monkeypatch.setattr(cx, "_escrow", lambda: "did:escrow")

    async def reserve(db, *, act, reference, payee_did, wallet_did, amount, actor_did):
        st.asked.append((act, reference, payee_did, wallet_did, amount, actor_did))
        if amount > st.room:
            raise HTTPException(403, f"The ledger of {FRAME} has room for {st.room}, this promise needs {amount}. Nothing moved.")
        st.room -= amount
        return crr.Promise(id=f"res-{len(st.asked)}", partner_root="partner-root.example", partner_frame=FRAME, cross_root={},
                           currency="TC", reserved_amount=amount, reserved_currency="PC")
    monkeypatch.setattr(crr, "reserve", reserve)

    async def end(rid, reason, *, told=False, asked_only=False, transaction_id=None):
        st.ended.append((rid, asked_only))
        return True
    monkeypatch.setattr(crr, "end", end)

    async def open_in(db, rid):
        st.opened.append(rid)
    monkeypatch.setattr(crr, "open_in", open_in)

    async def take_back(db, act, reference, why):
        st.taken_back.append((act, reference))
        return st.against
    monkeypatch.setattr(crr, "take_back", take_back)
    return st


def run(coro):
    return asyncio.run(coro)


MILESTONES = [(1, Decimal("30")), (2, Decimal("0")), (3, Decimal("45.5"))]


def test_a_reservation_per_milestone_under_its_own_reference_and_none_for_a_milestone_of_nothing(led):
    async def go():
        async with cx.Rooms(Db()) as rooms:
            await rooms.ask(CID, MILESTONES, payee_did=PAYEE, actor_did=PAYEE, nothing="Nothing was agreed.")
            return rooms
    rooms = run(go())
    assert [(a[1], a[4]) for a in led.asked] == [(f"{CID}:m1", Decimal("30")), (f"{CID}:m3", Decimal("45.5"))]
    assert all(a[0] == "contracts" and a[2] == PAYEE and a[3] == "did:escrow" and a[5] == PAYEE for a in led.asked)
    assert [p.id for p in rooms.kept] == ["res-1", "res-2"]
    assert led.stamps == [(FRAME, False)]                                       # this side's own word was asked first, on the frame the payee names


def test_a_milestone_that_does_not_fit_leaves_no_reservation_and_names_the_numbers(led):
    led.room = Decimal("50")
    with pytest.raises(HTTPException) as caught:
        async def go():
            async with cx.Rooms(Db()) as rooms:
                await rooms.ask(CID, MILESTONES, payee_did=PAYEE, actor_did=PAYEE, nothing="Nothing was agreed and nothing was set aside.")
        run(go())
    said = caught.value
    assert said.status_code == 403
    assert "room for 20," in said.detail                                                                      # the ledger's own numbers
    assert "needs 45.5" in said.detail
    assert "milestone 2 of 2 did not fit" in said.detail and "75.5 in all" in said.detail                  # the whole contract's need
    assert said.detail.endswith("Nothing was agreed and nothing was set aside.")
    assert led.ended == [("res-1", True)]                                       # the first milestone's room is given back, only while nothing committed it
    assert led.opened == []


def test_the_treaty_is_asked_before_any_ledger_is_dialled(led, monkeypatch):
    async def refuse(db, frame, *, held=False):
        raise HTTPException(403, f"No contract starts with {frame} now: the treaty is not running")
    monkeypatch.setattr(cx, "_stamp", refuse)
    with pytest.raises(HTTPException) as caught:
        async def go():
            async with cx.Rooms(Db()) as rooms:
                await rooms.ask(CID, MILESTONES, payee_did=PAYEE, actor_did=PAYEE, nothing="Nothing was agreed.")
        run(go())
    assert "treaty is not running" in caught.value.detail and "did not fit" not in caught.value.detail
    assert led.asked == [] and led.ended == []


def test_the_rooms_open_in_the_claims_transaction_and_the_treaty_is_written_on_the_contract(led):
    db = Db()

    async def go():
        async with cx.Rooms(db) as rooms:
            await rooms.ask(CID, MILESTONES, payee_did=PAYEE, actor_did=PAYEE, nothing="Nothing was agreed.")
            return await rooms.open(CID)
    facts = run(go())
    assert led.opened == ["res-1", "res-2"]
    assert led.stamps[-1] == (FRAME, True)                                      # the frame's row is held until the transaction ends
    update = [e for e in db.executed if "UPDATE contracts SET cross_root" in e[0]]
    assert len(update) == 1 and update[0][1]["c"] == CID and "partner-root.example" in update[0][1]["s"]
    assert facts["reservation_ids"] == ["res-1", "res-2"] and facts["reserved_amount"] == "75.5" and facts["reserved_currency"] == "PC"
    assert facts["cross_root"]["treaty"] == "t1"
    assert led.ended == [] and db.rolled_back == 0


def test_a_step_that_fails_after_the_rooms_were_asked_gives_them_back(led):
    db = Db()
    with pytest.raises(RuntimeError):
        async def go():
            async with cx.Rooms(db) as rooms:
                await rooms.ask(CID, MILESTONES, payee_did=PAYEE, actor_did=PAYEE, nothing="Nothing was agreed.")
                raise RuntimeError("the offer is no longer open")
        run(go())
    assert db.rolled_back == 1
    assert led.ended == [("res-1", True), ("res-2", True)]


def test_a_failing_step_of_a_contract_of_this_network_is_none_of_the_rooms_business(led):
    db = Db()
    with pytest.raises(RuntimeError):
        async def go():
            async with cx.Rooms(db):
                raise RuntimeError("the offer is no longer open")
        run(go())
    assert db.rolled_back == 0 and led.ended == [] and led.asked == []


def test_nothing_asked_opens_nothing(led):
    db = Db()
    assert run(cx.Rooms(db).open(CID)) == {}
    assert db.executed == [] and led.opened == []


def test_an_accept_that_is_taken_back_ends_every_milestones_room_and_says_what_stands_against_it(led, monkeypatch):
    async def amounts(db, cid):
        return MILESTONES
    monkeypatch.setattr(cx, "milestone_amounts", amounts)
    assert run(cx.give_back(Db(), CID, "the client's units were not taken")) is None
    assert led.taken_back == [("contracts", f"{CID}:m1"), ("contracts", f"{CID}:m2"), ("contracts", f"{CID}:m3")]
    led.taken_back.clear()
    led.against = "a payout under it was made"
    assert run(cx.give_back(Db(), CID, "x")) == "a payout under it was made"
    assert led.taken_back == [("contracts", f"{CID}:m1")]                          # it stops at the first that stands against it


def test_a_milestones_reference_fits_the_held_payments_path_with_every_milestone_a_contract_may_have():
    longest = cx.reference_of("ctr_" + "f" * 24, 50)
    assert longest == "ctr_" + "f" * 24 + ":m50" and len(longest) <= 64


def test_a_contract_of_this_network_has_no_partner_frame(monkeypatch):
    async def none(db, did):
        return None
    monkeypatch.setattr(crr, "partner_frame_of", none)
    assert run(cx.provider_frame(Db(), PAYEE)) is None
    assert run(cx.provider_frame(Db(), None)) is None
