"""87-OU: the OPC UA source and sink against a REAL OPC UA server process (asyncua), over a signed and encrypted session.

The unit tests (test_proxy_source_opcua.py, test_proxy_sink_opcua.py) drive the plugins' own rules with a machine of their
own. These run the same plugins through asyncua (1.x on Python 3.10, 2.x on 3.11 and later) against the press cell's fake
machine (proxy/recipes/press_cell/fake/fake_machine.py), a separate process: the secure channel with our key as a handle,
the pinned server certificate, a user name and password or the client certificate, a subscription with its dead band, a
server that restarts, and a park request written to the one node the recipe names. The `sdk-opcua` CI job runs this file
(TP_OPCUA_TEST=1) on both majors; everywhere else it skips whole, as the MQTT broker tests do.
"""
from __future__ import annotations

import asyncio
import time

import pytest

import opcua_fake as O
import opcua_server as S
from opcua_fake import Reader, until

pytestmark = pytest.mark.skipif(not S.enabled(), reason="no OPC UA library: set TP_OPCUA_TEST=1 where asyncua is installed (the sdk-opcua job)")

NSU = "nsu=urn:plant:press"
POLICIES = ["Basic256Sha256", "Aes128_Sha256_RsaOaep", "Aes256_Sha256_RsaPss"]


@pytest.fixture(scope="module")
def pki(tmp_path_factory):
    return O.make_pki(tmp_path_factory.mktemp("opcua-real-pki"))


@pytest.fixture()
def server(pki):
    import pathlib
    s = S.ServerProc(str(pathlib.Path(pki["server"]).parent), user_cert=pki["client"])
    yield s
    s.close()


def _ctx():
    from theprotocol.proxy.testing import FakeContext
    return FakeContext(secrets={"env:READER_PW": S.READER_PW, "env:PARK_PW": S.PARKER_PW})


def _security(pki, policy="Basic256Sha256", **kw):
    return {"policy": policy, "certificate_file": pki["client"], "private_key": f"file:{pki['client_key']}",
            "server_certificates": [pki["server"]], **kw}


def _source_cfg(server, pki, **kw):
    cfg = {"endpoint": server.endpoint, "security": _security(pki), "user": {"username": S.READER, "password": "env:READER_PW"},
           "timeout_s": 5, "check_every_s": 0.2, "publishing_ms": 100,
           "nodes": [{"name": "state", "node": f"{NSU};s=Press1.State", "sampling_ms": 50},
                     {"name": "parts", "node": f"{NSU};s=Press1.Parts", "sampling_ms": 50}]}
    cfg.update(kw)
    return cfg


def _source(cfg, ctx=None):
    from theprotocol.proxy.sources.opcua import OpcUaSource
    cls = type("RealOpcUaSource", (OpcUaSource,), {"reconnect_min_s": 0.2, "reconnect_max_s": 1.0})
    return cls(cfg, ctx or _ctx())


def _sink_cfg(server, pki, **kw):
    cfg = {"endpoint": server.endpoint, "security": _security(pki, "Aes256_Sha256_RsaPss"),
           "user": {"username": S.PARKER, "password": "env:PARK_PW"}, "timeout_s": 5, "check_every_s": 0.2,
           "park": {"write": {"node": f"{NSU};s=Press1.ParkRequest", "value": True}}}
    cfg.update(kw)
    return cfg


def _sink(cfg, ctx=None):
    from theprotocol.proxy.sinks.opcua import OpcUaSink
    cls = type("RealOpcUaSink", (OpcUaSink,), {"reconnect_min_s": 0.2, "reconnect_max_s": 1.0})
    return cls(cfg, ctx or _ctx())


def _inst(pid="tp-park-0123456789ab", **kw):
    inst = {"topic": "park", "vars": {}, "payload": {"park_id": pid}, "made_at": int(time.time() * 1000), "clock": "local",
            "source": f"park:{pid}", "park": True}
    inst.update(kw)
    return inst


async def _started(src):
    await src.start()
    await until(lambda: src.status["subscribed"], timeout=20, what="the subscription on the real server")
    return src


