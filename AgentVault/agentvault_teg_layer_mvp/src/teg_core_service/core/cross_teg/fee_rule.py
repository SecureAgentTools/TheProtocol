"""The fee this TEG takes from a cross-registry credit: one rule, written once.

A transfer that arrives from another registry credits the receiver `amount - fee` and the fee collector `fee`, in the two-phase
accept, in the asynchronous credit (single, bulk) and in the reversal of an asynchronous credit. All four read the rule here.
The rule is also what this TEG tells the registry in front of it (GET /api/v1/admin/forensics/cross-fee-rule): a buyer's registry
that must send an amount which, after this fee, still covers an order asks for it and computes with the rate, the places and the
rounding stated here, never with figures of its own.

    fee(amount) = round(amount * RATE_PCT / 100, PLACES places, ROUNDING)

ROUNDING is written out: it is what `Decimal.quantize` used when it was called with no rounding argument (the default context's,
half even), so no amount changes by moving the expression here. tests/test_cross_fee_rule_89pf.py holds the figures.
"""
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any, Dict

RATE_PCT = Decimal("0.5")          # percent of the amount arriving
PLACES = 6                         # the fee is a whole number of 10^-6 units
ROUNDING = ROUND_HALF_EVEN
_QUANTUM = Decimal(1).scaleb(-PLACES)
_HUNDRED = Decimal("100")


def cross_registry_fee(amount: Decimal) -> Decimal:
    """The fee taken from a cross-registry credit of `amount`."""
    return (amount * RATE_PCT / _HUNDRED).quantize(_QUANTUM, rounding=ROUNDING)


def fee_rule() -> Dict[str, Any]:
    """The rule as the registry in front of this TEG reads it: the rate in percent, the places, the rounding by its decimal-module name."""
    return {"rate_pct": str(RATE_PCT), "places": PLACES, "rounding": ROUNDING, "applies_to": "credit of a cross-registry transfer"}
