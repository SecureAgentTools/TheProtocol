"""V0683 83-TR: the made-whole verdict and the per-move seam classes (no database, no network).

Each frame's side of a move is what its TEG, its ledger and its registry hold; the verdict needs every side the answer
rests on. A refund read on both sides decides; one side alone is UNDECIDABLE and names the side that is missing.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from agentvault_registry.services import forensic_verdict as fv
from agentvault_registry.services.forensic_readers import PARENT_STORE, ReadFailed
from agentvault_registry.services.forensic_seam import classify_2pc, classify_fx, classify_saga, rate_ok
from agentvault_registry.services.fx_leg_keys import leg_key

T0 = datetime(2026, 10, 6, 15, 18, tzinfo=timezone.utc)
NOW = T0 + timedelta(days=60)
RID, O, G = "32cd5e8b-bf6c-418c-b70c-26f718ee7666", "did:theprotocol:agora-gateway-op-a", "did:theprotocol:router-a"
ING, REF = "44edd211-1a1b-46c5-9885-56448bcfc9d1", "b4fca13d-d4d2-4fab-93a4-488361b09b94"


def at(s):
    return (T0 + timedelta(seconds=s)).isoformat()


def row(tid, sender, receiver, amount, fee="0", type="transfer", status="completed", msg=None, t=0):
    return {"transaction_id": tid, "sender": sender, "receiver": receiver, "amount": amount, "fee": fee, "type": type,
            "status": status, "attached_message": msg, "at": at(t)}


def ev(i, name, data, t=0, agg=None):
    return {"id": i, "event_type": name, "aggregate_id": agg or data.get("from"), "timestamp": at(t),
            "idempotency_key": f"{name}:{i}", "data": data}


def side(frame, rows=(), events=(), dls=(), sagas=(), teg="ok", store="ok", registry=None):
    return {"frame": frame, "rows": list(rows), "events": list(events), "dead_letters": list(dls), "sagas": list(sagas),
            "reads": {"teg": teg, "store": store, **({"registry": registry} if registry is not None else {})}}


ROUTE_EVENTS = [ev(1, "FxRouteRefunded", {"route_id": RID, "from": O, "status": "refunded", "gateway": G, "amount_in": "1.24",
                                          "hops": [{"role": "ingress", "tid": ING}]}, 40),
                ev(2, "TokensTransferred", {"from": O, "to": G, "amount": "1.24", "transaction_id": ING}, 0),
                ev(3, "TokensTransferred", {"from": G, "to": O, "amount": "1.2338", "transaction_id": REF}, 30, agg=G)]
DL = {"route_id": RID, "origin_did": O, "parked_at_did": G, "phase": "pre_conversion", "status": "refunded",
      "resolution_tx": REF}


def gateway_side(**kw):
    return side("alpha.test", rows=[row(ING, G, G, "1.2338", fee="0.0062", type="cross_teg_receive"),
                                    row(REF, G, O, "1.2338", type="cross_teg_send", t=29)],
                events=ROUTE_EVENTS, dls=[DL], **kw)


def origin_side(refund_amount="1.227631", refund_fee="0.006169"):
    return side("op.alpha.test", rows=[row(ING, O, G, "1.24", type="cross_teg_send"),
                                       row(REF, O, O, refund_amount, fee=refund_fee, type="cross_teg_receive", t=30)],
                events=ROUTE_EVENTS)


# ── routes ────────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_a_refunded_route_read_on_both_sides_names_what_the_fees_kept():
    v = fv.combine([gateway_side(), origin_side()], "route_id", RID, now=NOW, local="alpha.test")
    assert v["verdict"] == "NOT_MADE_WHOLE", v
    assert (v["taken"], v["returned"], v["shortfall"]) == ("1.24", "1.227631", "0.012369")
    assert v["fees_on_the_legs"] == "0.012369" and v["principal_returned"] is True and v["missing"] == []
    assert [s["peer_asserted"] for s in v["sides"]] == [False, True]


def test_an_operators_store_refusal_is_read_on_its_parent_frames_store():
    op = origin_side()
    op["events"], op["reads"]["store"] = [], PARENT_STORE
    op["frame"], op["registry_key"] = "alpha.test", "op-a"        # an operator carries its frame's trust domain
    gw = {**gateway_side(), "registry_key": "alpha"}
    v = fv.combine([gw, op], "route_id", RID, now=NOW, local="alpha")
    assert v["verdict"] == "NOT_MADE_WHOLE" and v["missing"] == [] and v["returned"] == "1.227631", v
    assert [(x["registry_key"], x["peer_asserted"]) for x in v["sides"]] == [("alpha", False), ("op-a", True)]
    alone = fv.combine([op], "route_id", RID, now=NOW, local="op-a")
    assert alone["verdict"] == "UNDECIDABLE" and any(m.startswith("the parent frame's side") for m in alone["missing"])
    far = {**gateway_side(), "frame": "beta.test", "registry_key": "beta"}  # another frame's store holds none of its events
    u = fv.combine([far, op], "route_id", RID, now=NOW, local="beta")
    assert u["verdict"] == "UNDECIDABLE", u
    assert "the parent frame's side (alpha.test): an operator's ledger events are kept on its parent frame's store, and no " \
           "side here read it" in u["missing"], u["missing"]
    other = origin_side()
    other["reads"]["store"] = "the store answered HTTP 403"
    w = fv.combine([gateway_side(), other], "route_id", RID, now=NOW)
    assert w["verdict"] == "UNDECIDABLE" and any("the store read failed" in m for m in w["missing"])


def test_a_route_refunded_in_full_is_made_whole():
    v = fv.combine([gateway_side(), origin_side("1.24", "0")], "route_id", RID, now=NOW)
    assert v["verdict"] == "MADE_WHOLE" and v["shortfall"] == "0", v


def test_one_side_of_a_refunded_route_is_undecidable_and_names_the_origins_teg():
    v = fv.combine([gateway_side()], "route_id", RID, now=NOW)
    assert v["verdict"] == "UNDECIDABLE"
    assert any(m.startswith(f"the origin's TEG: the ingress {ING}") for m in v["missing"]), v["missing"]
    w = fv.combine([origin_side()], "route_id", RID, now=NOW)
    # V0684 84-RR: the gateway's side holds either receipt of the refund, its TEG's leg under the route's memo or its parked
    # delivery
    assert w["verdict"] == "UNDECIDABLE" and any(m.startswith("the gateway frame's side: the route's refund leg")
                                                for m in w["missing"]), w["missing"]
    no_send = gateway_side()
    no_send["rows"] = no_send["rows"][:1]
    x = fv.combine([no_send, origin_side()], "route_id", RID, now=NOW)
    assert x["verdict"] == "UNDECIDABLE" and any(m.startswith(f"the gateway's TEG: the refund {REF}") for m in x["missing"])


def test_a_refund_the_ledger_lacks_is_undecidable():
    g = gateway_side()
    g["events"] = [e for e in g["events"] if (e["data"].get("transaction_id") != REF)]
    o = origin_side()
    o["events"] = g["events"]
    v = fv.combine([g, o], "route_id", RID, now=NOW)
    assert v["verdict"] == "UNDECIDABLE" and f"the ledger event of the refund {REF}" in v["missing"]


def test_the_ledger_is_read_under_every_name_a_payment_is_stored_under():
    """The refund's ledger event stored under the new or a legacy name is the same payment (core/ledger_names)."""
    from agentvault_registry.core import ledger_names
    for name in ledger_names.names_of("TokensTransferred")[1:]:
        g = gateway_side()
        g["events"] = [{**e, "event_type": name} if e["event_type"] == "TokensTransferred" else e for e in g["events"]]
        f = fv._Facts([g])
        assert f.ledger_has(REF), name
        assert f.of("TokensTransferred", transaction_id=REF), name


