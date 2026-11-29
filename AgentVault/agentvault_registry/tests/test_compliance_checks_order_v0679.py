"""V0679 79-CDP2 (session-lead's review, work room 18:45Z): the compliance checks' order is the registry's own, never the import's.

Each check's module registers itself when imported (services/compliance_checks.register). Before the fix the list took whichever module
a test or a shard imported first (['regulator_withdrawals', 'residency', 'licence'] after the residency test file ran first). Now CHECKS
is kept in compliance_checks.BUILD_ORDER, so every import order reads the same list. Each order runs in a fresh interpreter (a module
imported once stays imported): each check module first, and the whole list reversed.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys

MODULES = ("compliance_checks", "compliance_check_licence", "compliance_check_regulator_withdrawals", "compliance_check_residency",
           "compliance_check_audit_grants", "compliance_check_regulator_certificates", "compliance_check_regulator_binding")
WANT = ["licence", "regulator_withdrawals", "residency", "audit_grants", "regulator_certificates", "regulator_binding"]


def _package_root() -> str:
    """The directory this process imported agentvault_registry from."""
    import agentvault_registry
    return os.path.dirname(os.path.dirname(os.path.abspath(agentvault_registry.__file__)))


def _run(code: str) -> dict:
    """`code` in a fresh interpreter that imports the SAME agentvault_registry as this process: that package's root first on its path.
    V0679 trial cut: the path used to be this process's sys.path as it stood, and test_wrapped_http_status_envelope.py put "/app/src" at its
    front when collected (the image's own, older source); the interpreter then imported that copy, which has no compliance_check_licence.
    Every xdist worker collects every file, so the parallel run failed while the file alone passed. The child says which package it took."""
    root = _package_root()
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([root] + [p for p in sys.path if p and os.path.abspath(p) != root])
    code = "import json, agentvault_registry\n" + code + "print(json.dumps({'pkg': agentvault_registry.__file__, 'out': out}))\n"
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=300)
    assert done.returncode == 0, done.stderr[-2000:]
    res = json.loads(done.stdout.strip().splitlines()[-1])
    assert os.path.dirname(os.path.dirname(os.path.abspath(res["pkg"]))) == root, f"the child imported {res['pkg']}, not the package under {root}"
    return res


def _names_after(order):
    code = ("import importlib\n"
            + "".join(f"importlib.import_module('agentvault_registry.services.{m}')\n" for m in order)
            + "from agentvault_registry.services import compliance_checks as cc\n"
            + "out = [c.name for c in cc.CHECKS]\n")
    return _run(code)["out"]


def test_the_child_imports_this_package_whatever_else_is_on_the_path(tmp_path, monkeypatch):
    """Another package of the same name early on sys.path (as "/app/src" was, put there by another test file's collection) is never the
    one the child imports."""
    real = _package_root()       # the tree's package, imported here BEFORE the stale copy exists, as a real run has it imported already
    (tmp_path / "agentvault_registry").mkdir()
    (tmp_path / "agentvault_registry" / "__init__.py").write_text("STALE_COPY = True\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    assert _package_root() == real != str(tmp_path)
    assert _names_after(("compliance_check_licence",)) == WANT


def test_every_import_order_reads_the_build_order():
    checks = MODULES[1:]
    # each check module imported FIRST (the rest after it, reversed), then the whole list reversed with the frame last, as the review asked:
    # every module gets to be the one whose import starts the registration, without a factorial of interpreters
    orders = [(m,) + tuple(reversed([x for x in checks if x != m])) for m in checks]
    orders.append(tuple(reversed(MODULES)))
    for order in orders:
        assert _names_after(order) == WANT, order


def test_register_keeps_the_order_and_never_adds_a_name_twice():
    from agentvault_registry.services import compliance_checks as cc
    assert [c.name for c in cc.CHECKS] == WANT
    before = list(cc.CHECKS)
    try:
        class Late(cc.Check):
            name = "zz_not_in_the_build_order"

        residency = next(c for c in cc.CHECKS if c.name == "residency")
        cc.CHECKS.remove(residency)
        cc.register(Late())
        cc.register(residency)                      # back in its build place, before the name outside the order
        cc.register(type(cc.CHECKS[0])())          # a second licence is not added
        assert [c.name for c in cc.CHECKS] == WANT + ["zz_not_in_the_build_order"]
    finally:
        cc.CHECKS[:] = before


def test_no_test_file_puts_the_image_source_ahead_of_the_tree():
    """The other half of the trial cut's red: a test module that inserts "/app/src" (the image's own source) at the front of sys.path when
    collected makes every later subprocess, and any later first import, take the image's copy instead of the tree under test."""
    import ast
    import pathlib
    found = []
    for f in sorted(pathlib.Path(__file__).resolve().parent.rglob("*.py")):
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"), filename=str(f))):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "insert"
                    and isinstance(node.func.value, ast.Attribute) and node.func.value.attr == "path"
                    and any(isinstance(a, ast.Constant) and a.value == "/app/src" for a in node.args)):
                found.append(f"{f.name}:{node.lineno}")
    assert not found, f"sys.path.insert(..., '/app/src') in {found}: append it, and only where agentvault_registry is not importable"
