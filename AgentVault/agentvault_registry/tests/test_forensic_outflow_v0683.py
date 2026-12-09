"""V0683 83-TR: the outflow walk over synthetic ledgers (no database, no network).

A small in-memory ledger stands in for one frame: its TEG rows, the balance journal they make, its store events, its
exchange trades and its parked route deliveries. Each test builds a graph and reads the walk's tree: a chain, a fan-out
past the cap, a cycle, the proportional share against the lowest balance, the fee and treasury sinks, an FX hop and an
exchange trade, ledger-only and TEG-only payments, an unattributed debit, the two-phase stub and its continuation on the
other frame, and the caps (hops, children, nodes), each labelled where it cut.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from agentvault_registry.services import forensic_outflow as fo
from agentvault_registry.services.forensic_flow import account_flow, ts
from agentvault_registry.services.forensic_readers import PARENT_STORE, ReadFailed
from agentvault_registry.services.fx_leg_keys import leg_key

T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)
NOW = T0 + timedelta(days=1)


def at(s: float) -> str:
    return (T0 + timedelta(seconds=s)).isoformat()


class Ledger:
    def __init__(self, frame="alpha.test", opening=None):
        self.frame = frame
        self.txs, self.events, self.extra, self.dls = [], [], [], []
        self.opening = {k: Decimal(str(v)) for k, v in (opening or {}).items()}
        self.trades = {}

    def tx(self, tid, sender, receiver, amount, t, *, fee=0, type="transfer", status="completed", msg=None, emit=True,
           memo=None):
        row = {"transaction_id": tid, "sender": sender, "receiver": receiver, "amount": str(amount), "fee": str(fee),
               "status": status, "type": type, "at": at(t), "attached_message": msg}
        self.txs.append(row)
        if emit and status == "completed" and type != "cross_teg_receive":
            self.event("TokensTransferred", sender, t, {"from": sender, "to": receiver, "amount": str(amount),
                                                       "transaction_id": tid, **({"memo": memo} if memo else {})},
                       key=f"xfer-{tid}")
        return row

    def event(self, name, aggregate, t, data, key=None):
        e = {"id": len(self.events) + 1, "event_type": name, "aggregate_id": aggregate, "timestamp": at(t),
             "idempotency_key": key or f"{name}:{len(self.events) + 1}", "data": data}
        self.events.append(e)
        return e

    def journal_rows(self, did):
        ch = []
        for r in self.txs:
            if r["status"] != "completed":
                continue
            a, f = Decimal(r["amount"]), Decimal(r["fee"])
            if r["type"] == "cross_teg_receive":
                if r["receiver"] == did:
                    ch.append((r["at"], a, "cross_teg_credit", r["transaction_id"]))
                continue
            if r["sender"] == did:
                send = r["type"] == "cross_teg_send"
                ch.append((r["at"], -(a + f), "cross_teg_escrow_release" if send else "transfer",
                           r["transaction_id"] if send else None))
            if r["receiver"] == did and r["type"] != "cross_teg_send":
                ch.append((r["at"], a, "transfer", None))
        for d, t, delta, et in self.extra:
            if d == did:
                ch.append((at(t), Decimal(str(delta)), et, None))
        ch.sort(key=lambda c: c[0])
        bal, out = self.opening.get(did, Decimal(0)), []
        for i, (t, delta, et, ref) in enumerate(ch):
            bal += delta
            out.append({"id": i + 1, "at": t, "delta_liquid": str(delta), "delta_locked": "0", "liquid": str(bal),
                        "locked": "0", "entry_type": et, "entry_ref": ref})
        return out


class Readers:
    def __init__(self, L: Ledger):
        self.L, self.frame = L, L.frame

    async def outflows(self, accounts):
        out = {}
        for a in accounts:
            s, u = ts(a["since"]), ts(a["until"])
            out[(a["agent_id"], a["since"])] = {"rows": [r for r in self.L.txs if r["sender"] == a["agent_id"]
                                                         and r["receiver"] != r["sender"] and s <= ts(r["at"]) <= u],
                                                "truncated": False}
        return out

    async def journal(self, accounts):
        out = {}
        for a in accounts:
            s, u = ts(a["since"]), ts(a["until"])
            rows = self.L.journal_rows(a["agent_id"])
            before = [r for r in rows if ts(r["at"]) < s]
            out[(a["agent_id"], a["since"])] = {
                "opening": {"liquid": before[-1]["liquid"]} if before else None,
                "rows": [r for r in rows if s <= ts(r["at"]) <= u], "truncated": False}
        return out

    async def rows(self, transaction_ids=None, attached_messages=None):
        ids, msgs = set(transaction_ids or []), set(attached_messages or [])
        return [r for r in self.L.txs if r["transaction_id"] in ids or (r["attached_message"] and r["attached_message"] in msgs)]

    async def edges(self, senders=None, receivers=None, ids=None, limit=200):
        res = {"senders": [], "receivers": [], "ids": {}}
        for p in senders or []:
            s, u = ts(p["since"]), ts(p["until"])
            res["senders"].append({"did": p["did"], "truncated": False, "events": [
                e for e in self.L.events if e["aggregate_id"] == p["did"] and s <= ts(e["timestamp"]) <= u]})
        for f, vals in (ids or {}).items():
            got = {}
            for e in self.L.events:
                v = (e.get("data") or {}).get(f)
                if v is not None and str(v) in vals:
                    got.setdefault(str(v), []).append(e)
            res["ids"][f] = {"events": got, "truncated": False}
        return res

    async def trades(self, buyer, since, until):
        return list(self.L.trades.get(buyer, []))

    async def dead_letters(self, route_ids):
        return [d for d in self.L.dls if d["route_id"] in route_ids]


def walk(L, kind="transaction_id", anchor="seed", **p):
    w = fo.Walk(Readers(L), fo.Params(**p), now=NOW)
    return asyncio.run(w.from_seed(kind, anchor))


def carry(L, c, **p):
    w = fo.Walk(Readers(L), fo.Params(**p), now=NOW)
    return asyncio.run(w.from_carry(c))


def nodes(res, **match):
    return [n for n in res["nodes"] if all(n.get(k) == v for k, v in match.items())]


def one(res, **match):
    got = nodes(res, **match)
    assert len(got) == 1, (match, [(n["kind"], n["did"]) for n in res["nodes"]])
    return got[0]


def D(x) -> Decimal:
    return Decimal(str(x)) if x is not None else Decimal(0)


def children(res, node):
    return [n for n in res["nodes"] if n["parent"] == node["id"]]


def conserved(res):
    """Under the walk's rule, what an account passes on (its children) plus what it still holds never exceeds what
    reached it; under the hold's rule, what it still holds never exceeds its lowest balance."""
    for n in res["nodes"]:
        if n["kind"] != "account" or not n.get("held"):
            continue
        out_b = sum((D(c["taint"]["b"]) for c in children(res, n)), Decimal(0))
        assert out_b + D(n["held"]["b"]) <= D(n["taint"]["b"]) + Decimal("1e-12"), n
        assert D(n["held"]["a"]) <= D(n["lowest_balance"]) + Decimal("1e-12"), n
        out_a = sum((D(c["taint"]["a"]) for c in children(res, n)), Decimal(0))
        assert out_a + D(n["held"]["a"]) <= D(n["taint"]["a"]) + Decimal("1e-12"), n


