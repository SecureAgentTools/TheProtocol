#!/usr/bin/env python3
"""90-SL (V0691): what is under way when the partner network goes to sleep, and who looks after it. The pure part.

Every sleep of the partner network is a test. A treaty run leaves work under way as its last step (`leave`), acts on the awake side while
the partner sleeps (`meanwhile`, run outside any hold, only while the switch's state file says asleep), and the next run wakes the
network and looks first whether each piece came through (`look`). Paper: DESIGN_90SN.md section 4 (internal).

The switch (90-SW, scripts/distribution/partner_switch.py) keeps one state file per network, written whole (form agreed with its author):

    {"version": 1, "network": ..., "state": "awake"|"asleep"|"stopping"|"starting", "since": ..., "by": ..., "until": ...|null,
     "image": ..., "peer_image": ..., "trust_safe_until": ...,
     "last_sleep": {"stopped_at": ..., "start_at": ..., "doors_at": ...|null, "could_not_run": null|"<reason>"}}

`meanwhile` asks the state file before EACH act: only "asleep" lets an act run, and when the network woke in between it ends there and says
which acts it did not do. Per act it writes the time, the state it saw, the reference and what A answered (status and words); it judges
nothing (a 503 or "not confirmed" while the partner sleeps is an answer to keep). It runs once per leave file: a second one refuses and
names the time of the first. The switch starts it when the last holder lets go (`run ... --when-asleep COMMAND`); by hand it stays possible.

No work is left lying. After it has looked, `look` ends what the leave file left under way (accepts what waits, takes back what was only
authorized, releases what was held) and marks the file ended, also when the network never slept (then every row is NOT MEASURED). A
`leave` that finds a file not yet ended (a second run came before the network slept, and the switch kept only the later run's meanwhile)
ends that one first.

`look` takes the true length of the sleep from it (start_at - stopped_at) and counts each row's time from doors_at ("the doors answer").
A sleep belongs to the work `leave` left only when it stopped after leave wrote. Anything else (the network awake without a sleep after
the leave, a sleep that never got its doors back, nothing left) leaves every row NOT MEASURED, saying which.

A row that a run of this kind can never measure is NOT PART OF THIS RUN: it names the reason and the run that measures it, stands in a group
of its own on the page and never counts for the exit code (NOT MEASURED is kept for what should have been measured and was not). The kind
is written at leave (`short`, every run; `long`, the eight-day run; `operator`, the operator's evening) and read by meanwhile and look.

A row whose repair is not built yet (the paper's 2.3, 2.7, 2.8) says what is true today: OPEN with the repair's name when today's outcome
is seen, RED when neither today's nor the repaired outcome is. It turns when the repair comes: the order that builds it writes the release
into REPAIRED_IN in the same commit. It is never left out and never green for the wrong reason.
"""
import datetime
import json
import os

STATE_DIR = "/var/lib/theprotocol/partner_switch"       # 90-SW's, one file per network
LEFT_DIR = "/var/lib/theprotocol/treaty_sleep"          # what leave left, one file per network; the run folder keeps a copy
STATE_VERSION = 1
LEFT_VERSION = 1

GREEN, RED, OPEN, NOT_MEASURED, NOT_PART = "GREEN", "RED", "OPEN", "NOT MEASURED", "NOT PART OF THIS RUN"
SHORT, LONG, OPERATOR = "short", "long", "operator"
KINDS = (SHORT, LONG, OPERATOR)
TREATY_RUNS = (SHORT, LONG)
NO_ACT_BETWEEN_ROOTS = "no act between two roots"

#: the release that brings each repair the rows wait for (None: not built yet). The repairing order sets it in the same commit:
#: 2.3 "said once" marks came with 90-NF in V0690 (migration 0347); 2.7 comes with 91-SI; 2.8 is not decided.
REPAIRED_IN = {"2.3": 690, "2.7": None, "2.8": None}

#: 2.7 "silence is no answer": until it is built, a room line waits for the hourly try once the partner was silent this long
ROOM_LINE_SILENCE_S = 5 * 3600 + 43 * 60

