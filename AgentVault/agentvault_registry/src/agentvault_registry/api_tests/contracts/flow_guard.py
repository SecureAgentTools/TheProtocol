"""89-MT12: one guard where the MCP tester starts a flow.

The tester ships in every registry's image. A flow whose own row says "makes": True makes an account or moves units, so
before such a flow starts, the runner asks the target once per run whether it states "sandbox" (sandbox_stated: the
registry-config's `environment`). Where it does not, the flow is not started, and its row of its own, `flow: <name>`,
says NOT MEASURED with the reason. A flow's other rows are written by the flow alone, so nothing can name them before it
runs; a tool the flow would have measured is judged in the sweep by its own contract, as a tool that no flow names.

Flows that only read run everywhere, as before. A flow that also asks by itself still asks.
Every place that starts a flow goes through start(): the four in test_flow_mcp_lifecycle.py (the public and the admin
lifecycles, and both on a cloud operator) and the pair's last step (earned_ad_pair_last.run_last). That no place calls a
runner past it, and that every flow which makes or moves says so, is held by tests/test_mcp_flow_guard_89mt12.py and
tests/test_mcp_sandbox_stated_89mt10.py.
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, Tuple

from agentvault_registry.api_tests.contracts.earned_agent_public import sandbox_stated
from agentvault_registry.api_tests.contracts.earned_fixtures import unmeasured

MAKES = "makes"                                   # the word in a flow's own row
ROW_PREFIX = "flow: "                             # the row a flow that was not started writes (kept by every sweep)
TIER = "flow"
CONFIG_TOOL = "theprotocol_getPublicRegistryConfig"
NOT_STARTED = "not started: the flow makes an account or moves units, and starts only where the target itself states 'sandbox'"
_ANSWER = "flow_guard_sandbox_stated"             # where the run keeps its one answer (the bag is the run's)


def row_name(flow: Dict[str, Any]) -> str:
    return f"{ROW_PREFIX}{flow.get('name')}"


async def _ask(rpc: Any, parse: Any, bag: Any) -> Tuple[bool, str]:
    try:
        ok, body, code = await rpc(CONFIG_TOOL, {}, jwt=getattr(bag, "developer_jwt", "") or "", timeout=30)
    except Exception as e:  # noqa: BLE001 — an ask that raised is no answer, so nothing that makes is started
        return False, f"the target's registry-config could not be read ({type(e).__name__})"
    cfg = parse(body) if ok and isinstance(body, dict) else None
    return sandbox_stated(bool(ok), code, cfg)


async def target_states_sandbox(rpc: Any, parse: Any, bag: Any) -> Tuple[bool, str]:
    """(whether the target states 'sandbox', and why not): asked once per run, however many flows start at the same time."""
    got = getattr(bag, _ANSWER, None)
    if isinstance(got, tuple):
        return got
    if got is None:
        got = asyncio.ensure_future(_ask(rpc, parse, bag))
        setattr(bag, _ANSWER, got)
    answer = await asyncio.shield(got)
    setattr(bag, _ANSWER, answer)
    return answer


async def start(flow: Dict[str, Any], rpc: Any, parse: Any, bag: Any, outcomes: Dict[str, Any]) -> Tuple[bool, str]:
    """Start `flow` unless its row says it makes something and the target does not state 'sandbox'.
    (True, "") when it was started; (False, the reason) when not, with the flow's own row written NOT MEASURED."""
    if flow.get(MAKES):
        staged, why = await target_states_sandbox(rpc, parse, bag)
        if not staged:
            name = row_name(flow)
            reason = f"{NOT_STARTED}: {why}"
            unmeasured(outcomes, name, TIER, reason)
            return False, reason
    await flow["runner"](rpc, parse, bag, outcomes)
    return True, ""
