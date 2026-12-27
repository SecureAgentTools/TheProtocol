"""V0682 82-FH: the funds hold, the registry's half.

A hold keeps an agent's units in its account while a person looks at it. The TEG holds the money (its table
teg_funds_holds, its route checks and its database check); the registry keeps the act behind each hold
(agent_funds_holds, agent_funds_hold_acts: who, why, with which presence, the statement of reasons the owner was sent)
and stops the payouts the TEG cannot see: value the held agent set aside before the hold, which pays out of the
treasury or an escrow, not out of its own account (payout_wait).

The rules:
- A hold stops the money only. An "also suspend" box runs coordinated suspension in the same act; releasing a hold
  never reinstates, and no reinstate lever reads or writes a hold.
- An admin with the enforcement flag places, renews, releases and escalates a hold, with presence (FUNDS_HOLD_PRESENCE):
  placing and renewing take a TOTP code or the device; releasing and escalating (the step that lets a slash take money
  out of the held account) take the device. An API key never stands for presence.
- An admin's hold covers the whole account and ends after 7 days; a claim's hold covers the claimed amount and ends
  after 72 hours. Every hold ends unless a person renews it; the expiry worker ends it, a read never does. Several holds
  on one account add up; a whole-account hold makes it everything.
- Money still arrives at a held account and stays there.
- Payments the agent promised before the hold wait (Guild and contract payouts, A2A settlement, the bond paid to anyone
  but the agent itself, the account's deletion), except under a claim's hold of a stated amount, where they complete
  while the account keeps the held amount, as the rest of the account was never at issue. Its resting AGORA buy orders
  are cancelled, their deposit returned to the held account. A hold ended here binds until the TEG confirms its end.
- V0683 83-FE: a slash on an account a hold in enforce covers takes nothing (no bond, no locks, no units) unless an
  administrator escalated a hold over that account for that same slash; the escalation names the slash and caps its
  whole take (slash_gate). The slash waits for a person, and nothing is taken in part.
- The owner is told at once, with the full statement of reasons in words.
- A wallet-less spawned agent spends its ancestor's purse (services/spawn_anchor): a hold on it lands on that purse.

Where this step stops (the AGORA exchange moves its units through its own escrow mover, services/exchange_service,
which the payout census in tests/test_funds_hold_payout_sites_v0682.py does not scan): the TEG refuses every new debit
of a held account, so no new order or deposit is funded from it, and the held buyer's resting buy orders are cancelled
when the hold is placed; a trade matched before the hold still settles, and a distribution declared before a hold on a
listing's treasury is still paid.

FUNDS_HOLD_MODE (env only): off (the default: the act routes answer 409 funds_hold_off and no hold is placed) | shadow
(new holds are placed in shadow: the TEG notes what it would refuse, and payout_wait counts what would wait and lets it
through) | enforce. The switch decides how NEW holds are placed: a hold keeps the lower of this mode and the TEG's own
(the TEG stores it). V0683 83-FF: what a hold stops follows the mode it was placed in, whatever the switch says now. In
every mode a hold placed in enforce that still binds (in force here, or ended here and not yet confirmed by the TEG)
makes payouts, slashes and an account's deletion wait (the TEG keeps such a hold until its release lands), and a hold
placed in trial is only counted; the worker ends due holds, sends the TEG's releases again, finds a hold the TEG no
longer has and sweeps orphans, and an owner reads their holds. Before this registry is switched off or rolled back while
holds stand, release the holds first: switching the TEG's hold off does not free what waits here.
"""
from __future__ import annotations

import logging
import os
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import case, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry import models
from agentvault_registry.core.path_segment import seg

logger = logging.getLogger(__name__)

ENV = "FUNDS_HOLD_MODE"
PRESENCE_ENV = "FUNDS_HOLD_PRESENCE"
MODES = ("off", "shadow", "enforce")
PRESENCE_MODES = ("off", "enforce")
CODE = "agent_funds_held"
OFF_CODE = "funds_hold_off"
WAIT_CODE = "funds_hold_waits"

# D3: how long a hold lasts before a person must renew it, by source
DURATION = {"admin": timedelta(days=7), "claim": timedelta(hours=72), "alarm": timedelta(days=7),
            "regulator": timedelta(days=7)}
END_ALERT_BEFORE = timedelta(hours=24)
# D4b: the sources under which everything the agent set aside before the hold waits; a claim's hold of a stated amount
# lets those payments complete
WAIT_SOURCES = ("admin", "alarm", "regulator")
MANUAL_SOURCES = ("admin", "claim")      # this step places manual holds only; alarm and regulator holds come later

# what the act needs, by act (D2 with the split)
PLACE_PRESENCE = ("totp", "device")
RELEASE_PRESENCE = ("device",)

_COUNTS: Dict[str, int] = {}

try:
    from prometheus_client import Counter as _Counter
    FUNDS_HOLD_DECISIONS = _Counter("registry_funds_hold_decisions_total",
                                    "Funds hold acts and the payouts a hold stopped or would stop, by site and decision",
                                    ["site", "decision"])
except Exception:  # pragma: no cover  (a registry built without the client)
    FUNDS_HOLD_DECISIONS = None


def resolve_mode(raw: Optional[str]) -> str:
    m = (raw or "off").strip().lower()
    if m not in MODES:
        logger.error("[FUNDS-HOLD] %s=%r is not one of %s; serving as shadow", ENV, m[:40], MODES)
        return "shadow"
    return m


def mode() -> str:
    return resolve_mode(os.environ.get(ENV))


def presence_mode() -> str:
    """FUNDS_HOLD_PRESENCE: enforce (the default: an act on a hold takes a person's presence) | off (the admin flag alone,
    for a sandbox without enrolled devices). Any other value is served as enforce."""
    m = (os.environ.get(PRESENCE_ENV) or "enforce").strip().lower()
    if m not in PRESENCE_MODES:
        logger.error("[FUNDS-HOLD] %s=%r is not one of %s; serving as enforce", PRESENCE_ENV, m[:40], PRESENCE_MODES)
        return "enforce"
    return m


def _count(key: str) -> None:
    _COUNTS[key] = _COUNTS.get(key, 0) + 1
    if FUNDS_HOLD_DECISIONS is None:
        return
    try:
        site, _, decision = key.partition(":")
        FUNDS_HOLD_DECISIONS.labels(site=site, decision=decision).inc()
    except Exception:  # noqa: BLE001  a metric is never a reason to fail the act
        pass


def counts() -> Dict[str, int]:
    return dict(_COUNTS)


class FundsHoldError(Exception):
    """An act on a hold refused: `status` and `code` are the HTTP answer, `message` says why in words, `extra` what the
    caller needs to go on (a step-up challenge)."""

    def __init__(self, status: int, code: str, message: str, extra: Optional[Dict[str, Any]] = None):
        super().__init__(f"{code}: {message}")
        self.status, self.code, self.message, self.extra = status, code, message, dict(extra or {})

    def body(self) -> Dict[str, Any]:
        return {"error": self.code, "message": self.message, **self.extra}


def new_act_id(prefix: str = "fha") -> str:
    return f"{prefix}_{secrets.token_hex(12)}"


def valid_act_id(value: Optional[str]) -> bool:
    import re
    return bool(value) and re.fullmatch(r"[A-Za-z0-9_.:-]{8,64}", value) is not None


# ------------------------------------------------------------------------------------------------------ the purse
UNREADABLE_CODE = "funds_hold_unreadable"


async def purse_of(db: AsyncSession, agent_did: str) -> str:
    """The account a hold on `agent_did` must cover: its own, or for a wallet-less spawned agent (an anchored birth token,
    with the anchor mode on) the wallet-holding ancestor whose purse it spends (a chain with no such ancestor spends the
    agent's own account, as services/spawn_anchor.resolve_spend_purse_agent does).
    V0683 83-FE: raises (FundsHoldError, 503) when it cannot be read: an answer of the agent's own account would read an
    anchored agent's held purse as free; every caller fails closed on it (the payment or the slash waits, a sweep leaves
    the row)."""
    try:
        from agentvault_registry.services import spawn_anchor
        if not spawn_anchor.anchor_enabled():
            return agent_did
        bt = await spawn_anchor._birth_token_of(db, agent_did)
        if bt is None or not bt["anchored"]:
            return agent_did
        holder = await spawn_anchor._walk_to_wallet_holder(db, bt["issuer"])
        return holder or agent_did
    except Exception as exc:  # noqa: BLE001
        raise FundsHoldError(503, UNREADABLE_CODE, f"the account that {agent_did} spends could not be read "
                                                   f"({type(exc).__name__}); nothing was decided") from exc


# --------------------------------------------------------------------------------------------------- the TEG calls
async def _teg(method: str, path: str, body: Optional[dict] = None) -> tuple:
    """One admin call to this frame's TEG over the shared mTLS-aware client (the client and the header coordinated
    suspension uses). Returns (status, json or None); (0, None) when the TEG cannot be reached."""
    from agentvault_registry.services.coordinated_suspension import _teg_admin_key, _teg_base_url
    key = _teg_admin_key()
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    try:
        from agentvault_registry.routers.teg_integration import _get_teg_client
        client = _get_teg_client()
        resp = await client.request(method, f"{_teg_base_url()}{path}", headers=headers,
                                    json=body if body is not None else None, timeout=15.0)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[FUNDS-HOLD] TEG %s %s unreachable: %s", method, path, type(exc).__name__)
        return 0, None
    try:
        data = resp.json()
    except Exception:  # noqa: BLE001
        data = None
    return resp.status_code, data


def _teg_text(data: Any) -> str:
    """The words of a TEG answer: its refusals (core/error_handling) carry the code in `message` ("funds_hold_released:
    ..."), a validation error in `detail`; both are read."""
    if not isinstance(data, dict):
        return ""
    return " ".join(str(data.get(k)) for k in ("message", "detail", "error") if data.get(k))[:600]


def _teg_refusal(status: int, data: Any, what: str) -> FundsHoldError:
    detail = _teg_text(data)[:300]
    if status == 0:
        return FundsHoldError(502, "funds_hold_teg_unreachable", f"the TEG could not be reached to {what}; nothing changed")
    if OFF_CODE in detail:
        return FundsHoldError(409, OFF_CODE, f"the funds hold is off on this frame's TEG; {what} changes nothing")
    code = "funds_hold_teg_refused"
    for known in ("funds_hold_released", "funds_hold_act_reused", "funds_hold_escalation_reused", "funds_hold_end",
                  "funds_hold_system_account", "funds_hold_not_found"):
        if known in detail:
            code = known
    return FundsHoldError(status if 400 <= status < 500 else 502, code, f"the TEG refused to {what}: {detail}")


# --------------------------------------------------------------------------------------------------------- reads
async def active_holds(db: AsyncSession, purse_did: str) -> List[models.AgentFundsHold]:
    """The holds in force on an account: placed and not yet ended (expiry is the worker's act; a read never ends one)."""
    rows = await db.execute(select(models.AgentFundsHold).where(
        models.AgentFundsHold.purse_did == purse_did, models.AgentFundsHold.released_at.is_(None))
        .order_by(models.AgentFundsHold.placed_at))
    return list(rows.scalars().all())


async def binding_holds(db: AsyncSession, purse_did: str) -> List[models.AgentFundsHold]:
    """V0683 83-FE: the holds that still bind an account: in force here, or ended here and not yet confirmed ended by the
    TEG, which keeps the money held until its release lands (the worker sends it again)."""
    rows = await db.execute(select(models.AgentFundsHold).where(
        models.AgentFundsHold.purse_did == purse_did,
        or_(models.AgentFundsHold.released_at.is_(None), models.AgentFundsHold.teg_released_at.is_(None)))
        .order_by(models.AgentFundsHold.placed_at))
    return list(rows.scalars().all())


