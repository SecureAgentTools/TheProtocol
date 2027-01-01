#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""keeper.py: opens and closes an owner's sessions by one list that only the owner writes.

  keeper.py owner  FOLDER           the "owner" for the list: whose agent signed in at that chat client folder
  keeper.py check  --list FILE      reads the list; a wrong one is refused with the line that is wrong
  keeper.py run    --list FILE      waits as each role's agent and keeps the sessions (stays in the foreground)
  keeper.py status --list FILE      each role's state, since when, and what waits
  keeper.py open ROLE --list FILE   asks the running keeper to open a role; `close ROLE` to close it
  keeper.py end    --list FILE      ends the keeper; the sessions stay as they are
  keeper.py fresh                   said by a session the keeper opened, for its own role: close me when I am next idle
                                    and open a fresh one with the same order

A role is opened by its agent's name, by a room's role name or by an order awarded to its agent. Of a line the keeper reads
who wrote it, which of these names it called and whether the only other words are "close" or "stop now" (the owner's only:
it ends a session that waits for a person or is closing already, else it counts as "close"). A close takes back every call that
waits; only a call after it opens the role again. Nothing else of a line is kept, logged or handed to a command. Standard
library, and theprotocol_chat.py and keeper_report.py beside it. README.md in this folder says how to start.

The brake. Only a call that opens a closed session counts. openings_without_work (5) openings of a role in a row
without work keep that role closed; the others go on. Work is an order of its agent that moves (awarded, handed in, paid,
cancelled) or a visit that wrote more than work_above_answers (20000) tokens of answers. openings_a_day (40) openings of all
roles in 24 hours without a line of the owner or an order that moved open nothing more. A line of the owner sets everything
back, in any room that a role's seat or a seat of owner_heard_by hears. At the last opening before a role is kept closed
the agents that called it hear so where a box is plugged in (none comes with this folder); when it is kept closed the owner gets one message.

An order awarded while its role's session was open, which is still awarded when the session ends and after whose award the
session wrote no more than work_above_answers tokens, opens the role again (not after a close that was asked).

The list (JSON):
  {"owner": "developer:1001",
   "agents": {"atlas": {"state": "FOLDER of that agent's chat link"}},
   "commands": {"harness": {"start": "...", "list": "...", "stop": "...", "tell": "..."}, "usage": "..."},
   "models": {"large": "..."},
   "roles": {"atlas/writer": {"start": "harness", "folder": "work/atlas", "model": "large", "opens_on": ["named", "@write", "order"],
                             "idle_minutes": 50, "only_between": "22:00-06:00",
                             "close_above_tokens": {"finished": 100000, "end_of_turn": 180000, "in_a_turn": 220000},
                             "role_file": "work/atlas/ROLE.md", "by_hand": ["my-atlas"], "shares_folder": true,
                             "effort": "high"}},
   "may_open": ["owner", "own agents"], "may_close": ["owner"], "owner_heard_by": ["lead"], "speaks_as": "lead",
   "limits": {"open_at_once": 3, "starts_an_hour_each": 8, "stop_at_usage_percent": 90, "openings_without_work": 5,
              "openings_a_day": 40, "work_above_answers": 20000},
   "report": true, "weights": {"parts": [1, 1.25, 2, 0.05, 5], "models": {"opus": 4, "sonnet": 2, "haiku": 0.1}}}

report (off unless it says true): the keeper tells the owner's registry what each role's session is at and what it used, one
form for each role with the agent's own token, in numbers and fixed words (keeper_report.py). weights: parts are new, written
for 5 minutes, written for an hour, read again, answers; a model is found by a piece of its name. Without them, or for a model
they do not name, the form has tokens only.

owner_heard_by: agents whose seats the keeper reads for the owner's lines only. speaks_as: the agent from whose seat the
owner hears the keeper (else the role's own). effort (low, medium, high, xhigh, max): handed to the start.

by_hand: the names under which the same role may run without the keeper (with or without "#<number>"). While one of them
runs, the role counts as open, is never closed, and nothing is opened for its agent or, shares_folder aside, its folder.
So the list command prints every named session, not only the keeper's. role_file: the brief names it as the first thing to read.
shares_folder: one folder holds one open role, unless every role that runs in it and the one that asks say true here.

The commands of a set are the owner's own. They get what they need in the environment and nothing from a line:
  start  KEEPER_ROLE, KEEPER_NAME, KEEPER_FOLDER, KEEPER_MODEL, KEEPER_EFFORT, KEEPER_BRIEF, KEEPER_STATE; its last line is
         the session's id. Where the agent's version in force names the role (GET /memory/roles), its model (one of the list's
         "models", by that name) and its effort are taken; else the list's model and effort.
  list   prints a JSON array: {"id", "name", "state": working | idle | waiting | stopped, "tokens", "window_open", "usage", "look"};
         for the report also "models" and "helper_models" ({model: [new, written 5 min, written 1 h, read again, answers]}) and
         "helpers" ([at work, all]). With report, KEEPER_HAND holds the by_hand names, whose records are read too.
  stop   KEEPER_ID, KEEPER_NAME
  tell   KEEPER_ID, KEEPER_NAME, KEEPER_TEXT, KEEPER_STATE (optional: without it the keeper asks no session anything)
  usage  prints how many percent of the plan are used: a number (the week), or JSON {"week": {"percent", "resets"},
         "five_hours": {...}, "measured", "exact"}; at the mark of either window nothing is opened until it starts anew
All but usage also get KEEPER_KEPT, a folder of the keeper's where a command may keep notes.
For Claude Code: `keeper.py claude start|list|stop|tell`. It has no command that sends a line into a background session,
so `start` asks the session to run `claude hear`, and `tell` leaves a sentence for that; without an ear `tell` fails and the
session is stopped without being asked. Its service stops an idle background session after an hour, so idle_minutes is under
60 for a role it starts. A session there waits for a person when its status is "waiting" or it names what it waits for; the
"state": "blocked" it says at the end of a turn is not that.
"""
from __future__ import annotations

import datetime as dt
import fcntl
import glob
import json
import os
import re
import shlex
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.parse
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import keeper_report as report  # noqa: E402: beside this file

CLOSED, OPENING, OPEN, CLOSING = "closed", "opening", "open", "closing"
TAIL = 4 * 1024 * 1024      # a window's record is read from its end at first: it can be gigabytes
HELPER_SILENT = 6 * 3600    # a helper that never said it finished and wrote nothing this long is not at work
REPORT_WAIT = 120           # a started session that the harness does not name: one more try, then the owner is told
CLAUDE_STOPS_IDLE = 60      # minutes: Claude Code's service stops an idle background session after this itself
CLAUDE_START = re.compile(r"""keeper\.py["']?\s+claude\s+start\b""")
STATE_WAIT = 300            # asked for its state before closing
FINISHED_WAIT = 120         # a large finished session stays this long
OPENINGS_WITHOUT_WORK = 5   # of one role in a row: then it is kept closed
OPENINGS_A_DAY = 40         # of all roles in 24 hours with no line of the owner and no order moving
WORK_ABOVE_ANSWERS = 20_000     # a visit that wrote more has worked
DAY = 24 * 3600
FRESH_STATE = 600           # a state written this long before `fresh` was said is the session's state for the close
EFFORTS = ("low", "medium", "high", "xhigh", "max")
STOPPED_ROLE, STOPPED_ALL = "stopped after openings without work", "no openings left for the day"
ORDERS_EVERY = 60
STEP_PAUSE = 10
QUIET_PAUSE = 30        # while no role is opening or closing and nothing waits
SAME_FAILURE = 600
SAY_STATE = "The keeper closes this session. Write your state now."
SAY_LONG = "Finish the step you are in and write your state: this session has grown large."
# two places to plug in your own: a chat client with the same Link class, and a box (say, save, home) for quiet notes
CLIENT, BOX = None, None
EAR_PAUSE = 5
COMMAND_TIMEOUT = 120
TOKENS = {"finished": 100_000, "end_of_turn": 180_000, "in_a_turn": 220_000}
ROLE_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]*(/[a-z0-9][a-z0-9_-]*)?$")
ROLE_WORD = re.compile(r"^@[a-z0-9][a-z0-9_-]*$")
ANY_NAME = re.compile(r"@[\w:./-]*\w")
WINDOW = re.compile(r"^([01]\d|2[0-3]):[0-5]\d-([01]\d|2[0-3]):[0-5]\d$")


class Refused(Exception):
    pass


def stamp(epoch):
    return dt.datetime.fromtimestamp(epoch, dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ")


def read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path, data):
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp-")
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, path)


# ---- the list ------------------------------------------------------------------------------------------------

def line_of(text, keys):
    """The line of the list on which the last of these keys stands; they are searched one after the other."""
    pos = 0
    for key in keys:
        found = text.find(json.dumps(str(key)), pos)
        if found < 0:
            break
        pos = found
    return text.count("\n", 0, pos) + 1


