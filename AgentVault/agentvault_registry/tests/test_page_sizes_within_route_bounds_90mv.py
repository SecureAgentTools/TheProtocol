"""90-MV: no page a test asks for is larger than its route takes.

Four walks asked a room's list for 100 lines where the route takes at most 50: the route answered 422, the walk read the answer as an
empty list, and a check that wanted "nothing" saw nothing whatever the room held. This test reads every `limit=`, `page_size=` and
`per_page=` with a number that the console suite (e2e/suite, TypeScript) and the API tests (api_tests, the federation suite and the
treaty package among them) ask for, finds what each is asked of, and compares the number with the maximum that route or tool declares:

- a query string in a path ("/api/v1/...?limit=100"), and a dict of such keys passed to a call that names a path ("params={...}" or a
  body), go to the route the app serves that path with, found as the app finds it (tests/page_bounds_child.py, the app with every
  optional router, in its own process) and read in the app's OpenAPI;
- a dict passed to a call that names an MCP tool (by its name, or a module constant holding it) goes to the tool's inputSchema, where
  mcp/route_constraints.py states the route's bound when the tool's own schema says nothing.

A number above the maximum is red, with file, line, route or tool and maximum. A site whose route or tool cannot be named is listed in
UNNAMED with the reason, and a site that cannot be named and is not listed is red too, so nothing is passed over.
"""
from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
SRC = HERE.parent / "src" / "agentvault_registry"
API_TESTS = SRC / "api_tests"
CONSOLE_SUITE = SRC / "static" / "new_registry_frontend" / "e2e" / "suite"
KEYS = ("limit", "page_size", "per_page")
QUERY = re.compile(r"[?&](limit|page_size|per_page)=(\d+)\b")
METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
FILLER = "1"          # a variable part of a path, filled in to find the route the app serves the path with
MARK = "\x00"         # a formatted value inside a Python f-string, until it is filled


@dataclass
class Site:
    file: str                      # relative to the registry package
    line: int
    key: str
    value: int
    text: str                      # the source line, stripped
    method: str = "GET"
    path: str = ""                 # the REST path, its variable parts filled
    names: List[str] = field(default_factory=list)    # the strings of the call that may name a tool
    tool: str = ""
    why: str = ""                  # why no route or tool could be named

    @property
    def where(self) -> str:
        return f"{self.file}:{self.line}"


def _rel(f: Path) -> str:
    return str(f.relative_to(SRC))


def fill(text: str) -> str:
    """A path with its variable parts (${...} in TypeScript, the formatted values of an f-string) filled in, its query cut off."""
    out, i = [], 0
    while i < len(text):
        if text.startswith("${", i):
            depth, j = 1, i + 2
            while j < len(text) and depth:
                depth += {"{": 1, "}": -1}.get(text[j], 0)
                j += 1
            out.append(FILLER)
            i = j
            continue
        out.append(FILLER if text[i] == MARK else text[i])
        i += 1
    return "".join(out).split("?", 1)[0]


# ── the console suite: query strings in its TypeScript ─────────────────────────────────────────────────────────────────────
# a file whose paths are not the registry's
OTHER_HOSTS = {"support/mail.ts": "the mail catcher's own API (Mailpit), not a route of the registry"}


def console_sites() -> Iterator[Site]:
    for f in sorted(CONSOLE_SUITE.rglob("*.ts")):
        rel = str(f.relative_to(CONSOLE_SUITE))
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            for m in QUERY.finditer(line):
                prefix = line[:m.start()]
                site = Site(f"e2e/suite/{rel}", n, m.group(1), int(m.group(2)), line.strip())
                said = re.findall(r"['\"`](GET|POST|PUT|PATCH|DELETE)['\"`]", prefix)
                site.method = said[-1] if said else "GET"
                at = prefix.rfind("/api/")
                if rel in OTHER_HOSTS:
                    site.why = OTHER_HOSTS[rel]
                elif at < 0:
                    site.why = "the path is not in the same string (a part of a path joined elsewhere)"
                else:
                    site.path = fill(prefix[at:])
                yield site


# ── the API tests: query strings, and dicts passed to a call that names a path or a tool ───────────────────────────────────
def _module(f: Path) -> str:
    return ".".join(("agentvault_registry",) + f.relative_to(SRC).with_suffix("").parts)


