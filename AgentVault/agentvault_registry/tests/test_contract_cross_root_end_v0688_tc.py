"""V0688 87-TC (4b): the end of a contract accepted under a treaty (a cancel, a ruling's split, the reaper finishing either).

The provider's part of a split leaves the rooms kept for the open milestones (services/contract_cross_root.settle_rooms), milestone by milestone
under each one's own reference, so the payments add up to the part exactly and none asks more than its room holds; every room that paid
nothing then ends, BEFORE the client's leg is sent, so no payout can start from it any more; a refund asks nothing of the rooms but their end.
A payment that was made is not made again, so an end that stopped half way is finished by the same call. The split asks the rooms before it is
claimed (nothing dialled, nothing written). The statements run against the ledger in the Postgres tests of the order.
"""
from __future__ import annotations

import types
from decimal import Decimal

import pytest
from fastapi import HTTPException

from agentvault_registry.services import contract_cross_root as cx
from agentvault_registry.services import contract_settlement as cs
from agentvault_registry.services import cross_root_reservations as crr
from agentvault_registry.services import escrow

CID = "ctr_0123456789abcdef01234567"
CLIENT = "did:theprotocol:eu.theprotocol.cloud:00000000-0000-4000-8000-000000000001"
PAYEE = "did:theprotocol:partner.example:0a1b2c3d-0000-4000-8000-000000000002"
STAMP = {"home_root": "partner-root.example", "host_root": "host-root.example", "treaty": "t1", "governing_policy": "p1"}
CROSSING = {"id": CID, "origin_surface": "direct", "client_did": CLIENT, "provider_did": PAYEE, "payee_did": None, "status": "completed",
            "currency": "ECU", "counterparty_home_registry": "https://partner.example", "cross_root": STAMP, "escrow_ref": f"ctrref:{CID}"}
LOCAL = {**CROSSING, "cross_root": None, "counterparty_home_registry": None}
ROOMS = [(1, Decimal("30")), (2, Decimal("45.5")), (3, Decimal("24.5"))]


# -- how the part is taken from the rooms ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("share, parts", [
    ("0", []),
    ("10", [(1, Decimal("10"))]),
    ("30", [(1, Decimal("30"))]),
    ("30.0000000001", [(1, Decimal("30")), (2, Decimal("0.0000000001"))]),
    ("50", [(1, Decimal("30")), (2, Decimal("20"))]),
    ("100", [(1, Decimal("30")), (2, Decimal("45.5")), (3, Decimal("24.5"))]),
])
def test_the_part_is_taken_milestone_by_milestone_up_to_each_rooms_amount_and_adds_up_exactly(share, parts):
    got = cx.share_of_rooms(ROOMS, share)
    assert got == parts and sum((a for _s, a in got), Decimal(0)) == Decimal(share)
    assert all(a <= dict(ROOMS)[s] for s, a in got)


def test_a_milestone_of_nothing_keeps_no_room_and_takes_no_part():
    assert cx.share_of_rooms([(1, Decimal("0")), (2, Decimal("5"))], "3") == [(2, Decimal("3"))]


def test_a_part_that_no_rooms_hold_is_never_guessed():
    with pytest.raises(ValueError, match="hold 100 and the part is 100.1"):
        cx.share_of_rooms(ROOMS, "100.1")


# -- the end's own last question ------------------------------------------------------------------------------------------------------------

class Session:
    def __init__(self, newest):
        self.answers, self.asked = [None, newest], []

    async def execute(self, stmt, params=None):
        self.asked.append(" ".join(str(stmt).split()))
        answer = self.answers.pop(0)
        return types.SimpleNamespace(scalar=lambda: answer)


async def test_a_split_that_claimed_the_contract_may_pay_its_part():
    session = Session("resolving")
    assert await cx._still_end(CID)(session) is None and session.asked[0].endswith("FOR NO KEY UPDATE")


@pytest.mark.parametrize("newest", ["resolved", "cancelling", "cancelled", None])
async def test_an_end_that_was_decided_in_another_way_does_not_pay_the_part(newest):
    said = await cx._still_end(CID)(Session(newest))
    assert said and "ended in another way" in said


# -- asked before the split is claimed ------------------------------------------------------------------------------------------------------

