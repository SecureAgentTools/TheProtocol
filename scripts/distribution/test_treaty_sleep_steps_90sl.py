"""90-SL: the three steps of the sleep (treaty_sleep_steps.py, and their place in treaty_run.py) against a stand-in flow and stand-in
files.

The stand-in flow keeps what is still under way: leave opens one piece per call, end closes the piece it is given, meanwhile answers per
act, look answers per row. Nothing of a leave may stay open: two leaves in a row, a look with no sleep, an end that failed once, a leave
that died halfway.
"""
import datetime
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import treaty_run as tr  # noqa: E402
import treaty_sleep as ts  # noqa: E402
import treaty_sleep_steps as st  # noqa: E402

SHORT_PIECES = [k for k in ts.ROW_KEYS if ts.part_of(k, ts.SHORT)]
NOT_PART = {k for k in ts.ROW_KEYS if not ts.part_of(k, ts.SHORT)}


class Clock:
    def __init__(self):
        self.n = 0

    def __call__(self):
        self.n += 1
        return f"2026-12-29T18:{self.n // 60:02d}:{self.n % 60:02d}Z"


def ids(x):
    """Every reference id inside a piece's references."""
    if isinstance(x, dict):
        return {i for v in x.values() for i in ids(v)} | ({x["id"]} if isinstance(x.get("id"), str) else set())
    return set()


class World:
    """The flow as the treaty package answers it, with what is still open."""

    def __init__(self, state_file, raise_end=(), raise_act=None, statuses=None, die_at=None, exit_at=None):
        self.open, self.made, self.calls = set(), 0, []
        self.state_file, self.raise_act, self.raise_end, self.statuses = state_file, raise_act, set(raise_end), statuses or {}
        self.die_at, self.exit_at = die_at, exit_at

    def new(self):
        self.made += 1
        self.open.add(f"ref{self.made}")
        return f"ref{self.made}"

    def __call__(self, phase, payload):
        self.calls.append((phase, payload.get("piece") or payload.get("act")))
        if phase == "leave":
            piece = payload["piece"]
            if piece == self.exit_at:
                raise SystemExit("the host process died")
            if piece == self.die_at:
                raise st.FlowFailed("the sleep's leave exited 1: the offer answered 502", {"refs": {"id": self.new()}})
            return {"refs": {"id": self.new()}}
        if phase == "end":
            if payload["piece"] in self.raise_end:
                self.raise_end.discard(payload["piece"])
                raise st.FlowFailed("the partner's TEG answered 502")
            self.open -= ids(payload["refs"])
            return {"ended": payload["piece"]}
        if phase == "meanwhile":
            act = payload["act"]
            if act == self.raise_act:
                raise TimeoutError("no answer in 30 s")
            return {"ref": f"{act}-1", "status": self.statuses.get(act, 200), "words": "ok"}
        if phase == "look":
            assert payload["within"] == {k: ts.row_of(k)["within"] for k in SHORT_PIECES}, payload["within"]
            return {"releases": {"A": 691, "B": 691}, "rows": {
                k: {"measured": True, "word_a": ts.row_of(k)["good"][0], "word_b": ts.row_of(k)["good"][0], "once": True,
                    "own_at": payload["sleep"]["doors_at"]} for k in payload["refs"]}}
        raise AssertionError(phase)


def write_state(path, word, last_sleep=None):
    s = {"version": 1, "network": "nt261219x91a", "state": word, "since": "2026-12-29T18:30:00Z", "by": "t", "until": None,
         "image": "i", "peer_image": "p", "trust_safe_until": None, "last_sleep": last_sleep}
    json.dump(s, open(path, "w"))


@pytest.fixture
def env(tmp_path):
    a = tr.parser().parse_args(["--a", "sbx-alpha", "--b", "nt261219x91a", "--b-public", "https://nt261219x91a.theprotocol.cloud",
                                "--env-file", "/nonexistent", "--out", str(tmp_path / "run1"), "--sleep-dir", str(tmp_path / "kept"),
                                "--network-state", str(tmp_path / "state.json")])
    os.makedirs(a.out)
    return a, tmp_path


