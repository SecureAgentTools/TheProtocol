"""90-SL: the pure part of leave, meanwhile and look (treaty_sleep.py) against stand-in state files and stand-in sightings.

Each row is seen red once against a stand-in that loses the piece, one that does it twice, and one where the two sides say different
things; a row waiting for a repair is OPEN with today's outcome and turns when the repair's release is written; a sleep that does not
belong to the work left, or a meanwhile act not done, leaves the row NOT MEASURED; a look that came too late says so and is never RED; a
row a run of its kind cannot measure is NOT PART OF THIS RUN with the run that does.
"""
import datetime
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import treaty_sleep as ts  # noqa: E402

LEFT_AT = "2026-12-29T18:00:00Z"


def state(**over):
    s = {"version": 1, "network": "nt261219x91a", "state": "awake", "since": "2026-12-30T06:01:10Z", "by": "treaty-suite", "until": None,
         "image": "i", "peer_image": "p", "trust_safe_until": "2026-12-31T15:08:00Z",
         "last_sleep": {"stopped_at": "2026-12-29T18:05:00Z", "start_at": "2026-12-30T06:00:00Z", "doors_at": "2026-12-30T06:03:00Z",
                        "could_not_run": None}}
    last = over.pop("last_sleep", None)
    if last is not None:
        s["last_sleep"] = {**s["last_sleep"], **last} if isinstance(last, dict) else last
    s.update(over)
    return s


def sleep_of(**over):
    got, why = ts.the_sleep(state(**over), LEFT_AT)
    assert got is not None, why
    return got


def at(seconds):
    """The time `seconds` after the doors of sleep_of()."""
    return ts.iso(ts.parse_ts(sleep_of()["doors_at"]) + datetime.timedelta(seconds=seconds))


def good(key, took=30, **over):
    row = ts.row_of(key)
    seen = {"measured": True, "word_a": row["good"][0], "word_b": row["good"][0], "once": True, "through_at": at(took), "detail": ""}
    seen.update(over)
    return seen


ALL_ACTS = set(ts.MEANWHILE_ORDER)
MEASURED = [k for k in ts.ROW_KEYS if ts.row_of(k)["runs"]]     # the rows some run measures
KIND = {k: ts.row_of(k)["runs"][0] for k in MEASURED}           # a run that measures the row
NOW = {"A": 691, "B": 691}


def judge(key, seen, releases=NOW, acts=ALL_ACTS, **kw):
    return ts.judge(key, seen, kw.pop("sleep", None) or sleep_of(), releases, acts, kw.pop("kind", KIND[key]))


# -- the switch's state file -----------------------------------------------------------------------------------------------------------------
def test_a_sleep_after_the_leave_is_measured_with_its_true_length():
    got = sleep_of()
    assert got == {"stopped_at": "2026-12-29T18:05:00Z", "start_at": "2026-12-30T06:00:00Z", "doors_at": "2026-12-30T06:03:00Z",
                   "slept_s": 11 * 3600 + 55 * 60}


@pytest.mark.parametrize("over, said", [
    ({"state": "asleep"}, "not awake"),
    ({"state": "starting"}, "not awake"),
    ({"last_sleep": "none"}, "never slept"),
    ({"last_sleep": {"stopped_at": "2026-12-29T17:59:59Z"}}, "has not slept since the work was left at 2026-12-29T18:00:00Z"),
    ({"last_sleep": {"stopped_at": LEFT_AT}}, "has not slept since"),
    ({"last_sleep": {"could_not_run": "the doors did not answer in 10 min"}}, "could not run: the doors did not answer"),
    ({"last_sleep": {"doors_at": None}}, "doors have not answered"),
    ({"last_sleep": {"doors_at": "2026-12-30T05:59:00Z"}}, "out of order"),
    ({"last_sleep": {"start_at": "2026-12-30T06:00"}}, "names no stop and start time"),
])
def test_a_sleep_that_does_not_belong_to_the_work_left_measures_nothing(over, said):
    if over.get("last_sleep") == "none":
        s = state()
        s["last_sleep"] = None
    else:
        s = state(**over)
    got, why = ts.the_sleep(s, LEFT_AT)
    assert got is None and said in why, why


def test_nothing_left_measures_nothing():
    got, why = ts.the_sleep(state(), None)
    assert got is None and "nothing was left" in why


