"""90-DT (wave 2, M7): every route and every MCP tool a chapter names exists.

The chapters are the console's doc folder (assets/docs: oracle, operator, specs, whitepaper; reference/ is generated
from the code and left out). A route is named as `METHOD /path`, as a table row with a method cell and a path cell, or
as a bare `/api/...` or `/.well-known/...` path. A tool is named as `theprotocol_name`, or as a backticked lowerCamel
name whose first word is the first word of a real tool (`getMyBalance`, `transferUnits(...)`).

Each name is looked up in what really serves it:
  * the registry's routes: the app itself (main.app), walked through every included router, websockets too, plus the
    two routers main.py mounts only behind a switch, so a chapter that names them is right in both states;
  * the ledger's routes (TEG): read from its source by syntax, without importing it (its packages are not in this image;
    CI links the source beside the registry tree, as for tests/test_payout_outcome.py);
  * the tools: the public and admin dispatch tables and the gateway's own tools. An old name that still executes
    (mcp/tool_aliases.py) is wrong in a chapter unless the same line says it is an alias.

How a path matches: a stated method must be one the route takes. A placeholder ({x}, <x>, :x) needs a path parameter
in the route; a literal segment also reaches a path parameter (a request with that value is routed there). A path that
ends in `...` or `*`, and a bare path, name a family: some route must begin with it. A path without the /api front is
read under /api/v1, or under a family the same chapter names ("All paths are under /api/v1/a2a-payment", then a
table of `POST /release` rows).

ELSEWHERE holds the paths of services whose source is not in this repository (the event store, the supply auditor, an
agent's own host): they are not looked up, and an entry leaves the list when the registry or the ledger serves it.
FIELDS holds backticked names that look like tools and are fields; EXAMPLES the names a chapter uses as examples.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

_HERE = Path(__file__).resolve().parent
SRC = _HERE.parent / "src" / "agentvault_registry"
DOCS = SRC / "static" / "new_registry_frontend" / "src" / "assets" / "docs"
FOLDERS = ("oracle", "operator", "specs", "whitepaper")
TEG = _HERE.parent.parent / "agentvault_teg_layer_mvp" / "src" / "teg_core_service"

METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")

# Services whose source is not in this repository: the prefix, and who serves it.
ELSEWHERE = {
    "/api/v1/events": "the event store",
    "/api/v1/projections": "the event store",
    "/api/v1/system/lockdown": "the event store",
    "/api/v1/admin/cross-frame-peers": "the event store",
    "/api/v1/admin/federation-operators": "the event store",
    "/api/v1/federation-governance": "the event store",
    "/api/v1/alerts": "Prometheus",
    "/api/auditor": "the supply auditor",
    "/.well-known/auditor-jwks.json": "the supply auditor",
    "/.well-known/agent-card.json": "an agent's own host",
    "/.well-known/agent.json": "an agent's own host",
    "/a2a": "an agent's own host",
}

# Backticked names that share a first word with a tool and are fields of a card, a result or a policy.
FIELDS = frozenset({
    "agentVersion", "authSchemes", "readOnlyHint", "openWorldHint", "lockPeriod", "lockPremium", "openBooks",
})

# Tool names a chapter uses as examples.
EXAMPLES = frozenset()

# a path may end in one optional part, `/links[/{link_id}]` (90-MV: the room links of 90-RM); verdict() reads it both ways
_MP = re.compile(r"\b(" + "|".join(METHODS) + r")\s+`?(/[^\s`|)\]\[]+(?:\[/[^\s`|\]]+\])?)")
_BARE = re.compile(r"(?<![\w/.:-])(/(?:api|\.well-known)/[^\s`|)\]\[]*(?:\[/[^\s`|\]]+\])?)")
_OPTIONAL_END = re.compile(r"\[(/[^\]]+)\]$")
_CELL_METHOD = re.compile(r"^`?(" + "|".join(METHODS) + r")`?$")
_CELL_PATH = re.compile(r"^`?(/[^\s`]+)`?$")
_PLACEHOLDER = re.compile(r"\{[^}]*\}|<[^>]*>|:[A-Za-z_][\w-]*|\[[^\]]*\]")
_FAMILY_END = ("...", "\u2026", "*")
_ROOTS = ("api", ".well-known")                                  # a path that begins so is never read under /api/v1
_TOOL_PREFIXED = re.compile(r"\btheprotocol_([a-z][a-z0-9]*[A-Z][A-Za-z0-9]*)")
_TOOL_TICKED = re.compile(r"`([a-z][a-z0-9]*[A-Z][A-Za-z0-9]*)(?:\([^`]*\))?`")
_FIRST_WORD = re.compile(r"^[a-z][a-z0-9]*")


# ---------------------------------------------------------------- what serves the names

def _walk(routes, prefix=""):
    """(methods, full path) of every route below `routes`, through included routers and mounts."""
    for r in routes:
        inner = getattr(r, "original_router", None)
        if inner is not None:                                   # an included router (this FastAPI keeps it whole)
            yield from _walk(inner.routes, prefix + (r.include_context.prefix or ""))
            continue
        sub = getattr(r, "routes", None)
        path = getattr(r, "path", None)
        if sub is not None and path is not None and not hasattr(r, "endpoint"):   # a Mount
            yield (frozenset({"*"}), prefix + path + "/*")
            yield from _walk(sub, prefix + path)
            continue
        if path is None:
            continue
        methods = getattr(r, "methods", None)
        yield (frozenset(methods) if methods else frozenset({"GET"}), prefix + path)


def registry_routes():
    from agentvault_registry.main import app
    from agentvault_registry.routers import contracts, oauth_federation

    out = set(_walk(app.routes))
    out |= set(_walk(oauth_federation.router.routes, "/api/v1"))   # main.py: behind OAUTH_TOKEN_EXCHANGE_ENABLED
    out |= set(_walk(contracts.router.routes))                     # main.py: behind LEGACY_CONTRACTS_ENABLED
    return out


def _literal_strings(node, names):
    """The strings an expression can be: a literal, or a name bound to literals (also `a if c else b`)."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.IfExp):
        return _literal_strings(node.body, names) + _literal_strings(node.orelse, names)
    if isinstance(node, ast.Name) and node.id in names:
        return _literal_strings(names[node.id], names)
    if isinstance(node, ast.Attribute) and node.attr == "api_v1_prefix":
        return ["/api/v1"]                                      # teg core/config.py: api_v1_prefix = "/api/v1"
    return []


