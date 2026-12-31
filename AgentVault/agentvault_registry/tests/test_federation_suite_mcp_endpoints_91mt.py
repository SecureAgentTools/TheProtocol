"""91-MT: every MCP call of the federation suite names a tool the endpoint of its label carries.

A label of the rig ends in "-admin" when it calls the administrator's endpoint (/mcp/admin/rpc, ADMIN_TOOL_DISPATCH); every
other label calls the developer's endpoint (/mcp/rpc, TOOL_DISPATCH). The two lists differ, and a tool the endpoint does not
carry answers "Tool not found" (-32601, HTTP 404) before anything is measured: the elevation row asked the elevation and the
veto on the administrator's endpoint, so it was never measured on any pair.

The scan reads each call `_call(rig, <label>, "<tool>", ...)` from the source and resolves the label where the source says it:
a literal, a module constant (also unpacked from a tuple), a name assigned in the same function from a sum or an f-string that
ends in "-admin", an entry of a module map whose values all end in "-admin", or a name that itself ends in "admin" (home_admin,
peer_admin, admin_label). A label it cannot resolve is not judged, and the count of judged calls is held, so a scan that
stopped finding the calls is red too.
"""
from __future__ import annotations

import ast
import pathlib
from typing import Dict, Iterator, List, Optional, Tuple

import pytest

from agentvault_registry.mcp.server import TOOL_DISPATCH
from agentvault_registry.mcp.server_admin import ADMIN_TOOL_DISPATCH
from agentvault_registry.mcp.tool_aliases import resolve_alias

SUITE = pathlib.Path(__file__).resolve().parents[1] / "src" / "agentvault_registry" / "api_tests" / "federation_suite"
CALLERS = ("_call",)
ADMIN = "-admin"          # the rig's administrator labels: sandbox-A-admin, sandbox-B-admin, sandboxalpha-admin, ...


def _str(node: ast.AST) -> Optional[str]:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _ends_admin(node: ast.AST) -> bool:
    """A sum or an f-string whose last piece is a literal that ends in "-admin"."""
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return (_str(node.right) or "").endswith(ADMIN)
    if isinstance(node, ast.JoinedStr) and node.values:
        return (_str(node.values[-1]) or "").endswith(ADMIN)
    return False


def _module_names(tree: ast.Module) -> Tuple[Dict[str, str], Dict[str, bool]]:
    """(name -> its literal, map name -> all its values are administrator labels) at the module's top."""
    consts: Dict[str, str] = {}
    maps: Dict[str, bool] = {}
    for n in tree.body:
        if not isinstance(n, ast.Assign):
            continue
        for tg in n.targets:
            if isinstance(tg, ast.Name) and _str(n.value) is not None:
                consts[tg.id] = _str(n.value)
            elif isinstance(tg, ast.Tuple) and isinstance(n.value, ast.Tuple) and len(tg.elts) == len(n.value.elts):
                for a, v in zip(tg.elts, n.value.elts):
                    if isinstance(a, ast.Name) and _str(v) is not None:
                        consts[a.id] = _str(v)
            elif isinstance(tg, ast.Name) and isinstance(n.value, ast.Dict) and n.value.values:
                vals = [_str(v) or consts.get(getattr(v, "id", ""), "") for v in n.value.values]
                maps[tg.id] = all(v.endswith(ADMIN) for v in vals)
    return consts, maps


def _drops_admin(node: ast.AST) -> bool:
    """`label.removesuffix("-admin")`: the developer's label of the same registry."""
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "removesuffix"
            and len(node.args) == 1 and _str(node.args[0]) == ADMIN)


def _local_admin_names(fn: ast.AST) -> Dict[str, bool]:
    """Names a function assigns a label it can tell: name -> it is an administrator's (a literal; a value that ends in
    "-admin"; a label with "-admin" taken off, which is the developer's)."""
    out: Dict[str, bool] = {}
    for n in ast.walk(fn):
        targets: List[Tuple[ast.AST, ast.AST]] = []
        if isinstance(n, ast.Assign):
            for tg in n.targets:
                if isinstance(tg, ast.Tuple) and isinstance(n.value, ast.Tuple) and len(tg.elts) == len(n.value.elts):
                    targets += list(zip(tg.elts, n.value.elts))
                else:
                    targets.append((tg, n.value))
        for tg, value in targets:
            if isinstance(tg, ast.Name):
                if _str(value) is not None:
                    out[tg.id] = _str(value).endswith(ADMIN)
                elif _ends_admin(value):
                    out[tg.id] = True
                elif _drops_admin(value):
                    out[tg.id] = False
    return out


