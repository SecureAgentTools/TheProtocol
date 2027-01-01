# SPDX-License-Identifier: Apache-2.0
"""The keeper's brake, the word it sends when it stops, and a fresh session on request. No session is started."""
import json
import os
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import keeper  # noqa: E402
import keeper_report as report  # noqa: E402
from test_keeper import AGENTS, did, world  # noqa: E402,F401: `world` is the fixture


class Box:
    def __init__(self):
        self.lines, self.word = [], None

    def tell(self, to, text):
        self.lines.append((to, text))

    def closed(self, word):
        self.word = word


def with_box(world):
    world.keeper.box = Box()
    return world.keeper.box


def limits(world, **more):
    world.data["limits"].update(more)
    world.build()


def visit(world, role, by="lyra", answers=0, gap=10, expect_open=True):
    """One call of a closed role; the session writes ANSWERS tokens and is gone."""
    agent = role.split("/")[0]
    world.line(agent, "@write go" if role == "atlas/writer" else f"@{agent} go", by)
    world.step(gap)
    before = len(world.starts())
    world.step()
    if world.state(role) != keeper.OPEN:
        assert not expect_open, world.log()
        return False
    assert expect_open, world.log()
    assert len(world.starts()) == before
    short = world.keeper.data["roles"][role]["id"]
    world.session(short, usage={"new": 1, "written": 1, "read": 1, "answers": answers})
    world.step()
    world.session(short, state="stopped")
    world.step()
    assert world.state(role) == keeper.CLOSED
    return True


def opened(world, role):
    return world.starts().count(role)


# ---- what counts -------------------------------------------------------------------------------------------------

def test_only_a_call_that_opens_a_closed_session_counts(world):
    world.open("compass")
    for _ in range(30):
        world.line("compass", "@compass again", "nova")
    world.step()
    world.step()
    assert world.keeper.data["roles"]["compass"]["idle_openings"] == 1 and len(world.keeper.data["openings"]) == 1
    assert world.starts() == ["compass"] and world.chat.owner_told == []


def test_a_second_try_of_one_start_is_the_same_opening(world):
    world.harness(silent_start=True)
    world.line("compass", "@compass go")
    world.step()
    world.step(keeper.REPORT_WAIT)
    assert opened(world, "compass") == 2 and world.keeper.data["roles"]["compass"]["idle_openings"] == 1
    assert len(world.keeper.data["openings"]) == 1


def test_a_loop_of_two_roles_is_stopped_and_the_others_go_on(world):
    world.data["speaks_as"] = "atlas"
    world.build()
    boxed = with_box(world)
    for _ in range(5):
        visit(world, "compass", by="nova", answers=20_000)      # 20,000 is not yet work
        visit(world, "nova", by="compass", answers=2_000)
    assert opened(world, "compass") == 5 and opened(world, "nova") == 5 and world.chat.owner_told == []
    assert visit(world, "compass", by="nova", expect_open=False) is False
    assert visit(world, "nova", by="compass", expect_open=False) is False
    visit(world, "compass", by="nova", expect_open=False)           # said once
    assert world.chat.owner_told[0] == (
        "Keeper: compass stays closed. It was opened 5 times in a row without work, by nova (5 times). The other sessions go "
        "on. A line of yours in any room, or a new order for it, opens it again.")
    assert len(world.chat.owner_told) == 2 and world.chat.seats_told == ["atlas", "atlas"]
    visit(world, "lyra", by="compass")
    assert opened(world, "lyra") == 1
    # one step before it stopped them, the agent that called heard so, quietly and once for each role
    assert [to for to, _ in boxed.lines] == ["nova", "compass"]
    assert boxed.lines[0][1].startswith("Keeper: compass has now been opened 5 times in a row without work.")


def test_without_a_speaker_the_role_s_own_seat_tells_the_owner(world):
    limits(world, openings_without_work=1)
    visit(world, "compass")
    visit(world, "compass", expect_open=False)
    assert world.chat.seats_told == ["compass"]


def test_a_visit_that_wrote_more_than_the_mark_is_work(world):
    boxed = with_box(world)
    for n in range(12):
        visit(world, "compass", by="nova", answers=20_001, gap=600)      # under the starts of an hour
    assert opened(world, "compass") == 12 and world.chat.owner_told == [] and boxed.lines == []


