"""V0677 77-S3: the seam's golden vectors (CONTRACT_2026-11-25_SEAM_VERDICT.md §5), each case with its expectation written by
hand from the contract.

Each case builds its frames' streams from seq 1 and states, by hand, every move it must produce (path, id, from, to, class,
reason) and its verdict word, with the sums or invariants it is about. `python tests/seam_cases.py --write` runs the step's
rules (src/auditor/seam.py) on each case, refuses to write when the result differs from the hand expectation, and only then
writes theprotocol-sdk/tests/fixtures/seam/<case>.json with the computed body as its golden body. The SDK's check_seam and the
auditor both pass every file; tests/test_seam_vectors.py checks the files against the rules and against these expectations,
so neither a file nor the rules can change alone.
"""
from __future__ import annotations

import json
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STACK = os.path.dirname(os.path.dirname(HERE))
FIXTURES = os.path.join(STACK, "theprotocol-sdk", "tests", "fixtures", "seam")
MADE_BY = "session-code, V0677 77-S3 (Agents/TheAuditor/tests/seam_cases.py)"

RES = "did:theprotocol:teg_system_fx_reserve"
A, B = "a.seam.test", "b.seam.test"
T0 = datetime(2026, 11, 26, 9, 0, tzinfo=timezone.utc)   # the window starts' read_at
COMPUTED_AT = "2026-11-26T10:30:00.000000Z"
TEST_SEED_HEX = "5eed" * 16                               # the signed case's test key: never a real key


def ts(s: float) -> str:
    return (T0 + timedelta(seconds=s)).isoformat()


def leg(swap_id: str, name: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"fx:{swap_id}:{name}"))


def u4(n: int) -> str:
    return str(uuid.UUID(int=(0x1234 << 112) | n, version=4))


def sid(n: int) -> str:
    return str(uuid.UUID(int=(0xABCD << 112) | n, version=4))


def did(name: str) -> str:
    return f"did:theprotocol:{name}"


class Stream:
    """One frame's stream, built in seq order from seq 1."""

    def __init__(self, frame: str, unit: str, teg: str = "teg-layer"):
        self.frame, self.unit, self.teg = frame, unit, teg
        self.events = []

    def add(self, typ: str, t: float, data: dict) -> int:
        seq = len(self.events) + 1
        self.events.append({"seq": seq, "event_type": typ, "timestamp": ts(t), "data": data})
        return seq

    def lbc(self, t: float, entries, ref=None, *, unit="frame", teg=None, kind="transfer", net="0E-18") -> int:
        data = {"txid": 1000 + len(self.events), "frame": teg or self.teg, "kind": kind, "net": net,
                "entries": [{"agent_did": a, "delta_liquid": dl, "delta_staked": "0"} for a, dl in entries]}
        if ref is not None:
            data["ref"] = ref
        u = self.unit if unit == "frame" else unit
        if u is not None:
            data["unit"] = u
        return self.add("LedgerBalanceChanged", t, data)

    def plain(self, t: float, teg=None) -> int:
        """A movement between two agents that names no reference (a plain transfer)."""
        return self.lbc(t, [(did("x1"), "-1.000000000000000000"), (did("x2"), "1.000000000000000000")], teg=teg)

    def tie(self, t: float) -> int:
        """A keeper's fx/move into the reserve with its uuid4 key: the frame's ties start here, and it is no leg."""
        return self.lbc(t, [(did("treasury"), "-1000.000000000000000000"), (RES, "1000.000000000000000000")], ref=u4(900_000 + 2 * abs(int(t)) + (1 if self.frame == B else 0)))


def neg(s: str) -> str:
    return s[1:] if s.startswith("-") else "-" + s


def fx_send(src: Stream, dst: Stream, swap: str, t: float, *, amount_in: str, amount_out: str, fee: str, rate: str,
            reserves=None, refunded=False, dest_frame="dst", sender="alice", receiver="bob") -> int:
    data = {"swap_id": swap, "from": did(sender), "to": did(receiver), "amount_in": amount_in,
            "source_currency": src.unit, "amount_out": amount_out, "fee": fee, "dest_currency": dst.unit, "rate": rate,
            "source_frame": src.frame, "dest_frame": dst.frame if dest_frame == "dst" else dest_frame,
            "source_teg": "teg-layer", "dest_teg": "teg-layer-peer"}
    if reserves:
        data["source_reserve"], data["dest_reserve"] = reserves
    if refunded:
        data["refund_reason"] = "credit refused"
    return src.add("FxSwapRefunded" if refunded else "FxSwapSettled", t, data)


