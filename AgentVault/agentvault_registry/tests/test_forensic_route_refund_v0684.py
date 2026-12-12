"""V0684 84-RR: a route refunded before conversion is decided (services/forensic_verdict.py, routers/admin_forensic_outflow.py,
mcp/tools_forensics.py; no database, no network).

A route its gateway refunded before conversion parks no delivery. Its refund is the gateway's two-phase leg under the
route's memo (fxroute:<route>:refund, kept on the gateway TEG's record of the leg), credited on the origin's TEG, and the
fees the round trip cost come back as a fee-back on the origin's TEG (ref:fee-back:route-<route>). What must hold:
  the gateway  finds the leg by its memo among its own router's sends in the route's own window, and only the gateway
  the rounds   a side names the legs it found; another side reads those by exact id and searches nothing from them
  the verdict  the leg's two receipts (the gateway's send, the origin's credit) and its ledger event decide it, and the
               fee-back counts as returned; a missing receipt is named; a leg that moved nothing is no refund
  the fee-back found by its message, it counts only when the fee collector of the TEG that holds it sent it
  the reads    a read that reached its cap is named and keeps the verdict undecided; a parked delivery still open beside
               a refund that went out is named; a side whose registry reads no legs by id is named
  the request  found ids belong to a route only, are shaped as transaction ids, and are recorded with the query

The figures are one sandbox route's (2026-10-25): 1 left the origin, 0.990025 came back on the refund leg and 0.009975 as
the fee-back. RED on the base (fe0bba062): the verdict finds a refund only through a parked delivery, read_side takes no
found ids and reads no memo, the request and the tool take no found ids. RED on f90ca8bd3: the tests of the fee-back's
sender, the open parked delivery, the caps, the side that reads no legs by id and a failed leg's credit.
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from starlette.requests import Request

from agentvault_registry.mcp import tools_forensics as T
from agentvault_registry.mcp.arguments import argument_problems
from agentvault_registry.mcp.auth_bridge import MCPAuthContext
from agentvault_registry.routers import admin_forensic_outflow as r
from agentvault_registry.services import forensic_verdict as fv
from agentvault_registry.services.forensic_readers import PARENT_STORE, ReadFailed

T0 = datetime(2026, 10, 25, 11, 36, tzinfo=timezone.utc)
NOW = T0 + timedelta(days=40)
RID = "ff8f6708-f307-4889-8e67-f106e488b4c0"
O = "did:theprotocol:sandbox-a.test:c7597066-3425-487c-b2e7-b73d22eeba7f"      # the payer, on an operator of alpha
G = "did:theprotocol:1cba7a97-cac5-4670-a702-1f0c7b9466d5"                      # alpha's router, the route's gateway
FC = "teg:system:fee_collector"
ING, LEG, FB = ("72415064-f72c-47a3-8c81-657c50e5174d", "4aca7ec2-fc55-4dc1-b092-7f28e2962019",
                "52cf2a40-a173-4162-a21f-397edf19b5cc")
MEMO, FBMSG = f"fxroute:{RID}:refund", f"ref:fee-back:route-{RID}"


def at(s):
    return (T0 + timedelta(seconds=s)).isoformat()


def row(tid, sender, receiver, amount, fee="0", type="transfer", status="completed", msg=None, t=0):
    return {"transaction_id": tid, "sender": sender, "receiver": receiver, "amount": amount, "fee": fee, "type": type,
            "status": status, "attached_message": msg, "at": at(t)}


def ev(i, name, data, t=0, agg=None):
    return {"id": i, "event_type": name, "aggregate_id": agg or data.get("from"), "timestamp": at(t),
            "idempotency_key": f"{name}:{i}", "data": data}


def route_events(fee_tid=FB):
    hops = [{"role": "ingress", "tid": ING, "amount_in": "1", "credited": "0.995000"},
            {"role": "refund", "amount_in": "0.995000", "credited": "0.995000",
             "note": "ingress refunded by gateway (pre-conversion failure)"},
            {"role": "fee-back", "tid": fee_tid, "amount_in": "0.009975", "credited": "0.009975" if fee_tid else "0"}]
    return [ev(1, "FxRouteRefunded", {"route_id": RID, "from": O, "status": "refunded", "gateway": G, "amount_in": "1",
                                      "hops": hops}, 3),
            ev(2, "TokensTransferred", {"from": O, "to": G, "amount": "1", "transaction_id": ING}, 0),
            ev(3, "TokensTransferred", {"from": G, "to": O, "amount": "0.995", "transaction_id": LEG,
                                        "memo": f"cross_registry:{MEMO}"}, 2, agg=G)]


LEG_REC = {"transfer_id": LEG, "sender": G, "receiver": O, "receiver_registry": "registry-op-a", "amount": "0.995",
           "status": "completed", "memo": MEMO, "initiated_at": at(2), "completed_at": at(2), "window": 0}
READ = {"router": G, "since": (T0 - timedelta(minutes=10)).isoformat(),
        "until": (T0 + timedelta(seconds=3, minutes=30)).isoformat(), "found": 1}


def side(frame, rows=(), events=(), dls=(), teg="ok", store="ok", key=None, legs=None, memo_read=None, fee_collector=None,
         found=None):
    s = {"frame": frame, "rows": list(rows), "events": list(events), "dead_letters": list(dls), "sagas": [],
         "reads": {"teg": teg, "store": store, "registry": "ok"}}
    if key:
        s["registry_key"] = key
    if fee_collector is not None:
        s["fee_collector"] = fee_collector
    if found is not None:
        s["found"] = list(found)
    if legs is not None:
        s["refund_legs"] = list(legs)
    if memo_read is not None:
        s["refund_leg_read"] = memo_read
    return s


def gateway(**kw):
    """alpha: its store holds the route's events (the operator's are kept there), its TEG the ingress's arrival and the leg."""
    base = dict(rows=[row(ING, G, G, "0.995", fee="0.005", type="cross_teg_receive"),
                      row(LEG, G, O, "0.995", type="cross_teg_send", t=2)],
                events=route_events(), legs=[LEG_REC], memo_read=READ, key="alpha")
    base.update(kw)
    return side("alpha.test", **base)


