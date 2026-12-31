"""87-TS: the full-run sequencer (treaty_run.py) with fake docker, fake databases and fake steps: no network, no container."""
import json
import os
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import treaty_arrivals as arr  # noqa: E402
import treaty_run as tr  # noqa: E402
import treaty_stays as ts  # noqa: E402
from test_treaty_stays_87ts import FakeDb, VALUES, _control_world, world  # noqa: E402
from treaty_walk import Refused  # noqa: E402


def args(tmp_path, **kw):
    argv = ["--a", "sbx-alpha", "--b", "nt261219x91a", "--b-public", "https://b.example", "--env-file", "/nonexistent/env", "--out", str(tmp_path / "run"),
            "--a-needle", "alpha.example", "--b-needle", "partner.example"]
    for k, v in kw.items():
        argv += [f"--{k.replace('_', '-')}", v]
    return tr.parser().parse_args(argv)


class P:
    def __init__(self, rc=0, out="", err=""):
        self.returncode, self.stdout, self.stderr = rc, out, err


def test_a_container_that_is_not_a_sandbox_is_refused():
    with pytest.raises(Refused):
        tr.sandbox("eu-registry")
    with pytest.raises(Refused):
        tr.sandbox("amsterdam-registry")
    tr.sandbox("sbx-alpha-registry")
    assert tr.main(["--a", "eu", "--b", "nt261219x91a", "--b-public", "x", "--env-file", "e", "--out", "/nonexistent/run"]) == 2


def test_the_console_step_runs_the_flow_inside_the_registry_with_the_env_file_and_copies_the_result_out(tmp_path):
    a = args(tmp_path, overlay=str(tmp_path / "av"))
    folder = tr.need_folder(a)
    calls = []

    def runner(cmd, input=None, capture_output=None, text=None, timeout=None):
        calls.append((cmd, input))
        if cmd[1] == "cp" and cmd[2].endswith("ts_console_result.json"):
            json.dump({"results": [], "flow_values": {}}, open(cmd[3], "w"))
        if cmd[:2] == ["docker", "exec"] and "python" in cmd:
            return P(0, '{"works": 3}\n')
        return P(0)
    out = tr.step_console(a, folder, runner=runner)
    assert out == '{"works": 3}' and os.path.exists(os.path.join(folder, "console.json"))
    run = [c for c, _ in calls if c[:2] == ["docker", "exec"] and "python" in c][0]
    assert "--env-file" in run and run[run.index("--env-file") + 1] == "/nonexistent/env" and "sbx-alpha-registry" in run and run[-2:] == ["python", "-"]
    code = [i for c, i in calls if i][0]
    assert "run_treaty_suite" in code and "/tmp/ov" in code and "__OVERLAY__" not in code
    assert any(c[1] == "cp" and c[2].endswith("/treaty") for c, _ in calls) and any(c[1] == "cp" and c[2].endswith("own_developer.py") for c, _ in calls)


def test_a_flow_that_exits_non_zero_is_an_error_not_a_result(tmp_path):
    a = args(tmp_path)
    folder = tr.need_folder(a)
    with pytest.raises(RuntimeError, match="exited 1"):
        tr.step_console(a, folder, runner=lambda *c, **k: P(1, "", "Traceback ..."))
    assert not os.path.exists(os.path.join(folder, "console.json"))


def test_the_fixtures_come_from_the_uncounted_data_row_and_from_nowhere_else():
    rec = {"results": [{"responseData": {"kind": "row", "id": "x", "outcome": "passed"}},
                       {"responseData": {"kind": "data", "id": "fixtures/values", "outcome": "passed", "extra": {"fixtures": {"A": {"values": {"k": "v"}}}}}}]}
    assert tr.fixtures_of(rec) == {"A": {"values": {"k": "v"}}}
    assert tr.fixtures_of({"results": []}) is None and tr.fixtures_of(None) is None


