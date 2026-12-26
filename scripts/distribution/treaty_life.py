#!/usr/bin/env python3
"""87-TS --life (V0687), the host side: the doors and the refusals of a treaty once more with every act switched off, after the treaty was ended, and
after it was opened again. Once per release, on the standing sandbox network, never on production.

    treaty_life.py --a sbx-alpha --b nt261219x91a --a-public https://sandbox-a.theprotocol.cloud --b-public https://nt261219x91a.theprotocol.cloud \\
                   --env-file <the partner side's env file> --out RUNDIR [--overlay AV_TREE] \\
                   --acts-off-cmd "<release's command>" --end-cmd "<release's command>" --reopen-cmd "<release's command>" --go

The commands are release's (this script switches nothing and ends nothing itself). The sequence, in this order:

    standing   the refused rows and the doors as they are (the baseline: the first run's numbers)
    acts off   --acts-off-cmd, then the partners page of both registries must read every act off; the rows and the doors again
    switches   with --acts-on-cmd the switches come back to their standing words before the end, so that after it a refusal names the treaty
      (gate)   with --gate acts_off the script waits here for the file RUNDIR/go_acts_off: another walk (session-code's Guild walk, which makes its
               own orders and ends the treaty itself) runs now and nothing else runs on the two networks
    ended      when both registries do not read the treaty severed after the gate, --end-cmd ends it; then the script waits until both read it
               severed, and: every row REFUSED with its reason (the plain payment included), the doors (a door the treaty opened is refused now), both
               ledgers 0.0 after every row, and what either side had reserved for work in flight is paid or back (no reservation open in either
               registry's or either ledger's table)
      (gate)   with --gate ended the script waits for RUNDIR/go_reopen before the reopening
    reopened   --reopen-cmd; the rows and the doors once more: the same switches, the same caps and shares, the partner rows active, the same
               numbers as the standing phase

With --reread-after N (seconds; 0, the default, changes nothing): the phase after the end is read a second time N s after both registries read the
treaty ended ("ended later", before the gate reopen; the first reading still counts, and so does the second), and the phase after the reopening is
read N s after both registries read the treaty active instead of at once. It measures whether a treaty's end and its reopening take a while to reach
every door and row, and how long. With --reread-after N,M the end is read a third time M s after it ("ended last") and the reopening is read at N s
("reopened") and again at M s ("reopened later"). With --reread-after N,M,K one more reading sits between the first and the last, at M s ("ended in
between", "reopened in between"), and the last is at K s: the first and the last reading keep their names, so a run with three moments compares one
to one with a run with two. Every reading is judged on its own, and the reopened ones against the standing phase. A reread asks
the console suite for its own phase (the suite knows standing, acts_off, ended, reopened and state), and a reading whose result holds no row (an
error, or nothing) is NOT MEASURED.

After the end every door is dialed twice and judged as off the list (a door the treaty opened may only refuse, be closed, or answer exactly as it
answers anyone): THE SERVER'S VIEW, the verdict, presents the caller network's certificate and does not verify the server, so it shows whether the
server still takes the partner's certificate (a TLS alert of the server is CLOSED AT TLS, a 401 or 403 is REFUSED, any other answer is a door that
still answers); THE CALLER'S VIEW verifies the server as the registry's own client does, so it shows the caller's own trust store, and is reported
beside it.

THE REOPENING ALWAYS RUNS once the first command was started: when something in between is red, when a command fails, when the script is stopped
(SIGINT, SIGTERM) or a gate times out. Before the end command starts, RUNDIR/OPEN_THE_TREATY_AGAIN.txt names the reopen command; it is removed after
a reopening that was read back. A reopen command must be safe to run when the treaty is still open (it restores the switches too).

Exit code 0 only when nothing failed, nothing is unmeasured and the treaty was read back open. Sandbox containers only; the env file is read by
docker, never by this script and never printed.
"""
import argparse
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))     # `python3 -I` leaves the script's folder off the path
import treaty_report as rep  # noqa: E402
import treaty_run as run_mod  # noqa: E402
import treaty_stays as stays  # noqa: E402
from treaty_doors import CLOSED_GATEWAY, CLOSED_TLS, FAILED as D_FAILED, NOT_MEASURED as D_NOT, OPEN_OK, REFUSED as D_REFUSED  # noqa: E402
from treaty_walk import Refused  # noqa: E402

ACTS = ("guild", "contracts", "a2a", "audit_grants")
PHASES = ("standing", "acts_off", "ended", "ended_later", "ended_mid", "ended_last", "reopened", "reopened_mid", "reopened_later")
LABEL = {"standing": "standing", "acts_off": "acts off", "ended": "ended", "ended_later": "ended later", "ended_mid": "ended in between",
         "ended_last": "ended last", "reopened": "reopened", "reopened_mid": "reopened in between", "reopened_later": "reopened later"}