def kept(a, which="left"):
    return json.load(open(st.paths(a)[which]))


def slept_after(a):
    stop = ts.parse_ts(kept(a)["left_at"])
    t = lambda m: ts.iso(stop + datetime.timedelta(minutes=m))      # noqa: E731
    return {"stopped_at": t(5), "start_at": t(600), "doors_at": t(603), "could_not_run": None}


def leave(a, w, clock):
    return st.step_leave(a, a.out, w, clock)


def look_file(a):
    return json.load(open(os.path.join(a.out, "look.json")))


# -- nothing of a leave stays open ------------------------------------------------------------------------------------------------------
def test_leave_leaves_one_piece_per_call_for_each_row_the_run_measures(env):
    a, tmp = env
    w = World(str(tmp / "state.json"))
    said = leave(a, w, Clock())
    assert [c[1] for c in w.calls if c[0] == "leave"] == SHORT_PIECES and "payment_lost" not in SHORT_PIECES
    assert sorted(kept(a)["refs"]) == sorted(SHORT_PIECES) and not (NOT_PART & set(kept(a)["refs"]))
    assert kept(a)["kind"] == ts.SHORT and kept(a)["completed_at"] and "6 pieces" in said


def test_two_leaves_in_a_row_leave_nothing_of_the_first_open(env):
    a, tmp = env
    w, clock = World(str(tmp / "state.json")), Clock()
    leave(a, w, clock)
    first = ids(kept(a)["refs"])
    said = leave(a, w, clock)
    assert "the earlier leave ended first" in said
    assert not (w.open & first), "a piece of the first leave is still under way"
    assert w.open == ids(kept(a)["refs"])
    assert json.load(open(os.path.join(a.out, "left.json")))["ended_before"] == {k: {"ended": k} for k in SHORT_PIECES}


def test_a_leave_that_died_halfway_leaves_what_it_made_findable_and_the_next_leave_ends_it(env):
    a, tmp = env
    w, clock = World(str(tmp / "state.json"), exit_at="guild_order"), Clock()
    with pytest.raises(SystemExit):
        leave(a, w, clock)
    before = SHORT_PIECES[:SHORT_PIECES.index("guild_order")]
    assert sorted(kept(a)["refs"]) == sorted(before) and kept(a)["completed_at"] is None
    made = set(w.open)
    w.exit_at = None
    leave(a, w, clock)
    assert made and not (w.open & made)


def test_a_piece_that_failed_halfway_keeps_what_it_made_and_leave_is_red(env):
    a, tmp = env
    w, clock = World(str(tmp / "state.json"), die_at="contract_milestone"), Clock()
    with pytest.raises(st.LeaveRed, match="not left: contract_milestone"):
        leave(a, w, clock)
    assert "502" in kept(a)["not_left"]["contract_milestone"] and sorted(kept(a)["refs"]) == sorted(SHORT_PIECES)
    write_state(str(tmp / "state.json"), "awake", None)
    st.step_look(a, a.out, w, clock)
    assert w.open == set()


def test_look_without_a_sleep_measures_nothing_and_ends_the_leave(env):
    a, tmp = env
    w, clock = World(str(tmp / "state.json")), Clock()
    leave(a, w, clock)
    write_state(str(tmp / "state.json"), "awake", {"stopped_at": "2026-12-28T18:00:00Z", "start_at": "2026-12-28T19:00:00Z",
                                                   "doors_at": "2026-12-28T19:01:00Z", "could_not_run": None})
    counts = st.step_look(a, a.out, w, clock)
    assert counts == {ts.NOT_MEASURED: 6, ts.NOT_PART: 7}
    assert all("has not slept since" in r["said"] for r in look_file(a)["rows"] if r["verdict"] == ts.NOT_MEASURED)
    assert w.open == set() and kept(a)["ended_at"] and "no sleep of this leave" in kept(a)["ended_by"]
    assert not any(c[0] == "look" for c in w.calls)