def test_the_state_file_is_read_by_its_version(tmp_path):
    p = tmp_path / "nt.json"
    assert ts.read_state(str(p))[0] is None and "does not exist" in ts.read_state(str(p))[1]
    p.write_text(json.dumps(state(version=2)))
    got, why = ts.read_state(str(p))
    assert got is None and "version 2" in why
    p.write_text(json.dumps(state()))
    assert ts.read_state(str(p))[0]["state"] == "awake"
    p.write_text("{not json")
    assert ts.read_state(str(p))[0] is None


# -- meanwhile ---------------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("word, may", [("asleep", True), ("awake", False), ("starting", False), ("stopping", False)])
def test_meanwhile_acts_only_while_the_switch_says_asleep(word, may):
    ok, why = ts.may_act(state(state=word))
    assert ok is may and (may or word in why)
    assert ts.may_act(None)[0] is False


def test_meanwhile_runs_once_per_leave_file():
    left = {"left_at": LEFT_AT}
    assert ts.meanwhile_refusal(left, None) == ""
    assert ts.meanwhile_refusal(left, {"left_at": "2026-12-28T18:00:00Z", "started_at": "x"}) == ""
    said = ts.meanwhile_refusal(left, {"left_at": LEFT_AT, "started_at": "2026-12-29T18:30:00Z"})
    assert "already, at 2026-12-29T18:30:00Z" in said
    assert "no leave file" in ts.meanwhile_refusal(None, None)


def test_an_answer_of_any_status_counts_as_an_act_done_and_only_for_its_own_leave():
    rec = {"left_at": LEFT_AT, "acts": [{"act": "order_accepted", "status": 503}, {"act": "service_off", "status": 200},
                                        {"act": "delegation_withdrawn", "status": None}]}
    assert ts.acts_done(rec, LEFT_AT) == {"order_accepted", "service_off"}
    assert ts.acts_done(rec, "2026-12-28T18:00:00Z") == set()
    assert ts.acts_done(None, LEFT_AT) == set()


def test_a_leave_file_holds_work_while_it_holds_references_and_is_not_marked_ended():
    assert ts.needs_ending({"left_at": LEFT_AT, "refs": {"guild_order": {"order": "o1"}}}) is True
    assert ts.needs_ending({"left_at": LEFT_AT, "refs": {"guild_order": {"order": "o1"}}, "ended_at": "2026-12-30T06:20:00Z"}) is False
    assert ts.needs_ending({"left_at": LEFT_AT, "refs": {}}) is False            # leave died before its first piece: nothing to end
    assert ts.needs_ending({"refs": {"guild_order": {"order": "o1"}}}) is True    # a reference is work, whatever else the file lost
    assert ts.needs_ending(None) is False and ts.needs_ending({}) is False


# -- the rows ----------------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("key", MEASURED)
def test_each_row_is_green_when_it_came_through_once_in_time(key):
    v = judge(key, good(key))
    assert v["verdict"] == ts.GREEN, v


@pytest.mark.parametrize("key", MEASURED)
def test_each_row_is_red_against_a_stand_in_that_loses_the_piece(key):
    within = ts.row_of(key)["within"]
    v = judge(key, good(key, word_a="not there", word_b="not there", through_at=None, absent_at=at(within + 1)))
    assert v["verdict"] == ts.RED and f"{within + 1} s after the doors answered (its limit {within} s)" in v["said"], v


@pytest.mark.parametrize("key", MEASURED)
def test_a_piece_not_there_before_its_limit_is_not_measured_never_red(key):
    within = ts.row_of(key)["within"]
    v = judge(key, good(key, word_a="not there", word_b="not there", through_at=None, absent_at=at(within - 1)))
    assert v["verdict"] == ts.NOT_MEASURED and f"before its limit of {within} s" in v["said"], v


@pytest.mark.parametrize("key", MEASURED)
def test_each_row_is_red_against_a_stand_in_that_does_it_twice(key):
    v = judge(key, good(key, once=False, detail="two rows under the reference on B's ledger"))
    assert v["verdict"] == ts.RED and "not once: two rows" in v["said"], v


@pytest.mark.parametrize("key", MEASURED)
def test_each_row_is_red_against_a_stand_in_that_says_one_thing_on_each_side(key):
    v = judge(key, good(key, word_b="something else"))
    assert v["verdict"] == ts.RED and "different things" in v["said"], v


@pytest.mark.parametrize("key", MEASURED)
def test_a_late_first_look_is_too_late_to_say_never_red(key):
    within = ts.row_of(key)["within"]
    v = judge(key, good(key, took=within + 180))
    assert v["verdict"] == ts.NOT_MEASURED and f"looked {within + 180} s after the doors answered, too late to say" in v["said"], v