def test_both_marks_stand_in_the_list(world):
    limits(world, openings_without_work=2, work_above_answers=100)
    visit(world, "compass", answers=101)
    visit(world, "compass", answers=100)
    visit(world, "compass", answers=100)
    visit(world, "compass", expect_open=False)
    assert "opened 2 times in a row" in world.chat.owner_told[0]
    for bad in ("openings_without_work", "openings_a_day", "work_above_answers"):
        world.data["limits"][bad] = 0
        with pytest.raises(keeper.Refused):
            world.build()
        del world.data["limits"][bad]
    world.build()
    assert (world.cfg["openings_without_work"], world.cfg["openings_a_day"], world.cfg["work_above_answers"]) == (5, 40, 20_000)


@pytest.mark.parametrize("before, after, forgiven", [
    ("awarded", "submitted", True),         # handed in
    ("submitted", "settled", True),         # paid
    ("awarded", "cancelled", True),
    (None, "awarded", True),
    ("awarded", "awarded", False),
    (None, "open", False),                  # posted: nothing has moved
])
def test_an_order_that_moves_sets_the_count_back(world, before, after, forgiven):
    limits(world, openings_without_work=1)
    if before:
        world.chat.others["compass"] = {"gwo_ab": before}
    world.step(keeper.ORDERS_EVERY)
    visit(world, "compass")
    assert visit(world, "compass", expect_open=False) is False
    world.chat.others["compass"] = {"gwo_ab": after}
    world.step(keeper.ORDERS_EVERY)
    world.step()
    assert (opened(world, "compass") == 2) is forgiven


def test_a_new_order_opens_a_stopped_role_again(world):
    limits(world, openings_without_work=1)
    world.step(keeper.ORDERS_EVERY)
    visit(world, "atlas/writer", answers=0)
    visit(world, "atlas/writer", expect_open=False)
    world.chat.orders["atlas"] = ["gwo_ab12"]
    world.step(keeper.ORDERS_EVERY)
    world.step()
    assert opened(world, "atlas/writer") == 2
    assert "the Guild order gwo_ab12" in world.harness()["started"][-1]["brief"]


# ---- the owner's line --------------------------------------------------------------------------------------------

def stopped_compass(world, **more):
    limits(world, openings_without_work=1, **more)
    visit(world, "compass")
    visit(world, "compass", expect_open=False)


@pytest.mark.parametrize("who, heard_by, forgiven", [
    ("owner", ["lyra"], True),
    ("owner", [], False),           # the keeper does not read that seat
    ("someone", ["lyra"], False),   # another developer
    ("nova", ["lyra"], False),      # an agent
])
def test_a_line_of_the_owner_sets_everything_back_in_any_room_a_listed_seat_hears(world, who, heard_by, forgiven):
    world.data["owner_heard_by"] = heard_by
    for role in ("lyra",):
        del world.data["roles"][role]           # lyra is the lead here: an agent without a role
    stopped_compass(world)
    world.line("lyra", "how is it going?", who)
    world.step()
    world.step()
    assert (opened(world, "compass") == 2) is forgiven


def test_the_list_refuses_a_seat_or_a_speaker_it_does_not_know(world):
    for key, value in (("owner_heard_by", ["nobody"]), ("owner_heard_by", "lyra"), ("speaks_as", "nobody")):
        world.data[key] = value
        with pytest.raises(keeper.Refused):
            world.build()
        del world.data[key]


def test_the_owner_who_opens_by_hand_sets_it_back(world):
    stopped_compass(world)
    keeper.write_json(os.path.join(world.keeper.folder, "asks", "1.json"), {"do": "open", "role": "compass"})
    world.step()
    world.step()
    assert opened(world, "compass") == 2


# ---- the last limit ----------------------------------------------------------------------------------------------

def test_too_many_openings_in_a_day_without_the_owner_stop_all(world):
    limits(world, openings_a_day=3)
    for role in ("compass", "nova", "lyra"):
        visit(world, role, by="atlas", answers=99_000)      # work does not give the day's openings back
    visit(world, "compass", by="atlas", expect_open=False)
    visit(world, "nova", by="atlas", expect_open=False)
    assert len(world.chat.owner_told) == 1 and world.chat.owner_told[0].startswith(
        "Keeper: no session opens now. There were 3 openings in 24 hours")
    world.line("nova", "go on")             # a line of the owner that names nobody
    world.step()
    world.step()
    assert opened(world, "compass") == 2 and opened(world, "nova") == 2


