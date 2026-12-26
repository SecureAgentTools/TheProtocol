"""87-OU: the OPC UA source, against a machine of the test's own (tests/opcua_fake.py), without the network and without asyncua.

What a subscription gives the source, and what it makes of it: the value and the server's two times, the same record id
for the same value read again, and, above all, a GAP written into the stream whenever the source cannot have seen
everything (the session dropped, the server restarted, the subscription was lost, a queue overflowed, the proxy itself was
stopped). The deny list at connect time (a node whose browse name, type or parents are a safety controller's) and the
refusals are here too. The same properties against a real OPC UA server process are in tests/test_proxy_opcua_server.py.
"""
from __future__ import annotations

import asyncio
import base64
import datetime
import logging
import uuid
from pathlib import Path

import pytest

import opcua_fake as O
from opcua_fake import Reader, until as _until
from theprotocol.proxy.opcua.link import to_json
from theprotocol.proxy.plugins import PluginError, available, load
from theprotocol.proxy.sources.opcua import OpcUaSource
from theprotocol.proxy.testing import FakeContext, check_class, check_source

PASSWORD = "plant-floor-password-7c2e91"
STATE, PARTS, ENERGY = "s=Press1.State", "s=Press1.Parts", "s=Press1.EnergyKwh"


@pytest.fixture(scope="module")
def pki(tmp_path_factory):
    return O.make_pki(tmp_path_factory.mktemp("opcua-src-pki"))


def _cfg(pki, **kw):
    cfg = {"endpoint": "opc.tcp://press1.plant.local:4840/press",
           "security": {"policy": "Basic256Sha256", "certificate_file": pki["client"], "private_key": f"file:{pki['client_key']}",
                        "server_certificates": [pki["server"]]},
           "user": {"username": "tp-reader", "password": "env:PRESS_PASSWORD"},
           "check_every_s": 0.05,
           "nodes": [{"name": "state", "node": f"nsu=urn:plant:press;{STATE}"},
                     {"name": "parts", "node": f"nsu=urn:plant:press;{PARTS}"}]}
    cfg.update(kw)
    return cfg


def _ctx(**kw):
    return FakeContext(secrets={"env:PRESS_PASSWORD": PASSWORD}, **kw)


def _on(machine):
    return type("OpcUaOnFake", (OpcUaSource,), {"link_factory": staticmethod(machine.link), "reconnect_min_s": 0.02,
                                                "reconnect_max_s": 0.08})


def _machine(**values):
    return O.FakeMachine({"s=Press1.State": "Idle", "s=Press1.Parts": 0, "s=Press1.EnergyKwh": 1.0, **values})


async def _started(cls, cfg, ctx):
    src = cls(cfg, ctx)
    await src.start()
    await _until(lambda: src.status["subscribed"], what="the subscription")
    return src


def _kinds(recs):
    return [r.payload["kind"] for r in recs]


def _gaps(recs):
    return [r.payload for r in recs if r.payload["kind"] == "gap"]


# ── the plugin ────────────────────────────────────────────────────────────────

def test_it_keeps_the_interface_and_the_core_finds_it_by_name():
    check_class(OpcUaSource, "source")
    assert load("source", "opcua") is OpcUaSource
    assert available("source")["opcua"] == "theprotocol.proxy.sources.opcua:OpcUaSource"
    props = OpcUaSource.config_schema["properties"]
    assert props["user"]["properties"]["password"]["x-secret"] is True
    assert props["security"]["properties"]["private_key"]["x-secret"] is True
    assert props["security"]["properties"]["key_password"]["x-secret"] is True
    assert OpcUaSource.config_schema["additionalProperties"] is False
    assert props["security"]["additionalProperties"] is False


async def test_it_passes_the_shipped_source_contract(pki):
    m = _machine()
    cfg = _cfg(pki, user={"certificate": True}, finish_after_idle_s=0.3)
    got = await check_source(_on(m), cfg, limit=10)
    assert sorted(r.payload["name"] for r in got) == ["parts", "state"]
    assert all(r.payload["kind"] == "value" for r in got)


