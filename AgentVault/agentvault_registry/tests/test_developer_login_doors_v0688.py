"""V0688: the main sockets and the MCP tester's event streams judge a developer login as the REST routes do.

routers/websocket.get_current_user_ws (behind the console's sockets) and routers/mcp_tester._resolve_admin_from_header (the two streams) take a
developer ACCESS token (security.access_token_subject) with the account's current token_version, of an account that is not deleted,
suspended or anonymized (security.refuse_closed_account). The last test names every place in the package that decodes a token, so a new one
cannot be added without saying what judges it.

The database is the only thing stood in for: it answers the token_version read with the account's current value and the account read with
the account.
"""
from __future__ import annotations

import ast
import pathlib
import types

import pytest
from fastapi import Depends, FastAPI, HTTPException, WebSocket
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError
from starlette.requests import Request
from starlette.websockets import WebSocketDisconnect

from agentvault_registry import security
from agentvault_registry.database import get_db
from agentvault_registry.routers import mcp_tester
from agentvault_registry.routers import websocket as wsmod
from agentvault_registry.services import TwoFactorAuthService

DEV_ID = 7
CURRENT_TV = 3


def _developer(**over):
    d = dict(id=DEV_ID, email="seven@example.test", name="Seven", is_admin=True, is_suspended=False, deleted_at=None,
             deletion_status=None, anonymized_at=None, token_version=CURRENT_TV, two_fa_enabled=False, must_change_password=False)
    d.update(over)
    return types.SimpleNamespace(**d)


class _Result:
    def __init__(self, value):
        self.value = value

    def scalar_one_or_none(self):
        return self.value


class _Db:
    """Answers the two reads a login makes: the account's token_version, then the account."""

    def __init__(self, developer, fails=False):
        self.developer, self.fails = developer, fails

    async def execute(self, stmt, *_a, **_k):
        if self.fails:
            raise OperationalError("SELECT", {}, Exception("too many clients already"))
        if stmt.column_descriptions[0]["name"] == "token_version":
            return _Result(None if self.developer is None else self.developer.token_version)
        return _Result(self.developer)


def _token(kind: str) -> str:
    if kind == "good":
        return security.create_access_token({"sub": str(DEV_ID)}, token_version=CURRENT_TV)
    if kind == "old_token_version":
        return security.create_access_token({"sub": str(DEV_ID)}, token_version=CURRENT_TV - 1)
    if kind == "refresh":
        return security.create_refresh_token(DEV_ID, token_version=CURRENT_TV)
    if kind == "partial_2fa":
        return TwoFactorAuthService.generate_partial_token(DEV_ID)
    if kind == "password_set":
        return security.create_access_token({"sub": str(DEV_ID), "purpose": "password-set", "tv": CURRENT_TV})
    if kind == "agent":
        return security.create_access_token({"sub": "did:theprotocol:x", "type": "agent", "agent_id": 1})
    raise AssertionError(kind)


NOT_A_LOGIN = ["refresh", "partial_2fa", "password_set", "agent", "old_token_version"]
CLOSED = {
    "account_deleted": {"deleted_at": "2026-01-01"},
    "account_suspended": {"is_suspended": True},
    "account_anonymized": {"deletion_status": "anonymized"},
}


# --- the sockets -------------------------------------------------------------------------------------------------------------------------

def _connect(developer, token, fails=False):
    """('dev:7', None) when the socket is let in, (None, (code, reason)) when it is closed."""
    app = FastAPI()

    @app.websocket("/ws")
    async def endpoint(websocket: WebSocket, dev=Depends(wsmod.get_current_user_ws)):
        await websocket.accept(subprotocol=wsmod._select_subprotocol(websocket))
        await websocket.send_text(f"dev:{dev.id}")
        await websocket.close()

    async def db():
        yield _Db(developer, fails)

    app.dependency_overrides[get_db] = db
    try:
        with TestClient(app).websocket_connect("/ws", subprotocols=["theprotocol.v1", wsmod.WS_BEARER_PREFIX + token]) as ws:
            return ws.receive_text(), None
    except WebSocketDisconnect as e:
        return None, (e.code, e.reason)


def test_the_socket_lets_a_good_session_in():
    assert _connect(_developer(), _token("good")) == (f"dev:{DEV_ID}", None)


@pytest.mark.parametrize("kind", NOT_A_LOGIN)
def test_the_socket_refuses_what_is_not_a_current_login(kind):
    assert _connect(_developer(), _token(kind)) == (None, (1008, "invalid_token"))


@pytest.mark.parametrize("reason", sorted(CLOSED))
def test_the_socket_refuses_a_closed_account(reason):
    assert _connect(_developer(**CLOSED[reason]), _token("good")) == (None, (1008, reason))


def test_the_socket_refuses_an_account_that_is_not_there():
    assert _connect(None, _token("good"))[1] == (1008, "invalid_token")


def test_a_database_that_cannot_answer_is_not_a_bad_login_on_the_socket():
    assert _connect(_developer(), _token("good"), fails=True) == (None, (1013, "credentials_unavailable"))


# --- the MCP tester's event streams ----------------------------------------------------------------------------------------------------------

def _request(token: str) -> Request:
    return Request({"type": "http", "method": "GET", "path": "/api/v1/admin/mcp-tester/event-stream", "query_string": b"",
                    "headers": [(b"authorization", f"Bearer {token}".encode())], "client": ("127.0.0.1", 1)})


async def _stream(developer, token, fails=False):
    return await mcp_tester._resolve_admin_from_header(_request(token), access_token=None, db=_Db(developer, fails))