def test_openings_older_than_a_day_do_not_count(world):
    limits(world, openings_a_day=2)
    visit(world, "compass")
    visit(world, "nova")
    visit(world, "lyra", by="compass", expect_open=False)
    world.step(keeper.DAY)
    world.step()
    assert opened(world, "lyra") == 1


# 30 and 31 December: each start of the keeper's log as (minutes after the first, role, answers of that visit). Which role
# is which does not matter here; None is a visit that had not ended.
NIGHT = [(0, "A", 2693), (3, "B", 113453), (28, "A", 55326), (37, "A", 36351), (52, "C", 105353), (52, "A", 2925),
         (65, "C", 50338), (81, "C", 65948), (105, "C", 57566), (125, "C", 81908), (136, "C", 141561), (151, "B", 69699),
         (185, "D", 1708185), (254, "B", 232922), (254, "C", 1659228), (295, "E", 505500), (439, "B", 215976),
         (518, "E", 465252), (604, "B", 206052), (815, "B", 76401), (966, "B", 244211), (966, "C", 501046),
         (1303, "B", 39251), (1339, "D", None), (1385, "B", None), (1439, "C", None)]


def test_a_night_of_real_work_is_not_stopped(world):
    """Harsher than the night was: no line of the owner and no order that moved is put in."""
    roles = {"A": "compass", "B": "nova", "C": "lyra", "D": "atlas/writer", "E": "orion"}
    start = world.now
    for minute, letter, answers in NIGHT:
        world.now = max(world.now, start + 60 * minute)
        visit(world, roles[letter], by="compass" if roles[letter] != "compass" else "nova", answers=answers or 0)
    assert len(world.starts()) == len(NIGHT) == 26 and world.chat.owner_told == []
    assert not world.events("waits")


def test_the_same_night_without_the_work_is_stopped(world):
    roles = {"A": "compass", "B": "nova", "C": "lyra", "D": "atlas/writer", "E": "orion"}
    start, made = world.now, 0
    for minute, letter, _ in NIGHT:
        world.now = max(world.now, start + 60 * minute)
        role = roles[letter]
        times = opened(world, role)
        made += visit(world, role, by="compass" if role != "compass" else "nova", expect_open=times < 5)
    assert made < len(NIGHT) and len(world.chat.owner_told) == 2     # the two roles with more than five starts


# ---- an old state, the status, the report's word -----------------------------------------------------------------

def test_the_state_of_the_keeper_before_is_taken_over(world):
    folder = Path(world.keeper.folder)
    old = {"roles": {"compass": {"state": "closed", "since": 0, "waiting": [], "starts": []}}, "cursors": {}, "since": {},
           "orders": {"atlas": ["gwo_1"]}, "rings": 19, "told_pause": True, "orders_at": 0}
    (folder / "state.json").write_text(json.dumps(old))
    world.chat.orders["atlas"] = ["gwo_1"]
    world.build()
    world.step()
    visit(world, "compass")
    assert opened(world, "compass") == 1 and world.starts() == ["compass"] and not world.events("failed")


def test_status_shows_each_count_and_since_when_a_role_is_closing(world, capsys):
    short = world.open("compass")
    world.session(short, state="idle")
    world.step()
    world.step(50 * 60)
    assert world.state("compass") == keeper.CLOSING
    closing_since = keeper.stamp(world.now)
    assert keeper.main(["status", "--list", world.cfg["path"]]) == 0
    said = capsys.readouterr().out
    assert f"- compass: closing since {closing_since}, 1 of 5 openings without work" in said
    assert "- nova: closed, 0 of 5 openings without work" in said
    assert "of 40 openings in 24 hours without your line or a moved order" in said
    world.line("compass", "@compass one more", "nova")       # it stays open after all: open since it was opened
    world.step()
    assert world.state("compass") == keeper.OPEN
    assert world.keeper.data["roles"]["compass"]["since"] == world.keeper.data["roles"]["compass"]["opened_at"]


def test_the_report_has_a_word_for_both_stops():
    assert report.held_word(keeper.STOPPED_ROLE) == report.held_word(keeper.STOPPED_ALL) == "rings"


# ---- a ringing line to a closed session --------------------------------------------------------------------------

