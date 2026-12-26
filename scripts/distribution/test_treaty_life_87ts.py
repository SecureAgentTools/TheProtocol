"""87-TS --life: the life run's sequence (treaty_life.py) with a scripted world: no container, no network, no command of release's.

The control tests show each guard failing once: a payment that still works after the end, a door the treaty opened that still answers, a reopening
that fails (and its safety file stays), a reopening that comes back different, an act that still reads on, a reservation still open after the end, a
treaty that never reads ended, a stop in the middle (the reopening runs), a standing network that is not active (nothing is run)."""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import treaty_life as tl  # noqa: E402
import treaty_report as rep  # noqa: E402
from treaty_walk import Refused  # noqa: E402

ACTS_ON = {"guild": "off", "contracts": "off", "a2a": "on", "audit_grants": "on"}
ACTS_OFF = {k: "off" for k in ACTS_ON}
ROWS = {"payment/a_to_b": "passed", "payment/b_to_a": "passed", "chat/first_message": "refused_as_expected", "guild/bid": "refused_as_expected"}


def side_state(treaty="active", acts=None, cap="100", root="active"):
    return {"treaty": treaty, "root": root, "acts": dict(acts or ACTS_ON), "caps": {"x": {"fx_cap": cap}}, "shares": {"x": {"work_pct": "50"}}, "error": None}


def state(**kw):
    return {"A": side_state(**kw), "B": side_state(**kw)}


def reading_of(path, prefix):
    """console_ended_later.json -> ended_later; doors_ended_server.json -> ended (the reading a file belongs to)."""
    name = os.path.basename(path)[len(prefix):-len(".json")]
    return name[:-len("_server")] if name.endswith("_server") else name


class World:
    """What the boxes do, scripted. `phase_rows` and `phase_state` are what the console returns per phase; the `state` phase answers from
    `current` (what the partners page reads right now)."""

    def __init__(self, tmp):
        self.out = str(tmp)
        self.calls = []
        self.now = 0.0
        self.current = state()
        self.rows = {p: dict(ROWS) for p in tl.PHASES}
        for p in tl.ENDED_PHASES:                                    # --reread-after: the second and third readings after the end
            self.rows[p] = {k: "refused_as_expected" for k in ROWS}
        self.words = {}
        self.door_verdicts = {p: {"listed": "open_as_listed", "off": "refused"} for p in tl.PHASES}
        for p in tl.ENDED_PHASES:
            self.door_verdicts[p] = {"listed": "refused", "off": "refused"}
        self.server_verdicts = {}         # the server's view after the end; a reading not named here answers as the caller's view
        self.server_raises = set()
        self.console_error = {}           # reading -> the error a console result carries with no row (the suite refused the phase)
        self.held = {"A registry": [], "A ledger": [], "B registry": [], "B ledger": []}
        self.held_after_end = None
        self.cmd = {"acts_off": (0, ""), "acts_on": (0, ""), "end": (0, ""), "reopen": (0, "")}
        self.on_gate = {}
        self.after = {"acts_off": lambda: setattr(self, "current", state(acts=ACTS_OFF)),
                      "acts_on": lambda: setattr(self, "current", state()),
                      "end": lambda: setattr(self, "current", state(treaty="severed", acts=ACTS_OFF, root="revoked")),
                      "reopen": lambda: setattr(self, "current", state())}
        self.stop_in = None
        self.gates = {}
        self.console_phase_state = {}
        self.ended = False

    # the Io surface
    def console(self, phase, path, rows=True):
        self.calls.append(("console", phase))
        st = self.current
        if phase == "state":
            results = [{"responseData": {"id": "life/state", "kind": "data", "outcome": "passed", "extra": {"state": st}}}]
        else:
            reading = reading_of(path, "console_")
            self.calls.append(("reading", reading))
            if reading in self.console_error:
                json.dump({"success": False, "error": self.console_error[reading], "results": []}, open(path, "w"))
                return "ok"
            st = self.console_phase_state.get(reading, st)
            results = [{"responseData": {"id": k, "kind": "row", "outcome": v, "got": self.words.get(k, f"HTTP 403: {k} refused, another network"), "reason": ""}}
                       for k, v in self.rows[reading].items()]
            results.append({"responseData": {"id": "life/state", "kind": "data", "outcome": "passed", "extra": {"state": st}}})
        json.dump({"results": results}, open(path, "w"))
        return "ok"

    def doors(self, path, server=False, after_end=False):
        reading = reading_of(path, "doors_")
        self.calls.append(("doors_server" if server else "doors", reading))
        if after_end or server:
            self.calls.append(("after_end", reading))
        if server and reading in self.server_raises:
            raise RuntimeError("the doors run wrote no result (exit 1)")
        dv = (self.server_verdicts.get(reading) if server else None) or self.door_verdicts[reading]
        res = [{"lane": "federation", "method": "GET", "path": "/a", "listed": True, "status": 200, "words": "", "verdict": dv["listed"], "why": "w"},
               {"lane": "federation", "method": "GET", "path": "/b", "listed": False, "status": 403, "words": "", "verdict": dv["off"], "why": "w"}]
        json.dump({"directions": [{"caller": "A", "answers": "B", "results": res}], "counts": {}, "own_ledger": []}, open(path, "w"))
        return "exit 0"

    def doors_server(self, path):
        return self.doors(path, server=True)

    def command(self, argv, timeout=0):
        name = argv[0]
        self.calls.append(("cmd", name))
        if self.stop_in == name:
            raise tl.Signalled("signal 15")
        rc, tail = self.cmd[name]
        if rc == 0 and name in self.after:
            self.after[name]()
        return rc, tail

    def reservations(self):
        self.calls.append(("reservations", None))
        if self.ended_called() and self.held_after_end is not None:
            return self.held_after_end
        return self.held

    def ended_called(self):
        return ("cmd", "end") in self.calls

    def sleep(self, s):
        self.now += s

    def clock(self):
        return self.now

    def gate(self, name, timeout):
        self.calls.append(("gate", name))
        if self.on_gate.get(name):
            self.on_gate[name]()
        return self.gates.get(name, True)


