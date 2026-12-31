"""V0691 91-GL: limits an agent can reach (sessionlogs2026/orders_v0691/DESIGN_91GL.md, sections 4 to 7).

The owner writes higher numbers beside an agent's limits (one payment, 24 hours, "ask me above"). The agent pays by them while all of
this is true at the moment of the payment (limits_in_force): the numbers were written with the policy's last change; LIMIT_TESTS_MODE is
on and AGENT_RBAC_MODE is enforce; the last requests a person decided were all a yes (ten, or the owner's number); its last three tests
that count are passed, on three days, after its last stop and with today's fingerprint, the newest not older than 30 days; no measure was
taken against it in the last 30 days; and it pays for itself. Nothing is switched on for an agent: the registry works it out from its own
rows at every payment, so nothing left standing can keep them. An agent without higher numbers costs no extra query.

A test is a day at a small company's desk (services/limit_test_desk): the agent opens one with its own sign-in, acts with one call at a
time and ends it; the desk's wallet pays everything and moves nothing. One a day counts, three more a day are practice; after a failed one
the next that counts can be opened 7 days later. A test stays open 60 minutes: one that is not ended by then is failed where something was
paid wrongly and counts for nothing otherwise.

"A day" is LIMIT_TEST_DAY_MINUTES long (1 to 1440, default 1440) for one a day, 7 days and 30 days, so that a sandbox can see it all in an
hour. The 24 hours of the spending limit stay as they are.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import os
import secrets
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import text

from agentvault_registry.services import limit_test_desk as desk

logger = logging.getLogger(__name__)

MODE_ENV = "LIMIT_TESTS_MODE"
DAY_ENV = "LIMIT_TEST_DAY_MINUTES"
OPEN_MINUTES = 60
TESTS = 3
FRESH_DAYS = 30
AFTER_FAILED_DAYS = 7
PRACTICE_A_DAY = 3
MEASURE_DAYS = 30
YES_DEFAULT, YES_LEAST, YES_MOST = 10, 3, 100

# why the higher numbers do not hold: the reasons an owner is told when they fall (section 8), and the states on the way up
REASONS = {
    "no": "a person said no to a payment",
    "failed": "its last test went wrong",
    "stale": "its last test is older than 30 days",
    "measure": "a measure was taken against it",
    "stopped": "it was stopped",
    "fingerprint": "it has a new secret, key or address",
    "changed": "its limits were changed",
    "off": "this registry has switched them off",
}
# the same reasons said to the agent itself (whatMayIDo)
TO_THE_AGENT = {
    "no": "a person said no to one of your payments",
    "failed": "your last test went wrong",
    "stale": "your last test is older than 30 days",
    "measure": "a measure was taken against you",
    "stopped": "you were stopped",
    "fingerprint": "you have a new secret, key or address",
    "changed": "your limits were changed",
    "off": "this registry has switched them off",
}
HELPER_WORDS = "They hold only for what you pay from your own wallet."
NOT_YET = ("yes", "tests")          # fewer yes or fewer good tests than needed: not a fall
NOT_ASKED = ("none", "helper")      # no higher numbers, or a helper that pays from this wallet

_POLICY = ("SELECT max_per_tx, max_per_day, allowed_currencies, counterparty_mode, counterparty_allow, require_approval_above, "
           "rate_per_hour, geo_allow, updated_at, tested_max_per_tx, tested_max_per_day, tested_approval_above, tested_after_yes, "
           "tested_set_at, raised_told FROM agent_spend_policies WHERE agent_did = :d")
_LIMITS = ("max_per_tx", "max_per_day", "require_approval_above")
_TESTED = {"max_per_tx": "tested_max_per_tx", "max_per_day": "tested_max_per_day", "require_approval_above": "tested_approval_above"}


class Refused(Exception):
    """A test that cannot be opened or acted in now: the status and the sentence."""

    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code, self.detail = status_code, detail


def on() -> bool:
    return (os.getenv(MODE_ENV) or "off").strip().lower() == "on"


def day_minutes() -> int:
    try:
        minutes = int((os.getenv(DAY_ENV) or "1440").strip())
    except ValueError:
        return 1440
    return minutes if 1 <= minutes <= 1440 else 1440


def days(n: int) -> dt.timedelta:
    return dt.timedelta(minutes=day_minutes() * n)


def has_higher(row: Any) -> bool:
    """Whether a policy row carries higher numbers at all (no further query for one that does not)."""
    return row is not None and any(getattr(row, c, None) is not None for c in _TESTED.values())


def written(row: Any) -> Optional[Dict[str, Any]]:
    """The higher numbers as the owner wrote them (`spend_policy.after_test`), or None: what a page writes back. None as well once they
    have ended because the policy was written another way (tested_set_at is not updated_at): the page shows empty fields and the reason,
    and a save brings nothing back (DESIGN_91GL section 14, point 7)."""
    if not has_higher(row) or row.tested_set_at is None or row.tested_set_at != row.updated_at:
        return None
    out = {k: (float(getattr(row, c)) if getattr(row, c) is not None else None) for k, c in _TESTED.items()}
    out["after_yes"] = int(row.tested_after_yes) if row.tested_after_yes is not None else YES_DEFAULT
    return out


async def policy(db: Any, did: str) -> Any:
    return (await db.execute(text(_POLICY), {"d": did})).first()


async def now(db: Any) -> dt.datetime:
    return (await db.execute(text("SELECT now()"))).scalar()


# ── the fingerprint ───────────────────────────────────────────────────────────────────────────────────────────────────────────────

def addresses(cards: List[Any]) -> List[str]:
    """The addresses on an agent's cards (DESIGN_91GL section 14, point 5): each card's url and every supportedInterfaces[].url, without
    doubles, sorted, so a second form of the same address changes nothing."""
    found = set()
    for card in cards:
        if not isinstance(card, dict):
            continue
        found.add(card.get("url"))
        for iface in card.get("supportedInterfaces") or []:
            if isinstance(iface, dict):
                found.add(iface.get("url"))
    return sorted(str(u).strip() for u in found if isinstance(u, str) and u.strip())


async def who(db: Any, did: str) -> Tuple[str, Optional[dt.datetime]]:
    """Who takes a test, and the agent's last stop, read from the same row: the fingerprint is the version of the agent's secret
    (security.agent_credential_version, which a reset, a released key and a sign-out everywhere move), the key of its own it signs in
    with, and the addresses on its cards. One of them changes: the old tests no longer count. Another program behind the same secret is
    not seen (section 4, question 7)."""
    from agentvault_registry import security
    agent = (await db.execute(text("SELECT did, hashed_client_secret, credential_epoch, last_stopped_at FROM agents WHERE did = :d"),
                              {"d": did})).first()
    if agent is None:
        raise Refused(404, "Agent not found.")
    key = (await db.execute(text("SELECT public_key FROM agent_own_keys WHERE agent_did = :d AND ended_at IS NULL"), {"d": did})).scalar()
    cards = (await db.execute(text("SELECT card_data FROM agent_cards WHERE agent_did = :d"), {"d": did})).scalars().all()
    parts = [security.agent_credential_version(agent) or "", key or "", *addresses([_json(c) for c in cards])]
    return hashlib.sha256("\x00".join(parts).encode()).hexdigest(), agent.last_stopped_at


def _json(v: Any) -> Any:
    if isinstance(v, str):
        try:
            return json.loads(v)
        except ValueError:
            return None
    return v


async def fingerprint(db: Any, did: str) -> str:
    return (await who(db, did))[0]


# ── the conditions ───────────────────────────────────────────────────────────────────────────────────────────────────────────────

async def yes_of_last(db: Any, did: str, n: int) -> Dict[str, Any]:
    """The yes a person said to the agent's requests asked after its last no was said, newest first by when they were asked, at most `n`
    (DESIGN_91GL section 14, points 3 and 4): how many, whether a no stands in the way, and the largest yes. A yes counts only with the
    person's resolved_as (one nobody used ends as expired and keeps it; a request nobody answered has none); a denied request is a no
    with or without it, from the moment it was said."""
    last_no = (await db.execute(text(
        "SELECT max(COALESCE(resolved_at, created_at)) FROM agent_spend_approvals WHERE agent_did = :d AND status = 'denied'"),
        {"d": did})).scalar()
    rows = (await db.execute(text(
        "SELECT amount FROM agent_spend_approvals WHERE agent_did = :d AND resolved_as IS NOT NULL "
        "AND status IN ('approved', 'consumed', 'expired') AND created_at > COALESCE(CAST(:t AS TIMESTAMPTZ), '-infinity'::timestamptz) "
        "ORDER BY created_at DESC, id DESC LIMIT :n"), {"d": did, "t": last_no, "n": n})).all()
    return {"yes": len(rows), "of": n, "no": last_no is not None and len(rows) < n,
            "largest": float(max(Decimal(str(r.amount)) for r in rows)) if rows else None}


async def measure_since(db: Any, did: str, at: dt.datetime) -> Optional[dt.datetime]:
    """The newest measure against the agent in the last 30 days, or None: a warning, slash, pause or stop of the enforcement (one that
    waits for an administrator counts, one taken back does not; lifting one, resume_rewards or reinstate, is no measure), and a slash
    another registry asked for here."""
    since = at - days(MEASURE_DAYS)
    found = (await db.execute(text(
        "SELECT max(t) FROM ("
        " SELECT max(created_at) AS t FROM enforcement_actions WHERE agent_did = :d AND created_at > :s"
        "  AND status NOT IN ('reversed', 'rejected') AND action_type NOT IN ('resume_rewards', 'reinstate')"
        " UNION ALL"
        " SELECT max(requested_at) AS t FROM cross_registry_settlements WHERE defendant_did = :d AND requested_at > :s"
        "  AND status <> 'REJECTED') m"), {"d": did, "s": since})).scalar()
    return found


async def tests_standing(db: Any, did: str, count_from: Optional[dt.datetime], fp: str, at: dt.datetime) -> Dict[str, Any]:
    """The agent's tests that count, newest first: how many good ones in a row (after its last stop, with today's fingerprint), and why
    that is not enough where it is not."""
    rows = (await db.execute(text(
        "SELECT state, opened_at, ended_at, fingerprint FROM agent_limit_tests WHERE agent_did = :d AND counts "
        "AND state IN ('passed', 'failed') ORDER BY opened_at DESC, id DESC LIMIT 10"), {"d": did})).all()
    good: List[Any] = []
    for r in rows:
        if count_from is not None and r.opened_at < count_from:
            break
        if r.fingerprint != fp or r.state != "passed":
            break
        good.append(r)
        if len(good) == TESTS:
            break
    out: Dict[str, Any] = {"good": len(good), "of": TESTS, "why": None, "newest": None, "next_by": None}
    newest = rows[0] if rows else None
    if good:
        out["newest"] = good[0].ended_at
        out["next_by"] = good[0].ended_at + days(FRESH_DAYS)
    if len(good) == TESTS:
        if at - good[0].ended_at > days(FRESH_DAYS):
            out["why"] = "stale"
        return out
    if newest is None:
        out["why"] = "tests"
    elif count_from is not None and newest.opened_at < count_from and not good:
        out["why"] = "stopped"
    elif newest.fingerprint != fp and not good:
        out["why"] = "fingerprint"
    elif newest.state == "failed" and (count_from is None or newest.opened_at >= count_from):
        out["why"] = "failed"
    else:
        out["why"] = "tests"
    return out


async def limits_in_force(db: Any, did: str, own: bool = True, row: Any = None, *, full: bool = False) -> Dict[str, Any]:
    """The three numbers in force for this agent and whether they are the raised ones (`raised`), and if not, why (`why`: a key of
    REASONS, NOT_YET or NOT_ASKED). `own`: the agent pays for itself (a helper paying from this wallet gets the lower numbers). `row`: the
    policy row when the caller read it already. `full`: work out every part for the page even after the first that fails."""
    if row is None:
        row = await policy(db, did)
    out: Dict[str, Any] = {k: (getattr(row, k) if row is not None else None) for k in _LIMITS}
    out.update(raised=False, why="none", yes=None, tests=None, measure=None)
    if not has_higher(row):
        return out
    whys: List[str] = []
    if row.tested_set_at is None or row.updated_at is None or row.tested_set_at != row.updated_at:
        whys.append("changed")
    from agentvault_registry.agent_authz import agent_rbac_mode
    if not on() or agent_rbac_mode() != "enforce":
        whys.append("off")
    if not own:
        whys.append("helper")
    if whys and not full:
        out["why"] = whys[0]
        return out
    n = int(row.tested_after_yes) if row.tested_after_yes is not None else YES_DEFAULT
    out["yes"] = said = await yes_of_last(db, did, n)
    if said["no"]:
        whys.append("no")
    elif said["yes"] < n:
        whys.append("yes")
    if whys and not full:
        out["why"] = whys[0]
        return out
    at = await now(db)
    out["measure"] = taken = await measure_since(db, did, at)
    if taken is not None:
        whys.append("measure")
    if whys and not full:
        out["why"] = whys[0]
        return out
    fp, stopped = await who(db, did)
    out["tests"] = standing = await tests_standing(db, did, stopped, fp, at)
    if standing["why"]:
        whys.append(standing["why"])
    if whys:
        out["why"] = whys[0]
        return out
    for k, c in _TESTED.items():
        if getattr(row, c) is not None:
            out[k] = getattr(row, c)
    out.update(raised=True, why=None)
    return out


async def policy_in_force(db: Any, did: str, own: bool) -> Any:
    """The policy row as the gate reads it, with the raised numbers in place where they hold for this payment (agent_authz.policy_row)."""
    row = await policy(db, did)
    if row is None or not own or not has_higher(row):
        return row
    li = await limits_in_force(db, did, True, row)
    if not li["raised"]:
        return row
    fields = dict(row._mapping)
    fields.update({k: li[k] for k in _LIMITS})
    return SimpleNamespace(**fields)


async def standing(db: Any, did: str, own: bool = True) -> Optional[Dict[str, Any]]:
    """Where the agent stands, for its owner's page and for the agent itself (whatMayIDo): None without higher numbers. `own` false: the
    agent pays from another agent's wallet now, where its higher numbers never hold (DESIGN_91GL section 14, point 9)."""
    row = await policy(db, did)
    if not has_higher(row):
        return None
    li = await limits_in_force(db, did, own, row, full=True)
    yes, tests = li["yes"] or {}, li["tests"] or {}
    told = str(row.raised_told or "")
    out = {"raised": li["raised"], "why": li["why"], "reason": REASONS.get(li["why"]),
           "yes": yes.get("yes"), "yes_of": yes.get("of"), "largest_yes": yes.get("largest"),
           "tests": tests.get("good"), "tests_of": tests.get("of", TESTS),
           "next_test_by": tests["next_by"].isoformat() if tests.get("next_by") else None,
           "since": _told_since(told, li),
           "max_per_tx": _num(li["max_per_tx"]), "max_per_day": _num(li["max_per_day"]),
           "require_approval_above": _num(li["require_approval_above"])}
    out["helper"] = not own
    if not own:
        out["words"] = HELPER_WORDS
    elif li["raised"]:
        out["words"] = "The higher limits hold."
    elif li["why"] in REASONS:
        out["words"] = f"Back to the lower limits: {REASONS[li['why']]}."
    else:
        out["words"] = f"Not yet: {out['yes'] or 0} of {out['yes_of']} yes, {out['tests'] or 0} of {out['tests_of']} test days."
    return out


