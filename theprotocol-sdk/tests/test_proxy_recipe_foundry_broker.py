"""V0683 83-PH (M2): the FOUNDRY LINE recipe against a real broker, eclipse-mosquitto 2, with TLS, a client certificate
per client and an access list per certificate (the broker's first gate; the recipe's SITE.md shows the same list).

* A vehicle's certificate cannot write another vehicle's state, and the proxy's certificate cannot write a vehicle's
  state: mosquitto refuses them (MQTT 5 says so: reason 0x87), and the proxy never reads the forged message. Nor does a
  vehicle receive another's orders: mosquitto 2 takes the subscription and checks its read list at each delivery.
* The recipe end to end, with the fake fleet's vehicle on its own certificate: the escrow in place releases the first
  segment, the finished order is the milestone's evidence, the milestone paid releases the next; a suspension while the
  vehicle drives sends the park action (never cancelOrder), and the vehicle ends its route and stands.
* A vehicle whose link drops without a goodbye: the broker publishes its Last Will, and the lost link is evidence.

Skipped unless TP_MQTT_TEST_BROKER names the broker's host and TP_MQTT_TEST_CTL a directory the broker and these
tests share (tests/mqtt_broker.sh runs the broker and restarts it when the tests ask). The tests write the broker's
configuration, the access list and every certificate there at test time; nothing of it is kept in the repository. The
stack's CI runs this file against mosquitto in the job's own container and fails on a skip.
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import queue
import socket
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import proxy_fake as F
import test_proxy_recipe_foundry as RF
from theprotocol.proxy import vda5050 as V
from theprotocol.proxy.testing import FakeContext

HOST = os.environ.get("TP_MQTT_TEST_BROKER", "")
CTL = os.environ.get("TP_MQTT_TEST_CTL", "")

pytestmark = pytest.mark.skipif(not (HOST and CTL), reason="no MQTT broker: set TP_MQTT_TEST_BROKER and "
                                                           "TP_MQTT_TEST_CTL (tests/mqtt_broker.sh)")

PROXY_CN = "tp-proxy-foundry"
VEHICLES = ("agv-7", "agv-8")

CONF = """\
user root
persistence false
log_dest stdout
log_type error
log_type warning
log_type notice
log_type information
connection_messages true
per_listener_settings true

listener 8883
allow_anonymous false
cafile /ctl/ca.crt
certfile /ctl/server.crt
keyfile /ctl/server.key
require_certificate true
use_identity_as_username true
acl_file /ctl/acl
"""


def _acl() -> str:
    """The access list the recipe's SITE.md gives a plant (its proxy and its vehicle agv-7), written out for both
    vehicles here: the proxy reads each vehicle's state and connection and writes its order and instantActions; a
    vehicle writes its own state and connection and reads its own order and instantActions. The broker enforces the
    SITE.md's own lines, so a list there that grants more fails these tests."""
    stanzas, user = {}, None
    for line in (RF.RECIPE / "SITE.md").read_text().splitlines():
        words = line.split()
        if words[:1] == ["user"] and len(words) == 2:
            user = words[1]
            stanzas[user] = []
        elif words[:1] == ["topic"] and user is not None:
            stanzas[user].append(" ".join(words))
    assert sorted(stanzas) == sorted([PROXY_CN, "agv-7"]) and all(stanzas.values()), stanzas
    out = [f"user {PROXY_CN}"] + [t.replace("agv-7", s) for s in VEHICLES for t in stanzas[PROXY_CN]]
    for s in VEHICLES:
        out += ["", f"user {s}"] + [t.replace("agv-7", s) for t in stanzas["agv-7"]]
    return "\n".join(out) + "\n"


