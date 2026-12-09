"""V0683 83-PH: fast data stays on the box. A mapping that names `summarize` sends one record per window (and one at once
when a change field moves past its deadband); its raw messages stay in the ring, bounded in rows and age, and a summary's
window is proven against its Merkle root from the ring. Nothing raw enters the outbox.
"""
from __future__ import annotations

import json

import pytest
import yaml

import proxy_fake as F

HZ, MINUTES = 20, 10


@pytest.fixture(autouse=True)
def fake_plugins(monkeypatch):
    from theprotocol.proxy import plugins
    monkeypatch.setitem(plugins.BUILTINS["source"], "list_source", "proxy_fake:ListSource")


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def _doc(tmp_path, summarize, **extra):
    return F.spec_doc(tmp_path, items=[], mappings=[
        {"name": "state", "version": 1, "from": "feed", "to": "attest",
         "summarize": summarize,
         "fields": {"count": "$.payload.summary.count", "why": "$.payload.summary.why",
                    "first": "$.payload.summary.first", "last": "$.payload.summary.last",
                    "min": "$.payload.summary.min", "max": "$.payload.summary.max",
                    "root": "$.payload.summary.root", "from": "$.payload.summary.from", "to": "$.payload.summary.to"},
         **extra}])


SUMMARIZE = {"window_s": 60, "fields": {"node": "$.payload.node", "charge": "$.payload.charge"},
             "change": {"node": 0, "charge": 5}, "ring": {"rows": 5000, "age_s": 7200}}


def _proxy(tmp_path, reg, doc, clock):
    from theprotocol.proxy.runtime import Proxy
    from theprotocol.proxy.spec import parse
    return Proxy(parse(doc, base=tmp_path), transport=reg.transport, service=False, poll_s=0.01, clock=clock)


def _rec(i, node, charge):
    from theprotocol.proxy.plugins import Record
    return Record(record_id=f"r{i}", payload={"node": node, "charge": charge, "pose": {"x": i * 0.01, "y": 1.0}})


def _rows(p):
    return [json.loads(r[0]) for r in p.outbox._x("SELECT record FROM outbox ORDER BY created_at, rowid").fetchall()]


async def _feed(p, clock, n, *, node_at=lambda i: "dock", charge_at=lambda i: 80.0, start=0):
    for i in range(start, start + n):
        await p.ingest("feed", _rec(i, node_at(i), charge_at(i)))
        clock.t += 1 / HZ
        if i % HZ == 0:
            p.summarize_tick()


# ── TH5: a 20 Hz source for ten minutes ──────────────────────────────────────

async def test_a_20_hz_source_for_ten_minutes_sends_one_record_a_window_plus_its_changes_and_nothing_raw(tmp_path):
    reg, clock = F.FakeRegistry(), Clock()
    p = _proxy(tmp_path, reg, _doc(tmp_path, SUMMARIZE), clock)
    n = HZ * 60 * MINUTES
    nodes = {0: "dock", 2000: "press-1", 6000: "press-2", 9000: "dock"}     # three moves: decisive, sent at once

    def node_at(i):
        return nodes[max(k for k in nodes if k <= i)]
    await _feed(p, clock, n, node_at=node_at, charge_at=lambda i: 80.0 - (i % 200) / 100)   # charge wanders inside its band
    clock.t += 61
    p.summarize_tick()
    rows = _rows(p)
    whys = [r["payload"]["summary"]["why"] for r in rows]
    assert whys.count("change") == 4                        # the first reading, then each of the three moves
    assert whys.count("window") <= MINUTES + 3              # at most one per window (a change starts a new one)
    assert set(whys) <= {"window", "change"}
    assert sum(r["payload"]["summary"]["count"] for r in rows) == n      # every message in exactly one summary
    assert all(set(r["payload"]) == {"summary"} and r["record_id"].startswith("summary:") for r in rows)
    # the registry saw the summaries and nothing else
    await p.run(until_idle=True)
    assert len(reg.effects) == len(rows)
    assert all(e["attestation_data"]["claim"]["root"] for e in reg.effects)
    # the ring stayed inside its cap, oldest dropped first, each drop counted
    assert p.outbox.ring_count("state") == 5000
    assert p.counters[("tp_proxy_ring_dropped_total", (("mapping", "state"),))] == n - 5000
    assert p.counters[("tp_proxy_ring_records_total", (("mapping", "state"),))] == n
    st = p.status()["summarize"]["state"]
    assert st["ring"] == {"rows": 5000, "max_rows": 5000, "max_age_s": 7200.0, "dropped": n - 5000}
    p.close()