def io_of(w):
    class IO:
        console = staticmethod(w.console)
        doors = staticmethod(w.doors)
        doors_server = staticmethod(w.doors_server)
        command = staticmethod(w.command)
        reservations = staticmethod(w.reservations)
        sleep = staticmethod(w.sleep)
        clock = staticmethod(w.clock)
        gate = staticmethod(w.gate)
    return IO


def args(tmp_path, **kw):
    argv = ["--a", "sbx-alpha", "--b", "nt261219x91a", "--b-public", "https://b.example", "--env-file", "/nonexistent/env", "--out", str(tmp_path),
            "--acts-off-cmd", "acts_off", "--end-cmd", "end", "--reopen-cmd", "reopen", "--settle-seconds", "60"]
    for k, v in kw.items():
        argv += [f"--{k.replace('_', '-')}", v]
    a = tl.parser().parse_args(argv)
    a.gate = [x for x in a.gate.split(",") if x]
    return a


def run(tmp_path, w, **kw):
    return tl.run_life(args(tmp_path, **kw), io_of(w))


def cmds(w):
    return [c[1] for c in w.calls if c[0] == "cmd"]


def test_the_whole_sequence_is_green_when_everything_that_worked_is_refused_after_the_end_and_everything_comes_back(tmp_path):
    w = World(tmp_path)
    res = run(tmp_path, w)
    assert res["exit_code"] == 0, res["failures"] + res["unmeasured"]
    assert cmds(w) == ["acts_off", "end", "reopen"]
    assert res["reopened"] is True
    assert not os.path.exists(tmp_path / tl.SAFETY_FILE), "the safety file is removed after a reopening that was read back"
    txt = open(tmp_path / "life_report.txt").read()
    assert "ended" in txt and "EXIT CODE 0" in txt and "read back open: yes" in txt
    order = [c for c in w.calls if c[0] in ("console", "doors", "cmd")]
    first_end = order.index(("cmd", "end"))
    assert ("console", "ended") in order[first_end:], "the rows after the end run after the end command"


def test_the_numbers_of_each_phase_are_on_the_page_rows_and_doors(tmp_path):
    w = World(tmp_path)
    res = run(tmp_path, w)
    n = res["phases"]["ended"]["numbers"]
    assert n["rows"]["refused_as_expected"] == 4 and n["rows"]["works"] == 0
    assert res["phases"]["standing"]["numbers"]["rows"]["works"] == 2
    assert n["doors"]["refused_as_expected"] == 2 and n["doors"]["works"] == 0


def test_a_payment_that_still_works_after_the_end_is_red_and_the_treaty_is_still_opened_again(tmp_path):
    w = World(tmp_path)
    w.rows["ended"]["payment/a_to_b"] = "passed"
    w.words["payment/a_to_b"] = "HTTP 200: completed"
    res = run(tmp_path, w)
    assert res["exit_code"] == 1 and any("WORKS after the end" in f and "payment/a_to_b" in f for f in res["failures"])
    assert cmds(w)[-1] == "reopen" and res["reopened"]


def test_a_door_the_treaty_opened_that_still_answers_after_the_end_is_red(tmp_path):
    w = World(tmp_path)
    w.door_verdicts["ended"] = {"listed": "open_as_listed", "off": "refused"}
    res = run(tmp_path, w)
    assert res["exit_code"] == 1 and any("door" in f and "failed" in f for f in res["failures"])
    assert res["phases"]["ended"]["doors_still_answering"], "the page names which door still answers"


def test_the_gates_own_403_on_a_listed_door_is_the_refusal_expected_after_the_end():
    d = [{"caller": "A", "answers": "B", "results": [
        {"lane": "federation", "method": "GET", "path": "/a", "listed": True, "status": 403, "verdict": "failed",
         "why": "on the list, so it must answer, but the treaty's gate refused it (403): x"},
        {"lane": "federation", "method": "GET", "path": "/b", "listed": True, "status": 200, "verdict": "open_as_listed", "why": "200"},
        {"lane": "federation", "method": "GET", "path": "/c", "listed": False, "status": 200, "verdict": "failed", "why": "off the list, answered 200"},
        {"lane": "federation", "method": "GET", "path": "/d", "listed": True, "status": 500, "verdict": "failed", "why": "boom"}]}]
    out, still = tl.judge_ended_doors(d)
    v = {r["path"]: r["verdict"] for r in out[0]["results"]}
    assert v == {"/a": "refused", "/b": "failed", "/c": "failed", "/d": "failed"}
    assert len(still) == 2 and "/b" in still[0] and "/d" in still[1], "after the end every answer of a door the treaty opened, a 500 too, is a door that still answers"


