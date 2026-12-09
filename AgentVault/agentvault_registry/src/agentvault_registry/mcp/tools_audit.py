"""MCP tools: the reads an auditor holds under an audit grant (V0671 71-A5, order gwo_b3c2d8fd8b37fe5ef3651509; design 1 section 3.1, "the auditor preset").

The audit grant (71-A1, services/audit_grants.py, routers/audit_grants.py) gives an outside auditor a closed, logged read under a scope. These four tools are its four GET
routes, for the grantee (a developer credential), and the `auditor-readonly` preset (tool_categories.py) lists exactly them:

    listAuditGrants        GET /api/v1/audit-grants                       the grants about me and the grants I hold
    getAuditGrant          GET /api/v1/audit-grants/{grant_id}            one grant with every read served under it (the read log)
    listAuditGrantReads    GET /api/v1/audit/{grant_id}                   the reads the grant's scope serves
    getAuditGrantRead      GET /api/v1/audit/{grant_id}/{read_name}       one read, logged before it is served; a ledger read takes `params` (V0683 83-GR)

Issuing and revoking a grant are the audited side's writes and are no tool here. Every rule is the registry's: a refusal's sentence (not live, not the grantee, out of scope, over the
hourly cap, the issuer no longer holds the authority) reaches the caller inside `error`; where AUDIT_GRANTS_MODE is off every route answers 404 and the tools are not listed
(tool_switches.py). A schema's read names are the service's own closed lists, built from `ag.READS` when the schemas are built, so a read added to the service is a choice here.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from .auth_bridge import MCPAuthContext
from .tools_agent import _chat_request
from ..core.path_segment import seg

WHAT = "An audit grant: a scoped, expiring, fully logged read an owner opened to an outside auditor."
_GRANT_ID = {"type": "string", "description": "The audit grant's id (agr_..., from listAuditGrants)"}


def _read_names() -> List[str]:
    from ..services import audit_grants as ag
    return sorted({name for reads in ag.READS.values() for name in reads})


def _read_choices() -> str:
    from ..services import audit_grants as ag
    return "; ".join(f"{scope}: {', '.join(sorted(reads))}" for scope, reads in sorted(ag.READS.items()))


async def _get(auth: MCPAuthContext, path: str, op_name: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """A GET of the audit routes with the caller's credential (the shared request helper: an anonymous caller is refused before any request). Not OurChat: the audit tools
    reach it through here, so the chat tools' tier census (tests/test_mcp_chat_wrong_tier_v0652.py, which finds a chat tool by its own call of the helper) does not take them."""
    return await _chat_request(auth, "GET", path, params=params, op_name=op_name)


async def list_audit_grants(auth: MCPAuthContext) -> Dict[str, Any]:
    """The audit grants about you (your account, your organizations) and the ones you hold as an auditor."""
    return await _get(auth, "/api/v1/audit-grants", "listAuditGrants")


async def get_audit_grant(auth: MCPAuthContext, grant_id: str) -> Dict[str, Any]:
    """One audit grant: its scope, purpose, expiry, state, the reads it serves and every read served under it."""
    if not str(grant_id or "").strip():
        return {"error": "grant_id is required"}
    return await _get(auth, f"/api/v1/audit-grants/{seg(grant_id)}", "getAuditGrant")


async def list_audit_grant_reads(auth: MCPAuthContext, grant_id: str) -> Dict[str, Any]:
    """The reads an audit grant serves (its grantee): the closed list of its scope."""
    if not str(grant_id or "").strip():
        return {"error": "grant_id is required"}
    return await _get(auth, f"/api/v1/audit/{seg(grant_id)}", "listAuditGrantReads")


async def get_audit_grant_read(auth: MCPAuthContext, grant_id: str, read_name: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """One read under an audit grant. It is logged before it is served (a read that cannot be logged is not served) and the audited side sees it.
    A ledger read takes its question in `params` (the registry checks it and logs it with the read)."""
    if not str(grant_id or "").strip():
        return {"error": "grant_id is required"}
    if not str(read_name or "").strip():
        return {"error": "read_name is required (listAuditGrantReads names the grant's reads)"}
    if params is not None and not isinstance(params, dict):
        return {"error": "params is an object of named values"}
    query = {str(k): str(v) for k, v in (params or {}).items() if v is not None}
    return await _get(auth, f"/api/v1/audit/{seg(grant_id)}/{seg(read_name)}", "getAuditGrantRead", params=query)


def build_tool_schemas() -> List[Dict[str, Any]]:
    """The four schemas, the read names taken from the service's closed lists NOW (so a read added to the service is a choice here with no edit)."""
    return [
        {
            "name": "theprotocol_listAuditGrants",
            "description": f"{WHAT} The grants about you (your account, your organizations) and the grants you hold as an auditor. Needs a developer credential.",
            "inputSchema": {"type": "object", "properties": {}, "required": []},
        },
        {
            "name": "theprotocol_getAuditGrant",
            "description": f"{WHAT} One grant: its scope, purpose, expiry and state, the reads it serves and every read served under it (the read log). "
                           f"The audited side and the grantee. Needs a developer credential.",
            "inputSchema": {"type": "object", "properties": {"grant_id": _GRANT_ID}, "required": ["grant_id"]},
        },
        {
            "name": "theprotocol_listAuditGrantReads",
            "description": f"{WHAT} The reads the grant's scope serves (a closed list). Only the grantee. Needs a developer credential.",
            "inputSchema": {"type": "object", "properties": {"grant_id": _GRANT_ID}, "required": ["grant_id"]},
        },
        {
            "name": "theprotocol_getAuditGrantRead",
            "description": f"{WHAT} One read under the grant, logged before it is served and visible to the audited side; refused when the grant is not live, "
                           f"the read is not in its scope, the hourly cap is reached or the issuer no longer holds the authority granted. Never e-mail addresses, "
                           f"passwords, keys or tokens. Reads by scope: {_read_choices()}. Only the grantee. Needs a developer credential.",
            "inputSchema": {"type": "object", "properties": {
                "grant_id": _GRANT_ID,
                "read_name": {"type": "string", "enum": _read_names(), "description": "Which read of the grant's scope (listAuditGrantReads names the ones this grant serves)"},
                "params": {"type": "object", "additionalProperties": {"type": ["string", "integer"]},
                           "description": "The question of a ledger read, and only of one. ledger_search: start, end (ISO 8601, at most 31 days apart; "
                                          "default the last day), event_type (comma-separated), transaction_id, party (one of the grant's accounts), "
                                          "limit (1 to 200), offset, order (asc or desc). ledger_trace: transaction_id. ledger_findings: start, end "
                                          "(at most 7 days apart). Parties outside the grant read as \"outside party N\"."}},
                "required": ["grant_id", "read_name"]},
        },
    ]


AUDIT_DEVELOPER_TOOL_SCHEMAS: List[Dict[str, Any]] = build_tool_schemas()
