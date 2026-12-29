"""89-MT14: a stand-in for an agent_spire function must not outlive its test.

routers/agent_mtls.py (and background_tasks/revocation_drill.py) bind register_agent_spire_entry and its siblings by name
when they are first imported. test_funds_hold_v0682_db's world patched agent_spire.register_agent_spire_entry with
`lambda did: ...` and only then imported agent_mtls (through a dotted monkeypatch target), so in a process where nothing had
imported agent_mtls yet, agent_mtls kept that lambda after the test: test_agent_own_key_v0688_db, run later in the same
process (after test_funds_hold_v0683_db, which borrows that world), failed 22 tests with "got an unexpected keyword argument
'fingerprint'". A fixture that patches such a name imports every module that binds it first.

RED control: against 097b37705 this names test_coordinated_suspension, test_funds_hold_v0682_db,
test_owner_reinstate_keeps_own_suspensions_v0682_db, test_physical_mvp_v0683_db and test_suspend_every_lever_v0682_db.
"""
from __future__ import annotations

import ast
import textwrap
from pathlib import Path
from typing import Dict, List, Set

TESTS = Path(__file__).resolve().parent
SRC = TESTS.parent / "src" / "agentvault_registry"
SPIRE = "agentvault_registry.services.agent_spire"


def holders() -> Dict[str, Set[str]]:
    """Every registry module that binds agent_spire names at import, with those names."""
    got: Dict[str, Set[str]] = {}
    for f in SRC.rglob("*.py"):
        if {"api_tests", "static"} & set(f.relative_to(SRC).parts):
            continue
        parts = f.relative_to(SRC).with_suffix("").parts
        for n in ast.parse(f.read_text(encoding="utf-8")).body:
            if isinstance(n, ast.ImportFrom) and n.module and (n.module == SPIRE or (n.level and n.module.endswith("agent_spire"))):
                got.setdefault("agentvault_registry." + ".".join(parts), set()).update(a.name for a in n.names)
    return got


def _imports(node: ast.AST) -> Set[str]:
    got: Set[str] = set()
    for x in ast.walk(node):
        if isinstance(x, ast.ImportFrom) and x.module:
            got |= {x.module} | {f"{x.module}.{a.name}" for a in x.names}
        elif isinstance(x, ast.Import):
            got |= {a.name for a in x.names}
        elif isinstance(x, ast.Call) and getattr(x.func, "attr", "") == "setattr" and x.args \
                and isinstance(x.args[0], ast.Constant) and str(x.args[0].value).startswith("agentvault_registry."):
            got.add(str(x.args[0].value).rsplit(".", 1)[0])      # a dotted monkeypatch target imports its module
    return got


def _patched(stmt: ast.AST, aliases: Set[str]) -> Set[str]:
    out: Set[str] = set()
    for x in ast.walk(stmt):
        if not (isinstance(x, ast.Call) and getattr(x.func, "attr", "") == "setattr" and x.args):
            continue
        a0 = x.args[0]
        if isinstance(a0, ast.Constant) and str(a0.value).startswith(SPIRE + "."):
            out.add(str(a0.value)[len(SPIRE) + 1:])
        elif isinstance(a0, ast.Name) and a0.id in aliases and len(x.args) > 1 and isinstance(x.args[1], ast.Constant):
            out.add(str(x.args[1].value))
    return out


def leaks(source: str, name: str, held: Dict[str, Set[str]]) -> List[str]:
    tree = ast.parse(source)
    top = set().union(set(), *(_imports(n) for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))))
    aliases = {"agent_spire"} | {a.asname or a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
                                 and n.module == "agentvault_registry.services" for a in n.names if a.name == "agent_spire"}
    found = []
    for fn in (n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))):
        seen = set(top)
        for stmt in fn.body:
            for patched in sorted(_patched(stmt, aliases)):
                for mod, names in sorted(held.items()):
                    if patched in names and mod not in seen:
                        found.append(f"{name}:{stmt.lineno} {fn.name} patches agent_spire.{patched} before {mod} is imported")
            seen |= _imports(stmt)
    return found


def test_agent_mtls_binds_the_names_by_import():
    held = holders()
    assert {"register_agent_spire_entry", "delete_agent_spire_entry"} <= held["agentvault_registry.routers.agent_mtls"]


def test_no_fixture_patches_an_agent_spire_name_before_the_modules_that_bind_it_are_imported():
    held = holders()
    found = [x for f in sorted(TESTS.glob("*.py")) for x in leaks(f.read_text(encoding="utf-8"), f.name, held)]
    assert found == []


def test_the_check_names_a_late_import_and_passes_an_early_one():
    held = {"agentvault_registry.routers.agent_mtls": {"register_agent_spire_entry"}}
    late = textwrap.dedent('''
        def world(monkeypatch):
            monkeypatch.setattr("agentvault_registry.services.agent_spire.register_agent_spire_entry", lambda did: "x")
            monkeypatch.setattr("agentvault_registry.routers.agent_mtls._patch_agent_card_mtls", None)
    ''')
    early = textwrap.dedent('''
        def world(monkeypatch):
            from agentvault_registry.routers import agent_mtls  # noqa: F401
            monkeypatch.setattr("agentvault_registry.services.agent_spire.register_agent_spire_entry", lambda did: "x")
    ''')
    aliased = textwrap.dedent('''
        from agentvault_registry.services import agent_spire as ih
        def world(monkeypatch):
            monkeypatch.setattr(ih, "register_agent_spire_entry", lambda did: "x")
    ''')
    assert leaks(late, "late.py", held) and leaks(aliased, "aliased.py", held)
    assert leaks(early, "early.py", held) == []