async def holds_of_agent(db: AsyncSession, agent_did: str) -> List[models.AgentFundsHold]:
    """Every hold an act named this agent in, and every hold on the purse it spends; active first, newest first."""
    purse = await purse_of(db, agent_did)
    rows = await db.execute(select(models.AgentFundsHold).where(
        (models.AgentFundsHold.agent_did == agent_did) | (models.AgentFundsHold.purse_did == purse))
        .order_by(models.AgentFundsHold.released_at.isnot(None), models.AgentFundsHold.placed_at.desc()))
    return list(rows.scalars().all())


def hold_out(h: models.AgentFundsHold) -> Dict[str, Any]:
    return {
        "hold_id": h.teg_hold_id, "agent_did": h.agent_did, "purse_did": h.purse_did,
        "held_on_purse": h.purse_did != h.agent_did,
        "amount": None if h.amount is None else _amt(h.amount), "whole_account": h.amount is None,
        "source": h.source, "mode": h.mode, "reason": h.reason, "claim_ref": h.claim_ref,
        "also_suspended": bool(h.also_suspended), "placed_by": h.placed_by, "place_presence": h.place_presence,
        "placed_at": h.placed_at.isoformat() if h.placed_at else None,
        "expires_at": h.expires_at.isoformat() if h.expires_at else None,
        "renewed_at": h.renewed_at.isoformat() if h.renewed_at else None,
        "released_at": h.released_at.isoformat() if h.released_at else None,
        "release_reason": h.release_reason, "active": h.released_at is None,
        "owner_notified_at": h.owner_notified_at.isoformat() if h.owner_notified_at else None,
        "buy_orders_cancelled": list(h.buy_orders_cancelled or []),
        # V0683 83-FF: when the TEG confirmed the hold's end, and when the worker found the TEG no longer has a hold that
        # is still in force here (its payouts and slashes keep waiting until a person ends it)
        "teg_released_at": h.teg_released_at.isoformat() if h.teg_released_at else None,
        "teg_gone": h.teg_gone_at is not None and h.released_at is None,
        "teg_gone_at": h.teg_gone_at.isoformat() if h.teg_gone_at else None,
    }


async def acts_of(db: AsyncSession, hold: models.AgentFundsHold) -> List[Dict[str, Any]]:
    rows = await db.execute(select(models.AgentFundsHoldAct).where(models.AgentFundsHoldAct.hold_id == hold.id)
                            .order_by(models.AgentFundsHoldAct.at, models.AgentFundsHoldAct.id))
    return [{"act": a.act, "act_id": a.act_id, "actor": a.actor, "presence": a.presence, "detail": a.detail or {},
             "at": a.at.isoformat() if a.at else None} for a in rows.scalars().all()]


# ------------------------------------------------------------------------------------------- D4b: what waits
@dataclass
class Wait:
    """Why a payout waits for a review (enforce), or would (shadow): the holds that ask it, in words."""
    hold_ids: List[str]
    message: str
    enforced: bool

    def detail(self) -> Dict[str, Any]:
        return {"error": WAIT_CODE, "message": self.message, "hold_ids": self.hold_ids}


# V0683 83-FE: the payouts a worker makes again by itself once the hold ends; every other site's caller asks again
DRIVEN_SITES = ("guild_auto_settle", "guild_reaper", "contract_reaper", "contract_ruling")


def _again(site: str) -> str:
    if site in DRIVEN_SITES:
        return "Nothing moved yet: it is made once the hold ends."
    if site == "a2a_settle":
        return ("Nothing moved, and the payment stays authorized while the hold stands and for an hour after it ends: "
                "settle it again then.")
    return "Nothing moved: ask again once the hold ends."


async def payout_wait(db: AsyncSession, payer_did: Optional[str], payee_did: Optional[str], site: str) -> Optional[Wait]:
    """A payout of value `payer_did` set aside before a hold (a Guild bounty it posted, a contract it funded, an A2A
    payment it authorized, its bond paid to another account, its account's deletion) waits while an admin's, an alarm's
    or a regulator's hold covers the payer's account. A payout to the held account itself goes through (it stays held),
    and a claim's hold of a stated amount lets promises complete (D4b C). Returns a Wait the caller must honour when
    `enforced`; in shadow it is counted and logged and `enforced` is False; None when nothing waits.
    Fails closed: an unreadable hold table answers a Wait. The read runs in a savepoint, so a failed read leaves the
    caller's transaction usable (a worker goes on to its next row).
    V0683 83-FE: a hold ended here binds until the TEG confirms its end (binding_holds); what waits is decided by the
    holds placed in enforce (a hold in trial beside one in enforce is only counted), and the message says who makes the
    payout again. V0683 83-FF: asked in every mode, as slash_gate and deletion_wait are: a hold placed in enforce makes
    the payout wait whatever this registry's switch says now (the switch decides how new holds are placed), and
    unreadable holds make it wait in every mode."""
    if not payer_did:
        return None
    try:
        async with db.begin_nested():
            purse = await purse_of(db, payer_did)
            if payee_did and payee_did in (payer_did, purse):
                return None
            holds = [h for h in await binding_holds(db, purse) if h.source in WAIT_SOURCES]
    except Exception as exc:  # noqa: BLE001
        _count(f"{site}:unreadable")
        logger.error("[FUNDS-HOLD] %s: the holds of %s are unreadable (%s)", site, payer_did, exc)
        return Wait([], "This payment waits: the account's funds hold could not be read. " + _again(site), True)
    if not holds:
        return None
    enforcing = [h for h in holds if h.mode == "enforce"]
    enforced = bool(enforcing)
    ids = [h.teg_hold_id for h in (enforcing if enforced else holds)]
    message = ("This payment waits for a review: the paying account's funds are held "
               f"({', '.join(ids)}). {_again(site)}")
    _count(f"{site}:{'wait' if enforced else 'would_wait'}")
    logger.warning("[FUNDS-HOLD] %s %s: payer %s -> payee %s (%s)", site, "WAITS" if enforced else "would wait (trial)",
                   payer_did, payee_did, ",".join(ids))
    return Wait(ids, message, enforced)


async def still_waits(db: AsyncSession, payer_did: Optional[str], payee_did: Optional[str] = None) -> bool:
    """V0683 83-FE: payout_wait()'s enforced answer without counting or logging, for the sweeps and the re-drives that
    ask it again every cycle. Fails closed (an unreadable hold table waits). V0683 83-FF: in every mode, as payout_wait."""
    if not payer_did:
        return False
    try:
        async with db.begin_nested():
            purse = await purse_of(db, payer_did)
            if payee_did and payee_did in (payer_did, purse):
                return False
            holds = await binding_holds(db, purse)
    except Exception as exc:  # noqa: BLE001
        logger.error("[FUNDS-HOLD] the holds of %s are unreadable (%s): it waits", payer_did, exc)
        return True
    return any(h.source in WAIT_SOURCES and h.mode == "enforce" for h in holds)


async def kept_payers(db: AsyncSession, since: datetime) -> Tuple[set, Dict[str, datetime]]:
    """V0683 83-FE: for the A2A expiry sweep. The purses that a hold placed in enforce still binds, whatever its source
    and whatever this registry's switch says now (the TEG refuses what such a hold covers until its release lands), and,
    of the others, each purse whose last such hold ended (here and at the TEG) after `since`, with that end."""
    H = models.AgentFundsHold
    binds = or_(H.released_at.is_(None), H.teg_released_at.is_(None))
    ended_at = case((H.teg_released_at > H.released_at, H.teg_released_at), else_=H.released_at)
    rows = (await db.execute(
        select(H.purse_did, func.max(case((binds, 1), else_=0)), func.max(case((binds, None), else_=ended_at)))
        .where(H.mode == "enforce").where(or_(binds, ended_at > since)).group_by(H.purse_did))).all()
    binding = {str(p) for p, b, _ in rows if b}
    ended = {str(p): end for p, b, end in rows if not b and end is not None}
    return binding, ended


async def waiting_purses(db: AsyncSession, grace: Optional[timedelta] = None) -> Optional[set]:
    """V0683 83-FE: still_waits() for a sweep, read once: the purses whose payouts wait (an admin's, an alarm's or a
    regulator's hold placed in enforce binds them). With `grace`, also the purses whose last such hold ended (here and at
    the TEG) less than `grace` ago: a sweep that disputes a silent payer gives it that grace after its hold. None when
    the holds cannot be read (the sweep then leaves the rows a hold could concern alone). Read in a savepoint.
    V0683 83-FF: in every mode, as payout_wait (a hold placed in trial is in no set)."""
    H = models.AgentFundsHold
    cond = or_(H.released_at.is_(None), H.teg_released_at.is_(None))
    if grace:
        ended_at = case((H.teg_released_at > H.released_at, H.teg_released_at), else_=H.released_at)
        cond = or_(cond, ended_at > _now() - grace)
    try:
        async with db.begin_nested():
            rows = await db.execute(select(H.purse_did).where(H.source.in_(WAIT_SOURCES), H.mode == "enforce", cond)
                                    .distinct())
            return {str(p) for p in rows.scalars().all()}
    except Exception as exc:  # noqa: BLE001
        _count("sweep:unreadable")
        logger.error("[FUNDS-HOLD] the holds are unreadable (%s): the sweep leaves the rows a hold could concern", exc)
        return None


async def waits_in(db: AsyncSession, waiting: set, payer_did: Optional[str], payee_did: Optional[str] = None) -> bool:
    """V0683 83-FE: for a sweep, whether `payer_did`'s payout waits, by waiting_purses()'s answer, as still_waits() asks
    it (the purse an anchored hand spends; a payout to the held account itself does not wait). Fails closed."""
    if not waiting or not payer_did:
        return False
    try:
        async with db.begin_nested():
            purse = await purse_of(db, payer_did)
    except Exception:  # noqa: BLE001
        return True
    if purse not in waiting:
        return False
    return not (payee_did and payee_did in (payer_did, purse))


async def payout_gate(db: AsyncSession, payer_did: Optional[str], payee_did: Optional[str], site: str) -> None:
    """payout_wait() for a route: a payout that waits is refused before anything changes (423, `funds_hold_waits`, the
    message in words), and the caller can ask again once the hold ends. Nothing is queued."""
    w = await payout_wait(db, payer_did, payee_did, site)
    if w is not None and w.enforced:
        from fastapi import HTTPException
        raise HTTPException(status_code=423, detail=w.detail())


async def deletion_wait(db: AsyncSession, agent_dids: List[str], site: str = "account_deletion") -> Optional[Wait]:
    """F21: an account's deletion drains its agents into the treasury, which a held agent's units must not leave by.
    The deletion waits while any of its agents' purses is held, whatever the hold's source. V0683 83-FE: asked in every
    mode (the TEG keeps a hold placed in enforce, and refuses the drain, until it is released): a hold placed in enforce
    makes it wait, one in trial is counted; a hold ended here binds until the TEG confirms its end; and holds that
    cannot be read make it wait."""
    if not agent_dids:
        return None
    try:
        held: List[str] = []
        enforced = False
        async with db.begin_nested():       # a failed read leaves the caller's transaction usable
            for did in agent_dids:
                for h in await binding_holds(db, await purse_of(db, did)):
                    held.append(h.teg_hold_id)
                    enforced = enforced or h.mode == "enforce"
    except Exception as exc:  # noqa: BLE001
        # V0683 83-FE: in every mode (a hold placed in enforce binds whatever this registry's switch says now)
        _count(f"{site}:unreadable")
        logger.error("[FUNDS-HOLD] %s: holds unreadable (%s): it waits", site, exc)
        return Wait([], "The deletion waits: the account's funds holds could not be read.", True)
    if not held:
        return None
    _count(f"{site}:{'wait' if enforced else 'would_wait'}")
    return Wait(sorted(set(held)), "The account's deletion waits: funds of its agents are held "
                f"({', '.join(sorted(set(held)))}). It can be requested again once the holds end.", enforced)


