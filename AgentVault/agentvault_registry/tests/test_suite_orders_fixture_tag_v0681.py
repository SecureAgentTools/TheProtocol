"""V0681 80-FT: every Guild order a test suite posts carries the fixture tag.

V0681 80-F2 (routers/guild.FIXTURE_TAG_PREFIX): the board leaves out an order carrying `fixture:<suite>` in required_skills.
The board is the console's list, the federation board other registries read, and the MCP list. This guard reads the two
suites that post real orders and fails on a post whose body does not carry the tag:
- the API tests (api_tests/: the MCP tester's lifecycle and earned contracts, the federation suite), Python, read as a syntax
  tree. A post is a call naming an order-posting tool (guildPostOrder, guildOrgPost, theprotocol_ or not, directly or through
  a module constant) or a POST to the order routes (/api/v1/guild/orders, /api/v1/org-orders/<org>, and since 91-CW the
  organization's own door /api/v1/organizations/<org>/work-orders), with an order's body:
  a dict literal naming a title (the route requires one), or a name bound to one in the function (the latest binding
  before the call, in the innermost function that binds it). Its required_skills must be a list from api_tests/fixture_tags.py or
  a literal list of fixture: tags. The MCP contract table's order tools must not be called (skip_reason), must expect a
  refusal, or must carry the tag.
- the console suite (e2e/suite/), TypeScript, read as text: every api.json('POST', <an order route>, ...) call must carry
  required_skills from support/guildFixture.ts (FIXTURE_TAGS) or a literal fixture: tag.

The one named exception is 21-guild. It posts through the console's form and tests the board itself, so its orders are
untagged; its afterEach cancels an order a failed run leaves open. The guard holds the exception to that.

What this guard cannot see, named:
- an order posted through the console's form (21-guild, and 157-guild-post-network-bids and 163-org-order-won-on-the-other-registry,
  which type the tag into the post page's skills and assert it on the order):
  the product builds the request, not the spec;
- a body built any other way than a dict literal or a name bound to one (dict(...), a merge, a body passed in from a caller);
- a tool name or route computed at run time;
- the API tester's generic sweep (routers/admin_api_test._synthesize_body), which on a 422 synthesizes a body from the
  OpenAPI schema. Measured 2026-11-30: none of the last 30 days' orders on sbx-alpha bears a synthesized title;
- a person's tutorial track that posts an order (views/Tutorials/data/guildAgreedTest.track.ts), which the MCP tester's
  executeTutorial also runs: a tutorial, not a suite, and its order is the lesson's;
- orders posted outside AgentVault (the stack's scripts, ad hoc probes: sbx-alpha holds a settled "Firms-count probe" order
  whose poster is in neither tree).
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

_HERE = Path(__file__).resolve().parent
SRC = _HERE.parent / "src" / "agentvault_registry"
API_TESTS = SRC / "api_tests"
CONSOLE_SUITE = SRC / "static" / "new_registry_frontend" / "e2e" / "suite"
GUILD_ROUTER = SRC / "routers" / "guild.py"

ORDER_TOOLS = {"guildPostOrder", "guildOrgPost"}
ORDER_ROUTE = re.compile(r"^(?:/api/v1)?(?:/guild/orders|/org-orders/[^/]+|/organizations/[^/]+/work-orders)/?$")   # 91-CW: the last
EXCEPTION = "lifecycles/21-guild.spec.ts"


def _tool(value) -> bool:
    return isinstance(value, str) and value.removeprefix("theprotocol_") in ORDER_TOOLS


def _route_text(node) -> str | None:
    """A route's static text: a string, or an f-string with each placeholder as one segment."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(v.value if isinstance(v, ast.Constant) else "{x}" for v in node.values)
    return None


def _module_facts(tree: ast.Module) -> tuple[dict, set]:
    """The module's string constants (NAME = "x", and A, B = "x", "y") and the names bound to fixture_tags lists."""
    consts, tags = {}, set()
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and isinstance(node.value, ast.Constant):
                    consts[target.id] = node.value.value
                if isinstance(target, ast.Tuple) and isinstance(node.value, ast.Tuple):
                    for t, v in zip(target.elts, node.value.elts):
                        if isinstance(t, ast.Name) and isinstance(v, ast.Constant):
                            consts[t.id] = v.value
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (node.module or "").endswith("fixture_tags"):
            tags |= {a.asname or a.name for a in node.names}
    return consts, tags


def _tagged(value, tags: set) -> bool:
    if isinstance(value, ast.Name):
        return value.id in tags
    if isinstance(value, ast.Attribute):
        return isinstance(value.value, ast.Name) and value.value.id == "fixture_tags"
    if isinstance(value, ast.List):
        return bool(value.elts) and any(isinstance(e, ast.Constant) and str(e.value).startswith("fixture:") for e in value.elts)
    return False


