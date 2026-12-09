"""V0677 77-S3 (the seam, part 3): the network step's rules, TPSA-SEAM-1.0, as a pure module.

The contract is sessionlogs2026/CONTRACT_2026-11-25_SEAM_VERDICT.md (version 2, agreed by session-tester, work room seq 2532);
the design is DESIGN_2026-11-25_SEAM_CONSERVATION.md with its section "Changed while building S1". Where this module and the
contract differ, the contract is the rule and this module is the bug.

Nothing here does I/O. A frame's stream is fed to a FrameAccumulator one event at a time, in seq order, from the frame's read
start (exclusive) to its position; `compute` turns two accumulators and their positions into the moves and the verdict body.
The live step (seam_step.py) and the golden vectors (theprotocol-sdk/tests/fixtures/seam/) both go through this one path, so
the body the auditor signs is the body a from-scratch run of the same events gives.

What an accumulator keeps, so that the cumulative window stays small: every typed event of the six send/credit/refund types,
and the balance events (LedgerBalanceChanged) that either touch the FX reserve or carry a version-5 `ref`. Every rule reads
only those: a leg key is a version-5 UUID and every FX leg moves the reserve; the ties start and end are reserve events. The
rest of a balance event is folded into the frame's TEGs, units and newest timestamp as it passes.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_EVEN, Context, Decimal, InvalidOperation, localcontext
from typing import Any, Dict, Iterable, List, Optional, Tuple

STANDARD = "TPSA-SEAM-1.0"
KIND = "tp.seam.verdict.v1"
FX_RESERVE = "did:theprotocol:teg_system_fx_reserve"
DEADLINES_S = {"fx": 900, "saga": 900}
CLASSES = ("matched", "in_flight", "refunded", "late", "unequal", "orphan", "not_measured")
MODES = ("off", "shadow", "on")

LBC = "LedgerBalanceChanged"
FX_SETTLED, FX_REFUNDED = "FxSwapSettled", "FxSwapRefunded"
XF_INITIATED, XF_SETTLED = "CrossFrameTransferInitiated", "CrossFrameTransferSettled"
XF_REFUNDED, XF_REVERSED = "CrossFrameTransferRefunded", "CrossFrameTransferReversed"
SEAM_TYPES = (LBC, FX_SETTLED, FX_REFUNDED, XF_INITIATED, XF_SETTLED, XF_REFUNDED, XF_REVERSED)
LEGS = ("leg1-lock", "leg2-credit", "leg2-fee", "refund")

# §2: the price recomputes in this context, set explicitly (never the thread's default). Every other sum and comparison is
# exact: a context whose precision no amount on a ledger (NUMERIC(36,18)) or any sum of them can reach, so nothing rounds.
PRICE_CTX = Context(prec=28, rounding=ROUND_HALF_EVEN)
EXACT_CTX = Context(prec=1000, rounding=ROUND_HALF_EVEN, Emax=999999, Emin=-999999)
Q6 = Decimal("0.000001")
ZERO = Decimal(0)


# ── small parts ──────────────────────────────────────────────────────────────

def leg_key(swap_id: str, leg: str) -> str:
    """The key the booth gives leg `leg` of swap `swap_id`, stamped as the leg's `ref` (AgentVault services/fx_leg_keys.py)."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"fx:{swap_id}:{leg}"))


def is_v5(ref: Any) -> bool:
    """§1.5: parsed as a UUID before its version is tested; a parse failure is no leg key."""
    if not isinstance(ref, str) or not ref:
        return False
    try:
        return uuid.UUID(ref).version == 5
    except (ValueError, AttributeError, TypeError):
        return False


def carries_ref(data: Dict[str, Any]) -> bool:
    """A balance event carries `ref` when the key holds a non-empty string (the outbox writes no other form)."""
    r = data.get("ref")
    return isinstance(r, str) and r != ""


def dec(v: Any) -> Optional[Decimal]:
    """An amount, from its string (§1.1: never through a float); None when it is not a finite decimal."""
    if v is None or isinstance(v, bool):
        return None
    try:
        d = Decimal(v if isinstance(v, (str, int)) else str(v))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return d if d.is_finite() else None


