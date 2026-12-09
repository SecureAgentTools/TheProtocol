"""V0683 83-PH: the MQTT sink (theprotocol.proxy.sinks.mqtt), against an MQTT broker in the test's own event loop
(tests/mqtt_fake.py).

Two lanes. The record lane is durable: a row of the outbox, published at QoS 1 and done at the broker's PUBACK, the
row's key riding along so the receiver drops a repeat; a topic is one of a closed list of templates whose variables can
never widen it, and a payload is checked against its topic's pinned JSON Schema before it is sent. The control lane is
now or never: no outbox row, one slot per topic with the newest winning, published at QoS 0 on a client of its own only
while it is connected and the instruction is fresh, and every drop recorded. Red before V0683 83-PH: the sink does not
exist.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import socket
import time
from datetime import datetime, timedelta, timezone

import httpx
import pytest

import mqtt_fake as M
import proxy_fake as F
from theprotocol.proxy.plugins import Event, PluginError, Refused, Retry, load
from theprotocol.proxy.sinks.mqtt import MqttSink
from theprotocol.proxy.testing import FakeContext, check_sink

CID = "tp-fleet"
ORDER = "uagv/v2/acme/agv-7/order"
INSTANT = "uagv/v2/acme/agv-7/instantActions"
HOOK = "registry-webhook-secret-for-tests"

ORDER_SCHEMA = {
    "type": "object", "required": ["orderId", "nodes"], "additionalProperties": False,
    "properties": {"orderId": {"type": "string"}, "orderUpdateId": {"type": "integer"},
                   "nodes": {"type": "array", "items": {"type": "object", "required": ["nodeId"],
                                                        "properties": {"nodeId": {"type": "string"}}}},
                   "tp_key": {"type": "string"}}}
INSTANT_SCHEMA = {
    "type": "object", "required": ["actions"], "additionalProperties": False,
    "properties": {"actions": {"type": "array", "minItems": 1, "items": {
        "type": "object", "required": ["actionType", "actionId"],
        "properties": {"actionType": {"enum": ["startPause", "stopPause", "cancelOrder"]},
                       "actionId": {"type": "string"}}}}}}


def _schema(tmp_path, name, doc):
    raw = json.dumps(doc, sort_keys=True).encode()
    path = tmp_path / f"{name}.schema.json"
    path.write_bytes(raw)
    return str(path), hashlib.sha256(raw).hexdigest()


def _cfg(tmp_path, *, control=True, **kw):
    order, order_pin = _schema(tmp_path, "order", ORDER_SCHEMA)
    topics = {"order": {"template": "uagv/v2/{manufacturer}/{serial_number}/order", "schema_file": order,
                        "schema_sha256": order_pin}}
    if control:
        instant, instant_pin = _schema(tmp_path, "instant", INSTANT_SCHEMA)
        topics["instant"] = {"template": "uagv/v2/{manufacturer}/{serial_number}/instantActions", "lane": "control",
                             "schema_file": instant, "schema_sha256": instant_pin}
    cfg = {"host": "broker.test", "client_id": CID, "topics": topics, "puback_timeout_s": 0.3,
           "connect_timeout_s": 0.3}
    cfg.update(kw)
    return cfg


def _order(order_id="o-1", **payload):
    return {"topic": "order", "vars": {"manufacturer": "acme", "serial_number": "agv-7"},
            "payload": {"orderId": order_id, "nodes": [{"nodeId": "n1"}], **payload}}


def _event(data):
    return Event(event_id="evt-1", event_type="fleet.order", aggregate_id="did:theprotocol:test:fleet", data=data)


def _now_ms():
    return time.time() * 1000.0


def _pause(made_at=None, action_id="a-1", source=None, **kw):
    inst = {"topic": "instant", "vars": {"manufacturer": "acme", "serial_number": "agv-7"},
            "payload": {"actions": [{"actionType": "startPause", "actionId": action_id}]},
            "made_at": _now_ms() if made_at is None else made_at, "clock": "local",
            "source": source or f"test:{action_id}"}
    inst.update(kw)
    return inst


class Ctx(FakeContext):
    """A context whose runtime has measured the registry's clock (offset, ms) or not yet (None)."""
    offset = None

    def clock_offset_ms(self):
        return self.offset


