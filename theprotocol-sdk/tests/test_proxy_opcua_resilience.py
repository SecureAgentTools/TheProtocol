"""87-OU, after the lead's read: what the OPC UA source and sink do when the machine is not whole, against a machine of the test's own.

A controller that restarts answers before its program is loaded; a server will not monitor every node it shows; a node has
more than one parent; a pause after one long outage must not stay long. Each case here was red on the first cut (tip
09e78e24) and is pinned by a deliberate break in the mutation harness. The same against a real OPC UA server process is in
tests/test_proxy_opcua_server.py.
"""
from __future__ import annotations

import asyncio
import logging

import pytest

import opcua_fake as O
from opcua_fake import Reader, until as _until
from test_proxy_sink_opcua import PARK_NODE, _cfg as _sink_cfg, _ctx as _sink_ctx, _inst, _on as _sink_on, _up as _sink_up
from test_proxy_source_opcua import PARTS, STATE, _cfg, _ctx, _gaps, _machine, _on, _started

PARK = "s=Press1.ParkRequest"


@pytest.fixture(scope="module")
def pki(tmp_path_factory):
    return O.make_pki(tmp_path_factory.mktemp("opcua-resilience-pki"))


def _values(recs, name=None):
    return [r.payload["value"] for r in recs if r.payload["kind"] == "value" and (name is None or r.payload["name"] == name)]


async def _ends(src, limit=10):
    """What the source gave before it ended: a source that does not end is a failed test, never a hung one."""
    async def run():
        return [rec async for rec in src.records()]
    return await asyncio.wait_for(run(), limit)


def _index(recs, pred):
    return next(i for i, r in enumerate(recs) if pred(r))


# ── 1: "not there yet" is not "refused" ────────────────────────────────────────────

async def test_a_controller_that_restarts_and_knows_no_node_for_a_moment_does_not_end_the_reading(pki):
    m = _machine()
    src = await _started(_on(m), _cfg(pki), _ctx())
    r = Reader(src)
    await r.take(2)
    for n in (STATE, PARTS):
        m.info(n, exists=False)                          # the server answers, its program is not loaded yet
    m.restart()
    await _until(lambda: src.status["connects"] == 2 and src.status["waiting"].keys() == {"state", "parts"}, what="the new session")
    await asyncio.sleep(0.3)                             # the source is still there, still asking
    assert not src._task.done() and src.status["subscribed"] is False and src.status["connected"] is True
    m.infos.clear()                                      # the program is loaded
    m.set(PARTS, 7)
    got = await r.drain(0.6)
    assert [(g["reason"], g["nodes"]) for g in _gaps(got)] == [("server_restart", ["state", "parts"])]
    assert _values(got, "parts") == [7] and _values(got, "state") == ["Idle"]
    assert got[0].payload["kind"] == "gap"               # the gap goes in before the values that follow it
    assert src.status["subscribed"] is True and src.status["waiting"] == {} and src.status["last_error"] is None
    await src.stop()


async def test_one_node_away_is_read_once_it_is_there_and_a_gap_names_it(pki):
    m = _machine()
    src = await _started(_on(m), _cfg(pki), _ctx())
    r = Reader(src)
    await r.take(2)
    m.info(PARTS, exists=False)
    m.restart()
    await _until(lambda: src.status["connects"] == 2 and src.status["subscribed"], what="the new session")
    assert src.status["waiting"].keys() == {"parts"} and src.status["nodes"] == ["state", "parts"]
    m.infos.clear()
    m.set(PARTS, 7)
    got = await r.drain(0.6)
    gaps = _gaps(got)
    assert [(g["reason"], g["nodes"]) for g in gaps] == [("server_restart", ["state"]), ("node_unavailable", ["parts"])]
    assert gaps[1]["from"] <= gaps[1]["to"]
    gap_at = _index(got, lambda x: x.payload["kind"] == "gap" and x.payload["reason"] == "node_unavailable")
    first_parts = _index(got, lambda x: x.payload["kind"] == "value" and x.payload["name"] == "parts")
    assert gap_at < first_parts                          # the gap is written before the node's first value
    assert _values(got, "parts") == [7]
    assert src.status["waiting"] == {}
    await src.stop()


