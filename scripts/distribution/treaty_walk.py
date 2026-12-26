#!/usr/bin/env python3
"""86-TW (V0686), 87-GW (V0687): the treaty walk. One script that takes two frames and walks three acts across the treaty between their
networks, through the normal routes only: agent payments (A0 to A8, the eight steps of 86-TX), audit grants (G1 to G7b, the walk of 86-AG)
and Guild work (W0 to W16: an order that an agent of A posts and an agent of B does, from the bid to the payment and the credential, then
what becomes of the orders that stand when the treaty winds down and when it has ended).

    treaty_walk.py --frame-a NAME --frame-b NAME --frames-file FILE [--switch-cmd CMD --switch-read-cmd CMD] [--person-login FILE
                   --auditor-login FILE] [--acts a2a,audit_grants,guild] [--keep-treaty] [--amount 1.0] [--fund 20] [--report PATH]
    treaty_walk.py --recorded [--wrong NAME or STEP]   the script against RECORDED ANSWERS (a model of the two networks): with no --wrong every
                                                   step must pass; with --wrong one answer is made wrong and its step must FAIL
                                                   (exit 1): the proof that the script can fail

--acts names what is walked, all three acts when it is not given. Whatever is walked, the treaty is withdrawn from once on each side and
ended once: one wind-down and one end serve every act. With --keep-treaty the walk ends before the first withdrawal and the treaty stays as
it is, for networks that go on using it. The report names every step that was not walked; it counts neither as passed nor as failed.

Rules (the order's, and kept by tests):
- SANDBOX ONLY. A frame whose address is a production address is refused before anything is sent (refuse_production); so is an address
  that is neither this host's own nor a sandbox name. Nothing is written to any database: every act is a call to a route.
- No fixed ids: agents are made by the walk and given back at the end; the treaty is named by what each frame's own partners answer says.
- Every step prints what it EXPECTED and what it GOT, and reads the supply audit of BOTH ledgers before and after it (delta 0.0).
  The walk STOPS at the first amount that does not fit (an amount check that fails, or a supply audit that is not 0.0); the steps after
  it are named "not run".
- A step that could not be measured is "NOT MEASURED", never "PASS": a switch the walk had no way to set, a read that did not answer, a
  login it was not given, a treaty state it could not reach. The exit code is 0 only when every step PASSED.
- What a Guild payment has to be is worked out from the room that B's own page shows for the order, and both balances are read where they
  live: no amount is taken from an answer of the registry that pays. While nobody knows what became of a payment it is never asked for again.
- At the end (always, also after a stop or a crash) it releases every token it holds, brings every Guild order of its own to an end, retires
  its agents (units given back), revokes its grants and puts every switch back as it found it; what it could not undo is said. An agent that
  a standing order names is not retired.
- Secrets are read from 600 files by name and never printed.

The switches (TREATY_A2A_MODE, TREATY_AUDIT_GRANTS_MODE, TREATY_GUILD_MODE, A2A_SETTLE_VIA_SMART_SEND) are read from the container environment
at every call, so a change needs the frame's own env file and a recreate: that is not a route. The walk takes it as TWO COMMANDS (--switch-read-cmd and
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


# ── what a walk is made of ───────────────────────────────────────────────────────────────────────
ACTS = ("a2a", "audit_grants", "guild")         # what a treaty carries, in the registry's own names
ACT_WORDS = {"a2a": "agent payments", "audit_grants": "audit grants", "guild": "Guild work"}

# Every step after the start check, in the order the whole walk takes them: id, act, whether it comes after the first withdrawal, title.
STEPS = (
    ("A0", "a2a", False, "the two agents the walk pays between"),
    ("A1", "a2a", False, "off: authorize is refused"),
    ("A2", "a2a", False, "on: authorize"),
    ("A3", "a2a", False, "verify at the issuer"),
    ("A4", "a2a", False, "settle"),
    ("A5", "a2a", False, "a second token, released"),
    ("A8", "a2a", False, "the switch off at A with one verified token open"),
    ("G1", "audit_grants", False, "the switch off: a grant is refused"),
    ("G2", "audit_grants", False, "the switch on: a grant is given, the network named"),
    ("G3", "audit_grants", False, "a read through the auditor's own home"),
    ("G4", "audit_grants", False, "a registry's own records are refused"),
    ("G5", "audit_grants", False, "the switch off pauses, on reads again"),
    ("W0", "guild", False, "the agent that posts the orders and the one that does the work"),
    ("W1", "guild", False, "the switch off at A: a bid is refused there"),
    ("W2", "guild", False, "the switch on: the order is on the other network's board and takes a bid"),
    ("W3", "guild", False, "the award keeps room on the worker's ledger"),
    ("W4", "guild", False, "the work is handed in"),
    ("W5", "guild", False, "accept: the worker is paid"),
    ("W6", "guild", False, "the worker's credential is at its own registry"),
    ("W7", "guild", False, "an order that asks for collateral stays inside its network"),
    ("W8", "guild", False, "a rejected order is split"),
    ("W9", "guild", True, "the other side withdraws: no new Guild work starts"),
    ("A6", "a2a", True, "the other side withdraws (a wind-down)"),
    ("A6b", "a2a", True, "during the wind-down the settle still pays"),
    ("G6", "audit_grants", True, "a running grant reads on during a wind-down"),
    ("W10", "guild", True, "during the wind-down awarded work is handed in and paid"),
    ("A7a", "a2a", True, "A withdraws too"),
    ("G6b", "audit_grants", True, "a new grant is refused once both sides withdrew"),
    ("A7", "a2a", True, "sever with a token still open"),
    ("G7", "audit_grants", True, "revoked when the treaty ends"),
    ("G7b", "audit_grants", True, "the audited side is told"),
    ("W11", "guild", True, "after the end: an award without a hand-in ends by itself"),
    ("W12", "guild", True, "after the end: a bid is withdrawn by itself"),
    ("W13", "guild", True, "after the end: delivered work can not be accepted"),
    ("W14", "guild", True, "after the end: nobody can pay it"),
    ("W15", "guild", True, "after the end: an administrator gives the bounty back"),
    ("W16", "guild", True, "what still stands open is cancelled"),
)
TITLES = {sid: title for sid, _, _, title in STEPS}


def left_out(acts, keep_treaty):
    """The steps a walk of these acts does not take because it was asked not to: [{id, title, why}]. They are named, and never counted as passed."""
    out = []
    for sid, act, after, title in STEPS:
        why = f"{ACT_WORDS[act]} are not among --acts {','.join(acts)}" if act not in acts else \
            "--keep-treaty: the walk ends before the first withdrawal" if after and keep_treaty else None
        if why:
            out.append(dict(id=sid, title=title, why=why.replace("Guild work are", "Guild work is")))
    return out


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

    # Guild work: an agent of one frame posts the orders, an agent of the other does the work. Where no reader is named the answer is (status, body)
    def names_at_the_other(self, frame):
        """The names the other network's registry may hold `frame` under, the likeliest first."""
        raise NotImplementedError

    def guild_post(self, poster, body):
        raise NotImplementedError

    def guild_order(self, frame, order_id):
        """What anybody may read of an order at the frame that hosts it: {order, bids, events}."""
        raise NotImplementedError

    def guild_board(self, frame):
        """The orders of other registries that `frame` shows its own agents: a list."""
        raise NotImplementedError

    def guild_act(self, poster, order_id, act, body=None):
        """What the poster does with its order: award, verify (accept or reject), cancel."""
        raise NotImplementedError

    def guild_there(self, worker, registry, order_id, action, more):
        """What the worker does on an order of another registry, through its own one: bid, submit."""
        raise NotImplementedError

    def guild_credentials(self, worker):
        """The credentials the worker's own registry keeps for it: a list."""
        raise NotImplementedError

    def guild_split(self, frame, order_id, worker_share, note):
        raise NotImplementedError

    def held_end(self, frame, order_id, ending, reason):
        """The administrators' act for delivered work that nobody can pay any more: `returned` or `paid`."""
        raise NotImplementedError

    def dispute_queue(self, frame):
        """What waits for an administrator at `frame`: a list."""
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
                 stop_on_fail=False, undo_after_stop=False, acts=ACTS, keep_treaty=False):
        """`acts` are the acts it walks (all of them unless named); with `keep_treaty` it ends before the first withdrawal, and the treaty stays as it is.
        `stop_on_fail`: the walk stops at the first step that FAILED or could not be measured, and then undoes NOTHING: what stands is listed in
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
        self.orders = []                       # the Guild orders it posted (post_order): each is brought to its end before the agents are retired
        self.acts, self.keep_treaty = tuple(acts), bool(keep_treaty)
        self.not_walked = left_out(self.acts, self.keep_treaty)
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
        needs it. A FAIL, an unexpected error of the walk and a supply audit that is not 0.0 or cannot be read stop it as before. A step that the walk was
        asked to leave out (`not_walked`) is not taken and has no verdict."""
        if any(x["id"] == sid for x in self.not_walked):
            return None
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

    def want_switch(self, frame, name, value):
        """The switch reads `value` from here on. One that does so already is left alone (one that is not set is off): every set restarts the frame's registry."""
        self.find_switch(frame, name)
        now = str(self.rig.switch_get(frame, name))
        if now != value and not (value == "off" and now == "unset"):
            self.set_switch(frame, name, value)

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
        standing = end_orders(self)
        for ag in list(self.agents):
            if any(ag.did in (o["poster"].did, o["worker"].did) for o in standing):
                self.undone.append(f"agent {ag.label} at {ag.frame} NOT retired: {', '.join(o['id'] for o in standing)} still stands and names it")
                continue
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
        for o in self.orders:
            try:
                now = order_status(self, o)
            except Unmeasured:
                now = "unread"
            if now not in ENDED:
                L.append(f"Guild order {o['id']} ({o['name']}) at {o['frame']}: left as it is, it reads {now}")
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