def lock(src: Stream, swap: str, t: float, amount_in: str, sender="alice", **kw) -> int:
    return src.lbc(t, [(did(sender), neg(amount_in)), (RES, amount_in)], ref=leg(swap, "leg1-lock"), **kw)


def credit(dst: Stream, swap: str, t: float, amount_out: str, receiver="bob", **kw) -> int:
    return dst.lbc(t, [(RES, neg(amount_out)), (did(receiver), amount_out)], ref=leg(swap, "leg2-credit"), **kw)


def fee_leg(dst: Stream, swap: str, t: float, x: str) -> int:
    return dst.lbc(t, [(RES, neg(x)), (did("fee_collector"), x)], ref=leg(swap, "leg2-fee"))


def refund(src: Stream, swap: str, t: float, amount_in: str, sender="alice") -> int:
    return src.lbc(t, [(RES, neg(amount_in)), (did(sender), amount_in)], ref=leg(swap, "refund"))


# the real pool swap read on the sandbox pair (sbx-alpha seq 6410080, 2026-11-27): 1 SBXA priced from the two reserves
POOL = dict(amount_in="1.000000000000000000", amount_out="0.998591", fee="0.005018", rate="1.003609",
            reserves=("100035.257159000000000000", "100397.317550052000000000"))
# a pool swap whose rate's exact quotient (13.902681 / 7) runs past 28 significant digits: the booth's own division
LONG = dict(amount_in="7", amount_out="13.833168", fee="0.069513", rate="1.986097285714285714285714286",
            reserves=("1000", "2000"))
# a fixed-rate swap: 10 at 0.5 is 5.000000 gross, 0.025000 fee, and a fee leg that takes 0.0125 of it out of the reserve
FIXED = dict(amount_in="10", amount_out="4.975000", fee="0.025000", rate="0.5")


def frame_entry(s: Stream, from_seq: int, position: int, read_at: float, from_read_at: float = 0.0) -> dict:
    return {"frame": s.frame, "from_seq": from_seq, "from_read_at": ts(from_read_at), "position": position,
            "read_at": ts(read_at), "events": s.events}


def M(path, id_, frm, to, cls, reason=None) -> dict:
    return {"path": path, "id": id_, "from": frm, "to": to, "class": cls, "reason": reason}


def two(ua="AAA", ub="BBB"):
    a, b = Stream(A, ua), Stream(B, ub)
    return a, b


def tied_pair(ua="AAA", ub="BBB"):
    """Two frames whose FX ties started an hour before the window starts (a keeper move at seq 1 on each)."""
    a, b = two(ua, ub)
    a.tie(-3600)
    b.tie(-3600)
    return a, b


def case(name: str, a: Stream, b: Stream, fa: tuple, fb: tuple, moves: list, verdict: str, **checks) -> dict:
    """fa / fb: (from_seq, position, read_at[, from_read_at]) for each frame."""
    return {"case": name, "made_by": MADE_BY, "computed_at": COMPUTED_AT, "deadlines_s": {"fx": 900, "saga": 900},
            "frames": [frame_entry(a, *fa), frame_entry(b, *fb)], "_hand": {"moves": moves, "verdict": verdict, **checks}}


# ── the cases ────────────────────────────────────────────────────────────────