def parse_time(v: Any) -> Optional[datetime]:
    """An aware UTC datetime from a store's datetime or the export's isoformat string (a trailing Z accepted)."""
    if v is None:
        return None
    if isinstance(v, datetime):
        dt = v
    else:
        try:
            dt = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def fmt_time(dt: Optional[datetime]) -> Optional[str]:
    """§1.6: every time the verdict carries, one formatter."""
    if dt is None:
        return None
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def fmt_dec(d: Decimal) -> str:
    """§3.2: format(d.normalize(), "f"), "-0" written "0"."""
    with localcontext(EXACT_CTX):
        s = format(d.normalize(), "f")
    return "0" if s in ("-0", "0", "-0.0") else s


def _low(v: Any) -> str:
    return v.lower() if isinstance(v, str) else ""


# ── one frame's stream ───────────────────────────────────────────────────────

class Event:
    __slots__ = ("seq", "type", "ts", "data")

    def __init__(self, seq: int, type_: str, ts: datetime, data: Dict[str, Any]):
        self.seq, self.type, self.ts, self.data = seq, type_, ts, data


class Lbc:
    """A kept balance event: its seq, timestamp, writing TEG, unit, ref and entries by agent (the first entry an agent has)."""
    __slots__ = ("seq", "ts", "teg", "unit", "ref", "entries")

    def __init__(self, ev: Event):
        d = ev.data
        self.seq, self.ts = ev.seq, ev.ts
        self.teg = d.get("frame") if isinstance(d.get("frame"), str) else None
        self.unit = d.get("unit") if isinstance(d.get("unit"), str) and d.get("unit") else None
        self.ref = d.get("ref") if carries_ref(d) else None
        self.entries: Dict[str, Dict[str, Any]] = {}
        for e in d.get("entries") or []:
            if isinstance(e, dict) and isinstance(e.get("agent_did"), str) and e["agent_did"] not in self.entries:
                self.entries[e["agent_did"]] = e

    def dl(self, did: Any) -> Optional[Decimal]:
        e = self.entries.get(did) if isinstance(did, str) else None
        return dec(e.get("delta_liquid")) if e is not None else None

    def ds(self, did: Any) -> Optional[Decimal]:
        e = self.entries.get(did) if isinstance(did, str) else None
        if e is None:
            return None
        return dec(e.get("delta_staked", "0"))


def to_event(row: Any) -> Event:
    """A row as the store's DSN read gives it (seq, event_type, timestamp, data as JSON text) or as the export writes it
    (a dict with seq, event_type, timestamp, data)."""
    if isinstance(row, dict):
        seq, typ, ts, data = row.get("seq"), row.get("event_type"), row.get("timestamp"), row.get("data")
    else:
        seq, typ, ts, data = row[0], row[1], row[2], row[3]
    if isinstance(data, (str, bytes)):
        data = json.loads(data)
    return Event(int(seq), str(typ), parse_time(ts), data if isinstance(data, dict) else {})


class FrameAccumulator:
    """One frame's read events from `read_start` (exclusive), fed in seq order.

    The ties are derived from the events fed: the first balance event carrying `ref` with an entry for the reserve starts
    them, and a later reserve movement without `ref` ends them (§1.5). The caller makes sure nothing tied lies at or below
    the read start (the read start is one below the ties start whenever the ties started before the first verdict)."""

    def __init__(self, frame: str, read_start: int):
        self.frame = frame.lower()
        self.read_start = int(read_start)
        self.last_seq = int(read_start)
        self.tegs: set = set()
        self.units: set = set()
        self.fx_tegs: set = set()
        self.as_of: Optional[datetime] = None
        self.ties_from_seq: Optional[int] = None
        self.ties_from: Optional[datetime] = None
        self.ties_end_seq: Optional[int] = None
        self.ties_end: Optional[datetime] = None
        self.lbcs: List[Lbc] = []
        self.by_ref: Dict[str, List[Lbc]] = {}
        self.typed: Dict[str, List[Event]] = {t: [] for t in SEAM_TYPES if t != LBC}

    def add(self, row: Any) -> None:
        ev = row if isinstance(row, Event) else to_event(row)
        if ev.seq <= self.last_seq:
            raise ValueError(f"{self.frame}: seq {ev.seq} is not above {self.last_seq} (events are fed once, in seq order)")
        if ev.type not in SEAM_TYPES:
            return
        self.last_seq = ev.seq
        if ev.ts is not None and (self.as_of is None or ev.ts > self.as_of):
            self.as_of = ev.ts
        if ev.type != LBC:
            self.typed[ev.type].append(ev)
            return
        d = ev.data
        if isinstance(d.get("frame"), str):
            self.tegs.add(d["frame"])
        if isinstance(d.get("unit"), str) and d.get("unit"):
            self.units.add(d["unit"])
        touches_reserve = any(isinstance(e, dict) and e.get("agent_did") == FX_RESERVE for e in d.get("entries") or [])
        if touches_reserve and isinstance(d.get("frame"), str):
            self.fx_tegs.add(d["frame"])
        if touches_reserve:
            if self.ties_from_seq is None:
                if carries_ref(d):
                    self.ties_from_seq, self.ties_from = ev.seq, ev.ts
            elif self.ties_end_seq is None and not carries_ref(d):
                self.ties_end_seq, self.ties_end = ev.seq, ev.ts
        if touches_reserve or is_v5(d.get("ref")):
            lb = Lbc(ev)
            self.lbcs.append(lb)
            if lb.ref is not None:
                self.by_ref.setdefault(lb.ref, []).append(lb)

    # the frame's facts (§1.3)
    @property
    def fx_teg(self) -> Optional[str]:
        return next(iter(self.fx_tegs)) if len(self.fx_tegs) == 1 else None

    @property
    def two_fx_tegs(self) -> bool:
        return len(self.fx_tegs) > 1

    @property
    def unit(self) -> Optional[str]:
        return next(iter(self.units)) if len(self.units) == 1 else None

    @property
    def two_units(self) -> bool:
        return len(self.units) > 1


