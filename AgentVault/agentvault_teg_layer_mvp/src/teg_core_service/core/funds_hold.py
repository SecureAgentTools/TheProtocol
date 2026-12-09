"""V0682 82-FH: the funds hold on this TEG. While an account is held, its units do not leave it.

A hold is a row of teg_funds_holds: the agent, an amount (empty means the whole account), the source (admin, claim,
alarm, regulator), the mode it was placed in, when it ends, and its release. The registry places, renews, releases and
escalates holds through the admin routes of api/v1/endpoints_funds_hold (this frame's own identity only) and keeps the
act behind each one: who, why, the presence proof and the statement of reasons sent to the owner. Nothing here moves a
unit, and nothing that clears a suspension reads or writes these tables.

TWO LAYERS
  - At the routes. Every route that takes a named agent's units elsewhere (core/suspension's CHECKED and EXEMPT) is in
    CHECKED or CORRECTIONS below. A CHECKED route asks this module before anything moves and answers 423
    agent_funds_held with the hold's public id. The drain into the treasury (the slash's and the account deletion's,
    admin/treasury/receive) passes a hold only with an escalation id the registry recorded on that hold first, for the
    one slash the drain names (V0683 83-FE: an escalation recorded for another slash, or for none, lets nothing pass).
    The reverse of a credit whose sender was refunded at home (cross-teg/reverse-async) is a correction: it carries the
    pass mark and is never refused.
  - At the balance row. A database check (the backstop) on agent_teg_profiles refuses an update that takes units out of
    a held account's liquid balance to somewhere else, below what its holds cover, unless the transaction carries the
    pass mark (the setting teg.funds_hold_pass): 'correction', or 'esc:<id>', which is counted against that escalation's
    maximum in the same transaction. A refusal there means a route forgot its check, so it is logged and counted
    (teg_funds_hold_backstop_refusals_total). Moves inside the account pass: into its own lock, out of a lock, and the
    finish of a cross-TEG reservation made before the hold. Money arriving lands and stays held.

WHAT IS HELD: the sum of the active holds' stated amounts, compared with the liquid balance after the debit; any
whole-account hold makes it the whole account. What is REFUSED is the same reckoning over the holds placed in enforce
only (V0683 83-FE): a hold placed in shadow beside one placed in enforce is only noted, its own scope never enforced. A
hold is active until it is released. Its end is the registry's expiry worker's job: a read never ends a hold.

MODES (TEG_FUNDS_HOLD_MODE, read only from the environment): off (the default) | shadow | enforce. Any other value is
served as shadow and said loudly.
  off      no read on any route, the backstop is not installed (it is dropped at boot), placing and escalating are
           refused. Releasing and reading still answer, so a hold placed before a rollback can still be ended.
  shadow   holds are recorded. Both layers log and count what enforce would refuse and refuse nothing; the backstop
           writes each such update to teg_funds_hold_backstop.
  enforce  a hold placed in enforce refuses at both layers.
A hold keeps the mode it was placed in, the lower of the registry's and this TEG's: a hold placed in shadow never
refuses, so switching to enforce never restricts an owner who was never told of the hold.
"""
from __future__ import annotations

import logging
import os
import re
import secrets
import time
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from decimal import Decimal
from typing import Dict, Optional, Tuple

from .suspension import CHECKED as _DEBIT_CHECKED, EXEMPT as _DEBIT_EXEMPT, Route

logger = logging.getLogger(__name__)

ENV = "TEG_FUNDS_HOLD_MODE"
MODES = ("off", "shadow", "enforce")
SOURCES = ("admin", "claim", "alarm", "regulator")
CODE = "agent_funds_held"
UNREADABLE_CODE = "agent_funds_hold_unreadable"
OFF_CODE = "funds_hold_off"
PASS_GUC = "teg.funds_hold_pass"
CORRECTION = "correction"
ESC_PREFIX = "esc:"
ID_PATTERN = r"^[A-Za-z0-9_.:-]{8,64}$"
BACKSTOP_SQLSTATE = "TF423"
TRIGGER = "trg_teg_funds_hold_guard"
FUNCTION = "teg_funds_hold_guard"
MAX_HOLD_DAYS = 31          # a hold ends unless renewed; the registry's own ceilings are shorter (D3)
_DDL_LOCK = 0x46484C44      # one advisory lock for the boot DDL that every worker runs
_LOG_EVERY_S = 60.0

