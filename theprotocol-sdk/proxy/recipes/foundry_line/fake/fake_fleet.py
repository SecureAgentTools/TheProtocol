"""FOUNDRY LINE's fake fleet: vehicles that speak VDA 5050 3.0.1 over MQTT, for trying the recipe without a plant.

Each vehicle publishes `state` (on every change, and every --state-every-s) and `connection` (ONLINE, retained, at
connect; its Last Will CONNECTION_BROKEN, retained; OFFLINE when it stops), and takes `order` and `instantActions`:

* an order: a new orderId starts at orderUpdateId 0 on the node the vehicle stands on, and only while it is idle; an
  update of the same order continues from the decision point (its first node is the last released node, same
  sequenceId). An update older than the one it holds, a repeat of it, or one after a cancelOrder is refused with the
  protocol's error (OUTDATED_ORDER_UPDATE, SAME_ORDER_UPDATE_ID, ORDER_UPDATE_FOLLOWING_CANCEL); a message its pinned
  schema refuses with VALIDATION_FAILURE. The vehicle drives the released edges one by one (--edge-s each), runs a
  node's actions when it reaches the node, and stops at the last released node.
* cancelOrder: it stops at once (a freely navigating vehicle), its order's open actions FAILED, the cancel FINISHED
  once stopped, the order's id kept; an idle vehicle answers FAILED with the error NO_ORDER_TO_CANCEL (WARNING).
* startPause and stopPause: paused true or false, the action FINISHED.
* safePark (--park-action; the site names it, VDA 5050 6.2.3 lets a manufacturer define an action no predefined one
  covers): it never stops on an edge; it drives to the end of the route it was released, the action RUNNING, and is
  FINISHED once it stands there with no route left (at once when it is idle). The recipe's park request.

What a test or a demo tells it (the commands on stdin, one per line): `fault <serial> [LEVEL] [errorType]`, `clear
<serial>`, `lose <serial>` (the link drops without a goodbye: the broker sends the Last Will), `hash <serial>
software|weights <sha256>` (reported in `information`, infoType tp.software_sha256 or tp.weights_sha256), `quit`.

    python3 fake_fleet.py --host broker.plant.local --port 8883 --ca plant-ca.pem --cert fleet.pem --key fleet.key \\
        --manufacturer acme --serial agv-7 --serial agv-8

The Vehicle class is the whole behaviour and does no I/O: the recipe's tests drive it against the in-process broker.
Every message it sends and takes is checked against VDA 5050's own schemas (theprotocol.proxy.vda5050, pinned).
"""
from __future__ import annotations

import argparse
import copy
import json
import queue
import sys
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from theprotocol.proxy import vda5050 as V

VERSION = V.VERSION
START_NODE = "dock"
PARK_ACTION = "safePark"


def _iso(t: float) -> str:
    d = datetime.fromtimestamp(t, timezone.utc)
    return d.strftime("%Y-%m-%dT%H:%M:%S.") + f"{d.microsecond // 1000:03d}Z"