def test_values_become_json_without_losing_a_reading():
    class Text:
        Text, Locale = "Running", "en"

    class Name:
        Name, NamespaceIndex = "Press1", 2

    class Node:
        NamespaceIndex = 2

        def to_string(self):
            return "ns=2;s=Press1"

    class Status:
        name, value = "Good", 0

    class Odd:
        pass

    when = datetime.datetime(2026, 12, 19, 22, 0, 0, 123000, tzinfo=datetime.timezone.utc)
    u = uuid.UUID("09087e75-8e5e-499b-954f-f2a9603db28a")
    assert to_json(None) is None and to_json(True) is True and to_json(5) == 5 and to_json("x") == "x" and to_json(1.5) == 1.5
    assert to_json(float("nan")) == "NaN" and to_json(float("inf")) == "Infinity" and to_json(float("-inf")) == "-Infinity"
    assert to_json(b"\x00\xff") == {"base64": base64.b64encode(b"\x00\xff").decode()}
    assert to_json(when) == "2026-12-19T22:00:00.123Z"
    assert to_json(when.replace(tzinfo=None)) == "2026-12-19T22:00:00.123Z"
    assert to_json(u) == str(u)
    assert to_json([1, [2.5, float("nan")], b"a"]) == [1, [2.5, "NaN"], {"base64": "YQ=="}]
    assert to_json(Text()) == "Running" and to_json(Name()) == "Press1" and to_json(Node()) == "ns=2;s=Press1"
    assert to_json(Status()) == 0
    assert to_json(Odd()) == {"unsupported": "Odd"}


# ── what a record is ────────────────────────────────────────────────────────────

async def test_a_value_record_carries_the_value_and_both_times_and_ours(pki):
    m = _machine()
    src = await _started(_on(m), _cfg(pki), _ctx())
    r = Reader(src)
    first = await r.take(2)
    assert sorted(x.payload["name"] for x in first) == ["parts", "state"]
    m.set(STATE, "Running")
    rec, = await r.take()
    p = rec.payload
    assert p["kind"] == "value" and p["name"] == "state" and p["value"] == "Running"
    assert p["node"] == "nsu=urn:plant:press;s=Press1.State"
    assert p["status"] == "Good" and p["status_code"] == 0
    assert p["source_time"].endswith("Z") and p["server_time"].endswith("Z") and p["received_at"].endswith("Z")
    assert p["server_time"] > p["source_time"]                      # the two clocks are kept apart
    assert rec.observed_at is not None and rec.observed_at.tzinfo is not None
    assert rec.record_id.startswith("state@")
    await src.stop()


async def test_the_same_value_is_the_same_record_and_a_new_one_is_not(pki):
    m = _machine()
    ctx1, ctx2 = _ctx(), _ctx()
    src = await _started(_on(m), _cfg(pki), ctx1)
    first = await Reader(src).take(2)
    await src.stop()
    src2 = await _started(_on(m), _cfg(pki), ctx2)
    again = await Reader(src2).take(2)
    await src2.stop()
    assert sorted(x.record_id for x in first) == sorted(x.record_id for x in again)     # unchanged: the outbox keeps one
    m.set(STATE, "Running", at=m.now)                                                   # the same time, another value
    src3 = await _started(_on(m), _cfg(pki), _ctx())
    third = await Reader(src3).take(2)
    await src3.stop()
    assert {x.record_id for x in third} != {x.record_id for x in first}


async def test_a_bad_status_is_carried_not_dropped(pki):
    m = _machine()
    src = await _started(_on(m), _cfg(pki), _ctx())
    r = Reader(src)
    await r.take(2)
    m.set(STATE, None, status="BadSensorFailure", status_code=0x80020000)
    rec, = await r.take()
    assert rec.payload["status"] == "BadSensorFailure" and rec.payload["status_code"] == 0x80020000 and rec.payload["value"] is None
    await src.stop()


# ── a gap is recorded as a gap ──────────────────────────────────────────────────

async def test_a_lost_session_is_a_gap_before_the_values_that_follow_it(pki):
    m = _machine()
    src = await _started(_on(m), _cfg(pki), _ctx())
    r = Reader(src)
    await r.take(2)
    m.set(PARTS, 1)
    last, = await r.take()
    m.break_sessions()
    m.values[PARTS] = 2                    # the machine made a part while the proxy was away
    m.now = m.now + datetime.timedelta(seconds=30)
    await _until(lambda: src.status["connects"] == 2, what="the second session")
    after = await r.take(3)
    assert after[0].payload["kind"] == "gap", _kinds(after)
    gap = after[0].payload
    assert gap["reason"] == "connection_lost"
    assert gap["from"] == last.payload["received_at"]               # the last time it knew it saw everything
    assert gap["from"] <= gap["to"]
    assert sorted(gap["nodes"]) == ["parts", "state"]
    assert _kinds(after[1:]) == ["value", "value"]
    assert src.status["gaps"] == 1
    await src.stop()


