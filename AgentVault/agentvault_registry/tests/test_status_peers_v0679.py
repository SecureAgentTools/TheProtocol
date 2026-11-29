"""V0679 79-ST: production's /status read healthy peers as down, and listed Rosa twice.

Measured on production, read only (2026-11-28 21:0xZ):
  - /api/v1/stack-health said `down` for asia, amsterdam, hochiminh, lisbon, shenzhen and Rosa Regulator in 15 to 23 ms. Each peer's name
    resolves to this host, so the probe dialled https://<host IP>/health with the name in the Host header only. The edge's default
    server refuses a TLS handshake with no server name (`ssl_reject_handshake on`): curl the same way answered 000 in ~2 ms for all six,
    while with the name as the server name each answered 200 with a verified certificate. The peer crawl (agent_locations._crawl_get,
    CB-499) already sent the name as the server name; the stack-health probe did not.
  - "Rosa Regulator" (stack-health, no job: its name has a space) and "ROSA REGULATOR registry" (the fresh network, job rosa-registry)
    were never deduplicated: one registry, two rows, under two groups.
Fixed: the probe asks as the crawl asks (agent_locations.peer_health_status), and public_status.attach_registries names each row's
registry and gives a stack-health peer its fresh-network registry's job, so one row survives per job.
"""
from __future__ import annotations

import json
import pathlib

import httpx
import pytest


