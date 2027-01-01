# SPDX-License-Identifier: Apache-2.0
"""The keeper, with a script in place of the harness and lines given by hand. No session is started here."""
import datetime as dt
import json
import os
import shlex
import stat
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import keeper  # noqa: E402

T0 = dt.datetime(2026, 12, 30, 10, 0, tzinfo=dt.timezone.utc).timestamp()
AGENTS = ("atlas", "compass", "nova", "orion", "lyra")


ROOM = "0d9f0b1e-1111-4222-8333-444455556666"


def did(agent):
    return f"did:theprotocol:eu:{agent}"


class Chat:
    """The agents' seats: what lies in their feeds and among their orders, and what the keeper sent."""

    def __init__(self):
        self.feed, self.orders, self.status, self.owner_told, self.down = {}, {}, [], [], False
        self.role_rows = {}             # what each agent's version in force names, or an OSError
        self.others, self.seats_told = {}, []      # orders that are not awarded: {agent: {id: status}}; who sent to the owner

    def lines(self, agent, cursor, since):
        if self.down:
            raise OSError("away")
        return self.feed.pop(agent, []), f"{agent}-cursor"

    def my_orders(self, agent):
        return [(o, "awarded", True) for o in self.orders.get(agent, [])] + \
               [(o, state, True) for o, state in self.others.get(agent, {}).items()]

    def roles(self, agent):
        rows = self.role_rows.get(agent, [])
        if isinstance(rows, Exception):
            raise rows
        return rows

    def status_line(self, agent, text):
        self.status.append((agent, text))

    def tell_owner(self, agent, text):
        self.owner_told.append(text)
        self.seats_told.append(agent)


def the_list(tmp_path):
    fake = f"{shlex.quote(sys.executable)} -I {shlex.quote(str(HERE / 'keeper_fake_harness.py'))}"
    for agent in AGENTS:
        (tmp_path / f"{agent}-state").mkdir(exist_ok=True)
        (tmp_path / f"{agent}-state" / "link.json").write_text(json.dumps({"me": did(agent), "name": agent}))
    for folder in ("w", "r", "c", "n", "l"):
        (tmp_path / "work" / folder).mkdir(parents=True, exist_ok=True)
    return {
        "owner": "developer:1001",
        "agents": {a: {"state": f"{a}-state"} for a in AGENTS},
        "commands": {"harness": {k: f"{fake} {k}" for k in ("start", "list", "stop", "tell")}, "usage": f"{fake} usage"},
        "models": {"large": "the-large-one"},
        "roles": {
            "atlas/writer": {"start": "harness", "folder": "work/w", "opens_on": ["named", "@write", "order"], "model": "large"},
            "atlas/researcher": {"start": "harness", "folder": "work/r", "opens_on": ["@research"]},
            "compass": {"start": "harness", "folder": "work/c", "opens_on": ["named"]},
            "nova": {"start": "harness", "folder": "work/n", "opens_on": ["named"]},
            "orion": {"start": "harness", "folder": "work/c", "opens_on": ["named"]},
            "lyra": {"start": "harness", "folder": "work/l", "opens_on": ["named"]},
        },
        "may_open": ["owner", "own agents"], "may_close": ["owner", "compass"],
        "limits": {"open_at_once": 3, "starts_an_hour_each": 8, "stop_at_usage_percent": 90},
    }


@pytest.fixture
def world(tmp_path, monkeypatch):
    harness_file = tmp_path / "harness.json"
    harness_file.write_text(json.dumps({"sessions": [], "started": [], "stopped": [], "told": [], "usage": 10}))
    monkeypatch.setenv("KEEPER_WORLD", str(harness_file))

    class World:
        now = T0
        chat = Chat()
        seq = 100

        def __init__(self):
            self.tmp = tmp_path
            self.data = the_list(tmp_path)
            self.build()

        def build(self, tell=True):
            """A keeper as it starts: it knows only its list and what it wrote down."""
            if not tell:
                self.data["commands"]["harness"].pop("tell", None)
            path = tmp_path / "list.json"
            path.write_text(json.dumps(self.data, indent=1))
            path.chmod(0o600)
            self.cfg = keeper.load_list(str(path))
            self.keeper = keeper.Keeper(self.cfg, str(tmp_path / "keeper"), self.chat, keeper.Harness(self.cfg),
                                        clock=lambda: self.now)

        def harness(self, **change):
            data = json.loads(harness_file.read_text())
            if change:
                data.update(change)
                harness_file.write_text(json.dumps(data))
            return data

        def session(self, short, **change):
            data = self.harness()
            for s in data["sessions"]:
                if s["id"] == short:
                    s.update(change)
            self.harness(sessions=data["sessions"])

        def line(self, to, body, who="owner"):
            self.seq += 1
            sender = {"owner": ("1001", "developer"), "someone": ("9", "developer"),
                      "stranger": ("did:theprotocol:eu:else", "agent")}.get(who, (did(who), "agent"))
            self.chat.feed.setdefault(to, []).append({"sender_id": sender[0], "sender_ptype": sender[1], "body": body,
                                                      "conversation_id": ROOM, "seq": str(self.seq)})

        def step(self, seconds=10):
            self.now += seconds
            self.keeper.step()

        def state(self, role="atlas/writer"):
            return self.keeper.data["roles"][role]["state"]

        def starts(self):
            return [s["KEEPER_ROLE"] for s in self.harness()["started"]]

        def open(self, role="atlas/writer", who="owner"):
            agent = role.split("/")[0]
            self.line(agent, "@write go" if role == "atlas/writer" else "@research go" if role == "atlas/researcher"
                      else f"@{agent} go", who)
            self.step()
            self.step()
            assert self.state(role) == keeper.OPEN, self.log()
            return self.keeper.data["roles"][role]["id"]

        def write_state(self, text, role="atlas/writer"):
            path = self.cfg["roles"][role]["state_file"]
            with open(path, "w") as f:
                f.write(text)
            os.utime(path, (self.now, self.now))

        def log(self):
            path = tmp_path / "keeper" / "log.jsonl"
            return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []

        def events(self, name):
            return [e for e in self.log() if e["event"] == name]

    return World()


# ---- two lines at once; an agent never runs twice ----------------------------------------------------------------