def cases() -> list:
    out = []

    # FX: V0675's events carry no ties at all: no FX move, and the verdict says not measured
    a, b = two()
    a.lbc(10, [(did("x1"), "-1"), (did("x2"), "1")], unit=None); b.lbc(10, [(did("x1"), "-1"), (did("x2"), "1")], unit=None)
    s = sid(1)
    fx_send(a, b, s, 1000, **{k: v for k, v in POOL.items() if k != "reserves"})
    a.lbc(1004, [(did("alice"), "-1.000000000000000000"), (RES, "1.000000000000000000")], unit=None)
    b.lbc(1006, [(RES, "-0.998591000000000000"), (did("bob"), "0.998591000000000000")], unit=None)
    out.append(case("fx_v0675_no_ties", a, b, (1, len(a.events), 3000), (1, len(b.events), 3000), [], "not_measured",
                    invariants={"every_credit_has_a_send": None, "one_unit_balances": None, "fx_reserves_agree": None}))

    # FX: one frame tied: A's sends to B read no_ties; B's send to A is outside any FX window, so it is no move
    a, b = two()
    a.tie(-3600); b.plain(-3600)
    s1, s2 = sid(2), sid(3)
    fx_send(a, b, s1, 1000, **POOL); lock(a, s1, 1004, POOL["amount_in"])
    b.lbc(1006, [(RES, "-0.998591000000000000"), (did("bob"), "0.998591000000000000")], unit=None)   # B's TEG stamps no ref
    fx_send(b, a, s2, 1100, **{k: v for k, v in FIXED.items()})
    out.append(case("fx_one_frame_tied", a, b, (1, len(a.events), 3000), (1, len(b.events), 3000),
                    [M("fx", s1, A, B, "not_measured", "no_ties")], "not_measured"))

    # FX: a matched pool swap, the real sandbox numbers
    a, b = tied_pair()
    s = sid(4)
    fx_send(a, b, s, 1000, **POOL); lock(a, s, 1004, POOL["amount_in"]); credit(b, s, 1006, POOL["amount_out"])
    out.append(case("fx_matched_pool", a, b, (1, len(a.events), 3000), (1, len(b.events), 3000),
                    [M("fx", s, A, B, "matched")], "ok",
                    sums={"fx": {"AAA": {"sent": "1", "refunded": "0", "credited": "0", "open": "0"},
                                 "BBB": {"sent": "0", "refunded": "0", "credited": "0.998591", "open": "0"}}},
                    invariants={"every_credit_has_a_send": True, "one_unit_balances": None, "fx_reserves_agree": True}))

    # FX: a matched pool swap whose rate's exact quotient runs past 28 significant digits
    a, b = tied_pair()
    s = sid(5)
    fx_send(a, b, s, 1000, **LONG); lock(a, s, 1004, "7.000000000000000000")
    credit(b, s, 1006, "13.833168000000000000")
    out.append(case("fx_matched_pool_long_quotient", a, b, (1, len(a.events), 3000), (1, len(b.events), 3000),
                    [M("fx", s, A, B, "matched")], "ok"))

    # FX: a matched fixed-rate swap with a fee leg
    a, b = tied_pair()
    s = sid(6)
    fx_send(a, b, s, 1000, **FIXED); lock(a, s, 1004, "10.000000000000000000")
    credit(b, s, 1006, "4.975000000000000000"); fee_leg(b, s, 1007, "0.012500000000000000")
    out.append(case("fx_matched_fixed_with_fee", a, b, (1, len(a.events), 3000), (1, len(b.events), 3000),
                    [M("fx", s, A, B, "matched")], "ok"))

    # FX: operators' balance events in the parent frame's stream (their own TEG ids): the TEGs list them, the FX TEG is the frame's
    a, b = tied_pair()
    a.plain(20, teg="teg-amsterdam"); a.plain(30, teg="teg-lisbon"); b.plain(20, teg="teg-shenzhen")
    s = sid(7)
    fx_send(a, b, s, 1000, **POOL); lock(a, s, 1004, POOL["amount_in"]); credit(b, s, 1006, POOL["amount_out"])
    out.append(case("fx_operators_in_parent_stream", a, b, (1, len(a.events), 3000), (1, len(b.events), 3000),
                    [M("fx", s, A, B, "matched")], "ok",
                    frames={A: {"tegs": ["teg-amsterdam", "teg-layer", "teg-lisbon"], "fx_teg": "teg-layer"},
                            B: {"tegs": ["teg-layer", "teg-shenzhen"], "fx_teg": "teg-layer"}}))

    # FX: a credit missing at exactly 900 s against B's read_at (in flight) and at 901 s (late)
    for name, rb, cls in (("fx_credit_missing_900s", 1900, "in_flight"), ("fx_credit_missing_901s", 1901, "late")):
        a, b = tied_pair()
        s = sid(8)
        fx_send(a, b, s, 1000, **POOL); lock(a, s, 1004, POOL["amount_in"])
        out.append(case(name, a, b, (1, len(a.events), 1950), (1, len(b.events), rb),
                        [M("fx", s, A, B, cls, "missing_credit")], "ok" if cls == "in_flight" else "warning",
                        sums={"fx": {"AAA": {"sent": "1", "refunded": "0", "credited": "0", "open": "1"},
                                     "BBB": {"sent": "0", "refunded": "0", "credited": "0", "open": "0"}}}))

    # FX: a lock missing while the credit is in
    a, b = tied_pair()
    s = sid(9)
    fx_send(a, b, s, 1000, **POOL); credit(b, s, 1006, POOL["amount_out"])
    out.append(case("fx_lock_missing", a, b, (1, len(a.events), 1500), (1, len(b.events), 1500),
                    [M("fx", s, A, B, "in_flight", "missing_lock")], "ok"))

    # FX: a changed credit (the receiver was paid more than the send says)
    a, b = tied_pair()
    s = sid(10)
    fx_send(a, b, s, 1000, **POOL); lock(a, s, 1004, POOL["amount_in"]); credit(b, s, 1006, "1.998591000000000000")
    out.append(case("fx_changed_credit", a, b, (1, len(a.events), 3000), (1, len(b.events), 3000),
                    [M("fx", s, A, B, "unequal", "credit_amount")], "breach"))

    # FX: a credit with no send (orphan), one too young, one near a window start
    a, b = tied_pair()
    k = leg(sid(11), "leg2-credit")
    seq = credit(b, sid(11), 1000, "5.000000000000000000")
    out.append(case("fx_orphan_credit_no_send", a, b, (1, len(a.events), 3000), (1, len(b.events), 3000),
                    [M("fx", k, None, B, "orphan", "no_send")], "breach",
                    findings=[{"class": "orphan", "path": "fx", "id": k, "from": None, "to": B, "reason": "no_send", "seq": seq}],
                    invariants={"every_credit_has_a_send": False, "one_unit_balances": None, "fx_reserves_agree": True}))
    a, b = tied_pair()
    k = leg(sid(12), "leg2-credit")
    credit(b, sid(12), 2500, "5.000000000000000000")
    out.append(case("fx_orphan_too_young", a, b, (1, len(a.events), 3000), (1, len(b.events), 3000),
                    [M("fx", k, None, B, "not_measured", "too_young")], "not_measured"))
    a, b = two()
    a.tie(-3600); b.tie(500)
    k = leg(sid(13), "leg2-credit")
    credit(b, sid(13), 1000, "5.000000000000000000")
    out.append(case("fx_orphan_near_window_start", a, b, (1, len(a.events), 3000), (1, len(b.events), 3000),
                    [M("fx", k, None, B, "not_measured", "near_window_start")], "not_measured"))

    # FX: a refund (refunded) and an FxSwapRefunded whose refund leg is not yet read (in flight, missing_refund)
    a, b = tied_pair()
    s = sid(14)
    fx_send(a, b, s, 1000, refunded=True, **POOL); lock(a, s, 996, POOL["amount_in"]); refund(a, s, 1010, POOL["amount_in"])
    out.append(case("fx_refunded", a, b, (1, len(a.events), 3000), (1, len(b.events), 3000),
                    [M("fx", s, A, B, "refunded")], "ok",
                    sums={"fx": {"AAA": {"sent": "1", "refunded": "1", "credited": "0", "open": "0"},
                                 "BBB": {"sent": "0", "refunded": "0", "credited": "0", "open": "0"}}}))
    a, b = tied_pair()
    s = sid(15)
    fx_send(a, b, s, 1000, refunded=True, **POOL); lock(a, s, 996, POOL["amount_in"])
    out.append(case("fx_refunded_refund_not_read", a, b, (1, len(a.events), 1500), (1, len(b.events), 1500),
                    [M("fx", s, A, B, "in_flight", "missing_refund")], "ok"))

    # FX: a held swap (swap_unknown: no send) whose credit ran: the lock pays into A's reserve (no candidate), the credit is an orphan
    a, b = tied_pair()
    s = sid(16)
    lock(a, s, 1000, POOL["amount_in"])
    k = leg(s, "leg2-credit")
    credit(b, s, 1002, POOL["amount_out"])
    out.append(case("fx_held_swap_credit_ran", a, b, (1, len(a.events), 3000), (1, len(b.events), 3000),
                    [M("fx", k, None, B, "orphan", "no_send")], "breach"))

    # FX: the keepers' uuid4 payouts and a ref that is no UUID: no candidates
    a, b = tied_pair()
    a.lbc(1000, [(RES, "-50.000000000000000000"), (did("router"), "50.000000000000000000")], ref=u4(77))
    b.lbc(1000, [(RES, "-5.000000000000000000"), (did("x3"), "5.000000000000000000")], ref="did:theprotocol:escrow-agent")
    out.append(case("fx_keeper_uuid4_and_non_uuid_refs", a, b, (1, len(a.events), 3000), (1, len(b.events), 3000),
                    [], "ok", invariants={"every_credit_has_a_send": None, "one_unit_balances": None, "fx_reserves_agree": None}))

    # FX: ties ended by a reserve movement without ref on A; a later send reads ties_ended
    a, b = tied_pair()
    end_seq = a.lbc(500, [(did("treasury"), "-3.000000000000000000"), (RES, "3.000000000000000000")])
    s = sid(17)
    fx_send(a, b, s, 1000, **POOL); lock(a, s, 1004, POOL["amount_in"]); credit(b, s, 1006, POOL["amount_out"])
    out.append(case("fx_ties_ended", a, b, (1, len(a.events), 3000), (1, len(b.events), 3000),
                    [M("fx", s, A, B, "not_measured", "ties_ended")], "not_measured",
                    frames={A: {"ties_end_seq": end_seq}}))

    # FX: a send whose dest_frame is empty (the peer row named no trust domain)
    a, b = tied_pair()
    s = sid(18)
    fx_send(a, b, s, 1000, dest_frame="", **POOL); lock(a, s, 1004, POOL["amount_in"]); credit(b, s, 1006, POOL["amount_out"])
    out.append(case("fx_dest_frame_empty", a, b, (1, len(a.events), 3000), (1, len(b.events), 3000),
                    [M("fx", s, A, None, "not_measured", "peer_not_given")], "not_measured"))

    # ── saga: one unit on both frames ──
    def saga_pair():
        a, b = Stream(A, "UUU"), Stream(B, "UUU")
        a.plain(-10); b.plain(-10)          # seq 1, at the window start: below every window
        a.plain(50); b.plain(50)            # inside the window: a frame's unit is read from the events read
        return a, b

    def ini(a, tid, t, amount, src=A, tgt=B):
        return a.add("CrossFrameTransferInitiated", t, {"transfer_id": tid, "amount": amount, "source_frame": src,
                                                        "target_frame": tgt, "source_teg": "teg-layer", "target_teg": "teg-x"})

    def settled(b, tid, t, amount, src=A, tgt=B):
        return b.add("CrossFrameTransferSettled", t, {"transfer_id": tid, "amount": amount, "source_frame": src, "target_frame": tgt})

    def refunded(a, tid, t, amount):
        return a.add("CrossFrameTransferRefunded", t, {"transfer_id": tid, "amount": amount, "source_frame": A, "target_frame": B})

    def reversed_(b, tid, t, amount):
        return b.add("CrossFrameTransferReversed", t, {"transfer_id": tid, "transaction_id": "tx-1", "from": did("bob"),
                                                       "to": did("alice"), "amount": amount, "memo": "refunded at the source"})

    a, b = saga_pair()
    t = u4(101)
    ini(a, t, 1000, "1E+2"); settled(b, t, 1010, "100.000000000000000000")
    out.append(case("saga_matched_1e2", a, b, (1, len(a.events), 3000), (1, len(b.events), 3000),
                    [M("saga", t, A, B, "matched")], "ok",
                    sums={"saga": {"UUU": {"sent": "100", "refunded": "0", "credited": "100", "open": "0"}}},
                    invariants={"every_credit_has_a_send": True, "one_unit_balances": True, "fx_reserves_agree": None}))

    a, b = saga_pair()
    t = u4(102)
    ini(a, t, 1000, "10"); settled(b, t, 1010, "10.000000000000000000"); refunded(a, t, 1020, "10.000000000000000000")
    reversed_(b, t, 1030, "10.000000000000000000")
    out.append(case("saga_compensated", a, b, (1, len(a.events), 3000), (1, len(b.events), 3000),
                    [M("saga", t, A, B, "refunded")], "ok",
                    sums={"saga": {"UUU": {"sent": "10", "refunded": "10", "credited": "0", "open": "0"}}}))

    for name, rb, cls, reason, word in (("saga_credit_and_refund_in_flight", 1500, "in_flight", "missing_reversal", "ok"),
                                        ("saga_credit_and_refund_past", 2000, "unequal", "credit_and_refund", "breach")):
        a, b = saga_pair()
        t = u4(103)
        ini(a, t, 900, "10"); settled(b, t, 910, "10"); refunded(a, t, 1000, "10")
        out.append(case(name, a, b, (1, len(a.events), rb), (1, len(b.events), rb), [M("saga", t, A, B, cls, reason)], word))

    for name, ra, cls, reason, word in (("saga_reversed_without_refund_in_flight", 1500, "in_flight", "missing_refund", "ok"),
                                        ("saga_reversed_without_refund_past", 2000, "unequal", "reversed_without_refund", "breach")):
        a, b = saga_pair()
        t = u4(104)
        ini(a, t, 900, "10"); settled(b, t, 910, "10"); reversed_(b, t, 1000, "10")
        out.append(case(name, a, b, (1, len(a.events), ra), (1, len(b.events), ra), [M("saga", t, A, B, cls, reason)], word))

    a, b = saga_pair()
    t = u4(105)
    settled(a, t, 1000, "10", src=A, tgt=B)
    out.append(case("saga_2pc_notice", a, b, (1, len(a.events), 3000), (1, len(b.events), 3000),
                    [M("2pc", t, A, B, "not_measured", "not_tied_2pc")], "not_measured",
                    sums={"saga": {"UUU": {"sent": "0", "refunded": "0", "credited": "0", "open": "0"}}},
                    invariants={"every_credit_has_a_send": None, "one_unit_balances": None, "fx_reserves_agree": None}))

    a, b = saga_pair()
    t = u4(106)
    ini(a, t, 1000, "10"); b.plain(2000); settled(b, t, 3500, "10")
    out.append(case("saga_credit_far_later", a, b, (1, len(a.events), 5000), (1, len(b.events), 5000),
                    [M("saga", t, A, B, "matched")], "ok"))

    a, b = saga_pair()
    t = u4(107)
    refunded(a, t, 1000, "10")
    out.append(case("saga_refund_without_send", a, b, (1, len(a.events), 3000), (1, len(b.events), 3000),
                    [M("saga", t, A, B, "not_measured", "send_not_read")], "not_measured"))

    a, b = saga_pair()
    t = u4(108)
    ini(a, t, 300, "10"); settled(b, t, 310, "10")
    out.append(case("saga_send_near_window_start", a, b, (1, len(a.events), 3000), (1, len(b.events), 3000),
                    [M("saga", t, A, B, "not_measured", "near_window_start")], "not_measured"))

    a, b = Stream(A, "UUU", teg="teg-amsterdam"), Stream(B, "UUU")
    a.plain(-10); b.plain(-10)
    a.plain(50); b.plain(50)
    t = u4(109)
    ini(a, t, 1000, "10")
    out.append(case("saga_operator_neither_late", a, b, (1, len(a.events), 2000), (1, len(b.events), 2000),
                    [M("saga", t, A, B, "late", "missing_credit_or_refund")], "warning",
                    sums={"saga": {"UUU": {"sent": "10", "refunded": "0", "credited": "0", "open": "10"}}},
                    invariants={"every_credit_has_a_send": None, "one_unit_balances": True, "fx_reserves_agree": None}))

    # ── rules §5 does not list, so that a second implementation cannot get them wrong unnoticed ──
    a, b = tied_pair()
    s = sid(20)
    fx_send(a, b, s, 1000, **POOL); lock(a, s, 1004, POOL["amount_in"])
    credit(b, s, 1006, POOL["amount_out"]); credit(b, s, 1008, POOL["amount_out"])
    out.append(case("fx_duplicate_credit_leg", a, b, (1, len(a.events), 3000), (1, len(b.events), 3000),
                    [M("fx", s, A, B, "unequal", "duplicate_leg")], "breach",
                    sums={"fx": {"AAA": {"sent": "1", "refunded": "0", "credited": "0", "open": "0"},
                                 "BBB": {"sent": "0", "refunded": "0", "credited": "0.998591", "open": "0"}}}))

    a, b = tied_pair()
    s = sid(21)
    fx_send(a, b, s, 1000, **POOL); lock(a, s, 1004, POOL["amount_in"]); credit(b, s, 1006, POOL["amount_out"])
    refund(a, s, 1010, POOL["amount_in"])
    out.append(case("fx_settled_and_refund_leg", a, b, (1, len(a.events), 3000), (1, len(b.events), 3000),
                    [M("fx", s, A, B, "unequal", "credit_and_refund")], "breach"))

    a, b = tied_pair()
    s = sid(22)
    fx_send(a, b, s, 1000, amount_in="1.0000000000000000001", amount_out="0.998591", fee="0.005018", rate="1.003609",
            reserves=POOL["reserves"])
    lock(a, s, 1004, "1.000000000000000000"); credit(b, s, 1006, POOL["amount_out"])
    out.append(case("fx_amount_in_past_18_decimals", a, b, (1, len(a.events), 3000), (1, len(b.events), 3000),
                    [M("fx", s, A, B, "unequal", "lock")], "breach"))

    a, b = tied_pair()
    s = sid(23)
    fx_send(a, b, s, 1000, **{**POOL, "rate": "1.003610"}); lock(a, s, 1004, POOL["amount_in"])
    credit(b, s, 1006, POOL["amount_out"])
    out.append(case("fx_rate_not_the_pools", a, b, (1, len(a.events), 3000), (1, len(b.events), 3000),
                    [M("fx", s, A, B, "unequal", "rate")], "breach"))

    # the reserve check alone (session-lead's review of 77-S3): lock, credit and rate are right, the reserve legs are not
    a, b = tied_pair()
    s = sid(25)
    fx_send(a, b, s, 1000, **POOL); lock(a, s, 1004, POOL["amount_in"])
    b.lbc(1006, [(RES, "-0.998590000000000000"), (did("bob"), "0.998591000000000000")], ref=leg(s, "leg2-credit"))
    out.append(case("fx_reserve_credit_short_of_amount_out", a, b, (1, len(a.events), 3000), (1, len(b.events), 3000),
                    [M("fx", s, A, B, "unequal", "reserve")], "breach"))

    a, b = tied_pair()
    s = sid(26)
    fx_send(a, b, s, 1000, **FIXED); lock(a, s, 1004, "10.000000000000000000")
    credit(b, s, 1006, "4.975000000000000000"); fee_leg(b, s, 1007, "0.030000000000000000")   # the fee is 0.025000
    out.append(case("fx_fee_leg_more_than_the_fee", a, b, (1, len(a.events), 3000), (1, len(b.events), 3000),
                    [M("fx", s, A, B, "unequal", "reserve")], "breach"))

    a, b = tied_pair()
    a.lbc(100, [(did("treasury"), "-1.000000000000000000"), (RES, "1.000000000000000000")], ref=u4(55), teg="teg-other")
    s = sid(24)
    fx_send(a, b, s, 1000, **POOL); lock(a, s, 1004, POOL["amount_in"]); credit(b, s, 1006, POOL["amount_out"])
    out.append(case("fx_two_fx_tegs", a, b, (1, len(a.events), 3000), (1, len(b.events), 3000),
                    [M("fx", s, A, B, "not_measured", "two_fx_tegs")], "not_measured",
                    frames={A: {"fx_teg": None, "tegs": ["teg-layer", "teg-other"]}}))

    a, b = saga_pair()
    t = u4(110)
    seq = settled(b, t, 1000, "10")
    out.append(case("saga_orphan_no_initiated", a, b, (1, len(a.events), 3000), (1, len(b.events), 3000),
                    [M("saga", t, A, B, "orphan", "no_initiated")], "breach",
                    findings=[{"class": "orphan", "path": "saga", "id": t, "from": A, "to": B, "reason": "no_initiated",
                               "seq": seq}],
                    sums={"saga": {"UUU": {"sent": "0", "refunded": "0", "credited": "10", "open": "0"}}},
                    # the orphan's credit enters `credited` with no send beside it: the one-unit balance breaks too
                    invariants={"every_credit_has_a_send": False, "one_unit_balances": False, "fx_reserves_agree": None}))

    a, b = saga_pair()
    t = u4(111)
    ini(a, t, 1000, "10"); settled(b, t, 1010, "9.95")
    out.append(case("saga_amount_differs", a, b, (1, len(a.events), 3000), (1, len(b.events), 3000),
                    [M("saga", t, A, B, "unequal", "amount")], "breach",
                    invariants={"every_credit_has_a_send": True, "one_unit_balances": False, "fx_reserves_agree": None}))

    a, b = Stream(A, "AAA"), Stream(B, "BBB")
    a.plain(-10); b.plain(-10); a.plain(50); b.plain(50)
    t = u4(112)
    ini(a, t, 1000, "10"); settled(b, t, 1010, "10")
    out.append(case("saga_units_differ", a, b, (1, len(a.events), 3000), (1, len(b.events), 3000),
                    [M("saga", t, A, B, "unequal", "units_differ")], "breach"))

    a, b = saga_pair()
    a.lbc(60, [(did("x1"), "-1"), (did("x2"), "1")], unit="VVV")
    t = u4(113)
    ini(a, t, 1000, "10"); settled(b, t, 1010, "10")
    out.append(case("saga_two_units", a, b, (1, len(a.events), 3000), (1, len(b.events), 3000),
                    [M("saga", t, A, B, "not_measured", "two_units")], "not_measured", frames={A: {"unit": None}}))

    # one full signed verdict with its public key: the matched pool swap, chain index 0, shadow
    a, b = tied_pair()
    s = sid(19)
    fx_send(a, b, s, 1000, **POOL); lock(a, s, 1004, POOL["amount_in"]); credit(b, s, 1006, POOL["amount_out"])
    c = case("signed_verdict", a, b, (1, len(a.events), 3000), (1, len(b.events), 3000), [M("fx", s, A, B, "matched")], "ok")
    c["_signed"] = True
    out.append(c)
    return out