@pytest.fixture()
def rooms(monkeypatch):
    st = types.SimpleNamespace(open=list(ROOMS), asked=[], refuse={}, made={}, taken=[], against={}, paid=[], ended=0, commits=0)

    async def open_rooms(db, cid):
        return list(st.open)

    async def payable(db, act, reference, **kw):
        st.asked.append((act, reference, kw))
        if reference in st.refuse:
            raise HTTPException(409, st.refuse[reference])

    async def made(db, cid, seq):
        said = st.made.get(seq)
        if isinstance(said, Exception):
            raise said
        return said

    async def take_back(db, act, reference, why):
        st.taken.append((act, reference, why))
        return st.against.get(reference)

    async def pay_milestone(db, c, m, *, amount, claim, actor_did, still=None):
        st.paid.append((int(m["seq"]), amount, claim, actor_did, still))
        said = st.refuse_pay.get(int(m["seq"])) if hasattr(st, "refuse_pay") else None
        if said:
            raise said
        return cx.Made(f"res-{m['seq']}", f"route-{m['seq']}", f"tx-{m['seq']}")

    class Db:
        async def commit(self):
            st.commits += 1
    monkeypatch.setattr(cx, "open_rooms", open_rooms)
    monkeypatch.setattr(crr, "payable", payable)
    monkeypatch.setattr(cx, "made", made)
    monkeypatch.setattr(crr, "take_back", take_back)
    monkeypatch.setattr(cx, "pay_milestone", pay_milestone)
    st.db = Db()
    return st


async def test_a_part_of_nothing_asks_nothing(rooms):
    assert await cx.split_waits(rooms.db, CROSSING, Decimal("0")) is None and rooms.asked == []


async def test_every_room_that_pays_a_part_is_asked_for_its_part_and_noted_for_none(rooms):
    assert await cx.split_waits(rooms.db, CROSSING, Decimal("50")) is None
    assert [(a[1], a[2]["amount"]) for a in rooms.asked] == [(f"{CID}:m1", Decimal("30")), (f"{CID}:m2", Decimal("20"))]
    assert all(a[0] == "contracts" and a[2]["noted"] is False and a[2]["payee_did"] == PAYEE and a[2]["actor_did"] == CLIENT for a in rooms.asked)


async def test_a_room_that_cannot_pay_says_which_milestone_and_why(rooms):
    rooms.refuse[f"{CID}:m2"] = "The reservation for contract ctr:m2 has ended (the treaty ended)"
    said = await cx.split_waits(rooms.db, CROSSING, Decimal("50"))
    assert said.startswith("Milestone 2's room cannot pay its part now: The reservation for contract ctr:m2 has ended")


async def test_a_part_the_rooms_do_not_hold_is_a_wait_and_not_a_guess(rooms):
    said = await cx.split_waits(rooms.db, CROSSING, Decimal("101"))
    assert said.startswith("The rooms kept for the provider's milestones cannot pay this part") and rooms.asked == []


# -- the end pays the part, then ends what paid nothing ---------------------------------------------------------------------------------------

async def test_the_part_is_paid_per_milestone_under_the_ends_own_question_and_no_claim_of_a_release(rooms):
    facts = await cx.settle_rooms(rooms.db, CROSSING, Decimal("50"), actor_did="admin:1", why="contract was resolved")
    assert [(p[0], p[1], p[2], p[3]) for p in rooms.paid] == [(1, Decimal("30"), None, "admin:1"), (2, Decimal("20"), None, "admin:1")]
    assert all(callable(p[4]) for p in rooms.paid)
    assert facts["rail"] == "partner_room" and facts["cross_root"] == STAMP
    assert facts["payments"] == [
        {"seq": 1, "amount": "30", "reservation_id": "res-1", "fx_route_id": "route-1", "fx_transaction_id": "tx-1"},
        {"seq": 2, "amount": "20", "reservation_id": "res-2", "fx_route_id": "route-2", "fx_transaction_id": "tx-2"}]


async def test_what_paid_nothing_is_ended_and_what_paid_is_left_alone(rooms):
    rooms.made = {1: cx.Made("res-1", "route-1", "tx-1"), 2: cx.Made("res-2", "route-2", "tx-2")}
    await cx.settle_rooms(rooms.db, CROSSING, Decimal("0"), actor_did="admin:1", why="contract was cancelled")
    assert [t[1] for t in rooms.taken] == [f"{CID}:m3"] and rooms.commits == 1 and rooms.paid == []
    assert rooms.taken[0][2] == "contract was cancelled"