def _label(arg: ast.AST, consts: Dict[str, str], maps: Dict[str, bool], local: Dict[str, bool]) -> Optional[Tuple[bool, str]]:
    """(it is an administrator's label, how it was resolved), or None where the source does not say."""
    if _str(arg) is not None:
        return _str(arg).endswith(ADMIN), repr(_str(arg))
    if isinstance(arg, ast.Name):
        if arg.id in local:
            return local[arg.id], f"{arg.id} (assigned here)"
        if arg.id in consts:
            return consts[arg.id].endswith(ADMIN), f"{arg.id} = {consts[arg.id]!r}"
        if arg.id.lower().endswith("admin"):
            return True, f"{arg.id} (its name)"
        return None
    if _ends_admin(arg):
        return True, ast.unparse(arg)
    if _drops_admin(arg):
        return False, ast.unparse(arg)
    if isinstance(arg, ast.Subscript) and isinstance(arg.value, ast.Name) and maps.get(arg.value.id):
        return True, ast.unparse(arg)
    return None


def calls() -> Iterator[Tuple[str, int, str, Optional[Tuple[bool, str]]]]:
    """(file, line, tool, the label as resolved or None) for every MCP call of the suite."""
    for path in sorted(SUITE.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        consts, maps = _module_names(tree)
        fns = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        seen = set()
        for fn in fns:
            local = _local_admin_names(fn)
            for n in ast.walk(fn):
                if (isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in CALLERS and len(n.args) >= 3
                        and _str(n.args[2]) is not None and id(n) not in seen):
                    seen.add(id(n))
                    yield (path.relative_to(SUITE).as_posix(), n.lineno, _str(n.args[2]),
                           _label(n.args[1], consts, maps, local))


def _full(tool: str) -> str:
    return resolve_alias(tool if tool.startswith("theprotocol_") else f"theprotocol_{tool}")


def wrong(found) -> List[str]:
    out = []
    for f, line, tool, label in found:
        if label is None:
            continue
        admin, how = label
        carried = ADMIN_TOOL_DISPATCH if admin else TOOL_DISPATCH
        if _full(tool) not in carried:
            where = "the administrator's endpoint (/mcp/admin/rpc)" if admin else "the developer's endpoint (/mcp/rpc)"
            out.append(f"{f}:{line}: {tool} on {where}, label {how}: that endpoint does not carry it")
    return out


def test_every_mcp_call_of_the_suite_names_a_tool_its_endpoint_carries():
    found = list(calls())
    assert wrong(found) == []


def test_the_scan_judges_the_calls_and_the_administrators_among_them():
    found = list(calls())
    judged = [c for c in found if c[3] is not None]
    admin = [c for c in judged if c[3][0]]
    # measured on 91-MT's tree: 186 calls, of them 104 judged and 25 an administrator's; a scan that finds far fewer stopped reading
    assert len(found) >= 150 and len(judged) >= 90 and len(admin) >= 20, (len(found), len(judged), len(admin))


def test_the_elevation_and_the_veto_ask_the_developers_endpoint():
    rows = [c for c in calls() if c[0] == "tests/test_federation_mechanisms_driven.py"
            and c[2] in ("federationProposeRaise", "federationVetoProposal")]
    assert len(rows) == 3 and all(c[3] is not None and c[3][0] is False for c in rows), rows


@pytest.mark.parametrize("label, tool, admin", [
    ('"sandbox-A-admin"', "federationProposeRaise", True),     # the elevation as V0689's suite asked it
    ("home_admin", "federationVetoProposal", True),
    ('home_admin.removesuffix("-admin")', "bulkSuspendAgents", False),
    ('"sandbox-A"', "bulkSuspendAgents", False),               # an administrator's tool on the developer's endpoint
])
def test_CONTROL_a_tool_asked_on_the_endpoint_that_does_not_carry_it_is_named(label, tool, admin):
    src = f"async def f(rig, home_admin):\n    await _call(rig, {label}, {tool!r}, {{}})\n"
    fn = ast.parse(src).body[0]
    (call,) = [n for n in ast.walk(fn) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "_call"]
    got = _label(call.args[1], {}, {}, _local_admin_names(fn))
    assert got is not None and got[0] is admin
    (said,) = wrong([("x.py", 2, tool, got)])
    assert tool in said and "does not carry it" in said