def first_ties_seq(events: Iterable[Any], position: int) -> Optional[int]:
    """The ties start of a whole stream (from seq 1) up to `position`: the seq of the first balance event carrying `ref` with
    an entry for the reserve. The live step finds the same seq with one SQL search (seam_step.TIES_SQL)."""
    for row in events:
        ev = row if isinstance(row, Event) else to_event(row)
        if ev.seq > position:
            break
        if ev.type == LBC and carries_ref(ev.data) and any(
                isinstance(e, dict) and e.get("agent_did") == FX_RESERVE for e in ev.data.get("entries") or []):
            return ev.seq
    return None


def read_start(from_seq: int, ties_seq: Optional[int]) -> int:
    """§1.4: min(from_seq, ties_from_seq - 1), exclusive; from_seq while the ties have not started."""
    return min(int(from_seq), int(ties_seq) - 1) if ties_seq is not None else int(from_seq)


def accumulate(frame: str, events: Iterable[Any], from_seq: int, position: int) -> FrameAccumulator:
    """A frame's accumulator from its whole stream (from seq 1), as a golden vector gives it."""
    evs = [e if isinstance(e, Event) else to_event(e) for e in events]
    evs.sort(key=lambda e: e.seq)
    acc = FrameAccumulator(frame, read_start(from_seq, first_ties_seq(evs, position)))
    for ev in evs:
        if acc.read_start < ev.seq <= position:
            acc.add(ev)
    return acc


# ── the moves ────────────────────────────────────────────────────────────────

class Side:
    """One frame of the pair as `compute` reads it: its accumulator and its published positions and times."""

    def __init__(self, acc: FrameAccumulator, from_seq: int, from_read_at: datetime, position: int, read_at: datetime):
        self.acc, self.frame = acc, acc.frame
        self.from_seq, self.position = int(from_seq), int(position)
        self.from_read_at, self.read_at = parse_time(from_read_at), parse_time(read_at)

    def in_fx_window(self, seq: int) -> bool:
        return self.acc.ties_from_seq is not None and self.acc.ties_from_seq <= seq <= self.position

    def in_saga_window(self, seq: int) -> bool:
        return self.from_seq < seq <= self.position

    def legs(self, ref: str) -> List[Lbc]:
        return self.acc.by_ref.get(ref, [])


class Move:
    __slots__ = ("path", "id", "from_", "to", "cls", "reason", "seq", "sums")

    def __init__(self, path: str, id_: Any, from_: Optional[str], to: Optional[str], cls: str, reason: Optional[str],
                 seq: int):
        self.path, self.id, self.from_, self.to, self.cls, self.reason, self.seq = path, id_, from_, to, cls, reason, seq
        self.sums: List[Tuple[str, str, Decimal]] = []     # (bucket, unit, amount)

    def add(self, bucket: str, unit: Optional[str], amount: Optional[Decimal]) -> None:
        if amount is not None:
            self.sums.append((bucket, unit or "unknown", amount))

    def public(self) -> Dict[str, Any]:
        return {"path": self.path, "id": self.id, "from": self.from_, "to": self.to, "class": self.cls, "reason": self.reason}


