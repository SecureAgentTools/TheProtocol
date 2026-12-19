"""V0686 86-LS and 86-LS2: the landing page's rule shows the agents that settled Guild work, and a session's agent among them.

The rule (services/landing_selection.py) took, in discover's proven order, one agent per developer and passed over every
card that declares a session; the landing page then showed one agent where the sessions' verified work was the real
record. Now the rule orders its candidates first by the Guild orders the agent settled as the worker in the last 30 days
(most first; work for its own organization counts: this is a showcase, not a reputation score) and then by discover's
proven order as before; a session's agent is a candidate like any other. This file is the pure half: pick() with today's
shape. The statement that reads the counts is held by test_landing_selection_route_v0685.py (its text) and by
test_landing_selection_settled_v0686ls_db.py (a real PostgreSQL).

RED on 2a02dd048 (V0685 as released): pick() ignored the count and skipped the session agent, and the module's
constants for the count did not exist. The controls (named in each test) pass there.
"""
import pytest

from agentvault_registry.services import landing_selection as ls

SESSION_CARD = {"skills": [{"id": "coordinate", "tags": ["coordinate", "pilot", "session"]}]}
SERVICE_CARD = {"skills": [{"id": "weather", "tags": ["weather"]}]}
S1, S2, L1, L2, L3, L4, L5 = (f"did:theprotocol:eu.example:{x}" for x in ("s1", "s2", "l1", "l2", "l3", "l4", "l5"))


def row(did, dev, settled=None, local=True, card=None):
    out = {"agent_did": did, "developer_id": dev, "is_local": local, "card_data": card or SERVICE_CARD}
    if settled is not None:
        out["settled_30d"] = settled
    return out


# ---- today's shape ----

def test_a_session_agent_with_settled_work_ranks_above_a_live_agent_with_none():
    # discover's proven order puts the live agent with no record first; the session agent settled work for its own firm
    cands = [row(L1, 1, 0), row(L2, 2, 0), row(S1, 3, 464, card=SESSION_CARD)]
    assert ls.pick([], cands) == [S1, L1, L2]


def test_one_per_developer_still_holds_and_the_better_record_is_the_one_shown():
    # a developer with two agents shows the one with more settled orders, not the one the proven order met first
    cands = [row(L1, 1, 1), row(L2, 1, 5), row(L3, 2, 0)]
    assert ls.pick([], cands) == [L2, L3]
    # a session's two agents of one developer: one place
    assert ls.pick([], [row(S1, 9, 8, card=SESSION_CARD), row(S2, 9, 7, card=SESSION_CARD), row(L1, 2, 0)]) == [S1, L1]


def test_the_most_settled_first_then_the_proven_order_between_equals():
    cands = [row(L1, 1, 2), row(L2, 2, 0), row(L3, 3, 2), row(L4, 4, 7), row(L5, 5, 0)]
    # L4 (7), then L1 and L3 (2 each) in the order the rows came, then L2 and L5 (none) in the order they came
    assert ls.pick([], cands) == [L4, L1, L3, L2, L5]


def test_the_pins_still_come_first_whatever_their_count():
    pins = [row(L5, 5, 0), row(L1, 1, 0)]
    cands = [row(S1, 3, 99, card=SESSION_CARD), row(L2, 2, 4), row(L3, 4, 1)]
    assert ls.pick(pins, cands) == [L5, L1, S1, L2, L3]


def test_a_pin_is_not_taken_twice_by_the_rule_and_its_developer_is_used_up():
    pins = [row(L1, 1, 0)]
    cands = [row(L1, 1, 9), row(L2, 1, 8), row(L3, 2, 1)]
    assert ls.pick(pins, cands) == [L1, L3]


def test_the_rule_still_takes_only_this_registrys_agents_with_a_developer():
    cands = [row(L1, None, 9), row(L2, 5, 8, local=False), row(L3, 6, 0)]
    assert ls.pick([], cands) == [L3]


# ---- what a row may say ----

@pytest.mark.parametrize("value", [None, -3, 0, "5", 2.5, True, [], {}])
def test_a_count_that_is_not_a_whole_number_above_zero_reads_as_none(value):
    assert ls.settled_of({"settled_30d": value}) == 0
    # and so it does not outrank a row that states none: the proven order decides
    assert ls.pick([], [row(L1, 1, value), row(L2, 2, 0)]) == [L1, L2]


def test_a_row_without_the_count_reads_as_none_and_a_count_of_one_outranks_it():
    assert ls.settled_of({}) == 0 and ls.settled_of({"settled_30d": 3}) == 3
    assert ls.pick([], [row(L1, 1), row(L2, 2, 1)]) == [L2, L1]


def test_the_selection_still_stops_at_its_size():
    cands = [row(f"did:theprotocol:eu.example:r{i}", i, i) for i in range(10)]
    got = ls.pick([], cands)
    assert len(got) == ls.SIZE == 6
    assert got == [cands[i]["agent_did"] for i in (9, 8, 7, 6, 5, 4)]


# ---- what the module says about its rule ----

def test_the_window_and_the_column_are_named_once_in_the_module():
    assert ls.SETTLED_DAYS == 30 and ls.SETTLED_COLUMN == "settled_30d"
    assert ls.SETTLED_COLUMN in ls.SETTLED_SELECT_SQL
    # the count is the worker's, of settled orders, inside the window
    assert "worker_did" in ls.SETTLED_JOIN_SQL and "status = 'settled'" in ls.SETTLED_JOIN_SQL
    assert "settled_at >= now() - make_interval(days => :landing_days)" in ls.SETTLED_JOIN_SQL
    assert "poster_did" not in ls.SETTLED_JOIN_SQL


def test_the_modules_own_text_states_the_new_rule_and_not_the_old_one():
    doc = " ".join(ls.__doc__.split())   # the text wraps at the margin
    assert "a session's agent is a candidate like any other" in doc
    assert "settled the most Guild orders as the worker" in doc
    assert "never a session agent" not in doc and "declares no session" not in doc.lower()
