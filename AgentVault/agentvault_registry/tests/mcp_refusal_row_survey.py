"""89-MT5 (helper, not a test file): does each refusal row's call get as far as its route?

A row that names a subject which does not exist and pins the route's words for it is only worth what its arguments are:
a tool that refuses them itself answers its own sentence, and the row is red on its first live run while every offline
test stays green. This calls each such row's tool with the row's arguments the way the dispatcher does, under the request
survey's recorder (mcp_request_survey: httpx answers 200 {} and nothing leaves the process), and says what was sent,
what the route's own validation finds wrong with it and what the tool answered.

    python mcp_refusal_row_survey.py OUT.json        (a fresh process: importing the survey replaces httpx's send)
"""
from __future__ import annotations

import asyncio
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mcp_request_survey as SURVEY  # noqa: E402

from agentvault_registry.api_tests.contracts.mcp_contracts import MCP_CONTRACTS  # noqa: E402
from agentvault_registry.mcp import server, server_admin  # noqa: E402

from mcp_refusal_row_fill import CALLER, FILL, PLACEHOLDER, filled  # noqa: E402,F401  (89-MT14: no side effects)


def auth_for(name: str, args: dict):
    """The function and the leading argument the dispatcher would give it (server._handle_tools_call): a tier 2 tool's
    agent_jwt is the token and no argument, capability_token is never an argument, a tool open to anyone gets no context."""
    args.pop("capability_token", None)
    if name in server_admin.ADMIN_TOOL_DISPATCH:
        who = () if name in server_admin.ADMIN_NO_AUTH_TOOLS else (SURVEY.MCPAuthContext(
            auth_type="developer", developer_id=1, is_admin=True, raw_token=SURVEY.DEV_TOKEN),)
        return server_admin.ADMIN_TOOL_DISPATCH[name], who
    fn = server.TOOL_DISPATCH.get(name)
    if fn is None:
        return None, ()
    agent = name in server.TIER2_TOOLS
    if agent:
        args.pop("agent_jwt", None)
    if name not in server.AUTH_REQUIRED_TOOLS:
        return fn, ()
    if agent:
        return fn, (SURVEY.MCPAuthContext(auth_type="agent", agent_did=CALLER, agent_id=1,
                                          raw_token=SURVEY.AGENT_TOKEN),)
    return fn, (SURVEY.MCPAuthContext(auth_type="developer", developer_id=1, is_admin=True, raw_token=SURVEY.DEV_TOKEN),)


async def main() -> dict:
    report = {}
    for name, contract in sorted(MCP_CONTRACTS.items()):
        if not str(contract.expect_status).startswith("error"):
            continue
        args = filled(dict(contract.arguments or {}))
        fn, who = auth_for(name, args)
        if fn is None:
            report[name] = {"missing": True}
            continue
        SURVEY.CAPTURED.clear()
        try:
            answer = await asyncio.wait_for(fn(*who, **args), 8)
            raised = None
        except Exception as e:  # noqa: BLE001 — a survey records, it does not stop
            answer, raised = None, f"{type(e).__name__}: {str(e)[:160]}"
        sent, found = [], []
        for rq in list(SURVEY.CAPTURED):
            sent.append(f"{rq.method} {rq.url.path}")
            found += [list(f) for f in await SURVEY._validate_captured(rq)]
        report[name] = {"words": list(contract.expect_error_message_contains or []), "sent": sent, "found": found,
                        "raised": raised, "answer": json.dumps(answer, default=str)[:600]}
    return report


if __name__ == "__main__":
    out = asyncio.run(main())
    Path(sys.argv[1]).write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