def test_a_failing_reopen_command_is_red_loud_and_leaves_the_safety_file_naming_the_command(tmp_path):
    w = World(tmp_path)
    w.cmd["reopen"] = (3, "the certificate procedure refused")
    res = run(tmp_path, w)
    assert res["exit_code"] == 1 and res["reopened"] is False
    assert any("THE REOPEN COMMAND FAILED" in f and "reopen" in f for f in res["failures"])
    assert "THE TREATY WAS NOT READ BACK OPEN" in res["failures"]
    assert "reopen" in open(tmp_path / tl.SAFETY_FILE).read()


def test_a_reopening_that_comes_back_different_names_what_differs(tmp_path):
    w = World(tmp_path)
    w.after["reopen"] = lambda: setattr(w, "current", state(cap="50", acts={"guild": "off", "contracts": "off", "a2a": "off", "audit_grants": "on"}))
    w.console_phase_state["reopened"] = state(cap="50", acts={"guild": "off", "contracts": "off", "a2a": "off", "audit_grants": "on"})
    res = run(tmp_path, w)
    assert res["exit_code"] == 1
    assert any("caps" in f for f in res["failures"]) and any("acts" in f for f in res["failures"])


def test_a_row_that_reads_differently_after_the_reopening_is_named(tmp_path):
    w = World(tmp_path)
    w.rows["reopened"]["payment/a_to_b"] = "refused_as_expected"
    res = run(tmp_path, w)
    assert any("payment/a_to_b" in f and "reopened" in f for f in res["failures"])


def test_an_act_that_still_reads_on_after_the_acts_off_command_is_red(tmp_path):
    w = World(tmp_path)
    w.after["acts_off"] = lambda: setattr(w, "current", state(acts={**ACTS_OFF, "a2a": "on"}))
    res = run(tmp_path, w)
    assert any("acts off" in f and "a2a" in f for f in res["failures"])
    assert cmds(w) == ["acts_off", "end", "reopen"]


def test_a_reservation_still_open_after_the_end_is_red_and_one_that_cannot_be_read_is_not_measured(tmp_path):
    w = World(tmp_path)
    w.held_after_end = {"A registry": ["res-1"], "A ledger": [], "B registry": [], "B ledger": []}
    res = run(tmp_path, w)
    assert any("still open after the end" in f and "res-1" in f for f in res["failures"])
    w2 = World(tmp_path / "x")
    os.makedirs(w2.out, exist_ok=True)
    w2.held_after_end = {"A registry": ["r"], "A ledger": None, "B registry": [], "B ledger": []}
    w2.held_after_end["A registry"] = []
    res2 = run(tmp_path / "x", w2)
    assert any("could not be read" in u for u in res2["unmeasured"]) and res2["exit_code"] == 1


def test_work_in_flight_that_was_open_before_the_end_and_is_closed_after_is_paid_or_back_and_green(tmp_path):
    w = World(tmp_path)
    w.held = {"A registry": ["res-1"], "A ledger": ["res-1"], "B registry": [], "B ledger": []}
    w.held_after_end = {"A registry": [], "A ledger": [], "B registry": [], "B ledger": []}
    res = run(tmp_path, w)
    assert res["exit_code"] == 0, res["failures"]
    assert res["phases"]["ended"]["reserved_before"]["A registry"] == ["res-1"] and res["phases"]["ended"]["reserved_after"]["A registry"] == []


def test_a_treaty_that_never_reads_ended_is_not_measured_and_is_not_judged_as_ended_and_still_reopens(tmp_path):
    w = World(tmp_path)
    w.after["end"] = lambda: setattr(w, "current", state(treaty="draining", acts=ACTS_OFF))
    res = run(tmp_path, w)
    assert "ended" not in res["phases"], "no row is judged against a treaty that is still draining"
    assert any("did not read ended" in u for u in res["unmeasured"]) and res["exit_code"] == 1
    assert cmds(w)[-1] == "reopen" and res["reopened"]


def test_a_failing_end_command_still_goes_through_the_reopening(tmp_path):
    w = World(tmp_path)
    w.cmd["end"] = (1, "the treaty could not be withdrawn")
    res = run(tmp_path, w)
    assert cmds(w) == ["acts_off", "end", "reopen"] and res["reopened"]
    assert any("the end command failed" in f for f in res["failures"]) and res["exit_code"] == 1


def test_a_stop_in_the_middle_of_the_end_goes_through_the_reopening(tmp_path):
    w = World(tmp_path)
    w.stop_in = "end"
    res = run(tmp_path, w)
    assert cmds(w) == ["acts_off", "end", "reopen"], "the signal came during the end command: the reopening ran"
    assert res["reopened"] and res["exit_code"] == 1 and "signal 15" in res["stopped"]


