"""V0678 78-M5F (Guild gwo_b9ced1bde751bc78032653a2): the speech route's three limits, from session-code's review of 77-M5.

Through the real route (FastAPI, and uvicorn where the wire matters) to the real sidecar server on a socket, read back by the
sidecar's own counts:
  1. one take at a time per caller: a caller holds at most one of the 1 + SPEECH_QUEUE places; a second is 429 with
     Retry-After at once, while another caller still queues;
  2. busy is decided before the body is read: with every place taken, a take that sends its headers and no body (session-code's
     probe: no answer for 20 s) is answered 503 with Retry-After at once, at the route and at the sidecar;
  3. a queued take has a bound of its own (SPEECH_QUEUE_WAIT_SECONDS): past it the take is answered busy and its place is free;
     a reservation the registry never used expires (SPEECH_RESERVE_SECONDS), and a body the registry could not read releases
     its place at once.
RED before: none of the three (the second same-caller take queued, the headers-only take waited, a wait had no bound).

V0680 80-SL: the file waits for the sidecar's state, never for a fixed time, wherever an assert depends on it. Every place
taken is read from the sidecar's health (running + waiting == 3, one read per check) within a deadline; a take that must come
after another starts once the sidecar has decided the one before it; past the deadline a test fails naming the last state
read. RED before (forgejo run 4220, image-build): 'assert (0 + 0) == 3' on a busy runner, where the takes had not arrived
when a fixed 1.0 s ended.
"""
from __future__ import annotations

import asyncio
import importlib.util
import pathlib
import socket
import threading
import time

import pytest
from fastapi import Request   # module level: the actor override's annotation is resolved here

from agentvault_registry.routers import speech  # noqa: E402

_HERE = pathlib.Path(__file__).resolve()


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, _HERE.with_name(filename))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


svc_tests = _load("speech_service_tests_m5f", "test_speech_service_v0677.py")
route_tests = _load("speech_route_tests_m5f", "test_speech_route_v0677.py")
Sidecar, wav = route_tests.Sidecar, svc_tests.wav


def _app():
    from fastapi import FastAPI
    from agentvault_registry.security import get_current_actor_for_read

    class Dev:
        def __init__(self, i):
            self.id = i

    def actor(request: Request):
        return {"kind": "developer", "developer": Dev(request.headers.get("x-test-caller", "one"))}
    app = FastAPI()
    app.include_router(speech.router)
    app.dependency_overrides[get_current_actor_for_read] = actor
    return app


@pytest.fixture()
def env(tmp_path, monkeypatch):
    e = svc_tests.make_env(tmp_path, monkeypatch)
    monkeypatch.setenv("SPEECH_SERVICE_SOCKET", e["sock"])
    monkeypatch.setenv("VOICE_INPUT_MODE", "device+frame")
    from fastapi.testclient import TestClient
    e["app"] = _app()
    e["client"] = TestClient(e["app"])
    return e


def _post(env, caller, seconds=1.0):
    return env["client"].post("/api/v1/speech/transcribe", content=wav(seconds),
                              headers={"Content-Type": "audio/wav", "X-Speech-Language": "en", "X-Test-Caller": caller})


DEADLINE = 15.0   # seconds a test waits for the sidecar's state before it fails, naming the last state read


def _health(env, side):
    return asyncio.run_coroutine_threadsafe(svc_tests._request(env["sock"], "GET", "/health"), side.loop).result(10)[1]


def _places(h):
    return h["running"] + h["waiting"]


def _state(h):
    c = h.get("counts", {})
    return (f"running {h['running']}, waiting {h['waiting']} (takes {c.get('takes')}, busy {c.get('busy')}, "
            f"one_per_caller {c.get('one_per_caller')}, waited_too_long {c.get('waited_too_long')})")


