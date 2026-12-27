"""89-LH: the table of doors (services/spend_doors) against the source.

Every place that takes units from an agent asks the spend gate, or says why not. This file walks the source for what takes
units and fails for a place nobody listed, for a row whose place is gone and for a row that says "asks" and names a function
that does not ask. It also holds every call of the gate to naming who is paid, in what and where."""
from __future__ import annotations

import ast
import pathlib
import re

import pytest

import agentvault_registry
from agentvault_registry.services import spend_doors

ROOT = pathlib.Path(agentvault_registry.__file__).parent
_SKIP = {"api_tests", "static", "tests"}
# the ledger's paths that take units, and the loopback sends through this registry's own routes (of those, a path that goes on,
# "/…/{id}", only reads)
_PATHS = re.compile(r"/token/(transfer|system-transfer|cross-registry)|/admin/treasury/receive|"
                    r"(/cross-teg/(transfer|lock-async)|/fx/move|/tokenomics/(stake|lock)|/api/v1/teg/(send|transfer))(?![/\w-])")
_CALLS = {"escrow_deposit", "transfer_teg_tokens", "_fx_route_local_egress"}
_GATE = {"enforce_agent_spend", "spend_receiver_refusal"}


def _name(call: ast.Call) -> str:
    return call.func.attr if isinstance(call.func, ast.Attribute) else getattr(call.func, "id", "")


def _modules():
    for path in sorted(ROOT.rglob("*.py")):
        rel = path.relative_to(ROOT)
        if rel.parts[0] not in _SKIP:
            yield str(rel), ast.parse(path.read_text(encoding="utf-8"))


def _takes(node: ast.AST) -> bool:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return bool(_PATHS.search(node.value)) and " " not in node.value.strip()   # a path, not a sentence about one
    if isinstance(node, ast.Call):
        if _name(node) in _CALLS:
            return True
        # an exchange or treasury move out of an account (the escrow's own payouts start at a *_SENTINEL)
        return (_name(node) == "move" and bool(node.args) and "SENTINEL" not in ast.unparse(node.args[0])
                and not ast.unparse(node.func).startswith("shutil."))
    return False


def _found() -> set:
    found = set()
    for rel, tree in _modules():
        functions = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        docstrings = {id(n.body[0].value) for n in ast.walk(tree)
                      if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and n.body
                      and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
        for node in ast.walk(tree):
            if id(node) in docstrings or not _takes(node):
                continue
            around = [f for f in functions if f.lineno <= node.lineno <= f.end_lineno]
            found.add((rel, max(around, key=lambda f: f.lineno).name if around else "<module>"))
    return found


def _function(module: str, name: str) -> ast.AST:
    tree = ast.parse((ROOT / module).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return node
    raise AssertionError(f"{module} has no function {name}")


def test_every_place_that_takes_units_is_in_the_table():
    found = _found()
    assert ("routers/teg_integration.py", "_teg_transfer_run") in found, "the walk finds the plainest mover"
    assert len(found) > 40, sorted(found)
    new = sorted(found - set(spend_doors.DOORS))
    assert not new, f"these take units and have no row in services/spend_doors: {new}"


@pytest.mark.parametrize("path", ["/cross-teg/transfer", "/cross-teg/lock-async", "/fx/move", "/tokenomics/stake", "/tokenomics/lock",
                                  "/api/v1/teg/send", "/api/v1/teg/transfer", "/api/v1/token/transfer/bulk", "/admin/treasury/receive"])
def test_the_walk_sees_a_new_mover_on_a_path_that_takes_units(path):
    tree = ast.parse(f"def mover(base):\n    post(f'{{base}}{path}')\n")
    assert any(_takes(n) for n in ast.walk(tree)), path


def test_no_row_outlives_its_place():
    gone = sorted(set(spend_doors.DOORS) - _found())
    assert not gone, f"rows of services/spend_doors whose place takes no units any more: {gone}"


def test_a_row_that_says_asks_names_functions_that_ask():
    for place, row in spend_doors.DOORS.items():
        if not isinstance(row, spend_doors.Asks):
            assert isinstance(row, str) and len(row) > 20, f"{place}: say why it asks nothing"
            continue
        assert row, place
        for asker in row:
            module, name = asker.split(":")
            calls = {_name(n) for n in ast.walk(_function(module, name)) if isinstance(n, ast.Call)}
            assert calls & _GATE, f"{place}: {asker} does not call the spend gate"


def test_the_routers_the_table_calls_unmounted_are_unmounted():
    main = ast.parse((ROOT / "main.py").read_text(encoding="utf-8"))
    mounted = {ast.unparse(n.args[0]) for n in ast.walk(main) if isinstance(n, ast.Call) and _name(n) == "include_router" and n.args}
    assert "teg_integration.router" in mounted, "the walk reads the mounted routers"
    for (module, _), row in spend_doors.DOORS.items():
        if row == spend_doors._UNMOUNTED:
            assert f"{pathlib.Path(module).stem}.router" not in mounted, module


def test_every_call_of_the_gate_names_the_unit_the_receiver_the_place_and_the_request():
    calls = [(rel, n) for rel, tree in _modules() for n in ast.walk(tree) if isinstance(n, ast.Call) and _name(n) == "enforce_agent_spend"]
    assert len(calls) >= 14, len(calls)
    for rel, call in calls:
        named = {k.arg for k in call.keywords}
        missing = {"currency", "counterparty_did", "same_registry", "request"} - named
        assert not missing, f"{rel}:{call.lineno} leaves out {sorted(missing)}"


def _handing_no_request() -> set:
    """The calls of the gate and of the Guild's post (both its names) that pass no request, or ``request=None``."""
    found = set()
    for rel, tree in _modules():
        functions = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and _name(node) in {"enforce_agent_spend", "_post_order", "post_order"}):
                continue
            handed = next((k.value for k in node.keywords if k.arg == "request"), None)
            if handed is None or (isinstance(handed, ast.Constant) and handed.value is None):
                around = [f for f in functions if f.lineno <= node.lineno <= f.end_lineno]
                found.add((rel, max(around, key=lambda f: f.lineno).name if around else "<module>"))
    return found


def test_a_call_that_hands_no_request_on_has_its_reason_written():
    found = _handing_no_request()
    assert ("routers/flare_shop.py", "purchase_flare") in found, "the walk finds a request=None"
    assert ("services/backlog.py", "schedule") in found, "the walk finds a post without the keyword"
    unsaid = sorted(found - set(spend_doors.NO_REQUEST))
    assert not unsaid, f"these hand no request on and say no reason in services/spend_doors.NO_REQUEST: {unsaid}"
    gone = sorted(set(spend_doors.NO_REQUEST) - found)
    assert not gone, f"rows of NO_REQUEST whose call hands a request on now, or is gone: {gone}"
    assert all(len(why) > 30 for why in spend_doors.NO_REQUEST.values())

