"""V0685 85-LA2 (changed by V0686 86-LS): the landing page's own selection (services/landing_selection.py): the frame's
admin pins up to six agents, and a rule fills the rest: this registry's agents, answerable, alive in the last 24 hours
(both read by the discover query), one per developer, the agent with the most Guild orders settled as the worker in
the last 30 days first. A session's agent is a candidate like any other (the V0685 rule skipped it: those tests now
assert the opposite). RED on 43a92ea8f: the module did not exist.
"""
import json

import pytest

from agentvault_registry.services import landing_selection as ls

A, B, C, D, E, F, G = (f"did:theprotocol:eu.example:{x}" for x in "abcdefg")
SESSION_CARD = {"skills": [{"id": "implement", "tags": ["implement", "pilot", "session"]}]}
SERVICE_CARD = {"skills": [{"id": "weather", "tags": ["weather", "forecast"]}]}


def row(did, dev, local=True, card=None, settled=None):
    out = {"agent_did": did, "developer_id": dev, "is_local": local, "card_data": card if card is not None else SERVICE_CARD}
    if settled is not None:
        out["settled_30d"] = settled
    return out


# ---- the pins an admin may set ----

def test_pins_are_up_to_six_agent_dids_in_the_order_given():
    assert ls.clean_pins([B, A]) == ([B, A], [])
    assert ls.clean_pins([f" {A} "]) == ([A], [])
    assert ls.clean_pins([]) == ([], [])
    assert ls.clean_pins([A, B, C, D, E, F]) == ([A, B, C, D, E, F], [])


@pytest.mark.parametrize("value, problem", [
    ([A, B, C, D, E, F, G], "pins: at most 6"),
    (["not-a-did"], "pins[0]: an agent DID"),
    ([A, "did:x:has space"], "pins[1]: an agent DID"),
    ([A, 7], "pins[1]: an agent DID"),
    ([A, A], f"pins[1]: {A} is pinned twice"),
    ("did:x:a", "pins: a list of agent DIDs"),
    (None, "pins: a list of agent DIDs"),
    ({"pins": [A]}, "pins: a list of agent DIDs"),
])
def test_a_pin_list_that_is_not_clean_is_refused_whole(value, problem):
    pins, problems = ls.clean_pins(value)
    assert pins == [] and problem in problems


def test_the_stored_pins_read_back_and_anything_unreadable_reads_as_none():
    assert ls.parse_pins(json.dumps([C, A])) == [C, A]
    for raw in (None, "", "not json", "{}", json.dumps(["x"]), json.dumps([A, B, C, D, E, F, G]), json.dumps([A, A])):
        assert ls.parse_pins(raw) == [], raw


# ---- a session agent ----

def test_a_session_agent_is_taken_like_any_other():
    # V0685 skipped every card with a skill tagged session; the landing page shows the verified work of the sessions too
    assert ls.pick([], [row(A, 1, card=SESSION_CARD), row(B, 2, card=SESSION_CARD), row(C, 3)]) == [A, B, C]
    # and a session agent's developer is used up like any developer's: one per developer holds
    assert ls.pick([], [row(A, 1, card=SESSION_CARD), row(B, 1)]) == [A]


def test_the_module_no_longer_has_a_session_check():
    # nothing else asks the question, so neither the function nor its constant stays behind
    assert not hasattr(ls, "is_session_card") and not hasattr(ls, "SESSION_TAG")


# ---- the selection ----

def test_the_pins_come_first_in_the_admins_order_then_the_rule_fills_the_rest():
    pins = [row(C, 3), row(A, 1)]
    cands = [row(D, 4), row(E, 5), row(F, 6), row(G, 7), row(B, 2)]
    assert ls.pick(pins, cands) == [C, A, D, E, F, G]


def test_the_rule_takes_one_agent_per_developer_in_its_order():
    cands = [row(A, 1), row(B, 1), row(C, 2), row(D, 2), row(E, 3)]
    assert ls.pick([], cands) == [A, C, E]


def test_a_developer_a_pin_shows_is_not_shown_again_by_the_rule():
    assert ls.pick([row(A, 1)], [row(B, 1), row(C, 2)]) == [A, C]


def test_two_pins_of_one_developer_both_show():
    assert ls.pick([row(A, 1), row(B, 1)], [row(C, 1), row(D, 2)]) == [A, B, D]


def test_the_rule_takes_only_this_registrys_agents_with_a_developer():
    cands = [row(A, None), row(B, 5, local=False), row(C, 6)]
    assert ls.pick([], cands) == [C]


def test_a_pinned_agent_is_not_taken_twice_and_a_mirror_may_be_pinned():
    assert ls.pick([row(A, None, local=False)], [row(A, 1), row(B, 2)]) == [A, B]


def test_the_selection_stops_at_its_size():
    cands = [row(f"did:theprotocol:eu.example:{i}", i) for i in range(10)]
    assert len(ls.pick([], cands)) == ls.SIZE == 6
    assert ls.pick([], cands, size=2) == [cands[0]["agent_did"], cands[1]["agent_did"]]