def check_fund(amount, fund, acts=("a2a",)):
    """The walk holds up to five amounts at once and settles three: a fund under seven amounts would stop it on a shortage, not on a finding. The Guild's poster has a fund of
    its own, and up to 7.6 amounts are out of its account at once (what it paid until then, and six orders that stand): it needs eight."""
    times, word = (8, "eight") if "guild" in acts else (7, "seven")
    if dec(fund) is None or dec(amount) is None or dec(fund) < dec(amount) * times:
        raise Refused(f"the fund ({fund}) must be at least {word} times the amount ({amount})")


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
    if rig.auditor_is_admin(B):                         # a read on another registry is carried by an agent of the auditor: the walk's own agent of B is the admin's
        carrier = c.get("payee")
        if carrier is None and "a2a" not in w.acts and not w.stopped:            # without the agents of the payments the audit steps make one of their own
            try:
                carrier = rig.new_agent(B, "carrier", Decimal("0"))
                w.agents.append(carrier)
            except Unmeasured:
                pass                                    # the read then answers that the auditor has no agent, and its step says so
        if carrier is not None:
            c["auditor_agent"] = carrier.did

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
    stays severed), so the three tokens the later steps need are authorized BEFORE it: the first for B's wind-down, the second for A's, the third open at the sever. The
    Guild's four orders are made before it too. When one of these is missing B does not withdraw: the treaty ends once in a run, and for every act at the same time."""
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
        if ready and "guild" in w.acts:
            why = guild_prepare(w, c)
            if why:
                c["withdraw_err"], ready = f"{why}; B has NOT withdrawn", False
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
    guild_new_work_refused(w, c)                         # at once: A6 waits until A has heard of the withdrawal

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
    guild_paid_in_the_wind_down(w, c)


def second_wind_down_and_sever(w, c):
    """From A's side: A withdraws too (the second token is still to be paid), then the treaty is severed with the third still open."""
    rig, A, B = w.rig, w.a, w.b
    if c.get("withdrew") and not w.stopped:              # never when B has not withdrawn: then what the steps need was not there
        try:
            rig.withdraw(A, emergency=False)
            w.withdrawn.add(A)
            c["a_withdrew"] = True
        except Unmeasured as e:
            c["a_withdraw_err"] = str(e)

    def a7a():
        if not c.get("a_withdrew"):
            raise Unmeasured(c.get("a_withdraw_err") or c.get("withdraw_err") or "the walk's agents were not made, or the walk stopped before A could withdraw")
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
    guild_after_the_end(w, c)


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


# ── Guild work between two networks (V0687 87-GW): an agent of A posts the orders, an agent of B does the work ─────────────────────
GUILD_MODE = "TREATY_GUILD_MODE"
ENDED = ("settled", "cancelled", "expired")          # an order that reads one of these holds nothing any more
AT_THE_HOST = "is a frame of a partner root"         # how a registry answers a partner's frame on a route that the treaty does not open to it
STARS = 4                                            # what the poster gives for the work: not the most, so that the credential's number proves something

# What a Guild step waits for, how long at most, and why. Nothing else in these steps waits.
READY_WAIT_S = RESTART_WAIT_S    # a switch restarts its registry, and a registry serves a partner again once its licence cycle has run (every 30 s in the template)
BOARD_WAIT_S = 45.0              # a registry keeps the network board it has read for 30 s, each of its worker processes for itself
AWARD_WAIT_S = 240.0             # B's ledger reads its registry's switches once a minute and, after a restart, its partner list too: until then it keeps no room, and the
#                                  award is refused with nothing promised
PAY_WAIT_S = 240.0               # until B's ledger was told again how the treaty stands it refuses a payment too: nothing moved, and the order reads as before
CONFIRM_WAIT_S = 300.0           # a payment that is not confirmed (502) may have been made. B's ledger says so in its next answer to A (30 s in the template, up to 2 minutes
#                                  on the sandbox) and A's sweep ends the order: it is read, and never asked for a second time
PAGE_WAIT_S = 120.0              # a partners page shows the other side as that side's ledger last answered
SWEEP_WAIT_S = 150.0             # A's sweep runs once a minute: its next round ends the awards and the bids that ended with the treaty
ASK_EVERY_S = 10.0

REFUSED_FOR_NOW = (403, 409, 429, 503)               # a refusal that can be over a moment later, and that moved nothing
NO_WORD = (None, 502, 504)                           # no answer, or one that does not say what became of the payment

MARGIN = Decimal("1.05")                             # an award keeps room for the whole bounty in the worker's unit, and 5 percent
EXCHANGE_FEE = Decimal("0.005")                      # what B's ledger takes of an incoming payment; the part of it that stays in B's reserve needs no room
DRIFT = Decimal("0.002")                             # a pool's price moves with every payment: by 0.00002 for a payment of 1.0 on the sandbox
UNIT = Decimal("0.000001")                           # amounts are kept to six decimals

GUILD_EXPECTED = {
    "W0": "an agent of A that holds the fund and an agent of B, made through the normal routes; both balances read where they live",
    "W1": "the worker's bid is answered 403 through its own registry ('Host registry returned 403', B 'is a frame of a partner root'), and the order has no bid",
    "W2": "the order stands on B's board under A's network (host_root); the bid is answered 200, and A shows it under B's network (home_root) with the reputation B states",
    "W3": f"HTTP 200, asked again for up to {AWARD_WAIT_S:.0f} s while B's ledger keeps no room yet, with the treaty's stamp (governing_policy host_frame); B's page shows that room "
          "open for the worker, A's page the reservation for this order, and guild_work is one higher on both",
    "W4": "HTTP 200 through the worker's own registry, and the order reads submitted at A",
    "W5": "the order is settled: the worker grew by the bounty in B's unit less the Guild's fee and B's exchange fee, the poster paid nothing beyond the bounty it had set aside; "
          "the room is gone on both pages, B's work moved grew, and the order's event names the payment and the treaty",
    "W6": "the worker's own registry lists one credential for this order: A's network (host_root), verified true, the stars of W5 (when A issues none the step is NOT MEASURED, and "
          "the walk goes on)",
    "W7": "the order is not on B's board, although a plain one posted after it is; a bid on it is answered 403 ('collateral stays inside one network'), it has no bid, and the "
          "worker's units are as before",
    "W8": "rejected it reads disputed; split 0.6 it is settled over the treaty: the worker grew by 0.6 of the bounty in B's unit less the exchange fee (a split takes no Guild fee), "
          "and the poster has 0.4 of the bounty back",
    "W9": "at once, before A has heard of it: a bid is refused at B ('it opens no new act') and never reaches A; the award of a bid made before is refused ('Nothing was awarded.') "
          "and its order stays open",
    "W10": "work that was awarded before the withdrawal is handed in and accepted, and paid as in W5",
    "W11": f"within {SWEEP_WAIT_S:.0f} s the order reads cancelled, its event says via treaty_ended, and the poster has the bounty back",
    "W12": f"within {SWEEP_WAIT_S:.0f} s the bid on the open order reads withdrawn, and the order has an event that says so (bid_withdrawn)",
    "W13": "the order says what it waits for (waits_for_administrator); an accept is answered 409 and names the administrator; the order stays submitted, nothing moved, and the "
           "rulers' queue lists it",
    "W14": "the administrators' act with 'paid' is answered 409 (the worker can be paid once a treaty with that network runs), and nothing moved",
    "W15": "the act with 'returned' is answered 200: the order reads cancelled, the poster has the bounty back, A's page counts it no more, and the queue no longer lists it",
    "W16": "every order of the walk that still stands open is cancelled (200 each) and its bounty is back: the poster has paid for the work of W5, W8 and W10, and for nothing else",
}


def said(b):
    """The sentence of an answer: its `detail`, or the whole of it as text."""
    d = b.get("detail", b) if isinstance(b, dict) else b
    return d if isinstance(d, str) else json.dumps(d, ensure_ascii=False, default=str)


def six(x):
    return format(Decimal(x).quantize(UNIT), "f")


def order_status(w, o):
    return w.rig.guild_order(o["frame"], o["id"])["order"].get("status")


def order_bid(w, o):
    """The walk's bid on this order, as the host shows it, or None."""
    return next((x for x in w.rig.guild_order(o["frame"], o["id"]).get("bids") or [] if x.get("id") == o["bid"]), None) if o["bid"] else None


def order_event(w, o, kind):
    """What the order's last event of this kind says, or None when it has none."""
    rows = [e for e in w.rig.guild_order(o["frame"], o["id"]).get("events") or [] if e.get("event_type") == kind]
    payload = rows[-1].get("payload") if rows else None
    return (json.loads(payload) if isinstance(payload, str) else payload or {}) if rows else None


def root_at(w, frame):
    """The other network's name (the trust domain of its root), as the partners page of `frame` names it."""
    roots = [x["trust_domain"] for x in w.rig.partners(frame).get("opt_ins") or [] if x.get("trust_domain")]
    if len(roots) != 1:
        raise Unmeasured(f"the partners page of {frame} names {len(roots)} other networks, and the frames file does not say which one is meant (partner_root)")
    return roots[0]


def guild_counts(page):
    """(here, there) as a partners page counts Guild work: orders of this frame with a worker over there, and rooms the other side holds open here."""
    for root in (page or {}).get("opt_ins") or []:
        work = root.get("guild_work")
        if isinstance(work, dict):
            return work.get("here"), work.get("there")
    return None, None


def guild_rooms(page, side, **want):
    """The Guild's rows among the reservations of a partners page: `outbound` is what this frame holds at the other (`reference` names the order), `inbound` what the other
    holds here. Both sides name one room by the same id."""
    rows = []
    for fr in page_frames(page):
        rows += ((fr.get("outbound") or {}).get("reservations") if side == "outbound" else (fr.get("inbound") or {}).get("open")) or []
    return [x for x in rows if x.get("act") == "guild" and all(x.get(k) == v for k, v in want.items())]


def find_room(w, o):
    """The room B's ledger keeps for this order, read from B's own page (in B's unit). A's page only says which of B's rows it is."""
    mine = guild_rooms(w.rig.partners(w.a), "outbound", reference=o["id"])
    theirs = guild_rooms(w.rig.partners(w.b), "inbound", id=mine[0].get("id"), payee_did=o["worker"].did) if len(mine) == 1 else []
    if len(theirs) == 1:
        o["reservation"], o["room"] = mine[0].get("id"), dec(theirs[0].get("amount"))
    return o["room"]


