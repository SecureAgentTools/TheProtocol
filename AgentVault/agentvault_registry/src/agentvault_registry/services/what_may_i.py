"""V0690 90-MY: what may this agent do now?

The answer GET /api/v1/agents/me/authz gives beside the roles and the policy. Every number comes from the part the payment
gate reads itself (security.enforce_agent_spend and what it calls), so that there is one rule and this is its reading. It
never takes, counts, asks or writes anything, and it is a reading, not a promise: two payments at once are decided by the
gate.

`can_send_now` is the largest amount one local transfer passes with now, without anybody being asked: null where a part
that binds cannot be read (named in `not_known`; not known is not zero)."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_DOWN
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry import agent_delegation, models
from agentvault_registry.agent_authz import (
    ALL_PERMISSIONS, ROLE_PERMISSIONS, _geo_ok, agent_delegation_mode, agent_rbac_mode, local_registry_name, policy_row,
    resolve_agent_permissions, spend_rate_count,
)
from agentvault_registry.core.frame_currency import frame_currency

logger = logging.getLogger(__name__)

STEP = Decimal("0.000001")                 # the ledger's smallest unit
SMALLEST_PAYMENT = Decimal("0.01")         # the ledger refuses a payment under it (min_transfer_amount's default; no ledger sets it)
BALANCE_WAIT_SECONDS = 3.0                 # a payment client reads this answer before it starts: the ledger is not waited for longer
PAY = "teg.transfer"
OFF_HERE = "switched off on this registry"
_UNREAD = object()                          # a part that could not be read, as against one that is not there
_FIRST = ("balance", "day", "approval", "per_payment")    # which bound is named where two allow the same


def _plain(d: Optional[Decimal]) -> str:
    if d is None:
        return "?"
    s = format(Decimal(d), "f")
    return (s.rstrip("0").rstrip(".") if "." in s else s) or "0"


def _amount(v: Any) -> Optional[Decimal]:
    """A stated amount, or None where it cannot be read as one."""
    try:
        d = Decimal(str(v))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return d if d.is_finite() else None


def _num(d: Any) -> Optional[float]:
    return None if d is None else float(d)


def _iso(d: Any) -> Optional[str]:
    return d.isoformat() if d is not None else None


def _cut(amount: Any) -> Decimal:
    """What is left as the ledger can carry it: never under zero, never more than is there."""
    return max(Decimal(str(amount)), Decimal(0)).quantize(STEP, rounding=ROUND_DOWN)


def _next_hour() -> datetime:
    return datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)


def _switches() -> Dict[str, Callable[[], bool]]:
    """The acts a switch of this registry can take away, each asked the way its own door asks."""
    from agentvault_registry.core.staking_gate import staking_enabled
    from agentvault_registry.routers.contract_templates import templates_enabled
    from agentvault_registry.routers.phone_fabric import phone_fabric_enabled
    from agentvault_registry.routers.teg_integration import _fx_enabled
    from agentvault_registry.services.stock_card_builder import exchange_enabled
    return {"staking.manage": staking_enabled, "exchange.trade": exchange_enabled, "exchange.ipo": exchange_enabled,
            "exchange.vote": exchange_enabled, "fx.quote": _fx_enabled, "phone.use": phone_fabric_enabled,
            "contract.template.publish": templates_enabled}


class _Reading:
    """One answer being put together: what binds, what stops altogether, and what could not be read."""

    def __init__(self, db: AsyncSession):
        self.db = db
        self.not_known: List[str] = []
        self.binding_unread: List[str] = []       # unread parts the gate would refuse over
        # (largest amount that passes, code, in words, what to say where the limit itself is under the smallest payment)
        self.bounds: List[Tuple[Decimal, str, str, Optional[str]]] = []
        self.blocks: List[Tuple[str, str]] = []                # (code, in words): no amount passes

    async def part(self, name: str, what: Callable[[], Awaitable[Any]], *, binds: bool = False) -> Any:
        """One read in its own savepoint, so that a failed one never takes the others with it."""
        try:
            async with self.db.begin_nested():
                return await what()
        except Exception as exc:  # noqa: BLE001
            logger.warning("[WHAT-MAY-I] %s could not be read: %r", name, exc)
            self.unread(name, binds=binds)
            return _UNREAD

    def unread(self, name: str, *, binds: bool) -> None:
        if name not in self.not_known:
            self.not_known.append(name)
        if binds and name not in self.binding_unread:
            self.binding_unread.append(name)

    def bound(self, amount: Any, code: str, words: str, none: Optional[str] = None) -> None:
        """The largest amount the ledger can carry that does not pass `amount`."""
        d = _cut(amount)
        self.bounds.append((d, code, words, none if d < SMALLEST_PAYMENT else None))

    def block(self, code: str, words: str) -> None:
        self.blocks.append((code, words))

    def verdict(self) -> Tuple[Optional[Decimal], Optional[str], str, bool]:
        """(the largest amount that passes now, what set it, that in words, whether that limit itself is under the smallest
        payment): 0 where something stops it, None where unknown. A rest under the smallest payment is returned as it is."""
        if self.blocks:
            return Decimal(0), self.blocks[0][0], "; ".join(w for _c, w in self.blocks), False
        if self.binding_unread or not self.bounds:
            return None, None, "", False
        amount, code, words, none = min(self.bounds, key=lambda b: (b[0], _FIRST.index(b[1]) if b[1] in _FIRST else len(_FIRST)))
        return amount, code, none or words, none is not None


def not_worked_out() -> Dict[str, Any]:
    """The new fields where the whole reading failed: nothing is promised, and the sentence says so."""
    return {"can_send_now": None, "not_known": ["limits"],
            "summary": "What you can send now can not be worked out just now; payments may be refused."}


async def limits_now(db: AsyncSession, agent: models.Agent, *, request: Any = None,
                     act_principal: Optional[str] = None) -> Dict[str, Any]:
    """What this agent may do and spend now. `request` carries a presented permit (X-Capability-Token), `act_principal`
    the principal its token says it acts for; both bind the answer as they bind a payment."""
    from agentvault_registry.security import _paying_wallet, act_credential

    mode, dmode = agent_rbac_mode(), agent_delegation_mode()
    enforced = mode == "enforce"
    permit_binds = mode != "off" and dmode == "enforce"
    r = _Reading(db)
    did, units = agent.did, frame_currency()
    out: Dict[str, Any] = {"enforced": enforced, "units": units}

    # ── the permit presented with this call, and whose wallet pays ───────────────────────────────────────────────────
    cap: Optional[Dict[str, Any]] = None
    token = request.headers.get("X-Capability-Token") if request is not None else None
    if token and mode != "off" and dmode != "off":
        got = await r.part("permit", lambda: agent_delegation.read_capability(db, token, did), binds=permit_binds)
        if got is not _UNREAD:
            cap, why = got
            if cap is not None:
                request.state.ironkey_capability = cap      # the wallet rule below reads it there
                out["under_permit"] = cap["id"]
            elif permit_binds:
                r.block("permit", f"the permit presented with this call is refused ({why})")
    wallet = await r.part("wallet", lambda: _paying_wallet(db, did, request), binds=True)
    wallet = did if wallet is _UNREAD else wallet
    payers = [did] if wallet == did else [did, wallet]
    if wallet != did:
        out["paid_from"] = wallet

    # ── the owner's limits, the organization's ceiling ───────────────────────────────────────────────────────────────
    per_payment: List[Tuple[Decimal, str]] = []
    asks: List[Tuple[Decimal, bool, str]] = []               # (amount, from it on, who decides)
    day: List[Dict[str, Any]] = []
    windows: List[Tuple[str, int, str, bool]] = []           # (scope, limit, whose, binds)
    receivers: Dict[str, Any] = {"mode": None, "allow": None, "words": "No rule about receivers."}
    for payer in payers:
        own = payer == did
        whose = "your own policy" if own else "the wallet's policy"
        row = await r.part("spend_policy", lambda: policy_row(db, payer, own=own and wallet == did), binds=enforced)   # V0691 91-GL
        if row is not _UNREAD and row is not None:
            if row.max_per_tx is not None:
                per_payment.append((row.max_per_tx, whose))
            limit = row.require_approval_above
            if limit is not None:
                if own:
                    asks.append((limit, False, "your owner"))
                    if enforced:
                        r.bound(limit, "approval", "above it your owner decides")
                elif enforced:       # nobody can be asked in the wallet's name, so the gate refuses
                    r.bound(limit, "per_payment", "the wallet's approval threshold",
                            f"the wallet's approval threshold is {_plain(limit)}")
            if row.max_per_day is not None:
                entry = await _day(r, payer, row.max_per_day, whose, binds=enforced)
                if entry:
                    day.append(entry)
            if row.rate_per_hour is not None:
                windows.append((f"pol:{payer}", int(row.rate_per_hour), whose, enforced))
            if enforced and row.allowed_currencies and "*" not in row.allowed_currencies and units not in row.allowed_currencies:
                r.block("currency", f"{whose} does not allow {units}")
            if enforced and row.geo_allow and not _geo_ok(row.geo_allow):
                r.block("place", f"{whose} does not allow payments on {local_registry_name() or 'this registry'}")
            if own:
                receivers = _receivers(row)
                if enforced and row.counterparty_mode == "allowlist" and not row.counterparty_allow:
                    r.block("receivers", "your policy names no receiver")
            elif row.counterparty_mode not in (None, "any"):
                receivers["words"] += " The wallet that pays has a rule about receivers as well."

        ceiling = await r.part("organization", lambda: _ceiling(db, payer), binds=enforced)
        if ceiling is not _UNREAD and ceiling is not None:
            per_payment.append((ceiling, "your organization" if own else "the wallet's organization"))
    for amount, whose in per_payment:
        if enforced:
            r.bound(amount, "per_payment", f"the limit for one payment of {whose}",
                    f"{whose} allows {_plain(amount)} for one payment")

    # ── what the token's principal attached (a grant from another registry) ──────────────────────────────────────────
    if act_principal and act_principal.startswith("agent:"):
        got = await r.part("delegation", lambda: act_credential(db, act_principal, did), binds=enforced)
        if got is not _UNREAD and isinstance(got[1], dict):
            cred, cav = got
            _caveats(r, cav, "the grant you act under", units, per_payment, binds=enforced)
            if cav.get("rate_per_hour") is not None:
                windows.append((f"xcred:{cred}", int(cav["rate_per_hour"]), "the grant you act under", enforced))

    # ── the presented permit's own bounds ────────────────────────────────────────────────────────────────────────────
    if cap is not None and permit_binds:
        cav = cap.get("caveats") or {}
        _caveats(r, cav, "the permit", units, per_payment, binds=True)
        if cap.get("currency") and cap["currency"] != units:
            r.block("currency", f"the permit is for {cap['currency']}")
        left = await r.part("permit", lambda: agent_delegation.permit_left(db, cap["id"]), binds=True)
        if left is not _UNREAD:
            if left["budget_left"] is not None:
                budget = _cut(left["budget_left"])
                r.bound(budget, "permit_budget", "what is left of the permit's budget",
                        "the permit's budget is used up" if budget <= 0 else None)
            if left["uses_left"] == 0:
                r.block("permit", "the permit's uses are used up")
        for rid, limit in cap.get("rates") or []:
            windows.append((f"cap:{rid}", int(limit), "the permit", True))
        if cav.get("counterparty_allow"):
            receivers["words"] += " Under this permit only the receivers it names."

    # ── the role that may pay ────────────────────────────────────────────────────────────────────────────────────────
    perms = await r.part("permissions", lambda: resolve_agent_permissions(db, did, act_principal), binds=enforced)
    if perms is not _UNREAD:
        if permit_binds and cap is not None:
            perms = set(cap["permissions"])
        if enforced and PAY not in perms:
            r.block("role", "you have no role that may pay")

    await _pack(r, payers, asks)

    # ── the hour ─────────────────────────────────────────────────────────────────────────────────────────────────────
    hour: List[Dict[str, Any]] = []
    for scope, limit, whose, binds in windows:
        held = await spend_rate_count(scope)
        if held is None:
            r.unread("hour", binds=binds)
            continue
        left = max(limit - held, 0)
        hour.append({"limit": limit, "used": held, "left": left, "free_again": _iso(_next_hour()), "whose": whose})
        if binds and left == 0:
            r.block("hour", f"the payments of this clock hour are used up ({whose}: {limit}); free again at "
                            f"{_next_hour():%H:%M} UTC")

    # ── units, a hold on the account, the price ──────────────────────────────────────────────────────────────────────
    balance, held, fee = await _money(r, agent, wallet)

    can, limited_by, because, itself = r.verdict()
    if can is not None and 0 < can < SMALLEST_PAYMENT:      # the ledger takes no payment that small
        if not itself:
            because = f"what is left ({_plain(can)}) is less than the smallest payment, {_plain(SMALLEST_PAYMENT)}"
        can = Decimal(0)
    threshold = min(asks, key=lambda a: a[0]) if asks else None
    out.update(
        can_send_now=_num(can),
        limited_by=limited_by,
        stopped_because=[w for _c, w in r.blocks],
        per_payment=None,
        day=min(day, key=lambda d: d["left"]) if day else None,
        hour=min(hour, key=lambda h: h["left"]) if hour else None,
        receivers=receivers,
        asks_a_person=None,
        permits=await _permits(r, did),
        mandates=await _mandates(r, did),
        balance=_num(balance) if wallet == did else None,        # a helper sees limits, not the wallet's account
        held=held if wallet == did else None,
        fee=fee,
        cannot=await _cannot(r, did, act_principal),
    )
    if per_payment:
        amount, whose = min(per_payment, key=lambda p: p[0])
        out["per_payment"] = {"amount": _num(amount), "whose": whose}
    if threshold:
        amount, from_it, who = threshold
        out["asks_a_person"] = {("from" if from_it else "above"): _num(amount), "who": who}
    out["not_known"] = r.not_known
    out["summary"] = _say(out, r, can, limited_by, because, threshold)
    return out


async def _day(r: _Reading, payer: str, limit: Decimal, whose: str, *, binds: bool) -> Optional[Dict[str, Any]]:
    from agentvault_registry.services.spend_taken import day_oldest, day_used

    async def read() -> Tuple[Decimal, Any]:
        return await day_used(r.db, payer), await day_oldest(r.db, payer)

    got = await r.part("day", read, binds=binds)
    if got is _UNREAD:
        return None
    used, oldest = got
    left = _cut(Decimal(str(limit)) - used)
    if binds:
        r.bound(left, "day", f"what is left of today's limit of {whose}",
                f"{whose} allows {_plain(Decimal(str(limit)))} a day" if Decimal(str(limit)) < SMALLEST_PAYMENT else None)
    frees = None if oldest is None else {"at": _iso(oldest[0] + timedelta(hours=24)), "amount": _num(oldest[1])}
    return {"limit": _num(limit), "used": _num(used), "left": _num(left), "frees": frees, "whose": whose}


async def _ceiling(db: AsyncSession, payer: str) -> Optional[Decimal]:
    from agentvault_registry.services.org_policy import get_org_settings, org_spend_ceiling
    v = org_spend_ceiling(await get_org_settings(db, payer))
    return None if v is None else Decimal(str(v))


def _receivers(row: Any) -> Dict[str, Any]:
    mode, allow = row.counterparty_mode, row.counterparty_allow
    words = {"same_registry": "Only receivers on this registry.",
             "allowlist": "Only the receivers your policy names."}.get(mode, "No rule about receivers.")
    return {"mode": mode, "allow": allow if mode == "allowlist" else None, "words": words}


def _caveats(r: _Reading, cav: Dict[str, Any], whose: str, units: str, per_payment: List[Tuple[Decimal, str]], *,
             binds: bool) -> None:
    """The bounds a permit and a grant share: one payment, the currency, the place."""
    stated = cav.get("max_per_tx")
    if stated is not None:
        amount = _amount(stated)
        if amount is not None:
            per_payment.append((amount, whose))
    if not binds:
        return
    if stated is not None:
        if _amount(stated) is None:      # the gate refuses over a bound it cannot read
            r.block("per_payment", f"{whose} states a limit that cannot be read")
        else:
            r.bound(_amount(stated), "per_payment", f"the limit for one payment of {whose}",
                    f"{whose} allows {_plain(_amount(stated))} for one payment")
    allowed = cav.get("allowed_currencies")
    if isinstance(allowed, list) and allowed and units not in allowed:
        r.block("currency", f"{whose} does not allow {units}")
    places = cav.get("geo_allow")
    if isinstance(places, list) and places and not _geo_ok(places):
        r.block("place", f"{whose} does not allow payments on {local_registry_name() or 'this registry'}")


async def _pack(r: _Reading, payers: List[str], asks: List[Tuple[Decimal, bool, str]]) -> None:
    """The compliance pack's threshold: from it on a payment waits for an approval (the paying wallet's: it is refused)."""
    from agentvault_registry.services import pack_rules
    if not pack_rules.enforcing():
        return
    seen = None
    for payer in payers:
        org = await r.part("compliance_pack", lambda: pack_rules.org_of_agent(r.db, payer), binds=True)
        if org is _UNREAD or org is None or org["id"] == seen:
            continue
        seen = org["id"]
        threshold = pack_rules.payment_threshold(org["settings"])
        if threshold is None:
            continue
        under = threshold.quantize(STEP, rounding=ROUND_CEILING) - STEP
        if payer == payers[0]:
            asks.append((threshold, True, "the organization's owner"))
            r.bound(under, "approval", "from there on the organization's owner decides")
        else:
            r.bound(under, "per_payment", "the compliance pack of the wallet's organization",
                    "the compliance pack of the wallet's organization holds every payment")


async def _money(r: _Reading, agent: models.Agent, wallet: str) -> Tuple[Optional[Decimal], Optional[Dict[str, Any]], Any]:
    """The paying account's balance, the hold on it and the price of a payment; the balance less the fee is a bound."""
    from agentvault_registry.crud.agent import get_agent_by_did
    from agentvault_registry.routers.teg_integration import get_teg_balance
    from agentvault_registry.services import funds_hold
    from agentvault_registry.services.transaction_fee_service import get_transaction_fee_service

    balance: Optional[Decimal] = None
    try:
        purse = agent if wallet == agent.did else await get_agent_by_did(r.db, wallet)
        balance = Decimal((await asyncio.wait_for(get_teg_balance(purse), BALANCE_WAIT_SECONDS)).balance)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[WHAT-MAY-I] the balance could not be read: %r", exc)
        r.unread("balance", binds=True)

    held = None
    holds = await r.part("hold", lambda: funds_hold.binding_holds(r.db, wallet), binds=True)
    kept = Decimal(0)
    if holds is not _UNREAD:
        enforcing = [h for h in holds if h.mode == "enforce"]
        if enforcing:
            whole = any(h.amount is None for h in enforcing)
            kept = sum((Decimal(str(h.amount)) for h in enforcing if h.amount is not None), Decimal(0))
            held = {"whole_account": whole, "amount": None if whole else _num(kept)}
            if whole:
                r.block("hold", "a hold is on the account that pays")

    rate = await r.part("fee", lambda: get_transaction_fee_service().get_fee_for_transfer(r.db, wallet, Decimal(1)),
                        binds=True)
    if rate is _UNREAD:
        return balance, held, None
    rate_pct = rate[1]
    fee_of = get_transaction_fee_service().fee_at
    fee: Dict[str, Any] = {"rate_percent": rate_pct, "between_networks": "The receiving network's fee is added."}
    if balance is None:
        return balance, held, fee
    spendable = _affordable(max(balance - kept, Decimal(0)), rate_pct, fee_of)
    r.bound(spendable, "balance", "the balance less the fee")
    if spendable <= 0 and not (held and held["whole_account"]):
        r.block("balance", "what is not held does not cover a payment" if kept else "the balance does not cover a payment")
    example = min([spendable] + [b[0] for b in r.bounds]) or Decimal(1)
    fee["example"] = {"amount": _num(example), "fee": _num(fee_of(example, rate_pct))}
    return balance, held, fee


