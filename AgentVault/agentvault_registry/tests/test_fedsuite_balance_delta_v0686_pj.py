"""V0686 86-PJ point 4 (order gwo_1c4a4be14e79e860e5ba6288): the pair proof's `agent_balance_delta_projection_matches_ledger`
cannot pass on nothing to compare.

It used to take the projection's biggest non-seed balances and compare each with the ledger; every way of coming up empty
(the projection read refused or an empty list, no ledger answer for the sample, nobody to compare on a fresh pair) returned
True, so the row read "passed" over zero comparisons. It now makes one agent, funds it from the treasury through the normal
funding rail, waits for the projection to list it, compares the two liquid balances, gives the units back and retires the
agent. A comparison that cannot be made FAILS and says why (nothing to compare / projection drift); only a frame that cannot
make or fund the agent is NOT MEASURED.

The rig here answers from a script, one answer per (label, tool), recording every call.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Tuple

import pytest

from agentvault_registry.api_tests.federation_suite import decorator
from agentvault_registry.api_tests.federation_suite.rig import AssertionResult, PreconditionUnmet
from agentvault_registry.api_tests.federation_suite.tests import test_eventstore_balance_consistency as T

DID = "did:theprotocol:0f0e0d0c-aaaa-bbbb-cccc-0123456789ab"
OTHER = "did:theprotocol:11111111-2222-3333-4444-555555555555"


class _Client:
    def __init__(self, label: str, rig: "_Rig"):
        self.label, self.rig = label, rig

    async def call(self, tool: str, args: Optional[Dict[str, Any]] = None, timeout: int = 60):
        args = args or {}
        self.rig.calls.append((self.label, tool, dict(args)))
        answer = self.rig.answers.get((self.label, tool), {"ok": True})
        if callable(answer):
            answer = answer(self.rig, args)
        if isinstance(answer, Exception):
            raise answer
        return answer


class _Rig:
    """Answers from a script; `assert_within` polls the predicate `attempts` times without sleeping."""

    def __init__(self, answers: Dict[Tuple[str, str], Any], attempts: int = 3):
        self.answers, self.calls, self.attempts = answers, [], attempts
        self.polls = 0

    def mcp(self, label: str) -> _Client:
        return _Client(label, self)

    async def assert_within(self, *, budget_sec, predicate, description, poll_interval_sec=1.0, capture_state=None):
        for n in range(1, self.attempts + 1):
            self.polls = n
            if await predicate():
                return AssertionResult(passed=True, description=description, budget_sec=budget_sec, elapsed_sec=0.0,
                                       polling_attempts=n, last_state=capture_state() if capture_state else None)
        return AssertionResult(passed=False, description=description, budget_sec=budget_sec, elapsed_sec=budget_sec,
                               polling_attempts=self.attempts, last_state=capture_state() if capture_state else None,
                               failure_detail="the predicate never returned True")

    def tools(self) -> List[Tuple[str, str]]:
        return [(label, tool) for label, tool, _ in self.calls]


def _fund_ok(_rig, _args):
    return {"status_code": 200, "response": {"ok": True}}


def _ledger(balance: Any = "25.0", error: str = "") -> Callable:
    def answer(_rig, _args):
        entry: Dict[str, Any] = {"balance": balance}
        if error:
            entry["error"] = error
        return {"balances": {DID: entry}}
    return answer


def _projection(entries: List[Dict[str, Any]]) -> Dict[str, Any]:
    return {"agents": entries}


def _row(did: str = DID, liquid: Any = "25.0") -> Dict[str, Any]:
    return {"agent_did": did, "liquid_balance": liquid, "staked_balance": "0"}


def _script(over: Optional[Dict[Tuple[str, str], Any]] = None) -> Dict[Tuple[str, str], Any]:
    base: Dict[Tuple[str, str], Any] = {
        ("sandbox-A", "createAgent"): {"did": DID, "client_id": "c", "client_secret": "s"},
        ("sandbox-A-admin", "adminRequest"): _fund_ok,
        ("sandbox-A", "getBatchAgentBalances"): _ledger("25.0"),
        ("sandbox-A-admin", "getEventStoreBalances"): _projection([_row(OTHER, "999"), _row()]),
        ("sandbox-A-admin", "tegTreasuryReceive"): {"status_code": 200, "response": {"ok": True}},
        ("sandbox-A", "deleteMyAgentByDev"): {"ok": True},
    }
    base.update(over or {})
    return base


def _fund_call(rig: _Rig) -> Dict[str, Any]:
    (args,) = [a for label, tool, a in rig.calls if tool == "adminRequest" and a.get("method") == "POST"]
    return args


# ------------------------------------------------------------------------------------------------ the pass
async def test_a_matching_projection_passes_and_the_units_go_back():
    rig = _Rig(_script())
    res = await T.test_agent_balance_delta(rig)
    assert res.passed is True, res.failure_detail
    assert res.last_state["compared"] == 1 and res.last_state["ledger_liquid"] == "25.0"
    assert res.last_state["projection_liquid"] == "25.0" and res.last_state["returned"] == "all"
    receive = [a for label, tool, a in rig.calls if tool == "tegTreasuryReceive"]
    assert len(receive) == 1 and receive[0]["source_agent_did"] == DID and receive[0]["amount"] == "25.0"
    assert rig.tools()[-1] == ("sandbox-A", "deleteMyAgentByDev")


async def test_the_agent_is_made_then_funded_through_the_normal_rail_then_compared_then_retired():
    rig = _Rig(_script())
    await T.test_agent_balance_delta(rig)
    tools = rig.tools()
    assert tools[0] == ("sandbox-A", "createAgent")
    fund = _fund_call(rig)
    assert fund["endpoint"] == "/api/v1/teg/treasury/fund-agent"
    assert fund["body"]["target_agent_did"] == DID and fund["body"]["amount"] == T._OWN_FUND
    assert tools.index(("sandbox-A-admin", "adminRequest")) < tools.index(("sandbox-A-admin", "getEventStoreBalances"))
    assert tools.index(("sandbox-A-admin", "getEventStoreBalances")) < tools.index(("sandbox-A-admin", "tegTreasuryReceive"))
    assert tools.index(("sandbox-A-admin", "tegTreasuryReceive")) < tools.index(("sandbox-A", "deleteMyAgentByDev"))


async def test_a_projection_that_lists_the_agent_a_poll_late_still_passes():
    reads = {"n": 0}

    def projection(_rig, _args):
        reads["n"] += 1
        return _projection([_row(OTHER, "999")] if reads["n"] < 2 else [_row(OTHER, "999"), _row()])
    rig = _Rig(_script({("sandbox-A-admin", "getEventStoreBalances"): projection}))
    res = await T.test_agent_balance_delta(rig)
    assert res.passed is True and res.polling_attempts == 2


async def test_a_pass_carries_no_nothing_flag():
    res = await T.test_agent_balance_delta(_Rig(_script()))
    assert res.passed is True and decorator.measured_nothing(res.last_state) == []


# ------------------------------------------------------------------------------------------------ nothing to compare fails
async def test_a_projection_that_never_lists_the_agent_fails_and_says_so():
    rig = _Rig(_script({("sandbox-A-admin", "getEventStoreBalances"): _projection([_row(OTHER, "999")])}))
    res = await T.test_agent_balance_delta(rig)
    assert res.passed is False
    assert res.failure_detail.startswith("nothing to compare: the projection lists 1 agents, not this one")
    assert "compared" not in res.last_state


async def test_an_empty_projection_list_fails_it_is_not_a_store_with_nothing_to_judge():
    res = await T.test_agent_balance_delta(_Rig(_script({("sandbox-A-admin", "getEventStoreBalances"): _projection([])})))
    assert res.passed is False and "the projection lists 0 agents, not this one" in res.failure_detail


@pytest.mark.parametrize("answer", [
    {"_text": "The EventStore could not be reached (ConnectError)"},
    {"status_code": 502, "response": {"detail": "The EventStore answered HTTP 500"}},
    "no route",
    RuntimeError("the call timed out"),
    {"unrelated": True},
])
async def test_a_projection_read_that_fails_every_time_fails_and_is_never_a_silent_pass(answer):
    rig = _Rig(_script({("sandbox-A-admin", "getEventStoreBalances"): answer}))
    res = await T.test_agent_balance_delta(rig)
    assert res.passed is False, "the old test returned True on any of these (state['silent'])"
    assert res.failure_detail.startswith("nothing to compare: ")
    assert "silent" not in res.last_state


@pytest.mark.parametrize("ledger,words", [
    (_ledger("0.0", error="Agent not found or not authorized"), "the ledger read said: Agent not found or not authorized"),
    (_ledger("0"), "the ledger reads 0 for an agent the treasury funded with 25.0"),
    (_ledger("not-a-number"), "the ledger balance is not a number"),
    ({"balances": {}}, "the ledger read gave no entry for the agent"),
    ({"_text": "TEG timeout"}, "the ledger read gave no entry for the agent (TEG timeout"),
])
async def test_a_ledger_that_cannot_be_read_or_reads_nothing_for_a_funded_agent_fails(ledger, words):
    rig = _Rig(_script({("sandbox-A", "getBatchAgentBalances"): ledger}))
    res = await T.test_agent_balance_delta(rig)
    assert res.passed is False
    assert res.failure_detail.startswith("nothing to compare: ") and words in res.failure_detail, res.failure_detail


# ------------------------------------------------------------------------------------------------ drift fails
async def test_a_projection_apart_from_the_ledger_fails_with_both_numbers():
    rig = _Rig(_script({("sandbox-A-admin", "getEventStoreBalances"): _projection([_row(DID, "0.0")])}))
    res = await T.test_agent_balance_delta(rig)
    assert res.passed is False
    assert res.failure_detail.startswith("projection drift: the projection reads 0.0 and the ledger 25.0 (apart by 25.0)")
    assert res.last_state["compared"] == 1 and res.last_state["delta"] == "25.0"


async def test_the_tolerance_is_a_cent_and_no_more():
    ok = await T.test_agent_balance_delta(_Rig(_script({
        ("sandbox-A-admin", "getEventStoreBalances"): _projection([_row(DID, "25.009")])})))
    assert ok.passed is True
    bad = await T.test_agent_balance_delta(_Rig(_script({
        ("sandbox-A-admin", "getEventStoreBalances"): _projection([_row(DID, "25.02")])})))
    assert bad.passed is False and "projection drift" in bad.failure_detail


# ------------------------------------------------------------------------------------------------ not measured, and the close
async def test_a_refused_fund_is_not_measured_and_the_agent_is_still_retired():
    rig = _Rig(_script({("sandbox-A-admin", "adminRequest"): {"status_code": 403, "response": {"detail": "no admin flag"}}}))
    with pytest.raises(PreconditionUnmet, match="403"):
        await T.test_agent_balance_delta(rig)
    assert ("sandbox-A", "deleteMyAgentByDev") in rig.tools()
    assert ("sandbox-A-admin", "getEventStoreBalances") not in rig.tools(), "nothing was compared"


@pytest.mark.parametrize("answer", [
    {"_text": "createAgent refused: quota"}, {"error": "agent quota reached"}, {"client_id": "c"},
    {"status_code": 500, "response": {"detail": "boom"}},
])
async def test_an_agent_that_cannot_be_made_is_not_measured_and_nothing_is_funded(answer):
    rig = _Rig(_script({("sandbox-A", "createAgent"): answer}))
    with pytest.raises(PreconditionUnmet):
        await T.test_agent_balance_delta(rig)
    assert ("sandbox-A-admin", "adminRequest") not in rig.tools()


async def test_a_return_the_treasury_refuses_is_said_and_never_a_verdict():
    rig = _Rig(_script({("sandbox-A-admin", "tegTreasuryReceive"): {"status_code": 400, "response": {"detail": "insufficient"}}}))
    res = await T.test_agent_balance_delta(rig)
    assert res.passed is True
    assert "25.0 held, not returned" in res.last_state["returned"]


async def test_the_agent_is_retired_even_when_the_comparison_fails():
    rig = _Rig(_script({("sandbox-A-admin", "getEventStoreBalances"): {"_text": "down"}}))
    res = await T.test_agent_balance_delta(rig)
    assert res.passed is False
    assert rig.tools()[-2:] == [("sandbox-A-admin", "tegTreasuryReceive"), ("sandbox-A", "deleteMyAgentByDev")]


async def test_the_decorator_names_what_the_row_needs():
    meta = getattr(T.test_agent_balance_delta, "__federation_test__", None) or {}
    src = open(T.__file__).read()
    assert 'requires=["sandbox-A-admin", "sandbox-A"]' in src
    assert "state[\"silent\"]" not in src.split("def test_agent_balance_delta")[1]
    assert "no comparable (non-seed) agents" not in src and "ledger balances unavailable for sample" not in src
    assert meta is not None