async def test_a_machine_that_is_down_for_a_while_makes_one_gap_not_one_per_try(pki):
    m = _machine()
    src = await _started(_on(m), _cfg(pki), _ctx())
    r = Reader(src)
    await r.take(2)
    last = r.got[-1].payload["received_at"]
    m.down = True
    m.break_sessions()
    await _until(lambda: src.status["last_error"] is not None and not src.status["connected"], what="the loss")
    await asyncio.sleep(0.3)                                       # many tries
    assert src.status["last_error"] and "does not answer" in src.status["last_error"]
    m.down = False
    await _until(lambda: src.status["connected"], what="the machine back")
    got = await r.take(3)
    assert _kinds(got) == ["gap", "value", "value"]
    assert got[0].payload["from"] == last                           # not moved on by the failed tries
    assert src.status["last_error"] is None                         # cleared by the session that succeeded
    assert len(_gaps(r.got)) == 1
    await src.stop()


async def test_a_server_that_restarted_is_a_gap_named_for_it(pki):
    m = _machine()
    src = await _started(_on(m), _cfg(pki), _ctx())
    r = Reader(src)
    await r.take(2)
    m.start_time = m.start_time + datetime.timedelta(minutes=5)     # the session still answers; the server is a new one
    await _until(lambda: src.status["connects"] == 2, what="the new session")
    got = await r.take(3)
    assert got[0].payload["kind"] == "gap" and got[0].payload["reason"] == "server_restart"
    await src.stop()


async def test_a_restart_that_dropped_the_session_is_the_same_gap(pki):
    m = _machine()
    src = await _started(_on(m), _cfg(pki), _ctx())
    r = Reader(src)
    await r.take(2)
    m.restart()
    await _until(lambda: src.status["connects"] == 2, what="the new session")
    got = await r.take(3)
    assert got[0].payload["kind"] == "gap" and got[0].payload["reason"] == "server_restart"
    await src.stop()


async def test_a_subscription_the_server_dropped_is_a_gap_and_a_new_session(pki):
    m = _machine()
    src = await _started(_on(m), _cfg(pki), _ctx())
    r = Reader(src)
    await r.take(2)
    m.lose_subscription()
    await _until(lambda: src.status["connects"] == 2, what="the new session")
    got = await r.take(3)
    assert got[0].payload["kind"] == "gap" and got[0].payload["reason"] == "subscription_lost"
    await src.stop()


async def test_a_queue_that_overflowed_is_a_gap_for_that_node_before_its_value(pki):
    m = _machine()
    src = await _started(_on(m), _cfg(pki), _ctx())
    r = Reader(src)
    await r.take(2)
    m.set(PARTS, 40, overflow=True, status="GoodOverflow", status_code=0x00000480)
    got = await r.take(2)
    assert got[0].payload["kind"] == "gap" and got[0].payload["reason"] == "queue_overflow"
    assert got[0].payload["nodes"] == ["parts"]
    assert got[1].payload["kind"] == "value" and got[1].payload["value"] == 40
    await src.stop()


async def test_a_proxy_that_was_stopped_and_started_is_a_gap_from_what_it_last_committed(pki):
    m = _machine()
    ctx = _ctx()
    src = await _started(_on(m), _cfg(pki), ctx)
    r = Reader(src)
    await r.take(2)
    m.set(PARTS, 1)
    last, = await r.take()
    assert _gaps(r.got) == []                                       # a first run has no past to have missed
    await src.stop()
    m.set(PARTS, 2)                                                 # happened while the proxy was stopped
    src2 = await _started(_on(m), _cfg(pki), ctx)                   # the same state: what a restart is
    r2 = Reader(src2)
    got = await r2.take(3)
    gap = got[0].payload
    assert gap["kind"] == "gap" and gap["reason"] == "restart"
    assert gap["from"] == last.payload["received_at"]               # the newest record the outbox held when it stopped
    assert got[0].record_id != r.got[0].record_id
    assert got[0].record_id.startswith("gap-r2-")                   # a gap's id carries the run it was written in
    await src2.stop()


async def test_a_gap_is_never_written_when_nothing_was_missed(pki):
    m = _machine()
    src = await _started(_on(m), _cfg(pki), _ctx())
    r = Reader(src)
    await r.take(2)
    for i in range(1, 6):
        m.set(PARTS, i)
    got = await r.take(5)
    assert _kinds(got) == ["value"] * 5
    await asyncio.sleep(0.2)                                        # several checks of the session
    assert src.status["gaps"] == 0 and src.status["connects"] == 1
    await src.stop()


