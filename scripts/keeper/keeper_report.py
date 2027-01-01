# SPDX-License-Identifier: Apache-2.0
"""keeper_report.py: what the keeper tells the owner's registry about the sessions, in numbers and fixed words.

One form for each role of an agent. Its shape is the registry's. No text of a session, no path, no title of a helper
and no name of a model goes into it. What a session used is counted here, from what its records gained between two looks, and
weighed for each model by the owner's list. Standard library only.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import threading

WORKS_EVERY = 60            # a role that works says so again, and a form that did not arrive is tried again
LIFE_EVERY = 300            # with nobody working, one role gives a sign of life
WINDOWS_EVERY = 600         # the plan's two windows, asked for the form
MAX_CALLS = 50
ROLE_WORD = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")
WINDOWS = ("week", "five_hours")
HELD = {"paused after rings in a row": "rings", "stopped after openings without work": "rings",
        "no openings left for the day": "rings", "it runs by hand": "window", "its agent runs already": "agent",
        "its folder is taken": "folder", "open at once": "places", "starts in this hour": "starts",
        "at the usage limit": "usage", "the usage could not be read": "unread"}


def iso(epoch):
    return None if epoch is None else dt.datetime.fromtimestamp(int(epoch), dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def epoch_of(value):
    """A moment as seconds since 1970, from a number or an ISO text with its zone; None for anything else."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    try:
        moment = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment.timestamp() if moment.tzinfo else None


def role_word(role):
    """The role's name in the agent's own address: "atlas/writer" is "writer", a role without a slash is "main"."""
    return role.split("/", 1)[1] if "/" in role else "main"


def held_word(why):
    if not why:
        return None
    return "hours" if why.startswith("only between") else HELD.get(why)


def by_word(what, agents):
    """Who called: the owner, an order, an agent of the same owner by its DID, or "other". A guest is never named."""
    if what.get("kind") == "order":
        return "order"
    if what.get("kind") == "owner":
        return "owner"
    who = what.get("by")
    if who == "owner":
        return "owner"
    return agents[who]["me"] if who in agents else "other"


def read_usage(out, now):
    """The usage command's answer: JSON with the plan's two windows, or a bare number, which is the week."""
    try:
        data = json.loads(out.strip())
    except ValueError:
        data = None
    windows, exact, measured = {}, False, now
    if isinstance(data, dict):
        for name in WINDOWS:
            window = data.get(name)
            percent = window.get("percent") if isinstance(window, dict) else None
            if not isinstance(percent, (int, float)) or isinstance(percent, bool) or percent < 0:
                continue
            resets = epoch_of(window.get("resets"))
            if resets is None or resets > now:          # a window whose time has passed says nothing
                windows[name] = {"percent": float(percent), "resets": resets}
        exact, measured = data.get("exact") is True, epoch_of(data.get("measured")) or now
    else:
        found = re.search(r"\d+(\.\d+)?", out)
        if found:
            windows = {"week": {"percent": float(found.group(0)), "resets": None}}
    if not windows:
        raise ValueError("the usage command named no window")
    return {"windows": windows, "exact": exact, "measured": measured}


# ---- what a session used ----------------------------------------------------------------------------------------

def add(a, b):
    return [x + y for x, y in zip(a, b)]


def four(five):
    """New, written (for 5 minutes and for an hour), read again, answers."""
    return [five[0], five[1] + five[2], five[3], five[4]]


def weigh(model, five, weights):
    """The same four, weighed; None without weights or for a model the list does not know."""
    weight = next((w for piece, w in weights["models"].items() if piece in model), None) if weights else None
    if weight is None:
        return None
    return four([n * part * weight for n, part in zip(five, weights["parts"])])


def models_of(entry):
    """({model: five counts} of the session, the same of its helpers) as the harness lists them. A harness that only gives
    the four counts gives them for a model that nobody knows."""
    if isinstance(entry.get("models"), dict):
        return entry["models"], entry.get("helper_models") or {}
    usage = entry.get("usage")
    if isinstance(usage, dict):
        return {"": [usage.get("new") or 0, 0, usage.get("written") or 0, usage.get("read") or 0, usage.get("answers") or 0]}, {}
    return {}, {}


def identity(entry):
    return str(entry.get("id") or entry.get("session") or entry.get("name") or "")


def new_numbers(session, opened, started):
    """`started`: the keeper started this session, so all it used counts; else what it used from the first look on."""
    return {"session": session, "opened": opened, "started": started, "last": None, "used": [0] * 4, "weighed": [0] * 4,
            "unknown": False, "helpers_used": [0] * 4, "helpers_weighed": [0] * 4, "helpers": [0, 0], "memory": None}