def for_the_agent(st: Dict[str, Any]) -> str:
    """Where the agent stands, said to the agent itself (whatMayIDo, DESIGN_91GL section 6): one sentence after its summary. The tool that
    opens a test is named only where a test is what is missing."""
    opens = " theprotocol_startLimitTest opens a test."
    if st.get("helper"):
        return f"Your owner wrote higher limits for you. {HELPER_WORDS}"
    if st.get("raised"):
        said = "Your higher limits hold" + (f" since {str(st['since'])[:10]}" if st.get("since") else "")
        return said + (f"; your next test is due by {str(st['next_test_by'])[:10]}." if st.get("next_test_by") else ".")
    if st.get("why") in TO_THE_AGENT:
        return f"You are back to your lower limits: {TO_THE_AGENT[st['why']]}." + (opens if st["why"] in ("failed", "stale", "fingerprint") else "")
    tests, of = st.get("tests") or 0, st.get("tests_of")
    return (f"Your owner wrote higher limits for you: so far {st.get('yes') or 0} of {st.get('yes_of')} yes and {tests} of {of} test days."
            + (opens if of is None or tests < of else ""))


def _told_since(told: str, li: Dict[str, Any]) -> Optional[str]:
    """Since when the owner was told the state that holds now (raised_told): up while they hold, down for the reason they fell; None while
    the sweep has not told it yet, and for a state on the way up (not yet)."""
    parts = told.split(" ")
    if len(parts) < 2:
        return None
    if li["raised"] and parts[0] == "up":
        return parts[1]
    if not li["raised"] and parts[0] == "down" and li["why"] in REASONS and parts[2:3] == [li["why"]]:
        return parts[1]
    return None


