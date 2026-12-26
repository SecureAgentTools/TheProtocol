#!/usr/bin/env python3
"""87-TS (V0687), the host side: ONE FULL RUN of the treaty suite between two sandbox networks, every part into one run folder, then the one page.

    treaty_run.py --a sbx-alpha --b nt261219x91a --a-public https://sandbox-a.theprotocol.cloud --b-public https://nt261219x91a.theprotocol.cloud \\
                  --a-needle <A's trust domain> --b-needle <B's trust domain> --env-file <the partner side's env file> --out RUNDIR [--overlay AV_TREE] [--steps ...]

Steps, in this order (a run without --steps does all of them; each is repeatable on its own and writes its own file):
    meta       the run's names
    before     the row counts of the three databases of each network (the other network's needles in every row)
    console    the console's flow (checks, refused rows, payments) inside A's registry, which holds both sides' logins in --env-file; console.json
    after      the counts again; the tables that gained rows are judged against the list: tables_ab.json (B's databases) and tables_ba.json (A's)
    values     the run's own values of each side searched whole in the other network's databases, with the control over the same network: values_ab/ba.json
    doors      treaty_doors.py, both directions, each network's own certificate on its own ledger gateway: doors.json
    reach      treaty_reach.py: reach.json
    arrivals   the partner's gateway logs for the run's window (the control first): arrivals_ab.json; A's gateways carry no names log: arrivals_ba.json says so
    public     what anyone reads on the public side: each network's public event ring (no login) and whether any route of the running registry reads
               the swarm_flows table (treaty_public.py): public.json
    report     treaty_report.py over the folder: report.txt

Sandbox containers only. The env file is read by docker (`--env-file`), never by this script and never printed.
"""
import argparse
import json
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))     # `python3 -I` leaves the script's folder off the path
import treaty_arrivals as arr  # noqa: E402
import treaty_public as pub  # noqa: E402
import treaty_report as rep  # noqa: E402
import treaty_stays as stays  # noqa: E402
from treaty_walk import Refused, SANDBOX_NAME_RE  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
STEPS = ("meta", "before", "console", "after", "values", "doors", "reach", "arrivals", "public", "report")
ARRIVALS_BA = "A's gateways carry no names log (their roll adds none), so what arrives at A from B is not measured; the same code sends in both directions."
OVERLAY_DIR = "/tmp/ov"
SIDE_MARKS = {"A": "treatysuite-a-", "B": "treatysuite-b-"}      # how the suite names what it makes on side A and on side B (treaty/sides.py, fixtures.py)
FLOW_CODE = r'''
import asyncio, importlib.util, json, os, sys
import agentvault_registry.api_tests.federation_suite as fs
if os.path.isdir("__OVERLAY__"):
    fs.__path__.append("__OVERLAY__")
from agentvault_registry.api_tests.federation_suite.treaty import fixtures, runner
if os.path.exists("__OVERLAY__/own_developer.py"):
    spec = importlib.util.spec_from_file_location("own_developer_new", "__OVERLAY__/own_developer.py")
    od = importlib.util.module_from_spec(spec); spec.loader.exec_module(od); fixtures.own_developer = od
res = asyncio.run(runner.run_treaty_suite(checks=__CHECKS__, run_rows=__ROWS__, phase=__PHASE__, fixtures_on=__FIXTURES__))
json.dump(res, open("/tmp/ts_console_result.json", "w"), default=str)
print(json.dumps((res.get("flow_values") or {}).get("summary", {}).get("counts") or {"error": res.get("error")}))
'''


def sandbox(name):
    if not SANDBOX_NAME_RE.match(name or ""):
        raise Refused(f"{name!r} is not a sandbox container: the full run is sandbox only")


def sh(cmd, input=None, timeout=600, runner=subprocess.run):
    return runner(cmd, input=input, capture_output=True, text=True, timeout=timeout)


def need_folder(a):
    os.makedirs(a.out, exist_ok=True)
    return a.out


def jdump(folder, name, data):
    json.dump(data, open(os.path.join(folder, name), "w"), default=str)


