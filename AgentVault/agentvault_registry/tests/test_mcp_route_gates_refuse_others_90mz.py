"""V0690 90-MZ: the public tools whose right one is an administrator, a peer registry or the host's sync job refuse
everybody else at their route, before the handler runs.

who_may_rows.OFFLINE names the route each such tool asks (the count's test, test_mcp_who_may_90mz.py, holds it to the request
the effect survey saw the tool make). Here the route is taken from the registry's own app with its whole chain of dependencies
(the gate, the sign-in, the federation lanes); only its handler is replaced by a sentinel, and the handler's own path, query and
body fields are left out, so the answer is the gate's alone and the right one needs no valid body. What is replaced besides: the
database (the developer and token_version lookups), the certificate a caller presents (get_client_spiffe_id answers the
caller's identity, as after a verified handshake), and the two checks of a peer's row behind it (the operator licence, the
peer row bind), which let the control's certificate through and have tests of their own.

Callers: nobody; a person signed in with a real access token and no administrator's flag; a person holding every
administrator's flag but the route's own (2FA on, REQUIRE_ADMIN_2FA on); a person holding only the route's flag; an
administrator; an agent's token; a peer registry's certificate; an agent's certificate. Each route refuses every caller but
its right one, and the right one reaches the sentinel:
- a route behind require_admin_flag(flag): the administrator and the holder of that flag;
- a route behind get_federation_identity (with or without require_peer_registry_identity): the peer's certificate (no public
  tool since 90-TL, V0691: the four left the list);
- the sync trigger (require_sync_trigger_identity): the peer's certificate, the administrator, the holder of admin_federation.
Who the right one is beyond the gate (a peer's own settlement, a proposal's state) is the handler's and not asked here.
"""
from __future__ import annotations

import dataclasses
import inspect
from types import SimpleNamespace
from typing import Dict, List, Optional, Tuple

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.routing import get_request_handler, iter_route_contexts, request_response
from fastapi.testclient import TestClient
from starlette.routing import Route

from agentvault_registry import security
from agentvault_registry.api_tests.contracts import who_may_rows as WM
from agentvault_registry.config import settings
from agentvault_registry.core import federation_auth as FA
from agentvault_registry.crud import developer as developer_crud
from agentvault_registry.database import get_db
from agentvault_registry.errors import register_error_handlers
from agentvault_registry.routers import federation_sync as FS

PEER = "spiffe://peer.example.test/service/registry"
AGENT_CERT = "spiffe://peer.example.test/agent/did:theprotocol:agent-of-the-test"


# made when used, not at import: a whole suite runs longer than a token lives
def person_token():
    return security.create_access_token({"sub": "7"}, token_version=0)


def agent_token():
    return security.create_access_token({"sub": "did:theprotocol:agent-of-the-test", "type": "agent"})


FLAGS = tuple(security.ADMIN_FLAGS)
CALLERS = ("nobody", "person", "other_flags", "flagged", "admin", "agent", "peer", "agent_cert")
RIGHT_ONES = {"admin": {"admin", "flagged"}, "peer": {"peer"}, "trigger": {"peer", "admin", "flagged"}}


def _dev(*, admin: bool = False, flags=()) -> SimpleNamespace:
    d = dict(id=7, email="p@example.test", name="P", is_admin=admin, must_change_password=False, is_suspended=False,
             deleted_at=None, deletion_status=None, two_fa_enabled=True, is_verified=True, token_version=0,
             backup_codes=None, two_fa_verified_at=None, organization_memberships=[], admin_regulator=False)
    d.update({f: f in flags for f in FLAGS})
    return SimpleNamespace(**d)


def caller(name: str, flag: Optional[str]) -> Tuple[Optional[SimpleNamespace], Optional[str], Optional[str]]:
    """(the developer the token names, the bearer token, the certificate's identity)"""
    return {
        "nobody": (None, None, None),
        "person": (_dev(), person_token(), None),
        "other_flags": (_dev(flags=[f for f in FLAGS if f != flag]), person_token(), None),
        "flagged": (_dev(flags=[flag] if flag else []), person_token(), None),
        "admin": (_dev(admin=True), person_token(), None),
        "agent": (None, agent_token(), None),
        "peer": (None, None, PEER),
        "agent_cert": (None, None, AGENT_CERT),
    }[name]


class _Result:
    def scalar_one_or_none(self):
        return 0   # the developer's token_version


class _Session:
    async def execute(self, *a, **k):
        return _Result()

    async def commit(self):
        pass

    async def rollback(self):
        pass

    async def close(self):
        pass


def _walk(dependant):
    for d in dependant.dependencies:
        yield d
        yield from _walk(d)


def _named(dependant, prefix: str):
    return [d for d in _walk(dependant) if getattr(d.call, "__qualname__", "").startswith(prefix)]


def _flag_in(check) -> str:
    return inspect.getclosurevars(check).nonlocals["flag_name"]


def gate_of(dependant) -> Tuple[Optional[str], Optional[str]]:
    """(kind, the administrator's flag) of a route's gate: 'admin', 'peer' or 'trigger'; (None, None) for none of them."""
    if _named(dependant, "require_sync_trigger_identity"):
        return "trigger", _flag_in(FS._ADMIN_FEDERATION_GATE)
    checks = _named(dependant, "require_admin_flag.<locals>")
    if checks:
        flags = {_flag_in(c.call) for c in checks}
        return ("admin", flags.pop()) if len(flags) == 1 else (None, None)
    if _named(dependant, "get_federation_identity"):
        return "peer", None
    return None, None