def test_look_after_a_sleep_judges_every_row_and_then_ends_the_work(env):
    a, tmp = env
    w, clock = World(str(tmp / "state.json")), Clock()
    leave(a, w, clock)
    write_state(str(tmp / "state.json"), "asleep", slept_after(a))
    st.step_meanwhile(a, a.out, w, clock)
    write_state(str(tmp / "state.json"), "awake", slept_after(a))
    n = len(w.calls)
    counts = st.step_look(a, a.out, w, clock)
    assert counts == {ts.GREEN: 6, ts.NOT_PART: 7}, look_file(a)["rows"]
    assert [c[0] for c in w.calls[n:]] == ["look"] + ["end"] * 6 and w.open == set()
    assert kept(a)["ended_by"] == "looked after the sleep" and set(kept(a)["ended_refs"]) == set(SHORT_PIECES)


def test_an_end_that_failed_keeps_that_piece_open_and_the_next_leave_ends_it(env):
    a, tmp = env
    w, clock = World(str(tmp / "state.json"), raise_end={"guild_order"}), Clock()
    leave(a, w, clock)
    order = ids(kept(a)["refs"]["guild_order"])
    write_state(str(tmp / "state.json"), "awake", None)
    st.step_look(a, a.out, w, clock)
    assert "502" in ((look_file(a).get("ended") or {}).get("failed") or {}).get("guild_order", "")
    assert "ended_at" not in kept(a) and list(kept(a)["refs"]) == ["guild_order"] and "502" in kept(a)["end_failed"]["guild_order"]
    assert w.open == order                            # every other piece was ended
    leave(a, w, clock)
    assert not (w.open & order)


def test_a_leave_that_cannot_end_the_earlier_one_leaves_nothing_new_and_keeps_the_old_file(env):
    a, tmp = env
    w, clock = World(str(tmp / "state.json")), Clock()
    leave(a, w, clock)
    old = kept(a)
    w.raise_end = {"agent_authorized"}
    n = w.made
    with pytest.raises(st.LeaveRed, match="could not be ended"):
        leave(a, w, clock)
    assert kept(a)["left_at"] == old["left_at"] and list(kept(a)["refs"]) == ["agent_authorized"]
    assert w.made == n, "a new piece was left while the old one was still open"


def test_a_look_that_failed_keeps_what_it_saw_and_still_ends_the_work(env):
    a, tmp = env

    class Broken(World):
        def __call__(self, phase, payload):
            if phase == "look":
                raise st.FlowFailed("the sleep's look exited 1", {"rows": {"notices": {"measured": True, "word_a": "no notice twice",
                                                                                     "word_b": "no notice twice", "once": True,
                                                                                     "through_at": payload["sleep"]["doors_at"]}},
                                                                 "releases": {"A": 691, "B": 691}})
            return super().__call__(phase, payload)
    w, clock = Broken(str(tmp / "state.json")), Clock()
    leave(a, w, clock)
    write_state(str(tmp / "state.json"), "asleep", slept_after(a))
    st.step_meanwhile(a, a.out, w, clock)
    write_state(str(tmp / "state.json"), "awake", slept_after(a))
    assert st.step_look(a, a.out, w, clock) == {ts.GREEN: 1, ts.NOT_MEASURED: 5, ts.NOT_PART: 7}
    assert all("look could not look: the sleep's look exited 1" in r["said"] for r in look_file(a)["rows"] if r["verdict"] == ts.NOT_MEASURED)
    assert w.open == set()


