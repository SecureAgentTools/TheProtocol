"""V0688 87-TC (4): a milestone's release to a provider homed on a frame of a partner root is paid straight out of the escrow, from the room that
was kept for that milestone at the accept (services/contract_cross_root.pay_milestone), and never by the stage through the client's wallet that
a provider of another registry of THIS network is paid by (services/contract_settlement.drive_release).

What is held here: which provider goes which way; one payment per milestone under its own reference, whoever drives the release; a payment
that was made is not made again (a re-drive, an administrator's settled leg); nothing moved puts the milestone back, an unknown outcome holds it;
the legs of this registry (a template's royalty) follow as always; the event of the release carries the treaty and how the payment crossed.
The statements run against the ledger in the Postgres tests of the order.
"""
from __future__ import annotations

import types
from decimal import Decimal

import pytest
from fastapi import HTTPException

from agentvault_registry.services import contract_cross_root as cx
from agentvault_registry.services import contract_settlement as cs
from agentvault_registry.services import escrow

CID = "ctr_0123456789abcdef01234567"
CLIENT = "did:theprotocol:eu.theprotocol.cloud:00000000-0000-4000-8000-000000000001"
PAYEE = "did:theprotocol:partner.example:0a1b2c3d-0000-4000-8000-000000000002"
ROYALTY = "did:theprotocol:eu.theprotocol.cloud:00000000-0000-4000-8000-000000000003"
STAMP = {"home_root": "partner-root.example", "host_root": "host-root.example", "treaty": "t1", "governing_policy": "p1"}
CROSSING = {"id": CID, "origin_surface": "direct", "client_did": CLIENT, "provider_did": PAYEE, "payee_did": None, "status": "in_progress",
            "currency": "ECU", "fee_bps": 0, "counterparty_home_registry": "https://partner.example", "cross_root": STAMP}
MILESTONE = {"seq": 2, "amount": Decimal("100"), "status": "releasing", "payout_transfer_id": None}
LEGS = [(PAYEE, Decimal("95"), "settle"), (ROYALTY, Decimal("5"), "settle_tpl")]
MADE = cx.Made("res-2", "route-9", "tx-9")


class Db:
    """Whatever the release reads it finds as one more milestone to go; everything it writes is kept."""

    def __init__(self):
        self.written, self.commits, self.rollbacks = [], 0, 0

    async def execute(self, stmt, params=None):
        self.written.append((" ".join(str(stmt).split()), dict(params or {})))
        return types.SimpleNamespace(rowcount=1, scalar=lambda: 1)

    async def commit(self):
        self.commits += 1

    async def rollback(self):
        self.rollbacks += 1


@pytest.fixture()
def run(monkeypatch):
    """drive_release with its neighbours stood in for: what it asked of them is `seen`."""
    seen = types.SimpleNamespace(paid=[], local=[], stopped=[], events=[], ties=[], stage=[], told=None)

    async def legs_of(db, c, m):
        return Decimal("0"), list(seen.legs)

    async def pay_milestone(db, c, m, *, amount, claim, actor_did):
        seen.paid.append((c["id"], int(m["seq"]), amount, claim, actor_did))
        if isinstance(seen.told, Exception):
            raise seen.told
        return MADE

    async def made(db, cid, seq):
        return MADE

    async def pay_legs(db, cid, legs, *, ask_first):
        seen.local.append(([(leg.payee, leg.amount, leg.name) for leg in legs], ask_first))
        return legs

    async def stopped(db, cid, seq, actor, **kw):
        seen.stopped.append(kw)

    async def audit(db, cid, seq, event, actor, payload):
        seen.events.append((event, payload))

    async def tie(db, cid, seq, transfer_id):
        seen.ties.append((cid, seq, transfer_id))
        return transfer_id

    async def stage(*a, **kw):
        seen.stage.append(a)
        raise escrow.EscrowError(409, "no funds moved")

    async def nothing(*a, **kw):
        return None

    async def next_seq(db, cid):
        return 9

    monkeypatch.setattr(cs, "compute_release_legs", legs_of)
    monkeypatch.setattr(cx, "pay_milestone", pay_milestone)
    monkeypatch.setattr(cx, "made", made)
    monkeypatch.setattr(cs, "_pay_legs", pay_legs)
    monkeypatch.setattr(cs, "_release_stopped", stopped)
    monkeypatch.setattr(cs, "audit", audit)
    monkeypatch.setattr(cs, "next_seq", next_seq)
    monkeypatch.setattr(cs, "_lock_row", nothing)
    monkeypatch.setattr(cs, "_on_completed", nothing)
    monkeypatch.setattr(cs, "announce_release", lambda *a, **kw: None)
    monkeypatch.setattr(cs, "webhook", lambda *a, **kw: None)
    monkeypatch.setattr(cs, "emit", lambda *a, **kw: None)
    from agentvault_registry.services import payout_ties
    monkeypatch.setattr(payout_ties, "tie_milestone", tie)
    monkeypatch.setattr(escrow, "escrow_payout", stage)

    async def go(c=None, m=None, *, claim=7, settled=None, actor="did:actor", auth_header="Bearer x", told=None, legs=None):
        db = Db()
        seen.db, seen.told, seen.legs = db, told, LEGS if legs is None else legs
        try:
            seen.result = await cs.drive_release(db, {**CROSSING, **(c or {})}, {**MILESTONE, **(m or {})}, actor_did=actor, claim=claim,
                                                 settled=settled, auth_header=auth_header)
            seen.error = None
        except escrow.EscrowError as exc:
            seen.error = exc
        return seen
    return go