async def test_a_summary_carries_first_last_least_most_and_the_root_its_ring_proves(tmp_path):
    from theprotocol.proxy.summarize import prove, root_of
    reg, clock = F.FakeRegistry(), Clock()
    p = _proxy(tmp_path, reg, _doc(tmp_path, {"window_s": 10, "fields": {"node": "$.payload.node",
                                                                         "charge": "$.payload.charge"}}), clock)
    for i, c in enumerate([80.0, 79.5, 81.0, 78.25, 79.0]):
        await p.ingest("feed", _rec(i, "dock" if i < 3 else "press-1", c))
        clock.t += 1
    clock.t += 10
    p.summarize_tick()
    (row,) = _rows(p)
    s = row["payload"]["summary"]
    assert (s["count"], s["why"], s["window_s"]) == (5, "window", 10.0)
    assert s["first"] == {"node": "dock", "charge": 80.0} and s["last"] == {"node": "press-1", "charge": 79.0}
    assert s["min"] == {"charge": 78.25} and s["max"] == {"charge": 81.0}
    proof = prove(p.outbox, "state", row["record_id"])
    assert proof["holds"] and proof["count"] == 5 and proof["root"] == s["root"] == root_of(proof["leaves"])
    # the registry's own Merkle builder over the leaves, and each leaf the SHA-256 of the message the ring keeps
    import hashlib
    from theprotocol.registry.audit_evidence import merkle_root
    assert merkle_root([{"sha256": h} for h in proof["leaves"]]) == s["root"]
    raws = [r["raw"] for r in p.outbox.ring_rows("state")]
    assert proof["leaves"] == [hashlib.sha256(r.encode()).hexdigest() for r in raws] and len(set(proof["leaves"])) == 5
    assert [json.loads(r)["payload"]["charge"] for r in raws] == [80.0, 79.5, 81.0, 78.25, 79.0]
    # one message changed on the box no longer proves the window
    p.outbox._x("UPDATE ring SET raw = replace(raw, '79.5', '79.6') WHERE id = (SELECT MIN(id) + 1 FROM ring)")
    bad = prove(p.outbox, "state", row["record_id"])
    assert not bad["holds"] and "no longer hashes" in bad["problems"][0]
    p.close()


async def test_a_number_inside_its_deadband_is_not_a_change_and_one_past_it_is(tmp_path):
    reg, clock = F.FakeRegistry(), Clock()
    p = _proxy(tmp_path, reg, _doc(tmp_path, {"change": {"charge": 5}, "fields": {"charge": "$.payload.charge"}}), clock)
    for i, c in enumerate([80.0, 77.0, 84.9, 75.1, 74.9, 74.0]):
        await p.ingest("feed", _rec(i, "dock", c))
        clock.t += 1
    clock.t += 100000
    p.summarize_tick()                                           # no window: nothing closes by time
    assert [(r["payload"]["summary"]["why"], r["payload"]["summary"]["count"], r["payload"]["summary"]["last"])
            for r in _rows(p)] == [("change", 1, {"charge": 80.0}), ("change", 4, {"charge": 74.9})]
    assert p.status()["summarize"]["state"]["open"]["count"] == 1
    p.close()


async def test_a_window_with_more_messages_than_half_the_ring_closes_full(tmp_path):
    reg, clock = F.FakeRegistry(), Clock()
    p = _proxy(tmp_path, reg, _doc(tmp_path, {"window_s": 3600, "fields": {"node": "$.payload.node"},
                                              "ring": {"rows": 100, "age_s": 7200}}), clock)
    await _feed(p, clock, 120)
    assert [(r["payload"]["summary"]["why"], r["payload"]["summary"]["count"]) for r in _rows(p)] == [("full", 50),
                                                                                                    ("full", 50)]
    p.close()


async def test_the_ring_drops_messages_older_than_its_age(tmp_path):
    reg, clock = F.FakeRegistry(), Clock()
    p = _proxy(tmp_path, reg, _doc(tmp_path, {"window_s": 60, "fields": {"node": "$.payload.node"},
                                              "ring": {"rows": 100000, "age_s": 120}}), clock)
    await _feed(p, clock, HZ * 60)
    clock.t += 121
    p.summarize_tick()
    assert p.outbox.ring_count("state") == 0
    assert p.counters[("tp_proxy_ring_dropped_total", (("mapping", "state"),))] == HZ * 60
    p.close()


# ── a restart ────────────────────────────────────────────────────────────────

