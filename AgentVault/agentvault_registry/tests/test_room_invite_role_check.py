"""Batch B, the cut (migration 0242_conv_part_role_invited): every role the chat code writes to a participant row is one
the database's ck_conv_part_role accepts. 'invited' (V0659 (f), the room invite) was not: the model carries no role check,
so only a migrated PostgreSQL refused it; tests built from the model never could. This reads the code's literal role
writes and the newest migration that sets the check, so the next new role fails here, not on a sandbox.
"""
from __future__ import annotations

import ast
import importlib.util
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "agentvault_registry"
VERSIONS = ROOT / "alembic" / "versions"

# a role on a row that is never inserted: the owner's read-only view of his agent's system thread (chat_service._owner_reader_row)
NEVER_STORED = {"reader"}


def newest_role_check():
    """The ROLES of the newest migration that sets ck_conv_part_role with a ROLES constant (file order is revision order)."""
    for p in sorted(VERSIONS.glob("*.py"), reverse=True):
        text = p.read_text(encoding="utf-8")
        if "ck_conv_part_role" in text and "ROLES = (" in text:
            spec = importlib.util.spec_from_file_location(p.stem, p)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return p.name, set(mod.ROLES)
    raise AssertionError("no migration sets ck_conv_part_role with a ROLES constant")


def written_roles():
    """Every literal role the chat code writes, read from the AST: `role="..."` in a call, `x.role = "..."`, and a tuple
    assignment's element (`have.state, have.role = "pending", "invited"`), never a neighbour's value."""
    out = {}
    for p in sorted((SRC / "services").glob("chat_*.py")) + sorted((SRC / "routers").glob("chat*.py")):
        for node in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call):
                for kw in node.keywords:
                    if kw.arg == "role" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                        out.setdefault(kw.value.value, p.name)
            elif isinstance(node, ast.Assign):
                for tgt in node.targets:
                    pairs = []
                    if isinstance(tgt, ast.Tuple) and isinstance(node.value, ast.Tuple):
                        pairs = list(zip(tgt.elts, node.value.elts))
                    else:
                        pairs = [(tgt, node.value)]
                    for t, v in pairs:
                        if isinstance(t, ast.Attribute) and t.attr == "role" and isinstance(v, ast.Constant) and isinstance(v.value, str):
                            out.setdefault(v.value, p.name)
    return out


def test_every_role_the_chat_code_writes_is_one_the_database_accepts():
    name, allowed = newest_role_check()
    written = written_roles()
    assert {"owner", "member", "moderator", "invited"} <= set(written), written      # the scan saw the writes it exists for
    refused = {r: f for r, f in written.items() if r not in allowed and r not in NEVER_STORED}
    assert not refused, f"written but refused by ck_conv_part_role ({name}): {refused}"


def test_control_the_check_before_this_migration_refuses_the_invite():
    spec = importlib.util.spec_from_file_location("m0242", VERSIONS / "0242_conv_part_role_invited.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    previous = set(re.findall(r"'([a-z_]+)'", mod.PREVIOUS_ROLE_CHECK))
    assert "invited" in written_roles() and "invited" not in previous
    assert mod.revision == "0242_conv_part_role_invited" and len(mod.revision) <= 32