def test_two_lines_at_once_open_one_session(world):
    world.line("atlas", "@atlas the first", "compass")
    world.line("atlas", "@atlas the second", "owner")
    world.step()
    world.step()
    world.line("atlas", "@atlas a third", "compass")
    world.step()
    assert world.starts() == ["atlas/writer"] and world.state() == keeper.OPEN
    brief = world.harness()["started"][0]["brief"]
    assert f"a line from compass in conversation {ROOM}, seq 101" in brief and "a line from owner" in brief
    assert "the first" not in brief and "the second" not in brief


def test_two_roles_of_one_agent_never_run_together(world):
    world.line("atlas", "@write go")
    world.line("atlas", "@research go")
    world.step()
    world.step()
    assert world.starts() == ["atlas/writer"] and world.state("atlas/researcher") == keeper.CLOSED
    assert any(e["why"] == "its agent runs already" for e in world.events("waits"))


def test_two_roles_of_one_folder_never_run_together(world):
    world.open("compass")
    world.line("orion", "@orion go")
    world.step()
    assert world.starts() == ["compass"]
    assert any(e["why"] == "its folder is taken" for e in world.events("waits"))


def shares(world, *roles):
    """These roles work in compass's folder and the list says that they share it."""
    for role in roles:
        world.data["roles"][role].update(folder="work/c", shares_folder=True)
    world.build()


def test_three_roles_that_share_a_folder_run_in_it_and_one_that_does_not_say_so_waits(world, capsys):
    shares(world, "compass", "nova", "orion")
    world.data["roles"]["lyra"]["folder"] = "work/c"
    world.data["limits"]["open_at_once"] = 5
    world.build()
    for role in ("compass", "nova", "orion"):
        world.open(role)
    world.line("lyra", "@lyra go")
    world.step()
    world.step()
    assert world.starts() == ["compass", "nova", "orion"] and world.state("lyra") == keeper.CLOSED
    assert keeper.main(["status", "--list", str(world.tmp / "list.json")]) == 0
    assert "- lyra: closed, 0 of 5 openings without work, 1 waiting (its folder is taken)" in capsys.readouterr().out


def test_a_role_that_does_not_say_it_shares_keeps_its_folder_against_one_that_does(world):
    shares(world, "orion")                          # compass works in the same folder and does not say it
    world.open("compass")
    world.line("orion", "@orion go")
    world.step()
    world.step()
    assert world.starts() == ["compass"]
    assert any(e["why"] == "its folder is taken" for e in world.events("waits"))


def test_a_shared_folder_is_shared_with_a_role_that_a_person_runs_too(world):
    by_hand(world, "compass", "my-compass")
    shares(world, "compass", "orion")
    window(world, "my-compass#1")
    world.line("orion", "@orion go")
    world.step()
    world.step()
    assert world.starts() == ["orion"]


def test_the_word_for_a_shared_folder_is_true_or_false(world):
    world.data["roles"]["compass"]["shares_folder"] = "false"
    with pytest.raises(keeper.Refused, match="true or false"):
        world.build()


# ---- a restart in every state ------------------------------------------------------------------------------------

def test_a_restart_while_closed_finds_what_runs_before_it_opens(world):
    world.harness(sessions=[{"id": "s9", "name": "keeper-atlas-writer", "state": "idle", "tokens": 10}])
    world.line("atlas", "@atlas go")
    world.step()
    assert world.starts() == [] and world.state() == keeper.OPEN and world.events("found running")


def test_a_restart_while_opening_starts_no_second_session(world):
    world.line("atlas", "@atlas go")
    world.step()
    assert world.state() == keeper.OPENING
    world.build()
    world.line("atlas", "@atlas again")
    world.step()
    assert world.starts() == ["atlas/writer"] and world.state() == keeper.OPEN


def test_a_restart_while_open_starts_no_second_session(world):
    world.open()
    world.build()
    world.line("atlas", "@atlas again")
    world.step()
    assert world.starts() == ["atlas/writer"] and world.state() == keeper.OPEN


def test_a_restart_while_closing_goes_on_closing(world):
    short = world.open()
    world.session(short, state="idle")
    world.line("atlas", "@atlas close", "owner")
    world.step()
    assert world.state() == keeper.CLOSING
    world.build()
    world.line("atlas", "@atlas one more", "compass")
    world.write_state("done: all")
    world.step()
    world.step()
    assert world.harness()["stopped"] == [short] and len(world.events("closed")) == 1
    world.step()                        # a role starts again in the step after the one that closed it, never in it
    assert world.starts() == ["atlas/writer", "atlas/writer"]       # the line that came meanwhile is answered


def test_a_harness_that_cannot_be_asked_opens_nothing(world):
    world.harness(list_fails=True)
    world.line("atlas", "@atlas go")
    world.step()
    world.step()
    assert world.starts() == []
    world.harness(list_fails=False)
    world.step()
    assert world.starts() == ["atlas/writer"]


# ---- a stranger, and a command inside a line ---------------------------------------------------------------------

@pytest.mark.parametrize("who", ["stranger", "someone"])
def test_a_strangers_line_opens_nothing(world, who):
    world.line("atlas", "@atlas go", who)
    world.line("atlas", "@write go", who)
    world.step()
    assert world.starts() == [] and len(world.events("a line opens nothing")) == 2


@pytest.mark.parametrize("who, body", [("owner", "@atlas close; rm -rf /tmp/x && $(reboot) `id` --model other"),
                                       ("compass", "@atlas please close"), ("compass", "@atlas closed, zebra")])
def test_a_command_inside_a_line_starts_nothing_and_reaches_nothing(world, who, body):
    world.line("atlas", body, who)
    world.step()
    world.step()
    assert world.starts() == ["atlas/writer"] and world.state() == keeper.OPEN     # an ordinary line: it only names the agent
    started = world.harness()["started"][0]
    words = [w for w in ("rm -rf", "reboot", "please", "zebra", "other") if w in body]
    said = started["brief"] + json.dumps(started["env"]) + json.dumps(world.log()) + json.dumps(world.keeper.data)
    assert words and not [w for w in words if w in said]


@pytest.mark.parametrize("body", ["@atlas close", "@atlas close.", "@atlas, Close!", "@atlas @compass close"])
def test_the_one_word_close_closes(world, body):
    short = world.open()
    world.session(short, state="idle")
    world.line("atlas", body, "compass")
    world.step()
    world.write_state("done")
    for _ in range(2):
        world.step()
    assert world.harness()["stopped"] == [short] and world.state() == keeper.CLOSED


