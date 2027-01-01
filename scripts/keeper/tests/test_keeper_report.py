# SPDX-License-Identifier: Apache-2.0
"""The keeper's report, with a double of the registry and a script in place of the harness. No session is started
and nothing leaves this machine. The double refuses what the registry's table refuses."""
import datetime as dt
import io
import json
import os
import re
import threading
import time
import types

import pytest

from test_keeper import ROOM, T0, did, world  # noqa: F401: world is a fixture
import keeper  # noqa: E402
import keeper_report as report  # noqa: E402

ISO = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")
STATES = ("opening", "works", "idle", "waits", "closing", "closed")
HELD = (None, "places", "agent", "folder", "window", "hours", "starts", "rings", "usage", "unread")
FIELDS = {"state", "since", "opened", "hand", "by", "held", "memory", "mark", "helpers", "used", "weighed", "helpers_used",
          "helpers_weighed", "calls", "keeper"}
OPUS, HAIKU = "claude-opus-9-9", "claude-haiku-9-9"
WEIGHTS = {"parts": [1, 1.25, 2, 0.05, 5], "models": {"opus": 4, "haiku": 0.1}}


def wrong_in(word, body):
    """What the registry would refuse of this form, as a list."""
    out = [f"unknown field {k}" for k in set(body) - FIELDS]
    who = lambda v: v in ("owner", "order", "other") or str(v).startswith("did:")        # noqa: E731
    moment = lambda v: v is None or bool(ISO.fullmatch(str(v)))                          # noqa: E731
    counts = lambda v: isinstance(v, list) and len(v) == 4 and all(n >= 0 for n in v)    # noqa: E731
    if not report.ROLE_WORD.fullmatch(word):
        out.append(f"role {word}")
    if body["state"] not in STATES or body["held"] not in HELD or not (body["by"] is None or who(body["by"])):
        out.append("a word")
    if not (body["since"] and moment(body["since"]) and moment(body["opened"])):
        out.append("a moment")
    for k in ("used", "weighed", "helpers_used", "helpers_weighed"):
        if body.get(k) is not None and not counts(body[k]):
            out.append(k)
    for k in ("used", "helpers_used"):
        if body.get(k) is not None and not all(isinstance(n, int) for n in body[k]):
            out.append(k + " not whole")
    if not (isinstance(body["helpers"], list) and len(body["helpers"]) == 2 and body["helpers"][0] <= body["helpers"][1]):
        out.append("helpers")
    if len(body["calls"]) > 50 or any(set(c) != {"n", "at", "by"} or not who(c["by"]) or not moment(c["at"]) for c in body["calls"]):
        out.append("calls")
    k = body["keeper"]
    if set(k) - {"next", "windows", "measured", "exact", "stop", "ended"} or not 10 <= k["next"] <= 3600:
        out.append("keeper")
    for name, window in (k.get("windows") or {}).items():
        if name not in ("week", "five_hours") or set(window) != {"percent", "resets"} or not moment(window["resets"]):
            out.append("window")
    return out


class Registry:
    def __init__(self):
        self.forms, self.wrong, self.down, self.hang, self.last = [], [], False, None, {}

    def put(self, agent, word, form):
        if self.hang:
            self.hang.wait(30)
        if self.down:
            raise OSError("the form answered HTTP 0")
        body = json.loads(json.dumps(form))
        self.wrong += wrong_in(word, body)
        self.forms.append((agent, word, body))
        if body["calls"]:
            self.last[agent, word] = max(c["n"] for c in body["calls"])
        return {"last_call": self.last.get((agent, word)), "late": False}

    def of(self, role):
        agent, word = role.split("/")[0], report.role_word(role)
        return [f for a, w, f in self.forms if (a, w) == (agent, word)]


@pytest.fixture
def told(world):
    """The world with the report switched on and the registry's double behind the chat."""
    registry = Registry()
    world.chat.put_session = registry.put
    world.data["report"] = True
    plain_step, plain_build = world.step, world.build

    def build(tell=True):
        plain_build(tell)
        registry.built = world.keeper

    def step(seconds=10):
        plain_step(seconds)
        if world.keeper.sender and not registry.hang:
            assert world.keeper.sender.drain(5)

    world.build, world.step, world.registry = build, step, registry
    world.build()
    yield world
    assert registry.wrong == []
    assert [e for e in world.events("failed") if e.get("what") == "report"] == []


