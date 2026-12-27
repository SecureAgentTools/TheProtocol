"""V0688 87-FU2 Part A: no raw HTTP client in the registry package outside an explicit allow list.

core/peer_reader is the one reader for an answer another root gives this registry. This scan is the ratchet that keeps
it the only one: every call that builds a raw client (httpx.AsyncClient, httpx.Client, httpx.get/post/..., aiohttp's
ClientSession, requests, urlopen) is found by its place (file and enclosing function) and must be on the allow list in
tests/data/raw_http_clients_v0688.json with what it is:

  own_service       this node's own TEG, event store, OPA, monitoring, auditor, itself on loopback
  third_party       a service outside the network (a payment provider, a geocoder, a push service, Forgejo, an assistant)
  tester            the API and MCP testers and their fixtures (api_tests/, the two tester routers, mcp/tools_admin.py)
  admin_probe       an administrator's probe of a status or a node this operator runs
  sandbox_tutorial  the tutorial sandbox, a frame of this operator's own, at an address the operator sets
  agent_endpoint    an agent's own endpoint, checked by its own rule before it is dialled
  webhook_delivery  a user's webhook, which is delivered through its own checked-address client
  bounded_stream    streams its answer under a cap of its own
  peer              a read of another root's answer that is still on a raw client (the list shrinks to nothing, below)

The allow list and the tree must agree both ways (a new raw client anywhere fails; an entry whose function no longer
builds one is stale and fails). Every call of the reader names its class, its mode and, for a page, its page.
"""
from __future__ import annotations

import ast
import json
from pathlib import Path

import agentvault_registry
from agentvault_registry.core import peer_reader

PKG = Path(agentvault_registry.__file__).resolve().parent
ALLOW = json.loads((Path(__file__).resolve().parent / "data" / "raw_http_clients_v0688.json").read_text(encoding="utf-8"))
CATEGORIES = {"own_service", "third_party", "tester", "admin_probe", "sandbox_tutorial", "agent_endpoint", "webhook_delivery",
              "bounded_stream", "peer"}
_VERBS = ("get", "post", "put", "delete", "patch", "request", "head", "stream", "options")


