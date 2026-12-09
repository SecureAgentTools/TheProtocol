"""V0683 83-PH (M2): VDA 5050 3.0.1 in the proxy: the protocol's own schemas, pinned, and the `vda5050` source, which
reads one vehicle's `state` and `connection` messages into the words the proxy acts on (the machine's state for the park
loop, an order finished, the FATAL errors, the connection, a refusal).

Red before V0683 83-PH: theprotocol.proxy.vda5050 and the vda5050 source do not exist.
"""
from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import os
import pathlib
import shutil
import zipfile

import pytest

import mqtt_fake as M
from theprotocol.proxy import vda5050 as V
from theprotocol.proxy.plugins import PluginError, available, load
from theprotocol.proxy.sources.vda5050 import Vda5050Source
from theprotocol.proxy.testing import FakeContext, check_class

LEVELS = ["uagv", "v3", "acme", "agv-7", "state"]
CONN = ["uagv", "v3", "acme", "agv-7", "connection"]
RECIPE = pathlib.Path(__file__).resolve().parent.parent / "proxy" / "recipes" / "foundry_line"


def _state(**over):
    msg = {"headerId": 3, "timestamp": "2026-12-07T18:00:00.000Z", "version": "3.0.1", "manufacturer": "acme",
           "serialNumber": "agv-7", "orderId": "", "orderUpdateId": 0, "lastNodeId": "dock", "lastNodeSequenceId": 0,
           "nodeStates": [], "edgeStates": [], "driving": False, "actionStates": [], "instantActionStates": [],
           "powerSupply": {"stateOfCharge": 80.0, "charging": False}, "operatingMode": "AUTOMATIC", "errors": [],
           "safetyState": {"activeEmergencyStop": "NONE", "fieldViolation": False}}
    msg.update(over)
    return msg


def _conn(state):
    return {"headerId": 1, "timestamp": "2026-12-07T18:00:00.000Z", "version": "3.0.1", "manufacturer": "acme",
            "serialNumber": "agv-7", "connectionState": state}


def _park(status, kind="cancelOrder", aid="tp-park-p1"):
    return {"actionId": aid, "actionType": kind, "actionStatus": status}


def _route():
    return {"nodeStates": [{"nodeId": "press-2", "sequenceId": 4, "released": True}],
            "edgeStates": [{"edgeId": "e", "sequenceId": 3, "released": True}]}


# ── the schemas ──────────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("topic", sorted(V.SCHEMA_SHA256))
def test_each_schema_is_the_pinned_file_and_a_draft_2020_12_schema(topic):
    raw = V.schema_path(topic).read_bytes()
    assert hashlib.sha256(raw).hexdigest() == V.SCHEMA_SHA256[topic]
    assert V.schema(topic)["$schema"].startswith("https://json-schema.org/draft/2020-12")
    licence = (V.SCHEMA_DIR / "LICENSE.txt").read_text()
    assert licence.startswith("Copyright 2026 Verband der Automobilindustrie") and "Permission is hereby granted" in licence


def test_a_schema_file_that_is_not_the_pinned_one_is_refused_when_it_is_loaded(tmp_path, monkeypatch):
    shutil.copytree(V.SCHEMA_DIR, tmp_path / "schemas")
    p = tmp_path / "schemas" / "state.schema"
    p.write_bytes(p.read_bytes().replace(b'"headerId",', b"", 1))
    monkeypatch.setattr(V, "SCHEMA_DIR", tmp_path / "schemas")
    V.schema.cache_clear()
    V.validator.cache_clear()
    try:
        with pytest.raises(V.SchemaError, match="not the pinned file"):
            V.schema("state")
        assert V.schema("connection")["title"]
    finally:
        V.schema.cache_clear()
        V.validator.cache_clear()


def test_the_recipes_copies_of_the_outbound_schemas_are_the_packages_byte_for_byte():
    for name in ("order.schema", "instantActions.schema", "LICENSE.txt"):
        assert (RECIPE / "schemas" / name).read_bytes() == (V.SCHEMA_DIR / name).read_bytes(), name