def origin(fee_back=True, **kw):
    """The operator the payer is on: it shares alpha's trust domain, and its ledger events are on alpha's store."""
    rows = [row(ING, O, G, "1", type="cross_teg_send"),
            row(LEG, O, O, "0.990025", fee="0.004975", type="cross_teg_receive", t=2)]
    if fee_back:
        rows.append(row(FB, FC, O, "0.009975", type="fee_distribute_route_refund_fee", msg=FBMSG, t=4))
    base = dict(rows=rows, store=PARENT_STORE, key="op-a")
    base.update(kw)
    return side("alpha.test", **base)


def verdict(*sides):
    return fv.combine(list(sides), "route_id", RID, now=NOW, local="alpha")


def checks(v):
    return {c["what"]: c["found"] for c in v["checks"]}


# ── the verdict ──────────────────────────────────────────────────────────────────────────────────────────────────────
def test_a_route_refunded_before_conversion_is_decided_by_its_memo_leg_and_its_fee_back():
    v = verdict(gateway(), origin())
    assert v["verdict"] == "MADE_WHOLE" and v["missing"] == [], v
    assert (v["taken"], v["returned"], v["shortfall"], v["fees_on_the_legs"]) == ("1", "1", "0", "0.009975"), v
    c = checks(v)
    assert c[f"the refund leg {LEG} carries the route's memo (TEG)"] is True
    assert c[f"the refund {LEG} left the gateway (TEG)"] and c[f"the refund {LEG} reached {O} (TEG)"]
    assert c[f"the refund {LEG} in the ledger"] and c[f"the fee-back {FB} reached {O} (TEG)"]
    assert [s["peer_asserted"] for s in v["sides"]] == [False, True]


def test_without_its_fee_back_the_route_returned_its_principal_and_the_fees_the_legs_kept():
    v = verdict(gateway(events=route_events(fee_tid=None)), origin(fee_back=False))
    assert v["verdict"] == "NOT_MADE_WHOLE" and v["missing"] == [], v
    assert (v["returned"], v["shortfall"], v["fees_on_the_legs"]) == ("0.990025", "0.009975", "0.009975")
    assert v["principal_returned"] is True
    assert any(n.startswith(f"the route's event says its fees did not go back to {O}") for n in v["notes"]), v["notes"]


