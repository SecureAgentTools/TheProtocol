"""The MCP tester's own calls bind to their tools the way the dispatcher binds them (tests/_binds.py).

V0689's pair proof was red on rows whose call never reached the tool: validateFiatPricing without its required note,
getAttestationsAnalytics with a period it does not take, submitDisputeEvidence with an evidence_type it does not take.
The dispatcher refused each as "Invalid params" before the tool ran, and the offline stand-ins had answered all of them.
Here every call the sweep makes, and every call a read row makes, is bound to the real tool first.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from agentvault_registry.api_tests.contracts import earned_ad_reads as reads
from agentvault_registry.api_tests.contracts import earned_ad_reads_net as reads_net
from agentvault_registry.api_tests.contracts import earned_ad_reads_ops as ops
from agentvault_registry.api_tests.contracts.mcp_contracts import MCP_CONTRACTS, get_contract
from tests._binds import bind_problem

ALL_READS = tuple(reads.MONEY + reads.ACCOUNTS + reads_net.FEDERATION + reads_net.WORKERS + reads_net.EVENTS + ops.READS)


def _about_arguments(contract) -> bool:
    """A refusal row that is about the arguments themselves sends them wrong on purpose."""
    words = contract.expect_error_message_contains
    words = " ".join(map(str, words)) if isinstance(words, (list, tuple)) else str(words or "")
    return contract.expect_status != "success" and ("Invalid params" in words or "argument" in words)


def sweep_calls():
    """(tool, arguments, admin) of every call the sweep makes from a contract of its own."""
    for name in sorted(MCP_CONTRACTS):
        contract = get_contract(name)
        if contract is None or contract.skip_reason or _about_arguments(contract):
            continue
        yield name, dict(contract.arguments or {}), contract.tier == "admin"


def test_every_call_the_sweep_makes_binds_to_its_tool():
    calls = list(sweep_calls())
    assert len(calls) > 700, f"only {len(calls)} calls were read: the walk itself is broken"
    wrong = {name: why for name, args, admin in calls if (why := bind_problem(name, args, admin=admin))}
    assert not wrong, wrong


class Anything(dict):
    """A stand-in for a read's first figures: every key reads as another stand-in, and it is never empty."""

    def __bool__(self):
        return True

    def __getitem__(self, key):
        return Anything()

    def get(self, key, default=None):
        return Anything()


def _binding_ctx(seen):
    async def tool(name, args=None):
        why = bind_problem(name, dict(args or {}), admin=True)
        if why:
            seen.append((name, why))
        return Anything()

    async def anything(*a, **k):
        return Anything()

    return SimpleNamespace(tool=tool, route=anything, count=anything, db=anything, bag=SimpleNamespace(), made={})


def test_every_call_a_read_row_makes_binds_to_its_tool():
    wrong, judged = {}, 0
    for read in ALL_READS:
        try:
            args = read.args(Anything())
        except Exception:  # noqa: BLE001: a row whose arguments need real figures is held by its own tests
            continue
        judged += 1
        why = bind_problem(read.tool, args, admin=True)
        if why:
            wrong[read.tool] = why
        if read.lookup is not None:
            seen = []
            try:
                asyncio.run(read.lookup(_binding_ctx(seen), Anything()))
            except Exception:  # noqa: BLE001: the same; what it called before it stopped is still bound
                pass
            wrong.update({f"{read.tool} (its second call {name})": why for name, why in seen})
    assert len(ALL_READS) >= 90 and judged == len(ALL_READS), f"{judged} of {len(ALL_READS)} rows were read"
    assert not wrong, wrong


@pytest.mark.parametrize("tool, args, admin, refused", [
    ("getAttestationsAnalytics", {"period": "all"}, True, "unexpected keyword argument 'period'"),
    ("validateFiatPricing", {"config": {}}, True, "missing a required argument: 'note'"),
    ("submitDisputeEvidence", {"agent_jwt": "j", "dispute_id": "1", "evidence_type": "text", "evidence_data": {}}, False,
     "unexpected keyword argument 'evidence_type'"),
    ("validateFiatPricing", {"config": {}, "note": "a note"}, True, None),
    ("submitDisputeEvidence", {"agent_jwt": "j", "dispute_id": "1", "evidence_data": {}}, False, None),
])
def test_the_rule_is_the_dispatchers(tool, args, admin, refused):
    why = bind_problem(tool, args, admin=admin)
    assert (why is None) if refused is None else (refused in str(why)), why