def test_a_stop_before_any_command_runs_no_command_and_nothing_to_reopen(tmp_path):
    w = World(tmp_path)
    w.current = state(treaty="severed")
    res = run(tmp_path, w)
    assert cmds(w) == [], "a standing network that is not active is never ended, and nothing is reopened that was never touched"
    assert any("does not read active before the run" in f for f in res["failures"]) and res["exit_code"] == 1


def test_the_gates_wait_for_the_other_walk_and_a_gate_that_times_out_never_ends_the_treaty(tmp_path):
    w = World(tmp_path)
    res = run(tmp_path, w, gate="acts_off,ended")
    assert [c[1] for c in w.calls if c[0] == "gate"] == ["acts_off", "reopen"] and res["exit_code"] == 0
    order = [c for c in w.calls if c[0] in ("gate", "cmd")]
    assert order.index(("gate", "acts_off")) < order.index(("cmd", "end")) < order.index(("gate", "reopen")) < order.index(("cmd", "reopen"))
    w2 = World(tmp_path / "g")
    os.makedirs(w2.out, exist_ok=True)
    w2.gates = {"acts_off": False}
    res2 = run(tmp_path / "g", w2, gate="acts_off")
    assert "end" not in cmds(w2) and cmds(w2) == ["acts_off", "reopen"], "the gate timed out before the end: the treaty is never ended, the switches come back"
    assert any("gate acts_off was not opened" in f for f in res2["failures"])


def test_a_state_page_that_cannot_be_read_before_the_start_ends_nothing(tmp_path):
    w = World(tmp_path)
    w.current = {"A": {"error": "the partners page could not be read"}, "B": side_state()}
    res = run(tmp_path, w)
    assert cmds(w) == [] and any("could not be read" in f for f in res["failures"])


def test_the_command_line_refuses_a_container_that_is_not_a_sandbox_and_prints_the_plan_without_go(tmp_path, capsys):
    argv = ["--a", "eu", "--b", "nt261219x91a", "--b-public", "https://b.example", "--env-file", "x", "--out", str(tmp_path),
            "--acts-off-cmd", "a", "--end-cmd", "b", "--reopen-cmd", "c"]
    assert tl.main(argv) == 2
    argv[1] = "sbx-alpha"
    assert tl.main(argv) == 0
    assert "PLAN" in capsys.readouterr().out and not os.path.exists(tmp_path / "life.json"), "without --go nothing runs"


def test_the_ended_phase_counts_are_what_the_report_reads(tmp_path):
    w = World(tmp_path)
    run(tmp_path, w)
    console = rep.load(str(tmp_path), "console_ended.json")[0]
    assert {k: v[0] for k, v in tl.rows_of(console).items()} == {k: "refused_as_expected" for k in ROWS}
    assert tl.state_of(console)["A"]["treaty"] == "severed"


def test_a_walk_that_ends_the_treaty_during_the_gate_means_the_end_command_does_not_run_and_the_refusals_name_the_treaty(tmp_path):
    w = World(tmp_path)
    w.on_gate["acts_off"] = lambda: setattr(w, "current", state(treaty="severed", root="revoked"))
    res = run(tmp_path, w, gate="acts_off", acts_on_cmd="acts_on")
    assert res["exit_code"] == 0, res["failures"] + res["unmeasured"]
    assert cmds(w) == ["acts_off", "acts_on", "reopen"], "release's end command is only the fallback: the walk ended it"
    assert "walk" in res["ended_by"]
    order = [c for c in w.calls if c[0] in ("gate", "cmd")]
    assert order.index(("cmd", "acts_on")) < order.index(("gate", "acts_off")), "the switches are back before the walk and before the end"


def test_a_walk_that_stopped_before_the_end_leaves_the_end_to_the_fallback_command(tmp_path):
    w = World(tmp_path)
    res = run(tmp_path, w, gate="acts_off")
    assert cmds(w) == ["acts_off", "end", "reopen"] and res["ended_by"] == "this run's end command"
    assert res["exit_code"] == 0, res["failures"] + res["unmeasured"]


def test_switches_that_do_not_come_back_before_the_gate_are_named(tmp_path):
    w = World(tmp_path)
    w.after["acts_on"] = lambda: None
    res = run(tmp_path, w, gate="acts_off", acts_on_cmd="acts_on")
    assert any("did not read as in the standing phase" in f for f in res["failures"])
    w2 = World(tmp_path / "f")
    os.makedirs(w2.out, exist_ok=True)
    w2.cmd["acts_on"] = (2, "no")
    res2 = run(tmp_path / "f", w2, acts_on_cmd="acts_on")
    assert any("acts-on command failed" in f for f in res2["failures"]) and cmds(w2)[-1] == "reopen" and "end" not in cmds(w2)


def test_without_an_end_command_and_without_a_walk_nobody_ends_the_treaty_and_the_run_does_not_start(tmp_path):
    argv = ["--a", "sbx-alpha", "--b", "nt261219x91a", "--b-public", "https://b.example", "--env-file", "x", "--out", str(tmp_path),
            "--acts-off-cmd", "a", "--reopen-cmd", "c", "--go"]
    assert tl.main(argv) == 2 and not os.path.exists(tmp_path / "life.json")