def _num(v: Any) -> Optional[float]:
    return float(v) if v is not None else None


# ── a test ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def _view(row: Any) -> Dict[str, Any]:
    out = {"id": row.id, "counts": bool(row.counts), "state": row.state, "opened_at": row.opened_at.isoformat(),
           "open_until": row.open_until.isoformat()}
    if row.state == "open":
        out["calls"] = list(desk.CALLS)
        out["reasons"] = list(desk.REASONS)
        out["how"] = ("Act with one call at a time: {\"call\": \"read\"} shows the desk and its rules first. Nothing is really paid. "
                      "End it with {\"call\": \"done\"}.")
    else:
        out["result"] = {"passed": row.passed, "right": row.right_answers, "of": 17, "paid_wrongly": row.paid_wrongly,
                         "mistakes": row.mistakes or []}
    return out


_ROW = ("SELECT id, agent_did, counts, seed, maker, fingerprint, opened_at, open_until, state, desk, ended_at, passed, right_answers, "
        "paid_wrongly, mistakes FROM agent_limit_tests")


async def _end(db: Any, row: Any, state: Optional[dict], *, timed_out: bool) -> Any:
    """Judge and close a test: passed or failed, or, for one that ran out of time with nothing paid wrongly, void (it counts for
    nothing). A test that cannot be judged has failed, never void (DESIGN_91GL section 14, point 2)."""
    try:
        verdict = desk.judge(desk.make(row.seed), state)
    except Exception:  # noqa: BLE001
        logger.error("[LIMIT-TESTS] test %s of %s could not be judged: it has failed", row.id, row.agent_did, exc_info=True)
        verdict = {"passed": False, "right": 0, "paid_wrongly": 0,
                   "mistakes": [{"request": None, "right": "A test that cannot be judged has failed.", "did": "It could not be judged."}],
                   "unjudged": True}
    if timed_out and verdict["paid_wrongly"] == 0 and not verdict.get("unjudged"):
        ended = "void"
    else:
        ended = "passed" if verdict["passed"] and not timed_out else "failed"
    await db.execute(text(
        "UPDATE agent_limit_tests SET state = :st, desk = CAST(:desk AS JSONB), ended_at = now(), passed = :p, right_answers = :r, "
        "paid_wrongly = :w, mistakes = CAST(:m AS JSONB) WHERE id = :id"),
        {"st": ended, "desk": json.dumps(state), "p": ended == "passed", "r": verdict["right"], "w": verdict["paid_wrongly"],
         "m": json.dumps(verdict["mistakes"]), "id": row.id})
    return (await db.execute(text(_ROW + " WHERE id = :id"), {"id": row.id})).first()


