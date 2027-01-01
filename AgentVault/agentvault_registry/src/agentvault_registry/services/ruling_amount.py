"""92-CN point 8: what a ruling's claim is worth, in one place, for a payment here and for one to another registry.

The ledger counts to 18 places. A claim is taken as it was filed, at that scale: cut there, never rounded up, never cut
to whole units. Between two registries a whole amount crosses as the integer every release reads and a part of a unit as
its own digits. A home of a release before this one reads whole units only: it refuses the part, and is asked once more
for the whole units of the claim; what is left reads as not collected."""
from decimal import Decimal, InvalidOperation, ROUND_DOWN, localcontext
from typing import Any, Dict, Tuple, Union

_STEP = Decimal("1e-18")
_JSON = {"Content-Type": "application/json"}


def exact(value: Any) -> Decimal:
    """`value` at the ledger's scale, never below zero; 0 for anything that is no amount."""
    try:
        d = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal(0)
    if not d.is_finite() or d <= 0:
        return Decimal(0)
    if d.as_tuple().exponent < -18:
        with localcontext() as ctx:
            ctx.prec = 80
            d = d.quantize(_STEP, rounding=ROUND_DOWN)
    return d


def has_part(value: Any) -> bool:
    """True when the amount holds a part of a unit."""
    d = exact(value)
    return d != d.to_integral_value(rounding=ROUND_DOWN)


def words(value: Any) -> str:
    """The amount in plain digits: no exponent, no trailing zeros (2, 2.75, 0.5)."""
    text = format(exact(value), "f")
    return (text.rstrip("0").rstrip(".") or "0") if "." in text else text


def shown(value: Any) -> Decimal:
    """A settlement's figure as its readers have always had it: six places, more only when the amount holds more."""
    text = words(value)
    with localcontext() as ctx:
        ctx.prec = 80
        d = Decimal(text)
        return d if len(text.partition(".")[2]) > 6 else d.quantize(Decimal("0.000001"))


def wire(value: Any) -> Union[int, str]:
    """How an amount crosses to another registry, into an event or into an answer: a whole amount as an integer (what
    every release reads and sends today), one with a part of a unit as its digits."""
    return words(value) if has_part(value) else int(exact(value))


def _refuses_amount(response: Any) -> bool:
    """True when a refused request (422) names the field `amount` of its body."""
    if response.status_code != 422:
        return False
    text = str(response.text).replace(" ", "")
    return "body->amount" in text or '"body","amount"' in text


async def post_slash_request(client: Any, url: str, payload: Dict[str, Any]) -> Tuple[Any, Decimal]:
    """Ask a home registry to slash `payload["amount"]`. (its answer, the amount asked of it): a home that reads whole
    units only refuses a part of a unit before it records anything, and is asked once more for the whole units; 0 asked
    when the claim holds less than one unit."""
    amount = exact(payload["amount"])
    response = await client.post(url, json=payload, headers=_JSON)
    if not has_part(amount) or not _refuses_amount(response):
        return response, amount
    whole = int(amount)
    if whole < 1:
        return response, Decimal(0)
    return await client.post(url, json={**payload, "amount": whole}, headers=_JSON), Decimal(whole)


def whole_units_note(asked: Decimal, claimed: Any) -> str:
    """The settlement's line when a home could be asked for less than the claim."""
    if asked <= 0:
        return (f"The defendant's registry reads whole units only and {words(claimed)} is less than one unit, so "
                f"nothing was asked of it.")
    return (f"The defendant's registry reads whole units only: {words(asked)} of the {words(claimed)} claimed were "
            f"asked of it.")