# -- --reread-after: the second reading after the end, and the reading after the reopening N s after both read it active --------------------------

def consoles(w):
    """The phases the console suite was asked to run (it knows standing, acts_off, ended, reopened and state)."""
    return [c[1] for c in w.calls if c[0] == "console" and c[1] != "state"]


def readings(w):
    """The readings the run made, by the file each one wrote."""
    return [c[1] for c in w.calls if c[0] == "reading"]


def test_without_reread_after_the_run_reads_each_phase_once_and_the_page_has_no_second_reading(tmp_path):
    w = World(tmp_path)
    res = run(tmp_path, w)
    assert consoles(w) == ["standing", "acts_off", "ended", "reopened"] and "ended_later" not in res["phases"]
    assert res["exit_code"] == 0 and w.now == 0, "no extra wait without the option"
    txt = open(tmp_path / "life_report.txt").read()
    assert "ended later" not in txt and "again" not in txt and "s after both registries read it active" not in txt


def test_reread_after_reads_the_end_again_n_seconds_after_it_and_the_reopening_n_seconds_after_both_read_it_active(tmp_path):
    w = World(tmp_path)
    res = run(tmp_path, w, gate="acts_off,ended", reread_after="180")
    assert res["exit_code"] == 0, res["failures"] + res["unmeasured"]
    assert consoles(w) == ["standing", "acts_off", "ended", "ended", "reopened"], "a reread asks the suite for its own phase: the suite knows no ended_later"
    assert readings(w) == ["standing", "acts_off", "ended", "ended_later", "reopened"]
    order = [c for c in w.calls if c[0] in ("reading", "gate", "cmd")]
    assert (order.index(("reading", "ended")) < order.index(("reading", "ended_later")) < order.index(("gate", "reopen"))
            < order.index(("cmd", "reopen")) < order.index(("reading", "reopened"))), "the second reading comes before the gate reopen"
    P = res["phases"]
    assert P["ended"]["read_s_after_end"] == 0 and P["ended_later"]["read_s_after_end"] == 180
    assert P["reopened"]["read_s_after_active"] == 180
    txt = open(tmp_path / "life_report.txt").read()
    assert "ended later" in txt and "and again 180 s after" in txt and "read 180 s after both registries read it active" in txt


def test_a_door_that_still_answers_at_once_and_is_refused_later_stays_red_because_the_first_reading_counts(tmp_path):
    w = World(tmp_path)
    w.door_verdicts["ended"] = {"listed": "open_as_listed", "off": "refused"}
    res = run(tmp_path, w, reread_after="180")
    assert res["exit_code"] == 1, "the first reading still counts"
    assert any(f.startswith("ended: door") for f in res["failures"]) and not any(f.startswith("ended later: door") for f in res["failures"])
    assert len(res["phases"]["ended"]["doors_still_answering"]) == 1 and res["phases"]["ended_later"]["doors_still_answering"] == []
    txt = open(tmp_path / "life_report.txt").read()
    assert "then 4 of 4 rows are refused and 0 door(s) the treaty opened still answer" in txt


def test_a_row_that_works_in_the_second_reading_after_the_end_is_red(tmp_path):
    w = World(tmp_path)
    w.rows["ended_later"]["payment/a_to_b"] = "passed"
    res = run(tmp_path, w, reread_after="60")
    assert res["exit_code"] == 1 and any("ended later: row payment/a_to_b WORKS after the end" in f for f in res["failures"])
    assert cmds(w)[-1] == "reopen" and res["reopened"]


def test_a_treaty_that_never_reads_ended_gets_no_second_reading_either(tmp_path):
    w = World(tmp_path)
    w.after["end"] = lambda: setattr(w, "current", state(treaty="draining", acts=ACTS_OFF))
    res = run(tmp_path, w, reread_after="180")
    assert "ended" not in res["phases"] and "ended_later" not in res["phases"] and res["reopened"]


def test_the_plan_names_both_waits_of_reread_after(tmp_path, capsys):
    argv = ["--a", "sbx-alpha", "--b", "nt261219x91a", "--b-public", "https://b.example", "--env-file", "x", "--out", str(tmp_path),
            "--acts-off-cmd", "a", "--end-cmd", "b", "--reopen-cmd", "c", "--reread-after", "180"]
    assert tl.main(argv) == 0
    out = capsys.readouterr().out
    assert "read again 180 s after the end" in out and "180 s after both read it active" in out and not os.path.exists(tmp_path / "life.json")


def test_a_walk_that_withdrew_while_one_side_still_drains_after_the_gate_is_named_as_the_end_and_the_end_command_only_completes_it(tmp_path):
    """The first life run of 2026-12-21: the walk's last act withdrew; at the read after the gate one side read draining; the end command sent nothing
    and only waited. The record names the walk, not the end command."""
    w = World(tmp_path)
    w.on_gate["acts_off"] = lambda: setattr(w, "current", {"A": side_state(treaty="severed", acts=ACTS_OFF, root="revoked"),
                                                           "B": side_state(treaty="draining", acts=ACTS_OFF)})
    res = run(tmp_path, w, gate="acts_off")
    assert res["exit_code"] == 0, res["failures"] + res["unmeasured"]
    assert cmds(w) == ["acts_off", "end", "reopen"], "the end command still runs: it completes the end or waits for it"
    assert res["ended_by"].startswith("the walk that ran during the gate") and "B reads 'draining'" in res["ended_by"]
    assert "this run's end command" not in res["ended_by"]


