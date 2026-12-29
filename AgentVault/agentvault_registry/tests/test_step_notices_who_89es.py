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
