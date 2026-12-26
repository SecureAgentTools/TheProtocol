"""V0683 83-PH: what the evidence records besides the deliveries mapped to it, the model-weights check before work goes
to a machine, and no new work while the evidence cannot be written.

`evidence.record` names the classes (a source refusing what it was handed, the registry refusing an act, a dead letter,
a control instruction dropped, a breaker trip, a dispatch refused by the weights check, the spec at start). A spec without
`evidence` writes exactly the deliveries, as before. While the evidence cannot be written (its folder, its room) the
proxy sends no new work, says degraded and goes on reading its sources.
"""
from __future__ import annotations

import asyncio
import json
import socket
from pathlib import Path

import httpx
import pytest

import proxy_fake as F
from theprotocol.proxy.plugins import Record

W1, W2 = "a" * 64, "b" * 64
ALL = ["delivered", "source_refused", "registry_refused", "dead_letter", "control_dropped", "breaker",
       "dispatch_refused", "spec"]


@pytest.fixture(autouse=True)
def fake_plugins(monkeypatch):
    from theprotocol.proxy import plugins
    monkeypatch.setitem(plugins.BUILTINS["source"], "list_source", "proxy_fake:ListSource")


def _doc(tmp_path, *, items=(), evidence=None, mappings=None, sources=None, **extra):
    from theprotocol.proxy.evidence import keygen
    if not (tmp_path / "evidence.pem").exists():
        keygen(str(tmp_path / "evidence.pem"))
    doc = F.spec_doc(tmp_path, items=list(items), sources=sources,
                     sinks={"export": {"type": "evidence", "config": {"dir": str(tmp_path / "export"),
                                                                      "signing_key": "file:evidence.pem"}}},
                     mappings=mappings or [
                         {"name": "reading", "version": 1, "from": "feed", "to": "attest",
                          "fields": {"value": "$.payload.v", "id": "$.record_id"}},
                         {"name": "kept", "version": 1, "from": "feed", "to": "export",
                          "fields": {"value": "$.payload.v"}}], **extra)
    if evidence is not None:
        doc["evidence"] = evidence
    return doc


def _proxy(tmp_path, reg, doc):
    from theprotocol.proxy.runtime import Proxy
    from theprotocol.proxy.spec import parse
    return Proxy(parse(doc, base=tmp_path), transport=reg.transport, service=False, poll_s=0.01)


def _lines(tmp_path) -> list:
    export = tmp_path / "export"
    return [json.loads(ln)["event"] for f in sorted(export.glob("evidence-*.jsonl")) for ln in f.read_text().splitlines()]


def _kinds(tmp_path) -> list:
    return [e["event_type"] for e in _lines(tmp_path)]


def _count(p, metric, **labels) -> float:
    return p.counters.get((metric, tuple(sorted((k, str(v)) for k, v in labels.items()))), 0)


def _verify(tmp_path) -> list:
    from theprotocol.proxy.evidence import verify
    return verify(str(tmp_path / "export"))[0]


# ── evidence.record ─────────────────────────────────────────────────────────

async def test_a_spec_without_evidence_writes_exactly_its_deliveries(tmp_path):
    """The registry refuses every act, so rows go to the dead letters and the breaker stops the mapping: none of it is
    written, the evidence holds the deliveries mapped to it and nothing else, and no other file is left in its folder."""
    reg = F.FakeRegistry()
    reg.mode = "refuse"
    p = _proxy(tmp_path, reg, _doc(tmp_path, items=[{"id": f"r{i}", "v": i} for i in range(1, 5)]))
    await asyncio.wait_for(p.run(until_idle=True), 20)
    assert p.status()["evidence"] is None and p.evidence_cfg is None
    assert _kinds(tmp_path) == ["kept"] * 4
    assert p.outbox.counts()["dead"] >= 1
    assert sorted(x.name for x in (tmp_path / "export").iterdir()) == sorted(
        ["manifest.json"] + [f.name for f in (tmp_path / "export").glob("evidence-*.jsonl")])
    p.close()


