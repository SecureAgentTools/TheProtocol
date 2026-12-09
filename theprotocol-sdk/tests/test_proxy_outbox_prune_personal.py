"""V0683 83-PH: an edge box that runs for years: the outbox's done rows pruned by age (pending and dead rows never), and the
fields about a person marked with the purpose they leave the box for, listed by `tp-proxy personal`.

A spec without `outbox` prunes nothing, as before; a `personal` without a purpose is refused when the spec is loaded.
"""
from __future__ import annotations

import asyncio
import json
import time

import pytest
import yaml

import proxy_fake as F

DAY = 86400


@pytest.fixture(autouse=True)
def fake_plugins(monkeypatch):
    from theprotocol.proxy import plugins
    monkeypatch.setitem(plugins.BUILTINS["source"], "list_source", "proxy_fake:ListSource")


def _proxy(tmp_path, reg, doc, **kw):
    from theprotocol.proxy.runtime import Proxy
    from theprotocol.proxy.spec import parse
    return Proxy(parse(doc, base=tmp_path), transport=reg.transport, service=False, poll_s=0.01, **kw)


def _rows(ob, now):
    """Four rows: done long ago, done just now, pending long ago, dead long ago."""
    old = now - 3 * DAY
    for key, at in (("done-old", old), ("done-new", now), ("pending-old", old), ("dead-old", old)):
        ob.enqueue(key=key, mapping="m", version=1, source="feed", record_id=key, action="attest", record={"id": key},
                   mapped={"id": key}, error="refused" if key == "dead-old" else None, now=at)
    for key, at in (("done-old", old), ("done-new", now)):
        ob.done(key, {"reference": key})
        ob._x("UPDATE outbox SET updated_at = ? WHERE key = ?", (at, key))


# ── the prune ───────────────────────────────────────────────────────────────

def test_the_prune_deletes_only_done_rows_older_than_its_age(tmp_path):
    from theprotocol.proxy.outbox import Outbox
    ob = Outbox(str(tmp_path / "state.db"))
    now = time.time()
    _rows(ob, now)
    assert ob.prune_done(DAY, now=now) == 1
    assert ob.get("done-old") is None
    assert {k: ob.get(k).status for k in ("done-new", "pending-old", "dead-old")} == {
        "done-new": "done", "pending-old": "pending", "dead-old": "dead"}
    assert ob.prune_done(DAY, now=now) == 0
    ob.close()


async def test_a_spec_with_a_prune_age_prunes_at_start_counts_it_and_shows_it(tmp_path):
    reg = F.FakeRegistry()
    doc = F.spec_doc(tmp_path, items=[], outbox={"prune_done_after_s": DAY})
    p = _proxy(tmp_path, reg, doc)
    _rows(p.outbox, time.time())
    assert p.prune_cfg == {"after_s": DAY, "every_s": 3600}
    await p.start()
    for _ in range(100):
        if p.outbox.get("done-old") is None:
            break
        await asyncio.sleep(0.01)
    await p.stop()
    assert p.outbox.get("done-old") is None and p.outbox.counts() == {"pending": 1, "done": 1, "dead": 1}
    assert p.prune_once() == 0
    assert p.counters[("tp_proxy_outbox_pruned_total", ())] == 1
    st = p.status()["outbox_prune"]
    assert st["after_s"] == DAY and st["pruned"] == 1 and st["last_at"]
    from theprotocol.proxy.service import render_metrics
    assert "tp_proxy_outbox_pruned_total 1" in render_metrics(p)
    p.close()


async def test_a_spec_without_a_prune_age_never_prunes(tmp_path):
    reg = F.FakeRegistry()
    p = _proxy(tmp_path, reg, F.spec_doc(tmp_path, items=[]))
    _rows(p.outbox, time.time())
    assert p.prune_cfg is None and p.status()["outbox_prune"] is None
    await p.start()
    assert p._prune_task is None
    await p.stop()
    assert p.outbox.get("done-old") is not None
    p.close()


