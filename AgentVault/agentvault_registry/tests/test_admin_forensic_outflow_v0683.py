"""V0683 83-TR: the two admin routes record each query before they read anything, and answer nothing without it.

The routes are called as functions with a stand-in session that logs what happens to it, and with the readers and the
walk replaced by stand-ins that log their own start: the record's commit must come before the first read. A record that
cannot be written is a 503 and no read at all. Both routes need the platform admin flag and a typed reason.
"""
from __future__ import annotations

import asyncio
import json

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from starlette.requests import Request

from agentvault_registry.routers import admin_forensic_outflow as r


class _Db:
    def __init__(self, log, fail=False):
        self.log, self.fail, self.added = log, fail, []

    def add(self, row):
        self.log.append("add")
        self.added.append(row)

    async def commit(self):
        if self.fail:
            raise RuntimeError("the database refused")
        self.log.append("commit")

    async def rollback(self):
        self.log.append("rollback")


class _Admin:
    id = 42


def _request():
    return Request({"type": "http", "method": "POST", "path": "/", "query_string": b"", "client": ("198.51.100.7", 1),
                    "headers": [(b"user-agent", b"forensics-test")]})


@pytest.fixture
def stand_ins(monkeypatch):
    log = []

    class Readers:
        frame = "alpha.test"

        def __init__(self, db):
            log.append("readers")

    class Walk:
        def __init__(self, readers, params, **_):
            log.append("walk")
            self.params = params

        async def from_seed(self, kind, anchor):
            log.append(f"seed:{kind}:{anchor}")
            return {"nodes": [], "hops": self.params.hops}

        async def from_carry(self, carry):
            log.append(f"carry:{carry['path']}")
            return {"nodes": [], "hops": self.params.hops}

    async def read_side(readers, kind, anchor):
        log.append("side")
        return {"frame": "alpha.test", "rows": [], "events": [], "dead_letters": [], "sagas": [],
                "reads": {"teg": "ok", "store": "ok"}}

    seen = {}

    def combine(sides, kind, anchor, local=None, **_):
        seen["frames"] = [s["frame"] for s in sides]
        seen["keys"] = [s.get("registry_key") for s in sides]
        seen["local"] = local
        return {"verdict": "UNDECIDABLE"}

    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", "alpha.test")          # this registry's frame, as own_frame reads it
    monkeypatch.setattr(r, "FrameReaders", Readers)
    monkeypatch.setattr(r, "own_registry_key", lambda: "alpha")
    monkeypatch.setattr(r.fo, "Walk", Walk)
    monkeypatch.setattr(r.fv, "read_side", read_side)
    monkeypatch.setattr(r.fv, "combine", combine)
    return log, seen


def test_the_record_is_committed_before_anything_is_read(stand_ins):
    log, _ = stand_ins
    db = _Db(log)
    body = r.OutflowRequest(reason="a refund case of 12-06", anchor="tx-1", hops=3)
    out = asyncio.run(r.forensic_outflow(body, _request(), db=db, admin=_Admin()))
    assert log == ["add", "commit", "readers", "walk", "seed:transaction_id:tx-1"]
    row = db.added[0]
    details = json.loads(row.details)
    assert (row.action, row.actor_id, row.target_id, row.actor_ip) == ("admin.forensics.outflow", "42", "tx-1", "198.51.100.7")
    assert details["reason"] == "a refund case of 12-06" and details["hops"] == 3 and out["record"] == row.id


def test_a_record_that_cannot_be_written_answers_nothing(stand_ins):
    log, _ = stand_ins
    with pytest.raises(HTTPException) as e:
        asyncio.run(r.forensic_outflow(r.OutflowRequest(reason="a refund case", anchor="tx-1"), _request(),
                                       db=_Db(log, fail=True), admin=_Admin()))
    assert e.value.status_code == 503 and "readers" not in log and "walk" not in log
    with pytest.raises(HTTPException) as e2:
        asyncio.run(r.forensic_made_whole(r.MadeWholeRequest(reason="a refund case", anchor="tx-1"), _request(),
                                          db=_Db(log, fail=True), admin=_Admin()))
    assert e2.value.status_code == 503 and "side" not in log


