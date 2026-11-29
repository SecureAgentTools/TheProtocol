"""Recompute the auditor's seam verdict (TPSA-SEAM-1.0): conservation across the seam between two frames.

The auditor's network step (V0677 77-S3) reads two frames' own event stores, ties each move between them by its own ids, puts it in one
class and publishes a signed verdict per pair (GET /api/auditor/seam/<pair>). This module is the other half of that promise (77-S5): anyone
holding the two streams recomputes the verdict from the same events, by the same rules, and gets the same classes. The rules are the
contract `sessionlogs2026/CONTRACT_2026-11-25_SEAM_VERDICT.md` (v2), written from it alone, never from the auditor's code; the golden
vectors in tests/fixtures/seam hold both sides to it.

    compute(frames, deadlines_s, computed_at) -> (moves, body)    the rules, over events you already hold
    verify_row(row, jwks)                                         a published row: its digest, its Ed25519 signature, its key id
    check_seam(row, read_events, jwks=None) -> SeamCheck           recompute a published verdict from the two stores and compare
    export_reader(base_url, headers=...)                          read_events over a store's GET /api/v1/events/export

The store's export is not public: it admits the store's internal key (X-Internal-Key) or an SVID its own terminator forwards. Without
such a credential the golden vectors are what you can run. Amounts are exact decimals throughout (a context of precision 1000), the
price alone in the booth's own context (precision 28, half-even); no float is ever used.
"""
from __future__ import annotations

import base64
import hashlib
import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_EVEN, Context, Decimal, InvalidOperation, localcontext
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

STANDARD = "TPSA-SEAM-1.0"
KIND = "tp.seam.verdict.v1"
RESERVE = "did:theprotocol:teg_system_fx_reserve"
LBC = "LedgerBalanceChanged"
FX_SENDS = ("FxSwapSettled", "FxSwapRefunded")
SAGA = ("CrossFrameTransferInitiated", "CrossFrameTransferSettled", "CrossFrameTransferRefunded", "CrossFrameTransferReversed")
TYPES = (LBC,) + FX_SENDS + SAGA
CLASSES = ("matched", "in_flight", "refunded", "late", "unequal", "orphan", "not_measured")
_EXACT = Context(prec=1000)
_PRICE = Context(prec=28, rounding=ROUND_HALF_EVEN)
_MICRO = Decimal("0.000001")
_UNPUBLISHED_IN_BODY = ("chain_index", "prev_digest", "mode")


# ── values ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def _d(v: Any) -> Optional[Decimal]:
    """An amount from its JSON string (never through float); None when absent or unreadable."""
    if v is None or isinstance(v, bool):
        return None
    try:
        with localcontext(_EXACT):
            return Decimal(str(v))
    except (InvalidOperation, ValueError):
        return None


def _ts(v: Any) -> Optional[datetime]:
    if v is None:
        return None
    if isinstance(v, datetime):
        dt = v
    else:
        dt = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _fmt(dt: Optional[datetime]) -> Optional[str]:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ") if dt is not None else None


def _amount(d: Decimal) -> str:
    with localcontext(_EXACT):
        s = format(d.normalize(), "f")
    return "0" if s in ("-0", "0") else s


def _eq(a: Optional[Decimal], b: Optional[Decimal]) -> bool:
    if a is None or b is None:
        return False
    with localcontext(_EXACT):
        return a == b


def _low(v: Any) -> str:
    return str(v or "").strip().lower()