# -- meanwhile ---------------------------------------------------------------------------------------------------------------------------
def test_meanwhile_asks_the_state_before_each_act_and_ends_when_the_network_woke(env):
    a, tmp = env

    class Wakes(World):
        def __call__(self, phase, payload):
            got = super().__call__(phase, payload)
            if phase == "meanwhile":
                write_state(self.state_file, "starting")          # the switch woke it right after the first act
            return got
    w, clock = Wakes(str(tmp / "state.json")), Clock()
    leave(a, w, clock)
    write_state(str(tmp / "state.json"), "asleep", None)
    st.step_meanwhile(a, a.out, w, clock)
    rec = kept(a, "meanwhile")
    order = ts.meanwhile_order(ts.SHORT)
    assert [x["act"] for x in rec["acts"]] == list(order[:1])
    assert "'starting'" in rec["ended_because"] and f"not done: {', '.join(order[1:])}" in rec["ended_because"]
    assert all(x["state_seen"] == "asleep" for x in rec["acts"])


def test_meanwhile_does_only_the_acts_of_its_kind_of_run(env):
    a, tmp = env
    w, clock = World(str(tmp / "state.json")), Clock()
    leave(a, w, clock)
    write_state(str(tmp / "state.json"), "asleep", None)
    st.step_meanwhile(a, a.out, w, clock)
    assert [x["act"] for x in kept(a, "meanwhile")["acts"]] == ["payment_pressed", "order_accepted", "milestone_released"]
    assert not any(c[1] in ("room_line_written", "service_off", "service_off_on", "delegation_withdrawn") for c in w.calls)


def test_meanwhile_runs_once_per_leave_file(env):
    a, tmp = env
    w, clock = World(str(tmp / "state.json")), Clock()
    leave(a, w, clock)
    write_state(str(tmp / "state.json"), "asleep", None)
    st.step_meanwhile(a, a.out, w, clock)
    first = kept(a, "meanwhile")["started_at"]
    n = len(w.calls)
    said = st.step_meanwhile(a, a.out, w, clock)
    assert said.startswith("refused:") and f"already, at {first}" in said
    assert len(w.calls) == n


def test_meanwhile_keeps_any_answer_and_judges_none(env):
    a, tmp = env
    w, clock = World(str(tmp / "state.json"), statuses={"order_accepted": 503}, raise_act="milestone_released"), Clock()
    leave(a, w, clock)
    write_state(str(tmp / "state.json"), "asleep", None)
    st.step_meanwhile(a, a.out, w, clock)
    acts = {x["act"]: x for x in kept(a, "meanwhile")["acts"]}
    assert acts["order_accepted"]["status"] == 503
    assert acts["milestone_released"]["status"] is None and "raised TimeoutError" in acts["milestone_released"]["words"]
    assert kept(a, "meanwhile")["ended_because"] == "done"
    assert ts.acts_done(kept(a, "meanwhile"), kept(a)["left_at"]) == {"payment_pressed", "order_accepted"}


def test_meanwhile_refuses_without_a_leave_or_on_one_already_ended(env):
    a, tmp = env
    w, clock = World(str(tmp / "state.json")), Clock()
    write_state(str(tmp / "state.json"), "asleep", None)
    assert "no leave file" in st.step_meanwhile(a, a.out, w, clock)
    leave(a, w, clock)
    write_state(str(tmp / "state.json"), "awake", None)
    st.step_look(a, a.out, w, clock)
    write_state(str(tmp / "state.json"), "asleep", None)
    assert "holds nothing under way any more" in st.step_meanwhile(a, a.out, w, clock)


# -- their place in the run --------------------------------------------------------------------------------------------------------------
def runners_log(fail=()):
    log = []

    def runner(s):
        def go(a, f, **k):
            log.append(s)
            if s in fail:
                raise st.LeaveRed("the ledger is not proven back")
            return "ok"
        return go
    return log, {s: runner(s) for s in tr.STEPS}


def test_the_sleep_steps_run_only_when_named_look_first_and_leave_last(env):
    a, _ = env
    log, runners = runners_log()
    a.steps = ""
    try:
        tr.run(a, runners)
    except tr.Refused as e:
        log.append(f"refused: {e}")
    assert log == list(tr.DEFAULT_STEPS)
    log.clear()
    a.steps = "leave,report,console,look"
    tr.run(a, runners)
    assert log == ["look", "console", "report", "leave"]