def _late(read_at: datetime, t: Optional[datetime], deadline: timedelta) -> bool:
    return t is not None and read_at is not None and (read_at - t) > deadline


def _eq(a: Optional[Decimal], b: Optional[Decimal]) -> bool:
    return a is not None and b is not None and a == b


def _neg(d: Optional[Decimal]) -> Optional[Decimal]:
    return d.copy_negate() if d is not None else None


def _fx_checks(send: Event, lock: Lbc, credit: Optional[Lbc], fee_leg: Optional[Lbc], refund: Optional[Lbc]) -> Optional[str]:
    """The first of §2.3's checks that fails, or None. A Settled reads lock, lock_unit, credit_amount, credit_unit, reserve,
    rate; a Refunded reads lock, lock_unit, refund."""
    d = send.data
    a, out, fee = dec(d.get("amount_in")), dec(d.get("amount_out")), dec(d.get("fee"))
    if not _eq(lock.dl(d.get("from")), _neg(a)):
        return "lock"
    if lock.unit is not None and lock.unit != d.get("source_currency"):
        return "lock_unit"
    if send.type == FX_REFUNDED:
        if not (_eq(refund.dl(d.get("from")), a) and _eq(refund.dl(FX_RESERVE), _neg(a)) and _eq(lock.dl(FX_RESERVE), a)):
            return "refund"
        return None
    ds = credit.ds(d.get("to"))
    if not (_eq(credit.dl(d.get("to")), out) and ds is not None and ds == ZERO):
        return "credit_amount"
    if credit.unit is not None and credit.unit != d.get("dest_currency"):
        return "credit_unit"
    if not (_eq(lock.dl(FX_RESERVE), a) and _eq(credit.dl(FX_RESERVE), _neg(out))):
        return "reserve"
    if fee_leg is not None:
        x = _neg(fee_leg.dl(FX_RESERVE))
        if x is None or fee is None or not (ZERO < x <= fee):
            return "reserve"
    if not _rate_holds(d, a, out, fee):
        return "rate"
    return None


def _rate_holds(d: Dict[str, Any], a: Optional[Decimal], out: Optional[Decimal], fee: Optional[Decimal]) -> bool:
    """§2.3's rate: the booth's price, operation by operation (AgentVault routers/teg_integration._fx_pool_quote and the
    fixed branch of _fx_cross_currency_swap), in the price context; the fee and a fixed rate are checked for consistency only."""
    rate = dec(d.get("rate"))
    if a is None or out is None or fee is None or rate is None or a <= 0:
        return False
    pool = d.get("source_reserve") is not None and d.get("dest_reserve") is not None
    try:
        with localcontext(PRICE_CTX):
            if pool:
                s, dd = dec(d.get("source_reserve")), dec(d.get("dest_reserve"))
                if s is None or dd is None:
                    return False
                k = s * dd
                gross = (dd - k / (s + a)).quantize(Q6)
                eff = gross / a
            else:
                gross = (a * rate).quantize(Q6)
                eff = None
        with localcontext(EXACT_CTX):
            if out + fee != gross:
                return False
        return eff is None or eff == rate
    except (InvalidOperation, ZeroDivisionError, ArithmeticError):
        return False


