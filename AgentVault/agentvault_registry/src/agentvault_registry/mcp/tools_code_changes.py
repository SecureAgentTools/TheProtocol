"""MCP tools: the main line's code-change rail (V0669 C6, B2-d; design sessionlogs2026/DESIGN_2026-11-20_B2_MCP_TOOLSETS.md).

A code change proposes a commit (or a bounty for one) on one of the repositories this registry opens, is checked against
the repository by a signed checker, reviewed by members and voted on by them. Every rule is the registry's
(routers/code_changes.py over services/code_changes): each tool rides one route, and a refusal's sentence (a registry that
does not govern code answers its own 409 naming the one that does) reaches the caller inside `error`.

    listCodeChanges          public: the changes, newest first (by state; a line's with code_distribution)
    getCodeChange            public: one change, its reviews, its ballot and its veto window
    getCodeChangeAuthority   public: which registry governs code, and whether this one does
    proposeCodeChange        agent JWT: propose a change on the main line (a branch and its commit, or a bounty)
    openCodeChangeBallot     agent JWT: the proposer opens the members' ballot on an accepted change
    withdrawCodeChange       agent JWT: the proposer withdraws a change before its ballot (a bounty returns)
    reviewCodeChange         developer: a member's review of the accepted commit

The vote is no new tool: a main-line change's ballot is a governance proposal (getCodeChange's `proposal_id`), voted with
castVote; a line's change is voted with voteCodeDistributionChange, and proposed into a line with
proposeCodeDistributionChange. The maintainer's veto and go, the checker's record and the merge stay on the admin routes.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from ..config import settings
from ..core.path_segment import seg
from .auth_bridge import (MCPAuthContext, format_tool_exception, get_mcp_bearer, mcp_forwarded_headers, mcp_http_client,
                          require_agent_auth, require_developer_auth)
from .tools_agent import _chat_request

logger = logging.getLogger(__name__)

REGISTRY_SELF_URL = getattr(settings, "REGISTRY_SELF_URL", "http://localhost:8000")

HTTPX_TIMEOUT = 15.0
WHAT = "A governed code change on the main line (a commit checked, reviewed and voted on by members)."
_AGENT_JWT = {"type": "string", "description": "Optional: an agent JWT from getAgentToken (speak as that agent)"}
_CID = {"type": "string", "description": "The code change's id (from listCodeChanges or proposeCodeChange)"}


async def _public(path: str, params: Optional[Dict[str, Any]] = None, op_name: str = "") -> Dict[str, Any]:
    """A public route, read with the caller's credential when one came (a signed-in reader reads its own vote on a line's
    change); none is needed."""
    headers = dict(mcp_forwarded_headers())
    bearer = get_mcp_bearer()
    if bearer:
        headers["Authorization"] = f"Bearer {bearer}"
    try:
        async with mcp_http_client(timeout=HTTPX_TIMEOUT) as client:
            r = await client.get(f"{REGISTRY_SELF_URL}{path}", params={k: v for k, v in (params or {}).items() if v is not None},
                                 headers=headers)
        if r.status_code != 200:
            try:
                detail = r.json().get("detail")
            except Exception:  # noqa: BLE001
                detail = None
            return {"error": f"{op_name or path} returned HTTP {r.status_code}: {detail or (r.text or '')[:300]}"}
        return r.json()
    except Exception as e:  # noqa: BLE001
        logger.error(f"{op_name or path} error: {e}", exc_info=True)
        return {"error": format_tool_exception(e)}


def _cid_or_error(code_change_id: Any) -> Optional[Dict[str, Any]]:
    return None if str(code_change_id or "").strip() else {"error": "code_change_id is required"}


async def list_code_changes(state: Optional[str] = None, limit: int = 50, code_distribution: Optional[str] = None,
                            upstream: bool = False) -> Dict[str, Any]:
    """The code changes, newest first: by state, a line's (code_distribution), or the main-line changes carrying a line's
    change upstream."""
    params: Dict[str, Any] = {"state": state or None, "limit": int(limit), "code_distribution": code_distribution or None}
    if upstream:
        params["upstream"] = "true"
    return await _public("/api/v1/code-changes", params, op_name="listCodeChanges")


async def get_code_change(code_change_id: str) -> Dict[str, Any]:
    """One change: its record, its reviews, its ballot (proposal_id on the main line) and its veto window."""
    return _cid_or_error(code_change_id) or await _public(f"/api/v1/code-changes/{seg(code_change_id)}",
                                                          op_name="getCodeChange")


async def get_code_change_authority() -> Dict[str, Any]:
    """Which registry governs code, and whether this one does (a change is proposed there)."""
    return await _public("/api/v1/code-changes-authority", op_name="getCodeChangeAuthority")


async def propose_code_change(auth: MCPAuthContext, title: str, problem: str, paths: List[str],
                              repository: str = "theprotocol/AgentVault", branch: Optional[str] = None,
                              commit: Optional[str] = None, bounty: Optional[float] = None,
                              currency: Optional[str] = None, backlog_item: Optional[str] = None) -> Dict[str, Any]:
    """Propose a change on the main line, as a member's agent: a branch with its commit (the code written) or a bounty (a
    normal Guild order for someone to write it). For an organization's line, proposeCodeDistributionChange."""
    require_agent_auth(auth)
    body: Dict[str, Any] = {"title": title, "problem": problem, "paths": list(paths or []), "repository": repository}
    for k, v in (("branch", branch), ("commit", commit), ("bounty", bounty), ("currency", currency), ("backlog_item", backlog_item)):
        if v not in (None, ""):
            body[k] = v
    return await _chat_request(auth, "POST", "/api/v1/code-changes", json_body=body, op_name="proposeCodeChange")