class _Scopes(ast.NodeVisitor):
    """Each call with its function chain (innermost last), and each function's dict-literal bindings by line."""

    def __init__(self):
        self.stack, self.calls, self.binds = [None], [], {}

    def _fn(self, node):
        self.stack.append(node)
        self.generic_visit(node)
        self.stack.pop()

    visit_FunctionDef = visit_AsyncFunctionDef = _fn

    def visit_Assign(self, node):
        if isinstance(node.value, ast.Dict):
            for t in node.targets:
                if isinstance(t, ast.Name):
                    self.binds.setdefault((self.stack[-1], t.id), []).append((node.lineno, node.value))
        self.generic_visit(node)

    def visit_Call(self, node):
        self.calls.append((node, tuple(self.stack)))
        self.generic_visit(node)

    def bound(self, name: str, chain: tuple, line: int):
        """The dict a name holds at a line: the latest binding before it in the innermost function that binds it."""
        for fn in reversed(chain):
            before = [d for at, d in self.binds.get((fn, name), []) if at < line]
            if before:
                return before[-1]
        return None


def python_posts(source: str) -> list[tuple[int, str, bool]]:
    """(line, what, tagged) for every order post in one Python file."""
    tree = ast.parse(source)
    consts, tags = _module_facts(tree)
    scopes = _Scopes()
    scopes.visit(tree)
    out = []
    for node, chain in scopes.calls:
        values = [consts.get(a.id) if isinstance(a, ast.Name) else (a.value if isinstance(a, ast.Constant) else None)
                  for a in node.args]
        routes = [_route_text(a) for a in node.args]
        what = next((v for v in values if _tool(v)), None)
        if what is None and "POST" in values:
            what = next((r for r in routes if r and ORDER_ROUTE.match(r)), None)
        if what is None:
            continue
        body = next((b for b in (a if isinstance(a, ast.Dict) else
                                 scopes.bound(a.id, chain, node.lineno) if isinstance(a, ast.Name) else None
                                 for a in node.args) if b is not None), None)
        if body is None or not any(isinstance(k, ast.Constant) and k.value == "title" for k in body.keys):
            continue      # no order body (the route requires a title): a result check or a lookup naming the tool, not a post
        skills = next((v for k, v in zip(body.keys, body.values)
                       if isinstance(k, ast.Constant) and k.value == "required_skills"), None)
        out.append((node.lineno, str(what), skills is not None and _tagged(skills, tags)))
    return sorted(out)


def contract_rows(source: str) -> list[tuple[int, str, str]]:
    """(line, tool, why it posts no untagged order, or '' when it would) for the MCP contract table's order tools."""
    out = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Dict):
            continue
        for k, v in zip(node.keys, node.values):
            if not (isinstance(k, ast.Constant) and _tool(k.value) and isinstance(v, ast.Call)):
                continue
            kw = {x.arg: x.value for x in v.keywords}
            if isinstance(kw.get("skip_reason"), (ast.Constant, ast.JoinedStr, ast.BinOp)):
                why = "never called (skip_reason)"
            elif isinstance(kw.get("expect_status"), ast.Constant) and str(kw["expect_status"].value).startswith("error"):
                why = "expects a refusal"
            elif isinstance(kw.get("arguments"), ast.Dict) and any(
                    isinstance(a, ast.Constant) and a.value == "required_skills" and _tagged(b, set())
                    for a, b in zip(kw["arguments"].keys, kw["arguments"].values)):
                why = "tagged"
            else:
                why = ""
            out.append((v.lineno, k.value, why))
    return out


_TS_POST = re.compile(r"""\.json\(\s*['"]POST['"]\s*,\s*(['"`])([^'"`]+)\1""")


def _call_text(src: str, start: int) -> str:
    """From an opening parenthesis's call to its balanced close (strings with brackets in them are rare enough here)."""
    i, depth = src.index("(", start), 0
    for j in range(i, len(src)):
        depth += {"(": 1, ")": -1}.get(src[j], 0)
        if depth == 0:
            return src[i:j + 1]
    return src[i:]


def ts_posts(source: str) -> list[tuple[int, str, bool]]:
    out = []
    for m in _TS_POST.finditer(source):
        route = re.sub(r"\$\{[^}]*\}", "{x}", m.group(2))
        if not ORDER_ROUTE.match(route):
            continue
        call = _call_text(source, m.start())
        tagged = bool(re.search(r"required_skills\s*:\s*(?:FIXTURE_TAGS\b|\[\s*['\"`]fixture:)", call))
        out.append((source.count("\n", 0, m.start()) + 1, route, tagged))
    return out


