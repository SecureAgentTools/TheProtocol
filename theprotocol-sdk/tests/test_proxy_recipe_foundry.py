"""V0683 83-PH (M2): the FOUNDRY LINE recipe (proxy/recipes/foundry_line) and its fake fleet, on VDA 5050 3.0.1.

The fake vehicle (fake/fake_fleet.py) is held to the protocol's rules: a new order at orderUpdateId 0 where the vehicle
stands, updates from the decision point, the refusals the protocol names, cancelOrder (stopping, or FAILED with
NO_ORDER_TO_CANCEL when idle), pause and resume; every message it sends and takes passes VDA 5050's own schemas. Then
the recipe runs through the real runtime against the in-process broker (tests/mqtt_fake.py) and a fake registry: the
escrow in place releases the first segment, the vehicle drives it, the finished order is the milestone's evidence once
however many state messages show it, the milestone paid releases the next segment, and a suspension parks the vehicle.
The real broker with per-certificate access rules is tests/test_proxy_recipe_foundry_broker.py. Red before V0683 83-PH:
the recipe does not exist.
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import importlib.util
import json
import pathlib
import socket
from datetime import datetime, timezone

import httpx
import pytest
import yaml

import mqtt_fake as M
import proxy_fake as F
from test_proxy_park import ParkRegistry
from theprotocol.proxy import vda5050 as V
from theprotocol.proxy.sinks.mqtt import MqttSink
from theprotocol.proxy.sources.mqtt import MqttSource

RECIPE = pathlib.Path(__file__).resolve().parent.parent / "proxy" / "recipes" / "foundry_line"
BASE = "uagv/v3/acme/agv-7"
HOOK = "registry-webhook-secret-for-the-foundry-tests"
CONTRACT = "ctr_foundry_demo"


def _fleet():
    spec = importlib.util.spec_from_file_location("recipe_foundry_fake_fleet", RECIPE / "fake" / "fake_fleet.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


FLEET = _fleet()


class Clock:
    def __init__(self):
        self.t = 1_000.0

    def __call__(self):
        return self.t


def _order(update=0, nodes=(("dock", 0), ("press-1", 2), ("press-2", 4)), order_id="o-1", actions=None, header=0):
    actions = actions or {}
    ns = [{"nodeId": n, "sequenceId": s, "released": True, "actions": actions.get(n, [])} for n, s in nodes]
    es = [{"edgeId": f"{a[0]}-{b[0]}", "sequenceId": a[1] + 1, "released": True, "actions": []}
          for a, b in zip(nodes, nodes[1:])]
    return {"headerId": header, "timestamp": "2026-12-07T18:00:00.000Z", "version": "3.0.1", "manufacturer": "acme",
            "serialNumber": "agv-7", "orderId": order_id, "orderUpdateId": update, "nodes": ns, "edges": es}


def _instant(kind, aid, header=0):
    return {"headerId": header, "timestamp": "2026-12-07T18:00:00.000Z", "version": "3.0.1", "manufacturer": "acme",
            "serialNumber": "agv-7", "actions": [{"actionId": aid, "actionType": kind, "blockingType": "NONE"}]}


def _drive(v, clock, seconds, step=0.5):
    states = []
    end = clock.t + seconds
    while clock.t < end:
        clock.t += step
        v.tick()
        states.append(v.state())
    return states


def _vehicle(clock, **kw):
    return FLEET.Vehicle("acme", "agv-7", edge_s=2.0, clock=clock, **kw)


# ── the fake vehicle keeps the protocol's rules ──────────────────────────────────────────────────────────────────────

def test_it_drives_the_released_route_runs_a_nodes_actions_there_and_stops_at_the_last_node():
    clock = Clock()
    v = _vehicle(clock)
    pick = [{"actionId": "a-pick", "actionType": "pick", "blockingType": "HARD"}]
    assert v.on_order(_order(actions={"press-1": pick}))
    first = v.state()
    assert [n["nodeId"] for n in first["nodeStates"]] == ["press-1", "press-2"]
    assert [e["sequenceId"] for e in first["edgeStates"]] == [1, 3]
    assert first["actionStates"] == [{"actionId": "a-pick", "actionType": "pick", "actionStatus": "WAITING"}]
    states = _drive(v, clock, 10)
    assert any(s["driving"] for s in states)
    last = states[-1]
    assert (last["lastNodeId"], last["lastNodeSequenceId"], last["driving"]) == ("press-2", 4, False)
    assert last["nodeStates"] == [] and last["edgeStates"] == []
    assert last["actionStates"][0]["actionStatus"] == "FINISHED"
    assert V.derive(BASE.split("/") + ["state"], last)["order_finished"]["id"] == "acme/agv-7/o-1/0"


def test_an_update_continues_from_the_decision_point_and_the_protocols_refusals_are_named():
    clock = Clock()
    v = _vehicle(clock)
    assert v.on_order(_order())
    seg2 = (("press-2", 4), ("qa", 6), ("store", 8))
    assert not v.on_order(_order(update=1, nodes=(("press-1", 2), ("qa", 6))))
    assert v.state()["errors"][0]["errorType"] == "NO_ROUTE"
    assert v.on_order(_order(update=1, nodes=seg2)), "a stitch at the last released node, while still driving"
    assert v.state()["errors"] == []
    assert not v.on_order(_order(update=1, nodes=seg2))
    assert v.state()["errors"][0]["errorType"] == "SAME_ORDER_UPDATE_ID"
    assert not v.on_order(_order(update=0))
    assert v.state()["errors"][0]["errorType"] == "OUTDATED_ORDER_UPDATE"
    assert not v.on_order(_order(order_id="o-2"))
    assert v.state()["errors"][0]["errorType"] == "ORDER_ERROR", "a new order while one runs"
    last = _drive(v, clock, 20)[-1]
    assert (last["lastNodeId"], last["orderUpdateId"]) == ("store", 1)
    assert not v.on_order(_order(order_id="o-2", update=1, nodes=(("store", 8), ("dock", 10))))
    assert v.state()["errors"][0]["errorType"] == "ORDER_ERROR", "a new order starts at 0"
    assert not v.on_order(_order(order_id="o-2"))
    assert v.state()["errors"][0]["errorType"] == "NO_ROUTE", "a new order where the vehicle does not stand"
    assert v.on_order(_order(order_id="o-2", nodes=(("store", 0), ("dock", 2))))
    bad = _order(order_id="o-3")
    del bad["edges"]
    assert not v.on_order(bad)
    assert v.state()["errors"][0]["errorType"] == "VALIDATION_FAILURE"


def test_a_cancel_stops_a_driving_vehicle_fails_its_open_actions_and_ends_the_order():
    clock = Clock()
    v = _vehicle(clock)
    drop = [{"actionId": "a-drop", "actionType": "drop", "blockingType": "HARD"}]
    assert v.on_order(_order(actions={"press-2": drop}))
    _drive(v, clock, 1)
    v.on_instant_actions(_instant("cancelOrder", "tp-park-p1"))
    running = v.state()
    assert running["instantActionStates"][-1]["actionStatus"] == "RUNNING"
    assert V.derive(BASE.split("/") + ["state"], running)["machine"]["state"] == "park_requested"
    stopped = _drive(v, clock, 1)[-1]
    assert stopped["instantActionStates"][-1]["actionStatus"] == "FINISHED"
    assert (stopped["driving"], stopped["nodeStates"], stopped["edgeStates"]) == (False, [], [])
    assert stopped["actionStates"][0]["actionStatus"] == "FAILED" and stopped["orderId"] == "o-1"
    m = V.derive(BASE.split("/") + ["state"], stopped)
    assert (m["machine"]["state"], m["machine"]["answer"]) == ("parked", "acknowledged") and "order_finished" not in m
    assert not v.on_order(_order(update=1, nodes=(("press-1", 2), ("qa", 6))))
    assert v.state()["errors"][0]["errorType"] == "ORDER_UPDATE_FOLLOWING_CANCEL"


def test_an_idle_vehicle_answers_a_cancel_with_no_order_to_cancel():
    v = _vehicle(Clock())
    v.on_instant_actions(_instant("cancelOrder", "tp-park-p2"))
    s = v.state()
    assert s["instantActionStates"] == [{"actionId": "tp-park-p2", "actionType": "cancelOrder", "actionStatus": "FAILED"}]
    assert s["errors"][0]["errorType"] == "NO_ORDER_TO_CANCEL" and s["errors"][0]["errorLevel"] == "WARNING"
    assert s["errors"][0]["errorReferences"] == [{"referenceKey": "actionId", "referenceValue": "tp-park-p2"}]
    m = V.derive(BASE.split("/") + ["state"], s)["machine"]
    assert (m["state"], m["answer"], m["answer_for"]) == ("parked", "acknowledged", "p2")


def test_the_park_action_never_stops_on_an_edge_it_finishes_the_route_it_was_released_and_then_stands():
    clock = Clock()
    v = _vehicle(clock)
    pick = [{"actionId": "a-pick", "actionType": "pick", "blockingType": "HARD"}]
    assert v.on_order(_order(actions={"press-1": pick}))
    _drive(v, clock, 1)
    v.on_instant_actions(_instant("safePark", "tp-park-p3"))
    asked = v.state()
    assert asked["driving"] and asked["instantActionStates"][-1]["actionStatus"] == "RUNNING"
    m = V.derive(BASE.split("/") + ["state"], asked)["machine"]
    assert (m["state"], m["answer"], m["answer_for"]) == ("park_requested", "acknowledged", "p3")
    states = _drive(v, clock, 10)
    still = [s for s in states if s["instantActionStates"][-1]["actionStatus"] == "RUNNING"]
    assert still and all(s["driving"] or s["nodeStates"] for s in still), "FINISHED only once it stands at the end"
    last = states[-1]
    assert (last["lastNodeId"], last["driving"], last["nodeStates"]) == ("press-2", False, [])
    assert last["instantActionStates"][-1]["actionStatus"] == "FINISHED"
    assert last["actionStates"][0]["actionStatus"] == "FINISHED" and v.cancelled == ""
    d = V.derive(BASE.split("/") + ["state"], last)
    assert d["machine"]["state"] == "parked" and d["order_finished"]["id"] == "acme/agv-7/o-1/0"
    idle = _vehicle(Clock())
    idle.on_instant_actions(_instant("safePark", "tp-park-p4"))
    assert idle.state()["instantActionStates"][-1]["actionStatus"] == "FINISHED"
    assert V.derive(BASE.split("/") + ["state"], idle.state())["machine"]["state"] == "parked"
    other = _vehicle(Clock(), park_action="siteRest")
    other.on_instant_actions(_instant("safePark", "tp-park-p5"))
    assert other.state()["instantActionStates"][-1]["actionStatus"] == "FAILED", "an action the vehicle does not know"


def test_a_pause_holds_the_vehicle_on_its_edge_and_a_resume_drives_the_rest():
    clock = Clock()
    v = _vehicle(clock)
    assert v.on_order(_order())
    _drive(v, clock, 1)
    v.on_instant_actions(_instant("startPause", "p-1"))
    held = _drive(v, clock, 10)
    assert all(s["paused"] and not s["driving"] for s in held)
    assert held[-1]["lastNodeId"] == "dock"
    v.on_instant_actions(_instant("stopPause", "p-2"))
    moved = _drive(v, clock, 2.0)       # it resumes at the first tick: the rest (1.5 s) ends at the fourth, a whole edge would not
    assert moved[-1]["lastNodeId"] == "press-1", "the rest of the first edge, not a whole one again"


def test_a_fatal_fault_stops_it_a_hash_is_reported_and_every_message_passes_its_schema():
    clock = Clock()
    v = _vehicle(clock)
    assert v.on_order(_order())
    _drive(v, clock, 1)
    v.fault("FATAL", "driveFault")
    v.report_hash("weights", "cd" * 32)
    held = _drive(v, clock, 6)
    assert not any(s["driving"] for s in held) and held[-1]["lastNodeId"] == "dock"
    d = V.derive(BASE.split("/") + ["state"], held[-1])
    assert d["fatal"][0]["error_type"] == "driveFault" and d["hashes"] == {"weights": "cd" * 32}
    v.clear()
    assert _drive(v, clock, 2.0)[-1]["lastNodeId"] == "press-1", "it drives the rest of its edge once cleared"
    for c in ("ONLINE", "CONNECTION_BROKEN", "OFFLINE"):
        assert V.problems("connection", v.connection(c)) == []
    with pytest.raises(ValueError):
        v.report_hash("firmware", "00")


# ── the recipe through the runtime, against the in-process broker ───────────────────────────────────────────────────

class FoundryRegistry(ParkRegistry):
    """The park tests' registry, taking a contract milestone's submission (the provider's deliverable) as well, in order as
    the real one does (contracts_v2.submit_as: 409 "Milestones release in order" for any milestone but the lowest pending
    one; a milestone already delivered is refused the same way) and answering the contract's read with its milestones."""

    def __init__(self, milestones: int = 2, away: int = 0, **kw):
        super().__init__(**kw)
        self.submissions: list = []
        self.milestone_status = {s: "pending" for s in range(1, milestones + 1)}
        self.milestone_deliverable: dict = {}
        self.away = away          # the next submissions answer 503, as a registry that cannot be reached yet does
        self.attempts: list = []  # every submission that got an answer: (seq, status), in the order they came

    def handle(self, request: httpx.Request) -> httpx.Response:
        parts = request.url.path.split("/")
        if request.method == "GET" and parts[1:5] == ["api", "v1", "contracts", "v2"] and len(parts) == 6:
            if not self._authorized(request):
                return httpx.Response(401, json={"detail": "Could not validate credentials"})
            return httpx.Response(200, json={"id": parts[5], "status": "in_progress", "milestones": [
                {"seq": s, "status": v, "deliverable": self.milestone_deliverable.get(s)}
                for s, v in self.milestone_status.items()]})
        if request.method == "POST" and parts[1:5] == ["api", "v1", "contracts", "v2"] and parts[-1] == "submit":
            self.calls.append({"method": "POST", "path": request.url.path, "key": request.headers.get("idempotency-key"),
                               "auth": ""})
            if not self._authorized(request):
                return httpx.Response(401, json={"detail": "Could not validate credentials"})
            if self.status != "active":
                return self._held(request.url.path)
            seq = int(parts[7])
            if self.away > 0:
                self.away -= 1
                self.attempts.append((seq, 503))
                return httpx.Response(503, json={"detail": "away"})
            lowest = min((s for s, v in self.milestone_status.items() if v == "pending"), default=None)
            if lowest != seq:
                self.attempts.append((seq, 409))
                return httpx.Response(409, json={"detail": f"Milestones release in order \u2014 next submittable is {lowest}"})
            body = json.loads(request.content)
            self.milestone_status[seq] = "submitted"
            self.milestone_deliverable[seq] = body.get("deliverable")
            self.submissions.append((parts[5], seq, request.headers.get("idempotency-key"), body))
            self.attempts.append((seq, 200))
            return httpx.Response(200, json={"ok": True})
        return super().handle(request)


@pytest.fixture
def broker(monkeypatch):
    b = M.FakeBroker()
    monkeypatch.setattr(MqttSink, "link_factory", staticmethod(b.pub_link))
    monkeypatch.setattr(MqttSource, "link_factory", staticmethod(b.link))
    return b


def _port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _recipe(tmp_path, port):
    """The recipe as written, pointed at the fakes: its identity, a local receiver, a local evidence folder, its
    provider DID the test agent's. Nothing else changes."""
    from theprotocol.proxy.evidence import keygen
    doc = yaml.safe_load((RECIPE / "proxy.yaml").read_text())
    base = F.spec_doc(tmp_path)
    doc["registry"], doc["identity"], doc["state"] = base["registry"], dict(base["identity"]), str(tmp_path / "state.db")
    for k in ("client_id", "client_secret"):
        doc["identity"][k] = doc["identity"][k].replace("file:.env.secret", f"file:{tmp_path}/.env.secret")
    (tmp_path / "hook.txt").write_text(HOOK)
    keygen(str(tmp_path / "evidence.pem"))
    doc["sources"]["events"]["config"].update(listen=f"127.0.0.1:{port}", secret=f"file:{tmp_path}/hook.txt")
    doc["sinks"]["fleet"]["config"].update(puback_timeout_s=0.3, connect_timeout_s=0.3)
    doc["sinks"]["evidence"]["config"].update(dir=str(tmp_path / "export"), signing_key=f"file:{tmp_path}/evidence.pem")
    for m in doc["mappings"]:
        for cond in (m.get("when") or {}).get("all", []):
            if cond.get("path") == "$.payload.provider_did":
                cond["equals"] = F.DID
    doc["service"] = {**doc["service"], "enabled": False}
    doc["service"].pop("listen")
    doc["retry"] = {"first_s": 0.01, "max_s": 0.05, "attempts": 4}
    return doc


def _delivery(i, event, data):
    doc = {"id": f"dlv-{i}", "event": event, "agent_did": F.DID, "timestamp": datetime.now(timezone.utc).isoformat(),
           "data": data}
    body = json.dumps(doc, sort_keys=True)
    return body, hmac.new(HOOK.encode(), body.encode(), hashlib.sha256).hexdigest()


async def _post(port, i, event, data):
    body, sig = _delivery(i, event, data)
    async with httpx.AsyncClient() as http:
        r = await http.post(f"http://127.0.0.1:{port}/in/theprotocol", content=body.encode(),
                            headers={"Content-Type": "application/json", "X-TheProtocol-Signature": sig})
    assert r.status_code == 202, r.text


async def _until(cond, timeout=8.0, what="the condition"):
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while not cond():
        if loop.time() > end:
            raise AssertionError(f"timed out waiting for {what}")
        await asyncio.sleep(0.01)


class Plant:
    """The fake vehicle on the in-process broker: it takes what the proxy publishes on its order and instantActions
    topics, moves on, and publishes its state on every change and every heartbeat (a repeated state message)."""

    def __init__(self, broker, edge_s=0.05):
        self.broker = broker
        self.v = FLEET.Vehicle("acme", "agv-7", edge_s=edge_s)
        self.seen = 0
        self.task = None
        self.said: list = []                    # (topic name, message) of what the vehicle published

    def _say(self, name, doc, **kw):
        self.said.append((name, doc))
        self.broker.publish(f"{BASE}/{name}", json.dumps(doc), **kw)

    def sent(self, name):
        return [json.loads(p[2]) for p in self.broker.published if p[1] == f"{BASE}/{name}"]

    async def _run(self):
        beat = 0
        while True:
            for (_, topic, payload, *_rest) in self.broker.published[self.seen:]:
                if topic == f"{BASE}/order":
                    self.v.on_order(json.loads(payload))
                elif topic == f"{BASE}/instantActions":
                    self.v.on_instant_actions(json.loads(payload))
            self.seen = len(self.broker.published)
            self.v.tick()
            beat += 1
            if self.v.changed or beat % 5 == 0:
                self._say("state", self.v.state(), qos=0)
            await asyncio.sleep(0.01)

    def start(self):
        self._say("connection", self.v.connection("ONLINE"), retain=True)
        self.task = asyncio.ensure_future(self._run())

    async def stop(self):
        self.task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self.task


@contextlib.asynccontextmanager
async def _running(tmp_path, reg, broker, port):
    from theprotocol.proxy.runtime import Proxy
    from theprotocol.proxy.spec import parse
    p = Proxy(parse(_recipe(tmp_path, port), base=RECIPE), transport=reg.transport, service=False, poll_s=0.01,
              report_every_s=0.05, park_repeat_s=60.0)
    p.report_floor_s = 0.02
    stop = asyncio.Event()
    task = asyncio.ensure_future(p.run(stop=stop))
    try:
        await _until(lambda: p.targets["fleet"].control_connected(), what="the control lane")
        yield p
    finally:
        stop.set()
        await asyncio.wait_for(task, 20)
        p.close()


def _evidence(tmp_path):
    """The evidence lines' events: a vehicle record's event_type is its mapping's name, its data the mapped fields."""
    out = []
    for f in sorted((tmp_path / "export").glob("evidence-*.jsonl")):
        out.extend(json.loads(ln)["event"] for ln in f.read_text().splitlines())
    return out


async def test_escrow_releases_a_segment_the_finished_order_is_the_milestones_evidence_once_and_payment_the_next(
        broker, tmp_path):
    reg, port = FoundryRegistry(), _port()
    plant = Plant(broker)
    async with _running(tmp_path, reg, broker, port):
        plant.start()
        try:
            await _post(port, 1, "contract.agreed", {"contract_id": CONTRACT, "status": "agreed",
                                                     "provider_did": F.DID, "client_did": "did:theprotocol:test:client"})
            await _until(lambda: len(reg.submissions) == 1, what="milestone 1's evidence")
            await asyncio.sleep(0.3)            # the finished order shows in many more state messages
            assert len(reg.submissions) == 1, "the finished order was delivered more than once"
            await _post(port, 2, "contract.milestone_released", {"contract_id": CONTRACT, "seq": 1, "completed": False,
                                                                 "provider_did": F.DID})
            await _until(lambda: len(reg.submissions) == 2, what="milestone 2's evidence")
            await _post(port, 3, "contract.milestone_released", {"contract_id": CONTRACT, "seq": 2, "completed": True,
                                                                 "provider_did": F.DID})
            await asyncio.sleep(0.3)
        finally:
            await plant.stop()
    assert [(c, s) for c, s, _k, _b in reg.submissions] == [(CONTRACT, 1), (CONTRACT, 2)]
    first = reg.submissions[0][3]["deliverable"]
    assert first["evidence"]["last_node"] == "press-2" and first["evidence"]["order_update"] == 0
    assert first["evidence"]["vehicle"] == {"manufacturer": "acme", "serial_number": "agv-7"}
    assert reg.submissions[0][2] == first["record"] != reg.submissions[1][2]
    orders = plant.sent("order")
    assert [(o["orderId"], o["orderUpdateId"], o["headerId"]) for o in orders] == [(CONTRACT, 0, 0), (CONTRACT, 1, 1)]
    assert all(V.problems("order", o) == [] for o in orders)
    assert orders[1]["nodes"][0] == {"nodeId": "press-2", "sequenceId": 4, "released": True, "actions": []}
    assert plant.v.last_node == "store" and plant.v.order_errors == []


async def test_a_suspension_mid_segment_sends_no_cancel_the_vehicle_ends_its_route_and_stands(broker, tmp_path):
    """The agent held while the vehicle drives its first segment: no new route, the park request (the site's action,
    never cancelOrder) acknowledged while it still drives, the vehicle ends the route it was released and stands, and
    that reads parked; the link never drops, and the finished segment is no submission while the agent is held."""
    reg, port = FoundryRegistry(), _port()
    plant = Plant(broker, edge_s=0.4)
    async with _running(tmp_path, reg, broker, port) as p:
        plant.start()
        try:
            await _post(port, 1, "contract.agreed", {"contract_id": CONTRACT, "status": "agreed",
                                                     "provider_did": F.DID, "client_did": "did:theprotocol:test:client"})
            await _until(lambda: plant.v.driving, what="the vehicle driving its first edge")
            links = [(link, link.epoch) for link in broker.links]
            reg.status = "suspended"
            await _until(lambda: plant.sent("instantActions"), what="the park request")
            await _until(lambda: p.park.get("machine", {}).get("state") == "parked", what="the vehicle parked")
            await asyncio.sleep(0.3)
            assert all(link.connected and link.epoch == e for link, e in links), "the proxy's links never dropped"
            assert len(broker.links) == len(links)
        finally:
            await plant.stop()
    requests = plant.sent("instantActions")
    assert all(V.problems("instantActions", r) == [] for r in requests)
    kinds = {a["actionType"] for r in requests for a in r["actions"]}
    assert kinds == {"safePark"}, kinds
    assert all(a["actionId"].startswith("tp-park-") for r in requests for a in r["actions"])
    states = [d for n, d in plant.said if n == "state"]
    running = [s for s in states if any(a["actionType"] == "safePark" and a["actionStatus"] == "RUNNING"
                                        for a in s["instantActionStates"])]
    assert any(s["driving"] for s in running), "acknowledged while it still drove"
    assert (plant.v.last_node, plant.v.driving, plant.v.nodes, plant.v.cancelled) == ("press-2", False, [], "")
    assert plant.v.actions[0]["actionStatus"] == "FINISHED", "the route's own actions ran to the end"
    assert [o["orderUpdateId"] for o in plant.sent("order")] == [0], "no new route while held"
    assert reg.submissions == [], "the agent is held: the registry takes no submission"
    assert [d["connectionState"] for n, d in plant.said if n == "connection"] == ["ONLINE"]


async def test_a_lost_link_a_fatal_error_and_a_message_its_schema_refuses_go_into_the_evidence(broker, tmp_path):
    reg, port = FoundryRegistry(), _port()
    plant = Plant(broker)
    async with _running(tmp_path, reg, broker, port):
        plant.start()
        try:
            plant.v.fault("FATAL", "driveFault")
            await asyncio.sleep(0.2)
            broker.publish(f"{BASE}/state", json.dumps({"headerId": 1}), qos=0)
            broker.publish(f"{BASE}/connection", json.dumps(plant.v.connection("CONNECTION_BROKEN")), retain=True)
            await _until(lambda: _kinds(tmp_path) >= {"vehicle-fatal", "vehicle-offline", "vehicle-refused"},
                         what="the three lines of evidence")
        finally:
            await plant.stop()
    lines = {e["event_type"]: e["data"] for e in _evidence(tmp_path)}
    assert lines["vehicle-offline"]["connection"] == "CONNECTION_BROKEN"
    assert lines["vehicle-fatal"]["fatal"][0]["error_type"] == "driveFault"
    assert "required property" in lines["vehicle-refused"]["why"]


def _kinds(tmp_path):
    return {e.get("event_type") for e in _evidence(tmp_path)}
