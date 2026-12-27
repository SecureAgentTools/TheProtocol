"""Every MCP tool has a contract of its own, and the list of those that do not yet only shrinks (89-MT1).

The MCP tester calls a tool without a contract with default arguments and accepts any 2xx, or skips it when the tool
needs arguments: either way its row says little. A tool added without a contract fails here by name. A name on the list
whose contract has been written, or whose tool is gone, fails too, so that the list is shortened in the same commit.
"""
from __future__ import annotations

from agentvault_registry.api_tests.contracts.mcp_contracts import MCP_CONTRACTS
from agentvault_registry.api_tests.contracts.mcp_contracts_autogen import MCP_AUTOGEN_CONTRACTS
from agentvault_registry.mcp.server import ALL_TOOL_SCHEMAS
from agentvault_registry.mcp.server_admin import ADMIN_TOOL_SCHEMAS

# the tools that had no contract when the ratchet was set, without their "theprotocol_": REMOVE a name when you write its
# contract, never add one
NO_CONTRACT_YET = frozenset("""
""".split())
MOST = 0                                                           # lower it with the list; it never goes up


def _tools():
    return {t["name"] for t in ALL_TOOL_SCHEMAS} | {t["name"] for t in ADMIN_TOOL_SCHEMAS}


def uncontracted(tools, contracted) -> set:
    """The tools, without their prefix, that neither a hand-written nor a generated contract names."""
    return {t.removeprefix("theprotocol_") for t in set(tools) - set(contracted)}


def _missing() -> set:
    return uncontracted(_tools(), set(MCP_CONTRACTS) | set(MCP_AUTOGEN_CONTRACTS))


def test_no_tool_is_added_without_a_contract():
    new = sorted(_missing() - NO_CONTRACT_YET)
    assert new == [], (f"{len(new)} tool(s) with no contract: {new}. Write one in api_tests/contracts/mcp_contracts.py "
                       "(arguments that work, and a check of what comes back).")


def test_the_list_holds_only_tools_that_still_lack_one():
    stale = sorted(NO_CONTRACT_YET - _missing())
    assert stale == [], f"these have a contract now, or are gone: take them off NO_CONTRACT_YET: {stale}"


def test_the_list_never_grows():
    assert len(NO_CONTRACT_YET) <= MOST, f"the list holds {len(NO_CONTRACT_YET)} names, more than {MOST}"


def test_the_control_a_made_up_tool_is_named():
    assert uncontracted(_tools() | {"theprotocol_aToolNobodyWroteAContractFor"}, set(MCP_CONTRACTS) | set(MCP_AUTOGEN_CONTRACTS)) \
        - NO_CONTRACT_YET == {"aToolNobodyWroteAContractFor"}
    assert len(_tools()) > 800, "the tool lists read short: a ratchet over nothing passes"
