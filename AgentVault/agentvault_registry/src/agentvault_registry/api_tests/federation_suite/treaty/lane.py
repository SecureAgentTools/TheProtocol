"""89-VL: the lane that loses an answer. A small HTTP proxy the test puts in front of a partner's TEG for one call.

A partner's nginx reaches its TEG over a unix socket in a volume they share, in plain HTTP. The lane moves that socket aside,
listens under its name and passes every request on. When it is armed, the next request that matches is passed on too, the TEG
acts and answers, and the answer is not given back: the act happened and the caller does not know. Then the lane passes
everything again. It changes no setting of a registry, needs no certificate and no key, and never prints a header or a body.

"Never left on": it puts the socket back when it is told to, when it is stopped (SIGTERM, SIGINT), and by itself after
`--max-life` seconds. `restore` puts it back from outside if the process died without doing so.

    python3 lane.py serve --socket /sock/teg.sock --control 0.0.0.0:8787 [--max-life 900]
    python3 lane.py restore --socket /sock/teg.sock

Control (HTTP on --control): GET /status, POST /arm {"method", "path", "mode": "cut"|"hang", "times", "header", "before"},
POST /off, POST /stop.
`path` is a regular expression searched in the request's path; `header` ("X-SSL-Client-Verify: SUCCESS") also asks for that
header, so only a caller that came in from outside is taken. `cut` closes the caller's connection once the TEG has answered
(the partner's nginx says 502), `hang` holds it until the caller gives up (a lost answer as a timeout). With "before" the request
is lost instead of the answer: the TEG never gets it and nothing is done there.

Stdlib only, so it runs in any image that has Python.

90-VL: the same lane at a registry's front door (`front`). A registry is reached over TCP (nginx-federation proxies to
`registry:8000`), so there is no socket to step in front of. The lane runs as a host process inside the registry container's
own network namespace (`nsenter -t <pid> -n`), listens on `--listen`, and one NAT rule of that namespace redirects the TCP
connections that arrive at `--port` from outside to it; it passes them on to the registry on the namespace's loopback, which
the rule does not touch. The rule carries the comment `tester-lane-<pid>` and is removed when the lane is told to stop, on a
signal and when its time is up. A second small process (the watchdog) waits for the lane's end, whatever it is (kill -9, the
memory killer included), and removes the rule of that lane; `restore-front` removes every lane rule from outside. It refuses to run in the host's own network namespace, so
the host's tables are never touched. Its control is a unix socket on the host's file system (`--control unix:/path`).

    nsenter -t <pid> -n python3 -I lane.py front --port 8000 --listen 18787 --control unix:/run/x.sock [--max-life 900]
    nsenter -t <pid> -n python3 -I lane.py restore-front

A request the lane does not take is passed on as it comes: the answer is given back while it streams (an event stream, a
WebSocket after its 101), so a registry's other callers see no difference while the lane is up.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shlex
import signal
import socket
import stat
import subprocess
import sys
from typing import Any, Callable, Dict, List, Optional, Tuple

ASIDE = ".behind-lane"          # where the TEG's own socket waits while the lane listens under its name
HANG_SEC = 120                  # the longest a caller is held, whatever it does
HEAD_LIMIT = 64 * 1024
MODES = ("cut", "hang")
FRONT_TAG = "tester-lane"     # the comment on the front door's NAT rule: restore-front removes every rule that carries it


class Armed:
    def __init__(self, method: str, path: str, mode: str, times: int, header: str = "", before: bool = False):
        self.method, self.pattern, self.mode, self.times = method.upper(), re.compile(path), mode, times
        self.before = before
        name, _, value = header.partition(":")
        self.header = (name.strip().lower(), value.strip()) if name.strip() else None

    def takes(self, method: str, path: str, headers: List[Tuple[str, str]]) -> bool:
        return (self.times > 0 and method.upper() == self.method and bool(self.pattern.search(path.split("?")[0]))
                and (self.header is None or _value(headers, self.header[0]) == self.header[1]))


class Lane:
    def __init__(self, sock: str):
        self.sock, self.aside = sock, sock + ASIDE
        self.armed: Optional[Armed] = None
        self.seen: List[Dict[str, Any]] = []      # method, path, status, dropped: nothing else of a request
        self.server: Optional[asyncio.AbstractServer] = None
        self.stopping = asyncio.Event()

    # ── the socket ──
    async def open(self) -> None:
        if os.path.exists(self.aside):
            raise RuntimeError(f"{self.aside} exists: an earlier lane was not put back (run `restore` first)")
        if not os.path.exists(self.sock) or not stat.S_ISSOCK(os.stat(self.sock).st_mode) or not _answers(self.sock):
            raise RuntimeError(f"nothing answers on {self.sock}: the lane steps in front of a TEG that is there")
        old = os.stat(self.sock)
        os.rename(self.sock, self.aside)
        try:
            self.server = await asyncio.start_unix_server(self._serve, path=self.sock, limit=HEAD_LIMIT)
            os.chmod(self.sock, stat.S_IMODE(old.st_mode) | 0o666)
            # The TEG removes its socket's name on start, and the folder is sticky: only the owner may. So the lane's socket is
            # the TEG's user's, and a lane that was killed leaves nothing that keeps the TEG from starting.
            os.chown(self.sock, old.st_uid, old.st_gid)
        except BaseException:
            os.replace(self.aside, self.sock)
            raise

    def close(self) -> str:
        if self.server is not None:
            self.server.close()
        return restore(self.sock)

    # ── a caller ──
    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while True:
                head = await _head(reader)
                if head is None:
                    return
                method, path = head[0].split(" ", 2)[:2]
                body = await _body(reader, head[1], at_close=False)
                drop = self.armed if self.armed is not None and self.armed.takes(method, path, head[1]) else None
                if drop is not None:
                    drop.times -= 1
                    if drop.before:          # the request is lost: the TEG never gets it
                        self.seen.append({"method": method, "path": path.split("?")[0], "status": 0,
                                          "dropped": f"{drop.mode} before"})
                        del self.seen[:-500]
                        await self._lose(reader, drop.mode)
                        return
                up_r, up_w = await self._upstream()
                try:
                    up_w.write(_wire(head) + body)
                    await up_w.drain()
                    answer = await _head(up_r)
                    if answer is None:
                        return
                    status = int(answer[0].split(" ", 2)[1])
                    framed = status not in (204, 304) and method != "HEAD"
                    self.seen.append({"method": method, "path": path.split("?")[0], "status": status,
                                      "dropped": drop.mode if drop else ""})
                    del self.seen[:-500]
                    if drop is not None:        # the act is done when the whole answer is in: then it is lost
                        await _body(up_r, answer[1], at_close=framed)
                        await self._lose(reader, drop.mode)
                        return
                    writer.write(_wire(answer))
                    if status == 101:           # a WebSocket: from here on bytes, both ways, until one side closes
                        await writer.drain()
                        await _both_ways(reader, writer, up_r, up_w)
                        return
                    await _relay(up_r, writer, answer[1], at_close=framed)
                finally:
                    up_w.close()
                if _closes(head) or _closes(answer):
                    return
        except (OSError, asyncio.IncompleteReadError, ValueError):
            return
        finally:
            writer.close()

    async def _upstream(self) -> Tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        return await asyncio.open_unix_connection(self.aside, limit=HEAD_LIMIT)

    @staticmethod
    async def _lose(reader: asyncio.StreamReader, mode: str) -> None:
        if mode == "hang":
            try:        # until the caller gives up and closes
                await asyncio.wait_for(reader.read(), HANG_SEC)
            except asyncio.TimeoutError:
                pass

    # ── control ──
    def command(self, method: str, path: str, body: bytes) -> Tuple[int, Dict[str, Any]]:
        if method == "GET" and path == "/status":
            armed = None if self.armed is None else {"method": self.armed.method, "path": self.armed.pattern.pattern,
                                                     "mode": self.armed.mode, "times_left": self.armed.times}
            return 200, {"on": not self.stopping.is_set(), "armed": armed, "seen": self.seen}
        if method == "POST" and path == "/arm":
            try:
                ask = json.loads(body or b"{}")
                mode, times = ask.get("mode", "hang"), int(ask.get("times", 1))
                if mode not in MODES or not 1 <= times <= 20 or not ask["path"] or not ask["method"]:
                    raise ValueError("mode is cut or hang, times 1 to 20, method and path are named")
                self.armed = Armed(str(ask["method"]), str(ask["path"]), mode, times, str(ask.get("header", "")),
                                   before=ask.get("before") is True)
            except (KeyError, ValueError, TypeError, re.error) as e:
                return 422, {"error": str(e)[:200]}
            del self.seen[:]
            return 200, {"armed": True}
        if method == "POST" and path == "/off":
            self.armed = None
            return 200, {"armed": False}
        if method == "POST" and path == "/stop":
            self.armed = None
            self.stopping.set()
            return 200, {"stopping": True}
        return 404, {"error": "status, arm, off or stop"}

    async def control(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            head = await _head(reader)
            if head is None:
                return
            method, path = head[0].split(" ", 2)[:2]
            body = await _body(reader, head[1], at_close=False)
            status, doc = self.command(method, path, body)
            out = json.dumps(doc).encode()
            writer.write(f"HTTP/1.1 {status} x\r\nContent-Type: application/json\r\nContent-Length: {len(out)}\r\n"
                         f"Connection: close\r\n\r\n".encode() + out)
            await writer.drain()
        except (ConnectionError, asyncio.IncompleteReadError, ValueError):
            return
        finally:
            writer.close()


# ── HTTP, as much as a proxy needs ──
async def _head(reader: asyncio.StreamReader) -> Optional[Tuple[str, List[Tuple[str, str]]]]:
    """(first line, headers) of the next message, or None when the other end closed."""
    try:
        raw = await reader.readuntil(b"\r\n\r\n")
    except asyncio.IncompleteReadError:
        return None
    except asyncio.LimitOverrunError as e:
        raise ValueError("a head larger than the lane reads") from e
    lines = raw[:-4].decode("latin-1").split("\r\n")
    return lines[0], [(k.strip(), v.strip()) for k, _, v in (line.partition(":") for line in lines[1:])]


def _value(headers: List[Tuple[str, str]], name: str) -> str:
    return next((v for k, v in headers if k.lower() == name), "")


def _closes(head: Tuple[str, List[Tuple[str, str]]]) -> bool:
    said = _value(head[1], "connection").lower()
    return "close" in said or ("HTTP/1.0" in head[0] and "keep-alive" not in said)


def _wire(head: Tuple[str, List[Tuple[str, str]]]) -> bytes:
    return (head[0] + "\r\n" + "".join(f"{k}: {v}\r\n" for k, v in head[1]) + "\r\n").encode("latin-1")


async def _body(reader: asyncio.StreamReader, headers: List[Tuple[str, str]], *, at_close: bool) -> bytes:
    """The message's body as it came: by its length, by its chunks, or (an answer with neither) up to the close."""
    if "chunked" in _value(headers, "transfer-encoding").lower():
        out = b""
        while True:
            line = await reader.readuntil(b"\r\n")
            out += line
            size = int(line.split(b";")[0].strip(), 16)
            if size == 0:
                while True:
                    trailer = await reader.readuntil(b"\r\n")
                    out += trailer
                    if trailer == b"\r\n":
                        return out
            out += await reader.readexactly(size + 2)
    length = _value(headers, "content-length")
    if length:
        return await reader.readexactly(int(length))
    return await reader.read() if at_close else b""