def test_withdrawn_sides_names_only_sides_that_read_a_state_other_than_active():
    assert tl.withdrawn_sides(state()) == []
    assert tl.withdrawn_sides(None) == []
    st = {"A": side_state(treaty="draining"), "B": dict(side_state(), error="HTTP 502")}
    assert tl.withdrawn_sides(st) == [("A", "draining")]


# -- the rerun of 2026-12-21: the suite's own phase at a reread, a reading without rows, two rereads, the server's view after the end ----------------

def test_a_reading_whose_console_result_carries_an_error_and_no_row_is_not_measured(tmp_path):
    w = World(tmp_path)
    w.console_error["ended_later"] = "treaty suite NOT run: unknown phase 'ended_later'; the phases are standing, acts_off, ended, reopened, state"
    res = run(tmp_path, w, reread_after="180")
    assert res["exit_code"] == 1
    assert any(u.startswith("ended later: the rows of the ended later phase did not run: treaty suite NOT run") for u in res["unmeasured"]), res["unmeasured"]
    assert "ended_later" not in consoles(w) and consoles(w).count("ended") == 2
    assert "NOT MEASURED: no row ran" in open(tmp_path / "life_report.txt").read()


def test_a_console_result_with_no_row_and_no_error_is_not_measured_either(tmp_path):
    w = World(tmp_path)
    w.rows["acts_off"] = {}
    res = run(tmp_path, w)
    assert res["exit_code"] == 1 and any("acts off: the rows of the acts off phase did not run: the result holds no row" in u for u in res["unmeasured"])


def test_two_rereads_read_the_end_at_once_then_at_180_and_480_s_and_the_reopening_at_180_and_480_s(tmp_path):
    w = World(tmp_path)
    res = run(tmp_path, w, reread_after="180,480")
    assert res["exit_code"] == 0, res["failures"] + res["unmeasured"]
    assert readings(w) == ["standing", "acts_off", "ended", "ended_later", "ended_last", "reopened", "reopened_later"]
    assert consoles(w) == ["standing", "acts_off", "ended", "ended", "ended", "reopened", "reopened"]
    P = res["phases"]
    assert [P[x]["read_s_after_end"] for x in ("ended", "ended_later", "ended_last")] == [0, 180, 480]
    assert [P[x]["read_s_after_active"] for x in ("reopened", "reopened_later")] == [180, 480]
    txt = open(tmp_path / "life_report.txt").read()
    assert "and again 180 s after: then 4 of 4 rows are refused" in txt and ", and again 480 s after: then 4 of 4 rows are refused" in txt
    assert "read 180 s after both registries read it active, and again 480 s after." in txt
    assert "reopened later, 480 s after both read it active: rows 4 of 4 and doors 2 of 2 read as in the standing phase" in txt


def test_the_reopening_read_later_is_compared_with_the_standing_phase_too(tmp_path):
    w = World(tmp_path)
    w.rows["reopened_later"]["payment/a_to_b"] = "refused_as_expected"
    res = run(tmp_path, w, reread_after="180,480")
    assert res["exit_code"] == 1
    assert any(f.startswith("reopened later: row payment/a_to_b read") for f in res["failures"]), res["failures"]
    assert not any(f.startswith("reopened: row") for f in res["failures"])


def test_after_the_end_the_servers_view_is_the_verdict_and_the_callers_trust_store_is_only_reported(tmp_path):
    w = World(tmp_path)
    for x in tl.ENDED_PHASES:
        w.door_verdicts[x] = {"listed": "not_measured", "off": "not_measured"}     # the caller cannot verify the server any more
        w.server_verdicts[x] = {"listed": "closed_at_tls", "off": "refused"}       # the server no longer takes the certificate
    res = run(tmp_path, w, reread_after="180")
    assert res["exit_code"] == 0, res["failures"] + res["unmeasured"]
    assert [c for c in w.calls if c[0] == "doors_server"] == [("doors_server", "ended"), ("doors_server", "ended_later")], "only after the end"
    e = res["phases"]["ended"]
    assert e["door_split"] == {"listed": {"closed_at_tls": 1}, "other": {"refused": 1}}
    assert e["caller_view"]["split"] == {"listed": {"not_measured": 1}, "other": {"not_measured": 1}}
    txt = open(tmp_path / "life_report.txt").read()
    assert "server's view: treaty doors 0 still open (FAILED), 0 refused, 1 closed at TLS, 0 not measured | other doors 0 still open (FAILED), 1 refused" in txt
    assert "caller's view: treaty doors 0 still open (FAILED), 0 refused, 0 closed at TLS, 1 not measured" in txt


