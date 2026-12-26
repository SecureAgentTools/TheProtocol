"""87-TS: the arrivals check (treaty_arrivals.py) against scripted gateway logs and a scripted lane: no docker, no network."""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import treaty_arrivals as ta  # noqa: E402
import treaty_names as tn  # noqa: E402
from treaty_walk import Refused  # noqa: E402

OURS = "205905682691989679515149081853850025877"       # the serial of the calling network's SPIRE CA
THEIRS = "2540719354560412785038430223966417219"


def line(names=(), issuer=OURS, gw="federation", uri="/api/v1/federation/x", status=200):
    cells = " ".join(n if n in names else "-" for n, _g in tn.NAMES)
    d = {"tsn": "87-TS", "gw": gw, "time_iso8601": "2026-12-20T12:41:00+00:00", "status": status, "method": "GET", "uri": uri,
         "remote_addr": "172.16.1.2", "client": "C=US,O=SPIRE", "issuer": f"serialNumber={issuer},O=SPIRE,C=US", "names": cells}
    return json.dumps(d)


def lines(**gw):
    base = {"federation": [], "teg": [], "event-store": [], "edge": []}
    base.update(gw)
    return base


def test_a_credential_name_from_the_caller_is_failed_with_gateway_uri_and_names_never_values():
    rows = ta.judge(lines(federation=[line(["X-Federation-License", "Authorization"], uri="/api/v1/federation/peers/"), line()]), [OURS])
    failed = [r for r in rows if r["verdict"] == ta.FAILED]
    assert len(failed) == 1 and failed[0]["names"] == ["X-Federation-License"] and failed[0]["gateway"] == "federation"
    assert "X-Federation-License arrived from the other network at the federation gateway (GET /api/v1/federation/peers/, 200)" in failed[0]["why"]
    assert "Authorization" not in failed[0]["why"], "only the credential names are failures; the other names are listed, not judged"
    assert ta.exit_code(rows) == 1


def test_a_line_of_another_issuer_is_not_the_callers():
    rows = ta.judge(lines(federation=[line(["X-Internal-Key"], issuer=THEIRS), line()]), [OURS])
    assert not [r for r in rows if r["verdict"] == ta.FAILED]
    assert rows[-1]["verdict"] == ta.PASS and rows[-1]["calls"] == 1, "only the caller's one line was read"


def test_names_other_than_the_five_pass_and_the_clean_window_exits_zero():
    rows = ta.judge(lines(teg=[line(["Authorization", "Cookie", "X-Forwarded-For"], gw="teg")]), [OURS])
    assert ta.counts(rows) == {"failed": 0, "not_measured": 0, "calls": 1} and ta.exit_code(rows) == 0


def test_an_unreadable_gateway_an_empty_window_and_a_caller_without_an_issuer_are_not_measured_never_a_pass():
    rows = ta.judge(lines(edge=None, federation=[line()]), [OURS])
    assert [r["why"] for r in rows if r["verdict"] == ta.NOT_MEASURED] == ["the edge gateway's log could not be read"] and ta.exit_code(rows) == 1
    rows = ta.judge(lines(), [OURS])
    assert any("nothing was measured" in r["why"] for r in rows) and ta.exit_code(rows) == 1
    rows = ta.judge(lines(federation=[line()]), [])
    assert ta.counts(rows)["not_measured"] == 1 and ta.exit_code(rows) == 1


def test_lines_of_other_formats_are_not_counted():
    rows = ta.judge(lines(federation=['172.16.1.2 - - "GET / HTTP/1.1" 200', "nginx: [notice] start worker", line()]), [OURS])
    assert rows[-1]["calls"] == 1


def test_the_control_passes_only_when_every_credential_name_shows_in_the_log(monkeypatch):
    monkeypatch.setattr(ta.time, "sleep", lambda s: None)
    sent = {}

    def call(caller, base, calls, headers=None, chunk=60):
        sent.update(caller=caller, base=base, calls=calls, headers=headers)
        return [[200, "card"]]

    def runner_for(shown):
        def runner(cmd, **kw):
            class R:
                returncode = 0
                stdout = line(shown) + "\n" if cmd[-1].endswith("nginx-federation") else ""
                stderr = ""
            return R()
        return runner
    kw = dict(call=call, fetch=lambda url: json.dumps({"identity": {"federation_base_url": "https://b.example:8443"}}), serials=[OURS], pause=0)
    ok, why, started = ta.control("sbx-alpha", "nt261219x91a", "https://b.example", runner=runner_for(list(tn.CREDENTIAL_NAMES)), **kw)
    assert ok and "all 5 credential names" in why and started
    assert sent["caller"] == "sbx-alpha-registry" and sent["base"] == "https://b.example:8443" and sent["calls"] == [("GET", ta.CONTROL_PATH)]
    assert set(sent["headers"]) == set(tn.CREDENTIAL_NAMES) and all(v.startswith("treaty-suite-control-") for v in sent["headers"].values())
    ok, why, _ = ta.control("sbx-alpha", "nt261219x91a", "https://b.example", runner=runner_for(list(tn.CREDENTIAL_NAMES)[:3]), **kw)
    assert not ok and "X-AVTP-System-Key" in why and "X-Internal-Key" in why, "a log that cannot see a name must fail its control"
    ok, why, _ = ta.control("sbx-alpha", "nt261219x91a", "https://b.example", runner=runner_for([]), **dict(kw, call=lambda *a, **k: [["ERR", "ConnectError: x"]]))
    assert not ok and "did not complete" in why


def test_only_sandbox_containers_are_read():
    with pytest.raises(Refused):
        ta.gateway_lines("eu", "2026-12-20T00:00:00Z", runner=lambda *a, **k: None)
    with pytest.raises(Refused):
        ta.sandbox("amsterdam-nginx-federation")


def test_render_says_the_counts_first_and_the_control():
    rows = ta.judge(lines(federation=[line(["X-Federation-Secret"])]), [OURS])
    text = ta.render(rows, (True, "the control showed all 5"))
    assert text.splitlines()[0].startswith("WHAT ARRIVES: 1 call(s)") and "1 FAILED" in text.splitlines()[0] and "control: ok" in text
