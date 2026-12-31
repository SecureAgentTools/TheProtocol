"""What an agent may send now, held against the payment gate (order 90-MV, point 2; the tool of order 90-MY).

theprotocol_whatMayIDo reads GET /api/v1/agents/me/authz: `can_send_now` is the largest amount one local transfer passes
with now, `limited_by` the bound that sets it, null where a bound cannot be read (named in `not_known`; never zero). These
rows run inside the limits batch (earned_ad_compared_limits), with its owner, payer and receiver, and hold the reading to
the gate the way the order says: the amount the tool names goes through, and one step of the ledger more (0.000001) is
refused for the reason `limited_by` names, in the gate's own words, and the refusal names the tool.

    what may I: per payment     the owner's limit for one payment
    what may I: per day         what is left of the day's limit; afterwards nothing is left; then the limit raised by an
                                amount whose float form lies below it (0.3): exactly that is left, and a payment of it passes
    what may I: per hour        the hour's count: one payment left, then none, and the next is refused
    what may I: a permit        the budget a permit has left, as the tool lists it; then a second permit of 0.3 (its float
                                form lies below it): it lists 0.3 left, and a payment of exactly 0.3 under it passes
    seen: the day's sum         the day's sum the tool shows is the one the gate refuses by (used_24h)
    mandate named               (point 3) a payment authorized under a mandate it names is held to that mandate, whatever the
                                registry's liability mode: beyond its limit refused in its words, inside it passes

The sentence at a limit of zero is not compared, nor an amount under 0.01 (order 90-MV, point 2). A registry where the
owner's limits do not bind (whatMayIDo: `enforced` false) refuses nothing over them, so those rows are not measured there.
"""
from __future__ import annotations

import json
import time
from decimal import Decimal, InvalidOperation
from typing import Any, Optional, Tuple

from agentvault_registry.api_tests.contracts.earned_agent_public import _rest
from agentvault_registry.api_tests.contracts.earned_fixtures import DONE, REFUSED, said

TOOL = "whatMayIDo"
NAMES_IT = "theprotocol_whatMayIDo"          # mcp/refusal.ASK_WHAT_MAY_I: a payment tool's refusal over a limit names it
STEP = Decimal("0.000001")                    # the ledger's smallest unit
CENT = Decimal("0.01")
PERMIT_BUDGET = Decimal("1.3")
HOUR_PAY = Decimal("0.1")
EXACT = Decimal("0.3")                        # 90-MV: its float form lies below it (0.29999999999999998890): a limit kept
RAISES = (EXACT, Decimal("0.7"), Decimal("0.6"), Decimal("0.2"), Decimal("0.4"), Decimal("0.1"))   # from the float refuses it
MAY_FUND = Decimal("7")                       # what these rows spend (5.4 at most, and fees), given to the payer first

PER_PAYMENT, PER_DAY, PER_HOUR, PERMIT = ("what may I: per payment", "what may I: per day", "what may I: per hour",
                                          "what may I: a permit")
DAY_SUM = "seen: the day's sum"
PART2 = (PER_PAYMENT, PER_DAY, PER_HOUR, PERMIT)
MANDATE_NAMED = "mandate named"
ROWS = PART2 + (MANDATE_NAMED,)                # the batch's own rows ("seen: the day's sum" is one of its SEEN rows already)
MANDATE_ACT, MANDATE_CAP = "a2a.pay", Decimal("1")
OVER_MANDATE = "over_mandate_max_per_tx"
NO_MANDATE = "no_mandate"                       # services/liability.check_liability_gate: no mandate of that id for this agent
NAMED_FUND = Decimal("2")
WORDS = {"per_payment": ("per_tx_cap_exceeded",), "day": ("per_day_cap_exceeded",), "hour": ("rate_per_hour_exceeded",),
         "permit_budget": ("budget or uses exhausted", "budget_exhausted")}
NOT_BINDING = ("the owner's limits do not bind on this registry (whatMayIDo says enforced: false), so the gate refuses "
               "nothing over them")


def _dec(value: Any) -> Optional[Decimal]:
    if value is None or isinstance(value, bool):
        return None
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return d if d.is_finite() else None


def _text(answer: Any) -> str:
    """The whole answer (said() shortens it, and the tool's name stands at the end of a long refusal)."""
    return json.dumps(answer, default=str) if not isinstance(answer, str) else answer