# ── the reader, on what it is for ─────────────────────────────────────────────────────────────────────────────────────

def test_the_python_reader_finds_posts_and_their_tags():
    src = '''
from agentvault_registry.api_tests.fixture_tags import MCP_LIFECYCLE as _TAGS
GUILD_ORG_POST, OTHER = "theprotocol_guildOrgPost", "x"
async def f(rpc, ef, peer, _call, _check, outcomes):
    await rpc("theprotocol_guildPostOrder", {"title": "a", "bounty": 1, "required_skills": _TAGS})
    await rpc("theprotocol_guildPostOrder", {"title": "b", "bounty": 1})
    args = {"org_id": "o", "title": "c", "required_skills": ["python"]}
    await ef.step(rpc, GUILD_ORG_POST, "2", args)
    await peer.rest("POST", "/api/v1/guild/orders", {"title": "d", "required_skills": ["fixture:x"]})
    await peer.rest("POST", f"/api/v1/org-orders/{org}", {"title": "e"})
    await _call(rig, "sandbox-A", "guildPostOrder", {"title": "f", "required_skills": _TAGS})
    await peer.rest("POST", f"/api/v1/guild/orders/{oid}/bids", {"price": 1})
    await peer.rest("GET", "/api/v1/guild/orders", {"limit": 1})
    _check(outcomes, "theprotocol_guildPostOrder", None)
    outcomes.get(GUILD_ORG_POST, {})
    async def inner():
        args = {"title": "g", "required_skills": _TAGS}
        await rpc(GUILD_ORG_POST, args)
    args = {"title": "h"}
'''
    found = [(what, tagged) for _, what, tagged in python_posts(src)]
    assert found == [("theprotocol_guildPostOrder", True), ("theprotocol_guildPostOrder", False), ("theprotocol_guildOrgPost", False),
                     ("/api/v1/guild/orders", True), ("/api/v1/org-orders/{x}", False), ("guildPostOrder", True),
                     ("theprotocol_guildOrgPost", True)], found     # the inner function's own binding, not the outer's later one


def test_the_contract_reader_and_the_typescript_reader():
    table = '''
C = {
    "theprotocol_guildPostOrder": McpContract(tier="2", skip_reason="read from source"),
    "theprotocol_guildOrgPost": McpContract(arguments={"org_id": "x"}, expect_status="error_4xx"),
    "theprotocol_guildBid": McpContract(arguments={}),
}
D = {"theprotocol_guildPostOrder": McpContract(arguments={"title": "x", "bounty": "1"}, expect_status="success")}
'''
    assert [(t, why) for _, t, why in contract_rows(table)] == [
        ("theprotocol_guildPostOrder", "never called (skip_reason)"), ("theprotocol_guildOrgPost", "expects a refusal"),
        ("theprotocol_guildPostOrder", "")]
    ts = """
const a = await api.json('POST', '/api/v1/guild/orders', { token: t,
  body: { title, bounty: 1, required_skills: FIXTURE_TAGS } })
const b = await api.json('POST', '/api/v1/guild/orders', { token: t, body: { title: 'x (y)', bounty: 1 } })
const c = await api.json("POST", `/api/v1/org-orders/${org}`, { token: t, body: { required_skills: ['fixture:console-suite'] } })
const d = await api.json('POST', `/api/v1/guild/orders/${oid}/cancel`, { token: t, body: {} })
const e = await api.json('GET', '/api/v1/guild/orders', { token: t })
"""
    assert [(r, tagged) for _, r, tagged in ts_posts(ts)] == [
        ("/api/v1/guild/orders", True), ("/api/v1/guild/orders", False), ("/api/v1/org-orders/{x}", True)]


