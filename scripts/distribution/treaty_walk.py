#!/usr/bin/env python3
"""86-TW (V0686): the treaty walk. One script that takes two frames and walks agent payments (the eight steps of 86-TX) and audit
grants (the walk of 86-AG) across the treaty between their networks, through the normal routes only.

    treaty_walk.py --frame-a NAME --frame-b NAME --frames-file FILE [--switch-cmd CMD --switch-read-cmd CMD] [--person-login FILE
                   --auditor-login FILE] [--amount 1.0] [--fund 20] [--report PATH]
    treaty_walk.py --recorded [--wrong STEP]       the script against RECORDED ANSWERS (a model of the two networks): with no --wrong every
                                                   step must pass; with --wrong STEP one answer is made wrong and that step must FAIL
                                                   (exit 1): the proof that the script can fail

Rules (the order's, and kept by tests):
- SANDBOX ONLY. A frame whose address is a production address is refused before anything is sent (refuse_production); so is an address
  that is neither this host's own nor a sandbox name. Nothing is written to any database: every act is a call to a route.
- No fixed ids: agents are made by the walk and given back at the end; the treaty is named by what each frame's own partners answer says.
- Every step prints what it EXPECTED and what it GOT, and reads the supply audit of BOTH ledgers before and after it (delta 0.0).
  The walk STOPS at the first amount that does not fit (an amount check that fails, or a supply audit that is not 0.0); the steps after
  it are named "not run".
- A step that could not be measured is "NOT MEASURED", never "PASS": a switch the walk had no way to set, a read that did not answer, a
  login it was not given, a treaty state it could not reach. The exit code is 0 only when every step PASSED.
- At the end (always, also after a stop or a crash) it releases every token it holds, retires its agents (units given back), revokes its
  grants and puts every switch back as it found it; what it could not undo is said.
- Secrets are read from 600 files by name and never printed.

The switches (TREATY_A2A_MODE, TREATY_AUDIT_GRANTS_MODE, A2A_SETTLE_VIA_SMART_SEND) are read from the container environment at every call, so
a change needs the frame's own env file and a recreate: that is not a route. The walk takes it as TWO COMMANDS (--switch-read-cmd and
--switch-cmd, with {frame} {name} {value} filled in; each prints the value it read or set on its last line); without them every step that
needs a switch moved is NOT MEASURED. Release supplies the two commands (the sandbox's own flag tool) for the run.
"""
import argparse
import json
import os
import re
import shlex
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import timedelta
from decimal import Decimal, InvalidOperation

PASS, FAIL, NOT_MEASURED, NOT_RUN = "PASS", "FAIL", "NOT MEASURED", "not run"

# ── production is refused ────────────────────────────────────────────────────────────────────────
PRODUCTION_HOSTS = (
    "theprotocol.cloud", "api.theprotocol.cloud", "registry.theprotocol.cloud", "www.theprotocol.cloud",
    "eu.theprotocol.cloud", "asia.theprotocol.cloud", "rosa.theprotocol.cloud", "nila.theprotocol.cloud",
    "amsterdam.op.theprotocol.cloud", "lisbon.op.theprotocol.cloud", "shenzhen.op.theprotocol.cloud",
    "hochiminh.op.theprotocol.cloud", "console.theprotocol.cloud", "auditor.theprotocol.cloud",
)
# What a local address is: the production registries answer on this host's loopback too (EU's console is 127.0.0.1:8350), so a loopback address
# is judged by the container that publishes its port, never by its look. A port no container publishes is refused as well.
PRODUCTION_PORTS = frozenset({8350, 8360, 8461, 8471, 8600, 8700, 31300, 31400, 32100, 32200})
SANDBOX_NAME_RE = re.compile(r"^(sbx-(alpha|beta)(-[a-z0-9-]+)?|sandbox-[a-z0-9-]+|cloud-op-sbx[a-z0-9-]+|nt[0-9]{6}[a-z0-9-]*|[a-z0-9-]*-nt[0-9]{6}[a-z0-9-]*)$")
SANDBOX_HOST_RE = re.compile(r"^(sbx-(alpha|beta)|sandbox-[a-z0-9-]+|sbx[a-z0-9-]*|nt[0-9]{6}(x[0-9a-z]+)?[a-z0-9-]*)(\.[a-z0-9-]+)*\.theprotocol\.cloud$")
LOCAL_HOST_RE = re.compile(r"^(localhost|127\.[0-9.]+)$")


class Refused(Exception):
    """The walk will not run against this address."""


