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

90-SL, only when named in --steps (treaty_sleep_steps.py says what each does): look runs FIRST (after the partner's waking), leave LAST (before
its sleep), and meanwhile ALONE, outside any hold, while the partner sleeps (the switch starts it: partner_switch.py run --when-asleep).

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
import treaty_sleep as sleep_rows  # noqa: E402
import treaty_sleep_signin as signin  # noqa: E402
import treaty_sleep_steps as sleeps  # noqa: E402
import treaty_stays as stays  # noqa: E402
from treaty_walk import Refused, SANDBOX_NAME_RE  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_STEPS = ("meta", "before", "console", "after", "values", "doors", "reach", "arrivals", "public", "report")
STEPS = ("look",) + DEFAULT_STEPS + ("leave", "meanwhile")      # 90-SL: look first, leave last, meanwhile alone; none of them by default
ARRIVALS_BA = "A's gateways carry no names log (their roll adds none), so what arrives at A from B is not measured; the same code sends in both directions."
OVERLAY_DIR = "/tmp/ov"
SIDE_MARKS = {"A": "treatysuite-a-", "B": "treatysuite-b-"}      # how the suite names what it makes on side A and on side B (treaty/sides.py, fixtures.py)
OVERLAID = "overlaid: "      # the flow's line for each module it loaded from the overlay ("overlaid: <module> <file>")
FLOW_CODE = r'''
import asyncio, importlib.util, json, os, sys
import agentvault_registry.api_tests.federation_suite as fs
if os.path.isdir("__OVERLAY__"):
    fs.__path__.insert(0, "__OVERLAY__")     # in front: an overlaid file wins over the image's own (appended, the image's won, 90-MV)
from agentvault_registry.api_tests.federation_suite.treaty import fixtures, runner
if os.path.exists("__OVERLAY__/own_developer.py"):
    spec = importlib.util.spec_from_file_location("own_developer_new", "__OVERLAY__/own_developer.py")
    od = importlib.util.module_from_spec(spec); spec.loader.exec_module(od); fixtures.own_developer = od
if os.path.isdir("__OVERLAY__"):
    for name, mod in sorted(sys.modules.items()):
        where = getattr(mod, "__file__", None) or ""
        if where.startswith("__OVERLAY__/"):
            print("overlaid:", name, where)
    if not str(getattr(runner, "__file__", "")).startswith("__OVERLAY__/"):
        sys.exit("the overlay's treaty package was not loaded: its runner came from " + str(getattr(runner, "__file__", None)))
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
    only = stays.load_only(a.allowed)
    for prefix, mark, other in ((a.b, SIDE_MARKS["A"], a.a_needle), (a.a, SIDE_MARKS["B"], a.b_needle)):
        needles = [mark] + [n for n in (other,) if n]
        out[prefix] = {"needles": needles, "tables": snap(prefix, needles, **({"only": only} if only else {}))}
    jdump(folder, f"snap_{which}.json", out)
    return out


def put_overlay(prefix, overlay, runner=subprocess.run):
    """An AgentVault tree's treaty package into `prefix`'s registry, beside the image's code (nothing without `overlay`)."""
    if not overlay:
        return
    src = os.path.join(overlay, "agentvault_registry/src/agentvault_registry/api_tests/federation_suite")
    sh(["docker", "exec", "-u", "0", f"{prefix}-registry", "sh", "-c", f"rm -rf {OVERLAY_DIR} && mkdir -p {OVERLAY_DIR}"], runner=runner)
    for part in ("treaty", "own_developer.py"):
        r = sh(["docker", "cp", os.path.join(src, part), f"{prefix}-registry:{OVERLAY_DIR}/{part}"], runner=runner)
        if r.returncode:
            raise RuntimeError(f"overlay copy of {part} failed")
    sh(["docker", "exec", "-u", "0", f"{prefix}-registry", "sh", "-c", f"chmod -R a+rX {OVERLAY_DIR}; find {OVERLAY_DIR} -name __pycache__ -prune -exec rm -rf {{}} +"],
       runner=runner)


SLEEP_FLOW = r'''
import asyncio, json, os, sys
import agentvault_registry.api_tests.federation_suite as fs
if os.path.isdir("__OVERLAY__"):
    fs.__path__.insert(0, "__OVERLAY__")
RESULT = "/tmp/ts_sleep_result.json"
try:
    os.remove(RESULT)               # never an earlier call's answer read as this one's
except FileNotFoundError:
    pass