async def reading(lim: Any) -> Tuple[Optional[dict], str]:
    """(what the tool answers the payer, why there is no reading)."""
    ok, answer = await lim.run.call(TOOL, {"agent_jwt": lim.payer["agent_jwt"]})
    if not ok or not isinstance(answer, dict) or answer.get("error") or "can_send_now" not in answer:
        return None, f"{TOOL} gave no reading ({said(answer)[:160]})"
    return answer, ""


def _null(lim: Any, name: str, t0: float, got: dict) -> bool:
    """True (the row not measured or judged) where can_send_now is null: unknown with a reason, a fault without one."""
    if got.get("can_send_now") is not None:
        return False
    unknown = got.get("not_known") or []
    if unknown:
        lim.unmeasured(name, f"{TOOL} cannot read {', '.join(map(str, unknown))} (null: not known, never zero)")
    else:
        lim.judged(name, t0, "can_send_now is null and not_known names nothing that could not be read")
    return True


def _amount_of(lim: Any, name: str, t0: float, got: dict, code: str) -> Optional[Decimal]:
    """can_send_now, where it is set by `code`; None (the row judged or not measured) where it is not."""
    x = _dec(got.get("can_send_now"))
    if _null(lim, name, t0, got):
        return None
    if x is None:
        lim.judged(name, t0, f"can_send_now is not an amount ({got.get('can_send_now')!r})")
        return None
    if got.get("limited_by") != code:
        lim.judged(name, t0, f"with only this limit set, {TOOL} says {x} limited by {got.get('limited_by')!r}, not {code!r}")
        return None
    if x < CENT:
        lim.unmeasured(name, f"{TOOL} names {x}, under 0.01: the edge is not compared there")
        return None
    return x


async def _edge(lim: Any, name: str, t0: float, x: Decimal, code: str, *, send=None) -> bool:
    """x + one step is refused for `code`'s reason, names the tool and moves nothing; then x passes. True when green."""
    send = send or (lambda amount: lim.send(amount))
    b0 = await lim.balances()
    verdict, answer, http = await send(x + STEP)
    if verdict != REFUSED:
        lim.judged(name, t0, f"{x + STEP}, one step above what {TOOL} names, was "
                             f"{'made' if verdict == DONE else 'not plainly answered'} (HTTP {http}: {said(answer)})", http)
        return False
    text = _text(answer)
    if not any(w in text for w in WORDS[code]):
        lim.judged(name, t0, f"{x + STEP} was refused, but not for the reason {TOOL} names ({code}: "
                             f"{' or '.join(WORDS[code])}): {said(answer)}", http)
        return False
    if code != "permit_budget" and NAMES_IT not in text:
        lim.judged(name, t0, f"the refusal over the limit does not name {NAMES_IT}: {said(answer)}", http)
        return False
    b1 = await lim.balances()
    if b0 is None or b1 != b0:
        lim.judged(name, t0, f"the refusal moved the balances {b0} -> {b1}", http)
        return False
    verdict, answer, http = await send(x)
    if verdict != DONE:
        lim.judged(name, t0, f"{x}, the amount {TOOL} names, was not made (HTTP {http}: {said(answer)})", http)
        return False
    return True


async def _per_payment(lim: Any) -> None:
    t0 = time.time()
    if await lim.policy(max_per_tx=1):
        return lim.unmeasured(PER_PAYMENT, "the owner's limit could not be written")
    got, why = await reading(lim)
    if got is None:
        return lim.unmeasured(PER_PAYMENT, why)
    if got.get("enforced") is not True:
        return lim.unmeasured(PER_PAYMENT, NOT_BINDING)
    x = _amount_of(lim, PER_PAYMENT, t0, got, "per_payment")
    if x is None:
        return
    shown = _dec((got.get("per_payment") or {}).get("amount"))
    if x != Decimal(1) or shown != Decimal(1):
        return lim.judged(PER_PAYMENT, t0, f"under a limit of 1 a payment, {TOOL} names {x} (per_payment shows {shown})")
    if await _edge(lim, PER_PAYMENT, t0, x, "per_payment"):
        lim.judged(PER_PAYMENT, t0, None)