PIECE = 64 * 1024


async def _relay(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, headers: List[Tuple[str, str]], *,
                 at_close: bool) -> None:
    """An answer's body passed on as it comes, piece by piece, framed as it was (an event stream never ends: nothing waits
    for its end before the caller sees it)."""
    if "chunked" in _value(headers, "transfer-encoding").lower():
        while True:
            line = await reader.readuntil(b"\r\n")
            size = int(line.split(b";")[0].strip(), 16)
            writer.write(line)
            if size == 0:
                while True:
                    trailer = await reader.readuntil(b"\r\n")
                    writer.write(trailer)
                    if trailer == b"\r\n":
                        await writer.drain()
                        return
            writer.write(await reader.readexactly(size + 2))
            await writer.drain()
    length = _value(headers, "content-length")
    left = int(length) if length else (-1 if at_close else 0)
    while left != 0:
        piece = await reader.read(PIECE if left < 0 else min(PIECE, left))
        if not piece:
            if left > 0:
                raise asyncio.IncompleteReadError(piece, left)
            break
        writer.write(piece)
        await writer.drain()
        if left > 0:
            left -= len(piece)
    await writer.drain()


async def _both_ways(c_r: asyncio.StreamReader, c_w: asyncio.StreamWriter, u_r: asyncio.StreamReader,
                     u_w: asyncio.StreamWriter) -> None:
    """Bytes from the caller to the upstream and back until either side closes (after a 101)."""
    async def pipe(src: asyncio.StreamReader, dst: asyncio.StreamWriter) -> None:
        try:
            while True:
                piece = await src.read(PIECE)
                if not piece:
                    return
                dst.write(piece)
                await dst.drain()
        except (OSError, asyncio.IncompleteReadError):
            return
    one, two = asyncio.ensure_future(pipe(c_r, u_w)), asyncio.ensure_future(pipe(u_r, c_w))
    try:
        await asyncio.wait({one, two}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        one.cancel()
        two.cancel()


# ── putting it back ──
def restore(sock: str) -> str:
    """The TEG's own socket back under its name. Safe to run twice and beside a live lane: the TEG's socket is only removed
    when nobody listens on it any more and another TEG socket stands under its name (a TEG removes and rebinds on start)."""
    aside = sock + ASIDE
    if not os.path.exists(aside):
        return "nothing to put back"
    if not _answers(aside) and _answers(sock):
        os.unlink(aside)
        return "the TEG made a new socket; the old one is removed"
    os.replace(aside, sock)
    return "put back"


def _answers(sock: str) -> bool:
    """Does somebody listen under this name?"""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(2)
    try:
        s.connect(sock)
        return True
    except OSError:
        return False
    finally:
        s.close()


def _answers_tcp(host: str, port: int) -> bool:
    try:
        socket.create_connection((host, port), timeout=2).close()
        return True
    except OSError:
        return False


def _iptables(args: List[str]) -> str:
    """iptables in the network namespace this process stands in (the lane refuses the host's, see host_net)."""
    done = subprocess.run(["iptables", "-w", "5", *args], capture_output=True, text=True, timeout=30)
    if done.returncode != 0:
        raise RuntimeError(f"iptables {' '.join(args[:3])} failed: {done.stderr.strip()[:200]}")
    return done.stdout


def host_net() -> bool:
    """Does this process stand in the host's own network namespace (that of process 1)? Then it may touch no table."""
    try:
        return os.readlink("/proc/self/ns/net") == os.readlink("/proc/1/ns/net")
    except OSError:
        return True         # not known is treated as the host's


def front_rules(run=_iptables, only: str = "") -> List[List[str]]:
    """The NAT rules of this namespace that a front lane set (they carry FRONT_TAG), each as the words after `-A`; with
    `only`, those of that one lane (its tag)."""
    out = []
    for line in run(["-t", "nat", "-S", "PREROUTING"]).splitlines():
        words = shlex.split(line)
        if words[:2] == ["-A", "PREROUTING"] and any(w == only if only else w.startswith(FRONT_TAG) for w in words):
            out.append(words[1:])
    return out


def restore_front(run=_iptables, *, in_host=host_net, only: str = "") -> str:
    """Every rule a front lane set (with `only`, that lane's), removed. Safe to run twice; refuses in the host's own network
    namespace."""
    if in_host():
        raise RuntimeError("this process stands in the host's own network namespace: a front lane's rules live in a "
                           "registry container's, never here")
    rules = front_rules(run, only)
    for rule in rules:
        run(["-t", "nat", "-D", *rule])
    return f"put back ({len(rules)} rule removed)" if rules else "nothing to put back"


_WATCHED: List[int] = []         # the write end of the watchdog's pipe: held open for this process's whole life


def start_watchdog(on_end: Callable[[], str]) -> int:
    """90-VL: a second process that waits for this one's end, whatever the end is (a stop, a signal, kill -9, the memory
    killer), and then calls `on_end` (the front lane: its rule removed). This process holds the only write end of a pipe the
    watchdog reads; the kernel closes it when this process ends, however it ends, and the read comes back empty. The watchdog
    leaves this process's group and ignores the signals that stop a lane, so only that end ends it. It returns its pid once the
    watchdog is set up (a lane killed in the next moment is still watched)."""
    r, w = os.pipe()
    ready_r, ready_w = os.pipe()
    pid = os.fork()
    if pid:
        os.close(r)
        os.close(ready_w)
        said = os.read(ready_r, 1)
        os.close(ready_r)
        if said != b"1":
            raise RuntimeError("the watchdog did not come up: no lane without it")
        _WATCHED.append(w)
        return pid
    code = 0
    try:
        os.close(w)
        os.close(ready_r)
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            signal.signal(sig, signal.SIG_IGN)
        os.setsid()
        os.write(ready_w, b"1")
        os.close(ready_w)
        while os.read(r, 1):
            pass
        print(f"lane: watchdog: {on_end()}", flush=True)
    except BaseException as e:  # noqa: BLE001 (said, then gone: the run restores from outside)
        print(f"lane: watchdog: not put back: {e}", flush=True)
        code = 1
    finally:
        os._exit(code)


class FrontLane(Lane):
    """The lane at a registry's front door (90-VL): TCP to TCP inside the registry's network namespace, with one NAT rule
    that brings the connections arriving from outside at `port` to it."""

    def __init__(self, port: int, listen: int, *, run=_iptables, in_host=host_net, upstream_host: str = "127.0.0.1",
                 bind: str = "0.0.0.0"):
        super().__init__("")
        self.port, self.listen, self.run, self.in_host = port, listen, run, in_host
        self.upstream_host, self.bind = upstream_host, bind
        self.tag = f"{FRONT_TAG}-{os.getpid()}"

    def rule(self) -> List[str]:
        return ["PREROUTING", "-p", "tcp", "--dport", str(self.port), "-m", "comment", "--comment", self.tag,
                "-j", "REDIRECT", "--to-ports", str(self.listen)]

    async def open(self) -> None:
        if self.in_host():
            raise RuntimeError("refused: this process stands in the host's own network namespace; start it with "
                               "`nsenter -t <the registry's pid> -n`")
        if front_rules(self.run):
            raise RuntimeError("a front lane's rule is still there: an earlier lane was not put back (run `restore-front` first)")
        if not _answers_tcp(self.upstream_host, self.port):
            raise RuntimeError(f"nothing answers on {self.upstream_host}:{self.port}: the lane steps in front of a registry that is there")
        self.server = await asyncio.start_server(self._serve, self.bind, self.listen, limit=HEAD_LIMIT)
        try:
            self.run(["-t", "nat", "-A", *self.rule()])
        except BaseException:
            self.server.close()
            raise

    def close(self) -> str:
        if self.server is not None:
            self.server.close()
        try:
            return restore_front(self.run, in_host=self.in_host)
        except Exception as e:  # noqa: BLE001 (said: the caller restores from outside)
            return f"not put back: {e}"

    async def _upstream(self) -> Tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        return await asyncio.open_connection(self.upstream_host, self.port, limit=HEAD_LIMIT)


async def _control_door(lane: Lane, control: str):
    """The control: "host:port", or "unix:/path" (the front lane's, on the host's file system, for root alone)."""
    if control.startswith("unix:"):
        path = control[len("unix:"):]
        door = await asyncio.start_unix_server(lane.control, path=path)
        os.chmod(path, 0o600)
        return door, path
    host, _, port = control.rpartition(":")
    door = await asyncio.start_server(lane.control, host or "127.0.0.1", int(port))
    return door, door.sockets[0].getsockname()[1]


async def serve(sock: str, control: str, max_life: float, ready: Optional[asyncio.Future] = None,
                lane: Optional[Lane] = None) -> str:
    lane = Lane(sock) if lane is None else lane
    await lane.open()
    words = "not put back"
    where = sock or f"port {getattr(lane, 'port', '?')}"
    try:
        door, reach = await _control_door(lane, control)
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                loop.add_signal_handler(sig, lane.stopping.set)
            except (NotImplementedError, RuntimeError):
                pass
        if ready is not None:
            ready.set_result((lane, reach))
        print(f"lane: on, in front of {where}, for at most {int(max_life)} s", flush=True)
        try:
            await asyncio.wait_for(lane.stopping.wait(), max_life)
        except asyncio.TimeoutError:
            print("lane: its time is up", flush=True)
        door.close()
        if control.startswith("unix:"):
            try:
                os.unlink(control[len("unix:"):])
            except OSError:
                pass
    finally:
        words = lane.close()
        print(f"lane: off, {words}", flush=True)
    return words


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="the lane that loses an answer (89-VL)")
    ap.add_argument("do", choices=("serve", "restore", "front", "restore-front"))
    ap.add_argument("--socket", help="serve, restore: the TEG's socket")
    ap.add_argument("--control", default="127.0.0.1:8787", help="host:port, or unix:/path")
    ap.add_argument("--max-life", type=float, default=900.0)
    ap.add_argument("--port", type=int, default=8000, help="front: the registry's port")
    ap.add_argument("--listen", type=int, default=18787, help="front: the lane's own port in the registry's namespace")
    a = ap.parse_args(argv)
    if a.do in ("serve", "restore") and not a.socket:
        ap.error("--socket is needed")
    if a.do == "restore":
        print(restore(a.socket))
        return 0
    if a.do == "restore-front":
        print(restore_front())
        return 0
    if a.do == "front":
        tag = f"{FRONT_TAG}-{os.getpid()}"         # FrontLane's own tag: the watchdog removes that lane's rule and no other
        start_watchdog(lambda: restore_front(only=tag))
        asyncio.run(serve("", a.control, a.max_life, lane=FrontLane(a.port, a.listen)))
        return 0
    asyncio.run(serve(a.socket, a.control, a.max_life))
    return 0


if __name__ == "__main__":
    sys.exit(main())
