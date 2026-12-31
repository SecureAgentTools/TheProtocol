"""90-MV: the largest page each route and each MCP tool takes, for tests/test_page_sizes_within_route_bounds_90mv.py (helper, not a test).

It runs in a process of its own, because it loads tests/mcp_request_survey.py (that file replaces httpx's send for its whole process and
mounts every optional router a frame can serve). Reads from stdin {"rest": [[method, path, [keys]], ...], "keys": [...]}, where a path's
variable parts are already filled in; writes to stdout, for each REST site, the route the app serves it with (found the way the app finds
it, in serving order) and the maximum that route declares for each key, in its query or its body; and, for every tool of both surfaces,
the maximum its inputSchema states for each key (the route's own, where route_constraints added it).

    python page_bounds_child.py < sites.json
"""
from __future__ import annotations

import json
import sys
from typing import Any, Dict, Optional

import mcp_request_survey as S  # noqa: E402  (mounts every optional router, as the census does)
from agentvault_registry.main import app  # noqa: E402

SPEC = app.openapi()


def _deref(sc: Any, depth: int = 0) -> Dict[str, Any]:
    if not isinstance(sc, dict) or depth > 8:
        return {}
    ref = sc.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/components/schemas/"):
        return _deref(SPEC.get("components", {}).get("schemas", {}).get(ref.rsplit("/", 1)[1], {}), depth + 1)
    return sc


def _maximum(sc: Any) -> Optional[float]:
    """The bound a schema states: its maximum, or its exclusiveMaximum less one (whole numbers), through anyOf/allOf (Optional[int])."""
    sc = _deref(sc)
    for k in ("maximum", "exclusiveMaximum"):
        if isinstance(sc.get(k), (int, float)) and not isinstance(sc.get(k), bool):
            return sc[k] if k == "maximum" else sc[k] - 1
    for k in ("anyOf", "allOf", "oneOf"):
        for part in sc.get(k) or []:
            m = _maximum(part)
            if m is not None:
                return m
    return None


def _route(method: str, path: str):
    route, _child, miss = S.find_route(method, path)
    if route is None and miss == "NO_ROUTE":       # the same path with or without its closing slash
        other = path[:-1] if path.endswith("/") else path + "/"
        route, _child, miss = S.find_route(method, other)
    return route, miss


def rest_site(method: str, path: str, keys) -> Dict[str, Any]:
    route, miss = _route(method, path)
    if route is None or getattr(route, "dependant", None) is None:
        return {"miss": miss or "NO_ROUTE"}
    tmpl = getattr(route, "path_format", None) or getattr(route, "path", None)
    op = (SPEC.get("paths", {}).get(tmpl) or {}).get(method.lower())
    if op is None:
        return {"route": tmpl, "miss": "NOT_IN_OPENAPI"}
    query = {p["name"]: p.get("schema") for p in op.get("parameters") or [] if p.get("in") == "query"}
    body = {}
    for media in ((op.get("requestBody") or {}).get("content") or {}).values():
        body.update(_deref(media.get("schema")).get("properties") or {})
    out: Dict[str, Any] = {}
    for k in keys:
        if k in query:
            out[k] = {"where": "query", "max": _maximum(query[k])}
        elif k in body:
            out[k] = {"where": "body", "max": _maximum(body[k])}
        else:
            out[k] = {"where": None, "max": None}
    return {"route": tmpl, "keys": out}


def tools(keys) -> Dict[str, Dict[str, Any]]:
    from agentvault_registry.mcp import server, server_admin
    out: Dict[str, Dict[str, Any]] = {}
    for surface, schemas in (("agent", server.ALL_TOOL_SCHEMAS), ("admin", server_admin.ADMIN_TOOL_SCHEMAS)):
        for sc in schemas:
            if not isinstance(sc, dict) or "name" not in sc:
                continue
            props = (sc.get("inputSchema") or {}).get("properties") or {}
            entry = out.setdefault(sc["name"], {})
            entry[surface] = {k: {"declared": k in props, "max": _maximum(props.get(k))} for k in keys}
    return out


def main() -> None:
    asked = json.load(sys.stdin)
    keys = asked["keys"]
    rest = [rest_site(m, p, ks) for m, p, ks in asked["rest"]]
    json.dump({"rest": rest, "tools": tools(keys)}, sys.stdout)


if __name__ == "__main__":
    main()