def mine(word="claude-opus-9-9", five=(10, 20, 30, 40, 50)):
    return {word: list(five)}


# ---- the form ----------------------------------------------------------------------------------------------------

def test_the_report_is_off_unless_the_list_says_it(world):
    put = []
    world.chat.put_session = lambda *a: put.append(a)
    world.open()
    world.step(3600)
    assert world.keeper.sender is None and put == [] and "hand_asked" not in world.harness()


def test_one_form_for_each_role_and_the_states_of_a_session(told):
    told.step()
    assert len(told.registry.forms) == 6
    first = told.registry.of("atlas/writer")[0]
    assert first["state"] == "closed" and first["opened"] is None and first["used"] is None and first["mark"] is None
    assert told.registry.of("compass")[0]["helpers"] == [0, 0]
    told.line("atlas", "@write please look at the thing", "compass")
    told.step()
    opening = told.registry.of("atlas/writer")[-1]
    assert opening["state"] == "opening" and opening["by"] == did("compass") and opening["hand"] is False
    assert opening["mark"] == 180000 and opening["opened"] == opening["since"]
    told.step()
    works = told.registry.of("atlas/writer")[-1]
    assert works["state"] == "works" and works["memory"] == 1000 and works["opened"] == opening["opened"]
    told.session("s1", state="idle")
    told.step()
    assert told.registry.of("atlas/writer")[-1]["state"] == "idle"
    told.line("atlas", "@atlas close")
    told.step()
    assert told.registry.of("atlas/writer")[-1]["state"] == "closing"
    told.write_state("done: all\n")
    for _ in range(2):
        told.step()
    closed = told.registry.of("atlas/writer")[-1]
    assert closed["state"] == "closed" and closed["memory"] is None and closed["mark"] is None
    assert closed["opened"] == opening["opened"] and closed["used"] == [1, 2, 3, 4]      # the last figures stay
    moments = [f["since"] for f in told.registry.of("atlas/writer")]
    assert moments == sorted(moments)


@pytest.mark.parametrize("why,word", [("places", "places"), ("agent", "agent"), ("folder", "folder"), ("usage", "usage"),
                                      ("unread", "unread"), ("hours", "hours")])
def test_why_a_called_role_does_not_open_is_one_word(told, why, word):
    role = {"agent": "atlas/researcher", "folder": "orion"}.get(why, "nova")
    if why == "places":
        told.data["limits"]["open_at_once"] = 1
        told.build()
        told.open("compass")
    elif why == "agent":
        told.open("atlas/writer")
    elif why == "folder":
        told.open("compass")
    elif why == "usage":
        told.harness(usage=95)
    elif why == "unread":
        told.harness(usage="none")
    else:
        told.data["roles"]["nova"]["only_between"] = "22:00-06:00"
        told.build()
    told.line(role.split("/")[0], "@research go" if why == "agent" else f"@{role} go", "stranger" if False else "compass")
    told.step()
    form = told.registry.of(role)[-1]
    assert form["state"] == "closed" and form["held"] == word and form["by"] == did("compass"), form
    told.line(role.split("/")[0], f"@{role.split('/')[0]} close")       # the call is taken back
    told.step()
    form = told.registry.of(role)[-1]
    assert form["held"] is None


def test_the_words_of_the_reasons_cover_every_one(told):
    said = re.findall(r'return f?"([^"]+)"', open(keeper.__file__).read().split("def held(")[1].split("def ask_usage(")[0])
    assert len(said) >= 8 and all(report.held_word(why) in HELD[1:] for why in said), said


def test_who_called_is_the_owner_an_order_an_agents_did_or_other():
    agents = {"compass": {"me": "did:x:compass"}}
    assert [report.by_word(w, agents) for w in (
        {"kind": "line", "by": "owner"}, {"kind": "line", "by": "compass"}, {"kind": "line", "by": "developer:9"},
        {"kind": "line", "by": "stranger"}, {"kind": "order", "order": "gwo_1"}, {"kind": "owner"})] == \
        ["owner", "did:x:compass", "other", "other", "order", "owner"]