def _wait_for(read, done, what, deadline=DEADLINE):
    """Read the sidecar's health until done(it), one read per check; past the deadline fail, naming the last state read
    and the fullest one seen (by then the takes may have finished)."""
    end = time.monotonic() + deadline
    state = peak = read()
    while not done(state):
        if time.monotonic() > end:
            pytest.fail(f"{what}: not within {deadline:.0f} s; last read: {_state(state)}; most at once: {_state(peak)}")
        time.sleep(0.02)
        state = read()
        peak = state if _places(state) > _places(peak) else peak
    return state


def _at_once(env, callers, gap=0.15):
    """Takes started together (staggered by gap); their order is not asserted."""
    results = {}

    def take(i, c):
        time.sleep(i * gap)
        t0 = time.monotonic()
        r = _post(env, c)
        results[i] = (r, time.monotonic() - t0)
    ts = [threading.Thread(target=take, args=(i, c)) for i, c in enumerate(callers)]
    [t.start() for t in ts]
    [t.join(60) for t in ts]
    return [results[i] for i in range(len(callers))]


def _in_order(env, side, callers):
    """Takes in the given order: each starts once the sidecar has decided the one before it (it holds a place, or it has
    been answered), never after a fixed gap a slow runner can overtake."""
    results, ts = {}, []

    def take(i, c):
        t0 = time.monotonic()
        r = _post(env, c)
        results[i] = (r, time.monotonic() - t0)
    for i, c in enumerate(callers):
        before = _places(_health(env, side))
        t = threading.Thread(target=take, args=(i, c))
        t.start()
        ts.append(t)
        if i < len(callers) - 1:
            _wait_for(lambda: _health(env, side), lambda h: not t.is_alive() or _places(h) > before,
                      f"take {i + 1} ({c}) decided by the sidecar")
    [t.join(60) for t in ts]
    return [results[i] for i in range(len(callers))]


def test_one_caller_holds_one_place_and_another_still_queues(env, monkeypatch):
    monkeypatch.setenv("FAKE_SLEEP", "0.8")
    with Sidecar(env) as side:
        same = _in_order(env, side, ["ann", "ann", "bob"])
        health = _health(env, side)
    codes = [r.status_code for r, _ in same]
    assert codes == [200, 429, 200], codes
    second, took = same[1]
    assert second.json()["detail"] == "one take at a time, try again" and second.headers.get("retry-after") == "2"
    assert took < 0.6, "the second take of one caller is answered at once, not after the first"
    assert health["counts"]["one_per_caller"] == 1 and health["counts"]["takes"] == 2


def _uvicorn(app):
    import uvicorn
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, lifespan="off", log_level="warning"))
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    end = time.monotonic() + DEADLINE
    while not server.started:
        if time.monotonic() > end or not th.is_alive():
            pytest.fail(f"uvicorn did not start within {DEADLINE:.0f} s (its thread alive: {th.is_alive()})")
        time.sleep(0.02)
    return server, th, port


def _headers_only(port, caller):
    """Headers that promise a body, and no body: what a stalled client sends."""
    c = socket.create_connection(("127.0.0.1", port), timeout=10)
    c.sendall((f"POST /api/v1/speech/transcribe HTTP/1.1\r\nHost: x\r\nContent-Type: audio/wav\r\nContent-Length: 1000000\r\n"
               f"X-Test-Caller: {caller}\r\n\r\n").encode())
    t0 = time.monotonic()
    try:
        raw = c.recv(4096)
    except socket.timeout:
        raw = b""
    took = time.monotonic() - t0
    c.close()
    return raw, took


def test_a_take_that_cannot_be_served_is_answered_before_its_body_is_read(env, monkeypatch):
    monkeypatch.setenv("FAKE_SLEEP", "3")
    with Sidecar(env) as side:
        server, th, port = _uvicorn(env["app"])
        try:
            fill = threading.Thread(target=lambda: _at_once(env, ["a", "b", "c"], gap=0.1))
            fill.start()
            # one running, two waiting: every place taken (read once per check, until it is so)
            _wait_for(lambda: _health(env, side), lambda h: _places(h) == 3, "every place taken (one running, two waiting)")
            raw, took = _headers_only(port, "d")
            busy_counted = _health(env, side)["counts"]["busy"]
            fill.join(30)
        finally:
            server.should_exit = True
            th.join(10)
    assert raw.startswith(b"HTTP/1.1 503") and b"retry-after: 2" in raw.lower(), raw[:200]
    assert took < 1.5, f"answered after {took:.1f} s: it waited on the body"
    assert busy_counted >= 1