def rooms_and_counts(w, o):
    """(this order's rows on A's page, on B's page, A's count of its own orders, B's count of the rooms it keeps)."""
    a, b = w.rig.partners(w.a), w.rig.partners(w.b)
    return len(guild_rooms(a, "outbound", reference=o["id"])), len(guild_rooms(b, "inbound", id=o["reservation"])), guild_counts(a)[0], guild_counts(b)[1]


def poster_fits(w, c):
    """(whether the poster's account reads what it must, what it reads, what it must): what it held at the start, less what its orders paid, less what the standing ones hold."""
    now, want = w.rig.balance(c["poster"]), c["poster_start"] - c["paid"] - sum((o["holds"] for o in w.orders), Decimal("0"))
    return abs(now - want) <= UNIT, now, want


def post_order(w, c, name, **more):
    """The poster posts an order of one amount at A. From here on the walk brings it to its end, whatever happens."""
    st, b = w.rig.guild_post(c["poster"], {"title": f"treaty walk: {name}", "spec": "An order of the treaty walk. It is ended when the walk ends.", "bounty": float(w.amount),
                                           "deadline_seconds": 86400, **more})
    oid = b.get("order_id") if st in (200, 201) and isinstance(b, dict) else None
    if not oid:
        raise Unmeasured(f"the order {name} was not posted at {w.a}: HTTP {st} {short(said(b), 160)}")
    o = dict(id=oid, name=name, frame=w.a, poster=c["poster"], worker=c["worker"], host=None, bid=None, awarded=False, handed_in=False, reservation=None, room=None, holds=w.amount)
    w.orders.append(o)
    return o


def bid_on(w, o, registry):
    st, b = w.rig.guild_there(o["worker"], registry, o["id"], "bid", {"price": float(w.amount), "eta_seconds": 3600})
    if st == 200 and isinstance(b, dict) and b.get("bid_id"):
        o["host"], o["bid"] = registry, b["bid_id"]
    return st, b


def award(w, o):
    return w.rig.guild_act(o["poster"], o["id"], "award", {"bid_id": o["bid"]})


def award_when_there_is_room(w, o):
    """The award of the worker's bid, asked for until B's ledger keeps room for it or AWARD_WAIT_S are over: (code, body, how often it was asked)."""
    asked = []

    def ask():
        asked.append(award(w, o))
        return asked[-1]
    (st, b), _ = wait_for(w, ask, lambda r: r[0] not in REFUSED_FOR_NOW, AWARD_WAIT_S, every=ASK_EVERY_S, label=f"{o['name']}: B's ledger keeps room for the award")
    o["awarded"] = st == 200
    return st, b if isinstance(b, dict) else {}, len(asked)


def hand_in(w, o):
    st, b = w.rig.guild_there(o["worker"], o["host"], o["id"], "submit", {"deliverable": {"text": "done"}})
    o["handed_in"] = st == 200
    return st, b


def bring(w, c, o, to):
    """An order from its post to `open` with a bid, `awarded` or `submitted`. Raises Unmeasured with the answer that stopped it."""
    st, b = bid_on(w, o, c["host"])
    if not o["bid"]:
        raise Unmeasured(f"the bid on {o['name']} was answered HTTP {st} {short(said(b), 160)}")
    if to == "open":
        return
    st, b, _ = award_when_there_is_room(w, o)
    if st != 200:
        raise Unmeasured(f"the award of {o['name']} was answered HTTP {st} {short(said(b), 200)}")
    if wait_for(w, lambda: find_room(w, o), lambda r: r is not None, PAGE_WAIT_S, label=f"{o['name']}: B's page shows the room")[0] is None:
        raise Unmeasured(f"B's page shows no room for {o['name']}")
    if to == "awarded":
        return
    st, b = hand_in(w, o)
    if st != 200:
        raise Unmeasured(f"the work of {o['name']} could not be handed in: HTTP {st} {short(said(b), 160)}")


def decided(w, o, ask, claimed):
    """Ask for a payment (an accept, a split) and follow it to its end: (code, body, how the order reads after it, how often it was asked).

    Refused, with the order as it was, nothing moved: it is asked again for PAY_WAIT_S. Once it may have been made (no answer, an answer that does not say, or the order reads
    `claimed`) it is only read, for CONFIRM_WAIT_S: nobody asks a second time for a payment while it is not known what became of the first."""
    before, seen = order_status(w, o), []

    def one():
        try:
            st, b = ask()
        except Unmeasured as e:
            st, b = None, {"detail": str(e)}
        seen.append((st, b if isinstance(b, dict) else {}, order_status(w, o)))
        return seen[-1]
    (st, b, now), _ = wait_for(w, one, lambda r: not (r[0] in REFUSED_FOR_NOW and r[2] == before), PAY_WAIT_S, every=ASK_EVERY_S,
                               label=f"{o['name']}: B's ledger takes the payment")
    if now == claimed or (now == before and st in NO_WORD):
        begun = [now]                                    # once it has read `claimed`, the status it had before says that nothing was paid: that is an answer too

        def read():
            begun.append(order_status(w, o))
            return begun[-1]
        now, _ = wait_for(w, read, lambda s: s != claimed and (s != before or claimed in begun), CONFIRM_WAIT_S, every=ASK_EVERY_S,
                          label=f"{o['name']}: what became of a payment that was not confirmed at once")
    return st, b, now, len(seen)


def pay_and_measure(w, c, o, ask, claimed, part=Decimal("1"), fee=Decimal("0")):
    """Ask for the payment of `part` of an order's bounty, less `fee`, and measure it where it arrives: the worker's balance on B's ledger and the poster's on A's, each read
    before and after. The size it must have comes from the room that B's own page showed for the order. No number is taken from the registry that pays.
    Returns (what was seen, whether the amounts fit, the answer's code and body)."""
    if o["room"] is None:
        raise Unmeasured(f"no room for {o['name']} was read on B's page, so the size of its payment could not be judged: it was not asked for")
    g0 = w.rig.balance(o["worker"])
    st, b, now, asks = decided(w, o, ask, claimed)
    grown = w.rig.balance(o["worker"]) - g0
    if now == "settled":
        c["paid"], o["holds"] = c["paid"] + w.amount * part, Decimal("0")
    whole = o["room"] / MARGIN * part * (1 - fee)
    low, high = whole * (1 - EXCHANGE_FEE) * (1 - DRIFT), whole * (1 + DRIFT)
    if w.rate:
        low, high = max(low, w.amount * part * w.rate * Decimal("0.94")), min(high, w.amount * part * w.rate)
    same, held, want = poster_fits(w, c)
    got = (f"HTTP {st}{'' if st == 200 else ' ' + short(said(b), 200)}{f' on ask {asks}' if asks > 1 else ''}, the order reads {now}; the worker grew by {six(grown)} "
           f"({six(low)} to {six(high)} expected from a room of {o['room']}); the poster holds {six(held)} ({six(want)} expected)")
    return got, now == "settled" and low <= grown <= high and same, st, b


def guild_fee(w, o):
    bps = dec(w.rig.guild_order(o["frame"], o["id"])["order"].get("fee_bps"))
    if bps is None:
        raise Unmeasured(f"the order {o['name']} names no Guild fee (fee_bps), so the size of its payment could not be judged")
    return bps / 10000


def queued(w, o):
    """The order's item in the rulers' queue at its host, or None."""
    return next((x for x in w.rig.dispute_queue(o["frame"]) if x.get("kind") == "held" and x.get("guild_order_id") == o["id"]), None)


def take(w, sid, fn, soft=False):
    return w.step(sid, TITLES[sid], GUILD_EXPECTED[sid], fn, soft=soft)


def not_measured(w, sids, why):
    skip_all(w, [(sid, TITLES[sid], GUILD_EXPECTED[sid]) for sid in sids], why)