@pytest.fixture
def broker(monkeypatch):
    b = M.FakeBroker()
    monkeypatch.setattr(MqttSink, "link_factory", staticmethod(b.pub_link))
    return b


async def _until(cond, timeout=2.0, what="the condition"):
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while not cond():
        if loop.time() > end:
            raise AssertionError(f"timed out waiting for {what}")
        await asyncio.sleep(0.005)


async def _started(cfg, ctx=None):
    sink = MqttSink(cfg, ctx or Ctx())
    await sink.start()
    await _until(lambda: sink.status["record"]["connected"]
                 and (not sink.control_topics() or sink.status["control"]["connected"]), what="the lanes' connections")
    return sink


async def _down(sink, broker):
    broker.drop(reconnect=False)
    await _until(lambda: not sink.status["control"]["connected"], what="the control lane's loss")


# ── the record lane ──────────────────────────────────────────────────────────────────

async def test_the_mqtt_sink_keeps_the_sink_contract(broker, tmp_path):
    assert load("sink", "mqtt") is MqttSink
    out = await check_sink(MqttSink, _cfg(tmp_path), _event(_order()), ctx_factory=Ctx,
                           delivered=lambda: [p for p in broker.published if p[1] == ORDER])
    assert out.reference == f"{ORDER}#1"


async def test_a_record_is_published_at_qos_1_with_its_key_and_is_done_at_the_puback(broker, tmp_path):
    sink = MqttSink(_cfg(tmp_path), Ctx())
    out = await sink.deliver(_event(_order()), key="k-1", dry_run=False)
    assert (out.status, out.reference, out.detail) == ("done", f"{ORDER}#1", "published, PUBACK")
    [(client, topic, body, qos, retain, props)] = broker.published
    assert (client, topic, qos, retain) == (CID, ORDER, 1, False)
    assert props == {"tp-key": "k-1"}
    assert json.loads(body) == {"orderId": "o-1", "nodes": [{"nodeId": "n1"}]}
    await sink.stop()


async def test_with_no_connection_a_record_waits_for_a_retry(broker, tmp_path):
    broker.away = True
    sink = MqttSink(_cfg(tmp_path), Ctx())
    with pytest.raises(Retry) as e:
        await sink.deliver(_event(_order()), key="k-1", dry_run=False)
    assert "not connected to broker.test:1883" in e.value.detail and "away" in e.value.detail
    assert broker.published == []
    broker.away = False
    broker.reconnect()
    await _until(lambda: sink.status["record"]["connected"], what="the record lane's reconnect")
    assert (await sink.deliver(_event(_order()), key="k-1", dry_run=False)).status == "done"
    assert len(broker.published) == 1
    await sink.stop()


async def test_a_lost_puback_is_retried_and_the_repeat_carries_the_same_key(broker, tmp_path):
    sink = await _started(_cfg(tmp_path))
    broker.lose_acks = 1
    with pytest.raises(Retry) as e:
        await sink.deliver(_event(_order()), key="k-1", dry_run=False)
    assert f"no PUBACK for {ORDER}" in e.value.detail
    assert (await sink.deliver(_event(_order()), key="k-1", dry_run=False)).status == "done"
    # the broker had the first one too: the receiver sees one key twice and drops the repeat
    assert [p[5] for p in broker.published] == [{"tp-key": "k-1"}, {"tp-key": "k-1"}]
    await sink.stop()