# ---- when it is sent ---------------------------------------------------------------------------------------------

def test_at_a_change_every_minute_at_work_else_one_sign_of_life_in_five(told):
    told.step()
    told.open("compass")
    count = len(told.registry.of("compass"))
    for _ in range(12):
        told.step()                 # 120 s of work: two more forms of compass, none of the others
    assert len(told.registry.of("compass")) == count + 2 and len(told.registry.of("nova")) == 1
    assert told.registry.of("compass")[-1]["keeper"]["next"] == 60
    told.session("s1", state="idle")
    told.step()
    assert told.registry.of("compass")[-1]["keeper"]["next"] == 300
    before = len(told.registry.forms)
    for _ in range(29):
        told.step()
    assert len(told.registry.forms) == before
    told.step()
    told.step()
    assert len(told.registry.forms) == before + 1


# ---- a registry that does not answer -----------------------------------------------------------------------------

def test_a_registry_that_does_not_answer_keeps_nothing_waiting(told):
    told.registry.hang = threading.Event()
    begun = time.monotonic()
    told.open("compass")
    for _ in range(12):
        told.step()
    assert time.monotonic() - begun < 20 and told.state("compass") == keeper.OPEN
    with told.keeper.sender.cond:
        assert len(told.keeper.sender.pending) <= 6         # of each role only the newest
    told.registry.hang.set()
    told.registry.hang = None
    told.step(60)
    assert told.registry.of("compass")[-1]["state"] == "works" and told.registry.of("compass")[-1]["used"] == [1, 2, 3, 4]


def test_a_form_that_did_not_arrive_stands_once_in_the_log_and_goes_again_in_a_minute(told):
    told.registry.down = True
    told.step()
    told.step()
    assert told.registry.forms == []
    lines = [e for e in told.events("failed") if e.get("what") == "form"]
    assert len(lines) == 6 and {e["role"] for e in lines} == set(told.cfg["roles"])
    told.registry.down = False
    for _ in range(3):
        told.step()
    assert told.registry.forms == []            # not with every step
    told.step(30)
    assert {(a, w) for a, w, _ in told.registry.forms} >= {("compass", "main"), ("atlas", "writer"), ("atlas", "researcher")}


def test_the_last_word_says_that_the_keeper_was_ended(told):
    told.open("compass")
    before = len(told.registry.forms)
    told.keeper.last_word()
    last = told.registry.forms[before:]
    assert len(last) == 6 and all(f["keeper"]["ended"] for _, _, f in last)
    assert {f["state"] for _, _, f in last} == {"works", "closed"}


# ---- size, helpers and usage -------------------------------------------------------------------------------------

def weighted(told, weights=WEIGHTS):
    told.data["weights"] = weights
    told.build()
    told.harness(by_model=True)
    told.open("compass")
    return lambda: told.registry.of("compass")[-1]


def test_a_mix_of_two_models_and_the_helpers_kept_apart(told):
    form = weighted(told)
    told.session("s1", models=mine(OPUS, (100, 40, 60, 1000, 10)), helper_models=mine(HAIKU, (1000, 0, 0, 10000, 100)),
                 helpers=[1, 3], tokens=5000)
    told.step(60)
    f = form()
    assert f["used"] == [1100, 100, 11000, 110] and f["helpers_used"] == [1000, 0, 10000, 100]
    assert f["weighed"] == [400 + 100, (40 * 1.25 + 60 * 2) * 4, 200 + 50, 200 + 50]
    assert f["helpers_weighed"] == [100, 0, 50, 50] and f["helpers"] == [1, 3] and f["memory"] == 5000


def test_a_change_of_the_weights_leaves_what_was_counted(told):
    form = weighted(told)
    told.session("s1", models=mine(OPUS, (100, 0, 0, 0, 0)))
    told.step(60)
    assert form()["weighed"] == [400, 0, 0, 0]
    told.data["weights"] = {"parts": [1, 1.25, 2, 0.05, 5], "models": {"opus": 1}}
    told.build()
    told.session("s1", models=mine(OPUS, (150, 0, 0, 0, 0)))
    told.step(60)
    assert form()["used"] == [150, 0, 0, 0] and form()["weighed"] == [450, 0, 0, 0]