# The rows of the paper's table. `meanwhile`: the row needs an act on the awake side while the partner sleeps. `within`: seconds from
# "the doors answer". `good`: the words both sides read when it came through. `today`: what is true while `repair` is not built.
# `runs`: the kinds of run that measure it; any other run states it NOT PART OF THIS RUN with `elsewhere` (the reason, the run that does).
ROWS = (
    {"key": "room_lines", "left": "a room line each way, one more written while it sleeps", "meanwhile": True,
     "good": ("there once, in order",), "within": 3600, "within_repaired": 120, "repair": "2.7",
     "today": ("waiting",), "today_when": "slept_over_silence",
     "runs": (OPERATOR,), "elsewhere": (f"{NO_ACT_BETWEEN_ROOTS} (chat is not an act of a treaty)", "measured in the operator's evening")},
    {"key": "payment_lost", "left": "a payment to the partner whose answer is lost, then the stop", "meanwhile": False,
     "good": ("there once", "back once"), "within": 600, "repair": None,
     "runs": (), "elsewhere": ("a payment is over in half a minute, long before any stop",
                               "lost answers are measured by the lost-answer run (90-VL), a stop with payments running by 90-TA")},
    {"key": "payment_asleep", "left": "a payment pressed while it sleeps; the same press again after the waking", "meanwhile": True,
     "good": ("arrived once",), "within": 600, "repair": None, "runs": TREATY_RUNS},
    {"key": "agent_authorized", "left": "an agent payment, only authorized", "meanwhile": False,
     "good": ("lapsed, the payer has everything",), "within": 120, "repair": None, "runs": TREATY_RUNS},
    {"key": "agent_taken_up", "left": "an agent payment, taken up", "meanwhile": False,
     "good": ("paid once",), "within": 300, "repair": "2.8", "today": ("went unpaid, only the payer's side was told", "went unpaid, both told"),
     "today_until": {"went unpaid, only the payer's side was told": "2.8, and 92-CN point 7 for the payee's side"}, "today_when": "always",
     "runs": TREATY_RUNS},
    {"key": "guild_order", "left": "a Guild order, handed in; accepted while it sleeps", "meanwhile": True,
     "good": ("settled",), "within": 300, "repair": None, "runs": TREATY_RUNS},
    {"key": "contract_milestone", "left": "a contract between the two; a milestone released while it sleeps", "meanwhile": True,
     "good": ("paid once",), "within": 300, "repair": None, "runs": TREATY_RUNS},
    {"key": "treaty_service", "left": "one service of the treaty off while it sleeps, another off and on again", "meanwhile": True,
     "good": ("the same doors",), "within": 600, "repair": None,
     "runs": (LONG,), "elsewhere": ("a treaty act switches only with the awake registry's settings and a recreate", "measured in the long sleep")},
    {"key": "delegation", "left": "a delegation withdrawn while it sleeps", "meanwhile": True,
     "good": ("refused at its first use",), "within": 60, "repair": None,
     "runs": (OPERATOR,), "elsewhere": (f"{NO_ACT_BETWEEN_ROOTS} (a delegation crosses to a peer, a partner root is none)",
                                        "measured in the operator's evening")},
    {"key": "sign_in", "left": "the operator's identity agent signs in at its parent again (read on the host)", "meanwhile": False,
     "good": ("signed in again",), "within": 120, "repair": None,
     "runs": (OPERATOR,), "elsewhere": (f"{NO_ACT_BETWEEN_ROOTS} (an operator signs in at its own parent)", "measured in the operator's evening")},
    {"key": "first_to_parent", "left": "the first payment from the operator to its parent after the waking", "meanwhile": False,
     "good": ("arrived once",), "within": 300, "repair": None,
     "runs": (OPERATOR,), "elsewhere": (f"{NO_ACT_BETWEEN_ROOTS} (a payment between an operator and its parent)", "measured in the operator's evening")},
    {"key": "first_to_operator", "left": "then the first payment from the parent to its operator (counted from its own first press)",
     "meanwhile": False, "good": ("arrived once",), "within": 300, "repair": None,
     "runs": (OPERATOR,), "elsewhere": (f"{NO_ACT_BETWEEN_ROOTS} (a payment between an operator and its parent)", "measured in the operator's evening")},
    {"key": "notices", "left": "the bell: the unread rows, counted", "meanwhile": False,
     "good": ("no notice twice",), "within": 300, "repair": "2.3", "today": ("a notice twice",), "today_when": "always", "runs": TREATY_RUNS},
)
ROW_KEYS = tuple(r["key"] for r in ROWS)
HOST_ROWS = ("sign_in",)    # measured by the host itself (treaty_sleep_signin.py), never left or ended inside A's registry
SIGNED_IN = "signed in again"