async def test_a_publication_the_brokers_access_list_refuses_is_a_refusal(broker, tmp_path):
    broker.deny.append((CID, "uagv/v2/+/+/order"))
    sink = await _started(_cfg(tmp_path))
    with pytest.raises(Refused) as e:
        await sink.deliver(_event(_order()), key="k-1", dry_run=False)
    assert f"the broker refused the publication on {ORDER}: Not authorized" in e.value.detail
    assert broker.published == [] and broker.refused == [(CID, ORDER)]
    await sink.stop()


async def test_a_payload_its_pinned_schema_refuses_never_reaches_the_broker(broker, tmp_path):
    sink = await _started(_cfg(tmp_path))
    bad = _order()
    del bad["payload"]["orderId"]
    with pytest.raises(Refused) as e:
        await sink.deliver(_event(bad), key="k-1", dry_run=False)
    assert "does not keep its pinned schema at $: 'orderId' is a required property" in e.value.detail
    nested = _order(nodes=[{"nodeId": 7}])
    with pytest.raises(Refused) as e:
        await sink.deliver(_event(nested), key="k-2", dry_run=False)
    assert "at $.nodes[0].nodeId: 7 is not of type 'string'" in e.value.detail
    with pytest.raises(Refused):            # a dry run refuses what a real run would refuse
        await sink.deliver(_event(nested), key="k-3", dry_run=True)
    assert broker.published == []
    await sink.stop()


def test_a_schema_file_that_is_not_the_pinned_one_is_refused_at_load(tmp_path, monkeypatch):
    cfg = _cfg(tmp_path)
    path = cfg["topics"]["order"]["schema_file"]
    with open(path, "ab") as f:
        f.write(b" ")
    with pytest.raises(PluginError) as e:
        MqttSink(cfg, Ctx())
    assert "topics.order.schema_file" in str(e.value) and "is not the pinned schema" in str(e.value)
    with open(path, "rb") as f:
        cfg["topics"]["order"]["schema_sha256"] = hashlib.sha256(f.read()).hexdigest()
    MqttSink(cfg, Ctx())                                       # pinned again: it loads
    # a relative schema_file is read from the spec's folder, wherever the proxy runs
    cfg["topics"]["order"]["schema_file"] = "order.schema.json"
    cfg["topics"]["instant"]["schema_file"] = "instant.schema.json"
    monkeypatch.chdir(tmp_path.parent)
    ctx = Ctx()
    ctx.base_dir = str(tmp_path)
    MqttSink(cfg, ctx)
    with pytest.raises(PluginError) as e:
        MqttSink(cfg, Ctx())
    assert "cannot be read" in str(e.value)


async def test_a_topic_is_one_of_the_list_and_a_value_never_widens_it(broker, tmp_path):
    sink = await _started(_cfg(tmp_path))
    with pytest.raises(Refused) as e:
        await sink.deliver(_event(dict(_order(), topic="firmware")), key="k-0", dry_run=False)
    assert "topic 'firmware' is not on this sink's list (instant, order)" in e.value.detail
    for i, bad in enumerate(["acme/agv-8", "+", "#", "a\x00b", "$SYS", "", None, True, 1.5]):
        rec = _order()
        rec["vars"]["serial_number"] = bad
        with pytest.raises(Refused) as e:
            await sink.deliver(_event(rec), key=f"k-{i + 1}", dry_run=False)
        assert "vars.serial_number" in e.value.detail
    assert broker.published == []
    for template in ("uagv/+/order", "uagv/#", "uagv/{a}x/order", "$SYS/{a}", "uagv//order", "uagv/{a}/{a}"):
        cfg = _cfg(tmp_path)
        cfg["topics"]["order"]["template"] = template
        with pytest.raises(PluginError):
            MqttSink(cfg, Ctx())
    await sink.stop()