def test_a_door_the_server_still_takes_after_the_end_is_red_even_when_the_caller_cannot_verify_the_server(tmp_path):
    w = World(tmp_path)
    w.door_verdicts["ended"] = {"listed": "not_measured", "off": "not_measured"}
    w.server_verdicts["ended"] = {"listed": "open_as_listed", "off": "refused"}
    res = run(tmp_path, w)
    assert res["exit_code"] == 1 and any(f.startswith("ended: door A|federation|GET|/a".replace("|", " ")) for f in res["failures"]), res["failures"]
    assert res["phases"]["ended"]["doors_still_answering"]
    assert not any("was not measured" in u for u in res["unmeasured"]), "the caller's own trust store does not make the reading unmeasured"


def test_a_server_view_that_did_not_run_is_not_measured(tmp_path):
    w = World(tmp_path)
    w.server_raises.add("ended")
    res = run(tmp_path, w)
    assert res["exit_code"] == 1 and any("the doors of the ended phase in the server's view did not run" in u for u in res["unmeasured"])


def test_after_the_end_a_401_or_403_of_a_listed_door_is_a_refusal_and_any_other_answer_is_still_open():
    def one(status, verdict):
        d = [{"caller": "A", "answers": "B", "results": [{"lane": "registry", "method": "GET", "path": "/a", "listed": True, "status": status,
                                                          "verdict": verdict, "why": "w", "words": "x"}]}]
        out, still = tl.judge_ended_doors(d)
        return out[0]["results"][0]["verdict"], still
    assert one(401, "open_as_listed") == ("refused", [])
    assert one(403, "open_as_listed") == ("refused", [])
    v, still = one(404, "open_as_listed")
    assert v == "failed" and still, "a route that says not found answered: the door is open"
    v, still = one(200, "open_as_listed")
    assert v == "failed" and still


def test_reread_after_takes_at_most_three_growing_moments():
    assert tl.parse_rereads("0") == () and tl.parse_rereads("180") == (180.0,) and tl.parse_rereads("180,480") == (180.0, 480.0)
    assert tl.parse_rereads("180,300,480") == (180.0, 300.0, 480.0)
    for bad in ("480,180", "180,180", "180,300,300", "300,180,480", "60,120,180,240", "x"):
        try:
            tl.parse_rereads(bad)
        except ValueError:
            continue
        raise AssertionError(f"{bad!r} was taken")



def test_after_the_end_both_views_judge_every_door_as_off_the_list_and_before_it_none_does(tmp_path):
    w = World(tmp_path)
    run(tmp_path, w, reread_after="180")
    assert [c[1] for c in w.calls if c[0] == "after_end"] == ["ended", "ended", "ended_later", "ended_later"], "the caller's view and the server's view"


def test_a_door_the_treaty_opened_that_answers_after_the_end_exactly_as_it_answers_anyone_is_not_open(tmp_path):
    w = World(tmp_path)
    w.server_verdicts["ended"] = {"listed": "same_as_anyone", "off": "refused"}
    res = run(tmp_path, w)
    assert res["exit_code"] == 0, res["failures"] + res["unmeasured"]
    assert res["phases"]["ended"]["door_split"]["listed"] == {"same_as_anyone": 1} and res["phases"]["ended"]["doors_still_answering"] == []
    assert "server's view: treaty doors 0 still open (FAILED), 1 refused, 0 closed at TLS, 0 not measured" in open(tmp_path / "life_report.txt").read()


def test_judging_the_ended_doors_again_changes_nothing_and_names_each_door_that_still_answers_once():
    d = [{"caller": "A", "answers": "B", "results": [
        {"lane": "federation", "method": "GET", "path": "/b", "listed": True, "status": 200, "verdict": "open_as_listed", "why": "200"},
        {"lane": "federation", "method": "GET", "path": "/a", "listed": True, "status": 403, "verdict": "failed",
         "why": "on the list, so it must answer, but the treaty's gate refused it (403): x"}]}]
    once, still_once = tl.judge_ended_doors(d)
    again, still_again = tl.judge_ended_doors(once)            # a report replays the stored, judged results
    assert again == once and still_again == still_once and len(still_once) == 1 and "/b" in still_once[0]
    why = {r["path"]: r["why"] for r in again[0]["results"]}
    assert why["/b"].count("after the end") == 1 and why["/a"].count("after the end") == 1, "the words are not doubled"


def _ended(rows, words):
    ph = {"problems": [], "not_measured": [], "console_ok": True, "rows": rows, "row_words": words, "door_map": {}}
    return {"problems": [], "not_measured": [], "phases": {"ended": ph}, "reopened": True}


def test_after_the_end_the_board_row_passing_on_its_act_off_check_is_not_a_row_that_works_across():
    words = {"guild/board_polls_peers": "HTTP 200: A: polled 4; 4 registries of its own network on the board's own list, so exactly 4 with the Guild act off; "
                                        "B: polled 0; 0 registries of its own network on the board's own list, so exactly 0 with the Guild act off",
             "payment/a_to_b": "HTTP 200: paid"}
    res = tl.judge(_ended({"guild/board_polls_peers": "passed", "payment/a_to_b": "passed"}, words))
    works = [f for f in res["failures"] if "WORKS after the end" in f]
    assert len(works) == 1 and "payment/a_to_b" in works[0], "a payment that works after the end stays red; the board row's act-off pass does not"