def _aliases(tree):
    """What a file's imports call the raw clients, whatever the scope of the import: (the names a module goes by, the names a client
    or a verb was imported as). `import httpx as _hx`, `from httpx import AsyncClient as AC`, `from aiohttp import ClientSession`,
    `from urllib.request import urlopen as fetch` are all found."""
    modules = {"httpx": {"httpx"}, "aiohttp": {"aiohttp"}, "requests": {"requests"}}
    names = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name in modules:
                    modules[a.name].add(a.asname or a.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            for a in node.names:
                local = a.asname or a.name
                if node.module == "httpx" and a.name in ("AsyncClient", "Client") + _VERBS:
                    names[local] = "httpx." + a.name
                elif node.module == "aiohttp" and a.name in ("ClientSession", "request"):
                    names[local] = "aiohttp." + a.name
                elif node.module == "requests" and a.name in _VERBS + ("Session",):
                    names[local] = "requests." + a.name
                elif node.module == "urllib.request" and a.name == "urlopen":
                    names[local] = "urlopen"
    return modules, names


def _raw_kind(call: ast.Call, aliases=None):
    """What raw client a call builds, or None. A guarded_client or a peer_reader.client call is not raw."""
    modules, names = aliases or ({"httpx": {"httpx"}, "aiohttp": {"aiohttp"}, "requests": {"requests"}}, {})
    f = call.func
    if isinstance(f, ast.Attribute):
        base = f.value.id if isinstance(f.value, ast.Name) else (ast.unparse(f.value) if isinstance(f.value, ast.Attribute) else "")
        is_httpx, is_aiohttp = base in modules["httpx"] or "httpx" in base, base in modules["aiohttp"] or "aiohttp" in base
        if f.attr in ("AsyncClient", "Client") and is_httpx:
            return "httpx." + f.attr
        if f.attr == "ClientSession" and is_aiohttp:
            return "aiohttp.ClientSession"
        if f.attr == "request" and base in modules["aiohttp"]:
            return "aiohttp.request"
        if f.attr == "urlopen":
            return "urlopen"
        if base in modules["requests"] and f.attr in _VERBS + ("Session",):
            return "requests." + f.attr
        if base in modules["httpx"] and f.attr in _VERBS:
            return "httpx." + f.attr
    if isinstance(f, ast.Name):
        if f.id in names:
            return names[f.id]
        if f.id in ("urlopen", "AsyncClient"):
            return f.id
    return None


def _walk(node, name, found, reader_calls, rel, aliases=None):
    for child in ast.iter_child_nodes(node):
        inner = name
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            inner = (name + "." if name else "") + child.name
        if isinstance(child, ast.Call):
            kind = _raw_kind(child, aliases)
            if kind:
                found.setdefault(rel, {}).setdefault(inner or "<module>", set()).add(kind)
            f = child.func
            if isinstance(f, ast.Attribute) and f.attr in ("client", "peer_request", "peer_request_sync") \
                    and isinstance(f.value, ast.Name) and f.value.id in ("peer_reader", "_peer_reader"):
                reader_calls.append((rel, child.lineno, child))
        _walk(child, inner, found, reader_calls, rel, aliases)


def _scan():
    found, reader_calls = {}, []
    for path in sorted(PKG.rglob("*.py")):
        rel = path.relative_to(PKG).as_posix()
        if rel.startswith("static/") or "/static/" in rel or "__pycache__" in rel:
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        _walk(tree, "", found, reader_calls, rel, _aliases(tree))
    return found, reader_calls


def _site_of(call: ast.Call):
    """The site name a reader call carries: the first argument of client(), the site= keyword of a request helper."""
    if call.func.attr == "client":
        return call.args[0] if call.args else None
    return next((k.value for k in call.keywords if k.arg == "site"), None)


FOUND, READER_CALLS = _scan()


def test_every_raw_client_is_on_the_allow_list_and_every_entry_is_a_raw_client():
    found = {f: sorted(fns) for f, fns in FOUND.items()}
    listed = {f: sorted(fns) for f, fns in ALLOW.items()}
    new = {f: sorted(set(fns) - set(listed.get(f, []))) for f, fns in found.items() if set(fns) - set(listed.get(f, []))}
    stale = {f: sorted(set(fns) - set(found.get(f, []))) for f, fns in listed.items() if set(fns) - set(found.get(f, []))}
    assert not new, f"a raw HTTP client the allow list does not name (build it with peer_reader.client, or list what it is): {new}"
    assert not stale, f"an allow list entry whose function builds no raw client any more (remove it): {stale}"


def test_every_entry_says_what_it_is_from_the_fixed_set():
    wrong = {(f, fn): c for f, fns in ALLOW.items() for fn, c in fns.items() if c not in CATEGORIES}
    assert not wrong, wrong


def test_the_testers_are_listed_as_testers_and_nothing_else_is():
    for f, fns in ALLOW.items():
        tester_file = f.startswith("api_tests/") or f in ("routers/admin_api_test.py", "routers/mcp_tester.py", "mcp/tools_admin.py",
                                                         "sandbox_canary_bootstrap.py")
        for fn, c in fns.items():
            assert (c == "tester") == tester_file, (f, fn, c)


def test_every_call_of_the_reader_names_its_class_its_mode_and_for_a_page_its_page():
    for rel, line, call in READER_CALLS:
        kw = {k.arg: k.value for k in call.keywords if k.arg}
        where = f"{rel}:{line}"
        assert isinstance(_site_of(call), (ast.Name, ast.Constant, ast.Attribute)), f"{where}: the site name is the first argument (a request helper's site=)"
        assert "cls" in kw and "mode" in kw, f"{where}: a reader call says its class and its mode"
        if isinstance(kw["cls"], ast.Constant):
            assert kw["cls"].value in peer_reader.CLASSES, f"{where}: unknown class {kw['cls'].value!r}"
        if isinstance(kw["mode"], ast.Constant):
            assert kw["mode"].value in peer_reader.MODES, f"{where}: unknown mode {kw['mode'].value!r}"
        if isinstance(kw["cls"], ast.Constant) and kw["cls"].value in ("D2", "R1"):
            assert "page" in kw, f"{where}: a {kw['cls'].value} place names its page"
            if isinstance(kw["page"], ast.Constant):
                assert kw["page"].value in peer_reader.PAGES, f"{where}: unknown page {kw['page'].value!r}"


SITES = json.loads((Path(__file__).resolve().parent / "data" / "peer_reader_sites_v0688.json").read_text(encoding="utf-8"))


def test_every_reader_call_is_a_listed_site_with_the_class_mode_and_page_the_table_says():
    """The table is written by hand from the survey (what each place reads and how big its answer may be); the tree must
    match it exactly, so a class that drifts, a place that is added without a row or a row left behind fails here."""
    seen = {}
    for rel, line, call in READER_CALLS:
        node = _site_of(call)
        site = node.value if isinstance(node, ast.Constant) else None
        assert isinstance(site, str), f"{rel}:{line}: the site name is a literal"
        assert site not in seen, f"{rel}:{line}: the site {site} is already built at {seen[site][0]}"
        kw = {k.arg: k.value for k in call.keywords if k.arg}
        page = kw["page"].value if "page" in kw and isinstance(kw["page"], ast.Constant) else None
        seen[site] = (f"{rel}:{line}", {"file": rel, "cls": kw["cls"].value, "mode": kw["mode"].value, "page": page})
    got = {site: row for site, (_, row) in seen.items()}
    want = {site: {k: v for k, v in row.items() if k not in ("reads", "row_exempt", "row_also")} for site, row in SITES.items()}
    assert got == want


ROW_EXEMPT_CATEGORIES = ("parent", "configured", "typed", "guarded_above")


def test_every_site_that_can_dial_a_peer_row_is_in_mode_row_and_one_that_is_not_says_why():
    """V0688 87-CR: a call to a peer row's address is made in mode `row`, which asks whether a crawl wrote the row and sends a crawl's row through
    the guard (core/crawl_rows). A site in mode `operator` is one whose destination is never a peer row's address, and its table row says which
    kind of address it dials: the parent this registry was provisioned under, whose host its own settings name (`parent`), an address its own settings carry (`configured`), an
    address an administrator typed on a route that is theirs alone (`typed`), or one the caller has already put through the outbound guard
    (`guarded_above`). A new site in mode `operator` has no such sentence and fails here until it either moves or says what it dials."""
    for site, row in SITES.items():
        said = row.get("row_exempt")
        if row["mode"] == "operator":
            assert isinstance(said, str) and said.partition(": ")[0] in ROW_EXEMPT_CATEGORIES and said.partition(": ")[2].strip(), (
                f"{site}: a site in mode operator says why its destination is never a peer row's address "
                f"(row_exempt: '<one of {ROW_EXEMPT_CATEGORIES}>: <what it dials>'), or it moves to mode row")
        else:
            assert said is None, f"{site}: only a site in mode operator carries row_exempt"
    modes = {site: row["mode"] for site, row in SITES.items()}
    assert sum(1 for m in modes.values() if m == "row") >= 50 and sum(1 for m in modes.values() if m == "operator") <= 30     # a control: the table was read
    assert all(modes[s] == "row" for s in ("federation_peer_document", "federation_agent_cards_page", "federation_manifest", "passport_read",
                                           "guild_cross_registry_action", "chat_federation_leg", "federation_crawl", "peer_probe"))


def test_the_ratchet_sees_a_raw_client_where_there_is_one():
    # a control: the scan finds the places the allow list says it should, so an empty scan cannot pass as clean
    assert FOUND.get("services/escrow.py") and FOUND.get("event_emitter.py")
    assert len(FOUND) > 100 and sum(len(v) for v in FOUND.values()) > 300


def _kinds(source):
    tree = ast.parse(source)
    found = {}
    _walk(tree, "", found, [], "x.py", _aliases(tree))
    return {fn: sorted(kinds) for fn, kinds in found.get("x.py", {}).items()}


def test_the_ratchet_reads_the_imports_so_an_alias_hides_no_client():
    """V0688 87-FU2: a client built under another name is found by the imports. Each shape below is one the scan missed before."""
    assert _kinds("import httpx as _hx\nasync def a():\n    async with _hx.AsyncClient() as c: ...") == {"a": ["httpx.AsyncClient"]}
    assert _kinds("from httpx import AsyncClient\ndef b():\n    return AsyncClient(timeout=3)") == {"b": ["httpx.AsyncClient"]}
    assert _kinds("from httpx import AsyncClient as AC\ndef b():\n    return AC()") == {"b": ["httpx.AsyncClient"]}
    assert _kinds("from httpx import post\ndef c():\n    return post('https://x')") == {"c": ["httpx.post"]}
    assert _kinds("from aiohttp import ClientSession\nasync def d():\n    async with ClientSession() as s: ...") == {"d": ["aiohttp.ClientSession"]}
    assert _kinds("import aiohttp as ah\nasync def e():\n    async with ah.request('GET', 'https://x'): ...") == {"e": ["aiohttp.request"]}
    assert _kinds("import aiohttp\nasync def e():\n    async with aiohttp.request('GET', 'https://x'): ...") == {"e": ["aiohttp.request"]}
    assert _kinds("import requests as rq\ndef f():\n    return rq.get('https://x')") == {"f": ["requests.get"]}
    assert _kinds("from urllib.request import urlopen as fetch\ndef g():\n    return fetch('https://x')") == {"g": ["urlopen"]}
    assert _kinds("def h():\n    import httpx as hx\n    return hx.Client()") == {"h": ["httpx.Client"]}


def test_the_ratchet_leaves_the_readers_and_other_names_alone():
    assert _kinds("from agentvault_registry.core import peer_reader\nasync def a():\n    return peer_reader.client('s', cls='D1', mode='operator')") == {}
    assert _kinds("def b(client):\n    return client.get('https://x')") == {}
    assert _kinds("from foo import AsyncClient\ndef c():\n    return AsyncClient()") == {"c": ["AsyncClient"]}   # the bare name, as before
    assert _kinds("def d(get):\n    return get('x')") == {}


# A destination this registry's own settings name is a configured address, not a peer row's: a site that dials only those is in mode `operator`, so the crawl-row
# set never decides it. The names below are the settings that carry one. A site in mode `row` whose function (or a function of its file it calls) reads one of
# them dials such an address as well as rows, and its table row says so (`row_also`); a site that reads one and does not say so is one nobody classified.
CONFIGURED_DESTINATIONS = {
    "CENTRAL_REGISTRY_URL", "MAINFRAME_PROXY_URL", "MAINFRAME_PUBLIC_URL", "MAIL_RELAY_PARENT_URL", "CANARY_HOME_HOST", "FRAME_B_URL", "FRAME_B_ADMIN_URL",
    "CANARY_MTLS_URL_MAP", "COMMAND_RELAY_URL_MAP", "FX_RATE_PROXY_URL", "FX_ROUTE_GATEWAY_URL", "EXCHANGE_PASSPORT_URL_MAP", "PARTNER_TEG_URL",
    "IRONHAND_ALPHA_URL", "DIRECTORY_MTLS_URL", "DIRECTORY_MTLS_URLS"}


def _configured_reads(node):
    found = set()
    for m in ast.walk(node):
        if isinstance(m, ast.Constant) and isinstance(m.value, str) and m.value in CONFIGURED_DESTINATIONS:
            found.add(m.value)
        elif isinstance(m, ast.Attribute) and m.attr in CONFIGURED_DESTINATIONS:
            found.add(m.attr)
    return found


def _sites_reading_a_configured_destination(sites):
    """{site: names} for every reader call in `sites` whose enclosing function, or a function of the same file it calls by name, reads a configured destination."""
    out = {}
    for site, row in sites.items():
        tree = ast.parse((PKG / row["file"]).read_text(encoding="utf-8"))
        funcs = {n.name: n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        parents = {c: n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
        for call in ast.walk(tree):
            if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.func.attr == "client"
                    and isinstance(call.func.value, ast.Name) and call.func.value.id == "peer_reader" and call.args
                    and isinstance(call.args[0], ast.Constant) and call.args[0].value == site):
                continue
            fn = call
            while fn in parents and not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                fn = parents[fn]
            names = set(_configured_reads(fn))
            for c in ast.walk(fn):
                if isinstance(c, ast.Call):
                    callee = c.func.id if isinstance(c.func, ast.Name) else (c.func.attr if isinstance(c.func, ast.Attribute) else None)
                    if callee in funcs and funcs[callee] is not fn:
                        names |= _configured_reads(funcs[callee])
            if names:
                out[site] = names
    return out


def test_a_site_in_mode_row_that_reads_a_configured_destination_says_it_also_dials_rows():
    row_sites = {site: row for site, row in SITES.items() if row["mode"] == "row"}
    reading = _sites_reading_a_configured_destination(row_sites)
    for site, names in sorted(reading.items()):
        said = row_sites[site].get("row_also")
        assert isinstance(said, str) and "row" in said and len(said) > 40, (
            f"{site} reads {sorted(names)}, an address this registry's own settings carry: it is in mode `operator` if it dials only that, or its table row "
            f"says why a peer row's address is dialled there too (row_also)")
    assert all(row.get("row_also") is None or site in reading for site, row in row_sites.items()), "a row_also on a site that reads no configured address"
    # a control: the scan finds the sites it should (the two kinds of mixed address) and finds none in the sites that moved
    assert {"fx_rate_proxy", "passport_read"} <= set(reading)
    moved = {s: r for s, r in SITES.items() if r["mode"] == "operator" and (r.get("row_exempt") or "").startswith(("parent", "configured"))}
    assert {"fiat_mainframe_status", "canary_balance", "fleet_health_probe", "canary_fire_mtls"} <= set(moved)


def test_the_ten_sites_that_dial_only_a_configured_address_are_in_mode_operator():
    for site in ("fiat_mainframe_status", "fiat_mainframe_checkout", "canary_admin_login", "canary_balance", "canary_fund_frame_b", "canary_fund_operator",
                 "canary_agent_token", "canary_fire_mtls", "canary_fire_bearer", "fleet_health_probe"):
        assert SITES[site]["mode"] == "operator" and SITES[site]["row_exempt"].partition(": ")[0] in ("parent", "configured"), site
    # and the two canary sites that dial a peer row (a remote home found by its row) are not among them
    assert SITES["canary_remote_sender"]["mode"] == "row" and SITES["canary_dispatch_remote"]["mode"] == "row"
