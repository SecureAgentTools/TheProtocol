"""V0691 90-KY, DESIGN_90KY point 4: whoever opens the event store's socket from the registry names itself in a header.

The store here is a stand-in that writes down what reached it. The store's own half is tested beside the store
(agentvault-event-store/tests/test_ws_key_header_90ky.py).
"""
from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace

import pytest
from aiohttp import web

from agentvault_registry.background_tasks import reactor_base
from agentvault_registry.routers import mcp_tester as mt

WORD = "plantedword90ky0123456789abcdef"


@pytest.fixture
async def store(monkeypatch):
    """A socket that keeps each caller's address and headers and greets as the store does."""
    seen, known = [], {"is": True}

    async def events(request):
        seen.append((request.path_qs, dict(request.headers)))
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.send_json({"type": "connected", "credentialed": known["is"]})
        async for _ in ws:
            pass
        return ws

    app = web.Application()
    app.router.add_get("/ws/events", events)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    monkeypatch.setenv("EVENT_STORE_URL", f"http://127.0.0.1:{port}")
    monkeypatch.setenv("EVENT_STORE_INTERNAL_API_KEY", WORD)
    monkeypatch.delenv("EVENTSTORE_WS_AUTH_MODE", raising=False)
    yield SimpleNamespace(seen=seen, known=known, port=port)
    await runner.cleanup()


class _Probe(reactor_base.EventStoreReactor):
    event_type = "ProbeEvent"
    leader_key = "reactor_probe_90ky"
    name = "Probe"
    initial_delay_seconds = 0

    async def handle_event(self, event_data):
        return None


async def _dial_with_a_reactor(monkeypatch, store):
    async def yes(*a, **k):
        return True

    async def none(*a, **k):
        return None
    monkeypatch.setattr(reactor_base, "try_acquire_leadership", yes)
    monkeypatch.setattr(reactor_base, "renew_leadership", yes)
    monkeypatch.setattr(reactor_base, "get_redis", none)
    reactor_base._registered_leader_keys.discard(_Probe.leader_key)
    reactor = _Probe()
    reactor._running = True
    greeted = asyncio.Event()
    real = reactor._on_event

    async def _on_event(raw):
        await real(raw)
        greeted.set()
    reactor._on_event = _on_event
    task = asyncio.create_task(reactor._ws_loop())
    try:
        await asyncio.wait_for(greeted.wait(), timeout=10)
    finally:
        reactor._running = False
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def _lines(caplog, level=logging.DEBUG):
    return [r.getMessage() for r in caplog.records if r.levelno >= level]


async def test_a_reactor_names_itself_to_the_store_in_a_header(monkeypatch, store, caplog):
    with caplog.at_level(logging.DEBUG):
        await _dial_with_a_reactor(monkeypatch, store)
    (address, headers), = store.seen
    assert headers["X-Internal-Key"] == WORD and address == "/ws/events"
    assert not [ln for ln in _lines(caplog) if WORD in ln]
    assert not [ln for ln in _lines(caplog, logging.ERROR) if "does not know" in ln]


async def test_a_reactor_reads_the_stores_greeting(monkeypatch, store, caplog):
    store.known["is"] = False
    with caplog.at_level(logging.DEBUG):
        await _dial_with_a_reactor(monkeypatch, store)
    said = [ln for ln in _lines(caplog, logging.ERROR) if "does not know" in ln]
    assert len(said) == 1 and WORD not in said[0]


async def test_a_reactor_without_a_key_is_quiet(monkeypatch, store, caplog):
    """The control of the line above: an operator has no key and is greeted as unknown here; that is no error."""
    store.known["is"] = False
    monkeypatch.delenv("EVENT_STORE_INTERNAL_API_KEY")
    monkeypatch.delenv("EVENT_STORE_API_KEY", raising=False)
    monkeypatch.delenv("INTERNAL_API_KEY", raising=False)
    with caplog.at_level(logging.DEBUG):
        await _dial_with_a_reactor(monkeypatch, store)
    (_, headers), = store.seen
    assert "X-Internal-Key" not in headers
    assert not [ln for ln in _lines(caplog, logging.ERROR) if "does not know" in ln]


class _Browser:
    async def is_disconnected(self):
        return False


async def _until_upstream_opens(response):
    frames = response.body_iterator
    try:
        for _ in range(8):
            frame = await asyncio.wait_for(frames.__anext__(), timeout=10)
            if "upstream-open" in str(frame):
                return
        raise AssertionError("the panel's upstream never opened")
    finally:
        await frames.aclose()


@pytest.mark.parametrize("route,extra", [("event_stream_proxy", {}), ("event_stream_proxy_multi", {"frames": "a,b"})])
async def test_the_testers_panel_names_itself_in_a_header(monkeypatch, store, caplog, route, extra):
    async def admin(*a, **k):
        return None
    monkeypatch.setattr(mt, "_resolve_admin_from_header", admin)
    monkeypatch.setattr(mt, "_EMIT_ES_URL", "")
    monkeypatch.setattr(mt, "_EMIT_ES_B_URL", "")
    monkeypatch.setenv("EVENT_STORE_B_INTERNAL_URL", f"http://127.0.0.1:{store.port}")
    with caplog.at_level(logging.DEBUG):
        response = await getattr(mt, route)(request=_Browser(), access_token=None, db=None, **extra)
        await _until_upstream_opens(response)
    assert store.seen
    assert all(address == "/ws/events" and headers["X-Internal-Key"] == WORD for address, headers in store.seen)
    assert not [ln for ln in _lines(caplog) if WORD in ln]