def _module_file(base: Path, dotted: str) -> Path | None:
    parts = dotted.split(".")
    if parts and parts[0] == "teg_core_service":
        parts = parts[1:]
    f = base.joinpath(*parts).with_suffix(".py")
    return f if f.exists() else None


def _teg_module_routes(f: Path, include_prefixes, seen):
    """Routes declared in one ledger module, and the routers it includes, under each include prefix."""
    if f in seen:
        return set()
    seen = seen | {f}
    tree = ast.parse(f.read_text(encoding="utf-8"))
    names, routers, imports = {}, {}, {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            tgt = node.targets[0].id
            names.setdefault(tgt, node.value)
            v = node.value
            if isinstance(v, ast.Call) and getattr(v.func, "id", getattr(v.func, "attr", "")) in ("APIRouter", "FastAPI"):
                pre = [""]
                for kw in v.keywords:
                    if kw.arg == "prefix":
                        pre = _literal_strings(kw.value, names) or [""]
                routers[tgt] = pre
        elif isinstance(node, ast.ImportFrom) and (node.module or node.level):
            if node.level == 0:
                mod = node.module
            else:
                mod = ".".join(f.relative_to(TEG).with_suffix("").parts[: -node.level]
                               + (tuple(node.module.split(".")) if node.module else ()))
            for a in node.names:
                imports[a.asname or a.name] = (mod, a.name)
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for d in node.decorator_list:
                if not (isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute)
                        and isinstance(d.func.value, ast.Name) and d.func.value.id in routers and d.args):
                    continue
                verb = d.func.attr
                paths = _literal_strings(d.args[0], names)
                if verb in ("get", "post", "put", "patch", "delete", "websocket"):
                    methods = frozenset({"GET" if verb == "websocket" else verb.upper()})
                elif verb == "api_route":
                    methods = frozenset(m for kw in d.keywords if kw.arg == "methods"
                                        for m in _literal_strings_list(kw.value)) or frozenset({"GET"})
                else:
                    continue
                for inc in include_prefixes:
                    for own in routers[d.func.value.id]:
                        for p in paths:
                            out.add((methods, inc + own + p))
        if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "include_router" and node.args:
            arg = node.args[0]
            pre = [""]
            for kw in node.keywords:
                if kw.arg == "prefix":
                    pre = _literal_strings(kw.value, names) or [""]
            target = None
            if isinstance(arg, ast.Attribute) and isinstance(arg.value, ast.Name) and arg.value.id in imports:
                mod, name = imports[arg.value.id]
                target = _module_file(TEG, mod + "." + name) or _module_file(TEG, mod)
            elif isinstance(arg, ast.Name) and arg.id in imports:
                mod, _ = imports[arg.id]
                target = _module_file(TEG, mod)
            if target is not None:
                sub = [i + p for i in include_prefixes for p in pre]
                out |= _teg_module_routes(target, sub, seen)
    return out


