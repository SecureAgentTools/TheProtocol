"""90-VL: the lane at a registry's front door (federation_suite/treaty/lane.py, `front`), against a stand-in for a registry on
TCP and a stand-in for iptables that keeps its rules in a list.

What the NAT rule does (connections that arrive at the registry's port from outside reach the lane) is the kernel's; here the
caller connects to the lane's own port, which is where the rule delivers them. What is the lane's: it sets exactly one rule,
only outside the host's own network namespace, passes on what it does not take while it streams, loses the answer it was armed
for after the registry acted, and takes its rule away again however it ends.
"""
from __future__ import annotations

import asyncio
import json
import os
import shlex
import shutil
import socket
import stat
import tempfile

import pytest

from agentvault_registry.api_tests.federation_suite.treaty import lane as L


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class Tables:
    """iptables -t nat -S/-A/-D PREROUTING, kept in a list. `fail_add` makes -A fail."""

    def __init__(self, rules=None, fail_add=False):
        self.rules, self.fail_add, self.calls = [list(r) for r in rules or []], fail_add, []

    def __call__(self, args):
        self.calls.append(list(args))
        assert args[:2] == ["-t", "nat"], args
        op, rest = args[2], list(args[3:])
        if op == "-S":
            return "-P PREROUTING ACCEPT\n" + "".join("-A " + " ".join(shlex.quote(w) for w in r) + "\n" for r in self.rules)
        if op == "-A":
            if self.fail_add:
                raise RuntimeError("iptables -t nat -A failed: no such module")
            self.rules.append(rest)
            return ""
        if op == "-D":
            self.rules.remove(rest)
            return ""
        raise AssertionError(op)


OTHER = ["PREROUTING", "-d", "127.0.0.11/32", "-j", "DOCKER_OUTPUT"]     # Docker's own rule for its DNS: never touched