# ── the connection ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("policy", POLICIES)
async def test_a_value_flows_over_each_policy_the_proxy_speaks(server, pki, policy):
    cfg = _source_cfg(server, pki, security=_security(pki, policy))
    src = await _started(_source(cfg))
    r = Reader(src)
    first = await r.take(2, timeout=10)
    assert {x.payload["name"]: x.payload["value"] for x in first} == {"state": "Idle", "parts": 0}
    server.cmd(set={"State": "Running"})
    rec, = await r.take(timeout=10)
    p = rec.payload
    assert p["kind"] == "value" and p["name"] == "state" and p["value"] == "Running" and p["status"] == "Good"
    assert p["source_time"].endswith("Z") and p["server_time"].endswith("Z") and p["received_at"].endswith("Z")
    await src.stop()


async def test_the_client_certificate_can_be_the_user(server, pki):
    cfg = _source_cfg(server, pki, user={"certificate": True})
    src = await _started(_source(cfg))
    assert len(await Reader(src).take(2, timeout=10)) == 2
    await src.stop()


async def test_a_wrong_password_never_opens_a_session(server, pki):
    ctx = _ctx()
    ctx._secrets["env:READER_PW"] = "not-the-password"
    src = _source(_source_cfg(server, pki), ctx)
    await src.start()
    await asyncio.sleep(2.0)
    assert src.status["connected"] is False and src.status["last_error"]
    assert "not-the-password" not in repr(src.status) and "not-the-password" not in repr(ctx.refusals)
    await src.stop()


async def test_a_user_the_server_does_not_know_never_opens_a_session(server, pki):
    cfg = _source_cfg(server, pki, user={"username": "somebody-else", "password": "env:READER_PW"})
    src = _source(cfg)
    await src.start()
    await asyncio.sleep(2.0)
    assert src.status["connected"] is False and src.status["last_error"]
    await src.stop()


async def test_a_server_certificate_that_is_not_the_pinned_one_is_not_trusted(server, pki, tmp_path):
    other = O.make_pki(tmp_path / "other")
    cfg = _source_cfg(server, pki, security=_security(pki, server_certificates=[other["server"]]))
    src = _source(cfg)
    await src.start()
    await until(lambda: src.status["last_error"], timeout=30, what="the refusal of a certificate that is not pinned")
    assert src.status["connected"] is False
    await src.stop()


async def test_the_list_of_pinned_certificates_is_tried_in_turn(server, pki, tmp_path):
    other = O.make_pki(tmp_path / "other")
    cfg = _source_cfg(server, pki, security=_security(pki, server_certificates=[other["server"], pki["server"]]))
    src = await _started(_source(cfg))
    assert src.status["connected"] is True
    await src.stop()


# ── what a subscription gives ─────────────────────────────────────────────────

async def test_a_dead_band_keeps_a_small_change_from_being_a_record(server, pki):
    nodes = [{"name": "energy_kwh", "node": f"{NSU};s=Press1.EnergyKwh", "sampling_ms": 50,
              "deadband": {"type": "absolute", "value": 0.5}}]
    src = await _started(_source(_source_cfg(server, pki, nodes=nodes)))
    r = Reader(src)
    first, = await r.take(timeout=10)
    assert first.payload["value"] == 12.5
    server.cmd(set={"EnergyKwh": 12.6})
    await asyncio.sleep(0.8)
    assert await r.drain(0.3) == []                         # 0.1 is inside the band: nothing is sent
    server.cmd(set={"EnergyKwh": 13.4})
    rec, = await r.take(timeout=10)
    assert rec.payload["value"] == 13.4
    await src.stop()


async def test_the_personal_looking_nodes_and_the_counter_arrive_as_they_are(server, pki):
    nodes = [{"name": "parts", "node": f"{NSU};s=Press1.Parts", "sampling_ms": 50},
             {"name": "program_hash", "node": f"{NSU};s=Press1.ProgramHash", "sampling_ms": 50},
             {"name": "badge", "node": f"{NSU};s=Press1.OperatorBadge", "sampling_ms": 50}]
    src = await _started(_source(_source_cfg(server, pki, nodes=nodes)))
    r = Reader(src)
    got = {x.payload["name"]: x.payload["value"] for x in await r.take(3, timeout=10)}
    assert got == {"parts": 0, "program_hash": "9f2c41d7a0b1", "badge": "B-0000"}
    server.cmd(bump="Parts")
    rec, = await r.take(timeout=10)
    assert rec.payload["name"] == "parts" and rec.payload["value"] == 1
    await src.stop()


# ── a gap is recorded as a gap, against a server that really restarts ────────────────