def _pki(ctl: Path, mine: Path) -> dict:
    """A plant CA; the broker's certificate for HOST (into the shared directory); a client certificate and key for the
    proxy and for each vehicle, the common name each one's user in the access list (into this run's own directory)."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    now = datetime.now(timezone.utc)
    usage = dict(digital_signature=True, content_commitment=False, key_encipherment=False, data_encipherment=False,
                 key_agreement=False, encipher_only=False, decipher_only=False)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "foundry test plant CA")])
    ca = (x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name).public_key(ca_key.public_key())
          .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=5))
          .not_valid_after(now + timedelta(days=2))
          .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
          .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
          .add_extension(x509.KeyUsage(key_cert_sign=True, crl_sign=True, **usage), critical=True)
          .sign(ca_key, hashes.SHA256()))

    def leaf(cn, eku, san=None):
        key = ec.generate_private_key(ec.SECP256R1())
        b = (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)]))
             .issuer_name(ca_name).public_key(key.public_key()).serial_number(x509.random_serial_number())
             .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=2))
             .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
             .add_extension(x509.KeyUsage(key_cert_sign=False, crl_sign=False, **usage), critical=True)
             .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
             .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
             .add_extension(x509.ExtendedKeyUsage([eku]), critical=False))
        if san:
            b = b.add_extension(x509.SubjectAlternativeName([x509.DNSName(san)]), critical=False)
        return key, b.sign(ca_key, hashes.SHA256())

    pem = lambda c: c.public_bytes(serialization.Encoding.PEM)  # noqa: E731
    kpem = lambda k: k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,  # noqa: E731
                                     serialization.NoEncryption())
    s_key, s_cert = leaf(HOST, ExtendedKeyUsageOID.SERVER_AUTH, san=HOST)
    (ctl / "ca.crt").write_bytes(pem(ca))
    (ctl / "server.crt").write_bytes(pem(s_cert))
    (ctl / "server.key").write_bytes(kpem(s_key))
    (mine / "ca.crt").write_bytes(pem(ca))
    out = {"ca": str(mine / "ca.crt")}
    for cn in (PROXY_CN,) + VEHICLES:
        key, cert = leaf(cn, ExtendedKeyUsageOID.CLIENT_AUTH)
        (mine / f"{cn}.crt").write_bytes(pem(cert))
        (mine / f"{cn}.key").write_bytes(kpem(key))
        os.chmod(mine / f"{cn}.key", 0o600)
        out[cn] = (str(mine / f"{cn}.crt"), str(mine / f"{cn}.key"))
    return out


def _port_open(port: int) -> bool:
    try:
        with socket.create_connection((HOST, port), timeout=1):
            return True
    except OSError:
        return False


@pytest.fixture(scope="module")
def plant(tmp_path_factory):
    """The broker, restarted with this module's configuration, access list and certificates."""
    ctl = Path(CTL)
    pki = _pki(ctl, tmp_path_factory.mktemp("foundry-pki"))
    (ctl / "acl").write_text(_acl())

    def up():
        try:
            return ((ctl / "up").stat().st_mtime_ns, (ctl / "up").read_text().strip())
        except OSError:
            return None

    before = up()
    (ctl / "mosquitto.conf.tmp").write_text(CONF)
    os.replace(ctl / "mosquitto.conf.tmp", ctl / "mosquitto.conf")
    if before is not None:
        (ctl / "restart").touch()           # running with another configuration: start it again with this one
    end = time.monotonic() + 60
    while not (up() not in (None, before) and _port_open(8883)):
        if time.monotonic() > end:
            log = (ctl / "broker.log").read_text()[-2000:] if (ctl / "broker.log").exists() else ""
            raise AssertionError(f"the broker did not come up: {log}")
        time.sleep(0.1)
    return pki


def _paho(plant, cn, client_id=None):
    """A bare MQTT 5 client on `cn`'s certificate; `.acks` collects (mid, reason) of each PUBACK, `.subacks` the
    reason codes of each SUBACK, `.msgs` (topic, payload) of what reaches it."""
    import paho.mqtt.client as mqtt
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id or f"{cn}-{uuid.uuid4().hex[:8]}",
                    protocol=mqtt.MQTTv5)
    c.tls_set(ca_certs=plant["ca"], certfile=plant[cn][0], keyfile=plant[cn][1])
    c.acks, c.subacks, c.msgs, c.up = {}, [], [], False

    def on_connect(client, userdata, flags, reason, props=None):
        client.up = not reason.is_failure

    def on_publish(client, userdata, mid, reason, props=None):
        client.acks[mid] = reason.value

    def on_subscribe(client, userdata, mid, reasons, props=None):
        client.subacks.append([r.value for r in reasons])

    def on_message(client, userdata, m):
        client.msgs.append((m.topic, m.payload))

    c.on_connect, c.on_publish, c.on_subscribe, c.on_message = on_connect, on_publish, on_subscribe, on_message
    c.connect(HOST, 8883, keepalive=10)
    c.loop_start()
    end = time.monotonic() + 10
    while not c.up:
        assert time.monotonic() < end, f"{cn} did not connect"
        time.sleep(0.02)
    return c


def _ack(c, info, timeout=10.0):
    end = time.monotonic() + timeout
    while info.mid not in c.acks:
        assert time.monotonic() < end, "no PUBACK"
        time.sleep(0.02)
    return c.acks[info.mid]


def _tls(plant, cn=PROXY_CN):
    return {"ca_file": plant["ca"], "cert_file": plant[cn][0], "private_key": f"file:{plant[cn][1]}"}


async def _until(cond, timeout=30.0, what="the condition"):
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while not cond():
        if loop.time() > end:
            raise AssertionError(f"timed out waiting for {what}")
        await asyncio.sleep(0.02)