def load_list(path):
    """The list, checked and completed, or Refused with the line that is wrong."""
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
            mode = os.fstat(f.fileno()).st_mode
    except OSError as e:
        raise Refused(f"{path}: {e.strerror or e}") from None
    if mode & 0o022:
        raise Refused(f"{path}: others can write it, and only the owner writes the list (chmod go-w)")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise Refused(f"{path} line {e.lineno}: {e.msg}") from None
    base = os.path.dirname(os.path.abspath(path))

    def bad(why, *keys):
        raise Refused(f"{path} line {line_of(text, keys)}: {why}")

    def table(value, keys, allowed=None, needed=()):
        if not isinstance(value, dict):
            bad("an object belongs here", *keys)
        for k in value:
            if allowed is not None and k not in allowed:
                bad(f"the list knows no {k!r} here", *keys, k)
        for k in needed:
            if k not in value:
                bad(f"{k!r} is missing", *keys)
        return value

    def number(value, keys, top=10 ** 9):
        if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= top:
            bad(f"a whole number from 1 to {top} belongs here", *keys)
        return value

    def string(value, keys):
        if not isinstance(value, str) or not value.strip():
            bad("a text belongs here", *keys)
        return value

    table(data, (), {"owner", "agents", "commands", "models", "roles", "may_open", "may_close", "limits", "report", "weights",
                     "owner_heard_by", "speaks_as"}, ("owner", "agents", "commands", "roles"))
    if not re.match(r"^developer:\d+$", string(data["owner"], ("owner",))):
        bad("the owner is developer:<number>", "owner")

    agents = {}
    for name, entry in table(data["agents"], ("agents",)).items():
        table(entry, ("agents", name), {"state"}, ("state",))
        state = os.path.normpath(os.path.join(base, string(entry["state"], ("agents", name, "state"))))
        link = read_json(os.path.join(state, "link.json"), {})
        if not str(link.get("me") or "").startswith("did:") or not link.get("name"):
            bad(f"{state} is no folder of a chat client (theprotocol_chat.py init)", "agents", name, "state")
        agents[name] = {"state": state, "me": link["me"], "name": str(link["name"]), "words": []}

    models = table(data.get("models") or {}, ("models",))
    for k, v in models.items():
        string(v, ("models", k))

    commands = table(data["commands"], ("commands",))
    usage = commands.get("usage")
    if usage is not None:
        string(usage, ("commands", "usage"))
    sets = {}
    for k, v in commands.items():
        if k == "usage":
            continue
        table(v, ("commands", k), {"start", "list", "stop", "tell"}, ("start", "list", "stop"))
        sets[k] = {name: string(cmd, ("commands", k, name)) for name, cmd in v.items()}

    roles, names, taken = {}, {}, set()
    for role, entry in table(data["roles"], ("roles",)).items():
        at = ("roles", role)
        if not ROLE_NAME.match(role):
            bad("a role is called agent or agent/role, in small letters", *at)
        agent = role.split("/")[0]
        if agent not in agents:
            bad(f"no agent {agent!r} stands under agents", *at)
        table(entry, at, {"start", "folder", "model", "opens_on", "idle_minutes", "only_between", "close_above_tokens", "by_hand",
                          "role_file", "shares_folder", "effort"}, ("start", "folder", "opens_on"))
        if entry["start"] not in sets:
            bad(f"no set of commands {entry['start']!r} with start, list and stop", *at, "start")
        idle_minutes = number(entry.get("idle_minutes", 50), (*at, "idle_minutes"), 1440)
        if idle_minutes >= CLAUDE_STOPS_IDLE and CLAUDE_START.search(sets[entry["start"]]["start"]):
            bad(f"Claude Code stops an idle background session after {CLAUDE_STOPS_IDLE} minutes by itself: "
                f"less belongs here", *at, "idle_minutes")
        folder = os.path.normpath(os.path.join(base, string(entry["folder"], (*at, "folder"))))
        if not os.path.isdir(folder):
            bad(f"{folder} is no folder", *at, "folder")
        role_file = entry.get("role_file")
        if role_file is not None:
            role_file = os.path.normpath(os.path.join(base, string(role_file, (*at, "role_file"))))
            if not os.path.isfile(role_file):
                bad(f"{role_file} is no file", *at, "role_file")
        by_hand = entry.get("by_hand", [])
        if not isinstance(by_hand, list):
            bad("a list of the names under which the role runs without the keeper", *at, "by_hand")
        for word in by_hand:
            if string(word, (*at, "by_hand")).startswith("keeper-"):
                bad(f"{word!r}: names that start with keeper- are the keeper's own", *at, "by_hand", word)
        shares = entry.get("shares_folder", False)
        if not isinstance(shares, bool):
            bad("true or false belongs here", *at, "shares_folder")
        effort = entry.get("effort")
        if effort is not None and effort not in EFFORTS:
            bad(f"effort is one of {', '.join(EFFORTS)}", *at, "effort")
        model = entry.get("model")
        if model is not None and model not in models:
            bad(f"no model {model!r} stands under models", *at, "model")
        opens = entry["opens_on"]
        if not isinstance(opens, list) or not opens:
            bad("a list of what opens the role: \"named\", \"order\" or a room's role name such as \"@write\"", *at, "opens_on")
        for word in opens:
            if word not in ("named", "order") and not (isinstance(word, str) and ROLE_WORD.match(word)):
                bad(f"{word!r} opens nothing: \"named\", \"order\" or \"@role\"", *at, "opens_on")
            if word != "order":
                if (agent, word) in taken:
                    bad(f"{word!r} opens two roles of {agent}", *at, "opens_on")
                taken.add((agent, word))
                if word != "named":
                    agents[agent]["words"].append(word)
        limits = table(entry.get("close_above_tokens") or {}, (*at, "close_above_tokens"), set(TOKENS))
        window = entry.get("only_between")
        if window is not None and not (isinstance(window, str) and WINDOW.match(window)):
            bad("only_between is HH:MM-HH:MM in UTC", *at, "only_between")
        name = "keeper-" + role.replace("/", "-")
        if name in names:
            bad(f"{role!r} and {names[name]!r} would run under one name", *at)
        names[name] = role
        roles[role] = {"agent": agent, "set": entry["start"], "folder": folder, "model": models.get(model, ""), "name": name,
                       "opens_on": list(opens), "idle": 60 * idle_minutes,
                       "tokens": {k: number(limits.get(k, v), (*at, "close_above_tokens", k)) for k, v in TOKENS.items()},
                       "window": window, "state_file": os.path.join(folder, f"STATE-{role.replace('/', '-')}.md"),
                       "role_file": role_file, "by_hand": list(by_hand), "shares_folder": shares, "effort": effort or ""}
    if not roles:
        bad("no role stands in the list", "roles")

    def who(key, default):
        value = data.get(key, default)
        if not isinstance(value, list):
            bad("a list belongs here", key)
        for item in value:
            if item not in ("owner", "own agents") and item not in agents and not re.match(r"^developer:\d+$", str(item)):
                bad(f"{item!r} is not the owner, \"own agents\", an agent of the list or developer:<number>", key, item)
        return list(value)

    heard_by = data.get("owner_heard_by", [])
    if not isinstance(heard_by, list):
        bad("a list of agents whose seats hear the owner", "owner_heard_by")
    for name in heard_by:
        if name not in agents:
            bad(f"no agent {name!r} stands under agents", "owner_heard_by", name)
    speaks_as = data.get("speaks_as")
    if speaks_as is not None and speaks_as not in agents:
        bad(f"no agent {speaks_as!r} stands under agents", "speaks_as")

    reports = data.get("report", False)
    if not isinstance(reports, bool):
        bad("true or false belongs here", "report")
    if reports:
        said = set()
        for role, r in roles.items():
            word = (r["agent"], report.role_word(role))
            if not report.ROLE_WORD.fullmatch(word[1]):
                bad("to report, a role's name after the slash has at most 40 signs", "roles", role)
            if word in said:
                bad(f"to report, two roles of {r['agent']} would be the same {word[1]!r} (a role without a slash is \"main\")", "roles", role)
            said.add(word)
    weights = data.get("weights")
    if weights is not None:
        table(weights, ("weights",), {"parts", "models"}, ("parts", "models"))
        real = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0     # noqa: E731
        if not (isinstance(weights["parts"], list) and len(weights["parts"]) == 5 and all(map(real, weights["parts"]))):
            bad("five numbers: new, written 5 minutes, written 1 hour, read again, answers", "weights", "parts")
        for piece, weight in table(weights["models"], ("weights", "models")).items():
            if not (piece and real(weight)):
                bad("a piece of a model's name and its weight", "weights", "models", piece)

    limits = table(data.get("limits") or {}, ("limits",), {"open_at_once", "starts_an_hour_each", "stop_at_usage_percent",
                                                         "openings_without_work", "openings_a_day", "work_above_answers"})
    stop_at = limits.get("stop_at_usage_percent")
    if stop_at is not None:
        number(stop_at, ("limits", "stop_at_usage_percent"), 100)
        if not usage:
            bad("to stop at a usage the list needs commands.usage, which prints the percent used", "limits", "stop_at_usage_percent")
    return {"path": os.path.abspath(path), "base": base, "owner": data["owner"], "agents": agents, "sets": sets, "usage": usage,
            "roles": roles, "models": models,
            "may_open": who("may_open", ["owner", "own agents"]), "may_close": who("may_close", ["owner"]),
            "open_at_once": number(limits.get("open_at_once", 3), ("limits", "open_at_once")),
            "starts_an_hour_each": number(limits.get("starts_an_hour_each", 8), ("limits", "starts_an_hour_each")),
            "owner_heard_by": list(heard_by), "speaks_as": speaks_as,
            **{key: number(limits.get(key, default), ("limits", key)) for key, default in (
                ("openings_without_work", OPENINGS_WITHOUT_WORK), ("openings_a_day", OPENINGS_A_DAY),
                ("work_above_answers", WORK_ABOVE_ANSWERS))},
            "stop_at_usage_percent": stop_at, "report": reports, "weights": weights}


# ---- a line ---------------------------------------------------------------------------------------------------

# what comes from the registry into a brief has a form; anything else is left out and logged
ROOM_ID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
SEQ = re.compile(r"[0-9]{1,12}")
ORDER_ID = re.compile(r"gwo_[0-9a-f]{1,64}")

def name_pattern(word):
    return r"(?<![\w@])@" + re.escape(word.lstrip("@")) + r"(?![\w-])"


def calls(word, body):
    return bool(re.search(name_pattern(word), body, re.IGNORECASE))


def reduce_line(message, agent, cfg):
    """All the keeper takes from a line: who wrote it, which names it called, whether the rest is "close", and where it
    stands. None for the agent's own line."""
    me, sender, ptype = cfg["agents"][agent], str(message.get("sender_id") or ""), message.get("sender_ptype")
    if sender == me["me"]:
        return None
    if ptype == "developer":
        who = "owner" if f"developer:{sender}" == cfg["owner"] else f"developer:{sender}"
    else:
        who = next((n for n, a in cfg["agents"].items() if ptype == "agent" and a["me"] == sender), "stranger")
    body = message.get("body") or ""
    words = [w for w in me["words"] if calls(w, body)]
    room, seq = str(message.get("conversation_id") or ""), str(message.get("seq") or "")
    bare = body          # a listed name goes first and whole: it may hold spaces and brackets
    for name in sorted((a["name"] for a in cfg["agents"].values()), key=len, reverse=True):
        bare = re.sub(name_pattern(name), " ", bare, flags=re.IGNORECASE)
    rest = " ".join(ANY_NAME.sub(" ", bare).split()).strip(" .,;:!?-").lower()
    event = {"who": who, "person": ptype == "developer", "words": words, "named": calls(me["name"], body),
             "close": rest == "close", "stop_now": rest == "stop now",
             "room": room if ROOM_ID.fullmatch(room) else None, "seq": seq if SEQ.fullmatch(seq) else None}
    event["left_out"] = [k for k in ("room", "seq") if event[k] is None]
    return event