async def test_record_writes_each_class_it_names_and_no_other(tmp_path):
    reg = F.FakeRegistry()
    reg.mode = "refuse"
    doc = _doc(tmp_path, items=[{"id": f"r{i}", "v": i} for i in range(1, 5)],
               evidence={"sink": "export", "record": ["delivered", "registry_refused", "dead_letter", "breaker", "spec"]})
    p = _proxy(tmp_path, reg, doc)
    await asyncio.wait_for(p.run(until_idle=True), 20)
    lines = _lines(tmp_path)
    kinds = [e["event_type"] for e in lines]
    assert kinds[0] == "proxy.spec" and lines[0]["data"] == {"name": "proxy-test", "sha256": p.spec.sha256}
    refused = [e["data"] for e in lines if e["event_type"] == "proxy.registry_refused"]
    assert len(refused) == 3 and {r["status"] for r in refused} == {403}
    assert all(r["mapping"] == "reading" and r["action"] == "attest" and "reputation.signal" in r["why"] for r in refused)
    assert len([k for k in kinds if k == "proxy.dead_letter"]) == 3
    [trip] = [e["data"] for e in lines if e["event_type"] == "proxy.breaker"]
    assert trip["mapping"] == "reading" and trip["state"] == "stopped"
    assert kinds.count("kept") == 4
    assert not {"proxy.source_refused", "proxy.control_dropped", "proxy.dispatch_refused"} & set(kinds)
    assert _verify(tmp_path) == []
    assert _count(p, "tp_proxy_evidence_lines_total", kind="registry_refused") == 3
    p.close()


async def test_a_spec_read_from_a_file_names_the_files_sha256(tmp_path):
    import hashlib
    import yaml
    from theprotocol.proxy.spec import read
    path = tmp_path / "proxy.yaml"
    path.write_text(yaml.safe_dump(_doc(tmp_path, evidence={"sink": "export", "record": ALL})))
    spec = read(str(path))
    assert spec.sha256 == hashlib.sha256(path.read_bytes()).hexdigest()
    assert spec.evidence == {"sink": "export", "record": ALL}


@pytest.mark.parametrize("evidence,where", [
    ({"sink": "export", "record": ["dead_letter"]}, "spec.evidence.record"),        # the deliveries are always written
    ({"sink": "export", "record": ["delivered", "everything"]}, "spec.evidence.record"),
    ({"sink": "nowhere"}, "spec.evidence.sink: 'nowhere' is not an evidence sink"),
    ({"record": ["delivered"]}, "spec.evidence"),
])
def test_a_wrong_evidence_section_is_refused_with_its_path(tmp_path, evidence, where):
    from theprotocol.proxy.spec import SpecError, parse
    with pytest.raises(SpecError) as e:
        parse(_doc(tmp_path, evidence=evidence), base=tmp_path)
    assert where in str(e.value)


async def test_a_control_instruction_dropped_is_written_and_a_park_requests_own_outcome_is_not(tmp_path):
    reg = F.FakeRegistry()
    p = _proxy(tmp_path, reg, _doc(tmp_path, evidence={"sink": "export", "record": ALL}))
    await p.start()
    p._control_result("fleet", {"result": "dropped_stale", "topic": "uagv/v3/acme/agv-7/instantActions",
                                "source": "events:dlv-1", "age_ms": 9000, "detail": "older than 5000 ms"})
    p._control_result("fleet", {"result": "published", "topic": "t", "source": "events:dlv-2"})
    p._control_result("fleet", {"result": "dropped_stale", "topic": "t", "source": "park:tp-park-1", "park": True,
                                "detail": "old"})
    await p.stop()
    [line] = [e for e in _lines(tmp_path) if e["event_type"] != "proxy.spec"]
    assert line["event_type"] == "proxy.control_dropped"
    assert line["data"] == {"sink": "fleet", "topic": "uagv/v3/acme/agv-7/instantActions", "source": "events:dlv-1",
                            "result": "dropped_stale", "age_ms": 9000, "why": "older than 5000 ms"}
    p.close()


async def test_a_class_writes_at_most_its_rate_a_minute_and_the_next_line_says_how_many_were_not(tmp_path):
    from theprotocol.proxy import runtime
    now = [1000.0]
    reg = F.FakeRegistry()
    p = _proxy(tmp_path, reg, _doc(tmp_path, evidence={"sink": "export", "record": ALL}))
    p._clock = lambda: now[0]
    for i in range(runtime.EVIDENCE_PER_MINUTE + 5):
        p._evidence("source_refused", {"source": "gate", "why": "unsigned", "n": i})
    assert len(p._evidence_queue) == runtime.EVIDENCE_PER_MINUTE
    assert _count(p, "tp_proxy_evidence_suppressed_total", kind="source_refused") == 5
    now[0] += 61
    p._evidence("source_refused", {"source": "gate", "why": "unsigned", "n": -1})
    assert p._evidence_queue[-1].data == {"source": "gate", "why": "unsigned", "n": -1, "suppressed_before": 5}
    p._evidence("dead_letter", {"mapping": "m", "why": "x"})       # another class has its own minute
    assert "suppressed_before" not in p._evidence_queue[-1].data
    p.close()