def test_a_model_that_the_list_does_not_name_leaves_the_weighed_out(told):
    form = weighted(told)
    told.session("s1", models={OPUS: [100, 0, 0, 0, 0], "a-model-nobody-named": [5, 0, 0, 0, 0]})
    told.step(60)
    assert form()["used"] == [105, 0, 0, 0] and "weighed" not in form() and "helpers_weighed" not in form()


def test_without_weights_there_are_tokens_only(told):
    told.open("compass")
    told.step(60)
    form = told.registry.of("compass")[-1]
    assert form["used"] == [1, 2, 3, 4] and "weighed" not in form


def test_a_record_that_is_read_anew_adds_nothing(told):
    form = weighted(told)
    told.session("s1", models=mine(OPUS, (100, 0, 0, 0, 0)))
    told.step(60)
    told.session("s1", models=mine(OPUS, (20, 0, 0, 0, 0)))
    told.step(60)
    assert form()["used"] == [100, 0, 0, 0]
    told.session("s1", models=mine(OPUS, (25, 0, 0, 0, 0)))
    told.step(60)
    assert form()["used"] == [105, 0, 0, 0]


def test_the_last_figures_of_a_session_that_ended_are_counted(told):
    form = weighted(told)
    told.session("s1", models=mine(OPUS, (100, 0, 0, 0, 0)))
    told.step(60)
    told.session("s1", models=mine(OPUS, (170, 0, 0, 0, 0)), state="stopped")
    told.step()
    assert form()["state"] == "closed" and form()["used"] == [170, 0, 0, 0]


def close_and_open_again(told, why):
    """One session of compass used 170, closes (grown large, or closed by the owner with a call after it) and a new one
    opens. Returns when the first was opened."""
    told.session("s1", models=mine(OPUS, (100, 0, 0, 0, 0)), tokens=221_000 if why == "grown large" else 1000)
    told.step()
    told.step()
    first = told.keeper.data["roles"]["compass"]["numbers"]["opened"]
    if why == "a call after a close":
        told.line("compass", "@compass close")
        told.step()
        told.line("compass", "@compass one more thing")
        told.step()
    told.session("s1", models=mine(OPUS, (170, 0, 0, 0, 0)), state="idle")
    told.step()                         # the turn is over: it is asked for its state
    told.write_state("next: the second half", "compass")
    for _ in range(8):
        told.step()
    assert told.starts() == ["compass", "compass"], told.log()
    return report.iso(first)


def whole_then_new(forms, first):
    """The closed session's last form carries all it used, and the next session counts from nought."""
    last = [i for i, f in enumerate(forms) if f["opened"] == first and f["state"] == "closed"]
    assert last, [(f["state"], f["opened"], f["used"]) for f in forms]
    assert forms[last[-1]]["used"] == [170, 0, 0, 0]
    after = forms[last[-1] + 1]
    assert after["state"] in ("opening", "works") and after["opened"] > first and after["used"] == [0, 0, 0, 0]


@pytest.mark.parametrize("why", ["grown large", "a call after a close"])
def test_a_session_that_is_opened_again_is_reported_whole_before_the_next_one(told, why):
    weighted(told)
    first = close_and_open_again(told, why)
    whole_then_new(told.registry.of("compass"), first)


def test_a_slow_registry_still_gets_the_closed_sessions_last_form(told):
    weighted(told)
    told.registry.hang = threading.Event()          # nothing is answered while the one closes and the next opens
    first = close_and_open_again(told, "grown large")
    told.registry.hang.set()
    assert told.keeper.sender.drain(5)
    whole_then_new(told.registry.of("compass"), first)


# ---- a restart in between ----------------------------------------------------------------------------------------

def test_a_restart_counts_nothing_twice(told):
    form = weighted(told)
    told.session("s1", models=mine(OPUS, (100, 0, 0, 0, 0)))
    told.step(60)
    before = form()
    told.line("compass", "@compass one more", "owner")
    told.step()
    told.step()
    assert told.keeper.data["roles"]["compass"]["calls"] == []      # kept by the registry, not said again
    told.build()
    told.step(60)
    after = form()
    assert (after["opened"], after["since"], after["used"], after["weighed"]) == \
        (before["opened"], before["since"], before["used"], before["weighed"])
    assert after["state"] == "works" and after["calls"] == []