# ── one frame ──────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_a_chain_is_followed_payment_by_payment():
    L = Ledger()
    L.tx("seed", "S", "A", 100, 10)
    L.tx("t2", "A", "B", 100, 20)
    L.tx("t3", "B", "C", 100, 30)
    res = walk(L)
    a, b, c = one(res, did="A"), one(res, did="B"), one(res, did="C")
    assert (b["parent"], c["parent"]) == (a["id"], b["id"])
    assert c["taint"] == {"b": "100", "a": "100"} and c["edge"]["transaction_id"] == "t3"
    assert c["edge"]["source"] == "teg+store" and c["edge"]["tied_by"] == "amount"
    conserved(res)


def test_a_payment_out_of_a_mixed_balance_carries_its_share_and_the_hold_keeps_the_lowest_balance():
    L = Ledger(opening={"A": 100})
    L.tx("seed", "S", "A", 100, 10)          # A: 200
    L.tx("t2", "A", "B", 50, 20)             # 150: a fourth of what A held came from S
    L.tx("t3", "A", "C", 120, 30)            # 30
    res = walk(L)
    a, b, c = one(res, did="A"), one(res, did="B"), one(res, did="C")
    assert b["taint"] == {"b": "25", "a": "0"} and b["mixing"] is True
    assert c["taint"] == {"b": "60", "a": "70"} and c["mixing"] is False
    assert a["held"] == {"b": "15", "a": "30"} and a["lowest_balance"] == "30"
    assert {"did": "A", "frame": "alpha.test", "amount": "30"} in res["hold_suggestions"]
    conserved(res)