def _affordable(available: Decimal, rate_pct: float, fee_of: Callable[[Any, float], Decimal]) -> Decimal:
    """The largest amount whose sum with its own fee the account holds."""
    x = (available * 100 / (100 + Decimal(str(rate_pct)))).quantize(STEP, rounding=ROUND_DOWN)
    x = min(x, available - fee_of(Decimal(0), rate_pct))
    while x > 0 and x + fee_of(x, rate_pct) > available:
        x -= STEP
    while x >= 0 and x + STEP + fee_of(x + STEP, rate_pct) <= available:
        x += STEP
    return max(x, Decimal(0))


async def _permits(r: _Reading, did: str) -> Optional[List[Dict[str, Any]]]:
    got = await r.part("permits", lambda: agent_delegation.live_permits(r.db, did))
    if got is _UNREAD:
        return None
    out = []
    for cap, left in got:
        cav = cap.get("caveats") or {}
        out.append({"id": cap["id"], "from": cap["issuer_did"], "for": sorted(cap["permissions"]),
                    "max_per_payment": _num(cav.get("max_per_tx") and Decimal(str(cav["max_per_tx"]))),
                    "budget_left": None if left["budget_left"] is None else _num(_cut(left["budget_left"])),
                    "uses_left": left["uses_left"],
                    "currency": cap.get("currency"), "receivers": cav.get("counterparty_allow"),
                    "until": _iso(left["until"])})
    return out