def test_the_wheel_carries_the_pinned_schemas_and_their_licence_byte_for_byte(tmp_path):
    hatchling = pytest.importorskip("hatchling.build", reason="hatchling is not installed here (pip install hatchling==1.27.0)")
    was = os.getcwd()
    os.chdir(RECIPE.parent.parent.parent)
    try:
        name = hatchling.build_wheel(str(tmp_path))
    finally:
        os.chdir(was)
    files = sorted(V.SCHEMA_DIR.iterdir())
    assert {f.name for f in files} == {"state.schema", "connection.schema", "order.schema", "instantActions.schema",
                                       "LICENSE.txt"}
    with zipfile.ZipFile(tmp_path / name) as z:
        names = set(z.namelist())
        for f in files:
            path = f"theprotocol/proxy/vda5050/schemas/{f.name}"
            assert path in names, f"the wheel has no {path}"
            assert z.read(path) == f.read_bytes(), path


# ── what a message says ──────────────────────────────────────────────────────────────────────────────────────────────

def test_a_message_the_schema_refuses_is_a_refusal_with_its_reason_not_a_reading():
    bad = _state()
    del bad["safetyState"]
    out = V.derive(LEVELS, bad)
    assert out["kind"] == "refused" and out["topic"] == "state" and "safetyState" in out["why"]
    assert V.derive(LEVELS, ["not", "an", "object"])["kind"] == "refused"
    assert V.derive(LEVELS, _state(driving="yes"))["kind"] == "refused"


def test_a_message_naming_another_vehicle_than_its_topic_is_refused():
    out = V.derive(LEVELS, _state(serialNumber="agv-8"))
    assert out == {"kind": "refused", "topic": "state", "why": "the message names another vehicle than its topic"}


def test_another_topic_is_other():
    assert V.derive(["uagv", "v3", "acme", "agv-7", "factsheet"], {})["kind"] == "other"
    assert V.derive(["a", "b"], {})["kind"] == "other"


@pytest.mark.parametrize("state,offline", [("OFFLINE", True), ("CONNECTION_BROKEN", True), ("HIBERNATING", True),
                                           ("ONLINE", False)])
def test_a_connection_message_reads_offline_except_online(state, offline):
    out = V.derive(CONN, _conn(state))
    assert out["kind"] == "connection" and out["connection_state"] == state
    assert out["vehicle"] == {"manufacturer": "acme", "serial_number": "agv-7"}
    if offline:
        assert out["machine"] == {"state": "offline", "read_at": "2026-12-07T18:00:00.000Z", "order": None}
    else:
        assert "machine" not in out


@pytest.mark.parametrize("over,state", [
    ({}, "idle"),
    ({"driving": True}, "working"),
    (_route(), "working"),
    ({"orderId": "o1", "actionStates": [{"actionId": "a", "actionStatus": "RUNNING"}]}, "working"),
    ({"orderId": "o1", "actionStates": [{"actionId": "a", "actionStatus": "FINISHED"}]}, "idle"),
])
def test_without_a_park_action_the_machine_works_or_idles(over, state):
    assert V.derive(LEVELS, _state(**over))["machine"]["state"] == state


@pytest.mark.parametrize("status", ["WAITING", "INITIALIZING", "RUNNING", "PAUSED", "RETRIABLE"])
def test_a_park_action_not_done_reads_park_requested(status):
    m = V.derive(LEVELS, _state(driving=True, instantActionStates=[_park(status)]))["machine"]
    assert m["state"] == "park_requested" and m["answer_for"] == "p1"
    assert m.get("answer") == ("acknowledged" if status in ("INITIALIZING", "RUNNING") else None)


def test_a_finished_cancel_with_the_vehicle_at_rest_and_no_route_reads_parked_acknowledged():
    m = V.derive(LEVELS, _state(orderId="o1", instantActionStates=[_park("FINISHED")]))["machine"]
    assert m == {"state": "parked", "answer": "acknowledged", "answer_for": "p1", "order": "o1",
                 "read_at": "2026-12-07T18:00:00.000Z"}
    assert V.derive(LEVELS, _state(driving=True, instantActionStates=[_park("FINISHED")]))["machine"]["state"] == "working"
    assert V.derive(LEVELS, _state(**_route(), instantActionStates=[_park("FINISHED")]))["machine"]["state"] == "working"


