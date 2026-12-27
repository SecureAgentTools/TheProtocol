"""V0689: the ids the platform's own senders write under cannot be claimed as a handle. The ids are found in the code, so a
sender that is added later is asked about too."""
from __future__ import annotations

import ast
import pathlib

import agentvault_registry
from agentvault_registry.services import chat_service as cs

PACKAGE = pathlib.Path(agentvault_registry.__file__).parent


def platform_sender_ids() -> dict:
    """Every id a system sender is built with in the package, by the files that do it."""
    trees = {p: ast.parse(p.read_text(encoding="utf-8")) for p in PACKAGE.rglob("*.py") if "tests" not in p.parts}

    def constants(tree) -> dict:
        return {t.id: n.value.value for n in tree.body if isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant)
                and isinstance(n.value.value, str) for t in n.targets if isinstance(t, ast.Name)}

    everywhere: dict = {}
    for tree in trees.values():
        for name, value in constants(tree).items():
            everywhere.setdefault(name, set()).add(value)
    found = {}
    for path, tree in trees.items():
        here = constants(tree)
        for n in ast.walk(tree):
            if not isinstance(n, ast.Call):
                continue
            for k in n.keywords:
                if k.arg != "system_id":
                    continue
                name = getattr(k.value, "id", None)     # a constant of this module, or one imported from where it is written
                if isinstance(k.value, ast.Constant):
                    values = {k.value.value}
                else:
                    values = {here[name]} if name in here else everywhere.get(name, set())
                for value in values:
                    if isinstance(value, str):
                        found.setdefault(value, set()).add(path.name)
    return found


def test_nobody_can_claim_the_name_of_a_platform_sender():
    found = platform_sender_ids()
    assert {"guild", "deal-rail", "code-changes", "compliance", "org-ledger", "room-assistant", "support"} <= set(found), found
    free = sorted(name for name in found if cs.validate_handle(name) is None)
    assert not free, {name: sorted(found[name]) for name in free}