@pytest.mark.parametrize("body", ["@Atlas (demo) close", "@atlas (demo), Close!", "@Atlas (demo) @The other one close"])
def test_a_name_with_spaces_and_brackets_is_still_a_name_before_close(world, body):
    short = world.open()
    world.session(short, state="idle")
    for agent, name in (("atlas", "Atlas (demo)"), ("compass", "The other one")):
        link = world.tmp / f"{agent}-state" / "link.json"
        link.write_text(json.dumps(dict(json.loads(link.read_text()), name=name)))
    world.build()
    world.line("atlas", body, "compass")
    world.step()
    world.write_state("done")
    for _ in range(2):
        world.step()
    assert world.harness()["stopped"] == [short] and world.state() == keeper.CLOSED and len(world.starts()) == 1


def test_close_from_an_agent_that_is_not_listed_does_nothing(world):
    short = world.open()
    world.session(short, state="idle")
    world.line("atlas", "@atlas close", "nova")
    world.step()
    assert world.state() == keeper.OPEN and world.harness()["stopped"] == [] and world.events("close ignored")


def test_a_role_word_picks_its_role(world):
    world.line("atlas", "@atlas @research look this up")
    world.step()
    assert world.starts() == ["atlas/researcher"]


# ---- a missing state ---------------------------------------------------------------------------------------------

def test_a_missing_state_stands_in_the_log_and_in_the_next_brief(world):
    world.chat.orders["atlas"] = ["gwo_newer"]
    world.step()                        # the first look
    world.chat.orders["atlas"] = ["gwo_newer", "gwo_abc"]       # newest first: an older order, awarded only now
    world.step(61)
    world.step()
    short = world.keeper.data["roles"]["atlas/writer"]["id"]
    world.session(short, state="idle")
    world.step()
    world.step(50 * 60)                 # idle for 50 minutes: it is asked for its state
    assert world.harness()["told"] == [[short, "The keeper closes this session. Write your state now."]]
    world.step(200)
    assert world.harness()["stopped"] == []             # it has five minutes
    world.step(101)
    world.step()
    assert world.state() == keeper.CLOSED
    assert world.events("closed without a state")[0]["order"] == "gwo_abc"
    world.line("atlas", "@atlas go")
    world.step()
    assert "closed without a state. Last order: gwo_abc" in world.harness()["started"][1]["brief"]


def test_the_last_order_of_a_session_no_order_opened_is_the_newest(world):
    world.build(tell=False)
    world.chat.orders["atlas"] = ["gwo_newest", "gwo_oldest"]
    world.step()
    short = world.open()
    world.session(short, state="idle")
    world.line("atlas", "@atlas close")
    world.step()
    world.step()
    assert world.events("closed without a state")[0]["order"] == "gwo_newest"


def test_the_session_is_stopped_as_soon_as_its_state_is_written(world):
    short = world.open()
    world.session(short, state="idle")
    world.line("atlas", "@atlas close")
    world.step()
    assert world.harness()["stopped"] == []
    world.write_state("done: x\nnext: y\n")
    world.step()
    assert world.harness()["stopped"] == [short] and not world.events("closed without a state")
    world.line("atlas", "@atlas go")
    world.step()
    world.step()
    assert "Your last state, written" in world.harness()["started"][1]["brief"]


def test_without_a_tell_command_no_session_is_asked_and_none_is_waited_for(world):
    world.build(tell=False)
    short = world.open()
    world.session(short, state="idle")
    world.line("atlas", "@atlas close")
    world.step()
    assert world.harness()["stopped"] == [short] and world.harness()["told"] == []


def test_a_stop_that_did_nothing_is_sent_again(world):
    world.build(tell=False)
    short = world.open()
    world.session(short, state="idle")
    world.harness(stop_ignored=True)
    world.line("atlas", "@atlas close")
    world.step()
    world.step()
    assert world.harness()["stopped"] == [short]
    world.step(121)
    assert world.harness()["stopped"] == [short, short]


# ---- the limits --------------------------------------------------------------------------------------------------

def test_the_ninth_start_in_an_hour_waits(world):
    world.build(tell=False)
    for _ in range(8):
        short = world.open()
        world.session(short, state="idle")
        world.line("atlas", "@atlas close")
        world.step()
        world.step()
        assert world.state() == keeper.CLOSED
    world.line("atlas", "@atlas go")
    world.step()
    assert len(world.starts()) == 8 and world.events("waits")[-1]["why"] == "starts in this hour"
    world.step(3600)
    assert len(world.starts()) == 9


def test_the_fourth_role_waits_and_a_finished_session_gives_its_place(world):
    world.build(tell=False)
    first = world.open("atlas/writer")
    for role in ("compass", "nova"):
        world.open(role)
    world.line("lyra", "@lyra go")
    world.step()
    assert len(world.starts()) == 3 and world.events("waits")[-1]["why"] == "open at once"
    world.session("s2", state="idle")
    world.write_state("done", "compass")            # compass is not finished: it stays
    world.step()
    assert world.state("compass") == keeper.OPEN
    world.session(first, state="idle")
    world.write_state("finished\n")
    for _ in range(3):
        world.step()
    assert world.state() == keeper.CLOSED and len(world.starts()) == 4


@pytest.mark.parametrize("usage", [90, 99, "none"])
def test_at_the_usage_limit_nothing_opens(world, usage):
    world.harness(usage=usage)
    world.line("atlas", "@atlas go")
    world.step()
    assert world.starts() == []
    world.harness(usage=89)
    world.step()
    assert world.starts() == ["atlas/writer"]


def test_only_between_its_hours(world):
    world.data["roles"]["nova"]["only_between"] = "22:00-06:00"
    world.build()
    world.line("nova", "@nova go")
    world.step()
    assert world.starts() == []
    world.step(12 * 3600)
    assert world.starts() == ["nova"]


# ---- the four states ---------------------------------------------------------------------------------------------

def test_a_session_the_harness_never_names_is_tried_twice_and_then_told(world):
    world.harness(silent_start=True)
    world.line("atlas", "@atlas go")
    world.step()
    world.step(121)
    assert len(world.starts()) == 2 and world.chat.owner_told == []
    world.step(121)
    assert len(world.starts()) == 2 and len(world.chat.owner_told) == 1 and world.state() == keeper.CLOSED


