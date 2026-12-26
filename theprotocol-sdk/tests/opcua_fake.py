"""A machine that speaks the proxy's OPC UA link, without the network and without asyncua (87-OU).

The OPC UA source and sink do not talk to asyncua themselves: they ask a link for a session, the nodes' facts and the
changes. This module is a link of their own for the tests, and the machine behind it: it holds the nodes, pushes a change
to every session that subscribed to the node, and can be made to do what a real machine does when it is unwell (drop
the session, restart, lose the subscription, overflow a queue, refuse a write). The same rules, against a real OPC UA
server process, are in tests/test_proxy_opcua_server.py (the sdk-opcua CI job).

Also here: a small PKI (a client certificate and a server certificate, RSA 2048, with an application URI) for the tests
that load a certificate and a key from files.
"""
from __future__ import annotations

import asyncio
import datetime
import ipaddress
import dataclasses
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from theprotocol.proxy.opcua.link import Change, Item, LinkError, LinkSettings, NodeInfo

APP_URI = "urn:tp-proxy:test:press-cell"
SERVER_URI = "urn:plant:press"
T0 = datetime.datetime(2026, 12, 19, 22, 0, 0, tzinfo=datetime.timezone.utc)


# ── a small PKI ────────────────────────────────────────────────────────────────

def _cert(subject: str, key: Any, issuer_key: Any, uri: str, *, bits_ok: bool = True,
          not_before: Optional[datetime.datetime] = None, days: int = 365) -> x509.Certificate:
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, subject)])
    nb = not_before or (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=1))
    return (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(nb).not_valid_after(nb + datetime.timedelta(days=days))
            .add_extension(x509.SubjectAlternativeName([x509.UniformResourceIdentifier(uri), x509.DNSName("localhost"),
                                                        x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
            .sign(issuer_key, hashes.SHA256()))


def make_pki(folder: Path, *, bits: int = 2048) -> Dict[str, str]:
    """client.der, client_key.pem, server.der (and server_key.pem) in `folder`; the paths by name."""
    folder.mkdir(parents=True, exist_ok=True)
    out: Dict[str, str] = {}
    for who, uri in (("client", APP_URI), ("server", SERVER_URI)):
        key = rsa.generate_private_key(public_exponent=65537, key_size=bits)
        cert = _cert(who, key, key, uri)
        (folder / f"{who}.der").write_bytes(cert.public_bytes(serialization.Encoding.DER))
        (folder / f"{who}_key.pem").write_bytes(key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        out[who] = str(folder / f"{who}.der")
        out[f"{who}_key"] = str(folder / f"{who}_key.pem")
    return out


# ── the machine ────────────────────────────────────────────────────────────────

def key_of(text: str) -> str:
    """A node id as the machine keeps it: the kind and the identifier, whatever the namespace is called."""
    return text.split(";", 1)[1] if ";" in text else text


def data_type_of(value: Any) -> str:
    """The name of the data type a server would give a node that holds this value."""
    if isinstance(value, bool):
        return "Boolean"
    if isinstance(value, int):
        return "Int32"
    if isinstance(value, float):
        return "Double"
    return "String"


@dataclass
class _Sub:
    items: List[Item]
    on_change: Callable[[Change], None]
    on_status: Callable[[str], None]


@dataclass
class _Session:
    link: "FakeLink"
    sub: Optional[_Sub] = None
    broken: bool = False


class FakeMachine:
    def __init__(self, nodes: Optional[Dict[str, Any]] = None):
        self.values: Dict[str, Any] = dict(nodes or {})
        self.infos: Dict[str, NodeInfo] = {}
        self.refuse_monitor: Dict[str, str] = {}    # ident -> the server's word: it will not monitor that node
        self.start_time = T0
        self.down = False                           # open() fails (the machine is off)
        self.refuse_open: Optional[str] = None      # open() is refused for a security reason (the text)
        self.fail_writes: Optional[str] = None
        self.sessions: List[_Session] = []
        self.opened: List[LinkSettings] = []
        self.writes: List[Tuple[str, Any]] = []
        self.calls: List[Tuple[str, str, List[Any]]] = []
        self.subscribe_calls: List[List[str]] = []         # the node names of each subscribe() call, in order
        self.inspect_calls: List[List[str]] = []           # the node names of each inspect() call, in order
        self.now = T0
        self.times: Dict[str, datetime.datetime] = {}      # when each node's value last changed: what a new subscription sends

    # what the tests do to it
    def link(self, settings: LinkSettings, logger: Any = None) -> "FakeLink":
        return FakeLink(self, settings)

    def set(self, ident: str, value: Any, *, status: str = "Good", status_code: int = 0, overflow: bool = False,
            at: Optional[datetime.datetime] = None) -> None:
        self.values[ident] = value
        self.now = at or (self.now + datetime.timedelta(seconds=1))
        self.times[ident] = self.now
        for s in list(self.sessions):
            if s.sub is None or s.broken:
                continue
            for it in s.sub.items:
                if key_of(it.ref.text) == ident:
                    s.sub.on_change(Change(name=it.name, value=value, status=status, status_code=status_code,
                                           source_time=self.now, server_time=self.now + datetime.timedelta(milliseconds=3),
                                           overflow=overflow))

    def info(self, ident: str, **kw: Any) -> None:
        self.infos[ident] = NodeInfo(name=ident, **kw)

    def break_sessions(self) -> None:
        for s in self.sessions:
            s.broken = True

    def restart(self) -> None:
        self.break_sessions()
        self.start_time = self.start_time + datetime.timedelta(minutes=5)

    def lose_subscription(self) -> None:
        for s in list(self.sessions):
            if s.sub is not None and not s.broken:
                s.sub.on_status("the subscription's status changed to BadTimeout")

    def live(self) -> int:
        return sum(1 for s in self.sessions if not s.broken)


class FakeLink:
    def __init__(self, machine: FakeMachine, settings: LinkSettings):
        self.m, self.s = machine, settings
        self.session: Optional[_Session] = None

    async def open(self) -> None:
        m = self.m
        m.opened.append(self.s)
        if m.refuse_open:
            raise LinkError(m.refuse_open, kind="refused")
        if m.down:
            raise LinkError("the machine does not answer", kind="failed")
        self.session = _Session(self)
        m.sessions.append(self.session)

    async def close(self) -> None:
        if self.session is not None and self.session in self.m.sessions:
            self.m.sessions.remove(self.session)
        self.session = None

    async def check(self, timeout_s: float = 5.0) -> None:
        if self.session is None or self.session.broken:
            raise LinkError("the session stopped answering (TimeoutError)", kind="lost")

    async def server_started(self) -> Optional[datetime.datetime]:
        return self.m.start_time

    async def inspect(self, refs: Dict[str, Any]) -> Dict[str, NodeInfo]:
        self.m.inspect_calls.append(sorted(refs))
        out: Dict[str, NodeInfo] = {}
        for name, ref in refs.items():
            ident = key_of(ref.text)
            known = self.m.infos.get(ident)
            if known is not None:
                out[name] = dataclasses.replace(known, name=name)
            else:
                out[name] = NodeInfo(name=name, browse_name=ident.split("=", 1)[1].split(".")[-1],
                                     namespace_uri=SERVER_URI, data_type=data_type_of(self.m.values.get(ident, True)))
        return out

    async def subscribe(self, items: List[Item], publishing_ms: float, on_change: Callable[[Change], None],
                        on_status: Callable[[str], None]) -> Dict[str, str]:
        assert self.session is not None
        refused: Dict[str, str] = {}
        items = list(items)
        for it in items:
            word = self.m.refuse_monitor.get(key_of(it.ref.text))
            if word:
                refused[it.name] = word
        items = [it for it in items if it.name not in refused]
        if self.session.sub is None:
            self.session.sub = _Sub(list(items), on_change, on_status)
        else:                                         # called again on the same session: nodes are ADDED to the subscription
            self.session.sub.items.extend(items)
        self.m.subscribe_calls.append([it.name for it in items])
        for it in items:                              # a new subscription starts with the node's current value
            ident = key_of(it.ref.text)
            if ident in self.m.values:
                at = self.m.times.get(ident, T0)               # a value's own time: the same reading again is the same record
                on_change(Change(name=it.name, value=self.m.values[ident], status="Good", status_code=0,
                                 source_time=at, server_time=at + datetime.timedelta(milliseconds=3)))
        return refused

    async def write(self, ref: Any, value: Any) -> None:
        if self.m.fail_writes:
            raise RuntimeError(self.m.fail_writes)
        self.m.writes.append((ref.text, value))

    async def call(self, obj: Any, method: Any, args: List[Any]) -> Any:
        if self.m.fail_writes:
            raise RuntimeError(self.m.fail_writes)
        self.m.calls.append((obj.text, method.text, list(args)))
        return []


# ── what the tests share ───────────────────────────────────────────────────────

async def until(cond, timeout=3.0, what="the condition"):
    end = asyncio.get_running_loop().time() + timeout
    while not cond():
        if asyncio.get_running_loop().time() > end:
            raise AssertionError(f"timed out waiting for {what}")
        await asyncio.sleep(0.005)


class Reader:
    """Takes records one at a time from one running source, committing each. A wait that runs out never cancels the
    generator (a cancel inside an async generator ends it): the pending step is kept for the next take."""

    def __init__(self, src):
        self.src, self.agen, self.got, self._pending = src, src.records(), [], None

    async def _next(self, timeout):
        if self._pending is None:
            self._pending = asyncio.ensure_future(self.agen.__anext__())
        done, _ = await asyncio.wait({self._pending}, timeout=timeout)
        if not done:
            raise asyncio.TimeoutError()
        task, self._pending = self._pending, None
        return task.result()                         # StopAsyncIteration when the source has ended

    async def take(self, n=1, timeout=2.0):
        out = []
        for _ in range(n):
            rec = await self._next(timeout)
            await self.src.committed(rec)
            out.append(rec)
            self.got.append(rec)
        return out

    async def drain(self, timeout=0.25):
        out = []
        while True:
            try:
                rec = await self._next(timeout)
            except (asyncio.TimeoutError, StopAsyncIteration):
                return out
            await self.src.committed(rec)
            out.append(rec)
            self.got.append(rec)
