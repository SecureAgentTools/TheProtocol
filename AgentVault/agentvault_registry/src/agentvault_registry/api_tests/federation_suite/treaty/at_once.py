"""89-VL: payments that arrive at the same moment: two of one agent, between a frame and its own operator, and ten first grants.

The payer holds what one of the two costs. Both are sent from one process inside the payer's registry, so they arrive together.
Exactly one may pass and the other must be refused as a short balance. Then: the payer lost one payment's price, one payee got one
payment, nothing is left locked, one pair of finished rows stands on the two ledgers, and the events are those of one payment.

What one payment costs, credits and writes is measured first with one undisturbed act of each kind: a local transfer's fee comes on
top of its amount, so with exactly the amount it would be refused even alone, and the row could not tell the ledger's answer.
Every agent has paid or been paid once before anything is measured, so what happens only the first time is not taken for part of
a payment; of the events, the types a payment writes are counted.

Ten first grants: ten developers of the run's own each make their first agent at the same moment, so the treasury owes ten grants
at once. Every one of the ten must be paid, once, and every grant booking must add up to zero inside its own database transaction
(the supply check cannot tell: a one-sided booking moves what was issued and what circulates alike). The ten give their grant back to
the treasury and are deleted afterwards.

Sandbox only, by hand, from the host: the rows are read from the two ledgers' databases, and nothing of their access is printed.
"""
from __future__ import annotations

import asyncio
import json
import re
import subprocess
import uuid
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from . import report as rp

ROUNDS = 10
QUIET_SEC = 30.0                                   # after the last round: room for a worker that pays a second time
LIQUID = ("liquid_balance", "liquid", "balance", "available_balance", "total_balance")
HELD = ("locked_balance", "escrow_balance", "staked_balance", "pending_rewards", "active_stakes")
FINAL = ("completed", "failed", "compensated")     # a ledger row in any other status is still open
MEASURE_FUNDS = "90"                                # one unmeasured and one measured act of each kind
TEN = 10
_DID = re.compile(r"did:[a-z0-9]+:[A-Za-z0-9._:%-]{4,200}")


@dataclass
class Shot:
    """What one of the two calls answered, and when it left and came back (seconds of the sender's clock)."""
    status: int
    text: str
    sent: float
    done: float

    @property
    def passed(self) -> bool:
        return 200 <= self.status < 300

    @property
    def short(self) -> bool:
        return self.status in (400, 402) and "insufficient" in self.text.lower()


def overlapped(a: Shot, b: Shot) -> bool:
    return a.sent < b.done and b.sent < a.done


@dataclass
class One:
    """What one undisturbed act of a kind does."""
    debit: Decimal
    credit: Decimal
    payer_events: Counter
    payee_events: Counter


@dataclass
class State:
    payer: Dict[str, Decimal]
    far: Dict[str, Decimal]                        # the payee on the other side
    near: Dict[str, Decimal]                       # the payee of a local transfer, on the payer's side
    payer_events: Counter = field(default_factory=Counter)
    far_events: Counter = field(default_factory=Counter)
    near_events: Counter = field(default_factory=Counter)
    rows: Counter = field(default_factory=Counter)   # "payer:completed/source", "far:completed/target", "local:completed"


def liquid(balance: Dict[str, Decimal]) -> Decimal:
    return next((balance[k] for k in LIQUID if k in balance), Decimal(0))


KEPT = "far:prepared/target"