async def test_a_refund_ends_every_room_and_pays_no_part(rooms):
    assert await cx.settle_rooms(rooms.db, CROSSING, Decimal("0"), actor_did="did:client", why="contract was cancelled") == {}
    assert [t[1] for t in rooms.taken] == [f"{CID}:m1", f"{CID}:m2", f"{CID}:m3"] and rooms.paid == []


async def test_a_room_whose_payment_stands_against_its_end_holds_the_end(rooms):
    rooms.against[f"{CID}:m2"] = "contracts ctr:m2 was paid to another network already (45.5)"
    with pytest.raises(escrow.EscrowError) as caught:
        await cx.settle_rooms(rooms.db, CROSSING, Decimal("0"), actor_did="did:client", why="x")
    assert caught.value.status_code == 409 and "was paid to another network already" in str(caught.value) and rooms.commits == 0


async def test_a_payment_whose_outcome_is_not_known_holds_the_end_and_nothing_is_ended(rooms):
    rooms.made = {2: cx.NotKnown("swap-3")}
    with pytest.raises(cx.NotKnown):
        await cx.settle_rooms(rooms.db, CROSSING, Decimal("0"), actor_did="did:client", why="x")
    assert [t[1] for t in rooms.taken] == [f"{CID}:m1"] and rooms.commits == 0


async def test_a_part_that_could_not_be_paid_says_which_milestone_and_that_nothing_more_was_paid(rooms):
    rooms.refuse_pay = {2: cx.Refused(403, "The treaty ended")}
    with pytest.raises(escrow.EscrowError) as caught:
        await cx.settle_rooms(rooms.db, CROSSING, Decimal("50"), actor_did="admin:1", why="x")
    said = str(caught.value)
    assert caught.value.status_code == 403 and "Nothing more was paid" in said and "milestone 2's room" in said and "20" in said and "The treaty ended" in said
    assert [p[0] for p in rooms.paid] == [1, 2] and rooms.taken == []              # the first was paid; no room was ended behind a part that was not


async def test_rooms_that_cannot_hold_the_part_hold_the_end_for_an_administrator(rooms):
    with pytest.raises(escrow.EscrowError) as caught:
        await cx.settle_rooms(rooms.db, CROSSING, Decimal("101"), actor_did="admin:1", why="x")
    assert caught.value.status_code == 502 and "held for an administrator" in str(caught.value) and rooms.paid == []


# -- _pay_end and the split ---------------------------------------------------------------------------------------------------------------

@pytest.fixture()
def end(monkeypatch):
    st = types.SimpleNamespace(order=[], events=[], settle_error=None, legs=None)

    async def settle_rooms(db, c, share, *, actor_did, why):
        st.order.append(("rooms", share, actor_did, why))
        if st.settle_error:
            raise st.settle_error
        return {"rail": "partner_room", "payments": [{"seq": 1}]}

    async def pay_legs(db, cid, legs, *, ask_first):
        st.order.append(("legs", [(leg.payee, leg.amount, leg.name) for leg in legs], ask_first))
        return legs

    async def audit(db, cid, seq, event, actor, payload):
        st.events.append((event, payload))

    async def nothing(*a, **kw):
        return None

    async def next_seq(db, cid):
        return 4

    class Db:
        async def execute(self, *a, **kw):
            return types.SimpleNamespace(rowcount=1)

        async def commit(self):
            pass

        async def rollback(self):
            st.order.append(("rollback",))
    monkeypatch.setattr(cx, "settle_rooms", settle_rooms)
    monkeypatch.setattr(cs, "_pay_legs", pay_legs)
    monkeypatch.setattr(cs, "audit", audit)
    monkeypatch.setattr(cs, "next_seq", next_seq)
    monkeypatch.setattr(cs, "_lock_row", nothing)
    st.db = Db()
    return st


async def test_the_part_leaves_the_rooms_before_the_clients_leg_is_sent_and_the_event_says_how(end):
    legs = [cs.Leg(CLIENT, Decimal("40"), "resolve_client", "contract_refund")]
    said = await cs._pay_end(end.db, CROSSING, legs, "resolved", {"provider_pct": 60}, actor="admin:1", ask_first=False, share=Decimal("60"))
    assert [step[0] for step in end.order] == ["rooms", "legs"]
    assert end.order[0] == ("rooms", Decimal("60"), "admin:1", f"contract {CID} was resolved")
    assert said["rail"] == "partner_room" and said["provider_pct"] == 60
    event, payload = end.events[-1]
    assert event == "resolved" and payload["payments"] == [{"seq": 1}]