class Registry:
    """Answers every request with what it got (`acted`); `/stream` sends a first piece and holds the rest until `go` is set;
    `/ws` answers 101 and then echoes bytes."""

    def __init__(self):
        self.acted, self.server, self.port, self.go = [], None, 0, asyncio.Event()

    async def start(self):
        self.server = await asyncio.start_server(self._serve, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def _serve(self, reader, writer):
        try:
            while True:
                head = await L._head(reader)
                if head is None:
                    return
                method, path = head[0].split(" ")[:2]
                body = await L._body(reader, head[1], at_close=False)
                self.acted.append((method, path))
                if path == "/stream":
                    writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nTransfer-Encoding: chunked\r\n\r\n"
                                 b"6\r\nfirst\n\r\n")
                    await writer.drain()
                    await self.go.wait()
                    writer.write(b"5\r\nlast\n\r\n0\r\n\r\n")
                    await writer.drain()
                    continue
                if path == "/ws":
                    writer.write(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n")
                    await writer.drain()
                    while True:
                        got = await reader.read(100)
                        if not got:
                            return
                        writer.write(b"echo:" + got)
                        await writer.drain()
                said = json.dumps({"n": len(self.acted), "path": path, "got": body.decode()}).encode()
                writer.write(f"HTTP/1.1 200 OK\r\nContent-Length: {len(said)}\r\n\r\n".encode() + said)
                await writer.drain()
        except (ConnectionError, asyncio.IncompleteReadError):
            return
        finally:
            writer.close()


@pytest.fixture
def folder():
    d = tempfile.mkdtemp(prefix="fl")
    yield d
    shutil.rmtree(d, ignore_errors=True)


def _request(method, path, body="", extra=""):
    return f"{method} {path} HTTP/1.1\r\nHost: registry\r\n{extra}Content-Length: {len(body)}\r\n\r\n{body}".encode()


async def _ask(port, method, path, body="", extra="", wait=3.0):
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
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


async def _control(path, method, what, body=None):
    reader, writer = await asyncio.open_unix_connection(path)
    writer.write(_request(method, what, json.dumps(body) if body is not None else ""))
    await writer.drain()
    head = await L._head(reader)
    doc = json.loads(await L._body(reader, head[1], at_close=True))
    writer.close()
    return int(head[0].split(" ")[1]), doc


async def _front_on(folder, registry, tables, max_life=30.0, in_host=lambda: False):
    lane = L.FrontLane(registry.port, _free_port(), run=tables, in_host=in_host, bind="127.0.0.1")
    control = f"{folder}/c.sock"
    ready = asyncio.get_running_loop().create_future()
    task = asyncio.ensure_future(L.serve("", f"unix:{control}", max_life, ready, lane=lane))
    await asyncio.wait_for(asyncio.shield(ready), 5)
    return lane, control, task


async def _stop(control, task):
    await _control(control, "POST", "/stop")
    return await asyncio.wait_for(task, 5)


async def test_it_sets_one_rule_passes_everything_on_and_takes_its_rule_away(folder):
    registry, tables = await Registry().start(), Tables([OTHER])
    lane, control, task = await _front_on(folder, registry, tables)
    assert tables.rules == [OTHER, lane.rule()], "one rule beside the others, which stay"
    assert lane.rule()[lane.rule().index("--dport") + 1] == str(registry.port)
    assert lane.rule()[-2:] == ["--to-ports", str(lane.listen)] and lane.rule()[0] == "PREROUTING"
    status, body = await _ask(lane.listen, "POST", "/api/v1/federation/disputes/slash-request", "x")
    assert status == 200 and json.loads(body)["path"] == "/api/v1/federation/disputes/slash-request"
    said = await _stop(control, task)
    assert said.startswith("put back") and tables.rules == [OTHER]
    assert not os.path.exists(control), "its control socket goes with it"


async def test_an_armed_drop_loses_the_answer_after_the_registry_acted_and_only_once(folder):
    registry, tables = await Registry().start(), Tables()
    lane, control, task = await _front_on(folder, registry, tables)
    st, _ = await _control(control, "POST", "/arm", {"method": "POST", "path": "/federation/disputes/slash-request$", "mode": "cut",
                                                     "header": "X-SSL-Client-Verify: SUCCESS"})
    assert st == 200
    assert (await _ask(lane.listen, "POST", "/api/v1/federation/disputes/slash-request", "a"))[0] == 200, "no header: passed on"
    assert await _ask(lane.listen, "POST", "/api/v1/federation/disputes/slash-request", "b",
                      "X-SSL-Client-Verify: SUCCESS\r\n") == (None, "closed")
    assert [p for _, p in registry.acted].count("/api/v1/federation/disputes/slash-request") == 2, "the registry acted on both"
    assert (await _ask(lane.listen, "POST", "/api/v1/federation/disputes/slash-request", "c",
                       "X-SSL-Client-Verify: SUCCESS\r\n"))[0] == 200, "on for one call"
    _, doc = await _control(control, "GET", "/status")
    assert [(s["status"], s["dropped"]) for s in doc["seen"]] == [(200, ""), (200, "cut"), (200, "")]
    await _stop(control, task)


async def test_an_event_stream_reaches_the_caller_while_it_streams(folder):
    registry, tables = await Registry().start(), Tables()
    lane, control, task = await _front_on(folder, registry, tables)
    reader, writer = await asyncio.open_connection("127.0.0.1", lane.listen)
    writer.write(_request("GET", "/stream"))
    await writer.drain()
    head = await asyncio.wait_for(L._head(reader), 3)
    assert head[0].split(" ")[1] == "200"
    first = await asyncio.wait_for(reader.readuntil(b"first\n\r\n"), 3)
    assert first.endswith(b"first\n\r\n"), "the first piece arrives before the stream ends"
    registry.go.set()
    rest = await asyncio.wait_for(reader.readuntil(b"0\r\n\r\n"), 3)
    assert b"last\n" in rest
    writer.close()
    await _stop(control, task)


async def test_a_websocket_is_passed_both_ways_after_its_101(folder):
    registry, tables = await Registry().start(), Tables()
    lane, control, task = await _front_on(folder, registry, tables)
    reader, writer = await asyncio.open_connection("127.0.0.1", lane.listen)
    writer.write(_request("GET", "/ws", extra="Upgrade: websocket\r\nConnection: Upgrade\r\n"))
    await writer.drain()
    head = await asyncio.wait_for(L._head(reader), 3)
    assert head[0].split(" ")[1] == "101"
    writer.write(b"hello")
    await writer.drain()
    assert await asyncio.wait_for(reader.readexactly(len(b"echo:hello")), 3) == b"echo:hello"
    writer.close()
    await _stop(control, task)


async def test_it_refuses_the_hosts_own_network_namespace_and_sets_nothing(folder):
    registry, tables = await Registry().start(), Tables()
    lane = L.FrontLane(registry.port, _free_port(), run=tables, in_host=lambda: True, bind="127.0.0.1")
    with pytest.raises(RuntimeError, match="host's own network namespace"):
        await lane.open()
    assert tables.calls == [] and lane.server is None
    with pytest.raises(RuntimeError, match="host's own network namespace"):
        L.restore_front(tables, in_host=lambda: True)
    assert tables.calls == []


async def test_it_steps_in_only_once_and_only_in_front_of_a_registry_that_is_there(folder):
    registry = await Registry().start()
    left = Tables([OTHER, ["PREROUTING", "-p", "tcp", "--dport", "8000", "-m", "comment", "--comment", "tester-lane-77", "-j",
                           "REDIRECT", "--to-ports", "18787"]])
    with pytest.raises(RuntimeError, match="restore-front"):
        await L.FrontLane(registry.port, _free_port(), run=left, in_host=lambda: False, bind="127.0.0.1").open()
    assert [c[2] for c in left.calls] == ["-S"], "nothing set beside a rule an earlier lane left"
    empty = Tables()
    with pytest.raises(RuntimeError, match="nothing answers"):
        await L.FrontLane(_free_port(), _free_port(), run=empty, in_host=lambda: False, bind="127.0.0.1").open()
    assert empty.rules == []


async def test_a_rule_that_cannot_be_set_leaves_nothing_listening(folder):
    registry, tables = await Registry().start(), Tables(fail_add=True)
    lane = L.FrontLane(registry.port, _free_port(), run=tables, in_host=lambda: False, bind="127.0.0.1")
    with pytest.raises(RuntimeError, match="no such module"):
        await lane.open()
    await asyncio.sleep(0.05)
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", lane.listen), timeout=1).close()


async def test_its_rule_goes_by_itself_when_its_time_is_up(folder):
    registry, tables = await Registry().start(), Tables([OTHER])
    lane, control, task = await _front_on(folder, registry, tables, max_life=0.3)
    said = await asyncio.wait_for(task, 5)
    assert said.startswith("put back") and tables.rules == [OTHER]


async def test_restore_front_removes_every_lane_rule_and_nothing_else():
    lanes = [["PREROUTING", "-p", "tcp", "--dport", "8000", "-m", "comment", "--comment", f"tester-lane-{n}", "-j", "REDIRECT",
              "--to-ports", "18787"] for n in (1, 2)]
    tables = Tables([OTHER] + lanes)
    assert L.restore_front(tables, in_host=lambda: False).startswith("put back (2")
    assert tables.rules == [OTHER]
    assert L.restore_front(tables, in_host=lambda: False) == "nothing to put back"


async def test_its_control_socket_is_for_root_alone(folder):
    registry, tables = await Registry().start(), Tables()
    lane, control, task = await _front_on(folder, registry, tables)
    assert stat.S_IMODE(os.stat(control).st_mode) == 0o600
    await _stop(control, task)


def test_the_front_command_takes_its_port_and_needs_no_socket():
    with pytest.raises(SystemExit):
        L.main(["serve"])           # the TEG's lane still needs its socket


# -- the controller on the host (lost_run.HostFrontLane) ---------------------------------------------------------------
from agentvault_registry.api_tests.federation_suite.treaty import lost_run as R  # noqa: E402


class Proc:
    """A lane process: it says what `says` holds when started, and ends when told."""

    def __init__(self, out, says, on_stop=""):
        out.write(says)
        out.flush()
        self.path, self.on_stop, self.ended, self.signals = out.name, on_stop, False, []

    def poll(self):
        return 0 if self.ended else None

    def wait(self, timeout=None):
        if not self.ended:
            raise R.subprocess.TimeoutExpired("lane", timeout)
        return 0

    def stop(self):
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(self.on_stop)
        self.ended = True

    def terminate(self):
        self.signals.append("terminate")
        self.stop()

    def kill(self):
        self.signals.append("kill")
        self.ended = True


def _host(monkeypatch, says="lane: on, in front of port 8000\n", on_stop="lane: off, put back (1 rule removed)\n", answers=True,
          pid="4242"):
    made, restored = [], []

    def spawn(cmd, stdout, **kw):
        made.append((cmd, kw))
        proc = Proc(stdout, says, on_stop)
        made.append(proc)
        return proc

    def ns(p, *args):
        restored.append((p, args))
        return "nothing to put back"
    lane = R.HostFrontLane("cloud-op-sbxalphaop-registry", run=lambda *a, **k: pid, spawn=spawn, ns=ns, sleep=lambda s: None)

    def ask(method, path, body=None):
        if not answers:
            raise ConnectionRefusedError("no control")
        if path == "/stop":
            made[1].stop()
        return {}
    monkeypatch.setattr(lane, "_ask", ask)
    return lane, made, restored


@pytest.mark.parametrize("name", ["eu-registry", "asia-registry", "nila-registry", "cloud-op-amsterdam-registry", "sbx-alpha-nginx-teg"])
def test_the_front_lane_stands_only_in_a_sandbox_registry(name):
    with pytest.raises(SystemExit, match="refused"):
        R.HostFrontLane(name)


def test_it_starts_the_lane_in_the_registrys_namespace_with_a_control_for_root_alone(monkeypatch):
    lane, made, restored = _host(monkeypatch)
    lane.up()
    cmd, kw = made[0]
    import sys
    assert cmd[:5] == ["nsenter", "-t", "4242", "-n", sys.executable]
    assert cmd[5:7] == ["-I", "-u"] and cmd[7].endswith("treaty/lane.py") and cmd[8] == "front"
    assert cmd[cmd.index("--port") + 1] == "8000" and cmd[cmd.index("--control") + 1] == f"unix:{lane.folder}/c.sock"
    assert stat.S_IMODE(os.stat(lane.folder).st_mode) == 0o700 and kw.get("start_new_session") is True
    folder = lane.folder
    assert lane.down() == "lane: off, put back (1 rule removed)" and restored == [], "it took its own rule away"
    assert not os.path.exists(folder)


def test_a_lane_that_ended_without_taking_its_rule_away_is_restored_from_outside(monkeypatch):
    lane, made, restored = _host(monkeypatch, on_stop="", answers=False)
    lane.up()
    said = lane.down()
    assert made[1].signals == ["terminate"], "no control: a signal ends it"
    assert restored and restored[0][1][-1] == "restore-front" and said.endswith("nothing to put back")


def test_a_lane_that_never_comes_up_is_taken_down_and_said(monkeypatch):
    lane, made, restored = _host(monkeypatch, says="refused: this process stands in the host's own network namespace\n")
    made_proc_ends = []
    real_spawn = lane.spawn

    def spawn(cmd, stdout, **kw):
        proc = real_spawn(cmd, stdout, **kw)
        proc.ended = True
        made_proc_ends.append(proc)
        return proc
    lane.spawn = spawn
    with pytest.raises(RuntimeError, match="did not come up.*host's own network namespace"):
        lane.up()
    assert restored and restored[0][1][-1] == "restore-front"


def test_restore_of_a_registry_that_is_not_running_touches_nothing(monkeypatch):
    lane, made, restored = _host(monkeypatch, pid="0")
    assert "not running" in lane.restore() and restored == []


# -- the watchdog (lane.start_watchdog): the rule goes however the lane ends -------------------------------------------
import signal  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402

CHILD = """
import os, sys, signal
from agentvault_registry.api_tests.federation_suite.treaty import lane as L
out = sys.argv[1]
def gone():
    with open(out, "w") as f:
        f.write(f"gone after {os.getppid()}")
    return "put back (1 rule removed)"
assert hasattr(L, "start_watchdog"), f"the child loaded another lane: {L.__file__}"
pid = L.start_watchdog(gone)
print(pid, flush=True)
how = sys.argv[2]
if how == "kill":
    os.kill(os.getpid(), signal.SIGKILL)
elif how == "wait":
    sys.stdin.read()
"""


# the folder that holds the lane this file imported (src/agentvault_registry/api_tests/federation_suite/treaty/lane.py), first:
# the child must load that lane, not whatever copy an earlier test in the same worker left ahead on sys.path (90-MV: the image's
# own older /app/src once came first in a whole run, and the child found a lane without start_watchdog)
_LANE_SRC = str(Path(L.__file__).resolve().parents[4])


def _child(folder, how):
    out = f"{folder}/gone"
    path = [_LANE_SRC] + [p for p in sys.path if p != _LANE_SRC]
    proc = subprocess.Popen([sys.executable, "-c", CHILD, out, how], stdout=subprocess.PIPE, stdin=subprocess.PIPE, text=True,
                            env={**os.environ, "PYTHONPATH": os.pathsep.join(path)})
    watchdog = int(proc.stdout.readline() or 0)
    if watchdog <= 1:        # never signal 0 or 1: that would reach this whole process group or the container's init
        proc.kill()
        pytest.fail(f"no watchdog process was started (pid {watchdog})")
    return proc, watchdog, out


def _appears(path, seconds=5.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if os.path.exists(path):
            return True
        time.sleep(0.05)
    return False


def test_a_lane_killed_hard_still_has_its_rule_taken_away(folder):
    proc, watchdog, out = _child(folder, "kill")
    assert proc.wait(5) == -signal.SIGKILL
    assert _appears(out), "kill -9 of the lane: its watchdog still ran"


def test_a_lane_that_ends_as_usual_has_its_watchdog_end_too(folder):
    proc, watchdog, out = _child(folder, "exit")
    assert proc.wait(5) == 0 and _appears(out)
    assert _appears(f"/proc/{watchdog}", 0.01) is False or not _alive_after(watchdog, 3), "the watchdog ends with it"


def _alive_after(pid, seconds):
    """Does `pid` still run after `seconds`? One that has ended and that nobody has collected keeps its number and still takes
    signal 0 (in a container whose first process collects nobody's children): its state says that it has ended."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            os.kill(pid, 0)
            if Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0] == "Z":
                return False
        except (ProcessLookupError, FileNotFoundError):
            return False
        time.sleep(0.05)
    return True


def test_the_watchdog_ignores_a_stop_and_waits_for_the_lanes_end(folder):
    proc, watchdog, out = _child(folder, "wait")
    os.kill(watchdog, signal.SIGTERM)
    os.kill(watchdog, signal.SIGINT)
    time.sleep(0.3)
    assert not os.path.exists(out) and _alive_after(watchdog, 0.2), "a stop sent to it does not end it while the lane lives"
    assert os.getpgid(watchdog) != os.getpgid(proc.pid), "it left the lane's group: a signal to that group does not reach it"
    proc.kill()
    proc.wait(5)
    assert _appears(out)