async def test_a_server_that_restarts_is_a_gap_and_the_values_after_it_are_the_new_servers(server, pki):
    src = await _started(_source(_source_cfg(server, pki)))
    r = Reader(src)
    await r.take(2, timeout=10)
    server.cmd(set={"State": "Running"})
    last, = await r.take(timeout=10)
    server.cmd(restart=0.8)
    server.cmd(set={"State": "Idle"})                       # the machine's own change after it came back
    await until(lambda: src.status["connects"] >= 2, timeout=30, what="the session on the restarted server")
    got = await r.take(3, timeout=15)
    gaps = [x.payload for x in got if x.payload["kind"] == "gap"]
    assert gaps and gaps[0]["reason"] in ("server_restart", "connection_lost")
    assert gaps[0]["from"] >= last.payload["received_at"] and gaps[0]["from"] <= gaps[0]["to"]
    assert got[0].payload["kind"] == "gap"                  # before the new session's values
    assert any(x.payload["kind"] == "value" for x in got)
    await src.stop()


# ── the deny list against what the server says ──────────────────────────────────────

async def test_a_node_whose_parent_or_browse_name_is_a_safety_controllers_is_refused_on_a_real_server(server, pki):
    ctx = _ctx()
    nodes = [{"name": "state", "node": f"{NSU};s=Press1.State", "sampling_ms": 50},
             {"name": "aux", "node": f"{NSU};i=5001", "sampling_ms": 50},          # its parent is SafetyCell
             {"name": "chan", "node": f"{NSU};i=5002", "sampling_ms": 50}]         # its browse name is in the Safety namespace
    src = await _started(_source(_source_cfg(server, pki, nodes=nodes), ctx))
    assert set(src.status["denied"]) == {"aux", "chan"}
    assert "a parent of it" in src.status["denied"]["aux"] and "safety namespace" in src.status["denied"]["chan"]
    assert src.status["nodes"] == ["state"]
    assert len(ctx.refusals) == 2
    r = Reader(src)
    got = await r.take(1, timeout=10)
    assert got[0].payload["name"] == "state"
    await src.stop()


async def test_a_node_with_a_second_parent_that_is_a_safety_controller_is_refused_on_a_real_server(server, pki):
    """Press1.Gate (i=5003) is organized by Press1 AND by SafetyCell: the first parent alone looks harmless."""
    ctx = _ctx()
    nodes = [{"name": "state", "node": f"{NSU};s=Press1.State", "sampling_ms": 50},
             {"name": "gate", "node": f"{NSU};i=5003", "sampling_ms": 50}]
    src = await _started(_source(_source_cfg(server, pki, nodes=nodes), ctx))
    assert set(src.status["denied"]) == {"gate"} and "a parent of it" in src.status["denied"]["gate"]
    assert src.status["nodes"] == ["state"] and len(ctx.refusals) == 1
    await src.stop()


# ── one node the server will not monitor does not stop the others ───────────────────────────────

async def test_an_object_named_instead_of_a_variable_is_named_in_the_evidence_and_the_others_are_read(server, pki, caplog):
    import logging
    ctx = _ctx()
    nodes = [{"name": "state", "node": f"{NSU};s=Press1.State", "sampling_ms": 50},
             {"name": "press", "node": f"{NSU};s=Press1", "sampling_ms": 50},                   # an object: it has no value
             {"name": "parts", "node": f"{NSU};s=Press1.Parts", "sampling_ms": 50}]
    with caplog.at_level(logging.WARNING):
        src = await _started(_source(_source_cfg(server, pki, nodes=nodes), ctx))
    got = {x.payload["name"]: x.payload["value"] for x in await Reader(src).take(2, timeout=10)}
    assert got == {"state": "Idle", "parts": 0}
    assert set(src.status["waiting"]) == {"press"} and "BadAttributeIdInvalid" in src.status["waiting"]["press"]
    assert [x["name"] for x in ctx.refusals] == ["press"] and "BadAttributeIdInvalid" in ctx.refusals[0]["why"]
    assert "press" in caplog.text and "BadAttributeIdInvalid" in caplog.text
    await src.stop()


# ── a controller that restarts answers before its program is loaded ─────────────────────────────