def _load_seam():
    sys.path.insert(0, HERE)
    from src.auditor import seam  # noqa: E402
    return seam


def check_hand(c: dict, moves: list, body: dict) -> list:
    """Where the rules' result differs from the case's hand expectation (an empty list: it does not)."""
    hand, problems = c["_hand"], []
    key = lambda m: json.dumps(m, sort_keys=True)  # noqa: E731
    if sorted(map(key, moves)) != sorted(map(key, hand["moves"])):
        problems.append(f"moves {moves} != hand {hand['moves']}")
    if body["verdict"] != hand["verdict"]:
        problems.append(f"verdict {body['verdict']} != hand {hand['verdict']}")
    for path, units in (hand.get("sums") or {}).items():
        if body["sums"][path] != units:
            problems.append(f"sums.{path} {body['sums'][path]} != hand {units}")
    if "invariants" in hand and body["invariants"] != hand["invariants"]:
        problems.append(f"invariants {body['invariants']} != hand {hand['invariants']}")
    if "findings" in hand and body["findings"] != hand["findings"]:
        problems.append(f"findings {body['findings']} != hand {hand['findings']}")
    for frame, want in (hand.get("frames") or {}).items():
        got = next(f for f in body["frames"] if f["frame"] == frame)
        for k, v in want.items():
            if got[k] != v:
                problems.append(f"frames[{frame}].{k} {got[k]} != hand {v}")
    return problems