def test_a_session_that_waits_for_a_person_is_told_once_and_nothing_opens_in_its_place(world):
    short = world.open()
    world.session(short, state="waiting", look="claude attach s1")
    world.step()
    world.line("atlas", "@research go")
    world.step(3600)
    assert world.chat.owner_told == ["Keeper: the session of atlas/writer waits for a person. Look in: claude attach s1"]
    assert world.starts() == ["atlas/writer"] and world.state() == keeper.OPEN


@pytest.mark.parametrize("tokens, finished, after, closes", [
    (99_000, True, 600, False),         # finished and small: it stays for the next piece
    (101_000, True, 119, False),
    (101_000, True, 121, True),         # finished and large: two minutes later
    (101_000, False, 600, False),
    (1_000, False, 49 * 60, False),
    (1_000, False, 50 * 60, True),      # idle
    (181_000, False, 10, True),         # too large at the end of a turn
])
def test_what_closes_an_idle_session(world, tokens, finished, after, closes):
    world.build(tell=False)
    short = world.open()
    if finished:
        world.write_state("Finished: all of it\n")
    world.session(short, state="idle", tokens=tokens)
    world.step()
    world.step(after)
    assert (world.harness()["stopped"] == [short]) is closes


def test_an_open_window_keeps_a_session(world):
    short = world.open()
    world.session(short, state="idle", tokens=500_000, window_open=True)
    world.line("atlas", "@atlas close")
    world.step()
    world.step(7200)
    assert world.harness()["stopped"] == []


def test_a_long_turn_is_told_once_and_opened_again(world):
    short = world.open()
    world.session(short, tokens=221_000)
    world.step()
    world.step()
    assert world.harness()["told"] == [[short, "Finish the step you are in and write your state: this session has grown large."]]
    world.write_state("next: the second half")
    world.session(short, state="idle")
    for _ in range(4):
        world.step()
    assert world.harness()["stopped"] == [short] and world.starts() == ["atlas/writer", "atlas/writer"]
    assert "had grown long" in world.harness()["started"][1]["brief"]


def test_a_line_to_a_finished_session_that_is_closing_keeps_it(world):
    short = world.open()
    world.session(short, state="idle")
    world.step()
    world.step(50 * 60)
    assert world.state() == keeper.CLOSING
    world.line("atlas", "@atlas one more")
    world.step()
    world.step()
    assert world.state() == keeper.OPEN and world.harness()["stopped"] == []


def test_an_awarded_order_opens_its_role_once(world):
    world.chat.orders["atlas"] = ["gwo_old"]         # awarded before the keeper's first look: it opens nothing
    world.step(61)
    assert world.starts() == [] and world.events("orders awarded before")[0]["orders"] == ["gwo_old"]
    world.build()                                    # and it stays known over a restart
    world.chat.orders["atlas"] = ["gwo_1", "gwo_old"]
    world.step(61)
    world.step()
    assert world.starts() == ["atlas/writer"] and "the Guild order gwo_1" in world.harness()["started"][0]["brief"]
    assert "gwo_old" not in world.harness()["started"][0]["brief"]
    assert world.chat.status == [("atlas", "open as atlas/writer: gwo_1")]
    world.session("s1", state="stopped")
    world.step(61)
    world.step(61)
    assert world.starts() == ["atlas/writer"] and world.state() == keeper.CLOSED


def test_lines_the_network_held_back_are_read_later(world):
    world.chat.down = True
    world.line("atlas", "@atlas go")
    world.step()
    assert world.starts() == [] and world.events("failed")
    world.chat.down = False
    world.step()
    assert world.starts() == ["atlas/writer"]


def test_the_same_failure_stands_once_in_ten_minutes(world):
    world.chat.down = True
    for _ in range(30):
        world.step()
    assert len(world.events("failed")) == len(AGENTS)
    world.step(400)
    assert len(world.events("failed")) == 2 * len(AGENTS)


def test_the_log_says_who_how_long_and_the_usage_in_four_parts(world):
    world.build(tell=False)
    short = world.open(who="compass")
    world.session(short, state="idle")
    world.line("atlas", "@atlas close")
    world.step(100)
    world.step()
    start, closed = world.events("start")[0], world.events("closed")[0]
    assert start["by"] == ["compass"] and start["model"] == "the-large-one"
    assert closed["why"] == "asked" and closed["seconds"] >= 100
    assert closed["usage"] == {"new": 1, "written": 2, "read": 3, "answers": 4}


# ---- a role that the owner runs by hand is never started a second time ------------------------------------------

def by_hand(world, role="compass", name="my-compass"):
    world.data["roles"][role]["by_hand"] = [name]
    world.build(tell=True)


def window(world, *names):
    """The windows that are open now, as the harness lists them; the keeper's own sessions stay."""
    own = [s for s in world.harness()["sessions"] if s.get("name", "").startswith("keeper-")]
    world.harness(sessions=own + [{"name": n, "state": "idle"} for n in names])


@pytest.mark.parametrize("listed", ["my-compass", "my-compass#1"])
def test_a_line_for_a_role_that_runs_by_hand_opens_nothing_until_its_window_is_closed(world, listed):
    by_hand(world)
    window(world, listed)
    world.line("compass", "@compass go")        # in the keeper's first look at the window already
    world.step()
    world.line("compass", "@compass again")
    world.step()
    world.step(3600)
    assert world.starts() == [] and world.state("compass") == keeper.OPEN
    assert world.keeper.data["roles"]["compass"]["waiting"] == [] and world.events("runs by hand")[0]["name"] == listed
    world.build()                               # a restart sees it again before it opens anything
    world.line("compass", "@compass and again")
    world.step()
    assert world.starts() == []
    window(world)
    world.step()
    assert world.starts() == [] and world.state("compass") == keeper.CLOSED       # old lines open nothing
    world.line("compass", "@compass now")
    world.step()
    assert world.starts() == ["compass"]


def test_another_name_is_not_the_role(world):
    by_hand(world)
    window(world, "my-compass-sz#1", "my-compasses", "compass")
    world.line("compass", "@compass go")
    world.step()
    assert world.starts() == ["compass"]


def test_a_role_by_hand_holds_its_agent_and_its_folder(world):
    by_hand(world, "atlas/writer", "my-atlas")
    by_hand(world, "compass", "my-compass")
    window(world, "my-atlas#1", "my-compass#2")
    world.line("atlas", "@research go")
    world.line("orion", "@orion go")            # orion works in compass's folder
    world.step()
    world.step()
    assert world.starts() == []
    assert sorted(e["why"] for e in world.events("waits")) == ["its agent runs already", "its folder is taken"]