def test_a_fee_back_is_read_on_the_origins_teg_by_its_id_or_by_the_routes_message():
    v = verdict(gateway(), origin(fee_back=False))
    assert v["verdict"] == "UNDECIDABLE", v
    assert any(m.startswith(f"the origin's TEG: the fee-back the route's event names ({FB}), paid to {O} under {FBMSG}")
               for m in v["missing"]), v["missing"]
    # the fee collector answered without an id ("returned"): the row is the one under the route's message
    o = origin()
    o["rows"][-1] = {**o["rows"][-1], "transaction_id": "0b9e6a7e-0000-4000-8000-00000000f0b1"}
    w = verdict(gateway(events=route_events(fee_tid="returned")), o)
    assert w["verdict"] == "MADE_WHOLE" and w["returned"] == "1", w
    # paid without an id and held by no TEG: named by what the route's event says
    z = verdict(gateway(events=route_events(fee_tid="returned")), origin(fee_back=False))
    assert z["verdict"] == "UNDECIDABLE"
    assert (f"the origin's TEG: the fee-back the route's event says was paid to {O} under {FBMSG} (sandbox-a.test)"
            in z["missing"]), z["missing"]
    # a fee-back row that is not the payer's is not this route's fee-back
    x = origin()
    x["rows"][-1] = {**x["rows"][-1], "receiver": "did:theprotocol:sandbox-a.test:someone-else"}
    assert verdict(gateway(), x)["verdict"] == "UNDECIDABLE"


def test_each_receipt_of_the_refund_leg_that_is_missing_is_named():
    alone = verdict(gateway())
    assert alone["verdict"] == "UNDECIDABLE"
    assert f"the origin's TEG: the refund {LEG} credited to {O} (sandbox-a.test)" in alone["missing"], alone["missing"]
    g = gateway()
    g["rows"] = g["rows"][:1]
    x = verdict(g, origin())
    assert x["verdict"] == "UNDECIDABLE" and f"the gateway's TEG: the refund {LEG} sent from {G}" in x["missing"]
    y = verdict(gateway(events=[e for e in route_events() if e["data"].get("transaction_id") != LEG]), origin())
    assert y["verdict"] == "UNDECIDABLE" and f"the ledger event of the refund {LEG}" in y["missing"], y["missing"]


def test_a_refund_leg_that_moved_nothing_is_no_refund():
    g = gateway(legs=[{**LEG_REC, "status": "failed"}], events=route_events(fee_tid=None))
    g["rows"] = g["rows"][:1]
    o = origin(fee_back=False)
    o["rows"] = o["rows"][:1]
    v = verdict(g, o)
    assert v["verdict"] == "UNDECIDABLE", v
    assert (f"the refund leg {LEG} reads failed on the gateway's TEG and no credit of it to {O} was read: it is not "
            f"counted, though a leg can read failed after its credit landed") in v["notes"], v["notes"]
    assert not any("nothing moved" in n for n in v["notes"]), v["notes"]
    assert any(m.startswith(f"the refund: each transfer under {MEMO} on the gateway's TEG reads failed or compensated there "
                            f"and none was read credited to the payer ({LEG})") for m in v["missing"]), v["missing"]
    # its credit read, and not completed: then nothing moved on it
    o_read = {**o, "rows": o["rows"] + [row(LEG, O, O, "0.990025", fee="0.004975", type="cross_teg_receive",
                                            status="failed", t=2)]}
    r = verdict(g, o_read)
    assert r["verdict"] == "UNDECIDABLE", r
    assert f"the refund leg {LEG} reads failed on the gateway's TEG and its credit to {O} reads failed: nothing moved on it" \
        in r["notes"], r["notes"]
    # the keeper returned it later from the parked delivery: that refund decides
    k = "9d0c11aa-5e0f-4b6e-9a51-6c1e0a7d2f30"
    dl = {"route_id": RID, "origin_did": O, "parked_at_did": G, "phase": "pre_conversion", "status": "refunded",
          "resolution_tx": k}
    g2 = {**g, "dead_letters": [dl], "rows": g["rows"] + [row(k, G, O, "1.005025", type="cross_teg_send", t=900)],
          "events": g["events"] + [ev(9, "TokensTransferred", {"from": G, "to": O, "amount": "1.005025",
                                                                "transaction_id": k}, 900, agg=G)]}
    o2 = {**o, "rows": o["rows"] + [row(k, O, O, "1", fee="0.005025", type="cross_teg_receive", t=900)]}
    w = verdict(g2, o2)
    assert w["verdict"] == "MADE_WHOLE" and w["returned"] == "1", w


def test_a_leg_both_a_parked_delivery_and_the_memo_name_is_one_refund():
    dl = {"route_id": RID, "origin_did": O, "parked_at_did": G, "phase": "refund_unknown", "status": "refunded",
          "resolution_tx": LEG}
    v = verdict(gateway(dls=[dl]), origin())
    assert v["verdict"] == "MADE_WHOLE" and v["returned"] == "1", v
    assert [c["what"] for c in v["checks"]].count(f"the refund {LEG} reached {O} (TEG)") == 1
    # a transfer under the route's memo that went to someone else is named and never counted
    far = {**LEG_REC, "transfer_id": "5d1f2c3b-0000-4000-8000-0000000000aa", "receiver": "did:theprotocol:elsewhere"}
    w = verdict(gateway(legs=[LEG_REC, far]), origin())
    assert w["verdict"] == "MADE_WHOLE" and w["returned"] == "1", w
    assert any(n.startswith(f"the transfer {far['transfer_id']} under the route's refund memo went to") for n in w["notes"])