async def _per_day(lim: Any) -> None:
    t0 = time.time()
    if await lim.policy():
        return lim.unmeasured(PER_DAY, "the owner's limit could not be written")
    got, why = await reading(lim)
    if got is None:
        return lim.unmeasured(PER_DAY, why)
    if got.get("enforced") is not True:
        return lim.unmeasured(PER_DAY, NOT_BINDING)
    used = _dec((got.get("day") or {}).get("used"))
    if used is None:
        return lim.unmeasured(PER_DAY, f"{TOOL} shows no day's sum under a day's limit ({got.get('day')!r})")
    cap = used + 2
    if await lim.policy(max_per_day=float(cap)):
        return lim.unmeasured(PER_DAY, "the owner's limit could not be written")
    got, why = await reading(lim)
    if got is None:
        return lim.unmeasured(PER_DAY, why)
    x = _amount_of(lim, PER_DAY, t0, got, "day")
    if x is None:
        return
    left = _dec((got.get("day") or {}).get("left"))
    if x != Decimal(2) or left != Decimal(2):
        return lim.judged(PER_DAY, t0, f"with {used} used of a day's limit of {cap}, {TOOL} names {x} (day.left {left}), not 2")
    if not await _edge(lim, PER_DAY, t0, x, "day"):
        return
    after, why = await reading(lim)
    if after is None:
        return lim.unmeasured(PER_DAY, f"after the payment: {why}")
    if _null(lim, PER_DAY, t0, after):
        return
    day = after.get("day") or {}
    wrong = []
    if _dec(day.get("used")) != used + x:
        wrong.append(f"the day's sum went {used} -> {day.get('used')}, the payment was {x}")
    if _dec(day.get("left")) != 0 or _dec(after.get("can_send_now")) != 0 or after.get("limited_by") != "day":
        wrong.append(f"with the day used up, {TOOL} says can_send_now={after.get('can_send_now')!r} limited by "
                     f"{after.get('limited_by')!r}, day.left={day.get('left')!r}")
    if not wrong:
        fail, why = await _day_exact(lim, used + x)
        if why:
            return lim.unmeasured(PER_DAY, why)
        wrong += [fail] if fail else []
    lim.judged(PER_DAY, t0, "; ".join(wrong) or None)


def _below(base: Decimal) -> Decimal:
    """90-MV: the first raise r for which base + r, written as a float, lies below base + r: the case in which a limit kept
    from the float refuses a payment of exactly what is left. 0.3 when none does."""
    return next((r for r in RAISES if Decimal(float(base + r)) < base + r), EXACT)


async def _day_exact(lim: Any, spent: Decimal) -> Tuple[Optional[str], Optional[str]]:
    """90-MV: the used-up day's limit raised by an amount whose float form lies below it: the tool names exactly that amount,
    and a payment of exactly it passes. Returns (what was wrong, why it was not measured)."""
    r = _below(spent)
    if await lim.policy(max_per_day=float(spent + r)):
        return None, "the raised day's limit could not be written"
    got, why = await reading(lim)
    if got is None:
        return None, f"after the day's limit was raised: {why}"
    day = got.get("day") or {}
    if _dec(day.get("left")) != r or _dec(got.get("can_send_now")) != r or got.get("limited_by") != "day":
        return (f"with the day's limit raised by {r} to {spent + r}, {TOOL} says can_send_now={got.get('can_send_now')!r} "
                f"limited by {got.get('limited_by')!r}, day.left={day.get('left')!r}, not {r}"), None
    verdict, answer, http = await lim.send(r)
    if verdict != DONE:
        return (f"{r}, all that the raised day's limit leaves, was {'refused' if verdict == REFUSED else 'not plainly answered'} "
                f"(HTTP {http}: {said(answer)})"), None
    return None, None


