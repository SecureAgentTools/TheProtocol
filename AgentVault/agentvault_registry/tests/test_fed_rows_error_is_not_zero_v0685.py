"""V0685 85-PR: the federation rows that count agents and registries do not count an error answer as zero.

discoverAgents answers {"error": ..., "agents": [], "total": 0} when its search times out or fails (listFederationRegistries
is read the same way). The row `discover_agents_lists_federated_agents` unwrapped the empty list and said "0 agents" of a
registry it could not read, and a partial answer that carried an error beside some agents counted those agents. An error
answer is a failure: the row names it, in the state its report shows, and the wait for a mirror asks again until its bound
as it does for a call that raised.
"""
from __future__ import annotations

import asyncio

from agentvault_registry.api_tests.federation_suite import rig as R
from agentvault_registry.api_tests.federation_suite.tests.test_pull_sync import (
    test_discover_agents_each_registry as discover_row,
    test_listed_federation_registries as registries_row,
)

OPERATOR_PARENT = {"sandboxalpha": "A", "sandboxdelta": "B"}
TIMED_OUT = {"error": "discoverAgents timed out", "agents": [], "total": 0}


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def time(self):
        return self.now


class Pair:
    """Two parents and their operators; every bonded agent is listed on its operator at once. `operator_answer` may
    replace what an operator's discoverAgents says: it gets (label, args, number of calls so far on that label)."""

    def __init__(self, operator_answer=None, registries_answer=None):
        self.agents = {"A": {"did:a:old": None}, "B": {"did:b:old": None}}
        self.made, self.calls = 0, {}
        self.operator_answer, self.registries_answer = operator_answer, registries_answer

    def client(self, label):
        pair = self

        class Client:
            async def call(self, tool, args=None, **kw):
                args = args or {}
                if tool == "createAgent":
                    side = label.split("-")[1][0]
                    pair.made += 1
                    did = f"did:{side}:subject{pair.made}"
                    pair.agents[side][did] = None
                    return {"did": did}
                if tool == "adminRequest":
                    if args["method"] == "GET":
                        return {"mode": "enforce", "treasury_backstop": True}
                    side = label.split("-")[1][0]
                    pair.agents[side][args["endpoint"].split("/agents/")[1].split("/")[0]] = 1.0
                    return {"status": "locked"}
                if tool == "listFederationRegistries":
                    return pair.registries_answer(label) if pair.registries_answer else {"registries": [{"id": 1}], "total": 1}
                assert tool == "discoverAgents"
                pair.calls[label] = pair.calls.get(label, 0) + 1
                if label in OPERATOR_PARENT and pair.operator_answer:
                    answer = pair.operator_answer(label, args, pair.calls[label], pair)
                    if answer is not None:
                        return answer
                if label in OPERATOR_PARENT:
                    dids = [d for d, at in pair.agents[OPERATOR_PARENT[label]].items() if at is not None]
                else:
                    dids = list(pair.agents[label.split("-")[1]])
                if args.get("query"):
                    dids = [d for d in dids if args["query"] in d]
                return {"agents": [{"did": d} for d in dids]}

        return Client()


def run(monkeypatch, row, pair):
    clock = Clock()

    async def _sleep(seconds):
        clock.now += seconds

    class Rig(R.FederationTestRig):
        def mcp(self, label):
            return pair.client(label)

    monkeypatch.setattr(R, "time", clock)
    monkeypatch.setattr(R.asyncio, "sleep", _sleep)
    monkeypatch.setattr(R, "_BOND_CONFIG", {})
    monkeypatch.setattr(R, "container_exists_and_runs", lambda name: (False, False))
    return asyncio.run(row(Rig()))


def test_a_pair_that_answers_well_passes(monkeypatch):
    assert run(monkeypatch, discover_row, Pair()).passed


def test_a_mirror_wait_that_only_gets_error_answers_reports_the_error_not_zero(monkeypatch):
    result = run(monkeypatch, discover_row, Pair(lambda label, args, n, pair: TIMED_OUT))
    assert not result.passed
    assert "timed out" in result.last_state["error"] and "found" not in result.last_state


def test_the_state_of_the_wait_is_its_last_answer_not_an_earlier_one(monkeypatch):
    other = {"agents": [{"did": "did:x:other"}]}                   # first a listing without the subject, then only errors
    result = run(monkeypatch, discover_row, Pair(lambda label, args, n, pair: other if n == 1 else TIMED_OUT))
    assert not result.passed and "timed out" in result.last_state["error"] and "found" not in result.last_state


def test_an_error_answer_during_the_wait_is_asked_again_like_a_call_that_raised(monkeypatch):
    answer = lambda label, args, n, pair: TIMED_OUT if n <= 3 else None            # noqa: E731
    assert run(monkeypatch, discover_row, Pair(answer)).passed


def test_the_count_names_an_error_answer_where_it_used_to_say_zero(monkeypatch):
    def answer(label, args, n, pair):                          # the mirror wait (a query) is answered, the count (none) is not
        return None if args.get("query") else TIMED_OUT
    result = run(monkeypatch, discover_row, Pair(answer))
    assert not result.passed
    states = result.last_state
    assert states["sandboxalpha"].startswith("error: ") and "timed out" in states["sandboxalpha"]
    assert states["sandboxdelta"].startswith("error: ")
    assert states["sandbox-A"] >= 1 and states["sandbox-B"] >= 1       # the registries that answered are counted


def test_an_error_that_comes_with_agents_does_not_count_them(monkeypatch):
    def answer(label, args, n, pair):
        if args.get("query"):
            return None
        return {"error": "the proven filter failed", "agents": [{"did": "did:x:partial"}], "total": 1}
    result = run(monkeypatch, discover_row, Pair(answer))
    assert not result.passed and result.last_state["sandboxalpha"].startswith("error: ")


def test_an_error_that_is_an_object_is_named_too(monkeypatch):
    answer = lambda label, args, n, pair: {"error": {"code": 500, "message": "search failed"}, "agents": []}   # noqa: E731
    result = run(monkeypatch, discover_row, Pair(answer))
    assert not result.passed and "search failed" in result.last_state["error"]


def test_registries_listed_with_an_error_are_not_counted(monkeypatch):
    def answer(label):
        return {"error": "the federation read failed", "registries": [{"id": 1}], "total": 3}
    result = run(monkeypatch, registries_row, Pair(registries_answer=answer))
    assert not result.passed
    assert result.last_state["sandboxalpha"].startswith("error: ") and "federation read failed" in result.last_state["sandboxdelta"]


def test_an_error_answer_from_the_registries_read_is_named_not_zero(monkeypatch):
    result = run(monkeypatch, registries_row, Pair(registries_answer=lambda label: {"error": "boom", "registries": [], "total": 0}))
    assert not result.passed and result.last_state["sandboxalpha"] == "error: boom"


def test_registries_listed_without_an_error_pass(monkeypatch):
    assert run(monkeypatch, registries_row, Pair()).passed