def test_the_keeper_writes_which_names_are_closed(world):
    boxed = with_box(world)
    world.data["roles"]["nova"]["by_hand"] = ["my-nova"]
    world.build()
    boxed = with_box(world)
    world.step()
    assert boxed.word["may_open"] == ["owner", "own agents"] and {"compass", "nova", "my-nova"} <= set(boxed.word["closed"])
    world.open("compass")
    assert "compass" not in boxed.word["closed"] and boxed.word["pid"] == os.getpid()


# ---- effort ------------------------------------------------------------------------------------------------------

def test_a_role_s_effort_is_handed_to_the_start(world):
    world.data["roles"]["compass"]["effort"] = "high"
    world.build()
    world.open("compass")
    world.open("nova")
    started = {s["KEEPER_ROLE"]: s["env"]["KEEPER_EFFORT"] for s in world.harness()["started"]}
    assert started == {"compass": "high", "nova": ""}
    world.data["roles"]["compass"]["effort"] = "enormous"
    with pytest.raises(keeper.Refused):
        world.build()


@pytest.mark.parametrize("effort", ["", "xhigh"])
def test_claude_codes_start_hands_the_effort_on_and_says_how_to_ask_for_a_fresh_one(tmp_path, monkeypatch, capsys, effort):
    brief = tmp_path / "brief.md"
    brief.write_text("The keeper opened you.\n")
    for k, v in {"KEEPER_BRIEF": str(brief), "KEEPER_NAME": "keeper-nova", "KEEPER_FOLDER": str(tmp_path),
                 "KEEPER_MODEL": "", "KEEPER_EFFORT": effort, "KEEPER_KEPT": str(tmp_path)}.items():
        monkeypatch.setenv(k, v)
    asked = []
    monkeypatch.setattr(keeper.subprocess, "run", lambda argv, **kw: asked.append(argv) or type(
        "R", (), {"returncode": 0, "stdout": "backgrounded: 1a2b3c4d", "stderr": ""})())
    assert keeper.claude("start") == 0
    argv = asked[0]
    assert (argv[argv.index("--effort") + 1] == effort) if effort else "--effort" not in argv
    said = argv[argv.index("--append-system-prompt") + 1]
    assert "keeper.py fresh` once, and end your turn." in said


# ---- a fresh session on request ----------------------------------------------------------------------------------

def ask(world, role, session):
    keeper.write_json(os.path.join(world.keeper.folder, "asks", f"{world.now}.json"), {"do": "fresh", "role": role,
                                                                                        "session": session})


def closed_and_opened_again(world, role="atlas/writer"):
    short = world.keeper.data["roles"][role]["id"]
    world.step()
    world.write_state("next: the order", role)
    for _ in range(3):
        world.step()
    return short


def awarded_while_open(world, answers_at=4_000):
    world.step(keeper.ORDERS_EVERY)
    short = world.open()
    world.session(short, usage={"answers": answers_at})
    world.step()
    world.chat.orders["atlas"] = ["gwo_cd34"]
    world.step(keeper.ORDERS_EVERY)
    assert world.state() == keeper.OPEN and world.starts() == ["atlas/writer"]
    return short


def test_a_session_that_asks_is_closed_when_idle_and_opened_again_with_its_order(world):
    short = awarded_while_open(world)
    world.write_state("I close; a fresh session takes the order")
    ask(world, "atlas/writer", short + "-aaaa-bbbb")
    world.step()
    assert world.state() == keeper.OPEN and world.harness()["stopped"] == []     # it is still at work
    world.session(short, state="idle")
    world.step()
    world.step()                    # its state is new: it is stopped without being asked again
    assert world.harness()["stopped"] == [short] and world.harness()["told"] == []
    world.step()
    world.step()
    assert opened(world, "atlas/writer") == 2 and world.state() == keeper.OPEN
    brief = world.harness()["started"][-1]["brief"]
    assert "you asked for a fresh session" in brief and brief.count("the Guild order gwo_cd34") == 1


