"""89-VL: the lane that loses an answer (federation_suite/treaty/lane.py), against a stand-in for a TEG on a real unix socket.

The stand-in counts what it was asked to do: a dropped answer must still have acted, and the socket must be the TEG's own
again when the lane is gone.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import signal
import socket
import sys
import tempfile
from pathlib import Path

import pytest

from agentvault_registry.api_tests.federation_suite.treaty import lane as L


@pytest.fixture
def folder():
    d = tempfile.mkdtemp(prefix="vl")          # short: a unix socket's path has about 100 bytes
    yield d
    shutil.rmtree(d, ignore_errors=True)


class Teg:
    """Answers every request with what it got; `acted` is what it did."""

    def __init__(self, sock: str):
        self.sock, self.acted, self.server, self.chunked, self.unframed = sock, [], None, False, False

    async def start(self):
        self.server = await asyncio.start_unix_server(self._serve, path=self.sock)
        return self

    async def _serve(self, reader, writer):
        try:
            while True:
                head = await L._head(reader)
                if head is None:
                    return
                method, path = head[0].split(" ")[:2]
                body = await L._body(reader, head[1], at_close=False)
                self.acted.append((method, path, body))
                said = json.dumps({"n": len(self.acted), "path": path, "got": body.decode()}).encode()
                if self.chunked:
                    writer.write(b"HTTP/1.1 201 Created\r\nTransfer-Encoding: chunked\r\n\r\n"
                                 + f"{len(said):x}\r\n".encode() + said + b"\r\n0\r\n\r\n")
                elif self.unframed:
                    writer.write(b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n" + said)
                    await writer.drain()
                    return
                else:
                    writer.write(f"HTTP/1.1 200 OK\r\nContent-Length: {len(said)}\r\n\r\n".encode() + said)
                await writer.drain()
        except (ConnectionError, asyncio.IncompleteReadError):
            return
        finally:
            writer.close()


def _request(method: str, path: str, body: str = "", extra: str = "") -> bytes:
    return (f"{method} {path} HTTP/1.1\r\nHost: teg\r\n{extra}Content-Length: {len(body)}\r\n\r\n{body}").encode()


async def _ask(sock: str, method: str, path: str, body: str = "", extra: str = "", wait: float = 3.0):
    """(status, body), or (None, why) when no answer came: "closed" or "waited"."""
    reader, writer = await asyncio.open_unix_connection(sock)
    try:
        writer.write(_request(method, path, body, extra))
        await writer.drain()
        head = await asyncio.wait_for(L._head(reader), wait)
        if head is None:
            return None, "closed"
        return int(head[0].split(" ")[1]), await asyncio.wait_for(L._body(reader, head[1], at_close=True), wait)
    except asyncio.TimeoutError:
        return None, "waited"
    finally:
        writer.close()


async def _lane_on(sock: str, max_life: float = 30.0):
    ready: asyncio.Future = asyncio.get_running_loop().create_future()
    task = asyncio.ensure_future(L.serve(sock, "127.0.0.1:0", max_life, ready))
    lane, port = await asyncio.wait_for(ready, 5)
    return lane, port, task


async def _control(port: int, method: str, path: str, body: dict | None = None):
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(_request(method, path, json.dumps(body) if body is not None else ""))
    await writer.drain()
    head = await L._head(reader)
    doc = json.loads(await L._body(reader, head[1], at_close=True))
    writer.close()
    return int(head[0].split(" ")[1]), doc


async def _stop(port: int, task):
    await _control(port, "POST", "/stop")
    return await asyncio.wait_for(task, 5)


async def test_it_passes_requests_and_answers_on(folder):
    sock = f"{folder}/teg.sock"
    teg = await Teg(sock).start()
    lane, port, task = await _lane_on(sock)
    assert await _ask(sock, "POST", "/api/v1/cross-teg/accept", '{"a":1}') == (200, b'{"n": 1, "path": "/api/v1/cross-teg/accept", "got": "{\\"a\\":1}"}')
    teg.chunked = True
    status, body = await _ask(sock, "GET", "/chunked")
    assert status == 201 and b'"path": "/chunked"' in body and body.rstrip().endswith(b"0")
    teg.chunked, teg.unframed = False, True
    status, body = await _ask(sock, "GET", "/to-the-close")
    assert status == 200 and b'"n": 3' in body
    assert [a[1] for a in teg.acted] == ["/api/v1/cross-teg/accept", "/chunked", "/to-the-close"]
    await _stop(port, task)


async def test_two_requests_on_one_connection_are_both_passed_on(folder):
    sock = f"{folder}/teg.sock"
    teg = await Teg(sock).start()
    lane, port, task = await _lane_on(sock)
    reader, writer = await asyncio.open_unix_connection(sock)
    for n in (1, 2):
        writer.write(_request("POST", f"/n{n}", "x"))
        head = await asyncio.wait_for(L._head(reader), 3)
        assert head is not None and f'"n": {n}'.encode() in await L._body(reader, head[1], at_close=False)
    writer.close()
    assert len(teg.acted) == 2
    await _stop(port, task)


@pytest.mark.parametrize("mode,why", [("cut", "closed"), ("hang", "waited")])
async def test_an_armed_drop_loses_the_answer_of_an_act_that_happened_and_only_once(folder, mode, why):
    sock = f"{folder}/teg.sock"
    teg = await Teg(sock).start()
    lane, port, task = await _lane_on(sock)
    assert (await _control(port, "POST", "/arm", {"method": "POST", "path": "/cross-teg/commit/", "mode": mode}))[0] == 200
    assert await _ask(sock, "POST", "/api/v1/cross-teg/commit/t1", "k", wait=1.0) == (None, why)
    assert [a[:2] for a in teg.acted] == [("POST", "/api/v1/cross-teg/commit/t1")], "the TEG acted; only the answer was lost"
    status, _ = await _ask(sock, "POST", "/api/v1/cross-teg/commit/t1", "k")
    assert status == 200 and len(teg.acted) == 2, "the next press passes: on for one call"
    _, doc = await _control(port, "GET", "/status")
    assert [(s["path"], s["status"], s["dropped"]) for s in doc["seen"]] == [
        ("/api/v1/cross-teg/commit/t1", 200, mode), ("/api/v1/cross-teg/commit/t1", 200, "")]
    assert doc["armed"]["times_left"] == 0
    await _stop(port, task)


async def test_only_the_method_path_and_header_it_was_armed_for_are_taken(folder):
    sock = f"{folder}/teg.sock"
    await Teg(sock).start()
    lane, port, task = await _lane_on(sock)
    await _control(port, "POST", "/arm", {"method": "POST", "path": "/admin/fx/move$", "mode": "cut",
                                          "header": "X-SSL-Client-Verify: SUCCESS"})
    outside = "X-SSL-Client-Verify: SUCCESS\r\n"
    for method, path, extra in (("GET", "/api/v1/admin/fx/move", outside), ("POST", "/api/v1/admin/fx/reserve", outside),
                                ("POST", "/api/v1/admin/fx/move", ""), ("POST", "/api/v1/admin/fx/move", "X-SSL-Client-Verify: NONE\r\n")):
        assert (await _ask(sock, method, path, extra=extra))[0] == 200, (method, path, extra)
    assert await _ask(sock, "POST", "/api/v1/admin/fx/move?x=1", extra=outside) == (None, "closed")
    await _stop(port, task)


async def test_off_disarms_and_a_bad_ask_is_refused(folder):
    sock = f"{folder}/teg.sock"
    await Teg(sock).start()
    lane, port, task = await _lane_on(sock)
    for bad in ({"method": "POST"}, {"method": "POST", "path": "("}, {"method": "POST", "path": "/x", "mode": "lose"},
                {"method": "POST", "path": "/x", "times": 0}, {"method": "POST", "path": "/x", "times": 21}):
        assert (await _control(port, "POST", "/arm", bad))[0] == 422, bad
    assert (await _control(port, "GET", "/status"))[1]["armed"] is None
    await _control(port, "POST", "/arm", {"method": "POST", "path": "/x", "mode": "cut"})
    await _control(port, "POST", "/off")
    assert (await _ask(sock, "POST", "/x"))[0] == 200
    assert (await _control(port, "GET", "/nothing"))[0] == 404
    await _stop(port, task)


async def test_nothing_of_a_request_but_method_path_status_and_dropped_is_kept_or_said(folder, capsys):
    sock = f"{folder}/teg.sock"
    await Teg(sock).start()
    lane, port, task = await _lane_on(sock)
    await _ask(sock, "POST", "/p?key=in-the-query", "in-the-body", extra="Authorization: in-the-header\r\n")
    _, doc = await _control(port, "GET", "/status")
    await _stop(port, task)
    said = json.dumps(doc) + capsys.readouterr().out
    assert "/p" in said
    for secret in ("in-the-query", "in-the-body", "in-the-header"):
        assert secret not in said


async def test_the_lanes_socket_belongs_to_the_tegs_user_so_the_teg_can_remove_it(folder):
    sock = f"{folder}/teg.sock"
    await Teg(sock).start()
    if os.geteuid() == 0:                       # a TEG runs as its own user; without root there is only one to be
        os.chown(sock, 1234, 1234)
    owner = (os.stat(sock).st_uid, os.stat(sock).st_gid)
    lane, port, task = await _lane_on(sock)
    assert (os.stat(sock).st_uid, os.stat(sock).st_gid) == owner and os.stat(sock).st_mode & 0o666 == 0o666
    await _stop(port, task)


async def test_the_socket_is_the_tegs_again_after_a_stop(folder):
    sock = f"{folder}/teg.sock"
    teg = await Teg(sock).start()
    before = os.stat(sock).st_ino
    lane, port, task = await _lane_on(sock)
    assert os.stat(sock).st_ino != before and os.path.exists(sock + L.ASIDE)
    assert await _stop(port, task) == "put back"
    assert os.stat(sock).st_ino == before and not os.path.exists(sock + L.ASIDE)
    assert (await _ask(sock, "POST", "/after"))[0] == 200 and teg.acted[-1][1] == "/after"


async def test_it_puts_the_socket_back_by_itself_when_its_time_is_up(folder):
    sock = f"{folder}/teg.sock"
    await Teg(sock).start()
    before = os.stat(sock).st_ino
    lane, port, task = await _lane_on(sock, max_life=0.3)
    assert await asyncio.wait_for(task, 5) == "put back"
    assert os.stat(sock).st_ino == before


async def test_a_process_told_to_end_puts_the_socket_back(folder):
    sock = f"{folder}/teg.sock"
    await Teg(sock).start()
    before = os.stat(sock).st_ino
    proc = await asyncio.create_subprocess_exec(sys.executable, "-u", L.__file__, "serve", "--socket", sock,
                                                "--control", "127.0.0.1:0", stdout=asyncio.subprocess.PIPE)
    try:
        assert b"lane: on" in await asyncio.wait_for(proc.stdout.readline(), 20)
        assert os.stat(sock).st_ino != before
        proc.send_signal(signal.SIGTERM)
        assert await asyncio.wait_for(proc.wait(), 20) == 0
    finally:
        if proc.returncode is None:
            proc.kill()
    assert os.stat(sock).st_ino == before and not os.path.exists(sock + L.ASIDE)


async def test_restore_puts_it_back_after_a_lane_that_died(folder):
    sock = f"{folder}/teg.sock"
    teg = await Teg(sock).start()
    before = os.stat(sock).st_ino
    os.rename(sock, sock + L.ASIDE)
    dead = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)     # what a killed lane leaves: a name nobody listens on
    dead.bind(sock)
    dead.close()
    assert L.restore(sock) == "put back"
    assert os.stat(sock).st_ino == before and (await _ask(sock, "GET", "/x"))[0] == 200 and teg.acted
    assert L.restore(sock) == "nothing to put back"


async def test_restore_beside_a_live_lane_leaves_the_teg_reachable(folder):
    sock = f"{folder}/teg.sock"
    await Teg(sock).start()
    before = os.stat(sock).st_ino
    lane, port, task = await _lane_on(sock)
    assert L.restore(sock) == "put back"
    assert os.stat(sock).st_ino == before and (await _ask(sock, "GET", "/x"))[0] == 200
    assert await _stop(port, task) == "nothing to put back"
    assert os.stat(sock).st_ino == before


async def test_a_teg_that_restarted_keeps_its_new_socket(folder):
    sock = f"{folder}/teg.sock"
    old = await Teg(sock).start()
    lane, port, task = await _lane_on(sock)
    old.server.close()                  # the TEG stops ...
    os.unlink(sock)                     # ... and on start removes what stands under its name and binds anew
    new = await Teg(sock).start()
    mine = os.stat(sock).st_ino
    assert await _stop(port, task) == "the TEG made a new socket; the old one is removed"
    assert os.stat(sock).st_ino == mine and not os.path.exists(sock + L.ASIDE)
    assert (await _ask(sock, "GET", "/x"))[0] == 200 and new.acted


async def test_it_steps_only_in_front_of_a_teg_that_is_there_and_never_twice(folder):
    sock = f"{folder}/teg.sock"
    with pytest.raises(RuntimeError, match="nothing answers"):
        await L.Lane(sock).open()
    dead = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    dead.bind(sock)
    dead.close()
    with pytest.raises(RuntimeError, match="nothing answers"):
        await L.Lane(sock).open()
    os.unlink(sock)
    await Teg(sock).start()
    lane, port, task = await _lane_on(sock)
    with pytest.raises(RuntimeError, match="earlier lane"):
        await L.Lane(sock).open()
    assert (await _ask(sock, "GET", "/x"))[0] == 200
    await _stop(port, task)


def test_the_lane_needs_nothing_but_python():
    """It is copied into a container that has no registry: a stdlib import only."""
    imports = {line.split()[1].split(".")[0] for line in Path(L.__file__).read_text(encoding="utf-8").splitlines()
               if line.startswith(("import ", "from "))}
    assert imports <= set(sys.stdlib_module_names) | {"__future__"}, imports - set(sys.stdlib_module_names)


@pytest.mark.parametrize("mode,why", [("cut", "closed"), ("hang", "waited")])
async def test_a_request_lost_before_the_teg_does_nothing_there(folder, mode, why):
    sock = f"{folder}/teg.sock"
    teg = await Teg(sock).start()
    lane, port, task = await _lane_on(sock)
    assert (await _control(port, "POST", "/arm", {"method": "POST", "path": "/admin/fx/move$", "mode": mode,
                                                  "before": True}))[0] == 200
    assert await _ask(sock, "POST", "/api/v1/admin/fx/move", "k", wait=1.0) == (None, why)
    assert teg.acted == [], "the TEG never got it"
    status, _ = await _ask(sock, "POST", "/api/v1/admin/fx/move", "k")
    assert status == 200 and len(teg.acted) == 1, "the next press passes: on for one call"
    _, doc = await _control(port, "GET", "/status")
    assert [(s["status"], s["dropped"]) for s in doc["seen"]] == [(0, f"{mode} before"), (200, "")]
    await _stop(port, task)