async def _per_hour(lim: Any) -> None:
    t0, hour = time.time(), time.gmtime().tm_hour
    if await lim.policy(rate_per_hour=1000):
        return lim.unmeasured(PER_HOUR, "the owner's limit could not be written")
    got, why = await reading(lim)
    if got is None:
        return lim.unmeasured(PER_HOUR, why)
    if got.get("enforced") is not True:
        return lim.unmeasured(PER_HOUR, NOT_BINDING)
    held = (got.get("hour") or {}).get("used")
    if not isinstance(held, int) or isinstance(held, bool):
        return lim.unmeasured(PER_HOUR, f"{TOOL} shows no count for the hour under an hourly limit ({got.get('hour')!r})")
    if await lim.policy(rate_per_hour=held + 1):
        return lim.unmeasured(PER_HOUR, "the owner's limit could not be written")
    before, why = await reading(lim)
    if before is None:
        return lim.unmeasured(PER_HOUR, why)
    h = before.get("hour") or {}
    if h.get("left") != 1 or before.get("limited_by") == "hour" or before.get("stopped_because"):
        return lim.judged(PER_HOUR, t0, f"with {held} payments of {held + 1} this hour, {TOOL} shows hour.left={h.get('left')!r}, "
                                        f"limited by {before.get('limited_by')!r}, stopped because {before.get('stopped_because')!r}")
    verdict, answer, http = await lim.send(HOUR_PAY)
    if verdict != DONE:
        if time.gmtime().tm_hour != hour:
            return lim.unmeasured(PER_HOUR, "the clock hour turned while the row ran: the hour's count started again")
        return lim.judged(PER_HOUR, t0, f"{TOOL} said one payment is left this hour, and {HOUR_PAY} was "
                                        f"{'refused' if verdict == REFUSED else 'not plainly answered'} (HTTP {http}: {said(answer)})", http)
    after, why = await reading(lim)
    if after is None:
        return lim.unmeasured(PER_HOUR, f"after the payment: {why}")
    if _null(lim, PER_HOUR, t0, after):
        return
    b0 = await lim.balances()
    verdict, answer, http = await lim.send(HOUR_PAY)
    b1 = await lim.balances()
    if time.gmtime().tm_hour != hour:
        return lim.unmeasured(PER_HOUR, "the clock hour turned while the row ran: the hour's count started again")
    h = after.get("hour") or {}
    wrong = []
    if h.get("left") != 0 or h.get("used") != held + 1 or not h.get("free_again"):
        wrong.append(f"after the hour's last payment {TOOL} shows hour={h!r}")
    if _dec(after.get("can_send_now")) != 0 or after.get("limited_by") != "hour" or not after.get("stopped_because"):
        wrong.append(f"with the hour used up {TOOL} says can_send_now={after.get('can_send_now')!r} limited by "
                     f"{after.get('limited_by')!r}, stopped because {after.get('stopped_because')!r}")
    if verdict != REFUSED or not any(w in _text(answer) for w in WORDS["hour"]):
        wrong.append(f"the next payment was {'made' if verdict == DONE else 'not refused for the hour'} (HTTP {http}: {said(answer)})")
    elif NAMES_IT not in _text(answer):
        wrong.append(f"the refusal over the hour does not name {NAMES_IT}")
    if b0 is None or b1 != b0:
        wrong.append(f"the refusal moved the balances {b0} -> {b1}")
    lim.judged(PER_HOUR, t0, "; ".join(wrong) or None, http)