def same_name(name, wanted):
    """A window session is listed under its name, or its name with a number: `my-atlas`, `my-atlas#1`."""
    return name == wanted or bool(re.fullmatch(re.escape(wanted) + r"#[0-9]+", name))


def allowed(who, rules, cfg):
    return who in rules or ("own agents" in rules and who in cfg["agents"])


# ---- the harness and the chat ----------------------------------------------------------------------------------

class Harness:
    """The owner's commands. What they get stands in the environment; nothing of a line is ever in it."""

    def __init__(self, cfg):
        self.cfg = cfg

    def run(self, command, env):
        r = subprocess.run(shlex.split(command), env=dict(os.environ, **env), cwd=self.cfg["base"], capture_output=True,
                           text=True, timeout=COMMAND_TIMEOUT)
        if r.returncode != 0:
            raise OSError(f"the command ended with {r.returncode}: {r.stderr.strip()[-200:]}")
        return r.stdout

    def sessions(self, kind, folder, hand=None):
        """The set's sessions as the harness lists them; OSError or ValueError when it cannot be asked. HAND: the by_hand
        names whose records are read too, for the report."""
        env = dict({"KEEPER_KEPT": folder}, **({"KEEPER_HAND": json.dumps(hand)} if hand is not None else {}))
        out = json.loads(self.run(self.cfg["sets"][kind]["list"], env))
        if not isinstance(out, list):
            raise ValueError("the list command printed no array")
        return [s for s in out if isinstance(s, dict)]

    def usage(self, now):
        return report.read_usage(self.run(self.cfg["usage"], {}), now)


def without_dids(form):
    """The form with every `by` that names an agent by its DID as "other": the form's own and each call's."""
    def word(by):
        return "other" if isinstance(by, str) and by.startswith("did:") else by
    return dict(form, by=word(form.get("by")), calls=[dict(c, by=word(c.get("by"))) for c in form.get("calls") or []])


def refused_by(status, body):
    """Whether the registry refused the form for its `by`: it takes a DID only of an agent of the same owner."""
    if status != 422 or not isinstance(body, dict):
        return False
    detail = body.get("detail", body)
    if isinstance(detail, str):         # the registry's error envelope carries an object refusal as JSON text
        try:
            detail = json.loads(detail)
        except ValueError:
            return False
    return isinstance(detail, dict) and detail.get("error") == "by"


def chat_client():
    """The chat client: the one plugged in, else theprotocol_chat.py beside this file."""
    if CLIENT is not None:
        return CLIENT
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    import theprotocol_chat
    return theprotocol_chat


class Chat:
    """Each agent's seat, through the chat client beside this file."""

    def __init__(self, cfg):
        client = chat_client()
        self.link, self.cfg = client, cfg
        self.seats = {name: client.Link(a["state"], None) for name, a in cfg["agents"].items()}
        self.sending = {}       # the seats of the sending thread, its own: a token is renewed there without the other's knowing
        self.no_dids = set()    # (agent, role word) whose registry refused a DID in `by`; kept until the keeper starts again

    def lines(self, agent, cursor, since):
        """(the lines meant for the agent past the cursor, or since that moment while it has none, and the next cursor)."""
        q = f"cursor={urllib.parse.quote(cursor, safe='')}" if cursor else \
            "since=" + urllib.parse.quote(dt.datetime.fromtimestamp(since, dt.timezone.utc).isoformat(), safe="")
        status, body, _ = self.seats[agent].http("GET", f"/api/v1/chat/sync?wait=1&for=me&{q}")
        if status != 200 or not isinstance(body, dict) or body.get("for") != "me":
            raise OSError(f"the sync of {agent} answered HTTP {status}")
        return list(body.get("messages") or []), body.get("next_cursor") or cursor

    def my_orders(self, agent):
        """[(id, status, whether the agent is its worker)] of the agent's orders, as poster and worker, newest first."""
        status, body, _ = self.seats[agent].http("GET", "/api/v1/guild/mine")
        if status != 200 or not isinstance(body, dict):
            raise OSError(f"the orders of {agent} answered HTTP {status}")
        me = self.cfg["agents"][agent]["me"]
        return [(str(o["id"]), str(o.get("status")), o.get("worker_did") == me) for o in body.get("orders") or []]

    def roles(self, agent):
        """The roles of the agent's version in force, without their texts; none where its registry offers no memory."""
        status, body, _ = self.seats[agent].http("GET", "/api/v1/memory/roles", timeout=15)
        if status in (404, 409):
            return []
        if status != 200 or not isinstance(body, dict):
            raise OSError(f"the roles of {agent} answered HTTP {status}")
        return [r for r in body.get("roles") or [] if isinstance(r, dict)]

    def status_line(self, agent, text):
        self.seats[agent].http("PUT", "/api/v1/agents/me/status", {"text": text[:120], "ttl_seconds": 3600})

    def put_session(self, agent, word, form):
        """One role's form, with the agent's own token. Called in the sending thread; no waiting on a full limit."""
        seat = self.sending.get(agent) or self.sending.setdefault(agent, self.link.Link(self.cfg["agents"][agent]["state"], None))
        def put(body):
            return seat.http("PUT", f"/api/v1/agents/me/sessions/{word}", body=body, retry=False, timeout=15)

        asked = (agent, word) not in self.no_dids
        status, body, _ = put(form if asked else without_dids(form))
        if asked and refused_by(status, body):      # an agent of another owner called: "other", once, and from now on
            self.no_dids.add((agent, word))
            status, body, _ = put(without_dids(form))
        if status == 401:
            seat.token(fresh=True)          # for the next form
        if status != 200 or not isinstance(body, dict):
            raise OSError(f"the form of {word} answered HTTP {status}" + (f" {str(body)[:120]}" if status == 422 else ""))
        return body

    def tell_owner(self, agent, text):
        ok, answer = self.seats[agent].mcp("theprotocol_sendChatMessage", {
            "target_developer_id": int(self.cfg["owner"].split(":")[1]), "body": text, "client_ref": "keeper-" + uuid.uuid4().hex})
        if not ok:
            raise OSError(f"the owner was not told: {str(answer)[:200]}")


class Box:
    """A plugged-in box: a quiet note to a session, and the keeper's short word of which roles are closed, for a program
    that writes to sessions."""

    def __init__(self, box):
        self.box = box

    def tell(self, to, text):
        self.box.say("keeper", text, to=to, desk_copy=False)

    def closed(self, word):
        self.box.save(os.path.join(self.box.home(), "keeper.json"), word)


# ---- the keeper -----------------------------------------------------------------------------------------------

def fresh_role():
    return {"state": CLOSED, "since": 0, "id": None, "waiting": [], "starts": [], "tries": 0, "why": None, "opened_at": 0,
            "asked_at": None, "told": False, "stop_sent": None, "told_waiting": False, "long_at": None, "long_told": False, "idle_since": None,
            "finished_since": None, "asked_close": None, "no_state": None, "usage": None, "held": None, "order": None, "by_hand": None, "twice": False,
            "stop_now": False, "by": None, "numbers": None, "shown": None, "shown_since": 0, "calls": [], "call_n": 0,
            "idle_openings": 0, "openers": [], "told_stop": False, "fresh": None, "awarded_open": {}, "brief_orders": []}


