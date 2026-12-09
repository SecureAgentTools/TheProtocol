"""V0681 80-GT: test-flow runs with the caller's bearer when the sandbox login fails, and a flow without a token says why.

V0680's regulator gate failed on two required checks NOT MEASURED, G11's "its licence reads licensed (its own admin read)" on alpha and
beta: every frame's API_TEST_TARGET_URL is the template's http://registry-test:8000, so test-flow took its sandbox branch, logged in with
the sandbox fixture accounts (Sandbox Regulator has none: 422) and ignored the gate's admin bearer.
Now (_flow_tokens): on a sandbox target the sandbox login comes first and a caller's token is ignored, as before (the testers' sweeps
run as the fixture accounts; the console's tester sends developer_token in every body, and a console's forwarded bearer is not this
registry's); when that login FAILS it says so and the caller's bearer is used, if this registry accepts it; with neither, the flow runs
without a token and G3 says why. Off a sandbox target, as before. Sandbox Regulator is never given sandbox credentials (that branch
onboards and funds agents).
RED on V0680's cut: no _flow_tokens, and the regulator flow's G3 said only "the suite ran without this frame's admin token".
    python3 -m pytest agentvault_registry/tests/test_test_flow_bearer_80gt.py -q
"""
import asyncio
import types

import pytest

from agentvault_registry.routers import admin_api_test as aat
from agentvault_registry.api_tests import regulator_frame as rf
from agentvault_registry.api_tests.categories.flow_regulator_frame import test_flow_regulator_frame as flow_mod


def _request(bearer=None):
    return types.SimpleNamespace(headers={"Authorization": f"Bearer {bearer}"} if bearer else {})


@pytest.fixture
def sandbox_target(monkeypatch):
    monkeypatch.setattr(aat, "API_TEST_TARGET_URL", "http://registry-test:8000")
    calls = {"n": 0}

    def login(result):
        async def _login():
            calls["n"] += 1
            if isinstance(result, Exception):
                raise result
            return result
        monkeypatch.setattr(aat, "get_sandbox_tokens", _login)
    return login, calls


def _tokens(req, body=None, dev=None):
    return asyncio.run(aat._flow_tokens(req, body or {"flow_name": "flow_regulator_frame_complete"}, dev))


def test_red_a_refused_sandbox_login_falls_back_to_the_callers_bearer(sandbox_target):
    login, calls = sandbox_target
    login((None, None))
    dev, agent, note = _tokens(_request("r-admin-token"), dev=object())
    assert (dev, agent) == ("r-admin-token", None) and calls["n"] == 1
    assert "sandbox login was refused" in note and "caller's bearer" in note


def test_red_a_login_that_raises_is_named_and_falls_back_too(sandbox_target):
    login, _ = sandbox_target
    login(ConnectionError("no route"))
    dev, _agent, note = _tokens(_request("r-admin-token"), dev=object())
    assert dev == "r-admin-token" and "ConnectionError" in note


def test_red_with_neither_a_bearer_nor_a_login_the_flow_says_why(sandbox_target):
    login, _ = sandbox_target
    login((None, None))
    dev, agent, note = _tokens(_request(None), dev=None)
    assert (dev, agent) == (None, None)
    assert note == "the sandbox login was refused, and the call carried no bearer this registry accepts"


def test_a_bearer_this_registry_does_not_accept_is_not_used(sandbox_target):
    """A console's tester forwards its own bearer, which only the proxy key authenticates here: never a flow's token."""
    login, _ = sandbox_target
    login((None, None))
    dev, _agent, note = _tokens(_request("a-console-token"), dev=None)
    assert dev is None and "no bearer this registry accepts" in note


def test_control_the_sandbox_login_still_wins_when_it_works(sandbox_target):
    """The testers' sweeps keep their fixture accounts, whatever bearer the call carries."""
    login, _ = sandbox_target
    login(("sbx-dev", "sbx-agent"))
    assert _tokens(_request("an-admin-token"), dev=object()) == ("sbx-dev", "sbx-agent", "the sandbox fixture accounts")


