"""MCP admin tools: the outflow walk and the made-whole verdict (V0683 83-TR; routers/admin_forensic_outflow.py).

    adminForensicOutflow    follow money from one transaction (or continue a walk another frame handed over)
    adminForensicMadeWhole  was the first transaction fully returned to its sender

Both are read-only for money, need the platform admin flag and a reason, and record the query (who asked, about what, why)
before they read anything. A walk names every cap it hit and every read that failed; a stub that crosses to another frame
is continued there by calling this tool on that frame's admin server with the stub's `carry`.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

import httpx

from .auth_bridge import MCPAuthContext, format_tool_exception, mcp_forwarded_headers, mcp_http_client
from .refusal import refusal_reason
from .tools_admin import _get_effective_jwt, require_admin_auth
from .tools_agent import REGISTRY_SELF_URL

logger = logging.getLogger(__name__)
_TIMEOUT = 60.0
KINDS = ("transaction_id", "transfer_id", "swap_id", "route_id")


async def _post(auth: MCPAuthContext, path: str, body: Dict[str, Any]) -> Dict[str, Any]:
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {_get_effective_jwt(auth)}",
               **mcp_forwarded_headers()}
    try:
        async with mcp_http_client(timeout=_TIMEOUT) as client:
            r = await client.post(f"{REGISTRY_SELF_URL}{path}", json=body, headers=headers)
    except httpx.TimeoutException:
        return {"error": f"POST {path} timed out"}
    except Exception as e:  # noqa: BLE001 — every failure reaches the caller as a sentence
        logger.error("forensic tool POST %s failed: %s", path, type(e).__name__)
        return {"error": format_tool_exception(e)}
    if r.status_code != 200:
        return {"error": f"HTTP {r.status_code}: {refusal_reason(r)}"}
    try:
        data = r.json()
    except ValueError:
        return {"error": "HTTP 200: the registry's answer was not JSON"}
    return data if isinstance(data, dict) else {"items": data}


def _kind(kind: Optional[str]) -> Optional[Dict[str, Any]]:
    if kind is not None and kind not in KINDS:
        return {"error": f"kind must be one of {', '.join(KINDS)}"}
    return None


async def admin_forensic_outflow(auth: MCPAuthContext, reason: str, anchor: Optional[str] = None,
                                 kind: str = "transaction_id", hops: Optional[int] = None,
                                 horizon_days: Optional[int] = None, min_amount: Optional[str] = None,
                                 carry: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Follow money from one transaction onward on this frame; a stub names how to continue on the next frame."""
    require_admin_auth(auth)
    refused = _kind(kind)
    if refused:
        return refused
    if not anchor and not carry:
        return {"error": "name an anchor (and its kind), or a carry from another frame's stub"}
    body: Dict[str, Any] = {"reason": reason, "kind": kind}
    for k, v in (("anchor", anchor), ("hops", hops), ("horizon_days", horizon_days), ("min_amount", min_amount),
                 ("carry", carry)):
        if v is not None:
            body[k] = v
    return await _post(auth, "/api/v1/admin/forensics/outflow", body)


async def admin_forensic_made_whole(auth: MCPAuthContext, reason: str, anchor: str, kind: str = "transaction_id",
                                    side_only: bool = False,
                                    peer_sides: Optional[List[Dict[str, Any]]] = None,
                                    found_ids: Optional[List[str]] = None) -> Dict[str, Any]:
    """Was the first transaction fully returned: this frame's side, or the verdict over it and the peer sides given. A
    route's side also reads the legs the other sides found (`found_ids`, each side's `found`) by exact id."""
    require_admin_auth(auth)
    refused = _kind(kind)
    if refused:
        return refused
    if found_ids and kind != "route_id":
        return {"error": "found_ids are a route's legs: pass them only with kind route_id"}
    body: Dict[str, Any] = {"reason": reason, "anchor": anchor, "kind": kind, "side_only": bool(side_only),
                            "peer_sides": list(peer_sides or [])}
    if found_ids:
        body["found_ids"] = list(found_ids)
    return await _post(auth, "/api/v1/admin/forensics/made-whole", body)


_REASON = {"type": "string", "minLength": 8, "maxLength": 500,
           "description": "Why this is looked at; recorded with the query before anything is read"}
_KIND = {"type": "string", "enum": list(KINDS), "default": "transaction_id",
         "description": "What the anchor is: a TEG transaction id, a cross-frame transfer id, a swap id or a route id"}

FORENSICS_ADMIN_TOOL_SCHEMAS: List[Dict[str, Any]] = [
    {
        "name": "theprotocol_adminForensicOutflow",
        "description": (
            "Follow money from one transaction onward on this frame: each account it reached, what each later payment "
            "carried of it (proportional share of the balance it left) and what a hold could still ask there (the "
            "lowest balance since it arrived). Stops at the fee collector and the treasury; follows the FX reserve and "
            "the exchange escrow through their swaps and trades; a move to another frame is a stub whose `carry` "
            "continues the walk on that frame's admin server. Every cap and failed read is named. Read-only; the query "
            "is recorded with its reason first. Admin (admin_platform)."),
        "inputSchema": {"type": "object", "properties": {
            "reason": _REASON,
            "anchor": {"type": "string", "maxLength": 160, "description": "The id the walk starts from"},
            "kind": _KIND,
            "hops": {"type": "integer", "minimum": 1, "maximum": 6, "default": 4,
                     "description": "How many payments deep to follow"},
            "horizon_days": {"type": "integer", "minimum": 1, "maximum": 31, "default": 7,
                             "description": "How long after the first transaction payments are followed"},
            "min_amount": {"type": "string", "description": "Payments below this are summed, not followed (default 0.01)"},
            "carry": {"type": "object", "description": "A stub's carry from another frame's walk, to continue it here"},
        }, "required": ["reason"]},
    },
    {
        "name": "theprotocol_adminForensicMadeWhole",
        "description": (
            "Was the first transaction fully returned to its sender: what left, what came back tied to it by id (a "
            "swap's refund leg, a route's refund leg or parked-delivery refund and its fee-back, a saga's refund), and "
            "the fees the legs kept. MADE_WHOLE, NOT_MADE_WHOLE, or UNDECIDABLE naming each side or leg that was not "
            "read. A move between frames needs both sides: ask the other frame with side_only and pass its side here as "
            "peer_sides (labelled peer-asserted). A route's sides name the legs they found (`found`): ask again with "
            "those as found_ids until no side finds a new one. Read-only; the query is recorded with its reason first. "
            "Admin (admin_platform)."),
        "inputSchema": {"type": "object", "properties": {
            "reason": _REASON,
            "anchor": {"type": "string", "minLength": 1, "maxLength": 160, "description": "The move's id"},
            "kind": _KIND,
            "side_only": {"type": "boolean", "default": False, "description": "Answer only this frame's side"},
            "peer_sides": {"type": "array", "maxItems": 4, "items": {"type": "object"},
                           "description": "Sides other frames answered with side_only"},
            "found_ids": {"type": "array", "maxItems": 20, "items": {"type": "string", "minLength": 1, "maxLength": 36},
                          "description": "A route's legs the sides found (their `found`), read here by exact id "
                                         "(route_id only)"},
        }, "required": ["reason", "anchor"]},
    },
]