async def test_a_control_topic_is_never_retained_and_the_lanes_never_mix(broker, tmp_path):
    cfg = _cfg(tmp_path)
    cfg["topics"]["instant"]["retain"] = True
    with pytest.raises(PluginError) as e:
        MqttSink(cfg, Ctx())
    assert "a control topic is never retained" in str(e.value)
    sink = await _started(_cfg(tmp_path))
    pause = _pause()
    with pytest.raises(Refused) as e:
        await sink.deliver(_event({k: pause[k] for k in ("topic", "vars", "payload")}), key="k-1", dry_run=False)
    assert "the topic 'instant' is on the control lane, not the record lane" in e.value.detail
    res = await sink.control(dict(_order(), made_at=_now_ms(), source="test:o"))
    assert res["result"] == "refused"
    assert "the topic 'order' is on the record lane, not the control lane" in res["detail"]
    assert broker.published == []
    await sink.stop()


async def test_mqtt_3_1_1_carries_the_key_in_the_payload_field_the_spec_names(broker, tmp_path):
    with pytest.raises(PluginError) as e:
        MqttSink(_cfg(tmp_path, protocol="3.1.1"), Ctx())
    assert "name key_field" in str(e.value)
    sink = await _started(_cfg(tmp_path, protocol="3.1.1", key_field="tp_key"))
    assert (await sink.deliver(_event(_order()), key="k-1", dry_run=False)).status == "done"
    [(_, topic, body, qos, _, props)] = broker.published
    assert (topic, qos, props) == (ORDER, 1, {})
    assert json.loads(body)["tp_key"] == "k-1"
    await sink.stop()


async def test_a_topic_with_a_least_interval_waits_it_out(broker, tmp_path):
    cfg = _cfg(tmp_path)
    cfg["topics"]["order"]["min_interval_ms"] = 300
    sink = await _started(cfg)
    t0 = time.monotonic()
    await sink.deliver(_event(_order("o-1")), key="k-1", dry_run=False)
    await sink.deliver(_event(_order("o-2")), key="k-2", dry_run=False)
    assert time.monotonic() - t0 >= 0.29
    other = _order("o-3")
    other["vars"]["serial_number"] = "agv-8"                      # another machine's topic does not wait
    t1 = time.monotonic()
    await sink.deliver(_event(other), key="k-3", dry_run=False)
    assert time.monotonic() - t1 < 0.25
    assert len(broker.published) == 3
    await sink.stop()


async def test_a_dry_run_connects_to_nothing(broker, tmp_path):
    sink = MqttSink(_cfg(tmp_path), Ctx(dry_run=True))
    await sink.start()
    out = await sink.deliver(_event(_order()), key="k-1", dry_run=True)
    assert out.status == "dry_run" and (out.data["topic"], out.data["qos"]) == (ORDER, 1)
    res = await sink.control(_pause())
    assert (res["result"], res["topic"]) == ("dry_run", INSTANT)
    assert broker.links == [] and broker.published == []
    await sink.stop()


# ── the control lane ─────────────────────────────────────────────────────────────────

async def test_a_fresh_instruction_is_published_at_once_at_qos_0_on_the_control_client(broker, tmp_path):
    seen = []
    sink = await _started(_cfg(tmp_path))
    sink.on_control = seen.append
    res = await sink.control(_pause())
    assert (res["result"], res["topic"]) == ("published", INSTANT)
    [(client, topic, body, qos, retain, props)] = broker.published
    assert (client, topic, qos, retain, props) == (f"{CID}-control", INSTANT, 0, False, {})
    assert json.loads(body) == {"actions": [{"actionType": "startPause", "actionId": "a-1"}]}
    assert [r["result"] for r in seen] == ["published"] and sink.control_log[-1]["result"] == "published"
    await sink.stop()


async def test_an_instruction_too_old_when_it_comes_is_dropped_and_recorded(broker, tmp_path):
    sink = await _started(_cfg(tmp_path))
    res = await sink.control(_pause(made_at=_now_ms() - 2500))
    assert res["result"] == "dropped_stale" and res["age_ms"] >= 2500
    res = await sink.control(_pause(made_at=_now_ms() - 2500, action_id="a-2", max_age_ms=5000))   # its own life
    assert res["result"] == "published"
    assert [json.loads(p[2])["actions"][0]["actionId"] for p in broker.published] == ["a-2"]
    await sink.stop()