async def _stream_refusal(developer, token, fails=False):
    with pytest.raises(HTTPException) as e:
        await _stream(developer, token, fails)
    return e.value


async def test_the_stream_lets_a_good_admin_session_in():
    developer = _developer()
    assert await _stream(developer, _token("good")) is developer


@pytest.mark.parametrize("kind", NOT_A_LOGIN)
async def test_the_stream_refuses_what_is_not_a_current_login(kind):
    refused = await _stream_refusal(_developer(), _token(kind))
    assert (refused.status_code, refused.detail) == (401, "invalid token")


@pytest.mark.parametrize("reason", sorted(CLOSED))
async def test_the_stream_refuses_a_closed_account(reason):
    refused = await _stream_refusal(_developer(**CLOSED[reason]), _token("good"))
    assert (refused.status_code, refused.detail) == (401, reason.replace("account_", "Account "))


async def test_the_stream_still_wants_an_admin():
    refused = await _stream_refusal(_developer(is_admin=False), _token("good"))
    assert (refused.status_code, refused.detail) == (403, "admin required")


async def test_a_database_that_cannot_answer_is_not_a_bad_login_on_the_stream():
    refused = await _stream_refusal(_developer(), _token("good"), fails=True)
    assert refused.status_code == 503


# --- every place that decodes a token -----------------------------------------------------------------------------------------------------

# (file, function): what judges the token there. A new decode fails this test until it is named here with its rule.
DECODES = {
    # a developer's login, judged by the shared rules (access_token_subject, token_version_current, the account's state)
    ("security.py", "verify_access_token_required"): "the REST login; get_current_developer then asks the account",
    ("security.py", "verify_access_token_optional_claims"): "the optional login; get_current_developer_optional asks the rest",
    ("security.py", "get_current_developer_unified"): "session and API key",
    ("routers/websocket.py", "get_current_user_ws"): "the sockets",
    ("routers/mcp_tester.py", "_resolve_admin_from_header"): "the tester's event streams",
    ("mcp/auth_bridge.py", "_authenticate_mcp_token"): "MCP: a developer login and an agent login",
    # a developer's login through get_current_developer_optional, or an agent's (agent_token_refusal)
    ("security.py", "get_current_actor_for_read"): "developer or agent",
    ("security.py", "get_current_actor_for_read_optional"): "developer or agent, anonymous on refusal",
    ("security.py", "verify_agent_token"): "an agent's token",
    # other kinds of token, each with its own rule
    ("security.py", "validate_refresh_token"): "a refresh token; the refresh route asks the account",
    ("security.py", "verify_temp_password_claims"): "a password-set token",
    ("services/two_factor_auth.py", "TwoFactorAuthService.verify_partial_token"): "the 2FA login's partial token",
    ("routers/auth_secure.py", "refresh_access_token"): "reads the refresh token's version after validate_refresh_token",
    ("routers/auth_secure.py", "logout"): "only ends sessions",
    # not a login
    ("main.py", "create_app._admin_caller_verified"): "the admin path throttle's exemption; the route still decides",
    ("middleware/metrics_collector.py", "MetricsCollectionMiddleware._extract_agent_info"): "metric labels",
    ("middleware/rate_limiter.py", "get_user_role_from_request"): "unverified, the rate bucket only",
    ("routers/oauth_federation.py", "revoke_token"): "unverified, only ends a token",
    # other keys, not this registry's secret
    ("security_utils.py", "JWTKeyManager.verify_token"): "its own key ring",
    ("services/oauth_keystore.py", "verify_self_signed"): "the OAuth signing key",
    ("services/oauth_peer_verify.py", "verify_peer_token"): "a peer registry's key",
}


def _decodes_in(source: str) -> set:
    """The function names (dotted) in one module that call jwt's decode, however jwt was imported."""
    tree = ast.parse(source)
    modules, functions = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules |= {a.asname or a.name for a in node.names if a.name == "jwt"}
        if isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] == "jwt":
            functions |= {a.asname or a.name for a in node.names if a.name in ("decode", "decode_complete")}
    found: set = set()

    def walk(node, path):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            path = path + [node.name]
        if isinstance(node, ast.Call):
            f = node.func
            via_module = (isinstance(f, ast.Attribute) and f.attr in ("decode", "decode_complete")
                          and isinstance(f.value, ast.Name) and f.value.id in modules)
            if via_module or (isinstance(f, ast.Name) and f.id in functions):
                found.add(".".join(path) or "<module>")
        for child in ast.iter_child_nodes(node):
            walk(child, path)

    walk(tree, [])
    return found


def test_every_token_decode_in_the_package_is_named():
    root = pathlib.Path(security.__file__).parent
    found = set()
    for path in root.rglob("*.py"):
        rel = path.relative_to(root)
        if "static" in rel.parts:
            continue
        found |= {(rel.as_posix(), name) for name in _decodes_in(path.read_text(encoding="utf-8"))}
    assert sorted(found - set(DECODES)) == [], "a token is decoded here and nothing says what judges it"
    assert sorted(set(DECODES) - found) == [], "named here, but no decode is there any more"


@pytest.mark.parametrize("source", [
    "import jwt\ndef door(t):\n    return jwt.decode(t, SECRET_KEY)\n",
    "def door(t):\n    import jwt as _pyjwt\n    return _pyjwt.decode_complete(t, key)\n",
    "from jwt import decode as read\ndef door(t):\n    return read(t, key)\n",
])
def test_the_finder_sees_each_way_of_writing_a_decode(source):
    assert _decodes_in(source) == {"door"}
