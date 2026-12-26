"""V0672 72-OP2 (order gwo_17f5d282c672ddcd22ca404e): a cloud operator reads its frame's Directory through its OWN registry.

Measured on production (2026-11-22): EU sets DIRECTORY_MTLS_URL, DIRECTORY_PUBLIC_URL and DISCOVERY_VIA_DIRECTORY; none of the four
operators sets any, so their Discovery has no federated-index strip and no "Markets in this federation". The provisioner's §OPDIST pair
(the frame's public path, read cross-origin) is newer than the four operators and was never rolled to them.

Now ONE flag, DIRECTORY_VIA_PARENT, writes every half on an operator: its /api/v1/public/directory relays to its parent frame over the
federation lane it already holds (core/parent_lane: the parent's mTLS address, this registry's SVID, the frame's
/api/v1/federation/directory aliases), and its registry-config advertises its own same-origin path. A frame is unchanged.

Through the real routes (an app with the Directory routers), the parent lane and the far side stood in. RED before: no relay, no alias,
and an operator with the flag advertised nothing.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import pytest

_REAL_CLIENT = httpx.AsyncClient     # the stand-in below replaces httpx.AsyncClient for the code under test only
FRAME_INDEX = {"data": {"agents": {"edges": [{"node": {"cardId": "c1", "name": "a sibling's agent"}}]}}}
SECRET = "proxy-trust-" + "x" * 40


def _env(monkeypatch, **env):
    for k in ("DIRECTORY_VIA_PARENT", "DIRECTORY_MTLS_URL", "DIRECTORY_PUBLIC_URL", "DISCOVERY_VIA_DIRECTORY", "PUBLIC_URL",
              "REGISTRY_PROXY_TRUST_SECRET"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)


OPERATOR = {"DIRECTORY_VIA_PARENT": "true", "PUBLIC_URL": "https://shenzhen.op.theprotocol.cloud:8443"}
FRAME = {"DIRECTORY_MTLS_URL": "https://eu-directory:8443", "DIRECTORY_PUBLIC_URL": "https://eu.theprotocol.cloud/api/v1/public/directory",
         "DISCOVERY_VIA_DIRECTORY": "true", "PUBLIC_URL": "https://eu.theprotocol.cloud"}


def test_one_flag_makes_an_operator_advertise_its_own_directory(monkeypatch):
    from agentvault_registry.routers import public_directory as pd
    _env(monkeypatch, **OPERATOR)
    assert pd.via_parent() is True
    assert pd.advertised_url() == "https://shenzhen.op.theprotocol.cloud/api/v1/public/directory"     # its 443 origin, same-origin for its console
    assert pd.discovery_enabled() is True


def test_control_an_operator_without_the_flag_offers_no_strip(monkeypatch):
    from agentvault_registry.routers import public_directory as pd
    _env(monkeypatch, PUBLIC_URL=OPERATOR["PUBLIC_URL"])
    assert (pd.via_parent(), pd.advertised_url(), pd.discovery_enabled()) == (False, "", False)


def test_control_a_frame_is_unchanged_and_never_relays(monkeypatch):
    from agentvault_registry.routers import public_directory as pd
    _env(monkeypatch, **FRAME)
    assert (pd.via_parent(), pd.advertised_url(), pd.discovery_enabled()) == (False, FRAME["DIRECTORY_PUBLIC_URL"], True)
    _env(monkeypatch, **{**FRAME, "DIRECTORY_VIA_PARENT": "true"})          # a frame holding its own index never relays
    assert pd.via_parent() is False


# ── the routes ────────────────────────────────────────────────────────────────────────────────────────────────────

class _Db:
    async def rollback(self):
        return None


def _app():
    from fastapi import FastAPI
    from agentvault_registry import database
    from agentvault_registry.routers import public_directory as pd
    app = FastAPI()
    app.include_router(pd.router)
    app.include_router(pd.federation_router)

    async def db():
        yield _Db()
    app.dependency_overrides[database.get_db] = db
    # the admitted-peer check itself is federation_auth's own (its tests); here an operator of the frame is one
    from agentvault_registry.core.federation_auth import require_peer_registry_identity
    app.dependency_overrides[require_peer_registry_identity] = lambda: "spiffe://eu.theprotocol.cloud/registry/shenzhen"
    return app


async def _call(method, path, **kw):
    async with _REAL_CLIENT(transport=httpx.ASGITransport(app=_app()), base_url="http://reg.test") as c:
        return await c.request(method, path, **kw)


@pytest.fixture
def parent(monkeypatch):
    """The parent lane and the far side stood in: every relayed request is recorded, and the parent answers as told."""
    from agentvault_registry.core import parent_lane
    from agentvault_registry.routers import public_directory as pd
    seen = SimpleNamespace(requests=[], origin="https://eu.theprotocol.cloud:8443", verify=object(),
                           answer=lambda req: httpx.Response(200, json=FRAME_INDEX))

    async def resolve(db):
        return seen.origin
    monkeypatch.setattr(parent_lane, "resolve_origin", resolve)
    monkeypatch.setattr(parent_lane, "client_verify", lambda url: seen.verify)
    real = _REAL_CLIENT

    def client(*a, **kw):
        assert kw.get("verify") is seen.verify, "the relay presents this registry's SVID (the lane's verify context)"

        def handler(req):
            seen.requests.append((req.method, str(req.url), req.content))
            return seen.answer(req)
        return real(transport=httpx.MockTransport(handler), timeout=kw.get("timeout"))
    _fake = client
    monkeypatch.setattr(pd.httpx, "AsyncClient", _fake)
    monkeypatch.setattr(pd.peer_reader, "client", lambda site, *, cls, mode, page=None, items=None, **kw: _fake(**kw))
    return seen


async def test_an_operators_directory_relays_to_its_frame_over_the_federation_lane(monkeypatch, parent):
    _env(monkeypatch, **OPERATOR)
    q = json.dumps({"query": "{ agents { edges { node { cardId } } } }"})
    r = await _call("POST", "/api/v1/public/directory/graphql", content=q, headers={"Content-Type": "application/json"})
    assert r.status_code == 200 and r.json() == FRAME_INDEX
    assert parent.requests == [("POST", "https://eu.theprotocol.cloud:8443/api/v1/federation/directory/graphql", q.encode())]
    r = await _call("GET", "/api/v1/public/directory/health")
    assert r.status_code == 200 and parent.requests[-1][:2] == ("GET", "https://eu.theprotocol.cloud:8443/api/v1/federation/directory/health")


async def test_every_way_the_relay_cannot_be_made_is_named(monkeypatch, parent):
    _env(monkeypatch, **OPERATOR)
    parent.origin = None
    r = await _call("GET", "/api/v1/public/directory/health")
    assert r.status_code == 503 and "not reachable over the federation lane" in r.text
    parent.origin, parent.verify = "https://eu.theprotocol.cloud:8443", None
    r = await _call("GET", "/api/v1/public/directory/health")
    assert r.status_code == 503 and "no SVID" in r.text
    parent.verify = object()
    parent.answer = lambda req: httpx.Response(404, json={"detail": "Not Found"})       # a parent that predates the alias
    r = await _call("GET", "/api/v1/public/directory/health")
    assert r.status_code == 502 and "does not serve the Directory" in r.text
    assert len(parent.requests) == 1                                                    # the first two never dialled


async def test_the_registries_answer_is_marked_again_against_the_operator(monkeypatch, parent):
    from agentvault_registry.services import directory_registries as dr
    _env(monkeypatch, **OPERATOR)
    frame_view = {"configured": True, "registries": [
        {"name": "EU", "public_url": "https://eu.theprotocol.cloud", "verified": True, "relation": "self"},
        {"name": "shenzhen", "public_url": "https://shenzhen.op.theprotocol.cloud", "verified": True, "relation": "peer"},
        {"name": "hochiminh", "public_url": "https://hochiminh.op.theprotocol.cloud", "verified": True, "relation": "candidate"},
        {"name": "far", "public_url": "https://far.example", "verified": False, "relation": "unverified"}]}
    parent.answer = lambda req: httpx.Response(200, json=frame_view)

    async def peers(db):
        return [{"name": "EU", "base_url": "https://eu.theprotocol.cloud:8443", "status": "ACTIVE"},
                {"name": "hochiminh", "base_url": "https://hochiminh.op.theprotocol.cloud:8443", "status": "ACTIVE"}]
    monkeypatch.setattr(dr, "load_peers", peers)
    r = await _call("GET", "/api/v1/public/directory/registries")
    assert r.status_code == 200
    assert {x["name"]: x["relation"] for x in r.json()["registries"]} == {
        "EU": "peer", "shenzhen": "self", "hochiminh": "peer", "far": "unverified"}
    assert parent.requests[-1][1] == "https://eu.theprotocol.cloud:8443/api/v1/federation/directory/registries"


async def test_the_frames_aliases_answer_only_through_its_own_terminator(monkeypatch):
    from agentvault_registry.routers import public_directory as pd
    _env(monkeypatch, **{**FRAME, "REGISTRY_PROXY_TRUST_SECRET": SECRET})
    asked = []
    real = _REAL_CLIENT

    def client(*a, **kw):
        def handler(req):
            asked.append(str(req.url))
            return httpx.Response(200, json=FRAME_INDEX)
        return real(transport=httpx.MockTransport(handler))
    _fake = client
    monkeypatch.setattr(pd.httpx, "AsyncClient", _fake)
    monkeypatch.setattr(pd.peer_reader, "client", lambda site, *, cls, mode, page=None, items=None, **kw: _fake(**kw))
    monkeypatch.setattr(pd, "_client_kwargs", lambda url: {})
    r = await _call("POST", "/api/v1/federation/directory/graphql", content="{}")
    assert r.status_code == 401 and asked == []                                   # a public request never reaches it
    vouched = {"X-SSL-Client-Cert": "-----cert-----", "X-SSL-Client-Verify": "SUCCESS", "X-Registry-Proxy-Auth": SECRET}
    r = await _call("POST", "/api/v1/federation/directory/graphql", content="{}", headers=vouched)
    assert r.status_code == 200 and r.json() == FRAME_INDEX
    assert asked == ["https://eu-directory:8443/graphql"]                          # the frame's own index, as its public route reads it


async def test_the_registry_config_route_says_it(monkeypatch):
    """The app's own registry-config endpoint (its frame-manifest database read stood in): an operator with the flag advertises its
    own path and turns the strip on; without it, nothing; a frame as before."""
    from agentvault_registry import main as M
    from agentvault_registry.core import federation_view as fv

    async def no_manifest():
        return None
    monkeypatch.setattr(fv, "manifest_now", no_manifest)
    route = next(r for r in M.app.routes if getattr(r, "path", "") == "/api/v1/public/registry-config")
    _env(monkeypatch, **OPERATOR)
    cfg = await route.endpoint()
    assert (cfg["directory_url"], cfg["directory_discovery_enabled"]) == (
        "https://shenzhen.op.theprotocol.cloud/api/v1/public/directory", True)
    _env(monkeypatch, PUBLIC_URL=OPERATOR["PUBLIC_URL"])
    cfg = await route.endpoint()
    assert (cfg["directory_url"], cfg["directory_discovery_enabled"]) == ("", False)
    _env(monkeypatch, **FRAME)
    cfg = await route.endpoint()
    assert (cfg["directory_url"], cfg["directory_discovery_enabled"]) == (FRAME["DIRECTORY_PUBLIC_URL"], True)