ENDED_PHASES = ("ended", "ended_later", "ended_mid", "ended_last")          # in the order they are read
REOPENED_PHASES = ("reopened", "reopened_mid", "reopened_later")             # in the order they are read
OPTIONAL_PHASES = ("ended_later", "ended_mid", "ended_last", "reopened_mid", "reopened_later")     # only with --reread-after (reread_plan)
# the phase the console suite runs for each reading: the suite knows standing, acts_off, ended, reopened and state, and a reread asks the
# questions of its phase again
SUITE_PHASE = {"ended_later": "ended", "ended_mid": "ended", "ended_last": "ended", "reopened_mid": "reopened", "reopened_later": "reopened"}
ENDED_STATES = ("severed", "ended")
ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,80}$")
SAFETY_FILE = "OPEN_THE_TREATY_AGAIN.txt"
RESERVATION_SQL = {"registry": ("{p}-db", "SELECT id FROM cross_root_reservations WHERE state <> 'ended' ORDER BY id"),
                   "ledger": ("{p}-teg-db", "SELECT reservation_id FROM fx_reservations WHERE closed_at IS NULL ORDER BY reservation_id")}


class Stop(Exception):
    """The run ends here (the reason is already on the page); the reopening still runs when a command was started."""


class Signalled(Stop):
    """A signal asked the script to stop: it goes through the reopening first, and the page says the run is incomplete."""


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# -- judging ------------------------------------------------------------------------------------------------------------------------------

def rows_of(console):
    """{row id: (outcome, got, reason)} of the console's rows."""
    out = {}
    for r in (console or {}).get("results") or []:
        d = r.get("responseData") or {}
        if d.get("kind") == "row":
            out[d.get("id")] = (d.get("outcome"), d.get("got", ""), d.get("reason", ""))
    return out


def state_of(console):
    """The partners page numbers the flow carried in its data row (None when the run carried none)."""
    for r in (console or {}).get("results") or []:
        d = r.get("responseData") or {}
        if d.get("id") == "life/state" and d.get("kind") == "data":
            return (d.get("extra") or {}).get("state")
    return None


def judge_ended_doors(directions):
    """The doors' verdicts after the end: a door the treaty opened (listed) must be REFUSED or closed now; a listed door that still answers is red;
    the gate's own 403 on a listed door is the expected refusal here (the standing judge calls it a failure). Doors off the list judge as ever.
    Returns the directions with each result's `verdict` and `why` rewritten and the list of the doors that still answer."""
    still = []
    out = []
    for d in directions or []:
        results = []
        for r in d.get("results") or []:
            r = dict(r)
            if str(r.get("why", "")).startswith("after the end"):
                # judged already (a report replays the stored results): keep its verdict and words, and count it once more
                if r["verdict"] == D_FAILED and str(r["why"]).startswith("after the end the door still answers"):
                    still.append(f"{d.get('caller')} -> {d.get('answers')} {r['lane']} lane {r['method']} {r['path']}: {r.get('status')}")
            elif r.get("status") in (401, 403) and r["verdict"] in (OPEN_OK, D_FAILED):
                r["verdict"] = D_REFUSED
                r["why"] = f"after the end the server refuses the certificate ({r.get('status')}): {str(r.get('words') or '')[:120]}"
            elif r.get("listed"):
                if r["verdict"] in (OPEN_OK, D_FAILED) and "treaty's gate refused it" not in str(r.get("why", "")):
                    r["verdict"] = D_FAILED
                    r["why"] = f"after the end the door still answers ({r.get('status')}): {r.get('why')}"
                    still.append(f"{d.get('caller')} -> {d.get('answers')} {r['lane']} lane {r['method']} {r['path']}: {r.get('status')}")
                elif r["verdict"] == D_FAILED and "treaty's gate refused it" in str(r.get("why", "")):
                    r["verdict"] = D_REFUSED
                    r["why"] = "the door the treaty opened is refused after the end (403)"
            results.append(r)
        out.append({**d, "results": results})
    return out, still


def door_split(doors):
    """The final verdicts counted apart for the doors the treaty opened (listed) and for the other doors."""
    out = {"listed": {}, "other": {}}
    for d in (doors or {}).get("directions") or []:
        for r in d.get("results") or []:
            half = out["listed" if r.get("listed") else "other"]
            half[r["verdict"]] = half.get(r["verdict"], 0) + 1
    return out


def split_words(c, ended):
    """One half of door_split in the report's words: open / refused / closed at TLS / not measured (after the end an answer is a FAILED door)."""
    opened = c.get(OPEN_OK, 0) + (c.get(D_FAILED, 0) if ended else 0)
    refused = c.get(D_REFUSED, 0) + c.get(CLOSED_GATEWAY, 0) + c.get("same_as_anyone", 0)
    parts = [f"{opened} {'still open (FAILED)' if ended else 'open'}", f"{refused} refused", f"{c.get(CLOSED_TLS, 0)} closed at TLS", f"{c.get(D_NOT, 0)} not measured"]
    if c.get("allowed_on_purpose"):
        parts.append(f"{c['allowed_on_purpose']} answering on purpose")
    if not ended and c.get(D_FAILED):
        parts.append(f"{c[D_FAILED]} FAILED")
    return ", ".join(parts)


def door_map(doors):
    return {(d.get("caller"), r["lane"], r["method"], r["path"]): r["verdict"] for d in (doors or {}).get("directions") or [] for r in d.get("results") or []}


def phase_numbers(console, doors):
    """The phase's numbers by the report's five words, for the rows and for the doors."""
    cv = rep.counts(rep.console_verdicts(console))
    dv = rep.counts(rep.door_verdicts(doors))
    return {"rows": cv, "doors": dv}