async def test_a_provider_of_a_partner_root_is_paid_from_the_room_of_this_milestone_and_the_royalty_follows_as_always(run):
    seen = await run()
    assert seen.error is None
    assert seen.paid == [(CID, 2, Decimal("95"), 7, "did:actor")]                  # the provider's leg only, under the claim that was written
    assert seen.local == [([(ROYALTY, Decimal("5"), "settle_tpl")], False)]         # this registry's own leg, without the provider's
    assert seen.stage == []                                                         # nothing was staged through the client's wallet
    assert seen.ties == [(CID, 2, "route-9")]                                       # the milestone is tied to the swap that paid it
    event, payload = next(e for e in seen.events if e[0] == "milestone_released")
    assert payload["cross_root"] == STAMP and payload["reservation_id"] == "res-2" and payload["fx_route_id"] == "route-9"
    assert payload["fx_transaction_id"] == "tx-9" and payload["seq"] == 2


async def test_the_payment_is_one_commit_before_anything_else_is_paid(run):
    seen = await run()
    assert seen.db.commits >= 2                                                     # the tie is committed, then the release's own commit


async def test_a_provider_of_another_registry_of_this_network_is_still_paid_by_the_stage(run):
    seen = await run({"cross_root": None})
    assert seen.paid == [] and len(seen.stage) == 1                                 # the old way: the stage leaves the escrow first
    assert isinstance(seen.error, escrow.EscrowError)


async def test_a_provider_of_this_registry_is_paid_with_all_legs_as_before(run):
    seen = await run({"cross_root": None, "counterparty_home_registry": None})
    assert seen.paid == [] and seen.stage == []
    assert seen.local == [([(PAYEE, Decimal("95"), "settle"), (ROYALTY, Decimal("5"), "settle_tpl")], False)]


async def test_nothing_paid_means_the_milestone_is_open_again_and_the_release_says_why(run):
    seen = await run(told=cx.Refused(403, "The reservation for contract ctr_x:m2 has ended (the treaty ended)"))
    assert seen.stopped == [{"claim": 7, "amount": Decimal("95"), "error": "The reservation for contract ctr_x:m2 has ended (the treaty ended)",
                             "compensated": True, "transfer": "not_sent"}]
    assert seen.error.status_code == 403
    said = str(seen.error)
    assert "Nothing was paid" in said and f"milestone 2 of contract {CID} is as it was before" in said and "treaty ended" in said
    assert seen.local == [] and seen.ties == []                                     # no leg of this registry was paid for a release that did not start


async def test_a_payment_whose_outcome_is_not_known_holds_the_milestone_for_an_administrator(run):
    seen = await run(told=cx.NotKnown("swap-77"))
    (held,) = seen.stopped
    assert held["compensated"] is False and held["transfer"] == "unknown" and held["outcome_unknown"] is True and held["outcome"] == "swap-77"
    assert seen.error.status_code == 502
    assert "held for admin review" in str(seen.error) and "swap-77" in str(seen.error)
    assert seen.local == [] and seen.ties == [] and seen.db.rollbacks == 1


async def test_a_release_driven_again_after_its_payment_was_recorded_pays_nobody_twice(run):
    seen = await run(m={"payout_transfer_id": "route-9"})
    assert seen.paid == [] and seen.ties == []                                      # recorded: not asked for again
    assert seen.local == [([(ROYALTY, Decimal("5"), "settle_tpl")], False)]          # what is left of the release is still sent
    event, payload = next(e for e in seen.events if e[0] == "milestone_released")
    assert payload["reservation_id"] == "res-2"                                     # and its event still says how the provider was paid


async def test_a_leg_an_administrator_settled_is_not_paid(run):
    seen = await run(settled={"settle"}, claim=None)
    assert seen.paid == [] and seen.stage == []
    assert seen.local == [([(ROYALTY, Decimal("5"), "settle_tpl")], True)]


async def test_a_milestone_of_nothing_asks_for_no_payment_and_pays_no_leg(run):
    seen = await run(m={"amount": Decimal("0")}, legs=[])
    assert seen.error is None and seen.paid == [] and seen.stage == [] and seen.local == [([], False)]


# -- the payment itself ---------------------------------------------------------------------------------------------------------------

