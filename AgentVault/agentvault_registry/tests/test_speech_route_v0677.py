"""V0677 77-M5: POST /api/v1/speech/transcribe, through the real route to the real sidecar server on a Unix socket.

The sidecar (agentvault_speech_service/server.py) runs on a temporary socket with a stand-in for whisper-cli; the route runs in
an app of its own with the actor dependency answered (the real one refuses an anonymous call: pinned below). What this pins:
  - the switch: 404 unless VOICE_INPUT_MODE is device+frame; the speech pack's `frame` is available only while the switch says
    so AND the sidecar's socket is there, and it names this registry;
  - a take becomes text, the language passed on; the sidecar not running is 502, never "busy";
  - one at a time: of four takes at once, three are read and one is told busy (503, Retry-After), as the console expects;
  - a take over the limit is refused (413) and never reaches the sidecar; a body that is not the console's shape is the
    sidecar's 415; a model that is not the pinned one is 502 (an operator's problem), never "busy";
  - nothing of a take's text is in the registry's log;
  - the route is mounted in main and refuses an anonymous caller.
RED before: no route, no `frame_offered`.
"""
from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import json
import logging
import os
import pathlib
import stat
import sys
import threading
import time

os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://ci:ci@localhost:5432/ci")
os.environ.setdefault("API_KEY_SECRET", "ci-dummy-secret-0123456789abcdef")

import pytest  # noqa: E402
from fastapi import FastAPI, Request  # noqa: E402  (Request at module level: the actor override's annotation)
from fastapi.testclient import TestClient  # noqa: E402

from agentvault_registry.routers import speech  # noqa: E402
from agentvault_registry.security import get_current_actor_for_read  # noqa: E402
from agentvault_registry.services import speech_pack  # noqa: E402

_spec = importlib.util.spec_from_file_location("speech_service_tests_v0677",
                                               pathlib.Path(__file__).with_name("test_speech_service_v0677.py"))
svc_tests = importlib.util.module_from_spec(_spec)   # the stand-in model, the stand-in whisper-cli and the WAV builder
_spec.loader.exec_module(svc_tests)

TEXT = svc_tests.TEXT
wav = svc_tests.wav


class Sidecar:
    """The real server.py on its own loop in a thread."""

    def __init__(self, env):
        self.env = env

    def __enter__(self):
        self.loop = asyncio.new_event_loop()
        ready = threading.Event()

        def run():
            asyncio.set_event_loop(self.loop)
            self.server = self.loop.run_until_complete(self.env["srv"].serve(self.env["srv"].Config()))
            ready.set()
            self.loop.run_forever()
        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()
        assert ready.wait(10)
        return self

    def __exit__(self, *exc):
        async def stop():
            self.server.close()
            await self.server.wait_closed()
        asyncio.run_coroutine_threadsafe(stop(), self.loop).result(10)
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(10)


@pytest.fixture()
def env(tmp_path, monkeypatch):
    e = svc_tests.make_env(tmp_path, monkeypatch)
    monkeypatch.setenv("SPEECH_SERVICE_SOCKET", e["sock"])
    monkeypatch.setenv("VOICE_INPUT_MODE", "device+frame")
    monkeypatch.setenv("REGISTRY_NAME", "Sandbox Alpha")
    app = FastAPI()
    app.include_router(speech.router)
    class _Dev:
        def __init__(self, i):
            self.id = i
    # one caller per X-Test-Caller (V0678 78-M5F: a caller holds at most one place)
    def _actor(request: Request):
        return {"kind": "developer", "developer": _Dev(request.headers.get("x-test-caller"))}
    app.dependency_overrides[get_current_actor_for_read] = _actor
    e["client"] = TestClient(app)
    return e


def _post(client, body, lang="en", headers=None):
    return client.post("/api/v1/speech/transcribe", content=body,
                       headers={"Content-Type": "audio/wav", "X-Speech-Language": lang, **(headers or {})})


def test_the_switch_and_the_socket_decide_whether_tier_b_is_offered(env, monkeypatch):
    for m in ("off", "device", "nonsense"):
        monkeypatch.setenv("VOICE_INPUT_MODE", m)
        assert _post(env["client"], wav(1.0)).status_code == 404
        assert speech_pack.console_pack()["frame"] == {"available": False, "registry_name": None}
    monkeypatch.setenv("VOICE_INPUT_MODE", "device+frame")
    r = _post(env["client"], wav(1.0))
    assert r.status_code == 502 and "not running" in r.json()["detail"], "no sidecar: never said as busy"
    assert speech_pack.console_pack()["frame"]["available"] is False
    with Sidecar(env):
        frame = speech_pack.console_pack()["frame"]
        assert frame["available"] is True and frame["registry_name"]


def test_a_take_becomes_text_with_its_language(env):
    with Sidecar(env):
        r = _post(env["client"], wav(2.0), lang="de-DE")
    assert r.status_code == 200 and r.json() == {"text": f"{TEXT} marmalade orbit"}
    [call] = svc_tests._calls(env)
    assert call["args"][call["args"].index("-l") + 1] == "de"