def problems(kinds: Sequence[str], shots: Sequence[Shot], before: State, after: State, ones: Dict[str, One]) -> List[str]:
    """What is wrong with one round. Empty: one passed, one was refused as short, and both ledgers hold exactly one payment."""
    out: List[str] = []
    won = [k for k, s in zip(kinds, shots) if s.passed]
    if len(won) == 2:
        out.append(f"both passed, the payer held the price of one ({shots[0].status} and {shots[1].status})")
    elif not won:
        out.append("neither passed: " + "; ".join(f"HTTP {s.status} {s.text[:120]}" for s in shots))
    else:
        for s in shots:
            if not s.passed and not s.short:
                out.append(f"the other was refused, but not as a short balance: HTTP {s.status} {s.text[:160]}")
    winner = won[0] if won else None
    due = ones[winner] if winner else One(Decimal(0), Decimal(0), Counter(), Counter())
    def counted(events: Counter, types: set) -> Counter:
        return Counter({t: n for t, n in events.items() if t in types})

    of_payer = {t for o in ones.values() for t in o.payer_events}
    paid = liquid(before.payer) - liquid(after.payer)
    if paid != due.debit:
        out.append(f"the payer lost {paid}, one payment costs {due.debit}")
    for name, kind, was, now, ev_was, ev_now in (("far payee", "send", before.far, after.far, before.far_events, after.far_events),
                                                 ("local payee", "transfer", before.near, after.near, before.near_events,
                                                  after.near_events)):
        got, meant = liquid(now) - liquid(was), due.credit if winner == kind else Decimal(0)
        if got != meant:
            out.append(f"the {name} got {got}, one payment gives {meant}")
        written = set(ones[kind].payee_events) if kind in ones else set()
        events, expected = counted(ev_now - ev_was, written), due.payee_events if winner == kind else Counter()
        if events != expected:
            out.append(f"the {name}'s events are {dict(events)}, one payment leaves {dict(expected)}")
    events = counted(after.payer_events - before.payer_events, of_payer)
    if events != due.payer_events:
        out.append(f"the payer's events are {dict(events)}, one payment leaves {dict(due.payer_events)}")
    for who, was, now in (("payer", before.payer, after.payer), ("far payee", before.far, after.far),
                          ("local payee", before.near, after.near)):
        for k in HELD:
            if was.get(k, Decimal(0)) != now.get(k, Decimal(0)):
                out.append(f"the {who}'s {k} moved by {now.get(k, Decimal(0)) - was.get(k, Decimal(0))}")
    new = after.rows - before.rows
    for key, meant in (("payer:completed/source", int(winner == "send")), ("far:completed/target", int(winner == "send")),
                       ("local:completed", int(winner == "transfer"))):
        if new.get(key, 0) != meant:
            out.append(f"{new.get(key, 0)} new row(s) {key}, one payment writes {meant}")
    still_open = {k: n for k, n in new.items() if k.split(":", 1)[1].split("/")[0] not in FINAL}
    # 89-HD: the send that lost was aborted after the paid side had prepared it, and that side's record stays where it was.
    # Only when everything a single payment writes is where it belongs: a paid send whose far record never ended is not this.
    aborted = [k for k, s in zip(kinds, shots) if k == "send" and not s.passed]
    paid_far = int(winner == "send")
    kept = still_open.get(KEPT, 0)
    if winner and aborted and kept and new.get("far:completed/target", 0) == paid_far == new.get("payer:completed/source", 0):
        del still_open[KEPT]
        out.append(f"the paid side keeps a prepared record after an abort, 89-HD ({kept})")
    if still_open:
        out.append(f"a row stayed open: {still_open}")
    return out


# -- the hands on the sandbox -------------------------------------------------------------------------------------------
_FIRE = r"""
import json, sys, threading, time, urllib.error, urllib.request
doc = json.load(sys.stdin)
gate = threading.Barrier(len(doc))
out = [None] * len(doc)
direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
def go(i, q):
    req = urllib.request.Request("http://127.0.0.1:8000" + q["path"], data=json.dumps(q["body"]).encode(),
                                 headers=q["headers"], method="POST")
    gate.wait()
    sent = time.monotonic()
    try:
        with direct.open(req, timeout=90) as r:
            status, text = r.status, r.read(2000).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        status, text = e.code, e.read(2000).decode("utf-8", "replace")
    except Exception as e:
        status, text = -1, type(e).__name__
    out[i] = {"status": status, "text": text, "sent": sent, "done": time.monotonic()}
threads = [threading.Thread(target=go, args=(i, q)) for i, q in enumerate(doc)]
for t in threads:
    t.start()
for t in threads:
    t.join()
print("SHOTS " + json.dumps(out))
"""