# ── the access list per certificate ──────────────────────────────────────────────────────────────────────────────────

async def test_a_vehicle_cannot_write_another_vehicles_state_nor_receive_its_orders_and_no_forgery_is_read(plant):
    from theprotocol.proxy.sources.vda5050 import Vda5050Source
    key = Path(plant[PROXY_CN][1]).read_text()
    cfg = {"host": HOST, "port": 8883, "protocol": "5", "client_id": f"tp-proxy-acl-{uuid.uuid4().hex[:8]}",
           "vehicle": {"manufacturer": "acme", "serial_number": "agv-7"},
           "tls": {**_tls(plant), "private_key": "file:/run/secrets/proxy.key"}}
    src = Vda5050Source(cfg, FakeContext(secrets={"file:/run/secrets/proxy.key": key}))
    await src.start()
    rogue, own, proxy_pub = _paho(plant, "agv-8"), _paho(plant, "agv-7"), _paho(plant, PROXY_CN)
    try:
        await _until(lambda: src.status["subscribed"], what="the source's subscription")
        forged = RF._vehicle(RF.Clock())
        forged.last_node = "forged-by-agv-8"
        assert _ack(rogue, rogue.publish("uagv/v3/acme/agv-7/state", json.dumps(forged.state()), qos=1)) == 0x87
        forged.last_node = "forged-by-the-proxy"
        assert _ack(proxy_pub, proxy_pub.publish("uagv/v3/acme/agv-7/state", json.dumps(forged.state()),
                                                 qos=1)) == 0x87
        commands = [("uagv/v3/acme/agv-7/order", 1), ("uagv/v3/acme/agv-7/instantActions", 1)]
        rogue.subscribe(commands)
        own.subscribe(commands)
        await _until(lambda: len(rogue.subacks) == 1 and len(own.subacks) == 1, what="the SUBACKs")
        order = RF._order(order_id="o-acl")
        assert _ack(proxy_pub, proxy_pub.publish("uagv/v3/acme/agv-7/order", json.dumps(order), qos=1)) == 0
        await _until(lambda: own.msgs, what="agv-7 receiving its order")
        await asyncio.sleep(0.5)
        genuine = RF._vehicle(RF.Clock())
        genuine.last_node = "press-1"
        assert _ack(own, own.publish("uagv/v3/acme/agv-7/state", json.dumps(genuine.state()), qos=1)) == 0
        got, agen = [], src.records()
        while not any(r.payload["data"].get("lastNodeId") == "press-1" for r in got):
            rec = await asyncio.wait_for(agen.__anext__(), 15)
            got.append(rec)
            await src.committed(rec)
    finally:
        for c in (rogue, own, proxy_pub):
            c.disconnect()
            c.loop_stop()
        await src.stop()
    nodes = [r.payload["data"].get("lastNodeId") for r in got if r.payload["topic"].endswith("/state")]
    assert nodes == ["press-1"], nodes
    assert [t for t, _ in own.msgs] == ["uagv/v3/acme/agv-7/order"]
    assert rogue.msgs == [], "mosquitto delivers agv-8 nothing of agv-7's commands (its read list, at delivery)"


# ── the recipe end to end ────────────────────────────────────────────────────────────────────────────────────────────

class Vehicle:
    """The fake fleet's vehicle on its own certificate, through the fake fleet's own MQTT client."""

    def __init__(self, plant, serial="agv-7", edge_s=0.3, keepalive=5):
        self.v = RF.FLEET.Vehicle("acme", serial, edge_s=edge_s)
        self.inbox: "queue.Queue" = queue.Queue()
        crt, key = plant[serial]
        args = argparse.Namespace(host=HOST, port=8883, ca=plant["ca"], cert=crt, key=key, keepalive=keepalive)
        self.client = RF.FLEET._client(self.v, args, self.inbox)
        self.took: list = []                  # (topic name, message) of what it received
        self.task = None

    async def _run(self):
        last = 0.0
        while True:
            while not self.inbox.empty():
                _v, kind, doc = self.inbox.get()
                self.took.append((kind, doc))
                if kind == "order":
                    self.v.on_order(doc)
                elif kind == "instantActions":
                    self.v.on_instant_actions(doc)
            self.v.tick()
            now = time.monotonic()
            if self.v.changed or now - last > 0.25:
                self.client.publish(self.v.topic("state"), json.dumps(self.v.state()), qos=0)
                last = now
            await asyncio.sleep(0.02)

    def start(self):
        self.task = asyncio.ensure_future(self._run())

    def got(self, kind):
        return [d for k, d in self.took if k == kind]

    async def stop(self, *, goodbye=True):
        self.task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self.task
        if goodbye:
            self.client.disconnect()
        self.client.loop_stop()


