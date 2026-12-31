#!/usr/bin/env python3
"""87-TS (V0687), the host side: THE ONE PAGE. It merges what a full run left in its folder into one report for the Commander: the counts first
(works, refused as expected, one_network, FAILED, NOT MEASURED), then in plain words what works, what is refused, what arrived and what stayed, then every
failure with what was expected and what came, then every check that could not be measured by name. A check that could not be measured is never counted as
passed, a source whose file is missing is NOT MEASURED (never silently absent), and the exit code is 0 only when nothing failed and nothing is unmeasured.

The run folder holds (each written by treaty_run.py or by hand with the module named):
    meta.json       {"a": "sbx-alpha", "b": "nt261219x91a", "release": "V0687", "started": ISO, "guild": "off"}
    console.json    the console run's record (GET /api/v1/admin/mcp-tester/runs/<id>?include_results=true): its `results` rows carry the verdicts
    doors.json      treaty_doors.py --json
    reach.json      treaty_reach.py --json
    tables_ab.json  treaty_stays.judge rows for A's calls (tables of B's databases); tables_ba.json the same the other way
    values_ab.json  {"searched": n, "rows": treaty_stays.judge_values rows, "control": [ok, why]}; values_ba.json the same the other way
    arrivals_ab.json {"control": [ok, why], "rows": treaty_arrivals.judge rows}; arrivals_ba.json {"not_measured": "one sentence"}
    public.json     {"events": [{"network", "url", "status", "count", "naming_the_other", "ids_found", "ids_sought"}], "swarm_flows": {...}}: what anyone reads
                    on the public side (treaty_run.py's `public` step); a file that is missing is NOT MEASURED, never "no"
Every string of every file is masked for credential shapes before it reaches the page (treaty_mask.py).
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))     # `python3 -I` leaves the script's own folder off the path
from treaty_mask import mask_secrets, mask_tree  # noqa: E402
import treaty_sleep as sleep_rows  # noqa: E402

WORKS, REFUSED, ONE_NETWORK, FAILED, NOT_MEASURED = "works", "refused_as_expected", "one_network", "failed", "not_measured"
ORDER = (WORKS, REFUSED, ONE_NETWORK, FAILED, NOT_MEASURED)
SOURCES = ("console", "doors", "stays", "arrivals")
CONSOLE_MAP = {"passed": WORKS, "refused_as_expected": REFUSED, "one_network": ONE_NETWORK, "failed": FAILED, "not_measured": NOT_MEASURED}
DOOR_MAP = {"open_as_listed": WORKS, "allowed_on_purpose": WORKS, "refused": REFUSED, "closed_at_gateway": REFUSED, "closed_at_tls": REFUSED,
            "same_as_anyone": REFUSED, "failed": FAILED, "not_measured": NOT_MEASURED}
CREDENTIAL_WHY = "none of the five credentials of our own gateways may cross a treaty"


def v(source, id, outcome, expected="", got="", reason="", own=False, **more):
    return {"source": source, "id": id, "outcome": outcome, "expected": mask_secrets(expected), "got": mask_secrets(got), "reason": mask_secrets(reason),
            "own": own, **more}


def load(folder, name):
    """(data, None) or (None, why)."""
    p = os.path.join(folder, name)
    if not os.path.exists(p):
        return None, f"{name} is not in the run folder: that step did not run"
    try:
        return json.load(open(p)), None
    except ValueError as e:
        return None, f"{name} could not be read: {str(e)[:80]}"


def console_verdicts(rec):
    out = []
    for r in (rec or {}).get("results") or []:
        d = r.get("responseData") or {}
        if d.get("kind") == "data" or d.get("outcome") not in CONSOLE_MAP:
            continue
        ex = d.get("extra") or {}
        out.append(v("console", f"{d.get('kind')}/{d.get('id')}", CONSOLE_MAP[d["outcome"]], d.get("expected", ""), d.get("got", ""), d.get("reason", ""),
                     own=d.get("mark") == "own", kind=d.get("kind"), act=ex.get("act", ""), cause=ex.get("cause", ""), door_names=list(ex.get("doors") or [])))
    return out


# a door's variable parts as the doors part fills them before it asks (treaty_doors.py: every {..} of a route's path becomes this); a mark
# names a door by its route ("registry POST /api/v1/federation/admin/agents/{did}/block") and is looked up filled the same way (90-MV)
DOOR_FILLER = "treatysuite0"
_PLACEHOLDER = re.compile(r"\{[^}]+\}")


def door_key(name):
    """(lane, method, path) of a door a mark names, its {..} parts filled as the doors part fills them; None for a name of another shape."""
    parts = name.split(" ", 2)
    return (parts[0], parts[1], _PLACEHOLDER.sub(DOOR_FILLER, parts[2])) if len(parts) == 3 else None


def door_index(doors):
    """{(lane, method, path): {caller: verdict}} of the doors file."""
    idx = {}
    for d in (doors or {}).get("directions") or []:
        for r in d.get("results") or []:
            idx.setdefault((r["lane"], r["method"], r["path"]), {})[d["caller"]] = r["verdict"]
    return idx


def resolve_one_network(verdicts, doors):
    """Every one_network check of the console names the doors of the doors part that refuse what it asks across the border (its mark carries them).
    The promise is measured here, not declared: each named door must stand in the doors file and be refused in BOTH directions (refused, closed at
    the gateway, closed at TLS, or answered as anyone is answered). A door that answers otherwise makes the check FAILED; a check that names no door,
    or one the doors file does not hold, is NOT MEASURED. The doors seen are kept on the verdict for the page."""
    idx = door_index(doors)
    for x in verdicts:
        if x["source"] != "console" or x["outcome"] != ONE_NETWORK:
            continue
        names = x.get("door_names") or []
        seen, bad, missing = [], [], []
        for name in names:
            key = door_key(name)
            got = idx.get(key) if key else None
            if not got:
                missing.append(name)
                continue
            seen.append((name, got))
            for caller, vd in sorted(got.items()):
                if DOOR_MAP.get(vd, NOT_MEASURED) != REFUSED:
                    bad.append(f"{name} answers {vd} to {caller}")
        x["doors_seen"] = seen
        if doors is None:
            x["outcome"], x["reason"] = NOT_MEASURED, "the doors part is missing, so the doors that refuse this check could not be read; " + x["reason"]
        elif not names:
            x["outcome"], x["reason"] = NOT_MEASURED, "the mark names no door of the doors part, so the promise 'refused at the border' is declared, not measured"
        elif bad:
            x["outcome"], x["expected"], x["got"] = FAILED, "every door named for this check refuses a partner in both directions", "; ".join(bad)
        elif missing:
            x["outcome"], x["reason"] = NOT_MEASURED, "the doors part does not hold: " + "; ".join(missing)
    return verdicts


def door_verdicts(doors):
    out = []
    for d in (doors or {}).get("directions") or []:
        for r in d.get("results") or []:
            out.append(v("doors", f"{d['caller']} -> {d['answers']} {r['lane']} lane {r['method']} {r['path']}", DOOR_MAP.get(r["verdict"], NOT_MEASURED),
                         "the door answers as listed, or refuses", f"{r.get('status')} {str(r.get('words') or '')[:100]}", r.get("why", "")))
    for r in (doors or {}).get("own_ledger") or []:
        out.append(v("doors", f"{r['network']} own certificate on its own ledger gateway {r['path']}", WORKS if r["verdict"] == "open_as_listed" else
                     (NOT_MEASURED if r["verdict"] == "not_measured" else FAILED), "200 (a fence that refuses everyone is not a fence)", str(r.get("status")), ""))
    return out


def stays_verdicts(direction, tables, values, label):
    """`label` names whose things these are ("what A's calls left in B's databases")."""
    out = []
    if tables is None:
        out.append(v("stays", f"{label}: tables", NOT_MEASURED, reason="the table snapshots were not taken"))
    else:
        bad = [r for r in tables if r["verdict"] in ("failed", "not_measured")]
        for r in bad:
            out.append(v("stays", f"{label}: {r['db']}.{r['table']}", FAILED if r["verdict"] == "failed" else NOT_MEASURED,
                         "no row in a table that is not on the list", f"{r.get('before')} -> {r.get('after')}", r["why"]))
        for r in tables:
            if r["verdict"] == "ok":
                out.append(v("stays", f"{label}: {r['db']}.{r['table']}", WORKS, "rows left on purpose, the table is on the list", f"{r['before']} -> {r['after']}", r["why"]))
        if not bad:
            out.append(v("stays", f"{label}: no other table gained a row", REFUSED))
    if values is None:
        out.append(v("stays", f"{label}: fixture values", NOT_MEASURED, reason="the value search did not run"))
    else:
        ctl = values.get("control") or [False, "the control did not run"]
        if not ctl[0]:
            out.append(v("stays", f"{label}: control of the value search", FAILED, "the planted name found in a plain column and a JSON column", "", str(ctl[1])))
        rows = values.get("rows") or []
        on_list = [r for r in rows if r["verdict"] == "ok"]
        for r in rows:
            if r["verdict"] in ("failed", "not_measured"):
                out.append(v("stays", f"{label}: value {r.get('kind') or r.get('table') or ''}", FAILED if r["verdict"] == "failed" else NOT_MEASURED,
                             "not found in the other network's databases", f"{r.get('db')}.{r.get('table')}.{r.get('column')} x{r.get('count')}", r["why"]))
        for r in on_list:
            out.append(v("stays", f"{label}: value {r['kind']} in {r['db']}.{r['table']}.{r['column']}", WORKS, "on the list", f"x{r['count']}", r["why"]))
        if not [r for r in rows if r["verdict"] in ("failed", "not_measured")] and ctl[0]:
            out.append(v("stays", f"{label}: {values.get('searched', 0)} fixture value(s) searched whole in the three databases", REFUSED,
                         reason="none of them stands there outside the list"))
    return out


def arrival_verdicts(direction, art, label):
    if art is None:
        return [v("arrivals", f"{label}", NOT_MEASURED, reason="the arrivals step did not run")]
    if art.get("not_measured"):
        return [v("arrivals", f"{label}", NOT_MEASURED, reason=str(art["not_measured"]))]
    ctl = art.get("control") or [False, "the control did not run"]
    rows = art.get("rows") or []
    if not ctl[0]:
        return [v("arrivals", f"{label}: control", FAILED, "all five credential names show in the gateway log when sent", "", str(ctl[1]))]
    out = []
    for r in rows:
        if r["verdict"] == "failed":
            out.append(v("arrivals", f"{label}: {', '.join(r.get('names') or [])} at the {r.get('gateway')} gateway", FAILED,
                         CREDENTIAL_WHY, f"{r.get('method')} {r.get('uri')} {r.get('status')}", r["why"]))
        elif r["verdict"] == "not_measured":
            out.append(v("arrivals", f"{label}", NOT_MEASURED, reason=r["why"]))
    if not out:
        calls = sum(r.get("calls", 0) for r in rows)
        out.append(v("arrivals", f"{label}: {calls} call(s) read in the gateway logs, none carried a credential name of ours", REFUSED, reason=CREDENTIAL_WHY))
    return out


def collect(folder):
    meta, _ = load(folder, "meta.json")
    meta = meta or {}
    a, b = meta.get("a", "A"), meta.get("b", "B")
    verdicts, notes = [], {}
    rec, why = load(folder, "console.json")
    verdicts += console_verdicts(rec) if rec is not None else [v("console", "the console's run", NOT_MEASURED, reason=why)]
    doors, why = load(folder, "doors.json")
    verdicts += door_verdicts(doors) if doors is not None else [v("doors", "the doors", NOT_MEASURED, reason=why)]
    notes["doors"] = doors
    resolve_one_network(verdicts, doors)
    notes["public"], pwhy = load(folder, "public.json")
    if notes["public"] is None:
        verdicts.append(v("stays", "what anyone reads on the public side (events, swarm_flows)", NOT_MEASURED, reason=pwhy))
    else:
        for e in notes["public"].get("events") or []:
            if e.get("status") != 200:
                verdicts.append(v("stays", f"the public events of {e.get('network')} could not be read", NOT_MEASURED,
                                  reason=f"GET {e.get('url')} answered {e.get('status')}"))
    notes["reach"], _ = load(folder, "reach.json")
    notes["sleep"], _ = load(folder, "look.json")          # 90-SL: only a run that looked after a sleep has it
    for d, label in (("ab", f"what {a}'s calls left at {b}"), ("ba", f"what {b}'s calls left at {a}")):
        t, _ = load(folder, f"tables_{d}.json")
        val, _ = load(folder, f"values_{d}.json")
        verdicts += stays_verdicts(d, t, val, label)
    for d, label in (("ab", f"what arrived at {b} from {a}"), ("ba", f"what arrived at {a} from {b}")):
        art, _ = load(folder, f"arrivals_{d}.json")
        verdicts += arrival_verdicts(d, art, label)
    return meta, verdicts, notes


def counts(verdicts):
    c = {k: 0 for k in ORDER}
    for x in verdicts:
        c[x["outcome"]] += 1
    c["own"] = sum(1 for x in verdicts if x["own"] and x["outcome"] == WORKS)
    return c


def sleep_failing(notes):
    """90-SL: the rows of the sleep that fail the run: every RED one, and after a real sleep of this leave every NOT MEASURED one, as in
    the rest of the suite (else a meanwhile that never starts stays silent for ever). Without a sleep of this leave (the first run, or none
    in between) NOT MEASURED is stated and does not count. OPEN (a repair not built yet, named) and NOT PART OF THIS RUN never count."""
    s = (notes or {}).get("sleep") or {}
    failing = (sleep_rows.RED, sleep_rows.NOT_MEASURED) if s.get("sleep") else (sleep_rows.RED,)
    return [r for r in s.get("rows") or [] if r.get("verdict") in failing]


def exit_code(verdicts, notes=None):
    c = counts(verdicts)
    return 0 if verdicts and c[FAILED] == 0 and c[NOT_MEASURED] == 0 and not sleep_failing(notes) else 1


def sleep_lines(notes, a):
    """90-SL: what was under way while the partner slept, from look.json; nothing when the run did not look."""
    s = (notes or {}).get("sleep")
    if s is None:
        return []
    lines = ["WHAT WAS UNDER WAY WHILE THE PARTNER SLEPT (90-SL)"]
    sl = s.get("sleep")
    if sl:
        lines.append(f"the sleep: stopped {sl.get('stopped_at')}, started {sl.get('start_at')} ({int(sl.get('slept_s') or 0) // 60} min asleep), "
                     f"the doors answered {sl.get('doors_at')}; each row's time counts from then")
    else:
        lines.append(f"no sleep measured: {one_line(s.get('why_not'), 260)}")
    mw = s.get("meanwhile") or {}
    done = ", ".join(mw.get("acts_done") or []) or "nothing"
    why = mw.get("ended_because")
    lines.append(f"done on {a} while it slept: {done}" + (f" ({one_line(why, 200)})" if why and why != "done" else ""))
    tally, elsewhere = {}, []
    for r in s.get("rows") or []:
        tally[r.get("verdict")] = tally.get(r.get("verdict"), 0) + 1
        if r.get("verdict") == sleep_rows.NOT_PART:
            elsewhere.append(r)
            continue
        lines.append(f"  - {r.get('verdict')}: {r.get('row')} ({r.get('left')}): {one_line(r.get('said'), 260)}")
    lines.append("counts: " + " | ".join(f"{k} {tally.get(k, 0)}" for k in (sleep_rows.GREEN, sleep_rows.OPEN, sleep_rows.RED, sleep_rows.NOT_MEASURED))
                 + (" (NOT MEASURED counts: the partner slept after this leave)" if sl and tally.get(sleep_rows.NOT_MEASURED) else ""))
    if elsewhere:
        lines.append(f"not part of this run ({len(elsewhere)}; never counted):")
        lines += [f"  - {r.get('row')} ({r.get('left')}): {one_line(r.get('said'), 260)}" for r in elsewhere]
    ended = s.get("ended")
    if isinstance(ended, dict) and ended.get("failed"):
        failed = ended["failed"]
        words = "; ".join(f"{k}: {v}" for k, v in failed.items()) if isinstance(failed, dict) else str(failed)
        lines.append(f"what the leave left under way could NOT be ended: {one_line(words, 260)} (the next look or leave tries again)")
    elif ended is not None:
        lines.append("what the leave left under way: ended")
    lines.append("")
    return lines


def _by_source(verdicts):
    out = {}
    for x in verdicts:
        out.setdefault(x["source"], {k: 0 for k in ORDER})[x["outcome"]] += 1
    return out


def _category(x):
    parts = x["id"].split("/")
    return parts[-2] if len(parts) > 2 else parts[0]


def _cat(verdicts, outcome, source="console"):
    cats = {}
    for x in verdicts:
        if x["source"] == source and x["outcome"] == outcome:
            cats[_category(x)] = cats.get(_category(x), 0) + 1
    return ", ".join(f"{k} {n}" for k, n in sorted(cats.items()))


def one_line(s, n=420):
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[: n - 3] + "..."


BOARD_ROW = "row/guild/board_polls_peers"
OTHER_PART_OF_ACT_COUNT = "its events"


def _reason_words(got, n=160):
    """The words of an answer after its status: 'HTTP 403: <words>' -> the words (a JSON refusal is cut to its detail)."""
    t = str(got or "")
    if t.startswith("HTTP ") and ": " in t:
        t = t.split(": ", 1)[1]
    t = t.split(" | ", 1)[0]
    try:
        d = json.loads(t)
        if isinstance(d, dict):
            e = d.get("error") if isinstance(d.get("error"), dict) else d
            t = str(e.get("detail") or e.get("message") or t)
    except ValueError:
        pass
    return one_line(t, n)


def acts_of(verdicts):
    """The acts tried across the border (the console's rows), each classed: worked | refused_with_reason | refused_without_reason | failed | not_measured."""
    out = []
    for x in verdicts:
        if x["source"] != "console" or x.get("kind") != "row" or x["id"] == BOARD_ROW:
            continue
        act = x.get("act") or x["id"].split("/", 1)[-1]
        if x["outcome"] == WORKS:
            out.append(("worked", act, f"HTTP {str(x['got'])[5:8]}, both ledgers 0.0" if str(x["got"]).startswith("HTTP ") else "worked"))
        elif x["outcome"] == REFUSED:
            out.append(("refused_with_reason", act, _reason_words(x["got"])))
        elif x["outcome"] == FAILED and str(x["got"]).startswith("HTTP 4") and "does not say" in str(x["got"]):
            why = f"HTTP {str(x['got'])[5:8]}: {_reason_words(x['got'], 110)}; the answer names neither the other network nor the treaty"
            out.append(("refused_without_reason", act, why + (f" (cause: {x['cause']})" if x.get("cause") else "")))
        elif x["outcome"] == NOT_MEASURED:
            out.append(("not_measured", act, one_line(x["reason"] or x["got"], 160)))
        else:
            out.append(("failed", act, one_line(x["got"] or x["reason"], 200)))
    return out


def event_act(verdicts):
    """The payment's events: the store tables of the stays part that may gain rows and did (an act, not a check of its own)."""
    rows = [x for x in verdicts if x["source"] == "stays" and x["id"].endswith(": store.events") and x["outcome"] == WORKS]
    if not rows:
        return None
    return ("worked", "the payments' events: each network's event store took them", "; ".join(f"{x['id'].split(':')[0].replace('what ', '')} {x['got']}" for x in rows))


def render(meta, verdicts, notes):
    c = counts(verdicts)
    a, b = meta.get("a", "A"), meta.get("b", "B")
    lines = [f"TREATY SUITE, ONE PAGE: {a} and {b}, {meta.get('release', '')}, started {meta.get('started', '')}, the Guild switch {meta.get('guild', '?')}", ""]
    acts = acts_of(verdicts)
    ev = event_act(verdicts)
    if ev:
        acts.insert(next((i for i, t in enumerate(acts) if t[0] != "worked"), len(acts)), ev)
    by = {k: [t for t in acts if t[0] == k] for k in ("worked", "refused_with_reason", "refused_without_reason", "failed", "not_measured")}
    lines.append("WHAT CROSSED THE BORDER, ACT BY ACT")
    lines.append(f"{len(acts)} acts were tried between the two networks: {len(by['worked'])} crossed and worked, {len(by['refused_with_reason'])} were refused with the "
                 f"reason, {len(by['refused_without_reason'])} " + ("was" if len(by["refused_without_reason"]) == 1 else "were") + " refused without it" + (f", {len(by['failed'])} failed otherwise" if by["failed"] else "")
                 + (f", {len(by['not_measured'])} could not be measured" if by["not_measured"] else "") + ".")
    for key, head in (("worked", "worked"), ("refused_with_reason", "refused, with the reason"), ("refused_without_reason", "refused, WITHOUT the reason"),
                      ("failed", "FAILED otherwise"), ("not_measured", "NOT MEASURED")):
        for _, act, words in by[key]:
            lines.append(f"  - {head}: {act}: {words}")
    lines.append("")
    lines.append(f"{c['own']} checks of each network's own functions still pass while the partner is connected.")
    lines.append("")
    lines.append(f"counts of every line on this page: works {c[WORKS]} | refused as expected {c[REFUSED]} | one_network {c[ONE_NETWORK]} | FAILED {c[FAILED]} | "
                 f"NOT MEASURED {c[NOT_MEASURED]}")
    lines.append(f"(the {c[WORKS]} works are {c['own']} own-function checks, the acts above that worked, and the doors and stays that are as listed; "
                 f"a check that could not be measured is never counted as passed; a door that answers a partner exactly as it answers anyone without a "
                 f"certificate counts as refused)")
    per = _by_source(verdicts)
    lines.append("by part: " + " | ".join(f"{s} " + "/".join(str(per.get(s, {}).get(k, 0)) for k in ORDER) for s in SOURCES) +
                 "   (works/refused/one_network/failed/not measured)")
    lines.append("")
    lines.append("IN PLAIN WORDS")
    d = notes.get("doors") or {}
    door_open = sorted({f"{x['method']} {x['path']}" for dd in d.get("directions") or [] for x in dd["results"] if x["verdict"] in ("open_as_listed", "allowed_on_purpose")})
    dc = d.get("counts") or {}
    lines.append(f"- What works: the {len(by['worked'])} acts above; {len(door_open)} route(s) a partner may reach on purpose, each answering as listed; "
                 f"{c['own']} own-function checks.")
    lines.append(f"- What is refused: the {len(by['refused_with_reason']) + len(by['refused_without_reason'])} acts above"
                 + (f"; of the doors read, {dc.get('refused', 0)} refused a partner, {dc.get('closed_at_gateway', 0)} are closed at the gateway, "
                    f"{dc.get('closed_at_tls', 0)} at TLS, {dc.get('same_as_anyone', 0)} answer a partner exactly as they answer anyone." if dc else "."))
    if door_open:
        lines.append(f"- What a partner can reach on purpose ({len(door_open)} route(s)): " + "; ".join(door_open[:10]) + (" ..." if len(door_open) > 10 else "") + ".")
    one = [x for x in verdicts if x["source"] == "console" and x["id"] != BOARD_ROW and x.get("door_names") is not None and
           (x["outcome"] == ONE_NETWORK or x.get("doors_seen"))]
    if one:
        ok = sum(1 for x in one if x["outcome"] == ONE_NETWORK)
        lines.append(f"- What needs one network: {len(one)} checks ask for something only a peer of one network can give (the card pull, the delegation, the ballots, "
                     f"the policy reads, the peer lists, the licence reads); {ok} of them are refused at a named door in both directions (the table below), "
                     f"{len(one) - ok} are not (named under FAILURES or NOT MEASURED).")
    arr = [x for x in verdicts if x["source"] == "arrivals"]
    lines.append("- What arrived: " + "; ".join(f"{x['id']}" + (" (NOT MEASURED)" if x["outcome"] == NOT_MEASURED else " (FAILED)" if x["outcome"] == FAILED else "")
                                                 for x in arr) + ".")
    stay = [x for x in verdicts if x["source"] == "stays"]
    lines.append("- What stayed: " + "; ".join(f"{x['id']}" + (" (NOT MEASURED)" if x["outcome"] == NOT_MEASURED else " (FAILED)" if x["outcome"] == FAILED else "")
                                                for x in stay if x["outcome"] != WORKS) + ".")
    pub = notes.get("public")
    if isinstance(pub, dict):
        evs = pub.get("events") or []
        if evs and all(e.get("status") == 200 for e in evs):
            lines.append("- Readable on the public side, events: YES, anyone reads them without a login (GET /api/v1/public/eventstore-recent, "
                         + "; ".join(f"{e['network']}: HTTP 200, {e.get('count')} events, {e.get('naming_the_other', 0)} name the other network, "
                                     f"{e.get('ids_found', 0)} of this run's {e.get('ids_sought', 0)} transfer id(s) still in the ring" for e in evs)
                         + "); the ring is a short seed (the newest 400), so an id of this run that has left it is no sign of 'no'.")
        sw = pub.get("swarm_flows") or {}
        if sw:
            lines.append(f"- Readable on the public side, swarm_flows rows: {'YES' if sw.get('readable') else 'NO'} ({sw.get('why', '')}).")
    reach = notes.get("reach")
    if isinstance(reach, list):
        lines.append(f"- Direct reach: {sum(1 for r in reach if r.get('reachable'))} of {len(reach)} listening sockets of the other network's containers answer a TCP "
                     f"connect from this network's container (the table is `treaty_reach.py`'s own output; not a pass or a fail by itself).")
    lines.append("")
    seen = [x for x in verdicts if x.get("doors_seen")]
    if seen:
        lines.append(f"THE {len(seen)} CHECKS THAT NEED ONE NETWORK, AND THE DOORS THAT REFUSE THEM (verdict at {a} -> {b} | at {b} -> {a}):")
        for x in seen:
            lines.append(f"  - {x['id'].replace('check/', '')}" + ("" if x["outcome"] == ONE_NETWORK else f"  [{x['outcome'].upper()}]"))
            for name, got in x["doors_seen"]:
                lines.append(f"      {name}: {got.get(a, '?')} | {got.get(b, '?')}")
        lines.append("")
    lines += sleep_lines(notes, a)
    failed = [x for x in verdicts if x["outcome"] == FAILED]
    if failed:
        lines.append(f"FAILURES ({len(failed)}), each with what was expected and what came:")
        for x in failed:
            lines.append(f"  - [{x['source']}] {x['id']}")
            lines.append(f"      expected: {one_line(x['expected'])}")
            lines.append(f"      came:     {one_line('; '.join(t for t in (str(x['got']).strip(), str(x['reason']).strip()) if t))}")
        lines.append("")
    nm = [x for x in verdicts if x["outcome"] == NOT_MEASURED]
    if nm:
        lines.append(f"NOT MEASURED ({len(nm)}), each by name:")
        lines += [f"  - [{x['source']}] {x['id']}: {one_line(x['reason'] or x['got'], 260)}" for x in nm]
        lines.append("")
    lines.append(f"exit code {exit_code(verdicts, notes)}")
    return "\n".join(lines) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description="87-TS: the one page of a full treaty suite run")
    ap.add_argument("folder")
    ap.add_argument("--out", default="")
    a = ap.parse_args(argv)
    meta, verdicts, notes = collect(a.folder)
    text = render(meta, verdicts, notes)
    print(text, end="")
    if a.out:
        open(a.out, "w").write(text)
    return exit_code(verdicts, notes)


if __name__ == "__main__":
    sys.exit(main())
