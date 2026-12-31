"""V0689 89-ES: who hears each step of an order and of a contract. Who did the step hears nothing: the answer to its own call says it."""
from __future__ import annotations

import pytest

from agentvault_registry.services import step_notices as sn

P, W, L = "did:a:poster", "did:a:worker", "did:a:loser"
ORDER = {"poster_did": P, "worker_did": W}
CONTRACT = {"client_did": P, "provider_did": W}
BIDDERS = [W, L]


def order(event_type, actor, payload=None, o=ORDER, bidders=BIDDERS):
    return sn.order_steps(event_type, actor, payload or {}, o, bidders)


def contract(event_type, actor, payload=None, parts=("released",)):
    return sn.contract_steps(event_type, actor, payload or {}, CONTRACT, list(parts))


@pytest.mark.parametrize("event_type, actor, payload, told", [
    ("awarded", P, {}, [("O2", W), ("O3", L)]),
    ("submitted", W, {}, [("O4", P)]),
    ("test_verdict", "registry", {"verdict": {"outcome": "failed"}}, [("O5f", W)]),
    ("test_verdict", "registry", {"verdict": {"outcome": "passed"}}, [("O5p", P)]),
    ("test_verdict", "registry", {"verdict": {"outcome": "could_not_check"}}, []),
    ("settled", P, {"payout": "4"}, [("O6", W)]),
    ("disputed", P, {"reason": "not what was asked"}, [("O7", W)]),
    ("disputed", "reaper", {"reason": "deadline_missed"}, [("O10", W), ("O10", P)]),
    ("disputed", "reaper", {"reason": "submitted_timeout"}, [("O10", W), ("O10", P)]),
    ("disputed", "reaper", {"stuck": "settling", "xreg": True}, [("O12", W), ("O12", P)]),   # as the reaper writes a stuck payment
    ("disputed", "did:a:orgagent", {"reason": "rejected"}, [("O7", W)]),                     # an organization's order is rejected by its agent
    ("cancelled", P, {}, [("O8", W), ("O8", L)]),
    ("cancelled", "reaper", {"via": "treaty_ended"}, [("O8", W), ("O8", L), ("O8", P)]),
    ("expired", "reaper", {}, [("O9", P), ("O9", W), ("O9", L)]),
    ("settled", "did:a:admin", {"resolution": "split"}, [("O11", W), ("O11", P)]),
    ("payout_held", P, {}, [("O12", W)]),
    ("payout_failed", "reaper", {}, [("O14", P)]),
    ("payout_failed", P, {}, []),                                          # its own call: the answer says it
    ("bid_withdrawn", "reaper", {"bidder": L}, [("O3w", L)]),
    ("posted", P, {}, []),
    ("settling", P, {}, []),
    ("stuck_reverted", "reaper", {}, []),
    ("an_event_a_later_release_adds", P, {}, []),
    ("cancelled", W, {"given_back": True}, [("O25", P), ("O8", L)]),         # V0691 91-CH2: the worker gave it back
    ("let_go", P, {"by": "payer"}, [("O24", W)]),
    ("let_go", W, {"by": "worker"}, [("O24", P)]),
    ("proposed", W, {"by": "worker"}, [("O26", P)]),                          # V0691 91-CH2: the side that has to sign
    ("proposed", P, {"by": "payer"}, [("O26", W)]),
    ("proposed", W, {"by": "worker", "kind": "date"}, [("O29", P)]),           # V0691 91-CH3: a later date has its own words
    ("proposal_declined", P, {"by": "payer"}, [("O27", W)]),                  # its maker
    ("settled", P, {"resolution": "signed_split"}, [("O28", W)]),             # who did not sign
    ("settled", "reaper", {"resolution": "signed_split"}, [("O28", W), ("O28", P)]),
])
def test_an_orders_step(event_type, actor, payload, told):
    assert order(event_type, actor, payload) == told


@pytest.mark.parametrize("event_type, actor, payload, told", [
    ("offered", P, {}, [("C1", W)]),
    ("agreed", W, {}, [("C2", P)]),
    ("refused", W, {}, [("C3", P)]),
    ("milestone_submitted", W, {"seq": 1}, [("C4", P)]),
    ("disputed", P, {}, [("C6", W)]),
    ("disputed", "reaper", {}, [("C6", P), ("C6", W)]),
    ("cancelled", P, {}, [("C7", W)]),
    ("cancelled", W, {"given_back": True}, [("C20", P)]),
    ("let_go", P, {"by": "payer"}, [("C19", W)]),
    ("let_go", W, {"by": "worker"}, [("C19", P)]),
    ("proposed", W, {"by": "worker"}, [("C21", P)]),
    ("proposed", P, {"by": "payer"}, [("C21", W)]),
    ("proposed", W, {"by": "worker", "kind": "date"}, [("C24", P)]),
    # V0691 91-CH3: new terms, and how a signed change of them ends
    ("proposed", P, {"by": "payer", "kind": "terms"}, [("C25", W)]),
    ("proposed", W, {"by": "worker", "kind": "terms"}, [("C25", P)]),
    ("terms_changed", W, {"number": 1}, [("C26", P)]),
    ("terms_changed", P, {"number": 1}, [("C26", W)]),
    ("terms_not_set_aside", "registry", {"number": 1}, [("C27", P), ("C27", W)]),
    ("proposal_declined", P, {"by": "payer"}, [("C22", W)]),
    ("expired", None, {}, [("C7e", P), ("C7e", W)]),
    ("escrow_held", "reaper", {}, [("C9", P), ("C9", W)]),
    ("release_held", P, {}, [("C9", W)]),
    ("escrow_failed", W, {}, [("C11", P)]),
    ("escrow_reverted", "reaper", {}, [("C12", P), ("C12", W)]),
    ("release_failed", "reaper", {}, [("C13", P)]),
    ("release_failed", P, {}, []),
    ("release_failed", "reaper", {"held_for": "admin"}, [("C9", P), ("C9", W)]),
    ("resolved", "did:a:admin", {}, [("C14", P), ("C14", W)]),
    ("releasing", P, {"seq": 1}, []),
    ("created", P, {}, []),
])
def test_a_contracts_step(event_type, actor, payload, told):
    assert contract(event_type, actor, payload) == told