async def _mandates(r: _Reading, did: str) -> Optional[Dict[str, Any]]:
    """Which acts need a mandate here, and what the live mandates of this agent cover."""
    from agentvault_registry.config import settings
    from agentvault_registry.services import liability, org_policy

    async def read() -> Dict[str, Any]:
        reg_mode = (getattr(settings, "LIABILITY_MODE", "off") or "off").lower()
        mode, _thr = org_policy.effective_liability(reg_mode, liability.presence_threshold(),
                                                    await org_policy.get_org_settings(r.db, did))
        rows = (await r.db.execute(select(models.LiabilityMandate).where(
            models.LiabilityMandate.agent_did == did, models.LiabilityMandate.status == "signed")
            .order_by(models.LiabilityMandate.issued_at.desc(), models.LiabilityMandate.id))).scalars().all()
        held = []
        for m in rows:
            res = await liability.resolve_mandate(r.db, m, await r.db.get(models.Developer, m.developer_id))
            if res["valid"]:
                limits = m.limits or {}
                held.append({"mandate_id": m.id, "acts": res["effective_scope"], "max_per_payment": limits.get("max_per_tx"),
                             "currency": limits.get("currency"), "until": _iso(m.expires_at)})
        return {"needed_for": sorted(liability.ASKED_ACTS) if mode == "enforce" else [], "held": held}

    got = await r.part("mandates", read)
    return None if got is _UNREAD else got