def test_an_idle_vehicle_refusing_the_cancel_for_want_of_an_order_reads_parked_and_any_other_failure_declined():
    nothing = {"errorType": "NO_ORDER_TO_CANCEL", "errorLevel": "WARNING",
               "errorReferences": [{"referenceKey": "actionId", "referenceValue": "tp-park-p1"}]}
    m = V.derive(LEVELS, _state(instantActionStates=[_park("FAILED")], errors=[nothing]))["machine"]
    assert (m["state"], m["answer"]) == ("parked", "acknowledged")
    other = copy.deepcopy(nothing)
    other["errorReferences"][0]["referenceValue"] = "tp-park-p0"
    m = V.derive(LEVELS, _state(instantActionStates=[_park("FAILED")], errors=[other]))["machine"]
    assert (m["state"], m["answer"]) == ("idle", "declined")
    m = V.derive(LEVELS, _state(instantActionStates=[_park("FAILED")]))["machine"]
    assert (m["state"], m["answer"]) == ("idle", "declined")


def test_a_pause_park_reads_parked_only_while_the_vehicle_is_paused():
    p = [_park("FINISHED", kind="startPause")]
    assert V.derive(LEVELS, _state(**_route(), paused=True, instantActionStates=p))["machine"]["state"] == "parked"
    assert V.derive(LEVELS, _state(**_route(), paused=False, instantActionStates=p))["machine"]["state"] == "working"


def test_the_newest_park_action_counts_and_one_in_the_history_is_read_past():
    two = [_park("FINISHED", aid="tp-park-p1"), _park("RUNNING", aid="tp-park-p2")]
    m = V.derive(LEVELS, _state(instantActionStates=two))["machine"]
    assert (m["state"], m["answer_for"]) == ("park_requested", "p2")
    m = V.derive(LEVELS, _state(instantActionStates=[_park("FINISHED")]), history=["tp-park-p1"])["machine"]
    assert m["state"] == "idle" and "answer_for" not in m
    other = [{"actionId": "blink-1", "actionType": "cancelOrder", "actionStatus": "FINISHED"}]
    assert V.derive(LEVELS, _state(instantActionStates=other))["machine"]["state"] == "idle"


def test_a_done_park_action_becomes_history_once_the_vehicle_drives_or_holds_a_route_again():
    assert V.retired_park(_state(instantActionStates=[_park("FINISHED")])) is None
    assert V.retired_park(_state(instantActionStates=[_park("RUNNING")], driving=True)) is None
    assert V.retired_park(_state(instantActionStates=[_park("FINISHED")], driving=True)) == "tp-park-p1"
    assert V.retired_park(_state(**_route(), instantActionStates=[_park("FAILED")])) == "tp-park-p1"
    assert V.retired_park(_state(instantActionStates=[_park("FINISHED")], driving=True), history=["tp-park-p1"]) is None


def test_an_order_is_finished_when_no_route_is_left_and_each_of_its_actions_finished():
    done = _state(orderId="ctr_1", orderUpdateId=1, lastNodeId="store",
                  actionStates=[{"actionId": "a", "actionStatus": "FINISHED"}])
    out = V.derive(LEVELS, done)["order_finished"]
    assert out == {"id": "acme/agv-7/ctr_1/1", "order_id": "ctr_1", "order_update_id": 1, "last_node_id": "store",
                   "at": "2026-12-07T18:00:00.000Z"}
    assert "order_finished" not in V.derive(LEVELS, _state(**{**done, **_route()}))
    assert "order_finished" not in V.derive(LEVELS, {**done, "driving": True})
    assert "order_finished" not in V.derive(LEVELS, {**done, "orderId": ""})
    for status in ("FAILED", "RUNNING", "WAITING"):
        failed = {**done, "actionStates": [{"actionId": "a", "actionStatus": status}]}
        assert "order_finished" not in V.derive(LEVELS, failed), status


def test_the_fatal_errors_and_the_reported_hashes_are_named():
    errors = [{"errorType": "hardwareFault", "errorLevel": "FATAL", "errorDescription": "drive"},
              {"errorType": "lowBattery", "errorLevel": "WARNING"}]
    info = [{"infoType": "tp.weights_sha256", "infoLevel": "INFO", "infoDescriptor": "ab" * 32},
            {"infoType": "battery", "infoLevel": "INFO", "infoDescriptor": "ok"}]
    out = V.derive(LEVELS, _state(errors=errors, information=info))
    assert out["fatal"] == [{"error_type": "hardwareFault", "references": [], "description": "drive"}]
    assert out["hashes"] == {"weights": "ab" * 32}
    plain = V.derive(LEVELS, _state())
    assert "fatal" not in plain and "hashes" not in plain