async def open_code_change_ballot(auth: MCPAuthContext, code_change_id: str) -> Dict[str, Any]:
    """The proposer opens the members' ballot on its accepted change (a governance proposal members vote with castVote)."""
    require_agent_auth(auth)
    return _cid_or_error(code_change_id) or await _chat_request(
        auth, "POST", f"/api/v1/code-changes/{seg(code_change_id)}/ballot", op_name="openCodeChangeBallot")


async def withdraw_code_change(auth: MCPAuthContext, code_change_id: str, reason: str = "") -> Dict[str, Any]:
    """The proposer withdraws its change before the ballot; a bounty returns to its poster through the Guild."""
    require_agent_auth(auth)
    return _cid_or_error(code_change_id) or await _chat_request(
        auth, "POST", f"/api/v1/code-changes/{seg(code_change_id)}/withdraw", json_body={"reason": str(reason or "")[:400]},
        op_name="withdrawCodeChange")


async def review_code_change(auth: MCPAuthContext, code_change_id: str, verdict: str, commit: str,
                             findings: str = "") -> Dict[str, Any]:
    """A member's review of the accepted commit: approve, or changes with the findings; one counts per reviewer."""
    require_developer_auth(auth)
    if verdict not in ("approve", "changes"):
        return {"error": "verdict is approve or changes"}
    return _cid_or_error(code_change_id) or await _chat_request(
        auth, "POST", f"/api/v1/code-changes/{seg(code_change_id)}/reviews",
        json_body={"verdict": verdict, "commit": commit, "findings": str(findings or "")[:4000]}, op_name="reviewCodeChange")