def plain_state_problems(state, want_acts_off=False, want_treaty=None):
    """What a read of the partners page contradicts: an act still on, a treaty in another state than wanted, a page that could not be read."""
    out = []
    for side in ("A", "B"):
        s = (state or {}).get(side) or {}
        if s.get("error"):
            out.append(f"{side}: {s['error']}")
            continue
        if want_acts_off:
            on = [k for k, v in (s.get("acts") or {}).items() if v != "off"]
            if on:
                out.append(f"{side}: the switch of {', '.join(on)} still reads on")
            missing = [k for k in ACTS if k not in (s.get("acts") or {})]
            if missing:
                out.append(f"{side}: the page names no switch for {', '.join(missing)}")
        if want_treaty == "active" and s.get("treaty") != "active":
            out.append(f"{side}: the treaty reads {s.get('treaty')!r}, not 'active'")
        if want_treaty == "ended" and s.get("treaty") not in ENDED_STATES:
            out.append(f"{side}: the treaty reads {s.get('treaty')!r}, not one of {'/'.join(ENDED_STATES)}")
    return out


def withdrawn_sides(state):
    """The sides whose partners page reads the treaty in a state that is neither active nor unreadable (draining, severed, ...): a withdrawal there
    has already begun, whoever sent it."""
    out = []
    for side in ("A", "B"):
        s = (state or {}).get(side) or {}
        if not s.get("error") and s.get("treaty") not in (None, "active"):
            out.append((side, s.get("treaty")))
    return out


# -- the parts that touch the boxes (each one injectable for the tests) ------------------------------------------------------------------------

def run_command(argv, timeout=1800, runner=subprocess.run):
    """(exit code, last lines of its output): one of release's commands."""
    r = runner(argv, capture_output=True, text=True, timeout=timeout)
    tail = "\n".join(((r.stdout or "") + (r.stderr or "")).strip().splitlines()[-12:])
    return r.returncode, tail


def reservations_open(a, run=stays.psql):
    """{'A registry': [ids] | None, 'A ledger': ..., 'B registry': ..., 'B ledger': ...}: the room still held for work in flight (None: unreadable)."""
    out = {}
    for label, prefix in (("A", a.a), ("B", a.b)):
        for kind, (cont, sql) in RESERVATION_SQL.items():
            try:
                out[f"{label} {kind}"] = [r[0] for r in run(cont.format(p=prefix), sql)]
            except Exception as e:  # noqa: BLE001 (an unreadable table is NOT an empty one)
                out[f"{label} {kind}"] = None
                out[f"{label} {kind} (why)"] = str(e)[:160]
    return out


def reservation_problems(held):
    unread = [k for k, v in held.items() if v is None]
    still = {k: v for k, v in held.items() if isinstance(v, list) and v}
    return still, unread


class Io:
    """What the life run does to the world: the console's flow, the doors, release's commands, the reservation tables, the clock, the gates."""

    def __init__(self, a, out):
        self.a, self.out = a, out
        self.console = lambda phase, path, rows=True: run_mod.run_console(
            a.a, a.env_file, a.overlay, path, checks=False, rows=rows, timeout=a.console_timeout, phase=phase, fixtures_on=False)
        self.doors = lambda path, after_end=False: run_mod.run_doors(a.a, a.b, a.a_public, a.b_public, path, a.own_metrics, after_end=after_end)
        self.doors_server = lambda path: run_mod.run_doors(a.a, a.b, a.a_public, a.b_public, path, a.own_metrics, server_view=True, after_end=True)
        self.command = run_command
        self.reservations = lambda: reservations_open(a)
        self.sleep = time.sleep
        self.clock = time.time
        self.gate = self._gate

    def _gate(self, name, timeout):
        """Wait for RUNDIR/go_<name>; True when it came, False when the time ran out."""
        path = os.path.join(self.out, f"go_{name}")
        print(f"GATE {name}: touch {path} to go on ({int(timeout)} s)", flush=True)
        end = self.clock() + timeout
        while self.clock() < end:
            if os.path.exists(path):
                return True
            self.sleep(5)
        return False


# -- the run -------------------------------------------------------------------------------------------------------------------------------

