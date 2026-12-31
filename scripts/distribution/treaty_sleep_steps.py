#!/usr/bin/env python3
"""90-SL (V0691): the three steps of the partner network's sleep in a treaty run (treaty_run.py --steps).

    look       the FIRST step after the waking: reads what the last leave left, the switch's state file and the meanwhile record, has the
               flow look at every piece at once, judges the rows (treaty_sleep.py), and then ends what that leave left under way, piece by
               piece, also when the network never slept (its rows NOT MEASURED then): look.json
    leave      the LAST step before the sleep: ends an earlier leave not yet ended (a second run came before the sleep; if that cannot be
               ended, nothing new is left and the old file stays), then leaves one piece per call and writes each piece's references
               into the kept file the moment the call returns, so a leave that dies halfway leaves everything it made findable. The kept
               file under --sleep-dir, a copy in the run folder (left.json)
    meanwhile  ALONE, outside any hold, while the partner sleeps (the switch starts it: run ... --when-asleep): asks the state file before
               EACH act and acts only while it reads "asleep"; writes per act the time, the state seen, the reference and what A answered;
               judges nothing; once per leave file; only the acts of the rows the run's kind measures

The acts live in AgentVault's treaty package (federation_suite/treaty/sleep.py) and run inside A's registry, like the console's flow;
`flow(phase, payload)` is that call (treaty_run.py run_sleep_flow), passed in so the steps are tested against stand-ins. A call that
failed raises FlowFailed with what the flow had written before it failed (`partial`).
"""
import json
import os
import secrets
import string
import time

import treaty_sleep as ts


class FlowFailed(RuntimeError):
    """A flow call that did not end: its words, and what it had written before (`partial`, e.g. the references of what it made)."""

    def __init__(self, words, partial=None):
        super().__init__(words)
        self.partial = partial if isinstance(partial, dict) else {}


class EndFailed(RuntimeError):
    """Pieces of a leave that could not be ended: {piece: why}. The kept file stays open with them."""

    def __init__(self, failed):
        super().__init__("; ".join(f"{k}: {v}" for k, v in failed.items()))
        self.failed = failed