def test_no_refund_names_the_window_the_gateway_read_or_the_side_not_read():
    g = gateway(legs=[], memo_read={**READ, "found": 0},
                events=[e for e in route_events() if e["data"].get("transaction_id") != LEG])
    g["rows"] = g["rows"][:1]
    o = origin()
    o["rows"] = [o["rows"][0], o["rows"][2]]
    v = verdict(g, o)
    assert v["verdict"] == "UNDECIDABLE"
    assert (f"the refund leg: no transfer under {MEMO} on the gateway's TEG (alpha: from {G} between {READ['since']} and "
            f"{READ['until']}), and no parked delivery") in v["missing"], v["missing"]
    unread = {**g}
    unread.pop("refund_leg_read")
    w = verdict(unread, o)
    assert f"the gateway frame's side: the route's refund leg ({MEMO} on its TEG) or its parked delivery" in w["missing"]
    failed = {**unread, "reads": {**unread["reads"], "teg": "TEG rows by memo: the TEG answered HTTP 503"}}
    x = verdict(failed, o)
    assert x["verdict"] == "UNDECIDABLE"
    assert not any(m.startswith(("the refund leg", "the gateway frame's side")) for m in x["missing"]), x["missing"]


def test_a_fee_back_found_by_its_message_counts_only_from_the_fee_collector_of_the_teg_that_holds_it():
    # the route's event says its fees did not go back, and someone sends the payer the fees under the route's message
    stray = row("3e1d0c2b-5a4f-4b6e-8c7d-00000000f1b1", "did:theprotocol:sandbox-a.test:anyone", O, "0.009975",
                msg=FBMSG, t=5)
    o = origin(fee_back=False)
    o["rows"].append(stray)
    v = verdict(gateway(events=route_events(fee_tid=None)), o)
    assert v["verdict"] == "NOT_MADE_WHOLE" and v["returned"] == "0.990025" and v["shortfall"] == "0.009975", v
    assert any(n.startswith(f"the route's event says its fees did not go back to {O}") for n in v["notes"]), v["notes"]
    assert (f"the transfer {stray['transaction_id']} to {O} carries the route's fee-back message but was sent by "
            f"{stray['sender']}, not by the fee collector of the TEG that holds it: it is not counted") in v["notes"]
    # the same message from the fee collector the origin's TEG names is the fee-back the route's event says was paid
    own = "did:theprotocol:sandbox-a.test:fee-collector-op-a"
    o2 = origin(fee_back=False, fee_collector=own)
    o2["rows"].append({**stray, "sender": own})
    w = verdict(gateway(events=route_events(fee_tid="returned")), o2)
    assert w["verdict"] == "MADE_WHOLE" and w["returned"] == "1", w
    # where the TEG names its own fee collector, a payment from the default account is not its fee-back
    o3 = origin(fee_back=False, fee_collector=own)
    o3["rows"].append({**stray, "sender": FC})
    assert verdict(gateway(events=route_events(fee_tid="returned")), o3)["verdict"] == "UNDECIDABLE"
    # an id the route's event names stays the first key, whoever its TEG says collects its fees
    x = verdict(gateway(), origin(fee_collector=own))
    assert x["verdict"] == "MADE_WHOLE" and x["returned"] == "1", x


def test_an_open_parked_delivery_is_named_beside_the_refund_that_went_out():
    dl = {"route_id": RID, "origin_did": O, "parked_at_did": G, "phase": "refund_unknown", "status": "pending",
          "resolution_tx": None}
    v = verdict(gateway(dls=[dl], events=route_events(fee_tid=None)), origin(fee_back=False))
    assert v["verdict"] == "NOT_MADE_WHOLE" and v["principal_returned"] is True and v["missing"] == [], v
    assert (f"the parked delivery (pending, refund_unknown) is still open, though the refund {LEG} went out to {O}: "
            f"resolve it as returned by the refund {LEG}, since refunding it would return the payment a second time"
            ) in v["notes"], v["notes"]
    # with the fee-back too, the payer is whole and the open delivery is still named
    w = verdict(gateway(dls=[dl]), origin())
    assert w["verdict"] == "MADE_WHOLE" and any(n.startswith("the parked delivery (pending, refund_unknown) is still open")
                                                for n in w["notes"]), w
    # nothing went out: the parked delivery is what the verdict waits for
    g = gateway(dls=[dl], legs=[], memo_read={**READ, "found": 0}, events=route_events(fee_tid=None))
    g["rows"] = g["rows"][:1]
    x = verdict(g, origin(fee_back=False))
    assert x["verdict"] == "UNDECIDABLE"
    assert "a final state: the delivery is parked (pending, refund_unknown), nothing has come back yet" in x["missing"]
    assert not any(n.startswith("the parked delivery") for n in x["notes"]), x["notes"]