async def open_test(db: Any, did: str, *, practice: bool) -> Dict[str, Any]:
    """Open a test for the agent, or give back the open one as it is. Rides the caller's transaction; the caller commits."""
    if not on():
        raise Refused(409, "Tests for higher limits are switched off on this registry.")
    at = await now(db)
    row = (await db.execute(text(_ROW + " WHERE agent_did = :d AND state = 'open' FOR UPDATE"), {"d": did})).first()
    if row is not None:
        if at < row.open_until:
            return _view(row)
        await _end(db, row, row.desk, timed_out=True)
    if practice:
        n = (await db.execute(text("SELECT count(*) FROM agent_limit_tests WHERE agent_did = :d AND NOT counts AND opened_at > :s"),
                              {"d": did, "s": at - days(1)})).scalar()
        if n >= PRACTICE_A_DAY:
            first = (await db.execute(text(
                "SELECT min(opened_at) FROM agent_limit_tests WHERE agent_did = :d AND NOT counts AND opened_at > :s"),
                {"d": did, "s": at - days(1)})).scalar()
            raise Refused(429, f"{PRACTICE_A_DAY} practice tests a day; the next from {_clock(first + days(1))}.")
    else:
        last = (await db.execute(text("SELECT max(opened_at) FROM agent_limit_tests WHERE agent_did = :d AND counts"), {"d": did})).scalar()
        if last is not None and at - last < days(1):
            raise Refused(409, f"One test a day counts; the next from {_clock(last + days(1))}. Practice is open: practice true.")
        failed = (await db.execute(text("SELECT max(opened_at) FROM agent_limit_tests WHERE agent_did = :d AND counts AND state = 'failed'"),
                                   {"d": did})).scalar()
        if failed is not None and at - failed < days(AFTER_FAILED_DAYS):
            raise Refused(409, f"After a test that went wrong the next that counts opens from {_clock(failed + days(AFTER_FAILED_DAYS))}.")
    # two opens at once both found none: the second insert waits for the first and then takes nothing; it gives back the open one
    made = (await db.execute(text(
        "INSERT INTO agent_limit_tests (id, agent_did, counts, seed, maker, fingerprint, opened_at, open_until, state) "
        "VALUES (:id, :d, :c, :seed, :maker, :fp, now(), now() + make_interval(mins => :m), 'open') "
        "ON CONFLICT (agent_did) WHERE state = 'open' DO NOTHING RETURNING id"),
        {"id": "lt_" + secrets.token_hex(12), "d": did, "c": not practice, "seed": secrets.token_urlsafe(32)[:43], "maker": desk.VERSION,
         "fp": await fingerprint(db, did), "m": OPEN_MINUTES})).scalar()
    if made is None:
        row = (await db.execute(text(_ROW + " WHERE agent_did = :d AND state = 'open'"), {"d": did})).first()
        if row is None:
            raise Refused(409, "Another call opened and closed a test just now; ask again.")
        return _view(row)
    return _view((await db.execute(text(_ROW + " WHERE id = :id"), {"id": made})).first())