@pytest.mark.parametrize("fourth_is_late_by", [0.0, 1.5])
def test_one_at_a_time_and_the_fourth_is_told_busy(env, monkeypatch, tmp_path, fourth_is_late_by):
    """Four callers, three places. Time decides nothing here: the stand-in model holds every take that has a place until the test has seen the
    fourth caller answered (an event the test sets), so a slow box, or a fourth caller that comes seconds late, cannot let it in. It read 200
    once in CI (run 4793) when a sleep of 0.6 s ended before the fourth caller's request had come."""
    release = tmp_path / "release"
    monkeypatch.setenv("FAKE_HOLD_FILE", str(release))
    results = {}

    def take(i):
        if i == 3:
            time.sleep(fourth_is_late_by)
        results[i] = _post(env["client"], wav(1.0), headers={"X-Test-Caller": f"c{i}"})   # four callers, one place each
    with Sidecar(env):
        ts = [threading.Thread(target=take, args=(i,)) for i in range(4)]
        try:
            [t.start() for t in ts]
            end = time.monotonic() + 30
            while time.monotonic() < end and not any(r.status_code == 503 for r in list(results.values())):
                time.sleep(0.01)
            answered_while_held = sorted(r.status_code for r in list(results.values()))
        finally:
            release.write_text("go")                  # the three held takes may be read now
        [t.join(30) for t in ts]
    assert answered_while_held == [503], "while the three places were held, only the fourth caller was answered, and told busy"
    assert not any(t.is_alive() for t in ts)
    codes = sorted(r.status_code for r in results.values())
    assert codes == [200, 200, 200, 503]
    busy = next(r for r in results.values() if r.status_code == 503)
    assert busy.json()["detail"] == "busy, try again" and busy.headers.get("retry-after") == "2"


def test_over_the_limit_is_refused_before_the_sidecar_and_a_wrong_shape_is_its_415(env):
    with Sidecar(env):
        too_long = _post(env["client"], wav(61.0))
        stereo = _post(env["client"], wav(1.0, channels=2))
    assert too_long.status_code == 413 and stereo.status_code == 415
    assert svc_tests._calls(env) == [], "neither reached the model"


CHUNK = 64 * 1024


def test_a_take_streamed_with_no_length_is_refused_before_more_than_the_limit_is_read():
    """A client that does not play fair sends no Content-Length and keeps streaming: the registry stops reading at the
    limit (413), so it never holds more than MAX_BODY and a chunk of it in memory (session-lead's review of fb0fd5ed8)."""
    from fastapi import HTTPException
    pulled = {"bytes": 0}

    class Streaming:
        headers = {}

        async def stream(self):
            for _ in range(10 * speech.MAX_BODY // CHUNK):        # ten times the limit, if anyone read it all
                pulled["bytes"] += CHUNK
                yield b"\0" * CHUNK

    with pytest.raises(HTTPException) as e:
        asyncio.run(speech._read_capped(Streaming()))
    assert e.value.status_code == 413
    assert pulled["bytes"] <= speech.MAX_BODY + CHUNK, f"read {pulled['bytes']} bytes past a limit of {speech.MAX_BODY}"


def test_a_chunked_take_over_the_limit_never_reaches_the_sidecar(env):
    def chunks():
        for _ in range(speech.MAX_BODY // CHUNK + 4):
            yield b"\0" * CHUNK
    with Sidecar(env) as side:
        r = env["client"].post("/api/v1/speech/transcribe", content=chunks(), headers={"X-Speech-Language": "en"})
        _, health = asyncio.run_coroutine_threadsafe(svc_tests._request(env["sock"], "GET", "/health"), side.loop).result(10)
    assert r.status_code == 413
    assert health["counts"]["refused"] == 0 and svc_tests._calls(env) == [], "the take never reached the sidecar"


def test_a_model_that_is_not_the_pinned_one_is_502_never_busy(env):
    data = bytearray(env["model"].read_bytes())
    data[3] ^= 0x01
    env["model"].write_bytes(bytes(data))
    with Sidecar(env):
        r = _post(env["client"], wav(1.0))
    assert r.status_code == 502 and "not the pinned one" in r.json()["detail"]


def test_no_word_of_a_take_is_in_the_registrys_log(env, caplog):
    caplog.set_level(logging.DEBUG)
    with Sidecar(env):
        assert _post(env["client"], wav(1.0)).status_code == 200
    logged = "\n".join(r.getMessage() for r in caplog.records)
    for word in TEXT.split() + ["marmalade", "orbit"]:
        assert word not in logged


def test_the_route_is_mounted_and_refuses_an_anonymous_caller():
    src = pathlib.Path(speech.__file__).resolve().parents[1] / "main.py"
    assert "app.include_router(speech.router)" in src.read_text()
    app = FastAPI()
    app.include_router(speech.router)
    r = TestClient(app).post("/api/v1/speech/transcribe", content=wav(1.0))
    assert r.status_code == 401
