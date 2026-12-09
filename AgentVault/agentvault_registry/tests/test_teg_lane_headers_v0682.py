"""V0682 82-SM: what the registry sends its TEG.

The registry reaches its TEG with an agent's own TEG token, or with its admin key on the admin lane. No path sends a header
that asks the TEG to act as another agent, and no path builds a bearer string out of an agent marker (a string that carries
an agent's DID for the TEG to act as). Two readings pin it:
  - every string the registry's code can send (each string literal in its Python source, docstrings aside, f-string parts
    included) is read for the header's name and for the marker;
  - the two helpers that build the TEG headers are driven with a token, a service marker and a marker-shaped string.
"""
from __future__ import annotations

import ast
import pathlib

import pytest

from agentvault_registry.routers import teg_integration as ti

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "agentvault_registry"
ACT_AS_HEADER = "x-act-as-agent"
AGENT_MARKER = "ADMIN_IMPERSONATE"
JWT = "eyJhbGciOiJIUzI1NiJ9.eyJhZ2VudF9pZCI6ImRpZDp0aGVwcm90b2NvbDp4In0.c2ln"
ADMIN_KEY = "admin-key-for-the-test"


def _python_files():
    return sorted(p for p in SRC.rglob("*.py") if "__pycache__" not in p.parts)


def _docstring_ids(tree):
    ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", None) or []
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
                    and isinstance(body[0].value.value, str):
                ids.add(id(body[0].value))
    return ids


def _sendable_strings(path):
    """(line, text) for each string literal in the file that is not a docstring. An f-string's literal parts are
    Constant nodes inside its JoinedStr, so they are read too."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    docs = _docstring_ids(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
            yield node.lineno, node.value


def _hits(predicate):
    out = []
    for path in _python_files():
        for line, text in _sendable_strings(path):
            if predicate(text):
                out.append(f"{path.relative_to(SRC)}:{line}")
    return out


def test_the_reading_covers_the_registry_source():
    files = _python_files()
    names = {p.name for p in files}
    # A sweep over nothing reads clean: the tree must be there, with the module that builds the TEG headers and the
    # tester flow that drives the TEG blocklist in it.
    assert len(files) > 300, len(files)
    assert "teg_integration.py" in names
    assert "test_flow_blocklist_enforcement.py" in names
    strings = sum(1 for _ in _sendable_strings(SRC / "routers" / "teg_integration.py"))
    assert strings > 500, strings


def test_the_reading_finds_a_planted_header_and_marker(tmp_path):
    # The reader itself, both ways: a header in an f-string and a marker in a plain string are found, a docstring is not.
    planted = tmp_path / "planted.py"
    planted.write_text(
        '"""Mentions X-Act-As-Agent and ADMIN_IMPERSONATE in a docstring only."""\n'
        'def f(did, key):\n'
        '    """Docstring: X-Act-As-Agent."""\n'
        '    h = {f"X-Act-As-Agent": did}\n'
        '    t = "ADMIN_IMPERSONATE:" + did\n'
        '    return h, t\n',
        encoding="utf-8",
    )
    found = list(_sendable_strings(planted))
    assert [line for line, text in found if ACT_AS_HEADER in text.lower()] == [4]
    assert [line for line, text in found if AGENT_MARKER in text] == [5]


def test_no_registry_string_names_the_act_as_header():
    assert _hits(lambda text: ACT_AS_HEADER in text.lower()) == []


def test_no_registry_string_carries_the_agent_marker():
    assert _hits(lambda text: AGENT_MARKER in text) == []


@pytest.mark.parametrize("token", [JWT, "SERVICE_TOKEN:svc-123", f"{AGENT_MARKER}:did:theprotocol:someone"])
def test_the_headers_never_name_another_agent(monkeypatch, token):
    monkeypatch.setattr(ti, "TEG_ADMIN_API_KEY", ADMIN_KEY)
    headers = ti.prepare_teg_headers(token)
    assert all(name.lower() != ACT_AS_HEADER for name in headers), headers


def test_a_token_and_a_service_marker_keep_their_headers():
    assert ti.prepare_teg_headers(JWT) == {"Authorization": f"Bearer {JWT}"}
    assert ti.prepare_teg_headers("SERVICE_TOKEN:svc-123") == {"X-Service-Token": "svc-123"}
    assert ti._extract_bearer_token(JWT) == JWT
    assert ti._extract_bearer_token("SERVICE_TOKEN:svc-123") == "svc-123"


def test_a_marker_shaped_string_is_not_made_into_the_admin_bearer(monkeypatch):
    monkeypatch.setattr(ti, "TEG_ADMIN_API_KEY", ADMIN_KEY)
    headers = ti.prepare_teg_headers(f"{AGENT_MARKER}:did:theprotocol:someone")
    assert ADMIN_KEY not in " ".join(headers.values()), headers
    assert ti._extract_bearer_token(f"{AGENT_MARKER}:did:theprotocol:someone:{ADMIN_KEY}") != ADMIN_KEY
