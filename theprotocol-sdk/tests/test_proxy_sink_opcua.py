"""87-OU: the OPC UA sink, against a machine of the test's own (tests/opcua_fake.py).

It sends one thing: a park request, as one node written or one method called, on a control lane that never queues. These
cases are the lane's rules (newest wins, an age limit, a request taken once), the rule that nothing else is written, and the
deny list at the door and again against what the server says the node is. The same against a real OPC UA server process
is in tests/test_proxy_opcua_server.py.
"""
from __future__ import annotations

import asyncio
import time

import pytest

import opcua_fake as O
from theprotocol.proxy.plugins import Event, PluginError, Refused, available, load
from theprotocol.proxy.sinks.opcua import OpcUaSink
from theprotocol.proxy.testing import FakeContext, check_class

PASSWORD = "park-account-password-3a90ee"
PARK_NODE = "nsu=urn:plant:press;s=Press1.ParkRequest"
PARK_OBJ, PARK_METHOD = "nsu=urn:plant:press;s=Press1", "nsu=urn:plant:press;s=Press1.Park"


@pytest.fixture(scope="module")
def pki(tmp_path_factory):
    return O.make_pki(tmp_path_factory.mktemp("opcua-sink-pki"))


def _cfg(pki, **kw):
    cfg = {"endpoint": "opc.tcp://press1.plant.local:4840/press",
           "security": {"policy": "Aes256_Sha256_RsaPss", "certificate_file": pki["client"], "private_key": f"file:{pki['client_key']}",
                        "server_certificates": [pki["server"]]},
           "user": {"username": "tp-park", "password": "env:PARK_PASSWORD"},
           "park": {"write": {"node": PARK_NODE, "value": True}},
           "check_every_s": 0.05, "control": {"max_age_ms": 2000}}
    cfg.update(kw)
    return cfg


def _call_cfg(pki, **kw):
    return _cfg(pki, park={"call": {"object": PARK_OBJ, "method": PARK_METHOD, "args": ["{park_id}", 7, True]}}, **kw)


def _ctx(**kw):
    return FakeContext(secrets={"env:PARK_PASSWORD": PASSWORD}, **kw)


def _on(machine):
    return type("OpcUaSinkOnFake", (OpcUaSink,), {"link_factory": staticmethod(machine.link), "reconnect_min_s": 0.02,
                                                  "reconnect_max_s": 0.08})


def _inst(pid="tp-park-0123456789ab", *, age_ms=0, **kw):
    inst = {"topic": "park", "vars": {}, "payload": {"park_id": pid}, "made_at": int(time.time() * 1000) - age_ms,
            "clock": "local", "source": f"park:{pid}", "park": True}
    inst.update(kw)
    return inst


async def _until(cond, timeout=3.0, what="the condition"):
    end = asyncio.get_running_loop().time() + timeout
    while not cond():
        if asyncio.get_running_loop().time() > end:
            raise AssertionError(f"timed out waiting for {what}")
        await asyncio.sleep(0.005)


async def _up(cls, cfg, ctx=None):
    sink = cls(cfg, ctx or _ctx())
    await sink.start()
    await _until(lambda: sink.control_connected(), what="the session")
    return sink


# ── the plugin ────────────────────────────────────────────────────────────────

def test_it_keeps_the_interface_and_the_core_finds_it_by_name():
    check_class(OpcUaSink, "sink")
    assert load("sink", "opcua") is OpcUaSink
    assert available("sink")["opcua"] == "theprotocol.proxy.sinks.opcua:OpcUaSink"
    props = OpcUaSink.config_schema["properties"]
    assert props["user"]["properties"]["password"]["x-secret"] is True
    assert props["security"]["properties"]["private_key"]["x-secret"] is True
    assert OpcUaSink.config_schema["additionalProperties"] is False
    assert props["park"]["maxProperties"] == 1 and props["park"]["additionalProperties"] is False
    assert callable(OpcUaSink.control) and callable(OpcUaSink.check_control)


def test_the_sink_has_one_control_topic_and_no_record_lane(pki):
    sink = OpcUaSink(_cfg(pki), _ctx())
    assert sink.control_topics() == ["park"]
    assert sink.control_connected() is False


async def test_a_record_is_never_written_to_a_machine(pki):
    m = O.FakeMachine()
    sink = await _up(_on(m), _cfg(pki))
    ev = Event(event_id="e1", event_type="x", aggregate_id="a1", data={"node": PARK_NODE, "value": 1})
    for dry in (False, True):
        with pytest.raises(Refused, match="nothing else"):
            await sink.deliver(ev, key="k", dry_run=dry)
    assert m.writes == [] and m.calls == []
    await sink.stop()