# ----------------------------------------------------------------------------------------------------- the routes
ESCALATED: Dict[Route, str] = {
    ("POST", "/api/v1/admin/treasury/receive"):
        "the slash's and the account deletion's drain: a held source passes only with an escalation id recorded on "
        "its hold (the account deletion waits for the release)",
}
CORRECTIONS: Dict[Route, str] = {
    ("POST", "/api/v1/cross-teg/reverse-async"):
        "the correction of a credit whose sender was refunded at home: refusing it would leave the units in two "
        "places, so it carries the pass mark and is never refused",
}
CHECKED: Dict[Route, str] = {**_DEBIT_CHECKED, **ESCALATED}
# Every route of core/suspension's CHECKED and EXEMPT (the routes that take a named agent's units elsewhere) is here,
# in CHECKED or in CORRECTIONS; tests/test_funds_hold_census_v0682.py holds the two lists equal.
DEBIT_ROUTES = frozenset(_DEBIT_CHECKED) | frozenset(_DEBIT_EXEMPT)


# ----------------------------------------------------------------------------------------------------- the switch
def resolve_mode(raw: Optional[str]) -> str:
    m = (raw or "off").strip().lower()
    if m not in MODES:
        logger.error("[FUNDS-HOLD] %s=%r is not one of %s; serving as shadow", ENV, m[:40], MODES)
        return "shadow"
    return m


def mode() -> str:
    return resolve_mode(os.environ.get(ENV))


def stored_mode(requested: str, own: str) -> str:
    """The mode a new hold keeps: enforce only when the registry asks for enforce and this TEG enforces."""
    return "enforce" if requested == "enforce" and own == "enforce" else "shadow"


def new_hold_id() -> str:
    return "fh_" + secrets.token_hex(12)


def valid_id(value: Optional[str]) -> bool:
    return bool(value) and re.match(ID_PATTERN, value) is not None


def escalation_mark(escalation_id: str) -> str:
    return ESC_PREFIX + escalation_id


# ----------------------------------------------------------------------------------------------------- the rule
@dataclass(frozen=True)
class Held:
    """An account's active holds, oldest first: (hold_id, stated amount or None for the whole account, mode)."""
    holds: Tuple[Tuple[str, Optional[Decimal], str], ...]

    @property
    def whole(self) -> bool:
        return any(amount is None for _, amount, _ in self.holds)

    @property
    def amount(self) -> Decimal:
        return sum((amount for _, amount, _ in self.holds if amount is not None), Decimal("0"))

    @property
    def enforced(self) -> bool:
        return any(m == "enforce" for _, _, m in self.holds)

    @property
    def enforced_scope(self) -> Optional["Held"]:
        """V0683 83-FE: the holds placed in enforce, the only ones whose scope is refused; None when there are none."""
        holds = tuple(h for h in self.holds if h[2] == "enforce")
        return Held(holds) if holds else None

    @property
    def needs_liquid(self) -> bool:
        """Whether a decision on this account reads its liquid balance: unless every scope that decides is the whole
        account (all holds, and the enforced ones)."""
        scope = self.enforced_scope
        return not (self.whole and (scope is None or scope.whole))

    @property
    def ids(self) -> Tuple[str, ...]:
        return tuple(h for h, _, _ in self.holds)

    @property
    def public_id(self) -> str:
        """The hold a refusal names: the oldest one that refuses, else the oldest."""
        return next((h for h, _, m in self.holds if m == "enforce"), self.holds[0][0])

    def blocks(self, liquid_after: Optional[Decimal]) -> bool:
        """Whether a debit that leaves `liquid_after` in the liquid balance takes held units."""
        if self.whole:
            return True
        return liquid_after is None or liquid_after < self.amount


def decide(own_mode: str, held: Optional[Held], liquid_after: Optional[Decimal]) -> str:
    """pass | would_refuse (shadow, or a hold placed in shadow) | refuse.

    V0683 83-FE: what is refused is the scope of the holds placed in enforce alone; the rest of what all the holds cover
    is would_refuse (a whole-account hold placed in shadow beside an enforced one of a stated amount refuses only below
    that amount)."""
    if own_mode == "off" or held is None or not held.blocks(liquid_after):
        return "pass"
    scope = held.enforced_scope
    if own_mode == "enforce" and scope is not None and scope.blocks(liquid_after):
        return "refuse"
    return "would_refuse"