# ── a source that refuses what it is handed ─────────────────────────────────

def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


async def test_a_webhook_body_not_signed_is_written_as_a_source_refusal_naming_its_hash_never_its_content(tmp_path):
    from theprotocol.proxy.runtime import Proxy
    from theprotocol.proxy.spec import parse
    import hashlib
    (tmp_path / "hmac.txt").write_text("webhook-hmac-secret-for-tests\n")
    port = _free_port()
    doc = _doc(tmp_path, evidence={"sink": "export", "record": ["delivered", "source_refused"]},
               sources={"gate": {"type": "webhook", "config": {"listen": f"127.0.0.1:{port}", "path": "/in/gate",
                                                              "id_field": "$.id", "secret": "file:hmac.txt"}}},
               mappings=[{"name": "kept", "version": 1, "from": "gate", "to": "export", "fields": {"id": "$.payload.id"}}])
    reg = F.FakeRegistry()
    p = Proxy(parse(doc, base=tmp_path), transport=reg.transport, service=False, poll_s=0.01)
    stop = asyncio.Event()
    task = asyncio.ensure_future(p.run(stop=stop))
    try:
        for _ in range(200):
            if p.sources["gate"].port:
                break
            await asyncio.sleep(0.01)
        raw = json.dumps({"id": "x-1", "card": "4111 1111 1111 1111"}).encode()
        async with httpx.AsyncClient() as http:
            r = await http.post(f"http://127.0.0.1:{port}/in/gate", content=raw,
                                headers={"Content-Type": "application/json", "X-Signature-256": "sha256=00"})
            bad = await http.post(f"http://127.0.0.1:{port}/in/gate", content=b"not json",
                                  headers={"Content-Type": "application/json"})
        assert r.status_code == 401 and bad.status_code == 401
        for _ in range(300):
            if len([k for k in _kinds(tmp_path) if k == "proxy.source_refused"]) == 2:
                break
            await asyncio.sleep(0.01)
    finally:
        stop.set()
        await asyncio.wait_for(task, 20)
        p.close()
    refused = [e["data"] for e in _lines(tmp_path) if e["event_type"] == "proxy.source_refused"]
    assert refused[0] == {"source": "gate", "why": "the body is not signed with this receiver's secret", "status": 401,
                          "peer": "127.0.0.1", "body_sha256": hashlib.sha256(raw).hexdigest(), "length": len(raw)}
    text = (tmp_path / "export").joinpath(sorted(x.name for x in (tmp_path / "export").glob("evidence-*.jsonl"))[0])
    assert "4111" not in text.read_text(), "a refused body is named by its hash, never written"
    assert "proxy.spec" not in _kinds(tmp_path), "a class `record` does not name is not written"


def test_a_source_that_refuses_tells_its_context_and_an_older_context_is_left_alone():
    from theprotocol.proxy.sources_builtin import WebhookSource
    from theprotocol.proxy.testing import FakeContext
    ctx = FakeContext()
    src = WebhookSource({"listen": "127.0.0.1:0", "path": "/in"}, ctx)
    src.refused("a topic no filter names", topic="other/x")
    assert ctx.refusals == [{"why": "a topic no filter names", "topic": "other/x"}]

    class Older:                       # a context from before this hook: no `refused`
        dry_run, logger = False, None
    WebhookSource({"listen": "127.0.0.1:0", "path": "/in"}, Older()).refused("x")


# ── the weights check before work goes to a machine ─────────────────────────

def _guarded(tmp_path, **ev):
    return _doc(tmp_path, evidence={"sink": "export", "record": ALL, **ev},
                sources={"feed": {"type": "list_source", "config": {"items": []}},
                         "machine": {"type": "list_source", "config": {"items": []}}},
                mappings=[{"name": "work", "version": 1, "from": "feed", "to": "attest",
                           "dispatch": {"weights_sha256": W1,
                                        "reported": {"source": "machine", "path": "$.payload.weights"}},
                           "fields": {"value": "$.payload.v", "id": "$.record_id"}}])


async def _work(p, rid, *, weights=None):
    if weights is not None:
        await p.ingest("machine", Record(record_id=f"m-{rid}", payload={"weights": weights}))
    await p.ingest("feed", Record(record_id=rid, payload={"v": 1}))
    return await p.dispatch_once()


