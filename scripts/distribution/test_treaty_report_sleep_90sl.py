"""90-SL: the one page (treaty_report.py) states what was under way while the partner slept, from look.json, and what fails the run.

A RED row fails it, and after a real sleep of this leave a NOT MEASURED one too. Without a sleep of this leave (the first run, or none in
between) NOT MEASURED is stated and does not count; OPEN (a repair not built yet, named) never counts; NOT PART OF THIS RUN stands in a
group of its own with the run that measures it and never counts. A run that did not look carries no such section and keeps its exit code.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import treaty_report as tr  # noqa: E402
import treaty_sleep as ts  # noqa: E402

PASSING = [tr.v("console", "row/x/y", tr.WORKS)]


def look(*verdicts, sleep=True, ended=None, why_not="the partner network has not slept since the work was left at 2026-12-29T18:00:00Z"):
    rows = [{"row": k, "left": ts.row_of(k)["left"], "repair": ts.row_of(k)["repair"], "verdict": verdict, "said": f"{verdict} said"}
            for k, verdict in zip(ts.ROW_KEYS, verdicts)]
    return {"left_at": "2026-12-29T18:00:00Z", "why_not": None if sleep else why_not,
            "sleep": {"stopped_at": "2026-12-29T18:05:00Z", "start_at": "2026-12-30T06:00:00Z", "doors_at": "2026-12-30T06:03:00Z",
                      "slept_s": 42900} if sleep else None,
            "meanwhile": {"acts_done": ["room_line_written", "order_accepted"], "ended_because": "'starting' since x: not done: milestone_released"},
            "rows": rows, "ended": ended if ended is not None else {"ended": ["room_lines"]}}


def test_a_red_row_of_the_sleep_fails_the_run():
    assert tr.exit_code(PASSING, {"sleep": look(ts.GREEN, ts.RED)}) == 1
    assert tr.exit_code(PASSING, {"sleep": look(ts.GREEN, ts.OPEN, ts.NOT_PART)}) == 0
    assert tr.exit_code(PASSING, {"sleep": None}) == 0 and tr.exit_code(PASSING) == 0


def test_after_a_real_sleep_a_row_not_measured_fails_the_run_and_without_one_it_does_not():
    assert tr.exit_code(PASSING, {"sleep": look(ts.GREEN, ts.NOT_MEASURED)}) == 1
    assert tr.exit_code(PASSING, {"sleep": look(ts.NOT_MEASURED, ts.NOT_PART, sleep=False)}) == 0
    assert [r["row"] for r in tr.sleep_failing({"sleep": look(ts.GREEN, ts.NOT_MEASURED, ts.RED, ts.OPEN, ts.NOT_PART)})] == \
        [ts.ROW_KEYS[1], ts.ROW_KEYS[2]]


def test_a_row_not_part_of_this_run_stands_apart_with_where_it_is_measured_and_never_counts():
    rows = look(ts.GREEN, ts.GREEN)
    rows["rows"].append({"row": "room_lines", "left": "a room line each way", "verdict": ts.NOT_PART,
                         "said": "no act between two roots (chat is not an act of a treaty); measured in the operator's evening"})
    text = tr.render({"a": "A"}, PASSING, {"sleep": rows})
    assert "not part of this run (1; never counted):" in text
    group = text.split("not part of this run (1; never counted):")[1]
    assert "  - room_lines (a room line each way): no act between two roots" in group and "measured in the operator's evening" in group
    assert "NOT PART" not in text.split("not part of this run (1")[0].split("WHAT WAS UNDER WAY")[1]
    assert text.rstrip().endswith("exit code 0")


def test_the_page_states_the_sleep_the_acts_done_each_row_and_the_counts():
    text = tr.render({"a": "sbx-alpha", "b": "nt261219x91a"}, PASSING, {"sleep": look(ts.GREEN, ts.OPEN, ts.RED, ts.NOT_MEASURED)})
    assert "WHAT WAS UNDER WAY WHILE THE PARTNER SLEPT (90-SL)" in text
    assert "(715 min asleep), the doors answered 2026-12-30T06:03:00Z" in text
    assert "done on sbx-alpha while it slept: room_line_written, order_accepted ('starting' since x: not done: milestone_released)" in text
    assert f"  - RED: {ts.ROW_KEYS[2]} ({ts.row_of(ts.ROW_KEYS[2])['left']}): RED said" in text
    assert "counts: GREEN 1 | OPEN 1 | RED 1 | NOT MEASURED 1 (NOT MEASURED counts: the partner slept after this leave)" in text
    assert "what the leave left under way: ended" in text and text.rstrip().endswith("exit code 1")


def test_no_sleep_and_an_end_that_failed_are_said():
    text = tr.render({"a": "A"}, PASSING, {"sleep": look(*[ts.NOT_MEASURED] * 9, sleep=False, ended={"failed": {"guild_order": "RuntimeError: 502"}})})
    assert "no sleep measured: the partner network has not slept since the work was left" in text
    assert "could NOT be ended: guild_order: RuntimeError: 502 (the next look or leave tries again)" in text
    assert "NOT MEASURED counts" not in text
    assert text.rstrip().endswith("exit code 0")


def test_a_run_that_did_not_look_has_no_sleep_section(tmp_path):
    json.dump({"a": "A", "b": "B"}, open(tmp_path / "meta.json", "w"))
    meta, verdicts, notes = tr.collect(str(tmp_path))
    assert notes["sleep"] is None and "UNDER WAY WHILE THE PARTNER SLEPT" not in tr.render(meta, verdicts, notes)
    json.dump(look(ts.RED), open(tmp_path / "look.json", "w"))
    meta, verdicts, notes = tr.collect(str(tmp_path))
    assert notes["sleep"]["rows"][0]["verdict"] == ts.RED and tr.sleep_failing(notes)