def test_the_sidecar_too_refuses_a_take_before_reading_its_body(env, monkeypatch):
    monkeypatch.setenv("FAKE_SLEEP", "3")

    async def go(server):
        async def slow(i):
            await asyncio.sleep(i * 0.1)
            return await svc_tests._request(env["sock"], "POST", "/transcribe", wav(1.0), {"X-Speech-Caller": f"c{i}"})
        fills = [asyncio.ensure_future(slow(i)) for i in range(3)]
        end = time.monotonic() + DEADLINE        # every place taken, read from the sidecar's health once per check
        peak = None
        while _places(h := (await svc_tests._request(env["sock"], "GET", "/health"))[1]) != 3:
            peak = h if peak is None or _places(h) > _places(peak) else peak
            if time.monotonic() > end:
                pytest.fail(f"every place taken (one running, two waiting): not within {DEADLINE:.0f} s; "
                            f"last read: {_state(h)}; most at once: {_state(peak)}")
            await asyncio.sleep(0.02)
        r, w = await asyncio.open_unix_connection(env["sock"])
        w.write(b"POST /transcribe HTTP/1.1\r\nContent-Length: 64000\r\nX-Speech-Caller: late\r\n\r\n")   # no body
        await w.drain()
        t0 = time.monotonic()
        head = await asyncio.wait_for(r.read(200), 5)
        took = time.monotonic() - t0
        w.close()
        await asyncio.gather(*fills)
        return head, took
    head, took = svc_tests._run(env, go)
    assert head.startswith(b"HTTP/1.1 503") and took < 1.0


def test_a_queued_take_has_its_own_time_bound(env, monkeypatch):
    monkeypatch.setenv("FAKE_SLEEP", "3")
    monkeypatch.setenv("SPEECH_QUEUE_WAIT_SECONDS", "1")
    with Sidecar(env) as side:
        res = _in_order(env, side, ["a", "b"])
        health = _health(env, side)
    (first, _), (second, took) = res
    assert first.status_code == 200
    assert second.status_code == 503 and second.json()["detail"] == "busy, try again" and 0.9 < took < 2.5, took
    assert health["counts"]["waited_too_long"] == 1 and health["running"] == 0 and health["waiting"] == 0


def test_an_unused_reservation_expires_and_a_failed_read_releases_at_once(env, monkeypatch):
    monkeypatch.setenv("SPEECH_RESERVE_SECONDS", "1")

    async def go(server):
        st, held = await svc_tests._request(env["sock"], "POST", "/reserve", b"", {"X-Speech-Caller": "x"}, length=0)
        h1 = (await svc_tests._request(env["sock"], "GET", "/health"))[1]
        await asyncio.sleep(1.3)   # the time itself is what is tested: a reservation expires at its next read past 1 s
        st2, _ = await svc_tests._request(env["sock"], "POST", "/reserve", b"", {"X-Speech-Caller": "x"}, length=0)
        h2 = (await svc_tests._request(env["sock"], "GET", "/health"))[1]
        return st, held, h1, st2, h2
    st, held, h1, st2, h2 = svc_tests._run(env, go)
    assert st == 200 and held["ticket"] and h1["waiting"] == 1
    assert st2 == 200, "the expired reservation no longer counts as this caller's place"
    assert h2["counts"]["expired"] == 1

    def too_big():
        for _ in range(speech.MAX_BODY // 65536 + 4):
            yield b"\0" * 65536
    with Sidecar(env) as side:
        r = env["client"].post("/api/v1/speech/transcribe", content=too_big(), headers={"X-Test-Caller": "y"})
        health = _health(env, side)
    assert r.status_code == 413 and health["waiting"] == 0, "the place was released when the take could not be read"