def test_a_read_that_reached_its_cap_keeps_the_verdict_undecidable_and_is_named():
    assert verdict(gateway(), origin())["verdict"] == "MADE_WHOLE"
    # the gateway's read under the route's memo: the TEG keeps the oldest, so a later leg may be past the cap
    v = verdict(gateway(memo_read={**READ, "truncated": True}), origin())
    assert v["verdict"] == "UNDECIDABLE", v
    assert ("alpha: the TEG's read under the route's refund memo reached its cap, so the latest transfers under it were "
            "not read") in v["missing"], v["missing"]
    # the origin's read by attached message (the fee-back's message is one of them)
    o = origin()
    o["reads"] = {**o["reads"], "messages_truncated": True}
    w = verdict(gateway(), o)
    assert w["verdict"] == "UNDECIDABLE"
    assert "op-a: the TEG's read by attached message reached its cap, so not every row was read" in w["missing"], w
    # the store's read by id
    g = gateway()
    g["reads"] = {**g["reads"], "store_truncated": True}
    x = verdict(g, origin())
    assert x["verdict"] == "UNDECIDABLE"
    assert "alpha: the store's read by id reached its cap, so not every event was read" in x["missing"], x["missing"]


def test_a_side_whose_registry_cannot_read_the_legs_found_by_id_is_named():
    said = "op-a: its registry does not read a route's legs by id, so the legs the other sides found were not read there"
    v = verdict(gateway(found=[ING, FB, LEG]), origin())               # the origin's side names no legs it found
    assert said in v["notes"], v["notes"]
    assert said not in verdict(gateway(found=[ING, FB, LEG]), origin(found=[]))["notes"]
    assert said not in verdict(gateway(), origin())["notes"]           # no side found a leg: nothing was left unread


# ── reading one side ─────────────────────────────────────────────────────────────────────────────────────────────────
class _Readers:
    frame = "alpha.test"

    def __init__(self, router=G, legs=(LEG_REC,), fail_memo=False, route_event_here=True, teg_said=None, memo_capped=False):
        self.router, self.legs, self.fail_memo, self.here = router, list(legs), fail_memo, route_event_here
        self.teg_said, self.memo_capped = dict(teg_said or {}), memo_capped
        self.memo_calls, self.row_calls = [], []

    def router_did(self):
        return self.router

    async def edges(self, ids=None, **_):
        evs = route_events()
        by = {"route_id": {RID: [evs[0]]}, "transaction_id": {ING: [evs[1]], LEG: [evs[2]]}} if self.here else {}
        return {"ids": {f: {"events": {k: v for k, v in by.get(f, {}).items() if k in vals}, "truncated": False}
                        for f, vals in (ids or {}).items()}}

    async def dead_letters(self, ids):
        return []

    async def saga_rows(self, ids):
        return []

    async def rows(self, transaction_ids=None, attached_messages=None):
        self.row_calls.append((sorted(transaction_ids or []), list(attached_messages or [])))
        return [x for x in gateway()["rows"] if x["transaction_id"] in (transaction_ids or [])]

    async def rows_read(self, transaction_ids=None, attached_messages=None):
        return await self.rows(transaction_ids, attached_messages), dict(self.teg_said)

    async def sent_with_memo(self, sender, since, until, memos):
        self.memo_calls.append((sender, since, until, list(memos)))
        if self.fail_memo:
            raise ReadFailed("TEG rows by memo: the TEG answered HTTP 503")
        legs = [t for t in self.legs if t["sender"] == sender and t["memo"] in memos]
        return legs, [x for x in gateway()["rows"] if x["transaction_id"] in {t["transfer_id"] for t in legs}], self.memo_capped