def test_the_proportional_rule_alone_on_a_known_history():
    journal = [{"at": at(10), "delta_liquid": "100", "liquid": "200"}, {"at": at(20), "delta_liquid": "-50", "liquid": "150"}]
    outs = [{"transaction_id": "x", "sender": "A", "receiver": "B", "amount": "50", "fee": "0", "status": "completed", "at": at(20)}]
    f = account_flow(journal, outs, ts(at(10)), Decimal(100), Decimal(100), arrival_amount=Decimal(100))
    assert f.arrival_found and f.outs[0].b == Decimal(25) and f.outs[0].a == Decimal(0) and f.held_a == Decimal(100)


def test_a_fan_out_past_the_cap_follows_twenty_five_and_names_the_rest():
    L = Ledger()
    L.tx("seed", "S", "A", 300, 10)
    for i in range(30):
        L.tx(f"f{i}", "A", f"R{i:02d}", 10, 20 + 5 * i)
    res = walk(L, hops=2)
    a = one(res, did="A")
    accounts = [n for n in children(res, a) if n["kind"] == "account"]
    rest = one(res, kind="leaf", parent=a["id"])
    assert len(accounts) == 25 and "cap: children per account" in rest["labels"]
    assert "5 more payments not followed" in rest["labels"] and D(rest["taint"]["b"]) == Decimal(50)
    assert "children per account" in res["caps"]
    conserved(res)


def test_a_cycle_is_named_and_stays_bounded():
    L = Ledger()
    L.tx("seed", "S", "A", 100, 10)
    L.tx("t2", "A", "B", 100, 20)
    L.tx("t3", "B", "A", 100, 30)
    L.tx("t4", "A", "C", 100, 40)
    res = walk(L, hops=6)
    again = [n for n in nodes(res, did="A") if n["depth"] > 1]
    assert again and "cycle: this account is already on the path" in again[0]["labels"]
    conserved(res)


def test_fees_and_the_treasury_are_sinks():
    L = Ledger()
    L.tx("seed", "S", "A", 101, 10)
    L.tx("t2", "A", "B", 100, 20, fee=1)
    L.tx("seed2", "S", "Q", 40, 10)
    L.tx("t3", "Q", fo.TREASURY, 40, 20)
    res = walk(L)
    a = one(res, did="A")
    fee = one(res, kind="sink", parent=a["id"])
    assert fee["did"] == fo.FEE_COLLECTOR and fee["taint"]["b"] == "1" and one(res, did="B")["taint"]["b"] == "100"
    res2 = walk(L, anchor="seed2")
    t = one(res2, did=fo.TREASURY)
    assert t["kind"] == "sink" and "sink: the treasury" in t["labels"] and not children(res2, t)


def test_a_payment_the_ledger_lacks_is_labelled_teg_only_and_one_the_teg_lacks_store_only():
    L = Ledger()
    L.tx("seed", "S", "A", 100, 10)
    L.tx("t2", "A", "B", 60, 20, emit=False)
    L.event("TokensTransferred", "A", 25, {"from": "A", "to": "Z", "amount": "5", "transaction_id": "ghost"})
    res = walk(L)
    b = one(res, did="B")
    assert b["edge"]["source"] == "teg" and "TEG only: no ledger event for this payment" in b["labels"]
    z = one(res, did="Z")
    assert z["kind"] == "leaf" and z["edge"]["source"] == "store-only" and not children(res, z)


def test_a_store_only_payment_is_seen_under_every_name_it_may_be_stored_under():
    """The new name and the legacy spelling of a ledger payment are the same payment (core/ledger_names)."""
    from agentvault_registry.core import ledger_names
    for name in ledger_names.names_of("TokensTransferred")[1:]:
        L = Ledger()
        L.tx("seed", "S", "A", 100, 10)
        L.event(name, "A", 25, {"from": "A", "to": "Z", "amount": "5", "transaction_id": "ghost"})
        z = one(walk(L), did="Z")
        assert z["kind"] == "leaf" and z["edge"]["source"] == "store-only", name