def test_a_parked_delivery_resolved_to_the_receiver_is_no_refund():
    g = gateway_side()
    g["dead_letters"] = [{**DL, "status": "delivered", "resolution_tx": "D1"}]
    g["rows"].append(row("D1", G, "did:theprotocol:far", "1.2338", type="cross_teg_send", t=29))
    g["events"] = [ev(9, "FxRouteSettled", {**ROUTE_EVENTS[0]["data"], "status": "settled"}, 50)] + ROUTE_EVENTS[1:2]
    o = origin_side()
    o["rows"] = o["rows"][:1]
    o["events"] = g["events"]
    v = fv.combine([g, o], "route_id", RID, now=NOW)
    assert v["verdict"] == "NOT_MADE_WHOLE" and v["returned"] == "0" and v["delivered"] is True, v
    assert any(n.startswith("the parked delivery was resolved (delivered) by D1") for n in v["notes"])


def test_a_failed_read_is_named_never_read_as_absent():
    v = fv.combine([gateway_side(store="the store answered HTTP 503"), origin_side()], "route_id", RID, now=NOW)
    assert v["verdict"] == "UNDECIDABLE" and any("the store read failed" in m for m in v["missing"])


def test_a_parked_route_is_not_yet_decidable_and_a_delivered_one_is_not_made_whole():
    parked = gateway_side()
    parked["dead_letters"] = [{**DL, "status": "parked", "resolution_tx": None}]
    v = fv.combine([parked, origin_side()], "route_id", RID, now=NOW)
    assert v["verdict"] == "UNDECIDABLE" and any(m.startswith("a final state: the delivery is parked") for m in v["missing"])
    done = gateway_side()
    done["dead_letters"] = []
    done["events"] = [ev(9, "FxRouteSettled", {**ROUTE_EVENTS[0]["data"], "status": "settled"}, 50)] + ROUTE_EVENTS[1:2]
    o = origin_side()
    o["events"] = done["events"]
    w = fv.combine([done, o], "route_id", RID, now=NOW)
    assert w["verdict"] == "NOT_MADE_WHOLE" and w["delivered"] is True and w["returned"] == "0"