@pytest.mark.parametrize("key", MEASURED)
def test_each_row_is_red_when_it_was_seen_missing_after_its_limit(key):
    within = ts.row_of(key)["within"]
    v = judge(key, good(key, took=within + 10, absent_at=at(within + 5)))
    assert v["verdict"] == ts.RED and f"still not there {within + 5} s after the doors answered" in v["said"], v


@pytest.mark.parametrize("key", MEASURED)
def test_the_products_own_time_decides_before_the_look(key):
    within = ts.row_of(key)["within"]
    v = judge(key, good(key, took=within + 600, own_at=at(within - 1)))
    assert v["verdict"] == ts.GREEN and "by its own time" in v["said"], v
    v = judge(key, good(key, took=5, own_at=at(within + 1)))
    assert v["verdict"] == ts.RED and f"by its own time {within + 1} s after the doors answered, more than {within} s" in v["said"], v


@pytest.mark.parametrize("key", [k for k in MEASURED if k in ts.MEANWHILE_ACTS])
def test_a_row_whose_act_while_it_slept_was_not_done_is_not_measured(key):
    missing = ts.MEANWHILE_ACTS[key][-1]
    v = judge(key, good(key), acts=ALL_ACTS - {missing})
    assert v["verdict"] == ts.NOT_MEASURED and missing in v["said"], v
    v = judge(key, good(key), acts=set())
    assert v["verdict"] == ts.NOT_MEASURED and "no meanwhile record" in v["said"], v


@pytest.mark.parametrize("key", [k for k in MEASURED if k not in ts.MEANWHILE_ACTS])
def test_a_row_without_an_act_while_it_slept_needs_no_meanwhile(key):
    assert judge(key, good(key), acts=set())["verdict"] == ts.GREEN


def test_a_row_look_recorded_nothing_for_is_not_measured_never_green():
    v = judge("agent_authorized", None, releases=None)
    assert v["verdict"] == ts.NOT_MEASURED
    v = judge("agent_authorized", {"measured": False, "why": "the token is not in the store"}, releases=None)
    assert v["verdict"] == ts.NOT_MEASURED and v["said"] == "the token is not in the store"


def test_every_row_is_not_measured_without_a_sleep_and_says_why():
    rows = ts.judge_all({k: good(k) for k in ts.ROW_KEYS}, None, why_not="the partner network has not slept since the work was left")
    assert [r["row"] for r in rows] == list(ts.ROW_KEYS)
    nm = [r for r in rows if r["verdict"] == ts.NOT_MEASURED]
    assert [r["row"] for r in nm] == [k for k in ts.ROW_KEYS if ts.part_of(k, ts.SHORT)] and len(nm) == 6
    assert len(rows) - len(nm) == 7
    assert all("has not slept since" in r["said"] for r in nm)
    assert {r["verdict"] for r in rows if r not in nm} == {ts.NOT_PART}


# -- not part of this run ----------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("key, where", [("room_lines", "measured in the operator's evening"), ("delegation", "measured in the operator's evening"),
                                        ("treaty_service", "measured in the long sleep"),
                                        ("payment_lost", "lost answers are measured by the lost-answer run (90-VL)")])
def test_a_row_the_short_run_cannot_measure_is_not_part_of_it_and_names_where_it_is(key, where):
    for seen in (good(key), good(key, word_b="something else"), None):
        v = ts.judge(key, seen, sleep_of(), NOW, ALL_ACTS, ts.SHORT)
        assert v["verdict"] == ts.NOT_PART and where in v["where"] and where in v["said"], v
    assert ts.judge(key, None, None, None, None, ts.SHORT)["verdict"] == ts.NOT_PART
    if ts.row_of(key)["runs"]:
        assert ts.judge(key, good(key), sleep_of(), NOW, ALL_ACTS, ts.row_of(key)["runs"][0])["verdict"] == ts.GREEN


def test_the_lost_answer_is_part_of_no_sleep_run():
    for kind in ts.KINDS:
        assert ts.judge("payment_lost", good("payment_lost"), sleep_of(), NOW, ALL_ACTS, kind)["verdict"] == ts.NOT_PART


def test_the_reason_of_a_row_between_two_roots_is_said():
    for key in ("room_lines", "delegation"):
        assert ts.NO_ACT_BETWEEN_ROOTS in ts.judge(key, None, sleep_of(), NOW, ALL_ACTS, ts.SHORT)["said"]