class Vehicle:
    """One vehicle's VDA 5050 behaviour, without I/O: feed it messages and time, read its messages."""

    def __init__(self, manufacturer: str, serial: str, *, at: str = START_NODE, interface: str = "uagv",
                 major: str = "v3", edge_s: float = 2.0, clock: Callable[[], float] = time.time,
                 park_action: str = PARK_ACTION):
        self.manufacturer, self.serial = manufacturer, serial
        self.park_action = park_action
        self.base = f"{interface}/{major}/{manufacturer}/{serial}"
        self.edge_s = float(edge_s)
        self.clock = clock
        self.order_id, self.update_id = "", 0
        self.last_node, self.last_seq = at, 0
        self.nodes: List[Dict[str, Any]] = []        # the released nodes still to reach
        self.edges: List[Dict[str, Any]] = []        # the released edges still to drive
        self.node_actions: Dict[Tuple[str, int], List[Dict[str, Any]]] = {}
        self.actions: List[Dict[str, Any]] = []      # actionStates
        self.instant: List[Dict[str, Any]] = []      # instantActionStates
        self.errors: List[Dict[str, Any]] = []
        self.order_errors: List[Dict[str, Any]] = []  # the errors of a refused order (until an order is taken)
        self.info: Dict[str, str] = {}
        self.driving = False
        self.paused = False
        self.cancelled = ""                          # the order a cancelOrder ended
        self.arrive_at: Optional[float] = None
        self.left_s: Optional[float] = None          # the rest of an edge while paused
        self.pending_cancel: Optional[Dict[str, Any]] = None
        self.pending_park: Optional[Dict[str, Any]] = None
        self.headers: Dict[str, int] = {}
        self.changed = True

    # ── the topics ───────────────────────────────────────────────────────────────────────────────────────────────

    def topic(self, name: str) -> str:
        return f"{self.base}/{name}"

    def _header(self, name: str) -> Dict[str, Any]:
        n = self.headers.get(name, 0)
        self.headers[name] = n + 1
        return {"headerId": n, "timestamp": _iso(self.clock()), "version": VERSION, "manufacturer": self.manufacturer,
                "serialNumber": self.serial}

    # ── what it says ─────────────────────────────────────────────────────────────────────────────────────────────

    def state(self) -> Dict[str, Any]:
        """The next `state` message (checked against the pinned schema)."""
        info = [{"infoType": f"tp.{k}_sha256", "infoLevel": "INFO", "infoDescriptor": v} for k, v in sorted(self.info.items())]
        msg = {**self._header("state"), "orderId": self.order_id, "orderUpdateId": self.update_id,
               "lastNodeId": self.last_node, "lastNodeSequenceId": self.last_seq,
               "nodeStates": [{"nodeId": n["nodeId"], "sequenceId": n["sequenceId"], "released": True} for n in self.nodes],
               "edgeStates": [{"edgeId": e["edgeId"], "sequenceId": e["sequenceId"], "released": True} for e in self.edges],
               "driving": self.driving, "paused": self.paused,
               "actionStates": copy.deepcopy(self.actions), "instantActionStates": copy.deepcopy(self.instant),
               "powerSupply": {"stateOfCharge": 87.5, "charging": False}, "operatingMode": "AUTOMATIC",
               "errors": copy.deepcopy(self.errors + self.order_errors),
               "safetyState": {"activeEmergencyStop": "NONE", "fieldViolation": False}, "information": info}
        found = V.problems("state", msg)
        if found:
            raise AssertionError(f"the fake vehicle made a state message its schema refuses: {found[0]}")
        self.changed = False
        return msg

    def connection(self, state: str) -> Dict[str, Any]:
        msg = {**self._header("connection"), "connectionState": state}
        found = V.problems("connection", msg)
        if found:
            raise AssertionError(f"the fake vehicle made a connection message its schema refuses: {found[0]}")
        return msg

    # ── what it takes ────────────────────────────────────────────────────────────────────────────────────────────

    def _refuse_order(self, error_type: str, msg: Any, why: str) -> None:
        refs = []
        if isinstance(msg, dict):
            refs = [{"referenceKey": k, "referenceValue": str(msg[f])} for k, f in
                    (("orderId", "orderId"), ("orderUpdateId", "orderUpdateId"), ("headerId", "headerId")) if f in msg]
        self.order_errors = [{"errorType": error_type, "errorLevel": "WARNING", "errorReferences": refs,
                              "errorDescription": why}]
        self.changed = True

    def _decision_point(self) -> Tuple[str, int]:
        if self.nodes:
            return self.nodes[-1]["nodeId"], self.nodes[-1]["sequenceId"]
        return self.last_node, self.last_seq

    def _idle(self) -> bool:
        return not self.nodes and not self.edges and not self.driving

    def _take_route(self, msg: Dict[str, Any], *, first_reached: bool) -> None:
        nodes = sorted(msg["nodes"], key=lambda n: n["sequenceId"])
        edges = sorted(msg["edges"], key=lambda e: e["sequenceId"])
        for n in nodes[1:]:
            if not n["released"]:
                break
            self.nodes.append(n)
            self.node_actions[(n["nodeId"], n["sequenceId"])] = n["actions"]
            self.actions.extend({"actionId": a["actionId"], "actionType": a["actionType"], "actionStatus": "WAITING"}
                                for a in n["actions"])
        released = {n["sequenceId"] for n in self.nodes}
        self.edges.extend(e for e in edges if e["released"] and e["sequenceId"] + 1 in released)
        if first_reached:
            first = nodes[0]
            self.last_node, self.last_seq = first["nodeId"], first["sequenceId"]
            self.actions.extend({"actionId": a["actionId"], "actionType": a["actionType"], "actionStatus": "FINISHED"}
                                for a in first["actions"])

    def on_order(self, msg: Any) -> bool:
        """Take an order or an order update; False (and the protocol's error in the state) when it is refused."""
        found = V.problems("order", msg) if isinstance(msg, dict) else ["the message is not a JSON object"]
        if found:
            self._refuse_order("VALIDATION_FAILURE", msg, found[0])
            return False
        if (msg["manufacturer"], msg["serialNumber"]) != (self.manufacturer, self.serial):
            self._refuse_order("VALIDATION_FAILURE", msg, "the order names another vehicle")
            return False
        first = sorted(msg["nodes"], key=lambda n: n["sequenceId"])
        if not first:
            self._refuse_order("VALIDATION_FAILURE", msg, "an order without nodes")
            return False
        start = (first[0]["nodeId"], first[0]["sequenceId"])
        if msg["orderId"] != self.order_id:
            if not self._idle():
                self._refuse_order("ORDER_ERROR", msg, "a new order while the vehicle still runs one")
                return False
            if msg["orderUpdateId"] != 0:
                self._refuse_order("ORDER_ERROR", msg, "a new order starts at orderUpdateId 0")
                return False
            if start[0] != self.last_node:
                self._refuse_order("NO_ROUTE", msg, "the order does not start where the vehicle stands")
                return False
            self.order_id, self.update_id, self.cancelled = msg["orderId"], 0, ""
            self.actions, self.node_actions = [], {}
            self.order_errors = []
            self._take_route(msg, first_reached=True)
            self.changed = True
            return True
        if self.cancelled == msg["orderId"]:
            self._refuse_order("ORDER_UPDATE_FOLLOWING_CANCEL", msg, "this order was canceled")
            return False
        if msg["orderUpdateId"] < self.update_id:
            self._refuse_order("OUTDATED_ORDER_UPDATE", msg, "an older update of the order")
            return False
        if msg["orderUpdateId"] == self.update_id:
            self._refuse_order("SAME_ORDER_UPDATE_ID", msg, "this update is already on the vehicle")
            return False
        if start != self._decision_point():
            self._refuse_order("NO_ROUTE", msg, "the update does not start at the decision point")
            return False
        self.update_id = msg["orderUpdateId"]
        self.order_errors = []
        self._take_route(msg, first_reached=False)
        self.changed = True
        return True

    def on_instant_actions(self, msg: Any) -> None:
        found = V.problems("instantActions", msg) if isinstance(msg, dict) else ["the message is not a JSON object"]
        if found:
            self._refuse_order("VALIDATION_FAILURE", msg, found[0])
            return
        for a in msg["actions"]:
            entry = {"actionId": a["actionId"], "actionType": a["actionType"], "actionStatus": "WAITING"}
            self.instant.append(entry)
            kind = a["actionType"]
            if kind == "cancelOrder":
                if self._idle() or not self.order_id:
                    entry["actionStatus"] = "FAILED"
                    self.errors.append({"errorType": V.NO_ORDER_TO_CANCEL, "errorLevel": "WARNING",
                                        "errorReferences": [{"referenceKey": "actionId", "referenceValue": a["actionId"]}],
                                        "errorDescription": "no order to cancel"})
                else:
                    entry["actionStatus"] = "RUNNING"
                    self.pending_cancel = entry
            elif kind == "startPause":
                if not self.paused and self.driving and self.arrive_at is not None:
                    self.left_s = max(0.0, self.arrive_at - self.clock())
                    self.arrive_at = None
                self.paused, self.driving = True, False
                entry["actionStatus"] = "FINISHED"
            elif kind == "stopPause":
                self.paused = False
                entry["actionStatus"] = "FINISHED"
            elif kind == self.park_action:
                if self.nodes or self.driving:
                    entry["actionStatus"] = "RUNNING"
                    self.pending_park = entry
                else:
                    entry["actionStatus"] = "FINISHED"
            elif kind == "clearInstantActions":
                self.instant = [x for x in self.instant if x["actionStatus"] not in V.ACTION_DONE]
            else:
                entry["actionStatus"] = "FAILED"
        self.changed = True

    # ── what a test or a demo tells it ───────────────────────────────────────────────────────────────────────────

    def fault(self, level: str = "FATAL", error_type: str = "hardwareFault") -> None:
        self.errors.append({"errorType": error_type, "errorLevel": level, "errorReferences": [],
                            "errorDescription": "injected by the fake fleet"})
        if level == "FATAL" and self.driving:
            self.left_s = max(0.0, (self.arrive_at or self.clock()) - self.clock())
            self.arrive_at, self.driving = None, False
        self.changed = True

    def clear(self) -> None:
        self.errors = [e for e in self.errors if e["errorType"] == V.NO_ORDER_TO_CANCEL]
        self.changed = True

    def report_hash(self, what: str, sha256: str) -> None:
        if what not in ("software", "weights"):
            raise ValueError("a hash is software or weights")
        self.info[what] = sha256
        self.changed = True

    # ── time ─────────────────────────────────────────────────────────────────────────────────────────────────────

    def _fatal(self) -> bool:
        return any(e["errorLevel"] == "FATAL" for e in self.errors)

    def _arrive(self) -> None:
        edge = self.edges.pop(0)
        node = self.nodes.pop(0)
        assert edge["sequenceId"] + 1 == node["sequenceId"]
        self.last_node, self.last_seq = node["nodeId"], node["sequenceId"]
        ids = {a["actionId"] for a in self.node_actions.pop((node["nodeId"], node["sequenceId"]), [])}
        for a in self.actions:
            if a["actionId"] in ids and a["actionStatus"] == "WAITING":
                a["actionStatus"] = "FINISHED"
        self.driving, self.arrive_at = False, None

    def tick(self, now: Optional[float] = None) -> None:
        """Move on to `now`: a cancel stops the vehicle; it arrives at the end of an edge, and starts the next one."""
        now = self.clock() if now is None else now
        if self.pending_cancel is not None:
            self.driving, self.arrive_at, self.left_s = False, None, None
            self.nodes, self.edges, self.node_actions = [], [], {}
            for a in self.actions:
                if a["actionStatus"] not in V.ACTION_DONE:
                    a["actionStatus"] = "FAILED"
            self.pending_cancel["actionStatus"] = "FINISHED"
            self.pending_cancel, self.cancelled = None, self.order_id
            self.changed = True
            return
        if self.driving and self.arrive_at is not None and now >= self.arrive_at:
            self._arrive()
            self.changed = True
        if not self.driving and self.edges and self.nodes and not self.paused and not self._fatal():
            self.driving = True
            self.arrive_at = now + (self.left_s if self.left_s is not None else self.edge_s)
            self.left_s = None
            self.changed = True
        if self.pending_park is not None and not self.driving and not self.nodes:
            self.pending_park["actionStatus"] = "FINISHED"
            self.pending_park = None
            self.changed = True


