"""V0691 90-KY, DESIGN_90KY point 4: the event socket takes the key in the X-Internal-Key header.

What these pin, on the real router (only the database is absent, nothing connects anywhere):
- the header counts, the address still counts for one more release, and the header wins when both are there,
- the first message says whether the store knows the caller ("credentialed"), since a wrong key is not refused on a store that
  does not require one: the connection is public,
- where a key is required, the header is enough and nothing is refused less than before,
- with a real server: what each form of the call leaves in the server's log (the address form is the probe's control).
Run: python -m pytest tests/test_ws_key_header_90ky.py -q   (needs pytest and httpx)
"""
import asyncio
import json
import logging
import os
import socket
import sys
import threading
import time
from pathlib import Path

# The database module builds its engine at import; nothing here connects to it.
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://ci:ci@127.0.0.1:1/ci")

import pytest  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from starlette.websockets import WebSocketDisconnect  # noqa: E402

from src import internal_key  # noqa: E402
from src.routers import websocket as ws_router  # noqa: E402

KEY = "plantedword90ky0123456789abcdef"      # a test fixture, not a real secret
OTHER = "anotherword90ky0123456789abcdef"


@pytest.fixture(autouse=True)
def store_key(monkeypatch):
    monkeypatch.setattr(internal_key, "_CURRENT", KEY)
    monkeypatch.setattr(internal_key, "_PREVIOUS", "")
    monkeypatch.setenv("INTERNAL_API_KEY", KEY)
    monkeypatch.delenv("EVENTSTORE_WS_AUTH_REQUIRED", raising=False)


def _app():
    app = FastAPI()
    app.include_router(ws_router.router)
    return app


def _greeting(headers=None, query=""):
    with TestClient(_app()).websocket_connect(f"/ws/events{query}", headers=headers or {}) as ws:
        return ws.receive_json()


@pytest.mark.parametrize("headers,query,known", [
    ({"X-Internal-Key": KEY}, "", True),
    ({"x-internal-key": KEY}, "", True),
    (None, f"?token={KEY}", True),                                  # the old way, one more release
    ({"X-Internal-Key": KEY}, f"?token={OTHER}", True),             # the header wins
    ({"X-Internal-Key": OTHER}, f"?token={KEY}", False),
    ({"X-Internal-Key": OTHER}, "", False),
    (None, "", False),
])
def test_the_greeting_says_whether_the_store_knows_the_caller(headers, query, known):
    greeting = _greeting(headers, query)
    assert greeting["type"] == "connected" and greeting["credentialed"] is known


def test_where_a_key_is_required_the_header_is_enough(monkeypatch):
    monkeypatch.setenv("EVENTSTORE_WS_AUTH_REQUIRED", "true")
    assert _greeting({"X-Internal-Key": KEY})["credentialed"] is True
    assert _greeting(query=f"?token={KEY}")["credentialed"] is True
    for headers, query in (({"X-Internal-Key": OTHER}, ""), (None, ""), ({"X-Internal-Key": OTHER}, f"?token={KEY}")):
        with pytest.raises(WebSocketDisconnect) as refused:
            _greeting(headers, query)
        assert refused.value.code == 1008


class _Lines(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.lines = []

    def emit(self, record):
        self.lines.append(record.getMessage())


@pytest.fixture
def served():
    """The router on a real server, with every log line it and the server write."""
    import uvicorn

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(_app(), host="127.0.0.1", port=port, log_config=None, access_log=True))
    kept, handler = [], _Lines()
    for name in ("", "uvicorn", "uvicorn.error", "uvicorn.access", "src.routers.websocket"):
        lg = logging.getLogger(name)
        kept.append((lg, lg.level, lg.disabled))
        lg.addHandler(handler)
        lg.setLevel(logging.DEBUG)
        lg.disabled = False
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.05)
    assert server.started
    yield port, handler.lines
    server.should_exit = True
    thread.join(10)
    for lg, level, disabled in kept:
        lg.removeHandler(handler)
        lg.setLevel(level)
        lg.disabled = disabled


def _dial(port, query="", headers=None):
    from websockets.asyncio.client import connect

    async def go():
        async with connect(f"ws://127.0.0.1:{port}/ws/events{query}", additional_headers=headers or {}) as ws:
            return json.loads(await ws.recv())
    return asyncio.run(go())


def test_the_log_of_a_header_caller(served):
    port, lines = served
    assert _dial(port, headers={"X-Internal-Key": KEY})["credentialed"] is True
    time.sleep(0.2)
    assert [ln for ln in lines if "/ws/events" in ln], "the server wrote no line of the connect: the probe sees nothing"
    # (the client's own lines of its handshake are in the root logger too and name the header: they are not the store's)
    store_lines = [ln for ln in lines if not ln.startswith(("> ", "< ", "= "))]
    assert not [ln for ln in store_lines if KEY in ln]


def test_the_log_of_an_address_caller(served):
    """The control of the probe above."""
    port, lines = served
    assert _dial(port, query=f"?token={KEY}")["credentialed"] is True
    time.sleep(0.2)
    assert [ln for ln in lines if KEY in ln and "[accepted]" in ln]
