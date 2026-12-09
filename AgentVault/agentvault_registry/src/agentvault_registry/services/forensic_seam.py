"""V0683 83-TR: the class of one cross-frame move, read from its two sides, for the outflow walk's border mark.

The classes and their meaning are the seam verdict's (TPSA-SEAM-1.0; the SDK's theprotocol.seam): matched, in_flight,
refunded, late, unequal, orphan, not_measured. The SDK classifies whole streams of two frames; the walk needs one move at
a time, at the moment it reaches a border, so the per-move rules are kept here, each from the same contract:

  fx     a swap: the lock leg on the sending frame, the credit (and fee) leg on the receiving one, tied by their keys
         (uuid5 over "fx:<swap_id>:<leg>"); matched when the lock took amount_in, the credit paid amount_out to the
         receiver, the fee leg took at most the fee and the rate is the booth's own for the reserves it priced from;
         refunded when the refund leg returned the lock and no credit exists.
  saga   an asynchronous transfer: Initiated on the sender's frame, Settled (and Reversed) on the receiver's, Refunded on
         the sender's, tied by transfer_id; one amount throughout.
  2pc    a two-phase transfer: the sender's cross_teg_send row and the receiver's cross_teg_receive row share the transfer
         id; matched when the credit and its fee add up to what was sent. (The SDK cannot tie these from the events
         alone and says not_measured, not_tied_2pc; the walk reads both TEGs' rows, so it can.)

A move that is not matched stops the walk at the border with its class and reason.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_EVEN, Context, Decimal, localcontext
from typing import Any, Dict, List, Optional, Tuple

from .forensic_flow import CTX, ZERO, amt, dec, ts
from .fx_leg_keys import leg_key

CLASSES = ("matched", "in_flight", "refunded", "late", "unequal", "orphan", "not_measured")
DEADLINE = timedelta(minutes=15)          # a move younger than this with a missing side is in flight, older is late
_PRICE = Context(prec=28, rounding=ROUND_HALF_EVEN)
_MICRO = Decimal("0.000001")


def fx_keys(swap_id: str) -> Dict[str, str]:
    return {leg: leg_key(swap_id, leg) for leg in ("leg1-lock", "leg2-credit", "leg2-fee", "refund")}


def _missing(at: Optional[datetime], now: datetime, reason: str) -> Tuple[str, str]:
    if at is not None and now - at <= DEADLINE:
        return "in_flight", reason
    return "late", reason


def rate_ok(s: Dict[str, Any]) -> bool:
    """The booth's price: a pool swap from the two reserves it priced from (constant product), else amount_in x rate;
    amount_out plus the fee equals the gross, to the micro unit (the SDK's _rate_ok)."""
    a, a_out, fee, rate = dec(s.get("amount_in")), dec(s.get("amount_out")), dec(s.get("fee")), dec(s.get("rate"))
    if a <= 0 or rate <= 0 or s.get("fee") is None:
        return False
    src = dec(s.get("source_reserve")) if s.get("source_reserve") is not None else None
    dst = dec(s.get("dest_reserve")) if s.get("dest_reserve") is not None else None
    with localcontext(_PRICE):
        if src is not None and dst is not None and src > 0 and dst > 0:
            gross = (dst - src * dst / (src + a)).quantize(_MICRO)
            quotient_ok = (gross / a) == rate
        else:
            gross = (a * rate).quantize(_MICRO)
            quotient_ok = True
    with localcontext(CTX):
        return a_out + fee == gross and quotient_ok


def classify_fx(settled: Optional[Dict[str, Any]], lock: Optional[Dict[str, Any]], credits: List[Dict[str, Any]],
                fees: List[Dict[str, Any]], refunds: List[Dict[str, Any]], *, now: datetime,
                at: Optional[datetime] = None) -> Dict[str, Any]:
    """One swap from its legs (TEG rows: {transaction_id, sender, receiver, amount, fee, status, at}). settled: the
    FxSwapSettled data on the sending frame (None when the swap did not settle)."""
    done = lambda rows: [r for r in rows if r.get("status") == "completed"]          # noqa: E731
    credits, fees, refunds = done(credits), done(fees), done(refunds)
    s = settled or {}
    a_in, a_out = dec(s.get("amount_in")), dec(s.get("amount_out"))
    out = {"path": "fx", "sent": amt(a_in) if settled else (amt(dec(lock.get("amount"))) if lock else None),
           "credited": None, "refunded": None}
    if len(credits) > 1 or len(refunds) > 1 or len(fees) > 1:
        return {**out, "class": "unequal", "reason": "duplicate_leg"}
    credit = credits[0] if credits else None
    refund = refunds[0] if refunds else None
    if credit is not None:
        out["credited"] = amt(dec(credit.get("amount")))
    if refund is not None:
        out["refunded"] = amt(dec(refund.get("amount")))
    if credit is not None and refund is not None:
        return {**out, "class": "unequal", "reason": "credit_and_refund"}
    if lock is None or lock.get("status") != "completed":
        return {**out, "class": "not_measured" if credit is None and refund is None else "unequal", "reason": "missing_lock"}
    if settled and credit is not None:
        if dec(lock.get("amount")) != a_in:
            return {**out, "class": "unequal", "reason": "lock"}
        if dec(credit.get("amount")) != a_out or (s.get("to") and credit.get("receiver") != s.get("to")):
            return {**out, "class": "unequal", "reason": "credit_amount"}
        if fees and not (ZERO < dec(fees[0].get("amount")) <= dec(s.get("fee"))):
            return {**out, "class": "unequal", "reason": "reserve"}
        if not rate_ok(s):
            return {**out, "class": "unequal", "reason": "rate"}
        return {**out, "class": "matched", "reason": None}
    if not settled and refund is not None:
        if dec(refund.get("amount")) != dec(lock.get("amount")) or refund.get("receiver") != lock.get("sender"):
            return {**out, "class": "unequal", "reason": "refund"}
        return {**out, "class": "refunded", "reason": None}
    cls, why = _missing(at or ts(lock.get("at")), now, "missing_credit" if settled else "missing_refund")
    return {**out, "class": cls, "reason": why}


def classify_2pc(send: Optional[Dict[str, Any]], receives: List[Dict[str, Any]], *, now: datetime,
                 refunded: Optional[Decimal] = None) -> Dict[str, Any]:
    """A two-phase transfer from the sender's cross_teg_send row and the receiver's cross_teg_receive rows."""
    receives = [r for r in receives if r.get("status") == "completed"]
    sent = dec(send.get("amount")) if send else None
    out = {"path": "2pc", "sent": amt(sent), "credited": None, "refunded": amt(refunded) if refunded else None}
    if len(receives) > 1:
        return {**out, "class": "unequal", "reason": "duplicate_leg"}
    if send is None:
        return {**out, "class": "not_measured", "reason": "send_not_read"}
    if receives:
        r = receives[0]
        with localcontext(CTX):
            got = dec(r.get("amount")) + dec(r.get("fee"))
        out["credited"] = amt(dec(r.get("amount")))
        if refunded:
            return {**out, "class": "unequal", "reason": "credit_and_refund"}
        if got != sent:
            return {**out, "class": "unequal", "reason": "amount"}
        return {**out, "class": "matched", "reason": None}
    if send.get("status") in ("failed", "reversed") or refunded:
        return {**out, "class": "refunded", "reason": None}
    cls, why = _missing(ts(send.get("at")), now, "missing_credit_or_refund")
    return {**out, "class": cls, "reason": why}


def classify_saga(initiated: Optional[Dict[str, Any]], settled: List[Dict[str, Any]], refunded: List[Dict[str, Any]],
                  reversed_: List[Dict[str, Any]], *, now: datetime) -> Dict[str, Any]:
    """An asynchronous transfer from its four events' data (Initiated and Refunded on the sender's frame, Settled and
    Reversed on the receiver's), each list the events read for its transfer id."""
    out = {"path": "saga", "sent": None, "credited": None, "refunded": None}
    if initiated is None:
        return {**out, "class": "not_measured", "reason": "send_not_read"}
    sent = dec(initiated.get("amount"))
    out["sent"] = amt(sent)
    if len(settled) > 1 or len(refunded) > 1 or len(reversed_) > 1:
        return {**out, "class": "unequal", "reason": "duplicate_leg"}
    credit, refund, reversal = (settled or [None])[0], (refunded or [None])[0], (reversed_ or [None])[0]
    amounts = [dec((x or {}).get("amount")) for x in (credit, refund, reversal) if x is not None]
    if credit is not None:
        with localcontext(CTX):
            out["credited"] = amt(dec(credit.get("amount")) - (dec(reversal.get("amount")) if reversal else ZERO))
    if refund is not None:
        out["refunded"] = amt(dec(refund.get("amount")))
    if any(a != sent for a in amounts):
        return {**out, "class": "unequal", "reason": "amount"}
    if credit is not None and refund is None:
        if reversal is None:
            return {**out, "class": "matched", "reason": None}
        cls, why = _missing(ts(reversal.get("at")), now, "missing_refund")
        return {**out, "class": "unequal" if cls == "late" else cls,
                "reason": "reversed_without_refund" if cls == "late" else why}
    if refund is not None and credit is None:
        return {**out, "class": "refunded", "reason": None}
    if credit is not None and refund is not None:
        if reversal is not None:
            return {**out, "class": "refunded", "reason": None}
        cls, why = _missing(ts(refund.get("at")), now, "missing_reversal")
        return {**out, "class": "unequal" if cls == "late" else cls,
                "reason": "credit_and_refund" if cls == "late" else why}
    cls, why = _missing(ts(initiated.get("at")), now, "missing_credit_or_refund")
    return {**out, "class": cls, "reason": why}


def now_utc() -> datetime:
    return datetime.now(timezone.utc)