# ── the runner: paho against a real broker ───────────────────────────────────────────────────────────────────────────

def _client(v: Vehicle, args: Any, inbox: "queue.Queue") -> Any:
    import paho.mqtt.client as mqtt
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"fake-{v.serial}", protocol=mqtt.MQTTv5)
    will = json.dumps(v.connection("CONNECTION_BROKEN"))
    c.will_set(v.topic("connection"), will, qos=1, retain=True)
    if args.ca:
        c.tls_set(ca_certs=args.ca, certfile=args.cert, keyfile=args.key)

    def on_connect(client, userdata, flags, reason, props=None):
        client.publish(v.topic("connection"), json.dumps(v.connection("ONLINE")), qos=1, retain=True)
        client.subscribe([(v.topic("order"), 1), (v.topic("instantActions"), 1)])
        v.changed = True

    def on_message(client, userdata, m):
        try:
            doc = json.loads(m.payload.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            doc = None
        inbox.put((v, m.topic.rsplit("/", 1)[-1], doc))

    c.on_connect, c.on_message = on_connect, on_message
    c.connect(args.host, args.port, keepalive=args.keepalive)
    c.loop_start()
    return c


def _commands(fleet: Dict[str, Tuple[Vehicle, Any]], out: "queue.Queue") -> None:
    for line in sys.stdin:
        out.put(line.split())
    out.put(["quit"])


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--host", required=True)
    ap.add_argument("--port", type=int, default=1883)
    ap.add_argument("--ca")
    ap.add_argument("--cert")
    ap.add_argument("--key")
    ap.add_argument("--manufacturer", default="acme")
    ap.add_argument("--serial", action="append", required=True, help="one vehicle (give it again for more)")
    ap.add_argument("--edge-s", type=float, default=2.0)
    ap.add_argument("--park-action", default=PARK_ACTION, help="the instant action the site names for a park request")
    ap.add_argument("--state-every-s", type=float, default=5.0)
    ap.add_argument("--keepalive", type=int, default=5, help="seconds: the broker sends the Last Will after 1.5 x this")
    args = ap.parse_args(argv)
    inbox: "queue.Queue" = queue.Queue()
    cmds: "queue.Queue" = queue.Queue()
    fleet: Dict[str, Tuple[Vehicle, Any]] = {}
    for serial in args.serial:
        v = Vehicle(args.manufacturer, serial, edge_s=args.edge_s, park_action=args.park_action)
        fleet[serial] = (v, _client(v, args, inbox))
    threading.Thread(target=_commands, args=(fleet, cmds), daemon=True).start()
    last = {s: 0.0 for s in fleet}
    while True:
        while not inbox.empty():
            v, kind, doc = inbox.get()
            if kind == "order":
                v.on_order(doc)
            elif kind == "instantActions":
                v.on_instant_actions(doc)
        while not cmds.empty():
            cmd = cmds.get()
            if not cmd:
                continue
            if cmd[0] == "quit":
                for v, c in fleet.values():
                    c.publish(v.topic("connection"), json.dumps(v.connection("OFFLINE")), qos=1, retain=True).wait_for_publish(5)
                    c.disconnect()
                    c.loop_stop()
                return 0
            v, c = fleet.get(cmd[1], (None, None)) if len(cmd) > 1 else (None, None)
            if v is None:
                print(f"unknown vehicle: {' '.join(cmd)}", file=sys.stderr)
            elif cmd[0] == "fault":
                v.fault(*(cmd[2:4] or ["FATAL"]))
            elif cmd[0] == "clear":
                v.clear()
            elif cmd[0] == "hash" and len(cmd) == 4:
                v.report_hash(cmd[2], cmd[3])
            elif cmd[0] == "lose":
                c._sock_close()        # the link drops without a DISCONNECT: the broker sends the Last Will
            else:
                print(f"unknown command: {' '.join(cmd)}", file=sys.stderr)
        now = time.time()
        for serial, (v, c) in fleet.items():
            v.tick(now)
            if v.changed or now - last[serial] >= args.state_every_s:
                c.publish(v.topic("state"), json.dumps(v.state()), qos=0)
                last[serial] = now
        time.sleep(0.05)


if __name__ == "__main__":
    sys.exit(main())