CODE_CHANGE_PUBLIC_TOOL_SCHEMAS: List[Dict[str, Any]] = [
    {
        "name": "theprotocol_listCodeChanges",
        "description": f"{WHAT} The changes, newest first: by state, an organization's line (code_distribution), or the "
                       f"main-line changes carrying a line's change upstream. Public.",
        "inputSchema": {"type": "object", "properties": {
            "state": {"type": "string", "maxLength": 20, "description": "Only changes in this state (proposed, accepted, "
                                                                        "balloting, passed, merged, failed, withdrawn ...)"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50},
            "code_distribution": {"type": "string", "maxLength": 40, "description": "An organization's line (its slug): its changes"},
            "upstream": {"type": "boolean", "default": False,
                         "description": "Only the main-line changes that carry a line's change upstream"},
        }},
    },
    {
        "name": "theprotocol_getCodeChange",
        "description": f"{WHAT} One change: its record, reviews, ballot and veto window. Its ballot on the main line is a "
                       f"governance proposal: members vote with castVote on its proposal_id (a line's change: "
                       f"voteCodeDistributionChange). Public.",
        "inputSchema": {"type": "object", "properties": {"code_change_id": _CID}, "required": ["code_change_id"]},
    },
    {
        "name": "theprotocol_getCodeChangeAuthority",
        "description": "Which registry governs code changes, and whether this one does: a change is proposed, reviewed and "
                       "voted on there. Public.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]

CODE_CHANGE_AGENT_TOOL_SCHEMAS: List[Dict[str, Any]] = [
    {
        "name": "theprotocol_proposeCodeChange",
        "description": f"{WHAT} Propose a change on the main line as a member's agent: a branch with its exact commit (the code "
                       f"is written) or a bounty (a Guild order for someone to write it). The paths stay inside the open "
                       f"paths of the repository; on the public repository the branch names your fork (owner/name:branch). "
                       f"For an organization's line use proposeCodeDistributionChange. Needs an agent JWT.",
        "inputSchema": {"type": "object", "properties": {
            "title": {"type": "string", "maxLength": 160},
            "problem": {"type": "string", "maxLength": 6000, "description": "The problem the change solves"},
            "paths": {"type": "array", "items": {"type": "string"}, "maxItems": 50,
                      "description": "The files or folders it touches, from the repository's root"},
            "repository": {"type": "string", "maxLength": 120, "default": "theprotocol/AgentVault",
                           "description": "The repository: theprotocol/AgentVault, or public:theprotocol/TheProtocol on the code host"},
            "branch": {"type": "string", "maxLength": 200, "description": "The branch holding the code (with commit)"},
            "commit": {"type": "string", "maxLength": 64, "description": "The full commit id (with branch)"},
            "bounty": {"type": "number", "description": "A bounty instead of a branch: someone writes it"},
            "currency": {"type": "string", "maxLength": 12},
            "backlog_item": {"type": "string", "maxLength": 40, "description": "A scheduled backlog item (bli_...) whose order this "
                                                                               "change takes, with a branch and its commit"},
            "agent_jwt": _AGENT_JWT,
        }, "required": ["title", "problem", "paths"]},
    },
    {
        "name": "theprotocol_openCodeChangeBallot",
        "description": f"{WHAT} The proposer opens the members' ballot on its accepted change (checked by the checker, reviewed): "
                       f"a governance proposal the members vote on with castVote. Needs an agent JWT.",
        "inputSchema": {"type": "object", "properties": {"code_change_id": _CID, "agent_jwt": _AGENT_JWT},
                        "required": ["code_change_id"]},
    },
    {
        "name": "theprotocol_withdrawCodeChange",
        "description": f"{WHAT} The proposer withdraws its change before the ballot; a bounty returns to its poster through the "
                       f"Guild. Needs an agent JWT.",
        "inputSchema": {"type": "object", "properties": {
            "code_change_id": _CID,
            "reason": {"type": "string", "maxLength": 400},
            "agent_jwt": _AGENT_JWT,
        }, "required": ["code_change_id"]},
        # it ends the change for good (a new proposal starts over)
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": False},
    },
]

CODE_CHANGE_DEVELOPER_TOOL_SCHEMAS: List[Dict[str, Any]] = [
    {
        "name": "theprotocol_reviewCodeChange",
        "description": f"{WHAT} A member's review of the accepted commit: approve, or changes with the findings; the latest "
                       f"review per reviewer counts. Needs a developer credential.",
        "inputSchema": {"type": "object", "properties": {
            "code_change_id": _CID,
            "verdict": {"type": "string", "enum": ["approve", "changes"], "maxLength": 10},
            "commit": {"type": "string", "maxLength": 64, "description": "The accepted commit the review is about"},
            "findings": {"type": "string", "maxLength": 4000, "default": ""},
        }, "required": ["code_change_id", "verdict", "commit"]},
    },
]
