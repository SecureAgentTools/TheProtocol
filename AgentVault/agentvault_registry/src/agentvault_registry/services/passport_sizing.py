"""89-PF: the amount a passport buy sends, sized so that what ARRIVES at the venue's gateway covers the order.

The buyer's registry funds the venue's gateway with one send. The TEG that receives it takes a fee out of what arrives, so sending
exactly what the order needs credits less than it needs, and the venue's sweeper (which opens an order only when the gateway holds
the whole of it) leaves the order in `funding`. The buffer the route has always carried (`fx_buffer_pct`) hid that for most buyers
and left a surplus at the gateway for all of them. This module sizes the send instead of padding it.

SAME CURRENCY. The fee is the receiving TEG's own: its rate, its places and its rounding, stated by the venue in the relay's answer
(`receive_fee_rule`, read from the TEG's admin route /forensics/cross-fee-rule), never written in this module as a figure.
`receiver_fee` is the one expression those three fields describe, and tests/test_passport_sizing_89pf.py holds it against the same
table of (amount, fee) literals as the TEG's own test, so a change of the TEG's arithmetic turns one of the two red.
`same_currency_send` is the least amount on the rule's grid whose credit is at least what the order needs. A rule that is missing
or outside the bounds below is no rule: nothing is sized, and the caller says why.

CROSS CURRENCY. The route is priced by the registry's own quote (`POST /teg/fx/quote`: `amount_out` is net of every fee the quote
knows). The target is what the order needs times the buffer (the buffer covers the movement of the price between quote and
execution, which is what it is for); `quoted_send` asks for at most three quotes and returns the smallest quoted amount whose
`amount_out` reaches the target, or nothing.

Nothing here reads the switch, a database or the network: the callers decide when it runs.
"""
import decimal
from decimal import Decimal
from typing import Any, Awaitable, Callable, NamedTuple, Optional

MAX_RATE_PCT = Decimal("20")        # a stated rate above this is not a fee rule this module will size against
MAX_PLACES = 12
ROUNDINGS = ("ROUND_HALF_EVEN", "ROUND_HALF_UP", "ROUND_HALF_DOWN", "ROUND_UP", "ROUND_DOWN", "ROUND_CEILING", "ROUND_FLOOR")
MAX_CLIMB = 12                       # quanta the search climbs from its starting point before it gives up
MAX_QUOTES = 3
_HUNDRED = Decimal("100")


class FeeRule(NamedTuple):
    """What a receiving TEG takes from an arriving credit: round(amount * rate_pct / 100, places, rounding)."""
    rate_pct: Decimal
    places: int
    rounding: str

    @property
    def quantum(self) -> Decimal:
        return Decimal(1).scaleb(-self.places)


def parse_fee_rule(raw: Any) -> Optional[FeeRule]:
    """The rule a venue stated ({rate_pct, places, rounding}), or None when it is missing, malformed or outside the bounds: a rate of 0 to
    MAX_RATE_PCT percent, 0 to MAX_PLACES places, a rounding named in ROUNDINGS. Anything else is not guessed at."""
    if not isinstance(raw, dict):
        return None
    try:
        rate = Decimal(str(raw["rate_pct"]))
        places = raw["places"]
        rounding = raw["rounding"]
    except (KeyError, decimal.InvalidOperation, ValueError, TypeError):
        return None
    if isinstance(places, bool) or not isinstance(places, int) or not isinstance(rounding, str):
        return None
    if not rate.is_finite() or rate < 0 or rate > MAX_RATE_PCT or not (0 <= places <= MAX_PLACES) or rounding not in ROUNDINGS:
        return None
    return FeeRule(rate, places, rounding)


def receiver_fee(amount: Decimal, rule: FeeRule) -> Decimal:
    """The fee the receiving TEG takes from a credit of `amount`."""
    return (amount * rule.rate_pct / _HUNDRED).quantize(rule.quantum, rounding=getattr(decimal, rule.rounding))


def credited(amount: Decimal, rule: FeeRule) -> Decimal:
    """What the receiver is credited when `amount` arrives."""
    return amount - receiver_fee(amount, rule)


