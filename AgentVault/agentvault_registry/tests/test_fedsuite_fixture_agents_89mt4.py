"""89-MT4: the federation suite's seven rows about its two long-running fixture agents find them over the registry's own
search. No docker is asked, so a frame shaped like production (no Docker socket) measures them."""
from __future__ import annotations

import asyncio
import inspect
from typing import Any, Dict, List

import pytest

from agentvault_registry.api_tests.federation_suite import rig as R
from agentvault_registry.api_tests.federation_suite.tests import test_agent_card_lifecycle as CARDS

ROWS = [("A", CARDS.test_fed_test_agent_a_onboarded), ("B", CARDS.test_fed_test_agent_b_onboarded),
        ("A", CARDS.test_fed_test_agent_a_visible_alpha), ("B", CARDS.test_fed_test_agent_b_visible_delta),
        ("A", CARDS.test_fed_test_agent_a_ironhand), ("B", CARDS.test_fed_test_agent_b_ironhand),
        ("A", CARDS.test_fed_test_agent_a_card_populated)]
IDS = [fn.__name__ for _side, fn in ROWS]


def _agent(side: str, did: str, **over: Any) -> Dict[str, Any]:
    return {"name": R.FED_AGENT_NAMES[side], "did": did, **over}


class _Rig:
    """The registry as the rows ask it: its search, the agent's card and the mTLS identities."""

    def __init__(self, found: Any):
        self.found, self.calls = found, []

    def mcp(self, label: str):
        rig = self

        class _Mcp:
            async def call(self, tool, arguments=None):
                rig.calls.append((label, tool, arguments))
                if tool == "discoverAgents":
                    return rig.found
                if tool == "getAgentByDID":
                    return {"did": arguments["did"], "card_data": {"name": R.FED_AGENT_NAMES["A"], "url": "http://x"}}
                return {"response": {"enrolled": [{"agent_did": d["did"], "spiffe_id": "spiffe://x"}
                                                  for d in rig.found["agents"]]}}
        return _Mcp()

    async def assert_within(self, *, budget_sec, predicate, description, capture_state=None, **_k):
        ok = await predicate()
        return R.AssertionResult(passed=bool(ok), description=description, budget_sec=budget_sec, elapsed_sec=0.0,
                                 polling_attempts=1, last_state=capture_state() if capture_state else None)


@pytest.fixture(autouse=True)
def undeclared(monkeypatch):
    for side in "AB":
        monkeypatch.delenv(f"API_TEST_FED_AGENT_{side}", raising=False)


@pytest.mark.parametrize("side,row", ROWS, ids=IDS)
def test_each_row_is_measured_over_the_search_without_docker(monkeypatch, side, row):
    monkeypatch.setattr(R, "container_exists_and_runs", lambda name: pytest.fail("docker was asked"))
    rig = _Rig({"agents": [_agent(side, f"did:theprotocol:{side}-fixture")]})
    res = asyncio.run(row(rig))
    assert res.passed, res
    assert rig.calls[0] == (f"sandbox-{side}", "discoverAgents", {"query": R.FED_AGENT_NAMES[side], "limit": 50})


@pytest.mark.parametrize("side,row", ROWS, ids=IDS)
def test_each_row_is_red_where_a_declared_agent_is_not_registered(monkeypatch, side, row):
    monkeypatch.setenv(f"API_TEST_FED_AGENT_{side}", "a-declared-agent")
    res = asyncio.run(row(_Rig({"agents": []})))
    assert not res.passed, res


@pytest.mark.parametrize("side,row", ROWS, ids=IDS)
def test_each_row_is_a_named_precondition_where_the_tier_has_none(side, row):
    with pytest.raises(R.PreconditionUnmet) as e:
        asyncio.run(row(_Rig({"agents": []})))
    assert "declares no fixture agent" in str(e.value) and f"sandbox-{side}" in str(e.value)


def test_the_newest_local_agent_of_exactly_that_name_is_taken():
    found = {"agents": [_agent("A", "did:other", name="Federation Test Agent (a) copy"),
                        _agent("A", "did:newest"), _agent("A", "did:older"),
                        _agent("A", "did:mirror", federated=True)]}
    assert asyncio.run(R.registered_fixture_agent(_Rig(found), "A")) == "did:newest"
    with pytest.raises(R.PreconditionUnmet):
        asyncio.run(R.registered_fixture_agent(_Rig({"agents": [_agent("A", "did:mirror", federated=True)]}), "A"))


@pytest.mark.parametrize("answer", [{"error": "boom"}, {}, "text", None])
def test_a_search_that_answers_no_list_is_a_failure_not_an_absent_agent(answer):
    with pytest.raises(RuntimeError, match="answered no list of agents"):
        asyncio.run(R.registered_fixture_agent(_Rig(answer), "A"))


def test_the_module_asks_docker_nothing():
    src = inspect.getsource(CARDS)
    assert "exec_in_container" not in src and "container_exists_and_runs" not in src