def _fx_send_move(send: Event, A: Side, B: Side, sends_by_id: Dict[str, List[Event]], dl: timedelta) -> Move:
    d = send.data
    sid = d.get("swap_id")
    sid_s = sid if isinstance(sid, str) else ("" if sid is None else str(sid))
    dest = _low(d.get("dest_frame"))
    m = Move("fx", sid, A.frame, dest or None, "", None, send.seq)

    def done(cls: str, reason: Optional[str]) -> Move:
        m.cls, m.reason = cls, reason
        return m

    if not dest or dest != B.frame:
        return done("not_measured", "peer_not_given")
    if A.acc.two_fx_tegs or B.acc.two_fx_tegs:
        return done("not_measured", "two_fx_tegs")
    if A.acc.ties_from_seq is None or B.acc.ties_from_seq is None or (send.ts is not None and send.ts <= B.acc.ties_from):
        return done("not_measured", "no_ties")
    if (A.acc.ties_end_seq is not None and send.seq > A.acc.ties_end_seq) or (
            B.acc.ties_end is not None and send.ts is not None and send.ts >= B.acc.ties_end):
        return done("not_measured", "ties_ended")

    keys = {leg: leg_key(sid_s, leg) for leg in LEGS}
    home = {"leg1-lock": A, "leg2-credit": B, "leg2-fee": B, "refund": A}
    for leg, key in keys.items():
        own, other = home[leg], (B if home[leg] is A else A)
        if len(own.legs(key)) >= 2 or len(other.legs(key)) >= 1:
            return _fx_sums(done("unequal", "duplicate_leg"), send, A, B, keys)
    lock = next(iter(A.legs(keys["leg1-lock"])), None)
    credit = next(iter(B.legs(keys["leg2-credit"])), None)
    fee_leg = next(iter(B.legs(keys["leg2-fee"])), None)
    refund = next(iter(A.legs(keys["refund"])), None)
    both_sends = {e.type for e in sends_by_id.get(sid_s, [])} >= {FX_SETTLED, FX_REFUNDED}
    settled = send.type == FX_SETTLED
    if (credit and refund) or (settled and refund) or (not settled and credit) or both_sends:
        return _fx_sums(done("unequal", "credit_and_refund"), send, A, B, keys)
    if settled and lock and credit:
        why = _fx_checks(send, lock, credit, fee_leg, None)
        return _fx_sums(done("matched", None) if why is None else done("unequal", why), send, A, B, keys)
    if not settled and lock and refund:
        why = _fx_checks(send, lock, None, None, refund)
        return _fx_sums(done("refunded", None) if why is None else done("unequal", why), send, A, B, keys)
    missing = [("lock", A, lock)] + ([("credit", B, credit)] if settled else [("refund", A, refund)])
    missing = [(name, side) for name, side, leg in missing if leg is None]
    late = any(_late(side.read_at, send.ts, dl) for _, side in missing)
    return _fx_sums(done("late" if late else "in_flight", f"missing_{missing[0][0]}"), send, A, B, keys)


def _fx_sums(m: Move, send: Event, A: Side, B: Side, keys: Dict[str, str]) -> Move:
    """§3.2 for an FX send: sent and open in source_currency; the credit and the refund in their own unit, else the send's."""
    d = send.data
    a = dec(d.get("amount_in"))
    if m.cls in ("matched", "unequal", "refunded", "in_flight", "late"):
        m.add("sent", d.get("source_currency"), a)
    if m.cls in ("in_flight", "late"):
        m.add("open", d.get("source_currency"), a)
    if m.cls in ("matched", "unequal"):
        credit = next(iter(B.legs(keys["leg2-credit"])), None)
        if credit is not None:
            m.add("credited", credit.unit or d.get("dest_currency"), credit.dl(d.get("to")))
    if m.cls in ("refunded", "unequal"):
        refund = next(iter(A.legs(keys["refund"])), None)
        if refund is not None:
            m.add("refunded", refund.unit or d.get("source_currency"), refund.dl(d.get("from")))
    return m


def _fx_orphans(X: Side, Y: Side, all_keys: set, dl: timedelta) -> List[Move]:
    out = []
    for lb in X.acc.lbcs:
        if not X.in_fx_window(lb.seq) or not is_v5(lb.ref):
            continue
        r = lb.dl(FX_RESERVE)
        if r is None or not r < 0 or lb.ref in all_keys:
            continue
        m = Move("fx", lb.ref, None, X.frame, "", None, lb.seq)
        if X.acc.two_fx_tegs or Y.acc.two_fx_tegs:
            m.cls, m.reason = "not_measured", "two_fx_tegs"
        elif X.acc.ties_from_seq is None or Y.acc.ties_from_seq is None:
            m.cls, m.reason = "not_measured", "no_ties"
        elif X.acc.ties_end_seq is not None and lb.seq > X.acc.ties_end_seq:
            m.cls, m.reason = "not_measured", "ties_ended"
        elif not all(lb.ts - s.acc.ties_from >= dl for s in (X, Y)):
            m.cls, m.reason = "not_measured", "near_window_start"
        elif not all(s.read_at - lb.ts >= dl for s in (X, Y)):
            m.cls, m.reason = "not_measured", "too_young"
        else:
            m.cls, m.reason = "orphan", "no_send"
            m.add("credited", lb.unit or X.acc.unit, r.copy_negate())
        out.append(m)
    return out