def measure(io, folder, phase, res):
    """One phase's rows and doors, written as console_<phase>.json and doors_<phase>.json; the numbers into res."""
    ph = {"phase": phase, "started": now_iso(), "problems": [], "not_measured": []}
    res["phases"][phase] = ph
    cpath, dpath = os.path.join(folder, f"console_{phase}.json"), os.path.join(folder, f"doors_{phase}.json")
    try:
        io.console(SUITE_PHASE.get(phase, phase), cpath)
    except Exception as e:  # noqa: BLE001 (said on the page, never hidden)
        ph["not_measured"].append(f"the rows of the {LABEL[phase]} phase did not run: {type(e).__name__}: {str(e)[:200]}")
    try:
        if phase in ENDED_PHASES:
            io.doors(dpath, after_end=True)          # every door judged as off the list: it may refuse, be closed, or answer as it answers anyone
        else:
            io.doors(dpath)
    except Exception as e:  # noqa: BLE001
        ph["not_measured"].append(f"the doors of the {LABEL[phase]} phase did not run: {type(e).__name__}: {str(e)[:200]}")
    if phase in ENDED_PHASES:
        # after the end the question is whether the SERVER still takes the partner's certificate: a call that presents it and does not verify
        # the server; the verifying dial above stays as the caller's view (it shows the caller's own trust store)
        spath = os.path.join(folder, f"doors_{phase}_server.json")
        try:
            io.doors_server(spath)
        except Exception as e:  # noqa: BLE001
            ph["not_measured"].append(f"the doors of the {LABEL[phase]} phase in the server's view did not run: {type(e).__name__}: {str(e)[:200]}")
    console = rep.load(folder, f"console_{phase}.json")[0]
    doors = rep.load(folder, f"doors_{phase}.json")[0]
    if console is not None and (console.get("error") or not rows_of(console)):
        ph["not_measured"].append(f"the rows of the {LABEL[phase]} phase did not run: {str(console.get('error') or 'the result holds no row')[:200]}")
    if phase in ENDED_PHASES:
        caller_view = doors
        if caller_view is not None:
            cdirs, cstill = judge_ended_doors(caller_view.get("directions"))
            ph["caller_view"] = {"numbers": rep.counts(rep.door_verdicts({**caller_view, "directions": cdirs})), "still_answering": cstill,
                                 "split": door_split({"directions": cdirs})}
        doors = rep.load(folder, f"doors_{phase}_server.json")[0]
        dpath = os.path.join(folder, f"doors_{phase}_server.json")
    ph["console_ok"], ph["doors_ok"] = console is not None, doors is not None
    ph["rows"] = {k: v[0] for k, v in rows_of(console).items()}
    ph["row_words"] = {k: (v[1] or v[2])[:200] for k, v in rows_of(console).items()}
    ph["state"] = state_of(console)
    if doors is not None:
        if phase in ENDED_PHASES:
            dirs, still = judge_ended_doors(doors.get("directions"))
            doors = {**doors, "directions": dirs}
            json.dump(doors, open(dpath, "w"))
            ph["doors_still_answering"] = still
        ph["door_map"] = {"|".join(map(str, k)): v for k, v in door_map(doors).items()}
        ph["door_split"] = door_split(doors)
    ph["numbers"] = phase_numbers(console, doors) if (console is not None or doors is not None) else {}
    return ph


def read_state(io, folder, tag):
    """The partners page of both registries (the flow's state phase); None when it could not be read."""
    path = os.path.join(folder, f"state_{tag}.json")
    try:
        io.console("state", path, rows=False)
    except Exception:  # noqa: BLE001
        return None
    return state_of(rep.load(folder, os.path.basename(path))[0])


def wait_for(io, folder, tag, ok, seconds, every=20):
    """Poll the partners page until `ok(state)` says yes or the time is out: (state, reached)."""
    end = io.clock() + seconds
    state = None
    while True:
        state = read_state(io, folder, tag)
        if state is not None and ok(state):
            return state, True
        if io.clock() >= end:
            return state, False
        io.sleep(every)


def wait_until(io, moment):
    """Sleep until the clock reads `moment` (a --reread-after reading); nothing when it is already past."""
    rest = moment - io.clock()
    if rest > 0:
        io.sleep(rest)


def reopen(io, a, folder, res):
    """The reopening, always: the command, then the partners page read until both registries say active (and, with --acts-on-cmd, the switches back)."""
    try:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)       # nothing interrupts the reopening
        signal.signal(signal.SIGINT, signal.SIG_IGN)
    except ValueError:
        pass                                                # not the main thread (a test)
    rc, tail = io.command(shlex.split(a.reopen_cmd))
    res["commands"]["reopen"] = {"exit": rc, "tail": tail, "at": now_iso()}
    if rc:
        res["problems"].append(f"THE REOPEN COMMAND FAILED (exit {rc}): the treaty may still be ended. Run it by hand: {a.reopen_cmd}")
        return False
    state, reached = wait_for(io, folder, "reopen", lambda s: not plain_state_problems(s, want_treaty="active"), a.settle_seconds)
    res["reopen_state"] = state
    res["reopen_active_clock"] = io.clock() if reached else None
    if not reached:
        res["problems"].append("THE TREATY DOES NOT READ ACTIVE AFTER THE REOPEN COMMAND on both registries "
                               f"({'; '.join(plain_state_problems(state, want_treaty='active')) or 'the page could not be read'}); run it again by hand: {a.reopen_cmd}")
        return False
    return True


def parse_rereads(value):
    """--reread-after: '0' -> (), 'N' -> (N,), 'N,M' -> (N, M), 'N,M,K' -> (N, M, K), each moment later than the one before; ValueError for anything
    else."""
    out = tuple(x for x in (float(v) for v in str(value).split(",") if v.strip()) if x > 0)
    if len(out) > 3 or list(out) != sorted(set(out)):
        raise ValueError(f"--reread-after takes at most three growing moments, not {value!r}")
    return out


REREAD_NAMES = {0: ((), ()), 1: (("ended_later",), ("reopened",)), 2: (("ended_later", "ended_last"), ("reopened", "reopened_later")),
                3: (("ended_later", "ended_mid", "ended_last"), ("reopened", "reopened_mid", "reopened_later"))}


def reread_plan(rereads):
    """The rereads after the end and the readings after the reopening for the moments of --reread-after: ([(phase, s after both read it ended)],
    [(phase, s after both read it active)]). The first and the last moment keep the names they have with two moments, a third reads in between."""
    ended, reopened = REREAD_NAMES[len(rereads)]
    return list(zip(ended, rereads)), list(zip(reopened, rereads))


