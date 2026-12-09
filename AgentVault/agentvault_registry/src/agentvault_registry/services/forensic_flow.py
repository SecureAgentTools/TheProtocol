"""V0683 83-TR: how much of an amount that arrived in an account left with each of its later payments.

A balance is one number: the ledger cannot tell which units came from where. Once an amount we follow (the taint) lands
in an account that already held money, where "it" went next is a rule we choose, and the walk shows two:

  proportional (B, the walk's rule)  every payment out carries the followed share of the balance it left:
                                      out = taint x debit / balance_before; the walk follows these amounts.
  lowest balance (A, the hold's rule) the followed amount stays in the account as long as the balance never drops below
                                      it: after every debit, taint = min(taint, balance_after). What a payment carried
                                      under A is what the taint lost at that debit. A hold suggestion uses A only.

An edge where A carried nothing and B carried something is "reached by mixing": B reaches it, A does not.

The balance comes from the TEG's balance journal (one row per change of an account's balance, with the balance after it;
`new_liquid` is the whole balance, a lock only marks part of it). Each debit row is tied to the transactions that made it:
by its entry_ref first (a cross-TEG send's transfer id, an FX leg's key), then by one transaction of the same cost within
a few seconds, then by a batch of transactions within those seconds whose costs add up to it (a bulk transfer is one
debit). A debit tied to no transaction is named as such ("unattributed"); a completed transaction with no debit row is
still followed, on the balance read before it ("no journal row"). Nothing here reads a database: the caller passes the
rows, so every rule is a function of what was read.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, localcontext, Context
from typing import Any, Dict, List, Optional

CTX = Context(prec=60)
ZERO = Decimal(0)
MATCH_WINDOW = timedelta(seconds=3)
_Q = Decimal("1e-18")


def dec(v: Any) -> Decimal:
    """An amount from its string (never through float); 0 when absent or unreadable."""
    if v is None or isinstance(v, bool):
        return ZERO
    try:
        with localcontext(CTX):
            return Decimal(str(v))
    except (InvalidOperation, ValueError):
        return ZERO


def amt(d: Optional[Decimal]) -> Optional[str]:
    """An amount as a string of at most 18 decimals, without trailing zeros."""
    if d is None:
        return None
    with localcontext(CTX):
        s = format(d.quantize(_Q).normalize(), "f")
    return "0" if s in ("-0", "0") else s


def ts(v: Any) -> Optional[datetime]:
    if v is None:
        return None
    if isinstance(v, datetime):
        dt = v
    else:
        try:
            dt = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        except ValueError:
            return None
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


@dataclass
class Out:
    """What one transaction out of the account carried: to its receiver (b, a) and to the fee (fee_b, fee_a)."""
    row: Dict[str, Any]
    b: Decimal
    a: Decimal
    fee_b: Decimal
    fee_a: Decimal
    balance_before: Decimal
    tied_by: str                    # ref | amount | batch | no_journal_row

    @property
    def mixing(self) -> bool:
        return self.a == 0 and self.b > 0


@dataclass
class Flow:
    outs: List[Out] = field(default_factory=list)
    unattributed: List[Dict[str, Any]] = field(default_factory=list)
    held_b: Decimal = ZERO
    held_a: Decimal = ZERO
    lowest: Optional[Decimal] = None
    balance_end: Optional[Decimal] = None
    arrival_found: bool = False
    notes: List[str] = field(default_factory=list)


def _cost(o: Dict[str, Any]) -> Decimal:
    with localcontext(CTX):
        return dec(o.get("amount")) + dec(o.get("fee"))


def _tie(debit: Dict[str, Any], pool: List[Dict[str, Any]]) -> tuple:
    """The completed transactions that made one debit row, and how they were tied ('' when none)."""
    with localcontext(CTX):
        size = -dec(debit.get("delta_liquid"))
    at = ts(debit.get("at"))
    ref = debit.get("entry_ref")
    if ref:
        by_ref = [o for o in pool if o.get("transaction_id") == ref or o.get("attached_message") in (f"fxref:{ref}",
                                                                                                   f"exref:{ref}")]
        if by_ref and sum((_cost(o) for o in by_ref), ZERO) == size:
            return by_ref, "ref"
    near = [o for o in pool if at is not None and ts(o.get("at")) is not None and abs(ts(o["at"]) - at) <= MATCH_WINDOW]
    near.sort(key=lambda o: (abs(ts(o["at"]) - at), o.get("transaction_id") or ""))
    for o in near:
        if _cost(o) == size:
            return [o], "amount"
    if len(near) > 1 and sum((_cost(o) for o in near), ZERO) == size:
        return near, "batch"
    return [], ""


def account_flow(journal: List[Dict[str, Any]], outflows: List[Dict[str, Any]], t_in: datetime, b_in: Decimal,
                 a_in: Decimal, *, arrival_ref: Optional[str] = None, arrival_amount: Optional[Decimal] = None,
                 opening: Optional[Decimal] = None) -> Flow:
    """Follow b_in (proportional) and a_in (lowest balance) that arrived at t_in through the account's later debits.

    journal: the account's rows from shortly before t_in, oldest first ({at, delta_liquid, liquid, entry_type,
    entry_ref}); outflows: its transactions to other accounts from t_in on (the TEG's rows, every status; only completed
    ones carry money)."""
    f = Flow()
    rows = sorted(journal, key=lambda r: (ts(r.get("at")) or t_in, r.get("id") or 0))
    pool = sorted((o for o in outflows if o.get("status") == "completed" and ts(o.get("at")) is not None
                   and ts(o["at"]) >= t_in - MATCH_WINDOW),
                  key=lambda o: (ts(o["at"]), o.get("transaction_id") or ""))

    # where the followed amount entered: its own credit row (by ref, else by amount near t_in); else the first row at or
    # after t_in (the arrival's row was not read: the balance read may not hold it, so a share never exceeds the whole)
    start = None
    credits = [(i, r) for i, r in enumerate(rows) if dec(r.get("delta_liquid")) > 0]
    if arrival_ref:
        start = next((i for i, r in credits if r.get("entry_ref") == arrival_ref), None)
    if start is None and arrival_amount is not None:
        near = [(abs(ts(r.get("at")) - t_in), i) for i, r in credits
                if ts(r.get("at")) is not None and abs(ts(r["at"]) - t_in) <= MATCH_WINDOW
                and dec(r.get("delta_liquid")) == arrival_amount]
        if near:
            start = min(near)[1]
    if start is not None:
        f.arrival_found = True
        after = rows[start + 1:]
        balance = dec(rows[start].get("liquid"))
    else:
        after = [r for r in rows if ts(r.get("at")) is not None and ts(r["at"]) >= t_in - MATCH_WINDOW]
        before = [r for r in rows if r not in after]
        balance = dec(before[-1].get("liquid")) if before else (opening if opening is not None else ZERO)
        f.notes.append("arrival row not found in the balance journal; shares use the balance as read")

    # tie every debit row to its transactions first (the rule needs no taint), then add the transactions no row made
    stream: List[Dict[str, Any]] = []
    claimed: set = set()
    for r in after:
        d = dec(r.get("delta_liquid"))
        item = {"at": ts(r.get("at")), "delta": d, "after": dec(r.get("liquid")), "row": r, "outs": [], "tied_by": ""}
        if d < 0:
            free = [o for o in pool if o["transaction_id"] not in claimed]
            outs, how = _tie(r, free)
            item["outs"], item["tied_by"] = outs, how
            claimed.update(o["transaction_id"] for o in outs)
        stream.append(item)
    for o in pool:
        if o["transaction_id"] in claimed or ts(o["at"]) < t_in:
            continue
        stream.append({"at": ts(o["at"]), "delta": -_cost(o), "after": None, "row": None, "outs": [o],
                       "tied_by": "no_journal_row"})
    stream.sort(key=lambda x: (x["at"], 0 if x["row"] is not None else 1))

    with localcontext(CTX):
        tb, ta = b_in, a_in
        # the lowest balance since the arrival: from the arrival's own row when it was found, else from the first row
        # read after it (the balance before an unfound arrival does not hold it, so it bounds nothing)
        lowest: Optional[Decimal] = balance if f.arrival_found else None
        for x in stream:
            d = x["delta"]
            before_bal = (x["after"] - d) if x["after"] is not None else balance
            after_bal = x["after"] if x["after"] is not None else before_bal + d
            balance = after_bal
            if d >= 0:
                lowest = after_bal if lowest is None else min(lowest, after_bal)
                continue
            size = -d
            denom = max(before_bal, tb, size)
            out_b = tb * size / denom if denom > 0 else ZERO
            a_before = ta
            ta = min(ta, max(after_bal, ZERO))
            out_a = a_before - ta
            tb -= out_b
            lowest = after_bal if lowest is None else min(lowest, after_bal)
            if not x["outs"]:
                f.unattributed.append({"at": x["at"].isoformat(), "amount": amt(size), "b": amt(out_b), "a": amt(out_a),
                                       "entry_type": (x["row"] or {}).get("entry_type"),
                                       "entry_ref": (x["row"] or {}).get("entry_ref")})
                continue
            for o in x["outs"]:
                share = _cost(o) / size
                part_amount = dec(o.get("amount")) / _cost(o) if _cost(o) > 0 else ZERO
                ob, oa = out_b * share, out_a * share
                f.outs.append(Out(row=o, b=ob * part_amount, a=oa * part_amount, fee_b=ob - ob * part_amount,
                                  fee_a=oa - oa * part_amount, balance_before=before_bal, tied_by=x["tied_by"]))
        f.held_b, f.held_a, f.lowest, f.balance_end = tb, ta, (balance if lowest is None else lowest), balance
    if any(x["tied_by"] == "no_journal_row" for x in stream):
        f.notes.append("a transaction with no balance journal row: its share uses the balance read before it")
    return f