# ── the deny list at connect time, and the refusals ──────────────────────────────

def _door_cfg(pki, ident="i=5001", **kw):
    return _cfg(pki, nodes=[{"name": "state", "node": f"nsu=urn:plant:press;{STATE}"},
                            {"name": "door", "node": f"nsu=urn:plant:press;{ident}"}], **kw)


@pytest.mark.parametrize("info,why", [
    ({"browse_name": "EStopCircuit"}, "emergency stop"),
    ({"browse_name": "Door", "type_name": "SafetyProviderType"}, "Safety"),
    ({"browse_name": "Door", "namespace_uri": "http://opcfoundation.org/UA/Safety/"}, "safety namespace"),
    ({"browse_name": "Door", "type_name": "AnyType", "type_namespace_uri": "http://opcfoundation.org/UA/Safety/"}, "safety namespace"),
    ({"browse_name": "Door", "parents": (("Cell1", None), ("SafetyController", None))}, "a parent of it"),
])
async def test_a_node_the_server_says_is_a_safety_controllers_is_refused_and_the_others_carry_on(pki, info, why):
    m = _machine()
    m.values["i=5001"] = True
    m.info("i=5001", **info)
    ctx = _ctx()
    src = await _started(_on(m), _door_cfg(pki), ctx)
    r = Reader(src)
    got = await r.take(1)
    assert got[0].payload["name"] == "state"
    assert src.status["denied"].keys() == {"door"} and why in src.status["denied"]["door"]
    assert src.status["nodes"] == ["state"]
    m.set("i=5001", False)                                          # the machine changes it: the source never subscribed
    m.set(STATE, "Running")
    nxt = await r.take()
    assert nxt[0].payload["name"] == "state" and nxt[0].payload["value"] == "Running"
    assert [it.name for it in m.sessions[0].sub.items] == ["state"]
    assert len(ctx.refusals) == 1 and "door" in ctx.refusals[0]["why"] and ctx.refusals[0]["name"] == "door"
    await src.stop()


async def test_the_sites_own_deny_list_is_read_at_connect_time_too(pki):
    m = _machine()
    m.values["i=5001"] = 1
    m.info("i=5001", browse_name="CoolantPump")
    src = await _started(_on(m), _door_cfg(pki, deny=["coolant"]), _ctx())
    assert "site's deny list" in src.status["denied"]["door"]
    await src.stop()


async def test_a_recipe_whose_every_node_is_refused_reads_nothing_and_says_so(pki):
    m = _machine()
    m.info("s=Press1.State", browse_name="EStop")
    m.info("s=Press1.Parts", browse_name="Safety")
    ctx = _ctx()
    src = _on(m)(_cfg(pki), ctx)
    await src.start()
    got = [rec async for rec in src.records()]
    assert got == []
    assert "every node of the recipe was refused" in src.status["last_error"]
    assert len(ctx.refusals) == 2
    await src.stop()


async def test_a_security_refusal_is_said_once_to_the_evidence_not_once_per_try(pki):
    m = _machine()
    m.refuse_open = "no secure session to opc.tcp://x under the pinned server certificate (BadSecurityChecksFailed)"
    ctx = _ctx()
    src = _on(m)(_cfg(pki), ctx)
    await src.start()
    await _until(lambda: len(m.opened) >= 4, what="several tries")
    assert len(ctx.refusals) == 1 and "BadSecurityChecksFailed" in ctx.refusals[0]["why"]
    assert src.status["connected"] is False and "BadSecurityChecksFailed" in src.status["last_error"]
    await src.stop()


# ── the connection is what the recipe said, and the secrets stay where they are ───────

async def test_the_session_is_opened_as_the_recipe_says(pki):
    m = _machine()
    src = await _started(_on(m), _cfg(pki, publishing_ms=250), _ctx())
    s = m.opened[0]
    assert s.endpoint == "opc.tcp://press1.plant.local:4840/press" and s.policy == "Basic256Sha256"
    assert s.application_uri == O.APP_URI and s.server_certificates == (pki["server"],)
    assert s.username == "tp-reader" and s.password == PASSWORD and s.user_certificate is False
    assert "RSA 2048" in repr(s.key) and "BEGIN" not in repr(s.key) and not hasattr(s.key, "private_bytes")
    items = {i.name: i for i in m.sessions[0].sub.items}
    assert items["state"].sampling_ms == 250 and items["state"].queue_size == 10 and items["state"].deadband is None
    await src.stop()


