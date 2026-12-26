"""V0688 87-KS: evidence with a mirror that may lag.

Every line is in the folder here and under the signature before anything is copied, also while the mirror is away, so a stop loses none.
By default a line counts as delivered once the mirror has it, and a mirror that cannot be written holds the work (as before). With
`mirror.allow_lag` a line counts once it is here, hold_work looks at the folder here alone, and the status says how far behind the mirror is.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import proxy_fake as F
from theprotocol.proxy.plugins import Record, Retry

ALL = ["delivered", "source_refused", "registry_refused", "dead_letter", "control_dropped", "breaker", "dispatch_refused", "spec"]


class Mirror:
    """The far side: keeps what was copied, and can be away."""

    def __init__(self):
        self.away, self.there, self.tries = False, {}, 0

    def factory(self, m, ctx, files):
        def copy(_off):
            self.tries += 1
            if self.away:
                raise OSError("no route")
            for name, body in files.items():
                self.there[name] = body.read_bytes() if isinstance(body, Path) else body
        return copy


@pytest.fixture
def mirror(monkeypatch):
    from theprotocol.proxy import evidence
    m = Mirror()
    monkeypatch.setattr(evidence, "_copy_to", m.factory)
    return m


@pytest.fixture(autouse=True)
def fake_plugins(monkeypatch):
    from theprotocol.proxy import plugins
    monkeypatch.setitem(plugins.BUILTINS["source"], "list_source", "proxy_fake:ListSource")


def _ev(n):
    from theprotocol.proxy.plugins import Event
    from datetime import datetime, timezone
    return Event(event_id=f"e{n}", event_type="proxy.spec", aggregate_id="did:theprotocol:test:a", data={"n": n},
                 occurred_at=datetime.now(timezone.utc))


def _sink(tmp_path, **mirror_cfg):
    from theprotocol.proxy.evidence import EvidenceSink, keygen
    from theprotocol.proxy.testing import FakeContext
    if not (tmp_path / "evidence.pem").exists():
        keygen(str(tmp_path / "evidence.pem"))
    ctx = FakeContext(secrets={"file:evidence.pem": (tmp_path / "evidence.pem").read_text()})
    return EvidenceSink({"dir": str(tmp_path / "export"), "signing_key": "file:evidence.pem",
                         "mirror": {"type": "sftp", "host": "erp.example", "path": "/in", **mirror_cfg}}, ctx), ctx


def _lines(tmp_path) -> list:
    return [json.loads(ln) for f in sorted((tmp_path / "export").glob("evidence-*.jsonl")) for ln in f.read_text().splitlines()]


# ── the sink ──────────────────────────────────────────────────────────────

async def test_by_default_a_line_is_delivered_only_once_the_mirror_has_it_and_the_mirror_is_counted_behind(tmp_path, mirror):
    sink, _ = _sink(tmp_path)
    await sink.start()
    await sink.deliver(_ev(1), key="k1", dry_run=False)
    assert sink.behind() == 0
    mirror.away = True
    with pytest.raises(Retry, match="mirror could not be written"):
        await sink.deliver(_ev(2), key="k2", dry_run=False)
    assert [e["key"] for e in _lines(tmp_path)] == ["k1", "k2"], "the line is in the folder here first"
    status = sink.mirror_status()
    assert status["behind"] == 1 and status["allow_lag"] is False and "no route" in status["down"]["why"]
    mirror.away = False
    await sink.deliver(_ev(2), key="k2", dry_run=False)           # the retry appends nothing and copies
    assert len(_lines(tmp_path)) == 2 and sink.behind() == 0 and sink.mirror_status()["down"] is None


async def test_a_mirror_that_may_lag_does_not_fail_a_line_and_catches_up_when_it_is_back(tmp_path, mirror):
    sink, _ = _sink(tmp_path, allow_lag=True)
    await sink.start()
    mirror.away = True
    for n in (1, 2, 3):
        out = await sink.deliver(_ev(n), key=f"k{n}", dry_run=False)
        assert out.status == "done"
    assert sink.behind() == 3 and sink.mirror_status()["down"] is not None and mirror.there == {}
    assert "3 lines behind" in out.detail
    mirror.away = False
    await sink.catch_up()
    assert sink.behind() == 0 and sink.mirror_status()["down"] is None
    assert mirror.there["manifest.json"] and sum(len(v.splitlines()) for k, v in mirror.there.items() if k != "manifest.json") == 3


async def test_a_mirror_that_is_up_to_date_is_not_asked_again(tmp_path, mirror):
    sink, _ = _sink(tmp_path, allow_lag=True)
    await sink.start()
    await sink.deliver(_ev(1), key="k1", dry_run=False)
    tries = mirror.tries
    await sink.catch_up()
    assert mirror.tries == tries


async def test_the_lag_survives_a_restart(tmp_path, mirror):
    sink, ctx = _sink(tmp_path, allow_lag=True)
    await sink.start()
    mirror.away = True
    await sink.deliver(_ev(1), key="k1", dry_run=False)
    again, _ = _sink(tmp_path, allow_lag=True)
    again.ctx.state.data.update(ctx.state.data)
    await again.start()
    assert again.behind() == 1


# ── the proxy ─────────────────────────────────────────────────────────────

def _doc(tmp_path, *, allow_lag, hold_work=True):
    from theprotocol.proxy.evidence import keygen
    if not (tmp_path / "evidence.pem").exists():
        keygen(str(tmp_path / "evidence.pem"))
    doc = F.spec_doc(tmp_path, items=[], sources=None,
                     sinks={"export": {"type": "evidence", "config": {
                         "dir": str(tmp_path / "export"), "signing_key": "file:evidence.pem",
                         "mirror": {"type": "sftp", "host": "erp.example", "path": "/in", "allow_lag": allow_lag}}}},
                     mappings=[{"name": "reading", "version": 1, "from": "feed", "to": "attest",
                                "fields": {"value": "$.payload.v", "id": "$.record_id"}},
                               {"name": "kept", "version": 1, "from": "feed", "to": "export", "fields": {"value": "$.payload.v"}}])
    doc["evidence"] = {"sink": "export", "record": ALL, "hold_work": hold_work}
    return doc


def _proxy(tmp_path, reg, doc):
    from theprotocol.proxy.runtime import Proxy
    from theprotocol.proxy.spec import parse
    return Proxy(parse(doc, base=tmp_path), transport=reg.transport, service=False, poll_s=0.01)


async def test_with_the_mirror_away_every_waiting_line_is_in_the_folder_and_a_strict_mirror_holds_the_work(tmp_path, mirror):
    mirror.away = True
    reg = F.FakeRegistry()
    p = _proxy(tmp_path, reg, _doc(tmp_path, allow_lag=False))
    await p.start()
    try:
        for n in range(3):
            p._evidence("breaker", {"mapping": "m", "state": "stopped", "why": f"line {n}"})
        await p.evidence_flush()
        assert p.evidence_down is not None, "a mirror that is required and away holds the work, as before"
        why = [e["event"]["data"]["why"] for e in _lines(tmp_path) if e["event"]["event_type"] == "proxy.breaker"]
        assert why == ["line 0", "line 1", "line 2"], "all three are in the folder, not only the first"
        assert len(p._evidence_queue) >= 3, "and none counts as delivered"
    finally:
        await p.stop()
    p.close()


async def test_with_a_mirror_that_may_lag_the_work_goes_on_and_the_status_says_how_far_behind_it_is(tmp_path, mirror):
    from theprotocol.proxy.service import health, render_metrics
    mirror.away = True
    reg = F.FakeRegistry()
    p = _proxy(tmp_path, reg, _doc(tmp_path, allow_lag=True))
    await p.start()
    try:
        await p.evidence_tick()
        assert p.evidence_down is None and not p._evidence_queue
        await p.ingest("feed", Record(record_id="r1", payload={"v": 1}))
        assert await p.dispatch_once() >= 1 and len(reg.effects) == 1, "no evidence cannot be written: the work goes out"
        st = p.status()["evidence"]
        assert st["down"] is None and st["mirror"]["allow_lag"] is True and st["mirror"]["behind"] >= 2
        assert st["mirror"]["down"] is not None
        body = health(p)[1]
        assert body["status"] == "ok" and body["evidence"]["mirror"]["behind"] == st["mirror"]["behind"]
        assert f"tp_proxy_evidence_mirror_behind {st['mirror']['behind']}" in render_metrics(p)
        mirror.away = False
        await p.evidence_tick()
        assert p.status()["evidence"]["mirror"]["behind"] == 0 and p.status()["evidence"]["mirror"]["down"] is None
    finally:
        await p.stop()
    p.close()


async def test_hold_work_looks_at_the_folder_here_alone_when_the_mirror_may_lag(tmp_path, mirror, monkeypatch):
    from theprotocol.proxy.evidence import EvidenceSink
    mirror.away = True
    monkeypatch.setattr(EvidenceSink, "writable", lambda self: "no room")
    p = _proxy(tmp_path, F.FakeRegistry(), _doc(tmp_path, allow_lag=True))
    await p.start()
    try:
        await p.evidence_tick()
        assert p.evidence_down is not None and "no room" in p.evidence_down["why"]
    finally:
        await p.stop()
    p.close()


async def test_a_stop_with_the_mirror_away_loses_no_line(tmp_path, mirror):
    mirror.away = True
    p = _proxy(tmp_path, F.FakeRegistry(), _doc(tmp_path, allow_lag=False))
    p.evidence_probe_s = (3600.0, 3600.0)
    await p.start()
    p._evidence_task.cancel()                    # the loop never gets to them: only the stop writes them
    for n in range(3):
        p._evidence("breaker", {"mapping": "m", "state": "stopped", "why": f"late {n}"})
    await p.stop()
    why = [e["event"]["data"]["why"] for e in _lines(tmp_path) if e["event"]["event_type"] == "proxy.breaker"]
    assert why == ["late 0", "late 1", "late 2"]
    p.close()