def test_the_after_step_judges_each_direction_against_the_list(tmp_path):
    a = args(tmp_path, allowed=ts.DEFAULT_ALLOWED)
    folder = tr.need_folder(a)
    snaps = iter([{"registry": {"security_audit_logs": 5, "conversations": 13}, "ledger": {}, "store": {}}] * 2 +
                 [{"registry": {"security_audit_logs": 9, "conversations": 13}, "ledger": {}, "store": {}},
                  {"registry": {"security_audit_logs": 5, "conversations": 14}, "ledger": {}, "store": {}}])
    tr.step_snapshots(a, folder, "before", snap=lambda p, n, **_: next(snaps))
    tr.step_after(a, folder, snap=lambda p, n, **_: next(snaps))
    ab = json.load(open(os.path.join(folder, "tables_ab.json")))      # B's databases: the audit table grew, and it is on the list
    ba = json.load(open(os.path.join(folder, "tables_ba.json")))      # A's databases: the chat table grew, and it is NOT on the list
    assert [(r["table"], r["verdict"]) for r in ab] == [("security_audit_logs", "ok")]
    assert [(r["table"], r["verdict"]) for r in ba] == [("conversations", "failed")]
    needles = json.load(open(os.path.join(folder, "snap_before.json")))
    # each network's databases are asked for the OTHER side's marker and trust domain, never for the plain prefix (a network's own throwaways carry it)
    assert needles["nt261219x91a"]["needles"] == ["treatysuite-a-", "alpha.example"] and needles["sbx-alpha"]["needles"] == ["treatysuite-b-", "partner.example"]
    assert "treatysuite-" not in needles["nt261219x91a"]["needles"] + needles["sbx-alpha"]["needles"]


def test_a_networks_own_throwaways_are_not_arrivals_and_the_projection_of_a_payment_is_on_the_list():
    allowed = {(r["db"], r["table"]) for r in json.load(open(ts.DEFAULT_ALLOWED))}
    assert ("registry", "swarm_flows") in allowed and ("registry", "agent_cards") not in allowed and ("registry", "developers") not in allowed
    assert tr.SIDE_MARKS == {"A": "treatysuite-a-", "B": "treatysuite-b-"}


def test_the_values_step_searches_each_sides_values_in_the_other_networks_databases(tmp_path):
    a = args(tmp_path)
    folder = tr.need_folder(a)
    fx = {"A": {"values": {"agent_name": VALUES["agent_name"]}, "not_made": {}}, "B": {"values": {"org_text": VALUES["org_text"]}, "not_made": {"org_id": "no org"}}}
    json.dump({"results": [{"responseData": {"kind": "data", "id": "fixtures/values", "outcome": "passed", "extra": {"fixtures": fx}}}]},
              open(os.path.join(folder, "console.json"), "w"))
    w = _control_world()
    w["agent_cards"].append({"id": 2, "agent_did": "did:theprotocol:x2", "name": VALUES["agent_name"], "card_data": "{}"})      # A's value stands in the databases
    tr.step_values(a, folder, run=FakeDb(w))
    ab = json.load(open(os.path.join(folder, "values_ab.json")))
    ba = json.load(open(os.path.join(folder, "values_ba.json")))
    assert any(r["verdict"] == "failed" and r["table"] == "agent_cards" for r in ab["rows"]) and ab["control"][0]
    assert any(r["verdict"] == "not_measured" and "no org" in r["why"] for r in ba["rows"]), "a value that was never made is named"
    with pytest.raises(RuntimeError, match="no fixtures row"):
        os.remove(os.path.join(folder, "console.json"))
        json.dump({"results": []}, open(os.path.join(folder, "console.json"), "w"))
        tr.step_values(a, folder, run=FakeDb(w))


def test_the_arrivals_window_ends_before_the_control_and_a_repeat_keeps_that_end(tmp_path):
    a = args(tmp_path)
    folder = tr.need_folder(a)
    json.dump({"started": "2026-12-20T12:40:00Z"}, open(os.path.join(folder, "meta.json"), "w"))
    seen = []
    order = []

    def lines(prefix, since, until=None):
        order.append("lines"); seen.append((prefix, since, until))
        return {"federation": [], "teg": [], "event-store": [], "edge": []}

    def control(pa, pb, pub):
        order.append("control")
        return True, "all 5 shown", "2026-12-20T13:00:00Z"
    tr.step_arrivals(a, folder, control=control, lines=lines, serials=lambda p: ["205905682691989679515149081853850025877"])
    first = json.load(open(os.path.join(folder, "arrivals_ab.json")))
    assert order == ["lines", "control"] and seen[0][1] == "2026-12-20T12:40:00Z" and seen[0][2] == first["window_end"]
    tr.step_arrivals(a, folder, control=control, lines=lines, serials=lambda p: ["1"])
    assert seen[1][2] == first["window_end"], "a repeated step keeps the first window's end: the control of the first pass is never in the window"
    assert json.load(open(os.path.join(folder, "arrivals_ba.json")))["not_measured"] == tr.ARRIVALS_BA


