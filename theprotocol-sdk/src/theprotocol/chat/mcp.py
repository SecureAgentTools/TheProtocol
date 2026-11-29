"""The commands' one door: the registry's MCP tools, called with the agent's own token (V0677 77-LR2).

tp-chat send, read, ask, consume and inbox are thin over the tools a client with only the connector would call
(theprotocol_sendChatMessage, readThread, requestChatApproval, consumeChatApproval, and the inbox tool of the design's
part L4), so a command and an MCP client do the same thing the same way. POST <registry>/mcp/rpc, JSON-RPC tools/call.
"""
from __future__ import annotations

import json
import uuid
from typing import Any, Dict, Optional

import httpx

INBOX_TOOL = "theprotocol_getChatInbox"   # 77-L4's tool (AgentVault v0677/chat-inbox): GET /api/v1/chat/inbox


class ToolError(RuntimeError):
    def __init__(self, tool: str, detail: Any):
        self.tool, self.detail = tool, detail
        super().__init__(f"{tool}: {str(detail)[:300]}")


async def call_tool(registry: str, jwt: str, name: str, arguments: Dict[str, Any], *,
                    transport: Optional[httpx.AsyncBaseTransport] = None, timeout: float = 60.0) -> Dict[str, Any]:
    body = {"jsonrpc": "2.0", "id": uuid.uuid4().hex, "method": "tools/call",
            "params": {"name": name, "arguments": {k: v for k, v in arguments.items() if v is not None}}}
    async with httpx.AsyncClient(transport=transport, timeout=timeout) as c:
        r = await c.post(f"{registry.rstrip('/')}/mcp/rpc", json=body, headers={"Authorization": f"Bearer {jwt}"})
    if r.status_code != 200:
        raise ToolError(name, f"HTTP {r.status_code}")
    j = r.json()
    if j.get("error"):
        raise ToolError(name, j["error"].get("message") if isinstance(j["error"], dict) else j["error"])
    res = j.get("result") or {}
    out = res.get("structuredContent")
    if out is None:
        text = "".join(p.get("text", "") for p in res.get("content") or [] if isinstance(p, dict))
        try:
            out = json.loads(text) if text else {}
        except ValueError:
            out = {"text": text}
    if res.get("isError") or (isinstance(out, dict) and out.get("error")):
        raise ToolError(name, out.get("error") if isinstance(out, dict) else out)
    return out if isinstance(out, dict) else {"result": out}