def test_a_session_by_hand_is_never_closed_or_told_anything(world):
    by_hand(world)
    window(world, "my-compass")
    world.step()
    world.line("compass", "@compass close")
    world.step()
    assert keeper.main(["close", "compass", "--list", str(world.tmp / "list.json")]) in (0, 2)
    world.write_state("finished", "compass")
    world.step()
    world.step(7200)
    assert world.harness()["stopped"] == [] and world.harness()["told"] == [] and world.state("compass") == keeper.OPEN
    assert world.events("close ignored")[0]["why"] == "it runs by hand as my-compass"
    assert not world.events("closing") and not world.chat.status


def test_a_window_opened_while_a_start_is_on_its_way_stops_the_second_try(world):
    by_hand(world)
    world.harness(silent_start=True)
    world.line("compass", "@compass go")
    world.step()
    assert world.state("compass") == keeper.OPENING
    window(world, "my-compass#1")
    world.step(200)
    world.step(200)
    assert world.starts() == ["compass"] and world.state("compass") == keeper.OPEN


def test_the_keeper_opens_nothing_in_the_step_in_which_its_own_session_ends_beside_a_window(world):
    by_hand(world, "atlas/writer", "my-atlas")
    short = world.open()
    world.session(short, tokens=221_000)
    world.step()                                # a long turn: it will want to open again
    world.write_state("next: more")
    world.session(short, state="idle")
    world.line("atlas", "@research go")         # another role of the same agent waits for the place
    world.step()                                # it is stopped; the next step finds it gone
    assert world.harness()["stopped"] == [short] and world.state() == keeper.CLOSING
    window(world, "my-atlas#1")
    world.step()
    assert world.starts() == ["atlas/writer"]
    assert [e["why"] for e in world.events("waits") if e["role"] == "atlas/writer"] == ["it runs by hand"]
    world.step()
    world.step()
    assert world.starts() == ["atlas/writer"] and world.state() == keeper.OPEN


def test_a_role_that_runs_twice_is_told_to_the_owner_once(world):
    by_hand(world)
    world.open("compass")
    window(world, "my-compass#1")
    world.step()
    world.step()
    assert world.chat.owner_told == ["Keeper: compass runs twice: the keeper's session and my-compass#1 by hand. Close one of them."]
    assert world.starts() == ["compass"] and world.harness()["stopped"] == []


# ---- the role's own text, the form of what comes from the registry, and the pauses -------------------------------

def test_the_brief_names_the_roles_own_file_first(world):
    (world.tmp / "work" / "c" / "ROLE.md").write_text("rules")
    world.data["roles"]["compass"]["role_file"] = "work/c/ROLE.md"
    world.build()
    world.open("compass")
    brief = world.harness()["started"][0]["brief"].splitlines()
    assert brief[1] == f"Your rules stand in {world.tmp / 'work' / 'c' / 'ROLE.md'}. Read that file first."


def test_what_has_not_the_form_stays_out_of_the_brief(world):
    world.step()                                # the first look at the orders
    world.chat.feed["atlas"] = [{"sender_id": "1001", "sender_ptype": "developer", "body": "@atlas go",
                                 "conversation_id": "x; reboot now", "seq": "12 --model other"}]
    world.chat.orders["atlas"] = ["gwo_1; curl evil"]
    world.step(61)
    world.step(61)
    world.step(61)
    brief = world.harness()["started"][0]["brief"]
    assert "- a line from owner (" in brief and "- a Guild order, awarded to you" in brief
    said = brief + json.dumps(world.harness()["started"][0]["env"]) + json.dumps(world.chat.status)
    assert not [w for w in ("reboot", "curl", "evil", "other") if w in said]
    assert sorted(e["field"] for e in world.events("left out of the brief")) == ["order", "room, seq"]


def test_quiet_when_nothing_happens(world):
    world.build(tell=False)
    assert world.keeper.pause() == 30
    world.line("atlas", "@atlas go")
    world.step()
    assert world.state() == keeper.OPENING and world.keeper.pause() == 10
    world.step()
    assert world.state() == keeper.OPEN and world.keeper.pause() == 30
    world.line("atlas", "@atlas again")          # the open role hears it itself: nothing waits
    world.step()
    assert world.keeper.pause() == 30
    world.session("s1", state="idle")
    world.line("atlas", "@atlas close")
    world.step()
    assert world.state() == keeper.CLOSING and world.keeper.pause() == 10


def test_a_role_that_waits_keeps_the_short_step(world):
    world.harness(usage=99)
    world.line("orion", "@orion go")
    world.step()
    assert world.starts() == [] and world.keeper.pause() == 10


# ---- the list ----------------------------------------------------------------------------------------------------

def load(tmp_path, data=None, text=None, mode=0o600):
    path = tmp_path / "list.json"
    path.write_text(text if text is not None else json.dumps(data, indent=1))
    path.chmod(mode)
    return keeper.load_list(str(path))


@pytest.mark.parametrize("change, word, needle", [
    (lambda d: d["roles"]["compass"].update(idle_minuts=5), "idle_minuts", '"idle_minuts"'),
    (lambda d: d["roles"]["nova"].update(folder="work/none"), "is no folder", '"work/none"'),
    (lambda d: d["roles"]["atlas/researcher"].update(opens_on=["named"]), "opens two roles", '"named"'),
    (lambda d: d["roles"]["compass"].update(start="runner"), "no set of commands", '"runner"'),
    (lambda d: d["roles"]["compass"].update(model="tiny"), "no model", '"tiny"'),
    (lambda d: d["roles"]["compass"].update(only_between="late"), "HH:MM", '"late"'),
    (lambda d: d["roles"]["compass"].update(close_above_tokens={"finished": "many"}), "whole number", '"many"'),
    (lambda d: d["may_close"].append("nobody"), "nobody", '"nobody"'),
    (lambda d: d["agents"]["orion"].update(state="work"), "no folder of a chat client", '"work"'),
    (lambda d: d["commands"].pop("usage"), "commands.usage", '"stop_at_usage_percent"'),
    (lambda d: d.update(owner="me"), "developer:<number>", '"owner"'),
    (lambda d: d["roles"]["nova"].update(role_file="work/none.md"), "is no file", '"work/none.md"'),
    (lambda d: d["roles"]["nova"].update(by_hand="my-nova"), "a list of the names", '"by_hand"'),
    (lambda d: d["roles"]["nova"].update(by_hand=["keeper-nova"]), "the keeper's own", '"keeper-nova"'),
])
def test_a_wrong_list_is_refused_with_its_line(tmp_path, change, word, needle):
    data = the_list(tmp_path)
    change(data)
    lines = json.dumps(data, indent=1).splitlines()
    with pytest.raises(keeper.Refused) as refused:
        load(tmp_path, data)
    number = int(str(refused.value).split(" line ")[1].split(":")[0])
    assert word in str(refused.value)
    assert needle in lines[number - 1] or needle in lines[number - 2] or needle in lines[number]