_ONBOARD = r"""
import json, sys, threading, time, urllib.error, urllib.parse, urllib.request
doc = json.load(sys.stdin)
direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
def post(path, data, headers):
    req = urllib.request.Request("http://127.0.0.1:8000" + path, data=data, headers=headers, method="POST")
    try:
        with direct.open(req, timeout=180) as r:
            return r.status, r.read(60000).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read(2000).decode("utf-8", "replace")
    except Exception as e:
        return -1, type(e).__name__
out = [None] * len(doc)
ready = []
for i, d in enumerate(doc):                              # sign-in and bootstrap key, one after the other
    status, text = post("/api/v1/auth/login", urllib.parse.urlencode({"username": d["email"], "password": d["password"]}).encode(),
                        {"Content-Type": "application/x-www-form-urlencoded"})
    if status != 200:
        out[i] = {"step": "sign-in", "status": status}
        continue
    bearer = "Bearer " + json.loads(text)["access_token"]
    status, text = post("/api/v1/onboard/bootstrap/request-token", b"{}", {"Content-Type": "application/json", "Authorization": bearer})
    if status not in (200, 201):
        out[i] = {"step": "bootstrap key", "status": status, "text": text[:200]}
        continue
    ready.append((i, d, json.loads(text)["bootstrap_token"]))
gate = threading.Barrier(max(len(ready), 1))
def create(i, d, key):
    body = json.dumps({"agent_did_method": "theprotocol", "agent_name": d["name"],
                       "agent_host": "https://" + d["name"] + ".fedsuite-probe.dev"}).encode()
    gate.wait()
    sent = time.monotonic()
    status, text = post("/api/v1/onboard/create_agent", body, {"Content-Type": "application/json", "Bootstrap-Token": key})
    row = {"step": "create", "status": status, "sent": sent, "done": time.monotonic()}
    if status in (200, 201):
        made = json.loads(text)                          # only these three leave this process: the answer holds the agent's secrets
        row.update(did=made.get("agent_did"), funding=made.get("initial_funding_status"), transaction=made.get("faucet_transaction_id"))
    else:
        row["text"] = text[:200]
    out[i] = row
threads = [threading.Thread(target=create, args=r) for r in ready]
for t in threads:
    t.start()
for t in threads:
    t.join()
print("MADE " + json.dumps(out))
"""


def _run(argv: List[str], stdin: str = "") -> str:
    done = subprocess.run(argv, input=stdin, capture_output=True, text=True, timeout=240)
    if done.returncode != 0:
        raise RuntimeError(f"{argv[0]} {argv[1]} failed (exit {done.returncode}): {done.stderr.strip()[:200]}")
    return done.stdout