# ----------------------------------------------------------------------------------------------------- the reads
ACTIVE_SQL = ("SELECT hold_id, amount, mode FROM teg_funds_holds "
              "WHERE agent_id = :a AND released_at IS NULL ORDER BY placed_at, hold_id")
LIQUID_SQL = "SELECT token_balance FROM agent_teg_profiles WHERE agent_id = :a"
ESCALATION_SQL = ("SELECT e.hold_id, e.agent_id, e.max_amount, e.used_amount, (h.released_at IS NULL) AS hold_active, "
                  "e.slash_ref, h.mode FROM teg_funds_hold_escalations e "
                  "JOIN teg_funds_holds h ON h.hold_id = e.hold_id WHERE e.escalation_id = :e")


def _held(rows) -> Optional[Held]:
    holds = tuple((str(r[0]), None if r[1] is None else Decimal(str(r[1])), str(r[2])) for r in rows)
    return Held(holds) if holds else None


def _after(liquid, debit) -> Decimal:
    if callable(debit):   # a debit that costs a read (a fee from the settings) is read only for a stated-amount hold
        debit = debit()
    return Decimal(str(liquid if liquid is not None else 0)) - Decimal(str(debit or 0))


def holds_of(db, agent_id: str) -> Optional[Held]:
    """The agent's active holds, read in `db` (a sync session); None when it is not held. Raises when it cannot read."""
    from sqlalchemy import text
    return _held(db.execute(text(ACTIVE_SQL), {"a": agent_id}).fetchall())


async def holds_of_async(session, agent_id: str) -> Optional[Held]:
    from sqlalchemy import text
    return _held((await session.execute(text(ACTIVE_SQL), {"a": agent_id})).fetchall())


def _liquid_after(db, agent_id: str, held: Optional[Held], debit) -> Optional[Decimal]:
    if held is None or not held.needs_liquid:
        return None
    from sqlalchemy import text
    return _after(db.execute(text(LIQUID_SQL), {"a": agent_id}).scalar(), debit)


async def _liquid_after_async(session, agent_id: str, held: Optional[Held], debit) -> Optional[Decimal]:
    if held is None or not held.needs_liquid:
        return None
    from sqlalchemy import text
    return _after((await session.execute(text(LIQUID_SQL), {"a": agent_id})).scalar(), debit)


@contextmanager
def reads_in_savepoint(db):
    """A check's reads in a savepoint of the caller's transaction. A read the database refuses aborts only the
    savepoint, which is rolled back, so the caller's transaction stays usable: in shadow the debit goes on in it, and a
    route that refuses can still free its idempotency key in it. (Opening the savepoint first flushes the session's
    pending writes; the routes call these checks before they write anything.)"""
    with db.begin_nested():
        yield


@asynccontextmanager
async def reads_in_savepoint_async(session):
    """reads_in_savepoint in an async session."""
    async with session.begin_nested():
        yield


# ----------------------------------------------------------------------------------------------------- counting
try:
    from prometheus_client import Counter as _C

    DECISIONS = _C(
        "teg_funds_hold_decisions_total",
        "The funds hold's decisions at the routes on a held account (refuse in enforce, would_refuse in shadow or for a "
        "hold placed in shadow, escalated when an escalation id let the drain pass, unreadable when it could not read)",
        ["route", "decision"],
    )
    BACKSTOP_REFUSALS = _C(
        "teg_funds_hold_backstop_refusals_total",
        "Updates of a held account's balance the database check refused: a route that moves units forgot its check",
    )
except Exception:  # pragma: no cover
    DECISIONS = BACKSTOP_REFUSALS = None

_last_logged: Dict[str, float] = {}


def _count(route: str, decision: str) -> None:
    if DECISIONS is not None:
        try:
            DECISIONS.labels(route=route, decision=decision).inc()
        except Exception:  # pragma: no cover
            pass


def _note(route: str, decision: str, agent_id: str, held: Optional[Held], why: str = "") -> None:
    key = f"{decision}:{route}:{agent_id}"
    now = time.monotonic()
    if now - _last_logged.get(key, -1e9) < _LOG_EVERY_S:
        return
    _last_logged[key] = now
    word = {"refuse": "REFUSED", "would_refuse": "would refuse", "escalated": "passed by escalation"}.get(decision, decision)
    logger.warning("[FUNDS-HOLD] %s %s: %s is held (%s)%s", word, route, agent_id,
                   ",".join(held.ids) if held else "-", f": {why}" if why else "")