async def test_a_part_that_could_not_be_paid_sends_nothing_to_the_client_and_leaves_the_end_owed(end):
    end.settle_error = escrow.EscrowError(403, "Nothing more was paid: milestone 2's room could not pay its part")
    legs = [cs.Leg(CLIENT, Decimal("40"), "resolve_client", "contract_refund")]
    with pytest.raises(escrow.EscrowError) as caught:
        await cs._pay_end(end.db, CROSSING, legs, "resolved", {}, actor="admin:1", ask_first=False, share=Decimal("60"))
    assert caught.value.status_code == 502 and "is not confirmed" in str(caught.value)
    assert [step[0] for step in end.order] == ["rooms", "rollback"]                  # no leg went out
    assert end.events[-1][0] == "payout_failed"                                      # the record says it is owed; the reaper finishes it


async def test_an_end_of_a_contract_of_this_network_asks_nothing_of_any_room(end):
    legs = [cs.Leg(CLIENT, Decimal("40"), "refund", "contract_refund")]
    await cs._pay_end(end.db, LOCAL, legs, "cancelled", {"refunded": "40"}, actor="did:client", ask_first=False)
    assert [step[0] for step in end.order] == ["legs"]


async def test_a_split_of_a_contract_under_a_treaty_gives_the_provider_no_leg_of_this_registry_and_all_of_its_part_to_the_rooms(monkeypatch):
    seen = []

    async def still_held(db, c):
        return Decimal("100")

    async def pay_end(db, c, legs, done, payload, *, actor, ask_first, share=Decimal("0")):
        seen.append(([(leg.payee, leg.amount, leg.name, leg.home) for leg in legs], payload, share))
        return payload
    monkeypatch.setattr(cs, "still_held", still_held)
    monkeypatch.setattr(cs, "_pay_end", pay_end)
    monkeypatch.setattr(cs, "emit", lambda *a, **kw: None)
    await cs.resolve_split(None, dict(CROSSING), 60, actor="admin:1")
    await cs.resolve_split(None, dict(LOCAL, counterparty_home_registry="https://other.example.eu"), 60, actor="admin:1")
    (crossing_legs, payload, share), (other_legs, _p, other_share) = seen
    assert crossing_legs == [(CLIENT, Decimal("40.0000000000"), "resolve_client", None)]
    assert payload["provider_amt"] == "60.0000000000" and share == Decimal("60.0000000000")
    assert [leg[2] for leg in other_legs] == ["resolve_provider", "resolve_client"] and other_legs[0][3] == "https://other.example.eu"
    assert other_share == Decimal("0")


async def test_a_refund_of_a_contract_under_a_treaty_ends_the_rooms_through_the_end(monkeypatch):
    seen = []

    async def still_held(db, c):
        return Decimal("75")

    async def pay_end(db, c, legs, done, payload, *, actor, ask_first, share=Decimal("0")):
        seen.append(([(leg.payee, leg.amount, leg.name) for leg in legs], done, share))
        return payload
    async def not_given_back(db, cid):
        return False
    monkeypatch.setattr(cs, "still_held", still_held)
    monkeypatch.setattr(cs, "_pay_end", pay_end)
    monkeypatch.setattr(cs, "_was_given_back", not_given_back)
    assert await cs.refund_remainder(None, dict(CROSSING), actor="did:client") == Decimal("75")
    assert seen == [([(CLIENT, Decimal("75"), "refund")], "cancelled", Decimal("0"))]


async def test_the_split_asks_the_rooms_where_the_provider_is_on_a_partner_root_and_the_market_where_it_is_not(monkeypatch):
    asked = []

    async def still_held(db, c):
        return Decimal("200")

    async def split_waits(db, c, share):
        asked.append(("rooms", share))
        return "a room is gone"

    async def travel_waits(db, **kw):
        asked.append(("market", kw["share"]))
        return None
    monkeypatch.setattr(cs, "still_held", still_held)
    monkeypatch.setattr(cx, "split_waits", split_waits)
    monkeypatch.setattr(cs, "travel_waits", travel_waits)
    assert await cs.share_waits(None, dict(CROSSING), 25) == "a room is gone"
    assert await cs.share_waits(None, dict(LOCAL, counterparty_home_registry="https://other.example.eu"), 25) is None
    assert asked == [("rooms", Decimal("50.0000000000")), ("market", Decimal("50.0000000000"))]
    assert await cs.share_waits(None, dict(LOCAL), 25) is None and len(asked) == 2     # a provider of this registry waits for nothing