def test_a_step_that_raises_does_not_end_the_run_and_reaches_the_page_as_not_measured(tmp_path):
    a = args(tmp_path, steps="meta,console,report")
    seen = []

    def boom(a_, f, **k):
        raise RuntimeError("the container did not answer")
    runners = dict(tr.RUNNERS, console=boom, report=lambda a_, f, **k: seen.append("report") or tr.step_report(a_, f))
    rc = tr.run(a, runners)
    log = json.load(open(os.path.join(a.out, "steps.json")))
    assert rc == 1 and seen == ["report"] and log["console"]["ok"] is False and "did not answer" in log["console"]["result"] and log["meta"]["ok"]
    page = open(os.path.join(a.out, "report.txt")).read()
    assert "console.json is not in the run folder" in page and "NOT MEASURED" in page and any(t.startswith("counts of every line on this page: works 0") for t in page.splitlines())


def test_steps_run_in_the_documented_order_whatever_order_they_were_named(tmp_path):
    a = args(tmp_path, steps="report,meta,before")
    ran = []
    runners = {s: (lambda s: lambda a_, f, **k: ran.append(s))(s) for s in tr.STEPS}
    tr.run(a, runners)
    assert ran == ["meta", "before", "report"]


def test_the_public_step_writes_what_anyone_reads_and_is_one_of_the_steps(tmp_path):
    assert "public" in tr.STEPS and tr.STEPS.index("public") < tr.STEPS.index("report")
    a = args(tmp_path, steps="public")
    folder = str(tmp_path / "run")
    os.makedirs(folder, exist_ok=True)
    json.dump({"results": [{"responseData": {"kind": "row", "id": "payment/a_to_b", "got": 'HTTP 200: {"transfer_id": "4100698d-a770-4276-80e0-15de0ac8305a"}'}}]},
              open(os.path.join(folder, "console.json"), "w"))
    seen = {}

    def collect(*args_, **kw):
        seen["args"] = args_
        return {"events": [{"network": "x", "status": 200, "count": 3}], "swarm_rows": [{"container": "x-registry", "files": [], "measured": True, "why": ""}], "swarm_flows": {}}
    out = tr.step_public(a, folder, collect=collect)
    doc = json.load(open(os.path.join(folder, "public.json")))
    assert doc["swarm_flows"]["readable"] is False and "x: 200, 3 events" in out and seen["args"][0] == a.a and seen["args"][1] == a.b


def test_run_doors_asks_the_door_run_for_the_servers_view_only_when_told(tmp_path):
    cmds = []

    class R:
        returncode, stdout, stderr = 0, "", ""

    def runner(cmd, **kw):
        cmds.append(cmd)
        open(cmd[cmd.index("--json") + 1], "w").write("{}")
        return R()

    out = str(tmp_path / "doors.json")
    tr.run_doors("a", "b", "https://a", "https://b", out, runner=runner)
    tr.run_doors("a", "b", "https://a", "https://b", out, runner=runner, server_view=True)
    tr.run_doors("a", "b", "https://a", "https://b", out, runner=runner, server_view=True, after_end=True)
    assert "--server-view" not in cmds[0] and cmds[1][-1] == "--server-view" and cmds[1][:-1] == cmds[0]
    assert cmds[2][-2:] == ["--server-view", "--after-end"] and "--after-end" not in cmds[0] + cmds[1]


# -- 90-MV: the overlay stands in front of the image's code, and the run names what it loaded from it ------------------------
PKG = ("agentvault_registry", "api_tests", "federation_suite")