def run_life(a, io):
    """The whole sequence; returns the result dict (also written as life.json)."""
    folder = a.out
    a.rereads = parse_rereads(a.reread_after) if not isinstance(getattr(a, "rereads", None), tuple) else a.rereads
    a.reread_after = a.rereads[0] if a.rereads else 0.0
    res = {"a": a.a, "b": a.b, "started": now_iso(), "commands": {}, "phases": {}, "problems": [], "not_measured": [], "reopened": False,
           "reread_after": a.reread_after, "rereads": list(getattr(a, "rereads", ()) or ())}
    commands_started = False
    ended_ok = False
    try:
        measure(io, folder, "standing", res)
        st = res["phases"]["standing"].get("state")
        res["standing_state"] = st
        if st is None or any((st.get(s) or {}).get("error") for s in ("A", "B")):
            res["problems"].append("the partners page of the standing network could not be read: nothing is ended on a network whose state is not known")
            raise Stop("standing state unknown")
        if plain_state_problems(st, want_treaty="active"):
            res["problems"].append("the treaty does not read active before the run: " + "; ".join(plain_state_problems(st, want_treaty="active")))
            raise Stop("not active at the start")
        # 1. acts off
        if a.acts_off_cmd:
            commands_started = True
            rc, tail = io.command(shlex.split(a.acts_off_cmd))
            res["commands"]["acts_off"] = {"exit": rc, "tail": tail, "at": now_iso()}
            if rc:
                res["problems"].append(f"the acts-off command failed (exit {rc}): {tail[-200:]}")
                raise Stop("acts off failed")
        state, reached = wait_for(io, folder, "acts_off", lambda s: not plain_state_problems(s, want_acts_off=True), 120)
        ph = measure(io, folder, "acts_off", res)
        if not reached:
            ph["problems"] += ["every act should read off on both registries: " + "; ".join(plain_state_problems(state, want_acts_off=True))]
        # 1b. the switches back to the standing words, so that after the end the reason a row is refused for is the treaty and not a switch
        if a.acts_on_cmd:
            rc, tail = io.command(shlex.split(a.acts_on_cmd))
            res["commands"]["acts_on"] = {"exit": rc, "tail": tail, "at": now_iso()}
            if rc:
                res["problems"].append(f"the acts-on command failed (exit {rc}): {tail[-200:]}")
                raise Stop("acts on failed")
            want = {s: ((st.get(s) or {}).get("acts")) for s in ("A", "B")}
            state, back = wait_for(io, folder, "acts_on", lambda s: all((s.get(x) or {}).get("acts") == want[x] for x in ("A", "B")), 120)
            if not back:
                res["problems"].append("the switches did not read as in the standing phase after the acts-on command: the refusals after the end may name a switch, not the treaty")
        # 2. the end: from here the treaty may be ended at any moment (by the walk that runs during the gate, or by --end-cmd), so the way back is written down first
        open(os.path.join(folder, SAFETY_FILE), "w").write(f"The treaty is about to be ended (treaty_life.py, {now_iso()}) and is not read back open.\nOpen it again with:\n{a.reopen_cmd}\n")
        commands_started = True
        held_before = io.reservations()
        res["reservations_before_end"] = held_before
        if "acts_off" in a.gate and not io.gate("acts_off", a.gate_timeout):
            res["problems"].append(f"the gate acts_off was not opened within {int(a.gate_timeout)} s: the treaty was not ended by anybody before this run gave up")
            raise Stop("gate acts_off timed out")
        state = read_state(io, folder, "after_gate")
        res["ended_by"] = "the walk that ran during the gate" if (state is not None and not plain_state_problems(state, want_treaty="ended")) else None
        begun = withdrawn_sides(state) if res["ended_by"] is None else []
        if begun:
            # a side already reads draining (or ended): the walk withdrew; the end command below only completes that end or waits for it
            res["ended_by"] = ("the walk that ran during the gate (at this run's read after it: " + ", ".join(f"{x} reads {t!r}" for x, t in begun) +
                               "; the end command only completed that end or waited for it)")
        if not (state is not None and not plain_state_problems(state, want_treaty="ended")) and a.end_cmd:
            rc, tail = io.command(shlex.split(a.end_cmd))
            res["commands"]["end"] = {"exit": rc, "tail": tail, "at": now_iso()}
            if not begun:
                res["ended_by"] = "this run's end command"
            if rc:
                res["problems"].append(f"the end command failed (exit {rc}): {tail[-200:]}")
                raise Stop("end failed")
        state, ended_ok = wait_for(io, folder, "end", lambda s: not plain_state_problems(s, want_treaty="ended"), a.settle_seconds)
        res["end_state"] = state
        end_clock = io.clock()
        if not ended_ok:
            res["not_measured"].append("the treaty did not read ended (severed) on both registries within "
                                       f"{a.settle_seconds} s ({'; '.join(plain_state_problems(state, want_treaty='ended')) or 'the page could not be read'}): "
                                       "the rows and doors after the end were not run, because they would measure a treaty that is still draining")
        else:
            end_by = io.clock() + a.settle_seconds
            held = io.reservations()
            while any(isinstance(v, list) and v for v in held.values()) and io.clock() < end_by:
                io.sleep(15)
                held = io.reservations()
            res["reservations_after_end"] = held
            at = round(io.clock() - end_clock)
            ph = measure(io, folder, "ended", res)
            ph["read_s_after_end"] = at
            still, unread = reservation_problems(held)
            if still:
                ph["problems"].append("room reserved for work in flight is still open after the end: " + "; ".join(f"{k}: {', '.join(v[:5])}" for k, v in still.items()))
            if unread:
                ph["not_measured"].append("a reservation table could not be read: " + ", ".join(unread))
            ph["reserved_before"] = {k: v for k, v in held_before.items() if isinstance(v, list)}
            ph["reserved_after"] = {k: v for k, v in held.items() if isinstance(v, list)}
            for name, n in reread_plan(a.rereads)[0]:
                wait_until(io, end_clock + n)
                at = round(io.clock() - end_clock)
                measure(io, folder, name, res)["read_s_after_end"] = at
        if "ended" in a.gate and not io.gate("reopen", a.gate_timeout):
            res["problems"].append(f"the gate reopen was not opened within {int(a.gate_timeout)} s: the treaty is opened again now")
    except Stop as e:
        res["stopped"] = str(e)
        if isinstance(e, Signalled):
            res["problems"].append(f"the run was stopped before its end ({e}): what was not run is not measured")
    except BaseException as e:  # noqa: BLE001 (a crash or a signal still goes through the reopening)
        res["stopped"] = f"{type(e).__name__}: {str(e)[:200]}"
        res["problems"].append(f"the run stopped before its end ({res['stopped']})")
    finally:
        if commands_started:
            try:
                res["reopened"] = reopen(io, a, folder, res)
            except BaseException as e:  # noqa: BLE001
                res["problems"].append(f"THE REOPENING RAISED {type(e).__name__}: {str(e)[:160]}; run it by hand: {a.reopen_cmd}")
            if res["reopened"]:
                try:
                    os.remove(os.path.join(folder, SAFETY_FILE))
                except OSError:
                    pass
                try:
                    t0 = res.get("reopen_active_clock")
                    for name, n in (reread_plan(a.rereads)[1] if (a.rereads and t0 is not None) else [("reopened", 0.0)]):
                        if t0 is not None:
                            wait_until(io, t0 + n)
                        at = round(io.clock() - t0) if t0 is not None else None
                        measure(io, folder, name, res)["read_s_after_active"] = at
                except BaseException as e:  # noqa: BLE001
                    res["not_measured"].append(f"the rows and doors after the reopening did not run: {type(e).__name__}: {str(e)[:160]}")
    res["ended"] = now_iso()
    judge(res)
    json.dump(res, open(os.path.join(folder, "life.json"), "w"), indent=1, default=str)
    open(os.path.join(folder, "life_report.txt"), "w").write(render(res))
    return res