# ----------------------------------------------------------------------------------------------------- refusing
def refusal(agent_id: str, held: Held, route: str, why: Optional[str] = None):
    from .error_handling import ErrorCode, TEGException
    return TEGException(
        status_code=423,
        error_code=ErrorCode.BIZ_FUNDS_HELD,
        message=f"{CODE}: the account's funds are held (hold {held.public_id}); nothing was moved",
        detail=why or "A held account's units stay in it until the hold is released.",
        metadata={"agent_id": agent_id, "hold_id": held.public_id, "hold_ids": list(held.ids)},
    )


def unreadable(agent_id: str, route: str, exc: BaseException):
    from .error_handling import ErrorCode, TEGException
    logger.error(f"[FUNDS-HOLD] UNREADABLE route={route} agent={agent_id}: {type(exc).__name__}: {str(exc)[:160]}")
    return TEGException(
        status_code=503,
        error_code=ErrorCode.SYS_DATABASE_ERROR,
        message=f"{UNREADABLE_CODE}: the funds hold check could not read this account; nothing was moved. "
                "Try again shortly.",
    )


def _settle(own: str, route: str, agent_id: str, held: Optional[Held], liquid_after) -> Optional[str]:
    """None when the debit may go; the refusal's message in enforce; counts and logs what it decided."""
    decision = decide(own, held, liquid_after)
    if decision == "pass":
        return None
    _count(route, decision)
    _note(route, decision, agent_id, held)
    return refusal(agent_id, held, route).message if decision == "refuse" else None


def refuse_if_held(db, agent_id: str, route: str, debit=None) -> None:
    """Raise 423 when a debit of `debit` would take held units of `agent_id` (enforce), 503 when the check cannot read
    (enforce); count and log what enforce would refuse (shadow). Off: returns at once, reads nothing."""
    own = mode()
    if own == "off":
        return
    try:
        with reads_in_savepoint(db):
            held = holds_of(db, agent_id)
            liquid_after = _liquid_after(db, agent_id, held, debit)
    except Exception as exc:  # noqa: BLE001  fail closed in enforce
        _count(route, "unreadable")
        if own == "enforce":
            raise unreadable(agent_id, route, exc)
        return
    if _settle(own, route, agent_id, held, liquid_after) is not None:
        raise refusal(agent_id, held, route)


async def refuse_if_held_async(session, agent_id: str, route: str, debit=None) -> None:
    """refuse_if_held in an async session."""
    own = mode()
    if own == "off":
        return
    try:
        async with reads_in_savepoint_async(session):
            held = await holds_of_async(session, agent_id)
            liquid_after = await _liquid_after_async(session, agent_id, held, debit)
    except Exception as exc:  # noqa: BLE001  fail closed in enforce
        _count(route, "unreadable")
        if own == "enforce":
            raise unreadable(agent_id, route, exc)
        return
    if _settle(own, route, agent_id, held, liquid_after) is not None:
        raise refusal(agent_id, held, route)


def held_refusal(db, agent_id: str, route: str, debit=None) -> Optional[str]:
    """For a batch that fails one item instead of the request: None when the item may go, else why not."""
    own = mode()
    if own == "off":
        return None
    try:
        with reads_in_savepoint(db):
            held = holds_of(db, agent_id)
            liquid_after = _liquid_after(db, agent_id, held, debit)
    except Exception as exc:  # noqa: BLE001  fail closed in enforce
        _count(route, "unreadable")
        return unreadable(agent_id, route, exc).message if own == "enforce" else None
    return _settle(own, route, agent_id, held, liquid_after)