def test_control_a_body_token_on_a_sandbox_target_still_runs_the_fixtures(sandbox_target):
    """The console's own tester sends developer_token in every test-flow body: on a sandbox target the fixtures run, as before."""
    login, calls = sandbox_target
    login(("sbx-dev", "sbx-agent"))
    body = {"flow_name": "flow_mcp_lifecycle_complete", "developer_token": "console-dev", "agent_token": "console-agent"}
    assert _tokens(_request("hdr"), body=body, dev=object()) == ("sbx-dev", "sbx-agent", "the sandbox fixture accounts")
    assert calls["n"] == 1


def test_a_refused_login_falls_back_to_the_bearer_never_to_the_body(sandbox_target):
    login, _ = sandbox_target
    login((None, None))
    body = {"flow_name": "flow_regulator_frame_complete", "developer_token": "console-dev"}
    dev, _agent, _note = _tokens(_request("r-admin-token"), body=body, dev=object())
    assert dev == "r-admin-token"


def test_control_off_a_sandbox_target_the_body_token_is_used_as_before(monkeypatch):
    monkeypatch.setattr(aat, "API_TEST_TARGET_URL", "https://eu.example.org")
    body = {"flow_name": "x", "developer_token": "body-dev", "agent_token": "body-agent"}
    assert _tokens(_request("hdr"), body=body, dev=None) == ("body-dev", "body-agent", "the caller's token (the request body)")


def test_control_a_non_sandbox_target_takes_the_bearer_as_before(monkeypatch):
    monkeypatch.setattr(aat, "API_TEST_TARGET_URL", "https://eu.example.org")
    assert _tokens(_request("hdr"), dev=None) == ("hdr", None, "the caller's bearer")


# ── G3 (the gate's G11 leg): measured with a token, NOT MEASURED with the reason without one ──────────────────────────────────────

def _fetch(licence_verdict):
    async def fetch(url, headers=None):
        if url.endswith("/.well-known/registry-card.json"):
            return 200, '{"identity": {"trust_domain": "r.example.org"}, "federation": {"licence": {}}}'
        if url.endswith("/api/v1/admin/federation/licence/status"):
            assert headers and headers.get("Authorization", "").startswith("Bearer "), "the admin read carries the token"
            return 200, '{"self": {"verdict": "%s"}}' % licence_verdict
        return 404, ""
    return fetch


def _g3(rows):
    return next(r for r in rows if r["group"] == "G3" and "own admin read" in r["name"])


def test_control_a_run_with_the_bearer_measures_the_admin_read():
    rows = asyncio.run(rf.run_checks(_fetch("licensed"), "https://r.example.org", {"Authorization": "Bearer r-admin-token"}))
    assert _g3(rows)["ok"] is True


def test_red_a_run_without_a_token_says_why():
    rows = asyncio.run(rf.run_checks(_fetch("licensed"), "https://r.example.org", None,
                                     no_token_why="the sandbox login was refused, and the call carried no bearer this registry accepts"))
    g3 = _g3(rows)
    assert g3["ok"] is None and g3["said"].endswith(": the sandbox login was refused, and the call carried no bearer this registry accepts")


def test_red_the_flow_hands_test_flows_reason_to_the_checks(monkeypatch):
    seen = {}

    async def fake_run_checks(fetch, base, admin, now=None, no_token_why=""):
        seen.update(admin=admin, why=no_token_why)
        return [{"group": "G3", "name": "its licence reads licensed (its own admin read)", "ok": None, "said": no_token_why}]
    monkeypatch.setattr(flow_mod, "run_checks", fake_run_checks)
    cls = next(getattr(flow_mod, n) for n in dir(flow_mod) if n.startswith("Test") and n != "TestCase")
    tester = cls(base_url="https://r.example.org")
    tester.token_note = "the sandbox login was refused, and the call carried no bearer this registry accepts"
    out = asyncio.run(tester.test_regulator_frame_flow(None))
    assert seen == {"admin": None, "why": tester.token_note}
    assert out["results"][0]["skip_reason"].startswith("NOT MEASURED: the sandbox login was refused")