async def test_a_node_that_was_never_there_at_the_start_is_named_by_a_gap_when_it_comes(pki):
    m = _machine()
    m.info(PARTS, exists=False)
    src = _on(m)(_cfg(pki), _ctx())
    await src.start()
    await _until(lambda: src.status["subscribed"] and src.status["waiting"].keys() == {"parts"}, what="the first session")
    r = Reader(src)
    first = await r.take(1)
    assert first[0].payload["name"] == "state"
    m.infos.clear()
    m.set(PARTS, 3)
    got = await r.drain(0.6)
    assert [(g["reason"], g["nodes"]) for g in _gaps(got)] == [("node_unavailable", ["parts"])]
    assert _values(got, "parts") == [3]
    await src.stop()


async def test_a_node_asked_for_again_is_asked_at_most_the_longest_pause_apart(pki):
    m = _machine()
    m.info(PARTS, exists=False)
    cls = type("Capped", (_on(m),), {"away_retry_max_s": 0.05})
    src = cls(_cfg(pki), _ctx())
    await src.start()
    await asyncio.sleep(1.2)
    asks = [c for c in m.inspect_calls if c == ["parts"]]
    assert len(asks) >= 12, len(asks)                   # 0.02, 0.04, then 0.05 apart; doubling without the limit would be 6
    await src.stop()


async def test_a_node_still_away_after_the_time_is_named_in_the_evidence_and_before_it_only_in_the_log(pki, caplog):
    m = _machine()
    m.info(PARTS, exists=False)
    ctx = _ctx()
    cls = type("Slow", (_on(m),), {"still_away_s": 0.3})
    with caplog.at_level(logging.WARNING):
        src = cls(_cfg(pki), ctx)
        await src.start()
        await _until(lambda: src.status["waiting"].keys() == {"parts"}, what="the first session")
        await asyncio.sleep(0.15)                          # several asks later, and short of the time
        assert ctx.refusals == []
        assert "parts" in caplog.text and "not there yet" in caplog.text
        await asyncio.sleep(0.6)
    assert len(ctx.refusals) == 1 and ctx.refusals[0]["name"] == "parts" and "still not read" in ctx.refusals[0]["why"]
    await src.stop()


async def test_the_source_still_ends_when_every_node_is_refused_by_a_rule_and_none_is_only_away(pki):
    m = _machine()
    m.info(STATE, browse_name="EStop")
    m.info(PARTS, browse_name="Safety")
    src = _on(m)(_cfg(pki), _ctx())
    await src.start()
    assert await _ends(src) == []
    assert "refused by a rule" in src.status["last_error"] and src.status["waiting"] == {}
    await src.stop()


async def test_a_rule_that_refuses_the_last_waiting_node_ends_the_source(pki):
    m = _machine()
    m.info(STATE, browse_name="EStop")
    m.info(PARTS, exists=False)
    src = _on(m)(_cfg(pki), _ctx())
    await src.start()
    await _until(lambda: src.status["waiting"].keys() == {"parts"}, what="the first session")
    m.info(PARTS, browse_name="Safety")                  # it arrives, and it is a safety controller's
    got = await _ends(src)
    assert got == [] and "refused by a rule" in src.status["last_error"]
    assert src.status["denied"].keys() == {"state", "parts"}
    await src.stop()


# ── 2: one node the server will not monitor ───────────────────────────────────────

async def test_one_node_the_server_will_not_monitor_is_named_and_the_others_are_read(pki, caplog):
    m = _machine()
    m.refuse_monitor[PARTS] = "BadAttributeIdInvalid"
    ctx = _ctx()
    with caplog.at_level(logging.WARNING):
        src = await _started(_on(m), _cfg(pki), ctx)
    r = Reader(src)
    got = await r.take(1)
    assert got[0].payload["name"] == "state"
    assert src.status["waiting"] == {"parts": "the server would not monitor it (BadAttributeIdInvalid)"}
    assert len(ctx.refusals) == 1 and ctx.refusals[0]["name"] == "parts" and "BadAttributeIdInvalid" in ctx.refusals[0]["why"]
    assert "BadAttributeIdInvalid" in caplog.text and "parts" in caplog.text
    m.set(STATE, "Running")
    assert (await r.take(1))[0].payload["value"] == "Running"
    m.refuse_monitor.clear()                             # the server takes it now: it was asked for again
    got = await r.drain(0.6)
    assert [(g["reason"], g["nodes"]) for g in _gaps(got)] == [("node_unavailable", ["parts"])]
    assert _values(got, "parts") == [0]
    assert len(ctx.refusals) == 1                        # said once
    await src.stop()


