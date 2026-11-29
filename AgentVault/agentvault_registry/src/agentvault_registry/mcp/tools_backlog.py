"""V0677 77-B4 (DESIGN_2026-11-25_BACKLOG_TAB.md, part B4): the Backlog's MCP tools, over routers/backlog.py.

    listBacklog            public: the protocol's backlog; with a developer key, also its organizations' (their members alone)
    getBacklogItem         public: one item, as the caller may see it
    proposeBacklogItem     developer key: propose an item (a linked, active code host account)
    raiseBacklogHand       developer key: "I would take this", once per person
    scheduleBacklogItem    developer key: a decider schedules an accepted item; its Guild order is posted through the organization's door
    dropBacklogItem        developer key: a decider drops an item with a reason (before it is scheduled, or once its order holds nothing)

Each tool calls the registry's own route and nothing else, so every rule is the route's: the switch (CODE_BACKLOG_ENABLED), the registry
that governs code, the linked account, who sees an item and who decides it, and at the schedule the procurement limit, the spend check and
the escrow. Listed only where CODE_BACKLOG_ENABLED is on (mcp/tool_switches.py).
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from ..core.path_segment import seg
from .auth_bridge import MCPAuthContext, require_developer_auth
from .tools_agent import _chat_request
from .tools_code_changes import _public

logger = logging.getLogger(__name__)

WHAT = "THE BACKLOG: work the protocol or an organization would like done; it costs nothing until a decider schedules it as a Guild order."


def _item_or_error(item_id: Any) -> Optional[Dict[str, Any]]:
    return None if str(item_id or "").strip() else {"error": "item_id is required (bli_...)"}


async def list_backlog(scope: Optional[str] = None, organization_id: Optional[str] = None,
                       kind: Optional[str] = None, size: Optional[str] = None, state: Optional[str] = None, path: Optional[str] = None,
                       limit: int = 50, offset: int = 0) -> Dict[str, Any]:
    """The protocol's backlog, or an organization's (its members alone), filtered, with the counts on each filter.

    V0679 79-TH2: the two reads are public tools (tier 1), which the dispatcher calls with no auth context; a required `auth` made
    every call answer "Invalid params: missing a required argument: 'auth'", a member's too. They take none, as the code-change
    public reads do: _public forwards the caller's bearer when one came, so a member's key still reads the member's view."""
    params = {"scope": scope, "organization_id": organization_id, "kind": kind, "size": size, "state": state, "path": path,
              "limit": int(limit), "offset": int(offset)}
    return await _public("/api/v1/backlog", params, op_name="listBacklog")


async def get_backlog_item(item_id: str) -> Dict[str, Any]:
    """One item, as the caller may see it (an item it may not see answers 404); the caller's bearer is forwarded (list_backlog)."""
    return _item_or_error(item_id) or await _public(f"/api/v1/backlog/{seg(item_id)}", op_name="getBacklogItem")


async def propose_backlog_item(auth: MCPAuthContext, scope: str, title: str, problem: str, proof: str, kind: str, size: str,
                               organization_id: Optional[str] = None, code_distribution: Optional[str] = None,
                               proof_test: Optional[Dict[str, Any]] = None, paths: Optional[List[str]] = None,
                               suggested_bounty: Optional[float] = None, security_sensitive: Optional[bool] = None) -> Dict[str, Any]:
    """Propose an item for the protocol's backlog or an organization's (a member of it); nothing is locked or posted."""
    require_developer_auth(auth)
    body: Dict[str, Any] = {"scope": scope, "title": title, "problem": problem, "proof": proof, "kind": kind, "size": size}
    for k, v in (("organization_id", organization_id), ("code_distribution", code_distribution), ("proof_test", proof_test),
                 ("paths", paths), ("suggested_bounty", suggested_bounty), ("security_sensitive", security_sensitive)):
        if v not in (None, ""):
            body[k] = v
    return await _chat_request(auth, "POST", "/api/v1/backlog", json_body=body, op_name="proposeBacklogItem")


async def raise_backlog_hand(auth: MCPAuthContext, item_id: str) -> Dict[str, Any]:
    """I would take this: one hand per person per item; told when the item is scheduled."""
    require_developer_auth(auth)
    return _item_or_error(item_id) or await _chat_request(auth, "POST", f"/api/v1/backlog/{seg(item_id)}/hands", op_name="raiseBacklogHand")