# ---- calls -------------------------------------------------------------------------------------------------------

def test_calls_are_counted_also_to_a_session_that_is_open(told):
    told.data["may_open"].append("developer:9")     # a colleague of the owner may call: "other", never a name
    told.build()
    told.open("compass")
    told.line("compass", "@compass are you there", "nova")
    told.line("compass", "@compass and you", "someone")
    told.line("compass", "@compass may I", "stranger")          # may not call: not a call
    told.step()
    sent = [c for f in told.registry.of("compass") for c in f["calls"]]
    assert [c["by"] for c in sent[-2:]] == [did("nova"), "other"]
    assert [c["n"] for c in sent] == sorted({c["n"] for c in sent})         # none twice


def test_calls_that_did_not_arrive_go_with_the_next_form(told):
    told.open("compass")
    told.registry.down = True
    told.line("compass", "@compass first", "nova")
    told.step()
    told.registry.down = False
    told.line("compass", "@compass second", "owner")
    told.step()
    told.step()
    assert [c["by"] for c in told.registry.of("compass")[-1]["calls"]][-2:] == [did("nova"), "owner"]


# ---- "stop now" --------------------------------------------------------------------------------------------------

def test_stop_now_ends_a_session_that_waits_for_a_person(told):
    told.open("compass")
    told.session("s1", state="waiting")
    told.step()
    told.line("compass", "@compass stop now")
    told.step()
    assert told.harness()["stopped"] == ["s1"] and told.events("stopped")[0]["role"] == "compass"
    told.step()
    told.step()
    assert told.state("compass") == keeper.CLOSED and told.events("closed")[-1]["why"] == "stopped"
    assert told.harness()["told"] == []         # nobody asked it for its state
    told.line("compass", "@compass again")
    told.step()
    assert "was closed without a state" in told.harness()["started"][-1]["brief"]


def test_stop_now_ends_a_session_that_is_closing_already(told):
    told.open("compass")
    told.line("compass", "@compass close")
    told.step()
    told.step()
    assert told.state("compass") == keeper.CLOSING and told.harness()["stopped"] == []
    told.line("compass", "@compass stop now")
    told.step()
    assert told.harness()["stopped"] == ["s1"]


def test_at_any_other_time_stop_now_counts_as_close(told):
    told.open("compass")
    told.line("compass", "@compass stop now")
    told.step()
    assert told.state("compass") == keeper.CLOSING and told.harness()["stopped"] == [] and told.events("stopped") == []
    told.session("s1", state="waiting")        # it asks something while it closes: the word of before does not stop it
    told.step()
    assert told.harness()["stopped"] == []


def test_stop_now_of_the_owner_reaches_a_session_on_a_restarted_keeper(told):
    told.open("compass")
    told.session("s1", state="waiting")
    told.data["commands"]["harness"]["stop"] += " fails"
    told.step()
    told.line("compass", "@compass stop now")
    told.harness(stop_ignored=True)
    told.step()
    told.build()
    told.harness(stop_ignored=False)
    told.step(keeper.REPORT_WAIT + 10)
    told.step()
    assert told.state("compass") == keeper.CLOSED


@pytest.mark.parametrize("who", ["compass", "nova", "someone", "stranger"])
def test_stop_now_from_somebody_else_does_nothing(told, who):
    told.open("compass")
    told.session("s1", state="waiting")
    told.step()
    told.line("compass", "@compass stop now", who)      # compass is in may_close: still not
    told.step()
    told.step()
    assert told.harness()["stopped"] == [] and told.state("compass") == keeper.OPEN
    if who != "compass":                                # an agent's own line is not read at all
        assert told.events("stop ignored")[0]["by"] in (who, "developer:9")
    told.line("nova", "@nova stop now", who)
    told.step()
    assert told.starts() == ["compass"]                 # and it opens nothing


# ---- a session in a window ---------------------------------------------------------------------------------------