def test_the_verdict_is_recorded_first_and_each_side_is_named_by_the_registry_it_was_read_on(stand_ins):
    log, seen = stand_ins
    body = r.MadeWholeRequest(reason="a refund case", anchor="rid", kind="route_id",
                              peer_sides=[{"frame": "alpha.test", "registry_key": "op-a", "rows": []},
                                          {"frame": "beta.test", "registry_key": "beta", "rows": []}])
    asyncio.run(r.forensic_made_whole(body, _request(), db=_Db(log), admin=_Admin()))
    assert log[:3] == ["add", "commit", "readers"] and log[3] == "side"
    assert seen["frames"] == ["alpha.test", "alpha.test", "beta.test"] and seen["keys"] == ["alpha", "op-a", "beta"]
    assert seen["local"] == "alpha"
    log.clear()
    only = asyncio.run(r.forensic_made_whole(r.MadeWholeRequest(reason="a refund case", anchor="rid", side_only=True),
                                             _request(), db=_Db(log), admin=_Admin()))
    assert set(only) == {"side", "record"} and only["side"]["registry_key"] == "alpha"


def test_a_side_that_names_only_its_registry_is_named_by_it(stand_ins):
    log, seen = stand_ins
    body = r.MadeWholeRequest(reason="a refund case", anchor="rid", kind="route_id",
                              peer_sides=[{"registry_key": " gamma ", "rows": []}])
    asyncio.run(r.forensic_made_whole(body, _request(), db=_Db(log), admin=_Admin()))
    assert seen["frames"] == ["alpha.test", "gamma"] and seen["keys"] == ["alpha", "gamma"]


@pytest.mark.parametrize("sides, words", [
    ([{"frame": "beta.test", "registry_key": "beta"}, {"frame": "gamma.test", "registry_key": "beta"}],
     "two sides for one registry (beta)"),
    ([{"frame": "alpha.test", "registry_key": "alpha"}], "two sides for one registry (alpha)"),
    ([{"frame": "alpha.test", "rows": []}], "two sides for one frame (alpha.test)"),
    ([{"frame": "beta.test"}, {"frame": "beta.test", "registry_key": "beta"}], "two sides for one frame (beta.test)"),
    ([{"rows": []}], "a peer side names no registry and no frame"),
])
def test_two_sides_for_one_registry_are_refused_before_anything_is_read(stand_ins, sides, words):
    log, _ = stand_ins
    body = r.MadeWholeRequest(reason="a refund case", anchor="rid", kind="route_id", peer_sides=sides)
    with pytest.raises(HTTPException) as e:
        asyncio.run(r.forensic_made_whole(body, _request(), db=_Db(log), admin=_Admin()))
    assert e.value.status_code == 422 and words in e.value.detail, e.value.detail
    assert log == []


def test_a_carry_keeps_to_the_hops_it_was_handed(stand_ins):
    log, _ = stand_ins
    body = r.OutflowRequest(reason="following a stub", carry={"path": "2pc", "id": "X1", "hops": 2, "from_frame": "beta.test"},
                            hops=6)
    out = asyncio.run(r.forensic_outflow(body, _request(), db=_Db(log), admin=_Admin()))
    assert out["hops"] == 2 and log[-1] == "carry:2pc"
    spent = r.OutflowRequest(reason="following a stub", carry={"path": "fx", "id": "S1", "hops": 0}, hops=6)
    assert asyncio.run(r.forensic_outflow(spent, _request(), db=_Db(log), admin=_Admin()))["hops"] == 1
    with pytest.raises(HTTPException) as e:
        asyncio.run(r.forensic_outflow(r.OutflowRequest(reason="following a stub", carry={"path": "mail", "id": "x"}),
                                       _request(), db=_Db(log), admin=_Admin()))
    assert e.value.status_code == 422


@pytest.mark.parametrize("reason", ["", "   ", "why"])
def test_a_reason_is_required(reason):
    with pytest.raises(ValidationError):
        r.OutflowRequest(reason=reason, anchor="tx-1")
    with pytest.raises(ValidationError):
        r.MadeWholeRequest(reason=reason, anchor="tx-1")


def test_both_routes_need_the_platform_admin_flag():
    flags = {}
    for route in r.router.routes:
        calls = [d.call for d in route.dependant.dependencies]
        held = [c.cell_contents for call in calls for c in (getattr(call, "__closure__", None) or ())
                if isinstance(c.cell_contents, str)]
        flags[(tuple(route.methods), route.path)] = held
    assert flags == {(("POST",), "/admin/forensics/outflow"): ["admin_platform"],
                     (("POST",), "/admin/forensics/made-whole"): ["admin_platform"]}