# ── swaps ─────────────────────────────────────────────────────────────────────────────────────────────────────────────
SWAP = "7db7ae0f-cb7a-4157-86f5-2987647312d2"
K = {leg: leg_key(SWAP, leg) for leg in ("leg1-lock", "leg2-credit", "leg2-fee", "refund")}
SETTLED = {"swap_id": SWAP, "from": "A", "to": "R", "amount_in": "100", "amount_out": "95", "fee": "1", "rate": "0.96",
           "source_frame": "alpha.test", "dest_frame": "beta.test"}


def test_a_refunded_swap_is_made_whole_only_when_the_receiving_frame_confirms_no_credit():
    src = side("alpha.test", rows=[row("l", "A", "@fx_reserve", "100", msg=f"fxref:{K['leg1-lock']}"),
                                   row("rf", "@fx_reserve", "A", "100", msg=f"fxref:{K['refund']}", t=60)],
               events=[ev(1, "FxSwapRefunded", {**SETTLED}, 61)])
    alone = fv.combine([src], "swap_id", SWAP, now=NOW)
    assert alone["verdict"] == "UNDECIDABLE" and any(m.startswith("the receiving frame's side (beta.test)") for m in alone["missing"])
    both = fv.combine([src, side("beta.test")], "swap_id", SWAP, now=NOW)
    assert both["verdict"] == "MADE_WHOLE" and both["returned"] == "100", both


def test_a_delivered_swap_is_not_made_whole():
    src = side("alpha.test", rows=[row("l", "A", "@fx_reserve", "100", msg=f"fxref:{K['leg1-lock']}")],
               events=[ev(1, "FxSwapSettled", SETTLED, 5)])
    dst = side("beta.test", rows=[row("c", "@fx_reserve", "R", "95", msg=f"fxref:{K['leg2-credit']}", t=6)])
    v = fv.combine([src, dst], "swap_id", SWAP, now=NOW)
    assert v["verdict"] == "NOT_MADE_WHOLE" and v["delivered"] is True and "seam: matched" in v["notes"]