def test_meanwhile_runs_alone(env):
    a, _ = env
    log, runners = runners_log()
    a.steps = "meanwhile,report"
    with pytest.raises(tr.Refused):
        tr.run(a, runners)
    assert log == []
    a.steps = "meanwhile"
    tr.run(a, runners)
    assert log == ["meanwhile"]


@pytest.mark.parametrize("steps", ["leave,raport", "levae", " , ", "look,meanwhile2"])
def test_a_step_name_that_is_no_step_is_refused_and_nothing_runs(env, steps):
    a, _ = env
    log, runners = runners_log()
    a.steps = steps
    with pytest.raises(tr.Refused, match="names no step"):
        tr.run(a, runners)
    assert log == []


def test_a_red_leave_after_the_page_fails_the_run(env, monkeypatch):
    a, _ = env
    monkeypatch.setattr(tr.rep, "collect", lambda folder: ({}, [], {}))
    monkeypatch.setattr(tr.rep, "exit_code", lambda verdicts, notes=None: 0)
    log, runners = runners_log()
    a.steps = "report,leave"
    assert tr.run(a, runners) == 0
    log, runners = runners_log(fail=("leave",))
    assert tr.run(a, runners) == 1


def test_the_kind_of_run_is_one_the_rows_know():
    base = ["--a", "x", "--b", "y", "--b-public", "z", "--env-file", "/nonexistent", "--out", "/nonexistent"]
    assert tr.parser().parse_args(base).sleep_kind == ts.SHORT
    assert tr.parser().parse_args(base + ["--sleep-kind", "long"]).sleep_kind == ts.LONG
    with pytest.raises(SystemExit):
        tr.parser().parse_args(base + ["--sleep-kind", "nightly"])



# -- the run's word ---------------------------------------------------------------------------------------------------------------------
class Wording(World):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.words = []

    def __call__(self, phase, payload):
        if phase in ("leave", "end"):
            self.words.append(payload.get("word"))
        return super().__call__(phase, payload)


def test_every_leave_and_end_carries_the_runs_own_word_in_letters(env):
    a, tmp = env
    w = Wording(str(tmp / "state.json"))
    leave(a, w, Clock())
    word = kept(a).get("word") or ""
    assert word.isalpha() and word.islower() and len(word) >= 6, word
    assert w.words == [word] * len(SHORT_PIECES)
    first = word
    leave(a, w, Clock())                                # the next leave ends the first with the first's word, then leaves with its own
    assert w.words[len(SHORT_PIECES):2 * len(SHORT_PIECES)] == [first] * len(SHORT_PIECES)
    assert kept(a)["word"] != first and set(w.words[2 * len(SHORT_PIECES):]) == {kept(a)["word"]}


# -- the acts' store outlives a registry made anew --------------------------------------------------------------------------------------
class Docker:
    """docker exec into A's registry, with its /tmp: the phases keep their sign-ins in the store; a recreate empties /tmp."""

    def __init__(self):
        self.fs, self.calls, self.modes = {}, [], {}

    def recreate(self):
        self.fs = {}

    def __call__(self, cmd, input=None, capture_output=True, text=True, timeout=None):
        import re
        import subprocess
        self.calls.append(cmd)
        ok = lambda out="": subprocess.CompletedProcess(cmd, 0, out, "")      # noqa: E731
        no = lambda: subprocess.CompletedProcess(cmd, 1, "", "No such file")  # noqa: E731
        if cmd[-2:] == ["python", "-"]:
            phase = re.search(r"run_phase\('([a-z]+)'", input).group(1)
            store = json.loads(self.fs.get(tr.STORE_IN) or '{"agents": {}, "tokens": {}}')
            if phase == "leave":
                store["agents"]["did:A:1"] = {"side": "A", "client_id": "c", "client_secret": "sec-never-printed"}
                answer = {"refs": {"id": "ref1", "payer": "did:A:1"}}
            elif phase == "look":
                signed = "did:A:1" in store["agents"]
                answer = {"releases": {"A": 691, "B": 691}, "rows": {"payment_asleep": {"measured": signed, "word_a": "arrived once"}
                                                                     if signed else {"measured": False, "why": "the sign-in is not in the store"}}}
            elif phase == "end":
                store["agents"].clear()
                answer = {"ended": "payment_asleep"}
            self.fs[tr.STORE_IN] = json.dumps(store)
            self.fs["/tmp/ts_sleep_result.json"] = json.dumps(answer)
            return ok()
        if cmd[-3:-1] == ["test", "-s"]:
            return ok() if self.fs.get(cmd[-1]) else no()
        if cmd[-2] == "cat" and cmd[-1].startswith("/"):
            return ok(self.fs[cmd[-1]]) if cmd[-1] in self.fs else no()
        if cmd[-3:-1] == ["sh", "-c"] and "cat > " in cmd[-1]:
            assert "umask 077" in cmd[-1] and "-u" not in cmd, cmd       # written by the container's own user, readable by nobody else
            self.fs[tr.STORE_IN] = input
            return ok()
        if cmd[-3:-1] == ["sh", "-c"]:
            return ok()
        raise AssertionError(cmd)