# ── a park request: one node written or one method called ─────────────────────────

async def test_a_park_request_writes_the_one_node_the_recipe_names(pki):
    m = O.FakeMachine()
    sink = await _up(_on(m), _cfg(pki))
    out = await sink.control(_inst())
    assert out["result"] == "published" and out["park"] is True and out["source"] == "park:tp-park-0123456789ab"
    assert m.writes == [(PARK_NODE, True)] and m.calls == []
    assert sink.status["park_requests_sent"] == 1
    await sink.stop()


async def test_the_text_park_id_in_what_is_written_is_the_requests_own_id(pki):
    m = O.FakeMachine()
    cfg = _cfg(pki, park={"write": {"node": PARK_NODE, "value": "park:{park_id}"}})
    sink = await _up(_on(m), cfg)
    await sink.control(_inst("tp-park-aaaa11112222"))
    assert m.writes == [(PARK_NODE, "park:tp-park-aaaa11112222")]
    await sink.stop()


async def test_a_park_request_may_call_the_one_method_the_recipe_names(pki):
    m = O.FakeMachine()
    sink = await _up(_on(m), _call_cfg(pki))
    out = await sink.control(_inst("tp-park-aaaa11112222"))
    assert out["result"] == "published"
    assert m.calls == [(PARK_OBJ, PARK_METHOD, ["tp-park-aaaa11112222", 7, True])] and m.writes == []
    await sink.stop()


async def test_the_session_is_opened_as_the_recipe_says(pki):
    m = O.FakeMachine()
    sink = await _up(_on(m), _cfg(pki))
    s = m.opened[0]
    assert s.policy == "Aes256_Sha256_RsaPss" and s.username == "tp-park" and s.password == PASSWORD
    assert s.server_certificates == (pki["server"],) and "BEGIN" not in repr(s.key) and not hasattr(s.key, "private_bytes")
    await sink.stop()


# ── nothing else is ever written ───────────────────────────────────────────────

@pytest.mark.parametrize("payload", [
    {"park_id": "tp-park-0123456789ab", "node": "nsu=urn:plant:press;s=Axis1.SetPoint"},
    {"park_id": "tp-park-0123456789ab", "value": 5},
    {"node": "nsu=urn:plant:press;s=Press1.Other", "value": True},
    {"park_id": {"a": 1}}, {"park_id": ""}, {"park_id": "has space"}, {"park_id": "x" * 81}, "text", None, [],
])
async def test_an_instruction_that_names_anything_but_a_park_id_writes_nothing(pki, payload):
    m = O.FakeMachine()
    sink = await _up(_on(m), _cfg(pki))
    assert sink.check_control(_inst(payload=payload)) is not None
    out = await sink.control(_inst(payload=payload))
    assert out["result"] == "refused"
    assert m.writes == [] and m.calls == []
    await sink.stop()


@pytest.mark.parametrize("change", [{"topic": "record"}, {"topic": None}, {"vars": {"axis": "1"}}])
async def test_another_topic_or_vars_are_refused(pki, change):
    m = O.FakeMachine()
    sink = await _up(_on(m), _cfg(pki))
    out = await sink.control(_inst(**change))
    assert out["result"] == "refused" and m.writes == []
    await sink.stop()


def test_a_good_instruction_passes_the_check_the_runtime_asks_at_start(pki):
    sink = OpcUaSink(_cfg(pki), _ctx())
    assert sink.check_control(_inst()) is None
    assert sink.check_control({"topic": "park", "vars": {}, "payload": {}}) is None


@pytest.mark.parametrize("park", [
    {"write": {"node": "nsu=urn:plant:press;s=Axis1.SetPoint", "value": 1}},
    {"write": {"node": "nsu=urn:plant:press;s=Press1.EStop", "value": 1}},
    {"write": {"node": "nsu=http://opcfoundation.org/UA/Safety/;i=7", "value": 1}},
    {"call": {"object": "nsu=urn:plant:press;s=SafetyController", "method": "nsu=urn:plant:press;s=Park"}},
    {"call": {"object": "nsu=urn:plant:press;s=Press1", "method": "nsu=urn:plant:press;s=Press1.EmergencyStop"}},
    {"write": {"node": PARK_NODE, "value": 1}, "call": {"object": PARK_OBJ, "method": PARK_METHOD}},
    {"write": {"node": PARK_NODE, "value": 1}, "also": {"node": "ns=2;s=Other", "value": 1}},
    {}, {"call": {"object": PARK_OBJ, "method": PARK_METHOD, "args": [[1, 2]]}},
    {"write": {"node": PARK_NODE}}, {"write": {"node": PARK_NODE, "value": 1, "node2": "ns=2;s=a"}},
])
def test_a_recipe_that_names_a_second_node_or_a_denied_one_never_builds_a_sink(pki, park):
    with pytest.raises(PluginError):
        OpcUaSink(_cfg(pki, park=park), _ctx())