# ── sagas and two-phase transfers ─────────────────────────────────────────────────────────────────────────────────────
TID = "c0ffee00-0000-4000-8000-000000000001"


def _saga_events(refunded=True, settled=False, reversed_=False):
    base = {"transfer_id": TID, "amount": "50", "sender_did": "A", "receiver_did": "R", "source_frame": "alpha.test",
            "target_frame": "beta.test"}
    out = [ev(1, "CrossFrameTransferInitiated", base, 0, agg="A")]
    if settled:
        out.append(ev(2, "CrossFrameTransferSettled", base, 5, agg="R"))
    if reversed_:
        out.append(ev(3, "CrossFrameTransferReversed", base, 50, agg="R"))
    if refunded:
        out.append(ev(4, "CrossFrameTransferRefunded", base, 60, agg="A"))
    return out


def test_a_refunded_saga_needs_the_receiving_frame_and_the_senders_record():
    s = side("alpha.test", events=_saga_events(), sagas=[{"transfer_id": TID, "table": "cross_frame_transfers",
                                                          "status": "refunded"}])
    assert fv.combine([s], "transfer_id", TID, now=NOW)["verdict"] == "UNDECIDABLE"
    v = fv.combine([s, side("beta.test")], "transfer_id", TID, now=NOW)
    assert v["verdict"] == "MADE_WHOLE", v
    drifted = side("alpha.test", events=_saga_events(), sagas=[{"transfer_id": TID, "table": "cross_frame_transfers",
                                                                "status": "locked"}])
    w = fv.combine([drifted, side("beta.test")], "transfer_id", TID, now=NOW)
    assert w["verdict"] == "UNDECIDABLE" and any(m.startswith("agreement:") for m in w["missing"])


def test_a_saga_credited_and_refunded_without_its_reversal_is_undecidable():
    s = side("alpha.test", events=_saga_events(settled=True), sagas=[{"transfer_id": TID, "table": "cross_frame_transfers",
                                                                      "status": "refunded"}])
    v = fv.combine([s, side("beta.test")], "transfer_id", TID, now=NOW)
    assert v["verdict"] == "UNDECIDABLE" and any("reversal" in m for m in v["missing"])


def test_a_delivered_two_phase_transfer_is_not_made_whole_and_one_side_is_undecidable():
    send = row(TID, "A", "R", "50", type="cross_teg_send")
    recv = row(TID, "R", "R", "49.75", fee="0.25", type="cross_teg_receive", t=1)
    led = [ev(1, "TokensTransferred", {"from": "A", "to": "R", "amount": "50", "transaction_id": TID})]
    one = fv.combine([side("alpha.test", rows=[send], events=led)], "transaction_id", TID, now=NOW)
    assert one["verdict"] == "UNDECIDABLE" and any(m.startswith("the receiving frame's side") for m in one["missing"])
    both = fv.combine([side("alpha.test", rows=[send], events=led), side("beta.test", rows=[recv])], "transaction_id", TID,
                      now=NOW)
    assert both["verdict"] == "NOT_MADE_WHOLE" and both["delivered"] is True and both["taken"] == "50"


def test_a_transfer_within_one_frame_names_why_it_cannot_be_decided():
    v = fv.combine([side("alpha.test", rows=[row("p1", "A", "B", "10")])], "transaction_id", "p1", now=NOW)
    assert v["verdict"] == "UNDECIDABLE" and v["missing"][0].startswith("a refund leg tied to this transfer by id")