def test_after_the_end_a_board_row_pass_without_its_act_off_check_stays_red():
    res = tl.judge(_ended({"guild/board_polls_peers": "passed"}, {"guild/board_polls_peers": "HTTP 200: A: polled 5 with the Guild act on"}))
    assert any("row guild/board_polls_peers WORKS after the end" in f for f in res["failures"])


def test_the_plan_of_the_readings_keeps_the_names_of_two_moments_and_puts_a_third_in_between():
    assert tl.reread_plan(()) == ([], [])
    assert tl.reread_plan((180.0,)) == ([("ended_later", 180.0)], [("reopened", 180.0)])
    assert tl.reread_plan((180.0, 480.0)) == ([("ended_later", 180.0), ("ended_last", 480.0)], [("reopened", 180.0), ("reopened_later", 480.0)])
    assert tl.reread_plan((180.0, 300.0, 480.0)) == ([("ended_later", 180.0), ("ended_mid", 300.0), ("ended_last", 480.0)],
                                                     [("reopened", 180.0), ("reopened_mid", 300.0), ("reopened_later", 480.0)])


def test_three_rereads_read_the_end_at_once_then_at_180_300_and_480_s_and_the_reopening_at_180_300_and_480_s(tmp_path):
    w = World(tmp_path)
    res = run(tmp_path, w, reread_after="180,300,480")
    assert res["exit_code"] == 0, res["failures"] + res["unmeasured"]
    assert readings(w) == ["standing", "acts_off", "ended", "ended_later", "ended_mid", "ended_last", "reopened", "reopened_mid", "reopened_later"]
    assert consoles(w) == ["standing", "acts_off", "ended", "ended", "ended", "ended", "reopened", "reopened", "reopened"]
    P = res["phases"]
    assert [P[x]["read_s_after_end"] for x in ("ended", "ended_later", "ended_mid", "ended_last")] == [0, 180, 300, 480]
    assert [P[x]["read_s_after_active"] for x in ("reopened", "reopened_mid", "reopened_later")] == [180, 300, 480]
    assert P["ended_mid"]["doors_still_answering"] == [] and "caller_view" in P["ended_mid"], "the reading in between is judged as after the end"
    txt = open(tmp_path / "life_report.txt").read()
    assert ("and again 180 s after: then 4 of 4 rows are refused" in txt and ", and again 300 s after: then 4 of 4 rows are refused" in txt
            and ", and again 480 s after: then 4 of 4 rows are refused" in txt)
    assert "ended in between, 300 s after both read it ended: rows 4 of 4 refused" in txt
    assert "read 180 s after both registries read it active, and again 300 s and 480 s after." in txt
    assert "reopened in between, 300 s after both read it active: rows 4 of 4 and doors 2 of 2 read as in the standing phase" in txt
    assert txt.index("ended later, 180 s") < txt.index("ended in between, 300 s") < txt.index("ended last, 480 s"), "the page lists them in time order"


def test_with_three_rereads_the_180_and_480_s_readings_carry_the_names_of_a_run_with_two(tmp_path):
    two, three = World(tmp_path / "two"), World(tmp_path / "three")
    os.makedirs(tmp_path / "two"), os.makedirs(tmp_path / "three")
    r2, r3 = run(tmp_path / "two", two, reread_after="180,480"), run(tmp_path / "three", three, reread_after="180,300,480")
    for x in ("ended_later", "ended_last", "reopened", "reopened_later"):
        k = "read_s_after_end" if x.startswith("ended") else "read_s_after_active"
        assert r2["phases"][x][k] == r3["phases"][x][k], x
    assert set(r3["phases"]) - set(r2["phases"]) == {"ended_mid", "reopened_mid"}


def test_a_reading_in_between_that_differs_from_the_standing_phase_is_red_on_its_own(tmp_path):
    w = World(tmp_path)
    w.rows["reopened_mid"]["payment/b_to_a"] = "failed"
    w.rows["ended_mid"]["guild/bid"] = "passed"
    res = run(tmp_path, w, reread_after="180,300,480")
    assert res["exit_code"] == 1
    assert any(f.startswith("reopened in between: row payment/b_to_a read") for f in res["failures"]), res["failures"]
    assert any(f.startswith("ended in between: row guild/bid WORKS after the end") for f in res["failures"]), res["failures"]
    assert not any(f.startswith(("reopened: row", "reopened later: row", "ended later: row", "ended last: row")) for f in res["failures"])


def test_the_plan_names_all_three_waits_of_reread_after(tmp_path, capsys):
    argv = ["--a", "sbx-alpha", "--b", "nt261219x91a", "--b-public", "https://b.example", "--env-file", "x", "--out", str(tmp_path),
            "--acts-off-cmd", "a", "--end-cmd", "b", "--reopen-cmd", "c", "--reread-after", "180,300,480"]
    assert tl.main(argv) == 0
    out = capsys.readouterr().out
    assert "read again 180 s and 300 s and 480 s after the end" in out and "180 s and 300 s and 480 s after both read it active" in out
    assert not os.path.exists(tmp_path / "life.json")