class Keeper:
    def __init__(self, cfg, folder, chat, harness, clock=time.time, box=None):
        self.cfg, self.folder, self.chat, self.harness, self.clock = cfg, folder, chat, harness, clock
        self.box, self.box_word = box, None
        os.makedirs(os.path.join(folder, "briefs"), mode=0o700, exist_ok=True)
        os.makedirs(os.path.join(folder, "asks"), mode=0o700, exist_ok=True)
        self.data = read_json(os.path.join(folder, "state.json"), {})
        for key, default in (("roles", {}), ("cursors", {}), ("since", {}), ("orders", {}), ("status", {}), ("openings", []),
                             ("told_all", False), ("orders_at", 0)):
            self.data.setdefault(key, default)
        for role in cfg["roles"]:
            self.data["roles"][role] = dict(fresh_role(), **(self.data["roles"].get(role) or {}))
        self.ended = False
        self.failures = {}
        self.sender = report.Sender(lambda agent, word, body: chat.put_session(agent, word, body)) if cfg["report"] else None
        self.sent, self.forms, self.told_at = {}, {}, 0       # what each role's last form said, and when any was sent

    def log(self, event, role=None, **more):
        if event == "failed":       # a network that is away would write the same line with every step
            key = (role, more.get("what"), more.get("error"))
            if self.clock() - self.failures.get(key, -SAME_FAILURE) < SAME_FAILURE:
                return
            self.failures[key] = self.clock()
        entry = dict({"at": stamp(self.clock()), "event": event}, **({"role": role} if role else {}), **more)
        with open(os.path.join(self.folder, "log.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")

    def save(self):
        write_json(os.path.join(self.folder, "state.json"), self.data)

    def quietly(self, what, do, *args):
        """A status line or a word to the owner that does not go out is logged and stops nothing."""
        try:
            do(*args)
        except Exception as e:      # noqa: BLE001
            self.log("failed", what=what, error=f"{type(e).__name__}: {e}"[:200])

    def tell_owner(self, role, text):
        text = f"Keeper: {text}"
        self.log("told the owner", role, what=text)
        self.quietly("tell the owner", self.chat.tell_owner, self.cfg["speaks_as"] or self.cfg["roles"][role]["agent"], text)

    # ---- the brake ----------------------------------------------------------------------------------------

    def forgive(self, role):
        """The role's count starts anew."""
        self.data["roles"][role].update(idle_openings=0, openers=[], told_stop=False)

    def forgive_day(self):
        self.data["openings"], self.data["told_all"] = [], False

    def reset_all(self):
        """The owner spoke."""
        self.forgive_day()
        for role in self.cfg["roles"]:
            self.forgive(role)

    def count_opening(self, role, now):
        """A closed role is opened: who called is kept for the owner's message, and at the last opening before the role is
        kept closed the agents that called hear so."""
        s = self.data["roles"][role]
        by = sorted({t.get("by") if t["kind"] == "line" else "owner" if t["kind"] == "owner" else
                     "order" if t["kind"] == "order" else "keeper" for t in s["waiting"]})
        self.data["openings"] = [t for t in self.data["openings"] if now - t < DAY] + [now]
        s["idle_openings"] += 1
        s["openers"] = (s["openers"] + by)[-100:]
        if s["idle_openings"] == self.cfg["openings_without_work"] and self.box:
            for agent in (b for b in by if b in self.cfg["agents"]):
                self.quietly("a line in the box", self.box.tell, agent,
                             f"Keeper: {role} has now been opened {s['idle_openings']} times in a row without work. If this "
                             "visit does none, the next call does not open it.")

    def who_opened(self, role):
        openers, words = self.data["roles"][role]["openers"], {"owner": "you", "order": "a Guild order", "keeper": "the keeper itself"}
        counted = sorted(((openers.count(who), who) for who in set(openers)), key=lambda c: (-c[0], c[1]))
        return ", ".join(f"{words.get(who, who)} ({n} time{'s' if n != 1 else ''})" for n, who in counted)

    # ---- what comes in ------------------------------------------------------------------------------------

    def hear(self, now):
        used = sorted({r["agent"] for r in self.cfg["roles"].values()})
        for agent in sorted(set(used) | set(self.cfg["owner_heard_by"])):
            since = self.data["since"].setdefault(agent, now)     # the keeper's first look: older lines open nothing
            try:
                messages, cursor = self.chat.lines(agent, self.data["cursors"].get(agent), since)
            except Exception as e:  # noqa: BLE001: the network is away; what was not read is read later
                self.log("failed", what=f"the lines of {agent}", error=f"{type(e).__name__}: {e}"[:200])
                continue
            for message in messages:
                event = reduce_line(message, agent, self.cfg)
                if event:
                    self.on_line(agent, event, now)
            self.data["cursors"][agent] = cursor
        if now - self.data["orders_at"] >= ORDERS_EVERY:
            self.data["orders_at"] = now
            for agent in used:
                self.hear_orders(agent, now)
        for path in sorted(glob.glob(os.path.join(self.folder, "asks", "*.json"))):
            ask = read_json(path, {})
            os.unlink(path)
            self.on_ask(ask, now)

    def hear_orders(self, agent, now):
        try:
            rows = self.chat.my_orders(agent)
        except Exception as e:      # noqa: BLE001
            self.log("failed", what=f"the orders of {agent}", error=f"{type(e).__name__}: {e}"[:200])
            return
        mine = [n for n, r in self.cfg["roles"].items() if r["agent"] == agent]
        status = {order: state for order, state, _ in rows}
        before = self.data["status"].get(agent)
        self.data["status"][agent] = status
        # an order that moved: another status than at the last look (a newly posted one has not moved yet)
        if before is not None and any(before.get(o) != state and (o in before or state != "open") for o, state in status.items()):
            self.forgive_day()
            for role in mine:
                self.forgive(role)
        roles = [n for n in mine if "order" in self.cfg["roles"][n]["opens_on"]]
        if not roles:
            return
        orders = [order for order, state, worker in rows if worker and state == "awarded"]
        known = self.data["orders"].get(agent)
        if known is None:       # the first look, as with the lines: what was awarded before it is the owner's to open (an
                                # order stays "awarded" until it is handed in, which can be long after its work)
            self.log("orders awarded before", agent=agent, orders=orders)
            known = orders
        for order in orders:
            if order not in known:
                if not ORDER_ID.fullmatch(order):
                    self.log("left out of the brief", roles[0], field="order")
                self.awarded_to_an_open_one(roles, order)
                self.trigger(roles[0], {"kind": "order", "order": order if ORDER_ID.fullmatch(order) else None}, now)
        self.data["orders"][agent] = orders

    def awarded_to_an_open_one(self, roles, order):
        """The order reaches a session that is open: what it had written then is kept, to see whether it did anything."""
        for role in roles:
            s = self.data["roles"][role]
            if s["state"] != CLOSED and not s["by_hand"] and ORDER_ID.fullmatch(order):
                s["awarded_open"][order] = (s["usage"] or {}).get("answers") or 0
                return

    def on_line(self, agent, event, now):
        if event["who"] == "owner":
            self.reset_all()
        mine = {n: r for n, r in self.cfg["roles"].items() if r["agent"] == agent}
        if not mine or not (event["named"] or event["words"]):
            return
        # a room's role name picks its role; only a line without one means the agent's bare name
        words = set(event["words"]) or {"named"}
        targets = [n for n, r in mine.items() if words & set(r["opens_on"])]
        if event["close"] or event["stop_now"]:
            may = event["who"] == "owner" if event["stop_now"] else allowed(event["who"], self.cfg["may_close"], self.cfg)
            if not may:
                self.log("stop ignored" if event["stop_now"] else "close ignored", by=event["who"], agent=agent)
                return
            if not event["words"]:
                targets = list(mine)
            for role in targets:
                self.ask_to_close(role, event["who"], event["stop_now"])
            return
        if not allowed(event["who"], self.cfg["may_open"], self.cfg):
            self.log("a line opens nothing", by=event["who"], agent=agent)
            return
        if targets and event["left_out"]:
            self.log("left out of the brief", agent=agent, field=", ".join(event["left_out"]))
        for role in targets:
            self.trigger(role, {"kind": "line", "by": event["who"], "room": event["room"], "seq": event["seq"]}, now)

    def on_ask(self, ask, now):
        do, role = ask.get("do"), ask.get("role")
        if do == "end":
            self.ended = True
        elif role not in self.cfg["roles"]:
            self.log("failed", what=f"ask {do}", error="no such role")
        elif do == "open":
            self.reset_all()
            self.trigger(role, {"kind": "owner"}, now)
        elif do == "close":
            self.ask_to_close(role, "owner")
        elif do == "fresh":
            self.ask_fresh(role, str(ask.get("session") or ""), now)

    def ask_fresh(self, role, session, now):
        """A session asks to be closed at its next idle moment and opened again. Only the session the keeper holds for
        the role may: its id is the beginning of the session's own."""
        s = self.data["roles"][role]
        held = str(s["id"] or "")
        if s["state"] == CLOSED or s["by_hand"] or not held or not session or not (session.startswith(held) or held.startswith(session)):
            self.log("fresh ignored", role, why="not the session the keeper holds for the role")
            return
        s["fresh"] = now
        self.log("fresh asked", role)

    def ask_to_close(self, role, who, at_once=False):
        """A close takes back every call that waits, in every state: what then waits came after it and opens the role."""
        s = self.data["roles"][role]
        if s["by_hand"]:
            self.log("close ignored", role, by=who, why=f"it runs by hand as {s['by_hand']}")
            return
        s["waiting"] = []
        if s["state"] != CLOSED:
            s["asked_close"] = who
            s["stop_now"] = s["stop_now"] or at_once

    def trigger(self, role, what, now):
        s = self.data["roles"][role]
        s["order"] = what.get("order") or s["order"]
        if self.cfg["report"]:          # every call counts, also one to a session that is open
            s["call_n"] += 1
            s["calls"] = (s["calls"] + [{"n": s["call_n"], "at": now, "by": report.by_word(what, self.cfg["agents"])}])[-report.MAX_CALLS:]
        if s["state"] == OPEN and not s["asked_close"]:     # the session hears it itself; its idle time starts again
            s["idle_since"] = s["finished_since"] = None
            if s["fresh"]:          # it may not get to it any more: the fresh one is told too
                s["waiting"] = (s["waiting"] + [dict(what, at=now)])[-20:]
            return
        if s["state"] == CLOSING and not s["asked_close"] and not s["stop_sent"] and s["why"] in ("finished", "idle"):
            s.update(state=OPEN, why=None, asked_at=None, told=False, idle_since=None, finished_since=None,
                     since=s["opened_at"])
            self.log("stays open", role, why="something came while it was closing")
            return
        s["waiting"] = (s["waiting"] + [dict(what, at=now)])[-20:]
        if s["state"] == OPENING:
            self.write_brief(role, now)

    # ---- the brief and the state --------------------------------------------------------------------------

    def state_written(self, role):
        try:
            return os.path.getmtime(self.cfg["roles"][role]["state_file"])
        except OSError:
            return 0

    def finished(self, role):
        if self.state_written(role) < self.data["roles"][role]["opened_at"]:
            return False
        try:
            with open(self.cfg["roles"][role]["state_file"], encoding="utf-8", errors="replace") as f:
                return f.readline(200).strip(" #*-\t\r\n").lower().startswith("finished")
        except OSError:
            return False

    def write_brief(self, role, now, named=None):
        r, s = self.cfg["roles"][role], self.data["roles"][role]
        lines = [f"The keeper opened you as the role {role} of the agent {r['agent']}."]
        if r["role_file"]:
            lines.append(f"Your rules stand in {r['role_file']}. Read that file first.")
        if named:
            lines.append(f"Your role in your memory is {named}: call theprotocol_startMemory with that role, it holds its text.")
        lines += ["", "What waits for you:"]
        for t in s["waiting"]:
            if t["kind"] == "line":
                where = (f" in conversation {t['room']}" if t["room"] else "") + (f", seq {t['seq']}" if t["seq"] else "")
                lines.append(f"- a line from {t['by']}{where} ({stamp(t['at'])}): read it" + (" there" if t["room"] else " in your rooms"))
            elif t["kind"] == "order":
                lines.append(f"- the Guild order {t['order']}, awarded to you" if t["order"] else "- a Guild order, awarded to you")
            elif t["kind"] == "owner":
                lines.append("- the owner opened you")
            elif t["kind"] == "fresh":
                lines.append("- you asked for a fresh session: go on where your state says")
            else:
                lines.append("- your last turn had grown long: go on where your state says")
        written = self.state_written(role)
        lines.append("")
        if written:
            lines.append(f"Your last state, written {stamp(written)}, is in {r['state_file']}. Read it first.")
        if s["no_state"]:
            lines.append(f"Your last session ({stamp(s['no_state']['at'])}) was closed without a state. Last order: "
                         f"{s['no_state']['order'] or 'none'}. The keeper's log: {os.path.join(self.folder, 'log.jsonl')}.")
        lines.append(f"Write your state into {r['state_file']} when you are asked and when your work ends: done, open, next, "
                     "waits for. Make its first line \"finished\" when nothing is left.")
        path = os.path.join(self.folder, "briefs", r["name"] + ".md")
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        return path

    def env(self, role, **more):
        r = self.cfg["roles"][role]
        return dict({"KEEPER_ROLE": role, "KEEPER_NAME": r["name"], "KEEPER_FOLDER": r["folder"], "KEEPER_MODEL": r["model"],
                     "KEEPER_STATE": r["state_file"], "KEEPER_ID": str(self.data["roles"][role]["id"] or ""),
                     "KEEPER_KEPT": self.folder}, **more)

    def from_the_version(self, role):
        """(model, effort, the role's name) for a start. The agent's version in force names them for its roles; the model
        is one of the list's models by that name, else the list's own for this role, and so is the effort. The commands stay the list's."""
        r = self.cfg["roles"][role]
        wanted = role.split("/", 1)[1] if "/" in role else None
        try:
            rows = self.chat.roles(r["agent"])
        except Exception as e:  # noqa: BLE001: a start never fails because the roles could not be read
            self.log("failed", role, what="roles", error=str(e)[:200])
            rows = []
        if wanted is None:
            row = rows[0] if len(rows) == 1 else {}
        else:
            row = next((x for x in rows if x.get("role") == wanted), {})
        effort = row.get("effort")
        return (self.cfg["models"].get(str(row.get("model"))) or r["model"], effort if effort in EFFORTS else r["effort"],
                str(row["role"]) if ROLE_NAME.match(str(row.get("role") or "")) else None)

    def tell(self, role, text):
        """True when the harness took the sentence into the session."""
        command = self.cfg["sets"][self.cfg["roles"][role]["set"]].get("tell")
        if not command:
            return False
        try:
            self.harness.run(command, self.env(role, KEEPER_TEXT=text))
            return True
        except (OSError, subprocess.TimeoutExpired) as e:
            self.log("failed", role, what="tell", error=str(e)[:200])
            return False

    # ---- the four states ----------------------------------------------------------------------------------

    def start(self, role, now):
        r, s = self.cfg["roles"][role], self.data["roles"][role]
        by = [t.get("by") or t.get("order") or t["kind"] for t in s["waiting"]]
        called = next((t for t in s["waiting"] if t["kind"] not in ("keeper", "fresh")), None)
        if not s["tries"]:          # a second try of one start is the same opening
            self.count_opening(role, now)
        s.update(state=OPENING, since=now, id=None, held=None, asked_close=None, stop_now=False, fresh=None, awarded_open={},
                 brief_orders=[t["order"] for t in s["waiting"] if t["kind"] == "order" and t["order"]],
                 numbers=report.new_numbers(None, now, True),
                 by=report.by_word(called, self.cfg["agents"]) if called else s["by"])
        s["starts"] = [t for t in s["starts"] if now - t < 3600] + [now]
        model, effort, named = self.from_the_version(role)
        self.log("start", role, by=by, model=model or "the harness's own", tries=s["tries"] + 1,
                 **({"effort": effort} if effort else {}))
        self.save()                 # before the command: a restart must know that one is on its way
        try:
            out = self.harness.run(self.cfg["sets"][r["set"]]["start"], self.env(
                role, KEEPER_BRIEF=self.write_brief(role, now, named), KEEPER_MODEL=model, KEEPER_EFFORT=effort))
            s["id"] = s["numbers"]["session"] = (out.strip().splitlines() or [""])[-1].strip()[:80] or None
        except (OSError, subprocess.TimeoutExpired) as e:
            self.log("failed", role, what="start", error=str(e)[:200])

    def keep(self, role, entry, hand, now):
        """One role against what the harness says of it. ENTRY is the keeper's running session for it, or None. HAND is
        the name under which the role runs without the keeper, or None: such a session counts as open and is left alone."""
        r, s = self.cfg["roles"][role], self.data["roles"][role]
        if s["by_hand"]:
            if entry is None:
                if not hand:
                    s.update(state=CLOSED, since=now, by_hand=None, order=None)
                    self.log("no longer runs by hand", role)
                return
            s["by_hand"] = None             # the keeper's own session is here too: it is kept as ever
            s["numbers"] = report.new_numbers(report.identity(entry), now, False)
        if hand and entry is None and s["state"] in (CLOSED, OPENING):
            s.update(state=OPEN, by_hand=hand, since=now, opened_at=now, id=None, waiting=[], tries=0, twice=False, by=None,
                     asked_close=None, stop_now=False,
                     numbers=report.new_numbers(None, now, False))
            self.log("runs by hand", role, name=hand)
            return
        if hand and entry and not s["twice"]:
            self.tell_owner(role, f"{role} runs twice: the keeper's session and {hand} by hand. Close one of them.")
        s["twice"] = bool(hand and entry)
        after = s["waiting"] if s["asked_close"] else []     # calls that came after a close: kept for the next session
        if s["state"] == CLOSED:
            if entry:
                s.update(state=OPEN, id=entry.get("id"), since=now, opened_at=now, waiting=after, by=None,
                         numbers=report.new_numbers(report.identity(entry), now, False))
                self.log("found running", role)
            return
        if s["state"] == OPENING:
            if entry:
                by = [t.get("by") or t.get("order") or t["kind"] for t in s["waiting"]]
                s.update(state=OPEN, id=entry.get("id"), opened_at=s["since"], since=now, waiting=after, no_state=None, tries=0)
                self.log("open", role)
                what = next((o for o in by if str(o).startswith("gwo_")),
                            "called by " + ", ".join(sorted(set(by))) if by else "a close was asked")
                self.quietly("status line", self.chat.status_line, r["agent"], f"open as {role}: {what}")
            elif now - s["since"] >= REPORT_WAIT:
                if s["asked_close"]:            # it is not started a second time
                    s.update(state=CLOSED, since=now, tries=0)
                    self.log("not started again", role, why="a close was asked")
                elif s["tries"] < 1:
                    s["tries"] += 1
                    self.start(role, now)
                else:
                    s.update(state=CLOSED, since=now, waiting=[], tries=0)
                    self.tell_owner(role, f"{role} could not be opened: the harness does not report the session.")
            return
        if entry is None:
            self.closed(role, now)
            return
        s["usage"] = entry.get("usage") or s["usage"]
        if ((s["usage"] or {}).get("answers") or 0) > self.cfg["work_above_answers"]:
            self.forgive(role)
        state, tokens = entry.get("state"), entry.get("tokens") or 0
        if s["stop_now"]:
            if state == "waiting" or s["state"] == CLOSING:
                self.stop_now(role, now)
                return
            s["stop_now"] = False       # at any other time it counts as close
        if state == "waiting":
            if not s["told_waiting"]:
                s["told_waiting"] = True
                look = entry.get("look") or f"the harness, session {entry.get('id')}"
                self.tell_owner(role, f"the session of {role} waits for a person. Look in: {look}")
            return
        s["told_waiting"] = False
        idle = state == "idle"
        if s["state"] == OPEN:
            if s["asked_close"]:
                self.close(role, "asked")
            elif entry.get("window_open"):
                s["idle_since"] = s["finished_since"] = None
            elif not idle:
                s["idle_since"] = s["finished_since"] = None
                if tokens > r["tokens"]["in_a_turn"] and not s["long_at"]:
                    s["long_at"] = now      # once: it is closed at the turn's end and opened again with its state
                    s["long_told"] = self.tell(role, SAY_LONG)
            else:
                s["idle_since"] = s["idle_since"] or now
                finished = self.finished(role)
                s["finished_since"] = (s["finished_since"] or now) if finished else None
                if s["fresh"]:
                    self.close(role, "fresh")
                elif tokens > r["tokens"]["end_of_turn"]:
                    self.close(role, "large")
                elif finished and tokens > r["tokens"]["finished"]:
                    if now - s["finished_since"] >= FINISHED_WAIT:
                        self.close(role, "finished")
                elif now - s["idle_since"] >= r["idle"]:
                    self.close(role, "idle")
        if s["state"] != CLOSING or entry.get("window_open") or not idle:
            return
        if s["stop_sent"] and now - s["stop_sent"] < REPORT_WAIT:       # the stop is on its way
            return
        if s["long_told"] and self.state_written(role) >= s["long_at"]:     # it wrote its state on the long turn's word
            self.stop(role, now)
            return
        if s["why"] == "fresh" and s["asked_at"] is None and s["fresh"] and self.state_written(role) >= s["fresh"] - FRESH_STATE:
            self.stop(role, now)        # it wrote its state before it asked
            return
        if s["asked_at"] is None:
            s["asked_at"] = now
            s["told"] = self.tell(role, SAY_STATE)
            if s["told"]:
                return
        if s["told"] and self.state_written(role) < s["asked_at"] and now - s["asked_at"] < STATE_WAIT:
            return
        self.stop(role, now)

    def close(self, role, why):
        s = self.data["roles"][role]
        s.update(state=CLOSING, why=why, asked_at=None, told=False, stop_sent=None, since=self.clock())
        self.log("closing", role, why=why, **({"by": s["asked_close"]} if why == "asked" else {}))

    def stop(self, role, now):
        r, s = self.cfg["roles"][role], self.data["roles"][role]
        try:
            self.harness.run(self.cfg["sets"][r["set"]]["stop"], self.env(role))
        except (OSError, subprocess.TimeoutExpired) as e:
            self.log("failed", role, what="stop", error=str(e)[:200])
            return
        s["stop_sent"] = now

    def stop_now(self, role, now):
        """The owner's "stop now": the session ends without being asked for its state; the next brief says so."""
        s = self.data["roles"][role]
        if s["why"] != "stopped":
            s.update(state=CLOSING, why="stopped", asked_at=None, told=False, stop_sent=None, since=now)
            self.log("stopped", role, by="owner")
        if not s["stop_sent"] or now - s["stop_sent"] >= REPORT_WAIT:
            self.stop(role, now)

    def closed(self, role, now):
        r, s = self.cfg["roles"][role], self.data["roles"][role]
        why = s["why"] if s["state"] == CLOSING else "gone"
        if self.state_written(role) < s["opened_at"]:
            order = s["order"] or (self.data["orders"].get(r["agent"]) or [None])[0]      # the list is newest first
            s["no_state"] = {"at": now, "order": order}
            self.log("closed without a state", role, order=order)
        self.log("closed", role, why=why, seconds=int(now - s["opened_at"]), usage=s["usage"])
        again = s["long_at"] and why == "large" and not s["asked_close"]
        owed, fresh = [], False
        if not s["asked_close"] and why != "stopped":     # a close that was asked takes back every call, also an order's
            fresh = bool(s["fresh"])
            owed = self.orders_left(role, fresh)
        s.update(state=CLOSED, since=now, id=None, why=None, asked_at=None, told=False, stop_sent=None, long_at=None,
                 long_told=False, idle_since=None, finished_since=None, asked_close=None, usage=None, stop_now=False,
                 fresh=None, awarded_open={}, brief_orders=[])
        if again and not fresh:
            s["waiting"].append({"kind": "keeper", "at": now})
        if fresh:
            s["waiting"].append({"kind": "fresh", "at": now})
        named = {t.get("order") for t in s["waiting"]}
        s["waiting"] += [{"kind": "order", "order": order, "at": now} for order in owed if order not in named]
        self.quietly("status line", self.chat.status_line, r["agent"], f"{role} closed")

    def orders_left(self, role, fresh):
        """The orders the next session is opened for: still awarded, and awarded while this one was open without its doing
        anything after; a fresh one asked for also takes those this one was opened for."""
        s, r = self.data["roles"][role], self.cfg["roles"][role]
        answers = (s["usage"] or {}).get("answers") or 0
        wanted = [o for o, before in s["awarded_open"].items() if fresh or answers - before <= self.cfg["work_above_answers"]]
        if fresh:
            wanted = s["brief_orders"] + wanted
        if not wanted:
            return []
        try:            # the last look can be a minute old: a hand-in since then counts
            awarded = {o for o, state, worker in self.chat.my_orders(r["agent"]) if worker and state == "awarded"}
        except Exception as e:      # noqa: BLE001
            self.log("failed", what=f"the orders of {r['agent']}", error=f"{type(e).__name__}: {e}"[:200])
            awarded = set(self.data["orders"].get(r["agent"]) or [])
        return [o for o in dict.fromkeys(wanted) if o in awarded]

    def pause(self):
        busy = any(s["state"] in (OPENING, CLOSING) or s["waiting"] for n, s in self.data["roles"].items() if n in self.cfg["roles"])
        return STEP_PAUSE if busy else QUIET_PAUSE

    # ---- opening ------------------------------------------------------------------------------------------

    def held(self, role, hands, now):
        """Why this role does not open now, or None."""
        r, s = self.cfg["roles"][role], self.data["roles"][role]
        if s["idle_openings"] >= self.cfg["openings_without_work"]:
            if not s["told_stop"]:
                s["told_stop"] = True
                self.tell_owner(role, f"{role} stays closed. It was opened {s['idle_openings']} times in a row without work, by "
                                      f"{self.who_opened(role)}. The other sessions go on. A line of yours in any room, or a "
                                      "new order for it, opens it again.")
            return STOPPED_ROLE
        self.data["openings"] = [t for t in self.data["openings"] if now - t < DAY]
        if len(self.data["openings"]) >= self.cfg["openings_a_day"]:
            if not self.data["told_all"]:
                self.data["told_all"] = True
                self.tell_owner(role, f"no session opens now. There were {len(self.data['openings'])} openings in 24 hours "
                                      "without a line of yours or an order that moved. A line of yours in any room, or a new "
                                      "order, opens them again.")
            return STOPPED_ALL
        if r["window"]:
            start, end = r["window"].split("-")
            here = dt.datetime.fromtimestamp(now, dt.timezone.utc).strftime("%H:%M")
            if not (start <= here < end if start <= end else here >= start or here < end):
                return f"only between {r['window']} UTC"
        if role in hands:
            return "it runs by hand"
        running = {n: self.cfg["roles"][n] for n, other in self.data["roles"].items()
                   if n in self.cfg["roles"] and (other["state"] != CLOSED or n in hands)}
        if any(o["agent"] == r["agent"] for o in running.values()):
            return "its agent runs already"
        if any(o["folder"] == r["folder"] and not (o["shares_folder"] and r["shares_folder"]) for o in running.values()):
            return "its folder is taken"
        if len(running) >= self.cfg["open_at_once"]:
            return "open at once"
        if len([t for t in s["starts"] if now - t < 3600]) >= self.cfg["starts_an_hour_each"]:
            return "starts in this hour"
        mark = self.cfg["stop_at_usage_percent"]
        if mark:
            try:
                reading = self.ask_usage(now)
            except (OSError, ValueError, subprocess.TimeoutExpired) as e:
                self.log("failed", role, what="usage", error=str(e)[:200])
                return "the usage could not be read"
            full = [w for w in reading["windows"].values() if w["percent"] >= mark]
            if full:        # an exact reading that names when the window starts anew holds until then
                until = max((w["resets"] for w in full if w["resets"]), default=None)
                if reading["exact"] and until:
                    self.data["usage_full"] = {"until": until, "mark": mark}
                return "at the usage limit"
            held = self.data.get("usage_full")
            if held and held["mark"] == mark and now < held["until"]:
                return "at the usage limit"
        return None

    def ask_usage(self, now):
        reading = self.harness.usage(now)
        self.data["windows"] = {"asked": now, "reading": reading}
        return reading

    def make_room(self, entries):
        """A role waits for a place: a finished session that stays only to save a fresh start gives its place."""
        for role, s in self.data["roles"].items():
            entry = entries.get(role)
            if s["state"] == CLOSING:
                return
            if s["state"] == OPEN and entry and entry.get("state") == "idle" and not entry.get("window_open") and self.finished(role):
                self.close(role, "finished")
                return

    def step(self):
        now = self.clock()
        self.hear(now)
        entries, hands, unknown = {}, {}, set()
        hand_entries, ended_entries = {}, {}       # for the report: a window's session, and one that has just ended
        for kind in sorted({r["set"] for r in self.cfg["roles"].values()}):
            read_too = sorted({w for r in self.cfg["roles"].values() if r["set"] == kind for w in r["by_hand"]}) if self.sender else None
            try:
                listed = self.harness.sessions(kind, self.folder, read_too)
            except (OSError, ValueError, subprocess.TimeoutExpired) as e:
                self.log("failed", what=f"the list of {kind}", error=str(e)[:200])
                unknown.add(kind)
                continue
            for role, r in self.cfg["roles"].items():
                if r["set"] != kind:
                    continue
                known = self.data["roles"][role]["id"]
                running = [e for e in listed if e.get("state") != "stopped"]
                mine = [e for e in running if e.get("name") == r["name"] or (known and e.get("id") == known)]
                if mine:
                    entries[role] = next((e for e in mine if e.get("id") == known), mine[0])
                counted = (self.data["roles"][role]["numbers"] or {}).get("session")
                for e in listed:
                    if counted and e.get("state") == "stopped" and report.identity(e) == counted:
                        ended_entries[role] = e
                for e in running:
                    name = str(e.get("name") or "")
                    if any(same_name(name, wanted) for wanted in r["by_hand"]):
                        hands[role] = name
                        if role not in hand_entries or report.identity(e) == counted:
                            hand_entries[role] = e
        # what runs is known before anything is opened: a role of a list that could not be asked is left as it is
        was_open = {n for n, s in self.data["roles"].items() if s["state"] != CLOSED}
        for role, r in self.cfg["roles"].items():
            if r["set"] not in unknown:
                self.keep(role, entries.get(role), hands.get(role), now)
        closed_now = {n for n in was_open if self.data["roles"][n]["state"] == CLOSED}
        waiting = [n for n in self.cfg["roles"] if self.data["roles"][n]["state"] == CLOSED and self.data["roles"][n]["waiting"]]
        for role in sorted(waiting, key=lambda n: self.data["roles"][n]["waiting"][0]["at"]):
            s = self.data["roles"][role]
            if unknown:         # any of them may hold this agent's session or this folder
                break
            why = self.held(role, hands, now)
            if why is None:
                if role in closed_now:      # its last form goes out first; those behind it wait too, so none takes its place
                    break
                s["tries"] = 0
                self.start(role, now)
                continue
            if why != s["held"]:
                s["held"] = why
                self.log("waits", role, why=why)
            if why == "open at once":
                self.make_room(entries)
        if self.sender:
            # a session that ended counts for itself only, never for the one that was opened after it
            for role, e in list(ended_entries.items()):
                if report.identity(e) != (self.data["roles"][role]["numbers"] or {}).get("session"):
                    del ended_entries[role]
            seen = {role: entries.get(role) or hand_entries.get(role) or ended_entries.get(role) for role in self.cfg["roles"]}
            self.quietly("report", self.tell_registry, now, seen, unknown)
        self.publish()
        self.save()

    def publish(self):
        """For the box: which names are closed and who may open them. Written when it changes."""
        if not self.box:
            return
        closed = sorted({name for role, r in self.cfg["roles"].items() if self.data["roles"][role]["state"] == CLOSED
                         for name in [role, *r["by_hand"]]})
        word = {"pid": os.getpid(), "may_open": self.cfg["may_open"], "closed": closed}
        if word != self.box_word:
            self.box_word = word
            self.quietly("the box's word", self.box.closed, word)

    # ---- the report ----------------------------------------------------------------------------------------

    def form_of(self, role, entry, now):
        r, s = self.cfg["roles"][role], self.data["roles"][role]
        numbers = s["numbers"]
        if entry and numbers:
            if s["by_hand"] and numbers["session"] and report.identity(entry) != numbers["session"]:
                numbers = s["numbers"] = report.new_numbers(None, now, False)       # another window took the role over
            report.take(numbers, entry, self.cfg["weights"])
        if s["state"] in (CLOSED, OPENING):
            state = s["state"]
        elif entry and entry.get("state") == "waiting":
            state = "waits"
        elif s["state"] == CLOSING:
            state = "closing"
        else:
            state = "works" if entry and entry.get("state") == "working" else "idle"
        if state != s["shown"]:
            s["shown"], s["shown_since"] = state, max(now, s["shown_since"])       # never goes back for a role
        hand, waiting = bool(s["by_hand"]), s["state"] == CLOSED and s["waiting"]
        first = next((t for t in s["waiting"] if t["kind"] != "keeper"), None) if waiting else None
        return report.form(state, s["shown_since"], hand, report.by_word(first, self.cfg["agents"]) if first else s["by"],
                           report.held_word(s["held"]) if waiting else None, numbers,
                           r["tokens"]["end_of_turn"] if state != "closed" and not hand else None, bool(self.cfg["weights"]),
                           s["calls"], None)

    def tell_registry(self, now, seen, unknown):
        """One form for each role: at a change, every 60 s while it works, else one role every 300 s as a sign of life."""
        for role, ok, value, sent in self.sender.take():
            if role not in self.data["roles"]:
                continue
            if not ok:
                if role in self.sent:
                    self.sent[role]["failed"] = True
                self.log("failed", role, what="form", error=value)
            elif value is not None:
                s = self.data["roles"][role]
                s["calls"] = [c for c in s["calls"] if c["n"] > min(value, sent)]
        forms = {role: self.form_of(role, seen.get(role), now) for role, r in self.cfg["roles"].items() if r["set"] not in unknown}
        keeper = self.keeper_part(now, forms)
        for role, body in forms.items():
            body["keeper"] = keeper
        self.forms.update(forms)
        due = []
        for role, body in forms.items():
            last, key = self.sent.get(role), report.change_of(body, self.data["roles"][role]["call_n"])
            if last is None or last["key"] != key or (now - last["at"] >= report.WORKS_EVERY and (body["state"] == "works" or last["failed"])):
                due.append(role)
        if not due and forms and now - self.told_at >= report.LIFE_EVERY:
            due = [next(iter(forms))]
        for role in due:
            self.sent[role] = {"key": report.change_of(forms[role], self.data["roles"][role]["call_n"]), "at": now, "failed": False}
            self.told_at = now
            self.sender.leave(role, self.cfg["roles"][role]["agent"], report.role_word(role), forms[role])

    def keeper_part(self, now, forms):
        """What every form says about the keeper itself."""
        asked = (self.data.get("windows") or {}).get("asked", 0)
        if self.cfg["usage"] and now - asked >= report.WINDOWS_EVERY:
            try:
                self.ask_usage(now)
            except (OSError, ValueError, subprocess.TimeoutExpired) as e:
                self.data["windows"] = dict(self.data.get("windows") or {}, asked=now)
                self.log("failed", what="usage", error=str(e)[:200])
        busy = any(body["state"] in ("opening", "works", "closing") for body in forms.values())
        part = {"next": report.WORKS_EVERY if busy else report.LIFE_EVERY, "stop": self.cfg["stop_at_usage_percent"], "ended": False}
        reading = (self.data.get("windows") or {}).get("reading")
        if reading:
            part.update(windows={name: {"percent": w["percent"], "resets": report.iso(w["resets"])} for name, w in reading["windows"].items()
                                 if not w["resets"] or w["resets"] > now},
                        measured=report.iso(reading["measured"]), exact=reading["exact"])
        return part

    def last_word(self, wait=10):
        """Somebody ended the keeper: each role's last form says so."""
        if not self.sender:
            return
        for role, body in self.forms.items():
            self.sender.leave(role, self.cfg["roles"][role]["agent"], report.role_word(role),
                              dict(body, keeper=dict(body["keeper"], ended=True)))
        self.sender.drain(wait)


# ---- Claude Code as the harness --------------------------------------------------------------------------------

USAGE_KEYS = (("new", "input_tokens"), ("written", "cache_creation_input_tokens"), ("read", "cache_read_input_tokens"),
              ("answers", "output_tokens"))
RECENT_ANSWERS = 50         # an answer's lines repeat its usage and stand close together


def read_record(path, kept, from_end=False):
    """What a session's record holds, read from where the last look ended: a record grows to gigabytes. `from_end`: the
    first look takes the end only, for a window's record, of which only what comes from now on is counted."""
    size, number = os.stat(path).st_size, os.stat(path).st_ino
    skip = False
    if not kept or kept.get("file") != number or kept["at"] > size or "by_model" not in kept:
        kept = {"file": number, "at": 0, "usage": [0] * len(USAGE_KEYS), "by_model": {}, "tokens": 0, "recent": []}
        if from_end and size > TAIL:
            kept["at"], skip = size - TAIL, True
    recent = dict(kept["recent"])
    with open(path, "rb") as f:
        f.seek(kept["at"])
        if skip:
            kept["at"] += len(f.readline())             # the rest of the line we landed in
        for raw in f:
            if not raw.endswith(b"\n"):
                break                                   # a line still being written: read it next time
            kept["at"] += len(raw)
            if b'"usage"' not in raw:
                continue
            try:
                message = json.loads(raw)["message"]
                usage = message["usage"]
                made = usage.get("cache_creation") or {}
                short, long = made.get("ephemeral_5m_input_tokens"), made.get("ephemeral_1h_input_tokens")
                if short is None and long is None:      # not said how long it is kept: as for an hour
                    short, long = 0, usage.get("cache_creation_input_tokens")
                five = [int(n or 0) for n in (usage.get("input_tokens"), short, long, usage.get("cache_read_input_tokens"),
                                              usage.get("output_tokens"))]
                answer, model = str(message.get("id") or kept["at"]), str(message.get("model") or "")
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
            for name, counts, sign in (recent.pop(answer, [model, [0] * 5]) + [-1], [model, five, 1]):
                total = kept["by_model"].get(name, [0] * 5)
                kept["by_model"][name] = [a + sign * b for a, b in zip(total, counts)]
                kept["usage"] = [a + sign * b for a, b in zip(kept["usage"], report.four(counts))]
            recent[answer] = [model, five]
            kept["tokens"] = sum(five)
            while len(recent) > RECENT_ANSWERS:
                del recent[next(iter(recent))]
    kept["recent"] = list(recent.items())
    return kept


def claude_entry(session, records, attached, kept, helpers=(), from_end=False, counted=None):
    """One entry of `claude agents --json` as the keeper reads it. `records` are the session's own, whose last answer is its
    size; `helpers` are its subagents', which count in the usage only. `kept` holds how far each was read; `counted` is
    [at work, all] of the helpers."""
    status = session.get("status")
    if not session.get("pid") and status not in ("busy", "idle", "waiting"):
        state = "stopped"       # no process and no status: it runs no more, whatever its "state" still says
    elif status == "waiting" or session.get("waitingFor"):
        state = "waiting"       # a person's turn. "state": "blocked" is not one: a session says it too when its turn has ended
    else:                       # a process with a status this does not know counts as at work: nothing is closed or opened over it
        state = "idle" if status == "idle" else "working"
    usage, tokens = [0] * len(USAGE_KEYS), 0
    models = {"models": {}, "helper_models": {}}
    for kind, paths in (("models", records), ("helper_models", helpers)):
        for path in paths:
            kept[path] = read_record(path, kept.get(path), from_end)
            usage = [a + b for a, b in zip(usage, kept[path]["usage"])]
            for model, five in kept[path]["by_model"].items():
                models[kind][model] = report.add(models[kind].get(model, [0] * 5), five)
            if kind == "models":
                tokens = kept[path]["tokens"]
    short = str(session.get("id") or "")
    return dict(models, id=short, name=session.get("name"), session=session.get("sessionId"), state=state, tokens=tokens,
                usage={name: n for (name, _key), n in zip(USAGE_KEYS, usage)}, helpers=counted or [0, 0],
                window_open=short in attached, look=f"claude attach {short}")


def helpers_of(folder, kept):
    """[at work, all] of a session's helpers, from the small descriptions beside their records."""
    at_work = all_of_them = 0
    for path in glob.glob(os.path.join(folder, "**", "*.meta.json"), recursive=True):
        all_of_them += 1
        if kept.get(path) is True:
            continue
        if read_json(path, {}).get("finished") is True:
            kept[path] = True
            continue
        try:
            at_work += time.time() - os.path.getmtime(path[:-len(".meta.json")] + ".jsonl") < HELPER_SILENT
        except OSError:
            at_work += 1        # just begun: no record yet
    return [at_work, all_of_them]


def attached_ids():
    """The sessions somebody has a window on: `claude attach <id>` among the processes."""
    out = set()
    for path in glob.glob("/proc/[0-9]*/cmdline"):
        try:
            with open(path, "rb") as f:
                words = f.read().split(b"\0")
        except OSError:
            continue
        if b"attach" in words[1:3] and any(b"claude" in os.path.basename(w) for w in words[:2]):
            out.add(words[words.index(b"attach") + 1].decode("utf-8", "replace"))
    return out


def ring(text):
    """One user message into this session's own inbox (Claude Code); True when it was handed over."""
    sock, token = os.environ.get("CLAUDE_CODE_MESSAGING_SOCKET"), os.environ.get("CLAUDE_CODE_MESSAGING_TOKEN")
    if not sock or not token:
        return False
    payload = (json.dumps({"type": "auth", "token": token}) + "\n"
               + json.dumps({"type": "user", "message": {"role": "user", "content": text}}) + "\n")
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(10)
            s.connect(sock)
            s.sendall(payload.encode())
            s.shutdown(socket.SHUT_WR)
            try:
                s.recv(1024)
            except OSError:
                pass
        return True
    except OSError:
        return False


def hear(prefix, ring, lives, pause=time.sleep):
    """A session's ear, started from its own shell so that it holds the session's own way in: it hands the session the
    keeper's sentences, and no other text, for as long as the session runs."""
    held = open(prefix + ".lock", "a")
    try:
        fcntl.flock(held.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return 0                                        # one ear is enough
    for old in glob.glob(glob.escape(prefix) + ".*.txt"):      # meant for an earlier session of this role
        os.unlink(old)
    while lives():
        for path in sorted(glob.glob(glob.escape(prefix) + ".*.txt")):
            with open(path, encoding="utf-8", errors="replace") as f:
                text = f.read(400)
            os.unlink(path)
            if text in (SAY_STATE, SAY_LONG):
                ring(text)
        pause(EAR_PAUSE)
    return 0


def listening(prefix):
    """True while an ear holds the lock for this prefix."""
    try:
        with open(prefix + ".lock") as f:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    except OSError:
        pass
    return False


def claude(command, rest=()):
    env = os.environ
    if command == "hear" and rest:
        pid = env.get("CLAUDE_PID", "")
        if not (pid.isdigit() and env.get("CLAUDE_CODE_MESSAGING_SOCKET") and env.get("CLAUDE_CODE_MESSAGING_TOKEN")):
            print("start the ear from the session's own shell: it needs what only the session hands on", file=sys.stderr)
            return 1
        return hear(rest[0], ring, lambda: os.path.exists(f"/proc/{pid}"))
    if command == "tell":
        prefix = os.path.join(env["KEEPER_KEPT"], "tell", env["KEEPER_NAME"])
        if not listening(prefix):
            print("no ear: the session did not start one", file=sys.stderr)
            return 1
        with open(f"{prefix}.{time.time_ns()}.txt", "w", encoding="utf-8") as f:
            f.write(env["KEEPER_TEXT"])
        return 0
    if command == "start":
        with open(env["KEEPER_BRIEF"], encoding="utf-8") as f:
            brief = f.read()
        if env.get("KEEPER_KEPT"):
            os.makedirs(os.path.join(env["KEEPER_KEPT"], "tell"), mode=0o700, exist_ok=True)
            ear = shlex.join(["python3", "-I", os.path.abspath(__file__), "claude", "hear",
                              os.path.join(env["KEEPER_KEPT"], "tell", env["KEEPER_NAME"])])
            brief += ("\nBefore anything else, run this once, so the keeper can ask you for your state:\n"
                      f"setsid nohup {ear} > /dev/null 2>&1 < /dev/null &\n")
            again = shlex.join(["python3", "-I", os.path.abspath(__file__), "fresh"])
            brief += ("\nIf your next piece should begin in a fresh session: write your state, run "
                      f"`{again}` once, and end your turn.\n")
        argv = ["claude", "--bg", "--name", env["KEEPER_NAME"], "--append-system-prompt", brief,
                "--settings", json.dumps({"worktree": {"bgIsolation": "none"}})]
        if env.get("KEEPER_MODEL"):
            argv += ["--model", env["KEEPER_MODEL"]]
        if env.get("KEEPER_EFFORT") in EFFORTS:
            argv += ["--effort", env["KEEPER_EFFORT"]]
        r = subprocess.run(argv + ["Read the note above and begin."], cwd=env["KEEPER_FOLDER"], capture_output=True, text=True,
                           timeout=COMMAND_TIMEOUT)
        found = re.search(r"backgrounded\W+([0-9a-f]{6,})", r.stdout)
        if r.returncode != 0 or not found:
            print((r.stderr or r.stdout).strip()[-200:], file=sys.stderr)
            return 1
        print(found.group(1))
        return 0
    if command == "list":
        r = subprocess.run(["claude", "agents", "--json", "--all"], capture_output=True, text=True, timeout=COMMAND_TIMEOUT)
        if r.returncode != 0:
            return 1
        home = os.path.join(os.path.expanduser("~/.claude/projects"), "*")
        attached = attached_ids()
        where = os.path.join(env["KEEPER_KEPT"], "claude_read.json") if env.get("KEEPER_KEPT") else None
        kept = read_json(where, {}) if where else {}
        entries = []
        hand = json.loads(env.get("KEEPER_HAND") or "[]")       # windows whose records the report needs
        for s in json.loads(r.stdout):
            name = str(s.get("name") or "")
            own = name.startswith("keeper-")
            if own or any(same_name(name, wanted) for wanted in hand):
                sid = glob.escape(str(s.get("sessionId")))
                below = os.path.join(home, sid, "subagents")
                entries.append(claude_entry(s, glob.glob(os.path.join(home, f"{sid}.jsonl")), attached, kept,
                                            glob.glob(os.path.join(below, "**", "*.jsonl"), recursive=True), from_end=not own,
                                            counted=helpers_of(below, kept)))
            elif name:
                entries.append(claude_entry(s, [], attached, {}))       # a role may run by hand: its record is not read
        if where:
            write_json(where, {path: v for path, v in kept.items() if os.path.exists(path)})
        print(json.dumps(entries))
        return 0
    if command == "stop":
        return subprocess.run(["claude", "stop", env["KEEPER_ID"]], timeout=COMMAND_TIMEOUT).returncode
    print("keeper.py claude start|list|stop|tell|hear PREFIX", file=sys.stderr)
    return 2


# ---- the command line -----------------------------------------------------------------------------------------

def keeper_folder(cfg):
    return os.path.join(cfg["base"], "keeper")


def lock_of(folder):
    """The open lock file while no keeper runs for this folder, else None."""
    f = open(os.path.join(folder, "lock"), "a")
    try:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


def run(cfg):
    folder = keeper_folder(cfg)
    os.makedirs(folder, mode=0o700, exist_ok=True)
    held = lock_of(folder)
    if held is None:
        raise Refused("a keeper runs already for this list")
    keeper = Keeper(cfg, folder, Chat(cfg), Harness(cfg), box=Box(BOX) if BOX else None)
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: setattr(keeper, "ended", True))
    keeper.log("keeper started")
    while not keeper.ended:
        try:
            keeper.step()
        except Exception as e:      # noqa: BLE001: one bad step never ends the keeper
            keeper.log("failed", what="a step", error=f"{type(e).__name__}: {e}"[:300])
        if not keeper.ended:
            time.sleep(keeper.pause())
    keeper.save()
    keeper.last_word()
    keeper.log("keeper ended: the sessions go on")
    held.close()
    return 0


def say_fresh(args, path):
    """`fresh`: the role and the keeper's folder come from what the keeper put into the session's own environment."""
    role, folder = os.environ.get("KEEPER_ROLE"), os.environ.get("KEEPER_KEPT")
    if path:
        folder = keeper_folder(load_list(path))
    if not role or not folder:
        raise Refused("only a session that the keeper opened can ask for a fresh one")
    if args and args != [role]:
        raise Refused(f"a session asks for its own role only, and yours is {role}")
    free = lock_of(folder) if os.path.isdir(folder) else None       # the lock is free while no keeper runs
    if free or not os.path.isdir(folder):
        if free:
            free.close()
        raise Refused("no keeper runs for this list")
    os.makedirs(os.path.join(folder, "asks"), mode=0o700, exist_ok=True)
    session = (os.environ.get("CLAUDE_CODE_SESSION_ID") or "")[:8]
    write_json(os.path.join(folder, "asks", f"{time.time_ns()}.json"), {"do": "fresh", "role": role, "session": session})
    print(f"asked: when this session is next idle it is closed and a fresh one is opened for {role}")
    return 0


def whose(folder):
    """`keeper.py owner FOLDER`: the number of the account whose agent signed in at that chat client folder, for the list's
    "owner". The agent itself is asked who made it."""
    folder = os.path.abspath(folder)
    link = read_json(os.path.join(folder, "link.json"), {})
    if not str(link.get("me") or "").startswith("did:"):
        raise Refused(f"{folder} is no folder of a chat client (theprotocol_chat.py init)")
    status, body, _ = chat_client().Link(folder, None).http("GET", "/api/v1/agents/me")
    number = body.get("creator_developer_id") if status == 200 and isinstance(body, dict) else None
    if not isinstance(number, int):
        raise Refused(f"the registry did not say whose agent signed in there (HTTP {status})")
    print(f"developer:{number}")
    return 0


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        if args[:1] == ["claude"]:
            return claude(args[1] if len(args) > 1 else "", args[2:])
        path = None
        if "--list" in args[:-1]:
            i = args.index("--list")
            path = args[i + 1]
            del args[i:i + 2]
        sub = args.pop(0) if args else ""
        if sub == "owner" and len(args) == 1 and not path:
            return whose(args[0])
        if sub == "fresh":
            return say_fresh(args, path)
        if sub not in ("check", "run", "status", "open", "close", "end") or not path:
            print(__doc__.split("\n\n")[1], file=sys.stderr)
            return 2
        cfg = load_list(path)
        folder = keeper_folder(cfg)
        if sub == "check":
            print(f"the list is read: {len(cfg['roles'])} role(s) of {len(cfg['agents'])} agent(s)")
            return 0
        if sub == "run":
            return run(cfg)
        os.makedirs(folder, mode=0o700, exist_ok=True)      # by itself: makedirs gives its mode to the last folder only
        os.makedirs(os.path.join(folder, "asks"), mode=0o700, exist_ok=True)
        running = lock_of(folder)
        if running is not None:
            running.close()
        if sub == "status":
            data = read_json(os.path.join(folder, "state.json"), {})
            roles = data.get("roles") or {}
            print("the keeper runs" if running is None else "no keeper runs")
            for name in cfg["roles"]:
                s = dict(fresh_role(), **(roles.get(name) or {}))
                since = f" since {stamp(s['since'])}" if s["since"] else ""
                count = f", {s['idle_openings']} of {cfg['openings_without_work']} openings without work"
                waits = f", {len(s['waiting'])} waiting" + (f" ({s['held']})" if s["held"] else "") if s["waiting"] else ""
                print(f"- {name}: {s['state']}{since}{count}{waits}")
            day = len([t for t in data.get("openings") or [] if time.time() - t < DAY])
            print(f"all roles: {day} of {cfg['openings_a_day']} openings in 24 hours without your line or a moved order")
            return 0
        if running is not None:
            raise Refused("no keeper runs for this list")
        role = args[0] if args else None
        if sub != "end" and role not in cfg["roles"]:
            raise Refused(f"{sub} ROLE: the list knows {', '.join(cfg['roles'])}")
        write_json(os.path.join(folder, "asks", f"{time.time_ns()}.json"), {"do": sub, "role": role})
        print("asked the keeper")
        return 0
    except Refused as e:
        print(f"REFUSED: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
