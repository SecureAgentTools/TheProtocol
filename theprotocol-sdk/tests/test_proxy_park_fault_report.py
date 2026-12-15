"""V0685 85-PH: the status report and a signed anchor say whether a fatal error holds the machine.

A vehicle stopped on a drive fault still reads idle. Since V0683 the proxy holds paid work while the machine's last
reading carries a fatal error (`fault` mapped in `service.park.machine`); now its report's machine part says so too, as
`fault: true` beside the state and the reading's time, so the registry reads the machine as not available. The error
itself stays on the box, and the field is left out while there is none, so a registry that predates it takes the report
it always took. Red before V0685 85-PH: the machine part carries the state and the reading's time only.
"""
from __future__ import annotations

import json

import test_proxy_park as PK
from test_proxy_park import broker, fake_plugins  # noqa: F401  (fixtures)

FAULT = {"fault": {"path": "$.payload.fault", "required": False}}
DRIVE = [{"error_type": "driveFault", "error_description": "drive 2 overcurrent"}]


def _machine_part(reg):
    return (reg.reports[-1].get("machine") or {}) if reg.reports else {}


async def test_the_report_says_a_fatal_error_holds_the_machine_and_drops_it_with_the_next_clean_reading(broker, tmp_path):
    reg = PK.ParkRegistry()
    p = PK._proxy(tmp_path, reg, machine=FAULT)
    machine = p.sources["machine"]
    async with PK._running(p):
        machine.put(state="idle", read_at="2026-12-13T08:00:05.250+00:00", fault=DRIVE)
        await PK._until(lambda: _machine_part(reg).get("fault") is True, what="a report saying a fatal error holds it")
        assert _machine_part(reg) == {"state": "idle", "read_at": "2026-12-13T08:00:05Z", "fault": True}
        sent = json.dumps(reg.reports)
        assert "driveFault" not in sent and "overcurrent" not in sent          # the error itself stays on the box
        machine.put(state="idle", read_at="2026-12-13T08:00:09+00:00", fault=[])   # an empty list is no error
        await PK._until(lambda: _machine_part(reg).get("read_at") == "2026-12-13T08:00:09Z",
                        what="the report of the clean reading")
        assert _machine_part(reg) == {"state": "idle", "read_at": "2026-12-13T08:00:09Z"}   # left out, not false
        machine.put(state="working", read_at="2026-12-13T08:00:12+00:00", fault=True)
        await PK._until(lambda: _machine_part(reg).get("read_at") == "2026-12-13T08:00:12Z", what="the fault again")
        assert _machine_part(reg)["fault"] is True
        machine.put(state="working", read_at="2026-12-13T08:00:15+00:00")      # the field gone: no error
        await PK._until(lambda: _machine_part(reg).get("read_at") == "2026-12-13T08:00:15Z",
                        what="the report of the reading with no fault field")
        assert "fault" not in _machine_part(reg)


async def test_a_machine_with_no_fault_mapped_reports_as_before(broker, tmp_path):
    reg = PK.ParkRegistry()
    p = PK._proxy(tmp_path, reg)
    async with PK._running(p):
        p.sources["machine"].put(state="idle", read_at="2026-12-13T08:00:05+00:00", fault=DRIVE)
        await PK._until(lambda: _machine_part(reg).get("read_at") == "2026-12-13T08:00:05Z", what="the report")
        assert _machine_part(reg) == {"state": "idle", "read_at": "2026-12-13T08:00:05Z"}


async def test_a_signed_anchor_carries_the_fault_with_the_machine_and_verifies(broker, tmp_path):
    from theprotocol.proxy.evidence import anchor_signature_ok
    reg = PK.ParkRegistry()
    p = PK._proxy(tmp_path, reg, machine=FAULT, anchors=True)
    async with PK._running(p):
        p.sources["machine"].put(state="idle", read_at="2026-12-13T08:00:05+00:00", fault=DRIVE)
        await PK._until(lambda: p.status()["park"]["fault"] is True, what="the fault read")
        reg.status = "suspended"                        # the shutdown anchor goes signed, without a token
        await PK._until(lambda: (p.park["reading"] or {}).get("status") == "suspended", what="the suspension read")
    [a] = reg.signed
    assert a["machine"] == {"state": "idle", "read_at": "2026-12-13T08:00:05Z", "fault": True}
    assert anchor_signature_ok(a, a["public_key"])
    assert not anchor_signature_ok({**a, "machine": {"state": "idle", "read_at": "2026-12-13T08:00:05Z"}}, a["public_key"])