def jload(folder, name):
    return json.load(open(os.path.join(folder, name)))


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# -- the steps ------------------------------------------------------------------------------------------------------------------------------
def step_meta(a, folder, **kw):
    meta = {"a": a.a, "b": a.b, "release": a.release, "started": now_iso(), "guild": a.guild}
    if os.path.exists(os.path.join(folder, "meta.json")):
        meta["started"] = jload(folder, "meta.json").get("started", meta["started"])      # a repeated step keeps the run's start
    jdump(folder, "meta.json", meta)
    return meta


def step_snapshots(a, folder, which, snap=stays.snapshot, **kw):
    """The row counts of both networks' databases. Needles: every row mentioning the OTHER network: its trust domain and the name prefix of ITS
    throwaway objects (side A's agents and accounts are named treatysuite-a-..., side B's treatysuite-b-...). The plain prefix treatysuite- would
    count each network's OWN throwaways as arrivals (the first full run, 2026-12-20: agent_cards and developers on both sides)."""
    out = {}
    for prefix, mark, other in ((a.b, SIDE_MARKS["A"], a.a_needle), (a.a, SIDE_MARKS["B"], a.b_needle)):
        needles = [mark] + [n for n in (other,) if n]
        out[prefix] = {"needles": needles, "tables": snap(prefix, needles)}
    jdump(folder, f"snap_{which}.json", out)
    return out


def run_console(prefix, env_file, overlay, out_path, checks=True, rows=True, timeout=3300, runner=subprocess.run, phase="standing", fixtures_on=True):
    """The console's flow inside `prefix`'s registry (it holds the image's code; `overlay` puts an AgentVault tree's treaty package beside it) with the
    partner side's logins from `env_file` (docker reads it, this code never does). The result file is copied to `out_path`; returns the counts line."""
    sandbox(f"{prefix}-registry")
    if overlay:
        src = os.path.join(overlay, "agentvault_registry/src/agentvault_registry/api_tests/federation_suite")
        sh(["docker", "exec", "-u", "0", f"{prefix}-registry", "sh", "-c", f"rm -rf {OVERLAY_DIR} && mkdir -p {OVERLAY_DIR}"], runner=runner)
        for part in ("treaty", "own_developer.py"):
            r = sh(["docker", "cp", os.path.join(src, part), f"{prefix}-registry:{OVERLAY_DIR}/{part}"], runner=runner)
            if r.returncode:
                raise RuntimeError(f"overlay copy of {part} failed")
        sh(["docker", "exec", "-u", "0", f"{prefix}-registry", "sh", "-c", f"chmod -R a+rX {OVERLAY_DIR}; find {OVERLAY_DIR} -name __pycache__ -prune -exec rm -rf {{}} +"],
           runner=runner)
    cmd = ["docker", "exec", "-i", "--env-file", env_file, "-w", "/app", "-e", "PYTHONPATH=/app/src:/app", f"{prefix}-registry", "python", "-"]
    code = FLOW_CODE.replace("__OVERLAY__", OVERLAY_DIR if overlay else "/nonexistent").replace("__CHECKS__", repr(bool(checks))).replace("__ROWS__", repr(bool(rows))) \
        .replace("__PHASE__", repr(phase)).replace("__FIXTURES__", repr(bool(fixtures_on)))
    r = sh(cmd, input=code, timeout=timeout, runner=runner)
    tail = (r.stdout or "").strip().splitlines()[-1:] or [""]
    if r.returncode:
        raise RuntimeError(f"the console flow exited {r.returncode}: {(r.stderr or '')[-300:]}")
    c = sh(["docker", "cp", f"{prefix}-registry:/tmp/ts_console_result.json", out_path], runner=runner)
    if c.returncode:
        raise RuntimeError("the console flow's result could not be copied out")
    return tail[0]


def step_console(a, folder, runner=subprocess.run, **kw):
    return run_console(a.a, a.env_file, a.overlay, os.path.join(folder, "console.json"), True, True, a.console_timeout, runner)


def fixtures_of(console):
    """{"A": {"values": {...}, "not_made": {...}}, "B": ...} from the run record's one uncounted data row, or None."""
    for r in (console or {}).get("results") or []:
        d = r.get("responseData") or {}
        if d.get("kind") == "data" and (d.get("extra") or {}).get("fixtures"):
            return d["extra"]["fixtures"]
    return (((console or {}).get("flow_values") or {}).get("fixtures")) or None