@pytest.fixture()
def pay(monkeypatch):
    st = types.SimpleNamespace(told=None, answers=[], calls=[], rollbacks=0)

    async def partner_escrow_payout(db, **kw):
        st.calls.append(kw)
        if st.told is not None:
            raise st.told
        return types.SimpleNamespace()

    from agentvault_registry.routers import teg_integration as ti
    monkeypatch.setattr(ti, "partner_escrow_payout", partner_escrow_payout)

    async def made(db, cid, seq):
        answer = st.answers.pop(0) if st.answers else None
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(cx, "made", made)

    class D(Db):
        async def rollback(self):
            st.rollbacks += 1

    async def go(**over):
        c = {**CROSSING, **over.pop("c", {})}
        return await cx.pay_milestone(D(), c, MILESTONE, amount=over.pop("amount", Decimal("95")), claim=over.pop("claim", 7),
                                      actor_did=over.pop("actor_did", None))
    go.st = st
    return go


async def test_the_payment_asks_the_ledger_for_this_milestones_reference_and_the_clients_units(pay):
    pay.st.answers = [None, MADE]                                                   # not paid before; paid after
    assert await pay() == MADE
    (call,) = pay.st.calls
    assert (call["act"], call["reference"], call["payee_did"], call["amount"], call["payer_did"]) == ("contracts", f"{CID}:m2", PAYEE, Decimal("95"), CLIENT)
    assert call["actor_did"] == CLIENT                                              # nobody named: the registry finishing a release asks about the client
    assert callable(call["still"])


async def test_a_payment_that_was_made_is_not_made_again(pay):
    pay.st.answers = [MADE]
    assert await pay() == MADE
    assert pay.st.calls == [] and pay.st.rollbacks == 0


async def test_a_payment_whose_answer_was_a_refusal_but_that_shows_made_is_made(pay):
    pay.st.told = HTTPException(504, "no answer in time")
    pay.st.answers = [None, MADE]                                                   # the reservation says it was paid, whatever the answer said
    assert await pay() == MADE and pay.st.rollbacks == 1


async def test_a_refusal_that_moved_nothing_is_refused_with_its_status_and_its_sentence(pay):
    pay.st.told = HTTPException(403, "The treaty with partner.example ended on 2026-12-20. No funds moved.")
    pay.st.answers = [None, None]
    with pytest.raises(cx.Refused) as caught:
        await pay()
    assert caught.value.code == 403 and caught.value.why.startswith("The treaty with partner.example ended on 2026-12-20")
    assert pay.st.rollbacks == 1


async def test_a_payment_that_stopped_for_another_reason_is_refused_as_unavailable_and_names_the_kind_of_error_only(pay):
    pay.st.told = RuntimeError("secret detail that must not travel")
    pay.st.answers = [None, None]
    with pytest.raises(cx.Refused) as caught:
        await pay()
    assert caught.value.code == 503 and "RuntimeError" in caught.value.why and "secret" not in caught.value.why


async def test_a_payment_whose_swap_ran_and_is_not_known_is_not_known(pay):
    pay.st.told = HTTPException(502, "the answer was lost")
    pay.st.answers = [None, cx.NotKnown("swap-5")]
    with pytest.raises(cx.NotKnown):
        await pay()


# -- the release's own last question -----------------------------------------------------------------------------------------------------

class Session:
    """Answers the two questions of `_still` in order: the milestone's status, then the number of its newest claim."""

    def __init__(self, status, newest):
        self.answers, self.asked = [None, status, newest], []

    async def execute(self, stmt, params=None):
        self.asked.append(" ".join(str(stmt).split()))
        answer = self.answers.pop(0)
        return types.SimpleNamespace(scalar=lambda: answer)


async def test_the_release_that_asked_for_the_payment_may_pay_it():
    session = Session("releasing", 7)
    assert await cx._still(CID, 2, 7)(session) is None
    assert session.asked[0].endswith("FOR NO KEY UPDATE")                           # its row is locked by the question


@pytest.mark.parametrize("status", ["submitted", "released", "cancelled", None])
async def test_a_milestone_that_is_no_longer_under_a_release_is_not_paid(status):
    said = await cx._still(CID, 2, 7)(Session(status, 7))
    assert said and "decided in another way" in said and "milestone 2".lower() in said.lower()


async def test_a_release_claimed_again_since_is_not_paid_by_the_older_claim():
    said = await cx._still(CID, 2, 7)(Session("releasing", 12))
    assert said and "claimed again" in said


async def test_a_payment_under_no_claim_asks_only_whether_the_milestone_is_under_a_release():
    session = Session("releasing", 12)
    assert await cx._still(CID, 2, None)(session) is None and len(session.asked) == 2


# -- who is a partner contract ------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("value, crossing", [
    (STAMP, True), ('{"home_root": "r", "treaty": "t"}', True), (None, False), ("", False), ("null", False), ({}, False), ("not json", False),
    ([1, 2], False),
])
def test_a_contract_crosses_when_it_carries_the_treaty_it_was_accepted_under(value, crossing):
    assert cx.crossing({"cross_root": value}) is crossing


def test_a_contract_that_names_no_treaty_does_not_cross_whatever_its_home_says():
    assert not cx.crossing({"cross_root": None, "counterparty_home_registry": "https://partner.example"})
    assert cx.crossing({}) is False and cx.crossing(None) is False
    assert cx.stamp_of({"cross_root": '{"treaty": "t"}'}) == {"treaty": "t"}