async def _permit(lim: Any) -> None:
    t0 = time.time()
    run = lim.run
    if await lim.policy():
        return lim.unmeasured(PERMIT, "the owner's limit could not be written")
    st, resp = await _rest(run.bag, run.parse, "PUT", f"/api/v1/agents/{lim.payer['did']}/authz", {"delegate_enabled": True},
                           as_jwt=lim.owner["access_token"])
    if st != 200:
        return lim.unmeasured(PERMIT, f"the owner could not let the agent hold permits (HTTP {st}: {said(resp)})")
    st, made = await _rest(run.bag, run.parse, "POST", f"/api/v1/agents/{lim.payer['did']}/capabilities/issue-as-owner",
                           {"caveats": {"permissions": ["teg.transfer"]}, "ttl_seconds": 600,
                            "budget_total": float(PERMIT_BUDGET),
                            # 90-MV: whatMayIDo lists the permits the agent HOLDS (agent_delegation.live_permits); a permit
                            # issued without a holder is held by no one by name and is rightly listed nowhere
                            "holder_agent_did": lim.payer["did"]}, as_jwt=lim.owner["access_token"])
    if st != 200 or not isinstance(made, dict) or not str(made.get("token") or "").startswith("att_"):
        return lim.unmeasured(PERMIT, f"the owner could not issue a permit (HTTP {st}: {said(made)})")
    try:
        got, why = await reading(lim)
        if got is None:
            return lim.unmeasured(PERMIT, why)
        listed = [p for p in got.get("permits") or [] if isinstance(p, dict) and str(p.get("id")) == str(made.get("id"))]
        if got.get("permits") is None:
            unknown = got.get("not_known") or []
            return (lim.unmeasured(PERMIT, f"{TOOL} cannot read the permits (not_known: {unknown})") if "permits" in unknown
                    else lim.judged(PERMIT, t0, "the permits are null and not_known does not name them"))
        if len(listed) != 1:
            return lim.judged(PERMIT, t0, f"{TOOL} lists the permit just issued {len(listed)} times")
        x = _dec(listed[0].get("budget_left"))
        if x != PERMIT_BUDGET:
            return lim.judged(PERMIT, t0, f"a permit with a budget of {PERMIT_BUDGET} shows {listed[0].get('budget_left')!r} left")

        async def under(amount: Decimal, token: str = made["token"]):
            return await run.asked("transferUnits", {"agent_jwt": lim.payer["agent_jwt"], "recipient_did": lim.receiver["did"],
                                                     "amount": str(amount), "message": f"MCP tester what may I {run.tag}",
                                                     "capability_token": token, "idempotency_key": lim.key()})
        if not await _edge(lim, PERMIT, t0, x, "permit_budget", send=under):
            return
        after, why = await reading(lim)
        if after is None:
            return lim.unmeasured(PERMIT, f"after the payment: {why}")
        still = [p for p in after.get("permits") or [] if isinstance(p, dict) and str(p.get("id")) == str(made.get("id"))]
        if still and _dec(still[0].get("budget_left")) != 0:
            return lim.judged(PERMIT, t0, f"after the whole budget was paid, the permit shows {still[0].get('budget_left')!r} left")
        fail, why = await _permit_exact(lim, under)
        if why:
            return lim.unmeasured(PERMIT, why)
        lim.judged(PERMIT, t0, fail)
    finally:
        await _rest(run.bag, run.parse, "DELETE", f"/api/v1/agents/{lim.payer['did']}/capabilities/{made['id']}", None,
                    as_jwt=lim.owner["access_token"])


async def _permit_exact(lim: Any, under) -> Tuple[Optional[str], Optional[str]]:
    """90-MV: a second permit with a budget of 0.3, whose float form lies below it: the tool lists 0.3 left, and a payment of
    exactly 0.3 under it passes. Returns (what was wrong, why it was not measured)."""
    run = lim.run
    st, made = await _rest(run.bag, run.parse, "POST", f"/api/v1/agents/{lim.payer['did']}/capabilities/issue-as-owner",
                           {"caveats": {"permissions": ["teg.transfer"]}, "ttl_seconds": 600, "budget_total": float(EXACT),
                            "holder_agent_did": lim.payer["did"]}, as_jwt=lim.owner["access_token"])
    if st != 200 or not isinstance(made, dict) or not str(made.get("token") or "").startswith("att_"):
        return None, f"the owner could not issue a second permit (HTTP {st}: {said(made)})"
    try:
        got, why = await reading(lim)
        if got is None:
            return None, f"with the second permit: {why}"
        listed = [p for p in got.get("permits") or [] if isinstance(p, dict) and str(p.get("id")) == str(made.get("id"))]
        if len(listed) != 1 or _dec(listed[0].get("budget_left")) != EXACT:
            shown = listed[0].get("budget_left") if len(listed) == 1 else f"{len(listed)} listings, so nothing"
            return f"a permit with a budget of {EXACT} shows {shown!r} left", None
        verdict, answer, http = await under(EXACT, made["token"])
        if verdict != DONE:
            return (f"{EXACT}, the whole budget of a permit of {EXACT}, was "
                    f"{'refused' if verdict == REFUSED else 'not plainly answered'} (HTTP {http}: {said(answer)})"), None
        return None, None
    finally:
        await _rest(run.bag, run.parse, "DELETE", f"/api/v1/agents/{lim.payer['did']}/capabilities/{made['id']}", None,
                    as_jwt=lim.owner["access_token"])


async def _day_sum(lim: Any) -> None:
    """90-MU's day's sum gets its reading: the sum the tool shows is the one the gate refuses by."""
    t0 = time.time()
    if await lim.policy():
        return lim.unmeasured(DAY_SUM, "the owner's limit could not be written")
    got, why = await reading(lim)
    if got is None:
        return lim.unmeasured(DAY_SUM, why)
    shown = _dec((got.get("day") or {}).get("used"))
    gate = await lim.day_used({})
    if gate is None:
        return lim.unmeasured(DAY_SUM, "the gate's own day's sum could not be read (no refusal named used_24h)")
    if shown is None:
        return lim.judged(DAY_SUM, t0, f"under a day's limit {TOOL} shows no day's sum ({got.get('day')!r}); the gate's is {gate}")
    lim.judged(DAY_SUM, t0, None if shown == gate else f"{TOOL} shows {shown} used today, the gate refuses by {gate}")