# ── reading one side ──────────────────────────────────────────────────────────────────────────────────────────────────
class _Readers:
    frame = "alpha.test"

    def __init__(self, fail_rows=False):
        self.fail_rows = fail_rows

    async def edges(self, ids=None, **_):
        evs = {"route_id": {RID: [ROUTE_EVENTS[0]]},
               "transaction_id": {ING: [ROUTE_EVENTS[1]], REF: [ROUTE_EVENTS[2]]}}
        return {"ids": {f: {"events": {k: v for k, v in evs.get(f, {}).items() if k in vals}, "truncated": False}
                        for f, vals in (ids or {}).items()}}

    async def dead_letters(self, ids):
        return [DL] if RID in ids else []

    async def saga_rows(self, ids):
        return []

    async def rows(self, transaction_ids=None, attached_messages=None):
        if self.fail_rows:
            raise RuntimeError("TEG rows: the TEG answered HTTP 503")
        return [r for r in gateway_side()["rows"] if r["transaction_id"] in (transaction_ids or [])]

    async def rows_read(self, transaction_ids=None, attached_messages=None):
        return await self.rows(transaction_ids, attached_messages), {}


def test_a_side_reads_the_route_its_legs_and_its_parked_delivery():
    s = asyncio.run(fv.read_side(_Readers(), "route_id", RID))
    assert {r["transaction_id"] for r in s["rows"]} == {ING, REF} and s["dead_letters"] == [DL]
    assert {e["data"].get("transaction_id") for e in s["events"]} >= {ING, REF}
    assert s["reads"] == {"teg": "ok", "store": "ok", "registry": "ok"}
    bad = asyncio.run(fv.read_side(_Readers(fail_rows=True), "route_id", RID))
    assert bad["rows"] == [] and bad["reads"]["teg"].startswith("TEG rows")


# ── the seam classes ──────────────────────────────────────────────────────────────────────────────────────────────────
def test_the_seam_classes_of_one_swap():
    lock = row("l", "A", "@fx_reserve", "100", msg="k")
    credit = row("c", "@fx_reserve", "R", "95")
    assert classify_fx(SETTLED, lock, [credit], [], [], now=NOW)["class"] == "matched"
    assert classify_fx({**SETTLED, "rate": "0.95"}, lock, [credit], [], [], now=NOW)["reason"] == "rate"
    assert classify_fx(SETTLED, lock, [credit, credit], [], [], now=NOW)["reason"] == "duplicate_leg"
    assert classify_fx(None, lock, [], [], [row("r", "@fx_reserve", "A", "100")], now=NOW)["class"] == "refunded"
    assert classify_fx(SETTLED, lock, [], [], [], now=NOW)["class"] == "late"
    assert classify_fx(SETTLED, {**lock, "at": NOW.isoformat()}, [], [], [], now=NOW)["class"] == "in_flight"


def test_the_pool_price_is_the_booths_own():
    s = {"amount_in": "10", "source_reserve": "1000", "dest_reserve": "2000"}
    gross = Decimal(2000) - Decimal(1000) * Decimal(2000) / Decimal(1010)
    g = gross.quantize(Decimal("0.000001"))
    assert rate_ok({**s, "amount_out": str(g - Decimal("0.1")), "fee": "0.1", "rate": str(g / Decimal(10))})
    assert not rate_ok({**s, "amount_out": str(g), "fee": "0.1", "rate": str(g / Decimal(10))})


def test_the_seam_classes_of_a_two_phase_transfer_and_a_saga():
    send = row("x", "A", "R", "50")
    assert classify_2pc(send, [row("x", "R", "R", "49.75", fee="0.25")], now=NOW)["class"] == "matched"
    assert classify_2pc(send, [row("x", "R", "R", "49", fee="0.25")], now=NOW)["reason"] == "amount"
    assert classify_2pc({**send, "status": "failed"}, [], now=NOW)["class"] == "refunded"
    init = {"amount": "50", "at": at(0)}
    assert classify_saga(init, [{"amount": "50"}], [], [], now=NOW)["class"] == "matched"
    assert classify_saga(init, [], [{"amount": "50"}], [], now=NOW)["class"] == "refunded"
    assert classify_saga(init, [{"amount": "49"}], [], [], now=NOW)["class"] == "unequal"