# The Guild board row checks what each board polls against the Guild act's state: with the act off (after the end) it passes only when each
# network polls its own registries and none of the other network's, which is the end's own promise, so a pass there is not a row that works across.
BOARD_ROW_ID = "guild/board_polls_peers"


def judge(res):
    """The verdict lines: res['failures'] and res['unmeasured'] (each a sentence), from what each phase measured."""
    fails, unm = list(res["problems"]), list(res["not_measured"])
    P = res["phases"]
    for name, ph in P.items():
        for p in ph["problems"]:
            fails.append(f"{LABEL[name]}: {p}")
        for n in ph["not_measured"]:
            unm.append(f"{LABEL[name]}: {n}")
        if not ph.get("console_ok") and not any("rows" in n for n in ph["not_measured"]):
            unm.append(f"{LABEL[name]}: the console's result of the phase is missing")
        for rid, outcome in (ph.get("rows") or {}).items():
            words = (ph.get("row_words") or {}).get(rid, "")
            if outcome == "failed":
                fails.append(f"{LABEL[name]}: row {rid} failed: {words}")
            elif outcome == "not_measured":
                unm.append(f"{LABEL[name]}: row {rid} was not measured: {words}")
            elif name in ENDED_PHASES and outcome == "passed":
                if rid == BOARD_ROW_ID and "act off" in str(words):
                    continue   # its own check with the Guild act off: each network polls only its own registries, the other network's none
                fails.append(f"{LABEL[name]}: row {rid} WORKS after the end: {words}")
        for k, v in (ph.get("door_map") or {}).items():
            if v == D_FAILED:
                fails.append(f"{LABEL[name]}: door {k.replace('|', ' ')} failed")
            elif v == D_NOT:
                unm.append(f"{LABEL[name]}: door {k.replace('|', ' ')} was not measured")
    st = res.get("standing_state")
    for name in [x for x in REOPENED_PHASES if x in P]:
        lab, rb = LABEL[name], P[name].get("state")
        if rb is None:
            unm.append(f"{lab}: the partners page after the reopening could not be read")
        else:
            from_ = {s: (st or {}).get(s) or {} for s in ("A", "B")}
            diffs = []
            for side in ("A", "B"):
                b, a2 = from_[side], rb.get(side) or {}
                if b.get("error") or a2.get("error"):
                    diffs.append(f"{side}: not comparable ({b.get('error') or a2.get('error')})")
                    continue
                for k in ("treaty", "root", "acts", "caps", "shares"):
                    if b.get(k) != a2.get(k):
                        diffs.append(f"{side}: {k} read {b.get(k)!r} before and reads {a2.get(k)!r} now")
            fails += [f"{lab}: {d}" for d in diffs]
        sr, rr = P["standing"].get("rows") or {}, P[name].get("rows") or {}
        for rid in sorted(set(sr) | set(rr)):
            if sr.get(rid) != rr.get(rid):
                fails.append(f"{lab}: row {rid} read {sr.get(rid)!r} in the standing phase and reads {rr.get(rid)!r} now")
        sd, rd = P["standing"].get("door_map") or {}, P[name].get("door_map") or {}
        for k in sorted(set(sd) | set(rd)):
            if sd.get(k) != rd.get(k):
                fails.append(f"{lab}: door {k.replace('|', ' ')} read {sd.get(k)!r} in the standing phase and reads {rd.get(k)!r} now")
    if "reopened" not in P and res.get("reopened"):
        unm.append("reopened: the rows and doors after the reopening did not run")
    if not res.get("reopened"):
        fails.append("THE TREATY WAS NOT READ BACK OPEN")
    res["failures"], res["unmeasured"] = fails, unm
    res["exit_code"] = 0 if not fails and not unm else 1
    return res