def _package(root, who, *, with_init=True):
    """A treaty package whose runner says `who` it is (the image's or the overlay's)."""
    t = root / "treaty"
    t.mkdir(parents=True)
    (t / "__init__.py").write_text("")
    (t / "fixtures.py").write_text("own_developer = None\n")
    (t / "runner.py").write_text(f"WHO = {who!r}\nasync def run_treaty_suite(**kw):\n"
                                 "    return {'flow_values': {'summary': {'counts': {'who': WHO}}}}\n")


def _image(tmp_path):
    """A stand-in of the image's code: the three packages above the treaty package, and the image's own treaty package."""
    root = tmp_path / "image"
    d = root
    for part in PKG:
        d = d / part
        d.mkdir(parents=True)
        (d / "__init__.py").write_text("")
    _package(d, "image")
    return root


def _flow(tmp_path, overlay):
    """The runner's flow code as run_console sends it, run in a child python on the stand-in image; (exit code, stdout, stderr)."""
    image = _image(tmp_path)
    code = tr.FLOW_CODE.replace("__OVERLAY__", str(overlay)).replace("__CHECKS__", "True").replace("__ROWS__", "True") \
        .replace("__PHASE__", "'standing'").replace("__FIXTURES__", "True") \
        .replace("/tmp/ts_console_result.json", str(tmp_path / "result.json"))
    env = {"PYTHONPATH": str(image), "PATH": os.environ.get("PATH", ""), "PYTHONDONTWRITEBYTECODE": "1"}
    r = subprocess.run([sys.executable, "-"], input=code, capture_output=True, text=True, timeout=60, env=env, cwd=str(tmp_path))
    return r.returncode, r.stdout, r.stderr


def test_an_overlaid_treaty_package_wins_over_the_images_own_and_each_module_is_named(tmp_path):
    ov = tmp_path / "ov"
    _package(ov, "overlay")
    (ov / "own_developer.py").write_text("")
    rc, out, err = _flow(tmp_path, ov)
    assert rc == 0, err
    lines = out.strip().splitlines()
    assert json.loads(lines[-1]) == {"who": "overlay"}, out
    assert f"{tr.OVERLAID}agentvault_registry.api_tests.federation_suite.treaty.runner {ov}/treaty/runner.py" in lines
    assert f"{tr.OVERLAID}agentvault_registry.api_tests.federation_suite.treaty.fixtures {ov}/treaty/fixtures.py" in lines


def test_an_overlay_whose_treaty_package_is_not_loaded_is_refused_not_measured_as_the_image(tmp_path):
    ov = tmp_path / "ov"
    ov.mkdir()
    (ov / "own_developer.py").write_text("")        # an overlay without a treaty package: the image's runner would run
    rc, out, err = _flow(tmp_path, ov)
    assert rc != 0 and "the overlay's treaty package was not loaded" in err, (rc, out, err)
    assert not (tmp_path / "result.json").exists()


def test_without_an_overlay_the_images_code_runs_and_nothing_is_named(tmp_path):
    rc, out, err = _flow(tmp_path, tmp_path / "nonexistent")
    assert rc == 0, err
    assert json.loads(out.strip().splitlines()[-1]) == {"who": "image"}
    assert tr.OVERLAID not in out


def test_the_console_step_prints_which_file_each_overlaid_module_came_from(tmp_path, capsys):
    a = args(tmp_path, overlay=str(tmp_path / "av"))
    folder = tr.need_folder(a)

    def runner(cmd, input=None, capture_output=None, text=None, timeout=None):
        if cmd[1] == "cp" and cmd[2].endswith("ts_console_result.json"):
            json.dump({"results": [], "flow_values": {}}, open(cmd[3], "w"))
        if cmd[:2] == ["docker", "exec"] and "python" in cmd:
            return P(0, f"{tr.OVERLAID}x.treaty.runner /tmp/ov/treaty/runner.py\n" + '{"works": 3}\n')
        return P(0)
    assert tr.step_console(a, folder, runner=runner) == '{"works": 3}'
    assert "[console] overlaid: x.treaty.runner /tmp/ov/treaty/runner.py" in capsys.readouterr().out