def test_a_debit_no_transaction_explains_is_a_named_leaf():
    L = Ledger()
    L.tx("seed", "S", "A", 100, 10)
    L.extra.append(("A", 20, -40, "slash"))
    res = walk(L)
    leaf = one(res, kind="leaf", parent=one(res, did="A")["id"])
    assert leaf["edge"]["entry_type"] == "slash" and leaf["taint"]["b"] == "40"
    assert any("no transaction row read" in x for x in leaf["labels"])


def test_the_hops_cap_is_labelled_where_it_cut():
    L = Ledger()
    for i, (s, r) in enumerate([("S", "A"), ("A", "B"), ("B", "C"), ("C", "D")]):
        L.tx("seed" if i == 0 else f"t{i}", s, r, 10, 10 * (i + 1))
    res = walk(L, hops=2)
    assert "cap: hops (not followed further)" in one(res, did="B")["labels"] and not nodes(res, did="C")
    assert "hops" in res["caps"]


def test_the_node_cap_is_labelled(monkeypatch):
    monkeypatch.setattr(fo, "MAX_NODES", 6)
    L = Ledger()
    L.tx("seed", "S", "A", 100, 10)
    for i in range(10):
        L.tx(f"f{i}", "A", f"R{i}", 10, 20 + 5 * i)
    res = walk(L)
    assert any("cap: nodes" in n["labels"] for n in res["nodes"]) and "nodes" in res["caps"]


def test_debits_no_transaction_explains_count_toward_the_node_cap(monkeypatch):
    monkeypatch.setattr(fo, "MAX_NODES", 6)
    L = Ledger()
    L.tx("seed", "S", "A", 100, 10)
    for i in range(12):
        L.extra.append(("A", 20 + i, -5, "slash"))
    res = walk(L)
    assert len(res["nodes"]) <= fo.MAX_NODES + 1, [(n["kind"], n["labels"]) for n in res["nodes"]]
    rest = one(res, kind="leaf", edge=None)
    assert "cap: nodes" in rest["labels"] and any(x.startswith("8 more debits") for x in rest["labels"]), rest["labels"]
    assert D(rest["taint"]["b"]) == 40 and D(res["totals"]["left_the_walk"]) == 60 and "nodes" in res["caps"]
    conserved(res)


def test_store_only_payments_count_toward_the_node_cap(monkeypatch):
    monkeypatch.setattr(fo, "MAX_NODES", 6)
    L = Ledger()
    L.tx("seed", "S", "A", 100, 10)
    for i in range(12):
        L.event("TokensTransferred", "A", 25 + i, {"from": "A", "to": f"Z{i}", "amount": "1", "transaction_id": f"ghost{i}"})
    res = walk(L)
    assert len(res["nodes"]) <= fo.MAX_NODES + 1, [(n["kind"], n["labels"]) for n in res["nodes"]]
    rest = one(res, kind="leaf", did=None)
    assert "cap: nodes" in rest["labels"] and any(x.startswith("8 more store-only payments") for x in rest["labels"])
    assert "nodes" in res["caps"]


def test_the_answer_reads_its_nodes_in_one_pass():
    """Twenty thousand nodes under one origin: the leaves and their sum come back at once, not in a pass per node."""
    import time
    w = fo.Walk(Readers(Ledger()), fo.Params(), now=NOW)
    root = w._node(None, "origin", "S")
    for _ in range(20000):
        w._node(root, "leaf", None, b=Decimal(1), a=Decimal(1))
    t = time.monotonic()
    res = w._result()
    assert time.monotonic() - t < 2.0 and D(res["totals"]["left_the_walk"]) == 20000


def test_dust_under_the_floor_is_summed_not_followed():
    L = Ledger()
    L.tx("seed", "S", "A", 10, 10)
    L.tx("t1", "A", "B", "0.004", 20)
    L.tx("t2", "A", "C", 9, 30)
    res = walk(L)
    assert not nodes(res, did="B")
    assert any(x.startswith("below the floor: 1 payments") for n in res["nodes"] for x in n["labels"])


# ── system accounts ────────────────────────────────────────────────────────────────────────────────────────────────────
def _fx_settled(L, swap, t, *, a_in="100", a_out="95", fee="1", rate="0.96", dest="beta.test"):
    return L.event("FxSwapSettled", "A", t, {"swap_id": swap, "from": "A", "to": "R", "amount_in": a_in, "amount_out": a_out,
                                             "fee": fee, "rate": rate, "source_frame": "alpha.test", "dest_frame": dest,
                                             "source_currency": "SBXA", "dest_currency": "SBXB"}, key=f"FxSwapSettled:{swap}")