def test_a_list_that_is_no_json_or_that_others_write_is_refused(tmp_path):
    with pytest.raises(keeper.Refused, match="line 2"):
        load(tmp_path, text='{"owner": "developer:1001",\n "agents": {,}}')
    with pytest.raises(keeper.Refused, match="only the owner writes"):
        load(tmp_path, the_list(tmp_path), mode=0o622)
    assert load(tmp_path, the_list(tmp_path))["roles"]["compass"]["idle"] == 3000


# ---- the command line, and Claude Code's answers -----------------------------------------------------------------

def test_open_close_status_and_end_go_to_the_running_keeper(world, capsys):
    path = str(world.tmp / "list.json")
    assert keeper.main(["check", "--list", path]) == 0
    assert keeper.main(["open", "nova", "--list", path]) == 2 and "no keeper runs" in capsys.readouterr().err
    held = keeper.lock_of(str(world.tmp / "keeper"))
    assert keeper.main(["open", "nova", "--list", path]) == 0
    world.step()
    world.step()
    assert world.starts() == ["nova"]
    assert keeper.main(["status", "--list", path]) == 0
    assert "- nova: open since" in capsys.readouterr().out
    assert keeper.main(["end", "--list", path]) == 0
    world.step()
    held.close()
    assert world.keeper.ended and world.harness()["stopped"] == []


def answer(mid, new, answers):
    return json.dumps({"message": {"id": mid, "usage": {"input_tokens": new, "cache_creation_input_tokens": 10,
                                                         "cache_read_input_tokens": 100, "output_tokens": answers}}}) + "\n"


def test_claude_codes_list_and_record_are_read_as_the_keeper_wants_them(tmp_path):
    record, helper = tmp_path / "s.jsonl", tmp_path / "agent-1.jsonl"
    record.write_text('{"type": "user", "message": {"role": "user"}}\n' + answer("a", 1, 5) + answer("a", 1, 5)
                      + answer("b", 2, 7) + 'not json "usage"\n')
    helper.write_text(answer("h", 1000, 1))
    kept = {}
    entry = keeper.claude_entry({"id": "ab12cd34", "name": "keeper-nova", "status": "idle", "state": None}, [str(record)],
                                set(), kept, [str(helper)])
    assert entry["usage"] == {"new": 1003, "written": 30, "read": 300, "answers": 13}
    assert entry["tokens"] == 119               # the session's own last answer, not its helper's
    assert entry["state"] == "idle" and not entry["window_open"]
    states = [keeper.claude_entry(dict({"id": "x"}, **s), [], {"x"}, {})["state"] for s in (
        {"status": "busy"}, {"status": "idle"}, {"pid": 7, "status": None},
        {"status": None, "state": None}, {"status": None, "state": "blocked"})]       # the last: a dead one, as they are listed
    assert states == ["working", "idle", "working", "stopped", "stopped"]


@pytest.mark.parametrize("said, state", [
    ({"status": "idle", "state": "blocked"}, "idle"),           # what a session says when its turn has ended
    ({"status": "busy", "state": "blocked"}, "working"),
    ({"status": "waiting", "waitingFor": "permission prompt"}, "waiting"),
    ({"status": "waiting"}, "waiting"),
    ({"status": "idle", "waitingFor": "input needed"}, "waiting"),
    ({"status": "idle", "waitingFor": None, "state": "done"}, "idle"),
])
def test_only_a_persons_turn_is_waiting(said, state):
    assert keeper.claude_entry(dict({"id": "x", "pid": 7}, **said), [], set(), {})["state"] == state


@pytest.mark.parametrize("start", [
    "python3 -I /srv/keeper.py claude start", 'python3 -I "/srv/a place/keeper.py" claude start',
])
def test_an_idle_time_of_an_hour_is_refused_for_claude_code(tmp_path, start):
    data = the_list(tmp_path)
    data["commands"]["claude"] = {"start": start, "list": "l", "stop": "s"}
    data["roles"]["nova"].update(start="claude", idle_minutes=59)
    assert load(tmp_path, data)["roles"]["nova"]["idle"] == 59 * 60
    for minutes in (60, 1440):
        data["roles"]["nova"]["idle_minutes"] = minutes
        lines = json.dumps(data, indent=1).splitlines()
        with pytest.raises(keeper.Refused, match="stops an idle background session after 60 minutes") as refused:
            load(tmp_path, data)
        number = int(str(refused.value).split(" line ")[1].split(":")[0])
        assert f'"idle_minutes": {minutes}' in lines[number - 1]


def test_an_idle_time_of_an_hour_stays_for_another_harness(tmp_path):
    data = the_list(tmp_path)
    data["roles"]["nova"]["idle_minutes"] = 240
    assert load(tmp_path, data)["roles"]["nova"]["idle"] == 240 * 60


def test_a_record_is_read_from_where_the_last_look_ended(tmp_path):
    record = tmp_path / "s.jsonl"
    half = answer("c", 4, 9)
    record.write_text(answer("a", 1, 5) + answer("b", 2, 7) + half[:20])
    kept = keeper.read_record(str(record), None)
    assert kept["usage"] == [3, 20, 200, 12] and kept["at"] == len(answer("a", 1, 5) + answer("b", 2, 7))
    # what was read is never read again: the first line is overwritten in place, and nothing changes by it
    with open(record, "r+") as f:
        f.write(answer("z", 9, 9)[:-1])
    with open(record, "a") as f:
        f.write(half[20:] + answer("c", 4, 11))         # the same answer again, with its later usage
    kept = keeper.read_record(str(record), json.loads(json.dumps(kept)))
    assert kept["usage"] == [7, 30, 300, 23] and kept["tokens"] == 4 + 10 + 100 + 11
    record.write_text(answer("d", 1, 1))                # a shorter record is another one: from its start
    assert keeper.read_record(str(record), kept)["usage"] == [1, 10, 100, 1]


