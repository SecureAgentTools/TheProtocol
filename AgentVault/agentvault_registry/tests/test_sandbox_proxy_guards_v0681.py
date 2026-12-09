"""V0681 80-SH: the sandbox proxy's two guards.

1. A lane whose target is this registry itself is refused, and not advertised, on a registry that does not state it is a
   sandbox. Four production registries forwarded their unauthenticated /api/v1/sandbox/{a,b} lanes into themselves: the
   frame template's target, registry-test, is an alias of the registry's own container. A sandbox keeps its own lane: there
   it is the API tutorials' Registry A by design (80-AT).
2. Every forward carries the caller's address (X-Forwarded-For, X-Real-IP), as this registry's edge observed it. Without it,
   the target saw the call from this registry's private address, which reads as internal traffic.

RED before (on v0680/cut2's sandbox_proxy.py): a production registry forwarded into itself, and no forward named the caller.
"""
from __future__ import annotations

import asyncio
import importlib

import pytest
from fastapi import HTTPException
from starlette.requests import Request

OWN = "http://127.0.0.1:8000"          # an address of this host: the kernel lets it be bound
ELSEWHERE = "http://192.0.2.10:8000"   # TEST-NET-1: never an address of this host


class _Client:
    """httpx.AsyncClient's stand-in: records what the proxy would send, answers 200."""
    calls: list = []

    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def request(self, method, url, headers=None, content=None):
        _Client.calls.append({"method": method, "url": url, "headers": dict(headers or {})})
        return _Resp()

    async def get(self, url, headers=None):
        _Client.calls.append({"method": "GET", "url": url, "headers": dict(headers or {})})
        return _Resp()


class _Resp:
    status_code = 200
    headers = {"content-type": "application/json"}
    content = b"{}"


def _proxy(monkeypatch, *, a=None, b=None, es=None, environment=None):
    for name, val in (("SANDBOX_A_INTERNAL_URL", a), ("SANDBOX_B_INTERNAL_URL", b), ("SANDBOX_ES_INTERNAL_URL", es),
                      ("REGISTRY_ENVIRONMENT", environment)):
        if val is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, val)
    from agentvault_registry.routers import sandbox_proxy
    m = importlib.reload(sandbox_proxy)
    _Client.calls = []
    monkeypatch.setattr(m.httpx, "AsyncClient", _Client)
    return m


def _request(headers=None, client=("198.51.100.7", 40000), path="/api/v1/sandbox/a/health"):
    scope = {"type": "http", "method": "GET", "path": path, "query_string": b"", "client": client,
             "headers": [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]}

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}
    return Request(scope, receive)


def _forward(m, url, request=None, path="health", frame="a"):
    return asyncio.run(m._proxy_to_sandbox(url, path, request or _request(), frame))


# ── guard 1: no lane into the registry itself, unless the registry is a sandbox ──────────────────────────────────────

def test_the_own_address_is_told_from_another():
    from agentvault_registry.routers import sandbox_proxy as m
    m._targets_self.cache_clear()
    assert m._targets_self(OWN) is True
    assert m._targets_self("http://localhost:8000") is True
    # (a frame container's own aliases, registry-test among them, are measured live in the hand-in: a container run with
    # --network none, as CI runs these tests, has no entry for its own name)
    assert m._targets_self(ELSEWHERE) is False
    assert m._targets_self("http://no-such-registry.invalid:8000") is False   # unresolvable: not this registry


def test_a_production_registry_refuses_a_lane_into_itself_and_does_not_advertise_it(monkeypatch):
    m = _proxy(monkeypatch, a=OWN, b=ELSEWHERE)          # REGISTRY_ENVIRONMENT unset reads production
    with pytest.raises(HTTPException) as exc:
        _forward(m, m.SANDBOX_A_URL)
    assert exc.value.status_code == 503
    assert "names this registry itself" in str(exc.value.detail) and "SANDBOX_A_INTERNAL_URL" in str(exc.value.detail)
    assert _Client.calls == []                            # never dialed
    assert m.configured_sandboxes() == ["b"]