def containers_on_port(port):
    """The names of the containers that publish `port` on this host (docker's own answer); [] when docker cannot say."""
    try:
        r = subprocess.run(["docker", "ps", "--filter", f"publish={port}", "--format", "{{.Names}}"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return []
    return [x.strip() for x in (r.stdout or "").splitlines() if x.strip()] if r.returncode == 0 else []


def refuse_production(base, names_on_port=containers_on_port):
    """None for a sandbox address; raises Refused for a production address and for any address it cannot place as a sandbox's."""
    u = urllib.parse.urlparse(base if "//" in base else "//" + base)
    host = (u.hostname or "").lower().rstrip(".")
    if not host:
        raise Refused(f"{base!r}: no host in the address")
    if host in PRODUCTION_HOSTS or host == "theprotocol.cloud":
        raise Refused(f"{host} is a PRODUCTION address: the treaty walk is sandbox only")
    if SANDBOX_HOST_RE.match(host):
        return None
    if LOCAL_HOST_RE.match(host):
        port = u.port
        if port is None:
            raise Refused(f"{base!r}: a local address needs its port, so the container behind it can be named")
        if port in PRODUCTION_PORTS:
            raise Refused(f"{host}:{port} is a PRODUCTION port: the treaty walk is sandbox only")
        names = names_on_port(port)
        if not names:
            raise Refused(f"{host}:{port}: no container publishes that port, so it cannot be placed as a sandbox's")
        bad = [n for n in names if not SANDBOX_NAME_RE.match(n)]
        if bad:
            raise Refused(f"{host}:{port} is published by {', '.join(bad)}, which is not a sandbox container: the treaty walk is sandbox only")
        return None
    raise Refused(f"{host} is neither a sandbox name nor this host's own address: the treaty walk is sandbox only")


# ── the walk's own words ─────────────────────────────────────────────────────────────────────────
class Stop(Exception):
    """An amount did not fit, or a supply audit did not read 0.0: nothing after it runs."""


class Unmeasured(Exception):
    """The step could not be measured (the reason is the message)."""


class Outcome:
    """`amount_ok` is None for a step that moves no amount; False when the amounts it moved did not fit (the walk stops there)."""

    def __init__(self, got, ok, note="", amount_ok=None):
        self.got, self.ok, self.note, self.amount_ok = got, ok, note, amount_ok


def dec(v):
    try:
        return Decimal(str(v))
    except (InvalidOperation, ValueError, TypeError):
        return None


def short(x, n=240):
    s = x if isinstance(x, str) else json.dumps(x, ensure_ascii=False, default=str)
    return s if len(s) <= n else s[:n] + "..."


# ── the rig: what the walk asks of a network. HttpRig makes the calls, ModelRig answers from recorded answers ──
class Rig:
    """The operations the steps use. Every one raises Unmeasured when it could not be done (never returns a guess)."""

    def switch_get(self, frame, name):
        raise NotImplementedError

    def switch_set(self, frame, name, value):
        raise NotImplementedError

    def supply_delta(self, frame):
        raise NotImplementedError

    def partners(self, frame):
        raise NotImplementedError

    def new_agent(self, frame, label, fund):
        raise NotImplementedError

    def retire_agent(self, agent):
        raise NotImplementedError

    def balance(self, agent):
        raise NotImplementedError

    def a2a(self, agent, op, body):
        raise NotImplementedError

    def my_tokens(self, agent):
        raise NotImplementedError

    def send(self, agent, target_did, amount):
        raise NotImplementedError

    def withdraw(self, frame, emergency):
        """`frame` stops accepting the other network's frames (its opt-in withdrawn): the treaty drains, or is severed at once."""
        raise NotImplementedError

    def opt_in(self, frame):
        raise NotImplementedError

    def treaty_state_at(self, frame):
        """How the treaty stands on `frame`'s own page: active, draining, severed, or None."""
        raise NotImplementedError

    def registry_name(self, frame):
        raise NotImplementedError

    def public_config(self, frame):
        """The frame's public registry-config (what any visitor may read): a dict."""
        raise NotImplementedError

    def auditor_identity(self, frame):
        """The auditor's id at its home `frame`, as that home's own routes name it."""
        raise NotImplementedError

    def grant_issue(self, frame, body, admin=False):
        raise NotImplementedError

    def grant_get(self, frame, grant_id):
        raise NotImplementedError

    def grant_revoke(self, frame, grant_id, reason):
        raise NotImplementedError

    def audit_read(self, home_frame, host_name, grant_id, read, agent_did=None):
        raise NotImplementedError

    def auditor_is_admin(self, frame):
        """True when the auditor's login is the home frame's own admin login: then the walk's agent of that frame can carry their card."""
        return False

    def evidence(self, frame, grant_id):
        raise NotImplementedError

    def notifications(self, frame):
        raise NotImplementedError


# ── the walk ─────────────────────────────────────────────────────────────────────────────────────
RESTART_WAIT_S = 240.0
DRAIN_SUNSET_S = 600.0       # the treaty's drain sunset (the terms of the walk's treaty): from the first withdrawal to the sever the walk must stay under it   # how long a step waits for what a restarted registry's ledger has to read again (it reads once a minute and fails closed until it has the list)

class Walk:
    """Runs the steps in order, prints expected and got for each, reads both supply audits around each, stops at the first amount that
    does not fit, and undoes what it did."""

    AUDIT_RETRIES = 2          # the HTTP supply audit is two non-atomic reads: a transient skew is read again before it is a breach
    AUDIT_PAUSE_S = 3.0

    def __init__(self, rig, a, b, amount="1.0", fund="20", out=print, sleep=time.sleep, settle_wait_s=RESTART_WAIT_S, poll_s=3.0, rate=None, clock=time.monotonic,
                 stop_on_fail=False, undo_after_stop=False):
        """`stop_on_fail`: the walk stops at the first step that FAILED or could not be measured, and then undoes NOTHING: what stands is listed in
        `left` (the treaty, the tokens, the grants, the agents and the switches stay as they were at the stop). `undo_after_stop` undoes after such a stop."""
        self.rig, self.a, self.b, self.clock = rig, a, b, clock
        self.stop_on_fail, self.undo_after_stop, self.left = stop_on_fail, undo_after_stop, []
        self.amount, self.fund, self.out, self.sleep = Decimal(str(amount)), Decimal(str(fund)), out, sleep
        self.settle_wait_s, self.poll_s, self.rate = settle_wait_s, poll_s, (Decimal(str(rate)) if rate else None)
        self.results = []                      # [{id, title, expected, got, verdict, note, audits}]
        self.waits = []                        # [{label, seconds, limit, ok}]: every labelled wait, with the seconds it really took
        self.stopped = None
        self.found_switches = {}               # (frame, name) -> value found, put back at the end
        self.agents, self.tokens, self.grants = [], [], []
        self.undone = []
        self.withdrawn = set()          # frames whose opt-in the walk withdrew and has not renewed
        self.severed = False            # the walk's last act on the treaty: it stays severed (the other frames' rows stay revoked)

    # -- supply audit ------------------------------------------------------------------------------
    def audits(self):
        res = {}
        for fr in (self.a, self.b):
            try:
                res[fr] = self.rig.supply_delta(fr)
            except Unmeasured:
                res[fr] = None
        return res

    def audits_clean(self):
        """(audits, problem): the audits read until each is 0.0 or the retries are used."""
        res = self.audits()
        for _ in range(self.AUDIT_RETRIES):
            if all(v is not None and abs(v) < 1e-9 for v in res.values()):
                break
            self.sleep(self.AUDIT_PAUSE_S)
            res = self.audits()
        bad = [f"{fr} delta {v}" for fr, v in res.items() if v is not None and abs(v) >= 1e-9]
        unread = [fr for fr, v in res.items() if v is None]
        return res, ("; ".join(bad) if bad else None), unread

    # -- one step ----------------------------------------------------------------------------------
    def step(self, sid, title, expected, fn, soft=False):
        """`soft`: a step that cannot be measured for a reason the step itself names (an Unmeasured) does not stop a --stop-on-fail walk when nothing after it
        needs it. A FAIL, an unexpected error of the walk and a supply audit that is not 0.0 or cannot be read stop it as before."""
        if self.stopped:
            self.results.append(dict(id=sid, title=title, expected=expected, got="", verdict=NOT_RUN, note=f"the walk stopped at {self.stopped}"))
            self.out(f"[{NOT_RUN}] {sid} {title}: the walk stopped at {self.stopped}")
            return None
        before, bad_before, unread_before = self.audits_clean()
        verdict, got, note, stop = NOT_MEASURED, "", "", None
        named_reason = False
        try:
            o = fn()
            got, note = o.got, o.note
            verdict = PASS if o.ok else FAIL
            if o.ok is None:
                verdict = NOT_MEASURED
            if o.amount_ok is False:
                stop = f"{sid}: the amount did not fit"
        except Unmeasured as e:
            verdict, note = NOT_MEASURED, f"could not be measured: {e}"
            named_reason = True
        except Exception as e:                  # noqa: BLE001 - the walk's own fault is never a verdict on the product
            verdict, note = NOT_MEASURED, f"the step stopped on an error of the walk itself: {type(e).__name__}: {e}"
        after, bad_after, unread_after = self.audits_clean()
        if bad_before or bad_after:
            verdict, stop = FAIL, f"{sid}: the supply audit is not 0.0 ({bad_after or bad_before})"
            note = (note + " | " if note else "") + f"SUPPLY AUDIT NOT 0.0: {bad_before or ''} {bad_after or ''}".strip()
        elif (unread_before or unread_after) and verdict == PASS:
            verdict = NOT_MEASURED
            note = (note + " | " if note else "") + f"the supply audit of {', '.join(sorted(set(unread_before + unread_after)))} could not be read"
        if soft and named_reason and verdict == NOT_MEASURED and not (bad_before or bad_after or unread_before or unread_after):
            note += " | the walk goes on: nothing after this step needs it"
        elif self.stop_on_fail and not stop and verdict in (FAIL, NOT_MEASURED):
            stop = f"{sid}: the step is {verdict} and the walk was asked to stop at the first one"
        r = dict(id=sid, title=title, expected=expected, got=got, verdict=verdict, note=note, audits=dict(before=before, after=after))
        self.results.append(r)
        self.out(f"[{verdict}] {sid} {title}\n    expected: {expected}\n    got:      {got}" + (f"\n    note:     {note}" if note else "")
                 + f"\n    supply audit before {fmt_audits(before)}, after {fmt_audits(after)}")
        if stop:
            self.stopped = stop
            self.out(f"*** STOP: {stop}: the steps after it do not run")
        return r

    # -- switches ----------------------------------------------------------------------------------
    def find_switch(self, frame, name):
        if (frame, name) not in self.found_switches:
            self.found_switches[(frame, name)] = self.rig.switch_get(frame, name)
        return self.found_switches[(frame, name)]

    def set_switch(self, frame, name, value):
        self.find_switch(frame, name)
        self.rig.switch_set(frame, name, value)
        got = self.rig.switch_get(frame, name)
        if str(got) != str(value):
            raise Unmeasured(f"{name} at {frame} reads {got!r} after being set to {value!r}")

    # -- the undoing -------------------------------------------------------------------------------
    def undo(self):
        for fr, tok_agent, token in list(self.tokens):
            try:
                st, _ = self.rig.a2a(tok_agent, "release", {"token": token})
                self.undone.append(f"token released at {fr}: HTTP {st}")
            except Unmeasured as e:
                self.undone.append(f"token at {fr} NOT released: {e}")
        for fr, gid in list(self.grants):
            try:
                st, _ = self.rig.grant_revoke(fr, gid, "treaty walk ends")
                self.undone.append(f"grant {gid[:8]} revoked at {fr}: HTTP {st}")
            except Unmeasured as e:
                self.undone.append(f"grant {gid[:8]} at {fr} NOT revoked: {e}")
        for ag in list(self.agents):
            try:
                self.undone.append(f"agent {ag.label} retired at {ag.frame}: {self.rig.retire_agent(ag)}")
            except Unmeasured as e:
                self.undone.append(f"agent {ag.label} at {ag.frame} NOT retired: {e}")
        if self.severed:
            self.undone.append("the treaty was severed by the walk as its last act on it: it stays severed, nothing is renewed; the partner network is for "
                               "this one walk, a second run needs a fresh one")
        for fr in ([] if self.severed else sorted(self.withdrawn)):
            try:
                self.rig.opt_in(fr)
                self.undone.append(f"opt-in of {fr} renewed (the treaty was {self.rig.treaty_state_at(fr) or 'unread'} after it)")
            except Unmeasured as e:
                self.undone.append(f"opt-in of {fr} NOT renewed: {e}; the treaty is left as the walk ended it")
        for (fr, name), value in self.found_switches.items():
            try:
                now = self.rig.switch_get(fr, name)
                if str(now) != str(value):
                    self.rig.switch_set(fr, name, value)
                    now = self.rig.switch_get(fr, name)
                self.undone.append(f"switch {name} at {fr}: found {value!r}, now {now!r}" + ("" if str(now) == str(value) else "  <-- NOT as found"))
            except Unmeasured as e:
                self.undone.append(f"switch {name} at {fr} NOT put back (found {value!r}): {e}")

    def leave_standing(self):
        """The walk was asked to stop at the first failure and leave everything as it is: nothing is given back, nothing renewed, no switch moved.
        This only reads, and lists what stands (tokens by their first characters, never whole)."""
        L = self.left
        L.append("NOTHING WAS UNDONE: the walk stopped at the first step that failed or could not be measured, as asked")
        for fr, ag, token in self.tokens:
            L.append(f"token {str(token)[:12]}... of {ag.label} at {fr}: left open")
        for fr, gid in self.grants:
            L.append(f"grant {str(gid)[:8]} at {fr}: left as it is")
        for ag in self.agents:
            try:
                bal = f", balance {self.rig.balance(ag)}"
            except Unmeasured:
                bal = ", balance not read"
            L.append(f"agent {ag.label} ({ag.did}) at {ag.frame}: left standing{bal}")
        for fr in sorted(self.withdrawn):
            try:
                state = self.rig.treaty_state_at(fr) or "unread"
            except Unmeasured:
                state = "unread"
            L.append(f"opt-in of {fr}: withdrawn by the walk and left withdrawn (the treaty reads {state} there)")
        if self.severed:
            L.append("the treaty is severed")
        for (fr, name), value in self.found_switches.items():
            try:
                now = self.rig.switch_get(fr, name)
            except Unmeasured as e:
                L.append(f"switch {name} at {fr}: found {value!r}, now not read ({e})")
                continue
            L.append(f"switch {name} at {fr}: found {value!r}, now {now!r}" + ("" if str(now) == str(value) else "  (left changed)"))

    # -- the report --------------------------------------------------------------------------------
    def summary(self):
        counts = {v: sum(1 for r in self.results if r["verdict"] == v) for v in (PASS, FAIL, NOT_MEASURED, NOT_RUN)}
        return counts

    def exit_code(self):
        c = self.summary()
        return 0 if self.results and c[FAIL] == 0 and c[NOT_MEASURED] == 0 and c[NOT_RUN] == 0 else 1


def fmt_audits(a):
    return ", ".join(f"{k} {'unread' if v is None else v}" for k, v in a.items())


# ── the steps, in the order a treaty allows them: everything that needs it ACTIVE first, then the wind-down, then the sever ──
from datetime import datetime, timezone

A2A_MODE, AUDIT_MODE, SMART = "TREATY_A2A_MODE", "TREATY_AUDIT_GRANTS_MODE", "A2A_SETTLE_VIA_SMART_SEND"
OTHER_NETWORK_WORDS = re.compile(r"network|partner|treaty|other", re.I)


def now_utc():
    return datetime.now(timezone.utc)


def parse_iso(iso):
    t = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def iso_later(a, b):
    """True when time a is after time b; False when either is missing or unreadable."""
    try:
        return parse_iso(a) > parse_iso(b)
    except (ValueError, TypeError):
        return False


def minutes_from_now(iso):
    try:
        t = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        return ((t if t.tzinfo else t.replace(tzinfo=timezone.utc)) - now_utc()).total_seconds() / 60.0
    except ValueError:
        return None


def page_frames(page):
    out = []
    for root in (page or {}).get("opt_ins") or []:
        out += root.get("frames") or []
    return out


def reservations(page, side, payee=None):
    """The open A2A reservations a partners page shows: `outbound.reservations` (what this frame holds at the other) or `inbound.open`. With `payee` only those
    for that agent: a reservation left by an earlier run on the same treaty (a consumed token cannot be released, it ends with its own end) is not this walk's."""
    out = []
    for fr in page_frames(page):
        rows = ((fr.get("outbound") or {}).get("reservations") if side == "outbound" else (fr.get("inbound") or {}).get("open")) or []
        out += [x for x in rows if x.get("act") == "a2a" and (payee is None or x.get("payee_did") == payee)]
    return out


def work_moved(page):
    return sum((dec((fr.get("inbound") or {}).get("work_moved")) or Decimal("0") for fr in page_frames(page)), Decimal("0"))


def other_side_treaty(page):
    for fr in page_frames(page):
        t = (fr.get("outbound") or {}).get("treaty")
        if isinstance(t, dict):
            return t
    return {}


def wait_for(w, read, ok, seconds, every=None, label=None):
    """read() until ok(value) or the seconds are over: (last value, whether ok). With a `label` the seconds it really took are printed and kept
    (`w.waits`, and the report): what a wait is worth is read from them, not from its limit."""
    start = w.clock()
    end, val = start + seconds, None
    while True:
        val = read()
        done = bool(ok(val))
        if done or w.clock() >= end:
            if label:
                took = max(0.0, w.clock() - start)
                w.waits.append(dict(label=label, seconds=round(took, 1), limit=seconds, ok=done))
                w.out(f"    waited {took:.0f} s of up to {seconds:.0f} s for: {label}" + ("" if done else "  (GAVE UP)"))
            return val, done
        w.sleep(every or w.poll_s)


def ready_to_pay(w, c, label):
    """True once an ordinary authorize at A is answered 200 (a short token, released at once), asking every 10 s for up to RESTART_WAIT_S. Every switch
    set restarts a registry, and the ledger behind it refuses (nothing moves) until it has read the registry's lists again: a step that needs a payment
    waits for this first (86-TW run 1, 2026-12-19: about two minutes)."""
    def ask():
        st, _, tok = authorize(w, c, ttl=60)
        if tok:
            w.rig.a2a(c["payer"], "release", {"token": tok})
            forget(w, tok)
        return st, tok
    try:
        _, ok = wait_for(w, ask, lambda r: bool(r[1]), RESTART_WAIT_S, every=10, label=label)
    except Unmeasured:
        return False
    return ok


def check_fund(amount, fund):
    """The walk holds up to five amounts at once and settles three: a fund under seven amounts would stop it on a shortage, not on a finding."""
    if dec(fund) is None or dec(amount) is None or dec(fund) < dec(amount) * 7:
        raise Refused(f"the fund ({fund}) must be at least seven times the amount ({amount})")


def settled(w, payer, token_id):
    def read():
        mine = [t for t in w.rig.my_tokens(payer) if t.get("token_id") == token_id]
        return mine[0].get("status") if mine else None
    return wait_for(w, read, lambda s: s == "settled", w.settle_wait_s, label="the settle ends 'settled'")


def authorize(w, c, ttl=None):
    body = {"target_agent_did": c["payee"].did, "amount": str(w.amount)}
    if ttl:
        body["ttl_seconds"] = ttl
    st, b = w.rig.a2a(c["payer"], "authorize", body)
    tok = b.get("token") if st == 200 and isinstance(b, dict) else None
    if tok:
        w.tokens.append((w.a, c["payer"], tok))
    return st, b, tok


def forget(w, tok):
    w.tokens[:] = [t for t in w.tokens if t[2] != tok]


def skip_all(w, steps, why):
    for sid, title, expected in steps:
        w.step(sid, title, expected, lambda why=why: (_ for _ in ()).throw(Unmeasured(why)))


def a2a_active(w, c):
    rig, A, B = w.rig, w.a, w.b

    def s0():
        c["payer"] = rig.new_agent(A, "payer", w.fund)
        w.agents.append(c["payer"])
        c["payee"] = rig.new_agent(B, "payee", Decimal("0"))
        w.agents.append(c["payee"])
        return Outcome(f"payer {c['payer'].label} on {A} funded {w.fund}; payee {c['payee'].label} on {B} with none", True)
    w.step("A0", "the two agents the walk pays between", "an agent of A with units and an agent of B with none, made through the normal routes", s0)
    if "payee" not in c:
        skip_all(w, [("A1", "off: authorize refused", ""), ("A2", "on: authorize", ""), ("A3", "verify", ""), ("A4", "settle", ""),
                     ("A5", "release", ""), ("A8", "the switch off with a verified token open", "")], "the walk's agents could not be made")
        return

    def s1():
        w.set_switch(A, A2A_MODE, "off")
        st, body = rig.a2a(c["payer"], "authorize", {"target_agent_did": c["payee"].did, "amount": str(w.amount)})
        if st == 200 and isinstance(body, dict) and body.get("token"):
            w.tokens.append((A, c["payer"], body["token"]))              # it should not exist: if it does, the walk still gives it back
        toks = [t for t in rig.my_tokens(c["payer"]) if t.get("target_agent_did") == c["payee"].did]
        ok = st == 403 and bool(OTHER_NETWORK_WORDS.search(json.dumps(body))) and not toks
        return Outcome(f"HTTP {st}, {short(body)}, tokens held {len(toks)}", ok)
    w.step("A1", "off: authorize is refused", "HTTP 403, a sentence that names the other network, and no token exists", s1)

    def s2():
        for fr in (A, B):
            w.set_switch(fr, A2A_MODE, "on")
        w.set_switch(A, SMART, "true")
        asked = []

        def ask():
            r = authorize(w, c)
            asked.append(r[0])
            return r
        # B's ledger reads its registry's switches once a minute: until it has, B gives no room and the authorize is refused (no token, nothing moves).
        # The switch set above restarted B's registry, whose own list fills after its first licence cycle, so the ledger's first reads can fail or come
        # back without the partner (12-19: 07:39:48 timed out, 07:40:48 no partner, the right answer a minute later): wait for about four reads.
        (st, body, tok), _ = wait_for(w, ask, lambda r: r[0] == 200, RESTART_WAIT_S, every=10, label="A2: authorize is answered 200 after the switch set")
        c["tok2"] = tok
        own = c["payee"].did
        ra, rb = reservations(rig.partners(A), "outbound", own), reservations(rig.partners(B), "inbound", own)
        ok = st == 200 and bool(tok) and len(ra) == 1 and len(rb) == 1
        return Outcome(f"HTTP {st} on ask {len(asked)} (asked again for up to {RESTART_WAIT_S:.0f} s while refused), token {'yes' if tok else 'no'}, "
                       f"open reservations at A {len(ra)}, at B {len(rb)}", ok)
    w.step("A2", "on: authorize", "HTTP 200 with a token; A's partners page shows one open reservation to B and B's page shows it open inbound", s2)

    def s3():
        if not c.get("tok2"):
            raise Unmeasured("A2 gave no token")
        st, b = rig.a2a(c["payer"], "verify", {"token": c["tok2"]})
        b = b if isinstance(b, dict) else {}
        tr, mins = b.get("treaty") or {}, minutes_from_now(b.get("expires_at"))
        ok = st == 200 and b.get("valid") is True and b.get("status") == "consumed" and tr.get("state") == "active" and tr.get("until") is None \
            and mins is not None and mins >= 5
        return Outcome(f"HTTP {st}, valid {b.get('valid')}, status {b.get('status')}, treaty {short(tr)}, ends in {'?' if mins is None else round(mins, 1)} min", ok)
    w.step("A3", "verify at the issuer", "valid true, status consumed, treaty {state: active, until: null}, the end at least 5 minutes away", s3)

    def s4():
        if not c.get("tok2"):
            raise Unmeasured("A2 gave no token")
        p0, g0, wm0 = rig.balance(c["payer"]), rig.balance(c["payee"]), work_moved(rig.partners(B))
        st, b = rig.a2a(c["payer"], "settle", {"token": c["tok2"]})
        b = b if isinstance(b, dict) else {}
        status, _ = settled(w, c["payer"], b.get("token_id"))
        forget(w, c["tok2"]) if status else None
        grown, spent = rig.balance(c["payee"]) - g0, p0 - rig.balance(c["payer"])
        hi = w.amount * w.rate if w.rate else None
        fit = grown > 0 and spent >= w.amount and (hi is None or hi * Decimal("0.94") <= grown <= hi)
        own = c["payee"].did
        ra, rb, wm1 = reservations(rig.partners(A), "outbound", own), reservations(rig.partners(B), "inbound", own), work_moved(rig.partners(B))
        ok = st == 200 and b.get("status") in ("settling", "settled") and bool(status) and fit and not ra and not rb and wm1 > wm0
        return Outcome(f"HTTP {st} {b.get('status')}, then {'settled' if status else 'not settled'}; payee grew {grown}, payer spent {spent}"
                       f"{'' if hi is None else f' (up to {hi} expected)'}; reservations A {len(ra)} B {len(rb)}; B's work moved {wm0} -> {wm1}",
                       ok, amount_ok=bool(status) and fit)
    w.step("A4", "settle", "settling, then settled in my-tokens; the payee grew by about amount x rate less the fee; the reservation gone on both pages; "
           "B's work moved grew", s4)

    def s5():
        st, b, tok = authorize(w, c)
        if not tok:
            return Outcome(f"authorize HTTP {st} {short(b)}", False)
        rst, _ = rig.a2a(c["payer"], "release", {"token": tok})
        forget(w, tok)
        own = c["payee"].did
        ra = reservations(rig.partners(A), "outbound", own)
        rb, ok_b = wait_for(w, lambda: reservations(rig.partners(B), "inbound", own), lambda r: not r, 120, label="A5: B's page drops the released reservation")
        return Outcome(f"release HTTP {rst}; reservations at A {len(ra)} at once, at B {len(rb)} after up to 120 s", rst == 200 and not ra and ok_b)
    w.step("A5", "a second token, released", "the reservation gone at A at once and at B within 120 s (B hears of it with A's next sweep, up to 90 s after a restart)", s5)

    def s8():
        st, b, tok = authorize(w, c, ttl=60)
        if not tok:
            return Outcome(f"authorize HTTP {st} {short(b)}", False)
        tid = (b or {}).get("token_id")
        vst, vb = rig.a2a(c["payer"], "verify", {"token": tok})
        end0 = (vb or {}).get("expires_at") if isinstance(vb, dict) else None
        if not end0:
            raise Unmeasured("verify's answer carries no expires_at, so the end of the token cannot be followed")
        p0, g0 = rig.balance(c["payer"]), rig.balance(c["payee"])

        def end_now():
            mine = [t for t in rig.my_tokens(c["payer"]) if t.get("token_id") == tid]
            return mine[0].get("expires_at") if mine else None
        w.set_switch(A, A2A_MODE, "off")
        try:
            sst, sb = rig.a2a(c["payer"], "settle", {"token": tok})
            w.sleep(1)
            moved = (p0 - rig.balance(c["payer"])), (rig.balance(c["payee"]) - g0)
            if end_now() is None:
                raise Unmeasured("my-tokens shows no expires_at for the token, so its end cannot be followed")
            # the first verify leaves at least 5 minutes; while the switch is off the sweep moves the end on, 2 to 3 minutes after the verify:
            # leave the switch off until it has (up to 300 s), or the step measures nothing
            end1, moved_on = wait_for(w, end_now, lambda e: iso_later(e, end0), 300, label="A8: the sweep moves the token's end on")
        finally:
            w.set_switch(A, A2A_MODE, "on")
        still = [t for t in rig.my_tokens(c["payer"]) if t.get("token_id") == tid]
        ok = vst == 200 and sst in (403, 409) and moved == (0, 0) and bool(still) and moved_on and still[0].get("status") not in ("expired", "released")
        return Outcome(f"verify HTTP {vst}; settle with the switch off HTTP {sst} {short(sb, 120)}; moved {tuple(str(x) for x in moved)}; "
                       f"the end {'moved on' if moved_on else 'had NOT moved on after 300 s'} (verify {short(end0, 40)}, then {short(end1, 40)}); "
                       f"the token after it: {still[0].get('status') if still else 'gone'}", ok)
    w.step("A8", "the switch off at A with one verified token open", "settle refused with a sentence, nothing moves, the sweep moves the token's end on "
           "while the switch is off, and the token is still there after it", s8)


def audit_given(w, c):
    return bool(c.get("person") and c.get("auditor_ident"))


def audit_active(w, c):
    rig, A, B = w.rig, w.a, w.b
    steps = [("G1", "the switch off: a grant is refused", "HTTP 403 partner_root"), ("G2", "the switch on: a grant is given, the network named", ""),
             ("G3", "a read through the auditor's own home", ""), ("G4", "a registry's own records are refused", ""), ("G5", "the switch off pauses; on reads again", "")]
    if not audit_given(w, c):
        skip_all(w, steps, "no person and auditor logins were given (--person-login, --auditor-login): the walk makes no accounts")
        return
    body = {"scope_kind": "developer", "grantee_remote_registry": c["auditor_ident"][0], "grantee_remote_identity": c["auditor_ident"][1],
            "purpose": "treaty walk (86-TW)", "reference": "86-TW", "expires_in_days": 1}
    if "payee" in c and rig.auditor_is_admin(B):        # a read on another registry is carried by an agent of the auditor: the walk's own agent of B is the admin's
        c["auditor_agent"] = c["payee"].did

    def g1():
        w.set_switch(A, AUDIT_MODE, "off")
        st, b = rig.grant_issue(A, body)
        return Outcome(f"HTTP {st}, {short(b)}", st == 403 and "partner_root" in json.dumps(b))
    w.step("G1", "the switch off: a grant is refused", "HTTP 403 with the code partner_root", g1)

    def g2():
        for fr in (A, B):
            w.set_switch(fr, AUDIT_MODE, "on")
        st, b = rig.grant_issue(A, body)
        gid = b.get("id") if st == 201 and isinstance(b, dict) else None
        if gid:
            c["grant"] = gid
            w.grants.append((A, gid))
        st2, d = rig.grant_get(A, gid) if gid else (0, {})
        cr = (d or {}).get("cross_root") or {}
        ok = st == 201 and bool(gid) and all(cr.get(k) for k in ("home_root", "host_root", "treaty")) and cr.get("governing_policy") == "host_frame"
        return Outcome(f"HTTP {st}; stamp {short(cr, 200)}; other_network {(d or {}).get('other_network')}", ok)
    w.step("G2", "the switch on: a grant is given, the network named", "HTTP 201; the grant carries the stamp {home_root, host_root, treaty, governing_policy: host_frame}", g2)

    def g3():
        gid = c.get("grant")
        if not gid:
            raise Unmeasured("G2 gave no grant")
        _, d = rig.grant_get(A, gid)
        reads = (d or {}).get("reads_available") or []
        if not reads:
            raise Unmeasured("the grant lists no read to ask for")
        c["read"] = reads[0] if isinstance(reads[0], str) else (reads[0].get("name") or reads[0].get("read"))
        st, rb = rig.audit_read(B, c["host_name"], gid, c.get("read"), c.get("auditor_agent"))
        _, d2 = rig.grant_get(A, gid)
        logged = [r for r in (d2 or {}).get("reads") or [] if (r.get("cross_root") or {}).get("treaty")]
        est, man = rig.evidence(A, gid)
        treaty = ((d2 or {}).get("cross_root") or {}).get("treaty")
        in_evidence = bool(treaty) and treaty in json.dumps(man)
        return Outcome(f"read {c['read']!r} HTTP {st}; the log shows {len(logged)} read(s) carrying the treaty; evidence HTTP {est} names the treaty: {in_evidence}",
                       st == 200 and len(logged) >= 1 and est == 200 and in_evidence)
    w.step("G3", "a read through the auditor's own home", "HTTP 200; the read log carries the treaty; the signed evidence names it", g3)

    def g4():
        st, b = rig.grant_issue(A, dict(body, scope_kind="frame_money", scope_ref=None), admin=True)
        txt = json.dumps(b)
        if st == 403 and "partner_frame_scope" in txt:
            return Outcome(f"HTTP {st}, {short(b, 160)}", True)
        if st in (400, 401, 403, 412, 422, 429, 503) and (re.search(r"two_factor_required|presence_(failed|locked|unchecked|replayed)", txt) or re.search(r"totp|presence|two-factor|2fa", txt, re.I)):
            raise Unmeasured(f"the frame-wide grant was refused for the administrator's second factor, which the walk does not hold (HTTP {st}), before its scope was judged: "
                             "the rule itself is held by test_audit_partner_act_v0686_ag.py and test_audit_partner_e2e_v0686_db.py")
        return Outcome(f"HTTP {st}, {short(b, 160)}", False)
    w.step("G4", "a registry's own records are refused", "a frame-wide grant (the registry's own records) to an auditor of the other network is refused: HTTP 403, code partner_frame_scope "
           "(an administrator's grant asks for the second factor first: the walk holds none, so there the step reads NOT MEASURED and the walk goes on)", g4, soft=True)

    def g5():
        gid = c.get("grant")
        if not gid:
            raise Unmeasured("G2 gave no grant")
        w.set_switch(A, AUDIT_MODE, "off")
        st_off, b_off = rig.audit_read(B, c["host_name"], gid, c.get("read"), c.get("auditor_agent"))
        _, d = rig.grant_get(A, gid)
        w.set_switch(A, AUDIT_MODE, "on")
        st_on, _ = rig.audit_read(B, c["host_name"], gid, c.get("read"), c.get("auditor_agent"))
        ok = st_off in (403, 409) and (d or {}).get("state") not in ("revoked",) and st_on == 200
        return Outcome(f"switch off: read HTTP {st_off} {short(b_off, 120)}, grant state {(d or {}).get('state')}; switch on: read HTTP {st_on}", ok)
    w.step("G5", "the switch off pauses, on reads again", "off: the read is refused and the grant is not revoked; on: the same grant reads again (200)", g5)


def after_the_first_wind_down(w, c):
    """The other side withdraws (B). One treaty carries the whole rest of the walk (a new opt-in is refused while a treaty winds down, and a severed one
    stays severed), so the three tokens the later steps need are authorized BEFORE it: the first for B's wind-down, the second for A's, the third open at the sever."""
    rig, A, B = w.rig, w.a, w.b
    if w.stopped:                       # nothing is asked of the networks after the walk stopped: the steps below say "not run"
        c["withdraw_err"] = f"the walk stopped at {w.stopped}"
    else:
        ready = True
        if "payee" in c:
            # A8 and G1 to G5 restarted A's registry (and B's) several times: an ordinary payment must be authorized again before the three tokens are asked
            ready = ready_to_pay(w, c, "an ordinary payment at A is authorized again after the restarts of A8 and G1 to G5")
            if not ready:
                c["withdraw_err"] = (f"no payment could be authorized at {A} for {RESTART_WAIT_S:.0f} s after the last switch was set, so the three tokens the "
                                     f"wind-down steps need do not exist; B has NOT withdrawn")
        if ready:
            if "payee" in c:
                for key in ("tok6", "tok7a", "tok7"):
                    _, ab, c[key] = authorize(w, c, ttl=3600)
                    c[key + "_id"] = ab.get("token_id") if isinstance(ab, dict) else None      # a refused verify names no token_id: the id is kept from here
                for key in ("tok6", "tok7a"):
                    if c.get(key):
                        rig.a2a(c["payer"], "verify", {"token": c[key]})
            try:
                rig.withdraw(B, emergency=False)
                w.withdrawn.add(B)
                c["withdrew"] = True
                c["drain_started"] = w.clock()           # the treaty's drain sunset runs from here to the sever
            except Unmeasured as e:
                c["withdraw_err"] = str(e)

    def a6():
        if not c.get("withdrew"):
            raise Unmeasured(c.get("withdraw_err") or "the treaty could not be put into a wind-down")
        if not c.get("tok6"):
            raise Unmeasured("no token was authorized before the wind-down")
        st2, b2 = rig.a2a(c["payer"], "authorize", {"target_agent_did": c["payee"].did, "amount": str(w.amount)})
        if st2 == 200 and isinstance(b2, dict) and b2.get("token"):
            w.tokens.append((A, c["payer"], b2["token"]))
        sst, _ = rig.send(c["payer"], c["payee"].did, str(w.amount))        # B refuses both at once
        # A hears of B's withdrawal with its next cycle (30 s in the template); until then verify at A still says active
        seen, heard = wait_for(w, lambda: other_side_treaty(rig.partners(A)).get("state"), lambda s: s == "winding_down", RESTART_WAIT_S, label="A6: A's page reads the other side winding_down")
        vst, vb = rig.a2a(c["payer"], "verify", {"token": c["tok6"]})
        vb = vb if isinstance(vb, dict) else {}
        tr = vb.get("treaty") or {}
        ok = st2 in (403, 409) and sst in (403, 409) and heard and vst == 200 and vb.get("valid") is True and tr.get("state") == "draining" and bool(tr.get("until"))
        return Outcome(f"new authorize HTTP {st2}; plain send HTTP {sst}; A's page reads the other side {seen!r}{'' if heard else f' (NOT winding_down after {RESTART_WAIT_S:.0f} s)'}; "
                       f"verify HTTP {vst} valid {vb.get('valid')} treaty {short(tr)}", ok)
    w.step("A6", "the other side withdraws (a wind-down)", "a new authorize and a plain send refused at once; A's page reads winding_down within 240 s; "
           "then verify still valid with treaty.state draining and its end", a6)

    def a6b():
        if not c.get("tok6"):
            raise Unmeasured("no token was authorized before the wind-down")
        g0 = rig.balance(c["payee"])
        st, b = rig.a2a(c["payer"], "settle", {"token": c["tok6"]})
        status, _ = settled(w, c["payer"], b.get("token_id") if isinstance(b, dict) else None)
        if status:
            forget(w, c["tok6"])
        grown = rig.balance(c["payee"]) - g0
        return Outcome(f"settle HTTP {st}, then {'settled' if status else 'not settled'}; payee grew {grown}", st == 200 and bool(status) and grown > 0, amount_ok=bool(status) and grown > 0)
    w.step("A6b", "during the wind-down the settle still pays", "the settle of the token authorized before still pays", a6b)

    def g6():
        if not audit_given(w, c) or not c.get("grant"):
            raise Unmeasured("no grant stands (G2 did not run, or no logins were given)")
        st_read, _ = rig.audit_read(B, c["host_name"], c["grant"], c.get("read"), c.get("auditor_agent"))
        return Outcome(f"the running grant reads: HTTP {st_read}", st_read == 200)
    w.step("G6", "a running grant reads on during a wind-down", "the running grant reads (200) while B's side is winding down (a new grant is asked below, after A has withdrawn too: A decides by its own treaty row)", g6)


def second_wind_down_and_sever(w, c):
    """From A's side: A withdraws too (the second token is still to be paid), then the treaty is severed with the third still open."""
    rig, A, B = w.rig, w.a, w.b
    if "payee" in c and not w.stopped:
        try:
            rig.withdraw(A, emergency=False)
            w.withdrawn.add(A)
            c["a_withdrew"] = True
        except Unmeasured as e:
            c["a_withdraw_err"] = str(e)

    def a7a():
        if not c.get("a_withdrew"):
            raise Unmeasured(c.get("a_withdraw_err") or "the walk's agents were not made, or the walk stopped before A could withdraw")
        if not c.get("tok7a"):
            raise Unmeasured("no second token was authorized before the first wind-down")
        st2, _ = rig.a2a(c["payer"], "authorize", {"target_agent_did": c["payee"].did, "amount": str(w.amount)})
        vst, vb = rig.a2a(c["payer"], "verify", {"token": c["tok7a"]})
        vb = vb if isinstance(vb, dict) else {}
        tr = vb.get("treaty") or {}
        g0 = rig.balance(c["payee"])
        sst, sb = rig.a2a(c["payer"], "settle", {"token": c["tok7a"]})
        status, _ = settled(w, c["payer"], sb.get("token_id") if isinstance(sb, dict) else None)
        if status:
            forget(w, c["tok7a"])
        grown = rig.balance(c["payee"]) - g0
        ok = st2 in (403, 409) and vb.get("valid") is True and tr.get("state") == "draining" and sst == 200 and bool(status) and grown > 0
        return Outcome(f"new authorize HTTP {st2}; verify valid {vb.get('valid')} treaty {short(tr)}; settle HTTP {sst}, then {'settled' if status else 'not settled'}, payee grew {grown}",
                       ok, amount_ok=bool(status) and grown > 0)
    w.step("A7a", "A withdraws too", "a new authorize refused, verify valid with treaty.state draining, the second token's settle still pays", a7a)

    def g6b():
        if not audit_given(w, c) or not c.get("grant"):
            raise Unmeasured("no grant stands (G2 did not run, or no logins were given)")
        if not c.get("a_withdrew"):
            raise Unmeasured(c.get("a_withdraw_err") or "A did not withdraw")
        body2 = {"scope_kind": "developer", "grantee_remote_registry": c["auditor_ident"][0], "grantee_remote_identity": c["auditor_ident"][1],
                 "purpose": "treaty walk (86-TW), a second grant", "expires_in_days": 1}

        def ask():
            st_new, bn = rig.grant_issue(A, body2)
            if st_new == 201 and isinstance(bn, dict) and bn.get("id"):
                w.grants.append((A, bn["id"]))                # a grant that should not exist is revoked with the rest
            return st_new, bn
        # A decides by ITS OWN treaty row: until it has withdrawn too, a new grant is allowed (a registry-side gap for V0687, not the walk's)
        (st_new, bn), done = wait_for(w, ask, lambda r: r[0] == 201 or (r[0] == 403 and "treaty_draining" in json.dumps(r[1])), 60, every=5,
                                      label="G6b: A's own treaty row reads draining for a new grant")
        return Outcome(f"a new grant at A: HTTP {st_new} {short(bn, 120)}", st_new == 403 and "treaty_draining" in json.dumps(bn))
    w.step("G6b", "a new grant is refused once both sides withdrew", "a new grant at A is refused (403 treaty_draining) after A has withdrawn too", g6b)

    try:
        if c.get("a_withdrew") and not w.stopped:
            c["severed_after"] = rig.now()                # a notice about the sever is newer than this
            try:
                rig.withdraw(A, emergency=True)
            finally:                                      # the seconds count to the moment the sever call returned (or failed)
                if c.get("drain_started") is not None:
                    c["drain_seconds"] = max(0.0, w.clock() - c["drain_started"])
            c["severed"] = True
            w.severed = True
            if c.get("drain_seconds") is not None:
                took = c["drain_seconds"]
                w.waits.append(dict(label="B's withdrawal to the sever (the treaty's drain sunset)", seconds=round(took, 1), limit=DRAIN_SUNSET_S, ok=took < DRAIN_SUNSET_S))
                w.out(f"    {took:.0f} s from B's withdrawal to the sever (the drain sunset is {DRAIN_SUNSET_S:.0f} s)" + ("" if took < DRAIN_SUNSET_S else "  (THE SUNSET HAD PASSED)"))
    except Unmeasured as e:
        c["sever_err"] = str(e)

    def a7():
        if not c.get("severed"):
            late = f" ({c['drain_seconds']:.0f} s after B's withdrawal; the drain sunset is {DRAIN_SUNSET_S:.0f} s)" if c.get("drain_seconds") is not None else ""
            raise Unmeasured((c.get("sever_err") or "the treaty could not be severed (no wind-down from A's side to end)") + late)
        if not c.get("tok7"):
            raise Unmeasured("no third token was authorized before the first wind-down")
        if (c.get("drain_seconds") or 0) >= DRAIN_SUNSET_S:
            raise Unmeasured(f"{c['drain_seconds']:.0f} s passed from B's withdrawal to the sever: the drain sunset of {DRAIN_SUNSET_S:.0f} s had passed, so the treaty ended by itself")
        p0, g0 = rig.balance(c["payer"]), rig.balance(c["payee"])
        st, b = rig.a2a(c["payer"], "verify", {"token": c["tok7"]})
        b = b if isinstance(b, dict) else {}
        if not c.get("tok7_id"):
            raise Unmeasured("the third token's authorize answer carried no token_id, so its status cannot be followed")
        mine = [t for t in rig.my_tokens(c["payer"]) if t.get("token_id") == c["tok7_id"]]
        moved = (p0 - rig.balance(c["payer"]), rig.balance(c["payee"]) - g0)
        not_consumed = bool(mine) and mine[0].get("status") in ("authorized", "released", "expired")
        why = b.get("error") or b.get("reason")
        return Outcome(f"verify HTTP {st} valid {b.get('valid')} reason {short(why, 120)}; token status {mine[0].get("status") if mine else "gone"}; moved {tuple(str(x) for x in moved)}",
                       st == 200 and b.get("valid") is False and bool(why) and not_consumed and moved == (0, 0))
    w.step("A7", "sever with a token still open", "verify answers valid false with the reason, the token is not consumed and nothing moves", a7)

    def g7():
        if not c.get("grant"):
            raise Unmeasured("no grant stands")
        _, d0 = rig.grant_get(A, c["grant"])
        lines_before = len((d0 or {}).get("reads") or [])
        st_r, _ = rig.audit_read(B, c["host_name"], c["grant"], c.get("read"), c.get("auditor_agent"))
        _, d = rig.grant_get(A, c["grant"])
        lines_after = len((d or {}).get("reads") or [])
        # after the sever the refusal may come from the gateway (400, 502) instead of the registry (403): not 200, and no new line in the grant's read log
        return Outcome(f"the grant reads {(d or {}).get('state')!r}; a read: HTTP {st_r}; the read log has {lines_before} line(s) before it and {lines_after} after",
                       (d or {}).get("state") == "revoked" and st_r != 200 and lines_after == lines_before)
    w.step("G7", "revoked when the treaty ends", "the grant is revoked; a read is not answered 200 (the gateway may refuse it, 400 or 502, instead of the registry, 403) and adds no line to the grant's read log", g7)

    def g7b():
        if not audit_given(w, c) or not c.get("grant"):
            raise Unmeasured("no grant stands")
        if not c.get("severed_after"):
            raise Unmeasured("the treaty was not severed by the walk, so there is no sever for a notice to follow")
        rows = rig.notifications(A)
        told = [n for n in rows if "is severed" in json.dumps(n) and notice_newer(n, c["severed_after"])]
        return Outcome(f"{len(told)} notice(s) of {len(rows)} say 'is severed' and are newer than the sever", bool(told))
    w.step("G7b", "the audited side is told", "the audited person has a notice that the grant ended because the treaty 'is severed', newer than the sever", g7b)


def notice_newer(n, moment):
    """True when the notice's created_at is not earlier than `moment` (a datetime). A notice with no readable time is not newer: it proves nothing about this sever."""
    raw = n.get("created_at") if isinstance(n, dict) else None
    try:
        t = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return False
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return t >= moment


def preflight(w, c):
    """P0 (86-TW run 2, 2026-12-19: G3 read 404 because audit grants were off on the partner network): before any agent is made the walk reads each
    network's PUBLIC registry-config and checks what the steps will need of it. It changes nothing. When an answer is wrong or cannot be read the walk
    stops here, with or without --stop-on-fail, and has made nothing."""
    A, B = w.a, w.b
    need = [("audit_grants_enabled", "audit grants")] if audit_given(w, c) else []

    def p0():
        facts, wrong = [], []
        for fr in (A, B):
            cfg = w.rig.public_config(fr)
            for key, words in need:
                got = cfg.get(key)
                facts.append(f"{fr}: {key} {got}")
                if got is not True:
                    wrong.append(f"{words} are not switched on at {fr} ({key} reads {got!r}): the steps G1 to G7b would read 404 there")
        if not need:
            facts.append("nothing is needed of the networks' config (no person and auditor logins: the audit steps do not run)")
        return Outcome("; ".join(facts), not wrong, note="; ".join(wrong))
    keep, w.stop_on_fail = w.stop_on_fail, False         # P0 stops the walk itself, in its own words, whatever --stop-on-fail says
    try:
        r = w.step("P0", "start check: what the steps need of both networks", "each network's public registry-config says audit grants are on "
                   "(audit_grants_enabled true), read before any agent is made", p0)
    finally:
        w.stop_on_fail = keep
    if r and r["verdict"] != PASS and not w.stopped:
        w.stopped = f"P0: {r['note'] or r['verdict']}"
        w.out(f"*** STOP: {w.stopped}: the steps after it do not run, and nothing was made")


def walk_all(w, c):
    try:
        c["host_name"] = None
        try:
            c["host_name"] = w.rig.registry_name(w.a)
        except Unmeasured:
            pass
        preflight(w, c)
        a2a_active(w, c)
        audit_active(w, c)
        after_the_first_wind_down(w, c)
        second_wind_down_and_sever(w, c)
    finally:
        crashed = sys.exc_info()[0] is not None
        if w.stop_on_fail and not w.undo_after_stop and (w.stopped or crashed):
            w.stopped = w.stopped or "the walk itself crashed"
            w.leave_standing()
        else:
            w.undo()


# ── the real rig: normal routes only, over HTTP ───────────────────────────────────────────────────
def http(method, url, body=None, headers=None, form=False, timeout=30):
    """(status, parsed body). A refusal is an answer; a network that does not answer is Unmeasured. Nothing here prints a header or a body."""
    data, hdrs = None, dict(headers or {})
    if body is not None:
        if form:
            data, hdrs["Content-Type"] = urllib.parse.urlencode(body).encode(), "application/x-www-form-urlencoded"
        else:
            data, hdrs["Content-Type"] = json.dumps(body).encode(), "application/json"
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            st, raw = r.status, r.read()
    except urllib.error.HTTPError as e:
        st, raw = e.code, e.read()
    except (urllib.error.URLError, OSError, ssl.SSLError) as e:
        raise Unmeasured(f"{method} {urllib.parse.urlparse(url).path} did not answer ({type(e).__name__})")
    try:
        return st, (json.loads(raw) if raw else {})
    except ValueError:
        return st, {"_text": raw.decode("utf-8", "replace")[:500]}


class FrameCfg:
    """One frame as the frames file names it. Only the file's own keys are read; nothing is looked up on the host."""

    def __init__(self, name, d):
        self.name = name
        self.base = (d.get("base") or "").rstrip("/")
        self.public_base = (d.get("public_base") or self.base).rstrip("/")     # the address its cards publish
        self.es = (d.get("event_store") or "").rstrip("/")                      # its ledger's supply audit (loopback)
        self.admin_secret = d.get("admin_secret")                              # a 600 file: {admin_email, admin_password}
        self.registry_name = d.get("registry_name")                            # the name its card gives it
        self.partner_root = d.get("partner_root")                              # the OTHER network's genesis trust domain, as this frame names it
        self.partner_genesis_hash = d.get("partner_genesis_hash")              # the hash of that genesis certificate
        for k in ("base", "admin_secret"):
            if not d.get(k):
                raise Refused(f"frame {name}: the frames file has no {k!r}")


def load_frames(path):
    with open(path) as fh:
        d = json.load(fh)
    return {n: FrameCfg(n, v) for n, v in (d.get("frames") or d).items()}


class Agent:
    def __init__(self, frame, label, did, client_id=None, secret=None):
        self.frame, self.label, self.did, self.client_id, self.secret = frame, label, did, client_id, secret
        self.jwt = None


class HttpRig(Rig):
    HEALTH_WAIT_S = 240

    def __init__(self, frames, switch_read_cmd=None, switch_cmd=None, person_login=None, auditor_login=None, call=http, run=subprocess.run,
                 sleep=time.sleep, names_on_port=containers_on_port):
        for fc in frames.values():
            for addr in (fc.base, fc.public_base, fc.es):
                if addr:
                    refuse_production(addr, names_on_port)
        self.frames, self.switch_read_cmd, self.switch_cmd = frames, switch_read_cmd, switch_cmd
        self.person_login, self.auditor_login = person_login, auditor_login
        self.call, self.run, self.sleep = call, run, sleep
        self._jwts = {}

    # -- logins (read from 600 files; never printed) --------------------------------------------
    def _secret(self, path):
        try:
            with open(path) as fh:
                d = json.load(fh)
        except (OSError, ValueError):
            raise Unmeasured(f"the login file {os.path.basename(str(path))} could not be read")
        email, pw = d.get("admin_email") or d.get("email"), d.get("admin_password") or d.get("password")
        if not email or not pw:
            raise Unmeasured(f"the login file {os.path.basename(str(path))} has no email and password")
        return email, pw, d

    def _login(self, frame, who):
        key = (frame, who)
        if key in self._jwts:
            return self._jwts[key]
        own = self.frames[frame].admin_secret
        path = {"admin": own, "person": self.person_login or own, "auditor": self.auditor_login or own}[who]
        if not path:
            raise Unmeasured(f"no login was given for the {who} of {frame}")
        email, pw, _ = self._secret(path)
        st, b = self.call("POST", self.frames[frame].base + "/api/v1/auth/login", {"username": email, "password": pw}, form=True)
        if st != 200 or not isinstance(b, dict) or not b.get("access_token"):
            raise Unmeasured(f"the {who} login at {frame} answered HTTP {st}")
        self._jwts[key] = b["access_token"]
        return self._jwts[key]

    def _as(self, frame, who, method, path, body=None, params=None):
        for attempt in (1, 2):
            jwt = self._login(frame, who)
            url = self.frames[frame].base + path + (("?" + urllib.parse.urlencode(params)) if params else "")
            st, b = self.call(method, url, body, headers={"Authorization": f"Bearer {jwt}"})
            if st == 401 and attempt == 1:
                self._jwts.pop((frame, who), None)
                continue
            return st, b

    def _agent_call(self, agent, method, path, body=None, params=None):
        for attempt in (1, 2):
            if not agent.jwt:
                st, b = self.call("POST", self.frames[agent.frame].base + "/api/v1/auth/agent/token",
                                  {"username": agent.client_id, "password": agent.secret}, form=True)
                if st != 200 or not isinstance(b, dict) or not b.get("access_token"):
                    raise Unmeasured(f"the agent {agent.label} could not get a token at {agent.frame} (HTTP {st})")
                agent.jwt = b["access_token"]
            url = self.frames[agent.frame].base + path + (("?" + urllib.parse.urlencode(params)) if params else "")
            st, b = self.call(method, url, body, headers={"Authorization": f"Bearer {agent.jwt}"})
            if st == 401 and attempt == 1:
                agent.jwt = None
                continue
            return st, b

    # -- switches (the frame's own tool, given as two commands) ----------------------------------
    def _cmd(self, tmpl, **kw):
        if not tmpl:
            raise Unmeasured("no switch command was given (--switch-read-cmd / --switch-cmd): the frame's switches cannot be read or set from here")
        args = [a.format(**kw) for a in shlex.split(tmpl)]
        try:
            r = self.run(args, capture_output=True, text=True, timeout=900)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise Unmeasured(f"the switch command could not run ({type(e).__name__})")
        lines = [x for x in (r.stdout or "").strip().splitlines() if x.strip()]
        if r.returncode != 0 or not lines:
            raise Unmeasured(f"the switch command failed (rc {r.returncode}): {(r.stderr or '').strip()[-160:]}")
        last = lines[-1].strip()
        if last.startswith("STATE "):
            # release's treaty_switch_sbx.py ends with `STATE NODE name=value ...`, read from the running container: the value asked for is in it
            pairs = dict(tok.split("=", 1) for tok in last.split()[2:] if "=" in tok)
            if kw.get("name") not in pairs:
                raise Unmeasured(f"the switch tool's last line names no {kw.get('name')}: {last[:160]}")
            return pairs[kw["name"]]
        return last

    def switch_get(self, frame, name):
        return self._cmd(self.switch_read_cmd, frame=frame, name=name)

    def switch_set(self, frame, name, value):
        self._cmd(self.switch_cmd, frame=frame, name=name, value=value)
        for k in [k for k in self._jwts if k[0] == frame]:
            self._jwts.pop(k, None)
        end = time.monotonic() + self.HEALTH_WAIT_S
        while time.monotonic() < end:
            try:
                if self.call("GET", self.frames[frame].base + "/health", None, timeout=15)[0] == 200:
                    return
            except Unmeasured:
                pass
            self.sleep(3)
        raise Unmeasured(f"{frame} did not answer its health route within {self.HEALTH_WAIT_S} s after {name} was set")

    # -- the ledgers --------------------------------------------------------------------------------
    def supply_delta(self, frame):
        fc = self.frames[frame]
        if not fc.es:
            raise Unmeasured(f"the frames file names no event store for {frame}")
        st, b = self.call("GET", fc.es + "/api/v1/projections/supply-audit", None)
        d = dec((b or {}).get("delta")) if isinstance(b, dict) else None
        if st != 200 or d is None:
            raise Unmeasured(f"the supply audit of {frame} answered HTTP {st} without a delta")
        return float(d)

    def partners(self, frame):
        """The partners page of `frame`, with the opt-ins cut down to the one for the other network's root (a sandbox's page also lists the
        severed treaties of earlier partner networks; none of them is this walk's)."""
        st, b = self._as(frame, "admin", "GET", "/api/v1/admin/federation/partners")
        if st != 200 or not isinstance(b, dict):
            raise Unmeasured(f"the partners page of {frame} answered HTTP {st}")
        root = self.frames[frame].partner_root
        if root:
            mine = [o for o in b.get("opt_ins") or [] if (o.get("trust_domain") or "").lower() == root.lower()]
            if not mine:
                raise Unmeasured(f"the partners page of {frame} names no opt-in to {root}")
            b = dict(b, opt_ins=mine)
        return b

    def registry_name(self, frame):
        n = self.frames[frame].registry_name
        if not n:
            raise Unmeasured(f"the frames file gives no registry_name for {frame}")
        return n

    def public_config(self, frame):
        st, b = self.call("GET", self.frames[frame].base + "/api/v1/public/registry-config")
        if st != 200 or not isinstance(b, dict):
            raise Unmeasured(f"the public registry-config of {frame} answered HTTP {st}")
        return b

    def now(self):
        return now_utc()

    def login_words(self, who, frame):
        """Whose login the walk uses for `who`, in words (never the login itself)."""
        path = {"person": self.person_login, "auditor": self.auditor_login}.get(who)
        own = self.frames[frame].admin_secret
        return f"the frame admin of {frame}" if (not path or path == own) else f"the login file {os.path.basename(str(path))}"

    def auditor_identity(self, frame):
        """The auditor's id at its home: `remote_identity` in the login file when it has one, else the developer id its own profile route gives."""
        _, _, d = self._secret(self.auditor_login or self.frames[frame].admin_secret)
        if d.get("remote_identity"):
            return str(d["remote_identity"])
        st, b = self._as(frame, "auditor", "GET", "/api/v1/auth/profile")
        if st != 200 or not isinstance(b, dict) or b.get("id") in (None, ""):
            raise Unmeasured(f"the auditor's profile at {frame} answered HTTP {st} without an id")
        return str(b["id"])

    # -- agents --------------------------------------------------------------------------------------
    def new_agent(self, frame, label, fund):
        fc = self.frames[frame]
        st, b = self._as(frame, "admin", "POST", "/api/v1/onboard/bootstrap/request-token", {"agent_type_hint": "treaty_walk", "requested_by": "treaty_walk"})
        tok = b.get("bootstrap_token") if isinstance(b, dict) else None
        if st not in (200, 201) or not tok:
            raise Unmeasured(f"no bootstrap token at {frame} (HTTP {st})")
        name = f"treaty-walk-{label}-{int(time.time())}"
        url = f"{fc.public_base}/agents/{name}"
        card = {"protocolVersion": "1.0", "agentVersion": "1.0", "name": name, "description": "the 86-TW treaty walk's own agent: retired when the walk ends",
                "humanReadableId": name, "provider": {"name": "treaty walk", "url": fc.public_base},
                "supportedInterfaces": [{"url": url, "protocolBinding": "JSONRPC", "protocolVersion": "1.0"}],
                "securitySchemes": {"agent_jwt": {"type": "oauth2", "flows": {"clientCredentials": {"tokenUrl": fc.public_base + "/api/v1/auth/agent/token", "scopes": {}}}}},
                "security": [{"agent_jwt": []}], "capabilities": {"streaming": False, "tags": ["treaty-walk"]}, "url": url, "preferredTransport": "JSONRPC",
                "metadata": {"status": "active", "teg_enabled": True}}
        st, b = self.call("POST", fc.base + "/api/v1/onboard/create_agent", {"agent_did_method": "theprotocol", "agent_card": card},
                          headers={"Bootstrap-Token": tok})
        if st not in (200, 201) or not isinstance(b, dict) or not b.get("agent_did"):
            raise Unmeasured(f"the agent could not be made at {frame} (HTTP {st})")
        ag = Agent(frame, name, b["agent_did"], b.get("client_id"), b.get("client_secret"))
        if fund > 0:
            st, b = self._as(frame, "admin", "POST", "/api/v1/teg/treasury/fund-agent",
                             {"target_agent_did": ag.did, "amount": format(fund, "f"), "reason": "treaty walk (86-TW)"})
            if st not in (200, 201):
                raise Unmeasured(f"the agent {name} could not be funded at {frame} (HTTP {st})")
        return ag

    def balance(self, agent):
        st, b = self._agent_call(agent, "GET", "/api/v1/teg/balance")
        d = dec((b or {}).get("balance")) if isinstance(b, dict) else None
        if st != 200 or d is None:
            raise Unmeasured(f"the balance of {agent.label} answered HTTP {st}")
        return d

    def retire_agent(self, agent):
        left = ""
        try:
            held = self.balance(agent)
            if held > 0:
                st, _ = self._as(agent.frame, "admin", "POST", "/api/v1/teg/treasury/receive",
                                 {"source_agent_did": agent.did, "amount": format(held, "f"), "reason": "treaty_walk_fixture_retired",
                                  "reference_id": f"treaty-walk-{agent.did[-12:]}"})
                left = f"{held} given back (HTTP {st})" if st in (200, 201) else f"{held} NOT given back (HTTP {st})"
            else:
                left = "nothing held"
        except Unmeasured as e:
            left = f"its balance could not be read ({e})"
        st, _ = self._as(agent.frame, "admin", "DELETE", f"/api/v1/developers/me/agents/{agent.did}")
        return f"{left}; deleted HTTP {st}"

    def a2a(self, agent, op, body):
        return self._agent_call(agent, "POST", f"/api/v1/a2a-payment/{op}", body)

    def my_tokens(self, agent):
        st, b = self._agent_call(agent, "GET", "/api/v1/a2a-payment/my-tokens")
        if st != 200 or not isinstance(b, list):
            raise Unmeasured(f"my-tokens of {agent.label} answered HTTP {st}")
        return b

    def send(self, agent, target_did, amount):
        """A plain payment to an agent of the other network, by the one route that decides local or cross-registry (smart send)."""
        return self._agent_call(agent, "POST", "/api/v1/teg/send", {"receiver_did": target_did, "amount": amount, "message": "treaty walk (86-TW)"})

    # -- the treaty ------------------------------------------------------------------------------------
    def _root(self, frame):
        fc = self.frames[frame]
        if not fc.partner_root:
            raise Unmeasured(f"the frames file gives no partner_root for {frame}")
        return fc

    def withdraw(self, frame, emergency):
        fc = self._root(frame)
        st, b = self._as(frame, "admin", "POST", "/api/v1/admin/federation/partners/withdraw",
                         {"trust_domain": fc.partner_root, "reason": "treaty walk (86-TW)", "emergency": bool(emergency)})
        if st != 200:
            raise Unmeasured(f"the withdrawal at {frame} answered HTTP {st} {short(b, 120)}")

    def opt_in(self, frame):
        fc = self._root(frame)
        if not fc.partner_genesis_hash:
            raise Unmeasured(f"the frames file gives no partner_genesis_hash for {frame}")
        st, b = self._as(frame, "admin", "POST", "/api/v1/admin/federation/partners/opt-in",
                         {"trust_domain": fc.partner_root, "genesis_hash": fc.partner_genesis_hash})
        if st != 200:
            raise Unmeasured(f"the opt-in at {frame} answered HTTP {st} {short(b, 120)}")

    def treaty_state_at(self, frame):
        try:
            for root in self.partners(frame).get("opt_ins") or []:
                t = root.get("treaty")
                return t.get("state") if isinstance(t, dict) else t
        except Unmeasured:
            return None
        return None

    # -- audit grants ----------------------------------------------------------------------------------
    def grant_issue(self, frame, body, admin=False):
        return self._as(frame, "admin" if admin else "person", "POST", "/api/v1/audit-grants", body)

    def grant_get(self, frame, grant_id):
        return self._as(frame, "person", "GET", f"/api/v1/audit-grants/{grant_id}")

    def grant_revoke(self, frame, grant_id, reason):
        return self._as(frame, "person", "POST", f"/api/v1/audit-grants/{grant_id}/revoke", {"reason": reason})

    def audit_read(self, home_frame, host_name, grant_id, read, agent_did=None):
        if not read:
            raise Unmeasured("no read name to ask for")
        body = {"registry": host_name, "grant_id": grant_id, "read": read}
        if agent_did:
            body["agent_did"] = agent_did
        st, b = self._as(home_frame, "auditor", "POST", "/api/v1/audit-passport/read", body)
        if st == 409 and "no_agent" in json.dumps(b):
            raise Unmeasured("the auditor has no agent of their own to carry their card (a read on another registry needs one)")
        return st, b

    def auditor_is_admin(self, frame):
        return not self.auditor_login or self.auditor_login == self.frames[frame].admin_secret

    def evidence(self, frame, grant_id):
        return self._as(frame, "person", "GET", f"/api/v1/audit-grants/{grant_id}/evidence")

    def notifications(self, frame):
        st, b = self._as(frame, "person", "GET", "/api/v1/notifications/feed", params={"limit": 50})
        if st != 200 or not isinstance(b, dict) or not isinstance(b.get("entries"), list) or b.get("available") is False:
            raise Unmeasured(f"the notification feed of the person at {frame} answered HTTP {st}" + ("" if st != 200 else " without a readable feed"))
        return b["entries"]


# ── recorded answers: a model of the two networks that answers as the routes are documented to (86-TX Part B, 86-AG) ──
WRONG_ANSWERS = {
    "authorize-off-allowed": "A1",     # the switch is off and the authorize is answered 200
    "verify-treaty-active": "A6",      # the wind-down is verified as still active
    "settle-pays-nothing": "A4",       # the settle moves nothing to the payee
    "grant-without-stamp": "G2",       # a given grant carries no cross_root stamp
    "supply-not-zero": "A4",           # the ledger of the payee's network reads 0.5 after the first settle
    "reservation-stays": "A5",         # a released token's reservation is still there at A
    "token-end-not-moved": "A8",       # while the switch is off the sweep does not move the token's end on
    "frame-grant-given": "G4",         # a frame-wide grant to an auditor of the other network is given (201)
    "new-grant-after-both-withdrew": "G6b",   # A has withdrawn too and a new grant is still given
    "read-after-sever-answered": "G7",        # after the sever a read is answered 200 and adds a line to the grant's read log
    "no-sever-notice": "G7b",                 # nobody is told that the treaty is severed (only an old notice and one about audit stand)
}


class ModelRig(Rig):
    def __init__(self, a="net-a", b="net-b", wrong=None, fee=Decimal("0.01"), lag=0, open_lag=None, hear_lag=None, release_lag=None, sweep_lag=None, restart_lag=None, audit_off=(), config_unread=(), g4_refusal=None, gateway_after_sever=None, foreign_reservation=False):
        """`g4_refusal` is what a frame-wide grant is answered with when it is NOT given: None for the scope refusal, "two_factor" (HTTP 412) or "presence_failed" (403) for the administrator's second factor, which comes first; `gateway_after_sever` is the status a gateway answers a read with after the sever (None: the registry's 403). `audit_off` names the frames whose public registry-config says audit grants are off, `config_unread` those whose config cannot be read. `lag` is how many asks or reads the slow parts of the real networks take to catch up (0: instantly): B's ledger reads the switch once a minute
        (`open_lag`: the authorize is refused that many times after it is turned on), A hears of B's withdrawal with its next cycle (`hear_lag`: that many
        reads of its page say active), B hears of a release with A's next sweep (`release_lag`: that many reads of its page still show the reservation), and
        the sweep moves a verified token's end on while the switch is off (`sweep_lag`: only on the read after that many). Each defaults to `lag`."""
        if wrong is not None and wrong not in WRONG_ANSWERS:
            raise ValueError(f"unknown wrong answer {wrong!r}: one of {sorted(WRONG_ANSWERS)}")
        self.A, self.B, self.wrong, self.fee, self.lag = a, b, wrong, fee, lag
        self.audit_off, self.config_unread = tuple(audit_off), tuple(config_unread)
        self.g4_refusal, self.gateway_after_sever, self.foreign_reservation = g4_refusal, gateway_after_sever, foreign_reservation
        self.lags = {k: (lag if v is None else v) for k, v in (("open", open_lag), ("hear", hear_lag), ("release", release_lag), ("sweep", sweep_lag), ("restart", restart_lag))}
        self._open_after, self._unheard, self._ghost = 0, 0, {}
        self.sw = {(f, n): v for f in (a, b) for n, v in ((A2A_MODE, "off"), (AUDIT_MODE, "off"), (SMART, "false"))}
        self.treaty, self.drain_by = "active", None
        self.bal, self.agents, self.tokens, self.grants, self.notes = {}, {}, [], {}, []
        self.work_moved, self.settled_count, self.n, self.opted = Decimal("0"), 0, 0, {a: True, b: True}
        self.log = []
        self.notes.append({"title": "An audit grant ended: the treaty ended", "body": "The audit grant agr_old for an auditor on another registry ended because the treaty with "
                           "an older root is severed. Nothing more is read under it.", "created_at": "2026-12-01T00:00:00+00:00"})       # an older notice: it must not count

    def _id(self, p):
        self.n += 1
        return f"{p}{self.n:04d}"

    def _token(self):
        """The shape of a real payment token: apt_ and 64 hex characters."""
        self.n += 1
        return "apt_" + format(self.n, "064x")

    def now(self):
        return now_utc()

    # the switches
    def switch_get(self, frame, name):
        return self.sw[(frame, name)]

    def switch_set(self, frame, name, value):
        self.sw[(frame, name)] = value
        if frame == self.B and name == A2A_MODE and value == "on":
            self._open_after = self.lags["open"]
        elif name == AUDIT_MODE and self.lags["restart"]:
            self._open_after = max(self._open_after, self.lags["restart"])     # G1 to G5 restart registries: the ledger refuses until it has read again

    def supply_delta(self, frame):
        if self.wrong == "supply-not-zero" and frame == self.B and self.settled_count >= 1:
            return 0.5
        return 0.0

    def registry_name(self, frame):
        return f"{frame}.registry"

    def public_config(self, frame):
        if frame in self.config_unread:
            raise Unmeasured(f"the public registry-config of {frame} answered HTTP 503")
        return {"audit_grants_enabled": frame not in self.audit_off}

    def auditor_identity(self, frame):
        return "auditor-1"

    # the treaty
    def withdraw(self, frame, emergency):
        self.opted[frame] = False
        if emergency:
            self.treaty = "severed"
            for t in self.tokens:
                if t["status"] in ("authorized", "consumed"):
                    t["reserved"] = False
            for g in self.grants.values():
                g["state"] = "revoked"
            if self.wrong != "no-sever-notice":
                self.notes.append({"title": "An audit grant ended: the treaty ended", "body": f"The audit grant ended because the treaty with {self.B} is severed. Nothing more is read under it.",
                                   "created_at": self.now().isoformat()})
        else:
            self.treaty, self.drain_by = "draining", frame
            self._unheard = self.lags["hear"] if frame == self.B else 0

    def opt_in(self, frame):
        if self.treaty != "active":
            raise Unmeasured("the opt-in was refused: the treaty winds down or was severed (opt in again once it is severed, and the other frames' rows stay revoked)")
        self.opted[frame] = True
        if all(self.opted.values()):
            self.treaty, self.drain_by = "active", None

    def treaty_state_at(self, frame):
        return self.treaty

    def partners(self, frame):
        seen = {"active": "active", "draining": "winding_down", "severed": "ended"}[self.treaty]
        if frame == self.A and self.treaty == "draining" and self._unheard > 0:
            self._unheard -= 1
            seen = "active"
        held = [t for t in self.tokens if t["reserved"]]
        own = self.tokens[0]["payee"] if self.tokens else "x"
        rows = [{"id": t["id"], "act": "a2a", "payee_did": t["payee"], "amount": str(t["amount"]), "since": now_utc().isoformat()} for t in held]
        if self.foreign_reservation:                 # a reservation of another run on the same treaty: it is never this walk's
            rows.append({"id": "crr_of_an_earlier_run", "act": "a2a", "payee_did": "did:theprotocol:an-earlier-run", "amount": "1", "since": "2026-12-19T07:57:17+00:00"})
        if frame != self.A:
            for tid in list(self._ghost):
                if self._ghost[tid] > 0:
                    self._ghost[tid] -= 1
                    rows.append({"id": f"ghost-{tid}", "act": "a2a", "payee_did": own, "amount": "1", "since": now_utc().isoformat()})
        if self.wrong == "reservation-stays" and any(t["status"] == "released" for t in self.tokens):
            rows.append({"id": "crr_stuck", "act": "a2a", "payee_did": own, "amount": "1", "since": now_utc().isoformat()})
        fr = ({"trust_domain": "net-b.example", "outbound": {"treaty": {"state": seen, "until": None}, "reservations": rows}, "inbound": {"open": [], "work_moved": "0"}}
              if frame == self.A else
              {"trust_domain": "net-a.example", "outbound": {"treaty": {"state": seen, "until": None}, "reservations": []},
               "inbound": {"open": [] if self.wrong == "x" else [r for r in rows if r["id"] != "crr_stuck"], "work_moved": str(self.work_moved)}})
        return {"opt_ins": [{"frames": [fr]}]}

    # agents and payments
    def new_agent(self, frame, label, fund):
        ag = Agent(frame, f"{label}-{frame}", f"did:theprotocol:{self._id(label)}")
        self.agents[ag.did] = ag
        self.bal[ag.did] = Decimal(fund)
        return ag

    def retire_agent(self, agent):
        held = self.bal.pop(agent.did, Decimal("0"))
        return f"{held} given back; deleted HTTP 204"

    def balance(self, agent):
        return self.bal[agent.did]

    def _open(self, frame):
        if self.sw[(frame, A2A_MODE)] != "on" or self.sw[(self.B if frame == self.A else self.A, A2A_MODE)] != "on":
            return False, "an agent payment to an agent of another network is not open: the treaty with that network does not carry agent payments"
        if self.treaty != "active":
            return False, "the treaty with that network is winding down or ended: it opens no new agent payment"
        return True, ""

    def a2a(self, agent, op, body):
        A = self.A
        if op == "authorize":
            ok, why = self._open(A)
            if self.wrong == "authorize-off-allowed" and self.sw[(A, A2A_MODE)] == "off":
                ok = True
            if not ok:
                return 403, {"detail": why}
            if self._open_after > 0 and self.sw[(A, A2A_MODE)] == "on":
                self._open_after -= 1
                return 403, {"detail": "an agent payment to an agent of another network is not open yet: the other network's ledger has not read its switch"}
            t = {"token": self._token(), "id": self._id("tok"), "payer": agent.did, "payee": body["target_agent_did"], "amount": Decimal(body["amount"]),
                 "status": "authorized", "reserved": True, "expires": now_utc() + timedelta(minutes=15)}
            self.tokens.append(t)
            return 200, {"token": t["token"], "token_id": t["id"], "expires_at": t["expires"].isoformat(), "amount": body["amount"]}
        t = next((x for x in self.tokens if x["token"] == body.get("token")), None)
        if t is None:
            return 404, {"detail": "token not found"}
        if op == "verify":
            if self.treaty == "severed":
                # as the registry answers a refused verify: the reason and the token's status, no token_id
                return 200, {"valid": False, "error": "This payment can no longer be made: the treaty with the payee's network has ended", "status": t["status"]}
            if t["status"] == "authorized":
                t["status"] = "consumed"
            state = "active" if (self.treaty == "active" or self.wrong == "verify-treaty-active" or self._unheard > 0) else "draining"
            until = None if state == "active" else (now_utc() + timedelta(days=1)).isoformat()
            return 200, {"valid": True, "token_id": t["id"], "status": t["status"], "expires_at": t["expires"].isoformat(), "treaty": {"state": state, "until": until}}
        if op == "settle":
            if self.sw[(A, A2A_MODE)] != "on":
                return 403, {"detail": "agent payments to the other network are switched off at this registry: nothing moved, the token stays as it was"}
            if self.treaty == "severed":
                return 403, {"detail": "the treaty has ended"}
            pay = t["amount"]
            self.bal[t["payer"]] -= pay
            if self.wrong != "settle-pays-nothing":
                self.bal[t["payee"]] = self.bal.get(t["payee"], Decimal("0")) + pay - self.fee
            self.work_moved += pay
            t["status"], t["reserved"] = "settling", False
            self.settled_count += 1
            return 200, {"token_id": t["id"], "status": "settling"}
        if op == "release":
            if t["status"] in ("authorized", "consumed"):
                t["status"], t["reserved"] = "released", False
                if self.lags["release"]:
                    self._ghost[t["id"]] = self.lags["release"]
            return 200, {"released": True}
        return 404, {"detail": op}

    def my_tokens(self, agent):
        out = []
        for t in self.tokens:
            if t["payer"] != agent.did:
                continue
            if t["status"] == "settling":
                t["status"] = "settled"
            if t["status"] == "consumed" and self.sw[(self.A, A2A_MODE)] != "on" and not t.get("moved") and self.wrong != "token-end-not-moved":
                t["off_reads"] = t.get("off_reads", 0) + 1
                if t["off_reads"] > self.lags["sweep"]:
                    t["expires"], t["moved"] = t["expires"] + timedelta(hours=1), True
            out.append({"token_id": t["id"], "target_agent_did": t["payee"], "status": t["status"], "amount": str(t["amount"]), "expires_at": t["expires"].isoformat()})
        return out

    def send(self, agent, target_did, amount):
        return (200, {"ok": True}) if self.treaty == "active" else (403, {"detail": "the treaty is winding down"})

    # audit grants
    def grant_issue(self, frame, body, admin=False):
        if body.get("scope_kind") == "frame_money":
            if self.g4_refusal == "two_factor":
                return 412, {"code": "two_factor_required", "detail": "a frame-wide grant needs a presence proof: turn on two-factor sign-in first"}
            if self.g4_refusal == "presence_failed":
                return 403, {"code": "presence_failed", "detail": "the two-factor code did not verify: no grant was issued"}
            if self.wrong == "frame-grant-given":
                return 201, {"id": self._id("grant")}
            return 403, {"code": "partner_frame_scope", "detail": "a frame-wide audit grant goes to an auditor of this network only"}
        if self.sw[(frame, AUDIT_MODE)] != "on":
            return 403, {"code": "partner_root", "detail": "audit access for auditors of another network is not open"}
        # a registry decides by ITS OWN treaty row: while only the other side has withdrawn, its row still reads active
        if self.treaty == "severed":
            return 403, {"code": "partner_root", "detail": "a frame of a partner root: an audit grant does not cross roots"}
        if self.treaty == "draining" and not self.opted[frame] and self.wrong != "new-grant-after-both-withdrew":
            return 403, {"code": "treaty_draining", "detail": "the treaty with that network is draining: it opens no new audit grant"}
        gid = self._id("grant")
        g = {"id": gid, "state": "active", "reads_available": ["records_summary"], "reads": [], "other_network": "net-b",
             "cross_root": None if self.wrong == "grant-without-stamp" else
             {"home_root": "net-b.example", "host_root": "net-a.example", "treaty": "treaty-ab", "governing_policy": "host_frame"}}
        self.grants[gid] = g
        return 201, {"id": gid}

    def grant_get(self, frame, grant_id):
        return 200, self.grants[grant_id]

    def grant_revoke(self, frame, grant_id, reason):
        g = self.grants.get(grant_id)
        if g is None:
            return 404, {}
        g["state"] = "revoked"
        return 200, {}

    def auditor_is_admin(self, frame):
        return True

    def audit_read(self, home_frame, host_name, grant_id, read, agent_did=None):
        g = self.grants.get(grant_id)
        if self.wrong == "read-after-sever-answered" and g is not None and self.treaty == "severed":
            g["reads"].append({"read": read, "cross_root": g["cross_root"] or {}})
            return 200, {"rows": 3}
        if g is None or g["state"] != "active" or self.sw[(self.A, AUDIT_MODE)] != "on" or self.treaty == "severed":
            if self.treaty == "severed" and self.gateway_after_sever:
                return self.gateway_after_sever, {"detail": "bad gateway"}
            return 403, {"code": "partner_root", "detail": "refused"}
        g["reads"].append({"read": read, "cross_root": g["cross_root"] or {}})
        return 200, {"rows": 3}

    def evidence(self, frame, grant_id):
        g = self.grants[grant_id]
        return 200, {"manifest": {"grant": grant_id, "cross_root": g["cross_root"]}, "signature": "model"}

    def notifications(self, frame):
        return list(self.notes)


# ── the command line ─────────────────────────────────────────────────────────────────────────────
def report_text(w):
    lines = ["# treaty walk", ""]
    for r in w.results:
        lines += [f"- {r['id']} {r['title']}: {r['verdict']}", f"  expected: {r['expected']}", f"  got: {r['got']}"]
        if r.get("note"):
            lines.append(f"  note: {r['note']}")
    lines += ["", "waits (the seconds each really took):"] + [f"- {x['label']}: {x['seconds']:.0f} s of up to {x['limit']:.0f} s" + ("" if x["ok"] else " (GAVE UP)") for x in w.waits]
    lines += ["", "summary: " + ", ".join(f"{k} {v}" for k, v in w.summary().items()), "", "undone:"] + [f"- {u}" for u in w.undone]
    if w.left:
        lines += ["", "left standing:"] + [f"- {u}" for u in w.left]
    if w.stopped:
        lines += ["", f"stopped at {w.stopped}"]
    return "\n".join(lines) + "\n"


def run_walk(rig, a, b, amount="1.0", fund="20", person=False, auditor_ident=None, out=print, sleep=time.sleep, clock=time.monotonic, rate=None,
             settle_wait_s=RESTART_WAIT_S, poll_s=3.0, stop_on_fail=False, undo_after_stop=False):
    w = Walk(rig, a, b, amount=amount, fund=fund, out=out, sleep=sleep, clock=clock, rate=rate, settle_wait_s=settle_wait_s, poll_s=poll_s,
             stop_on_fail=stop_on_fail, undo_after_stop=undo_after_stop)
    c = {"person": person, "auditor_ident": auditor_ident}
    walk_all(w, c)
    out("")
    for x in w.waits:
        out(f"waited {x['seconds']:.0f} s of up to {x['limit']:.0f} s: {x['label']}" + ("" if x["ok"] else "  (GAVE UP)"))
    out("summary: " + ", ".join(f"{k} {v}" for k, v in w.summary().items()))
    for u in w.undone:
        out(f"undone: {u}")
    for u in w.left:
        out(f"left standing: {u}")
    if w.stopped:
        out(f"stopped at {w.stopped}")
    return w


def main(argv=None):
    ap = argparse.ArgumentParser(description="86-TW: the treaty walk (sandbox only)")
    ap.add_argument("--frame-a")
    ap.add_argument("--frame-b")
    ap.add_argument("--frames-file")
    ap.add_argument("--switch-read-cmd")
    ap.add_argument("--switch-cmd")
    ap.add_argument("--person-login", help="600 JSON file: email, password of a person of frame A (the audited side); default: frame A's own admin login file")
    ap.add_argument("--auditor-login", help="600 JSON file: email, password (and remote_identity, else the developer id its profile gives) of the auditor "
                                           "of frame B; default: frame B's own admin login file")
    ap.add_argument("--amount", default="1.0")
    ap.add_argument("--fund", default="20")
    ap.add_argument("--rate", default=None, help="frame A's unit in frame B's unit, when the walk should check the amount's size")
    ap.add_argument("--report")
    ap.add_argument("--stop-on-fail", action="store_true", help="stop at the first step that FAILED or could not be measured and undo NOTHING: the treaty, "
                    "tokens, grants, agents and switches stay as they were, and the report lists them")
    ap.add_argument("--undo-after-stop", action="store_true", help="with --stop-on-fail: undo what the walk did after the stop all the same")
    ap.add_argument("--recorded", action="store_true", help="run against recorded answers (a model), no network")
    ap.add_argument("--wrong", choices=sorted(WRONG_ANSWERS), help="with --recorded: one answer is made wrong; the walk must report it failed")
    args = ap.parse_args(argv)
    if args.undo_after_stop and not args.stop_on_fail:
        ap.error("--undo-after-stop needs --stop-on-fail")
    try:
        check_fund(args.amount, args.fund)
    except Refused as e:
        print(f"REFUSED: {e}")
        return 2
    if args.recorded:
        rig = ModelRig(wrong=args.wrong, lag=1)
        t = {"now": 0.0}
        w = run_walk(rig, rig.A, rig.B, amount=args.amount, fund=args.fund, person=True, auditor_ident=(rig.registry_name(rig.B), "auditor-1"),
                     sleep=lambda s: t.__setitem__("now", t["now"] + s), clock=lambda: t["now"],
                     stop_on_fail=args.stop_on_fail, undo_after_stop=args.undo_after_stop)
    else:
        if not (args.frame_a and args.frame_b and args.frames_file):
            ap.error("--frame-a, --frame-b and --frames-file are required (or --recorded)")
        try:
            frames = load_frames(args.frames_file)
            for n in (args.frame_a, args.frame_b):
                if n not in frames:
                    raise Refused(f"{n!r} is not in the frames file")
            rig = HttpRig(frames, args.switch_read_cmd, args.switch_cmd, args.person_login, args.auditor_login)
        except Refused as e:
            print(f"REFUSED: {e}")
            return 2
        ident, why = None, ""
        try:
            name_b = frames[args.frame_b].registry_name
            ident = (name_b, rig.auditor_identity(args.frame_b)) if name_b else None
            why = "" if ident else f"the frames file gives no registry_name for {args.frame_b}"
        except Unmeasured as e:
            why = str(e)
        print(f"logins: the person on {args.frame_a} is {rig.login_words('person', args.frame_a)}; "
              f"the auditor on {args.frame_b} is {rig.login_words('auditor', args.frame_b)}" + (f"; grants not measured: {why}" if not ident else ""))
        w = run_walk(rig, args.frame_a, args.frame_b, amount=args.amount, fund=args.fund, person=bool(ident), auditor_ident=ident, rate=args.rate,
                     stop_on_fail=args.stop_on_fail, undo_after_stop=args.undo_after_stop)
    if args.report:
        with open(args.report, "w") as fh:
            fh.write(report_text(w))
    return w.exit_code()


if __name__ == "__main__":
    sys.exit(main())