def escalation_refusal(esc, escalation_id: Optional[str], agent_id: str, debit, slash_ref: Optional[str]) -> Optional[str]:
    """Why the escalation named by a drain does not let it take units out of the held account, or None when it does.
    `esc` is ESCALATION_SQL's row (None when the id is recorded nowhere). V0683 83-FE: an escalation is for one named
    slash, so the drain must name the same slash; one recorded before escalations named their slash lets none take."""
    if not escalation_id:
        return "A held account's units leave it only through an escalation the registry recorded on its hold."
    if esc is None:
        return "The escalation id is not recorded on any hold."
    if str(esc[1]) != agent_id:
        return "The escalation id belongs to another account's hold."
    if not esc[4]:
        return "The escalation's hold is released."
    if str(esc[6]) != "enforce":
        # V0683 83-FE: a hold placed in shadow holds nothing back, so its escalation lets nothing past the other holds
        return "The escalation's hold was placed in shadow: its escalation lets no units leave the account."
    if not esc[5]:
        return "The escalation names no slash: a person escalates the hold again for the slash that is to take units."
    if not slash_ref:
        return "The drain names no slash: an escalation lets only the slash it was recorded for take units."
    if str(esc[5]) != slash_ref:
        return "The escalation was recorded for another slash."
    if Decimal(str(esc[3])) + Decimal(str(debit)) > Decimal(str(esc[2])):
        return f"The escalation allows {Decimal(str(esc[2])) - Decimal(str(esc[3]))} more."
    return None


def needs_escalation(own_mode: str, held: Held, liquid_after: Optional[Decimal]) -> bool:
    """Whether a drain of a held account needs (and spends) an escalation: on an enforcing TEG when the holds placed in
    enforce cover the debit; in shadow whenever a hold does (the trial reckons as enforce would)."""
    if own_mode != "enforce":
        return True
    scope = held.enforced_scope
    return scope is not None and scope.blocks(liquid_after)


def check_drain(db, agent_id: str, route: str, debit, escalation_id: Optional[str],
                slash_ref: Optional[str] = None) -> Optional[str]:
    """The drain into the treasury. Returns the pass mark the debit's own transaction must carry (an escalation the
    registry recorded on the hold for the slash this drain names, counted there against its maximum), or None when the
    account is not held or keeps enough. Raises 423 when the hold refuses the debit (enforce) and 503 when the check
    cannot read (enforce)."""
    own = mode()
    if own == "off":
        return None
    try:
        with reads_in_savepoint(db):
            held = holds_of(db, agent_id)
            liquid_after = _liquid_after(db, agent_id, held, debit)
            esc, rest, rest_after = None, None, None
            if held is not None and held.blocks(liquid_after) and escalation_id:
                from sqlalchemy import text
                esc = db.execute(text(ESCALATION_SQL), {"e": escalation_id}).fetchone()
                if esc is not None:
                    # V0683 83-FE: the holds besides the escalation's own, which it does not lift; they may need the
                    # liquid balance even when all the holds together (one of them the whole account) do not
                    rest = Held(tuple(h for h in held.holds if h[0] != str(esc[0])))
                    rest_after = _liquid_after(db, agent_id, rest, debit) if rest.holds else None
    except Exception as exc:  # noqa: BLE001  fail closed in enforce
        _count(route, "unreadable")
        if own == "enforce":
            raise unreadable(agent_id, route, exc)
        return None
    if held is None or not held.blocks(liquid_after):
        return None
    if not needs_escalation(own, held, liquid_after):
        # V0683 83-FE: on an enforcing TEG only holds placed in shadow cover this debit: noted, never refused, and no
        # escalation is spent on it (the database check reckons the same way)
        _count(route, "would_refuse")
        _note(route, "would_refuse", agent_id, held, "covered only by holds placed in shadow")
        return None
    why = escalation_refusal(esc, escalation_id, agent_id, debit, slash_ref)
    if why is None and rest is not None and rest.holds and rest.blocks(rest_after) and \
            needs_escalation(own, rest, rest_after):
        # V0683 83-FE: an escalation lifts its own hold only; the other holds still cover what they cover
        others = rest.enforced_scope.ids if own == "enforce" else rest.ids
        why = f"Another hold covers what this drain takes ({', '.join(others)}): an escalation lifts its own hold only."
    if why is None:
        _count(route, "escalated")
        _note(route, "escalated", agent_id, held, f"escalation {escalation_id} for {slash_ref}")
        return escalation_mark(escalation_id)
    decision = decide(own, held, liquid_after)
    _count(route, decision)
    _note(route, decision, agent_id, held, why)
    if decision == "refuse":
        raise refusal(agent_id, held, route, why)
    return None


# ----------------------------------------------------------------------------------------------------- the backstop
FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION teg_funds_hold_guard() RETURNS trigger
LANGUAGE plpgsql AS $fh$
DECLARE
    v_mode     CONSTANT text := '__MODE__';
    v_whole    boolean;
    v_sum      numeric;
    v_enforced boolean;
    v_whole_e  boolean;
    v_sum_e    numeric;
    v_need     boolean;
    v_ids      text;
    v_mark     text;
    v_debit    numeric;
    v_o_whole  boolean;
    v_o_sum    numeric;
