"""V0677 77-M5: the frame's own speech service (agentvault_speech_service/server.py), against a stand-in for whisper-cli.

The design's proof for M5: a take becomes text with the sidecar's network absent; the registry's log holds no word of the
transcript; a second take while one runs waits, a fourth is told "busy". Here, on the service itself:
  - it answers a Unix socket and nothing else (every listening socket is AF_UNIX);
  - a take becomes text: the model is called with the pinned file, the take's language and the thread cap, and the take on
    stdin (SPEECH_INPUT=file: on the memory-backed directory, removed at once);
  - one at a time: the second and third takes wait (their model runs never overlap), the fourth is "busy" (503) at once;
  - nothing of a take is logged: not the text the model wrote, not the audio;
  - the model is checked byte for byte against the pin: one changed byte and every take is refused, /health says 503;
  - only the console's shape passes: not a WAV, stereo, 44.1 kHz, empty, over the limit (refused before the body is read);
  - a language is the first subtag, anything else 'auto'; a run past its time is killed and said as such.
The real model and the real container run in the order's live proof (the M5b numbers on this host). RED before: no service.
"""
from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import json
import logging
import os
import pathlib
import socket
import stat
import struct
import sys
import time

import pytest

_HERE = pathlib.Path(__file__).resolve()
_CANDIDATES = [_HERE.parents[2] / "agentvault_speech_service", pathlib.Path("/w/speech_service")]
SVC_DIR = next((p for p in _CANDIDATES if (p / "server.py").is_file()), None)
assert SVC_DIR is not None, f"the speech service's source is missing: {_CANDIDATES}"