async def rows(lim: Any, fund) -> None:
    """The rows in their order; `fund(did, amount)` gives the payer what they spend first (None when it worked)."""
    why = await fund(lim.payer["did"], MAY_FUND)
    if why:
        for name in ALL:
            lim.unmeasured(name, f"the payer could not be given what these rows spend: {why}")
        return
    for part in (_per_payment, _per_day, _per_hour, _permit, _day_sum):
        await part(lim)
    await lim.policy()


ALL = PART2 + (DAY_SUM,)                       # what rows() runs


async def mandate_named(lim: Any, fund) -> None:
    """Point 3 (90-MY: authorizePayment takes mandate_id). A second owner of the run's own signs, with its authenticator, a
    mandate of at most 1 for a2a.pay for its own agent. Named with the payment, the mandate holds it whatever the registry's
    liability mode (services/liability.check_liability_gate: a named mandate runs as enforce): 1.5 is refused in the
    mandate's words and moves nothing, 0.5 passes. Its authorization is released and the mandate revoked.

    90-MZ: first the lane's payer, whom the mandate does not name, authorizes 0.5 under it: refused for who asks (403, the
    gate's no_mandate: it finds no mandate of that id for this agent), and the payer holds no new authorization."""
    from agentvault_registry.api_tests.contracts.earned_ad_compared_limits import _left_behind, _totp
    from agentvault_registry.api_tests.contracts.earned_ad_writes_own import MAY_NOT, not_for_who
    from agentvault_registry.api_tests.contracts.earned_agent_public import _backstop
    t0, run, name = time.time(), lim.run, MANDATE_NAMED
    payee = lim.receiver
    why = await _backstop(run.bag, run.parse, payee["did"], payee.get("owner_jwt"))
    if why:
        return lim.unmeasured(name, f"the payee holds no bond: {why}")
    owner = await run.own.developer("limits-named")
    agent = await run.own.agent(owner, "n") if owner.get("access_token") and not owner.get("why") else {}
    if not agent.get("agent_jwt"):
        return lim.unmeasured(name, f"no agent of a second owner could be made ({owner.get('why') or agent.get('why')})")
    why = await fund(agent["did"], NAMED_FUND)
    if why:
        return lim.unmeasured(name, f"the agent could not be funded: {why}")
    tok = owner["access_token"]
    st, setup = await _rest(run.bag, run.parse, "POST", "/api/v1/auth/2fa/setup", {"password": owner.get("password") or ""},
                            as_jwt=tok)
    secret = str(setup.get("secret_raw") or "") if st == 200 and isinstance(setup, dict) else ""
    setup = {}
    if not secret:
        return lim.unmeasured(name, f"the owner's authenticator could not be set up (HTTP {st})")
    st, made = await _rest(run.bag, run.parse, "POST", "/api/v1/liability/mandates", {
        "agent_did": agent["did"], "scope": [MANDATE_ACT], "limits": {"max_per_tx": float(MANDATE_CAP)},
        "expires_in_days": 1, "totp_code": _totp(secret)}, as_jwt=tok)
    mid = str(made.get("id") or "") if st in (200, 201) and isinstance(made, dict) else ""
    if not mid:
        return lim.unmeasured(name, f"the owner could not sign a mandate for its agent (HTTP {st}: {said(made)})")
    tokens = []

    async def authorize(amount: Decimal, n: int):
        verdict, answer, code = await run.asked("authorizePayment", {
            "agent_jwt": agent["agent_jwt"], "target_agent_did": payee["did"], "amount": str(amount), "ttl_seconds": 600,
            "mandate_id": mid, "idempotency_key": f"mcp-mv-mandate-{run.tag}-{n}"})
        if verdict == DONE and isinstance(answer, dict) and answer.get("token"):
            tokens.append(answer["token"])
        return verdict, answer, code

    async def balance() -> Optional[Decimal]:
        ok, mine = await run.call("getMyBalance", {"agent_jwt": agent["agent_jwt"]})
        return _dec(mine.get("liquid_balance")) if ok else None

    async def held_by(who: dict) -> Optional[list]:
        ok, mine = await run.call("getMyPaymentAuthorizations", {"agent_jwt": who["agent_jwt"], "status": "authorized"})
        rows = mine.get("tokens") if ok and isinstance(mine, dict) else None
        return sorted(str(r.get("token_id")) for r in rows if isinstance(r, dict)) if isinstance(rows, list) else None

    others = []                                     # what the payer got if it was let through, released as the payer
    try:
        payer = lim.payer
        h0 = await held_by(payer)
        if h0 is None:
            return lim.unmeasured(name, "the payer's authorizations could not be read before it named another's mandate")
        verdict, answer, code = await run.asked("authorizePayment", {
            "agent_jwt": payer["agent_jwt"], "target_agent_did": payee["did"], "amount": "0.5", "ttl_seconds": 600,
            "mandate_id": mid, "idempotency_key": f"mcp-mz-mandate-{run.tag}"})
        if verdict == DONE:
            if isinstance(answer, dict) and answer.get("token"):
                others.append(answer["token"])
            return lim.judged(name, t0, f"an agent the mandate does not name authorized 0.5 under it (HTTP {code})", code)
        if verdict != REFUSED:
            return lim.unmeasured(name, f"whether an agent the mandate does not name may use it was not measured: no refusal "
                                        f"and no plain answer came back (HTTP {code})")
        why = not_for_who(int(code) if str(code).isdigit() else None, _text(answer), MAY_NOT, NO_MANDATE)
        if why:
            if "permission" in _text(answer) and MANDATE_ACT in _text(answer):
                return lim.unmeasured(name, f"the payer holds no {MANDATE_ACT} here, so it is refused before the mandate is "
                                            f"asked: {said(answer)}")
            return lim.judged(name, t0, why, code)
        h1 = await held_by(payer)
        if h1 != h0:
            return lim.judged(name, t0, f"the refused payer holds {len(h1 or [])} authorization(s) now, {len(h0)} before", code)
        b0 = await balance()
        verdict, answer, code = await authorize(MANDATE_CAP + Decimal("0.5"), 1)
        if verdict == DONE:
            return lim.judged(name, t0, f"1.5 authorized under a named mandate of at most 1 was not refused (HTTP {code})", code)
        if f"{OVER_MANDATE}:" not in _text(answer):
            if "permission" in _text(answer) and MANDATE_ACT in _text(answer):
                return lim.unmeasured(name, f"the agent holds no {MANDATE_ACT} here, so the payment is refused before the "
                                            f"mandate is asked: {said(answer)}")
            return lim.judged(name, t0, f"1.5 was refused, but not in the named mandate's words ({OVER_MANDATE}): "
                                        f"{said(answer)}", code)
        b1 = await balance()
        if b0 is None or b1 != b0:
            return lim.judged(name, t0, f"the refusal moved the agent's balance {b0} -> {b1}", code)
        verdict, answer, code = await authorize(Decimal("0.5"), 2)
        if verdict != DONE:
            if "presence" in _text(answer).lower():
                return lim.unmeasured(name, f"0.5 asks the owner's presence on this registry, which no tool sends: {said(answer)}")
            return lim.judged(name, t0, f"0.5 under the same mandate of at most 1 was refused (HTTP {code}: {said(answer)})", code)
        lim.judged(name, t0, None, code)
    finally:
        for left in others:
            ok, gone = await run.call("releasePayment", {"token": left, "agent_jwt": lim.payer["agent_jwt"]})
            if not ok:
                _left_behind(lim, f"the payer's authorization under another's mandate was not released ({said(gone)})")
        for left in tokens:
            ok, gone = await run.call("releasePayment", {"token": left, "agent_jwt": agent["agent_jwt"]})
            if not ok:
                _left_behind(lim, f"an authorization under the named mandate was not released ({said(gone)})")
        st, gone = await _rest(run.bag, run.parse, "POST", f"/api/v1/liability/mandates/{mid}/revoke",
                               {"reason": "MCP tester: the run's own"}, as_jwt=tok)
        if st != 200:
            _left_behind(lim, f"the mandate {mid} was not revoked (HTTP {st}: {said(gone)})")