@pytest.mark.parametrize("outbox", [{"prune_done_after_s": 60}, {"prune_every_s": 3600}, {"prune_done_after_s": DAY, "x": 1}])
def test_a_prune_shorter_than_an_hour_or_without_its_age_is_refused(tmp_path, outbox):
    from theprotocol.proxy.spec import SpecError, parse
    with pytest.raises(SpecError) as e:
        parse(F.spec_doc(tmp_path, items=[], outbox=outbox), base=tmp_path)
    assert "outbox" in str(e.value)


# ── the personal mark ───────────────────────────────────────────────────────

BADGE = "who signed the hand-over, for the shift record"
NAME = "the operator's name on the shift report"


def _doc(tmp_path, personal):
    return F.spec_doc(tmp_path, items=[{"id": "r1", "v": 1, "badge": "B-17", "first": "Ada", "last": "Ng"}], mappings=[
        {"name": "reading", "version": 1, "from": "feed", "to": "attest",
         "fields": {"value": "$.payload.v",
                    "by": {"path": "$.payload.badge", "trim": True},
                    "shift": {"who": {"concat": ["$.payload.first", {"path": "$.payload.last"}], "sep": " "},
                              "line": "$.payload.v"}},
         "personal": personal}])


@pytest.mark.parametrize("personal, says", [
    ({"by": True}, "personal"),
    ({"by": ""}, "personal"),
    ({"by": "   badge  "}, "personal.by: the purpose"),
    ({"by": None}, "personal"),
    ({"by": ["shift"]}, "personal"),
    ({"badge": BADGE}, "personal.badge: no field 'badge'"),
    ({"by.x": BADGE}, "personal.by.x: no field"),
    ({"shift.who.concat": BADGE}, "personal.shift.who.concat: no field"),
    ({}, "personal"),
])
def test_a_personal_mark_without_its_field_or_its_purpose_is_refused_when_the_spec_is_loaded(tmp_path, personal, says):
    from theprotocol.proxy.spec import SpecError, parse
    with pytest.raises(SpecError) as e:
        parse(_doc(tmp_path, personal), base=tmp_path)
    assert says in str(e.value)


async def test_a_personal_mark_changes_no_value(tmp_path):
    reg = F.FakeRegistry()
    p = _proxy(tmp_path, reg, _doc(tmp_path, {"by": BADGE, "shift.who": NAME}))
    await p.run(until_idle=True)
    assert reg.effects[0]["attestation_data"]["claim"] == {"value": 1, "by": "B-17", "shift": {"who": "Ada Ng", "line": 1}}
    p.close()


def test_tp_proxy_personal_lists_every_marked_field_with_what_it_reads_and_its_purpose(tmp_path, capsys):
    from theprotocol.proxy.cli import main
    path = tmp_path / "proxy.yaml"
    path.write_text(yaml.safe_dump(_doc(tmp_path, {"by": BADGE, "shift.who": NAME, "shift": "the whole shift block, for the report"}),
                                   sort_keys=False))     # the fields in the order the spec writes them
    assert main(["personal", str(path)]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["count"] == 3
    assert sorted((r["mapping"], r["to"], r["field"], tuple(r["reads"]), r["purpose"]) for r in doc["personal"]) == [
        ("reading", "attest", "by", ("$.payload.badge",), BADGE),
        ("reading", "attest", "shift", ("$.payload.first", "$.payload.last", "$.payload.v"),
         "the whole shift block, for the report"),
        ("reading", "attest", "shift.who", ("$.payload.first", "$.payload.last"), NAME)]


def test_a_spec_with_no_personal_field_lists_none(tmp_path, capsys):
    from theprotocol.proxy.cli import main
    path = tmp_path / "proxy.yaml"
    path.write_text(yaml.safe_dump(F.spec_doc(tmp_path, items=[])))
    assert main(["personal", str(path)]) == 0
    assert json.loads(capsys.readouterr().out)["personal"] == []