def test_the_organizations_own_door_is_an_order_route_too():
    """91-CW: an organization's admin posts for it at POST /api/v1/organizations/<org>/work-orders (routers/organizations.py
    post_org_work_order): an order like any other, so a suite's post there carries the tag; its acts below it are no posts."""
    src = '''
from agentvault_registry.api_tests.fixture_tags import MCP_LIFECYCLE as _TAGS
async def f(peer, org, oid):
    await peer.rest("POST", f"/api/v1/organizations/{org}/work-orders", {"title": "a", "bounty": "1"})
    await peer.rest("POST", f"/api/v1/organizations/{org}/work-orders", {"title": "b", "bounty": "1", "required_skills": _TAGS})
    await peer.rest("POST", f"/api/v1/organizations/{org}/work-orders/{oid}/cancel", {"title": "c"})
'''
    assert [(what, tagged) for _, what, tagged in python_posts(src)] == [
        ("/api/v1/organizations/{x}/work-orders", False), ("/api/v1/organizations/{x}/work-orders", True)]
    ts = """
const a = await api.json('POST', `/api/v1/organizations/${org}/work-orders`, { token: t, body: { title: 'x', bounty: '1' } })
const b = await api.json('POST', `/api/v1/organizations/${org}/work-orders`, { token: t, body: { title, required_skills: FIXTURE_TAGS } })
const c = await api.json('POST', `/api/v1/organizations/${org}/work-orders/${oid}/award`, { token: t, body: { bid_id: 1 } })
"""
    assert [(r, tagged) for _, r, tagged in ts_posts(ts)] == [
        ("/api/v1/organizations/{x}/work-orders", False), ("/api/v1/organizations/{x}/work-orders", True)]

# ── the suites ────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_tags_are_the_routers_marker():
    marker = re.search(r'^FIXTURE_TAG_PREFIX = "([^"]+)"', GUILD_ROUTER.read_text(encoding="utf-8"), re.M)
    assert marker, "routers/guild.py names no FIXTURE_TAG_PREFIX"
    tags = {}
    exec(compile((API_TESTS / "fixture_tags.py").read_text(encoding="utf-8"), "fixture_tags.py", "exec"), tags)
    lists = [v for k, v in tags.items() if k.isupper() and isinstance(v, list)]
    console = re.findall(r"FIXTURE_TAGS = \[([^\]]*)\]", (CONSOLE_SUITE / "support" / "guildFixture.ts").read_text(encoding="utf-8"))
    assert lists and console, (lists, console)
    for t in [t for ls in lists for t in ls] + re.findall(r"'([^']+)'", console[0]):
        assert t.startswith(marker.group(1)) and len(t) > len(marker.group(1)), t


def test_every_api_test_order_carries_the_tag():
    posts, untagged = [], []
    for f in sorted(API_TESTS.rglob("*.py")):
        for line, what, tagged in python_posts(f.read_text(encoding="utf-8")):
            rel = f"{f.relative_to(API_TESTS)}:{line} {what}"
            posts.append(rel)
            if not tagged:
                untagged.append(rel)
    # a control for the reader: the posts this order tagged (80-F2's first, then 80-FT's nine) are all found
    assert len(posts) >= 10, posts
    assert untagged == [], f"{len(untagged)} API-test order post(s) without the fixture tag:\n" + "\n".join(untagged)


def test_the_contract_table_posts_no_untagged_order():
    rows = contract_rows((API_TESTS / "contracts" / "mcp_contracts.py").read_text(encoding="utf-8"))
    assert {t.removeprefix("theprotocol_") for _, t, _ in rows} == ORDER_TOOLS, rows
    assert [f"mcp_contracts.py:{line} {t}" for line, t, why in rows if not why] == []


def test_every_console_suite_order_carries_the_tag_but_the_named_exception():
    posts, untagged = [], []
    for f in sorted(CONSOLE_SUITE.rglob("*.ts")):
        rel = str(f.relative_to(CONSOLE_SUITE))
        for line, route, tagged in ts_posts(f.read_text(encoding="utf-8")):
            posts.append(f"{rel}:{line} {route}")
            if not tagged and rel != EXCEPTION:
                untagged.append(f"{rel}:{line} {route}")
    assert len(posts) >= 2, posts               # a control for the reader: 99-views-walk and 49-owner-reads post through the API
    assert untagged == [], f"{len(untagged)} console-suite order post(s) without the fixture tag:\n" + "\n".join(untagged)


def test_the_exception_posts_through_the_form_and_cleans_up():
    src = (CONSOLE_SUITE / EXCEPTION).read_text(encoding="utf-8")
    assert ts_posts(src) == [], "21-guild posts through the form; an API post there takes the tag like any other"
    # V0690 90-MT (point 4): since 90-GW the form is the desk's Post a task page (e2e/suite/support/guildPost.ts), no longer the board's dialog
    assert src.count("await openPostPage(page)") == 2 and src.count("= await pressPost(page, BOUNTY)") == 2, \
        "its two lifecycles post through the console's post page"
    assert "test.afterEach(" in src and "cancelIfOpen(" in src, "a failed run's open order is cancelled"
    hook = _call_text(src, src.index("test.afterEach("))
    assert "= leftOpen" in hook and "await cleanup()" in hook, f"the afterEach runs the cleanup it was handed: {hook[:200]}"
    assert src.count("leftOpen = () => cancelIfOpen(") == 2, "both lifecycles hand their order to the cleanup"