def test_a_fresh_one_takes_the_order_it_was_opened_for_and_an_old_state_is_asked_for_again(world):
    world.step(keeper.ORDERS_EVERY)
    world.chat.orders["atlas"] = ["gwo_ef"]
    world.step(keeper.ORDERS_EVERY)
    world.step()
    short = world.keeper.data["roles"]["atlas/writer"]["id"]
    world.write_state("old")
    world.step(keeper.FRESH_STATE + 100)
    ask(world, "atlas/writer", short)
    world.session(short, state="idle", usage={"answers": 500_000})
    world.step()
    world.step()
    assert world.harness()["told"] == [[short, keeper.SAY_STATE]] and world.harness()["stopped"] == []
    world.write_state("new")
    for _ in range(3):
        world.step()
    assert opened(world, "atlas/writer") == 2 and "the Guild order gwo_ef" in world.harness()["started"][-1]["brief"]


def test_a_call_after_the_ask_reaches_the_fresh_one_too(world):
    short = world.open()
    ask(world, "atlas/writer", short)
    world.step()
    world.line("atlas", "@write one more thing")
    world.session(short, state="idle")
    world.write_state("done")
    for _ in range(4):
        world.step()
    brief = world.harness()["started"][-1]["brief"]
    assert opened(world, "atlas/writer") == 2 and "a line from owner" in brief and "you asked for a fresh session" in brief


@pytest.mark.parametrize("role, session", [("atlas/writer", "zzzzzzzz"), ("atlas/writer", ""), ("nova", "s1"),
                                           ("atlas/researcher", "s1")])
def test_only_the_session_of_the_role_may_ask(world, role, session):
    short = world.open()
    ask(world, role, session)
    world.session(short, state="idle")
    world.step()
    world.step()
    assert world.state() == keeper.OPEN and world.events("fresh ignored")


def test_fresh_is_said_by_a_session_for_its_own_role_only(world, monkeypatch, capsys, tmp_path):
    folder = world.keeper.folder
    assert keeper.main(["fresh"]) == 2 and "only a session that the keeper opened" in capsys.readouterr().err
    monkeypatch.setenv("KEEPER_ROLE", "compass")
    monkeypatch.setenv("KEEPER_KEPT", folder)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s1abcdef-0000")
    assert keeper.main(["fresh", "nova"]) == 2 and "its own role only" in capsys.readouterr().err
    assert keeper.main(["fresh"]) == 2 and "no keeper runs" in capsys.readouterr().err
    held = keeper.lock_of(folder)
    running = keeper.lock_of
    monkeypatch.setattr(keeper, "lock_of", lambda f: None)          # as while a keeper holds the lock
    assert keeper.main(["fresh", "compass"]) == 0
    monkeypatch.setattr(keeper, "lock_of", running)
    held.close()
    (asked,) = Path(folder, "asks").glob("*.json")
    assert json.loads(asked.read_text()) == {"do": "fresh", "role": "compass", "session": "s1abcdef"}


# ---- an order awarded to an open session --------------------------------------------------------------------------

def idle_out(world, short):
    world.session(short, state="idle")
    world.write_state("nothing left here")
    world.step()
    world.step(50 * 60)
    assert world.state() == keeper.CLOSING
    for _ in range(6):
        world.step(101)


def test_an_order_an_open_session_did_nothing_on_opens_its_role_again_once(world):
    short = awarded_while_open(world)
    idle_out(world, short)
    assert opened(world, "atlas/writer") == 2 and world.state() == keeper.OPEN
    assert "the Guild order gwo_cd34" in world.harness()["started"][-1]["brief"]
    again = world.keeper.data["roles"]["atlas/writer"]["id"]
    idle_out(world, again)                  # it did nothing again: the order was not awarded while this one was open
    assert opened(world, "atlas/writer") == 2 and world.state() == keeper.CLOSED


@pytest.mark.parametrize("what", ["wrote much", "handed in", "asked to close", "stopped by the owner"])
def test_an_order_does_not_open_it_again(world, what):
    short = awarded_while_open(world)
    if what == "wrote much":
        world.session(short, usage={"answers": 4_000 + 20_001})
        idle_out(world, short)
    elif what == "handed in":
        world.chat.orders["atlas"], world.chat.others["atlas"] = [], {"gwo_cd34": "submitted"}
        idle_out(world, short)
    else:
        world.line("atlas", "@atlas close" if what == "asked to close" else "@atlas stop now")
        world.session(short, state="waiting" if what == "stopped by the owner" else "idle")
        world.write_state("closed")
        for _ in range(6):
            world.step(101)
    assert opened(world, "atlas/writer") == 1 and world.state() == keeper.CLOSED