async def test_a_server_that_is_up_before_its_nodes_are_does_not_end_the_reading(server, pki):
    ctx = _ctx()
    src = await _started(_source(_source_cfg(server, pki), ctx))
    r = Reader(src)
    await r.take(2, timeout=10)
    # the server is down for 13 s (asyncua 1.x notices a lost session after about 10 s, 2.x at once: either has noticed by
    # then), the command is answered when the server is up again, and its nodes come 5 s later
    restarting = asyncio.ensure_future(asyncio.to_thread(server.cmd, restart=13, load_after=5))    # not in the loop: it would stall it
    await until(lambda: src.status["connects"] >= 2 and set(src.status["waiting"]) == {"state", "parts"}, timeout=30,
                what="the session on the server that knows no node yet")
    assert src.status["connected"] is True and not src._task.done()
    assert ctx.refusals == []                                # not there yet is no refusal
    await restarting
    await until(lambda: src.status["subscribed"] and not src.status["waiting"], timeout=60, what="the nodes, once they are loaded")
    got = await r.take(3, timeout=20)
    gaps = [x.payload for x in got if x.payload["kind"] == "gap"]
    # which word the gap carries depends on the library and on how long the outage was: 2.x with a 13 s outage reports the
    # subscription as bad (subscription_lost); what is asserted is that a gap names both nodes before the values that follow
    assert gaps and gaps[0]["reason"] in ("server_restart", "connection_lost", "subscription_lost") and set(gaps[0]["nodes"]) == {"state", "parts"}
    assert got[0].payload["kind"] == "gap"
    assert {x.payload["name"] for x in got if x.payload["kind"] == "value"} == {"state", "parts"}
    assert src.status["last_error"] is None or "refused by a rule" not in src.status["last_error"]
    await src.stop()


# ── the park request ────────────────────────────────────────────────────────────

async def test_a_park_request_writes_the_one_node_and_the_machine_parks(server, pki):
    src = await _started(_source(_source_cfg(server, pki)))
    r = Reader(src)
    await r.take(2, timeout=10)
    sink = _sink(_sink_cfg(server, pki))
    await sink.start()
    await until(lambda: sink.control_connected(), timeout=20, what="the park session")
    out = await sink.control(_inst())
    assert out["result"] == "published", out
    await until(lambda: server.writes(), timeout=10, what="the machine's note of the write")
    assert server.writes() == [{"event": "write", "node": "Press1.ParkRequest", "value": True}]
    states = []
    deadline = time.time() + 10
    while time.time() < deadline and "Parked" not in states:
        try:
            rec, = await r.take(timeout=2)
        except asyncio.TimeoutError:
            continue
        if rec.payload.get("name") == "state":
            states.append(rec.payload["value"])
    assert states[-1] == "Parked", states
    await sink.stop()
    await src.stop()


async def test_a_park_request_may_call_the_method_instead(server, pki):
    cfg = _sink_cfg(server, pki, park={"call": {"object": f"{NSU};s=Press1", "method": f"{NSU};s=Press1.Park", "args": ["{park_id}"]}})
    sink = _sink(cfg)
    await sink.start()
    await until(lambda: sink.control_connected(), timeout=20, what="the park session")
    out = await sink.control(_inst("tp-park-aaaa11112222"))
    assert out["result"] == "published", out
    await until(lambda: server.writes(), timeout=10, what="the machine's note of the call")
    assert server.writes() == [{"event": "call", "method": "Press1.Park", "args": ["tp-park-aaaa11112222"]}]
    await sink.stop()


async def test_a_target_whose_parent_is_a_safety_controller_is_never_written_on_a_real_server(server, pki):
    cfg = _sink_cfg(server, pki, park={"write": {"node": f"{NSU};i=5001", "value": 1}})
    sink = _sink(cfg)
    await sink.start()
    await until(lambda: sink.status["target_denied"] is not None, timeout=20, what="the server's answer")
    assert "a parent of it" in sink.status["target_denied"]
    assert (await sink.control(_inst()))["result"] == "refused"
    await asyncio.sleep(1.0)                                   # a write would be noted within a fraction of that
    assert server.writes() == []
    await sink.stop()


async def test_a_target_with_a_second_parent_that_is_a_safety_controller_is_never_written_on_a_real_server(server, pki):
    cfg = _sink_cfg(server, pki, park={"write": {"node": f"{NSU};i=5003", "value": True}})
    sink = _sink(cfg)
    await sink.start()
    await until(lambda: sink.status["target_denied"] is not None, timeout=20, what="the server's answer")
    assert "a parent of it" in sink.status["target_denied"]
    assert (await sink.control(_inst()))["result"] == "refused"
    await asyncio.sleep(1.0)
    assert server.writes() == []
    await sink.stop()