def test_a_swap_across_frames_is_followed_to_its_lock_and_handed_over_as_a_stub():
    swap = "7db7ae0f-cb7a-4157-86f5-2987647312d2"
    L = Ledger()
    L.tx("seed", "S", "A", 100, 10)
    L.tx("lock1", "A", fo.FX_RESERVE, 100, 20, type="fx_lock", msg=f"fxref:{leg_key(swap, 'leg1-lock')}")
    _fx_settled(L, swap, 21)
    res = walk(L)
    reserve = one(res, kind="reserve")
    assert reserve["edge"]["swap_id"] == swap
    stub = one(res, kind="stub")
    assert stub["stub"]["path"] == "fx" and stub["stub"]["id"] == swap and stub["stub"]["to_frame"] == "beta.test"
    assert (stub["stub"]["arrives"], stub["stub"]["arrives_unit"], stub["stub"]["unit"]) == ("95", "SBXB", "SBXA")
    assert stub["stub"]["carry"]["settled"]["amount_out"] == "95" and stub["stub"]["carry"]["b"] == "100"

    # the other frame continues from the carry: its own credit leg, the seam matched, the amount converted
    B = Ledger(frame="beta.test")
    B.tx("cred1", fo.FX_RESERVE, "R", 95, 22, type="fx_credit", msg=f"fxref:{leg_key(swap, 'leg2-credit')}")
    B.tx("r1", "R", "Q", 95, 40)
    got = carry(B, stub["stub"]["carry"])
    assert got["found"] is True and got["seam"]["class"] == "matched"
    r = one(got, did="R")
    assert r["taint"] == {"b": "95", "a": "95"} and r["border"] is True and one(got, did="Q")["parent"] == r["id"]


def test_a_carry_whose_credit_differs_stops_at_the_border_with_its_class():
    swap = "af0c4cc2-0000-4000-8000-000000000001"
    L = Ledger()
    L.tx("seed", "S", "A", 100, 10)
    L.tx("lock1", "A", fo.FX_RESERVE, 100, 20, type="fx_lock", msg=f"fxref:{leg_key(swap, 'leg1-lock')}")
    _fx_settled(L, swap, 21)
    c = one(walk(L), kind="stub")["stub"]["carry"]
    B = Ledger(frame="beta.test")
    B.tx("cred1", fo.FX_RESERVE, "R", 90, 22, type="fx_credit", msg=f"fxref:{leg_key(swap, 'leg2-credit')}")
    got = carry(B, c)
    seam = one(got, kind="seam")
    assert got["seam"]["class"] == "unequal" and got["seam"]["reason"] == "credit_amount"
    assert "seam: unequal" in seam["labels"] and not nodes(got, kind="account")


def test_an_exchange_payment_is_followed_through_the_trades_to_each_seller():
    L = Ledger()
    L.tx("seed", "S", "A", 100, 10)
    L.tx("ex1", "A", fo.EXCHANGE_ESCROW, 100, 20)
    L.tx("tp1", fo.EXCHANGE_ESCROW, "Z", 60, 22)
    L.trades["A"] = [{"id": 7, "seller_did": "Z", "notional": "60", "settle_status": "settled",
                      "settle_tx_refs": {"pay": "tp1"}, "created_at": at(21), "settled_at": at(22)}]
    res = walk(L)
    esc = one(res, kind="escrow")
    z = one(res, did="Z")
    assert z["parent"] == esc["id"] and z["taint"]["b"] == "60" and z["edge"]["trade_id"] == 7
    left = [n for n in children(res, esc) if n["kind"] == "leaf"]
    assert len(left) == 1 and left[0]["taint"]["b"] == "40"
    conserved(res)


# ── two-phase transfers ────────────────────────────────────────────────────────────────────────────────────────────────
def test_a_two_phase_send_is_a_stub_by_its_transfer_id():
    L = Ledger()
    L.tx("seed", "S", "A", 100, 10)
    L.tx("X1", "A", "did:theprotocol:beta.test:r", 50, 20, type="cross_teg_send")
    res = walk(L)
    stub = one(res, kind="stub")
    assert (stub["stub"]["path"], stub["stub"]["id"], stub["stub"]["to_frame"]) == ("2pc", "X1", "beta.test")
    assert stub["edge"]["tied_by"] == "ref" and stub["stub"]["carry"]["send"]["amount"] == "50"
    assert stub["taint"]["b"] == "50"