async def test_an_instruction_waits_while_the_lane_is_down_and_goes_if_it_comes_back_in_time(broker, tmp_path):
    sink = await _started(_cfg(tmp_path))
    await _down(sink, broker)
    res = await sink.control(_pause(max_age_ms=2000))
    assert res["result"] == "waiting" and sink.status["control_waiting"] == 1
    broker.reconnect()
    await _until(lambda: broker.published, what="the publication")
    assert [(p[0], p[3]) for p in broker.published] == [(f"{CID}-control", 0)]
    assert sink.control_log[-1]["result"] == "published" and sink.status["control_waiting"] == 0
    await sink.stop()


async def test_an_instruction_that_ages_out_in_its_slot_is_dropped_and_never_sent_late(broker, tmp_path):
    sink = await _started(_cfg(tmp_path))
    await _down(sink, broker)
    assert (await sink.control(_pause(max_age_ms=150)))["result"] == "waiting"
    await _until(lambda: sink.control_log[-1]["result"] == "dropped_offline", what="the drop at its expiry")
    assert sink.status["control_waiting"] == 0
    broker.reconnect()
    await _until(lambda: sink.status["control"]["connected"], what="the reconnect")
    await asyncio.sleep(0.05)
    assert broker.published == []
    await sink.stop()


async def test_the_newest_instruction_wins_a_topics_slot(broker, tmp_path):
    sink = await _started(_cfg(tmp_path))
    await _down(sink, broker)
    now = _now_ms()
    a = await sink.control(_pause(made_at=now - 100, action_id="a-1"))
    b = await sink.control(_pause(made_at=now, action_id="a-2"))
    c = await sink.control(_pause(made_at=now - 200, action_id="a-3"))      # made before the one in the slot
    assert (a["result"], b["result"], c["result"]) == ("waiting", "waiting", "superseded")
    assert [(r["result"], r["source"]) for r in sink.control_log] == [
        ("waiting", "test:a-1"), ("superseded", "test:a-1"), ("waiting", "test:a-2"), ("superseded", "test:a-3")]
    broker.reconnect()
    await _until(lambda: broker.published, what="the publication")
    await asyncio.sleep(0.05)
    assert [json.loads(p[2])["actions"][0]["actionId"] for p in broker.published] == ["a-2"]
    await sink.stop()


async def test_an_instruction_on_the_registrys_clock_is_judged_with_the_measured_offset(broker, tmp_path):
    ctx = Ctx()
    sink = await _started(_cfg(tmp_path), ctx)
    res = await sink.control(_pause(clock="registry", action_id="a-1"))
    assert res["result"] == "dropped_unjudgeable" and "offset" in res["detail"]
    ctx.offset = 5000.0                                     # the registry's clock is 5 s ahead of the proxy's
    res = await sink.control(_pause(made_at=_now_ms() + 5000, clock="registry", action_id="a-2"))
    assert res["result"] == "published" and abs(res["age_ms"]) < 500
    res = await sink.control(_pause(made_at=_now_ms() + 5000 - 2500, clock="registry", action_id="a-3"))
    assert res["result"] == "dropped_stale"
    res = await sink.control(_pause(made_at=_now_ms() + 2000, action_id="a-4"))    # the proxy's clock, in the future
    assert res["result"] == "dropped_unjudgeable"
    assert [json.loads(p[2])["actions"][0]["actionId"] for p in broker.published] == ["a-2"]
    await sink.stop()


async def test_no_control_topic_means_no_control_client(broker, tmp_path):
    sink = await _started(_cfg(tmp_path, control=False))
    assert [link.settings.client_id for link in broker.links] == [CID]
    res = await sink.control(_pause())
    assert res["result"] == "refused" and "not on this sink's list" in res["detail"]
    await sink.stop()