def guild_active(w, c):
    """W0 to W8, while the treaty is active: one order from its post to the payment and the credential, one that stays inside its network, one that is split."""
    rig, A, B = w.rig, w.a, w.b

    def w0():
        c["poster"] = rig.new_agent(A, "poster", w.fund)
        w.agents.append(c["poster"])
        c["worker"] = rig.new_agent(B, "worker", Decimal("0"))
        w.agents.append(c["worker"])
        c["poster_start"], c["paid"], has = rig.balance(c["poster"]), Decimal("0"), rig.balance(c["worker"])
        c["guild_ready"] = c["poster_start"] >= w.fund
        return Outcome(f"{c['poster'].label} on {A} holds {c['poster_start']}; {c['worker'].label} on {B} holds {has} (its payments are counted from there)", c["guild_ready"])
    take(w, "W0", w0)
    if not c.get("guild_ready"):
        not_measured(w, [f"W{n}" for n in range(1, 9)], "the walk's two Guild agents could not be made as the steps need them")
        return

    def w1():
        w.want_switch(B, GUILD_MODE, "on")
        w.want_switch(A, GUILD_MODE, "off")
        c["root_a"], c["root_b"] = root_at(w, B), root_at(w, A)
        o = c["W1"] = post_order(w, c, "W1")
        names = rig.names_at_the_other(A)
        if not names:
            raise Unmeasured(f"the frames file names no registry_name for {A}, so the worker's registry can not be told where to bid")

        def ask():
            for name in names:
                st, b = bid_on(w, o, name)
                if not (st == 400 and "not an ACTIVE peer" in said(b)):
                    break
            return st, b
        (st, b), _ = wait_for(w, ask, lambda r: r[0] == 200 or AT_THE_HOST in said(r[1]), READY_WAIT_S, every=ASK_EVERY_S, label="W1: A answers the worker's registry again")
        bids = rig.guild_order(A, o["id"]).get("bids") or []
        ok = st == 403 and said(b).startswith("Host registry returned 403") and AT_THE_HOST in said(b) and not bids
        return Outcome(f"HTTP {st}, {short(said(b), 200)}; bids on the order {len(bids)}", ok)
    take(w, "W1", w1)

    def w2():
        o = c.get("W1")
        if not o:
            raise Unmeasured("W1 posted no order")
        for fr in (B, A):
            w.want_switch(fr, GUILD_MODE, "on")
        row, there = wait_for(w, lambda: next((x for x in rig.guild_board(B) if x.get("id") == o["id"]), None), bool, READY_WAIT_S, every=5,
                              label="W2: the order is on B's board after the switch was turned on at A")
        if not there:
            return Outcome(f"the order is not on B's board after {READY_WAIT_S:.0f} s", False)
        c["host"] = row.get("host_registry")
        st, b = bid_on(w, o, c["host"])
        bid = order_bid(w, o) or {}
        ok = row.get("host_root") == c["root_a"] and st == 200 and bid.get("bidder_did") == c["worker"].did and bid.get("home_root") == c["root_b"]
        return Outcome(f"on B's board with host_root {row.get('host_root')!r}; the bid: HTTP {st}{'' if st == 200 else ' ' + short(said(b), 160)}; at A it has home_root "
                       f"{bid.get('home_root')!r} and the reputation {bid.get('reputation')}", ok)
    take(w, "W2", w2)

    def w3():
        o = c.get("W1")
        if not o or not o["bid"]:
            raise Unmeasured("W2 made no bid")
        c["here"], c["there"] = guild_counts(rig.partners(A))[0], guild_counts(rig.partners(B))[1]
        if c["here"] is None or c["there"] is None:
            raise Unmeasured(f"the partners pages could not count their Guild work (A {c['here']}, B {c['there']})")
        st, b, asks = award_when_there_is_room(w, o)
        stamp = b.get("cross_root") or {}
        stamped = (stamp.get("home_root"), stamp.get("host_root"), stamp.get("governing_policy")) == (c["root_b"], c["root_a"], "host_frame") and bool(stamp.get("treaty"))
        want = (1, 1, c["here"] + 1, c["there"] + 1)
        seen, _ = wait_for(w, lambda: (find_room(w, o), rooms_and_counts(w, o))[1], lambda r: r == want, PAGE_WAIT_S, label="W3: both pages show the room") if st == 200 else (None, False)
        told = dec(b.get("reserved_amount"))
        ok = st == 200 and stamped and seen == want and bool(b.get("reserved_currency")) and o["reservation"] == b.get("reservation_id") and told is not None and abs(told - o["room"]) <= UNIT
        return Outcome(f"HTTP {st} on ask {asks}{'' if st == 200 else ' ' + short(said(b), 200)}; stamp {short(stamp, 200)}; it names {b.get('reserved_amount')} "
                       f"{b.get('reserved_currency')}, B's page shows {o['room']}; rows on A's and B's page, guild_work here and there: {seen} ({want} expected)", ok)
    take(w, "W3", w3)

    def w4():
        o = c.get("W1")
        if not o or not o["awarded"]:
            raise Unmeasured("W3 made no award")
        st, b = hand_in(w, o)
        now = order_status(w, o)
        return Outcome(f"HTTP {st}{'' if st == 200 else ' ' + short(said(b), 160)}; the order reads {now}", st == 200 and now == "submitted")
    take(w, "W4", w4)

    def w5():
        o = c.get("W1")
        if not o or not o["handed_in"]:
            raise Unmeasured("W4 handed nothing in")
        fee, moved = guild_fee(w, o), work_moved(rig.partners(B))
        got, fits, c["w5_code"], c["w5_body"] = pay_and_measure(
            w, c, o, lambda: rig.guild_act(o["poster"], o["id"], "verify", {"accept": True, "stars": STARS}), "settling", fee=fee)
        if not fits:
            return Outcome(got, False, amount_ok=False)
        want = (0, 0, c["here"], c["there"])
        seen, gone = wait_for(w, lambda: rooms_and_counts(w, o), lambda r: r == want, PAGE_WAIT_S, label="W5: the room is gone on both pages")
        ev, after = order_event(w, o, "settled") or {}, work_moved(rig.partners(B))
        c["w5_paid"] = True
        return Outcome(f"{got}; rows on A's and B's page, guild_work here and there: {seen} ({want} expected); B's work moved {moved} -> {after}; the event names the payment: "
                       f"{bool(ev.get('fx_route_id'))}, the treaty: {bool(ev.get('cross_root'))}", gone and after > moved and bool(ev.get("fx_route_id")) and bool(ev.get("cross_root")), amount_ok=True)
    take(w, "W5", w5)

    def w6():
        if not c.get("w5_paid"):
            raise Unmeasured("W5 paid nothing, so no credential was given")
        mine = [x for x in rig.guild_credentials(c["worker"]) if x.get("order_id") == c["W1"]["id"]]
        if not mine and (c["w5_code"] != 200 or c["w5_body"].get("credential") is None):
            raise Unmeasured("A issued no credential with the payment (its answer names none)")
        one = mine[0] if mine else {}
        return Outcome(f"{len(mine)} credential(s) for this order; host_root {one.get('host_root')!r}, verified {one.get('verified')}, stars {one.get('stars')}",
                       len(mine) == 1 and one.get("host_root") == c["root_a"] and one.get("verified") is True and one.get("stars") == STARS)
    take(w, "W6", w6, soft=True)

    def w7():
        if not c.get("host"):
            raise Unmeasured("W2 found no order of A on B's board, so it is not known where B holds A")
        kept, plain = post_order(w, c, "W7", stake_required=float(w.amount)), post_order(w, c, "W8")
        c["W8"], g0 = plain, rig.balance(c["worker"])
        ids, there = wait_for(w, lambda: [x.get("id") for x in rig.guild_board(B)], lambda r: plain["id"] in r, BOARD_WAIT_S, every=5, label="W7: B's board shows the plain order posted after it")
        if not there:
            raise Unmeasured(f"B's board does not show the plain order after {BOARD_WAIT_S:.0f} s, so it proves nothing that the other one is missing")
        st, b = bid_on(w, kept, c["host"])
        bids, grown = rig.guild_order(A, kept["id"]).get("bids") or [], rig.balance(c["worker"]) - g0
        ok = kept["id"] not in ids and st == 403 and said(b).startswith("Host registry returned 403") and "collateral stays inside one network" in said(b) and not bids and grown == 0
        return Outcome(f"on B's board: the plain order {plain['id'] in ids}, the one with collateral {kept['id'] in ids}; a bid on it: HTTP {st} {short(said(b), 220)}; bids {len(bids)}; "
                       f"the worker's units moved by {grown}", ok, amount_ok=None if grown == 0 else False)
    take(w, "W7", w7)

    def w8():
        o, part = c.get("W8"), Decimal("0.6")
        if not o:
            raise Unmeasured("W7 posted no plain order")
        bring(w, c, o, "submitted")
        st, b = rig.guild_act(o["poster"], o["id"], "verify", {"accept": False, "feedback": "a step of the treaty walk"})
        now = order_status(w, o)
        if st != 200 or now != "disputed":
            return Outcome(f"the rejection: HTTP {st} {short(said(b), 160)}, the order reads {now}", False)
        got, fits, st, b = pay_and_measure(w, c, o, lambda: rig.guild_split(A, o["id"], part, "a step of the treaty walk"), "resolving", part=part)
        ev = order_event(w, o, "settled") or {}
        return Outcome(f"rejected, then split {part}: {got}; the event says rail {ev.get('rail')!r}", fits and ev.get("rail") == "treaty", amount_ok=fits)
    take(w, "W8", w8)


def guild_prepare(w, c):
    """The four orders that the steps after the first withdrawal need, made while the treaty still opens new work: O1 and O2 awarded, O3 awarded and handed in, O4 open with a
    bid. Returns why they could not be made, or None."""
    if not c.get("guild_ready") or not c.get("host"):
        return "the Guild's first steps did not get as far as a bid, so the orders that the steps after the withdrawal need do not exist"
    try:
        for name, to in (("O1", "awarded"), ("O2", "awarded"), ("O3", "submitted"), ("O4", "open")):
            c[name] = post_order(w, c, name)
            bring(w, c, c[name], to)
    except Unmeasured as e:
        return f"an order that the steps after the withdrawal need could not be prepared: {e}"
    return None


def withdrawn_or_not_measured(w, c):
    if not c.get("withdrew"):
        raise Unmeasured(c.get("withdraw_err") or "the treaty could not be put into a wind-down")


def over_or_not_measured(w, c):
    """The steps after the end need it: the sever of this walk, or a treaty that ended by itself at its sunset."""
    withdrawn_or_not_measured(w, c)
    if not c.get("severed") and w.rig.treaty_state_at(w.a) != "severed":
        raise Unmeasured(c.get("sever_err") or c.get("a_withdraw_err") or "the treaty did not end")


def guild_new_work_refused(w, c):
    """W9, right after B's withdrawal: nothing waits for A to hear of it."""
    def w9():
        withdrawn_or_not_measured(w, c)
        new, o = post_order(w, c, "W9"), c["O4"]
        st, b = bid_on(w, new, c["host"])
        ast, ab = award(w, o)
        now, bids = order_status(w, o), w.rig.guild_order(w.a, new["id"]).get("bids") or []
        ok = st == 403 and "opens no new act" in said(b) and not said(b).startswith("Host registry returned") and not bids \
            and ast in REFUSED_FOR_NOW and said(ab).rstrip().endswith("Nothing was awarded.") and now == "open"
        return Outcome(f"a new bid: HTTP {st} {short(said(b), 220)}; the award of a bid made before: HTTP {ast} {short(said(ab), 260)}; its order reads {now}", ok)
    take(w, "W9", w9)


def guild_paid_in_the_wind_down(w, c):
    def w10():
        withdrawn_or_not_measured(w, c)
        o = c["O1"]
        fee = guild_fee(w, o)
        st, b = hand_in(w, o)
        if st != 200:
            return Outcome(f"the hand-in: HTTP {st} {short(said(b), 200)}", False)
        got, fits, _, _ = pay_and_measure(w, c, o, lambda: w.rig.guild_act(o["poster"], o["id"], "verify", {"accept": True, "stars": STARS}), "settling", fee=fee)
        return Outcome(f"handed in, then accepted: {got}", fits, amount_ok=fits)
    take(w, "W10", w10)