async def schedule_backlog_item(auth: MCPAuthContext, item_id: str, bounty: Optional[str] = None, currency: Optional[str] = None,
                                deadline_seconds: Optional[int] = None, test: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """A decider schedules an accepted item: its Guild order is posted through the organization's door (the treasury the poster, the limit
    and the spend check applied now, the escrow taken now, the item's test on the order). A second call answers the same order."""
    require_developer_auth(auth)
    body: Dict[str, Any] = {}
    for k, v in (("bounty", None if bounty in (None, "") else str(bounty)), ("currency", currency), ("deadline_seconds", deadline_seconds),
                 ("test", test)):
        if v not in (None, ""):
            body[k] = v
    return _item_or_error(item_id) or await _chat_request(auth, "POST", f"/api/v1/backlog/{seg(item_id)}/schedule", json_body=body,
                                                          op_name="scheduleBacklogItem")


async def drop_backlog_item(auth: MCPAuthContext, item_id: str, reason: str) -> Dict[str, Any]:
    """A decider drops an item, saying why: before it is scheduled, or once its order holds nothing."""
    require_developer_auth(auth)
    if not str(reason or "").strip():
        return {"error": "reason is required: a drop says why"}
    return _item_or_error(item_id) or await _chat_request(auth, "POST", f"/api/v1/backlog/{seg(item_id)}/drop",
                                                          json_body={"reason": str(reason)}, op_name="dropBacklogItem")


_ITEM = {"type": "string", "maxLength": 40, "description": "The item's id (bli_...)"}

BACKLOG_PUBLIC_TOOL_SCHEMAS: List[Dict[str, Any]] = [
    {
        "name": "theprotocol_listBacklog",
        "description": f"{WHAT} List the protocol's backlog, or an organization's (its members alone: send a developer key), filtered by "
                       f"scope, kind, size, state or a path, with the counts on each filter. Needs no credential for the protocol's.",
        "inputSchema": {"type": "object", "properties": {
            "scope": {"type": "string", "enum": ["protocol", "organization"]},
            "organization_id": {"type": "string", "maxLength": 64, "description": "One organization's backlog (its members alone)"},
            "kind": {"type": "string", "maxLength": 16, "description": "code, test, docs, design, ops or research"},
            "size": {"type": "string", "maxLength": 2, "description": "S, M or L"},
            "state": {"type": "string", "maxLength": 16, "description": "proposed, accepted, scheduled, in_work, done or dropped"},
            "path": {"type": "string", "maxLength": 300, "description": "Items touching this path"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50},
            "offset": {"type": "integer", "minimum": 0, "default": 0},
        }},
    },
    {
        "name": "theprotocol_getBacklogItem",
        "description": f"{WHAT} One item: its problem, what proves it done, its state and its links (its order once scheduled, its change "
                       f"once proposed, the release that carried it). An item the caller may not see answers 404.",
        "inputSchema": {"type": "object", "properties": {"item_id": _ITEM}, "required": ["item_id"]},
    },
]

BACKLOG_DEVELOPER_TOOL_SCHEMAS: List[Dict[str, Any]] = [
    {
        "name": "theprotocol_proposeBacklogItem",
        "description": f"{WHAT} Propose an item for the protocol's backlog or an organization's (as its member), with a linked, active "
                       f"code host account. Nothing is locked and nothing is posted; its deciders are told. Needs a developer key.",
        "inputSchema": {"type": "object", "properties": {
            "scope": {"type": "string", "enum": ["protocol", "organization"]},
            "organization_id": {"type": "string", "maxLength": 64, "description": "The organization, for its backlog"},
            "code_distribution": {"type": "string", "maxLength": 40, "description": "One of the organization's release lines (its slug)"},
            "title": {"type": "string", "maxLength": 200},
            "problem": {"type": "string", "maxLength": 6000},
            "proof": {"type": "string", "maxLength": 4000, "description": "What proves it done, in words"},
            "proof_test": {"type": "object", "description": "What proves it done as a machine checks it: {agreement: a "
                                                            "theprotocol.acceptance/1 document} or {template_version_id: ctpv_...}"},
            "paths": {"type": "array", "items": {"type": "string"}, "maxItems": 50},
            "kind": {"type": "string", "enum": ["code", "test", "docs", "design", "ops", "research"]},
            "size": {"type": "string", "enum": ["S", "M", "L"]},
            "suggested_bounty": {"type": "number", "description": "A plain number, no unit: nothing is locked until it is scheduled"},
            "security_sensitive": {"type": "boolean", "description": "Seen only by its deciders until its fix ships"},
        }, "required": ["scope", "title", "problem", "proof", "kind", "size"]},
    },
    {
        "name": "theprotocol_raiseBacklogHand",
        "description": f"{WHAT} Raise a hand on an item: I would take this (once per person); you are told when it is scheduled. Needs a "
                       f"developer key.",
        "inputSchema": {"type": "object", "properties": {"item_id": _ITEM}, "required": ["item_id"]},
    },
    {
        "name": "theprotocol_scheduleBacklogItem",
        "description": f"{WHAT} Schedule an accepted item (its deciders): its Guild order is posted through the organization's door, the "
                       f"treasury the poster, the procurement limit and the spend check applied now, the escrow taken now. A second call "
                       f"answers the same order. Needs a developer key.",
        "inputSchema": {"type": "object", "properties": {
            "item_id": _ITEM,
            "bounty": {"type": "string", "maxLength": 40, "description": "The order's bounty; default the item's suggested bounty"},
            "currency": {"type": "string", "maxLength": 12},
            "deadline_seconds": {"type": "integer", "minimum": 3600, "maximum": 7776000},
            "test": {"type": "object", "description": "What the item's test leaves open (an attestor test's attestor, its params)"},
        }, "required": ["item_id"]},
    },
    {
        "name": "theprotocol_dropBacklogItem",
        "description": f"{WHAT} Drop an item (its deciders), saying why: before it is scheduled, or once its order holds nothing. Needs a "
                       f"developer key.",
        "inputSchema": {"type": "object", "properties": {
            "item_id": _ITEM,
            "reason": {"type": "string", "maxLength": 500, "description": "Why it is dropped"},
        }, "required": ["item_id", "reason"]},
    },
]