def _stub_2pc():
    L = Ledger()
    L.tx("seed", "S", "A", 100, 10)
    L.tx("X1", "A", "did:theprotocol:beta.test:r", 50, 20, type="cross_teg_send")
    return one(walk(L), kind="stub")["stub"]["carry"]


def test_the_receiving_frame_ties_its_side_by_the_transfer_id_and_walks_on():
    B = Ledger(frame="beta.test")
    B.tx("X1", "did:theprotocol:beta.test:r", "did:theprotocol:beta.test:r", "49.75", 21, fee="0.25", type="cross_teg_receive")
    B.tx("y", "did:theprotocol:beta.test:r", "W", "49.75", 30)
    got = carry(B, _stub_2pc())
    assert got["found"] is True and got["seam"]["class"] == "matched"
    r = one(got, did="did:theprotocol:beta.test:r")
    assert r["taint"] == {"b": "49.75", "a": "49.75"} and one(got, did="W")["taint"]["b"] == "49.75"


def test_a_receive_that_does_not_add_up_is_unequal_and_one_that_is_absent_is_not_found():
    B = Ledger(frame="beta.test")
    B.tx("X1", "did:theprotocol:beta.test:r", "did:theprotocol:beta.test:r", "40", 21, fee="0.25", type="cross_teg_receive")
    got = carry(B, _stub_2pc())
    assert got["seam"]["class"] == "unequal" and got["seam"]["reason"] == "amount" and not nodes(got, kind="account")
    none = carry(Ledger(frame="beta.test"), _stub_2pc())
    assert none["found"] is False and none["seam"]["class"] == "late"


def test_a_carry_never_follows_more_than_the_receiving_ledger_credited():
    c = _stub_2pc()
    c["b"] = c["a"] = "5000"
    B = Ledger(frame="beta.test")
    B.tx("X1", "did:theprotocol:beta.test:r", "did:theprotocol:beta.test:r", "49.75", 21, fee="0.25", type="cross_teg_receive")
    r = one(carry(B, c), did="did:theprotocol:beta.test:r")
    assert D(r["taint"]["b"]) <= Decimal("49.75") and D(r["taint"]["a"]) <= Decimal("49.75")


# ── routes ────────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_a_refunded_route_ends_back_at_its_origin():
    rid, O, G = "32cd5e8b-bf6c-418c-b70c-26f718ee7666", "did:theprotocol:origin", "did:theprotocol:router"
    L = Ledger()
    L.tx("I1", G, G, "1.2338", 10, fee="0.0062", type="cross_teg_receive")
    L.tx("RF", G, O, "1.2338", 40, type="cross_teg_send")
    L.event("FxRouteRefunded", O, 41, {"route_id": rid, "from": O, "to": "did:theprotocol:far", "status": "refunded",
                                       "gateway": G, "amount_in": "1.24", "hops": [{"role": "ingress", "tid": "I1"}]})
    L.dls.append({"route_id": rid, "origin_did": O, "parked_at_did": G, "phase": "pre_conversion", "status": "refunded",
                  "resolution_tx": "RF"})
    res = walk(L, kind="route_id", anchor=rid)
    gw = one(res, kind="gateway")
    back = one(res, kind="returned")
    assert back["did"] == O and back["parent"] == gw["id"] and back["edge"]["transaction_id"] == "RF"
    assert any(x.startswith("dead letter refunded") for x in back["labels"])


# ── the answer ─────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_no_rule_follows_more_than_the_seed():
    L = Ledger(opening={"A": 50, "B": 500})
    L.tx("seed", "S", "A", 100, 10)
    L.tx("t2", "A", "B", 120, 20, fee=1)
    L.tx("t3", "B", "C", 300, 30)
    L.tx("t4", "B", "D", 200, 40)
    L.tx("t5", "A", "E", 29, 50)
    res = walk(L, hops=5)
    conserved(res)
    roots = [n for n in res["nodes"] if n["parent"] is not None and n["depth"] == 1]
    assert sum((D(n["taint"]["b"]) for n in roots), Decimal(0)) <= Decimal(100)


def test_an_unknown_seed_is_an_error_not_an_empty_tree():
    res = walk(Ledger(), anchor="nope")
    assert "error" in res and res["nodes"] == []


