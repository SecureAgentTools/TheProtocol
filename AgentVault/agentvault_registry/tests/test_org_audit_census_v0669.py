"""V0669 T6 (order gwo_27b42348; design DESIGN_2026-11-20_B_P6_SMALL_FIXES.md item 11; his note, room seq 6092): the organization's audit trail at every door.

Measured on EU: the whole ledger held 7 organization events, all OrganizationCreated, because of the organization router's 37 write routes only the bulk grant emitted itself
(the service emitted membership, ownership and deletion; the treasury fund, remit and sweep). Everything the sessions organization had done (work orders, agents assigned,
teams, settings, the logo...) was silent, so its audit tab showed only its birth. The existing rail is `services.organization_service._emit_org_event` (and the treasury's
`_emit_org_money_event`, the same kind of event): this census pins that EVERY write route of the router reaches one of them, directly or through the service function it calls.

The census reads the AST: a route emits when its own body, or a function it calls (by name, followed through routers/organizations.py and services/*.py), calls an emitter.
RED before T6: 24 of the 37 write routes were silent. A NEW write route that emits nothing fails this test, naming it; the names in QUIET below are the only exceptions, each
with its reason.
"""
from __future__ import annotations

import ast
import pathlib
from typing import Dict, List, Set

SRC = pathlib.Path(__file__).resolve().parent.parent / "src" / "agentvault_registry"
ROUTER = SRC / "routers" / "organizations.py"
PRIMITIVES = {"_emit_org_event", "_emit_org_money_event"}
# a write route that is deliberately silent: name -> why (none today)
QUIET: Dict[str, str] = {}


def _callee(n: ast.Call):
    f = n.func
    return f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", None)


def _functions(tree: ast.AST):
    for fn in ast.walk(tree):
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield fn


def emitters(root: pathlib.Path) -> Set[str]:
    """Names of functions that reach an emitter primitive, by a fixed point over the call names inside routers/organizations.py and services/*.py."""
    graph: Dict[str, Set[str]] = {}
    files = [root / "routers" / "organizations.py", *sorted((root / "services").glob("*.py"))]
    for f in files:
        for fn in _functions(ast.parse(f.read_text(encoding="utf-8"))):
            graph.setdefault(fn.name, set()).update(c for c in (_callee(n) for n in ast.walk(fn) if isinstance(n, ast.Call)) if c)
    out = {name for name, calls in graph.items() if calls & PRIMITIVES}
    out |= PRIMITIVES
    changed = True
    while changed:
        changed = False
        for name, calls in graph.items():
            if name not in out and calls & out:
                out.add(name)
                changed = True
    return out


def write_routes(router: pathlib.Path) -> List[tuple]:
    """(http method, path, function name, the set of names it calls) for every write route."""
    rows = []
    for fn in ast.parse(router.read_text(encoding="utf-8")).body:
        if isinstance(fn, (ast.AsyncFunctionDef, ast.FunctionDef)):
            audited = any(isinstance(d, ast.Call) and getattr(d.func, "id", None) == "audited" for d in fn.decorator_list)   # services/org_audit.audited wraps _emit_org_event
            for d in fn.decorator_list:
                if isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute) and d.func.attr in ("post", "put", "patch", "delete"):
                    path = d.args[0].value if d.args and isinstance(d.args[0], ast.Constant) else "?"
                    calls = {c for c in (_callee(n) for n in ast.walk(fn) if isinstance(n, ast.Call)) if c}
                    if audited:
                        calls.add("_emit_org_event")
                    rows.append((d.func.attr.upper(), path, fn.name, calls))
    return rows


def silent(root: pathlib.Path = SRC) -> List[str]:
    em = emitters(root)
    return sorted(f"{m} {p} ({name})" for m, p, name, calls in write_routes(root / "routers" / "organizations.py") if not (calls & em) and name not in QUIET)


def test_the_census_sees_the_organization_routers_write_routes():
    rows = write_routes(ROUTER)
    assert len(rows) >= 37, len(rows)                       # a zero or a small count would be a probe that saw nothing
    assert any(name == "post_org_work_order" for _, _, name, _ in rows)


def test_every_write_route_of_the_organization_router_emits_an_organization_event():
    """RED before T6: 24 silent routes (the work order's post, award, verify and cancel, agents assigned and unassigned, teams, settings, the logo, requests...)."""
    got = silent()
    assert not got, f"{len(got)} write route(s) emit no organization event:\n  " + "\n  ".join(got)


def test_control_a_route_that_loses_its_emit_is_caught(tmp_path):
    """The census is not blind: a copy of the tree where the work order's post no longer emits is refused."""
    import shutil
    copy = tmp_path / "agentvault_registry"
    shutil.copytree(SRC / "routers", copy / "routers")
    shutil.copytree(SRC / "services", copy / "services")
    text = (copy / "routers" / "organizations.py").read_text(encoding="utf-8")
    deco = '@audited("OrganizationWorkOrderPosted", extra=result_id("order_id"))\n'
    assert text.count(deco) == 1, "the work order's post does not carry its audit decorator"
    (copy / "routers" / "organizations.py").write_text(text.replace(deco, ""), encoding="utf-8")
    assert any("post_org_work_order" in s for s in silent(copy))