@pytest.mark.parametrize("park,why", [
    ({"write": {"node": "ns=2;s=Axis1.SetPoint", "value": 1}}, "motion set point"),
    ({"write": {"node": PARK_NODE, "value": 1}, "call": {"object": PARK_OBJ, "method": PARK_METHOD}}, "park"),
    ({}, "park"),
])
def test_the_spec_check_refuses_them_at_the_door(tmp_path, pki, park, why):
    import proxy_fake as F
    from theprotocol.proxy.spec import SpecError, parse

    def doc(cfg):
        return F.spec_doc(tmp_path, sources={"feed": {"type": "opcua", "config": {
            **{k: v for k, v in _cfg(pki).items() if k in ("endpoint", "security")},
            "user": {"username": "tp-reader", "password": "env:PARK_PASSWORD"},
            "nodes": [{"name": "state", "node": "nsu=urn:plant:press;s=Press1.State"}]}}},
            sinks={"press_park": {"type": "opcua", "config": cfg}})

    with pytest.raises(SpecError, match=why):
        parse(doc(_cfg(pki, park=park)), base=tmp_path)
    assert parse(doc(_cfg(pki)), base=tmp_path).sinks["press_park"].type == "opcua"


@pytest.mark.parametrize("security_or_user", [
    {"security": {"policy": "None"}}, {"security": {"policy": "Basic128Rsa15"}}, {"security": {"mode": "Sign"}},
    {"security": {"server_certificates": []}}, {"user": {}},
])
def test_the_sink_keeps_the_connection_rules_of_the_source(pki, security_or_user):
    cfg = _cfg(pki)
    for k, v in security_or_user.items():
        cfg[k] = {**cfg[k], **v} if v else v
    with pytest.raises(PluginError):
        OpcUaSink(cfg, _ctx())


async def test_a_target_the_server_says_belongs_to_a_safety_controller_is_never_written(pki):
    m = O.FakeMachine()
    m.info("s=Press1.ParkRequest", browse_name="EStopRelease")            # named innocently in the recipe, not on the machine
    sink = _on(m)(_cfg(pki), _ctx())
    await sink.start()
    await _until(lambda: sink.status["target_denied"] is not None, what="the server's answer")
    out = await sink.control(_inst())
    assert out["result"] == "refused" and "emergency stop" in out["detail"]
    assert m.writes == [] and sink.control_connected() is False
    await sink.stop()


@pytest.mark.parametrize("info,why", [
    ({"browse_name": "ParkRequest", "type_name": "SafetyProviderType"}, "Safety"),
    ({"browse_name": "ParkRequest", "namespace_uri": "http://opcfoundation.org/UA/Safety/"}, "safety namespace"),
    ({"browse_name": "ParkRequest", "parents": (("SafetyController", None),)}, "a parent of it"),
    ({"browse_name": "ParkRequest", "exists": False}, "no"),
])
async def test_the_type_the_namespace_and_the_parents_are_read_too(pki, info, why):
    m = O.FakeMachine()
    m.info("s=Press1.ParkRequest", **info)
    sink = _on(m)(_cfg(pki), _ctx())
    await sink.start()
    await _until(lambda: sink.status["target_denied"] is not None)
    assert why in sink.status["target_denied"]
    assert (await sink.control(_inst()))["result"] == "refused" and m.writes == []
    await sink.stop()


# ── the control lane: never queued, newest wins, an age limit ──────────────────────────

async def test_an_instruction_older_than_its_limit_is_dropped_as_stale(pki):
    m = O.FakeMachine()
    sink = await _up(_on(m), _cfg(pki))
    out = await sink.control(_inst(age_ms=2500))
    assert out["result"] == "dropped_stale" and out["age_ms"] >= 2500
    assert (await sink.control(_inst("tp-park-ffff00001111", age_ms=1500)))["result"] == "published"
    assert len(m.writes) == 1
    await sink.stop()


