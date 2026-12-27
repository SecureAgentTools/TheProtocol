"""The test page's sign-in help (GET /admin/api-test/sandbox-credentials) answers only when the test target states that it
is a sandbox (its public registry-config, core/registry_environment), and every sign-in it gives comes from the settings."""
from __future__ import annotations

import ast
import json
from pathlib import Path

import httpx
import pytest

from agentvault_registry.routers import admin_api_test as route

_REAL_CLIENT = httpx.AsyncClient
_SECRETS = ("admin-secret-from-settings", "developer-secret-from-settings", "agent-secret-held")


@pytest.fixture
def help_on(monkeypatch):
    """(what the target answers) -> the route's answer. `statement` None: the target does not answer."""
    monkeypatch.setattr(route, "SANDBOX_TUTORIAL_PASSWORD", _SECRETS[0])
    monkeypatch.setattr(route, "SANDBOX_DEVELOPER_PASSWORD", _SECRETS[1], raising=False)
    monkeypatch.setattr(route, "_sandbox_tokens", {"client_id": "held-client", "client_secret": _SECRETS[2]})

    async def ask(statement, *, target="http://sbx-alpha-registry:8000", status=200):
        monkeypatch.setattr(route, "API_TEST_TARGET_URL", target)

        def handler(request):
            if statement is None:
                raise httpx.ConnectError("no answer", request=request)
            assert request.url.path == "/api/v1/public/registry-config"
            return httpx.Response(status, json={"environment": statement})

        monkeypatch.setattr(route.httpx, "AsyncClient",
                            lambda *a, **k: _REAL_CLIENT(*a, **{**k, "transport": httpx.MockTransport(handler)}))
        return await route.get_sandbox_credentials(current_developer=None)

    return ask


def _assert_no_sign_in(answer):
    assert answer["sandbox_active"] is False
    for part in ("admin", "developer", "agent", "counterparty_agent"):
        assert answer[part] is None, part
    text = json.dumps(answer)
    assert not [s for s in _SECRETS if s in text] and "@" not in text


@pytest.mark.asyncio
@pytest.mark.parametrize("statement,target,status", [
    ("production", "http://sbx-alpha-registry:8000", 200),
    ("production", "http://registry-test:8000", 200),      # an address says nothing
    ("Sandbox", "http://sbx-alpha-registry:8000", 200),    # the statement is exact
    ("sandbox", "http://sbx-alpha-registry:8000", 503),
    (None, "http://registry-test:8000", 200),
], ids=["production", "production-named-test", "inexact", "refused", "no-answer"])
async def test_no_sign_in_unless_the_target_states_sandbox(help_on, statement, target, status):
    _assert_no_sign_in(await help_on(statement, target=target, status=status))


@pytest.mark.asyncio
async def test_a_target_that_states_sandbox_gets_the_sign_ins_from_the_settings(help_on):
    answer = await help_on("sandbox")
    assert answer["sandbox_active"] is True
    assert answer["admin"] == {"email": route.SANDBOX_TUTORIAL_EMAIL, "password": _SECRETS[0]}
    assert answer["developer"] == {"email": "developer@test.sandbox", "password": _SECRETS[1]}
    assert answer["agent"]["client_secret"] == _SECRETS[2]


@pytest.mark.asyncio
async def test_an_unset_setting_reads_as_not_set(help_on, monkeypatch):
    monkeypatch.setattr(route, "SANDBOX_DEVELOPER_PASSWORD", "", raising=False)
    monkeypatch.setattr(route, "SANDBOX_TUTORIAL_PASSWORD", "")
    answer = await help_on("sandbox")
    for part, setting in (("admin", "SANDBOX_TUTORIAL_PASSWORD"), ("developer", "SANDBOX_DEVELOPER_PASSWORD")):
        assert answer[part]["password"] is None
        assert answer[part]["note"] == f"not set ({setting})"


def test_no_password_is_written_in_the_route():
    tree = ast.parse(Path(route.__file__).read_text(encoding="utf-8"))
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == "get_sandbox_credentials")
    written = [v for d in ast.walk(fn) if isinstance(d, ast.Dict) for k, v in zip(d.keys, d.values)
               if isinstance(k, ast.Constant) and k.value in ("password", "email") and isinstance(v, ast.Constant)]
    assert written == []


def test_no_login_in_the_router_writes_the_developer_password():
    written = []
    for d in ast.walk(ast.parse(Path(route.__file__).read_text(encoding="utf-8"))):
        if not isinstance(d, ast.Dict):
            continue
        pairs = {k.value: v for k, v in zip(d.keys, d.values) if isinstance(k, ast.Constant)}
        user = pairs.get("username") or pairs.get("email")
        if (isinstance(user, ast.Constant) and user.value == "developer@test.sandbox"
                and isinstance(pairs.get("password"), ast.Constant)):
            written.append(d.lineno)
    assert written == []


def test_the_boundary_probe_makes_its_own_second_developer():
    source = (Path(route.__file__).parents[1] / "api_tests" / "categories" / "flow_auth_boundary"
              / "test_flow_auth_boundary.py").read_text(encoding="utf-8")
    assert "_mint_throwaway_developer(" in source and "developer@test.sandbox" not in source