async def test_the_same_instruction_twice_is_published_once(broker, tmp_path):
    sink = await _started(_cfg(tmp_path))
    first = await sink.control(_pause(source="events:dlv-1"))
    again = await sink.control(_pause(source="events:dlv-1"))
    assert (first["result"], again["result"]) == ("published", "dropped_repeat")
    assert len(broker.published) == 1
    await sink.stop()


async def test_an_instruction_may_not_ask_to_live_longer_than_the_limit(broker, tmp_path):
    cfg = _cfg(tmp_path)
    cfg["control"] = {"max_age_ms": 20000}
    with pytest.raises(PluginError):
        MqttSink(cfg, Ctx())
    cfg["control"] = {"max_age_ms": 10000}
    MqttSink(cfg, Ctx())
    sink = await _started(_cfg(tmp_path))
    for asked in (20000, 0, -1, 1.5, True, "2000"):
        res = await sink.control(_pause(max_age_ms=asked, action_id=f"a-{asked}"))
        assert res["result"] == "refused" and "max_age_ms" in res["detail"], (asked, res)
    assert broker.published == []
    await sink.stop()


# ── the runtime: a control mapping from the registry's signed events ──────────────────────────────

def _port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _delivery(i, *, at=None):
    """A delivery as the registry's webhook service sends it: signed as sent (hex HMAC-SHA256)."""
    doc = {"id": f"dlv-{i}", "event": "fleet.pause", "agent_did": F.DID,
           "timestamp": (at or datetime.now(timezone.utc)).isoformat(),
           "data": {"manufacturer": "acme", "serial": "agv-7", "action_id": f"a-{i}", "event_id": f"evt-{i}"}}
    body = json.dumps(doc, sort_keys=True)
    return body, hmac.new(HOOK.encode(), body.encode(), hashlib.sha256).hexdigest()


async def _post(port, body, sig):
    async with httpx.AsyncClient() as http:
        return await http.post(f"http://127.0.0.1:{port}/in/tp", content=body.encode(),
                               headers={"Content-Type": "application/json", "X-TheProtocol-Signature": sig})


def _control_spec(tmp_path, port, *, to="fleet", sinks=None, actions=None):
    (tmp_path / "hook.txt").write_text(HOOK)
    sources = {"events": {"type": "theprotocol_events",
                          "config": {"listen": f"127.0.0.1:{port}", "path": "/in/tp", "secret": "file:hook.txt"}}}
    return F.spec_doc(
        tmp_path, actions={} if actions is None else actions, sources=sources,
        sinks={"fleet": {"type": "mqtt", "config": _cfg(tmp_path)}} if sinks is None else sinks,
        mappings=[{"name": "pause", "version": 1, "from": "events", "to": to, "lane": "control",
                   "fields": {"topic": "instant",
                              "vars": {"manufacturer": "$.payload.manufacturer", "serial_number": "$.payload.serial"},
                              "payload": {"actions": [{"actionType": "startPause",
                                                       "actionId": "$.payload.action_id"}]}}}])


def _control_count(p, result):
    return p.counters.get(("tp_proxy_control_total", (("result", result), ("sink", "fleet"))), 0)