async def test_the_limit_is_the_instructions_own_when_it_names_one_and_never_above_the_ceiling(pki):
    m = O.FakeMachine()
    sink = await _up(_on(m), _cfg(pki))
    assert (await sink.control(_inst(age_ms=300, max_age_ms=100)))["result"] == "dropped_stale"
    assert (await sink.control(_inst("tp-park-ffff00001111", age_ms=3000, max_age_ms=5000)))["result"] == "published"
    for bad in (0, -1, 10001, "5", True, 2.5):
        out = await sink.control(_inst(f"tp-park-{abs(hash(str(bad))) % 10**8:08d}", max_age_ms=bad))
        assert out["result"] == "refused", bad
    await sink.stop()


async def test_an_instruction_stamped_in_the_future_or_on_a_clock_nobody_knows_cannot_be_judged(pki):
    m = O.FakeMachine()
    sink = await _up(_on(m), _cfg(pki))
    assert (await sink.control(_inst(age_ms=-2000)))["result"] == "dropped_unjudgeable"
    assert (await sink.control(_inst("tp-park-ffff00001111", clock="registry")))["result"] == "dropped_unjudgeable"
    for bad in ("soon", None, True):
        assert (await sink.control(_inst("tp-park-eeee00001111", made_at=bad)))["result"] == "refused"
    assert (await sink.control(_inst("tp-park-dddd00001111", clock="the registry")))["result"] == "refused"
    assert m.writes == []
    await sink.stop()


async def test_the_registry_clock_is_judged_with_the_offset_the_runtime_measured(pki):
    m = O.FakeMachine()
    ctx = _ctx()
    ctx.clock_offset_ms = lambda: 5000.0                      # the registry is 5 s ahead of the proxy
    sink = await _up(_on(m), _cfg(pki), ctx)
    made = int(time.time() * 1000) + 5000 - 200               # 200 ms old on the registry's clock
    assert (await sink.control(_inst(clock="registry", made_at=made)))["result"] == "published"
    made = int(time.time() * 1000) + 5000 - 4000
    assert (await sink.control(_inst("tp-park-ffff00001111", clock="registry", made_at=made)))["result"] == "dropped_stale"
    await sink.stop()


async def test_the_same_request_is_taken_once(pki):
    m = O.FakeMachine()
    sink = await _up(_on(m), _cfg(pki))
    assert (await sink.control(_inst()))["result"] == "published"
    assert (await sink.control(_inst()))["result"] == "dropped_repeat"
    assert len(m.writes) == 1
    assert (await sink.control(_inst("tp-park-ffff00001111")))["result"] == "published"      # a fresh request is another
    assert len(m.writes) == 2
    await sink.stop()


async def test_while_the_session_is_down_the_newest_instruction_holds_the_one_slot(pki):
    m = O.FakeMachine()
    m.down = True
    sink = _on(m)(_cfg(pki), _ctx())
    await sink.start()
    a = await sink.control(_inst("tp-park-aaaa00001111", age_ms=100))
    assert a["result"] == "waiting" and sink.status["control_waiting"] == 1
    b = await sink.control(_inst("tp-park-bbbb00001111"))
    assert b["result"] == "waiting" and sink.status["control_waiting"] == 1
    assert [r["result"] for r in sink.control_log] == ["waiting", "superseded", "waiting"]
    assert sink.control_log[1]["source"] == "park:tp-park-aaaa00001111"
    older = await sink.control(_inst("tp-park-cccc00001111", age_ms=900))                 # older than what holds the slot
    assert older["result"] == "superseded"
    m.down = False
    await _until(lambda: len(m.writes) == 1, what="the held instruction")
    assert sink.control_log[-1]["result"] == "published" and sink.control_log[-1]["source"] == "park:tp-park-bbbb00001111"
    assert m.writes == [(PARK_NODE, True)]                                                # one write: never a queue of them
    assert sink.status["control_waiting"] == 0
    await sink.stop()


async def test_an_instruction_that_ages_out_while_the_session_is_down_is_dropped_not_sent_late(pki):
    m = O.FakeMachine()
    m.down = True
    sink = _on(m)(_cfg(pki), _ctx())
    await sink.start()
    out = await sink.control(_inst(max_age_ms=120))
    assert out["result"] == "waiting"
    await _until(lambda: sink.control_log[-1]["result"] == "dropped_offline", what="the age limit")
    m.down = False
    await _until(lambda: sink.control_connected())
    await asyncio.sleep(0.1)
    assert m.writes == [] and sink.status["control_waiting"] == 0
    await sink.stop()