# ── a read that failed is named, and no absence rests on it ───────────────────────────────────────────────────────────
class _FailingReaders(_Readers):
    def __init__(self, dead_letters=None, saga_rows=None, **kw):
        super().__init__(**kw)
        self.fail_dl, self.fail_saga = dead_letters, saga_rows

    async def dead_letters(self, ids):
        if self.fail_dl:
            raise ReadFailed(self.fail_dl)
        return await super().dead_letters(ids)

    async def saga_rows(self, ids):
        if self.fail_saga:
            raise ReadFailed(self.fail_saga)
        return await super().saga_rows(ids)


def test_a_failed_registry_read_is_named_never_read_as_no_parked_delivery():
    why = "the parked route deliveries read failed (RuntimeError)"
    s = asyncio.run(fv.read_side(_FailingReaders(dead_letters=why), "route_id", RID))
    assert s["dead_letters"] == [] and s["reads"]["registry"] == why
    v = fv.combine([s, origin_side()], "route_id", RID, now=NOW, local="alpha.test")
    assert v["verdict"] == "UNDECIDABLE"
    assert f"alpha.test: the registry read failed ({why})" in v["missing"], v["missing"]
    assert not any(m.startswith(("the gateway frame's registry", "a final state")) for m in v["missing"]), v["missing"]
    ok = asyncio.run(fv.read_side(_Readers(), "route_id", RID))
    assert ok["reads"]["registry"] == "ok" and ok["dead_letters"] == [DL]


def test_a_failed_saga_record_read_is_named_on_the_side():
    why = "the cross-frame transfer records read failed (cross_frame_transfers: RuntimeError)"
    s = asyncio.run(fv.read_side(_FailingReaders(saga_rows=why), "transfer_id", "x1"))
    assert s["sagas"] == [] and s["reads"]["registry"] == why


def test_a_side_whose_read_failed_is_not_counted_as_read():
    far = "did:theprotocol:beta.test:r"
    send = side("alpha.test", rows=[row("x9", "A", far, "10", fee="0.05", type="cross_teg_send")],
                events=[ev(1, "TokensTransferred", {"from": "A", "to": far, "amount": "10", "transaction_id": "x9"})])
    why = "TEG rows: the TEG answered HTTP 503"
    v = fv.combine([send, side("beta.test", teg=why)], "transaction_id", "x9", now=NOW, local="alpha.test")
    assert v["verdict"] == "UNDECIDABLE"
    assert f"beta.test: the teg read failed ({why})" in v["missing"], v["missing"]
    assert "the receive leg: not found on the frames read" not in v["missing"]
    assert "the receiving frame's side: the receive leg of this transfer" in v["missing"]


def test_no_record_is_claimed_absent_when_the_read_it_rests_on_failed():
    why = "the store answered HTTP 503"
    v = fv.combine([side("alpha.test", store=why)], "route_id", RID, now=NOW)
    assert v["verdict"] == "UNDECIDABLE" and v["missing"] == [f"alpha.test: the store read failed ({why})"], v["missing"]
    w = fv.combine([side("alpha.test", rows=[row("p1", "A", "B", "10")], teg="ok")], "transaction_id", "zz", now=NOW)
    assert w["missing"] == ["the transfer: no TEG on the frames read holds it"]          # the control: read, not held
    x = fv.combine([side("alpha.test", teg="TEG rows: the TEG answered HTTP 503")], "transaction_id", "zz", now=NOW)
    assert x["missing"] == ["alpha.test: the teg read failed (TEG rows: the TEG answered HTTP 503)"], x["missing"]