def step_after(a, folder, snap=stays.snapshot, **kw):
    before = jload(folder, "snap_before.json")
    after = step_snapshots(a, folder, "after", snap=snap)
    allowed = stays.load_allowed(a.allowed)
    for d, prefix in (("ab", a.b), ("ba", a.a)):                # ab: what A's calls left in B's databases
        rows = stays.judge(before[prefix]["tables"], after[prefix]["tables"], allowed)
        jdump(folder, f"tables_{d}.json", rows)
    return {d: len(jload(folder, f"tables_{d}.json")) for d in ("ab", "ba")}


def step_values(a, folder, run=stays.psql, **kw):
    fx = fixtures_of(jload(folder, "console.json"))
    if not fx:
        raise RuntimeError("console.json carries no fixtures row: the values of this run are unknown")
    hits_allowed = stays.load_hits_allowed(a.hits_allowed)
    done = {}
    for d, prefix, key in (("ab", a.b, "A"), ("ba", a.a, "B")):          # A's values are searched in B's databases, B's in A's
        side = fx.get(key) or {}
        art = stays.values_artifact(prefix, side.get("values") or {}, side.get("not_made") or {}, hits_allowed, run)
        jdump(folder, f"values_{d}.json", art)
        done[d] = f"{art['searched']} searched, control {'ok' if art['control'][0] else 'FAILED'}"
    return done


def run_doors(a_prefix, b_prefix, a_public, b_public, out, own_metrics="", runner=subprocess.run, timeout=3000, server_view=False, after_end=False):
    """treaty_doors.py in both directions with each network's own certificate on its own ledger gateway; the result is written to `out`.
    `server_view`: each call presents the certificate and does not verify the server (does the server still take the partner's certificate?)."""
    cmd = [sys.executable, "-I", os.path.join(HERE, "treaty_doors.py"), "--a", a_prefix, "--b", b_prefix, "--a-public", a_public, "--b-public", b_public,
           "--direction", "both", "--own-ledger", "--own-metrics", own_metrics, "--json", out] + (["--server-view"] if server_view else []) + (
           ["--after-end"] if after_end else [])
    r = sh(cmd, timeout=timeout, runner=runner)
    open(out.replace(".json", ".txt"), "w").write((r.stdout or "") + (r.stderr or ""))
    if not os.path.exists(out):
        raise RuntimeError(f"the doors run wrote no result (exit {r.returncode})")
    return f"exit {r.returncode}"


def step_doors(a, folder, runner=subprocess.run, **kw):
    return run_doors(a.a, a.b, a.a_public, a.b_public, os.path.join(folder, "doors.json"), a.own_metrics, runner)


def step_reach(a, folder, runner=subprocess.run, **kw):
    out = os.path.join(folder, "reach.json")
    cmd = [sys.executable, "-I", os.path.join(HERE, "treaty_reach.py"), "--network", a.network, "--from", f"{a.b}-registry", "--mine", f"{a.a}-", "--json", out]
    r = sh(cmd, timeout=900, runner=runner)
    if not os.path.exists(out):
        raise RuntimeError(f"the reach run wrote no result (exit {r.returncode}): {(r.stdout or '')[-200:]}")
    return f"exit {r.returncode}"


def step_arrivals(a, folder, control=arr.control, lines=arr.gateway_lines, serials=arr.issuer_serials, **kw):
    """The run's window is read FIRST, from its start to a moment before the control; the control (a call of our own with a made-up value under each of
    the five credential names, which must show in the log) comes after, so its lines are never mistaken for the run's. A repeated step keeps the first
    window's end, for the same reason."""
    started = jload(folder, "meta.json")["started"]
    path = os.path.join(folder, "arrivals_ab.json")
    until = (jload(folder, "arrivals_ab.json").get("window_end") if os.path.exists(path) else None) or now_iso()
    rows = arr.judge(lines(a.b, started, until), serials(a.a))
    ok, why, _ = control(a.a, a.b, a.b_public)
    jdump(folder, "arrivals_ab.json", {"control": [ok, why], "rows": rows, "window_end": until})
    jdump(folder, "arrivals_ba.json", {"not_measured": ARRIVALS_BA})
    return why