def test_the_gateway_finds_the_refund_leg_by_the_routes_memo_in_the_routes_own_window():
    rd = _Readers()
    s = asyncio.run(fv.read_side(rd, "route_id", RID))
    ((sender, since, until, memos),) = rd.memo_calls
    assert (sender, memos) == (G, [MEMO])
    # from the ingress's arrival at the router to the route's final event, with a margin each side
    assert since == T0 - fv.REFUND_BEFORE and until == T0 + timedelta(seconds=3) + fv.REFUND_AFTER, (since, until)
    assert s["refund_legs"] == [LEG_REC] and s["refund_leg_read"] == {**READ, "since": since.isoformat(),
                                                                       "until": until.isoformat()}
    assert {x["transaction_id"] for x in s["rows"]} == {ING, LEG}
    assert any(e["data"].get("transaction_id") == LEG for e in s["events"]), "the leg's ledger event, read by its id"
    assert s["found"] == sorted([ING, FB, LEG])
    assert rd.row_calls[0] == (sorted([ING, FB]), [FBMSG]), rd.row_calls
    assert s["reads"] == {"teg": "ok", "store": "ok", "registry": "ok"}


def test_only_the_routes_gateway_reads_by_the_memo():
    other = _Readers(router="did:theprotocol:router-beta")
    s = asyncio.run(fv.read_side(other, "route_id", RID))
    assert other.memo_calls == [] and s["refund_legs"] == [] and s["refund_leg_read"] is None
    none = _Readers(router="")
    assert asyncio.run(fv.read_side(none, "route_id", RID))["refund_leg_read"] is None and none.memo_calls == []


def test_a_frame_without_the_routes_event_reads_by_the_memo_once_the_ingress_is_seen_arriving_there():
    first = _Readers(route_event_here=False)
    s = asyncio.run(fv.read_side(first, "route_id", RID))
    assert first.memo_calls == [] and s["found"] == [] and s["rows"] == []      # nothing here names the route's legs
    again = _Readers(route_event_here=False)
    s2 = asyncio.run(fv.read_side(again, "route_id", RID, found_ids=[ING, FB]))
    assert again.row_calls[0][0] == sorted([ING, FB])
    ((_, since, until, _),) = again.memo_calls
    assert (since, until) == (T0 - fv.REFUND_BEFORE, T0 + fv.REFUND_AFTER)
    assert s2["refund_legs"] == [LEG_REC] and s2["found"] == [LEG]


def test_the_memo_window_is_at_most_two_days_and_ends_after_the_routes_last_time():
    class Late(_Readers):
        async def edges(self, ids=None, **_):
            got = await super().edges(ids=ids)
            for part in got["ids"].values():
                for evs in part["events"].values():
                    for e in evs:
                        if e["event_type"] == "FxRouteRefunded":
                            e["timestamp"] = (T0 + timedelta(days=3)).isoformat()
            return got

    rd = Late()
    asyncio.run(fv.read_side(rd, "route_id", RID))
    ((_, since, until, _),) = rd.memo_calls
    assert until == T0 + timedelta(days=3) + fv.REFUND_AFTER, until
    assert until - since == fv.REFUND_SPAN == timedelta(days=2), (since, until)


def test_a_memo_read_that_failed_is_named_and_claims_no_leg_absent():
    s = asyncio.run(fv.read_side(_Readers(fail_memo=True), "route_id", RID))
    assert s["reads"]["teg"].startswith("TEG rows by memo") and s["refund_legs"] == [] and s["refund_leg_read"] is None
    v = verdict({**s, "registry_key": "alpha"}, origin())
    assert v["verdict"] == "UNDECIDABLE"
    assert not any(m.startswith(("the refund leg", "the gateway frame's side")) for m in v["missing"]), v["missing"]


class _TegHttp:
    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    async def post(self, url, json=None, headers=None, timeout=None):
        self.calls.append((url, json, headers))
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return httpx.Response(a[0], json=a[1], request=httpx.Request("POST", url))


def test_the_reader_asks_the_tegs_rows_read_for_the_senders_transfers_under_the_memo(monkeypatch):
    from agentvault_registry.services.forensic_readers import FrameReaders

    class Teg:
        base_url, api_prefix = "http://teg", "/api/v1"

    monkeypatch.setenv("TEG_ADMIN_API_KEY", "teg-key")
    since, until = T0 - timedelta(minutes=10), T0 + timedelta(minutes=30)
    h = _TegHttp((200, {"rows": [{"transaction_id": LEG}], "sent": [LEG_REC], "sent_truncated": False}),
                 (200, {"rows": []}), (422, {"detail": "a window of at most 2 days"}), httpx.ConnectError("refused"))
    rd = FrameReaders(db=None, frame="alpha.test", teg=Teg(), store_url="https://store", store_key="k", http=h)
    sent, rows, capped = asyncio.run(rd.sent_with_memo(G, since, until, [MEMO]))
    assert sent == [LEG_REC] and rows == [{"transaction_id": LEG}] and capped is False
    url, body, headers = h.calls[0]
    assert url == "http://teg/api/v1/admin/forensics/rows" and headers == {"Authorization": "Bearer teg-key"}
    assert body == {"sent_with_memo": [{"sender": G, "since": since.isoformat(), "until": until.isoformat(),
                                        "memos": [MEMO]}]}, body
    for words in ("without the transfers it was asked for", "HTTP 422", "did not answer (ConnectError)"):
        with pytest.raises(ReadFailed, match=r"^TEG rows by memo: .*" + words.replace("(", r"\(").replace(")", r"\)")):
            asyncio.run(rd.sent_with_memo(G, since, until, [MEMO]))
    monkeypatch.setenv("FX_ROUTER_DID", f" {G} ")
    assert rd.router_did() == G
    monkeypatch.delenv("FX_ROUTER_DID")
    assert rd.router_did() == ""