def guild_after_the_end(w, c):
    """W11 to W16: the treaty is over. What was only awarded or bid on ends by itself, what was delivered is ended by an administrator, what is open is the poster's to cancel."""
    rig, A = w.rig, w.a

    def w11():
        over_or_not_measured(w, c)
        o = c["O2"]

        def read():
            s = order_status(w, o)
            o["holds"] = Decimal("0") if s == "cancelled" else w.amount
            return s, poster_fits(w, c)
        (now, (same, held, want)), _ = wait_for(w, read, lambda r: r[0] == "cancelled" and r[1][0], SWEEP_WAIT_S, every=ASK_EVERY_S, label="W11: A's sweep gives the bounty of the award back")
        via = (order_event(w, o, "cancelled") or {}).get("via")
        return Outcome(f"the order reads {now}, its event says via {via!r}; the poster holds {six(held)} ({six(want)} expected)", now == "cancelled" and same and via == "treaty_ended", amount_ok=same)
    take(w, "W11", w11)

    def w12():
        over_or_not_measured(w, c)
        o = c["O4"]
        bid, gone = wait_for(w, lambda: (order_bid(w, o) or {}).get("status"), lambda s: s == "withdrawn", SWEEP_WAIT_S, every=ASK_EVERY_S, label="W12: A's sweep withdraws the bid")
        ev = order_event(w, o, "bid_withdrawn")
        return Outcome(f"the bid reads {bid}; the order's event names it: {bool(ev) and ev.get('bid_id') == o['bid']}", gone and bool(ev) and ev.get("bid_id") == o["bid"])
    take(w, "W12", w12)

    def still(o, g0):
        """(whether nothing moved, the words for it): the order's status, the worker's balance against `g0`, the poster's against what it must hold."""
        now, grown, (same, held, want) = order_status(w, o), rig.balance(c["worker"]) - g0, poster_fits(w, c)
        return now, same and grown == 0, f"the order reads {now}; the worker's units moved by {grown}, the poster holds {six(held)} ({six(want)} expected)"

    def w13():
        over_or_not_measured(w, c)
        o, g0 = c["O3"], rig.balance(c["worker"])
        why = rig.guild_order(A, o["id"])["order"].get("waits_for_administrator")
        st, b = rig.guild_act(o["poster"], o["id"], "verify", {"accept": True, "stars": STARS})
        (now, unmoved, words), item = still(o, g0), queued(w, o)
        ok = bool(why) and st == 409 and "administrator" in said(b) and now == "submitted" and unmoved and "returned" in ((item or {}).get("endings") or [])
        return Outcome(f"it waits: {short(why, 160)}; an accept: HTTP {st} {short(said(b), 260)}; {words}; in the queue: {(item or {}).get('endings')}", ok, amount_ok=None if unmoved else False)
    take(w, "W13", w13)

    def w14():
        over_or_not_measured(w, c)
        o, g0 = c["O3"], rig.balance(c["worker"])
        st, b = rig.held_end(A, o["id"], "paid", "a step of the treaty walk")
        now, unmoved, words = still(o, g0)
        return Outcome(f"HTTP {st} {short(said(b), 260)}; {words}", st == 409 and "can be paid once a treaty with that network runs" in said(b) and now == "submitted" and unmoved,
                       amount_ok=None if unmoved else False)
    take(w, "W14", w14)

    def w15():
        over_or_not_measured(w, c)
        o, g0 = c["O3"], rig.balance(c["worker"])
        st, b = rig.held_end(A, o["id"], "returned", "a step of the treaty walk")
        if st == 200:
            o["holds"] = Decimal("0")
        (now, unmoved, words), here, item = still(o, g0), guild_counts(rig.partners(A))[0], queued(w, o)
        return Outcome(f"HTTP {st}{'' if st == 200 else ' ' + short(said(b), 200)}; {words}; guild_work here {here} ({c['here']} expected); in the queue: {bool(item)}",
                       st == 200 and now == "cancelled" and unmoved and here == c["here"] and item is None, amount_ok=unmoved)
    take(w, "W15", w15)

    def w16():
        over_or_not_measured(w, c)
        done, bad = [], []
        for o in w.orders:
            if order_status(w, o) != "open":
                continue
            st, b = rig.guild_act(o["poster"], o["id"], "cancel")
            now = order_status(w, o)
            if st == 200 and now == "cancelled":
                o["holds"] = Decimal("0")
                done.append(o["name"])
            else:
                bad.append(f"{o['name']}: HTTP {st} {short(said(b), 120)}, it reads {now}")
        same, held, want = poster_fits(w, c)
        return Outcome(f"cancelled: {', '.join(done) or 'none'}{'; NOT cancelled: ' + '; '.join(bad) if bad else ''}; the poster held {six(c['poster_start'])} and paid {six(c['paid'])} in all: "
                       f"it holds {six(held)} ({six(want)} expected)", bool(done) and not bad and same, amount_ok=same)
    take(w, "W16", w16)


def next_act(w, o, row):
    """The act that brings an order of the walk one step nearer to its end with nothing paid: (what it is, the call), or None."""
    rig, oid, now = w.rig, o["id"], row.get("status")
    if now == "open":
        return "cancelled", lambda: rig.guild_act(o["poster"], oid, "cancel")
    if now in ("submitted", "disputed") and row.get("waits_for_administrator"):
        return "given back by an administrator", lambda: rig.held_end(o["frame"], oid, "returned", "the treaty walk ends")
    if now == "awarded":
        return "handed in", lambda: hand_in(w, o)
    if now == "submitted":
        return "rejected", lambda: rig.guild_act(o["poster"], oid, "verify", {"accept": False, "feedback": "the treaty walk ends"})
    if now == "disputed":
        return "split with nothing for the worker", lambda: rig.guild_split(o["frame"], oid, Decimal("0"), "the treaty walk ends")
    return None


def end_orders(w):
    """Bring every order of the walk to its end, so that no bounty stays in escrow when the agents are retired. Says what it did and what it could not; returns the orders that
    still stand."""
    rig, standing, over = w.rig, [], 0
    for o in w.orders:
        found, now, did = None, None, []
        try:
            for _ in range(6):                           # awarded, submitted, disputed, settled: no order needs more
                row = rig.guild_order(o["frame"], o["id"])["order"]
                if row.get("status") == "awarded" and rig.treaty_state_at(o["frame"]) == "severed":
                    wait_for(w, lambda: order_status(w, o), lambda s: s != "awarded", SWEEP_WAIT_S, every=ASK_EVERY_S, label=f"{o['name']}: the sweep ends the award after the treaty's end")
                    row = rig.guild_order(o["frame"], o["id"])["order"]
                now = row.get("status")
                found = found or now
                act = next_act(w, o, row)
                if act is None:
                    break
                st, b = act[1]()
                did.append(f"{act[0]} (HTTP {st}{'' if st == 200 else ' ' + short(said(b), 120)})")
                if st != 200:
                    break
        except Unmeasured as e:
            did.append(f"then: {e}")
        if now in ENDED and not did:
            over += 1
            continue
        w.undone.append(f"Guild order {o['id']} ({o['name']}) at {o['frame']}: found {found}, {', '.join(did) or 'nothing the walk can do'}; it reads {now}"
                        + ("" if now in ENDED else "  <-- NOT ended: its bounty is still in escrow"))
        if now not in ENDED:
            standing.append(o)
    if over:
        w.undone.append(f"{over} Guild order(s) of the walk were over already")
    return standing