# ── a read that failed is not measured, never a finding ───────────────────────────────────────────────────────────────
class FailingReaders(Readers):
    """The same ledger, with the named reads failing the way the real readers fail: the store answers an error for the
    part it held, the TEG's rows and this registry's own reads raise."""

    def __init__(self, L: Ledger, *, store_ids=None, senders=None, rows=None, trades=None, dead_letters=None):
        super().__init__(L)
        self.fail = {"store_ids": store_ids, "senders": senders, "rows": rows, "trades": trades,
                     "dead_letters": dead_letters}

    async def edges(self, senders=None, receivers=None, ids=None, limit=200):
        res = await super().edges(senders=senders, receivers=receivers, ids=ids, limit=limit)
        if self.fail["store_ids"] and ids:
            res["ids"] = {f: {"error": self.fail["store_ids"]} for f in ids}
            res["error"] = self.fail["store_ids"]
        if self.fail["senders"] and senders:
            res["senders"] = [{"did": p["did"], "error": self.fail["senders"]} for p in senders]
        return res

    async def rows(self, transaction_ids=None, attached_messages=None):
        if self.fail["rows"]:
            raise ReadFailed(self.fail["rows"])
        return await super().rows(transaction_ids=transaction_ids, attached_messages=attached_messages)

    async def trades(self, buyer, since, until):
        if self.fail["trades"]:
            raise ReadFailed(self.fail["trades"])
        return await super().trades(buyer, since, until)

    async def dead_letters(self, route_ids):
        if self.fail["dead_letters"]:
            raise ReadFailed(self.fail["dead_letters"])
        return await super().dead_letters(route_ids)


def failing_walk(L, kind="transaction_id", anchor="seed", **fail):
    return asyncio.run(fo.Walk(FailingReaders(L, **fail), fo.Params(), now=NOW).from_seed(kind, anchor))


def all_labels(res):
    return [x for n in res["nodes"] for x in n["labels"]]


@pytest.mark.parametrize("why", ["the store answered HTTP 503", PARENT_STORE])
def test_a_failed_store_read_leaves_its_payments_not_measured_never_teg_only(why):
    L = Ledger()
    L.tx("seed", "S", "A", 100, 10)
    L.tx("t2", "A", "B", 60, 20)
    res = failing_walk(L, store_ids=why)
    for did in ("A", "B"):
        n = one(res, did=did)
        assert f"not measured: the ledger's read of this payment failed ({why})" in n["labels"], n["labels"]
        assert not any(x.startswith("TEG only") for x in n["labels"]) and "source" not in n["edge"]
    assert {"read": "store transaction ids", "error": why} in res["reads"]
    assert one(walk(L), did="B")["edge"]["source"] == "teg+store"          # the control: read, it is in the ledger


def test_a_failed_trades_read_is_not_measured_never_held_in_the_escrow():
    L = Ledger()
    L.tx("seed", "S", "A", 100, 10)
    L.tx("ex1", "A", fo.EXCHANGE_ESCROW, 100, 20)
    res = failing_walk(L, trades="the exchange trades read failed (RuntimeError)")
    esc = one(res, kind="escrow")
    assert "not measured: the exchange trades read failed (RuntimeError)" in esc["labels"] and not children(res, esc)
    assert not any("held in the exchange escrow" in x for x in all_labels(res))


def _refunded_route():
    rid, O, G = "32cd5e8b-bf6c-418c-b70c-26f718ee7666", "did:theprotocol:origin", "did:theprotocol:router"
    L = Ledger()
    L.tx("I1", G, G, "1.2338", 10, fee="0.0062", type="cross_teg_receive")
    L.tx("RF", G, O, "1.2338", 40, type="cross_teg_send")
    L.event("FxRouteRefunded", O, 41, {"route_id": rid, "from": O, "to": "did:theprotocol:far", "status": "refunded",
                                       "gateway": G, "amount_in": "1.24", "hops": [{"role": "ingress", "tid": "I1"}]})
    L.dls.append({"route_id": rid, "origin_did": O, "parked_at_did": G, "phase": "pre_conversion", "status": "refunded",
                  "resolution_tx": "RF"})
    return L, rid