def _spec(tmp_path, plant, port):
    doc = RF._recipe(tmp_path, port)
    tag = uuid.uuid4().hex[:8]
    doc["sources"]["agv"]["config"].update(host=HOST, port=8883, tls=_tls(plant), client_id=f"tp-proxy-agv-{tag}")
    fleet = doc["sinks"]["fleet"]["config"]
    fleet.update(host=HOST, port=8883, tls=_tls(plant), client_id=f"tp-proxy-out-{tag}", puback_timeout_s=5,
                 connect_timeout_s=5)
    return doc


@contextlib.asynccontextmanager
async def _proxy(tmp_path, plant, reg, port):
    from theprotocol.proxy.runtime import Proxy
    from theprotocol.proxy.spec import parse
    p = Proxy(parse(_spec(tmp_path, plant, port), base=RF.RECIPE), transport=reg.transport, service=False,
              poll_s=0.02, report_every_s=0.1, park_repeat_s=60.0)
    p.report_floor_s = 0.05
    stop = asyncio.Event()
    task = asyncio.ensure_future(p.run(stop=stop))
    try:
        await _until(lambda: p.targets["fleet"].control_connected(), what="the control lane")
        yield p
    finally:
        stop.set()
        await asyncio.wait_for(task, 30)
        p.close()


async def test_the_recipe_releases_segment_by_segment_and_delivers_each_finished_order_once(plant, tmp_path):
    reg, port = RF.FoundryRegistry(), RF._port()
    car = Vehicle(plant)
    car.start()
    try:
        async with _proxy(tmp_path, plant, reg, port):
            await RF._post(port, 1, "contract.agreed", {"contract_id": RF.CONTRACT, "status": "agreed",
                                                        "provider_did": F.DID, "client_did": "did:theprotocol:t:c"})
            await _until(lambda: len(reg.submissions) == 1, what="milestone 1's evidence")
            await RF._post(port, 2, "contract.milestone_released", {"contract_id": RF.CONTRACT, "seq": 1,
                                                                    "completed": False, "provider_did": F.DID})
            await _until(lambda: len(reg.submissions) == 2, what="milestone 2's evidence")
            await asyncio.sleep(1.0)
    finally:
        await car.stop()
    assert [(c, s) for c, s, _k, _b in reg.submissions] == [(RF.CONTRACT, 1), (RF.CONTRACT, 2)]
    orders = car.got("order")
    assert [(o["orderUpdateId"], o["headerId"]) for o in orders] == [(0, 0), (1, 1)]
    assert all(V.problems("order", o) == [] for o in orders)
    assert car.v.last_node == "store" and car.v.order_errors == []


async def test_a_suspension_while_it_drives_sends_the_park_action_and_it_stands_at_the_end_of_its_route(
        plant, tmp_path):
    reg, port = RF.FoundryRegistry(), RF._port()
    car = Vehicle(plant, edge_s=0.6)
    car.start()
    try:
        async with _proxy(tmp_path, plant, reg, port) as p:
            await RF._post(port, 1, "contract.agreed", {"contract_id": RF.CONTRACT, "status": "agreed",
                                                        "provider_did": F.DID, "client_did": "did:theprotocol:t:c"})
            await _until(lambda: car.v.driving, what="the vehicle driving")
            reg.status = "suspended"
            await _until(lambda: car.got("instantActions"), what="the park request")
            await _until(lambda: p.park.get("machine", {}).get("state") == "parked", what="the vehicle parked")
    finally:
        await car.stop()
    kinds = {a["actionType"] for m in car.got("instantActions") for a in m["actions"]}
    assert kinds == {"safePark"}, kinds
    assert (car.v.last_node, car.v.driving, car.v.nodes, car.v.cancelled) == ("press-2", False, [], "")
    assert [o["orderUpdateId"] for o in car.got("order")] == [0]
    assert reg.submissions == []


async def test_a_vehicle_whose_link_drops_without_a_goodbye_is_evidence_through_its_last_will(plant, tmp_path):
    reg, port = RF.FoundryRegistry(), RF._port()
    car = Vehicle(plant, keepalive=5)
    car.start()
    try:
        async with _proxy(tmp_path, plant, reg, port):
            await asyncio.sleep(1.0)
            car.client._sock_close()          # no DISCONNECT: the broker sends the Last Will after 1.5 x keepalive
            await car.stop(goodbye=False)
            await _until(lambda: "vehicle-offline" in RF._kinds(tmp_path), timeout=30, what="the lost link's line")
    finally:
        if car.task and not car.task.done():
            await car.stop()
    [line] = [e for e in RF._evidence(tmp_path) if e["event_type"] == "vehicle-offline"]
    assert line["data"]["connection"] == "CONNECTION_BROKEN"