def render(res):
    P = res["phases"]
    lines = [f"THE LIFE OF THE TREATY between {res['a']} and {res['b']} (87-TS --life), {res['started']} to {res.get('ended', '?')}", ""]
    moments = tuple(res.get("rereads") or ([res["reread_after"]] if res.get("reread_after") else []))
    nre = len(moments)
    asked = {x for plan in reread_plan(moments) for x, _ in plan}
    width = max(len(LABEL[x]) for x in PHASES)
    for name in PHASES:
        ph = P.get(name)
        if ph is None:
            if name in OPTIONAL_PHASES and name not in asked:
                continue
            lines.append(f"  {LABEL[name]:<{width}} not run")
            continue
        n = ph.get("numbers") or {}
        r, d = n.get("rows") or {}, n.get("doors") or {}
        lines.append(f"  {LABEL[name]:<{width}} rows: {r.get(rep.REFUSED, 0)} refused as expected, {r.get(rep.WORKS, 0)} works, {r.get(rep.FAILED, 0)} FAILED, "
                     f"{r.get(rep.NOT_MEASURED, 0)} NOT MEASURED | doors: {d.get(rep.WORKS, 0)} open as listed, {d.get(rep.REFUSED, 0)} refused or closed, "
                     f"{d.get(rep.FAILED, 0)} FAILED, {d.get(rep.NOT_MEASURED, 0)} NOT MEASURED")
    lines += ["", "IN PLAIN WORDS"]
    e = P.get("ended")
    if e is not None:
        refused = sum(1 for v in (e.get("rows") or {}).values() if v == "refused_as_expected")
        lines.append(f"  After the end {refused} of {len(e.get('rows') or {})} rows are refused, each with its reason; "
                     f"{len(e.get('doors_still_answering') or [])} door(s) the treaty opened still answer.")
        for k, v in sorted((e.get("row_words") or {}).items()):
            lines.append(f"    {k}: {v[:170]}")
        later = [P[x] for x in ENDED_PHASES[1:] if P.get(x) is not None]
        if later:
            parts = []
            for el in later:
                refused2 = sum(1 for v in (el.get("rows") or {}).values() if v == "refused_as_expected")
                parts.append(f"again {el.get('read_s_after_end')} s after: then {refused2} of {len(el.get('rows') or {})} rows are refused and "
                             f"{len(el.get('doors_still_answering') or [])} door(s) the treaty opened still answer")
            lines.append(f"  Read at once ({e.get('read_s_after_end')} s after both read it ended) and " + ", and ".join(parts) + ".")
        lines.append("  The doors after the end, per reading. The server's view (the verdict): each call presents the caller network's certificate "
                     "and does not verify the server, so it shows whether the server still takes the partner's certificate. The caller's view: the "
                     "same calls verifying the server, so they show the caller's own trust store.")
        for x in ENDED_PHASES:
            ph = P.get(x)
            if ph is None:
                continue
            rows = ph.get("rows") or {}
            sp, cv = ph.get("door_split") or {}, (ph.get("caller_view") or {}).get("split")
            lines.append(f"    {LABEL[x]}, {ph.get('read_s_after_end')} s after both read it ended: rows "
                         f"{sum(1 for v in rows.values() if v == 'refused_as_expected')} of {len(rows)} refused{'' if rows else ' (NOT MEASURED: no row ran)'}")
            lines.append(f"      server's view: treaty doors {split_words(sp.get('listed') or {}, True)} | other doors {split_words(sp.get('other') or {}, True)}")
            if cv is not None:
                lines.append(f"      caller's view: treaty doors {split_words(cv.get('listed') or {}, True)} | other doors {split_words(cv.get('other') or {}, True)}")
        lines.append(f"  Room reserved for work in flight: before the end {sum(len(v) for v in (e.get('reserved_before') or {}).values())} open, "
                     f"after the end {sum(len(v) for v in (e.get('reserved_after') or {}).values())} open (registry and ledger tables of both networks).")
    else:
        lines.append("  The phase after the end did not run.")
    lines.append(f"  The treaty was read back open: {'yes' if res.get('reopened') else 'NO'}.")
    ro, rl = P.get("reopened"), [P[x] for x in REOPENED_PHASES[1:] if P.get(x) is not None]
    if nre and ro is not None:
        again = (", and again " + " and ".join(f"{x.get('read_s_after_active')} s" for x in rl) + " after") if rl else ""
        lines.append(f"  The rows and doors after the reopening were read {ro.get('read_s_after_active')} s after both registries read it active{again}.")
    sr0, sd0 = (P.get("standing") or {}).get("rows") or {}, (P.get("standing") or {}).get("door_map") or {}
    for x in REOPENED_PHASES:
        ph = P.get(x)
        if ph is None:
            continue
        rr, rd, sp = ph.get("rows") or {}, ph.get("door_map") or {}, ph.get("door_split") or {}
        lines.append(f"    {LABEL[x]}, {ph.get('read_s_after_active')} s after both read it active: rows {sum(1 for k in sr0 if rr.get(k) == sr0[k])} of {len(sr0)} "
                     f"and doors {sum(1 for k in sd0 if rd.get(k) == sd0[k])} of {len(sd0)} read as in the standing phase | treaty doors "
                     f"{split_words(sp.get('listed') or {}, False)} | other doors {split_words(sp.get('other') or {}, False)}")
    if res["failures"]:
        lines += ["", "FAILURES"] + [f"  - {x[:400]}" for x in res["failures"]]
    if res["unmeasured"]:
        lines += ["", "NOT MEASURED"] + [f"  - {x[:400]}" for x in res["unmeasured"]]
    lines += ["", f"EXIT CODE {res['exit_code']} (0 only when nothing failed and nothing is unmeasured)"]
    return "\n".join(lines) + "\n"


