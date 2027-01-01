"""90-SL, the operator's evening: the host's own reading of the operator's sign-in at its parent (treaty_sleep_signin.py).

A certificate made after the stop is the sign-in, by its own time (its start plus the identity server's 10 s): one made 5 s after the stop
must never read as made before it. A certificate made before the stop that is still there at the limit is red; one never read is not
measured; a look that began after the limit and finds one made after it cannot tell a late sign-in from a renewal. The door's first sight is
a fact, never a verdict. Only the certificate file is read, never the key, and only of a sandbox operator.
"""
import argparse
import datetime
import os
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import treaty_run as tr  # noqa: E402
import treaty_sleep as ts  # noqa: E402
import treaty_sleep_signin as si  # noqa: E402

DOORS = datetime.datetime(2026, 12, 30, 6, 3, 0, tzinfo=datetime.timezone.utc)
STOP = DOORS - datetime.timedelta(hours=1)
SLEEP = {"stopped_at": ts.iso(STOP), "start_at": ts.iso(DOORS - datetime.timedelta(minutes=2)), "doors_at": ts.iso(DOORS)}
WITHIN = ts.row_of("sign_in")["within"]


def at(s):
    return DOORS + datetime.timedelta(seconds=s)


def cert(made, serial="AB12"):
    """A certificate the identity server made at `made`: its start is written 10 s earlier."""
    return {"notBefore": made - datetime.timedelta(seconds=si.BACKDATE_S), "notAfter": made + datetime.timedelta(hours=4), "serial": serial}


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t

    def wait(self, s):
        self.t += datetime.timedelta(seconds=s)


def watched(certs, doors=None, first=0.0):
    """Rounds every 5 s from `first` s after the doors until the limit: `certs(t)` and `doors(t)` answer what is there at t."""
    c = Clock(at(first))
    s = si.SignIn(SLEEP, WITHIN, c)
    while True:                         # as watch() reads: once at least, then until both were seen or the limit passed
        s.round(lambda: certs((c() - DOORS).total_seconds()), lambda: (doors or (lambda t: {"serial": "OLD"}))((c() - DOORS).total_seconds()))
        if (s.cert is not None and s.door_at is not None) or s.limit_passed(c()):
            break
        c.wait(si.STEP_S)
    return s.row()


def judged(row):
    return ts.judge("sign_in", row, SLEEP, {"A": 691, "B": 691}, set(), ts.OPERATOR)


def test_openssl_dates_and_serial_are_read_as_utc():
    got = si.parse_openssl("notBefore=Dec 28 19:40:13 2026 GMT\nnotAfter=Dec 28 23:40:23 2026 GMT\nserial=ED3B5A7F\n")
    assert got == {"notBefore": datetime.datetime(2026, 12, 28, 19, 40, 13, tzinfo=datetime.timezone.utc),
                   "notAfter": datetime.datetime(2026, 12, 28, 23, 40, 23, tzinfo=datetime.timezone.utc), "serial": "ED3B5A7F"}
    assert si.parse_openssl("notBefore=Jan  5 01:02:03 2027 GMT\nserial=1")["notBefore"].day == 5
    with pytest.raises(ValueError, match="no certificate"):
        si.parse_openssl("unable to load certificate")


def test_a_certificate_made_5_s_after_the_stop_is_never_read_as_made_before_it():
    s = si.SignIn(SLEEP, WITHIN, Clock(at(10)))
    s.round(lambda: cert(STOP + datetime.timedelta(seconds=5)), lambda: {"serial": "AB12"})
    row = s.row()
    assert row["word_a"] == ts.SIGNED_IN and row["own_at"] == ts.iso(STOP + datetime.timedelta(seconds=5)), row
    assert judged(row)["verdict"] == ts.GREEN


def test_the_sign_in_is_judged_by_the_certificates_own_time_and_the_doors_first_sight_is_a_fact():
    row = watched(lambda t: cert(at(20)) if t >= 25 else cert(STOP - datetime.timedelta(minutes=30), "OLD"),
                  lambda t: {"serial": "AB12"} if t >= 60 else {"serial": "OLD", **cert(STOP - datetime.timedelta(minutes=30), "OLD")})
    assert row["own_at"] == ts.iso(at(20)) and row["through_at"] == ts.iso(at(25)), row
    assert "the operator's door served it first at" in row["detail"] and "60 s after the doors" in row["detail"], row["detail"]
    v = judged(row)
    assert v["verdict"] == ts.GREEN and "by its own time 20 s after the doors" in v["said"], v


def test_a_door_that_still_serves_the_old_certificate_is_named_and_judges_nothing():
    old = cert(STOP - datetime.timedelta(minutes=30), "OLD")
    row = watched(lambda t: cert(at(20)), lambda t: old)
    assert "still served the certificate made at" in row["detail"] and "RELEASE_CARRY_V0691.md" in row["detail"], row["detail"]
    assert judged(row)["verdict"] == ts.GREEN


def test_a_certificate_from_before_the_stop_still_there_after_the_limit_is_red():
    row = watched(lambda t: cert(STOP - datetime.timedelta(minutes=30), "OLD"))
    assert "before the stop" in row["word_a"] and ts.parse_ts(row["absent_at"]) > at(WITHIN), row
    v = judged(row)
    assert v["verdict"] == ts.RED and "before the stop" in v["said"], v