def test_a_sandbox_keeps_its_own_lane(monkeypatch):
    m = _proxy(monkeypatch, a=OWN, environment="sandbox")
    resp = _forward(m, m.SANDBOX_A_URL)
    assert resp.status_code == 200 and len(_Client.calls) == 1
    assert _Client.calls[0]["url"] == f"{OWN}/health"
    assert m.configured_sandboxes() == ["a"]


def test_a_production_registry_still_forwards_to_another_registry(monkeypatch):
    m = _proxy(monkeypatch, a=ELSEWHERE)
    resp = _forward(m, m.SANDBOX_A_URL)
    assert resp.status_code == 200 and _Client.calls[0]["url"] == f"{ELSEWHERE}/health"
    assert m.configured_sandboxes() == ["a"]


# ── guard 2: the caller's address goes with the call ────────────────────────────────────────────────────────────────

def test_a_forward_names_the_caller_its_edge_observed(monkeypatch):
    m = _proxy(monkeypatch, a=ELSEWHERE)
    # behind the edge: the last X-Forwarded-For element is the address our nginx appended; the first is the caller's own word
    _forward(m, m.SANDBOX_A_URL, _request({"X-Forwarded-For": "203.0.113.5, 198.51.100.50"}, client=("172.16.0.9", 1)))
    sent = _Client.calls[-1]["headers"]
    assert sent["X-Forwarded-For"] == "198.51.100.50" and sent["X-Real-IP"] == "198.51.100.50"


def test_a_forged_header_never_becomes_the_targets_last_element(monkeypatch):
    # the session-lead's point: whatever the caller writes, the target's LAST X-Forwarded-For element (what its
    # effective_client_ip reads) is the address this registry's edge observed, and the caller's own headers are not copied
    m = _proxy(monkeypatch, a=ELSEWHERE)
    forged = {"X-Forwarded-For": "6.6.6.6, 7.7.7.7, 198.51.100.50", "X-Real-IP": "8.8.8.8", "Forwarded": "for=9.9.9.9"}
    _forward(m, m.SANDBOX_A_URL, _request(forged, client=("172.16.0.9", 1)))
    sent = _Client.calls[-1]["headers"]
    assert sent["X-Forwarded-For"] == "198.51.100.50"                 # one element, the edge's: nothing the caller wrote
    assert sent["X-Real-IP"] == "198.51.100.50"
    assert not any(k.lower() == "forwarded" for k in sent)
    from agentvault_registry.core.client_ip import effective_client_ip
    assert effective_client_ip(_request(sent, client=("172.16.0.2", 1))) == "198.51.100.50"   # the target reads the caller


def test_a_direct_call_is_named_by_its_peer_so_the_target_never_reads_it_as_internal(monkeypatch):
    m = _proxy(monkeypatch, a=OWN, environment="sandbox")   # the sandbox's own lane: the self-call that read as internal
    _forward(m, m.SANDBOX_A_URL, _request(client=("10.1.2.3", 1)))
    sent = _Client.calls[-1]["headers"]
    assert sent["X-Forwarded-For"] == "10.1.2.3" and sent["X-Real-IP"] == "10.1.2.3"
    from agentvault_registry.core.client_ip import is_internal_request
    assert is_internal_request(_request(sent, client=("172.16.0.2", 1))) is False   # what the target now concludes


def test_the_event_store_lane_names_the_caller_too(monkeypatch):
    m = _proxy(monkeypatch, es="http://192.0.2.11:8200")
    es = getattr(m.proxy_sandbox_es, "__wrapped__", m.proxy_sandbox_es)   # past the rate limiter's decoration
    asyncio.run(es("api/v1/events", _request({"X-Forwarded-For": "198.51.100.60"}, path="/api/v1/sandbox/es/api/v1/events")))
    sent = _Client.calls[-1]["headers"]
    assert sent["X-Forwarded-For"] == "198.51.100.60" and sent["X-Real-IP"] == "198.51.100.60"


def test_leave_the_module_as_an_unconfigured_registry_loads_it(monkeypatch):
    m = _proxy(monkeypatch)
    assert m.configured_sandboxes() == []