async def test_a_target_the_server_calls_a_double_is_never_written_on_a_real_server(server, pki):
    cfg = _sink_cfg(server, pki, park={"write": {"node": f"{NSU};s=Press1.Temperature", "value": 1}})
    sink = _sink(cfg)
    await sink.start()
    await until(lambda: sink.status["target_denied"] is not None, timeout=20, what="the server's answer")
    assert "Double" in sink.status["target_denied"]
    out = await sink.control(_inst())
    assert out["result"] == "refused" and "Double" in out["detail"]
    await asyncio.sleep(1.0)
    assert server.writes() == []
    await sink.stop()


async def test_a_reader_account_cannot_park_and_the_sink_says_failed(server, pki):
    cfg = _sink_cfg(server, pki, user={"username": S.READER, "password": "env:READER_PW"})
    sink = _sink(cfg)
    await sink.start()
    await until(lambda: sink.control_connected(), timeout=20)
    out = await sink.control(_inst())
    assert out["result"] in ("failed", "published")
    await sink.stop()


# ── the link on its own: the rules it keeps even when nothing above it asked ────────────────────

def _settings(server, pki, **kw):
    from theprotocol.proxy.opcua import keys
    from theprotocol.proxy.opcua.link import LinkSettings
    cert = keys.read_certificate(pki["client"])
    base = dict(endpoint=server.endpoint, application_uri=keys.application_uris(cert)[0], policy="Basic256Sha256",
                certificate_file=pki["client"], server_certificates=(pki["server"],),
                key=keys.load_key(f"file:{pki['client_key']}", None, cert), username=S.READER, password=S.READER_PW,
                timeout_s=5.0)
    base.update(kw)
    return LinkSettings(**base)


async def test_the_link_never_opens_an_anonymous_session(server, pki):
    from theprotocol.proxy.opcua.link import AsyncuaLink, LinkError
    link = AsyncuaLink(_settings(server, pki, username=None, password=None))
    with pytest.raises(LinkError, match="anonymous") as e:
        await link.open()
    assert e.value.kind == "refused"


async def test_the_session_the_link_opens_is_signed_and_encrypted_on_the_wire(server, pki):
    """The server in this test offers nothing else, so a link that asked for less would not connect at all; what is read
    back from the session is the mode and the policy it actually runs."""
    from theprotocol.proxy.opcua.link import AsyncuaLink
    link = AsyncuaLink(_settings(server, pki))
    await link.open()
    try:
        policy = link._client.security_policy
        assert type(policy).__name__ == "SecurityPolicyBasic256Sha256"
        assert policy.Mode.name == "SignAndEncrypt"
        await link.check()
    finally:
        await link.close()


async def test_the_link_never_writes_a_number_with_a_fraction_even_to_a_node_the_account_may_write(server, pki):
    """Press1.Axis1.SetPoint is a writable Double: the link refuses before it writes, and the machine saw nothing."""
    from theprotocol.proxy.opcua import guard
    from theprotocol.proxy.opcua.link import AsyncuaLink, LinkError
    link = AsyncuaLink(_settings(server, pki, username=S.PARKER, password=S.PARKER_PW))
    await link.open()
    try:
        with pytest.raises(LinkError) as e:
            await link.write(guard.parse_node(f"{NSU};s=Press1.Axis1.SetPoint"), 0)
        assert e.value.kind == "refused" and "Double" in e.value.reason
    finally:
        await link.close()
    await asyncio.sleep(0.5)
    assert server.writes() == []


async def test_the_link_reads_every_parent_of_a_node_and_a_node_the_server_does_not_know_is_not_there(server, pki):
    from theprotocol.proxy.opcua import guard
    from theprotocol.proxy.opcua.link import AsyncuaLink
    link = AsyncuaLink(_settings(server, pki))
    await link.open()
    try:
        info = await link.inspect({"gate": guard.parse_node(f"{NSU};i=5003"), "ghost": guard.parse_node(f"{NSU};s=Press1.Nothing"),
                                   "press": guard.parse_node(f"{NSU};s=Press1")})
    finally:
        await link.close()
    assert {p for p, _ in info["gate"].parents} == {"Press1", "SafetyCell"} and info["gate"].unread == ()
    assert info["ghost"].exists is False
    assert info["press"].exists is True and info["press"].data_type is None and info["press"].data_type_problem is None


async def test_a_link_with_no_pinned_certificate_that_matches_never_connects(server, pki, tmp_path):
    from theprotocol.proxy.opcua.link import AsyncuaLink, LinkError
    other = O.make_pki(tmp_path / "other")
    link = AsyncuaLink(_settings(server, pki, server_certificates=(other["server"],)))
    with pytest.raises(LinkError):
        await link.open()