def step_public(a, folder, collect=pub.collect, **kw):
    """What anyone reads on the public side: the events of each network's public ring and whether any route reads the swarm_flows table (treaty_public.py)."""
    doc = pub.finish(collect(a.a, a.b, a.a_public, a.b_public, a.a_needle, a.b_needle, jload(folder, "console.json")))
    jdump(folder, "public.json", doc)
    return "; ".join(f"{e['network']}: {e['status']}, {e['count']} events" for e in doc["events"]) + f"; swarm_flows readable: {doc['swarm_flows'].get('readable')}"


def step_report(a, folder, **kw):
    meta, verdicts, notes = rep.collect(folder)
    text = rep.render(meta, verdicts, notes)
    open(os.path.join(folder, "report.txt"), "w").write(text)
    print(text, end="")
    return f"exit code {rep.exit_code(verdicts)}"


RUNNERS = {"meta": step_meta, "before": lambda a, f, **k: step_snapshots(a, f, "before", **k), "console": step_console, "after": step_after,
           "values": step_values, "doors": step_doors, "reach": step_reach, "arrivals": step_arrivals, "public": step_public, "report": step_report}


def run(a, runners=None):
    """Runs the chosen steps in order; a step that raises is written to steps.json as failed and the run goes on to the steps that do not need it, so a
    broken part reaches the page as NOT MEASURED instead of ending the run. Returns the report step's exit code."""
    runners = runners or RUNNERS
    folder = need_folder(a)
    chosen = [s for s in STEPS if s in (a.steps.split(",") if a.steps else STEPS)]
    log = {}
    if os.path.exists(os.path.join(folder, "steps.json")):
        log = jload(folder, "steps.json")
    for s in chosen:
        t = time.time()
        try:
            log[s] = {"ok": True, "result": str(runners[s](a, folder))[:300], "seconds": round(time.time() - t)}
        except Exception as e:  # noqa: BLE001
            log[s] = {"ok": False, "result": f"{type(e).__name__}: {str(e)[:300]}", "seconds": round(time.time() - t)}
        jdump(folder, "steps.json", log)
        print(f"[{s}] {'ok' if log[s]['ok'] else 'FAILED'} {log[s]['result'][:160]}", flush=True)
    if "report" not in chosen:
        return 0 if all(v["ok"] for v in log.values()) else 1
    _, verdicts, _ = rep.collect(folder)
    return rep.exit_code(verdicts)


def parser():
    ap = argparse.ArgumentParser(description="87-TS: one full run of the treaty suite between two sandbox networks")
    ap.add_argument("--a", required=True, help="container prefix of network A (the console's own network), e.g. sbx-alpha")
    ap.add_argument("--b", required=True, help="container prefix of network B, e.g. nt261219x91a")
    ap.add_argument("--a-public", default="https://sandbox-a.theprotocol.cloud")
    ap.add_argument("--b-public", required=True)
    ap.add_argument("--a-needle", default="", help="what identifies A in B's databases: A's trust domain")
    ap.add_argument("--b-needle", default="", help="what identifies B in A's databases: B's trust domain")
    ap.add_argument("--env-file", required=True, help="the partner side's logins, read by docker only")
    ap.add_argument("--out", required=True)
    ap.add_argument("--overlay", default="", help="an AgentVault tree whose federation_suite treaty package runs beside the image's code")
    ap.add_argument("--steps", default="", help="comma list of " + ",".join(STEPS))
    ap.add_argument("--release", default="V0687")
    ap.add_argument("--guild", default="off")
    ap.add_argument("--network", default="sandbox-federation-identity")
    ap.add_argument("--own-metrics", default="", help="prefixes whose ledger gateway serves /metrics")
    ap.add_argument("--allowed", default=stays.DEFAULT_ALLOWED)
    ap.add_argument("--hits-allowed", default=stays.DEFAULT_HITS_ALLOWED)
    ap.add_argument("--console-timeout", type=int, default=3300)
    return ap


def main(argv=None):
    a = parser().parse_args(argv)
    try:
        for p in (a.a, a.b):
            sandbox(f"{p}-registry")
        return run(a)
    except Refused as e:
        print("REFUSED:", e)
        return 2


if __name__ == "__main__":
    sys.exit(main())