def same_currency_send(required: Decimal, rule: FeeRule) -> Optional[Decimal]:
    """The least amount on the rule's grid whose credit is at least `required`, or None when `required` is not positive or the search
    does not settle inside its bound (a fee that behaves as no fee of this shape). The credit rises by one quantum or none as the amount
    rises by one quantum, so the first amount that covers is the least one, and the walk down from the estimate's floor ends there."""
    if not required.is_finite() or required <= 0:
        return None
    q = rule.quantum
    try:
        estimate = required / (1 - rule.rate_pct / _HUNDRED)
        send = (estimate / q).to_integral_value(rounding=decimal.ROUND_FLOOR) * q - 2 * q
        if send <= 0:
            send = q
        for _ in range(MAX_CLIMB):
            if credited(send, rule) >= required:
                break
            send += q
        else:
            return None
        for _ in range(MAX_CLIMB):
            if send - q > 0 and credited(send - q, rule) >= required:
                send -= q
            else:
                break
        return send
    except (decimal.InvalidOperation, ArithmeticError):
        return None


class Quoted(NamedTuple):
    """The outcome of a priced search: the amount to send (None when the quotes did not settle), the first probe's `amount_out` (what the
    amount the route sends today would deliver, None when that quote failed) and how many quotes were asked."""
    amount: Optional[Decimal]
    probe_out: Optional[Decimal]
    quotes: int


def _ceil_to(value: Decimal, q: Decimal) -> Decimal:
    return (value / q).to_integral_value(rounding=decimal.ROUND_CEILING) * q


async def quoted_send(target: Decimal, probe: Decimal, quote: Callable[[Decimal], Awaitable[Optional[Decimal]]],
                      q: Decimal = Decimal("0.000001")) -> Quoted:
    """The smallest amount whose quoted `amount_out` reaches `target`, found with at most MAX_QUOTES quotes. `probe` is the first amount
    asked about (the amount the route sends today). Each next amount scales the last by target / out and adds the same shortfall again
    on top (a convex price needs more than a linear one: the extra is second order, so a linear quote overshoots by that much and a
    pool's slippage is covered). A quote that returns None (it could not be given) ends the search with nothing: a price is never guessed."""
    best: Optional[Decimal] = None
    amount = probe
    first_out: Optional[Decimal] = None
    asked = 0
    try:
        while asked < MAX_QUOTES:
            out = await quote(amount)
            asked += 1
            if out is None or not out.is_finite() or out <= 0:
                return Quoted(best, first_out, asked)
            if asked == 1:
                first_out = out
            if out >= target:
                if best is None or amount < best:
                    best = amount
                nxt = _ceil_to(amount * target / out, q)
                if nxt >= best or out - target <= target / Decimal(10) ** 9:
                    break
                amount = nxt
                continue
            short = (target - out) / target
            nxt = _ceil_to(amount * target / out * (1 + short), q)
            amount = nxt if nxt > amount else amount + q
    except (decimal.InvalidOperation, ArithmeticError):
        return Quoted(best, first_out, asked)
    return Quoted(best, first_out, asked)


class SendPlan(NamedTuple):
    """What a passport buy will send. `amount` None: nothing can be sized, and `reason` says why. `verdict` is for the counters:
    `covers` (the amount sent today already reaches the order), `short` (it would not: this plan does), `unknown` (nothing could be sized)."""
    amount: Optional[Decimal]
    verdict: str
    reason: str


def plan_same_currency(required: Decimal, stated_rule: Any, today: Decimal) -> SendPlan:
    rule = parse_fee_rule(stated_rule)
    if rule is None:
        return SendPlan(None, "unknown", "the venue did not state the fee its TEG takes from a cross-registry credit (or stated one outside the bounds)")
    send = same_currency_send(required, rule)
    if send is None:
        return SendPlan(None, "unknown", "the amount that covers the order could not be worked out from the venue's fee rule")
    try:
        covers = credited(today, rule) >= required
    except (decimal.InvalidOperation, ArithmeticError):
        covers = False
    return SendPlan(send, "covers" if covers else "short", "")


async def plan_cross_currency(required: Decimal, buffer_pct: int, today: Decimal,
                              quote: Callable[[Decimal], Awaitable[Optional[Decimal]]]) -> SendPlan:
    target = required * (Decimal(100 + int(buffer_pct)) / _HUNDRED)
    got = await quoted_send(target, today, quote)
    if got.amount is None:
        return SendPlan(None, "unknown", "the FX price did not settle in three quotes")
    covers = got.probe_out is not None and got.probe_out >= target
    return SendPlan(got.amount, "covers" if covers else "short", "")