async def test_every_node_refused_by_the_server_keeps_the_session_and_asks_again(pki):
    m = _machine()
    m.refuse_monitor.update({STATE: "BadAttributeIdInvalid", PARTS: "BadFilterNotAllowed"})
    ctx = _ctx()
    src = _on(m)(_cfg(pki), ctx)
    await src.start()
    await _until(lambda: src.status["waiting"].keys() == {"state", "parts"}, what="the first session")
    await asyncio.sleep(0.2)
    assert not src._task.done() and src.status["subscribed"] is False
    assert {x["name"] for x in ctx.refusals} == {"state", "parts"}
    m.refuse_monitor.clear()
    r = Reader(src)
    got = await r.drain(0.6)
    assert sorted(_values(got, "state") + _values(got, "parts"), key=str) == [0, "Idle"]
    assert src.status["subscribed"] is True
    await src.stop()


async def test_a_node_the_account_may_not_read_is_named_and_the_others_are_read(pki):
    m = _machine()
    m.info(PARTS, problem="BadUserAccessDenied")
    ctx = _ctx()
    src = await _started(_on(m), _cfg(pki), ctx)
    r = Reader(src)
    assert (await r.take(1))[0].payload["name"] == "state"
    assert src.status["waiting"] == {"parts": "the server would not show it (BadUserAccessDenied)"}
    assert len(ctx.refusals) == 1 and "BadUserAccessDenied" in ctx.refusals[0]["why"]
    m.infos.clear()
    got = await r.drain(0.6)
    assert [(g["reason"], g["nodes"]) for g in _gaps(got)] == [("node_unavailable", ["parts"])]
    await src.stop()


# ── 3: what the deny list could not look at ─────────────────────────────────────────

async def test_a_parent_the_deny_list_could_not_read_is_said_once_and_the_node_is_read(pki):
    m = _machine()
    m.info(PARTS, browse_name="Parts", unread=("what is above ns=2;s=Press1 (BadUserAccessDenied)",))
    ctx = _ctx()
    src = await _started(_on(m), _cfg(pki), ctx)
    r = Reader(src)
    got = await r.take(2)
    assert sorted(x.payload["name"] for x in got) == ["parts", "state"]
    assert src.status["denied"] == {} and src.status["waiting"] == {}
    assert len(ctx.refusals) == 1 and ctx.refusals[0]["name"] == "parts"
    assert "could not look at what it belongs to" in ctx.refusals[0]["why"] and "BadUserAccessDenied" in ctx.refusals[0]["why"]
    m.break_sessions()                                    # a new session says nothing more about it
    await _until(lambda: src.status["connects"] == 2 and src.status["subscribed"], what="the second session")
    assert len(ctx.refusals) == 1
    await src.stop()


@pytest.mark.parametrize("parents", [
    (("Press1", None), ("SafetyController", None)),       # the safety controller is the SECOND parent
    (("SafetyController", None), ("Press1", None)),       # and the first
    (("Cell", None), ("Line3", None), ("Press1", None), ("Plant", None), ("SafetyCell", None)),     # far up
])
async def test_a_node_with_a_safety_controller_among_its_parents_is_refused_whichever_it_is(pki, parents):
    m = _machine()
    m.info(PARTS, browse_name="Parts", parents=parents)
    src = await _started(_on(m), _cfg(pki), _ctx())
    assert src.status["denied"].keys() == {"parts"} and "a parent of it" in src.status["denied"]["parts"]
    await src.stop()


# ── 4: a short loss after one long outage ─────────────────────────────────────────

async def _outage(m, up, connects):
    n = connects()
    m.break_sessions()
    t0 = asyncio.get_running_loop().time()
    await _until(lambda: connects() > n and up(), timeout=6, what="the session again")
    return asyncio.get_running_loop().time() - t0