def test_a_window_is_read_counted_from_the_first_look_and_never_closed(told):
    told.data["roles"]["compass"]["by_hand"] = ["my-compass"]
    told.data["weights"] = WEIGHTS
    told.build()

    def window(state, five):
        told.harness(sessions=[{"name": "my-compass#1", "session": "abc", "state": state, "tokens": 900,
                                "models": mine(OPUS, five), "helper_models": {}, "helpers": [0, 2]}])

    window("working", (1000, 0, 0, 0, 0))
    told.step()
    assert told.harness()["hand_asked"] == ["my-compass"]
    first = told.registry.of("compass")[-1]
    assert first["hand"] is True and first["state"] == "works" and first["used"] == [0, 0, 0, 0] and first["mark"] is None
    assert first["by"] is None and first["memory"] == 900 and first["helpers"] == [0, 2]
    window("idle", (1500, 0, 0, 0, 0))
    told.line("compass", "@compass close")
    told.step()
    told.line("compass", "@compass stop now")
    told.step(3600)
    assert told.harness()["stopped"] == [] and told.registry.of("compass")[-1]["used"] == [500, 0, 0, 0]
    window("waiting", (1500, 0, 0, 0, 0))
    told.step()
    assert told.registry.of("compass")[-1]["state"] == "waits"
    told.harness(sessions=[{"name": "my-compass#2", "session": "def", "state": "idle", "tokens": 10,
                            "models": mine(OPUS, (77, 0, 0, 0, 0)), "helpers": [0, 0]}])
    told.step()
    other = told.registry.of("compass")[-1]
    assert other["used"] == [0, 0, 0, 0] and other["opened"] > first["opened"]


# ---- the plan's two windows --------------------------------------------------------------------------------------

def at(seconds):
    return report.iso(T0 + seconds)


def reading(week=10, five=None, exact=True, resets=7200):
    out = {"week": {"percent": week, "resets": at(resets * 10)}, "measured": at(0), "exact": exact}
    if five is not None:
        out["five_hours"] = {"percent": five, "resets": at(resets)}
    return out


def test_the_form_says_both_windows_and_asks_every_ten_minutes(told):
    told.harness(usage=reading(40, 55))
    told.step()
    k = told.registry.forms[-1][2]["keeper"]
    assert k["windows"] == {"week": {"percent": 40, "resets": at(72000)}, "five_hours": {"percent": 55, "resets": at(7200)}}
    assert k["exact"] is True and k["stop"] == 90 and k["measured"] == at(0)
    told.harness(usage=reading(41, 60))
    for _ in range(12):
        told.step(30)
    assert told.registry.forms[-1][2]["keeper"]["windows"]["week"]["percent"] == 40
    for _ in range(12):
        told.step(30)
    assert told.registry.forms[-1][2]["keeper"]["windows"]["week"]["percent"] == 41


def test_a_missing_window_is_not_full_and_a_bare_number_is_the_week(told):
    told.harness(usage=reading(10))
    told.open("compass")
    assert set(told.registry.forms[-1][2]["keeper"]["windows"]) == {"week"}
    assert report.read_usage("about 12.5 % of the week is used", T0) == {
        "windows": {"week": {"percent": 12.5, "resets": None}}, "exact": False, "measured": T0}
    for nothing in ("none", "{}", json.dumps({"exact": True})):
        with pytest.raises(ValueError):
            report.read_usage(nothing, T0)


def test_at_the_mark_of_either_window_nothing_opens_until_it_starts_anew(told):
    told.harness(usage=reading(10, 92))
    told.line("compass", "@compass go")
    told.step()
    assert told.starts() == []
    told.harness(usage=reading(10, 5, exact=False))         # an estimate that knows less does not take it back
    told.step()
    assert told.starts() == [] and told.registry.of("compass")[-1]["held"] == "usage"
    told.build()
    told.step()
    assert told.starts() == []                              # nor a restart
    told.step(7300)                                         # the five hours start anew
    assert told.starts() == ["compass"]


def test_an_estimate_at_the_mark_holds_only_while_it_says_so(told):
    told.harness(usage=reading(92, exact=False))
    told.line("compass", "@compass go")
    told.step()
    assert told.starts() == []
    told.harness(usage=reading(80, exact=False))
    told.step()
    assert told.starts() == ["compass"]