def test_a_side_carries_what_its_teg_said_of_its_reads():
    plain = asyncio.run(fv.read_side(_Readers(), "route_id", RID))
    assert plain["fee_collector"] is None and plain["reads"] == {"teg": "ok", "store": "ok", "registry": "ok"}
    assert "truncated" not in plain["refund_leg_read"]
    own = "did:theprotocol:sandbox-a.test:fee-collector"
    s = asyncio.run(fv.read_side(_Readers(teg_said={"fee_collector": own, "messages_truncated": True}, memo_capped=True),
                                 "route_id", RID))
    assert s["fee_collector"] == own and s["reads"]["messages_truncated"] is True, s["reads"]
    assert s["refund_leg_read"]["truncated"] is True and s["refund_legs"] == [LEG_REC]


def test_the_reader_passes_the_tegs_caps_and_its_fee_collector_on(monkeypatch):
    from agentvault_registry.services.forensic_readers import FrameReaders

    class Teg:
        base_url, api_prefix = "http://teg", "/api/v1"

    monkeypatch.setenv("TEG_ADMIN_API_KEY", "teg-key")
    h = _TegHttp((200, {"rows": [{"transaction_id": FB}], "fee_collector": " fc-op-a ", "messages_truncated": True}),
                 (200, {"rows": []}),
                 (200, {"rows": [], "sent": [LEG_REC], "sent_truncated": True}))
    rd = FrameReaders(db=None, frame="alpha.test", teg=Teg(), store_url="https://store", store_key="k", http=h)
    rows, said = asyncio.run(rd.rows_read(transaction_ids=[FB], attached_messages=[FBMSG]))
    assert rows == [{"transaction_id": FB}] and said == {"fee_collector": "fc-op-a", "messages_truncated": True}, said
    assert asyncio.run(rd.rows_read(transaction_ids=[ING]))[1] == {"fee_collector": None, "messages_truncated": False}
    since, until = T0 - timedelta(minutes=10), T0 + timedelta(minutes=30)
    assert asyncio.run(rd.sent_with_memo(G, since, until, [MEMO]))[2] is True


def test_found_ids_are_read_by_exact_id_and_on_a_route_only():
    rd = _Readers()
    asyncio.run(fv.read_side(rd, "route_id", RID,
                             found_ids=["x" * 37, " ", "", LEG, LEG] + [f"5a6b7c8d-{i:04d}" for i in range(30)]))
    ids = rd.row_calls[0][0]
    assert LEG in ids and "x" * 37 not in ids and "" not in ids
    assert len(set(ids) - {ING, FB}) == fv.FOUND_IDS_MAX, ids
    t = _Readers()
    s = asyncio.run(fv.read_side(t, "transaction_id", ING, found_ids=[LEG]))
    assert t.row_calls == [([ING], [])] and t.memo_calls == [] and "found" not in s and "refund_legs" not in s


# ── the request ──────────────────────────────────────────────────────────────────────────────────────────────────────
class _Db:
    def __init__(self, log):
        self.log, self.added = log, []

    def add(self, row_):
        self.log.append("add")
        self.added.append(row_)

    async def commit(self):
        self.log.append("commit")

    async def rollback(self):
        self.log.append("rollback")


class _Admin:
    id = 42


def _request():
    return Request({"type": "http", "method": "POST", "path": "/", "query_string": b"", "client": ("198.51.100.7", 1),
                    "headers": [(b"user-agent", b"forensics-test")]})