def test_meanwhile_does_only_the_acts_of_the_rows_its_run_measures():
    assert ts.meanwhile_order(ts.SHORT) == ("payment_pressed", "order_accepted", "milestone_released")
    assert ts.meanwhile_order(ts.LONG) == ("payment_pressed", "order_accepted", "milestone_released", "service_off", "service_off_on")
    assert ts.meanwhile_order(ts.OPERATOR) == ("room_line_written", "delegation_withdrawn")


def test_a_run_of_an_unknown_kind_measures_nothing_and_says_so():
    rows = ts.judge_all({k: good(k) for k in MEASURED}, sleep_of(), NOW, ALL_ACTS, kind="shrot")
    assert {r["verdict"] for r in rows} == {ts.NOT_PART} and all("'shrot' is none of short, long, operator" in r["said"] for r in rows)


# -- a row that waits for a repair -------------------------------------------------------------------------------------------------------
def test_room_lines_waiting_after_a_long_silence_is_open_until_2_7_and_red_after_a_short_one():
    long_sleep = sleep_of()                                        # 11 h 55 min
    assert long_sleep["slept_s"] > ts.ROOM_LINE_SILENCE_S
    waiting = good("room_lines", word_a="waiting", word_b="waiting", absent_at=at(3601))
    v = judge("room_lines", waiting, sleep=long_sleep)
    assert v["verdict"] == ts.OPEN and "until 2.7 is built" in v["said"], v
    short = sleep_of(last_sleep={"stopped_at": "2026-12-30T05:00:00Z"})
    v = judge("room_lines", waiting, sleep=short)
    assert v["verdict"] == ts.RED, v


def test_an_agent_payment_taken_up_is_open_until_2_8_and_red_once_it_is_built(monkeypatch):
    seen = good("agent_taken_up", word_a="went unpaid, both told", word_b="went unpaid, both told", final=True)
    v = judge("agent_taken_up", seen)
    assert v["verdict"] == ts.OPEN and "2.8" in v["said"], v
    monkeypatch.setitem(ts.REPAIRED_IN, "2.8", 692)
    assert judge("agent_taken_up", seen, releases={"A": 692, "B": 692})["verdict"] == ts.RED
    assert judge("agent_taken_up", seen, releases={"A": 692, "B": 691})["verdict"] == ts.OPEN      # one side lacks it


def test_notices_are_green_or_red_since_2_3_came_with_v0690():
    assert ts.REPAIRED_IN["2.3"] == 690
    twice = good("notices", word_a="a notice twice", word_b="a notice twice", final=True, detail="the terms notice of 12-28 twice")
    v = judge("notices", twice)
    assert v["verdict"] == ts.RED and "the terms notice of 12-28 twice" in v["said"], v
    assert judge("notices", good("notices"))["verdict"] == ts.GREEN
    v = judge("notices", twice, releases=None)
    assert v["verdict"] == ts.NOT_MEASURED and "whether 2.3 (V0690) is in is unknown" in v["said"], v


def test_room_lines_take_the_shorter_time_once_2_7_is_built(monkeypatch):
    seen = good("room_lines", took=200)
    assert judge("room_lines", seen)["verdict"] == ts.GREEN
    monkeypatch.setitem(ts.REPAIRED_IN, "2.7", 692)
    v = judge("room_lines", good("room_lines", took=200, absent_at=at(150)), releases={"A": 692, "B": 692})
    assert v["verdict"] == ts.RED and "(its limit 120 s)" in v["said"], v


def test_the_rows_and_their_repairs_agree():
    assert {r["repair"] for r in ts.ROWS if r["repair"]} == set(ts.REPAIRED_IN)
    for r in ts.ROWS:
        assert r["key"] and r["good"] and r["within"] > 0 and set(r["runs"]) <= set(ts.KINDS) and (r["runs"] or r.get("elsewhere"))
        if set(r["runs"]) != set(ts.KINDS):
            assert r.get("elsewhere") or set(r["runs"]) == set(ts.TREATY_RUNS), r["key"]
        if r["repair"]:
            assert r.get("today") and r.get("today_when") in ("always", "slept_over_silence"), r["key"]
    assert sorted(k for k in ts.ROW_KEYS if ts.row_of(k)["meanwhile"]) == sorted(ts.MEANWHILE_ACTS)
    assert len(ts.ROW_KEYS) == 13 and len(set(ts.ROW_KEYS)) == 13
    assert ts.HOST_ROWS == ("sign_in",) and all(ts.row_of(k)["runs"] == (ts.OPERATOR,) for k in ts.HOST_ROWS)