from agentvault_registry.api_tests.federation_suite.treaty import sleep
if os.path.isdir("__OVERLAY__") and not str(getattr(sleep, "__file__", "")).startswith("__OVERLAY__/"):
    sys.exit("the overlay's treaty package was not loaded: its sleep came from " + str(getattr(sleep, "__file__", None)))


def keep(answer):
    """What the phase has so far (the references of what it made), written whole at once: a call that dies leaves it to the host."""
    with open(RESULT + ".tmp", "w") as fh:
        json.dump(answer, fh, default=str)
    os.replace(RESULT + ".tmp", RESULT)


keep(asyncio.run(sleep.run_phase(__PHASE__, json.loads(__PAYLOAD__), keep)))
'''


STORE_IN = "/tmp/treaty_sleep/parties.json"     # the acts' store inside A's registry (treaty/sleep.py STORE): the throwaways' sign-ins


def store_back(prefix, kept, runner=subprocess.run):
    """Before a phase: a registry made anew since the last phase (every roll recreates it) has no store; the host's copy goes back, written
    by the container's own user with nothing readable by anybody else. Never printed. True when it was put back."""
    if not os.path.exists(kept):
        return False
    if sh(["docker", "exec", f"{prefix}-registry", "test", "-s", STORE_IN], runner=runner).returncode == 0:
        return False
    with open(kept, encoding="utf-8") as fh:
        data = fh.read()
    where = os.path.dirname(STORE_IN)
    r = sh(["docker", "exec", "-i", f"{prefix}-registry", "sh", "-c", f"umask 077 && mkdir -p {where} && cat > {STORE_IN}.tmp && mv {STORE_IN}.tmp {STORE_IN}"],
           input=data, runner=runner)
    if r.returncode:
        raise sleeps.FlowFailed(f"the kept store could not be put back into {prefix}-registry (exit {r.returncode})", None)
    return True


def store_out(prefix, kept, runner=subprocess.run):
    """After a phase, whatever it did: the store copied out to the host (0600), or deleted there when it holds nobody any more (the leave is
    ended and its throwaways retired). A registry without one leaves the host's copy as it is."""
    c = sh(["docker", "exec", f"{prefix}-registry", "cat", STORE_IN], runner=runner)
    if c.returncode:
        return
    try:
        data = json.loads(c.stdout or "")
    except ValueError:
        return
    if not (isinstance(data, dict) and (data.get("agents") or data.get("tokens"))):
        if os.path.exists(kept):
            os.remove(kept)
        return
    fd = os.open(kept + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(c.stdout)
    os.replace(kept + ".tmp", kept)


def sign_in_watch(a, sleep, call):
    """90-SL, the operator's evening: look's call with the host's own reading of the operator's sign-in beside it (treaty_sleep_signin).
    A reading that cannot be made leaves its row unmeasured, never the look undone: it runs once and then ends the work left."""
    from urllib.parse import urlparse
    host = urlparse(a.b_public).hostname or ""
    try:
        read_cert = signin.cert_reader(a.b)
    except Exception as e:  # noqa: BLE001 - said in the sign-in's row
        def read_cert(why=e):
            raise why
    return signin.watch(sleep, sleep_rows.row_of("sign_in")["within"], call, read_cert, signin.door_reader(host))


def run_sleep_flow(a, phase, payload, runner=subprocess.run, timeout=1800, kept=None):
    """90-SL: one phase of the sleep's acts (leave, meanwhile, look, end) inside A's registry, the partner's logins from the env file docker
    reads; returns the phase's answer. A call that did not end raises FlowFailed with what the phase had kept before (its references). With
    `kept` the host keeps the acts' store in that file between phases (store_back, store_out)."""
    prefix = a.a
    sandbox(f"{prefix}-registry")
    put_overlay(prefix, a.overlay, runner)
    if kept:
        store_back(prefix, kept, runner)
    code = SLEEP_FLOW.replace("__OVERLAY__", OVERLAY_DIR if a.overlay else "/nonexistent").replace("__PHASE__", repr(phase)) \
        .replace("__PAYLOAD__", repr(json.dumps(payload)))
    try:
        r = sh(["docker", "exec", "-i", "--env-file", a.env_file, "-w", "/app", "-e", "PYTHONPATH=/app/src:/app", f"{prefix}-registry", "python", "-"],
               input=code, timeout=timeout, runner=runner)
        failed = f"the sleep's {phase} exited {r.returncode}: {(r.stderr or '')[-300:]}" if r.returncode else ""
    except subprocess.TimeoutExpired:
        failed = f"the sleep's {phase} did not end within {timeout} s"
    c = sh(["docker", "exec", f"{prefix}-registry", "cat", "/tmp/ts_sleep_result.json"], runner=runner)
    try:
        got = json.loads(c.stdout or "") if not c.returncode else None
    except ValueError:
        got = None
    if kept:
        store_out(prefix, kept, runner)
    if failed:
        raise sleeps.FlowFailed(failed, got)
    if not isinstance(got, dict):
        raise sleeps.FlowFailed(f"the sleep's {phase} left no answer", None)
    return got


def run_console(prefix, env_file, overlay, out_path, checks=True, rows=True, timeout=3300, runner=subprocess.run, phase="standing", fixtures_on=True):
    """The console's flow inside `prefix`'s registry (it holds the image's code; `overlay` puts an AgentVault tree's treaty package beside it) with the
    partner side's logins from `env_file` (docker reads it, this code never does). The result file is copied to `out_path`; returns the counts line."""
    sandbox(f"{prefix}-registry")
    put_overlay(prefix, overlay, runner)
    cmd = ["docker", "exec", "-i", "--env-file", env_file, "-w", "/app", "-e", "PYTHONPATH=/app/src:/app", f"{prefix}-registry", "python", "-"]
    code = FLOW_CODE.replace("__OVERLAY__", OVERLAY_DIR if overlay else "/nonexistent").replace("__CHECKS__", repr(bool(checks))).replace("__ROWS__", repr(bool(rows))) \
        .replace("__PHASE__", repr(phase)).replace("__FIXTURES__", repr(bool(fixtures_on)))
    r = sh(cmd, input=code, timeout=timeout, runner=runner)
    for line in (r.stdout or "").splitlines():
        if line.startswith(OVERLAID):
            print(f"[console] {line}", flush=True)       # which file each overlaid module came from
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
    return f"exit code {rep.exit_code(verdicts, notes)}"


RUNNERS = {"meta": step_meta, "before": lambda a, f, **k: step_snapshots(a, f, "before", **k), "console": step_console, "after": step_after,
           "values": step_values, "doors": step_doors, "reach": step_reach, "arrivals": step_arrivals, "public": step_public, "report": step_report,
           "look": lambda a, f, **k: sleeps.step_look(a, f, flow=lambda ph, pl: run_sleep_flow(a, ph, pl, kept=sleeps.paths(a)["store"]),
                                                      watch=lambda sleep, call: sign_in_watch(a, sleep, call)),
           "leave": lambda a, f, **k: sleeps.step_leave(a, f, flow=lambda ph, pl: run_sleep_flow(a, ph, pl, kept=sleeps.paths(a)["store"])),
           "meanwhile": lambda a, f, **k: sleeps.step_meanwhile(a, f, flow=lambda ph, pl: run_sleep_flow(a, ph, pl, kept=sleeps.paths(a)["store"]))}


def run(a, runners=None):
    """Runs the chosen steps in order; a step that raises is written to steps.json as failed and the run goes on to the steps that do not need it, so a
    broken part reaches the page as NOT MEASURED instead of ending the run. Returns the report step's exit code."""
    runners = runners or RUNNERS
    folder = need_folder(a)
    named = [s.strip() for s in a.steps.split(",") if s.strip()] if a.steps else list(DEFAULT_STEPS)
    unknown = [s for s in named if s not in STEPS]
    if unknown or not named:
        raise Refused(f"--steps names no step {', '.join(map(repr, unknown)) or '(empty)'}; the steps are {', '.join(STEPS)}")
    chosen = [s for s in STEPS if s in named]
    if "meanwhile" in chosen and len(chosen) > 1:
        raise Refused("meanwhile runs alone, outside any hold, while the partner sleeps: not with " + ",".join(s for s in chosen if s != "meanwhile"))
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
    _, verdicts, notes = rep.collect(folder)
    after = [s for s in chosen if STEPS.index(s) > STEPS.index("report") and not log[s]["ok"]]     # 90-SL: a red leave comes after the page
    return max(rep.exit_code(verdicts, notes), 1 if after else 0)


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
    ap.add_argument("--sleep-dir", default=sleep_rows.LEFT_DIR, help="90-SL: where the kept leave file and the meanwhile record of each network lie")
    ap.add_argument("--sleep-kind", default=sleep_rows.SHORT, choices=sleep_rows.KINDS,
                    help="90-SL: the kind of run leave writes (short: every run; long: the eight-day run; operator: the operator's evening)")
    ap.add_argument("--network-state", default="", help="90-SL: the switch's state file of network B (default: its own place under "
                    + sleep_rows.STATE_DIR + ")")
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