async def test_a_control_mapping_from_the_registrys_events_reaches_the_control_lane_and_never_the_outbox(broker,
                                                                                                          tmp_path):
    from theprotocol.proxy.runtime import Proxy
    from theprotocol.proxy.spec import parse
    port = _port()
    p = Proxy(parse(_control_spec(tmp_path, port), base=tmp_path), transport=F.FakeRegistry().transport,
              service=False, poll_s=0.01)
    stop = asyncio.Event()
    task = asyncio.ensure_future(p.run(stop=stop))
    try:
        await _until(lambda: p.sources["events"].port and p.targets["fleet"].status["control"]["connected"],
                     what="the receiver and the control lane")
        body, sig = _delivery(1)
        assert (await _post(port, body, sig)).status_code == 202
        assert _control_count(p, "dropped_unjudgeable") == 1     # the registry's clock is not measured yet
        p.clock_offset_ms = 0.0
        body, sig = _delivery(2)
        assert (await _post(port, body, sig)).status_code == 202
        await _until(lambda: broker.published, what="the publication")
        [(client, topic, payload, qos, retain, _)] = broker.published
        assert (client, topic, qos, retain) == (f"{CID}-control", INSTANT, 0, False)
        assert json.loads(payload) == {"actions": [{"actionType": "startPause", "actionId": "a-2"}]}
        assert (await _post(port, body, sig)).status_code == 202          # the registry sends a delivery again
        body, sig = _delivery(3, at=datetime.now(timezone.utc) - timedelta(seconds=10))
        assert (await _post(port, body, sig)).status_code == 202
        assert [_control_count(p, r) for r in ("published", "dropped_repeat", "dropped_stale")] == [1, 1, 1]
        assert len(broker.published) == 1
        assert p.outbox.counts() == {"pending": 0, "done": 0, "dead": 0}   # nothing to replay
    finally:
        stop.set()
        await asyncio.wait_for(task, 5)


def test_a_control_mapping_takes_only_signed_instructions_into_a_sink_that_has_the_lane(tmp_path, monkeypatch):
    from theprotocol.proxy import plugins
    from theprotocol.proxy.spec import SpecError, parse
    monkeypatch.setitem(plugins.BUILTINS["source"], "list_source", "proxy_fake:ListSource")
    port = _port()
    parse(_control_spec(tmp_path, port), base=tmp_path)            # the registry's signed events: taken
    doc = _control_spec(tmp_path, port)
    doc["sources"]["events"] = {"type": "list_source", "config": {"items": []}}
    with pytest.raises(SpecError) as e:
        parse(doc, base=tmp_path)
    assert "mappings[0].lane: a control-lane mapping takes only signed instructions" in str(e.value)
    evidence = {"export": {"type": "evidence", "config": {"dir": str(tmp_path / "export"),
                                                          "signing_key": "file:evidence.pem"}}}
    with pytest.raises(SpecError) as e:
        parse(_control_spec(tmp_path, port, to="export", sinks=evidence), base=tmp_path)
    assert "mappings[0].lane: the sink 'export' (evidence) has no control lane" in str(e.value)
    attest = {"attest": {"type": "attestation", "config": {"attestation_type": "test.reading"}}}
    with pytest.raises(SpecError) as e:
        parse(_control_spec(tmp_path, port, to="attest", actions=attest), base=tmp_path)
    assert "mappings[0].lane: the control lane is a sink's: 'attest' is an action" in str(e.value)


# ── the stamp (V0683 83-PH, M2): VDA 5050's headerId and timestamp, filled by the sink ──────────────────────────────

