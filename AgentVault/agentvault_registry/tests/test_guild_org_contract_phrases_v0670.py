"""V0670 70-T1F (order gwo_98fefa80): 70-T1's seven guildOrg* contracts read the sentence the product says when it refuses.

70-T1's contracts asserted the 4xx class alone ("expect_status error_4xx" and no phrase), which .forgejo/checks/
mcp_contract_phrase_hygiene.py bans: the merged cut 73b37fbd7 failed CI's sanity check with seven new violations. The sweep's
call to each tool is the refusal that writes nothing (an organization that does not exist), and its answer was MEASURED on the
four sandbox nodes the suite runs against, through each node's own MCP endpoint with a canary agent's token (2026-11-21 15:50Z):

  * sbx-alpha and sbx-beta (frames, ORG_AGENT_COMMISSION_ENABLED on): all seven tools answer
    "Error: HTTP 403: only the organization's own agents commission for it";
  * sbxalphaop and sbxbetaop (operators, the switch off): the five tools the switch gates (post, award, set room, verify, cancel)
    answer "Error: HTTP 404: Not Found" (a door switched off does not exist); the two that only end what exists (a ruling's
    payout, a held payout) stay open with the switch off and answer the 403 sentence there too.

So the five gated tools pin both sentences (each one node class's, any one of them), and the two payout tools the one sentence
every node says. RED on the cut 73b37fbd7: the bare contracts are judged "banned pattern". Controls: another refusal of the same
tools (a bounty refused, an order not found) is not taken for these, and the payout tools never read "Not Found".
"""
from __future__ import annotations

import pytest

from agentvault_registry.api_tests.categories.flow_mcp_lifecycle import test_flow_mcp_lifecycle as F
from agentvault_registry.api_tests.contracts.mcp_contracts import MCP_CONTRACTS, McpFixtureBag

_BAG = McpFixtureBag(sentinel_did="did:theprotocol:test", sentinel_jwt="x")
GRANT = "only the organization's own agents commission for it"
GATED = ["theprotocol_guildOrgPost", "theprotocol_guildOrgAward", "theprotocol_guildOrgSetRoom", "theprotocol_guildOrgVerify",
         "theprotocol_guildOrgCancel"]
PAYOUT = ["theprotocol_guildOrgDisputePayout", "theprotocol_guildOrgEndHeldPayout"]


def _wrapped(text: str) -> dict:
    return {"result": {"content": [{"type": "text", "text": text}]}}


def _judge(tool: str, code: str, text: str):
    return F._evaluate_contract({"name": tool}, MCP_CONTRACTS[tool], False, code, _wrapped(text), _BAG)


@pytest.mark.parametrize("tool", GATED)
def test_a_gated_tool_reads_the_frames_sentence_and_the_operators_switched_off_door(tool):
    assert _judge(tool, "403", f"Error: HTTP 403: {GRANT}") == (True, None)          # a frame, the door on
    assert _judge(tool, "404", "Error: HTTP 404: Not Found") == (True, None)         # an operator, the door off
    ok, fail = _judge(tool, "422", "Error: HTTP 422: bounty must be > 0")            # another refusal is not this one
    assert ok is False and "expected error message" in fail


@pytest.mark.parametrize("tool", PAYOUT)
def test_a_payout_tool_reads_the_one_sentence_every_node_says(tool):
    assert _judge(tool, "403", f"Error: HTTP 403: {GRANT}") == (True, None)          # a frame and an operator alike
    ok, fail = _judge(tool, "404", "Error: HTTP 404: Not Found")                     # these doors are never switched off
    assert ok is False and "expected error message" in fail
    ok, fail = _judge(tool, "404", "Error: HTTP 404: No such work order for this organization")
    assert ok is False and "expected error message" in fail


@pytest.mark.parametrize("tool", GATED + PAYOUT)
def test_every_contract_names_a_refusal_and_still_points_at_its_success(tool):
    c = MCP_CONTRACTS[tool]
    assert c.expect_status == "error_4xx" and c.expect_error_message_contains
    assert c.success_path_unmeasured                                                 # 70-T1's lifecycle, as before