def _load():
    spec = importlib.util.spec_from_file_location("speech_server_under_test", SVC_DIR / "server.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


TEXT = "zebra quartz lantern violet sevenfold"

FAKE = r'''#!{python}
import hashlib, json, os, sys, time
args = sys.argv[1:]
f = args[args.index("-f") + 1]
data = sys.stdin.buffer.read() if f == "-" else open(f, "rb").read()
t0 = time.time()
hold = os.environ.get("FAKE_HOLD_FILE")
if hold:   # held until the test says so (an event, not a time); the cap only ends a test that never says it
    end = time.time() + float(os.environ.get("FAKE_HOLD_MAX", "30"))
    while not os.path.exists(hold) and time.time() < end:
        time.sleep(0.01)
time.sleep(float(os.environ.get("FAKE_SLEEP", "0")))
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(json.dumps({{"args": args, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                          "has_list": b"LIST" in data, "start": t0, "end": time.time(),
                          "file_existed": f != "-" and os.path.exists(f)}}) + "\n")
# as whisper-cli v1.8.7 does: reading stdin it prints the text only with -otxt (to stdout); reading a file it prints it, and
# -otxt would also write the transcript into a .txt beside the file (which the service must never ask for)
if f == "-" and "-otxt" not in args:
    sys.exit(0)
if f != "-" and "-otxt" in args:
    open(f + ".txt", "w").write("{text}")
sys.stdout.write(" {text}\n marmalade orbit \n")
sys.exit(int(os.environ.get("FAKE_RC", "0")))
'''


def wav(seconds=1.0, rate=16000, channels=1, bits=16):
    n = int(seconds * rate) * channels * bits // 8
    head = b"RIFF" + struct.pack("<I", 36 + n) + b"WAVE" + b"fmt " + struct.pack("<IHHIIHH", 16, 1, channels, rate,
                                                                                    rate * channels * bits // 8,
                                                                                    channels * bits // 8, bits)
    return head + b"data" + struct.pack("<I", n) + b"\x01\x00" * (n // 2)


def make_env(tmp_path, monkeypatch):
    """The service's module, a pinned stand-in model, a stand-in whisper-cli and the environment that names them."""
    srv = _load()
    model = tmp_path / "models" / "ggml-test.bin"
    model.parent.mkdir()
    model.write_bytes(b"a pinned test model" * 100)
    srv.PIN["models"]["test"] = {"file": model.name, "bytes": model.stat().st_size,
                                 "sha256": hashlib.sha256(model.read_bytes()).hexdigest(), "source": "test"}
    fake = tmp_path / "whisper-cli"
    fake.write_text(FAKE.format(python=sys.executable, text=TEXT))
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    flog = tmp_path / "fake.log"
    sock = tmp_path / "s" / "speech.sock"
    sock.parent.mkdir()
    shm = tmp_path / "shm"
    shm.mkdir()
    for k, v in {"SPEECH_SOCKET": str(sock), "SPEECH_MODEL_DIR": str(model.parent), "SPEECH_MODEL": "test",
                 "SPEECH_WHISPER_BIN": str(fake), "SPEECH_THREADS": "3", "SPEECH_QUEUE": "2", "SPEECH_MAX_SECONDS": "60",
                 "SPEECH_SHM_DIR": str(shm), "FAKE_LOG": str(flog), "FAKE_SLEEP": "0"}.items():
        monkeypatch.setenv(k, v)
    return {"srv": srv, "sock": str(sock), "model": model, "flog": flog, "shm": shm}


@pytest.fixture()
def env(tmp_path, monkeypatch):
    return make_env(tmp_path, monkeypatch)


async def _request(sock, method, path, body=b"", headers=None, length=None):
    r, w = await asyncio.open_unix_connection(sock)
    hdr = {"Host": "speech", **(headers or {})}
    if method == "POST":
        hdr["Content-Length"] = str(len(body) if length is None else length)
    w.write((f"{method} {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in hdr.items()) + "\r\n").encode() + body)
    await w.drain()
    raw = await r.read()
    w.close()
    head, _, payload = raw.partition(b"\r\n\r\n")
    return int(head.split(b" ")[1]), json.loads(payload or b"{}")


def _run(env, coro_fn):
    async def main():
        server = await env["srv"].serve(env["srv"].Config())
        try:
            return await coro_fn(server)
        finally:
            server.close()
            await server.wait_closed()
    return asyncio.run(main())


def _calls(env):
    return [json.loads(x) for x in env["flog"].read_text().splitlines()] if env["flog"].exists() else []


def test_it_listens_on_its_unix_socket_only_and_a_take_becomes_text(env):
    async def go(server):
        assert server.sockets and all(s.family == socket.AF_UNIX for s in server.sockets)
        assert stat.S_ISSOCK(os.stat(env["sock"]).st_mode)
        st, health = await _request(env["sock"], "GET", "/health")
        assert st == 200 and health["ok"] is True and health["model"] == "test"
        return await _request(env["sock"], "POST", "/transcribe", wav(2.0), {"X-Speech-Language": "de-DE"})
    st, body = _run(env, go)
    assert st == 200 and body == {"text": f"{TEXT} marmalade orbit"}
    [call] = _calls(env)
    a = call["args"]
    assert a[a.index("-m") + 1] == str(env["model"]) and a[a.index("-l") + 1] == "de" and a[a.index("-t") + 1] == "3"
    assert a[a.index("-f") + 1] == "-" and call["bytes"] == len(wav(2.0)), "the take goes to the model on stdin, whole"
    assert "-otxt" in a, "reading stdin, the text comes on stdout only with -otxt"


def test_with_file_input_the_take_lives_on_the_memory_directory_only_while_it_is_read(env, monkeypatch):
    monkeypatch.setenv("SPEECH_INPUT", "file")
    st, body = _run(env, lambda s: _request(env["sock"], "POST", "/transcribe", wav(1.0)))
    assert st == 200 and body["text"].startswith(TEXT)
    [call] = _calls(env)
    f = call["args"][call["args"].index("-f") + 1]
    assert f.startswith(str(env["shm"])) and call["file_existed"] is True
    assert "-otxt" not in call["args"], "never a transcript file beside the take"
    assert list(env["shm"].iterdir()) == [], "the take's file is removed once read, and no transcript file is left"


def test_one_take_at_a_time_two_wait_and_the_fourth_is_busy(env, monkeypatch):
    monkeypatch.setenv("FAKE_SLEEP", "0.6")

    async def go(server):
        async def take(delay):
            await asyncio.sleep(delay)
            t0 = time.monotonic()
            st, body = await _request(env["sock"], "POST", "/transcribe", wav(1.0))
            return st, body, time.monotonic() - t0
        return await asyncio.gather(take(0), take(0.1), take(0.2), take(0.3))
    results = _run(env, go)
    assert [r[0] for r in results] == [200, 200, 200, 503]
    assert results[3][1]["reason"] == "busy" and results[3][2] < 0.5, "the fourth is told busy at once"
    calls = sorted(_calls(env), key=lambda c: c["start"])
    assert len(calls) == 3
    assert all(b["start"] >= a["end"] for a, b in zip(calls, calls[1:])), "the model never runs two takes at once"


def test_nothing_of_a_take_is_logged(env, caplog):
    caplog.set_level(logging.DEBUG)
    st, _ = _run(env, lambda s: _request(env["sock"], "POST", "/transcribe", wav(1.5), {"X-Speech-Language": "en"}))
    assert st == 200
    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert "take done: 1.5 s of audio" in logged, "the log says that a take was read, and how long it was"
    for word in TEXT.split() + ["marmalade", "orbit"]:
        assert word not in logged, f"the transcript's word {word!r} is in the log"
    assert "\\x01" not in logged and "RIFF" not in logged


def test_a_model_that_is_not_the_pinned_one_refuses_every_take(env):
    data = bytearray(env["model"].read_bytes())
    data[7] ^= 0x01
    env["model"].write_bytes(bytes(data))

    async def go(server):
        return (await _request(env["sock"], "GET", "/health"),
                await _request(env["sock"], "POST", "/transcribe", wav(1.0)))
    (hs, health), (ts, take) = _run(env, go)
    assert hs == 503 and health["ok"] is False
    assert ts == 503 and take["reason"] == "model_unverified"
    assert _calls(env) == [], "the model is never run"


@pytest.mark.parametrize("body,status", [
    (b"OggS not a wav at all", 415),
    (wav(1.0, channels=2), 415),
    (wav(1.0, rate=44100), 415),
    (wav(1.0, bits=8), 415),
    (wav(0), 400),
    (wav(60.1), 413),
], ids=["not-wav", "stereo", "44k", "8-bit", "empty", "over-60s"])
def test_only_the_consoles_shape_passes(env, body, status):
    st, _ = _run(env, lambda s: _request(env["sock"], "POST", "/transcribe", body))
    assert st == status and _calls(env) == []


def _chunk(cid, payload):
    return cid + struct.pack("<I", len(payload)) + payload + (b"\0" if len(payload) & 1 else b"")


def _fmt(rate=16000, channels=1, bits=16, audio_format=1):
    return struct.pack("<HHIIHH", audio_format, channels, rate, rate * channels * bits // 8, channels * bits // 8, bits)


def _riff(*chunks):
    body = b"WAVE" + b"".join(chunks)
    return b"RIFF" + struct.pack("<I", len(body)) + body


def test_a_take_with_a_second_format_or_samples_before_its_format_is_refused(env):
    """session-code's probe of 2b4c31f0c: a first fmt of 8 kHz stereo float and a second of the console's shape passed."""
    pcm = b"\x01\x00" * 16000
    two_formats = _riff(_chunk(b"fmt ", _fmt(8000, 2, 32, 3)), _chunk(b"fmt ", _fmt()), _chunk(b"data", pcm))
    data_first = _riff(_chunk(b"data", pcm), _chunk(b"fmt ", _fmt()))
    async def go(server):
        return [await _request(env["sock"], "POST", "/transcribe", b) for b in (two_formats, data_first)]
    results = _run(env, go)
    assert [st for st, _ in results] == [415, 415] and _calls(env) == [], "neither reaches the model"


def test_the_model_reads_the_servers_own_wav_never_the_callers_bytes(env):
    pcm = bytes(range(256)) * 125                                    # 32,000 bytes: one second
    take = _riff(_chunk(b"fmt ", _fmt()), _chunk(b"LIST", b"INFOISFT\x06\x00\x00\x00caller"), _chunk(b"data", pcm)) \
        + b"trailing bytes the caller added"
    st, _ = _run(env, lambda s: _request(env["sock"], "POST", "/transcribe", take))
    assert st == 200
    [call] = _calls(env)
    clean = env["srv"].wav_header(len(pcm)) + pcm
    assert len(env["srv"].wav_header(0)) == 44
    assert call["sha256"] == hashlib.sha256(clean).hexdigest() and call["bytes"] == len(clean) and call["has_list"] is False


def test_a_take_declared_over_the_limit_is_refused_before_its_body_is_read(env):
    srv = env["srv"]
    too_big = srv.Config().max_body + 1
    st, body = _run(env, lambda s: _request(env["sock"], "POST", "/transcribe", b"", length=too_big))
    assert st == 413 and "at most 60 seconds" in body["error"]


def test_the_language_is_the_first_subtag_or_auto(env):
    lang = env["srv"].language
    assert [lang(x) for x in ("de-DE", "EN", "pt_BR", "zh-Hans-CN", "", None, "../etc", "english", "1d")] == \
        ["de", "en", "pt", "zh", "auto", "auto", "auto", "auto", "auto"]


def test_a_run_past_its_time_is_killed(env, monkeypatch):
    monkeypatch.setenv("FAKE_SLEEP", "30")
    monkeypatch.setenv("SPEECH_TIMEOUT", "5")
    t0 = time.monotonic()
    st, body = _run(env, lambda s: _request(env["sock"], "POST", "/transcribe", wav(1.0)))
    assert st == 504 and time.monotonic() - t0 < 15


def test_the_pin_names_a_commit_and_two_models_by_checksum():
    pin = json.loads((SVC_DIR / "pin.json").read_text())
    assert len(pin["whisper_cpp"]["commit"]) == 40 and pin["default_model"] in pin["models"]
    for m in pin["models"].values():
        assert len(m["sha256"]) == 64 and m["bytes"] > 1_000_000 and m["source"].startswith("https://huggingface.co/")
        assert "/resolve/main/" not in m["source"], "a model's source names a fixed revision"
    dockerfile = (SVC_DIR / "Dockerfile").read_text()
    assert pin["whisper_cpp"]["commit"] in dockerfile, "the image builds the pinned commit"