def _saga_moves(A: Side, B: Side, dl: timedelta) -> List[Move]:
    """Every saga and 2pc move held by A's stream (A sends, A holds a refund with no send, a credit with no send on A, a 2PC
    notice on A, a credit naming a source outside the pair); `compute` calls it once per frame."""
    out: List[Move] = []
    ini_a = {e.data.get("transfer_id"): e for e in A.acc.typed[XF_INITIATED]}
    ini_b_ids = {e.data.get("transfer_id") for e in B.acc.typed[XF_INITIATED]}
    two_units = A.acc.two_units or B.acc.two_units

    def credits_on(side: Side, tid: Any, src: str, tgt: str) -> List[Event]:
        return [e for e in side.acc.typed[XF_SETTLED] if e.data.get("transfer_id") == tid
                and _low(e.data.get("source_frame")) == src and _low(e.data.get("target_frame")) == tgt]

    for ini in A.acc.typed[XF_INITIATED]:
        if not A.in_saga_window(ini.seq):
            continue
        d = ini.data
        tid, src, tgt = d.get("transfer_id"), _low(d.get("source_frame")), _low(d.get("target_frame"))
        m = Move("saga", tid, src or None, tgt or None, "", None, ini.seq)
        out.append(m)
        if not (src == A.frame and tgt == B.frame):
            m.cls, m.reason = "not_measured", "peer_not_given"
            continue
        if two_units:
            m.cls, m.reason = "not_measured", "two_units"
            continue
        if ini.ts - A.from_read_at < dl:
            m.cls, m.reason = "not_measured", "near_window_start"
            continue
        credits = credits_on(B, tid, A.frame, B.frame)
        refunds = [e for e in A.acc.typed[XF_REFUNDED] if e.data.get("transfer_id") == tid]
        revs = [e for e in B.acc.typed[XF_REVERSED] if e.data.get("transfer_id") == tid]
        credit, refund, rev = (credits or [None])[0], (refunds or [None])[0], (revs or [None])[0]
        amounts = [dec(e.data.get("amount")) for e in (ini, credit, refund, rev) if e is not None]
        if len(credits) > 1 or len(refunds) > 1 or len(revs) > 1:
            m.cls, m.reason = "unequal", "duplicate_leg"
        elif A.acc.unit is not None and B.acc.unit is not None and A.acc.unit != B.acc.unit:
            m.cls, m.reason = "unequal", "units_differ"
        elif any(x is None for x in amounts) or len(set(amounts)) > 1:
            m.cls, m.reason = "unequal", "amount"
        elif credit is not None and refund is None:
            if rev is None:
                m.cls = "matched"
            elif not _late(A.read_at, rev.ts, dl):
                m.cls, m.reason = "in_flight", "missing_refund"
            else:
                m.cls, m.reason = "unequal", "reversed_without_refund"
        elif refund is not None and credit is None:
            m.cls = "refunded"
        elif credit is not None and refund is not None:
            if rev is not None:
                m.cls = "refunded"
            elif not _late(B.read_at, refund.ts, dl):
                m.cls, m.reason = "in_flight", "missing_reversal"
            else:
                m.cls, m.reason = "unequal", "credit_and_refund"
        else:
            both_past = _late(A.read_at, ini.ts, dl) and _late(B.read_at, ini.ts, dl)
            m.cls, m.reason = ("late" if both_past else "in_flight"), "missing_credit_or_refund"
        unit = A.acc.unit
        amt = dec(d.get("amount"))
        if m.cls in ("matched", "unequal", "refunded", "in_flight", "late"):
            m.add("sent", unit, amt)
        if m.cls in ("in_flight", "late"):
            m.add("open", unit, amt)
        if m.cls in ("matched", "unequal") and credit is not None:
            c = dec(credit.data.get("amount"))
            if c is not None and rev is not None:
                r = dec(rev.data.get("amount"))
                with localcontext(EXACT_CTX):
                    c = c - r if r is not None else None
            m.add("credited", unit, c)
        if m.cls in ("refunded", "unequal") and refund is not None:
            m.add("refunded", unit, dec(refund.data.get("amount")))

    for rf in A.acc.typed[XF_REFUNDED]:
        tid = rf.data.get("transfer_id")
        if A.in_saga_window(rf.seq) and tid not in ini_a:
            out.append(Move("saga", tid, _low(rf.data.get("source_frame")) or None, _low(rf.data.get("target_frame")) or None,
                            "not_measured", "two_units" if two_units else "send_not_read", rf.seq))

    for st in A.acc.typed[XF_SETTLED]:
        if not A.in_saga_window(st.seq):
            continue
        d = st.data
        tid, src, tgt = d.get("transfer_id"), _low(d.get("source_frame")), _low(d.get("target_frame"))
        if src == A.frame:
            out.append(Move("2pc", tid, src, tgt or None, "not_measured", "not_tied_2pc", st.seq))
        elif src == B.frame and tgt == A.frame:
            if tid in ini_b_ids:
                continue                       # the credit of a send read on B: that send's move, or no move at all
            m = Move("saga", tid, src, A.frame, "", None, st.seq)
            if two_units:
                m.cls, m.reason = "not_measured", "two_units"
            elif st.ts - B.from_read_at < dl:
                m.cls, m.reason = "not_measured", "near_window_start"
            elif not all(s.read_at - st.ts >= dl for s in (A, B)):
                m.cls, m.reason = "not_measured", "too_young"
            else:
                m.cls, m.reason = "orphan", "no_initiated"
                c = dec(d.get("amount"))
                rev = next((e for e in A.acc.typed[XF_REVERSED] if e.data.get("transfer_id") == tid), None)
                if c is not None and rev is not None:
                    r = dec(rev.data.get("amount"))
                    with localcontext(EXACT_CTX):
                        c = c - r if r is not None else None
                m.add("credited", B.acc.unit, c)
            out.append(m)
        else:
            out.append(Move("saga", tid, src or None, tgt or None, "not_measured", "peer_not_given", st.seq))
    return out