# --------------------------------------------------------------------------------------- a slash on a held account
SLASH_WAIT_CODE = "funds_hold_slash_waits"
_SLASH_REF_RE = r"[A-Za-z0-9_.:-]{1,200}"
# the newest escalation recorded for this slash on a hold that still binds the account
_ESCALATION_SQL = ("SELECT a.detail ->> 'escalation_id', h.teg_hold_id FROM agent_funds_hold_acts a "
                   "JOIN agent_funds_holds h ON h.id = a.hold_id WHERE h.purse_did = :p AND h.mode = 'enforce' "
                   "AND (h.released_at IS NULL OR h.teg_released_at IS NULL) AND a.act = 'escalate' "
                   "AND a.detail ->> 'slash_ref' = :r ORDER BY a.at DESC, a.id DESC LIMIT 1")


def slash_ref_key(ref: Optional[str]) -> Optional[str]:
    """V0683 83-FE: the name a slash goes by at the TEG (at most 200 letters, digits or _.:-): its own reference when it
    fits, otherwise a digest of it. The escalation records it, and every drain of the slash names it."""
    import hashlib
    import re
    if not ref:
        return None
    ref = str(ref)
    if re.fullmatch(_SLASH_REF_RE, ref):
        return ref
    return "h-" + hashlib.sha256(ref.encode()).hexdigest()[:48]


@dataclass
class SlashGate:
    """What the holds over an account say to a slash of it. `waits`: it takes nothing (a hold in enforce binds the
    account and no escalation of it for this slash allows anything). Otherwise, when `escalation_id` is set, the slash's
    drains out of the held account name it and take at most `allowance` in all (bond, locks with their penalty, units).
    `enforced` is False when only holds in trial cover the account: counted, the slash goes on. `keep`: what the other
    holds placed in enforce, of stated amounts, keep in the account's liquid balance (an escalation lifts its own hold
    only, and the TEG refuses a drain that leaves less); `keep_ids` names them."""
    hold_ids: List[str]
    enforced: bool
    waits: bool
    message: str
    slash_ref: Optional[str] = None
    escalation_id: Optional[str] = None
    allowance: Optional[Decimal] = None
    keep: Decimal = Decimal(0)
    keep_ids: List[str] = field(default_factory=list)
    slash: Optional[str] = None         # V0683 83-FF: the slash's reference as it is typed (slash_ref is its key)

    def detail(self) -> Dict[str, Any]:
        return {"error": SLASH_WAIT_CODE, "message": self.message, "hold_ids": self.hold_ids,
                "slash_ref": self.slash_ref, "slash": self.slash}


HOLDS_PATH = "/api/v1/admin/funds-holds"
TEG_HOLDS_PAGE = 200
TEG_HOLDS_PAGES = 10


async def teg_holds_on(purse: str) -> Optional[List[Dict[str, Any]]]:
    """V0683 83-FF: the holds the TEG keeps in force on `purse`, as its own list answers them (an account's holds, those
    in force first). None when they cannot be read: the TEG unreachable or refusing, an answer that is no list, or more
    than TEG_HOLDS_PAGE x TEG_HOLDS_PAGES holds in force."""
    from urllib.parse import quote
    out: List[Dict[str, Any]] = []
    offset = 0
    for _ in range(TEG_HOLDS_PAGES):
        status, data = await _teg("GET", f"{HOLDS_PATH}?agent_id={quote(purse, safe='')}&limit={TEG_HOLDS_PAGE}"
                                         f"&offset={offset}")
        if status != 200 or not isinstance(data, list):
            return None
        rows = [h for h in data if isinstance(h, dict)]
        out.extend(h for h in rows if str(h.get("agent_id") or "") == purse and h.get("active"))
        if len(data) < TEG_HOLDS_PAGE or any(not h.get("active") for h in rows):
            return out      # the TEG lists an account's holds in force before its ended ones
        offset += TEG_HOLDS_PAGE
    return None


def _room(e: Any) -> Optional[Decimal]:
    """What an escalation the TEG keeps still allows (its maximum less what its slash used); None when unreadable."""
    try:
        return Decimal(str(e.get("max_amount"))) - Decimal(str(e.get("used_amount") or "0"))
    except Exception:  # noqa: BLE001
        return None


async def slash_gate(db: AsyncSession, agent_did: Optional[str], slash_ref: Optional[str], site: str) -> Optional[SlashGate]:
    """V0683 83-FE: may a slash take from `agent_did` (its bond, its locks, its units)? None when no hold binds the purse
    it spends. While a hold placed in enforce binds it, the slash takes nothing unless an administrator escalated a hold
    over that purse for this same slash (`slash_ref`, the reference every drain of the slash carries): then its whole
    take is capped by what the escalation still allows (the TEG counts what the slash's drains used). Holds in trial
    only are counted and let the slash go. Asked in every mode: the TEG keeps a hold placed in enforce until it is
    released. Fails closed: an unreadable hold table makes the slash wait (in every mode), and so does an escalation
    the TEG cannot confirm. The read runs in a savepoint (the caller's transaction stays usable).
    V0683 83-FF: the TEG's own holds on the purse are asked too (teg_holds_on), those this registry has no record of
    among them (a hold placed with the TEG's admin key, a placement whose record is still being written, an orphan
    within its grace): one placed in enforce over the whole account makes the slash wait as a hold recorded here does,
    one of a stated amount keeps its amount; an escalation the TEG keeps for this slash on such a hold is the slash's
    escalation when none is recorded here. A TEG whose holds cannot be read makes the slash wait. The slash is named
    as it is typed (`slash`); its key (slash_ref) is the name it goes by at the TEG."""
    if not agent_did:
        return None
    raw = str(slash_ref)[:300] if slash_ref else None
    ref = slash_ref_key(slash_ref)
    row = None
    try:
        async with db.begin_nested():
            purse = await purse_of(db, agent_did)
            holds = await binding_holds(db, purse)
            if ref and any(h.mode == "enforce" for h in holds):
                row = (await db.execute(text(_ESCALATION_SQL), {"p": purse, "r": ref})).first()
    except Exception as exc:  # noqa: BLE001
        # V0683 83-FE: in every mode (a hold placed in enforce binds whatever this registry's switch says now)
        _count(f"{site}:unreadable")
        logger.error("[FUNDS-HOLD] %s: the holds of %s are unreadable (%s)", site, agent_did, exc)
        return SlashGate([], True, True, "This slash waits: the account's funds holds could not be read. Nothing was "
                                         "taken.", ref, slash=raw)
    listed = await teg_holds_on(purse)
    if listed is None:
        _count(f"{site}:teg_unreadable")
        logger.error("[FUNDS-HOLD] %s: the TEG's holds on %s could not be read: slash %s waits", site, purse, ref)
        here = [h.teg_hold_id for h in holds if h.mode == "enforce"]
        also = (f" The account's funds are also held here ({', '.join(here)})." if here else "")
        return SlashGate([h.teg_hold_id for h in holds], True, True,
                         "This slash waits: the TEG's funds holds on the account could not be read. Nothing was taken: "
                         f"run it again once the TEG answers.{also}", ref, slash=raw)
    mine = {h.teg_hold_id for h in holds}
    only_teg = [h for h in listed if str(h.get("hold_id")) not in mine]
    if not holds and not only_teg:
        return None
    enforcing = [h for h in holds if h.mode == "enforce"]
    teg_enforcing = [h for h in only_teg if h.get("mode") == "enforce"]
    if not enforcing and not teg_enforcing:
        _count(f"{site}:would_wait")
        ids = [h.teg_hold_id for h in holds] + [str(h.get("hold_id")) for h in only_teg]
        return SlashGate(ids, False, False, f"The account's funds are held in trial mode ({', '.join(ids)}): the slash "
                                            "goes on.", ref, slash=raw)
    ids = [h.teg_hold_id for h in enforcing] + [str(h.get("hold_id")) for h in teg_enforcing]
    held = f"the account's funds are held ({', '.join(ids)})"
    at_teg = [str(h.get("hold_id")) for h in teg_enforcing]
    unrecorded = (f"; {', '.join(at_teg)} {'is' if len(at_teg) == 1 else 'are'} held at the TEG with no record on this "
                  "registry" if at_teg else "")
    esc_id: Optional[str] = None
    hold_id: Optional[str] = None
    allowance: Optional[Decimal] = None
    status = 200
    if row is not None and row[0]:
        esc_id, hold_id = str(row[0]), str(row[1])
    elif ref:
        # V0683 83-FF: an escalation the TEG keeps for this slash on a hold only the TEG has (no record here, so none
        # was recorded here either): the TEG lets the slash's drains through under it, as under one recorded here
        for h in teg_enforcing:
            for e in reversed(h.get("escalations") or []):
                room = _room(e) if isinstance(e, dict) and str(e.get("slash_ref") or "") == ref else None
                if room is not None and room > 0 and e.get("escalation_id"):
                    esc_id, hold_id, allowance = str(e.get("escalation_id")), str(h.get("hold_id")), room
                    break
            if esc_id:
                break
    if esc_id is None:
        _count(f"{site}:wait")
        logger.warning("[FUNDS-HOLD] %s: slash %s of %s WAITS (%s, no escalation for it)", site, ref, agent_did,
                       ",".join(ids))
        words = (f"This slash waits: {held}{unrecorded}, and no administrator has escalated a hold for this slash "
                 f"({raw}). Nothing was taken. Escalate the hold for this slash, or run it again once the hold ends."
                 if ref else f"This slash waits: {held}{unrecorded}. Nothing was taken: an administrator decides it.")
        if at_teg and ref:
            words += " A hold with no record here is ended or escalated at the TEG."
        return SlashGate(ids, True, True, words, ref, slash=raw)
    # V0683 83-FE: an escalation lifts its own hold only. Another hold placed in enforce over the whole account keeps
    # the slash waiting; one of a stated amount keeps that amount, which the TEG refuses to let any drain take.
    # V0683 83-FF: the TEG's own holds are among them
    whole = ([h.teg_hold_id for h in enforcing if h.teg_hold_id != hold_id and h.amount is None]
             + [str(h.get("hold_id")) for h in teg_enforcing
                if str(h.get("hold_id")) != hold_id and h.get("amount") is None])
    if whole:
        _count(f"{site}:wait")
        return SlashGate(ids, True, True, f"This slash waits: {held}{unrecorded}, and the escalation {esc_id} for this "
                                          f"slash lifts its own hold only; {', '.join(whole)} still holds the whole "
                                          "account. Nothing was taken.", ref, esc_id, slash=raw)
    if allowance is None:
        status, data = await _teg("GET", f"{HOLDS_PATH}/{seg(hold_id)}")
        if status == 200 and isinstance(data, dict) and data.get("active"):
            for e in data.get("escalations") or []:
                if isinstance(e, dict) and str(e.get("escalation_id")) == esc_id and str(e.get("slash_ref") or "") == ref:
                    allowance = _room(e)
    if allowance is None or allowance <= 0:
        _count(f"{site}:wait")
        why = ("it is used up" if allowance is not None else
               "the TEG could not confirm it" if status == 200 else "the TEG could not be read")
        return SlashGate(ids, True, True, f"This slash waits: {held}, and the escalation {esc_id} for this slash allows "
                                          f"nothing more ({why}). Nothing was taken.", ref, esc_id, allowance,
                         slash=raw)
    _count(f"{site}:escalated")
    # V0683 83-FE: the other holds of stated amounts keep those amounts in the liquid balance; the slash's steps take
    # only what lies above them (services/slash_order, services/force_unstake), as the TEG lets through
    kept = [(h.teg_hold_id, Decimal(str(h.amount))) for h in enforcing if h.teg_hold_id != hold_id and h.amount is not None]
    for h in teg_enforcing:
        if str(h.get("hold_id")) != hold_id and h.get("amount") is not None:
            try:
                kept.append((str(h.get("hold_id")), Decimal(str(h.get("amount")))))
            except Exception:  # noqa: BLE001  an amount the TEG wrote that cannot be read keeps the whole account
                _count(f"{site}:wait")
                return SlashGate(ids, True, True, f"This slash waits: {held}; the amount of {h.get('hold_id')} at the "
                                                  "TEG could not be read. Nothing was taken.", ref, esc_id, slash=raw)
    keep = sum((amount for _, amount in kept), Decimal(0))
    also = (f"; {', '.join(i for i, _ in kept)} keep {_amt(keep)} in the account" if kept else "")
    return SlashGate(ids, True, False, f"{held[0].upper()}{held[1:]}: escalation {esc_id} lets this slash take up to "
                                       f"{_amt(allowance)} more{also}.", ref, esc_id, allowance, keep,
                     [i for i, _ in kept], slash=raw)