def test_the_store_is_kept_by_the_host_and_put_back_into_a_registry_made_anew(env, capsys):
    a, tmp = env
    os.makedirs(a.sleep_dir, exist_ok=True)
    d = Docker()
    store = st.paths(a)["store"]
    flow = lambda ph, pl: tr.run_sleep_flow(a, ph, pl, runner=d, kept=store)     # noqa: E731
    flow("leave", {"piece": "payment_asleep", "word": "quietlark"})
    assert os.path.exists(store) and oct(os.stat(store).st_mode & 0o777) == "0o600", store
    d.recreate()                                        # a roll of sbx-alpha between the leave and the look
    row = flow("look", {"refs": {"payment_asleep": {"id": "ref1"}}})["rows"]["payment_asleep"]
    assert row.get("measured") is True, row
    flow("end", {"piece": "payment_asleep", "refs": {}, "word": "quietlark"})
    assert not os.path.exists(store)                    # the leave is ended: nothing is kept any more
    out = capsys.readouterr()
    assert "sec-never-printed" not in out.out + out.err


def test_a_registry_that_kept_its_store_is_not_overwritten(env):
    a, tmp = env
    os.makedirs(a.sleep_dir, exist_ok=True)
    d = Docker()
    store = st.paths(a)["store"]
    tr.run_sleep_flow(a, "leave", {"piece": "payment_asleep", "word": "quietlark"}, runner=d, kept=store)
    d.fs[tr.STORE_IN] = json.dumps({"agents": {"did:A:9": {}}, "tokens": {}})     # newer than the host's copy
    assert tr.store_back(a.a, store, runner=d) is False and "did:A:9" in d.fs[tr.STORE_IN]


# -- the operator's evening -------------------------------------------------------------------------------------------------------------
OP_PIECES = [k for k in ts.ROW_KEYS if ts.part_of(k, ts.OPERATOR) and k not in ts.HOST_ROWS]