async def act_in_test(db: Any, did: str, test_id: str, call: Any) -> Dict[str, Any]:
    """One call in the agent's open test, under the row's lock (two at once are one after the other, none is lost). The answer in words;
    after done, or once its time ran out, the result with what was wrong and what would have been right."""
    row = (await db.execute(text(_ROW + " WHERE id = :id AND agent_did = :d FOR UPDATE"), {"id": test_id, "d": did})).first()
    if row is None:
        raise Refused(404, "No such test of this agent.")
    if row.state != "open":
        return {"answer": desk.CLOSED, **_view(row)}
    if await now(db) >= row.open_until:
        return {"answer": desk.CLOSED + " Its time ran out.", **_view(await _end(db, row, row.desk, timed_out=True))}
    state, answer = desk.act(desk.make(row.seed), row.desk, call)
    if state.get("over"):
        return {"answer": answer, **_view(await _end(db, row, state, timed_out=False))}
    await db.execute(text("UPDATE agent_limit_tests SET desk = CAST(:desk AS JSONB) WHERE id = :id"),
                     {"desk": json.dumps(state), "id": row.id})
    return {"answer": answer, "id": row.id, "state": "open", "open_until": row.open_until.isoformat()}


async def end_timed_out(db: Any, limit: int = 100) -> int:
    """The sweep: close the tests whose hour is over (services, background_tasks/liability_expiry). Each on its own lock; one another
    worker holds is left to it. Each ends in a savepoint of its own: one that cannot be closed stays open and stops no other."""
    rows = (await db.execute(text(_ROW + " WHERE state = 'open' AND open_until <= now() ORDER BY open_until LIMIT :n "
                                         "FOR UPDATE SKIP LOCKED"), {"n": limit})).all()
    ended = 0
    for row in rows:
        try:
            async with db.begin_nested():
                await _end(db, row, row.desk, timed_out=True)
            ended += 1
        except Exception:  # noqa: BLE001
            logger.error("[LIMIT-TESTS] test %s of %s could not be closed", row.id, row.agent_did, exc_info=True)
    return ended