@pytest.fixture
def made_whole(monkeypatch):
    log, seen = [], {}

    class Readers:
        frame = "alpha.test"

        def __init__(self, db):
            log.append("readers")

    async def read_side(readers, kind, anchor, **kw):
        seen["kw"] = kw
        log.append("side")
        return {"frame": "alpha.test", "rows": [], "events": [], "dead_letters": [], "sagas": [],
                "reads": {"teg": "ok", "store": "ok"}, **({"found": [LEG]} if kind == "route_id" else {})}

    def combine(sides, kind, anchor, local=None, **_):
        return {"verdict": "UNDECIDABLE"}

    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", "alpha.test")
    monkeypatch.setattr(r, "FrameReaders", Readers)
    monkeypatch.setattr(r, "own_registry_key", lambda: "alpha")
    monkeypatch.setattr(r.fv, "read_side", read_side)
    monkeypatch.setattr(r.fv, "combine", combine)
    return log, seen


def test_found_ids_reach_the_routes_side_and_its_record_and_the_verdict_names_what_this_side_found(made_whole):
    log, seen = made_whole
    db = _Db(log)
    body = r.MadeWholeRequest(reason="a refund case", anchor=RID, kind="route_id", found_ids=[ING, LEG, ING])
    out = asyncio.run(r.forensic_made_whole(body, _request(), db=db, admin=_Admin()))
    assert log[:4] == ["add", "commit", "readers", "side"] and seen["kw"] == {"found_ids": [ING, LEG]}
    assert json.loads(db.added[0].details)["found_ids"] == [ING, LEG]
    assert out["found"] == [LEG] and out["verdict"] == "UNDECIDABLE"
    log.clear()
    plain = asyncio.run(r.forensic_made_whole(r.MadeWholeRequest(reason="a refund case", anchor=RID, kind="route_id"),
                                              _request(), db=_Db(log), admin=_Admin()))
    assert seen["kw"] == {} and plain["found"] == [LEG]
    tx = asyncio.run(r.forensic_made_whole(r.MadeWholeRequest(reason="a refund case", anchor="tx-1"), _request(),
                                           db=_Db(log), admin=_Admin()))
    assert "found" not in tx


def test_found_ids_with_another_kind_are_refused_before_anything_is_recorded(made_whole):
    log, _ = made_whole
    body = r.MadeWholeRequest(reason="a refund case", anchor="tx-1", kind="transaction_id", found_ids=[LEG])
    with pytest.raises(HTTPException) as e:
        asyncio.run(r.forensic_made_whole(body, _request(), db=_Db(log), admin=_Admin()))
    assert e.value.status_code == 422 and "route_id" in e.value.detail and log == []


@pytest.mark.parametrize("ids", [["a b"], [""], ["x" * 37], [" " + LEG], [f"id-{i}" for i in range(21)], [7]])
def test_a_found_id_is_shaped_as_a_transaction_id(ids):
    with pytest.raises(ValidationError):
        r.MadeWholeRequest(reason="a refund case", anchor=RID, kind="route_id", found_ids=ids)


# ── the tool ─────────────────────────────────────────────────────────────────────────────────────────────────────────
ADM = MCPAuthContext(auth_type="developer", developer_id=1, is_admin=True, raw_token="admin-jwt")


class _Client:
    def __init__(self, calls):
        self.calls = calls

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, url, json=None, headers=None):
        self.calls.append((url, json))
        return httpx.Response(200, json={"side": {}}, request=httpx.Request("POST", url))


def test_the_tool_passes_found_ids_on_a_route_only(monkeypatch):
    calls = []
    monkeypatch.setattr(T, "mcp_http_client", lambda timeout=None: _Client(calls))
    asyncio.run(T.admin_forensic_made_whole(ADM, reason="a refund case", anchor=RID, kind="route_id", side_only=True,
                                            found_ids=[ING, LEG]))
    assert calls[0][0].endswith("/api/v1/admin/forensics/made-whole")
    assert calls[0][1]["found_ids"] == [ING, LEG] and calls[0][1]["side_only"] is True
    asyncio.run(T.admin_forensic_made_whole(ADM, reason="a refund case", anchor=RID, kind="route_id"))
    assert "found_ids" not in calls[1][1]
    out = asyncio.run(T.admin_forensic_made_whole(ADM, reason="a refund case", anchor="tx-1", found_ids=[LEG]))
    assert "found_ids are a route's legs" in out["error"] and len(calls) == 2
    schema = next(t for t in T.FORENSICS_ADMIN_TOOL_SCHEMAS if t["name"] == "theprotocol_adminForensicMadeWhole")
    spec = schema["inputSchema"]["properties"]["found_ids"]
    assert (spec["type"], spec["maxItems"], spec["items"]["maxLength"]) == ("array", fv.FOUND_IDS_MAX, fv.FOUND_ID_MAX_LEN)
    assert argument_problems(schema["inputSchema"], {"reason": "a refund case", "anchor": RID, "found_ids": [LEG]}) == []