STAMPED_SCHEMA = {
    "type": "object", "required": ["headerId", "timestamp", "orderId"], "additionalProperties": False,
    "properties": {"headerId": {"type": "integer", "minimum": 0},
                   "timestamp": {"type": "string", "pattern": r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$"},
                   "orderId": {"type": "string"}, "nodes": {"type": "array"}}}
STAMPED_INSTANT = {
    "type": "object", "required": ["headerId", "timestamp", "actions"], "additionalProperties": False,
    "properties": {"headerId": {"type": "integer"}, "timestamp": {"type": "string"}, "actions": {"type": "array"}}}


def _stamped_cfg(tmp_path, **kw):
    order, order_pin = _schema(tmp_path, "stamped", STAMPED_SCHEMA)
    instant, instant_pin = _schema(tmp_path, "stamped-instant", STAMPED_INSTANT)
    stamp = {"counter": "headerId", "time": "timestamp"}
    topics = {"order": {"template": "uagv/v2/{manufacturer}/{serial_number}/order", "schema_file": order,
                        "schema_sha256": order_pin, "stamp": stamp},
              "instant": {"template": "uagv/v2/{manufacturer}/{serial_number}/instantActions", "lane": "control",
                          "schema_file": instant, "schema_sha256": instant_pin, "stamp": stamp}}
    cfg = {"host": "broker.test", "client_id": CID, "topics": topics, "puback_timeout_s": 0.3,
           "connect_timeout_s": 0.3}
    cfg.update(kw)
    return cfg


def _sent(broker, topic):
    return [json.loads(p[2]) for p in broker.published if p[1] == topic]


async def test_a_stamp_counts_each_rendered_topic_from_0_and_fills_the_time_before_the_schema_check(broker, tmp_path):
    sink = MqttSink(_stamped_cfg(tmp_path), Ctx())
    for i in range(3):
        out = await sink.deliver(_event(_order(f"o-{i}", headerId=99, timestamp="old")), key=f"k-{i}", dry_run=False)
        assert out.status == "done"
    other = _order("o-x")
    other["vars"]["serial_number"] = "agv-8"
    await sink.deliver(_event(other), key="k-x", dry_run=False)
    sent = _sent(broker, ORDER)
    assert [m["headerId"] for m in sent] == [0, 1, 2], "the mapping's own value is replaced"
    assert all(m["timestamp"] != "old" and m["timestamp"].endswith("Z") and len(m["timestamp"]) == 24 for m in sent)
    assert [m["headerId"] for m in _sent(broker, "uagv/v2/acme/agv-8/order")] == [0], "a counter per rendered topic"
    await sink.stop()


async def test_the_counter_moves_on_only_for_a_message_handed_to_the_broker(broker, tmp_path):
    sink = MqttSink(_stamped_cfg(tmp_path), Ctx())
    out = await sink.deliver(_event(_order("dry")), key="k-dry", dry_run=True)
    assert out.status == "dry_run"
    with pytest.raises(Refused):
        await sink.deliver(_event({**_order("bad"), "payload": {"orderId": 7}}), key="k-bad", dry_run=False)
    await sink.deliver(_event(_order("o-1")), key="k-1", dry_run=False)
    await _down(sink, broker)
    with pytest.raises(Retry):
        await sink.deliver(_event(_order("o-2")), key="k-2", dry_run=False)
    broker.reconnect()
    await _until(lambda: sink.status["record"]["connected"], what="the record lane back")
    await sink.deliver(_event(_order("o-2")), key="k-2", dry_run=False)
    assert [(m["orderId"], m["headerId"]) for m in _sent(broker, ORDER)] == [("o-1", 0), ("o-2", 1)]
    await sink.stop()


async def test_the_control_lane_stamps_each_instruction_it_publishes(broker, tmp_path):
    sink = await _started(_stamped_cfg(tmp_path))
    old = await sink.control(_pause(made_at=_now_ms() - 60_000, action_id="stale", source="t:stale"))
    assert old["result"] == "dropped_stale"
    for i in range(2):
        res = await sink.control(_pause(action_id=f"a-{i}", source=f"t:{i}"))
        assert res["result"] == "published"
    assert [(m["actions"][0]["actionId"], m["headerId"]) for m in _sent(broker, INSTANT)] == [("a-0", 0), ("a-1", 1)]
    assert sink.check_control(_pause(action_id="a-9")) is None
    await sink.stop()


@pytest.mark.parametrize("stamp,problem", [
    ({}, "stamp"),
    ({"counter": "headerId", "time": "headerId"}, "stamp"),
    ({"counter": "header.id"}, "stamp"),
    ({"sequence": "headerId"}, "stamp"),
    ({"counter": "tp_key"}, "key_field"),
])
def test_a_stamp_names_distinct_top_level_fields_and_never_the_key_field(tmp_path, stamp, problem):
    cfg = _stamped_cfg(tmp_path, key_field="tp_key")
    cfg["topics"]["order"]["stamp"] = stamp
    with pytest.raises(PluginError, match=problem):
        MqttSink(cfg, Ctx())