#: the acts meanwhile does on the awake side, per row that needs one (a row is measured only when every act of its own was done)
MEANWHILE_ACTS = {"room_lines": ("room_line_written",), "payment_asleep": ("payment_pressed",), "guild_order": ("order_accepted",), "contract_milestone": ("milestone_released",),
                  "treaty_service": ("service_off", "service_off_on"), "delegation": ("delegation_withdrawn",)}
MEANWHILE_ORDER = tuple(act for key in ROW_KEYS for act in MEANWHILE_ACTS.get(key, ()))


def part_of(key, kind):
    """Whether a run of `kind` measures the row."""
    return kind in row_of(key)["runs"]


def meanwhile_order(kind):
    """The acts meanwhile does in a run of `kind`: only those of the rows that run measures."""
    return tuple(act for key in ROW_KEYS if part_of(key, kind) for act in MEANWHILE_ACTS.get(key, ()))


def not_part(key, kind):
    """The row's verdict in a run that does not measure it: the reason and where it is measured."""
    row = row_of(key)
    why, where = row.get("elsewhere") or ("", "")
    if kind not in KINDS:
        why, where = f"the run's kind {kind!r} is none of {', '.join(KINDS)}", "no run of that kind exists"
    return {"row": key, "left": row["left"], "repair": row["repair"], "verdict": NOT_PART, "said": f"{why}; {where}", "where": where}


def parse_ts(value):
    """An ISO 8601 UTC time with Z, to the second, as an aware datetime; None for anything else."""
    if not isinstance(value, str):
        return None
    try:
        return datetime.datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
    except ValueError:
        return None


def iso(dt):
    return dt.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def state_path(network, folder=STATE_DIR):
    return os.path.join(folder, f"{network}.json")


def left_path(network, folder=LEFT_DIR):
    return os.path.join(folder, f"{network}.json")


def meanwhile_path(network, folder=LEFT_DIR):
    return os.path.join(folder, f"{network}.meanwhile.json")


def store_path(network, folder=LEFT_DIR):
    """The host's copy of the acts' store (the throwaways' sign-ins), beside the left file: a registry made anew between two phases gets
    it back. Root only, 0600, never printed."""
    return os.path.join(folder, f"{network}.parties.json")


def needs_ending(left):
    """Whether a leave file still holds work under way: a reference of a piece left (each is written the moment its piece exists, so a
    leave that died halfway leaves what it made findable), and not marked ended."""
    return bool(left) and bool(left.get("refs")) and not parse_ts(left.get("ended_at"))


def may_act(state):
    """meanwhile's question before each act: (True, "") only while the switch says asleep, else (False, what it says)."""
    if state is None:
        return False, "no state of the switch to read"
    if state.get("state") != "asleep":
        return False, f"the partner network is {state.get('state')!r} since {state.get('since')}"
    return True, ""


def meanwhile_refusal(left, earlier):
    """Why meanwhile may not run on this leave file ("" when it may): nothing left, or a meanwhile already ran on it."""
    if not left or not parse_ts(left.get("left_at")):
        return "nothing was left before a sleep (no leave file)"
    if earlier and earlier.get("left_at") == left.get("left_at"):
        return f"a meanwhile ran on this leave file already, at {earlier.get('started_at')}"
    return ""


def acts_done(record, left_at):
    """The acts a meanwhile record holds an answer for (any status: an answer is kept, never judged here), when it belongs to the work
    left at `left_at`; an empty set when there is no record of this leave."""
    if not record or record.get("left_at") != left_at:
        return set()
    return {a.get("act") for a in record.get("acts") or [] if a.get("act") and a.get("status") is not None}


def read_json(path):
    """(the file's object, "") or (None, why it could not be read)."""
    try:
        with open(path, encoding="utf-8") as fh:
            got = json.load(fh)
    except FileNotFoundError:
        return None, f"{path} does not exist"
    except (OSError, ValueError) as e:
        return None, f"{path} could not be read ({type(e).__name__})"
    return (got, "") if isinstance(got, dict) else (None, f"{path} holds no object")


def read_state(path):
    """The switch's state, or None and why: a file of another version is not guessed at."""
    state, why = read_json(path)
    if state is None:
        return None, why
    if state.get("version") != STATE_VERSION:
        return None, f"the switch's state file is version {state.get('version')!r}, this reads {STATE_VERSION}"
    return state, ""