def preflight(w, c):
    """P0 (86-TW run 2, 2026-12-19: G3 read 404 because audit grants were off on the partner network): before any agent is made the walk reads each
    network's PUBLIC registry-config and checks what the steps will need of it. It changes nothing. When an answer is wrong or cannot be read the walk
    stops here, with or without --stop-on-fail, and has made nothing. For Guild work it reads both partners pages as well: the treaty has to be active, and a page that
    counts no Guild work belongs to a registry older than V0687."""
    A, B, guild = w.a, w.b, "guild" in w.acts
    need = [("audit_grants_enabled", "audit grants are", "the steps G1 to G7b would read 404 there")] if "audit_grants" in w.acts and audit_given(w, c) else []
    need += [("guild_enabled", "the Guild is", "the steps W0 to W16 would read 503 there")] if guild else []

    def p0():
        facts, wrong = [], []
        for fr in (A, B):
            cfg = w.rig.public_config(fr)
            for key, what, then in need:
                got = cfg.get(key)
                facts.append(f"{fr}: {key} {got}")
                if got is not True:
                    wrong.append(f"{what} not switched on at {fr} ({key} reads {got!r}): {then}")
            if guild:
                counts, state = guild_counts(w.rig.partners(fr)), w.rig.treaty_state_at(fr)
                facts.append(f"{fr}: the treaty reads {state}, Guild work here and there {counts}")
                if state != "active":
                    wrong.append(f"the treaty reads {state!r} at {fr}: no Guild work starts under it")
                if None in counts:
                    wrong.append(f"the partners page of {fr} does not count Guild work {counts}: its registry is older than V0687, or could not read its ledger")
        if "audit_grants" in w.acts and not audit_given(w, c):
            facts.append("nothing is needed for audit grants (no person and auditor logins: their steps do not run)")
        return Outcome("; ".join(facts) or "nothing is needed of the networks' config", not wrong, note="; ".join(wrong))
    expected = " and ".join(["each network's public registry-config says " + ", ".join(f"{key} true" for key, _, _ in need)] * bool(need)
                            + ["both partners pages show the treaty active and count Guild work"] * guild) or "nothing is needed for these acts"
    keep, w.stop_on_fail = w.stop_on_fail, False         # P0 stops the walk itself, in its own words, whatever --stop-on-fail says
    try:
        r = w.step("P0", "start check: what the steps need of both networks", f"{expected}; read before any agent is made", p0)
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
        for act, steps in (("a2a", a2a_active), ("audit_grants", audit_active), ("guild", guild_active)):
            if act in w.acts:
                steps(w, c)
        if not w.keep_treaty:                            # one withdrawal of each side and one end, for every act the walk takes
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

    def _as(self, frame, who, method, path, body=None, params=None, **more):
        for attempt in (1, 2):
            jwt = self._login(frame, who)
            url = self.frames[frame].base + path + (("?" + urllib.parse.urlencode(params)) if params else "")
            st, b = self.call(method, url, body, headers={"Authorization": f"Bearer {jwt}"}, **more)
            if st == 401 and attempt == 1:
                self._jwts.pop((frame, who), None)
                continue
            return st, b

    def _agent_call(self, agent, method, path, body=None, params=None, **more):
        for attempt in (1, 2):
            if not agent.jwt:
                st, b = self.call("POST", self.frames[agent.frame].base + "/api/v1/auth/agent/token",
                                  {"username": agent.client_id, "password": agent.secret}, form=True)
                if st != 200 or not isinstance(b, dict) or not b.get("access_token"):
                    raise Unmeasured(f"the agent {agent.label} could not get a token at {agent.frame} (HTTP {st})")
                agent.jwt = b["access_token"]
            url = self.frames[agent.frame].base + path + (("?" + urllib.parse.urlencode(params)) if params else "")
            st, b = self.call(method, url, body, headers={"Authorization": f"Bearer {agent.jwt}"}, **more)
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

    # -- Guild work ------------------------------------------------------------------------------------
    ANSWER_AFTER_PAYMENT_S = 180       # an accept and a split answer after the payment, which the ledgers of two networks make

    def names_at_the_other(self, frame):
        fc = self.frames[frame]
        local = LOCAL_HOST_RE.match(urllib.parse.urlparse(fc.public_base).hostname or "")
        return [x for x in (fc.registry_name, None if local else fc.public_base) if x]

    def _list(self, st, b, key, what):
        if st != 200 or not isinstance(b, dict) or not isinstance(b.get(key), list):
            raise Unmeasured(f"{what} answered HTTP {st} without a list")
        return b[key]

    def guild_post(self, poster, body):
        return self._agent_call(poster, "POST", "/api/v1/guild/orders", body)

    def guild_order(self, frame, order_id):
        st, b = self.call("GET", self.frames[frame].base + f"/api/v1/guild/orders/{order_id}", None)
        if st != 200 or not isinstance(b, dict) or not isinstance(b.get("order"), dict):
            raise Unmeasured(f"the Guild order {order_id} at {frame} answered HTTP {st}")
        return b

    def guild_board(self, frame):
        st, b = self.call("GET", self.frames[frame].base + "/api/v1/guild/network-board", None)
        return self._list(st, b, "orders", f"the network board of {frame}")

    def guild_act(self, poster, order_id, act, body=None):
        return self._agent_call(poster, "POST", f"/api/v1/guild/orders/{order_id}/{act}", body or {}, timeout=self.ANSWER_AFTER_PAYMENT_S)

    def guild_there(self, worker, registry, order_id, action, more):
        return self._agent_call(worker, "POST", "/api/v1/guild/cross-registry/proxy", {"target_registry_url": registry, "order_id": order_id, "action": action, **more})

    def guild_credentials(self, worker):
        st, b = self._agent_call(worker, "GET", "/api/v1/guild/my-credentials")
        return self._list(st, b, "credentials", f"the credentials of {worker.label}")

    def guild_split(self, frame, order_id, worker_share, note):
        return self._as(frame, "admin", "POST", f"/api/v1/admin/guild/orders/{order_id}/resolve", {"worker_share": float(worker_share), "note": note},
                        timeout=self.ANSWER_AFTER_PAYMENT_S)

    def held_end(self, frame, order_id, ending, reason):
        return self._as(frame, "admin", "POST", f"/api/v1/admin/treaty/held/guild/{order_id}", {"ending": ending, "reason": reason}, timeout=self.ANSWER_AFTER_PAYMENT_S)

    def dispute_queue(self, frame):
        st, b = self._as(frame, "admin", "GET", "/api/v1/admin/disputes/queue")
        return self._list(st, b, "items", f"the rulers' queue of {frame}")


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
    "poster-without-units": "W0",             # the poster holds nothing although it was funded
    "bid-off-accepted": "W1",                 # the switch is off at A and the bid is taken
    "bid-without-network": "W2",              # A shows the bid without the bidder's network
    "award-keeps-no-room": "W3",              # the award is answered 200 and B's page shows no room
    "hand-in-not-recorded": "W4",             # the hand-in is answered 200 and the order still reads awarded
    "accept-pays-nothing": "W5",              # the order is settled and nothing arrives
    "accept-takes-the-fee-twice": "W5",       # the worker gets what is left after a second fee of 2.5 percent
    "credential-not-verified": "W6",          # the worker's registry keeps the credential as not verified
    "staked-order-on-the-board": "W7",        # an order that asks for collateral stands on the other network's board
    "split-pays-the-whole": "W8",             # a split of 0.6 pays the whole bounty
    "award-after-the-withdrawal": "W9",       # B has withdrawn and a bid is still awarded
    "wind-down-pays-nothing": "W10",          # during the wind-down the order is settled and nothing arrives
    "award-stays-after-the-end": "W11",       # the treaty is over and an award without a hand-in stands
    "bid-stays-after-the-end": "W12",         # the treaty is over and the bid is still open
    "accept-after-the-end": "W13",            # the treaty is over and an accept still pays
    "paid-without-a-treaty": "W14",           # the administrators' act pays although no treaty runs
    "return-keeps-the-bounty": "W15",         # the act is answered 200 and the bounty does not come back
    "cancel-keeps-the-bounty": "W16",         # an open order is cancelled and its bounty does not come back
}


def wrong_answer(text):
    """The wrong answer a name or a step stands for (a step with more than one: its first)."""
    return text if text in WRONG_ANSWERS else next((name for name, step in WRONG_ANSWERS.items() if step == text), None)