# ---- nothing but numbers and fixed words -------------------------------------------------------------------------

def test_no_form_holds_a_text_a_path_or_a_models_name(told, tmp_path):
    told.data["weights"] = WEIGHTS
    told.data["roles"]["nova"]["by_hand"] = ["my-nova-secretly"]
    told.build()
    told.line("atlas", "@write the very secret words", "compass")
    told.step()
    told.session("s1", models=mine(OPUS), helper_models=mine(HAIKU), helpers=[1, 1], look="claude attach s1")
    told.line("atlas", "@atlas more secret words", "someone")
    told.step(60)
    told.session("s1", state="waiting")
    told.step(60)
    told.keeper.last_word()
    said = json.dumps(told.registry.forms)
    for never in ("secret", "words", "opus", "haiku", str(tmp_path), "claude attach", "my-", "work/", "developer", "\"s1\""):
        assert never not in said, never


# ---- the list ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("change,needle", [
    (lambda d: d.update(report="yes"), "true or false"),
    (lambda d: d.update(weights={"parts": [1, 2, 3], "models": {}}), "five numbers"),
    (lambda d: d.update(weights={"parts": [1, 1, 1, 1, 1], "models": {"opus": "4"}}), "its weight"),
    (lambda d: d["roles"].update({"compass/main": {"start": "harness", "folder": "work/c", "opens_on": ["@main"]}}), "would be the same"),
    (lambda d: d["roles"].update({"compass/" + "a" * 41: {"start": "harness", "folder": "work/c", "opens_on": ["@long"]}}), "40 signs"),
])
def test_a_wrong_report_in_the_list_is_refused(world, change, needle):
    world.data["report"] = True
    change(world.data)
    with pytest.raises(keeper.Refused, match=needle):
        world.build()


# ---- Claude Code: the record and the helpers ---------------------------------------------------------------------

def answer(mid, model, new=1, five=None, hour=None, written=0, read=0, out=1):
    usage = {"input_tokens": new, "cache_read_input_tokens": read, "output_tokens": out, "cache_creation_input_tokens": written}
    if five is not None:
        usage["cache_creation"] = {"ephemeral_5m_input_tokens": five, "ephemeral_1h_input_tokens": hour}
    return json.dumps({"message": {"id": mid, "model": model, "usage": usage}}) + "\n"


def test_the_record_keeps_each_model_and_how_long_writing_is_kept(tmp_path):
    record = tmp_path / "r.jsonl"
    record.write_text(answer("a", OPUS, 10, five=3, hour=4, written=7, read=100, out=9)
                      + answer("b", HAIKU, 1, written=6, read=2, out=3)
                      + answer("b", HAIKU, 1, written=6, read=2, out=8))        # the same answer again, further on
    kept = keeper.read_record(str(record), None)
    assert kept["by_model"] == {OPUS: [10, 3, 4, 100, 9], HAIKU: [1, 0, 6, 2, 8]}
    assert kept["usage"] == [11, 13, 102, 17] and kept["tokens"] == 1 + 6 + 2 + 8
    old = {"file": os.stat(record).st_ino, "at": 5, "usage": [9, 9, 9, 9], "tokens": 1, "recent": [["a", [1, 1, 1, 1]]]}
    assert keeper.read_record(str(record), old)["usage"] == [11, 13, 102, 17]      # a kept of before is read anew


def test_a_windows_record_is_read_from_its_end(tmp_path, monkeypatch):
    record = tmp_path / "r.jsonl"
    record.write_text("".join(answer(f"a{i}", OPUS, new=1000) for i in range(50)))
    monkeypatch.setattr(keeper, "TAIL", 700)
    kept = keeper.read_record(str(record), None, from_end=True)
    assert 0 < kept["usage"][0] < 5000 and kept["at"] == record.stat().st_size and kept["tokens"] == 1001
    with record.open("a") as f:
        f.write(answer("z", OPUS, new=7))
    before = kept["usage"][0]
    assert keeper.read_record(str(record), kept, from_end=True)["usage"][0] == before + 7


