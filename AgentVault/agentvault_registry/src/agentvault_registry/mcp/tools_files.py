"""MCP admin tools: Administration > Files (V0686 86-FX; routers/admin_files.py).

    listRegistryFiles       every file uploaded to this registry, with its uploader and its place, filtered, sorted, paged
    getRegistryFilesSummary totals, bytes on disk against the rows with the orphans, top uploaders, use per day, quota use
                            (the explorer's tree only when asked: it can hold a thousand groups)

The same two reads as the console's Files page, through the same routes: the platform admin flag, and every call writes the
admin audit row the route writes. Read-only; neither reads a chat file's content.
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
KINDS = ("chat", "org_logo", "room_logo", "bundle", "card_image")
STATES = ("stored", "removed", "kept_on_host", "relayed")


async def _get(auth: MCPAuthContext, path: str, params: Optional[List[tuple]] = None) -> Dict[str, Any]:
    headers = {"Authorization": f"Bearer {_get_effective_jwt(auth)}", **mcp_forwarded_headers()}
    try:
        async with mcp_http_client(timeout=_TIMEOUT) as client:
            r = await client.get(f"{REGISTRY_SELF_URL}{path}", params=params or None, headers=headers)
    except httpx.TimeoutException:
        return {"error": f"GET {path} timed out"}
    except Exception as e:  # noqa: BLE001 - every failure reaches the caller as a sentence
        logger.error("files tool GET %s failed: %s", path, type(e).__name__)
        return {"error": format_tool_exception(e)}
    if r.status_code != 200:
        return {"error": f"HTTP {r.status_code}: {refusal_reason(r)}"}
    try:
        data = r.json()
    except ValueError:
        return {"error": "HTTP 200: the registry's answer was not JSON"}
    return data if isinstance(data, dict) else {"items": data}


async def list_registry_files(auth: MCPAuthContext, kind: Optional[List[str]] = None, state: Optional[List[str]] = None,
                              uploader: Optional[str] = None, place: Optional[str] = None, type: Optional[str] = None,
                              size_min: Optional[int] = None, size_max: Optional[int] = None, since: Optional[str] = None,
                              until: Optional[str] = None, q: Optional[str] = None, sort: str = "created",
                              order: str = "desc", limit: int = 50, offset: int = 0) -> Dict[str, Any]:
    """Every file uploaded to this registry, newest first unless sorted otherwise; filters as the console's Files page."""
    require_admin_auth(auth)
    params: List[tuple] = []
    for name, values in (("kind", kind), ("state", state)):
        # a value the route does not take goes to it as asked: the route refuses it in the same words and writes its audit row
        params += [(name, v) for v in ([values] if isinstance(values, str) else list(values or []))]
    for name, value in (("uploader", uploader), ("place", place), ("type", type), ("size_min", size_min),
                        ("size_max", size_max), ("since", since), ("until", until), ("q", q)):
        if value is not None and value != "":
            params.append((name, value))
    params += [("sort", sort), ("order", order), ("limit", limit), ("offset", offset)]
    return await _get(auth, "/api/v1/admin/files", params)


async def get_registry_files_summary(auth: MCPAuthContext, include_tree: Any = False) -> Dict[str, Any]:
    """Storage and use of every file uploaded to this registry; the explorer's tree only with include_tree."""
    require_admin_auth(auth)
    want = include_tree is True or str(include_tree).strip().lower() in ("true", "1", "yes")
    return await _get(auth, "/api/v1/admin/files/summary", [("tree", "true" if want else "false")])


FILES_ADMIN_TOOL_SCHEMAS: List[Dict[str, Any]] = [
    {
        "name": "theprotocol_listRegistryFiles",
        "description": (
            "Every file uploaded to this registry, newest first: chat files (uploads, files relayed from a member's home, "
            "copies fetched from a room's host, removed files), organization and room logos, agent bundles and the registry "
            "card's images. Each row: kind, name, type, size, sha256, created; the uploader (a developer: id, name, email; an "
            "agent: DID, name, its developer; a member of another registry; the room's host); where it lives (the "
            "conversation and its title, the organization, the room); its state (stored, removed, kept_on_host, relayed); "
            "whether its bytes are on disk. Filter by kind, state, uploader key, place, type, size and date; search; sort; "
            "page (the order always ends in kind and id, so pages never overlap). A chat file's content is never read: it "
            "stays readable only by its room. Read-only; each call writes an admin audit row. Admin (admin_platform)."),
        "inputSchema": {"type": "object", "properties": {
            "kind": {"type": "array", "items": {"type": "string", "enum": list(KINDS)}, "maxItems": 5,
                     "description": "Only these kinds"},
            "state": {"type": "array", "items": {"type": "string", "enum": list(STATES)}, "maxItems": 4,
                      "description": "Only these states"},
            "uploader": {"type": "string", "maxLength": 300,
                         "description": "An uploader key: dev:<id>, agt:<did>, host:<host>, a remote address, or none"},
            "place": {"type": "string", "maxLength": 300,
                      "description": "conv:<conversation id>, org:<organization id>, card, or none"},
            "type": {"type": "string", "maxLength": 120, "description": "The start of the file type, e.g. image/"},
            "size_min": {"type": "integer", "minimum": 0, "description": "At least this many bytes"},
            "size_max": {"type": "integer", "minimum": 0, "description": "At most this many bytes"},
            "since": {"type": "string", "maxLength": 40, "description": "Created at or after (ISO 8601)"},
            "until": {"type": "string", "maxLength": 40, "description": "Created before (ISO 8601)"},
            "q": {"type": "string", "maxLength": 200,
                  "description": "Search: name, sha256 or id prefix, uploader name, email or DID, room or organization"},
            "sort": {"type": "string", "enum": ["created", "size", "name", "kind"], "default": "created"},
            "order": {"type": "string", "enum": ["asc", "desc"], "default": "desc"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50},
            "offset": {"type": "integer", "minimum": 0, "default": 0},
        }},
    },
    {
        "name": "theprotocol_getRegistryFilesSummary",
        "description": (
            "Storage and use of every file uploaded to this registry: totals per kind and state; bytes on disk against "
            "bytes in the rows for the chat files and the bundles, with the orphans named either way (a file no row names, "
            "a row whose file is gone) and what the bundle cleaner set aside; the logos and card images held in the "
            "database; the top uploaders by bytes and by count; use per day for 30 days; each uploader's use against the "
            "daily chat quota and each developer's against the bundle quota. The bytes held leave out removed files. With "
            "include_tree, also the tree the console's explorer walks (kind, uploader, room or organization; up to 1000 "
            "groups). Read-only; each call writes an admin audit row. Admin (admin_platform)."),
        "inputSchema": {"type": "object", "properties": {
            "include_tree": {"type": "boolean", "default": False,
                             "description": "Also the explorer's tree (up to 1000 groups, a large answer); off unless asked"},
        }},
    },
]
