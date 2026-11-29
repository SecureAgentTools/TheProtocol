"""V0677 77-SI (order gwo_d29abaeaa6f42c89cf63ff57; sessionlogs2026/DESIGN_2026-11-25_CHAT_LINK.md, part 4 "Add a session", rules 2 and 4): a
single-use session invite, the route the console's "Add a session" (77-LA) calls and the runner's `tp-chat init --invite` (77-LR1, 77-LR2)
takes. What needs no database is proven here; the four refusals, the contract with the two doubles and the seats on a REAL Postgres are in
tests/test_chat_session_invites_v0677_db.py.

  - an invite is one shell word the console takes (its runnerCommand rule), random, and kept only as its sha256;
  - the five roles carry the console's templates (the same wake mode and the rules 77-L2 will set);
  - CHAT_SESSION_INVITES_ENABLED is off unless set; off, both routes answer the switch's 403 before the body (one that is not JSON
    included) and touch nothing, are left out of the schema, and the public registry-config states the switch;
  - the issue route is a developer route that refuses a key by name; the redeem route takes the agent's own token and refuses an owner's
    session token by name; the bodies take the doubles' shapes and nothing else; no route reads an invite back; a chat service refusal
    that reaches the router answers its own status, never a 500;
  - the decide path refuses every agent token (an agent seated by an invite included) and every key, on the route and through MCP.
Red before: no module chat_session_invites, no route, no field.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import subprocess
import sys
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from agentvault_registry import security
from agentvault_registry.database import get_db
from agentvault_registry.routers import chat_session_invites as R
from agentvault_registry.services import chat_session_invites as svc

#: the console's runnerCommand rule (77-LA, services/chat/addSession.ts at 42c0dbb2e): only around such a value does it write the command
CONSOLE_INVITE = re.compile(r"^[A-Za-z0-9._~-]{8,200}$")
#: the console's role templates (77-LA, addSession.ts ROLE_TEMPLATES at 42c0dbb2e): the wake mode and the three rules of each role
CONSOLE_TEMPLATES = {
    "lead": ("listen", 30, 30, None), "code": ("on-call", 60, 12, None), "test": ("on-call", 60, 12, None),
    "release": ("on-call", 60, 12, None), "watch": ("listen", 120, 6, None),
}
DID = "did:theprotocol:si-unit-agent"


class _Untouchable:
    """A database a route must not reach: any use of it fails the test."""

    def __getattr__(self, name):
        raise AssertionError(f"the route used the database ({name}) before its refusal")


def _app(overrides=None) -> TestClient:
    app = FastAPI()
    app.include_router(R.router)

    async def no_db():
        yield _Untouchable()
    app.dependency_overrides[get_db] = no_db
    for dep, fn in (overrides or {}).items():
        app.dependency_overrides[dep] = fn
    return TestClient(app)


# ── the invite ─────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_an_invite_is_one_shell_word_the_console_takes_and_only_its_hash_is_kept():
    seen = {svc.new_invite() for _ in range(200)}
    assert len(seen) == 200                                                   # random: no two alike
    for inv in seen:
        assert CONSOLE_INVITE.fullmatch(inv) and svc.INVITE_RE.fullmatch(inv) and inv.startswith(svc.PREFIX)
        h = svc.invite_hash(inv)
        assert h == hashlib.sha256(inv.encode()).hexdigest() and inv not in h and len(h) == 64
    assert svc.TTL_S == 15 * 60                                               # the design names no expiry: 15 minutes


def test_the_roles_are_the_consoles_five_templates():
    assert list(svc.ROLES) == ["lead", "code", "test", "release", "watch"]
    for role, (mode, gather, budget, quiet) in CONSOLE_TEMPLATES.items():
        assert svc.ROLES[role]["wake_mode"] == mode
        assert svc.role_rules(role) == {"gather_seconds": gather, "budget_per_hour": budget, "quiet_hours": quiet}
    from agentvault_registry.services import chat_service as cs
    assert {r["wake_mode"] for r in svc.ROLES.values()} <= set(cs.WAKE_MODES)


# ── the switch ─────────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("value,on", [(None, False), ("", False), ("false", False), ("off", False), ("enforce", False),
                                      ("true", True), ("1", True), ("YES", True), (" on ", True)])
def test_the_switch_is_off_unless_set(monkeypatch, value, on):
    if value is None:
        monkeypatch.delenv(svc.SWITCH, raising=False)
    else:
        monkeypatch.setenv(svc.SWITCH, value)
    assert svc.enabled() is on and R.served() is on


def test_off_both_routes_answer_the_switch_before_the_body(monkeypatch):
    monkeypatch.delenv(svc.SWITCH, raising=False)
    c = _app()
    for path, body in (("/api/v1/chat/session-invites", None), ("/api/v1/chat/session-invites/redeem", {"no": "body"}),
                       ("/api/v1/chat/session-invites", {"agent_did": DID, "role": "code", "rooms": ["r"]})):
        r = c.post(path, json=body) if body is not None else c.post(path)
        assert r.status_code == 403 and r.json()["detail"] == R.SWITCHED_OFF, (path, r.status_code, r.text)
    for path in ("/api/v1/chat/session-invites", "/api/v1/chat/session-invites/redeem"):   # a body that is not JSON at all: the
        r = c.post(path, content=b"{not json", headers={"content-type": "application/json"})  # switch, not a 422 naming the route
        assert r.status_code == 403 and r.json()["detail"] == R.SWITCHED_OFF, (path, r.status_code, r.text)


@pytest.mark.parametrize("value,want", [(None, False), ("false", False), ("true", True)])
def test_registry_config_states_the_switch(monkeypatch, value, want):
    from agentvault_registry import main as M
    from agentvault_registry.core import federation_view as fv

    async def no_manifest():
        return None
    monkeypatch.setattr(fv, "manifest_now", no_manifest)
    if value is None:
        monkeypatch.delenv(svc.SWITCH, raising=False)
    else:
        monkeypatch.setenv(svc.SWITCH, value)
    route = next(r for r in M.app.routes if getattr(r, "path", "") == "/api/v1/public/registry-config")
    assert asyncio.run(route.endpoint())["chat_session_invites_enabled"] is want
    assert svc.enabled() is want                                              # the function both routes refuse on


def test_the_schema_leaves_the_routes_out_while_off_and_has_both_once_on(monkeypatch):
    from agentvault_registry import main as M
    M.app.openapi_schema = None
    try:
        paths = [p for p in M.app.openapi()["paths"] if p.startswith("/api/v1/chat/session-invites")]
    finally:
        M.app.openapi_schema = None
    assert os.environ.get(svc.SWITCH, "") == "" and paths == []
    code = ("import json, os; os.environ[%r] = 'true'\n"
            "from agentvault_registry.main import app\n"
            "print(json.dumps(sorted(p for p in app.openapi()['paths'] if p.startswith('/api/v1/chat/session-invites'))))" % svc.SWITCH)
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=600, env=dict(os.environ))
    assert out.returncode == 0, out.stderr[-2000:]
    assert json.loads(out.stdout.strip().splitlines()[-1]) == ["/api/v1/chat/session-invites", "/api/v1/chat/session-invites/redeem"]


# ── the routes' doors ──────────────────────────────────────────────────────────────────────────────────────────────────

def _deps(path: str):
    route = next(rt for rt in R.router.routes if rt.path == path)

    def walk(d, out):
        for x in d.dependencies:
            out.add(x.call)
            walk(x, out)
        return out
    return route, walk(route.dependant, set())


def test_the_issue_route_is_a_developer_route_and_the_redeem_route_an_agent_route():
    issue, calls = _deps("/api/v1/chat/session-invites")
    assert issue.methods == {"POST"} and issue.status_code == 201
    assert security.get_current_developer in calls
    assert not calls & {security.verify_agent_token, security.get_current_actor_for_read, security.get_current_actor_for_read_or_key}
    redeem, calls = _deps("/api/v1/chat/session-invites/redeem")
    assert redeem.methods == {"POST"}
    assert {security.get_current_agent, security.verify_agent_token} <= calls
    assert security.get_current_developer not in calls and security.get_current_actor_for_read_or_key not in calls


def test_no_route_reads_an_invite_back():
    assert sorted((rt.path, tuple(sorted(rt.methods))) for rt in R.router.routes) == [
        ("/api/v1/chat/session-invites", ("POST",)), ("/api/v1/chat/session-invites/redeem", ("POST",))]


def test_a_key_never_issues_an_invite(monkeypatch):
    monkeypatch.setenv(svc.SWITCH, "true")

    async def a_key():            # what verify_access_token_required publishes for an avreg_ key, in the request's own context
        security._PRESENTED_KEY_SCOPES.set(["*"])
        security._PRESENTED_KEY_ID.set(41)
        return SimpleNamespace(id=1, token_version=0)
    r = _app({security.get_current_developer: a_key}).post(
        "/api/v1/chat/session-invites", json={"agent_did": DID, "role": "code", "rooms": ["room-1"]})
    assert r.status_code == 403 and r.json()["detail"] == R.KEY_REFUSED


def test_an_owners_session_token_never_redeems_an_invite(monkeypatch):
    monkeypatch.setenv(svc.SWITCH, "true")

    async def the_agent():
        return SimpleNamespace(did=DID, id=7, status="active")

    async def owner_claims():
        return {"did": DID, "id": 7, "via": "owner", "owner": "1", "owner_tv": 0}
    r = _app({security.get_current_agent: the_agent, security.verify_agent_token: owner_claims}).post(
        "/api/v1/chat/session-invites/redeem", json={"invite": svc.new_invite()})
    assert r.status_code == 403 and r.json()["detail"] == R.OWNER_SESSION_REFUSED


def test_a_registry_service_token_never_redeems_an_invite(monkeypatch):
    # session-tester's review of 77-SI: the registry's own inner-call tokens carry act.sub "service:..." with the agent's sub
    # (services/exchange_service.py's repatriation legs); such a token is refused by name, an act token of the agent itself is not
    monkeypatch.setenv(svc.SWITCH, "true")
    seen = []

    async def the_agent():
        return SimpleNamespace(did=DID, id=7, status="active")

    async def service_claims():
        return {"did": DID, "id": 7, "act": {"sub": "service:exchange-gateway", "reason": "repatriation"}}
    r = _app({security.get_current_agent: the_agent, security.verify_agent_token: service_claims}).post(
        "/api/v1/chat/session-invites/redeem", json={"invite": svc.new_invite()})
    assert r.status_code == 403 and r.json()["detail"] == R.SERVICE_TOKEN_REFUSED

    async def own_act_claims():
        return {"did": DID, "id": 7, "act": {"sub": DID}}

    async def redeem(db, actor, invite):
        seen.append(actor)
        return {"rooms": []}
    monkeypatch.setattr(svc, "redeem", redeem)
    r = _app({security.get_current_agent: the_agent, security.verify_agent_token: own_act_claims}).post(
        "/api/v1/chat/session-invites/redeem", json={"invite": svc.new_invite()})
    assert r.status_code == 200 and len(seen) == 1, (r.status_code, r.text)


def test_a_chat_refusal_reaching_the_router_answers_its_own_status_never_a_500(monkeypatch):
    # the service reports a room's refusal by name (InviteRefusal) or, after the claim, in that room's entry; a chat service refusal
    # that still reaches the router answers as the chat routes translate it
    from agentvault_registry.services import chat_service as cs
    monkeypatch.setenv(svc.SWITCH, "true")
    rolled = []

    async def refused(*a, **k):
        raise cs.ChatError(409, "this room is archived: it can be read, not posted in")

    async def a_session():
        async def rollback():
            rolled.append(1)
        yield SimpleNamespace(rollback=rollback)

    async def the_developer():
        return SimpleNamespace(id=1, token_version=0)

    async def the_agent():
        return SimpleNamespace(did=DID, id=7, status="active", name="si")

    async def own_claims():
        return {"did": DID, "id": 7}
    monkeypatch.setattr(svc, "issue", refused)
    monkeypatch.setattr(svc, "redeem", refused)
    c = _app({get_db: a_session, security.get_current_developer: the_developer, security.get_current_agent: the_agent,
              security.verify_agent_token: own_claims})
    for path, body in (("/api/v1/chat/session-invites", {"agent_did": DID, "role": "code", "rooms": ["r"]}),
                       ("/api/v1/chat/session-invites/redeem", {"invite": svc.new_invite()})):
        r = c.post(path, json=body)
        assert r.status_code == 409 and r.json()["detail"] == "this room is archived: it can be read, not posted in", (path, r.text)
    assert rolled == [1, 1]


def test_the_bodies_take_the_doubles_shapes_and_nothing_else():
    ok = R.InviteIn(agent_did=DID, role="code", rooms=["room-work", "room-ops"])         # what chatApi.sessionInvite sends
    assert ok.model_dump() == {"agent_did": DID, "role": "code", "rooms": ["room-work", "room-ops"]}
    for bad in ({"agent_did": DID, "role": "code", "rooms": ["r"], "wake_mode": "off"},   # a field this release does not know
                {"agent_did": DID, "role": "code", "rooms": []},
                {"agent_did": DID, "role": "code", "rooms": [f"r{i}" for i in range(svc.MAX_ROOMS + 1)]}):
        with pytest.raises(ValidationError):
            R.InviteIn(**bad)
    assert R.RedeemIn(invite="inv_" + "a" * 43).invite.startswith("inv_")
    with pytest.raises(ValidationError):
        R.RedeemIn(invite="inv_" + "a" * 43, client_secret="x")


def test_the_service_refuses_an_unknown_role_and_a_bad_room_list_by_name():
    async def go(**kw):
        try:
            await svc.issue(_Untouchable(), SimpleNamespace(id=1, token_version=0), **{"agent_did": DID, "role": "code",
                                                                                         "rooms": ["r"], **kw})
        except svc.InviteRefusal as e:
            return e.detail
    assert asyncio.run(go(role="boss")).startswith("unknown_role: role is one of lead, code, test, release, watch")
    assert asyncio.run(go(rooms=["", "r"])).startswith("rooms: ")
    assert asyncio.run(go(rooms=["x" * 65])).startswith("rooms: ")


# ── the design's rule 2: a key or an agent never decides an approval ──────────────────────────────────────────────────

def test_the_decide_path_refuses_every_agent_token_and_every_key():
    from agentvault_registry.routers import chat
    decide = next(rt for rt in chat.router.routes if getattr(rt, "path", "").endswith("/approvals/decide"))
    calls = {d.call for d in decide.dependant.dependencies}
    assert security.get_current_developer in calls                            # a developer route, signed in
    assert not calls & {security.get_current_actor_for_read, security.get_current_actor_for_read_or_key, security.get_current_agent}
    agent = SimpleNamespace(did=DID, id=7, hashed_client_secret="x")
    own = security.create_access_token(data=security.agent_token_claims(agent))          # the token an invite-seated agent redeems with
    session, _ttl = security.create_owner_session_token(agent, SimpleNamespace(id=1, token_version=0))
    for tok in (own, session):
        with pytest.raises(HTTPException) as e:
            asyncio.run(security.verify_access_token_required(request=SimpleNamespace(), token=tok, db=_Untouchable()))
        assert e.value.status_code == 401                                     # refused before the database is asked
    from agentvault_registry.mcp.auth_bridge import MCPAuthContext, MCPAuthError
    from agentvault_registry.mcp.tools_chat_approvals import decide_chat_approval
    with pytest.raises(MCPAuthError):                                         # and through MCP, before any call
        asyncio.run(decide_chat_approval(MCPAuthContext(auth_type="agent", agent_did=DID, raw_token=own), "conv-1", "approve",
                                         ["apr_x"]))