BEGIN
    -- V0682 82-FH (core/funds_hold): units leaving a held account's liquid balance to somewhere else. The liquid
    -- balance must fall; a fall of the locked balance with it is the finish of a reservation made earlier (a cross-TEG
    -- commit), and a sum that does not fall is a move into the account's own lock.
    IF NEW.token_balance >= OLD.token_balance THEN
        RETURN NEW;
    END IF;
    IF COALESCE(NEW.locked_balance, 0) < COALESCE(OLD.locked_balance, 0) THEN
        RETURN NEW;
    END IF;
    IF NEW.token_balance + COALESCE(NEW.locked_balance, 0) >= OLD.token_balance + COALESCE(OLD.locked_balance, 0) THEN
        RETURN NEW;
    END IF;
    -- V0683 83-FE: what is refused is the scope of the holds placed in enforce alone (v_whole_e, v_sum_e); what all
    -- the holds cover beyond it is only noted
    SELECT bool_or(h.amount IS NULL), COALESCE(sum(h.amount), 0), bool_or(h.mode = 'enforce'),
           COALESCE(bool_or(h.amount IS NULL) FILTER (WHERE h.mode = 'enforce'), false),
           COALESCE(sum(h.amount) FILTER (WHERE h.mode = 'enforce'), 0),
           string_agg(h.hold_id, ',' ORDER BY h.placed_at, h.hold_id)
      INTO v_whole, v_sum, v_enforced, v_whole_e, v_sum_e, v_ids
      FROM teg_funds_holds h
     WHERE h.agent_id = NEW.agent_id AND h.released_at IS NULL;
    IF v_ids IS NULL THEN
        RETURN NEW;
    END IF;
    IF NOT v_whole AND NEW.token_balance >= v_sum THEN
        RETURN NEW;
    END IF;
    v_debit := OLD.token_balance - NEW.token_balance;
    v_mark := COALESCE(current_setting('teg.funds_hold_pass', true), '');
    IF v_mark = 'correction' THEN
        RETURN NEW;
    END IF;
    -- enforcing: only the holds placed in enforce decide (and spend an escalation); shadow reckons every hold as enforce
    -- would (core/funds_hold.needs_escalation)
    v_need := CASE WHEN v_mode = 'enforce'
                   THEN COALESCE(v_enforced, false) AND (v_whole_e OR NEW.token_balance < v_sum_e)
                   ELSE true END;
    IF v_mark LIKE 'esc:%' AND v_need THEN
        -- V0683 83-FE: an escalation lifts its own hold only, and only a hold placed in enforce (escalation_refusal).
        -- The other holds (enforcing: those placed in enforce) still cover what they cover, read here on the balance
        -- this update leaves (the row is locked), so two drains that each read enough before either moved cannot leave
        -- less between them (core/funds_hold.check_drain's `rest`)
        SELECT COALESCE(bool_or(o.amount IS NULL), false), COALESCE(sum(o.amount), 0)
          INTO v_o_whole, v_o_sum
          FROM teg_funds_holds o
          JOIN teg_funds_hold_escalations x ON x.escalation_id = substr(v_mark, 5)
         WHERE o.agent_id = NEW.agent_id AND o.released_at IS NULL AND o.hold_id <> x.hold_id
           AND (v_mode <> 'enforce' OR o.mode = 'enforce');
        IF NOT (v_o_whole OR NEW.token_balance < v_o_sum) THEN
            UPDATE teg_funds_hold_escalations e
               SET used_amount = e.used_amount + v_debit
             WHERE e.escalation_id = substr(v_mark, 5)
               AND e.agent_id = NEW.agent_id
               AND e.used_amount + v_debit <= e.max_amount
               AND EXISTS (SELECT 1 FROM teg_funds_holds h
                            WHERE h.hold_id = e.hold_id AND h.released_at IS NULL AND h.mode = 'enforce');
            IF FOUND THEN
                RETURN NEW;
            END IF;
        END IF;
    END IF;
    IF v_mode = 'enforce' AND v_need THEN
        RAISE EXCEPTION 'teg_funds_hold_backstop: % is held (%); a debit of % from its liquid balance was refused',
            NEW.agent_id, v_ids, v_debit USING ERRCODE = 'TF423';
    END IF;
    INSERT INTO teg_funds_hold_backstop (agent_id, hold_ids, debit, entry_type, mark, decision)
    VALUES (NEW.agent_id, v_ids, v_debit, NULLIF(current_setting('teg.entry_type', true), ''), NULLIF(v_mark, ''),
            'would_refuse');
    RETURN NEW;
END
$fh$;
"""
TRIGGER_SQL = (f"CREATE TRIGGER {TRIGGER} BEFORE UPDATE OF token_balance, locked_balance ON agent_teg_profiles "
               f"FOR EACH ROW EXECUTE FUNCTION {FUNCTION}()")
TRIGGER_EXISTS_SQL = (f"SELECT 1 FROM pg_trigger WHERE tgname = '{TRIGGER}' "
                      "AND tgrelid = 'agent_teg_profiles'::regclass")


def function_sql(own_mode: str) -> str:
    if own_mode not in ("shadow", "enforce"):
        raise ValueError(f"the backstop is written for shadow or enforce, not {own_mode!r}")
    return FUNCTION_SQL.replace("__MODE__", own_mode)


def _ddl(conn, sql: str) -> None:
    """Run DDL as written, through the driver's own cursor with no parameters: the function body holds '%' (plpgsql's
    RAISE placeholders, a LIKE pattern), which a parameterised execute would read as the driver's placeholders."""
    cur = conn.connection.cursor()
    try:
        cur.execute(sql)
    finally:
        cur.close()