async def test_no_work_goes_to_a_machine_that_reports_no_weights_or_other_weights(tmp_path):
    reg = F.FakeRegistry()
    p = _proxy(tmp_path, reg, _guarded(tmp_path))
    await p.start()
    try:
        await _work(p, "w1")
        await _work(p, "w2", weights=W2.upper())
        await _work(p, "w3", weights=W1.upper())         # the certified model, written in capitals
        await p.evidence_flush()
    finally:
        await p.stop()
    assert len(reg.effects) == 1 and reg.effects[0]["attestation_data"]["claim"]["id"] == "w3"
    assert p.outbox.counts() == {"pending": 0, "done": 1, "dead": 2}
    refused = [e["data"] for e in _lines(tmp_path) if e["event_type"] == "proxy.dispatch_refused"]
    assert [r.get("reported") for r in refused] == [None, W2] and {r["certified"] for r in refused} == {W1}
    assert "reported no model weights" in refused[0]["why"] and f"not the certified {W1}" in refused[1]["why"]
    assert _count(p, "tp_proxy_dispatch_refused_total", mapping="work") == 2
    p.close()


@pytest.mark.parametrize("dispatch,where", [
    ({"weights_sha256": W1, "reported": {"source": "nowhere", "path": "$.payload.w"}}, "dispatch.reported.source"),
    ({"weights_sha256": "not-a-hash", "reported": {"source": "feed", "path": "$.payload.w"}}, "dispatch.weights_sha256"),
    ({"weights_sha256": W1, "reported": {"source": "feed", "path": "payload.w"}}, "dispatch.reported.path"),
])
def test_a_wrong_weights_check_is_refused_with_its_path(tmp_path, dispatch, where):
    from theprotocol.proxy.spec import SpecError, parse
    doc = _doc(tmp_path, mappings=[{"name": "work", "version": 1, "from": "feed", "to": "attest", "dispatch": dispatch,
                                    "fields": {"value": "$.payload.v"}}])
    with pytest.raises(SpecError) as e:
        parse(doc, base=tmp_path)
    assert where in str(e.value)


# ── no evidence, no dispatch ────────────────────────────────────────────────

async def test_while_the_evidence_cannot_be_written_no_work_goes_out_and_the_proxy_says_degraded(tmp_path, monkeypatch):
    from theprotocol.proxy.evidence import EvidenceSink
    from theprotocol.proxy.service import health, render_metrics
    room = {"why": None}
    monkeypatch.setattr(EvidenceSink, "writable", lambda self: room["why"])
    reg = F.FakeRegistry()
    p = _proxy(tmp_path, reg, _doc(tmp_path, evidence={"sink": "export", "record": ALL}))
    await p.start()
    try:
        await p.evidence_tick()
        assert p.evidence_down is None and health(p)[1]["status"] == "ok"
        room["why"] = "1024 bytes free, under the 16777216 the evidence keeps in reserve"
        await p.evidence_tick()
        assert p.evidence_down["why"] == room["why"]
        await p.ingest("feed", Record(record_id="r1", payload={"v": 1}))      # still reading its sources
        assert await p.dispatch_once() == 0 and reg.effects == []
        assert p.outbox.counts()["pending"] == 2
        code, body = health(p)
        assert code == 200 and body["status"] == "degraded" and body["evidence"]["down"]["why"] == room["why"]
        assert "tp_proxy_evidence_ok 0" in render_metrics(p)
        room["why"] = None
        await p.evidence_tick()
        assert p.evidence_down is None
        assert await p.dispatch_once() == 2 and len(reg.effects) == 1
        assert _count(p, "tp_proxy_evidence_down_total") == 1
    finally:
        await p.stop()
    p.close()