# ── the verdict body ─────────────────────────────────────────────────────────

def pair_name(a: str, b: str) -> str:
    """§1.3: the two trust domains sorted by code point, joined by ~."""
    return "~".join(sorted((a.lower(), b.lower())))


def compute(sides: List[Side], computed_at: Any, deadlines_s: Optional[Dict[str, int]] = None
            ) -> Tuple[List[Move], Dict[str, Any]]:
    """The moves and the verdict body of one pair (§2, §3) without chain_index, prev_digest, mode and the fourth invariant."""
    if len(sides) != 2:
        raise ValueError("a pair has two frames")
    dls = dict(deadlines_s or DEADLINES_S)
    fx_dl, saga_dl = timedelta(seconds=int(dls["fx"])), timedelta(seconds=int(dls["saga"]))
    S0, S1 = sorted(sides, key=lambda s: s.frame)
    moves: List[Move] = []

    # every send read on either frame, sends outside their window included: they name the leg keys (§2.3's orphan rule)
    # and, on the frame that holds them, whether one swap holds both outcomes (rule 3)
    sends_by_id: Dict[Tuple[str, str], List[Event]] = {}
    all_keys: set = set()
    for s in (S0, S1):
        for t in (FX_SETTLED, FX_REFUNDED):
            for e in s.acc.typed[t]:
                sid = e.data.get("swap_id")
                sid_s = sid if isinstance(sid, str) else ("" if sid is None else str(sid))
                all_keys.update(leg_key(sid_s, leg) for leg in LEGS)
                sends_by_id.setdefault((s.frame, sid_s), []).append(e)
    for A, B in ((S0, S1), (S1, S0)):
        own = {k[1]: v for k, v in sends_by_id.items() if k[0] == A.frame}
        for t in (FX_SETTLED, FX_REFUNDED):
            for send in A.acc.typed[t]:
                if A.in_fx_window(send.seq):
                    moves.append(_fx_send_move(send, A, B, own, fx_dl))
    for X, Y in ((S0, S1), (S1, S0)):
        moves.extend(_fx_orphans(X, Y, all_keys, fx_dl))
        moves.extend(_saga_moves(X, Y, saga_dl))

    counts = {c: 0 for c in CLASSES}
    nm: Dict[str, int] = {}
    for m in moves:
        counts[m.cls] += 1
        if m.cls == "not_measured":
            nm[m.reason] = nm.get(m.reason, 0) + 1

    sums: Dict[str, Dict[str, Dict[str, Decimal]]] = {}
    for path in ("fx", "saga"):
        units = {s.acc.unit for s in (S0, S1) if s.acc.unit is not None}
        units |= {u for m in moves if m.path == path for _, u, _ in m.sums}
        sums[path] = {u: {"sent": ZERO, "refunded": ZERO, "credited": ZERO, "open": ZERO} for u in units}
        with localcontext(EXACT_CTX):
            for m in moves:
                if m.path == path:
                    for bucket, u, amt in m.sums:
                        sums[path][u][bucket] = sums[path][u][bucket] + amt

    orphan = any(m.cls == "orphan" for m in moves)
    credit_seen = any(
        (s.in_saga_window(e.seq) and _low(e.data.get("source_frame")) == o.frame and _low(e.data.get("target_frame")) == s.frame)
        for s, o in ((S0, S1), (S1, S0)) for e in s.acc.typed[XF_SETTLED]) or any(
        s.in_fx_window(lb.seq) and is_v5(lb.ref) and (lb.dl(FX_RESERVE) or ZERO) < 0
        for s in (S0, S1) for lb in s.acc.lbcs)
    every_credit = False if orphan else (True if credit_seen else None)
    saga_measured = [m for m in moves if m.path == "saga" and m.cls != "not_measured"]
    if not saga_measured:
        one_unit = None
    else:
        with localcontext(EXACT_CTX):
            one_unit = all(v["sent"] - v["refunded"] == v["credited"] + v["open"] for v in sums["saga"].values())
    fx_measured = [m for m in moves if m.path == "fx" and m.cls != "not_measured"]
    fx_agree = None if not fx_measured else not any(m.cls == "unequal" for m in fx_measured)

    findings = sorted(
        ({"class": m.cls, "path": m.path, "id": m.id, "from": m.from_, "to": m.to, "reason": m.reason, "seq": m.seq}
         for m in moves if m.cls in ("unequal", "orphan", "late")),
        key=lambda f: (f["class"], str(f["id"]), f["path"], str(f["to"]), f["seq"]))
    if counts["unequal"] or counts["orphan"]:
        word = "breach"
    elif counts["late"]:
        word = "warning"
    elif (moves and all(m.cls == "not_measured" for m in moves)) or (
            not moves and (S0.acc.ties_from_seq is None or S1.acc.ties_from_seq is None)):
        word = "not_measured"
    else:
        word = "ok"

    def frame_entry(s: Side) -> Dict[str, Any]:
        a = s.acc
        return {"frame": s.frame, "tegs": sorted(a.tegs), "fx_teg": a.fx_teg, "unit": a.unit,
                "from_seq": s.from_seq, "from_read_at": fmt_time(s.from_read_at), "position": s.position,
                "read_at": fmt_time(s.read_at), "as_of": fmt_time(a.as_of),
                "ties_from": fmt_time(a.ties_from), "ties_from_seq": a.ties_from_seq,
                "ties_end": fmt_time(a.ties_end), "ties_end_seq": a.ties_end_seq}

    body = {
        "standard": STANDARD, "kind": KIND, "pair": pair_name(S0.frame, S1.frame),
        "computed_at": fmt_time(parse_time(computed_at)),
        "deadlines_s": {"fx": int(dls["fx"]), "saga": int(dls["saga"])},
        "frames": [frame_entry(S0), frame_entry(S1)],
        "counts": counts,
        "not_measured_by_reason": dict(sorted(nm.items())),
        "sums": {p: {u: {k: fmt_dec(v) for k, v in b.items()} for u, b in sorted(sums[p].items())} for p in ("fx", "saga")},
        "invariants": {"every_credit_has_a_send": every_credit, "one_unit_balances": one_unit, "fx_reserves_agree": fx_agree},
        "findings": findings,
        "verdict": word,
    }
    return moves, body