async def test_a_waiting_instruction_is_dropped_when_the_proxy_stops(pki):
    m = O.FakeMachine()
    m.down = True
    sink = _on(m)(_cfg(pki), _ctx())
    await sink.start()
    await sink.control(_inst())
    await sink.stop()
    assert sink.control_log[-1]["result"] == "dropped_offline" and "stopped" in sink.control_log[-1]["detail"]
    assert m.writes == []


async def test_a_write_the_machine_does_not_take_is_failed_and_not_sent_again(pki):
    m = O.FakeMachine()
    m.fail_writes = "BadNotWritable"
    sink = await _up(_on(m), _cfg(pki))
    out = await sink.control(_inst())
    assert out["result"] == "failed" and "not sent again" in out["detail"]
    assert "BadNotWritable" not in out["detail"] and sink.status["park_requests_sent"] == 0
    m.fail_writes = None
    await asyncio.sleep(0.15)
    assert m.writes == []                                                                  # nothing sends it later
    assert (await sink.control(_inst()))["result"] == "dropped_repeat"
    assert (await sink.control(_inst("tp-park-ffff00001111")))["result"] == "published"    # the park loop's next request
    await sink.stop()


async def test_a_dry_run_connects_to_nothing_and_writes_nothing(pki):
    m = O.FakeMachine()
    sink = OpcUaSink.__new__(OpcUaSink)
    sink = type("DryOnFake", (OpcUaSink,), {"link_factory": staticmethod(m.link)})(_cfg(pki), _ctx(dry_run=True))
    await sink.start()
    out = await sink.control(_inst())
    assert out["result"] == "dry_run" and "write" in out["detail"] and PARK_NODE in out["detail"]
    assert m.opened == [] and m.writes == [] and sink.control_connected() is False
    call = type("DryCallOnFake", (OpcUaSink,), {"link_factory": staticmethod(m.link)})(_call_cfg(pki), _ctx(dry_run=True))
    assert "call" in (await call.control(_inst()))["detail"]
    await sink.stop()


async def test_the_runtimes_hooks_hear_every_result_and_the_session_coming_up(pki):
    m = O.FakeMachine()
    heard, ups = [], []
    sink = _on(m)(_cfg(pki), _ctx())
    sink.on_control = heard.append
    sink.on_control_up = lambda: ups.append(1)
    await sink.start()
    await _until(lambda: sink.control_connected())
    assert ups == [1]
    await sink.control(_inst())
    await sink.control(_inst(topic="record"))
    assert [h["result"] for h in heard] == ["published", "refused"]
    m.break_sessions()
    await _until(lambda: len(ups) == 2, what="the session again")
    await sink.stop()


async def test_the_session_is_opened_again_when_it_is_lost_and_a_request_waits_for_it(pki):
    m = O.FakeMachine()
    sink = await _up(_on(m), _cfg(pki))
    m.break_sessions()
    await _until(lambda: not sink.control_connected(), what="the loss")
    out = await sink.control(_inst())
    assert out["result"] in ("waiting", "published")
    await _until(lambda: len(m.writes) == 1, what="the request after the new session")
    assert sink.status["connects"] == 2
    await sink.stop()


async def test_nothing_secret_reaches_a_result_a_status_or_a_log(pki, caplog):
    import logging
    caplog.set_level(logging.DEBUG)
    m = O.FakeMachine()
    m.fail_writes = f"rejected with {PASSWORD}"
    ctx = _ctx()
    sink = await _up(_on(m), _cfg(pki), ctx)
    await sink.control(_inst())
    m.fail_writes = None
    await sink.control(_inst("tp-park-ffff00001111"))
    await sink.stop()
    body = open(pki["client_key"]).read().splitlines()[1]
    seen = repr(sink.status) + repr(list(sink.control_log)) + "\n".join(x.getMessage() for x in caplog.records)
    assert PASSWORD not in seen and body not in seen and "BEGIN" not in seen


async def test_a_key_that_is_not_the_certificates_stops_the_start(pki, tmp_path):
    other = O.make_pki(tmp_path / "other")
    cfg = _cfg(pki)
    cfg["security"] = {**cfg["security"], "private_key": f"file:{other['client_key']}"}
    with pytest.raises(PluginError, match="not the key of the client certificate"):
        await _on(O.FakeMachine())(cfg, _ctx()).start()