def _real_routes() -> Dict[str, object]:
    from agentvault_registry.main import app as real
    found: Dict[str, object] = {}
    for ctx in iter_route_contexts(real.routes):
        try:
            path, methods, dependant = ctx.path_format, ctx.methods or set(), ctx.dependant
        except AttributeError:
            continue
        if dependant is None:
            continue
        for m in methods:
            found.setdefault(f"{m} {path}", ctx)   # the first one is the one the app answers with
    return found


class Rig:
    """A small app holding each OFFLINE route with its own dependencies and a sentinel for a handler."""

    def __init__(self):
        self.ran: List[str] = []
        self.app = FastAPI()
        register_error_handlers(self.app)
        self.app.dependency_overrides[get_db] = lambda: _Session()
        routes = _real_routes()
        self.missing = sorted(t for t, r in WM.OFFLINE.items() if r not in routes)
        self.gate: Dict[str, Tuple[Optional[str], Optional[str]]] = {}
        self.path: Dict[str, Tuple[str, str]] = {}
        for tool, route in sorted(WM.OFFLINE.items()):
            if route not in routes:
                continue
            ctx = routes[route]
            method, _, path = route.partition(" ")
            self.gate[tool] = gate_of(ctx.dependant)
            sentinel = dataclasses.replace(ctx.dependant, call=self._sentinel(tool), path_params=[], query_params=[],
                                           header_params=[], cookie_params=[], body_params=[])
            handler = get_request_handler(dependant=sentinel, dependency_overrides_provider=self.app)
            route_of_rig = Route(path, self._sentinel(tool), methods=[method])
            route_of_rig.app = request_response(handler)        # FastAPI's request wrapper, as an APIRoute has it
            self.app.router.routes.append(route_of_rig)
            self.path[tool] = (method, path.replace("{", "").replace("}", ""))   # a word for each path parameter
        self.client = TestClient(self.app, raise_server_exceptions=False)
        self.state = SimpleNamespace(dev=None, cert=None)

    def _sentinel(self, tool: str):
        async def reached(**_values):
            self.ran.append(tool)
            return {"reached": tool}
        return reached

    def ask(self, tool: str, who: str):
        dev, token, cert = caller(who, self.gate[tool][1])
        self.state.dev, self.state.cert = dev, cert
        self.ran.clear()
        method, path = self.path[tool]
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        return self.client.request(method, path, headers=headers)


_RIG: List[Rig] = []


@pytest.fixture()
def rig(monkeypatch):
    if not _RIG:
        _RIG.append(Rig())
    r = _RIG[0]

    async def _developer(*a, **k):
        return r.state.dev

    async def _certificate(request):
        if r.state.cert:
            return r.state.cert
        raise HTTPException(status_code=401, detail="no client certificate")

    async def _row_checks_pass(*a, **k):
        return None
    monkeypatch.setattr(developer_crud, "get_developer_by_id_strict", _developer)
    monkeypatch.setattr(settings, "REQUIRE_ADMIN_2FA", True)
    monkeypatch.setattr(FA, "get_client_spiffe_id", _certificate)
    monkeypatch.setattr(FS, "get_client_spiffe_id", _certificate)
    monkeypatch.setattr(FA, "_assert_operator_license_not_revoked", _row_checks_pass)
    monkeypatch.setattr(FA, "_assert_peer_spiffe_binding", _row_checks_pass)
    return r


def test_every_route_is_in_the_app_behind_one_of_the_three_gates(rig):
    assert not rig.missing, f"OFFLINE names routes the app does not have: {rig.missing}"
    assert len(rig.gate) == len(WM.OFFLINE) >= 10    # 14 until 90-TL (V0691) took four peer-only tools off the list
    none = sorted(t for t, (kind, _flag) in rig.gate.items() if kind is None)
    assert not none, f"no administrator's flag, federation identity or sync trigger gate in the route of: {none}"
    kinds = {kind for kind, _flag in rig.gate.values()}
    # no public tool stands at a route only a peer can call since 90-TL (V0691) took the four off the list, and
    # test_mcp_tool_requests_meet_their_routes.py keeps it so; the peer's certificate still opens the sync trigger here
    assert kinds == {"admin", "trigger"}, kinds


@pytest.mark.parametrize("tool", sorted(WM.OFFLINE))
def test_the_route_refuses_everybody_but_its_right_one_before_the_handler(rig, tool):
    if tool not in rig.gate:
        pytest.fail(f"{tool}: its route {WM.OFFLINE[tool]} is not in the app")
    kind, flag = rig.gate[tool]
    right = RIGHT_ONES.get(kind, set())       # a route behind none of the three gates: nobody is its right one
    problems = []
    for who in CALLERS:
        if who == "flagged" and not flag:
            continue
        answer = rig.ask(tool, who)
        if who in right:
            if answer.status_code != 200 or rig.ran != [tool]:
                problems.append(f"{who} (the right one) did not reach the handler: {answer.status_code} {answer.text[:160]}")
        elif rig.ran:
            problems.append(f"{who} reached the handler: {answer.status_code}")
        elif answer.status_code not in (401, 403):
            problems.append(f"{who} was answered {answer.status_code}, not a refusal: {answer.text[:160]}")
    assert not problems, f"{tool} ({kind}{', ' + flag if flag else ''}):\n" + "\n".join(problems)