def test_the_helpers_are_counted_from_their_descriptions(tmp_path):
    folder = tmp_path / "subagents"
    (folder / "workflows").mkdir(parents=True)
    for name, meta, age in (("agent-done", {"finished": True}, 0), ("agent-busy", {"finished": False}, 0),
                            ("workflows/agent-deep", {}, 0), ("agent-lost", {}, keeper.HELPER_SILENT + 60)):
        (folder / f"{name}.meta.json").write_text(json.dumps(meta))
        (folder / f"{name}.jsonl").write_text("")
        os.utime(folder / f"{name}.jsonl", (time.time() - age, time.time() - age))
    (folder / "agent-new.meta.json").write_text("{}")           # no record yet
    kept = {}
    assert keeper.helpers_of(str(folder), kept) == [3, 5] and list(kept.values()) == [True]
    assert keeper.helpers_of(str(folder), kept) == [3, 5]


def test_the_list_command_reads_the_windows_it_is_asked_for_and_their_helpers(tmp_path, monkeypatch, capsys):
    home, kept = tmp_path / "home", tmp_path / "kept"
    project = home / ".claude" / "projects" / "p"
    (project / "long" / "subagents").mkdir(parents=True)
    kept.mkdir()
    (project / "long.jsonl").write_text(answer("a", OPUS, new=3))
    (project / "long" / "subagents" / "agent-1.jsonl").write_text(answer("h", HAIKU, new=5))
    (project / "long" / "subagents" / "agent-1.meta.json").write_text('{"finished": true}')
    listed = [{"name": "my-x#1", "sessionId": "long", "status": "busy", "pid": 1},
              {"name": "my-other", "sessionId": "long", "status": "busy", "pid": 1}]

    class Done:
        returncode, stdout = 0, json.dumps(listed)

    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("KEEPER_KEPT", str(kept))
    monkeypatch.setenv("KEEPER_HAND", json.dumps(["my-x"]))
    monkeypatch.setattr(keeper.subprocess, "run", lambda *a, **k: Done())
    monkeypatch.setattr(keeper, "attached_ids", set)
    assert keeper.claude("list") == 0
    x, other = json.loads(capsys.readouterr().out)
    assert x["models"] == {OPUS: [3, 0, 0, 0, 1]} and x["helper_models"] == {HAIKU: [5, 0, 0, 0, 1]} and x["helpers"] == [0, 1]
    assert x["session"] == "long" and x["tokens"] == 4 and other["models"] == {} and other["tokens"] == 0


def test_the_form_goes_with_the_agents_own_seat_and_waits_for_nothing(monkeypatch, tmp_path):
    calls = []

    class Link:
        def __init__(self, state, base):
            self.state = state

        def http(self, method, path, **kw):
            calls.append((self.state, method, path, kw))
            return (200, {"last_call": 3}, {}) if "writer" in path else (422, {"detail": "no"}, {}) if "bad" in path else (401, None, {})

        def token(self, fresh=False):
            calls.append(("renewed", fresh))

    monkeypatch.setattr(keeper, "CLIENT", types.SimpleNamespace(Link=Link))
    chat = keeper.Chat({"agents": {"atlas": {"state": "seat-of-atlas"}}})
    assert chat.put_session("atlas", "writer", {"state": "idle"}) == {"last_call": 3}
    assert calls[-1] == ("seat-of-atlas", "PUT", "/api/v1/agents/me/sessions/writer",
                         {"body": {"state": "idle"}, "retry": False, "timeout": 15})
    with pytest.raises(OSError, match="HTTP 422"):
        chat.put_session("atlas", "bad", {})
    with pytest.raises(OSError, match="HTTP 401"):
        chat.put_session("atlas", "old", {})
    assert calls[-1] == ("renewed", True)


def test_the_moment_is_said_with_its_zone():
    assert report.iso(T0) == "2026-12-30T10:00:00Z" and report.epoch_of("2026-12-30T10:00:00+00:00") == T0
    assert report.epoch_of("2026-12-30T10:00:00") is None and report.epoch_of(None) is None
    assert dt.datetime.fromtimestamp(report.epoch_of(report.iso(T0)), dt.timezone.utc).hour == 10
