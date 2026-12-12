"""V0684 84-PR: the federation row discover_agents_lists_federated_agents waits for the operator's own mirror.

An operator lists only what its parent has listed and bonded. On a fresh pair the parent's bonded agents are mostly
short-lived fixtures, so at the moment of asking the operator can hold about 190 mirrored cards and list none of them
(the V0683 pair proof: sandboxdelta 0 for ten attempts inside the 15 s budget). The row now makes an agent of its own on
each parent and waits, bounded, for each operator to list that agent before counting.

The pair here is that case: the parents hold an unbonded agent each, and a parent's agent reaches its operator
`delay` seconds after it is bonded.
"""
from __future__ import annotations

import asyncio

import pytest

from agentvault_registry.api_tests.federation_suite import rig as R
from agentvault_registry.api_tests.federation_suite.tests.test_pull_sync import (
    test_discover_agents_each_registry as row,
)

OPERATOR_PARENT = {"sandboxalpha": "A", "sandboxdelta": "B"}


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def time(self):
        return self.now


class Pair:
    """Two parents and their operators, mirroring only bonded agents, `delay` seconds after the bond."""

    def __init__(self, clock, delay, other_mirrored=False):
        self.clock, self.delay, self.other_mirrored = clock, delay, other_mirrored
        self.agents = {"A": {"did:a:old": None}, "B": {"did:b:old": None}}      # did -> bonded at (None = not)
        self.made = 0

    def listed_on_operator(self, side):
        return [d for d, at in self.agents[side].items() if at is not None and self.clock.now - at >= self.delay]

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
                    did = args["endpoint"].split("/agents/")[1].split("/")[0]
                    pair.agents[side][did] = pair.clock.now
                    return {"status": "locked"}
                assert tool == "discoverAgents"
                if label in OPERATOR_PARENT:
                    side = OPERATOR_PARENT[label]
                    dids = pair.listed_on_operator(side) + (["did:x:other"] if pair.other_mirrored else [])
                else:
                    dids = list(pair.agents[label.split("-")[1]])
                if args.get("query"):                      # a text search may answer with more than the one asked
                    dids = [d for d in dids if args["query"] in d or d == "did:x:other"]
                return {"agents": [{"did": d} for d in dids]}

        return Client()


def run(monkeypatch, delay, other_mirrored=False):
    clock = Clock()
    pair = Pair(clock, delay, other_mirrored)

    async def _sleep(seconds):
        clock.now += seconds

    class Rig(R.FederationTestRig):
        def mcp(self, label):
            return pair.client(label)

    monkeypatch.setattr(R, "time", clock)
    monkeypatch.setattr(R.asyncio, "sleep", _sleep)
    monkeypatch.setattr(R, "_BOND_CONFIG", {})
    monkeypatch.setattr(R, "container_exists_and_runs", lambda name: (False, False))
    return asyncio.run(row(Rig())), pair, clock.now - 1_000_000.0


def test_a_mirror_that_lands_late_is_waited_for(monkeypatch):
    result, pair, waited = run(monkeypatch, delay=24.0)
    assert result.passed, result.failure_detail
    assert pair.made == 2 and 48.0 <= waited < 90.0      # one agent per parent, one wait per operator


def test_a_pair_with_mirrors_already_in_place_is_not_held(monkeypatch):
    result, _pair, waited = run(monkeypatch, delay=0.0)
    assert result.passed and waited < 10.0


def test_a_mirror_that_never_lands_fails_at_the_bound(monkeypatch):
    result, _pair, waited = run(monkeypatch, delay=10_000.0)
    assert not result.passed
    assert "sandboxalpha lists its parent sandbox-A's agent" in result.description
    assert 90.0 <= waited < 100.0


def test_another_listed_mirror_does_not_stand_in_for_the_subject(monkeypatch):
    result, _pair, _waited = run(monkeypatch, delay=10_000.0, other_mirrored=True)
    assert not result.passed and result.last_state["found"] == 1     # it answered, with another agent


@pytest.mark.parametrize("delay", [24.0, 60.0])
def test_each_operator_waits_for_its_own_parents_agent(monkeypatch, delay):
    result, pair, _waited = run(monkeypatch, delay=delay)
    assert result.passed
    assert sorted(len(pair.listed_on_operator(s)) for s in ("A", "B")) == [1, 1]