async def test_the_source_waits_the_shortest_pause_again_after_one_long_outage(pki):
    m = _machine()
    cls = type("Source05", (_on(m),), {"reconnect_min_s": 0.02, "reconnect_max_s": 0.5})
    src = await _started(cls, _cfg(pki), _ctx())
    first = await _outage(m, lambda: src.status["subscribed"], lambda: src.status["connects"])
    m.down = True
    m.break_sessions()
    await asyncio.sleep(2.0)                              # the pause has doubled up to its longest, 0.5 s
    m.down = False
    await _until(lambda: src.status["subscribed"], timeout=6, what="the session after the outage")
    await asyncio.sleep(0.4)                              # a whole healthy session
    again = await _outage(m, lambda: src.status["subscribed"], lambda: src.status["connects"])
    assert first < 0.3 and again < 0.3, (first, again)
    await src.stop()


async def test_the_sink_waits_the_shortest_pause_again_after_one_long_outage(pki):
    m = O.FakeMachine()
    cls = type("Sink05", (_sink_on(m),), {"reconnect_min_s": 0.02, "reconnect_max_s": 0.5})
    sink = await _sink_up(cls, _sink_cfg(pki))
    first = await _outage(m, sink.control_connected, lambda: sink.status["connects"])
    m.down = True
    m.break_sessions()
    await asyncio.sleep(2.0)
    m.down = False
    await _until(sink.control_connected, timeout=6, what="the session after the outage")
    await asyncio.sleep(0.4)
    again = await _outage(m, sink.control_connected, lambda: sink.status["connects"])
    assert first < 0.3 and again < 0.3, (first, again)
    await sink.stop()


# ── 5: a park request is a flag, a code or a text ───────────────────────────────────

@pytest.mark.parametrize("data_type", ["Float", "Double"])
async def test_a_target_the_server_calls_a_float_or_a_double_is_never_written(pki, data_type):
    m = O.FakeMachine()
    m.info(PARK, browse_name="ParkFlag", namespace_uri=O.SERVER_URI, data_type=data_type)
    sink = _sink_on(m)(_sink_cfg(pki), _sink_ctx())
    await sink.start()
    await _until(lambda: sink.status["target_denied"] is not None, what="the server's answer")
    assert data_type in sink.status["target_denied"]
    out = await sink.control(_inst())
    assert out["result"] == "refused" and data_type in out["detail"] and m.writes == []
    await sink.stop()


@pytest.mark.parametrize("data_type", ["Boolean", "Int32", "UInt32", "String", "Byte"])
async def test_a_flag_a_code_or_a_text_is_written(pki, data_type):
    m = O.FakeMachine()
    m.info(PARK, browse_name="ParkRequest", namespace_uri=O.SERVER_URI, data_type=data_type)
    sink = await _sink_up(_sink_on(m), _sink_cfg(pki))
    assert (await sink.control(_inst()))["result"] == "published" and len(m.writes) == 1
    await sink.stop()


@pytest.mark.parametrize("node,ok", [
    ("Press1.FeedRate", False), ("Press1.Speed", False), ("Press1.Velocity", False), ("Press1.Axis1.Torque", False),
    ("Press1.ForceLimit", False), ("Press1.SpindleRpm", False), ("Press1.Drehzahl", False), ("Press1.Geschwindigkeit", False),
    ("Press1.Vorschub", False), ("Press1.Drehmoment", False), ("Press1.FEED_RATE", False),
    ("Press1.FeedHoldRequest", True), ("Press1.VorschubHalt", True), ("Press1.Vorschub_Halt", True), ("Press1.ParkPositionRequest", True), ("Press1.ParkRequest", True),
    ("Press1.Enforcement", True), ("Press1.Reinforced", True),
])
def test_the_node_a_park_request_writes_may_not_name_a_speed_a_feed_a_torque_or_a_force(pki, node, ok):
    from theprotocol.proxy.sinks.opcua import OpcUaSink
    cfg = _sink_cfg(pki, park={"write": {"node": f"nsu=urn:plant:press;s={node}", "value": True}})
    found = OpcUaSink.check_config(cfg)
    assert (found == []) is ok, found
    if not ok:
        assert any("park request is a flag, a code or a text" in p for p in found)


def test_the_method_a_park_request_calls_may_not_name_a_speed_either(pki):
    from theprotocol.proxy.sinks.opcua import OpcUaSink
    cfg = _sink_cfg(pki, park={"call": {"object": "nsu=urn:plant:press;s=Press1", "method": "nsu=urn:plant:press;s=Press1.SetFeedRate",
                                        "args": [True]}})
    assert any("feed" in p.lower() for p in OpcUaSink.check_config(cfg))


