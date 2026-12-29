"""Whether a call's arguments bind to the tool the way the MCP dispatcher binds them (mcp/arguments.refuse_unbindable).

The dispatcher takes agent_jwt and capability_token out first, then binds what is left to the tool function's own
signature: after the caller's auth context where the tool needs one, before the tool runs. Arguments that do not bind
are refused as "Invalid params" (-32602) and the tool never runs. A stand-in registry that answers any arguments lets
such a call through; this is the dispatcher's own rule for the tests that stand in for it.
"""
from __future__ import annotations

from typing import Any, Dict, Mapping, Optional

TAKEN_FIRST = ("agent_jwt", "capability_token")     # mcp/server.py pops both before it binds


def _servers():
    from agentvault_registry.mcp import server, server_admin
    return server, server_admin


def bind_problem(tool: str, args: Mapping[str, Any], *, admin: Optional[bool] = None) -> Optional[str]:
    """The dispatcher's refusal for `args` to `tool` ("theprotocol_..." or the bare name), or None when they bind.
    `admin` names the server (True: /mcp/admin, False: /mcp); None tries the public one, then the admin one. A tool
    that neither server dispatches answers None: there is nothing to bind to."""
    from agentvault_registry.mcp.arguments import ToolArgumentsRefused, refuse_unbindable
    server, server_admin = _servers()
    name = tool if tool.startswith("theprotocol_") else f"theprotocol_{tool}"
    rest: Dict[str, Any] = {k: v for k, v in dict(args).items() if k not in TAKEN_FIRST}
    order = [admin] if admin is not None else [False, True]
    for on_admin in order:
        if on_admin:
            fn = server_admin.ADMIN_TOOL_DISPATCH.get(name)
            prefix = () if name in server_admin.ADMIN_NO_AUTH_TOOLS else (None,)
        else:
            fn = server.TOOL_DISPATCH.get(name)
            prefix = (None,) if name in server.AUTH_REQUIRED_TOOLS else ()
        if fn is None:
            continue
        try:
            refuse_unbindable(fn, prefix, rest)
        except ToolArgumentsRefused as e:
            return f"Invalid params: {e}"
        return None
    return None