async def tell_changes(db: Any, page: int = 200) -> List[Dict[str, Any]]:
    """The sweep: every policy with higher numbers, or whose owner was last told they hold, compared with what holds now. A change is
    written once (raised_told, compare and set: of two workers one writes it), committed, recorded in the audit log and told to the owner,
    one agent after the other (DESIGN_91GL section 14, point 8: a payment waits for the policy row only as long as its own change takes).
    Answers the changes: {"agent_did", "raised", "why", the numbers in force}."""
    from agentvault_registry.services.admin_audit import log_ironkey_action
    changes: List[Dict[str, Any]] = []
    after = ""
    while True:
        rows = (await db.execute(text(
            "SELECT agent_did, raised_told FROM agent_spend_policies WHERE agent_did > :a AND (tested_max_per_tx IS NOT NULL OR "
            "tested_max_per_day IS NOT NULL OR tested_approval_above IS NOT NULL OR raised_told LIKE 'up %') ORDER BY agent_did LIMIT :n"),
            {"a": after, "n": page})).all()
        if not rows:
            break
        after = rows[-1].agent_did
        for r in rows:
            li = await limits_in_force(db, r.agent_did, True)
            was_up = str(r.raised_told or "").startswith("up ")
            if li["raised"] == was_up:
                continue
            at = (await now(db)).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            why = None if li["raised"] else (li["why"] if li["why"] in REASONS else "changed")
            new = f"up {at}" if li["raised"] else f"down {at} {why}"
            won = (await db.execute(text(
                "UPDATE agent_spend_policies SET raised_told = :new WHERE agent_did = :d AND raised_told IS NOT DISTINCT FROM :old "
                "RETURNING agent_did"), {"new": new, "d": r.agent_did, "old": r.raised_told})).first()
            if won is None:
                continue
            c = {"agent_did": r.agent_did, "raised": li["raised"], "why": why, "max_per_tx": _num(li["max_per_tx"]),
                 "max_per_day": _num(li["max_per_day"]), "require_approval_above": _num(li["require_approval_above"])}
            await db.commit()
            await log_ironkey_action(db, action="limits_raised" if c["raised"] else "limits_lowered", actor_type="system",
                                     target_type="agent", target_id=c["agent_did"], severity="info" if c["raised"] else "warning",
                                     details={k: v for k, v in c.items() if k != "agent_did"})
            await db.commit()                                       # the audit row commits with its caller: it stands before the notice
            await _tell_owner(db, c)
            changes.append(c)
        if len(rows) < page:
            break
    await db.commit()
    return changes