def test_a_sign_in_later_than_the_limit_is_red_by_its_own_time():
    row = watched(lambda t: cert(at(t)) if t >= 140 else cert(STOP - datetime.timedelta(minutes=30), "OLD"))
    v = judged(row)
    assert v["verdict"] == ts.RED and "more than 120 s" in v["said"], (row, v)


def test_a_look_that_began_after_the_limit_judges_by_the_certificates_time_unless_it_may_be_a_renewal():
    row = watched(lambda t: cert(at(20)), first=400)
    assert judged(row)["verdict"] == ts.GREEN, row
    row = watched(lambda t: cert(at(390)), first=400)
    assert row["measured"] is False and "a later renewal cannot be told from a late sign-in" in row["why"], row


def test_a_certificate_never_read_is_not_measured_and_says_why():
    def broken(t):
        raise RuntimeError("cloud-op-sbxbetaop-cert-writer names no certificate folder (exit 1)")
    row = watched(broken)
    assert row["measured"] is False and "names no certificate folder" in row["why"], row


def test_the_readings_run_beside_look_and_end_at_the_limit_or_when_both_were_seen():
    c = Clock(at(0))
    got, rows = si.watch(SLEEP, WITHIN, lambda: {"rows": {"delegation": {}}}, lambda: cert(at(0)), lambda: {"serial": "AB12"}, c, c.wait)
    assert got == {"rows": {"delegation": {}}} and rows["sign_in"]["word_a"] == ts.SIGNED_IN and c() < at(WITHIN), (rows, c())
    c = Clock(at(0))
    got, rows = si.watch(SLEEP, WITHIN, lambda: {}, lambda: cert(STOP - datetime.timedelta(hours=1), "OLD"), lambda: {}, c, c.wait)
    assert c() > at(WITHIN + si.MARGIN_S) and "before the stop" in rows["sign_in"]["word_a"]


def test_a_look_that_failed_still_hands_over_the_hosts_reading():
    c = Clock(at(0))

    def failed():
        raise tr.sleeps.FlowFailed("the sleep's look exited 1", {"rows": {}})
    with pytest.raises(tr.sleeps.FlowFailed) as e:
        si.watch(SLEEP, WITHIN, failed, lambda: cert(at(3)), lambda: {"serial": "AB12"}, c, c.wait)
    assert e.value.host_rows["sign_in"]["word_a"] == ts.SIGNED_IN


def test_only_the_certificate_file_of_a_sandbox_operator_is_read():
    calls = []

    def runner(cmd, **kw):
        calls.append(cmd)
        if cmd[:2] == ["docker", "inspect"]:
            return subprocess.CompletedProcess(cmd, 0, "/var/lib/docker/volumes/cloud-op-sbxbetaop_svid-certs/_data\n", "")
        return subprocess.CompletedProcess(cmd, 0, "notBefore=Dec 28 19:40:13 2026 GMT\nserial=ED3B\n", "")
    got = si.cert_reader("sbxbetaop", runner)()
    assert got["serial"] == "ED3B" and calls[0][2] == "cloud-op-sbxbetaop-cert-writer"
    assert calls[1][:4] == ["openssl", "x509", "-in", "/var/lib/docker/volumes/cloud-op-sbxbetaop_svid-certs/_data/svid.0.pem"]
    assert not any(".key" in part for cmd in calls for part in cmd), calls
    with pytest.raises(tr.Refused):
        si.cert_reader("amsterdam", runner)
    door = []
    si.door_reader("sbxbetaop.op.theprotocol.cloud", runner=lambda cmd, **kw: door.append(cmd) or runner(cmd))()
    assert door[0][:4] == ["openssl", "s_client", "-connect", "sbxbetaop.op.theprotocol.cloud:8443"] and "-servername" in door[0]


def test_the_run_names_an_operators_network_by_its_containers_prefix():
    """treaty_run's --b is the containers' prefix (cloud-op-<network>): the writer is read under it once, never doubled."""
    calls = []

    def runner(cmd, **kw):
        calls.append(cmd)
        if cmd[:2] == ["docker", "inspect"]:
            return subprocess.CompletedProcess(cmd, 0, "/var/lib/docker/volumes/x/_data\n", "")
        return subprocess.CompletedProcess(cmd, 0, "notBefore=Dec 28 19:40:13 2026 GMT\nserial=ED3B\n", "")
    si.cert_reader("cloud-op-sbxbetaop", runner)()
    assert calls[0][2] == "cloud-op-sbxbetaop-cert-writer", calls[0]


def test_a_host_reader_that_cannot_be_made_does_not_stop_the_look(monkeypatch):
    """The look runs once and then ends the work left: a fault of the host's own reading leaves its row unmeasured and no more."""
    def refused(network):
        raise tr.Refused("not a sandbox container")
    monkeypatch.setattr(si, "cert_reader", refused)
    monkeypatch.setattr(si, "door_reader", lambda host: lambda: {"serial": "AB12"})
    a = argparse.Namespace(b="elsewhere", b_public="https://sbxbetaop.op.theprotocol.cloud")
    looked = []
    got, mine = tr.sign_in_watch(a, SLEEP, lambda: looked.append(1) or {"rows": {}})
    assert looked == [1] and got == {"rows": {}}
    assert not mine["sign_in"]["measured"] and "not a sandbox container" in mine["sign_in"]["why"], mine
