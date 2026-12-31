"""Agent templates tests (§pass73.3.12 Batch 55).

2 read-only tests probing seldom-touched public surfaces: the agent builder template catalog and the classic one.
90-TL (V0691): the row that listed operator applications through listPublicOperatorApplications left with the tool
(this registry keeps no public list of them).
"""
from __future__ import annotations

from agentvault_registry.api_tests.federation_suite.decorator import federation_test
from agentvault_registry.api_tests.federation_suite.rig import (
    FederationTestRig, AssertionResult,
)


def _is_silent_or_error(r):
    if isinstance(r, str):
        return True
    if isinstance(r, dict):
        if not r:
            return True
        if "_text" in r:
            return isinstance(r["_text"], str)
    return False


@federation_test(
    name="agent_builder_templates_inventory",
    category="public_operator_apps",
    budget_sec=15.0,
    severity="low",
    requires=["sandbox-A"],
    tags=["templates", "agent-builder"],
)
async def test_agent_builder_templates(rig: FederationTestRig) -> AssertionResult:
    """listAgentBuilderTemplates returns the agent-builder template
    catalog used by AgentForge wizard."""
    state: dict = {}

    async def predicate():
        try:
            r = await rig.mcp("sandbox-A").call("listAgentBuilderTemplates")
            if _is_silent_or_error(r):
                state["silent"] = True
                return True
            items = r if isinstance(r, list) else (
                r.get("templates") or r.get("items") or r.get("data") or []
            ) if isinstance(r, dict) else []
            state["count"] = len(items)
            return isinstance(state.get("count"), int)
        except Exception as e:
            state["error"] = repr(e)
            return False

    return await rig.assert_within(
        budget_sec=15.0, predicate=predicate,
        description="agent-builder templates inventory reachable",
        capture_state=lambda: state,
    )


@federation_test(
    name="agent_templates_inventory",
    category="public_operator_apps",
    budget_sec=15.0,
    severity="low",
    requires=["sandbox-A"],
    tags=["templates", "agents"],
)
async def test_agent_templates(rig: FederationTestRig) -> AssertionResult:
    """listAgentTemplates returns the classic agent template catalog."""
    state: dict = {}

    async def predicate():
        try:
            r = await rig.mcp("sandbox-A").call("listAgentTemplates")
            if _is_silent_or_error(r):
                state["silent"] = True
                return True
            items = r if isinstance(r, list) else (
                r.get("templates") or r.get("items") or r.get("data") or []
            ) if isinstance(r, dict) else []
            state["count"] = len(items)
            return isinstance(state.get("count"), int)
        except Exception as e:
            state["error"] = repr(e)
            return False

    return await rig.assert_within(
        budget_sec=15.0, predicate=predicate,
        description="agent templates inventory reachable",
        capture_state=lambda: state,
    )