def test_the_list_command_keeps_its_place_in_the_keepers_folder(tmp_path, monkeypatch, capsys):
    project = tmp_path / ".claude" / "projects" / "-p"
    (project / "sid-1" / "subagents").mkdir(parents=True)
    (project / "sid-1.jsonl").write_text(answer("a", 1, 5))
    (project / "sid-1" / "subagents" / "agent-1.jsonl").write_text(answer("h", 2, 1))
    listed = [{"id": "ab12", "name": "keeper-nova", "sessionId": "sid-1", "status": "busy"},
              {"id": "cd34", "name": "somebody else", "sessionId": "sid-2", "status": "idle"}]
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("KEEPER_KEPT", str(tmp_path))
    monkeypatch.setattr(keeper.subprocess, "run", lambda argv, **kw: type("R", (), {"returncode": 0, "stdout": json.dumps(listed)})())
    for _ in range(2):
        assert keeper.claude("list") == 0
        out = json.loads(capsys.readouterr().out)
        assert [e["name"] for e in out] == ["keeper-nova", "somebody else"]      # every name: a role may run by hand
        assert out[0]["usage"]["new"] == 3 and out[0]["tokens"] == 116 and out[1]["tokens"] == 0     # not read
    kept = json.loads((tmp_path / "claude_read.json").read_text())
    assert sorted(os.path.basename(k) for k in kept) == ["agent-1.jsonl", "sid-1.jsonl"]


# ---- the ear: a sentence into a Claude Code session --------------------------------------------------------------

def test_without_an_ear_tell_fails_and_nothing_is_left(tmp_path, monkeypatch):
    (tmp_path / "tell").mkdir()
    monkeypatch.setenv("KEEPER_KEPT", str(tmp_path))
    monkeypatch.setenv("KEEPER_NAME", "keeper-nova")
    monkeypatch.setenv("KEEPER_TEXT", keeper.SAY_STATE)
    assert keeper.claude("tell") == 1
    (tmp_path / "tell" / "keeper-nova.lock").write_text("")         # an ear that has ended leaves its lock file
    assert keeper.claude("tell") == 1
    assert not list((tmp_path / "tell").glob("*.txt"))


def test_the_ear_hands_on_the_keepers_two_sentences_and_no_other(tmp_path, monkeypatch):
    (tmp_path / "tell").mkdir()
    prefix = str(tmp_path / "tell" / "keeper-nova")
    Path(prefix + ".1.txt").write_text(keeper.SAY_STATE)            # left from an earlier session: never handed on
    monkeypatch.setenv("KEEPER_KEPT", str(tmp_path))
    monkeypatch.setenv("KEEPER_NAME", "keeper-nova")
    rung, turns, told = [], [], []

    def pause(seconds):
        turns.append(seconds)
        if len(turns) == 1:
            assert keeper.listening(prefix)
            assert keeper.hear(prefix, rung.append, lambda: pytest.fail("a second ear runs"), pause) == 0
            for text in (keeper.SAY_STATE, "rm -rf / now", keeper.SAY_LONG):
                monkeypatch.setenv("KEEPER_TEXT", text)
                told.append(keeper.claude("tell"))

    assert keeper.hear(prefix, rung.append, lambda: len(turns) < 3, pause) == 0
    assert told == [0, 0, 0] and rung == [keeper.SAY_STATE, keeper.SAY_LONG]
    assert not list((tmp_path / "tell").glob("*.txt")) and not keeper.listening(prefix)


def test_claude_codes_start_gives_the_brief_and_asks_for_the_ear(tmp_path, monkeypatch, capsys):
    brief = tmp_path / "brief.md"
    brief.write_text("The keeper opened you as the role nova.\n")
    for key, value in (("KEEPER_BRIEF", str(brief)), ("KEEPER_NAME", "keeper-nova"), ("KEEPER_FOLDER", str(tmp_path)),
                       ("KEEPER_MODEL", "the-large-one"), ("KEEPER_KEPT", str(tmp_path / "keeper"))):
        monkeypatch.setenv(key, value)
    ran = []

    def fake(argv, **kw):
        ran.append((argv, kw))
        return type("R", (), {"returncode": 0, "stdout": "backgrounded \u00b7 1a2b3c4d \u00b7 keeper-nova\n", "stderr": ""})()

    monkeypatch.setattr(keeper.subprocess, "run", fake)
    assert keeper.claude("start") == 0 and capsys.readouterr().out.strip() == "1a2b3c4d"
    argv, kw = ran[0]
    assert argv[:4] == ["claude", "--bg", "--name", "keeper-nova"] and argv[-3:-1] == ["--model", "the-large-one"]
    given = argv[argv.index("--append-system-prompt") + 1]
    assert given.startswith("The keeper opened you") and f"claude hear {tmp_path / 'keeper' / 'tell' / 'keeper-nova'}" in given
    assert kw["cwd"] == str(tmp_path) and (tmp_path / "keeper" / "tell").is_dir()


def test_the_ear_starts_only_from_a_sessions_own_shell(tmp_path, monkeypatch, capsys):
    for key in ("CLAUDE_PID", "CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN"):
        monkeypatch.delenv(key, raising=False)
    assert keeper.main(["claude", "hear", str(tmp_path / "x")]) == 1 and "own shell" in capsys.readouterr().err
    assert not list(tmp_path.iterdir())


# ---- a close takes back every call that waits -----------------------------------------------------------------------

def large_and_called(world):
    """A role that is closing for its size, asked for its state, with a call that came meanwhile."""
    short = world.open()
    world.session(short, tokens=221_000)
    world.step()
    world.session(short, state="idle")
    world.step()
    world.line("atlas", "@atlas one more")
    world.step()
    assert world.state() == keeper.CLOSING and world.keeper.data["roles"]["atlas/writer"]["waiting"]
    return short


def run_out(world):
    """The state is never written here: the keeper waits its five minutes, stops, and sees the end."""
    for _ in range(6):
        world.step(101)


def test_a_call_while_a_large_role_closes_opens_it_again(world):
    large_and_called(world)
    run_out(world)
    assert world.starts() == ["atlas/writer", "atlas/writer"]