def full_payload(body: Dict[str, Any], *, chain_index: int, prev_digest: Optional[str], mode: str,
                 reserves_match: Dict[str, Optional[bool]]) -> Dict[str, Any]:
    """The signed payload (§3.1): the body with its chain place, its mode and the fourth invariant."""
    p = json.loads(json.dumps(body))
    p["chain_index"] = int(chain_index)
    p["prev_digest"] = prev_digest
    p["mode"] = mode
    p["invariants"]["reserves_match_their_moves"] = {f["frame"]: reserves_match.get(f["frame"]) for f in p["frames"]}
    return p


def run_vector(case: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """A golden vector's moves and body, from its frames' events (each stream from seq 1)."""
    sides = []
    for f in case["frames"]:
        acc = accumulate(f["frame"], f.get("events") or [], int(f["from_seq"]), int(f["position"]))
        sides.append(Side(acc, f["from_seq"], f["from_read_at"], f["position"], f["read_at"]))
    moves, body = compute(sides, case["computed_at"], case.get("deadlines_s"))
    return [m.public() for m in moves], body


__all__ = ["STANDARD", "KIND", "FX_RESERVE", "SEAM_TYPES", "DEADLINES_S", "CLASSES", "MODES", "leg_key", "is_v5", "fmt_time",
           "fmt_dec", "parse_time", "FrameAccumulator", "Side", "Move", "first_ties_seq", "read_start", "accumulate",
           "compute", "full_payload", "pair_name", "run_vector"]