async def test_a_restart_rebuilds_the_open_window_from_the_ring_and_never_summarizes_a_window_twice(tmp_path):
    reg, clock = F.FakeRegistry(), Clock()
    doc = _doc(tmp_path, {"window_s": 60, "fields": {"charge": "$.payload.charge"}})
    p = _proxy(tmp_path, reg, doc, clock)
    await _feed(p, clock, 30)
    p.close()
    p = _proxy(tmp_path, reg, doc, clock)                   # the window open at the stop is read back from the ring
    assert p.status()["summarize"]["state"]["open"]["count"] == 30
    await _feed(p, clock, 30, start=30)
    clock.t += 60
    p.summarize_tick()
    assert [r["payload"]["summary"]["count"] for r in _rows(p)] == [60]
    # a stop after the summary reached the outbox but before its window was marked closed
    await _feed(p, clock, 10, start=60)
    clock.t += 60
    sm = p.summarizers["state"]
    rec = sm.tick(clock())[0]
    from theprotocol.proxy.runtime import record_doc
    p._enqueue("feed", p.spec.mappings[0], rec, record_doc(rec))
    p.close()                                               # closed() never ran
    p = _proxy(tmp_path, reg, doc, clock)
    assert p.status()["summarize"]["state"]["open"] is None
    clock.t += 120
    p.summarize_tick()
    assert [r["payload"]["summary"]["count"] for r in _rows(p)] == [60, 10]
    p.close()


async def test_a_mapping_that_does_not_summarize_is_unchanged(tmp_path):
    reg, clock = F.FakeRegistry(), Clock()
    p = _proxy(tmp_path, reg, F.spec_doc(tmp_path, items=[]), clock)
    assert p.summarizers == {} and p.status()["summarize"] is None
    await p.ingest("feed", _rec(1, "dock", 80.0))
    assert p.outbox.ring_count() == 0 and _rows(p)[0]["payload"]["node"] == "dock"
    p.close()


# ── the spec ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("summarize, extra, says", [
    ({"fields": {"n": "$.payload.node"}}, {}, "a window (window_s) or a change filter"),
    ({"window_s": 60, "fields": {"n": "$.payload.node"}, "change": {"m": 0}}, {}, "summarize.change.m: not one of"),
    ({"window_s": 600, "fields": {"n": "$.payload.node"}, "ring": {"age_s": 900}}, {}, "at least twice window_s"),
    ({"window_s": 60, "fields": {"n": "$.payload.node"}}, {"key": "$.payload.node"}, "a summarized mapping takes no key"),
    ({"window_s": 60, "fields": {}}, {}, "0.summarize.fields:"),
    ({"window_s": 60, "fields": {"n": "payload.node"}}, {}, "0.summarize.fields.n:"),
    ({"window_s": 0.5, "fields": {"n": "$.payload.node"}}, {}, "0.summarize.window_s:"),
    ({"window_s": 60, "fields": {"n": "$.payload.node"}, "ring": {"rows": 10}}, {}, "0.summarize.ring.rows:"),
])
def test_a_summarize_the_core_cannot_keep_is_refused_when_the_spec_is_loaded(tmp_path, summarize, extra, says):
    from theprotocol.proxy.spec import SpecError, parse
    with pytest.raises(SpecError) as e:
        parse(_doc(tmp_path, summarize, **extra), base=tmp_path)
    assert says in str(e.value)


# ── tp-proxy ring ────────────────────────────────────────────────────────────

async def test_tp_proxy_ring_counts_the_ring_and_proves_a_summary(tmp_path, capsys):
    from theprotocol.proxy.cli import main
    reg, clock = F.FakeRegistry(), Clock()
    doc = _doc(tmp_path, {"window_s": 60, "fields": {"node": "$.payload.node"}})
    p = _proxy(tmp_path, reg, doc, clock)
    await _feed(p, clock, 40)
    clock.t += 60
    p.summarize_tick()
    rid = _rows(p)[0]["record_id"]
    root = _rows(p)[0]["payload"]["summary"]["root"]
    p.close()
    path = tmp_path / "proxy.yaml"
    path.write_text(yaml.safe_dump(doc))
    assert main(["ring", str(path)]) == 0
    assert json.loads(capsys.readouterr().out) == {"ring": {"state": {"rows": 40}}}
    assert main(["ring", str(path), "--mapping", "state", "--summary", rid]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["holds"] and out["root"] == root and out["count"] == 40
    assert main(["ring", str(path), "--mapping", "state", "--summary", "summary:999-1000"]) == 1
    assert "no longer in the ring" in json.loads(capsys.readouterr().out)["problems"][0]