class OpWorld(World):
    """The flow of an operator's evening: every phase's payload kept; look answers each piece's good words."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.payloads = []

    def __call__(self, phase, payload):
        self.payloads.append((phase, json.loads(json.dumps(payload))))
        if phase == "look":
            assert sorted(payload["within"]) == sorted(OP_PIECES), payload["within"]
            return {"releases": {"A": 691, "B": 691}, "rows": {
                k: {"measured": True, "word_a": ts.row_of(k)["good"][0], "word_b": ts.row_of(k)["good"][0], "once": True,
                    "own_at": payload["sleep"]["doors_at"]} for k in payload["refs"]}}
        return super().__call__(phase, payload)


def operator_evening(a, tmp, watch):
    a.sleep_kind = ts.OPERATOR
    w = OpWorld(str(tmp / "state.json"))
    clock = Clock()
    leave(a, w, clock)
    write_state(str(tmp / "state.json"), "asleep", None)
    st.step_meanwhile(a, a.out, w, clock)
    write_state(str(tmp / "state.json"), "awake", slept_after(a))
    counts = st.step_look(a, a.out, w, clock, watch=watch)
    return w, counts, {r["row"]: r for r in look_file(a)["rows"]}


def good_sign_in(sleep, call):
    return call(), {"sign_in": {"measured": True, "word_a": ts.SIGNED_IN, "word_b": ts.SIGNED_IN, "once": True, "own_at": sleep["doors_at"]}}


def test_the_operator_run_leaves_its_pieces_in_the_registry_and_never_the_hosts_own_row(env):
    a, tmp = env
    w, counts, rows = operator_evening(a, tmp, good_sign_in)
    leaves = [p for ph, p in w.payloads if ph == "leave"]
    assert [p["piece"] for p in leaves] == OP_PIECES and "sign_in" not in kept(a)["ended_refs"]
    assert counts == {ts.GREEN: 5, ts.NOT_PART: 8}, rows
    assert rows["sign_in"]["verdict"] == ts.GREEN and rows["room_lines"]["verdict"] == ts.GREEN


def test_every_phase_carries_the_kind_and_the_runs_word(env):
    a, tmp = env
    w, _, _ = operator_evening(a, tmp, good_sign_in)
    word = kept(a)["word"]
    for phase, p in w.payloads:
        assert p.get("word") == word, (phase, p)
        assert p.get("kind") == ts.OPERATOR, (phase, p)
    assert {ph for ph, _ in w.payloads} == {"leave", "meanwhile", "look", "end"}
    assert [p["act"] for ph, p in w.payloads if ph == "meanwhile"] == list(ts.meanwhile_order(ts.OPERATOR))


def test_the_hosts_row_is_not_measured_when_no_reading_was_given_and_kept_when_look_failed(env):
    a, tmp = env
    _, _, rows = operator_evening(a, tmp, None)
    assert rows["sign_in"]["verdict"] == ts.NOT_MEASURED and "no host reading was given" in rows["sign_in"]["said"], rows["sign_in"]

    def failed(sleep, call):
        e = st.FlowFailed("the sleep's look exited 1: B answered 502", None)
        e.host_rows = good_sign_in(sleep, lambda: None)[1]
        raise e
    a2, tmp2 = env[0], tmp / "again"
    os.makedirs(tmp2)
    a2.sleep_dir, a2.network_state = str(tmp2 / "kept"), str(tmp2 / "state.json")
    _, _, rows = operator_evening(a2, tmp2, failed)
    assert rows["sign_in"]["verdict"] == ts.GREEN, rows["sign_in"]
    assert rows["delegation"]["verdict"] == ts.NOT_MEASURED and "look could not look" in rows["delegation"]["said"], rows["delegation"]


def test_the_runs_look_reads_the_sign_in_beside_look_with_the_operators_own_certificate_and_door(env, monkeypatch):
    a, tmp = env
    a.b, a.b_public = "sbxbetaop", "https://sbxbetaop.op.theprotocol.cloud"
    got = {}
    monkeypatch.setattr(tr.sleeps, "step_look", lambda a, f, flow, watch=None, **k: got.update(watch=watch) or {})
    monkeypatch.setattr(tr.signin, "cert_reader", lambda network: got.update(network=network) or (lambda: None))
    monkeypatch.setattr(tr.signin, "door_reader", lambda host: got.update(host=host) or (lambda: None))
    monkeypatch.setattr(tr.signin, "watch", lambda sleep, within, call, read_cert, read_door: got.update(within=within) or (call(), {}))
    tr.RUNNERS["look"](a, a.out)
    assert got["watch"] is not None
    assert got["watch"]({"doors_at": "x"}, lambda: "looked") == ("looked", {})
    assert (got["network"], got["host"], got["within"]) == ("sbxbetaop", "sbxbetaop.op.theprotocol.cloud", 120)