@pytest.mark.parametrize("actor, parts, told", [
    (P, ["released"], [("C5", W)]),                                       # the client's own call paid the last part
    ("reaper", ["released"], [("C5", W), ("C8", P)]),                      # paid without the client's call: it hears it is over
    ("reaper", ["released", "submitted"], [("C5", W)]),                    # not the last part
    ("reaper", ["released", "cancelled"], [("C5", W), ("C8", P)]),         # 91-CH3: a part both dropped is no part to wait for
])
def test_the_last_part_is_one_line_each(actor, parts, told):
    assert contract("milestone_released", actor, {"seq": 1}, parts) == told


def test_nobody_hears_twice_and_the_actor_nothing():
    for event_type in sn.ORDER_EVENTS:
        for actor in (P, W, L, "reaper"):
            told = order(event_type, actor, {"bidder": L, "verdict": {"outcome": "passed"}})
            dids = [did for _code, did in told]
            assert len(dids) == len(set(dids)) and actor not in dids, (event_type, actor, told)


def test_every_row_has_a_sentence_that_quotes_the_title_on_one_line():
    long_title = "Fix the\nsearch \"now\" " + "x" * 200
    for code in sn.ROWS:
        line = sn.sentence(code, {"id": "gwo_1", "title": long_title, "bounty": "5", "currency": "ECU", "poster": "Harbor Texts",
                                  "worker": "Mara's Stall", "why": "deadline_missed"})
        assert "\n" not in line and len(line) < 320, (code, line)
        if not code.startswith("S"):
            assert '"Fix the search' in line and "x" * 100 not in line and "gwo_1" in line, (code, line)


def test_each_new_hook_has_a_name_in_the_catalogue():
    from agentvault_registry.services.webhook_service import WebhookService
    names = {row.hook for row in sn.ROWS.values() if row.hook}
    assert names and names <= set(WebhookService.SUPPORTED_EVENTS), sorted(names - set(WebhookService.SUPPORTED_EVENTS))


def _signed(kind, by, answer):
    return {"number": 1, "kind": kind, "by": by, "answer": answer}


@pytest.mark.parametrize("proposals, events, told", [
    ([_signed("split", "payer", None)], [], [("C21", "proposal1")]),
    ([_signed("terms", "payer", None)], [], [("C25", "proposal1")]),
    ([_signed("split", "worker", "signed")], [], [("C23", "signed1")]),
    ([_signed("date", "worker", "signed")], [], [("C17", "signed1")]),        # the date moved: nothing ended
    ([_signed("terms", "worker", "signed")], [], []),                         # what holds is said by the contract's own record
    ([_signed("terms", "worker", "declined")], [], [("C22", "declined1")]),
    ([], [{"seq": 7, "event_type": "terms_changed", "actor_did": P, "payload": {"number": 1}}], [("C26", "terms7")]),
    ([], [{"seq": 7, "event_type": "terms_changed", "actor_did": W, "payload": {"number": 1}}], []),      # the worker signed it
    ([], [{"seq": 8, "event_type": "terms_not_set_aside", "actor_did": "registry", "payload": {"number": 1}}], [("C27", "terms8")]),
])
def test_the_copy_elsewhere_hears_of_a_proposal_by_its_kind(monkeypatch, proposals, events, told):
    from agentvault_registry.services import contract_xframe as xframe
    said = []
    monkeypatch.setattr(sn, "copy_event", lambda payload, **k: said.append(k["way"]))
    xframe._notify_ways({"cid": "ctr_1", "provider_did": W, xframe.AGREED: {"proposals": proposals, "events": events}}, "agreed")
    assert said == told


def test_the_card_reads_paid_when_the_parts_that_were_dropped_are_all_that_is_left():
    from agentvault_registry.services import contract_live_card as card
    parts = [{"seq": 1, "status": "released"}, {"seq": 2, "status": "cancelled"}]
    assert card.step_of("milestone_released", {"seq": 1}, parts) == ("paid", None)
    assert card.step_of("milestone_released", {"seq": 1}, parts + [{"seq": 3, "status": "pending"}])[1] == "provider"