@pytest.fixture
def capture(monkeypatch):
    from agentvault_registry.routers import agent_locations as al
    seen = []

    def handler(request):
        seen.append({"url": str(request.url), "host": request.headers.get("host"), "sni": request.extensions.get("sni_hostname")})
        return httpx.Response(200, json={"status": "healthy"})
    monkeypatch.setattr(al, "_crawl_client", lambda timeout: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(al, "_get_host_public_ip", lambda: "203.0.113.8")
    return al, seen


async def test_a_peer_on_this_host_is_asked_by_address_with_its_name_as_the_tls_server_name(capture, monkeypatch):
    al, seen = capture
    monkeypatch.setattr(al, "_needs_dns_bypass", lambda host: True)
    assert await al.peer_health_status("https://asia.theprotocol.cloud/health") == 200
    (r,) = seen
    assert r["url"] == "https://203.0.113.8/health" and r["host"] == "asia.theprotocol.cloud"
    assert r["sni"] == "asia.theprotocol.cloud", "the edge refuses a handshake with no server name: the name must ride the TLS hello too"


async def test_a_peer_elsewhere_is_asked_at_its_own_address(capture, monkeypatch):
    al, seen = capture
    monkeypatch.setattr(al, "_needs_dns_bypass", lambda host: False)
    assert await al.peer_health_status("https://rosa.example.org/health") == 200
    assert seen[0]["url"] == "https://rosa.example.org/health" and seen[0]["sni"] is None


async def test_a_peer_that_cannot_be_reached_raises_and_never_reads_as_an_answer(monkeypatch):
    from agentvault_registry.routers import agent_locations as al

    def handler(request):
        raise httpx.ConnectError("refused", request=request)
    monkeypatch.setattr(al, "_crawl_client", lambda timeout: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(al, "_get_host_public_ip", lambda: "203.0.113.8")
    monkeypatch.setattr(al, "_needs_dns_bypass", lambda host: True)
    with pytest.raises(httpx.ConnectError):
        await al.peer_health_status("https://asia.theprotocol.cloud/health")


async def _stack_health_with(monkeypatch, probe):
    """The real /api/v1/stack-health route with one peer (asia) and its peer probe replaced: what the page reads for that peer."""
    import contextlib
    from agentvault_registry import database
    from agentvault_registry.main import app
    from agentvault_registry.routers import agent_locations as al

    async def _peers(db):
        return [{"name": "asia", "public_url": "https://asia.theprotocol.cloud", "peer_type": "frame", "trust_domain": "asia.example"}]

    @contextlib.asynccontextmanager
    async def _no_db():
        yield None
    monkeypatch.setattr(al, "_compute_trusted_registries", _peers)
    monkeypatch.setattr(database, "AsyncSessionLocal", _no_db)
    monkeypatch.setattr(al, "peer_health_status", probe)
    route = next(r for r in app.routes if getattr(r, "path", "") == "/api/v1/stack-health")
    out = await route.endpoint()
    return next(s for s in out["services"] if s["name"] == "asia")


async def test_stack_health_reads_an_unreachable_peer_down_and_an_answering_one_up(monkeypatch):
    async def _refused(url, timeout=4.0):
        raise httpx.ConnectError("refused")

    async def _answers(url, timeout=4.0):
        return 200

    async def _errors(url, timeout=4.0):
        return 503
    assert (await _stack_health_with(monkeypatch, _refused))["status"] == "down", "a peer that cannot be reached reads down"
    assert (await _stack_health_with(monkeypatch, _errors))["status"] == "down", "a peer answering 5xx reads down"
    assert (await _stack_health_with(monkeypatch, _answers))["status"] == "healthy"


def test_stack_health_asks_a_peer_through_the_shared_probe():
    src = (pathlib.Path(__file__).resolve().parents[1] / "src" / "agentvault_registry" / "main.py").read_text(encoding="utf-8")
    start = src.index("async def _probe(svc: dict) -> dict:")
    body = src[start:src.index("results = await asyncio.gather", start)]
    assert "_peer_health_status(url)" in body, "the peer branch asks agent_locations.peer_health_status"
    assert 'headers={"Host": parsed.hostname}' not in body, "no hand-built bypass without a server name"


@pytest.fixture
def rail(monkeypatch):
    from agentvault_registry.routers import public_status as ps
    monkeypatch.setenv("REGISTRY_NAME", "EU")
    monkeypatch.setenv("FRESH_NETWORK_JSON", json.dumps([
        {"name": "ASIA", "slug": "asia", "role": "frame", "console": "https://asia.theprotocol.cloud"},
        {"name": "ROSA REGULATOR", "slug": "rosa", "role": "frame", "console": "https://rosa.theprotocol.cloud"}]))

    async def _stack():
        return {"services": [
            {"name": "EU Registry", "status": "healthy", "ms": 60, "group": "core"},
            {"name": "EU OPA", "status": "healthy", "ms": 35, "group": "core"},
            {"name": "Rosa Regulator", "status": "healthy", "ms": 23, "group": "operator", "publicUrl": "https://rosa.theprotocol.cloud"},
            {"name": "asia", "status": "healthy", "ms": 20, "group": "frame", "publicUrl": "https://asia.theprotocol.cloud"}]}

    async def _fresh():
        out = ps._fresh_network_components()
        for c in out:
            c["status"] = "healthy" if c["job"] in ("asia-event-store", "asia-teg", "asia-registry", "rosa-registry") else None
        return out

    async def _history(jobs):
        return {"days": {j: {"2026-11-27": 1.0} for j in jobs if j not in ("eu-opa", "rosa-event-store", "rosa-teg")}, "source": "test"}
    monkeypatch.setattr(ps, "_stack_health", _stack)
    monkeypatch.setattr(ps, "_fresh_network_services", _fresh)
    monkeypatch.setattr(ps, "_history", _history)
    monkeypatch.setattr(ps, "load_incidents", lambda: [])
    ps._cache["snapshot"] = None
    yield ps
    ps._cache["snapshot"] = None


async def test_one_registry_once_with_its_components_named_by_it(rail):
    snap = await rail.build_status()
    comps = {c["name"]: c for c in snap["components"]}
    assert "ROSA REGULATOR registry" not in comps and "ASIA registry" not in comps, "the registry row is the live stack-health one"
    rosa = comps["Rosa Regulator"]
    assert (rosa["job"], rosa["group"], rosa["registry"], rosa["status"]) == ("rosa-registry", "frame", "ROSA REGULATOR", "up")
    assert rosa["days_known"] == 1, "its history now comes from its job"
    assert comps["ROSA REGULATOR EventStore"]["registry"] == "ROSA REGULATOR" and comps["ROSA REGULATOR TEG"]["registry"] == "ROSA REGULATOR"
    assert comps["asia"]["registry"] == "ASIA" and comps["ASIA TEG"]["registry"] == "ASIA"
    assert comps["EU OPA"]["registry"] == "EU" and comps["EU OPA"]["days_known"] == 0
    assert [c["name"] for c in snap["components"]].count("Rosa Regulator") == 1
    assert sum(1 for c in snap["components"] if c["job"] == "rosa-registry") == 1


def test_attach_registries_leaves_an_unmatched_peer_its_own_registry():
    from agentvault_registry.routers import public_status as ps
    out = ps.attach_registries([{"name": "shenzhen", "group": "operator"}, {"name": "EU TEG", "group": "core"}], [], "EU")
    assert [o["registry"] for o in out] == ["shenzhen", "EU"]