def test_a_namespace_that_says_speed_does_not_refuse_the_node(pki):
    from theprotocol.proxy.sinks.opcua import OpcUaSink
    cfg = _sink_cfg(pki, park={"write": {"node": "nsu=urn:speed-force:press;s=Press1.ParkRequest", "value": True}})
    assert OpcUaSink.check_config(cfg) == []


async def test_the_browse_name_the_server_gives_a_target_is_judged_too(pki):
    m = O.FakeMachine()
    m.info(PARK, browse_name="FeedRate", namespace_uri=O.SERVER_URI, data_type="Boolean")     # named by a number in the recipe
    sink = _sink_on(m)(_sink_cfg(pki, park={"write": {"node": "nsu=urn:plant:press;i=7001", "value": True}}), _sink_ctx())
    m.info("i=7001", browse_name="FeedRate", namespace_uri=O.SERVER_URI, data_type="Boolean")
    await sink.start()
    await _until(lambda: sink.status["target_denied"] is not None, what="the server's answer")
    assert "feed" in sink.status["target_denied"].lower() and m.writes == []
    await sink.stop()


# ── 3 (sink): a target whose surroundings could not be read ──────────────────────────

async def test_no_park_request_goes_to_a_target_until_its_parent_and_type_were_read(pki):
    m = O.FakeMachine()
    m.info(PARK, browse_name="ParkRequest", namespace_uri=O.SERVER_URI, data_type="Boolean",
           unread=("what is above ns=2;s=Press1 (BadUserAccessDenied)", "its type (BadUserAccessDenied)"))
    sink = _sink_on(m)(_sink_cfg(pki), _sink_ctx())
    await sink.start()
    await _until(lambda: sink.status["target_unread"] is not None, what="the server's answer")
    assert "BadUserAccessDenied" in sink.status["target_unread"] and sink.status["target_denied"] is None
    out = await sink.control(_inst())
    assert out["result"] == "refused" and "BadUserAccessDenied" in out["detail"] and "until it was read" in out["detail"]
    assert m.writes == [] and sink.control_connected() is False
    m.infos.clear()                                        # the account was given the right: the next session reads it
    await _until(sink.control_connected, what="the session once it was read")
    assert sink.status["target_unread"] is None
    assert (await sink.control(_inst("tp-park-aaaa00001111")))["result"] == "published" and len(m.writes) == 1
    await sink.stop()


async def test_no_park_request_goes_to_a_target_whose_data_type_was_not_read(pki):
    m = O.FakeMachine()
    m.info(PARK, browse_name="ParkRequest", namespace_uri=O.SERVER_URI, data_type=None, data_type_problem="BadUserAccessDenied")
    sink = _sink_on(m)(_sink_cfg(pki), _sink_ctx())
    await sink.start()
    await _until(lambda: sink.status["target_unread"] is not None)
    assert "data type" in sink.status["target_unread"] and "BadUserAccessDenied" in sink.status["target_unread"]
    assert (await sink.control(_inst()))["result"] == "refused" and m.writes == []
    await sink.stop()


async def test_a_target_the_server_would_not_show_is_not_written_until_it_is_shown(pki):
    m = O.FakeMachine()
    m.info(PARK, problem="BadUserAccessDenied")
    sink = _sink_on(m)(_sink_cfg(pki), _sink_ctx())
    await sink.start()
    await _until(lambda: sink.status["target_unread"] is not None)
    assert "BadUserAccessDenied" in sink.status["target_unread"]
    assert (await sink.control(_inst()))["result"] == "refused" and m.writes == []
    await sink.stop()


@pytest.mark.parametrize("parents", [
    (("Press1", None), ("SafetyController", None)),
    (("SafetyController", None), ("Press1", None)),
])
async def test_a_target_with_a_safety_controller_among_its_parents_is_never_written(pki, parents):
    m = O.FakeMachine()
    m.info(PARK, browse_name="ParkRequest", namespace_uri=O.SERVER_URI, data_type="Boolean", parents=parents)
    sink = _sink_on(m)(_sink_cfg(pki), _sink_ctx())
    await sink.start()
    await _until(lambda: sink.status["target_denied"] is not None)
    assert "a parent of it" in sink.status["target_denied"]
    assert (await sink.control(_inst()))["result"] == "refused" and m.writes == []
    await sink.stop()