def the_sleep(state, left_at):
    """The sleep that followed the work leave left at `left_at`: {"stopped_at", "start_at", "doors_at", "slept_s"} and "", or None and
    why every row stays NOT MEASURED."""
    if state is None:
        return None, "no state of the switch to read"
    if state.get("state") != "awake":
        return None, f"the partner network is {state.get('state')!r}, not awake: look runs after the waking"
    last = state.get("last_sleep")
    if not isinstance(last, dict):
        return None, "the partner network never slept"
    stopped, start, doors = (parse_ts(last.get(k)) for k in ("stopped_at", "start_at", "doors_at"))
    left = parse_ts(left_at)
    if left is None:
        return None, "nothing was left before a sleep (no leave of an earlier run)"
    if stopped is None or start is None:
        return None, "the switch's last sleep names no stop and start time"
    if stopped <= left:
        return None, f"the partner network has not slept since the work was left at {left_at} (its last stop: {last.get('stopped_at')})"
    if last.get("could_not_run"):
        return None, f"the waking could not run: {last.get('could_not_run')}"
    if doors is None:
        return None, "the partner's doors have not answered since the waking"
    if start < stopped or doors < start:
        return None, "the switch's times are out of order (stop, start, doors)"
    return {"stopped_at": iso(stopped), "start_at": iso(start), "doors_at": iso(doors),
            "slept_s": int((start - stopped).total_seconds())}, ""


def repaired(repair, releases):
    """Whether `repair` is in both registries' releases ({"A": 690, "B": 690}): a repair one side lacks is not built for the row."""
    need = REPAIRED_IN.get(repair) if repair else None
    if repair is None:
        return True
    if need is None:
        return False
    return all(isinstance(r, int) and r >= need for r in (releases or {}).values()) and bool(releases)


def row_of(key):
    for r in ROWS:
        if r["key"] == key:
            return r
    raise KeyError(key)


def releases_read(releases):
    """Whether both registries' releases were read ({"A": 691, "B": 691})."""
    return isinstance(releases, dict) and all(isinstance(releases.get(k), int) for k in ("A", "B"))


def _after(ts_from, ts_to):
    return int((ts_to - ts_from).total_seconds())