def test_a_failed_parked_delivery_read_is_not_measured_never_no_further_hop():
    L, rid = _refunded_route()
    res = failing_walk(L, kind="route_id", anchor=rid, dead_letters="the parked route deliveries read failed (RuntimeError)")
    assert not nodes(res, kind="returned")
    gw = one(res, kind="gateway")
    (leaf,) = children(res, gw)
    assert "not measured: the parked route deliveries read failed (RuntimeError)" in leaf["labels"], leaf["labels"]
    assert not any("no further hop read" in x for x in all_labels(res))


def test_a_failed_read_of_a_refunds_transaction_is_not_measured_never_one_the_teg_does_not_hold():
    L, rid = _refunded_route()
    w = fo.Walk(Readers(L), fo.Params(), now=NOW)
    ctx = asyncio.run(w._route_context({"route_id": rid, "status": "refunded", "gateway": "did:theprotocol:router"}))
    bad = fo.Walk(FailingReaders(L, rows="TEG rows: the TEG answered HTTP 503"), fo.Params(), now=NOW)
    root = bad._node(None, "origin", "did:theprotocol:origin")
    asyncio.run(bad._route_end(root, ctx, Decimal(1), Decimal(1)))
    labels = [x for n in bad.nodes for x in n["labels"]]
    assert "not measured: the TEG's read of RF failed (TEG rows: the TEG answered HTTP 503)" in labels, labels
    assert not any("does not hold" in x for x in labels)


def test_a_failed_read_on_the_receiving_frame_is_not_measured_never_late():
    B = Ledger(frame="beta.test")
    B.tx("X1", "did:theprotocol:beta.test:r", "did:theprotocol:beta.test:r", "49.75", 21, fee="0.25", type="cross_teg_receive")
    got = asyncio.run(fo.Walk(FailingReaders(B, rows="TEG rows: the TEG answered HTTP 503"), fo.Params(), now=NOW)
                      .from_carry(_stub_2pc()))
    assert got["found"] is None and got["seam"]["class"] == "not_measured", got.get("seam")
    assert got["error"] == "not measured: the TEG's read of the crossing failed (TEG rows: the TEG answered HTTP 503)"


@pytest.mark.parametrize("kind, anchor, fail", [
    ("transaction_id", "seed", {"rows": "TEG rows: the TEG answered HTTP 503"}),
    ("swap_id", "s1", {"store_ids": "the store answered HTTP 503"}),
    ("route_id", "32cd5e8b-bf6c-418c-b70c-26f718ee7666", {"store_ids": "the store answered HTTP 503"}),
    ("transfer_id", "x1", {"rows": "TEG rows: the TEG answered HTTP 503"}),
])
def test_a_seed_whose_read_failed_is_not_measured_never_absent(kind, anchor, fail):
    res = failing_walk(Ledger(), kind=kind, anchor=anchor, **fail)
    assert res["error"].startswith("not measured: "), res["error"]
    assert "no transaction" not in res["error"] and "no swap" not in res["error"] and "no route" not in res["error"]


def _swap_ledger(swap="7db7ae0f-cb7a-4157-86f5-2987647312d2"):
    L = Ledger()
    L.tx("seed", "S", "A", 100, 10)
    L.tx("lock1", "A", fo.FX_RESERVE, 100, 20, type="fx_lock", msg=f"fxref:{leg_key(swap, 'leg1-lock')}")
    _fx_settled(L, swap, 21)
    return L, swap


def test_a_lock_whose_senders_events_were_not_read_is_not_measured_never_a_swap_not_found():
    L, _ = _swap_ledger()
    why = "the store answered HTTP 503"
    res = failing_walk(L, senders=why)
    reserve = one(res, kind="reserve")
    assert reserve["labels"] == [f"not measured: the sender's ledger events were not read ({why})"], reserve["labels"]
    assert not any("was not found in the ledger" in x for x in all_labels(res))
    assert one(walk(L), kind="reserve")["edge"]["swap_id"]                 # the control: read, the swap is named


def test_a_swap_whose_legs_were_not_read_is_not_measured_and_hands_nothing_over():
    L, swap = _swap_ledger()
    why = "TEG rows: the TEG answered HTTP 503"
    res = failing_walk(L, kind="swap_id", anchor=swap, rows=why)
    reserve = one(res, kind="reserve")
    assert f"not measured: the TEG's read of the swap's legs failed ({why})" in reserve["labels"], reserve["labels"]
    assert not nodes(res, kind="stub")
    assert one(walk(L, kind="swap_id", anchor=swap), kind="stub")["stub"]["id"] == swap     # the control: read, handed over