def leg_key(swap_id: Any, leg: str) -> str:
    """The key an FX leg carries as its `ref` (the booth's fx_leg_keys): uuid5 over "fx:<swap_id>:<leg>", the swap id as recorded."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"fx:{swap_id}:{leg}"))


def _is_v5(ref: Any) -> bool:
    try:
        return uuid.UUID(str(ref)).version == 5
    except (ValueError, AttributeError, TypeError):
        return False


def _entry(ev: dict, did: str) -> Optional[dict]:
    for e in (ev.get("data") or {}).get("entries") or []:
        if isinstance(e, dict) and e.get("agent_did") == did:
            return e
    return None


def _liquid(ev: Optional[dict], did: str) -> Optional[Decimal]:
    e = _entry(ev, did) if ev else None
    return _d(e.get("delta_liquid")) if e else None


# ── a frame, as read ───────────────────────────────────────────────────────────────────────────────────────────────────────────

@dataclass
class _Frame:
    name: str
    from_seq: int
    from_read_at: datetime
    position: int
    read_at: datetime
    stream: List[dict]                      # every event of the seven types, seq 1..position, by seq
    read: List[dict] = field(default_factory=list)
    tegs: List[str] = field(default_factory=list)
    fx_teg: Optional[str] = None
    two_fx_tegs: bool = False
    unit: Optional[str] = None
    two_units: bool = False
    as_of: Optional[datetime] = None
    ties_from: Optional[datetime] = None
    ties_from_seq: Optional[int] = None
    ties_end: Optional[datetime] = None
    ties_end_seq: Optional[int] = None
    by_ref: Dict[str, List[dict]] = field(default_factory=dict)

    def in_fx(self, seq: int) -> bool:
        return self.ties_from_seq is not None and self.ties_from_seq <= seq <= self.position

    def in_saga(self, seq: int) -> bool:
        return self.from_seq < seq <= self.position

    def entry(self) -> dict:
        return {"frame": self.name, "tegs": self.tegs, "fx_teg": self.fx_teg, "unit": self.unit, "from_seq": self.from_seq,
                "from_read_at": _fmt(self.from_read_at), "position": self.position, "read_at": _fmt(self.read_at),
                "as_of": _fmt(self.as_of), "ties_from": _fmt(self.ties_from), "ties_from_seq": self.ties_from_seq,
                "ties_end": _fmt(self.ties_end), "ties_end_seq": self.ties_end_seq}


def _reserve_lbc(ev: dict) -> bool:
    return ev.get("event_type") == LBC and _entry(ev, RESERVE) is not None


def _build_frame(spec: dict) -> _Frame:
    position = int(spec["position"])
    stream = sorted((e for e in spec.get("events") or []
                     if e.get("event_type") in TYPES and e.get("seq") is not None and int(e["seq"]) <= position),
                    key=lambda e: int(e["seq"]))
    f = _Frame(name=_low(spec["frame"]), from_seq=int(spec["from_seq"]), from_read_at=_ts(spec["from_read_at"]),
               position=position, read_at=_ts(spec["read_at"]), stream=stream)
    # the ties (§1.5): the first balance event with a ref and a reserve entry starts them; a later reserve movement without a ref ends them
    for e in stream:
        if _reserve_lbc(e) and (e.get("data") or {}).get("ref"):
            f.ties_from, f.ties_from_seq = _ts(e["timestamp"]), int(e["seq"])
            break
    if f.ties_from_seq is not None:
        for e in stream:
            if int(e["seq"]) > f.ties_from_seq and _reserve_lbc(e) and not (e.get("data") or {}).get("ref"):
                f.ties_end, f.ties_end_seq = _ts(e["timestamp"]), int(e["seq"])
                break
    start = min(f.from_seq, f.ties_from_seq - 1) if f.ties_from_seq is not None else f.from_seq
    f.read = [e for e in stream if int(e["seq"]) > start]
    lbcs = [e for e in f.read if e.get("event_type") == LBC]
    f.tegs = sorted({str((e.get("data") or {}).get("frame")) for e in lbcs if (e.get("data") or {}).get("frame") is not None})
    fx_tegs = {str((e.get("data") or {}).get("frame")) for e in lbcs if _entry(e, RESERVE) is not None}
    f.two_fx_tegs = len(fx_tegs) > 1
    f.fx_teg = next(iter(fx_tegs)) if len(fx_tegs) == 1 else None
    units = {str((e.get("data") or {}).get("unit")) for e in lbcs if (e.get("data") or {}).get("unit")}
    f.two_units = len(units) > 1
    f.unit = next(iter(units)) if len(units) == 1 else None
    f.as_of = max((_ts(e["timestamp"]) for e in f.read), default=None)
    for e in lbcs:
        ref = (e.get("data") or {}).get("ref")
        if ref is not None:
            f.by_ref.setdefault(str(ref), []).append(e)
    return f


# ── moves ──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

@dataclass
class _Move:
    path: str
    id: str
    frm: Optional[str]
    to: Optional[str]
    cls: str
    reason: Optional[str]
    seq: int
    sent: Optional[Tuple[str, Decimal]] = None
    credited: Optional[Tuple[str, Decimal]] = None
    refunded: Optional[Tuple[str, Decimal]] = None

    def public(self) -> dict:
        return {"path": self.path, "id": self.id, "from": self.frm, "to": self.to, "class": self.cls, "reason": self.reason}


def _unit_key(u: Optional[str]) -> str:
    return u if u else "unknown"


def _first_by_seq(evs: Sequence[dict]) -> Optional[dict]:
    return min(evs, key=lambda e: int(e["seq"])) if evs else None


def _pending(t: datetime, read_at: datetime, deadline: timedelta) -> bool:
    """Still in flight: read_at - t <= deadline (exactly at the deadline is still in flight)."""
    return read_at - t <= deadline


def _fx_moves(a: _Frame, b: _Frame, d: timedelta, all_send_keys: set) -> List[_Move]:
    moves: List[_Move] = []
    sends: Dict[str, List[dict]] = {}
    for e in a.read:
        if e.get("event_type") in FX_SENDS and a.in_fx(int(e["seq"])):
            sends.setdefault(str((e.get("data") or {}).get("swap_id")), []).append(e)
    for swap_id, evs in sends.items():
        evs = sorted(evs, key=lambda e: int(e["seq"]))
        send = evs[0]
        s = send.get("data") or {}
        t, seq = _ts(send["timestamp"]), int(send["seq"])
        kinds = {e["event_type"] for e in evs}
        dest = _low(s.get("dest_frame"))
        m = _Move("fx", swap_id, a.name, b.name if dest == b.name else (dest or None), "", None, seq)
        settled = "FxSwapSettled" in kinds

        def nm(reason: str) -> _Move:
            m.cls, m.reason = "not_measured", reason
            return m

        if not dest or dest != b.name:
            moves.append(nm("peer_not_given")); continue
        if a.two_fx_tegs or b.two_fx_tegs:
            moves.append(nm("two_fx_tegs")); continue
        if a.ties_from_seq is None or b.ties_from_seq is None or not (t > b.ties_from):
            moves.append(nm("no_ties")); continue
        if (a.ties_end_seq is not None and seq > a.ties_end_seq) or (b.ties_end is not None and not (t < b.ties_end)):
            moves.append(nm("ties_ended")); continue
        keys = {leg: leg_key(swap_id, leg) for leg in ("leg1-lock", "leg2-credit", "leg2-fee", "refund")}
        own = {"leg1-lock": a, "refund": a, "leg2-credit": b, "leg2-fee": b}
        other = {"leg1-lock": b, "refund": b, "leg2-credit": a, "leg2-fee": a}
        dup = any(len(own[l].by_ref.get(k, [])) > 1 or other[l].by_ref.get(k) for l, k in keys.items())
        lock = _first_by_seq(a.by_ref.get(keys["leg1-lock"], []))
        credit = _first_by_seq(b.by_ref.get(keys["leg2-credit"], []))
        fee = _first_by_seq(b.by_ref.get(keys["leg2-fee"], []))
        refund = _first_by_seq(a.by_ref.get(keys["refund"], []))
        a_in, a_out, fee_amt = _d(s.get("amount_in")), _d(s.get("amount_out")), _d(s.get("fee"))
        m.sent = (_unit_key(s.get("source_currency")), a_in if a_in is not None else Decimal(0))
        if credit is not None:
            m.credited = (_unit_key((credit.get("data") or {}).get("unit") or s.get("dest_currency")),
                          _liquid(credit, s.get("to")) or Decimal(0))
        if refund is not None:
            m.refunded = (_unit_key((refund.get("data") or {}).get("unit") or s.get("source_currency")),
                          _liquid(refund, s.get("from")) or Decimal(0))
        if dup:
            m.cls, m.reason = "unequal", "duplicate_leg"
        elif (credit is not None and refund is not None) or (settled and refund is not None) or \
                ("FxSwapRefunded" in kinds and credit is not None) or (settled and "FxSwapRefunded" in kinds):
            m.cls, m.reason = "unequal", "credit_and_refund"
        elif settled and lock is not None and credit is not None:
            why = _fx_settled_check(s, lock, credit, fee, a_in, a_out, fee_amt)
            m.cls, m.reason = ("matched", None) if why is None else ("unequal", why)
        elif not settled and lock is not None and refund is not None:
            why = _fx_refund_check(s, lock, refund, a_in)
            m.cls, m.reason = ("refunded", None) if why is None else ("unequal", why)
        else:
            missing = []                                          # (reason, the frame that holds the leg)
            if lock is None:
                missing.append(("missing_lock", a))
            if settled and credit is None:
                missing.append(("missing_credit", b))
            if not settled and refund is None:
                missing.append(("missing_refund", a))
            m.reason = missing[0][0]
            m.cls = "late" if any(not _pending(t, f.read_at, d) for _, f in missing) else "in_flight"
        if m.cls not in ("matched", "unequal", "orphan"):
            m.credited = None
        if m.cls not in ("refunded",) and not (m.cls == "unequal" and m.refunded is not None):
            m.refunded = None
        moves.append(m)
    return moves


def _fx_settled_check(s: dict, lock: dict, credit: dict, fee: Optional[dict], a_in: Optional[Decimal], a_out: Optional[Decimal],
                      fee_amt: Optional[Decimal]) -> Optional[str]:
    with localcontext(_EXACT):
        if a_in is None or not _eq(_liquid(lock, s.get("from")), -a_in):
            return "lock"
        lu = (lock.get("data") or {}).get("unit")
        if lu is not None and lu != s.get("source_currency"):
            return "lock_unit"
        ce = _entry(credit, s.get("to"))
        if a_out is None or ce is None or not _eq(_d(ce.get("delta_liquid")), a_out) or not _eq(_d(ce.get("delta_staked")), Decimal(0)):
            return "credit_amount"
        cu = (credit.get("data") or {}).get("unit")
        if cu is not None and cu != s.get("dest_currency"):
            return "credit_unit"
        if not _eq(_liquid(lock, RESERVE), a_in) or not _eq(_liquid(credit, RESERVE), -a_out):
            return "reserve"
        if fee is not None:
            x = _liquid(fee, RESERVE)
            if x is None or fee_amt is None or not (Decimal(0) < -x <= fee_amt):
                return "reserve"
    if not _rate_ok(s, a_in, a_out, fee_amt):
        return "rate"
    return None


def _rate_ok(s: dict, a: Decimal, a_out: Decimal, fee_amt: Optional[Decimal]) -> bool:
    rate = _d(s.get("rate"))
    if rate is None or fee_amt is None:
        return False
    src, dst = _d(s.get("source_reserve")), _d(s.get("dest_reserve"))
    with localcontext(_PRICE):
        if src is not None and dst is not None:
            k = src * dst
            gross = (dst - k / (src + a)).quantize(_MICRO)
            quotient_ok = (gross / a) == rate
        else:
            gross = (a * rate).quantize(_MICRO)
            quotient_ok = True
    with localcontext(_EXACT):
        return a_out + fee_amt == gross and quotient_ok


def _fx_refund_check(s: dict, lock: dict, refund: dict, a_in: Optional[Decimal]) -> Optional[str]:
    if a_in is None or not _eq(_liquid(lock, s.get("from")), -a_in):
        return "lock"
    lu = (lock.get("data") or {}).get("unit")
    if lu is not None and lu != s.get("source_currency"):
        return "lock_unit"
    with localcontext(_EXACT):
        if not (_eq(_liquid(refund, s.get("from")), a_in) and _eq(_liquid(refund, RESERVE), -a_in)
                and _eq(_liquid(lock, RESERVE), a_in)):
            return "refund"
    return None


def _fx_orphans(x: _Frame, y: _Frame, d: timedelta, all_send_keys: set) -> List[_Move]:
    out = []
    for e in x.read:
        data = e.get("data") or {}
        ref = data.get("ref")
        if e.get("event_type") != LBC or not x.in_fx(int(e["seq"])) or not _is_v5(ref):
            continue
        r = _liquid(e, RESERVE)
        if r is None or not r < 0 or str(ref) in all_send_keys:
            continue
        t = _ts(e["timestamp"])
        m = _Move("fx", str(ref), None, x.name, "not_measured", None, int(e["seq"]))
        if x.two_fx_tegs or y.two_fx_tegs:
            m.reason = "two_fx_tegs"
        elif x.ties_from_seq is None or y.ties_from_seq is None:
            m.reason = "no_ties"
        elif x.ties_end_seq is not None and int(e["seq"]) > x.ties_end_seq:
            m.reason = "ties_ended"
        elif not all(t - f.ties_from >= d for f in (x, y)):
            m.reason = "near_window_start"
        elif not all(f.read_at - t >= d for f in (x, y)):
            m.reason = "too_young"
        else:
            m.cls, m.reason = "orphan", "no_send"
            with localcontext(_EXACT):
                m.credited = (_unit_key(data.get("unit") or x.unit), -r)
        out.append(m)
    return out


def _saga_moves(a: _Frame, b: _Frame, d: timedelta) -> List[_Move]:
    moves: List[_Move] = []
    names = (a.name, b.name)

    def of(f: _Frame, kind: str, tid: str) -> List[dict]:
        return [e for e in f.read if e.get("event_type") == kind and str((e.get("data") or {}).get("transfer_id")) == tid]

    initiated_a = {str((e.get("data") or {}).get("transfer_id")) for e in a.read if e.get("event_type") == "CrossFrameTransferInitiated"}
    for e in a.read:
        if e.get("event_type") != "CrossFrameTransferInitiated" or not a.in_saga(int(e["seq"])):
            continue
        s = e.get("data") or {}
        tid, t, seq = str(s.get("transfer_id")), _ts(e["timestamp"]), int(e["seq"])
        m = _Move("saga", tid, a.name, _low(s.get("target_frame")) or None, "not_measured", None, seq)
        if _low(s.get("source_frame")) != a.name or _low(s.get("target_frame")) != b.name:
            m.reason = "peer_not_given"; moves.append(m); continue
        if a.two_units or b.two_units:
            m.reason = "two_units"; moves.append(m); continue
        if t - a.from_read_at < d:
            m.reason = "near_window_start"; moves.append(m); continue
        credits = [c for c in of(b, "CrossFrameTransferSettled", tid)
                   if _low((c.get("data") or {}).get("source_frame")) == a.name and _low((c.get("data") or {}).get("target_frame")) == b.name]
        refunds, reversals = of(a, "CrossFrameTransferRefunded", tid), of(b, "CrossFrameTransferReversed", tid)
        credit, refund, reversal = _first_by_seq(credits), _first_by_seq(refunds), _first_by_seq(reversals)
        unit = _unit_key(a.unit)
        amt = _d(s.get("amount"))
        m.sent = (unit, amt if amt is not None else Decimal(0))
        if credit is not None:
            with localcontext(_EXACT):
                c = _d((credit.get("data") or {}).get("amount")) or Decimal(0)
                if reversal is not None:
                    c -= _d((reversal.get("data") or {}).get("amount")) or Decimal(0)
            m.credited = (unit, c)
        if refund is not None:
            m.refunded = (unit, _d((refund.get("data") or {}).get("amount")) or Decimal(0))
        amounts = [_d((x.get("data") or {}).get("amount")) for x in (e, credit, refund, reversal) if x is not None]
        if len(credits) > 1 or len(refunds) > 1 or len(reversals) > 1:
            m.cls, m.reason = "unequal", "duplicate_leg"
        elif a.unit and b.unit and a.unit != b.unit:
            m.cls, m.reason = "unequal", "units_differ"
        elif any(x is None for x in amounts) or len({x for x in amounts}) > 1:
            m.cls, m.reason = "unequal", "amount"
        elif credit is not None and refund is None:
            if reversal is None:
                m.cls = "matched"
            elif _pending(_ts(reversal["timestamp"]), a.read_at, d):
                m.cls, m.reason = "in_flight", "missing_refund"
            else:
                m.cls, m.reason = "unequal", "reversed_without_refund"
        elif refund is not None and credit is None:
            m.cls = "refunded"
        elif credit is not None and refund is not None:
            if reversal is not None:
                m.cls = "refunded"
            elif _pending(_ts(refund["timestamp"]), b.read_at, d):
                m.cls, m.reason = "in_flight", "missing_reversal"
            else:
                m.cls, m.reason = "unequal", "credit_and_refund"
        else:
            late = not _pending(t, a.read_at, d) and not _pending(t, b.read_at, d)
            m.cls, m.reason = ("late" if late else "in_flight"), "missing_credit_or_refund"
        if m.cls not in ("matched", "unequal", "orphan"):
            m.credited = None
        if m.cls != "refunded" and not (m.cls == "unequal" and m.refunded is not None):
            m.refunded = None
        moves.append(m)
    # a refund with no send read
    for e in a.read:
        if e.get("event_type") == "CrossFrameTransferRefunded" and a.in_saga(int(e["seq"])):
            s = e.get("data") or {}
            tid = str(s.get("transfer_id"))
            if tid in initiated_a:
                continue
            moves.append(_Move("saga", tid, a.name, _low(s.get("target_frame")) or None, "not_measured",
                               "two_units" if (a.two_units or b.two_units) else "send_not_read", int(e["seq"])))
    # credits on b: the 2PC notice on its own source frame, a source outside the pair, or an orphan
    for e in b.read:
        if e.get("event_type") != "CrossFrameTransferSettled" or not b.in_saga(int(e["seq"])):
            continue
        s = e.get("data") or {}
        tid, src, seq, t = str(s.get("transfer_id")), _low(s.get("source_frame")), int(e["seq"]), _ts(e["timestamp"])
        if src == b.name:
            moves.append(_Move("2pc", tid, b.name, _low(s.get("target_frame")) or None, "not_measured", "not_tied_2pc", seq)); continue
        if src not in names:
            moves.append(_Move("saga", tid, src or None, b.name, "not_measured", "peer_not_given", seq)); continue
        if src == a.name and tid in initiated_a:
            continue                                              # the credit of a send read: no move of its own
        m = _Move("saga", tid, a.name, b.name, "not_measured", None, seq)
        if a.two_units or b.two_units:
            m.reason = "two_units"
        elif t - a.from_read_at < d:
            m.reason = "near_window_start"
        elif not all(f.read_at - t >= d for f in (a, b)):
            m.reason = "too_young"
        else:
            m.cls, m.reason = "orphan", "no_initiated"
            m.credited = (_unit_key(a.unit), _d(s.get("amount")) or Decimal(0))
        moves.append(m)
    return moves


# ── the verdict body ───────────────────────────────────────────────────────────────────────────────────────────────────────────

def compute(frames: Sequence[dict], deadlines_s: Dict[str, int], computed_at: Any) -> Tuple[List[dict], dict]:
    """The moves and the verdict body of TPSA-SEAM-1.0 for one pair of frames. `frames`: two entries {frame (the trust domain),
    from_seq, from_read_at, position, read_at, events} with the export's own event objects {seq, event_type, timestamp, data}, from
    each frame's read start (a whole stream from seq 1 is fine). The body is the published payload without chain_index, prev_digest,
    mode and invariants.reserves_match_their_moves (which reads each frame's TEG, never a stream)."""
    if len(frames) != 2:
        raise ValueError("a seam verdict compares exactly two frames")
    f1, f2 = sorted((_build_frame(f) for f in frames), key=lambda f: f.name)
    if f1.name == f2.name:
        raise ValueError("a pair is two frames of two trust domains")
    dl = {"fx": int(deadlines_s["fx"]), "saga": int(deadlines_s["saga"])}
    dfx, dsaga = timedelta(seconds=dl["fx"]), timedelta(seconds=dl["saga"])
    send_keys = set()
    for f in (f1, f2):
        for e in f.read:
            if e.get("event_type") in FX_SENDS:
                sid = (e.get("data") or {}).get("swap_id")
                send_keys.update(leg_key(sid, leg) for leg in ("leg1-lock", "leg2-credit", "leg2-fee", "refund"))
    moves: List[_Move] = []
    for a, b in ((f1, f2), (f2, f1)):
        moves += _fx_moves(a, b, dfx, send_keys)
    for x, y in ((f1, f2), (f2, f1)):
        moves += _fx_orphans(x, y, dfx, send_keys)
    for a, b in ((f1, f2), (f2, f1)):
        moves += _saga_moves(a, b, dsaga)

    counts = {c: 0 for c in CLASSES}
    nm: Dict[str, int] = {}
    for m in moves:
        counts[m.cls] += 1
        if m.cls == "not_measured":
            nm[m.reason] = nm.get(m.reason, 0) + 1
    sums = _sums(moves, (f1, f2))
    measured = [m for m in moves if m.cls != "not_measured"]
    fx_measured = [m for m in measured if m.path == "fx"]
    saga_measured = [m for m in measured if m.path == "saga"]
    if any(m.cls == "orphan" for m in moves):
        every_credit = False
    else:
        saga_credit = any(e.get("event_type") == "CrossFrameTransferSettled" and f.in_saga(int(e["seq"]))
                          and _low((e.get("data") or {}).get("source_frame")) != f.name for f in (f1, f2) for e in f.read)
        payout = any(e.get("event_type") == LBC and f.in_fx(int(e["seq"])) and _is_v5((e.get("data") or {}).get("ref"))
                     and (_liquid(e, RESERVE) or Decimal(0)) < 0 for f in (f1, f2) for e in f.read)
        every_credit = True if (saga_credit or payout) else None
    with localcontext(_EXACT):
        one_unit = None if not saga_measured else all(
            Decimal(v["sent"]) - Decimal(v["refunded"]) == Decimal(v["credited"]) + Decimal(v["open"]) for v in sums["saga"].values())
    fx_agree = None if not fx_measured else not any(m.cls == "unequal" for m in fx_measured)
    findings = sorted(({"class": m.cls, "path": m.path, "id": m.id, "from": m.frm, "to": m.to, "reason": m.reason, "seq": m.seq}
                       for m in moves if m.cls in ("unequal", "orphan", "late")),
                      key=lambda x: (x["class"], x["id"], x["path"], x["to"] or "", x["seq"]))
    if counts["unequal"] or counts["orphan"]:
        verdict = "breach"
    elif counts["late"]:
        verdict = "warning"
    elif (moves and all(m.cls == "not_measured" for m in moves)) or \
            (not moves and (f1.ties_from_seq is None or f2.ties_from_seq is None)):
        verdict = "not_measured"
    else:
        verdict = "ok"
    body = {"standard": STANDARD, "kind": KIND, "pair": f"{f1.name}~{f2.name}", "computed_at": _fmt(_ts(computed_at)),
            "deadlines_s": dl, "frames": [f1.entry(), f2.entry()], "counts": counts, "not_measured_by_reason": nm, "sums": sums,
            "invariants": {"every_credit_has_a_send": every_credit, "one_unit_balances": one_unit, "fx_reserves_agree": fx_agree},
            "findings": findings, "verdict": verdict}
    return [m.public() for m in moves], body


def _sums(moves: Sequence[_Move], frames: Sequence[_Frame]) -> dict:
    out: Dict[str, Dict[str, Dict[str, Decimal]]] = {"fx": {}, "saga": {}}
    for path in out:
        for f in frames:
            if f.unit:
                out[path].setdefault(f.unit, {})

    def add(path: str, slot: str, v: Optional[Tuple[str, Decimal]]):
        if v is None:
            return
        u, amt = v
        cell = out[path].setdefault(u, {})
        with localcontext(_EXACT):
            cell[slot] = cell.get(slot, Decimal(0)) + amt

    for m in moves:
        if m.path not in out or m.cls == "not_measured":
            continue
        if m.cls in ("matched", "unequal", "refunded", "in_flight", "late"):
            add(m.path, "sent", m.sent)
        if m.cls in ("matched", "unequal", "orphan"):
            add(m.path, "credited", m.credited)
        if m.cls == "refunded" or (m.cls == "unequal" and m.refunded is not None):
            add(m.path, "refunded", m.refunded)
        if m.cls in ("in_flight", "late"):
            add(m.path, "open", m.sent)
    return {p: {u: {k: _amount(c.get(k, Decimal(0))) for k in ("sent", "refunded", "credited", "open")} for u, c in sorted(cells.items())}
            for p, cells in out.items()}


# ── a published row ────────────────────────────────────────────────────────────────────────────────────────────────────────────

def canonical_json(body: Any) -> str:
    """The exact signed text of a payload (TPSA-1's attest.canonical_json): sorted keys, no spaces, ASCII."""
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _b64url_dec(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


@dataclass(frozen=True)
class RowCheck:
    ok: bool
    reason: Optional[str] = None

    def __bool__(self) -> bool:
        return self.ok


def verify_row(row: dict, jwks: dict) -> RowCheck:
    """A published seam row against the auditor's keys (/.well-known/auditor-jwks.json): sha256(payload) is its digest, its kid is the
    first 16 hex characters of sha256 of the key's raw bytes, and the Ed25519 signature over the payload's exact bytes holds."""
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError as e:  # pragma: no cover - env-dependent
        raise ImportError("verify_row needs the 'cryptography' package (pip install 'theprotocol-sdk[anp]')") from e
    if not isinstance(row, dict) or not isinstance(jwks, dict):
        return RowCheck(False, "malformed")
    payload, digest, sig, kid = row.get("payload"), row.get("digest"), row.get("signature"), row.get("kid")
    if not all(isinstance(v, str) and v for v in (payload, digest, sig, kid)):
        return RowCheck(False, "malformed")
    if hashlib.sha256(payload.encode("utf-8")).hexdigest() != digest:
        return RowCheck(False, "digest")
    key = next((k for k in jwks.get("keys") or [] if isinstance(k, dict) and k.get("kid") == kid), None)
    if key is None or key.get("kty") != "OKP" or key.get("crv") != "Ed25519" or not key.get("x"):
        return RowCheck(False, "unknown_key")
    raw = _b64url_dec(key["x"])
    if hashlib.sha256(raw).hexdigest()[:16] != kid:
        return RowCheck(False, "kid")
    try:
        Ed25519PublicKey.from_public_bytes(raw).verify(_b64url_dec(sig), payload.encode("utf-8"))
    except (InvalidSignature, ValueError):
        return RowCheck(False, "signature")
    return RowCheck(True)


# ── recompute a published verdict ──────────────────────────────────────────────────────────────────────────────────────────────

ReadEvents = Callable[[str, int, int], Iterable[dict]]


@dataclass
class SeamCheck:
    agrees: bool
    moves: List[dict]
    body: dict
    differences: List[str]
    row: Optional[RowCheck] = None

    def __bool__(self) -> bool:
        return self.agrees and (self.row is None or bool(self.row))


def _comparable(payload: dict) -> dict:
    body = {k: v for k, v in payload.items() if k not in _UNPUBLISHED_IN_BODY}
    inv = dict(body.get("invariants") or {})
    inv.pop("reserves_match_their_moves", None)
    body["invariants"] = inv
    return body


def _differences(mine: Any, theirs: Any, where: str = "") -> List[str]:
    if isinstance(mine, dict) and isinstance(theirs, dict):
        out = []
        for k in sorted(set(mine) | set(theirs)):
            out += _differences(mine.get(k), theirs.get(k), f"{where}.{k}" if where else k)
        return out
    if isinstance(mine, list) and isinstance(theirs, list) and len(mine) == len(theirs):
        return [d for i, (x, y) in enumerate(zip(mine, theirs)) for d in _differences(x, y, f"{where}[{i}]")]
    return [] if mine == theirs else [f"{where}: recomputed {json.dumps(mine)[:120]}, published {json.dumps(theirs)[:120]}"]


def check_seam(row_or_payload: dict, read_events: ReadEvents, *, jwks: Optional[dict] = None) -> SeamCheck:
    """Recompute a published seam verdict from the two frames' own streams and compare. `row_or_payload`: a row as GET
    /api/auditor/seam/<pair> answers it ({payload (the signed text), digest, signature, kid, ...}) or the payload itself as a dict.
    `read_events(frame, after_seq, upto_seq)`: the frame's events of the seven types with after_seq < seq <= upto_seq (export_reader
    builds one over a store's export). Each frame is read from its published read start, min(from_seq, ties_from_seq - 1), to its
    published position. With `jwks` (the auditor's /.well-known/auditor-jwks.json) a row's signature is checked first."""
    rc = None
    if "payload" in row_or_payload and isinstance(row_or_payload.get("payload"), str):
        rc = verify_row(row_or_payload, jwks) if jwks is not None else None
        payload = json.loads(row_or_payload["payload"])
    else:
        payload = row_or_payload
    frames = []
    for f in payload["frames"]:
        tfs = f.get("ties_from_seq")
        start = min(int(f["from_seq"]), int(tfs) - 1) if tfs is not None else int(f["from_seq"])
        evs = [e for e in read_events(f["frame"], start, int(f["position"])) if e.get("event_type") in TYPES]
        frames.append({"frame": f["frame"], "from_seq": f["from_seq"], "from_read_at": f["from_read_at"], "position": f["position"],
                       "read_at": f["read_at"], "events": evs})
    moves, body = compute(frames, payload["deadlines_s"], payload["computed_at"])
    diffs = _differences(body, _comparable(payload))
    return SeamCheck(agrees=not diffs, moves=moves, body=body, differences=diffs, row=rc)


def export_reader(base_url: str, *, headers: Optional[Dict[str, str]] = None, client: Any = None, page: int = 1000,
                  frames: Optional[Dict[str, str]] = None) -> ReadEvents:
    """read_events over a store's GET /api/v1/events/export (since_seq exclusive, limit 1..1000, one type per call), one pass per type,
    merged by seq. `frames` maps a trust domain to its store's base URL (else `base_url` serves every frame); `headers` carries the
    store's credential ({"X-Internal-Key": ...}); `client` may be an httpx.Client holding a client certificate instead."""
    import httpx
    own = client or httpx.Client(timeout=30.0, headers=headers or {})
    size = max(1, min(1000, int(page)))

    def read(frame: str, after_seq: int, upto_seq: int) -> List[dict]:
        base = ((frames or {}).get(frame) or base_url).rstrip("/")
        out: Dict[int, dict] = {}
        for kind in TYPES:
            since = int(after_seq)
            while True:
                r = own.get(f"{base}/api/v1/events/export", params={"since_seq": since, "limit": size, "event_type": kind})
                r.raise_for_status()
                rows = r.json() or []
                if not rows:
                    break
                above = False
                for e in rows:
                    seq = e.get("seq")
                    if seq is None:
                        continue
                    if int(seq) > upto_seq:
                        above = True
                        continue
                    out[int(seq)] = {"seq": int(seq), "event_type": e.get("event_type"), "timestamp": e.get("timestamp"),
                                     "data": e.get("data")}
                    since = max(since, int(seq))
                if above or len(rows) < size:
                    break
        return [out[s] for s in sorted(out)]

    return read