class ModelRig(Rig):
    ROOT_A, ROOT_B, HOST = "root-a.example", "root-b.example", "https://net-a.example"
    OVER = "the treaty with root-b.example has ended"
    RATE, FEE_BPS = Decimal("0.99"), 250                # A's unit in B's, and the Guild's fee at A

    def __init__(self, a="net-a", b="net-b", wrong=None, fee=Decimal("0.01"), lag=0, open_lag=None, hear_lag=None, release_lag=None, sweep_lag=None, restart_lag=None, audit_off=(), config_unread=(), g4_refusal=None, gateway_after_sever=None, foreign_reservation=False,
                 board_lag=None, room_lag=None, payment_lag=None, sweeper_lag=None, guild_off=(), no_counts=(), foreign_guild=False, issues_credentials=True):
        """`g4_refusal` is what a frame-wide grant is answered with when it is NOT given: None for the scope refusal, "two_factor" (HTTP 412) or "presence_failed" (403) for the administrator's second factor, which comes first; `gateway_after_sever` is the status a gateway answers a read with after the sever (None: the registry's 403). `audit_off` names the frames whose public registry-config says audit grants are off, `config_unread` those whose config cannot be read. `lag` is how many asks or reads the slow parts of the real networks take to catch up (0: instantly): B's ledger reads the switch once a minute
        (`open_lag`: the authorize is refused that many times after it is turned on), A hears of B's withdrawal with its next cycle (`hear_lag`: that many
        reads of its page say active), B hears of a release with A's next sweep (`release_lag`: that many reads of its page still show the reservation), and
        the sweep moves a verified token's end on while the switch is off (`sweep_lag`: only on the read after that many). Each defaults to `lag`.
        Guild work: `board_lag` reads of B's board do not show an order yet, `room_lag` awards are refused after a Guild switch was set, `payment_lag` accepts are refused
        before the first is taken, `sweeper_lag` reads pass before A's sweep ends what the treaty's end ended. `guild_off` names the frames without a Guild, `no_counts` those
        whose partners page counts no Guild work, `foreign_guild` puts other agents' Guild work on both pages, and without `issues_credentials` A gives none."""
        if wrong is not None and wrong not in WRONG_ANSWERS:
            raise ValueError(f"unknown wrong answer {wrong!r}: one of {sorted(WRONG_ANSWERS)}")
        self.A, self.B, self.wrong, self.fee, self.lag = a, b, wrong, fee, lag
        self.audit_off, self.config_unread = tuple(audit_off), tuple(config_unread)
        self.g4_refusal, self.gateway_after_sever, self.foreign_reservation = g4_refusal, gateway_after_sever, foreign_reservation
        self.lags = {k: (lag if v is None else v) for k, v in (("open", open_lag), ("hear", hear_lag), ("release", release_lag), ("sweep", sweep_lag), ("restart", restart_lag),
                                                                 ("board", board_lag), ("room", room_lag), ("payment", payment_lag), ("sweeper", sweeper_lag))}
        self.guild_off, self.no_counts, self.foreign_guild, self.issues_credentials = tuple(guild_off), tuple(no_counts), foreign_guild, issues_credentials
        self.orders, self.credentials = {}, []
        self._no_room, self._no_payment, self._rounds = 0, self.lags["payment"], self.lags["sweeper"]
        self._open_after, self._unheard, self._ghost = 0, 0, {}
        self.sw = {(f, n): v for f in (a, b) for n, v in ((A2A_MODE, "off"), (AUDIT_MODE, "off"), (GUILD_MODE, "off"), (SMART, "false"))}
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
        elif name in (AUDIT_MODE, GUILD_MODE) and self.lags["restart"]:
            self._open_after = max(self._open_after, self.lags["restart"])     # G1 to G5, W1 and W2 restart registries: the ledger refuses until it has read again
        if name == GUILD_MODE:
            self._no_room = self.lags["room"]

    def supply_delta(self, frame):
        if self.wrong == "supply-not-zero" and frame == self.B and self.settled_count >= 1:
            return 0.5
        return 0.0

    def registry_name(self, frame):
        return f"{frame}.registry"

    def public_config(self, frame):
        if frame in self.config_unread:
            raise Unmeasured(f"the public registry-config of {frame} answered HTTP 503")
        return {"audit_grants_enabled": frame not in self.audit_off, "guild_enabled": frame not in self.guild_off}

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
            for o in self.orders.values():
                o["room"] = None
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
        kept = [o for o in self.orders.values() if o["room"]]
        theirs, here, there = int(self.foreign_guild), 0, 0                  # somebody else's Guild work on the same treaty is never this walk's
        if frame == self.A:
            fr["outbound"]["reservations"] = fr["outbound"]["reservations"] + [
                {"id": o["room"]["id"], "act": "guild", "reference": o["id"], "state": "open", "payee_did": o["worker_did"], "amount": str(o["bounty"]), "currency": "AAA",
                 "reserved_amount": str(o["room"]["amount"]), "reserved_currency": "BBB"} for o in kept]
            here = theirs + len([o for o in self.orders.values() if o["cross_root"] and o["status"] not in ENDED])
        else:
            kept = [] if self.wrong == "award-keeps-no-room" else kept
            fr["inbound"]["open"] = fr["inbound"]["open"] + [{"id": o["room"]["id"], "act": "guild", "payee_did": o["worker_did"], "amount": str(o["room"]["amount"])} for o in kept] \
                + [{"id": "crr_of_others", "act": "guild", "payee_did": "did:theprotocol:another-worker", "amount": "3.1"}] * theirs
            there = theirs + len(kept)
        own = "severed" if self.treaty == "severed" else "active" if self.opted[frame] else "draining"
        return {"opt_ins": [{"trust_domain": self.ROOT_B if frame == self.A else self.ROOT_A, "treaty": own, "frames": [fr],
                             "guild_work": None if frame in self.no_counts else {"here": here, "there": there}}]}

    # agents and payments
    def new_agent(self, frame, label, fund):
        ag = Agent(frame, f"{label}-{frame}", f"did:theprotocol:{self._id(label)}")
        self.agents[ag.did] = ag
        self.bal[ag.did] = Decimal("0") if label == "poster" and self.wrong == "poster-without-units" else Decimal(fund)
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

    # Guild work, as V0687's registries answer it: the sentences are the ones its own tests recorded
    def names_at_the_other(self, frame):
        return [self.registry_name(frame)]

    def _event(self, o, kind, actor, **payload):
        o["events"].append({"seq": len(o["events"]) + 1, "event_type": kind, "actor_did": actor, "payload": payload, "created_at": now_utc().isoformat()})

    def _back(self, o, kept=False, **payload):
        """The bounty goes back to its poster, and the order reads cancelled."""
        if not kept:
            self.bal[o["poster_did"]] += o["bounty"]
        o["status"], o["room"] = "cancelled", None
        self._event(o, "cancelled", "reaper", refund=str(o["bounty"]), **payload)

    def _pay_worker(self, o, part, fee=Decimal("0")):
        """`part` of the bounty, less the Guild's fee, in B's unit and less B's exchange fee."""
        paid = (o["bounty"] * part * (1 - fee) * self.RATE * (1 - EXCHANGE_FEE)).quantize(UNIT)
        self.bal[o["worker_did"]] = self.bal.get(o["worker_did"], Decimal("0")) + paid
        self.work_moved += paid
        o["room"] = None

    def _sweep(self):
        """A's round, once a minute: what was only awarded or bid on ends with the treaty."""
        if self.treaty != "severed":
            return
        if self._rounds > 0:
            self._rounds -= 1
            return
        for o in self.orders.values():
            if o["status"] == "awarded" and self.wrong != "award-stays-after-the-end":
                self._back(o, reason=f"{self.OVER}, and the work was not handed in: the bounty returned", via="treaty_ended", **{"from": "awarded"})
            for bid in o["bids"]:
                if o["status"] == "open" and bid["status"] == "open" and self.wrong != "bid-stays-after-the-end":
                    bid["status"] = "withdrawn"
                    self._event(o, "bid_withdrawn", "reaper", bid_id=bid["id"], bidder=bid["bidder_did"], why=self.OVER)

    def guild_post(self, poster, body):
        bounty = Decimal(str(body["bounty"]))
        if self.bal[poster.did] < bounty:
            return 402, {"detail": f"Escrow deposit failed: insufficient balance for {bounty}"}
        self.bal[poster.did] -= bounty
        oid = self._id("gwo_")
        self.orders[oid] = {"id": oid, "poster_did": poster.did, "title": body["title"], "bounty": bounty, "currency": "AAA", "fee_bps": self.FEE_BPS, "status": "open", "worker_did": None,
                            "stake_required": Decimal(str(body.get("stake_required") or 0)), "cross_root": None, "bids": [], "events": [], "room": None, "unseen": self.lags["board"]}
        self._event(self.orders[oid], "posted", poster.did, bounty=str(bounty))
        return 200, {"order_id": oid, "status": "open", "bounty": float(bounty), "currency": "AAA", "fee_bps": self.FEE_BPS}

    def guild_order(self, frame, order_id):
        self._sweep()
        o = self.orders[order_id]
        row = {k: v for k, v in o.items() if k not in ("bids", "events", "room", "unseen")}
        if o["cross_root"] and o["status"] in ("submitted", "disputed"):
            row["waits_for_administrator"] = self.OVER if self.treaty == "severed" else None
        return json.loads(json.dumps({"order": row, "bids": o["bids"], "events": o["events"], "names": {}}, default=str))

    def guild_board(self, frame):
        if frame != self.B or self.treaty != "active" or any(self.sw[(f, GUILD_MODE)] != "on" for f in (self.A, self.B)):
            return []
        rows = []
        for o in self.orders.values():
            if o["status"] != "open" or (o["stake_required"] > 0 and self.wrong != "staked-order-on-the-board"):
                continue
            if o["unseen"] > 0:
                o["unseen"] -= 1
                continue
            rows.append({"id": o["id"], "poster_did": o["poster_did"], "title": o["title"], "bounty": float(o["bounty"]), "currency": "AAA", "status": "open",
                         "host_root": self.ROOT_A, "host_registry": self.HOST, "host_name": self.registry_name(self.A), "required_skills": []})
        return rows

    def guild_there(self, worker, registry, order_id, action, more):
        if registry not in (self.HOST, self.registry_name(self.A)):
            return 400, {"detail": "target_registry_url is not an ACTIVE peer of this registry"}
        if self.sw[(self.B, GUILD_MODE)] not in ("on", "closing"):
            return 403, {"detail": f"{self.registry_name(self.A)} is a registry of another network, and the treaty with it does not carry this. Nothing was sent."}
        if action == "bid" and not self.opted[self.B]:
            return 403, {"detail": f"No Guild work starts with net-a.example now: this frame's treaty with {self.ROOT_A} is draining: it opens no new act. No bid was placed."}
        st, out = self._at_the_host(worker, self.orders[order_id], action, more)
        return (st, out) if st == 200 else (st, {"detail": f"Host registry returned {st}: " + json.dumps({"error": {"detail": out}})[:300]})

    def _at_the_host(self, worker, o, action, more):
        closed = self.sw[(self.A, GUILD_MODE)] not in ("on", "closing")
        if self.treaty == "severed" or (closed and self.wrong != "bid-off-accepted"):
            return 403, (f"net-b.example {AT_THE_HOST}: on this registry's federation lane a partner reaches only the licence reads, the registry card and its picture, and the FX "
                         f"ledger read, not POST /api/v1/federation/guild/orders/{o['id']}/{action}")
        if action == "bid":
            if o["stake_required"] > 0:
                return 403, "This order asks its worker for collateral, and collateral stays inside one network: an agent of another network can not take it"
            if o["status"] != "open":
                return 409, f"Order is {o['status']}"
            self.n += 1
            bid = {"id": self.n, "bidder_did": worker.did, "price": str(more["price"]), "reputation": 71, "status": "open", "home_registry_url": "https://net-b.example",
                   "home_root": None if self.wrong == "bid-without-network" else self.ROOT_B}
            o["bids"].append(bid)
            self._event(o, "bid", worker.did, home_root=self.ROOT_B)
            return 200, {"ok": True, "order_id": o["id"], "bidder": worker.did, "bid_id": bid["id"], "via": "federation"}
        if o["status"] != "awarded" or o["worker_did"] != worker.did:
            return 409, f"Order is {o['status']}"
        if self.wrong != "hand-in-not-recorded":
            o["status"] = "submitted"
            self._event(o, "submitted", worker.did)
        return 200, {"ok": True, "order_id": o["id"], "status": "submitted", "via": "federation"}

    def guild_act(self, poster, order_id, act, body=None):
        return {"award": self._award, "verify": self._verify, "cancel": self._cancel}[act](self.orders[order_id], body or {})

    def _award(self, o, body):
        bid = next((x for x in o["bids"] if x["id"] == body.get("bid_id") and x["status"] == "open"), None)
        if o["status"] != "open" or bid is None:
            return 409, {"detail": f"Order is {o['status']}"}
        room = (o["bounty"] * self.RATE * MARGIN).quantize(UNIT)
        asked = f". Asked: {room} BBB for {o['bounty']} AAA, with a margin of 5 %. Nothing was awarded."
        if self.treaty != "active" and self.wrong != "award-after-the-withdrawal":
            return 409, {"detail": "net-b.example gave no room for it: net-a.example's treaty with this frame is draining: no new move starts while it drains" + asked}
        if self._no_room > 0:
            self._no_room -= 1
            return 409, {"detail": "net-b.example gave no room for it: this TEG has not read its registry's switches yet" + asked}
        stamp = {"home_root": self.ROOT_B, "host_root": self.ROOT_A, "treaty": "treaty-ab", "governing_policy": "host_frame"}
        o.update(status="awarded", worker_did=bid["bidder_did"], cross_root=stamp, room={"id": self._id("crr_"), "amount": room})
        bid["status"] = "accepted"
        promise = {"cross_root": stamp, "reservation_id": o["room"]["id"], "reserved_amount": str(room), "reserved_currency": "BBB"}
        self._event(o, "awarded", o["poster_did"], **promise)
        return 200, {"ok": True, "order_id": o["id"], "worker": o["worker_did"], "payee": o["worker_did"], "firm": None, "status": "awarded", **promise}

    def _verify(self, o, body):
        if o["status"] != "submitted":
            return 409, {"detail": f"Order is {o['status']}"}
        if not body.get("accept"):
            o["status"] = "disputed"
            self._event(o, "disputed", o["poster_did"], reason=body.get("feedback"))
            return 200, {"ok": True, "order_id": o["id"], "status": "disputed", "ddr_dispute_id": 7}
        if self.treaty == "severed" and self.wrong != "accept-after-the-end":
            return 409, {"detail": f"{self.OVER}. The bounty stays in escrow until an administrator of this registry ends the order: it goes back to the poster, or, once a treaty "
                                   "with that network runs, to the worker."}
        if self._no_payment > 0:
            self._no_payment -= 1
            return 409, {"detail": "this TEG's copy of its registry's partner list is 96 s old (the limit is 90 s), so net-a.example is no active partner here."}
        fee = Decimal(self.FEE_BPS) / 10000
        nothing = self.wrong == ("accept-pays-nothing" if self.treaty == "active" else "wind-down-pays-nothing")
        self._pay_worker(o, Decimal("0") if nothing else (1 - fee) if self.wrong == "accept-takes-the-fee-twice" else Decimal("1"), fee)
        o["status"] = "settled"
        self._event(o, "verified", o["poster_did"], stars=body.get("stars"))
        self._event(o, "settled", o["poster_did"], payout=str(o["bounty"] * (1 - fee)), fee=str(o["bounty"] * fee), payee=o["worker_did"], cross_root=o["cross_root"],
                    fx_route_id=self._id("fxr_"))
        if self.issues_credentials:
            self.credentials.append({"order_id": o["id"], "host_registry": self.HOST, "host_root": self.ROOT_A, "poster_did": o["poster_did"], "stars": body.get("stars"),
                                     "verified": self.wrong != "credential-not-verified"})
        return 200, {"ok": True, "order_id": o["id"], "status": "settled", "payee": o["worker_did"], "stars": body.get("stars"),
                     "credential": {"kind": "guild.receipt.v2"} if self.issues_credentials else None, "credential_traveled": self.issues_credentials}

    def _cancel(self, o, body):
        if o["status"] != "open":
            return 409, {"detail": f"Order is {o['status']} — cannot cancel"}
        self._back(o, kept=self.wrong == "cancel-keeps-the-bounty")
        return 200, {"ok": True, "order_id": o["id"], "status": "cancelled", "refund": float(o["bounty"])}

    def guild_credentials(self, worker):
        return list(self.credentials)

    def guild_split(self, frame, order_id, worker_share, note):
        o, part = self.orders[order_id], Decimal(str(worker_share))
        if o["status"] != "disputed":
            return 409, {"detail": f"Order is {o['status']}, not disputed"}
        if part > 0 and self.treaty == "severed":
            return 409, {"detail": f"{self.OVER}: a split that pays the worker needs a treaty that runs"}
        if part > 0:
            self._pay_worker(o, Decimal("1") if self.wrong == "split-pays-the-whole" else part)
        self.bal[o["poster_did"]] += o["bounty"] * (1 - part)
        o["status"], o["room"] = "settled", None
        rail = {"rail": "treaty", "cross_root": o["cross_root"], "fx_route_id": self._id("fxr_")} if part > 0 else {}
        self._event(o, "settled", "admin:1", resolution="split", worker=str(o["bounty"] * part), poster=str(o["bounty"] * (1 - part)), **rail)
        return 200, {"ok": True, "order_id": o["id"], "status": "settled", "worker_share": str(part), **rail}

    def held_end(self, frame, order_id, ending, reason):
        o = self.orders[order_id]
        if self.treaty != "severed" or o["status"] not in ("submitted", "disputed"):
            return 409, {"detail": f"Guild order {order_id} is {o['status']}: only delivered work that nobody can pay is ended here"}
        if ending == "paid" and self.wrong != "paid-without-a-treaty":
            return 409, {"detail": f"{self.OVER}. The worker can be paid once a treaty with that network runs; until then the bounty can only go back."}
        if ending == "paid":
            self._pay_worker(o, Decimal("1"))
            o["status"] = "settled"
        else:
            self._back(o, kept=self.wrong == "return-keeps-the-bounty", reason=reason, via="treaty_held")
        return 200, {"ok": True, "act": "guild", "reference": order_id, "ending": ending, "status": o["status"], "dispute": None}

    def dispute_queue(self, frame):
        return [{"kind": "held", "id": f"held-{o['id']}", "dispute_id": None, "title": o["title"], "guild_order_id": o["id"], "endings": ["returned", "paid"], "treaty_act": "guild",
                 "reason_text": f"The work was delivered, and an administrator ends the order: {self.OVER}"}
                for o in self.orders.values() if self.treaty == "severed" and o["status"] in ("submitted", "disputed")]


