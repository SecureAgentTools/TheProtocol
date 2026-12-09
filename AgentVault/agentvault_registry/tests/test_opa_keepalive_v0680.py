"""V0680 80-OK (order gwo_260b08678f9d98afc7598674): OPA decisions keep their connection to the sidecar, and a query that gets no answer
is counted by policy and said once per window, never silently.

Measured on production, read only (2026-11-29 ~07:45Z):
  - EU opened 24 new TCP connections to eu-opa:8181 in 60 s while deciding 69 times a minute: the pooled client's connections expired
    after httpx's default keep-alive of 5 s, so a worker that asked less often than that made a new TLS handshake for its next decision.
    The V0678 console proof's one timeout was such a handshake (EOF under load, at the 1.0 s deadline).
  - the sidecar keeps an idle connection: a request on one TLS connection answered again after 120 s idle.
  - over 7 days: EU 1 OPA error in about 857,000 decisions (agent/allow), amsterdam 1 (developer/allow), hochiminh 1 (admin/allow),
    lisbon 1 (developer/allow), ASIA and shenzhen none; each a client timeout, and one transport error on amsterdam. Every one was logged at
    DEBUG only, and opa_client_errors_total names the cause, never the policy.
Pinned: two queries 6 s apart ride one connection (with the 5 s default they took two); the client is built with the keep-alive limits; a
timeout, a transport error and a non-200 are counted by policy and cause (opa_query_failures_total) and said at WARNING once per window per
(policy, cause), the rest of the window summed into the next line.
RED before: two connections for the two queries, no limits, no per-policy counter, the failures at DEBUG.
"""
from __future__ import annotations

import asyncio
import logging

import httpx
import pytest

from agentvault_registry import opa_client as oc

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
async def _fresh(monkeypatch):
    monkeypatch.setenv("OPA_ENABLED", "true")
    oc._client = None
    oc._failure_log.clear() if hasattr(oc, "_failure_log") else None
    yield
    if oc._client is not None and not oc._client.is_closed:
        await oc._client.aclose()
    oc._client = None


async def test_two_queries_six_seconds_apart_ride_one_connection(monkeypatch):
    accepted = []

    async def handle(reader, writer):
        accepted.append(writer.get_extra_info("peername"))
        try:
            while True:
                head = await reader.readuntil(b"\r\n\r\n")
                length = next((int(line.split(b":")[1]) for line in head.split(b"\r\n") if line.lower().startswith(b"content-length:")), 0)
                if length:
                    await reader.readexactly(length)
                body = b'{"result": true}'
                writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n%s" % (len(body), body))
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionResetError):
            pass
        finally:
            writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    monkeypatch.setenv("OPA_URL", f"http://127.0.0.1:{port}")
    try:
        assert (await oc.query_opa("agentvault/developer/allow", {"x": 1}))["result"] is True
        await asyncio.sleep(6.0)                          # past httpx's default keep-alive of 5 s
        assert (await oc.query_opa("agentvault/developer/allow", {"x": 2}))["result"] is True
    finally:
        await oc.close_client()                           # the pooled connection is open by design: close it, or wait_closed waits on it
        server.close()
        await asyncio.wait_for(server.wait_closed(), 10)
    assert len(accepted) == 1, f"{len(accepted)} connections for two decisions: a new handshake per decision"


async def test_the_client_is_built_with_the_keepalive_limits(monkeypatch):
    seen = {}
    real = httpx.AsyncClient

    def _capture(*a, **kw):
        seen.update(kw)
        return real(*a, **kw)
    monkeypatch.setattr(oc.httpx, "AsyncClient", _capture)
    monkeypatch.setenv("OPA_URL", "http://127.0.0.1:9")
    await oc.get_client()
    lim = seen.get("limits")
    assert isinstance(lim, httpx.Limits) and lim.keepalive_expiry >= 60 and lim.max_keepalive_connections >= 1
    assert oc.KEEPALIVE_SECONDS < 120, "below the idle the sidecar was measured to keep (120 s)"


def _value(policy, cause):
    return oc.OPA_QUERY_FAILURES_TOTAL.labels(policy=policy, cause=cause)._value.get()


@pytest.fixture
def answers(monkeypatch):
    """A client whose transport answers as the test says: raise a timeout, a transport error, or answer a status."""
    state = {"mode": "timeout"}

    def handler(request):
        if state["mode"] == "timeout":
            raise httpx.ReadTimeout("slow sidecar", request=request)
        if state["mode"] == "transport":
            raise httpx.ConnectError("handshake EOF", request=request)
        return httpx.Response(500, json={})
    real = httpx.AsyncClient
    monkeypatch.setattr(oc.httpx, "AsyncClient", lambda *a, **kw: real(transport=httpx.MockTransport(handler),
                                                                        **{k: v for k, v in kw.items() if k != "verify"}))
    monkeypatch.setenv("OPA_URL", "http://opa.test:8181")
    return state


async def test_a_query_without_an_answer_is_counted_by_policy_and_said_once_per_window(answers, monkeypatch, caplog):
    clock = {"t": 1000.0}
    monkeypatch.setattr(oc, "_monotonic", lambda: clock["t"])
    a, b = "agentvault/developer/allow", "agentvault/admin/allow"
    before = (_value(a, "timeout"), _value(b, "timeout"))
    with caplog.at_level(logging.WARNING, logger=oc.logger.name):
        for _ in range(3):
            assert await oc.query_opa(a, {}) is None
        assert await oc.query_opa(b, {}) is None
    assert (_value(a, "timeout") - before[0], _value(b, "timeout") - before[1]) == (3, 1), "counted by policy, every one"
    lines = [r.getMessage() for r in caplog.records if "[OPA]" in r.getMessage()]
    assert len([m for m in lines if a in m]) == 1 and len([m for m in lines if b in m]) == 1, "once per window per policy"
    assert all("timeout" in m and "deadline" in m for m in lines)
    caplog.clear()
    clock["t"] += oc.FAILURE_LOG_WINDOW_SECONDS + 1                       # the window has passed
    with caplog.at_level(logging.WARNING, logger=oc.logger.name):
        assert await oc.query_opa(a, {}) is None
    (line,) = [r.getMessage() for r in caplog.records if "[OPA]" in r.getMessage()]
    assert a in line and "3 queries" in line, "the two the window held, and this one"


@pytest.mark.parametrize("mode, cause", [("transport", "transport"), ("status", "status")])
async def test_a_transport_error_and_a_refusal_are_counted_by_policy_too(answers, mode, cause, caplog):
    answers["mode"] = mode
    p = "agentvault/agent/allow"
    before = _value(p, cause)
    with caplog.at_level(logging.WARNING, logger=oc.logger.name):
        assert await oc.query_opa(p, {}) is None
    assert _value(p, cause) - before == 1
    assert any("[OPA]" in r.getMessage() and cause in r.getMessage() and p in r.getMessage() for r in caplog.records)