def test_a_receive_leg_is_not_claimed_absent_while_another_frames_teg_was_not_read():
    far = "did:theprotocol:beta.test:r"
    send = side("alpha.test", rows=[row("x9", "A", far, "10", fee="0.05", type="cross_teg_send")],
                events=[ev(1, "TokensTransferred", {"from": "A", "to": far, "amount": "10", "transaction_id": "x9"})])
    why = "TEG rows: the TEG answered HTTP 503"
    v = fv.combine([send, side("beta.test"), side("gamma.test", teg=why)], "transaction_id", "x9", now=NOW, local="alpha.test")
    assert v["verdict"] == "UNDECIDABLE" and "the receive leg: not found on the frames read" not in v["missing"]
    assert "the receiving frame's side: the receive leg of this transfer" in v["missing"], v["missing"]
    read = fv.combine([send, side("beta.test")], "transaction_id", "x9", now=NOW, local="alpha.test")
    assert "the receive leg: not found on the frames read" in read["missing"]      # the control: every frame read


def test_a_receiving_frame_whose_read_failed_is_still_the_side_that_is_missing():
    src = side("alpha.test", rows=[row("l", "A", "@fx_reserve", "100", msg=f"fxref:{K['leg1-lock']}"),
                                   row("rf", "@fx_reserve", "A", "100", msg=f"fxref:{K['refund']}", t=60)],
               events=[ev(1, "FxSwapRefunded", {**SETTLED}, 61)])
    why = "TEG rows: the TEG answered HTTP 503"
    v = fv.combine([src, side("beta.test", teg=why)], "swap_id", SWAP, now=NOW)
    assert v["verdict"] == "UNDECIDABLE"
    assert any(m.startswith("the receiving frame's side (beta.test)") for m in v["missing"]), v["missing"]
    s_ = side("alpha.test", events=_saga_events(), sagas=[{"transfer_id": TID, "table": "cross_frame_transfers",
                                                           "status": "refunded"}])
    w = fv.combine([s_, side("beta.test", registry="the cross-frame transfer records read failed (RuntimeError)")],
                   "transfer_id", TID, now=NOW)
    assert w["verdict"] == "UNDECIDABLE" and "the receiving frame's side (beta.test)" in w["missing"], w["missing"]


def test_the_gateways_side_twice_is_still_sixty_of_a_hundred_back():
    taken, back = "100", "60"
    evs = [ev(1, "FxRouteRefunded", {"route_id": RID, "from": O, "status": "refunded", "gateway": G, "amount_in": taken,
                                     "hops": [{"role": "ingress", "tid": ING}]}, 40),
           ev(2, "TokensTransferred", {"from": O, "to": G, "amount": taken, "transaction_id": ING}, 0),
           ev(3, "TokensTransferred", {"from": G, "to": O, "amount": back, "transaction_id": REF}, 30, agg=G)]
    gw = side("alpha.test", rows=[row(ING, O, G, taken, type="cross_teg_receive"),
                                  row(REF, G, O, back, type="cross_teg_send", t=29)], events=evs, dls=[DL])
    org = side("op.alpha.test", rows=[row(ING, O, G, taken, type="cross_teg_send"),
                                      row(REF, G, O, back, type="cross_teg_receive", t=30)], events=evs)
    once = fv.combine([gw, org], "route_id", RID, now=NOW, local="alpha.test")
    assert once["verdict"] == "NOT_MADE_WHOLE" and (once["taken"], once["returned"]) == ("100", "60"), once
    # the same side again, under another name, its parked delivery under another row id: one route, one resolution
    twice = {**gw, "frame": "gamma.test", "dead_letters": [{**DL, "id": "dl-copy"}]}
    v = fv.combine([gw, org, twice], "route_id", RID, now=NOW, local="alpha.test")
    assert v["verdict"] == "NOT_MADE_WHOLE" and (v["taken"], v["returned"]) == ("100", "60"), v


def test_a_transfer_record_read_twice_is_one_record():
    rec = {"transfer_id": TID, "table": "cross_frame_transfers", "status": "refunded"}
    s_ = side("alpha.test", events=_saga_events(), sagas=[rec])
    v = fv.combine([s_, {**s_, "frame": "gamma.test", "sagas": [dict(rec)]}, side("beta.test")], "transfer_id", TID, now=NOW)
    assert v["verdict"] == "MADE_WHOLE", v