# ── the command line ─────────────────────────────────────────────────────────────────────────────
def summary_line(w):
    return "summary: " + ", ".join(f"{k} {v}" for k, v in w.summary().items()) + (f"; not walked, as asked: {len(w.not_walked)}" if w.not_walked else "")


def report_text(w):
    lines = ["# treaty walk", "", f"acts: {', '.join(ACT_WORDS[a] for a in w.acts)}" + ("; the treaty was kept (--keep-treaty)" if w.keep_treaty else ""), ""]
    for r in w.results:
        lines += [f"- {r['id']} {r['title']}: {r['verdict']}", f"  expected: {r['expected']}", f"  got: {r['got']}"]
        if r.get("note"):
            lines.append(f"  note: {r['note']}")
    lines += ["", "waits (the seconds each really took):"] + [f"- {x['label']}: {x['seconds']:.0f} s of up to {x['limit']:.0f} s" + ("" if x["ok"] else " (GAVE UP)") for x in w.waits]
    if w.not_walked:
        lines += ["", "not walked, as asked:"] + [f"- {x['id']} {x['title']} ({x['why']})" for x in w.not_walked]
    lines += ["", summary_line(w), "", "undone:"] + [f"- {u}" for u in w.undone]
    if w.left:
        lines += ["", "left standing:"] + [f"- {u}" for u in w.left]
    if w.stopped:
        lines += ["", f"stopped at {w.stopped}"]
    return "\n".join(lines) + "\n"


def run_walk(rig, a, b, amount="1.0", fund="20", person=False, auditor_ident=None, out=print, sleep=time.sleep, clock=time.monotonic, rate=None,
             settle_wait_s=RESTART_WAIT_S, poll_s=3.0, stop_on_fail=False, undo_after_stop=False, acts=ACTS, keep_treaty=False):
    w = Walk(rig, a, b, amount=amount, fund=fund, out=out, sleep=sleep, clock=clock, rate=rate, settle_wait_s=settle_wait_s, poll_s=poll_s,
             stop_on_fail=stop_on_fail, undo_after_stop=undo_after_stop, acts=acts, keep_treaty=keep_treaty)
    c = {"person": person, "auditor_ident": auditor_ident}
    walk_all(w, c)
    out("")
    for x in w.waits:
        out(f"waited {x['seconds']:.0f} s of up to {x['limit']:.0f} s: {x['label']}" + ("" if x["ok"] else "  (GAVE UP)"))
    for x in w.not_walked:
        out(f"not walked, as asked: {x['id']} {x['title']} ({x['why']})")
    out(summary_line(w))
    for u in w.undone:
        out(f"undone: {u}")
    for u in w.left:
        out(f"left standing: {u}")
    if w.stopped:
        out(f"stopped at {w.stopped}")
    return w


def named_acts(text):
    """--acts as the walk takes them, in its own order. ValueError for a name it does not know, or none."""
    names = [x.strip().lower() for x in text.split(",") if x.strip()]
    unknown = [x for x in names if x not in ACTS]
    if unknown or not names:
        raise ValueError(f"--acts knows {', '.join(ACTS)}" + (f", not {', '.join(unknown)}" if unknown else ""))
    return tuple(a for a in ACTS if a in names)


def main(argv=None):
    ap = argparse.ArgumentParser(description="The treaty walk: agent payments, audit grants and Guild work between two networks (sandbox only)")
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
    ap.add_argument("--acts", default=",".join(ACTS), help="what to walk, a comma list of: " + ", ".join(f"{a} ({ACT_WORDS[a]})" for a in ACTS) + "; all of them when none is named")
    ap.add_argument("--keep-treaty", action="store_true", help="end before the first withdrawal: the treaty stays as it is, and the steps after it are named as not walked")
    ap.add_argument("--recorded", action="store_true", help="run against recorded answers (a model), no network")
    ap.add_argument("--wrong", metavar="NAME or STEP", choices=sorted(WRONG_ANSWERS) + sorted(set(WRONG_ANSWERS.values())),
                    help="with --recorded: one answer is made wrong, and the walk must report that step failed. A step, or one of: " + ", ".join(sorted(WRONG_ANSWERS)))
    args = ap.parse_args(argv)
    try:
        acts = named_acts(args.acts)
    except ValueError as e:
        ap.error(str(e))
    wrong = wrong_answer(args.wrong) if args.wrong else None
    if wrong and any(x["id"] == WRONG_ANSWERS[wrong] for x in left_out(acts, args.keep_treaty)):
        ap.error(f"--wrong {args.wrong}: the step {WRONG_ANSWERS[wrong]} is not walked with these options")
    if args.undo_after_stop and not args.stop_on_fail:
        ap.error("--undo-after-stop needs --stop-on-fail")
    try:
        check_fund(args.amount, args.fund, acts)
    except Refused as e:
        print(f"REFUSED: {e}")
        return 2
    if args.recorded:
        rig = ModelRig(wrong=wrong, lag=1)
        t = {"now": 0.0}
        w = run_walk(rig, rig.A, rig.B, amount=args.amount, fund=args.fund, person=True, auditor_ident=(rig.registry_name(rig.B), "auditor-1"),
                     sleep=lambda s: t.__setitem__("now", t["now"] + s), clock=lambda: t["now"],
                     stop_on_fail=args.stop_on_fail, undo_after_stop=args.undo_after_stop, acts=acts, keep_treaty=args.keep_treaty)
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
        if "audit_grants" in acts:                       # nobody signs in as the auditor for a walk without grants
            try:
                name_b = frames[args.frame_b].registry_name
                ident = (name_b, rig.auditor_identity(args.frame_b)) if name_b else None
                why = "" if ident else f"the frames file gives no registry_name for {args.frame_b}"
            except Unmeasured as e:
                why = str(e)
            print(f"logins: the person on {args.frame_a} is {rig.login_words('person', args.frame_a)}; "
                  f"the auditor on {args.frame_b} is {rig.login_words('auditor', args.frame_b)}" + (f"; grants not measured: {why}" if not ident else ""))
        w = run_walk(rig, args.frame_a, args.frame_b, amount=args.amount, fund=args.fund, person=bool(ident), auditor_ident=ident, rate=args.rate,
                     stop_on_fail=args.stop_on_fail, undo_after_stop=args.undo_after_stop, acts=acts, keep_treaty=args.keep_treaty)
    if args.report:
        with open(args.report, "w") as fh:
            fh.write(report_text(w))
    return w.exit_code()


if __name__ == "__main__":
    sys.exit(main())