async def _cannot(r: _Reading, did: str, act_principal: Optional[str]) -> Optional[List[Dict[str, Any]]]:
    """What is not possible at all: switched off here, or no role of the agent carries it."""
    perms = await r.part("permissions", lambda: resolve_agent_permissions(r.db, did, act_principal))
    if perms is _UNREAD:
        return None
    switches = _switches()
    out: List[Dict[str, Any]] = []
    for act in sorted(ALL_PERMISSIONS):
        on = switches.get(act)
        if on is not None and not on():
            out.append({"act": act, "because": OFF_HERE})
        elif act not in perms:
            roles = sorted(name for name, p in ROLE_PERMISSIONS.items() if act in p and name != "legacy-full")
            out.append({"act": act, "because": "needs a role" if roles else "only an administrator grants it",
                        "roles": roles})
    return out


def _say(out: Dict[str, Any], r: _Reading, can: Optional[Decimal], code: Optional[str], because: str,
         threshold: Any) -> str:
    """The first line, in plain words."""
    units = out["units"]
    said: List[str] = []
    if not out["enforced"]:
        said.append("Spend limits are not enforced on this registry now.")
    if can is None:
        if "hour" in r.binding_unread:
            said.append("The hour's count can not be read now; payments may be refused.")
        else:
            said.append(f"What you can send now can not be worked out: {', '.join(r.not_known) or 'no limit'} "
                        "can not be read now; payments may be refused.")
        return " ".join(said)
    if can <= 0:
        # a person's threshold under the smallest payment stops nothing: every payment then waits for that person
        if code == "approval" and threshold:
            said.append(f"Every payment waits for {threshold[2]}'s yes.")
            return " ".join(said)
        day = out["day"]
        if code == "day" and day and day["frees"] and Decimal(str(day["limit"])) >= SMALLEST_PAYMENT:
            if not because.startswith("what is left ("):
                because = "today's limit is used up"
            because += (f"; {_plain(Decimal(str(day['frees']['amount'])))} {units} comes back at "
                        f"{day['frees']['at'][:16].replace('T', ' ')} UTC")
        said.append(f"You can send nothing now: {because}.")
        return " ".join(said)
    if out["day"] and out["enforced"]:
        today = Decimal(str(out["day"]["left"]))
        today = min([today] + [b[0] for b in r.bounds if b[1] == "balance"])
        said.append(f"You can send up to {_plain(today)} {units} more today, {_plain(can)} at a time.")
    else:
        said.append(f"You can send up to {_plain(can)} {units} at a time.")
    if threshold and out["enforced"]:
        amount, from_it, who = threshold
        others = [b[0] for b in r.bounds if b[1] != "approval"]
        if not others or (amount <= min(others) if from_it else amount < min(others)):     # there is something to ask over
            said.append(f"From {_plain(amount)} on, {who} decides." if from_it else f"Above {_plain(amount)}, {who} decides.")
    return " ".join(said)