def _constants(tree: ast.Module) -> Dict[str, str]:
    """The module's own string constants: NAME = "...", an f-string of such names (TESTER = f"{ADMIN}/api-test"), a helper called with
    one string (TAPE = _t("getAgoraTape"): the string, which may name a tool), and the same unpacked (A, B = x, y)."""
    out: Dict[str, str] = {}
    for _round in range(3):                       # a constant built from one defined further down is found in a later round
        for node in tree.body:
            if not isinstance(node, ast.Assign):
                continue
            for target in node.targets:
                pairs = [(target, node.value)]
                if isinstance(target, ast.Tuple) and isinstance(node.value, ast.Tuple) and len(target.elts) == len(node.value.elts):
                    pairs = list(zip(target.elts, node.value.elts))
                for t, v in pairs:
                    if not isinstance(t, ast.Name):
                        continue
                    if isinstance(v, ast.Call) and len(v.args) == 1 and not v.keywords:
                        v = v.args[0]
                    text = _text(v, out)
                    if text is not None and MARK not in text:
                        out[t.id] = text
    return out


def _text(node: ast.AST, names: Dict[str, str]) -> Optional[str]:
    """A string node's text, or the constant a name holds; an f-string's formatted values are the constants they name, else marked;
    a sum of such strings is joined."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(v.value if isinstance(v, ast.Constant) else
                       names.get(v.value.id, MARK) if isinstance(v, ast.FormattedValue) and isinstance(v.value, ast.Name) else MARK
                       for v in node.values)
    if isinstance(node, ast.Name):
        return names.get(node.id)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _text(node.left, names), _text(node.right, names)
        return None if left is None or right is None else left + right
    return None


def _top_sum(node: ast.AST) -> ast.AST:
    """The whole sum a string is a part of ("/api/v1/x" + "?limit=5"), or the string itself."""
    while isinstance(getattr(node, "_up", None), ast.BinOp) and isinstance(node._up.op, ast.Add):   # type: ignore[attr-defined]
        node = node._up                                                                               # type: ignore[attr-defined]
    return node


def _neighbours(node: ast.AST, names: Dict[str, str]) -> List[str]:
    """The strings beside a dict that is not passed straight to a call: the other entries of the dict it is a value of
    ({"path": "/api/v1/...", "params": {...}}, {"name": "theprotocol_x", "args": {...}}), or the other items of its tuple or list
    (("/api/v1/...", {...}))."""
    parent = getattr(node, "_up", None)
    if isinstance(parent, ast.Dict):
        return [t for t in (_text(v, names) for v in parent.values if v is not node) if t is not None]
    if isinstance(parent, (ast.Tuple, ast.List)):
        return [t for t in (_text(e, names) for e in parent.elts if e is not node) if t is not None]
    return []


def _call_of(node: ast.AST) -> Tuple[Optional[ast.Call], Optional[str]]:
    """The call a node is passed to straight (as an argument or a keyword's value), and the keyword's name."""
    parent = getattr(node, "_up", None)
    if isinstance(parent, ast.keyword):
        call = getattr(parent, "_up", None)
        return (call, parent.arg) if isinstance(call, ast.Call) else (None, None)
    if isinstance(parent, ast.Call) and node in parent.args:
        return parent, None
    return None, None


def _strings(call: ast.Call, names: Dict[str, str]) -> List[str]:
    return [t for t in (_text(a, names) for a in list(call.args) + [k.value for k in call.keywords]) if t is not None]


def _above_call(call: ast.Call, names: Dict[str, str]) -> List[str]:
    """A call that is the value of a dict entry ({"theprotocol_x": Contract(arguments={...})}): the entry's key."""
    parent = getattr(call, "_up", None)
    if isinstance(parent, ast.Dict):
        for k, v in zip(parent.keys, parent.values):
            if v is call and k is not None:
                t = _text(k, names)
                return [t] if t is not None else []
    return []


def api_test_sites() -> Iterator[Site]:
    files = sorted(f for f in API_TESTS.rglob("*.py") if "__pycache__" not in f.parts)
    trees: Dict[Path, Tuple[ast.Module, List[str]]] = {}
    consts: Dict[str, Dict[str, str]] = {}
    for f in files:
        src = f.read_text(encoding="utf-8")
        tree = ast.parse(src)
        for node in ast.walk(tree):
            for child in ast.iter_child_nodes(node):
                child._up = node                                      # type: ignore[attr-defined]
        trees[f] = (tree, src.splitlines())
        consts[_module(f)] = _constants(tree)
    for f, (tree, lines) in trees.items():
        names = dict(consts[_module(f)])
        for node in tree.body:                                        # constants imported from another API test module
            if isinstance(node, ast.ImportFrom) and node.module in consts:
                for alias in node.names:
                    if alias.name in consts[node.module]:
                        names[alias.asname or alias.name] = consts[node.module][alias.name]
        seen_sums = set()
        for node in ast.walk(tree):
            text = None
            if isinstance(node, ast.JoinedStr) or (isinstance(node, ast.Constant) and isinstance(node.value, str)
                                                   and not isinstance(getattr(node, "_up", None), ast.JoinedStr)):
                whole = _top_sum(node)
                if whole is not node and id(whole) in seen_sums:
                    continue
                seen_sums.add(id(whole))
                text = _text(whole, names) if whole is not node else None
                if text is None:                      # a sum with a part no constant names: the string alone
                    whole, text = node, _text(node, names)
            if text is not None:
                for m in QUERY.finditer(text):
                    site = Site(_rel(f), node.lineno, m.group(1), int(m.group(2)), lines[node.lineno - 1].strip())
                    call, _kw = _call_of(whole)
                    said = [s for s in (_strings(call, names) if call else []) if s in METHODS]
                    site.method = said[0] if said else "GET"
                    at = text[:m.start()].rfind("/api/")
                    if at < 0:
                        site.why = "the path is not in the same string (a part of a path joined elsewhere)"
                    else:
                        site.path = fill(text[at:m.start()])
                    yield site
            if isinstance(node, ast.Dict):
                for k, v in zip(node.keys, node.values):
                    if not (isinstance(k, ast.Constant) and k.value in KEYS and isinstance(v, ast.Constant)
                            and isinstance(v.value, int) and not isinstance(v.value, bool)):
                        continue
                    site = Site(_rel(f), v.lineno, k.value, v.value, lines[v.lineno - 1].strip())
                    call, kw = _call_of(node)
                    strings = _strings(call, names) if call is not None else _neighbours(node, names)
                    if call is None and not strings:
                        site.why = "the dict is not passed straight to a call, and nothing beside it names a path or a tool"
                        yield site
                        continue
                    paths = [s for s in strings if "/api/" in s]
                    if paths:
                        said = [s for s in strings if s in METHODS]
                        site.method = said[0] if said else "GET"
                        site.path = fill(paths[0][paths[0].find("/api/"):])
                    else:
                        site.names = strings + (_above_call(call, names) if call is not None else [])
                        if not site.names:
                            site.why = f"the call ({ast.unparse(call.func)[:60]}) names no path and no tool"
                    yield site


# ── the routes' and tools' own bounds ─────────────────────────────────────────────────────────────────────────────────────
def bounds(sites: List[Site]) -> Dict[str, Any]:
    rest = sorted({(s.method, s.path) for s in sites if s.path})
    asked = {"keys": list(KEYS), "rest": [[m, p, list(KEYS)] for m, p in rest]}
    env = {**os.environ, "PYTHONPATH": str(HERE.parent / "src") + os.pathsep + str(HERE.parent), "PYTHONDONTWRITEBYTECODE": "1"}
    r = subprocess.run([sys.executable, str(HERE / "page_bounds_child.py")], input=json.dumps(asked), env=env,
                       cwd=str(HERE.parent), capture_output=True, text=True, timeout=900)
    assert r.returncode == 0, f"page_bounds_child.py failed ({r.returncode}): {r.stderr[-3000:]}"
    got = json.loads(r.stdout.strip().splitlines()[-1])
    return {"rest": {(m, p): res for (m, p), res in zip(rest, got["rest"])}, "tools": got["tools"]}


def _tool(site: Site, tools: Dict[str, Any]) -> str:
    for s in site.names:
        for name in (s, f"theprotocol_{s}"):
            if name in tools:
                return name
    return ""


def judged(sites: List[Site], known: Dict[str, Any]) -> Tuple[List[str], List[Tuple[Site, str]], int]:
    """(what is above its bound, the sites no route or tool could be named for with why, how many were compared)."""
    over, unnamed, compared = [], [], 0
    for s in sites:
        if s.path:
            res = known["rest"][(s.method, s.path)]
            if "miss" in res:
                unnamed.append((s, f"{s.method} {s.path}: {res['miss']}"))
                continue
            entry = res["keys"][s.key]
            compared += 1
            if entry["max"] is not None and s.value > entry["max"]:
                over.append(f"{s.where}: {s.key}={s.value} asked of {s.method} {res['route']} ({entry['where']}), "
                            f"which takes at most {entry['max']}: {s.text[:140]}")
            continue
        if s.why:
            unnamed.append((s, s.why))
            continue
        s.tool = _tool(s, known["tools"])
        if not s.tool:
            unnamed.append((s, f"none of the call's strings names a tool or a path ({', '.join(map(repr, s.names))[:120]})"))
            continue
        maxima = {surface: b[s.key]["max"] for surface, b in known["tools"][s.tool].items()
                  if b[s.key]["declared"] and b[s.key]["max"] is not None}
        compared += 1
        above = {surface: m for surface, m in maxima.items() if s.value > m}
        if above:
            over.append(f"{s.where}: {s.key}={s.value} asked of the tool {s.tool}, which takes at most "
                        f"{', '.join(f'{m} ({surface})' for surface, m in sorted(above.items()))}: {s.text[:140]}")
    return over, unnamed, compared


# Why a site's route or tool cannot be named here
PART = "a part of a path, joined to its base elsewhere: the base is not in the same string"
MAIL = "the mail catcher's own API (Mailpit), not a route of the registry"
EVENT_STORE = "the event store's own API (agentvault-event-store, outside this repository), not a route of the registry"
GRAFANA = "Grafana's API, not a route of the registry"
BOUND_PROBE = "the pagination partition's bound probes, sent so that a route refuses or caps them (contracts/pagination_partition.py)"
NO_ROUTE_SEED = "a seed lookup of real ids whose path no route of the registry serves: it finds nothing and the seed goes on"
BUILT_APART = "arguments or a body built apart from the call that sends them (a builder, a table, a variable)"

# A site whose route or tool cannot be named, by file and source line, with why it stays so (90-MV).
UNNAMED: Dict[Tuple[str, str], str] = {
    ("api_tests/base.py", "(\"/api/v1/admin/federation/peers?limit=10\", \"peer_id\", (\"id\", \"peer_id\")),"): NO_ROUTE_SEED,
    ("api_tests/base.py", "(\"/api/v1/federation/licenses?limit=10\", \"license_id\", (\"id\", \"license_id\")),"): NO_ROUTE_SEED,
    ("api_tests/base.py", "test_path_override = \"/discover?query=test&limit=5\""): PART,
    ("api_tests/categories/enhanced_tokenomics/test_enhanced_tokenomics.py", "params={\"limit\": 10}  # Add query parameter"): BUILT_APART,
    ("api_tests/contracts/anp_command.py", "return {\"query\": \"test\", \"limit\": 10}"): BUILT_APART,
    ("api_tests/contracts/earned_ad_compared_mine.py", "args = {**args, \"limit\": 100}"): BUILT_APART,
    ("api_tests/contracts/earned_ad_compared_money.py", "\"params\": {\"event_type\": XTEG_FUNDED, \"limit\": 50}})"): EVENT_STORE,
    ("api_tests/contracts/earned_ad_compared_private.py", "asked += [(f\"/api/v1/events/aggregate/{quote(d, safe=':@._-')}\", {\"limit\": 100, \"sort_order\": \"desc\"}) for d in dids]"): EVENT_STORE,
    ("api_tests/contracts/earned_ad_compared_private.py", "asked = [(\"/api/v1/events/\", {\"event_type\": um.TRANSFER, \"limit\": 200})]"): EVENT_STORE,
    ("api_tests/contracts/earned_ad_open_order.py", "{\"path\": \"/api/v1/events/\", \"params\": {\"event_type\": HELD, \"limit\": 200}})"): EVENT_STORE,
    ("api_tests/contracts/earned_ad_compared_trade.py", "\"path\": f\"/api/v1/events/aggregate/{quote(did, safe=':@._-')}\", \"params\": {\"limit\": 100, \"sort_order\": \"desc\"}})"): EVENT_STORE,
    ("api_tests/contracts/earned_ad_open_order.py", "\"params\": {\"limit\": 100, \"sort_order\": \"desc\"}})"): EVENT_STORE,
    ("api_tests/contracts/earned_ad_reads_net.py", "held += len(_event_list(await ctx.event_store(\"/api/v1/events/\", {\"event_type\": event_type, \"limit\": 1})))"): EVENT_STORE,
    ("api_tests/contracts/earned_ad_reads_net.py", "{\"limit\": 1000, \"sort_order\": \"desc\"})"): EVENT_STORE,
    ("api_tests/contracts/earned_ad_reads_ops.py", "FIVE = lambda before: {\"limit\": 5}                                                             # noqa: E731"): BUILT_APART,
    ("api_tests/contracts/earned_ad_reads_ops.py", "GRAFANA_LIST = {\"path\": \"/api/search\", \"params\": {\"type\": \"dash-db\", \"limit\": 1}}"): GRAFANA,
    ("api_tests/contracts/earned_ad_reads_ops.py", "args=lambda before: {\"path\": \"/api/v1/events/\", \"params\": {\"limit\": 1}},"): EVENT_STORE,
    ("api_tests/contracts/earned_ad_reads_ops.py", "got = await ctx.event_store(\"/api/v1/events/\", {\"event_type\": t, \"limit\": 1})"): EVENT_STORE,
    ("api_tests/contracts/earned_ad_reads_ops.py", "sweep_args={\"path\": \"/api/v1/events/\", \"params\": {\"limit\": 1}}, personal=True),"): EVENT_STORE,
    ("api_tests/contracts/frame_federation.py", "return {\"search\": \"test\", \"tags\": [\"service\"], \"limit\": 10}"): BUILT_APART,
    ("api_tests/contracts/mcp_admin_lifecycles.py", "\"params\": {\"limit\": 5}},"): GRAFANA,
    ("api_tests/contracts/mcp_admin_lifecycles.py", "{\"path\": \"/api/v1/events/\", \"params\": {\"limit\": 5}},"): EVENT_STORE,
    ("api_tests/contracts/pagination_partition.py", "(\"limit=0\", {\"limit\": 0, \"offset\": 0}),"): BOUND_PROBE,
    ("api_tests/contracts/pagination_partition.py", "(\"limit=5000\", {\"limit\": 5000, \"offset\": 0}),"): BOUND_PROBE,
    ("api_tests/es_event_verifier.py", "params={\"since\": since_iso, \"event_type\": _name, \"limit\": 50},"): EVENT_STORE,
    ("api_tests/federation_suite/tests/test_chat_g1_federation.py", "args: Dict[str, Any] = {\"conversation_id\": conv_id, \"limit\": 50}"): BUILT_APART,
    ("api_tests/federation_suite/tests/test_cross_frame_economic_flows.py", "{\"path\": \"/api/v1/events/\", \"params\": {\"limit\": 1}},"): EVENT_STORE,
    ("api_tests/federation_suite/tests/test_idempotency_key_real_dedup.py", "{\"path\": \"/api/v1/events/?event_type=TokensTransferred&limit=20\"},"): EVENT_STORE,
    ("api_tests/federation_suite/tests/test_idempotency_key_real_dedup.py", "{\"path\": \"/api/v1/events/?event_type=TokensTransferred&limit=50\"},"): EVENT_STORE,
    ("api_tests/federation_suite/tests/test_idempotency_key_real_dedup.py", "{\"path\": \"/api/v1/events/?event_type=TransactionFeeCollected&limit=20\"},"): EVENT_STORE,
    ("api_tests/request_bodies.py", "\"limit\": 10"): BUILT_APART,
    ("api_tests/request_bodies.py", "\"rule_path\": \"apitest_sweep_simulation/allow\", \"limit\": 5}"): BUILT_APART,
    ("e2e/suite/lifecycles/162-chat-line-erased-on-both-registries.spec.ts", "const listHost = () => listOf(hostRead('/messages?limit=50'), 'this registry\\'s')"): PART,
    ("e2e/suite/lifecycles/162-chat-line-erased-on-both-registries.spec.ts", "const listPeer = () => listOf(peerRead('/messages?limit=50'), 'the peer\\'s')"): PART,
    ("e2e/suite/support/mail.ts", "const b = await read(`/api/v1/search?query=${encodeURIComponent(`to:\"${address}\"`)}&limit=100`)"): MAIL,
}


def _sites() -> List[Site]:
    return list(console_sites()) + list(api_test_sites())


def test_no_page_asked_for_is_larger_than_its_route_or_tool_takes():
    sites = _sites()
    assert sum(1 for s in sites if s.file.startswith("e2e/")) > 20 and sum(1 for s in sites if not s.file.startswith("e2e/")) > 150
    known = bounds(sites)
    over, unnamed, compared = judged(sites, known)
    assert compared > 150, f"only {compared} sites were compared with a bound"
    assert over == [], "\n".join(over)
    listed = {(s.file, s.text): why for s, why in unnamed}
    assert sorted(set(listed) - set(UNNAMED)) == [], "sites whose route or tool cannot be named, not in UNNAMED:\n" + "\n".join(
        f"{f}: {t[:120]}  [{listed[(f, t)]}]" for f, t in sorted(set(listed) - set(UNNAMED)))
    assert sorted(set(UNNAMED) - set(listed)) == [], "UNNAMED lists sites that are named now, or gone:\n" + "\n".join(
        f"{f}: {t[:120]}" for f, t in sorted(set(UNNAMED) - set(listed)))