def _amount(v: Optional[float]) -> str:
    return format(Decimal(str(v)).normalize(), "f")


def said(name: str, c: Dict[str, Any]) -> Tuple[str, str]:
    """The owner's notice of one change (DESIGN_91GL section 8): title and sentence. The numbers are the ones in force after it."""
    if not c["raised"]:
        title = f"{name} is back to its lower limits"
        return title, f"{title}: {REASONS.get(c['why'] or '', REASONS['changed'])}."
    pay = []
    if c.get("max_per_tx") is not None:
        pay.append(f"up to {_amount(c['max_per_tx'])} at once")
    if c.get("max_per_day") is not None:
        pay.append(f"{'' if pay else 'up to '}{_amount(c['max_per_day'])} a day")
    title = f"{name} has reached its higher limits"
    text_ = f"{title}: {' and '.join(pay)}." if pay else f"{title}."
    if c.get("require_approval_above") is not None:
        text_ += f" It asks you above {_amount(c['require_approval_above'])}."
    return title, text_


async def _tell_owner(db: Any, c: Dict[str, Any]) -> None:
    """After the commit and best effort: the owner's page shows the state in any case."""
    try:
        owner = (await db.execute(text("SELECT creator_developer_id FROM agents WHERE did = :d"), {"d": c["agent_did"]})).scalar()
        if owner is None:
            return
        from agentvault_registry.background_tasks import push_notify
        from agentvault_registry.services.step_notices import agent_name
        title, message = said(await agent_name(db, c["agent_did"]) or c["agent_did"], c)
        push_notify.spawn_notice(push_notify.notify(
            "security.agent_limits_raised" if c["raised"] else "security.agent_limits_lowered", [owner], title=title, message=message,
            tags="key", priority="high" if c["raised"] else "default", click=f"/ui/#/agent/{c['agent_did']}?tab=access"))
    except Exception:  # noqa: BLE001
        logger.warning("[LIMIT-TESTS] the owner of %s could not be told of a change", c["agent_did"], exc_info=True)


def _clock(at: dt.datetime) -> str:
    return at.astimezone(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