# ------------------------------------------------------------------------------------------------------ presence
PRESENCE_KEY = "registry:funds_hold:presence:"
PRESENCE_USED_SECONDS = 180      # a code is accepted across three 30-second steps (90 s); remembered for twice that
PRESENCE_LOCK_SECONDS = 900      # wrong codes are counted for 15 minutes
PRESENCE_MAX_FAILS = 5
DEVICE_ACTS = ("release", "escalate")


def _digest(facts: Dict[str, Any]) -> str:
    import hashlib
    import json
    return hashlib.sha256(json.dumps(facts, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def presence_ref(agent_did: str, facts: Dict[str, Any]) -> str:
    """A challenge's action_ref: the agent and a digest of the act's facts, so an approval binds exactly the act the person
    saw on the phone (another amount, source, end or reason is another act and needs its own approval)."""
    return f"{agent_did[:100]}#{_digest(facts)[:24]}"


async def _totp_once(dev: models.Developer, code: str) -> None:
    """A code proves presence once, and wrong codes are counted (the shared store; without it no act is taken)."""
    import hashlib
    from agentvault_registry.services import liability
    try:
        from agentvault_registry.background_tasks.leader import get_redis
        r = await get_redis()
    except Exception:  # noqa: BLE001  an unreachable store is no store: refuse
        r = None
    if r is None:
        raise FundsHoldError(503, "presence_unchecked", "this registry cannot check right now that a code is used once: "
                                                        "try again shortly, or approve the act on your phone")
    fails_key = f"{PRESENCE_KEY}fail:{dev.id}"
    if int(await r.get(fails_key) or 0) >= PRESENCE_MAX_FAILS:
        raise FundsHoldError(429, "presence_locked", "too many wrong codes: an act on a funds hold can be taken again in a "
                                                     "few minutes, or approved on your phone")
    if not liability.verify_totp_for_dev(dev, code):
        if int(await r.incr(fails_key)) == 1:
            await r.expire(fails_key, PRESENCE_LOCK_SECONDS)
        raise FundsHoldError(403, "presence_failed", "the two-factor code did not verify: nothing changed")
    used_key = f"{PRESENCE_KEY}used:{dev.id}:{hashlib.sha256(code.encode()).hexdigest()}"
    if not await r.set(used_key, "1", nx=True, ex=PRESENCE_USED_SECONDS):
        raise FundsHoldError(403, "presence_replayed", "this code was used already: wait for the next one (a code proves "
                                                       "presence once)")
    await r.delete(fails_key)


async def presence(db: AsyncSession, dev: models.Developer, *, act: str, agent_did: str, facts: Dict[str, Any],
                   totp_code: Optional[str] = None, challenge_id: Optional[str] = None) -> str:
    """The person behind an act (D2): FUNDS_HOLD_PRESENCE=enforce asks placing and renewing for a code or the phone, and
    releasing and escalating for the phone (a fingerprint, webauthn_uv); an API key never stands for a person. Returns the
    method ('totp', 'device'; 'none' with the switch off). Otherwise raises: 403 when the account cannot produce the
    factor, 428 with a fresh challenge (lit on the phone) to approve and send again with challenge_id. A challenge
    answered another way than the act needs is refused without being spent. V0683 83-FE: an API key, or a session
    minted from one (the admin MCP bridge's, a test token asked with a key), never takes an act on a hold, whatever the
    switch says."""
    from agentvault_registry import security
    if (security.presented_api_key_id() is not None or security.presented_api_key_scopes() is not None
            or security.session_from_api_key()):
        raise FundsHoldError(403, "presence_api_key", "an act on a funds hold is taken by a person signed in, with presence: "
                                                      "an API key, or a session minted from one, cannot take it")
    if presence_mode() == "off":
        return "none"
    from agentvault_registry.services import stepup
    from agentvault_registry.services.governance_presence import announce_challenge
    factors = await stepup.available_factors(db, dev)
    device_only = act in DEVICE_ACTS
    if device_only and not factors["device"]:
        raise FundsHoldError(403, "device_required", f"to {act} a funds hold you approve it with a fingerprint on an "
                                                     "enrolled phone, and this account has none: enrol one (Pocket, Approvals)")
    if not factors["any"]:
        raise FundsHoldError(403, "second_factor_required", "an act on a funds hold needs a second factor: turn on two-factor "
                                                            "sign-in or enrol a phone")
    action_type = f"funds_hold.{act}"
    ref = presence_ref(agent_did, facts)
    if totp_code and not device_only:
        if not factors["totp"]:
            raise FundsHoldError(403, "presence_failed", "this account has no two-factor code: approve the act on your phone")
        await _totp_once(dev, str(totp_code).strip())
        return "totp"
    reason = "a person's presence is needed for this act"
    if totp_code and device_only:
        reason = f"to {act} a funds hold a code is not enough: approve it on your phone"
    if challenge_id:
        ch = await db.get(models.LiabilityChallenge, challenge_id)
        if ch is None or ch.developer_id != dev.id:
            reason = "challenge not found"
        elif not stepup.is_step_up_prompt(ch):          # V0683 83-DY: a mandate's confirmation never stands for this act
            reason = stepup.NOT_A_STEP_UP
        elif ch.action_type != action_type or (ch.action_ref or "") != ref:
            reason = "the challenge was approved for a different act"
        elif device_only and ch.status == "approved" and ch.method != "webauthn_uv":
            reason = (f"the challenge was answered with {ch.method or 'an unknown method'}; this act needs the phone's "
                      "fingerprint")
        else:
            method = "device" if ch.method == "webauthn_uv" else "totp"
            ok, why = await stepup.consume_approved(db, dev, challenge_id, action_type=action_type, action_ref=ref)
            if ok:
                return method
            reason = why
    ch = await stepup.mint_challenge(db, dev, action_type=action_type, action_ref=ref, facts=facts)
    await db.commit()   # the phone must find the row the cue names
    await announce_challenge(int(dev.id), ch.id, action_type=action_type, title="Confirm a funds hold",
                             message=f"{act.capitalize()} the funds hold on {agent_did}"[:180])
    methods = ["device"] if device_only else [m for m, on in (("device", factors["device"]), ("totp", factors["totp"])) if on]
    raise FundsHoldError(428, "step_up_required",
                         "Confirm this act on your phone (Pocket, Approvals)" + ("" if device_only else " or with a current code")
                         + ", then send it again with challenge_id.",
                         extra={"reason": reason, "step_up": {
                             "challenge_id": ch.id, "challenge_hash": ch.challenge_hash, "facts": ch.facts,
                             "expires_at": ch.expires_at.isoformat(), "ttl_seconds": stepup.CHALLENGE_TTL_SECONDS,
                             "methods": methods}})


# ---------------------------------------------------------------------------------------------------------- acts
def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_time(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _amt(d: Optional[Decimal]) -> str:
    """An amount in one spelling (10.5 and 10.50 are one amount, and one approval)."""
    return "the whole account" if d is None else format(Decimal(d).normalize(), "f")


def _ccy() -> str:
    from agentvault_registry.core.frame_currency import frame_currency
    return frame_currency()


def place_facts(agent_did: str, purse_did: str, source: str, amount: Optional[Decimal], reason: str,
                also_suspend: bool) -> Dict[str, Any]:
    """What a person approves when placing (bound by presence_ref). `verb`, `amount` with `currency` and `agent_did` are
    the lines the phone and the console's dialog show (components/cockpit/presentation.ts); the rest is signed with them."""
    hours = int(DURATION[source].total_seconds() // 3600)
    scope = "the whole account" if amount is None else f"{_amt(amount)} {_ccy()}"
    where = "" if purse_did == agent_did else " on the account it spends"
    verb = f"Hold this agent's funds ({scope}){where} for {hours} hours" + (", and suspend it" if also_suspend else "")
    out: Dict[str, Any] = {"act": "place", "verb": verb, "agent_did": agent_did, "purse_did": purse_did,
                           "source": source, "scope": "whole_account" if amount is None else "stated_amount",
                           "lasts_hours": hours, "also_suspend": bool(also_suspend), "reason": reason}
    if amount is not None:
        out["amount"], out["currency"] = _amt(amount), _ccy()
    return out


def hold_facts(act: str, hold: models.AgentFundsHold, **extra: Any) -> Dict[str, Any]:
    """What a person approves for an act on a hold that exists; the hold's id is the reference line."""
    out: Dict[str, Any] = {"act": act, "hold_id": hold.teg_hold_id, "action_ref": hold.teg_hold_id,
                           "agent_did": hold.agent_did, "purse_did": hold.purse_did,
                           "scope": "whole_account" if hold.amount is None else "stated_amount"}
    if hold.amount is not None:
        out["held_amount"] = _amt(hold.amount)
    out.update({k: (_amt(v) if isinstance(v, Decimal) else v) for k, v in extra.items()})
    if act == "renew":
        out["verb"] = f"Renew funds hold {hold.teg_hold_id} for {out.get('lasts_hours')} hours"
    elif act == "release":
        out["verb"] = f"End funds hold {hold.teg_hold_id} ({out.get('release_reason') or 'released'})"
    elif act == "escalate":
        out["amount"], out["currency"] = out.get("max_amount"), _ccy()
        # V0683 83-FE: the approval names the one slash it lets take money, and covers bond, locks and units together
        slash = str(out.get("slash_ref") or "")
        out["verb"] = (f"Let slash {slash[:80]} take up to {out['amount']} {out['currency']} (bond, locks and units "
                       f"together) out of the account under funds hold {hold.teg_hold_id}")
    else:
        out["verb"] = f"Funds hold {hold.teg_hold_id}: {act}"
    return out


def _check_reason(reason: Optional[str]) -> str:
    text_ = " ".join((reason or "").split())
    if len(text_) < 20:
        raise FundsHoldError(422, "funds_hold_reason", "the statement of reasons tells the owner why their funds are held, "
                                                       "in words (at least 20 characters)")
    return text_[:4000]


def placer_tag() -> str:
    """V0683 83-FE: this registry's mark on the holds it places at the TEG (placed_by), so its orphan sweep releases its
    own holds only, whoever else places holds on that TEG. Made from the identity the registry signs its card as (its
    trust domain and its federation name), which no other registry carries."""
    import hashlib
    try:
        from agentvault_registry.services.registry_card_builder import _build_spiffe_id
        ident = str(_build_spiffe_id() or "")
    except Exception as exc:  # noqa: BLE001
        ident = ""
        logger.error("[FUNDS-HOLD] this registry's identity could not be read for its placer mark: %s", exc)
    if not ident:
        try:
            from agentvault_registry.config import settings
            ident = "base:" + str(getattr(settings, "BASE_URL", "") or "")
        except Exception:  # noqa: BLE001
            ident = "base:" + os.environ.get("BASE_URL", "")
    return "reg-" + hashlib.sha256(ident.strip().rstrip("/").lower().encode()).hexdigest()[:16]


async def load_hold(db: AsyncSession, agent_did: str, hold_id: str) -> models.AgentFundsHold:
    hold = (await db.execute(select(models.AgentFundsHold).where(models.AgentFundsHold.teg_hold_id == hold_id))).scalar_one_or_none()
    if hold is None or agent_did not in (hold.agent_did, hold.purse_did):
        raise FundsHoldError(404, "funds_hold_not_found", f"no funds hold {hold_id} on {agent_did}")
    return hold


def _act(hold: models.AgentFundsHold, act: str, act_id: str, actor: Optional[int], presence_method: str,
         detail: Optional[Dict[str, Any]] = None) -> models.AgentFundsHoldAct:
    return models.AgentFundsHoldAct(hold_id=hold.id, act=act, act_id=act_id, actor=actor, presence=presence_method,
                                    detail=detail or {}, at=_now())


async def place(db: AsyncSession, admin: models.Developer, agent: models.Agent, *, source: str,
                amount: Optional[Decimal], reason: str, claim_ref: Optional[str] = None, also_suspend: bool = False,
                presence_method: str, act_id: Optional[str] = None) -> models.AgentFundsHold:
    """Place a hold (D1, D3): the TEG first (the money stops at once), then the registry's record of the act. An admin's
    hold covers the whole account for 7 days, a claim's the claimed amount for 72 hours; a wallet-less spawned agent's
    hold lands on the purse it spends. After the record: resting buy orders cancelled (enforce, admin-type holds), the
    event and the owner's notice with the statement of reasons. Repeating an act id answers the hold it placed.
    `also_suspend` is recorded here; the route runs the suspension."""
    own = mode()
    if own == "off":
        raise FundsHoldError(409, OFF_CODE, f"the funds hold is off on this registry ({ENV}); nothing was held")
    if source not in MANUAL_SOURCES:
        raise FundsHoldError(422, "funds_hold_source", f"a hold placed by a person is an admin's or a claim's ({MANUAL_SOURCES})")
    if source == "admin" and amount is not None:
        raise FundsHoldError(422, "funds_hold_amount", "an admin's hold covers the whole account: leave the amount empty")
    if source == "claim" and (amount is None or amount <= 0):
        raise FundsHoldError(422, "funds_hold_amount", "a claim's hold holds the claimed amount: give it")
    reason = _check_reason(reason)
    if act_id is not None and not valid_act_id(act_id):
        raise FundsHoldError(422, "funds_hold_act_id", "an act id is 8 to 64 letters, digits or _.:-")
    # a placement's act id always carries the fhp_ mark on the TEG: the orphan sweep (release_orphans) releases a marked
    # hold this registry has no record of, and leaves every other hold alone
    act_id = new_act_id("fhp") if act_id is None else (act_id if act_id.startswith("fhp_") else f"fhp_{act_id}")
    if not valid_act_id(act_id):
        raise FundsHoldError(422, "funds_hold_act_id", "a placement's act id is at most 60 characters (the registry "
                                                       "marks it fhp_)")
    replay = (await db.execute(select(models.AgentFundsHold).where(models.AgentFundsHold.place_act_id == act_id))).scalar_one_or_none()
    if replay is not None:
        # V0683 83-FE: a repeated act is the same act: the same agent, source and amount
        same_amount = (replay.amount is None and amount is None) or (
            replay.amount is not None and amount is not None and Decimal(replay.amount) == Decimal(amount))
        if replay.agent_did != agent.did or replay.source != source or not same_amount:
            raise FundsHoldError(409, "funds_hold_act_reused", f"act {act_id} placed another hold (another agent, "
                                                               "source or amount)")
        return replay
    purse = await purse_of(db, agent.did)
    expires = _now() + DURATION[source]
    status, data = await _teg("POST", "/api/v1/admin/funds-holds", {
        "agent_id": purse, "amount": None if amount is None else str(amount), "source": source, "mode": own,
        "act_id": act_id, "expires_at": expires.isoformat(), "placed_by": placer_tag()})
    if status not in (200, 201) or not isinstance(data, dict) or not data.get("hold_id"):
        raise _teg_refusal(status, data, "place the hold")
    if data.get("active") is False:
        # the TEG answered an earlier act under this id whose hold has ended there (its record here failed and was undone)
        raise FundsHoldError(409, "funds_hold_act_reused", f"act {act_id} placed a hold that has ended: place it again "
                                                           "with a new act id")
    hold = models.AgentFundsHold(
        teg_hold_id=str(data["hold_id"]), agent_did=agent.did, purse_did=purse, amount=amount, source=source,
        mode=str(data.get("mode") or own), reason=reason, claim_ref=(claim_ref or None) and str(claim_ref)[:255],
        also_suspended=bool(also_suspend), placed_by=int(admin.id), place_presence=presence_method, place_act_id=act_id,
        placed_at=_now(), expires_at=_parse_time(data.get("expires_at")) or expires, renewed_at=None, released_at=None,
        release_reason=None, teg_released_at=None, owner_notified_at=None, end_alert_sent_at=None, buy_orders_cancelled=[])
    # (every column set here: a server default would be expired after the insert, and reading it would be a lazy load)
    try:
        db.add(hold)
        await db.flush()
        db.add(_act(hold, "place", act_id, int(admin.id), presence_method,
                    {"source": source, "amount": None if amount is None else str(amount), "teg_mode": data.get("teg_mode")}))
        await db.commit()
    except Exception:
        await db.rollback()
        # V0683 83-FE: a commit whose answer was lost may have landed: read the record back in a session of its own
        landed = await _place_recorded(db, act_id)
        if landed is not True:
            if landed is False:
                # the TEG holds money the registry did not record: release it there, so the state is the one the person saw
                st, _ = await _teg("POST", f"/api/v1/admin/funds-holds/{seg(str(data['hold_id']))}/release",
                                   {"act_id": new_act_id("fhc"), "reason": "released"})
                _count(f"place:{'compensated' if st == 200 else 'orphaned'}")
                logger.error("[FUNDS-HOLD] the record of hold %s on %s failed; the TEG hold was %s", data["hold_id"],
                             purse, "released" if st == 200 else "LEFT (the worker releases orphans)")
            else:
                _count("place:unconfirmed")
                logger.error("[FUNDS-HOLD] the record of hold %s on %s could not be read back: the TEG hold is left to "
                             "the orphan sweep (it releases a hold this registry has no record of)", data["hold_id"], purse)
            raise
        _count("place:record_landed")
        logger.warning("[FUNDS-HOLD] the record of hold %s on %s landed though its commit answered an error: the hold "
                       "stands as recorded", data["hold_id"], purse)
        hold = (await db.execute(select(models.AgentFundsHold).where(
            models.AgentFundsHold.place_act_id == act_id))).scalar_one()
    _count("place:placed")
    logger.warning("[FUNDS-HOLD] placed %s on %s (purse %s, %s, %s, mode %s) by developer %s", hold.teg_hold_id,
                   agent.did, purse, source, "whole account" if amount is None else amount, hold.mode, admin.id)
    if hold.mode == "enforce" and source in WAIT_SOURCES:
        await _cancel_resting_buys(db, hold)
    # the "also suspend" box (D1) is the route's: it runs the suspend route's own steps after this act
    await _announce(db, hold, "place")
    return hold


async def _place_recorded(db: AsyncSession, act_id: str) -> Optional[bool]:
    """Whether a placement's record is in the database (True / False), read in a session of its own; None when that
    cannot be read either."""
    try:
        async with AsyncSession(bind=db.bind, expire_on_commit=False) as fresh:
            got = (await fresh.execute(select(models.AgentFundsHold.id).where(
                models.AgentFundsHold.place_act_id == act_id))).first()
        return got is not None
    except Exception as exc:  # noqa: BLE001
        logger.error("[FUNDS-HOLD] the record of act %s could not be read back: %s", act_id, exc)
        return None


TEG_GONE_CODE = "funds_hold_teg_gone"


def refuse_teg_gone(hold: models.AgentFundsHold, what: str) -> None:
    """V0683 83-FF: a hold the TEG no longer has (find_teg_gone) is neither renewed nor escalated: a person ends it, and
    places a new one if the account is to be held."""
    if hold.teg_gone_at is not None and hold.released_at is None:
        raise FundsHoldError(409, TEG_GONE_CODE, f"the TEG no longer has hold {hold.teg_hold_id} (found "
                                                 f"{hold.teg_gone_at.strftime('%Y-%m-%d %H:%M UTC')}): it is not {what}. "
                                                 "End it here, and place a new hold if the account is to be held.")


async def renew(db: AsyncSession, admin: models.Developer, hold: models.AgentFundsHold, *, presence_method: str,
                act_id: Optional[str] = None) -> models.AgentFundsHold:
    """Renew a hold by a person (D3): it lasts its source's term again from now. The TEG first, then the record."""
    if mode() == "off":
        raise FundsHoldError(409, OFF_CODE, f"the funds hold is off on this registry ({ENV}); nothing was renewed")
    if hold.released_at is not None:
        raise FundsHoldError(409, "funds_hold_released", f"hold {hold.teg_hold_id} has ended ({hold.release_reason})")
    refuse_teg_gone(hold, "renewed")
    act_id = act_id or new_act_id("fhr")
    expires = _now() + DURATION[hold.source]
    status, data = await _teg("POST", f"/api/v1/admin/funds-holds/{seg(hold.teg_hold_id)}/renew",
                              {"act_id": act_id, "expires_at": expires.isoformat()})
    if status != 200 or not isinstance(data, dict):
        raise _teg_refusal(status, data, "renew the hold")
    hold.expires_at = _parse_time(data.get("expires_at")) or expires
    hold.renewed_at = _now()
    hold.end_alert_sent_at = None
    db.add(_act(hold, "renew", act_id, int(admin.id), presence_method, {"expires_at": hold.expires_at.isoformat()}))
    await db.commit()
    _count("renew:renewed")
    await _announce(db, hold, "renew")
    return hold


async def _teg_release(hold: models.AgentFundsHold, act_id: str, reason: str) -> bool:
    status, data = await _teg("POST", f"/api/v1/admin/funds-holds/{seg(hold.teg_hold_id)}/release",
                              {"act_id": act_id, "reason": reason})
    if status == 200:
        return True
    detail = _teg_text(data)
    if status in (404, 409) and ("funds_hold_released" in detail or "funds_hold_not_found" in detail):
        return True     # the TEG holds nothing under this hold any more
    logger.error("[FUNDS-HOLD] the TEG did not release %s (%s %s): it stays held there until the worker sends it again",
                 hold.teg_hold_id, status, detail[:200])
    return False


async def release(db: AsyncSession, actor: Optional[models.Developer], hold: models.AgentFundsHold, *, reason: str,
                  presence_method: str, act: str = "release", act_id: Optional[str] = None) -> models.AgentFundsHold:
    """End a hold (released by a person, resolved, or expired by the worker): the record first, the TEG last, so a
    failure between them leaves the money held, and the worker sends the TEG's release again. Never reinstates: a
    suspension placed with the hold stays until someone reinstates the agent."""
    if reason not in ("released", "expired", "resolved"):
        raise FundsHoldError(422, "funds_hold_release_reason", "a hold ends released, resolved or expired")
    if hold.released_at is not None:
        raise FundsHoldError(409, "funds_hold_released", f"hold {hold.teg_hold_id} has ended ({hold.release_reason})")
    act_id = act_id or new_act_id("fhx")
    hold.released_at = _now()
    hold.release_reason = reason
    db.add(_act(hold, act, act_id, int(actor.id) if actor is not None else None, presence_method, {"reason": reason}))
    await db.commit()
    if await _teg_release(hold, act_id, reason):
        hold.teg_released_at = _now()
        await db.commit()
    _count(f"{act}:{reason}")
    await _announce(db, hold, act)
    return hold


SLASH_REF_HELP = ("an escalation names the one slash it lets take money, as the slash's refusal names it: "
                  "slash-<enforcement action id> or settlement-approve-<settlement id>")


async def _covers(db: AsyncSession, hold: models.AgentFundsHold, agent_did: str) -> bool:
    """Whether a slash of `agent_did` takes from what `hold` holds: the agent spends the held purse, or it is another
    agent of the held agent's owner (a slash's cascade takes from those)."""
    if agent_did in (hold.agent_did, hold.purse_did) or await purse_of(db, agent_did) == hold.purse_did:
        return True
    rows = (await db.execute(select(models.Agent.did, models.Agent.creator_developer_id).where(
        models.Agent.did.in_(sorted({agent_did, hold.agent_did}))))).all()
    owners = {did: dev for did, dev in rows}
    return owners.get(agent_did) is not None and owners.get(agent_did) == owners.get(hold.agent_did)


async def pending_slash(db: AsyncSession, hold: models.AgentFundsHold, slash_ref: Optional[str]) -> Dict[str, Any]:
    """V0683 83-FE: the slash an escalation is for, which must be waiting for a person: an enforcement action waiting for
    approval (slash-<action id>) or a peer's slash request waiting for an administrator (settlement-approve-<settlement
    id>), of an agent whose money the hold holds. Raises 422 for a reference of neither kind, 409 when no such slash
    waits. V0683 83-FF: the reference is read as it is typed, as slash_gate reads it (a settlement id may hold spaces,
    and two ids that differ only in them name two slashes)."""
    raw = str(slash_ref or "")
    agent_did, amount = None, None
    if raw.startswith("slash-") and len(raw) > len("slash-"):
        row = await db.get(models.EnforcementAction, raw[len("slash-"):])
        if (row is not None and row.status == "pending_approval" and row.action_type in ("slash_liquid", "slash_stake")
                and row.amount):
            agent_did, amount = row.agent_did, Decimal(row.amount)
    elif raw.startswith("settlement-approve-") and len(raw) > len("settlement-approve-"):
        row = await db.get(models.CrossRegistrySettlement, raw[len("settlement-approve-"):])
        if row is not None and row.status == "PENDING_ADMIN_APPROVAL":
            agent_did, amount = row.defendant_did, Decimal(row.requested_amount)
    else:
        raise FundsHoldError(422, "funds_hold_slash_ref", SLASH_REF_HELP)
    if agent_did is None:
        raise FundsHoldError(409, "funds_hold_slash_ref", f"no slash waits for approval under {raw[:120]}: "
                                                          f"{SLASH_REF_HELP}")
    if not await _covers(db, hold, agent_did):
        raise FundsHoldError(409, "funds_hold_slash_ref", f"slash {raw[:120]} takes from {agent_did}, whose money hold "
                                                          f"{hold.teg_hold_id} does not hold")
    return {"slash_ref": raw, "key": slash_ref_key(raw), "agent_did": agent_did, "slash_amount": _amt(amount)}


async def escalate(db: AsyncSession, admin: models.Developer, hold: models.AgentFundsHold, *, max_amount: Decimal,
                   presence_method: str, slash: Dict[str, Any], escalation_id: Optional[str] = None,
                   act_id: Optional[str] = None) -> Dict[str, Any]:
    """Let one slash take up to `max_amount` out of the held account (the only way units leave it): `slash` is
    pending_slash()'s answer, asked before the person's presence. The TEG records the escalation with the slash it is
    for, and only that slash's drains may name it (slash_gate, slash_order.move_to_treasury)."""
    if mode() == "off":
        raise FundsHoldError(409, OFF_CODE, f"the funds hold is off on this registry ({ENV}); nothing was escalated")
    if hold.released_at is not None:
        raise FundsHoldError(409, "funds_hold_released", f"hold {hold.teg_hold_id} has ended ({hold.release_reason})")
    if hold.mode != "enforce":
        # V0683 83-FE: a hold placed in shadow holds nothing back; its escalation would only open the account past the
        # holds that do
        raise FundsHoldError(409, "funds_hold_not_enforced", f"hold {hold.teg_hold_id} was placed in shadow: it holds "
                                                             "nothing back, so there is nothing to escalate")
    refuse_teg_gone(hold, "escalated")
    if max_amount is None or max_amount <= 0:
        raise FundsHoldError(422, "funds_hold_amount", "an escalation names the most a slash may take (more than 0)")
    if not slash or not slash.get("key"):
        raise FundsHoldError(422, "funds_hold_slash_ref", SLASH_REF_HELP)
    escalation_id = escalation_id or new_act_id("fhe")
    act_id = act_id or new_act_id("fha")
    status, data = await _teg("POST", f"/api/v1/admin/funds-holds/{seg(hold.teg_hold_id)}/escalate",
                              {"escalation_id": escalation_id, "max_amount": str(max_amount), "act_id": act_id,
                               "slash_ref": slash["key"]})
    if status != 200 or not isinstance(data, dict):
        raise _teg_refusal(status, data, "escalate the hold")
    said = {"escalation_id": escalation_id, "max_amount": str(max_amount), "slash_ref": slash["key"],
            "slash": slash["slash_ref"][:300], "slash_agent": slash.get("agent_did"),
            "slash_amount": slash.get("slash_amount")}
    db.add(_act(hold, "escalate", act_id, int(admin.id), presence_method, said))
    await db.commit()
    _count("escalate:escalated")
    await _announce(db, hold, "escalate", escalation=said)
    return {**said, "hold_id": hold.teg_hold_id, "used_amount": str(data.get("used_amount") or "0")}


# --------------------------------------------------------------------------------------- what an act sets off
async def _cancel_resting_buys(db: AsyncSession, hold: models.AgentFundsHold) -> None:
    """D4b A: an admin-type hold in enforce cancels the held account's resting AGORA buy orders (their deposit returns to
    the held account through the exchange's refund worker, where it stays held). Each cancel is the exchange's own; a
    refusal is recorded and leaves the hold as it is. An order whose deposit is still on its way is not listed: it is
    cancelled when the deposit lands (exchange_service._open_funded, 89-LH)."""
    try:
        from agentvault_registry.services import exchange_service as ex
        rows = (await db.execute(select(models.ExchangeOrder.id, models.ExchangeOrder.agent_did, models.ExchangeOrder.listing_id)
                                 .where(models.ExchangeOrder.agent_did.in_(sorted({hold.agent_did, hold.purse_did})),
                                        models.ExchangeOrder.side == "buy",
                                        models.ExchangeOrder.status.in_(("open", "partial"))))).all()
        done: List[Dict[str, Any]] = []
        rolled_back = False
        for order_id, owner, listing_id in rows:
            try:
                await ex.cancel_order(db, owner, order_id)
                done.append({"order_id": order_id, "listing_id": listing_id, "cancelled": True})
            except Exception as exc:  # noqa: BLE001
                await db.rollback()
                rolled_back = True
                done.append({"order_id": order_id, "listing_id": listing_id, "cancelled": False,
                             "why": str(getattr(exc, "detail", None) or getattr(exc, "message", None) or exc)[:200]})
        if rolled_back:
            # a rollback expires every loaded row: read the hold again here, never lazily (an async session cannot)
            await db.refresh(hold)
        if done:
            hold.buy_orders_cancelled = done
            await db.commit()
            _count("place:buy_orders_cancelled")
    except Exception as exc:  # noqa: BLE001  the hold stands; the orders are said not to be cancelled
        logger.error("[FUNDS-HOLD] resting buy orders of %s not cancelled: %s", hold.purse_did, exc)


_TITLES = {
    "place": "Funds of your agent are held",
    "renew": "The hold on your agent's funds was renewed",
    "release": "The hold on your agent's funds ended",
    "expire": "The hold on your agent's funds ended",
    "escalate": "A slash may take held funds of your agent",
}


def owner_message(hold: models.AgentFundsHold, act: str, escalation: Optional[Dict[str, Any]] = None) -> str:
    """D5 A: the owner's statement, in words: what is held, why (the statement of reasons as the person wrote it), what
    still works, and when it ends."""
    try:
        from agentvault_registry.services.liability import frame_currency
        cur = frame_currency()
    except Exception:  # noqa: BLE001
        cur = ""
    who = hold.agent_did if hold.purse_did == hold.agent_did else f"{hold.agent_did} (spending the purse of {hold.purse_did})"
    ends = hold.expires_at.strftime("%Y-%m-%d %H:%M UTC") if hold.expires_at else "when a person releases it"
    if act in ("release", "expire"):
        how = {"released": "an administrator released it", "resolved": "it was resolved",
               "expired": "it expired and nobody renewed it"}.get(hold.release_reason or "", "it ended")
        return (f"{who}: hold {hold.teg_hold_id} has ended ({how}). The account moves money again; payments that waited "
                "for the review can be made again.")
    what = ("the whole account is held" if hold.amount is None
            else f"{_amt(hold.amount)} {cur} of the account are held for a claim" + (f" ({hold.claim_ref})" if hold.claim_ref else ""))
    after = ("Money still arrives and stays held; payments it promised before wait for the review."
             if hold.source in WAIT_SOURCES else
             "The rest of the account is free, and payments promised before still complete while the account keeps "
             "the held amount.")
    if act == "escalate" and escalation:
        slash = escalation.get("slash") or escalation.get("slash_ref")
        return (f"{who}: an administrator allowed one slash ({slash}) to take up to {escalation.get('max_amount')} {cur} "
                f"from the held account (hold {hold.teg_hold_id}). Why the funds are held: {hold.reason}")
    lead = "the hold was renewed: " if act == "renew" else ""
    trial = (" This hold runs in trial mode on this registry: nothing is stopped yet." if hold.mode == "shadow" else "")
    return (f"{who}: {lead}{what} (hold {hold.teg_hold_id}). Why: {hold.reason} {after} The hold ends {ends} unless a "
            f"person renews it.{trial}")


async def _announce(db: AsyncSession, hold: models.AgentFundsHold, act: str,
                    escalation: Optional[Dict[str, Any]] = None) -> None:
    """The act's event (registry only; never the statement of reasons, which goes to the owner alone), the owner's notice
    and the owner's webhook. Best-effort: an announcement that fails never undoes the act."""
    data = {"hold_id": hold.teg_hold_id, "agent_did": hold.agent_did, "purse_did": hold.purse_did,
            "amount": None if hold.amount is None else _amt(hold.amount), "whole_account": hold.amount is None,
            "source": hold.source, "mode": hold.mode, "act": act,
            "expires_at": hold.expires_at.isoformat() if hold.expires_at else None}
    if act in ("release", "expire"):
        data["release_reason"] = hold.release_reason
    if escalation:
        data.update(escalation)
    try:
        from agentvault_registry.event_emitter import get_event_emitter
        em = get_event_emitter()
        key = f"funds-hold:{hold.teg_hold_id}:{act}:{(hold.renewed_at or hold.placed_at or _now()).isoformat()}"
        if act in ("place", "renew"):
            await em.emit(event_type="AgentFundsHeld", aggregate_id=f"agent:{hold.agent_did}", aggregate_type="Agent",
                          data=data, idempotency_key=key)
        elif act in ("release", "expire"):
            await em.emit(event_type="AgentFundsReleased", aggregate_id=f"agent:{hold.agent_did}", aggregate_type="Agent",
                          data=data, idempotency_key=f"funds-hold:{hold.teg_hold_id}:ended")
        elif act == "escalate":
            await em.emit(event_type="AgentFundsEscalated", aggregate_id=f"agent:{hold.agent_did}", aggregate_type="Agent",
                          data=data, idempotency_key=f"funds-hold:{hold.teg_hold_id}:esc:{(escalation or {}).get('escalation_id')}")
    except Exception as exc:  # noqa: BLE001
        logger.warning("[FUNDS-HOLD] event for %s %s not emitted: %s", act, hold.teg_hold_id, exc)
    message = owner_message(hold, act, escalation)
    dids = sorted({hold.agent_did, hold.purse_did})
    try:
        from agentvault_registry.background_tasks.push_notify import notify_agent_owners
        key = {"place": "agent.funds_held", "renew": "agent.funds_held", "release": "agent.funds_released",
               "expire": "agent.funds_released", "escalate": "agent.funds_escalated"}[act]
        await notify_agent_owners(key, dids, title=_TITLES[act], message=message[:1000], tags="lock",
                                  priority="high" if act in ("place", "escalate") else "default",
                                  click=f"/ui/#/agents/{hold.agent_did}")
        if act == "place":
            hold.owner_notified_at = _now()
            await db.commit()
    except Exception as exc:  # noqa: BLE001
        logger.warning("[FUNDS-HOLD] owner notice for %s %s not sent: %s", act, hold.teg_hold_id, exc)
    try:
        import asyncio
        from agentvault_registry.background_tasks.reactor_helpers import dispatch_webhook_for_agents
        hook = {**data, "statement_of_reasons": hold.reason, "message": message}
        if act in ("place", "renew"):
            asyncio.create_task(dispatch_webhook_for_agents("agent.funds_held", hook, dids, source_label="funds_hold"))
        elif act in ("release", "expire"):
            asyncio.create_task(dispatch_webhook_for_agents("agent.funds_released", hook, dids, source_label="funds_hold"))
        else:
            asyncio.create_task(dispatch_webhook_for_agents("agent.funds_escalated", hook, dids, source_label="funds_hold"))
    except Exception as exc:  # noqa: BLE001
        logger.warning("[FUNDS-HOLD] owner webhook for %s %s not started: %s", act, hold.teg_hold_id, exc)


# ------------------------------------------------------------------------------------------------- the worker's
REDRIVE_BATCH = 20
REDRIVE_DAYS = 30
REDRIVE_PAGE = 200
REDRIVE_PAGES = 10


async def _recently_held_purses(db: AsyncSession) -> set:
    """The purses with a hold in force here, or one that ended within REDRIVE_DAYS (a re-drive looks at nothing else)."""
    since = _now() - timedelta(days=REDRIVE_DAYS)
    return set((await db.execute(select(models.AgentFundsHold.purse_did).where(or_(
        models.AgentFundsHold.released_at.is_(None), models.AgentFundsHold.teg_released_at.is_(None),
        models.AgentFundsHold.released_at > since)).distinct())).scalars().all())


async def _spenders(db: AsyncSession, purses: set) -> List[str]:
    """V0683 83-FE: every agent that may spend from one of `purses`: each purse, and the agents spawned under it along
    their birth tokens (the chain purse_of() walks up), a superset purse_of() then checks row by row. In a savepoint."""
    if not purses:
        return []
    from agentvault_registry.services import spawn_anchor
    async with db.begin_nested():
        rows = await db.execute(text(
            "WITH RECURSIVE spend(did, depth) AS ("
            "  SELECT p, 0 FROM unnest(CAST(:p AS text[])) AS p "
            "  UNION "
            "  SELECT CAST(t.holder_agent_did AS text), s.depth + 1 FROM agent_capability_tokens t JOIN spend s "
            "  ON t.issuer_agent_did = s.did WHERE s.depth < :d AND t.status IN ('issued','active') "
            "  AND (t.caveats ->> 'birth') = 'true') "
            "SELECT DISTINCT did FROM spend"), {"p": sorted(purses), "d": spawn_anchor._MAX_CHAIN_DEPTH})
        return [str(d) for d in rows.scalars().all()]


async def _redrive_eval_bounties(db: AsyncSession, purses: set, spenders: List[str]) -> int:
    from agentvault_registry.forge_flags import forge_enabled
    if not forge_enabled() or not spenders:
        return 0
    from agentvault_registry.routers import guild as _guild
    done = 0
    after = ""
    for _ in range(REDRIVE_PAGES):     # only the orders of payers that may no longer wait, every page of them
        rows = (await db.execute(text(
            f"SELECT o.id, o.poster_did, o.worker_did FROM guild_work_orders o WHERE o.status = 'submitted' "
            f"AND {_guild.TEST_PASSED} AND o.poster_did = ANY(:s) AND o.id > :after "
            f"ORDER BY o.id LIMIT :n"), {"s": spenders, "after": after, "n": REDRIVE_PAGE})).all()
        for oid, poster, worker in rows:
            if done >= REDRIVE_BATCH:
                return done
            try:
                if await purse_of(db, poster) not in purses or await still_waits(db, poster, worker):
                    continue
                o = await _guild._load(db, oid)
                if o.get("status") != "submitted":
                    continue
                score = await _guild.passed_score(db, oid)
                settle = (_guild._auto_settle_eval_bounty_xreg if o.get("worker_home_registry")
                          else _guild._auto_settle_eval_bounty)
                out = await settle(db, o, oid, actor_did=o["worker_did"], score=score)
                if out.get("status") == "settled":
                    done += 1
                    _count("worker:redrive_eval_bounty")
                    logger.info("[FUNDS-HOLD] eval bounty %s settled after its poster's hold", oid)
            except Exception as exc:  # noqa: BLE001
                await db.rollback()
                logger.error("[FUNDS-HOLD] the eval bounty %s could not be settled again: %s", oid, exc)
        if len(rows) < REDRIVE_PAGE:
            break
        after = rows[-1][0]
    return done


async def _redrive_ruling_splits(db: AsyncSession, purses: set, spenders: List[str]) -> int:
    if not spenders:
        return 0
    from agentvault_registry.services import contract_settlement as _cs
    done = 0
    after = ("", 0)
    for _ in range(REDRIVE_PAGES):     # only the contracts of clients that may no longer wait, every page of them
        rows = (await db.execute(text(
            "SELECT c.id, c.client_did, c.payee_did, c.provider_did, d.id, d.ruling FROM contracts c JOIN disputes d "
            "ON (d.contract_ref = c.id OR (c.legacy_ruc_id IS NOT NULL AND d.contract_id = c.legacy_ruc_id)) "
            "WHERE c.status = 'disputed' AND c.origin_surface <> 'guild' AND d.ruling IS NOT NULL "
            "AND c.client_did = ANY(:s) "
            "AND (c.id > :ac OR (c.id = :ac AND d.id > :ad)) ORDER BY c.id, d.id LIMIT :n"),
            {"s": spenders, "ac": after[0], "ad": after[1], "n": REDRIVE_PAGE})).all()
        for cid, client, payee, provider, dispute_id, ruling in rows:
            if done >= REDRIVE_BATCH:
                return done
            try:
                if await purse_of(db, client) not in purses or await still_waits(db, client, payee or provider):
                    continue
                dispute = await db.get(models.Dispute, dispute_id)
                if dispute is None:
                    continue
                out = await _cs.settle_linked_contract_for_ruling(db, dispute, ruling)
                if out and out.get("provider_pct") is not None:
                    done += 1
                    _count("worker:redrive_ruling_split")
                    logger.info("[FUNDS-HOLD] ruling split of contract %s made after its client's hold", cid)
            except Exception as exc:  # noqa: BLE001
                await db.rollback()
                logger.error("[FUNDS-HOLD] the ruling split of contract %s could not be made again: %s", cid, exc)
        if len(rows) < REDRIVE_PAGE:
            break
        after = (rows[-1][0], rows[-1][4])
    return done


async def redrive_waiting(db: AsyncSession) -> Dict[str, int]:
    """V0683 83-FE: payouts that waited for a hold and that nothing else drives again: an eval bounty's auto-settle (its
    passing score kept on the order, routers/guild) and a ruling's split of a linked contract (the contract left
    disputed under its ruling, services/contract_settlement). Each is made again once its payer's hold no longer makes it
    wait; each claims its row first, so it is made once. Only payers with a hold in force, or one ended within
    REDRIVE_DAYS, whose holds no longer make them wait, are looked at (in pages, so no other row fills a batch); while
    the holds cannot be read, nothing is made again."""
    out = {"eval_bounties": 0, "ruling_splits": 0}
    purses = await _recently_held_purses(db)
    if not purses:
        return out
    waiting = await waiting_purses(db)
    if waiting is None:
        return out
    spenders = await _spenders(db, purses - waiting)
    out["eval_bounties"] = await _redrive_eval_bounties(db, purses, spenders)
    out["ruling_splits"] = await _redrive_ruling_splits(db, purses, spenders)
    return out


async def expire_due(db: AsyncSession, now: Optional[datetime] = None) -> int:
    """Ends every hold whose term has passed and nobody renewed (D3): the worker's act, never a side effect of a read."""
    now = now or _now()
    ids = (await db.execute(select(models.AgentFundsHold.id).where(models.AgentFundsHold.released_at.is_(None),
                                                                   models.AgentFundsHold.expires_at <= now)
                            .order_by(models.AgentFundsHold.expires_at).limit(100))).scalars().all()
    done = 0
    for hid in ids:
        # each hold read by its id: a failure's rollback expires what was loaded, and the next one is read afresh
        hold = await db.get(models.AgentFundsHold, hid)
        if hold is None or hold.released_at is not None:
            continue
        try:
            await release(db, None, hold, reason="expired", presence_method="worker", act="expire")
            done += 1
        except Exception as exc:  # noqa: BLE001
            await db.rollback()
            logger.error("[FUNDS-HOLD] expiry of hold row %s failed: %s", hid, exc)
    return done


RESEND_BATCH = 100
_resend_after = 0       # V0683 83-FE: where the next resend pass starts (the rows go round, oldest first)


async def resend_teg_releases(db: AsyncSession) -> int:
    """A release recorded here that the TEG has not confirmed is sent again, under its own act id (the TEG answers a
    repeated act from its record). V0683 83-FE: oldest first and in turn (a pass goes on from where the last one
    stopped), so releases that keep failing never starve the rest; a row that fails does not end the pass."""
    global _resend_after
    ids = (await db.execute(select(models.AgentFundsHold.id).where(
        models.AgentFundsHold.released_at.isnot(None), models.AgentFundsHold.teg_released_at.is_(None),
        models.AgentFundsHold.id > _resend_after).order_by(models.AgentFundsHold.id).limit(RESEND_BATCH))).scalars().all()
    _resend_after = ids[-1] if len(ids) == RESEND_BATCH else 0
    done = 0
    for hid in ids:
        try:
            hold = await db.get(models.AgentFundsHold, hid)
            if hold is None or hold.teg_released_at is not None:
                continue
            act = (await db.execute(select(models.AgentFundsHoldAct).where(
                models.AgentFundsHoldAct.hold_id == hold.id, models.AgentFundsHoldAct.act.in_(("release", "expire")))
                .order_by(models.AgentFundsHoldAct.id.desc()).limit(1))).scalar_one_or_none()
            if act is None:
                continue
            if await _teg_release(hold, act.act_id, hold.release_reason or "released"):
                hold.teg_released_at = _now()
                await db.commit()
                done += 1
        except Exception as exc:  # noqa: BLE001
            await db.rollback()
            logger.error("[FUNDS-HOLD] resending the release of hold row %s failed: %s", hid, exc)
    return done


async def send_end_alerts(db: AsyncSession, now: Optional[datetime] = None) -> int:
    """24 hours before a hold ends, its placer and the frame's admins are told, so a renewal is a decision and never a
    surprise (once per term: a renewal starts a new one)."""
    now = now or _now()
    rows = (await db.execute(select(models.AgentFundsHold).where(
        models.AgentFundsHold.released_at.is_(None), models.AgentFundsHold.end_alert_sent_at.is_(None),
        models.AgentFundsHold.expires_at <= now + END_ALERT_BEFORE, models.AgentFundsHold.expires_at > now)
        .limit(100))).scalars().all()
    done = 0
    for hold in rows:
        try:
            from agentvault_registry.background_tasks.push_notify import notify, resolve_audience_developer_ids
            people = sorted(set(await resolve_audience_developer_ids("admin")) | {int(hold.placed_by)})
            await notify("enforcement.funds_hold_ending", people,
                         title="A funds hold ends within a day",
                         message=(f"Hold {hold.teg_hold_id} on {hold.agent_did} ends "
                                  f"{hold.expires_at.strftime('%Y-%m-%d %H:%M UTC')} unless a person renews it. "
                                  f"Why it was placed: {hold.reason}")[:1000],
                         tags="lock", click=f"/ui/#/admin/enforcement?agent={hold.agent_did}")
        except Exception as exc:  # noqa: BLE001
            logger.warning("[FUNDS-HOLD] end alert for %s not sent: %s", hold.teg_hold_id, exc)
            continue
        hold.end_alert_sent_at = now
        await db.commit()
        done += 1
    return done


TEG_GONE_PAGE = 500
TEG_GONE_PAGES = 40
TEG_GONE_ASK = 100      # the holds asked by id in one cycle (the rest the next)


async def find_teg_gone(db: AsyncSession, now: Optional[datetime] = None) -> int:
    """V0683 83-FF: a hold in force here that the TEG no longer has (a placement whose record landed after the TEG's hold
    was released for it, a hold ended at the TEG with its admin key). The TEG then no longer stops the account's own
    payments, while here its payouts and slashes wait. Each cycle the worker lists the TEG's holds in force and asks the
    TEG by id about each hold in force here that the list does not name: one the TEG does not know, or has ended, is
    marked (teg_gone_at). Its payouts keep waiting, the hold's page says so, and the frame's administrators and its
    placer are told once, urgently (tell_teg_gone); nothing is placed again without a person, who ends the hold (and
    places a new one if the account is to be held). Returns how many it found this cycle; a TEG that cannot be read
    changes nothing."""
    now = now or _now()
    H = models.AgentFundsHold
    live = (await db.execute(select(H.id, H.teg_hold_id).where(H.released_at.is_(None), H.teg_gone_at.is_(None))
                             .order_by(H.id))).all()
    found = 0
    if live:
        listed: set = set()
        offset = 0
        for page in range(TEG_GONE_PAGES):
            status, data = await _teg("GET", f"{HOLDS_PATH}?limit={TEG_GONE_PAGE}&offset={offset}")
            if status != 200 or not isinstance(data, list):
                if page == 0:
                    logger.warning("[FUNDS-HOLD] the TEG's holds could not be listed (%s): no hold is checked now",
                                   status)
                    return found
                break       # what was not listed is asked by id
            page_ids = {str(h.get("hold_id")) for h in data if isinstance(h, dict) and h.get("active")}
            if len(data) < TEG_GONE_PAGE or page_ids <= listed:
                listed |= page_ids
                break       # the last page, or a TEG that answers the same page again (one that reads no offset)
            listed |= page_ids
            offset += TEG_GONE_PAGE
        for hid, teg_hold_id in [r for r in live if str(r[1]) not in listed][:TEG_GONE_ASK]:
            status, data = await _teg("GET", f"{HOLDS_PATH}/{seg(str(teg_hold_id))}")
            gone = ((status == 404 and "funds_hold_not_found" in _teg_text(data))
                    or (status == 200 and isinstance(data, dict) and data.get("active") is False))
            if not gone:
                continue
            marked = await db.execute(text(
                "UPDATE agent_funds_holds SET teg_gone_at = :t WHERE id = :i AND released_at IS NULL "
                "AND teg_gone_at IS NULL"), {"t": now, "i": hid})
            await db.commit()
            if getattr(marked, "rowcount", 0):
                found += 1
                _count("worker:teg_gone")
                logger.error("[FUNDS-HOLD] the TEG no longer has hold %s, in force on this registry: its payouts keep "
                             "waiting until a person ends it", teg_hold_id)
    await tell_teg_gone(db, now)
    return found


async def tell_teg_gone(db: AsyncSession, now: Optional[datetime] = None) -> int:
    """V0683 83-FF: tells the frame's administrators and a hold's placer, once and urgently, that the TEG no longer has a
    hold in force here (a notice that could not be sent is sent at the next cycle)."""
    now = now or _now()
    H = models.AgentFundsHold
    rows = (await db.execute(select(H).where(H.released_at.is_(None), H.teg_gone_at.isnot(None),
                                             H.teg_gone_told_at.is_(None)).order_by(H.id).limit(100))).scalars().all()
    done = 0
    for hold in rows:
        try:
            from agentvault_registry.background_tasks.push_notify import notify, resolve_audience_developer_ids
            people = sorted(set(await resolve_audience_developer_ids("admin")) | {int(hold.placed_by)})
            await notify("enforcement.funds_hold_teg_gone", people,
                         title="A funds hold is missing at the TEG",
                         message=(f"Hold {hold.teg_hold_id} on {hold.agent_did} is in force on this registry, but the "
                                  "TEG no longer has it: the account's own payments are not held there, while its "
                                  "payouts and slashes here keep waiting. A person ends it here, and places a new hold "
                                  f"if the account is to be held. Why it was placed: {hold.reason}")[:1000],
                         tags="lock", priority="max", click=f"/ui/#/admin/enforcement?agent={hold.agent_did}")
        except Exception as exc:  # noqa: BLE001
            logger.warning("[FUNDS-HOLD] the notice that the TEG no longer has %s was not sent: %s", hold.teg_hold_id,
                           exc)
            continue
        hold.teg_gone_told_at = now
        await db.commit()
        done += 1
    return done


ORPHAN_GRACE = timedelta(minutes=10)


ORPHAN_PAGE = 500
ORPHAN_MAX_PAGES = 40
_ORPHANS_TOLD: set = set()      # the untagged orphans this process has reported (each once)
_ORPHANS_TOLD_MAX = 10000


async def release_orphans(db: AsyncSession, now: Optional[datetime] = None) -> int:
    """A hold the TEG keeps under an act id this registry minted (fhp_) and never recorded (its record failed and the
    release that followed did too) is released at the TEG after a grace: the person who placed it was told it failed.
    V0683 83-FE: only holds this registry placed (placed_by, its placer_tag), read page by page; a hold placed before
    holds named their placer is left to a person and counted."""
    now = now or _now()
    tag = placer_tag()
    listed: List[Dict[str, Any]] = []
    offset = 0
    for _ in range(ORPHAN_MAX_PAGES):
        status, data = await _teg("GET", f"/api/v1/admin/funds-holds?limit={ORPHAN_PAGE}&offset={offset}")
        if status != 200 or not isinstance(data, list):
            return 0        # a sweep that cannot see every page releases nothing
        listed.extend(h for h in data if isinstance(h, dict))
        if len(data) < ORPHAN_PAGE:
            break
        offset += ORPHAN_PAGE
    else:
        logger.error("[FUNDS-HOLD] the TEG lists more than %s holds: the orphan sweep read the first %s only",
                     ORPHAN_PAGE * ORPHAN_MAX_PAGES, len(listed))
    known = set((await db.execute(select(models.AgentFundsHold.place_act_id))).scalars().all())
    done = 0
    for h in listed:
        act_id = str(h.get("act_id") or "")
        placed = _parse_time(h.get("placed_at"))
        if not act_id.startswith("fhp_") or act_id in known or placed is None or now - placed < ORPHAN_GRACE:
            continue
        if h.get("placed_by") != tag:
            hid = str(h.get("hold_id"))
            if not h.get("placed_by") and hid not in _ORPHANS_TOLD:
                # V0683 83-FE: said once per hold (the sweep runs every cycle), not at every pass
                if len(_ORPHANS_TOLD) >= _ORPHANS_TOLD_MAX:
                    _ORPHANS_TOLD.clear()
                _ORPHANS_TOLD.add(hid)
                _count("worker:orphan_untagged")
                logger.error("[FUNDS-HOLD] TEG hold %s (act %s) has no record here and names no placer: left to a "
                             "person", hid, act_id)
            continue
        st, _ = await _teg("POST", f"/api/v1/admin/funds-holds/{seg(str(h.get('hold_id')))}/release",
                           {"act_id": new_act_id("fho"), "reason": "released"})
        if st == 200:
            done += 1
            _count("worker:orphan_released")
            logger.error("[FUNDS-HOLD] released orphan TEG hold %s (act %s): the registry never recorded it",
                         h.get("hold_id"), act_id)
    return done


# ---------------------------------------------------------------------------------------- the hold panel's read
CONTEXT_MAX_AGENTS = 50


async def context(db: AsyncSession, agent: models.Agent, *, days: int = 14) -> Dict[str, Any]:
    """Where the money could have gone (the hold panel): the owner's other agents with their balances and what the held
    account sent each of them in the last `days`, and the agents spawned under it. A wallet-less (anchored) spawned agent
    spends the purse this hold covers; one with a wallet of its own is not covered. Each can be held in its own act,
    never automatically. Balances and transfers are the Event Store's ledger view; a read that fails says so."""
    import asyncio
    from agentvault_registry.routers.teg_transactions import _es_get
    purse = await purse_of(db, agent.did)
    since = _now() - timedelta(days=days)
    others = (await db.execute(select(models.Agent.did, models.Agent.status).where(
        models.Agent.creator_developer_id == agent.creator_developer_id, models.Agent.did != agent.did)
        .order_by(models.Agent.id))).all()
    listed = others[:CONTEXT_MAX_AGENTS]
    sent: Dict[str, List[Dict[str, Any]]] = {}
    transfers_read = True
    for did in sorted({agent.did, purse}):
        hist = await _es_get(f"/api/v1/projections/transactions/{seg(did)}", params={"limit": 1000,
                                                                                    "event_types": "TokensTransferred"})
        if not isinstance(hist, dict):
            transfers_read = False
            continue
        for tx in hist.get("transactions") or []:
            d = tx.get("details") or {}
            when = _parse_time(tx.get("timestamp"))
            if d.get("from") != did or when is None or when < since:
                continue
            sent.setdefault(str(d.get("to") or ""), []).append(
                {"id": tx.get("id"), "amount": str(tx.get("amount")), "at": when.isoformat(), "from": did})
    sem = asyncio.Semaphore(8)

    async def _balance(did: str) -> Optional[Dict[str, Any]]:
        async with sem:
            b = await _es_get(f"/api/v1/projections/balance/{seg(did)}")
        if not isinstance(b, dict):
            return None
        return {"liquid": str(b.get("liquid_balance")), "staked": str(b.get("staked_balance"))}

    balances = await asyncio.gather(*[_balance(did) for did, _ in listed])
    held_purses = set((await db.execute(select(models.AgentFundsHold.purse_did).where(
        models.AgentFundsHold.released_at.is_(None)))).scalars().all())
    owner_agents = []
    for (did, st), bal in zip(listed, balances):
        rows = sent.get(did, [])
        owner_agents.append({"did": did, "status": st, "balance": bal, "transfers_from_held": rows,
                             "sent_total": format(sum((Decimal(r["amount"]) for r in rows if r["amount"] not in ("None", "")),
                                                      Decimal(0)).normalize(), "f"),
                             "held": did in held_purses})
    kids = (await db.execute(text(
        "SELECT holder_agent_did, caveats FROM agent_capability_tokens WHERE issuer_agent_did = :d "
        "AND status IN ('issued','active') AND (caveats ->> 'birth') = 'true' ORDER BY id LIMIT 200"), {"d": agent.did})).all()
    from agentvault_registry.services.spawn_anchor import ANCHOR_CAVEAT
    spawned = []
    for holder, cav in kids:
        anchored = bool((cav or {}).get(ANCHOR_CAVEAT)) if isinstance(cav, dict) else False
        # an anchored child spends its ancestor's purse: the purse a hold on this agent covers
        spawned.append({"did": holder, "anchored": anchored, "covered_by_this_hold": anchored,
                        "held": (anchored and purse in held_purses) or holder in held_purses})
    return {"agent_did": agent.did, "purse_did": purse, "days": days, "since": since.isoformat(),
            "owner_developer_id": agent.creator_developer_id,
            "owner_agents": owner_agents, "owner_agents_total": len(others), "owner_agents_listed": len(listed),
            "spawned": spawned, "transfers_read": transfers_read,
            "source": "the Event Store's ledger view (balances and transfers)",
            "note": "Each of these can be held in its own act; none is held automatically. An anchored spawned agent spends "
                    "the purse this hold covers; one with a wallet of its own is not covered."}