class Hands:
    """`registry_of` and `db_of` name the registry and the ledger database containers of side "a" and "b"; the caller has
    checked that they are of the sandbox."""

    def __init__(self, registry_of: Dict[str, str], db_of: Dict[str, str], *, run: Callable[..., str] = _run):
        self.registry_of, self.db_of, self._run = dict(registry_of), dict(db_of), run

    async def fire(self, side: str, requests: List[Dict[str, Any]]) -> List[Shot]:
        """Both requests from one process inside the payer's registry. The agent's token travels on stdin only."""
        said = await asyncio.to_thread(self._run, ["docker", "exec", "-i", self.registry_of[side], "python3", "-c", _FIRE],
                                       json.dumps(requests))
        line = next((ln for ln in said.splitlines() if ln.startswith("SHOTS ")), None)
        if line is None:
            raise RuntimeError("the two calls gave no answer back")
        return [Shot(**s) for s in json.loads(line[len("SHOTS "):])]

    async def _select(self, side: str, sql: str) -> List[List[str]]:
        shell = 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAF"|" -c "$1"'
        said = await asyncio.to_thread(self._run, ["docker", "exec", self.db_of[side], "sh", "-c", shell, "sh", sql], "")
        return [ln.split("|") for ln in said.splitlines() if "|" in ln]

    async def _query(self, side: str, sql: str) -> List[Tuple[str, int]]:
        return [(row[0], int(row[1])) for row in await self._select(side, sql)]

    async def create_at_once(self, side: str, developers: List[Dict[str, str]]) -> List[Dict[str, Any]]:
        """Each developer's first agent, all made at the same moment from one process inside the registry. The passwords travel on
        stdin only; of the answers only the DID, the funding status and the transaction leave that process."""
        said = await asyncio.to_thread(self._run, ["docker", "exec", "-i", self.registry_of[side], "python3", "-c", _ONBOARD],
                                       json.dumps(developers))
        line = next((ln for ln in said.splitlines() if ln.startswith("MADE ")), None)
        if line is None:
            raise RuntimeError("making the agents gave no answer back")
        return json.loads(line[len("MADE "):])

    async def grants(self, side: str, dids: Sequence[str]) -> Tuple[List[Tuple[str, str, Decimal, Decimal]], Dict[str, Decimal]]:
        """(bookings, balances) of these agents: each grant booking with what its whole database transaction adds up to."""
        for did in dids:
            if not _DID.fullmatch(did):
                raise RuntimeError("an agent's DID has an unexpected form, nothing is read for it")
        if not dids:
            return [], {}
        these = ", ".join(f"'{d}'" for d in dids)
        booked = await self._select(side, (
            "SELECT j.agent_id, j.txid, j.delta_liquid + j.delta_locked, (SELECT sum(x.delta_liquid + x.delta_locked) FROM "
            "balance_ledger_journal x WHERE x.txid = j.txid AND x.entry_type = 'reward_genesis_grant') FROM balance_ledger_journal j "
            f"WHERE j.agent_id IN ({these}) AND j.entry_type = 'reward_genesis_grant'"))
        held = await self._select(side, f"SELECT agent_id, token_balance FROM agent_teg_profiles WHERE agent_id IN ({these})")
        return ([(a, t, Decimal(n), Decimal(total)) for a, t, n, total in booked], {a: Decimal(b) for a, b in held})

    async def rows(self, payer_side: str, far_side: str, payer: str, far: str, near: str) -> Counter:
        for did in (payer, far, near):
            if not _DID.fullmatch(did):
                raise RuntimeError("an agent's DID has an unexpected form, no row is read for it")
        out: Counter = Counter()
        cross = ("SELECT lower(status::text) || '/' || lower(role::text), count(*) FROM cross_teg_transfers "
                 f"WHERE source_agent_id = '{payer}' AND target_agent_id = '{far}' GROUP BY 1")
        local = ("SELECT lower(status::text), count(*) FROM teg_transactions "
                 f"WHERE sender_agent_id = '{payer}' AND receiver_agent_id = '{near}' GROUP BY 1")
        for label, side, sql in (("payer", payer_side, cross), ("far", far_side, cross), ("local", payer_side, local)):
            for key, n in await self._query(side, sql):
                out[f"{label}:{key}"] += n
        return out


def grant_problems(made: Sequence[Dict[str, Any]], bookings: Sequence[Tuple[str, str, Decimal, Decimal]],
                   balances: Dict[str, Decimal], one: Optional[Decimal] = None) -> List[str]:
    """What is wrong with these first grants. Empty: every agent was made and paid, got what `one` first grant made alone gives,
    and every booking adds to zero. A grant may have two bookings (paid out of two accounts), so it is judged as their sum."""
    out = [f"an agent was not made: HTTP {m['status']} {str(m.get('text', ''))[:120]}" for m in made
           if m.get("step") == "create" and not m.get("did")]
    dids = [m["did"] for m in made if m.get("did")]
    of = {d: [b for b in bookings if b[0] == d] for d in dids}
    unpaid = [d for d in dids if not of[d]]
    if unpaid:
        said = sorted({str(m.get("funding")) for m in made if m.get("did") in unpaid})
        out.append(f"{len(unpaid)} of {len(dids)} were not paid (the registry said: {', '.join(said)})")
    got = {d: sum(b[2] for b in of[d]) for d in dids if of[d]}
    if one is not None:
        more = [d for d in got if got[d] > one]
        if more:
            out.append(f"{len(more)} of {len(dids)} were paid more than once: one first grant gives {one}")
        less = sorted({str(a) for a in got.values() if a < one})
        if less:
            out.append(f"the grants differ: one made alone got {one}, others got {', '.join(less)}")
    unbalanced = {b[1]: b[3] for d in dids for b in of[d] if b[3] != 0}
    if unbalanced:
        out.append(f"{len(unbalanced)} grant booking(s) do not add up to zero: {sum(unbalanced.values())} more was given than taken")
    short = [d for d in dids if of[d] and balances.get(d) != sum(b[2] for b in of[d])]
    if short:
        out.append(f"{len(short)} of {len(dids)} hold something else than their grant")
    return out