# -- the command line ---------------------------------------------------------------------------------------------------------------------------

def parser():
    ap = argparse.ArgumentParser(description="87-TS --life: the treaty's doors and refusals with every act off, after the end, and after the reopening")
    ap.add_argument("--a", required=True)
    ap.add_argument("--b", required=True)
    ap.add_argument("--a-public", default="https://sandbox-a.theprotocol.cloud")
    ap.add_argument("--b-public", required=True)
    ap.add_argument("--env-file", required=True)
    ap.add_argument("--overlay", default="")
    ap.add_argument("--out", required=True)
    ap.add_argument("--own-metrics", default="")
    ap.add_argument("--acts-off-cmd", required=True)
    ap.add_argument("--acts-on-cmd", default="", help="optional: the switches back to their standing words before the end, so that the refusals after the end name the treaty")
    ap.add_argument("--end-cmd", default="", help="release's command that ends the treaty; with --gate acts_off it runs only when the walk that ran during the gate did not end it")
    ap.add_argument("--reopen-cmd", required=True)
    ap.add_argument("--gate", default="", help="comma list of acts_off, ended: wait there for RUNDIR/go_acts_off (before the end: another walk ends the treaty meanwhile) and RUNDIR/go_reopen (before the reopening)")
    ap.add_argument("--gate-timeout", type=float, default=14400.0)
    ap.add_argument("--settle-seconds", type=float, default=900.0, help="how long the end, the reopening and the reservations may take to read as done")
    ap.add_argument("--console-timeout", type=float, default=3300.0)
    ap.add_argument("--reread-after", default="0", help="0 (default): as before. N: the phase after the end is read again N s after both "
                    "registries read it ended (the first reading still counts), and the phase after the reopening is read N s after both read it active. "
                    "N,M: a third reading of the end M s after it, and the reopening read at N s and again at M s. "
                    "N,M,K: one more reading of each between them, at M s, the last at K s")
    ap.add_argument("--go", action="store_true", help="really run: the treaty IS ended (the plan is printed without it)")
    return ap


def main(argv=None):
    a = parser().parse_args(argv)
    a.gate = [x for x in a.gate.split(",") if x]
    try:
        a.rereads = parse_rereads(a.reread_after)
    except ValueError as e:
        print(f"REFUSED: {e}")
        return 2
    a.reread_after = a.rereads[0] if a.rereads else 0.0
    try:
        for p in (a.a, a.b):
            run_mod.sandbox(f"{p}-registry")
        if not a.end_cmd and "acts_off" not in a.gate:
            print("REFUSED: nobody ends the treaty: give --end-cmd, or --gate acts_off for a walk that ends it meanwhile")
            return 2
        if not a.go:
            print(f"PLAN (nothing run; add --go): standing -> {a.acts_off_cmd!r} -> acts off -> {a.acts_on_cmd or 'switches stay off'} -> "
                  f"{'the gate (another walk ends the treaty), then ' if 'acts_off' in a.gate else ''}{a.end_cmd or 'no end command'!r} if it is still open -> ended"
                  f"{f' (read again ' + ' and '.join(f'{int(n)} s' for n in a.rereads) + ' after the end)' if a.rereads else ''} -> {a.reopen_cmd!r} -> reopened"
                  f"{f' (' + ' and '.join(f'{int(n)} s' for n in a.rereads) + ' after both read it active)' if a.rereads else ''}"
                  " | after the end every door is dialed twice: the caller's view (it verifies the server) and the server's view "
                  "(it presents the certificate and does not verify the server)")
            return 0
        os.makedirs(a.out, exist_ok=True)

        def stop(signum, _frame):
            raise Signalled(f"signal {signum}")
        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        res = run_life(a, Io(a, a.out))
        print(render(res))
        return res["exit_code"]
    except Refused as e:
        print("REFUSED:", e)
        return 2


if __name__ == "__main__":
    sys.exit(main())