async def test_each_node_has_its_own_sampling_queue_and_dead_band(pki):
    m = _machine()
    nodes = [{"name": "state", "node": f"nsu=urn:plant:press;{STATE}", "sampling_ms": 100, "queue_size": 3},
             {"name": "energy_kwh", "node": f"nsu=urn:plant:press;{ENERGY}", "sampling_ms": 1000,
              "deadband": {"type": "absolute", "value": 0.05}},
             {"name": "load", "node": "nsu=urn:plant:press;s=Press1.Load", "deadband": {"type": "percent", "value": 2}}]
    src = await _started(_on(m), _cfg(pki, nodes=nodes, publishing_ms=500), _ctx())
    items = {i.name: i for i in m.sessions[0].sub.items}
    assert (items["state"].sampling_ms, items["state"].queue_size) == (100, 3)
    assert (items["energy_kwh"].sampling_ms, items["energy_kwh"].deadband) == (1000, ("absolute", 0.05))
    assert (items["load"].sampling_ms, items["load"].deadband) == (500, ("percent", 2.0))
    await src.stop()


async def test_a_client_certificate_is_the_user_when_the_recipe_says_so(pki):
    m = _machine()
    src = await _started(_on(m), _cfg(pki, user={"certificate": True}), _ctx())
    s = m.opened[0]
    assert s.user_certificate is True and s.username is None and s.password is None
    await src.stop()


async def test_nothing_secret_reaches_a_log_a_status_or_a_record(pki, caplog):
    m = _machine()
    ctx = _ctx()
    caplog.set_level(logging.DEBUG)
    src = await _started(_on(m), _cfg(pki), ctx)
    r = Reader(src)
    await r.take(2)
    m.break_sessions()
    await _until(lambda: src.status["connects"] == 2)
    await r.take(3)
    await src.stop()
    body = Path(pki["client_key"]).read_text().splitlines()[1]
    seen = repr(src.status) + "\n" + "\n".join(x.getMessage() for x in caplog.records) + "\n" + repr([x.payload for x in r.got])
    seen += "\n" + repr(ctx.refusals)
    assert PASSWORD not in seen and body not in seen and "BEGIN" not in seen


async def test_a_key_that_is_not_the_certificates_stops_the_start_and_names_why(pki, tmp_path):
    other = O.make_pki(tmp_path / "other")
    cfg = _cfg(pki)
    cfg["security"] = {**cfg["security"], "private_key": f"file:{other['client_key']}"}
    with pytest.raises(PluginError, match="not the key of the client certificate"):
        await _on(_machine())(cfg, _ctx()).start()
    cfg["security"] = {**_cfg(pki)["security"], "certificate_file": str(tmp_path / "missing.der")}
    with pytest.raises(PluginError, match="cannot be read"):
        await _on(_machine())(cfg, _ctx()).start()
    cfg["security"] = {**_cfg(pki)["security"], "server_certificates": [pki["server"]]}
    cfg["application_uri"] = "urn:someone:else"
    with pytest.raises(PluginError, match="not in the client certificate"):
        await _on(_machine())(cfg, _ctx()).start()


@pytest.mark.parametrize("change", [
    {"security": {"policy": "None"}}, {"security": {"policy": "Basic256"}}, {"user": {}}, {"nodes": []},
    {"nodes": [{"name": "estop", "node": "ns=2;i=1"}]},
])
def test_a_source_built_in_breach_of_a_rule_never_exists(pki, change):
    cfg = _cfg(pki)
    for k, v in change.items():
        cfg[k] = {**cfg[k], **v} if isinstance(v, dict) and isinstance(cfg.get(k), dict) and v else v
    with pytest.raises(PluginError):
        OpcUaSource(cfg, _ctx())


# ── the lifecycle ───────────────────────────────────────────────────────────────────

async def test_stop_ends_the_stream_and_closes_the_session(pki):
    m = _machine()
    src = await _started(_on(m), _cfg(pki), _ctx())
    r = Reader(src)
    await r.take(2)
    assert m.live() == 1
    await src.stop()
    assert m.live() == 0
    assert await r.drain() == []


async def test_it_finishes_after_it_has_been_quiet_when_asked_to(pki):
    m = _machine()
    src = await _started(_on(m), _cfg(pki, finish_after_idle_s=0.2), _ctx())
    got = [rec async for rec in src.records()]
    assert len(got) == 2
    await src.stop()


async def test_a_subscription_cannot_be_replayed(pki):
    src = _on(_machine())(_cfg(pki), _ctx())
    with pytest.raises(PluginError, match="does not replay"):
        await src.rewind("2026-12-19T22:00:00Z")
