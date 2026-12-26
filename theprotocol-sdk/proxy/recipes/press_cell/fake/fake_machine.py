"""PRESS CELL's machine: an OPC UA server of a stamping press, for trying the recipe and for the tests (87-OU).

It is a SEPARATE PROCESS (asyncua, any 1.1.8 or later in the 1.x or 2.x line), so the proxy talks to it over a real OPC UA
connection: signed and encrypted, the certificate it was given, a user name and password. What it offers:

  Press1.State          "Idle", "Running", "ParkRequested", "Parked", "Fault"   (a string the machine's own controller keeps)
  Press1.Parts          the parts counter (UInt32)
  Press1.LotsDone       the counter of finished LOTS (UInt32): the press counts a lot when its parts counter has passed a
                        multiple of the lot size (100); a person or a test can also set it
  Press1.ProgramHash    the hash of the program that runs (a string)
  Press1.EnergyKwh      the energy counter (Double)
  Press1.OperatorBadge  the badge of the person at the machine (a string: personal data)
  Press1.ParkRequest    writable (Boolean): the park request; the machine goes ParkRequested, then Parked
  Press1.Park(park_id)  a method that does the same and answers true
  Press1.Axis1.SetPoint writable (Double): a motion set point, which nothing here ever writes
  Press1.EStop          the emergency stop's state (Boolean)
  SafetyCell            an object of the OPC UA Safety namespace's SafetyProviderType: Status, and Aux (ns=2;i=5001, a
                        node id that names nothing: its parent does)
  Press1.Chan7          ns=2;i=5002: a variable whose browse name lives in the Safety namespace
  Press1.Gate           ns=2;i=5003: a variable with TWO parents: Press1 organizes it, and so does SafetyCell

Users: tp-reader / tp-park (the passwords come on the command line), and the holder of the certificate given with
--user-cert. An anonymous session is refused. Only the three
secure policies are offered; there is no endpoint without security.

It reads JSON lines on stdin and answers JSON lines on stdout. First line: {"event": "ready", "port": N}. Commands:
  {"set": {"State": "Running", "Parts": 3, "EnergyKwh": 1.5, "OperatorBadge": "B-17", "ProgramHash": "ab12"}}
  {"bump": "Parts"}                      Parts + 1 (and LotsDone + 1 when that finishes a lot of 100)
  {"restart": 0.5}                       stop, wait that many seconds, start again on the same port (a new start time)
  {"restart": 0.5, "load_after": 0.4}    the same, and the command is answered when the server is up; its nodes exist only
                                         that many seconds later (a controller loads its program after its server is up: it knows
                                         no node for a moment)
  {"get": true}                          answers {"event": "values", ...}
  {"quit": true}
Everything a client WRITES (a node, a method) is an event line {"event": "write"|"call", ...}: a test reads them to prove that
the proxy wrote the park request and nothing else.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import socket
import sys
import threading
from pathlib import Path
from typing import Any, Dict, Optional

from asyncua import Server, ua
from asyncua.crypto.permission_rules import User, UserRole
from asyncua.server.user_managers import UserManager

LOT_SIZE = 100
NS = "urn:plant:press"
SAFETY_NS = "http://opcfoundation.org/UA/Safety/"
APP_URI = "urn:plant:press"


def emit(**kw: Any) -> None:
    sys.stdout.write(json.dumps(kw, default=str) + "\n")
    sys.stdout.flush()


class Users(UserManager):
    """tp-reader and tp-park by name and password; nobody else, and never an anonymous session."""

    def __init__(self, users: Dict[str, str], cert_der: Optional[bytes] = None):
        self.users, self.cert_der = users, cert_der

    def get_user(self, iserver, username=None, password=None, certificate=None):
        if username is None and certificate is not None and self.cert_der is not None and bytes(certificate) == self.cert_der:
            return User(role=UserRole.User, name="cert-user")
        if username and self.users.get(username) is not None and self.users[username] == password:
            return User(role=UserRole.Admin if username == "tp-park" else UserRole.User, name=username)
        return None


class Machine:
    def __init__(self, pki: Path, port: int, users: Dict[str, str], cert_der: Optional[bytes] = None):
        self.pki, self.port, self.users, self.cert_der = pki, port, users, cert_der
        self.values: Dict[str, Any] = {"State": "Idle", "Parts": 0, "LotsDone": 0, "ProgramHash": "9f2c41d7a0b1", "EnergyKwh": 12.5,
                                       "OperatorBadge": "B-0000", "ParkRequest": False, "Temperature": 41.5}
        self.srv: Optional[Server] = None
        self.vars: Dict[str, Any] = {}
        self.sub: Any = None
        # what the machine itself holds, so a client's write stands out from the first notification of each subscription
        self.known: Dict[str, Any] = {**self.values, "SetPoint": 0.0, "EStop": False}
        self.parking: Optional["asyncio.Task[None]"] = None
        self.loading: Optional["asyncio.Task[None]"] = None

    async def start(self, load_after: float = 0.0) -> None:
        srv = Server(user_manager=Users(self.users, self.cert_der))
        await srv.init()
        srv.set_endpoint(f"opc.tcp://127.0.0.1:{self.port}/press")
        srv.set_server_name("press-cell-fake")
        r = srv.set_application_uri(APP_URI)
        if asyncio.iscoroutine(r):
            await r
        srv.set_identity_tokens([ua.UserNameIdentityToken, ua.X509IdentityToken])      # no anonymous session
        srv.set_security_policy([ua.SecurityPolicyType.Basic256Sha256_SignAndEncrypt,
                                 ua.SecurityPolicyType.Aes128Sha256RsaOaep_SignAndEncrypt,
                                 ua.SecurityPolicyType.Aes256Sha256RsaPss_SignAndEncrypt])
        await srv.load_certificate(str(self.pki / "server.der"))
        await srv.load_private_key(str(self.pki / "server_key.pem"))
        idx = await srv.register_namespace(NS)
        sidx = await srv.register_namespace(SAFETY_NS)
        self.srv = srv
        await srv.start()
        if load_after > 0:                             # the server answers; its program is not loaded yet: no node is known
            self.loading = asyncio.ensure_future(self._load_later(srv, idx, sidx, load_after))
        else:
            await self._load(srv, idx, sidx)

    async def _load_later(self, srv: Server, idx: int, sidx: int, after: float) -> None:
        await asyncio.sleep(after)
        await self._load(srv, idx, sidx)

    async def _load(self, srv: Server, idx: int, sidx: int) -> None:
        press = await srv.nodes.objects.add_object(ua.NodeId("Press1", idx), ua.QualifiedName("Press1", idx))
        vt = ua.VariantType
        kinds = {"State": vt.String, "Parts": vt.UInt32, "LotsDone": vt.UInt32, "ProgramHash": vt.String, "EnergyKwh": vt.Double,
                 "OperatorBadge": vt.String, "ParkRequest": vt.Boolean, "Temperature": vt.Double}
        self.vars = {}
        for name, kind in kinds.items():
            v = self.values[name]
            v = ua.UInt32(v) if kind == vt.UInt32 else v
            node = await press.add_variable(ua.NodeId(f"Press1.{name}", idx), ua.QualifiedName(name, idx), v, kind)
            if name == "ParkRequest":
                await node.set_writable()
            self.vars[name] = node
        axis = await press.add_object(ua.NodeId("Press1.Axis1", idx), ua.QualifiedName("Axis1", idx))
        sp = await axis.add_variable(ua.NodeId("Press1.Axis1.SetPoint", idx), ua.QualifiedName("SetPoint", idx), 0.0, vt.Double)
        await sp.set_writable()
        self.vars["SetPoint"] = sp
        estop = await press.add_variable(ua.NodeId("Press1.EStop", idx), ua.QualifiedName("EStop", idx), False, vt.Boolean)
        await estop.set_writable()
        self.vars["EStop"] = estop
        chan = await press.add_variable(ua.NodeId(5002, idx), ua.QualifiedName("Chan7", sidx), 0, vt.Int32)
        self.vars["Chan7"] = chan
        provider = await srv.nodes.base_object_type.add_object_type(sidx, "SafetyProviderType")
        cell = await srv.nodes.objects.add_object(ua.NodeId("SafetyCell", idx), ua.QualifiedName("SafetyCell", idx), provider)
        self.vars["SafetyStatus"] = await cell.add_variable(ua.NodeId("SafetyCell.Status", idx), ua.QualifiedName("Status", idx), "ok", vt.String)
        self.vars["Aux"] = await cell.add_variable(ua.NodeId(5001, idx), ua.QualifiedName("Aux", idx), 1, vt.Int32)
        # a node with TWO parents: the press organizes it, and so does the safety cell (hierarchical references go both ways)
        gate = await press.add_variable(ua.NodeId(5003, idx), ua.QualifiedName("Gate", idx), False, vt.Boolean)
        await cell.add_reference(gate, ua.ObjectIds.Organizes, forward=True, bidirectional=True)
        self.vars["Gate"] = gate
        await press.add_method(ua.NodeId("Press1.Park", idx), ua.QualifiedName("Park", idx), self._park_method,
                               [ua.VariantType.String], [ua.VariantType.Boolean])
        # what a client writes shows up as a change the machine did not make itself
        handler = _Changes(self)
        self.sub = await srv.create_subscription(50, handler)
        for name in ("ParkRequest", "SetPoint", "EStop", "State", "Parts"):
            await self.sub.subscribe_data_change(self.vars[name])

    async def stop(self) -> None:
        if self.loading is not None:
            self.loading.cancel()
            self.loading = None
        if self.parking is not None:
            self.parking.cancel()
            self.parking = None
        if self.srv is not None:
            try:
                await self.srv.stop()
            finally:
                self.srv = None

    async def _park_method(self, parent: Any, park_id: Any) -> Any:
        pid = getattr(park_id, "Value", park_id)
        emit(event="call", method="Press1.Park", args=[pid])
        self._go_park()
        return [ua.Variant(True, ua.VariantType.Boolean)]

    def _go_park(self) -> None:
        if self.parking is None or self.parking.done():
            self.parking = asyncio.ensure_future(self._park())

    async def _park(self) -> None:
        await self.put("State", "ParkRequested")
        await asyncio.sleep(0.3)                    # the machine finishes the part it holds, then stands
        await self.put("State", "Parked")

    async def put(self, name: str, value: Any) -> None:
        kind = {"Parts": ua.UInt32, "LotsDone": ua.UInt32}.get(name)
        v = kind(value) if kind else value
        self.values[name] = value
        self.known[name] = value
        await self.vars[name].write_value(v)

    def changed(self, name: str, value: Any) -> None:
        if name in self.known and self.known[name] == value:
            return                                  # the machine's own value (the first notification of a subscription too)
        self.known[name] = value
        emit(event="write", node=f"Press1.{name}" if name not in ("SetPoint",) else "Press1.Axis1.SetPoint", value=value)
        if name == "ParkRequest" and value is True:
            self._go_park()


class _Changes:
    def __init__(self, m: Machine):
        self.m = m

    def datachange_notification(self, node: Any, val: Any, data: Any) -> None:
        for name, n in self.m.vars.items():
            if n.nodeid == node.nodeid:
                self.m.changed(name, val.Value if hasattr(val, "Value") else val)
                return


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pki", required=True, help="a folder with server.der and server_key.pem")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--user", action="append", default=[], help="name:password, repeatable")
    ap.add_argument("--user-cert", default=None, help="a certificate (DER) whose holder is a user, without a password")
    a = ap.parse_args()
    users = dict(u.split(":", 1) for u in a.user) or {"tp-reader": "reader-pw", "tp-park": "park-pw"}
    port = a.port or free_port()
    der = Path(a.user_cert).read_bytes() if a.user_cert else None
    m = Machine(Path(a.pki), port, users, der)
    await m.start()
    emit(event="ready", port=port)
    loop = asyncio.get_running_loop()
    lines: "asyncio.Queue[Optional[str]]" = asyncio.Queue()

    def reader() -> None:
        for line in sys.stdin:
            loop.call_soon_threadsafe(lines.put_nowait, line)
        loop.call_soon_threadsafe(lines.put_nowait, None)

    threading.Thread(target=reader, daemon=True).start()
    while True:
        line = await lines.get()
        if line is None:
            break
        try:
            cmd = json.loads(line)
        except ValueError:
            emit(event="error", why="not JSON")
            continue
        if cmd.get("quit"):
            break
        if "set" in cmd:
            for k, v in cmd["set"].items():
                await m.put(k, v)
            emit(event="ok", cmd="set")
        elif "bump" in cmd:
            await m.put(cmd["bump"], int(m.values[cmd["bump"]]) + 1)
            if cmd["bump"] == "Parts" and m.values["Parts"] % LOT_SIZE == 0:        # the press counts the lot it has finished
                await m.put("LotsDone", int(m.values["LotsDone"]) + 1)
            emit(event="ok", cmd="bump", value=m.values[cmd["bump"]])
        elif "restart" in cmd:
            await m.stop()
            await asyncio.sleep(float(cmd["restart"]))
            await m.start(load_after=float(cmd.get("load_after") or 0))
            emit(event="ok", cmd="restart")
        elif "get" in cmd:
            emit(event="values", **m.values)
        else:
            emit(event="error", why="unknown command")
    await m.stop()


if __name__ == "__main__":
    asyncio.run(main())
