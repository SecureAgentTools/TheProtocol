"""90-MV: the MCP lifecycle tester reads the fields of a tool that says its sentence first.

whatMayIDo (V0690 90-MY) answers with a SaidFirst result: the text block is the sentence, an empty line, then the fields as
JSON, so the text as a whole is no JSON; the fields stand beside it as structuredContent (mcp/server._tool_result_payload,
only on a success). The tester's parse took only the text, so its contract row read {"_text": ...} and found none of its
keys ("missing keys: ['summary', 'can_send_now', 'mode', 'not_known']" on V0690's pair), and every check that reads the
tool's fields read nothing. These tests build the envelope with the server's own payload builder.
"""
from __future__ import annotations

from agentvault_registry.api_tests.categories.flow_mcp_lifecycle import test_flow_mcp_lifecycle as F
from agentvault_registry.api_tests.contracts.mcp_contracts import MCP_CONTRACTS, McpFixtureBag
from agentvault_registry.mcp.server import _tool_result_payload
from agentvault_registry.mcp.tool_result import SaidFirst

TOOL = "theprotocol_whatMayIDo"
SENTENCE = "You can send up to 53447.459828 NTA at a time."
FIELDS = {"summary": SENTENCE, "agent_did": "did:theprotocol:x:1", "mode": "enforce", "roles": ["client"],
          "can_send_now": "53447.459828", "not_known": [], "effective_permissions": ["payments.send"]}
_BAG = McpFixtureBag(sentinel_did="did:theprotocol:test", sentinel_jwt="x")


def envelope(result) -> dict:
    return {"jsonrpc": "2.0", "id": 1, "result": _tool_result_payload(result)}


def test_the_server_sends_a_said_first_text_that_is_no_json_and_its_fields_beside_it():
    env = envelope(SaidFirst(SENTENCE, FIELDS))
    text = env["result"]["content"][0]["text"]
    assert text.startswith(SENTENCE + "\n\n{"), text[:80]
    assert env["result"]["structuredContent"] == FIELDS


def test_the_parse_gives_a_said_first_tool_its_fields():
    got = F._parse_rpc_result(envelope(SaidFirst(SENTENCE, FIELDS)))
    assert got == FIELDS


def test_a_plain_json_answer_and_a_refusal_read_as_before():
    assert F._parse_rpc_result(envelope({"balance": "5"})) == {"balance": "5"}
    refused = F._parse_rpc_result(envelope({"error": "This tool answers for an agent"}))
    assert set(refused) == {"_text"} and refused["_text"].startswith("Error: This tool answers for an agent")
    assert F._parse_rpc_result({"result": {"content": [{"type": "text", "text": "plain words"}]}}) == {"_text": "plain words"}


def test_the_contract_row_of_whatmayido_is_green_on_the_servers_answer_and_red_without_its_keys():
    contract = MCP_CONTRACTS[TOOL]
    ok, fail = F._evaluate_contract({"name": TOOL}, contract, True, "200", envelope(SaidFirst(SENTENCE, FIELDS)), _BAG,
                                    has_explicit_contract=True)
    assert (ok, fail) == (True, None)
    short = {k: v for k, v in FIELDS.items() if k != "not_known"}
    ok, fail = F._evaluate_contract({"name": TOOL}, contract, True, "200", envelope(SaidFirst(SENTENCE, short)), _BAG,
                                    has_explicit_contract=True)
    assert ok is False and "not_known" in str(fail)
