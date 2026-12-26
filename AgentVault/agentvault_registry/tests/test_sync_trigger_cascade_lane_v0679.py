"""V0679 79-SY (order gwo_ad1f36a19fbb3340e60d4c1b; found by 79-ST): the federation sync trigger's cascade reaches a peer as every
federation call does, over the federation lane, and never carries this registry's internal secret.

Measured read only from EU (2026-11-29 00:38Z, GET on the trigger's path, which the route refuses 405 before any dependency runs):
  - today's dial (this host's address, the name in the Host header only, verify=False): 7 of 7 peers refused the TLS handshake
    (TLSV1_UNRECOGNIZED_NAME): the edge's default server refuses a hello naming no server, since FA-3 card 2 (2026-11-15);
  - the crawl client's way (the name as the TLS server name, port 443): 7 of 7 reached the route, but 443 is each peer's public vhost,
    which sets X-Real-IP and asks no client certificate, so the receiver would refuse its mTLS mode and its internal lane: 401 at every
    peer, with EU's X-Federation-Secret on every request (the frames' vhosts strip it; the operators' pass it to their registries);
  - the federation lane (peer_request: the peer's :8443 with EU's SVID): 7 of 7 reached the route with the client certificate taken,
    the receiver's mode 1.
The lead's ruling (work room seq 3447): the cascade uses peer_request over the federation lane, sends no internal secret, and a test pins
both. Red on a762ca854: the cascade built its own httpx client, verify=False, with X-Federation-Secret and X-Federation-SPIFFE-ID.
"""
from __future__ import annotations

import ast
import inspect
import textwrap
from types import SimpleNamespace

import httpx
import pytest

pytestmark = pytest.mark.asyncio
SECRET = "f" * 48


def _cascade_src() -> str:
    from agentvault_registry.routers import federation_sync as fs
    src = inspect.getsource(fs.trigger_sync)
    i = src.index("cascade_sent = 0")
    return textwrap.dedent(src[src.rindex("\n", 0, i) + 1:])        # from the start of that line, then dedented


def test_the_cascade_goes_through_peer_request_never_a_hand_built_client():
    src = _cascade_src()
    calls = [n for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Call)]
    names = {getattr(c.func, "id", None) or getattr(c.func, "attr", None) for c in calls}
    assert "peer_request" in names
    assert "AsyncClient" not in names and "verify=False" not in src and "_needs_dns_bypass" not in src
    pr = next(c for c in calls if (getattr(c.func, "id", None) or getattr(c.func, "attr", None)) == "peer_request")
    kw = {k.arg: k.value for k in pr.keywords}
    assert isinstance(kw.get("internal_secret"), ast.Constant) and kw["internal_secret"].value is False
    assert "X-Federation-Secret" not in src and "FEDERATION_INTERNAL_SECRET" not in src


@pytest.fixture
def lane(monkeypatch):
    """The trigger route with two peers, its sync stubbed, and the federation lane's httpx client recording every dial."""
    from agentvault_registry.crud import crud_peer_registry
    from agentvault_registry.routers import federation_sync as fs
    from agentvault_registry.services import exchange_passport as xp
    from agentvault_registry.identity import svid_client
    from agentvault_registry.background_tasks import federation_sync as worker_mod
    monkeypatch.setenv("FEDERATION_INTERNAL_SECRET", SECRET)
    monkeypatch.setattr(svid_client, "get_spiffe_id", lambda: "spiffe://eu.test/service/registry")
    peers = [SimpleNamespace(name="asia", base_url="https://asia.test:8443"), SimpleNamespace(name="amsterdam", base_url="https://ams.test:8443")]

    async def _list(db, skip=0, limit=1000):
        return peers
    monkeypatch.setattr(crud_peer_registry, "list_active_peer_registries_all", _list)

    async def _sync(self, peer, spiffe):
        return True
    monkeypatch.setattr(worker_mod.FederationSyncWorker, "_sync_with_peer", _sync)

    async def _base(db, name):
        return next(p.base_url for p in peers if p.name == name)
    monkeypatch.setattr(xp, "_peer_base", _base)
    dials = []

    class _Client:
        def __init__(self, **cfg):
            self.cfg = cfg

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def request(self, method, url, json=None):
            dials.append({"method": method, "url": url, "json": json, "headers": dict(self.cfg.get("headers") or {})})
            return httpx.Response(200, json={"status": "completed"})
    monkeypatch.setattr(xp.httpx, "AsyncClient", _Client)
    monkeypatch.setattr(xp.peer_reader, "client", lambda site, *, cls, mode, **cfg: _Client(**cfg))
    monkeypatch.setattr(fs, "_last_trigger_ts", 0)
    return SimpleNamespace(fs=fs, dials=dials)


async def test_no_cascade_dial_carries_the_internal_secret(lane):
    out = await lane.fs.trigger_sync(body={"cascade": True}, db=None, identity="developer:1")
    assert out["cascade_sent"] == 2 and out["cascade_requested"] is True
    assert [d["url"].rsplit("/api/", 1)[1] for d in lane.dials] == ["v1/federation/sync/trigger"] * 2
    for d in lane.dials:
        assert d["method"] == "POST" and d["json"] == {"cascade": False}, "one hop: the peer does not cascade again"
        assert "X-Federation-Secret" not in d["headers"] and SECRET not in str(d["headers"])
        assert "X-Federation-SPIFFE-ID" not in d["headers"], "the SVID is the identity, not a header paired with a secret"


async def test_without_cascade_nothing_is_dialled(lane):
    out = await lane.fs.trigger_sync(body={"cascade": False}, db=None, identity="developer:1")
    assert out["cascade_sent"] == 0 and lane.dials == []


def test_other_callers_of_the_federation_lane_keep_what_they_send():
    """peer_request's default is unchanged: only the cascade opts out (internal_secret=False)."""
    import os
    from agentvault_registry.core.peer_credentials import PeerAddress
    from agentvault_registry.services import exchange_passport as xp
    os.environ["FEDERATION_INTERNAL_SECRET"] = SECRET
    to = PeerAddress("http://peer.test/x", {"name": "peer", "peer_type": "frame"})   # an address carries its peer row (V0687 87-TG)
    try:
        cfg, _ = xp._client_config_for(to)
        assert cfg["headers"].get("X-Federation-Secret") == SECRET
        cfg, _ = xp._client_config_for(to, internal_secret=False)
        assert "X-Federation-Secret" not in (cfg.get("headers") or {})
    finally:
        os.environ.pop("FEDERATION_INTERNAL_SECRET", None)
    assert inspect.signature(xp.peer_request).parameters["internal_secret"].default is True