def apply_backstop(engine, own_mode: Optional[str] = None) -> str:
    """Write the database check for this TEG's mode, idempotently (every worker runs it at boot, one at a time):
    off drops the trigger; shadow and enforce rewrite the function (no table lock) and create the trigger only where it
    is missing. Returns what it did."""
    own_mode = own_mode or mode()
    with engine.begin() as conn:
        conn.exec_driver_sql(f"SELECT pg_advisory_xact_lock({_DDL_LOCK})")
        exists = conn.exec_driver_sql(TRIGGER_EXISTS_SQL).first() is not None
        if own_mode == "off":
            if exists:
                conn.exec_driver_sql(f"DROP TRIGGER {TRIGGER} ON agent_teg_profiles")
                return "dropped"
            return "absent"
        _ddl(conn, function_sql(own_mode))
        if not exists:
            _ddl(conn, TRIGGER_SQL)
            return f"installed ({own_mode})"
        return f"rewritten ({own_mode})"


def _sqlstate(exc) -> Optional[str]:
    for _ in range(6):
        if exc is None:
            return None
        code = getattr(exc, "pgcode", None) or getattr(exc, "sqlstate", None)
        if code:
            return str(code)
        exc = getattr(exc, "orig", None) or exc.__cause__
    return None


def is_backstop_refusal(exc) -> bool:
    """Whether `exc` (or what it wraps) is the database check refusing a held account's debit."""
    return _sqlstate(exc) == BACKSTOP_SQLSTATE


def backstop_refusal(agent_id: str, exc=None):
    """The 423 a mover raises when the database check refused its debit (the debit rolled back, nothing moved)."""
    from .error_handling import ErrorCode, TEGException
    return TEGException(
        status_code=423,
        error_code=ErrorCode.BIZ_FUNDS_HELD,
        message=f"{CODE}: the account's funds are held; the ledger refused the debit and nothing was moved",
        metadata={"agent_id": agent_id, "backstop": True},
    )


def _on_db_error(ctx) -> None:
    try:
        if _sqlstate(ctx.original_exception) != BACKSTOP_SQLSTATE:
            return
        if BACKSTOP_REFUSALS is not None:
            BACKSTOP_REFUSALS.inc()
        logger.error("[FUNDS-HOLD] BACKSTOP REFUSED an update no route check stopped (a route forgot its check): %s",
                     str(ctx.original_exception).splitlines()[0][:300])
    except Exception:  # noqa: BLE001  an alert must never change the error it reports
        pass


_listening: set = set()


def install_backstop_alert(*engines) -> int:
    """Count and log every refusal of the database check, on each engine given (sync or async). Returns how many
    engines it now listens on."""
    from sqlalchemy import event
    for eng in engines:
        if eng is None:
            continue
        target = getattr(eng, "sync_engine", eng)
        if id(target) in _listening:
            continue
        event.listen(target, "handle_error", _on_db_error)
        _listening.add(id(target))
    return len(_listening)