# -- under way while it slept, and a piece's own due time -----------------------------------------------------------------------------
def before_stop(seconds):
    """A time `seconds` before the stop of sleep_of()."""
    return ts.iso(ts.parse_ts(sleep_of()["stopped_at"]) - datetime.timedelta(seconds=seconds))


@pytest.mark.parametrize("key", MEASURED)
def test_a_piece_through_before_the_partner_slept_was_not_under_way(key):
    v = judge(key, good(key, own_at=before_stop(60)))
    assert v["verdict"] == ts.NOT_MEASURED and "through before the partner slept" in v["said"], v
    v = judge(key, good(key, through_at=before_stop(1)))
    assert v["verdict"] == ts.NOT_MEASURED and "through before the partner slept" in v["said"], v


def test_a_piece_due_after_the_doors_counts_from_its_due_time():
    due = at(900)                                                # the authorization ends 15 minutes after the doors
    v = judge("agent_authorized", good("agent_authorized", due_at=due, own_at=at(950)))
    assert v["verdict"] == ts.GREEN and "after the piece was due" in v["said"], v
    v = judge("agent_authorized", good("agent_authorized", due_at=due, own_at=at(900 + 121)))
    assert v["verdict"] == ts.RED and "121 s after the piece was due, more than 120 s" in v["said"], v
    v = judge("agent_authorized", good("agent_authorized", due_at=at(-3600), own_at=at(60)))      # due before the doors: the doors count
    assert v["verdict"] == ts.GREEN and "after the doors answered" in v["said"], v



def test_the_short_rows_words_are_the_ones_the_acts_in_the_registry_answer():
    """agentvault_registry .../federation_suite/treaty/sleep.py makes these pieces and answers these words; its own test pins the same
    list, so a word changed on one side only turns one of the two red."""
    table = {"payment_asleep": (("arrived once",), None), "agent_authorized": (("lapsed, the payer has everything",), None),
         "agent_taken_up": (("paid once",), ("went unpaid, only the payer's side was told", "went unpaid, both told")), "guild_order": (("settled",), None),
         "contract_milestone": (("paid once",), None), "notices": (("no notice twice",), ("a notice twice",))}
    assert {r["key"]: (tuple(r["good"]), tuple(r["today"]) if r.get("today") else None) for r in ts.ROWS if ts.part_of(r["key"], ts.SHORT)} == table
    assert ts.meanwhile_order(ts.SHORT) == ("payment_pressed", "order_accepted", "milestone_released")



def test_a_due_time_before_the_stop_was_not_under_way():
    v = judge("agent_authorized", good("agent_authorized", due_at=before_stop(30), own_at=at(10)))
    assert v["verdict"] == ts.NOT_MEASURED and "through before the partner slept" in v["said"], v


def test_a_piece_through_before_the_stop_is_not_measured_even_in_todays_words():
    today = "went unpaid, only the payer's side was told"
    v = judge("agent_taken_up", good("agent_taken_up", word_a=today, word_b=today, own_at=before_stop(5)), releases=NOW)
    assert v["verdict"] == ts.NOT_MEASURED and "through before the partner slept" in v["said"], v


@pytest.mark.parametrize("word, until", [("went unpaid, only the payer's side was told", "until 2.8, and 92-CN point 7 for the payee's side is built"),
                                         ("went unpaid, both told", "until 2.8 is built")])
def test_each_of_todays_words_names_the_repair_that_ends_it(word, until):
    v = judge("agent_taken_up", good("agent_taken_up", word_a=word, word_b=word), releases=NOW)
    assert v["verdict"] == ts.OPEN and until in v["said"], v


def test_the_operator_rows_words_are_the_ones_the_acts_in_the_registry_and_the_host_answer():
    """The same words as OP_TABLE in the registry's tests (treaty/sleep.py) and treaty_sleep_signin.py."""
    assert {k: (ts.row_of(k)["good"], ts.row_of(k).get("today")) for k in ts.ROW_KEYS if ts.part_of(k, ts.OPERATOR)} == {
        "room_lines": (("there once, in order",), ("waiting",)), "delegation": (("refused at its first use",), None),
        "sign_in": (("signed in again",), None), "first_to_parent": (("arrived once",), None), "first_to_operator": (("arrived once",), None)}
    assert ts.meanwhile_order(ts.OPERATOR) == ("room_line_written", "delegation_withdrawn") and ts.SIGNED_IN == "signed in again"