def judge(key, seen, sleep, releases=None, done_acts=None, kind=SHORT):
    """One row's verdict from what look saw of it, in a run of `kind` (a row that kind does not measure is NOT PART OF THIS RUN first).

    seen: {"measured": bool, "why": str, "word_a": str, "word_b": str, "once": bool, "final": bool, "own_at": ISO or None,
           "through_at": ISO or None, "absent_at": ISO or None, "detail": str}
      word_a / word_b  what each side reads of the piece (the same word on both sides, or it is RED)
      once             one row under its reference on each ledger, delta 0.0 on both sides, no letter left
      final            the word is an end (a notice twice), not a piece still on its way
      own_at           the product's own time of the piece coming through (settled_at, the ledger row's time, the expiry), where it has one
      through_at       when look first saw it through (None: never)
      absent_at        the last time look saw it NOT through (None: never)
      due_at           a time of the piece's own before which it is not due (the authorization's end), where it has one

    The time counts from the doors, or from the piece's own due time when that is later (else a pause shorter than that time reads RED
    for a right product). The product's own time decides where there is one. Without it a late look decides nothing: a piece that was
    already through at a first look later than its limit is NOT MEASURED ("too late to say"); RED is a piece seen NOT there after its
    limit, or whose own time lies beyond it. A piece whose own time or first sight lies before the stop was not under way while the
    partner slept: NOT MEASURED, "through before the partner slept".
    """
    row = row_of(key)
    if not part_of(key, kind):
        return not_part(key, kind)
    out = {"row": key, "left": row["left"], "repair": row["repair"]}
    if sleep is None:
        return {**out, "verdict": NOT_MEASURED, "said": "no sleep to measure"}
    missing = [act for act in MEANWHILE_ACTS.get(key, ()) if act not in (done_acts or set())]
    if missing:
        return {**out, "verdict": NOT_MEASURED,
                "said": f"not done on the awake side while it slept: {', '.join(missing)}" if done_acts else
                "nothing was done on the awake side while it slept (no meanwhile record of this leave)"}
    seen = seen or {}
    if not seen.get("measured"):
        return {**out, "verdict": NOT_MEASURED, "said": seen.get("why") or "look recorded nothing for this row"}
    a, b = str(seen.get("word_a") or ""), str(seen.get("word_b") or "")
    detail = seen.get("detail") or ""
    if a != b:
        return {**out, "verdict": RED, "said": f"the two sides say different things: A {a!r}, B {b!r}. {detail}".strip()}
    if row["repair"] and REPAIRED_IN.get(row["repair"]) is not None and not releases_read(releases):
        return {**out, "verdict": NOT_MEASURED, "said": f"which release each side runs could not be read, so whether {row['repair']} "
                f"(V0{REPAIRED_IN[row['repair']]}) is in is unknown"}
    fixed = repaired(row["repair"], releases)
    within = row.get("within_repaired", row["within"]) if (row["repair"] and fixed) else row["within"]
    today_applies = row["repair"] and not fixed and (
        row.get("today_when") == "always" or (row.get("today_when") == "slept_over_silence" and sleep["slept_s"] > ROOM_LINE_SILENCE_S))
    stopped, due = parse_ts(sleep["stopped_at"]), parse_ts(seen.get("due_at"))
    own, through, absent = (parse_ts(seen.get(k)) for k in ("own_at", "through_at", "absent_at"))
    early = next((t for t in (own, through, due) if t is not None and t < stopped), None)
    if early is not None:               # its own time, its first sight or its due time before the stop: it was not under way
        return {**out, "verdict": NOT_MEASURED, "said": f"through before the partner slept ({iso(early)}, the stop {sleep['stopped_at']}): "
                "it was not under way while it slept"}
    if today_applies and a in row.get("today", ()):
        until = row.get("today_until", {}).get(a, row["repair"])
        return {**out, "verdict": OPEN, "said": f"what is true today, until {until} is built: {a!r}. {detail}".strip()}
    doors = max(parse_ts(sleep["doors_at"]), due) if due is not None else parse_ts(sleep["doors_at"])
    since = "the doors answered" if doors == parse_ts(sleep["doors_at"]) else "the piece was due"
    late = absent is not None and _after(doors, absent) > within
    if a not in row["good"]:
        not_good = f"both sides read {a!r}, not {' or '.join(map(repr, row['good']))}"
        if seen.get("final"):
            return {**out, "verdict": RED, "said": f"{not_good}. {detail}".strip()}
        if late:
            return {**out, "verdict": RED, "said": f"{not_good}, {_after(doors, absent)} s after {since} (its limit {within} s). "
                    f"{detail}".strip()}
        return {**out, "verdict": NOT_MEASURED, "said": f"{not_good} at the last look, "
                + (f"{_after(doors, absent)} s after {since}" if absent else "at no time look wrote") + f", before its limit of {within} s"}
    if seen.get("once") is not True:
        return {**out, "verdict": RED, "said": f"{a!r}, but not once: {detail or 'a second row, a delta or a letter left'}"}
    if own is not None:
        took = _after(doors, own)
        if took > within:
            return {**out, "verdict": RED, "said": f"{a!r}, by its own time {took} s after {since}, more than {within} s"}
        return {**out, "verdict": GREEN, "said": f"{a!r}, once, by its own time {max(took, 0)} s after {since} (within {within} s)"}
    if through is None:
        return {**out, "verdict": NOT_MEASURED, "said": f"{a!r}, but look wrote no time it saw it"}
    took = _after(doors, through)
    if took <= within:
        return {**out, "verdict": GREEN, "said": f"{a!r}, once, seen {max(took, 0)} s after {since} (within {within} s)"}
    if late:
        return {**out, "verdict": RED, "said": f"still not there {_after(doors, absent)} s after {since} (its limit {within} s); "
                f"through only {took} s after them"}
    return {**out, "verdict": NOT_MEASURED, "said": f"{a!r}, once, but looked {took} s after {since}, too late to say (its limit {within} s)"}


def judge_all(seen_rows, sleep, releases=None, done_acts=None, why_not="", kind=SHORT):
    """Every row, in the paper's order. With no sleep, every row this run measures is NOT MEASURED with `why_not`; the others are NOT PART
    OF THIS RUN either way."""
    if sleep is None:
        return [not_part(r["key"], kind) if not part_of(r["key"], kind) else
                {"row": r["key"], "left": r["left"], "repair": r["repair"], "verdict": NOT_MEASURED, "said": why_not or "no sleep to measure"}
                for r in ROWS]
    return [judge(r["key"], (seen_rows or {}).get(r["key"]), sleep, releases, done_acts, kind) for r in ROWS]
