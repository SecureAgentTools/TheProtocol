"""V0685 85-PH: a machine standing on a fatal error reads not available, and only its owner and the parties learn why.

A vehicle stopped on a drive fault still reads idle, so the public "available" (the state word, read recently) said
Available while its proxy refused paid work. The status report's machine part now carries fault: true while the machine
reports a fatal error (true or false only: the error itself stays on the proxy). The registry reads a machine whose last
reading carries one as not available wherever it answers (the card, a Discover tile and the pay page all read
machine_view), and the owner and the parties to a live agreement read that a fault holds it beside the state word and
the reading's time. A reading without the fault clears it. PHYSICAL_MACHINE_FRESH_SECONDS (600) is unchanged.

Red on 43a92ea8f: the report's machine part takes exactly state and read_at, and availability reads the state word only.
"""
from __future__ import annotations

import base64
import datetime as dt
import json
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from agentvault_registry.services import evidence_anchors as ea
from agentvault_registry.services import physical_agent_card as P
from agentvault_registry.services import proxy_status as ps

NOW = dt.datetime(2026, 12, 13, 8, 0, 0, tzinfo=dt.timezone.utc)
MACHINE = "did:theprotocol:test:forklift-7"
OWNER = 41
OWNER_VIEW = {"kind": "developer", "developer": SimpleNamespace(id=OWNER)}
PARTY_VIEW = {"kind": "agent", "agent_did": "did:theprotocol:test:client-3"}
REPORT = {"name": "dock-7", "sdk_version": "0.13.1", "uptime_s": 60,
          "mappings": {"orders": {"pending": 0, "done": 3, "dead": 0, "paused": False, "breaker": None}},
          "sources": {"telemetry": {"finished": False, "last_read_at": "2026-12-13T07:59:00Z"}}}


def _at(age_s: int) -> str:
    return (NOW - dt.timedelta(seconds=age_s)).strftime("%Y-%m-%dT%H:%M:%SZ")


# ── the report and the signed anchor ─────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("fault", [True, False])
def test_the_report_keeps_whether_the_machine_reports_a_fatal_error(fault):
    machine = {"state": "idle", "read_at": _at(5), "fault": fault}
    assert ps.check({**REPORT, "machine": machine})["machine"] == machine
    plain = {"state": "idle", "read_at": _at(5)}
    assert ps.check({**REPORT, "machine": plain})["machine"] == plain          # the V0683 shape, as before


@pytest.mark.parametrize("fault", ["drive fault on axis 2", [{"error_type": "driveFault"}], 1, 0, None, {"fatal": True}])
def test_a_fault_is_true_or_false_and_never_the_error_itself(fault):
    with pytest.raises(ps.Refusal) as e:
        ps.check({**REPORT, "machine": {"state": "idle", "read_at": _at(5), "fault": fault}})
    assert e.value.status == 422 and "report.machine.fault" in e.value.detail
    assert "axis 2" not in e.value.detail and "driveFault" not in e.value.detail     # a refusal never repeats a value


def test_the_machine_part_still_takes_nothing_else():
    with pytest.raises(ps.Refusal) as e:
        ps.check({**REPORT, "machine": {"state": "idle", "read_at": _at(5), "fault": True, "error": "x"}})
    assert e.value.status == 422 and "report.machine" in e.value.detail


def _key():
    k = Ed25519PrivateKey.generate()
    raw = k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return k, base64.b64encode(raw).decode()


def _anchor(k, pub, machine):
    a = {"format": ea.FORMAT, "agent_did": MACHINE, "seq": 7, "hash": "0" * 64, "manifest_sha256": "1" * 64,
         "key_id": ea.key_id_of(pub), "written_at": "2026-12-13T07:59:58Z", "offset_ms": 12, "machine": machine}
    a["sig"] = base64.b64encode(k.sign(ea.canonical(ea.signed_body(a)).encode())).decode()
    a["public_key"] = pub
    return a


def test_a_signed_anchor_carries_the_fault_with_the_machine_and_the_signature_covers_it():
    k, pub = _key()
    a = _anchor(k, pub, {"state": "idle", "read_at": _at(2), "fault": True})
    assert ea.check(a) is a and ea.signature_ok(a, pub)
    assert not ea.signature_ok({**a, "machine": {"state": "idle", "read_at": _at(2)}}, pub)
    with pytest.raises(ea.AnchorRefused):
        ea.check(_anchor(k, pub, {"state": "idle", "read_at": _at(2), "fault": "drive fault"}))


# ── available or not ─────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("state", ["idle", "working"])
def test_a_machine_whose_last_reading_carries_a_fatal_error_is_not_available(state, monkeypatch):
    monkeypatch.delenv("PHYSICAL_MACHINE_FRESH_SECONDS", raising=False)
    assert P.available("active", {"state": state, "read_at": _at(10), "fault": True}, now=NOW) is False
    assert P.available("active", {"state": state, "read_at": _at(10), "fault": False}, now=NOW) is True
    assert P.available("active", {"state": state, "read_at": _at(10)}, now=NOW) is True     # no fault field: as before
    assert P.fresh_seconds() == 600                                                          # the window, unchanged


class _Rows:
    def __init__(self, one):
        self.one = one

    def mappings(self):
        return self

    def first(self):
        return self.one


class _Db:
    """The reads machine_view makes: the machine's agent row, its proxy's last report, and (for an agent that is not
    its owner) whether an agreement with it has not ended."""

    def __init__(self, machine, *, party=False):
        self.machine, self.party = machine, party

    async def execute(self, stmt, params=None):
        sql = str(stmt)
        if "FROM agents WHERE did" in sql:
            return _Rows({"status": "active", "creator_developer_id": OWNER})
        if "FROM agent_proxy_status" in sql:
            return _Rows((json.dumps({**REPORT, "machine": self.machine}),))
        if "FROM guild_work_orders" in sql:
            return _Rows((1,) if self.party else None)
        raise AssertionError(f"an unexpected read: {sql}")


async def test_the_public_reads_not_available_and_nothing_of_the_fault():
    db = _Db({"state": "idle", "read_at": _at(10), "fault": True}, party=False)
    for viewer in (None, PARTY_VIEW, {"kind": "agent", "agent_did": MACHINE}):
        assert await P.machine_view(db, MACHINE, viewer, now=NOW) == {"available": False, "visible": "available"}, viewer


@pytest.mark.parametrize("viewer,party", [(OWNER_VIEW, False), (PARTY_VIEW, True)])
async def test_the_owner_and_the_parties_read_that_a_fault_holds_it_with_the_readings_time(viewer, party):
    at = _at(10)
    db = _Db({"state": "idle", "read_at": at, "fault": True}, party=party)
    assert await P.machine_view(db, MACHINE, viewer, now=NOW) == {
        "available": False, "visible": "state", "state": "idle", "read_at": at, "age_seconds": 10,
        "source": "proxy status report", "fault": True}
    db.machine = {"state": "idle", "read_at": _at(3)}                 # the next reading, without the fault, replaces it
    got = await P.machine_view(db, MACHINE, viewer, now=NOW)
    assert got["available"] is True and got["state"] == "idle" and "fault" not in got
    db.machine = {"state": "idle", "read_at": _at(3), "fault": False}
    got = await P.machine_view(db, MACHINE, viewer, now=NOW)
    assert got["available"] is True and "fault" not in got