def take(numbers, entry, weights):
    """Adds what the session's records gained since the last look. A record that is read anew and shows less adds nothing."""
    own, helpers = models_of(entry)
    numbers["session"] = numbers["session"] or identity(entry)
    if numbers["last"] is None:
        numbers["last"] = {"own": {}, "helpers": {}} if numbers["started"] else {"own": own, "helpers": helpers}
    for kind, models in (("own", own), ("helpers", helpers)):
        last = numbers["last"][kind]
        if sum(map(sum, models.values())) < sum(map(sum, last.values())):
            numbers["last"][kind] = dict(models)
            continue
        for model, five in models.items():
            gained = [max(0, a - b) for a, b in zip(five, last.get(model, [0] * 5))]
            if not any(gained):
                continue
            weighed = weigh(model, gained, weights)
            numbers["unknown"] = numbers["unknown"] or weighed is None
            for prefix in ("", "helpers_")[:2 if kind == "helpers" else 1]:
                numbers[prefix + "used"] = add(numbers[prefix + "used"], four(gained))
                if weighed is not None:
                    numbers[prefix + "weighed"] = add(numbers[prefix + "weighed"], weighed)
        numbers["last"][kind] = dict(last, **models)
    if isinstance(entry.get("helpers"), list):
        numbers["helpers"] = [int(n) for n in entry["helpers"][:2]]
    numbers["memory"] = entry.get("tokens") or numbers["memory"]


# ---- the form ----------------------------------------------------------------------------------------------------

def form(state, since, hand, by, held, numbers, mark, weighs, calls, keeper):
    live = state != "closed"
    body = {"state": state, "since": iso(since), "opened": None, "hand": hand, "by": by, "held": held, "memory": None,
            "mark": mark, "helpers": [0, 0], "used": None, "calls": [{"n": c["n"], "at": iso(c["at"]), "by": c["by"]} for c in calls],
            "keeper": keeper}
    if numbers:
        at_work, all_of_them = numbers["helpers"]
        body.update(opened=iso(numbers["opened"]), memory=numbers["memory"] if live else None,
                    helpers=[at_work if live else 0, all_of_them], used=numbers["used"], helpers_used=numbers["helpers_used"])
        if weighs and not numbers["unknown"]:
            body.update(weighed=[round(n, 1) for n in numbers["weighed"]],
                        helpers_weighed=[round(n, 1) for n in numbers["helpers_weighed"]])
    return body


def change_of(body, call_n):
    """What makes a form worth sending at once: not the counters, which grow all the time and go with the next one."""
    return json.dumps([body[k] for k in ("state", "since", "opened", "hand", "by", "held", "helpers", "mark")]
                      + [call_n, body["keeper"]["stop"]])


# ---- sending -----------------------------------------------------------------------------------------------------

class Sender:
    """Sends the forms from a thread of its own, so that the keeper never waits. Of each session of a role only the newest
    form is kept: the last one of a closed session does not give way to the first of the next."""

    def __init__(self, send):
        self.send = send                # (agent, role word, form) -> the registry's answer; raises when it did not arrive
        self.pending, self.answers = {}, []
        self.busy = False
        self.cond = threading.Condition()
        self.thread = None

    def leave(self, role, agent, word, body):
        with self.cond:
            self.pending[role, body["opened"]] = (agent, word, body)
            if self.thread is None:
                self.thread = threading.Thread(target=self.work, daemon=True)
                self.thread.start()
            self.cond.notify_all()

    def take(self):
        """(role, True, the last call number kept or None, the highest number sent) or (role, False, why, ...)."""
        with self.cond:
            answers, self.answers = self.answers, []
        return answers

    def drain(self, seconds):
        """True when nothing waits to be sent; waits that long at most."""
        with self.cond:
            return self.cond.wait_for(lambda: not self.pending and not self.busy, timeout=seconds)

    def work(self):
        while True:
            with self.cond:
                self.cond.wait_for(lambda: self.pending)
                key = next(iter(self.pending))
                role, (agent, word, body) = key[0], self.pending.pop(key)
                self.busy = True
            sent = max((c["n"] for c in body["calls"]), default=0)
            try:
                answer = self.send(agent, word, body)
                kept = answer.get("last_call")
                result = (role, True, kept if isinstance(kept, int) else None, sent)
            except (Exception, SystemExit) as e:        # the chat link ends a process for a broken state: the form is dropped
                result = (role, False, f"{type(e).__name__}: {e}"[:200], sent)
            with self.cond:
                self.answers.append(result)
                self.busy = False
                self.cond.notify_all()