def signed_parts(seam, body: dict) -> dict:
    """The signed case's row and JWKS, made with the auditor's own attest.py under the test key."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from src.auditor import attest
    key = attest.AttestKey(Ed25519PrivateKey.from_private_bytes(bytes.fromhex(TEST_SEED_HEX)))
    payload_obj = seam.full_payload(body, chain_index=0, prev_digest=None, mode="shadow",
                                    reserves_match={f["frame"]: None for f in body["frames"]})
    payload = attest.canonical_json(payload_obj)
    row = {"id": 1, "pair": body["pair"], "ts": body["computed_at"], "payload": payload, "digest": attest.AttestKey.digest(payload),
           "prev_digest": None, "signature": key.sign(payload), "kid": key.kid}
    return {"row": row, "jwks": {"keys": [key.jwk]}, "test_seed_hex": TEST_SEED_HEX}


def build(c: dict) -> dict:
    """The fixture file of case `c`: refused (ValueError) when the rules' result differs from the hand expectation."""
    seam = _load_seam()
    moves, body = seam.run_vector(c)
    problems = check_hand(c, moves, body)
    if problems:
        raise ValueError(f"{c['case']}: " + "; ".join(problems))
    out = {k: v for k, v in c.items() if not k.startswith("_")}
    out["expected"] = {"moves": sorted(moves, key=lambda m: json.dumps(m, sort_keys=True)), "body": body}
    if c.get("_signed"):
        out.update(signed_parts(seam, body))
    return out


def main(argv) -> int:
    write = "--write" in argv
    bad = 0
    for c in cases():
        try:
            f = build(c)
        except ValueError as e:
            print("REFUSED", e)
            bad += 1
            continue
        path = os.path.join(FIXTURES, f"{c['case']}.json")
        if write:
            os.makedirs(FIXTURES, exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(f, fh, indent=1, sort_keys=True)
                fh.write("\n")
        print(("wrote " if write else "ok    ") + c["case"], f["expected"]["body"]["verdict"])
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