class LeaveRed(RuntimeError):
    """leave did what it could and wrote it, and is red: the reasons."""


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def write_whole(path, data, mode=0o640):
    """The file written whole: a tmp file beside it, then a rename, so a reader never meets half of it."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1, default=str)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def paths(a):
    return {"left": ts.left_path(a.b, a.sleep_dir), "meanwhile": ts.meanwhile_path(a.b, a.sleep_dir),
            "store": ts.store_path(a.b, a.sleep_dir), "state": a.network_state or ts.state_path(a.b)}


def kind_of(left):
    return (left or {}).get("kind") or ts.SHORT


def pieces(kind):
    """The pieces leave leaves in a run of `kind`: one per row that run measures inside A's registry (the host's own rows apart)."""
    return tuple(k for k in ts.ROW_KEYS if ts.part_of(k, kind) and k not in ts.HOST_ROWS)


def host_rows(kind):
    """The rows of a run of `kind` the host measures itself while look runs."""
    return tuple(k for k in ts.HOST_ROWS if ts.part_of(k, kind))


def _why(e):
    return f"{type(e).__name__}: {str(e)[:240]}"


def new_word():
    """The run's own word, in small letters only: it stands in every title the acts write, and a notice is compared with its digits taken
    out, so each run's notices differ from the last run's."""
    return "".join(secrets.choice(string.ascii_lowercase) for _ in range(10))


def end_left(a, left, flow, why, clock=now_iso):
    """Ends what `left` left under way, one call per piece (the flow accepts what waits, takes back what was only authorized, releases
    what was held, retires the throwaways); each ended piece moves from refs to ended_refs in the kept file at once, and the file is
    marked ended when no reference is left. A piece that could not be ended stays, the file stays open, and EndFailed names it: the next
    look or leave tries again. Returns what the flow said per piece."""
    if not ts.needs_ending(left):
        return {"ended": "nothing to end"}
    left = dict(left)
    refs, ended, said, failed = dict(left.get("refs") or {}), dict(left.get("ended_refs") or {}), {}, {}
    for key in list(refs):
        try:
            said[key] = flow("end", {"piece": key, "refs": refs[key], "why": why, "word": left.get("word") or new_word(), "kind": kind_of(left)})
            ended[key] = refs.pop(key)
        except Exception as e:  # noqa: BLE001 - kept in the file and raised below; the other pieces are still ended
            failed[key] = _why(e)
        left.update(refs=refs, ended_refs=ended)
        write_whole(paths(a)["left"], left)
    if failed:
        left["end_failed"] = {k: f"{clock()}: {v}" for k, v in failed.items()}
        write_whole(paths(a)["left"], left)
        raise EndFailed(failed)
    left.pop("end_failed", None)
    left.update(ended_at=clock(), ended_by=why)
    write_whole(paths(a)["left"], left)
    return said


def step_look(a, folder, flow, clock=now_iso, watch=None, **kw):
    """`watch(sleep, call)`: runs the look `call` and the host's own reading beside it, answering (what look answered, the host's rows);
    only for a kind of run with rows the host measures (the operator's sign-in)."""
    p = paths(a)
    left, left_why = ts.read_json(p["left"])
    state, state_why = ts.read_state(p["state"])
    record, _ = ts.read_json(p["meanwhile"])
    left_at, kind = (left or {}).get("left_at"), kind_of(left)
    sleep, why = (ts.the_sleep(state, left_at) if left else (None, f"nothing was left before a sleep ({left_why})"))
    if sleep is None and left and state is None:
        why = f"{why}: {state_why}"
    done = ts.acts_done(record, left_at)
    out = {"left_at": left_at, "kind": kind, "sleep": sleep, "why_not": why, "not_left": (left or {}).get("not_left") or {},
           "meanwhile": {"acts_done": sorted(done), "ended_because": (record or {}).get("ended_because")
                         if (record or {}).get("left_at") == left_at else None}}
    seen, releases = {}, None
    if sleep is not None:
        payload = {"refs": left.get("refs") or {}, "sleep": sleep, "kind": kind, "acts": (record or {}).get("acts") or [],
                   "within": {k: ts.row_of(k)["within"] for k in pieces(kind)}, "word": left.get("word") or ""}
        hosts, mine = host_rows(kind), {}
        try:
            if hosts and watch is not None:
                got, mine = watch(sleep, lambda: flow("look", payload) or {})
            else:
                got = flow("look", payload) or {}
        except FlowFailed as e:              # what it had seen before it failed stays; the rest says why
            got, out["look_failed"] = e.partial or {}, str(e)[:300]
            mine = getattr(e, "host_rows", None) or mine
        except Exception as e:  # noqa: BLE001 - every row it did not see is NOT MEASURED with the reason, and the work is still ended
            got, out["look_failed"] = {}, _why(e)
            mine = getattr(e, "host_rows", None) or mine
        seen, releases = dict(got.get("rows") or {}), got.get("releases")
        for key in hosts:
            seen[key] = (mine or {}).get(key) or {"measured": False, "why": "the host read nothing for it" if watch is not None
                                                   else "no host reading was given to this look"}
        for key, why_not_left in out["not_left"].items():
            seen.setdefault(key, {"measured": False, "why": f"not left before the sleep: {why_not_left}"})
        if out.get("look_failed"):
            for key in pieces(kind):
                seen.setdefault(key, {"measured": False, "why": f"look could not look: {out['look_failed']}"})
    out["releases"] = releases
    out["rows"] = ts.judge_all(seen, sleep, releases, done, why_not=why, kind=kind)
    if left:
        try:
            out["ended"] = end_left(a, left, flow, "looked after the sleep" if sleep else f"no sleep of this leave: {why}", clock)
        except EndFailed as e:          # kept in look.json and in the file; the next look or leave ends it first
            out["ended"] = {"failed": e.failed}
    write_whole(os.path.join(folder, "look.json"), out)
    counts = {}
    for r in out["rows"]:
        counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1
    return counts


def step_leave(a, folder, flow, clock=now_iso, **kw):
    p = paths(a)
    kind = getattr(a, "sleep_kind", None) or ts.SHORT
    earlier, _ = ts.read_json(p["left"])
    ended = None
    if ts.needs_ending(earlier):
        try:
            ended = end_left(a, earlier, flow, "a new leave began before the network slept", clock)
        except EndFailed as e:
            raise LeaveRed(f"the earlier leave of {earlier.get('left_at')} could not be ended ({e}); it stays as it is and nothing new "
                           "is left") from None
    left = {"version": ts.LEFT_VERSION, "network": a.b, "kind": kind, "left_at": clock(), "run": os.path.abspath(folder), "word": new_word(), "refs": {},
            "not_left": {}, "completed_at": None}
    write_whole(p["left"], left)                 # first, so whatever the first piece makes is written into an existing file
    red = []
    for key in pieces(kind):
        refs = {}
        try:
            refs = (flow("leave", {"piece": key, "kind": kind, "word": left["word"]}) or {}).get("refs") or {}
        except FlowFailed as e:
            refs = (e.partial or {}).get("refs") or {}
            left["not_left"][key] = str(e)[:300]
        except Exception as e:  # noqa: BLE001 - this piece is not left; the others are
            left["not_left"][key] = _why(e)
        if refs:
            left["refs"][key] = refs
        write_whole(p["left"], left)             # at once: a leave that dies at the next piece leaves this one findable
    left["completed_at"] = clock()
    write_whole(p["left"], left)
    write_whole(os.path.join(folder, "left.json"), {**left, "ended_before": ended})
    if left["not_left"]:
        red.append("not left: " + "; ".join(f"{k} ({v[:160]})" for k, v in left["not_left"].items()))
    if red:
        raise LeaveRed(" | ".join(red))
    return f"left {len(left['refs'])} pieces under way ({kind} run)" + (", the earlier leave ended first" if ended is not None else "")


def step_meanwhile(a, folder, flow, clock=now_iso, **kw):
    p = paths(a)
    left, _ = ts.read_json(p["left"])
    earlier, _ = ts.read_json(p["meanwhile"])
    refusal = ts.meanwhile_refusal(left, earlier)
    if not refusal and not ts.needs_ending(left):
        refusal = f"the leave of {left.get('left_at')} holds nothing under way any more ({left.get('ended_by') or 'no references'})"
    if refusal:
        return f"refused: {refusal}"
    order = ts.meanwhile_order(kind_of(left))
    record = {"version": ts.LEFT_VERSION, "left_at": left["left_at"], "kind": kind_of(left), "started_at": clock(), "acts": [],
              "ended_at": None, "ended_because": None}
    write_whole(p["meanwhile"], record)                        # first, so a second meanwhile refuses even if this one dies
    for i, act in enumerate(order):
        state, state_why = ts.read_state(p["state"])
        ok, why = ts.may_act(state) if state is not None else (False, state_why)
        if not ok:
            record["ended_because"] = f"{why}: not done: {', '.join(order[i:])}"
            break
        at = clock()
        try:
            ans = flow("meanwhile", {"act": act, "refs": left.get("refs") or {}, "kind": kind_of(left), "word": left.get("word") or ""}) or {}
        except Exception as e:  # noqa: BLE001 - an act that raised is written as what it is, never judged here
            ans = {"status": None, "words": f"the act raised {_why(e)}"}
        record["acts"].append({"act": act, "at": at, "state_seen": state.get("state"), "ref": ans.get("ref"),
                               "status": ans.get("status"), "words": str(ans.get("words") or "")[:300]})
        write_whole(p["meanwhile"], record)
    else:
        record["ended_because"] = "done" if order else f"a {kind_of(left)} run has no act while the partner sleeps"
    record["ended_at"] = clock()
    write_whole(p["meanwhile"], record)
    write_whole(os.path.join(folder, "meanwhile.json"), record)
    return f"{len(record['acts'])} acts; {record['ended_because']}"