# ── the source ───────────────────────────────────────────────────────────────────────────────────────────────────────

def _on(broker):
    return type("Vda5050OnFakeBroker", (Vda5050Source,), {"link_factory": staticmethod(broker.link)})


def _cfg(**kw):
    cfg = {"host": "broker.test", "client_id": "tp-proxy-agv-7", "vehicle": {"manufacturer": "acme",
                                                                              "serial_number": "agv-7"}}
    cfg.update(kw)
    return cfg


async def _until(cond, timeout=2.0, what="the condition"):
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while not cond():
        if loop.time() > end:
            raise AssertionError(f"timed out waiting for {what}")
        await asyncio.sleep(0.005)


async def _take(src, n, timeout=2.0):
    agen = src.records()
    got = []
    while len(got) < n:
        rec = await asyncio.wait_for(agen.__anext__(), timeout)
        got.append(rec)
        await src.committed(rec)
    return got


def test_the_core_finds_it_by_name_and_it_keeps_the_interface():
    assert available("source")["vda5050"] == "theprotocol.proxy.sources.vda5050:Vda5050Source"
    assert load("source", "vda5050") is Vda5050Source
    check_class(Vda5050Source)


@pytest.mark.parametrize("cfg,problem", [
    ({"topics": ["#"]}, "names its own topics"),
    ({"retained": "skip"}, "names its own topics"),
    ({"vehicle": {"manufacturer": "acme", "serial_number": "agv/7"}}, "one whole topic level"),
    ({"vehicle": {"manufacturer": "+", "serial_number": "agv-7"}}, "one whole topic level"),
    ({"interface": "$SYS"}, "one whole topic level"),
    ({"vehicle": None}, "names the one vehicle"),
])
def test_it_refuses_a_configuration_that_would_read_other_topics(cfg, problem):
    with pytest.raises(PluginError, match=problem):
        Vda5050Source(_cfg(**cfg), FakeContext())


async def test_it_subscribes_to_the_vehicles_state_and_connection_and_takes_the_retained_connection():
    broker = M.FakeBroker()
    broker.publish("uagv/v3/acme/agv-7/connection", json.dumps(_conn("ONLINE")), retain=True)
    broker.publish("uagv/v3/acme/agv-8/connection", json.dumps(_conn("ONLINE")), retain=True)
    src = _on(broker)(_cfg(), FakeContext())
    await src.start()
    try:
        await _until(lambda: src.status["subscribed"], what="the subscription")
        assert sorted(f for f, _ in broker.subscribes[-1][1]) == ["uagv/v3/acme/agv-7/connection",
                                                                  "uagv/v3/acme/agv-7/state"]
        broker.publish("uagv/v3/acme/agv-7/state", json.dumps(_state(driving=True)), qos=0)
        got = await _take(src, 2)
    finally:
        await src.stop()
    assert [r.payload["vda5050"]["kind"] for r in got] == ["connection", "state"]
    assert got[0].payload["retain"] is True
    assert got[1].payload["vda5050"]["machine"]["state"] == "working"
    assert got[1].payload["data"]["driving"] is True, "the message itself stays in the record"


async def test_the_park_history_is_kept_in_the_sources_state_and_read_again_after_a_restart():
    broker, ctx = M.FakeBroker(), FakeContext()
    cls = _on(broker)
    a = cls(_cfg(), ctx)
    await a.start()
    try:
        await _until(lambda: a.status["subscribed"], what="the subscription")
        broker.publish("uagv/v3/acme/agv-7/state", json.dumps(_state(instantActionStates=[_park("FINISHED")])), qos=0)
        broker.publish("uagv/v3/acme/agv-7/state",
                       json.dumps(_state(**_route(), instantActionStates=[_park("FINISHED")])), qos=0)
        first = await _take(a, 2)
    finally:
        await a.stop()
    assert [r.payload["vda5050"]["machine"]["state"] for r in first] == ["parked", "working"]
    b = cls(_cfg(), ctx)
    await b.start()
    try:
        await _until(lambda: b.status["subscribed"], what="the subscription")
        broker.publish("uagv/v3/acme/agv-7/state", json.dumps(_state(instantActionStates=[_park("FINISHED")])), qos=0)
        again = await _take(b, 1)
    finally:
        await b.stop()
    assert again[0].payload["vda5050"]["machine"]["state"] == "idle", "an old park request read as parked"
