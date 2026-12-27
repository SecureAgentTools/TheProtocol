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
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import signal
import socket
import stat
import sys
from typing import Any, Dict, List, Optional, Tuple

ASIDE = ".behind-lane"          # where the TEG's own socket waits while the lane listens under its name
HANG_SEC = 120                  # the longest a caller is held, whatever it does
HEAD_LIMIT = 64 * 1024
MODES = ("cut", "hang")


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
                up_r, up_w = await asyncio.open_unix_connection(self.aside, limit=HEAD_LIMIT)
                try:
                    up_w.write(_wire(head) + body)
                    await up_w.drain()
                    answer = await _head(up_r)
                    if answer is None:
                        return
                    status = int(answer[0].split(" ", 2)[1])
                    payload = await _body(up_r, answer[1], at_close=status not in (204, 304) and method != "HEAD")
                finally:
                    up_w.close()
                self.seen.append({"method": method, "path": path.split("?")[0], "status": status,
                                  "dropped": drop.mode if drop else ""})
                del self.seen[:-500]
                if drop is not None:
                    await self._lose(reader, drop.mode)
                    return
                writer.write(_wire(answer) + payload)
                await writer.drain()
                if _closes(head) or _closes(answer):
                    return
        except (OSError, asyncio.IncompleteReadError, ValueError):
            return
        finally:
            writer.close()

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


async def serve(sock: str, control: str, max_life: float, ready: Optional[asyncio.Future] = None) -> str:
    lane = Lane(sock)
    await lane.open()
    words = "not put back"
    try:
        host, _, port = control.rpartition(":")
        door = await asyncio.start_server(lane.control, host or "127.0.0.1", int(port))
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                loop.add_signal_handler(sig, lane.stopping.set)
            except (NotImplementedError, RuntimeError):
                pass
        if ready is not None:
            ready.set_result((lane, door.sockets[0].getsockname()[1]))
        print(f"lane: on, in front of {sock}, for at most {int(max_life)} s", flush=True)
        try:
            await asyncio.wait_for(lane.stopping.wait(), max_life)
        except asyncio.TimeoutError:
            print("lane: its time is up", flush=True)
        door.close()
    finally:
        words = lane.close()
        print(f"lane: off, {words}", flush=True)
    return words


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="the lane that loses an answer (89-VL)")
    ap.add_argument("do", choices=("serve", "restore"))
    ap.add_argument("--socket", required=True)
    ap.add_argument("--control", default="127.0.0.1:8787")
    ap.add_argument("--max-life", type=float, default=900.0)
    a = ap.parse_args(argv)
    if a.do == "restore":
        print(restore(a.socket))
        return 0
    asyncio.run(serve(a.socket, a.control, a.max_life))
    return 0


if __name__ == "__main__":
    sys.exit(main())