# -- one case -----------------------------------------------------------------------------------------------------------
KINDS: Dict[str, Tuple[str, str]] = {"at_once": ("send", "send"), "at_once_local": ("send", "transfer")}
ACTS = tuple(KINDS) + ("grants",)


def request_for(kind: str, jwt: str, far: str, near: str, amount: str) -> Dict[str, Any]:
    path, body = (("/api/v1/teg/cross-registry-transfer", {"receiver_did": far, "amount": amount}) if kind == "send" else
                  ("/api/v1/teg/transfer", {"receiver_agent_id": near, "amount": amount}))
    return {"path": path, "body": dict(body, message="two at once (89-VL)"),
            "headers": {"Content-Type": "application/json", "Authorization": f"Bearer {jwt}",
                        "Idempotency-Key": f"89vl-once-{uuid.uuid4().hex}"}}


def _verdict(case: Any, outcome: str, *, got: str = "", reason: str = "", **extra: Any) -> rp.Verdict:
    if case.act == "grants":
        expected = "ten first agents made at the same moment: ten grants paid, each once, every booking adds to zero"
    else:
        two = " and ".join("a send across" if k == "send" else "a local transfer" for k in KINDS[case.act])
        expected = f"{two} at the same moment, funds for one: one passes, one is refused as short, one payment on both ledgers"
    return rp.Verdict(f"once/{case.id}", "row", outcome, expected=expected, got=got[:600], reason=reason[:400], extra=extra)


async def run_grants(a: Any, b: Any, hands: Any, case: Any, *, sleep=asyncio.sleep, register: Any = None, retire: Any = None,
                     delete: Any = None) -> rp.Verdict:
    """Ten developers of the run's own on the case's side, their first agents made at once; afterwards each agent's balance goes back
    to the treasury (throwaways.retire) and each developer asks for its own deletion."""
    from .. import own_developer, throwaways
    register, retire, delete = register or own_developer.register, retire or throwaways.retire, delete or own_developer.retire
    side = a if case.payer == "a" else b
    owners: List[Tuple[str, str]] = []
    developers: List[Dict[str, str]] = []
    every: List[Dict[str, Any]] = []                        # the one made alone and the ten, in the developers' order
    left: List[str] = []
    try:
        for n in range(TEN + 1):                             # the first is made alone and says what one first grant gives
            name = f"once-grant-{uuid.uuid4().hex[:10]}"
            await register(side.rig, side.agent_label, side.admin, "once-grant", owners, name=name, email=f"{name}@fedsuite-probe.dev")
            developers.append({"name": name, "email": f"{name}@fedsuite-probe.dev", "password": owners[n][1]})
        async def booked(agents: List[Dict[str, Any]], one: Optional[Decimal]) -> Tuple[list, List[str]]:
            waited = 0.0
            while True:                                      # a grant is paid while the agent is made; a late one is waited for
                bookings, balances = await hands.grants(case.payer, [m["did"] for m in agents if m.get("did")])
                found = grant_problems(agents, bookings, balances, one)
                if not found or waited >= 30.0:
                    return bookings, found
                await sleep(3.0)
                waited += 3.0

        def stuck_of(agents: List[Dict[str, Any]]) -> Optional[rp.Verdict]:
            stuck = [m for m in agents if not m or m.get("step") != "create"]
            if not stuck:
                return None
            return _verdict(case, rp.NOT_MEASURED, reason=f"could not check: {len(stuck)} of {len(agents)} did not get as far as "
                            f"making an agent ({stuck[0] and stuck[0].get('step')}, HTTP {stuck[0] and stuck[0].get('status')})")

        alone = await hands.create_at_once(case.payer, developers[:1])
        every += alone
        if stuck_of(alone):
            return stuck_of(alone)
        first, found = await booked(alone, None)
        if found:
            return _verdict(case, rp.FAILED, got=f"one agent made alone: {'; '.join(found)}", wrong=found)
        one = sum(b[2] for b in first)
        made = await hands.create_at_once(case.payer, developers[1:])
        every += made
        if stuck_of(made):
            return stuck_of(made)
        dids = [m["did"] for m in made if m.get("did")]
        bookings, found = await booked(made, one)
        together = max(m["sent"] for m in made) < min(m["done"] for m in made)
        amounts = sorted({str(sum(b[2] for b in bookings if b[0] == d)) for d in dids if any(b[0] == d for b in bookings)})
        said = f"{len(dids)} agents made, {len({x[0] for x in bookings})} paid"
        more = {"grant": amounts, "transactions": len({x[1] for x in bookings})}
        if found:
            return _verdict(case, rp.FAILED, got=f"{said}; {'; '.join(found)}", wrong=found, **more)
        if not together:
            return _verdict(case, rp.NOT_MEASURED, got=said, reason="could not check: the ten were not all on their way at once", **more)
        return _verdict(case, rp.PASSED, got=f"{said}, each once, every booking adds to zero", **more)
    except Exception as e:  # noqa: BLE001
        return _verdict(case, rp.NOT_MEASURED, reason=f"could not check: {type(e).__name__}: {e}")
    finally:
        for n, m in enumerate(every):                        # in the developers' order
            if m and m.get("did"):
                kept, refused = await retire(side.rig, owners[n][0], m["did"])
                left += [x for x in (kept, refused) if x]
        left += await delete(side.rig, owners) or []
        if left:
            print(f"at-once grants on side {case.payer}: left behind: {'; '.join(str(x) for x in left)[:400]}", flush=True)


