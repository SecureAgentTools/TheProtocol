"""V0690 24: a door that takes no API key asks security.came_by_api_key(), which also knows a developer session made from a key.

The source is read: a function that branches on the presented key itself is named here with its reason, or the test fails.
"""
from __future__ import annotations

import ast
import asyncio
import pathlib

import pytest

from agentvault_registry import security

ROOT = pathlib.Path(__file__).resolve().parents[1] / "src" / "agentvault_registry"
PRESENTED = {"presented_api_key_id", "presented_api_key_scopes"}
HELD_KEY = {"_PRESENTED_KEY_ID", "_PRESENTED_KEY_SCOPES"}

#: (module, function) that branches on the presented key on purpose, each with why that is not a door refusing a key
EXCEPTIONS = {
    ("security.py", "came_by_api_key"): "the function every door asks",
    ("security.py", "verify_access_token_required"): "the path a key signs in on",
    ("security.py", "get_current_actor_for_read_or_key"): "a read that takes a key on purpose",
    ("security.py", "key_may_mint"): "a rule of a key's scopes: no key makes a broader key",
    ("security.py", "end_of_a_new_key"): "writes down which key makes a key, and holds the new key to its end",
    ("security.py", "api_key_grants_admin"): "a rule of a key's scopes: which key reaches an admin gate",
    ("security.py", "require_admin_flag"): "the same rule, in the refusal's words",
    ("security.py", "_check"): "the same rule, inside require_admin_flag",
    ("crud/developer.py", "get_developer_by_plain_api_key"): "looks a key up",
    ("crud/developer.py", "get_api_key_row_by_plain_key"): "looks a key up",
    ("mcp/auth_bridge.py", "_add_mcp_relay_proof"): "adds the relay's proof where a key is sent on",
    ("mcp/tools_admin.py", "_get_effective_jwt"): "makes the session, marked as made from a key",
    ("mcp/tools_agent.py", "_chat_request"): "puts words to a door's refusal of a key",
    ("routers/auth_secure.py", "logout"): "a key has no session to end",
    ("routers/auth_secure.py", "create_api_key"): "a rule of a key's scopes: no key makes a broader key",
    ("routers/chat.py", "_approval_reader"): "a read that takes a key on purpose",
    ("routers/developers.py", "owner_mint_refusal"): "asks came_by_api_key() too; the bearer's prefix is the part its own test hands in",
    ("routers/device_push.py", "register_device"): "writes down which key a phone was paired with",
}


def _called(call: ast.Call) -> str:
    f = call.func
    return f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")


def _reads_key(node: ast.AST, held: set) -> bool:
    for n in ast.walk(node):
        if isinstance(n, ast.Name) and n.id in held:
            return True
        if not isinstance(n, ast.Call):
            continue
        if _called(n) in PRESENTED:
            return True
        if _called(n) == "get" and isinstance(n.func, ast.Attribute) and getattr(n.func.value, "id", "") in HELD_KEY:
            return True
        if _called(n) == "startswith" and n.args:
            a = n.args[0]
            if getattr(a, "value", None) == "avreg_" or getattr(a, "id", getattr(a, "attr", "")) == "API_KEY_PREFIX":
                return True
    return False


def _branches_on_the_key(fn: ast.AST) -> bool:
    held = {t.id for a in ast.walk(fn) if isinstance(a, ast.Assign) and _reads_key(a.value, set()) for t in a.targets if isinstance(t, ast.Name)}
    for n in ast.walk(fn):
        if isinstance(n, (ast.If, ast.IfExp, ast.While, ast.Assert)) and _reads_key(n.test, held):
            return True
        if isinstance(n, ast.Return) and isinstance(n.value, (ast.Compare, ast.BoolOp, ast.UnaryOp)) and _reads_key(n.value, held):
            return True
    return False


def _found(source: str) -> list:
    return [n.name for n in ast.walk(ast.parse(source)) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and _branches_on_the_key(n)]


def test_the_reading_sees_a_door_that_asks_the_presented_key_and_not_one_that_asks_the_function():
    asks_the_key = ("def a():\n    if presented_api_key_id() is not None or presented_api_key_scopes() is not None:\n        raise X\n",
                    "def a():\n    kid = security.presented_api_key_id()\n    if kid is not None:\n        raise X\n",
                    "def a(bearer):\n    if (bearer or '').startswith('avreg_'):\n        return 403\n",
                    "def a():\n    return presented_api_key_scopes() is None\n")
    for source in asks_the_key:
        assert _found(source) == ["a"], source
    assert _found("def a():\n    if came_by_api_key():\n        raise X\n") == []
    assert _found("def a():\n    record(api_key_id=presented_api_key_id())\n") == []       # written down, not decided on


def test_no_other_function_refuses_by_reading_the_presented_key_itself():
    found = set()
    for path in sorted(ROOT.rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        if rel.startswith(("alembic/", "api_tests/")):
            continue
        found |= {(rel, name) for name in _found(path.read_text(encoding="utf-8"))}
    assert sorted(found - set(EXCEPTIONS)) == [], "ask security.came_by_api_key(), or name the function above with its reason"
    assert sorted(set(EXCEPTIONS) - found) == [], "an exception that no longer reads the key"


@pytest.fixture
def a_session_made_from_a_key():
    set_to = security._SESSION_FROM_KEY.set(True)
    yield
    security._SESSION_FROM_KEY.reset(set_to)


def test_every_other_door_hears_it(a_session_made_from_a_key):
    from fastapi import HTTPException
    from agentvault_registry.routers import chat_session_invites
    from agentvault_registry.routers.developers import owner_mint_refusal
    from agentvault_registry.services import chat_approvals, chat_room_roles, device_enrollment, physical_presence
    assert security.came_by_api_key()
    assert physical_presence.credential() == "api_key"
    with pytest.raises(HTTPException) as e:
        device_enrollment.refuse_api_key()
    assert e.value.status_code == 403
    assert owner_mint_refusal(None, None, "a.session.token")[0] == 403
    with pytest.raises(HTTPException) as invite:     # refused before anything of the request or the database is read
        asyncio.run(chat_session_invites.issue_invite(None, developer=None, db=None))
    assert invite.value.status_code == 403
    owner = type("Actor", (), {"ptype": "developer", "key": "developer|1", "sent_with": "session"})()
    assert "signed-in console" in chat_room_roles._may_set(owner, "developer|1")
    assert chat_approvals.via_record(api_key_id=None, api_key_scopes=None, mcp_relay=False, surface=None)["credential"] == "api_key"
    assert security.developer_session_claims(1)["via"] == "api_key"
    assert not security.key_may_mint(None) and not security.key_may_mint(["mcp:tools"])


def test_a_session_of_a_person_passes_the_same():
    from agentvault_registry.services import chat_approvals, device_enrollment, physical_presence
    assert not security.came_by_api_key()
    assert physical_presence.credential() == "session"
    device_enrollment.refuse_api_key()
    assert chat_approvals.via_record(api_key_id=None, api_key_scopes=None, mcp_relay=False, surface=None)["credential"] == "session"
    assert "via" not in security.developer_session_claims(1)
    assert security.key_may_mint(None)