async def test_a_line_that_cannot_be_written_holds_the_rest_of_the_round_and_waits_first_in_line(tmp_path, monkeypatch):
    from theprotocol.proxy.evidence import EvidenceSink
    real = EvidenceSink.deliver
    broken = {"on": True}

    async def deliver(self, event, *, key, dry_run):
        if broken["on"]:
            raise OSError(28, "No space left on device")
        return await real(self, event, key=key, dry_run=dry_run)

    monkeypatch.setattr(EvidenceSink, "deliver", deliver)
    monkeypatch.setattr(EvidenceSink, "writable", lambda self: None if not broken["on"] else "no room")
    reg = F.FakeRegistry()
    doc = _doc(tmp_path, evidence={"sink": "export", "record": ALL},
               mappings=[{"name": "kept", "version": 1, "from": "feed", "to": "export", "fields": {"value": "$.payload.v"}},
                         {"name": "reading", "version": 1, "from": "feed", "to": "attest",
                          "fields": {"value": "$.payload.v", "id": "$.record_id"}}])
    p = _proxy(tmp_path, reg, doc)
    await p.start()
    try:
        p._evidence("dead_letter", {"mapping": "m", "why": "first"})
        assert await p.evidence_flush() == 0 and p.evidence_down is not None
        assert [e.event_type for e in p._evidence_queue] == ["proxy.spec", "proxy.dead_letter"]
        await p.ingest("feed", Record(record_id="r1", payload={"v": 1}))
        assert await p.dispatch_once() == 0 and reg.effects == []
        broken["on"] = False
        await p.evidence_tick()
        assert p.evidence_down is None and not p._evidence_queue
        assert await p.dispatch_once() == 2 and len(reg.effects) == 1
    finally:
        await p.stop()
    kinds = _kinds(tmp_path)
    assert kinds.index("proxy.dead_letter") < kinds.index("kept")
    p.close()


async def test_two_rounds_at_the_same_time_write_every_waiting_line_once(tmp_path):
    p = _proxy(tmp_path, F.FakeRegistry(), _doc(tmp_path, evidence={"sink": "export", "record": ALL}))
    await p.start()
    try:
        for n in range(6):
            p._evidence("breaker", {"mapping": "m", "state": "stopped", "why": f"line {n}"})
        await asyncio.gather(p.evidence_flush(), p.evidence_flush(), p.evidence_flush())
        assert [e["data"]["why"] for e in _lines(tmp_path) if e["event_type"] == "proxy.breaker"] == [f"line {n}" for n in range(6)]
        assert not p._evidence_queue and _verify(tmp_path) == []
    finally:
        await p.stop()
    p.close()


async def test_with_hold_work_off_the_proxy_says_degraded_and_still_sends(tmp_path, monkeypatch):
    from theprotocol.proxy.evidence import EvidenceSink
    from theprotocol.proxy.service import health
    monkeypatch.setattr(EvidenceSink, "writable", lambda self: "no room")
    reg = F.FakeRegistry()
    p = _proxy(tmp_path, reg, _doc(tmp_path, evidence={"sink": "export", "record": ALL, "hold_work": False},
                                   mappings=[{"name": "reading", "version": 1, "from": "feed", "to": "attest",
                                              "fields": {"value": "$.payload.v", "id": "$.record_id"}}]))
    await p.start()
    try:
        await p.evidence_tick()
        await p.ingest("feed", Record(record_id="r1", payload={"v": 1}))
        assert await p.dispatch_once() == 1 and len(reg.effects) == 1
        assert health(p)[1]["status"] == "degraded"
    finally:
        await p.stop()
    p.close()


def test_the_evidence_sink_is_not_writable_short_of_room_or_when_its_folder_cannot_be_made(tmp_path, monkeypatch):
    import os
    from theprotocol.proxy.evidence import EvidenceSink
    from theprotocol.proxy.testing import FakeContext
    sink = EvidenceSink({"dir": str(tmp_path / "ev"), "signing_key": "file:k", "min_free_mb": 1}, FakeContext())
    assert sink.writable() is None and sorted(os.listdir(tmp_path / "ev")) == []
    stat = os.statvfs(tmp_path)

    class Low:
        f_bavail, f_frsize = 100, stat.f_frsize
    monkeypatch.setattr(os, "statvfs", lambda _p: Low())
    assert "under the 1048576 the evidence keeps in reserve" in sink.writable()
    monkeypatch.undo()
    (tmp_path / "file").write_text("x")
    blocked = EvidenceSink({"dir": str(tmp_path / "file" / "ev"), "signing_key": "file:k"}, FakeContext())
    assert "cannot be written" in blocked.writable()


async def test_lines_that_wait_are_written_at_shutdown(tmp_path):
    reg = F.FakeRegistry()
    p = _proxy(tmp_path, reg, _doc(tmp_path, evidence={"sink": "export", "record": ALL}))
    p.evidence_probe_s = (3600.0, 3600.0)
    await p.start()
    p._evidence_task.cancel()                       # the loop never gets to them: only the shutdown writes them
    p._evidence("dead_letter", {"mapping": "m", "why": "late"})
    await p.stop()
    assert "proxy.dead_letter" in _kinds(tmp_path) and _verify(tmp_path) == []
    p.close()