def _literal_strings_list(node):
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return [e.value for e in node.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
    return []


def teg_routes():
    assert TEG.is_dir(), f"the ledger's source is not where CI links it: {TEG}"
    return _teg_module_routes(TEG / "main.py", [""], frozenset())


def tool_names():
    from agentvault_registry.mcp import server, server_admin
    from agentvault_registry.mcp.tool_aliases import TOOL_ALIASES
    from agentvault_registry.mcp.tools_gateway import GATEWAY_TOOL_NAMES

    real = set(server.TOOL_DISPATCH) | set(server_admin.ADMIN_TOOL_DISPATCH) | set(GATEWAY_TOOL_NAMES)
    strip = lambda n: n[len("theprotocol_"):] if n.startswith("theprotocol_") else n   # noqa: E731
    return {strip(n) for n in real}, {strip(k): strip(v) for k, v in TOOL_ALIASES.items()}


# ---------------------------------------------------------------- reading the chapters

def _clean(path: str) -> str:
    path = re.split(r"<br|\?|#|\"|'|&quot;", path)[0]
    if path.endswith(_FAMILY_END):
        return path
    return path.rstrip(".,;:")


def _segments(path: str):
    return [s for s in path.strip("/").split("/") if s]


def _is_placeholder(seg: str) -> bool:
    return bool(_PLACEHOLDER.fullmatch(seg)) or "{" in seg or "<" in seg


def _elsewhere(path: str):
    for pre, who in ELSEWHERE.items():
        if path == pre or path.startswith(pre.rstrip("/") + "/"):
            return who
    return None


class Served:
    """The routes of the registry and the ledger, as segment lists."""

    def __init__(self, routes):
        self.routes = [(m, _segments(p)) for m, p in routes]

    def find(self, method, segs, family):
        """'ok', 'method' (the path exists, not with this method) or 'missing'."""
        path_hit = False
        for methods, rs in self.routes:
            if not self._fits(segs, rs, family):
                continue
            path_hit = True
            if method is None or method in methods or "*" in methods:
                return "ok"
        return "method" if path_hit else "missing"

    @staticmethod
    def _fits(segs, rs, family):
        for i, d in enumerate(segs):
            if i >= len(rs):
                return False
            r = rs[i]
            param = r.startswith("{") and r.endswith("}")
            if param and (not family or _is_placeholder(d)):    # a family is named by its words, not by a value
                if r.endswith(":path}"):
                    return True                                 # takes the rest of the path
                continue                                        # a path parameter takes any one segment
            if r == "*" and family is not None:
                return True
            if _is_placeholder(d) or d != r:
                return False
        return family or len(rs) == len(segs) or (len(rs) > len(segs) and rs[len(segs)] == "*")


def verdict(served: Served, method, path, family_bases=()):
    """None when the path is served (or served elsewhere); otherwise why not. A path with an optional last part names two paths:
    both must exist, and the method must be served on one of them (`GET and DELETE /links[/{link_id}]`: GET lists, DELETE withdraws)."""
    path = _clean(path)
    opt = _OPTIONAL_END.search(path)
    if opt:
        readings = (path[: opt.start()], path[: opt.start()] + opt.group(1))
        whys = [_verdict_one(served, method, r, family_bases) for r in readings]
        if all(whys):
            return whys[-1]
        gone = [r for r in readings if _verdict_one(served, None, r, family_bases)]
        return f"no such route ({gone[0]})" if gone else None
    return _verdict_one(served, method, path, family_bases)


def _verdict_one(served: Served, method, path, family_bases=()):
    if _elsewhere(path):
        return None
    segs = _segments(path)
    family = method is None
    whole = family                                              # a bare path may also be one whole route
    if segs and segs[-1] in _FAMILY_END:
        segs, family, whole = segs[:-1], True, False
    if not segs:
        return None
    candidates = [segs]
    if segs[0] not in _ROOTS:
        candidates.append(["api", "v1"] + segs)
        candidates += [_segments(b) + segs for b in family_bases]
    worst = "missing"
    for c in candidates:
        if _elsewhere("/" + "/".join(c)):
            return None
        v = served.find(method, c, family)
        if v == "ok" or (whole and served.find(None, c, False) == "ok"):
            return None
        if v == "method":
            worst = "method"
    return "no route takes this method" if worst == "method" else "no such route"


def route_mentions(text: str):
    """(line number, method or None, path, the families the chapter names) for one chapter."""
    out = []
    lines = text.splitlines()
    named = []                                                  # (line number, family)
    for i, line in enumerate(lines, 1):
        for m in _BARE.finditer(line):
            fam = _clean(m.group(1))
            fam = fam[: -len(next(e for e in _FAMILY_END if fam.endswith(e)))] if fam.endswith(_FAMILY_END) else fam
            if fam.startswith("/api/") and len(_segments(fam)) >= 3:
                named.append((i, fam.rstrip("/")))
    for i, line in enumerate(lines, 1):
        bases = sorted({b for _, b in named})
        seen = set()
        cells = [c.strip() for c in line.strip().strip("|").split("|")] if line.lstrip().startswith("|") else []
        if cells:
            ms = [m.group(1) for c in cells if (m := _CELL_METHOD.match(c))]
            ps = [m.group(1) for c in cells if (m := _CELL_PATH.match(c))]
            if len(ms) == 1 and len(ps) == 1:
                out.append((i, ms[0], ps[0], bases))
                seen.add(_clean(ps[0]))
        for m in _MP.finditer(line):
            p = _clean(m.group(2))
            if p in seen:
                continue
            seen.add(p)
            out.append((i, m.group(1), m.group(2), bases))
        for m in _BARE.finditer(line):
            p = _clean(m.group(1))
            if p in seen or p in ("/api", "/api/"):
                continue
            seen.add(p)
            out.append((i, None, m.group(1), bases))
    return out


def tool_mentions(text: str, first_words, aliases=()):
    out = []
    for i, line in enumerate(text.splitlines(), 1):
        seen = set()
        for m in _TOOL_PREFIXED.finditer(line):
            seen.add(m.group(1))
            out.append((i, m.group(1), line))
        for m in _TOOL_TICKED.finditer(line):
            n = m.group(1)
            fw = _FIRST_WORD.match(n).group(0)
            if n in seen or (fw not in first_words and n not in aliases) or n in FIELDS:
                continue
            seen.add(n)
            out.append((i, n, line))
    return out


def tool_verdict(name, line, real, aliases):
    if name in real or name in EXAMPLES:
        return None
    if name in aliases:
        if "alias" in line.lower():
            return None
        return f"an old name that is never listed: the tool is {aliases[name]}"
    return "no such tool"


def chapters():
    out = []
    for folder in FOLDERS:
        out += sorted((DOCS / folder).glob("*.md"))
    return out


# ---------------------------------------------------------------- the tests

@pytest.fixture(scope="module")
def served():
    return Served(registry_routes() | teg_routes())


@pytest.fixture(scope="module")
def tools():
    return tool_names()


def test_what_serves_the_names_is_read():
    reg, teg = registry_routes(), teg_routes()
    assert len(reg) > 1000, f"the registry's routes were not read: {len(reg)}"
    assert len(teg) > 100, f"the ledger's routes were not read: {len(teg)}"
    for must in ((reg, "POST", "/api/v1/teg/transfer"), (reg, "GET", "/api/v1/ws/events"),
                 (teg, "POST", "/api/v1/admin/reward-fund"), (teg, "POST", "/api/v1/cross-teg/transfer")):
        assert any(must[1] in m and p == must[2] for m, p in must[0]), f"{must[1]} {must[2]} was not read"
    real, aliases = tool_names()
    assert len(real) > 500 and "getMyBalance" in real and "invokeTool" in real
    assert aliases.get("transferTokens") == "transferUnits"
    assert len(chapters()) > 70, f"the chapters were not found under {DOCS}"


def test_every_route_a_chapter_names_exists(served):
    wrong, count = [], 0
    for f in chapters():
        for i, method, path, bases in route_mentions(f.read_text(encoding="utf-8")):
            count += 1
            why = verdict(served, method, path, bases)
            if why:
                wrong.append(f"{f.parent.name}/{f.name}:{i} {method or ''} {_clean(path)}: {why}".replace("  ", " "))
    assert count > 1000, f"too few route names were read ({count}): the reader is broken"
    assert not wrong, "chapters name routes that are not served:\n  " + "\n  ".join(wrong)


def test_an_optional_last_part_is_read_whole_and_both_ways():
    text = "listed and withdrawn with `GET` and `DELETE /api/v1/chat/rooms/{id}/links[/{link_id}]` (the owner)"
    assert [(m, p) for _i, m, p, _b in route_mentions(text)] == [("DELETE", "/api/v1/chat/rooms/{id}/links[/{link_id}]")]
    served = Served({(frozenset({"GET"}), "/api/v1/chat/rooms/{conversation_id}/links"),
                     (frozenset({"DELETE"}), "/api/v1/chat/rooms/{conversation_id}/links/{link_id}")})
    assert verdict(served, "DELETE", "/api/v1/chat/rooms/{id}/links[/{link_id}]") is None
    assert verdict(served, "GET", "/api/v1/chat/rooms/{id}/links[/{link_id}]") is None
    assert verdict(served, "PATCH", "/api/v1/chat/rooms/{id}/links[/{link_id}]") == "no route takes this method"
    assert verdict(served, "DELETE", "/api/v1/chat/rooms/{id}/links[/{link_id}/again]").startswith("no such route")
    assert verdict(served, "GET", "/api/v1/chat/rooms/{id}/lists[/{link_id}]").startswith("no such route")
    assert verdict(served, "GET", "/api/v1/chat/rooms/{id}/links[/{link_id}/again]") == "no such route (/api/v1/chat/rooms/{id}/links/{link_id}/again)"


def test_every_tool_a_chapter_names_exists(tools):
    real, aliases = tools
    first_words = {_FIRST_WORD.match(n).group(0) for n in real if _FIRST_WORD.match(n)}
    wrong, count = [], 0
    for f in chapters():
        for i, name, line in tool_mentions(f.read_text(encoding="utf-8"), first_words, aliases):
            count += 1
            why = tool_verdict(name, line, real, aliases)
            if why:
                wrong.append(f"{f.parent.name}/{f.name}:{i} {name}: {why}")
    assert count > 200, f"too few tool names were read ({count}): the reader is broken"
    assert not wrong, "chapters name tools that do not exist:\n  " + "\n  ".join(wrong)


def test_a_wrong_name_turns_red_and_a_right_one_stays_green(served, tools):
    real, aliases = tools
    red = [
        ("POST", "/api/v1/agents/no-such-door/at-all"),
        ("DELETE", "/api/v1/teg/transfer"),                     # the route exists, not with this method
        ("GET", "/api/v1/admin/reward-fund"),                   # the ledger's route takes POST
        ("POST", "/no-such-family/x"),
        (None, "/api/v1/no-such-family/..."),
    ]
    for m, p in red:
        assert verdict(served, m, p), f"{m} {p} should be red"
    green = [
        ("POST", "/api/v1/teg/transfer"),
        ("POST", "/teg/transfer"),                              # read under /api/v1
        ("GET", "/api/v1/agents/{did}"),
        ("GET", "/api/v1/agents/<did>"),
        ("POST", "/api/v1/admin/reward-fund"),
        (None, "/api/v1/agora/..."),
        (None, "/api/v1/agora"),
        ("GET", "/api/v1/events/export"),                       # served elsewhere
    ]
    for m, p in green:
        assert verdict(served, m, p) is None, f"{m} {p} should be green: {verdict(served, m, p)}"
    assert verdict(served, "POST", "/settlements/{id}/approve", ["/api/v1/federation/disputes"]) is None
    assert verdict(served, "POST", "/settlements/{id}/approve", ["/api/v1/agora"])
    rows = route_mentions("| `GET` | `/api/v1/teg/transfer` | x |\n| POST | /api/v1/teg/transfer | y |\n")
    assert [(m, p) for _, m, p, _ in rows] == [("GET", "/api/v1/teg/transfer"), ("POST", "/api/v1/teg/transfer")]
    assert verdict(served, "GET", "/api/v1/teg/transfer")
    assert tool_verdict("getMyBalancez", "", real, aliases) == "no such tool"
    assert tool_verdict("transferTokens", "calls `transferTokens`", real, aliases)
    assert tool_verdict("transferTokens", "the old name keeps working as an alias", real, aliases) is None
    assert tool_verdict("getMyBalance", "", real, aliases) is None
    fw = {_FIRST_WORD.match(n).group(0) for n in real}
    found = [n for _, n, _ in tool_mentions("calls `getMyBalancez` and theprotocol_noSuchTool, `lockPeriod`", fw)]
    assert found == ["noSuchTool", "getMyBalancez"]
    found = [n for _, n, _ in tool_mentions("`stakeTokens` / `unstakeTokens`", fw, aliases)]
    assert found == ["stakeTokens", "unstakeTokens"]           # an old name is read even where no tool begins so


def test_the_lists_beside_the_check_stay_short_and_true(served, tools):
    real, _ = tools
    text = "\n".join(f.read_text(encoding="utf-8") for f in chapters())
    assert len(ELSEWHERE) <= 16 and len(FIELDS) <= 12 and len(EXAMPLES) <= 12
    for pre, who in ELSEWHERE.items():
        assert pre in text, f"{pre} ({who}) is named by no chapter: drop it from ELSEWHERE"
        saved = dict(ELSEWHERE)
        ELSEWHERE.clear()
        try:
            assert verdict(served, None, pre), f"{pre} is served here now: drop it from ELSEWHERE"
        finally:
            ELSEWHERE.update(saved)
    first_words = {_FIRST_WORD.match(n).group(0) for n in real if _FIRST_WORD.match(n)}
    for n in FIELDS:
        assert _FIRST_WORD.match(n).group(0) in first_words, f"{n} would not be read as a tool: drop it from FIELDS"
    for n in FIELDS | EXAMPLES:
        assert n not in real, f"{n} is a real tool now: drop it from FIELDS or EXAMPLES"
        assert f"`{n}" in text, f"{n} stands in no chapter: drop it from FIELDS or EXAMPLES"