async def run_at_once(a: Any, b: Any, hands: Any, case: Any, *, sleep=asyncio.sleep, bond: Any = None,
                      rounds: int = ROUNDS) -> rp.Verdict:
    """`case` is a lost_run.Case: its payer, its amount and its act ("at_once": two sends, "at_once_local": a send and a local
    transfer, "grants": ten first grants)."""
    if case.act == "grants":
        return await run_grants(a, b, hands, case, sleep=sleep)
    from . import lost_run as lr            # here, not above: lost_run imports this module
    payer_side, payee_side = (a, b) if case.payer == "a" else (b, a)
    far_key = "b" if case.payer == "a" else "a"
    kinds = KINDS[case.act]
    ctx = lr.Ctx(sleep, bond or lr.bond_on)
    try:
        far = await payee_side.new_agent("once-far")
        await ctx.bond(payee_side, far.did)                      # as the other cases of this pair hire their worker
        await lr._payee_is_known_bonded(ctx, payer_side, far.did)
        near = await payer_side.new_agent("once-local")

        async def state(who: Any) -> State:
            of = await asyncio.gather(
                lr.balances(payer_side, who), lr.balances(payee_side, far), lr.balances(payer_side, near),
                lr.events(payer_side, who.did), lr.events(payee_side, far.did), lr.events(payer_side, near.did),
                hands.rows(case.payer, far_key, who.did, far.did, near.did))
            return State(*of)

        async def top_up(who: Any, need: Decimal) -> None:
            has = liquid(await lr.balances(payer_side, who))
            if has > need:
                raise RuntimeError(f"the payer holds {has}, more than one payment costs ({need})")
            if has < need:
                await payer_side.fund(who, format(need - has, "f"))

        async def supply() -> List[str]:
            return [f"the supply of side {n} {'could not be read' if d is None else f'is off by {d}'}"
                    for n, d in (("A", await a.delta()), ("B", await b.delta())) if d is None or abs(d) > 1e-6]

        async def alone(who: Any, kind: str) -> State:
            said = await hands.fire(case.payer, [request_for(kind, who.jwt, far.did, near.did, case.amount)])
            if not said[0].passed:
                raise RuntimeError(f"a {kind} alone was refused, HTTP {said[0].status}: {said[0].text[:200]}")
            return await lr.still(lambda: state(who), sleep)

        # the measure: one undisturbed act of each kind, from a payer of its own, after an unmeasured one of each
        meter = await payer_side.new_agent("once-meter", fund=MEASURE_FUNDS)
        ones: Dict[str, One] = {}
        for kind in dict.fromkeys(kinds):
            before = await alone(meter, kind)
            after = await alone(meter, kind)
            paid_to = (after.far, before.far) if kind == "send" else (after.near, before.near)
            events = (after.far_events - before.far_events) if kind == "send" else (after.near_events - before.near_events)
            ones[kind] = One(liquid(before.payer) - liquid(after.payer), liquid(paid_to[0]) - liquid(paid_to[1]),
                             after.payer_events - before.payer_events, events)
            if ones[kind].debit <= 0 or ones[kind].credit <= 0:
                return _verdict(case, rp.NOT_MEASURED,
                                reason=f"could not check: a {kind} alone did not move units as a payment does: {ones[kind]}")
        need = max(ones[k].debit for k in kinds)
        off = await supply()
        if off:
            return _verdict(case, rp.NOT_MEASURED, reason="could not check: " + "; ".join(off))

        async def new_payer() -> Any:
            """A payer that has made one payment of each kind and holds nothing."""
            who = await payer_side.new_agent("once-payer")
            await payer_side.fund(who, format(sum(o.debit for o in ones.values()), "f"))
            for kind in ones:
                await alone(who, kind)
            return who

        payer = await new_payer()
        start = await lr.still(lambda: state(payer), sleep)
        wrong: List[str] = []
        apart = 0
        won: Counter = Counter()
        primed: Counter = Counter()      # what new payers paid after `start` was read: the payees have that too
        for n in range(1, rounds + 1):
            await top_up(payer, need)
            before = await lr.still(lambda: state(payer), sleep)
            shots = await hands.fire(case.payer, [request_for(k, payer.jwt, far.did, near.did, case.amount) for k in kinds])
            after = await lr.settled(lambda: state(payer), lambda s: not problems(kinds, shots, before, s, ones), sleep, budget=20.0)
            found = problems(kinds, shots, before, after, ones)
            apart += 0 if overlapped(*shots) else 1
            won.update(k for k, s in zip(kinds, shots) if s.passed)
            if found:
                wrong.append(f"round {n}: " + "; ".join(found))
                payer = await new_payer()                              # what the wrong round left stays out of the next
                primed.update(list(ones))
                start_of_new = await lr.still(lambda: state(payer), sleep)
                start = State(start_of_new.payer, start.far, start.near, start_of_new.payer_events, start.far_events,
                              start.near_events, start.rows)
        await sleep(QUIET_SEC)
        end = await state(payer)
        for name, kind, was, now in (("far payee", "send", start.far, end.far), ("local payee", "transfer", start.near, end.near)):
            meant = ones[kind].credit * (won[kind] + primed[kind]) if kind in ones else Decimal(0)
            if liquid(now) - liquid(was) != meant:
                wrong.append(f"after the rounds the {name} has {liquid(now) - liquid(was)} more, {won[kind]} payments and "
                             f"{primed[kind]} of new payers give {meant}")
        wrong += await supply()
        said = f"{rounds} rounds, passed: " + (", ".join(f"{k} {v}" for k, v in sorted(won.items())) or "none")
        more = {"one": {k: {"debit": str(o.debit), "credit": str(o.credit)} for k, o in ones.items()}, "funds": str(need),
                "rounds_apart": apart}
        if wrong:
            return _verdict(case, rp.FAILED, got=f"{said}; {len(wrong)} wrong; {wrong[0]}", wrong=wrong[:12], **more)
        if apart:
            return _verdict(case, rp.NOT_MEASURED, got=said, reason=f"could not check: in {apart} of {rounds} rounds the two calls "
                            "did not overlap", **more)
        return _verdict(case, rp.PASSED, got=said, **more)
    except Exception as e:  # noqa: BLE001 (a row that cannot read or prepare is "could not check", with its words)
        return _verdict(case, rp.NOT_MEASURED, reason=f"could not check: {type(e).__name__}: {e}")