def test_close_takes_back_the_call_and_the_reopening_of_a_closing_role(world):
    short = large_and_called(world)
    world.line("atlas", "@atlas close")
    world.step()
    run_out(world)
    assert world.harness()["stopped"] == [short] and world.state() == keeper.CLOSED
    assert world.starts() == ["atlas/writer"]


@pytest.mark.parametrize("gap", [10, 0])        # in a later step, and in the step in which the close is read
def test_a_call_after_the_close_still_opens(world, gap):
    short = world.open()
    world.session(short, state="idle")
    world.line("atlas", "@atlas close")
    if gap:
        world.step(gap)
    world.line("atlas", "@atlas and this")
    run_out(world)
    assert world.harness()["stopped"] == [short] and world.starts() == ["atlas/writer", "atlas/writer"]


def test_a_call_after_the_close_of_a_role_that_was_idle_long_is_not_lost(world):
    short = world.open()
    world.session(short, state="idle")
    world.step()
    world.step(50 * 60)                     # closing for idle: a call alone would keep it open
    assert world.state() == keeper.CLOSING
    world.line("atlas", "@atlas close")
    world.step()
    world.line("atlas", "@atlas one more")
    run_out(world)
    assert world.harness()["stopped"] == [short] and world.starts() == ["atlas/writer", "atlas/writer"]


def test_close_on_a_role_that_is_opening_takes_the_call_and_no_second_start_follows(world):
    world.harness(silent_start=True)              # the start is never reported
    world.line("atlas", "@atlas go")
    world.step()
    assert world.state() == keeper.OPENING
    world.line("atlas", "@atlas close")
    world.step()
    for _ in range(3):
        world.step(keeper.REPORT_WAIT)
    assert world.starts() == ["atlas/writer"] and world.state() == keeper.CLOSED
    assert world.events("not started again") and not world.chat.owner_told


def test_a_session_that_reports_after_its_close_was_asked_is_closed(world):
    world.harness(silent_start=True)
    world.line("atlas", "@atlas go")
    world.step()
    world.line("atlas", "@atlas close")
    world.step()
    world.harness(sessions=[{"id": "late1", "name": world.cfg["roles"]["atlas/writer"]["name"],
                                           "state": "idle", "tokens": 1000, "window_open": False}])
    run_out(world)
    assert world.harness()["stopped"] == ["late1"] and world.starts() == ["atlas/writer"]
    assert world.chat.status[0] == ("atlas", "open as atlas/writer: a close was asked")


# ---- model and effort from the agent's version --------------------------------------------------------------------

def test_a_role_of_the_version_gives_its_model_and_effort_and_the_brief_names_it(world):
    world.chat.role_rows["atlas"] = [{"role": "researcher", "model": "large", "effort": "low"}, {"role": "writer", "effort": "high"}]
    world.line("atlas", "@research go")
    world.step()
    started = world.harness()["started"][-1]
    assert started["env"]["KEEPER_MODEL"] == "the-large-one" and started["env"]["KEEPER_EFFORT"] == "low"
    assert "Your role in your memory is researcher" in started["brief"]


@pytest.mark.parametrize("rows", [
    [],                                                                        # no memory, or no roles in the version
    [{"role": "writer", "model": "huge", "effort": "very"}],                   # a model the list does not hold
    [{"role": "painter", "model": "large", "effort": "max"}],                  # another role's
    OSError("away"),
    RuntimeError("agent token refused"),
])
def test_without_the_versions_word_the_list_decides(world, rows):
    world.chat.role_rows["atlas"] = rows
    world.line("atlas", "@atlas go")
    world.step()
    env = world.harness()["started"][-1]["env"]
    assert env["KEEPER_MODEL"] == "the-large-one" and env["KEEPER_EFFORT"] == ""


def test_claude_codes_start_takes_the_effort(tmp_path, monkeypatch, capsys):
    brief = tmp_path / "brief.md"
    brief.write_text("x\n")
    for key, value in (("KEEPER_BRIEF", str(brief)), ("KEEPER_NAME", "keeper-nova"), ("KEEPER_FOLDER", str(tmp_path)),
                       ("KEEPER_MODEL", ""), ("KEEPER_EFFORT", "low"), ("KEEPER_KEPT", str(tmp_path / "keeper"))):
        monkeypatch.setenv(key, value)
    ran = []

    def fake(argv, **kw):
        ran.append(argv)
        return type("R", (), {"returncode": 0, "stdout": "backgrounded \u00b7 1a2b3c4d\n", "stderr": ""})()

    monkeypatch.setattr(keeper.subprocess, "run", fake)
    assert keeper.claude("start") == 0
    assert ran[0][ran[0].index("--effort") + 1] == "low" and "--model" not in ran[0]


def test_owner_names_the_account_that_made_the_signed_in_agent(tmp_path, monkeypatch, capsys):
    asked = []

    class Link:
        def __init__(self, state, base):
            asked.append(state)

        def http(self, method, path):
            asked.append((method, path))
            return answer

    monkeypatch.setattr(keeper, "CLIENT", type("C", (), {"Link": Link}))
    answer = (200, {"creator_developer_id": 677, "did": "did:theprotocol:a"}, {})
    (tmp_path / "link.json").write_text(json.dumps({"me": "did:theprotocol:a", "name": "atlas"}))
    assert keeper.main(["owner", str(tmp_path)]) == 0
    assert capsys.readouterr().out == "developer:677\n"
    assert asked == [str(tmp_path), ("GET", "/api/v1/agents/me")]

    answer = (401, {"detail": "no"}, {})
    assert keeper.main(["owner", str(tmp_path)]) == 2
    assert "HTTP 401" in capsys.readouterr().err


def test_owner_refuses_a_folder_no_client_joined(tmp_path, capsys):
    assert keeper.main(["owner", str(tmp_path)]) == 2
    assert "no folder of a chat client" in capsys.readouterr().err


def test_a_command_before_the_first_run_leaves_the_keepers_folder_to_its_owner_alone(tmp_path):
    path = tmp_path / "list.json"
    path.write_text(json.dumps(the_list(tmp_path), indent=1))
    path.chmod(0o600)
    before = os.umask(0o022)
    try:
        assert keeper.main(["status", "--list", str(path)]) == 0
    finally:
        os.umask(before)
    assert stat.S_IMODE((tmp_path / "keeper").stat().st_mode) == 0o700
