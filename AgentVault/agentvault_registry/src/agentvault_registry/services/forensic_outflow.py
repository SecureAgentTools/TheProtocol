"""V0683 83-TR: follow money from one transaction onward, on this frame, and hand a cross-frame hop to the next frame.

The seed is a transaction id, a cross-frame transfer id, a swap id or a route id. The walk goes breadth-first from the
account that received it: at each account, services/forensic_flow says how much of what arrived left with each later
payment (proportional, the walk's rule) and how much a hold could still ask there (lowest balance, the hold's rule).
Every account any rule reaches is shown; an edge B reaches and A does not is marked "reached by mixing".

Where the money goes next:
  the fee collector, the treasury   sinks: the walk stops, labelled
  the FX reserve                    followed by the lock leg's key to its swap; the far frame's credit is a stub
  the exchange escrow               followed through the trades the payer bought with, to each seller
  a cross-frame send                a stub (2pc, or the route it belongs to when its ledger event names one)
  an FX route                       followed by its hops (the swap, the egress, a parked dead letter, a refund)
  any other account                 a child, walked on

A stub names what the next frame needs to continue (path, id, the receiver, what was sent, the followed amounts) as a
`carry`. The console sends it to the next frame's registry with that frame's own admin session; that registry re-reads
its own side (its TEG and its store), classifies the crossing (services/forensic_seam), and walks on from the arrival
only when the crossing is matched. A carry names ids and the sending side's facts; the receiving side never takes an
amount from it beyond what its own ledger credited.

Caps (each one shown where it cut the walk, never silent): hops (at most 6), children per account (25), nodes (500), a
dust floor, the horizon (default 7 days, at most 31) and a deadline. A truncated read is named on the node. A read that
failed is never read as absent: it is named "not measured", with its reason, on the node it cuts, or on the answer when
nothing could be read. Nothing here writes: the readers only read.
"""
from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, localcontext
from typing import Any, Dict, List, Optional, Tuple

from ..core import ledger_names
from .forensic_flow import CTX, MATCH_WINDOW, ZERO, account_flow, amt, dec, ts
from .forensic_seam import classify_2pc, classify_fx, classify_saga, fx_keys
from .fx_leg_keys import leg_key

# a ledger payment, under every name it may be stored under (the old, the new, the legacy spellings)
_TRANSFER = ledger_names.names_of("TokensTransferred")

FEE_COLLECTOR = "teg:system:fee_collector"
TREASURY = "did:theprotocol:teg_system_treasury"
FX_RESERVE = "did:theprotocol:teg_system_fx_reserve"
EXCHANGE_ESCROW = "teg:system:exchange_escrow"
SINKS = {FEE_COLLECTOR: "the fee collector", TREASURY: "the treasury"}

MAX_HOPS, DEFAULT_HOPS = 6, 4
MAX_FANOUT = 25
MAX_NODES = 500
MAX_HORIZON_DAYS, DEFAULT_HORIZON_DAYS = 31, 7
DEFAULT_FLOOR = Decimal("0.01")
DEADLINE_S = 25.0
OUTFLOW_LIMIT, JOURNAL_LIMIT = 200, 2000
_BATCH = 50
_ROUTE_MEMO = re.compile(r"fxroute:([0-9a-fA-F-]{36}):(ingress|dead-letter-refund|egress|refund)")
_DID_FRAME = re.compile(r"^did:theprotocol:([a-z0-9.-]+\.[a-z]{2,}):")


@dataclass
class Params:
    hops: int = DEFAULT_HOPS
    horizon: timedelta = timedelta(days=DEFAULT_HORIZON_DAYS)
    floor: Decimal = DEFAULT_FLOOR
    deadline_s: float = DEADLINE_S


@dataclass
class _Account:
    node: Dict[str, Any]
    did: str
    t_in: datetime
    b: Decimal
    a: Decimal
    arrival_ref: Optional[str] = None
    arrival_amount: Optional[Decimal] = None
    route: Optional[Dict[str, Any]] = None


def _frame_of(did: str) -> Optional[str]:
    m = _DID_FRAME.match(did or "")
    return m.group(1) if m else None


def _lite(row: Dict[str, Any]) -> Dict[str, Any]:
    keep = ("transaction_id", "sender", "receiver", "amount", "fee", "status", "type", "at", "attached_message")
    return {k: row.get(k) for k in keep}


class Walk:
    def __init__(self, readers: Any, params: Params, *, now: Optional[datetime] = None):
        self.r = readers
        self.p = params
        self.now = now or datetime.now(timezone.utc)
        self.started = time.monotonic()
        self.nodes: List[Dict[str, Any]] = []
        self.caps: List[str] = []
        self.reads: List[Dict[str, Any]] = []
        self.end = self.now
        self.seed: Dict[str, Any] = {}
        self.unread = False
        self.store_unread: Dict[str, str] = {}      # a payment's transaction id -> why the store's read of it failed
        self.party_unread: Dict[str, str] = {}      # an account -> why the store's read of its events failed

    # ── nodes ──────────────────────────────────────────────────────────────────────────────────────────────────────────
    def _node(self, parent: Optional[Dict[str, Any]], kind: str, did: Optional[str], *, b: Decimal = ZERO,
              a: Decimal = ZERO, edge: Optional[Dict[str, Any]] = None, labels: Optional[List[str]] = None,
              **extra: Any) -> Dict[str, Any]:
        n = {"id": f"n{len(self.nodes)}", "parent": parent["id"] if parent else None,
             "depth": (parent["depth"] + 1) if parent else 0, "frame": self.r.frame, "did": did, "kind": kind,
             "edge": edge, "taint": {"b": amt(b), "a": amt(a)}, "mixing": bool(a == 0 and b > 0),
             "labels": list(labels or []), **extra}
        self.nodes.append(n)
        return n

    def _spill(self, parent: Dict[str, Any], count: int, what: str, *, b: Decimal = ZERO, a: Decimal = ZERO) -> None:
        """Past the node cap, the rest of one account's leaves of a kind is one leaf: their sum, and how many."""
        self._node(parent, "leaf", None, b=b, a=a, labels=["cap: nodes", f"{count} more {what}, summed here, not shown one by one"])
        self.caps.append("nodes")

    def _late(self) -> bool:
        return time.monotonic() - self.started > self.p.deadline_s

    def _edge(self, row: Dict[str, Any], *, via: str, tied_by: Optional[str] = None,
              in_store: Optional[bool] = None) -> Dict[str, Any]:
        e = {**_lite(row), "via": via}
        if tied_by:
            e["tied_by"] = tied_by
        if in_store is not None:
            e["source"] = "teg+store" if in_store else "teg"
        return e

    # ── reads, batched ─────────────────────────────────────────────────────────────────────────────────────────────────
    async def _batched(self, fn, items: List[Any], size: int = _BATCH) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        for i in range(0, len(items), size):
            out.update(await fn(items[i:i + size]))
        return out

    async def _read_rows(self, **kw: Any) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        """The TEG's rows by id or leg key, and why the read failed (None when it was read). A failed read is recorded
        and named where it cuts the walk, never read as absent."""
        try:
            return await self.r.rows(**kw), None
        except Exception as e:  # noqa: BLE001
            why = str(e)[:200]
            self.reads.append({"read": "TEG rows", "error": why})
            self.unread = True
            return [], why

    async def _rows(self, **kw: Any) -> List[Dict[str, Any]]:
        return (await self._read_rows(**kw))[0]

    async def _store_by_txid(self, txids: List[str]) -> Dict[str, List[Dict[str, Any]]]:
        by: Dict[str, List[Dict[str, Any]]] = {}
        for i in range(0, len(txids), 100):
            got = await self.r.edges(ids={"transaction_id": txids[i:i + 100]})
            part = (got.get("ids") or {}).get("transaction_id") or {}
            if "error" in part:
                self.reads.append({"read": "store transaction ids", "error": part["error"]})
                for t in txids[i:i + 100]:
                    self.store_unread[t] = str(part["error"])[:200]
                continue
            for k, v in (part.get("events") or {}).items():
                by.setdefault(k, []).extend(v)
        return by

    async def _read_store_ids(self, field_: str, ids: List[str]) -> Tuple[Dict[str, List[Dict[str, Any]]], Optional[str]]:
        """The store's events by one id field, and why the read failed (None when it was read)."""
        got = await self.r.edges(ids={field_: ids})
        part = (got.get("ids") or {}).get(field_) or {}
        if "error" in part:
            self.reads.append({"read": f"store {field_}", "error": part["error"]})
            return {}, str(part["error"])[:200]
        return part.get("events") or {}, None

    async def _store_ids(self, field_: str, ids: List[str]) -> Dict[str, List[Dict[str, Any]]]:
        return (await self._read_store_ids(field_, ids))[0]

    # ── seeds ──────────────────────────────────────────────────────────────────────────────────────────────────────────
    async def from_seed(self, kind: str, anchor: str) -> Dict[str, Any]:
        self.seed = {"kind": kind, "id": anchor}
        if kind == "route_id":
            return await self._seed_route(anchor)
        if kind == "swap_id":
            return await self._seed_swap(anchor)
        rows, err = await self._read_rows(transaction_ids=[anchor])
        row = next((x for x in rows if x.get("transaction_id") == anchor), None)
        if row is None:
            if kind == "transfer_id":
                return await self._seed_saga(anchor, teg_error=err)
            if err:
                return self._result(error=f"not measured: the TEG's read of {anchor} failed ({err})")
            return self._result(error=f"no transaction {anchor} on this frame's TEG")
        t0 = ts(row["at"])
        self.end = min(self.now, t0 + self.p.horizon)
        self.seed.update({"amount": row.get("amount"), "at": row.get("at")})
        if row.get("type") == "cross_teg_receive":
            # the arrival of a cross-frame transfer: the walk starts at its receiver on this frame
            root = self._node(None, "origin", row.get("sender"), labels=["sent from another frame"])
            acc = self._node(root, "account", row.get("receiver"), b=dec(row["amount"]), a=dec(row["amount"]),
                             edge=self._edge(row, via="2pc"))
            await self._run([_Account(acc, row["receiver"], t0, dec(row["amount"]), dec(row["amount"]),
                                      arrival_ref=anchor, arrival_amount=dec(row["amount"]))])
            return self._result()
        root = self._node(None, "origin", row.get("sender"), labels=["seed sender"])
        flow_like = _SeedOut(row)
        level = await self._children(root, [flow_like], store_by_txid=await self._store_by_txid([anchor]),
                                     party_events=await self._party_events([(row["sender"], t0 - MATCH_WINDOW)]))
        await self._run(level)
        return self._result()

    async def _seed_saga(self, transfer_id: str, teg_error: Optional[str] = None) -> Dict[str, Any]:
        got, err = await self._read_store_ids("transfer_id", [transfer_id])
        evs = got.get(transfer_id) or []
        init = next((e for e in evs if e["event_type"] == "CrossFrameTransferInitiated"), None)
        settled = next((e for e in evs if e["event_type"] == "CrossFrameTransferSettled"), None)
        if init is None and settled is None:
            why = "; ".join(x for x in (teg_error and f"the TEG's read of it failed ({teg_error})",
                                        err and f"the ledger's read of it failed ({err})") if x)
            if why:
                return self._result(error=f"not measured: {transfer_id}: {why}")
            return self._result(error=f"no transaction, transfer or saga {transfer_id} on this frame")
        ev = init or settled
        d = ev.get("data") or {}
        t0 = ts(ev["timestamp"])
        self.end = min(self.now, t0 + self.p.horizon)
        amount = dec(d.get("amount"))
        self.seed.update({"amount": amt(amount), "at": ev["timestamp"]})
        sender, receiver = d.get("sender_did") or d.get("from"), d.get("receiver_did") or d.get("to")
        root = self._node(None, "origin", sender, labels=["seed sender"])
        if init is not None:
            self._stub(root, "saga", transfer_id, receiver, d.get("target_frame"), amount, amount, amount,
                       {"initiated": {**d, "at": ev["timestamp"]}})
            return self._result()
        acc = self._node(root, "account", receiver, b=amount, a=amount,
                         edge={"transaction_id": transfer_id, "via": "saga", "amount": amt(amount), "at": ev["timestamp"],
                               "source": "store"})
        await self._run([_Account(acc, receiver, t0, amount, amount, arrival_amount=amount)])
        return self._result()

    async def _seed_swap(self, swap_id: str) -> Dict[str, Any]:
        got, err = await self._read_store_ids("swap_id", [swap_id])
        evs = got.get(swap_id) or []
        s_ev = next((e for e in evs if e["event_type"] in ("FxSwapSettled", "FxSwapRefunded")), None)
        if s_ev is None:
            if err:
                return self._result(error=f"not measured: the ledger's read of swap {swap_id} failed ({err})")
            return self._result(error=f"no swap {swap_id} in this frame's ledger")
        s = s_ev.get("data") or {}
        t0 = ts(s_ev["timestamp"])
        self.end = min(self.now, t0 + self.p.horizon)
        self.seed.update({"amount": s.get("amount_in"), "at": s_ev["timestamp"]})
        root = self._node(None, "origin", s.get("from"), labels=["seed sender"])
        a_in = dec(s.get("amount_in"))
        await self._swap(root, swap_id, s_ev, a_in, a_in, route=None)
        return self._result()

    async def _seed_route(self, route_id: str) -> Dict[str, Any]:
        got, err = await self._read_store_ids("route_id", [route_id])
        evs = got.get(route_id) or []
        r_ev = next((e for e in reversed(evs) if e["event_type"].startswith("FxRoute")), None)
        if r_ev is None:
            if err:
                return self._result(error=f"not measured: the ledger's read of route {route_id} failed ({err})")
            return self._result(error=f"no route {route_id} in this frame's ledger")
        d = r_ev.get("data") or {}
        t0 = ts(r_ev["timestamp"])
        self.end = min(self.now, t0 + self.p.horizon)
        a_in = dec(d.get("amount_in"))
        self.seed.update({"amount": amt(a_in), "at": r_ev["timestamp"]})
        root = self._node(None, "origin", d.get("from"), labels=["seed sender"])
        await self._route(root, route_id, r_ev, a_in, a_in)
        return self._result()

    # ── a continuation from another frame ──────────────────────────────────────────────────────────────────────────────
    async def from_carry(self, carry: Dict[str, Any]) -> Dict[str, Any]:
        path, ident = carry.get("path"), str(carry.get("id") or "")
        self.seed = {"kind": "carry", "path": path, "id": ident, "from_frame": carry.get("from_frame")}
        self.end = min(self.now, ts(carry.get("horizon_end")) or self.now)
        b_in, a_in = dec(carry.get("b")), dec(carry.get("a"))
        root = self._node(None, "border", carry.get("from_did"), labels=[f"from {carry.get('from_frame') or 'another frame'}"])
        if path == "2pc":
            rows, err = await self._read_rows(transaction_ids=[ident])
            if err:
                return self._crossing_unread(path, "the TEG's read of the crossing failed", err)
            recv = [x for x in rows if x.get("type") == "cross_teg_receive"]
            seam = classify_2pc(carry.get("send"), recv, now=self.now)
            if not recv:
                return self._result(found=False, seam=seam)
            r0 = recv[0]
            credited = dec(r0.get("amount"))
            return await self._arrive(root, seam, r0.get("receiver"), ts(r0.get("at")), credited, b_in, a_in,
                                      dec(carry.get("sent")), edge=self._edge(r0, via="2pc"), ref=ident)
        if path == "fx":
            k = fx_keys(ident)
            rows, err = await self._read_rows(attached_messages=[f"fxref:{k['leg2-credit']}", f"fxref:{k['leg2-fee']}"])
            if err:
                return self._crossing_unread(path, "the TEG's read of the crossing failed", err)
            credits = [x for x in rows if x.get("attached_message") == f"fxref:{k['leg2-credit']}"]
            fees = [x for x in rows if x.get("attached_message") == f"fxref:{k['leg2-fee']}"]
            seam = classify_fx(carry.get("settled"), carry.get("lock"), credits, fees,
                               [carry["refund"]] if carry.get("refund") else [], now=self.now)
            if not credits:
                return self._result(found=False, seam=seam)
            c0 = credits[0]
            return await self._arrive(root, seam, c0.get("receiver"), ts(c0.get("at")), dec(c0.get("amount")), b_in, a_in,
                                      dec((carry.get("settled") or {}).get("amount_in")), edge=self._edge(c0, via="fx"),
                                      ref=k["leg2-credit"], route=carry.get("route"))
        if path == "saga":
            got, err = await self._read_store_ids("transfer_id", [ident])
            if err:
                return self._crossing_unread(path, "the ledger's read of the crossing failed", err)
            evs = got.get(ident) or []
            settled = [{**(e.get("data") or {}), "at": e["timestamp"]} for e in evs if e["event_type"] == "CrossFrameTransferSettled"]
            reversed_ = [{**(e.get("data") or {}), "at": e["timestamp"]} for e in evs if e["event_type"] == "CrossFrameTransferReversed"]
            seam = classify_saga(carry.get("initiated"), settled, [], reversed_, now=self.now)
            if not settled:
                return self._result(found=False, seam=seam)
            s0 = settled[0]
            credited = dec(s0.get("amount"))
            return await self._arrive(root, seam, s0.get("receiver_did") or s0.get("to"), ts(s0.get("at")), credited, b_in,
                                      a_in, dec(carry.get("sent")), edge={"transaction_id": ident, "via": "saga",
                                                                          "amount": amt(credited), "at": s0.get("at"),
                                                                          "source": "store"})
        return self._result(error=f"unknown path {path!r}")

    def _crossing_unread(self, path: str, what: str, why: str) -> Dict[str, Any]:
        """A crossing whose receiving side could not be read: not measured, never "not found" or late."""
        return self._result(found=None, seam={"path": path, "class": "not_measured", "reason": "read_failed"},
                            error=f"not measured: {what} ({why})")

    async def _arrive(self, root, seam, did, at, credited, b_in, a_in, sent, *, edge, ref=None, route=None):
        border = {"seam": seam, "border": True, "peer_asserted": ["the sending side's facts came with the carry"]}
        if seam["class"] != "matched":
            self._node(root, "seam", did, b=ZERO, a=ZERO, edge=edge, labels=[f"seam: {seam['class']}", "walk stops: "
                       "the two sides of this move do not match; a quarantine notice belongs here"], **border)
            return self._result(found=True, seam=seam)
        with localcontext(CTX):
            ratio = credited / sent if sent > 0 else ZERO
            b, a = min(b_in * ratio, credited), min(a_in * ratio, credited)
        acc = self._node(root, "account", did, b=b, a=a, edge=edge, **border)
        await self._run([_Account(acc, did, at, b, a, arrival_ref=ref, arrival_amount=credited, route=route)])
        return self._result(found=True, seam=seam)

    # ── the breadth-first walk ─────────────────────────────────────────────────────────────────────────────────────────
    async def _party_events(self, parties: List[tuple]) -> Dict[str, List[Dict[str, Any]]]:
        out: Dict[str, List[Dict[str, Any]]] = {}
        for i in range(0, len(parties), _BATCH):
            chunk = parties[i:i + _BATCH]
            got = await self.r.edges(senders=[{"did": d, "since": t.isoformat(), "until": self.end.isoformat()}
                                              for d, t in chunk])
            for p in got.get("senders") or []:
                if "error" in p:
                    self.reads.append({"read": "store senders", "did": p.get("did"), "error": p["error"]})
                    self.party_unread[str(p.get("did"))] = str(p["error"])[:200]
                    continue
                if p.get("truncated"):
                    self.reads.append({"read": "store senders", "did": p.get("did"), "truncated": True})
                out.setdefault(p["did"], []).extend(p.get("events") or [])
        return out

    async def _run(self, frontier: List[_Account]) -> None:
        """Walk level by level; an account reached by `hops` payments is shown and not followed further."""
        while frontier:
            if self._late():
                for x in frontier:
                    x.node["labels"].append("cap: deadline (not followed further)")
                self.caps.append("deadline")
                return
            go = [x for x in frontier if x.node["depth"] < self.p.hops]
            for x in frontier:
                if x.node["depth"] >= self.p.hops:
                    x.node["labels"].append("cap: hops (not followed further)")
                    self.caps.append("hops")
            if not go:
                return
            frontier = await self._level(go)

    async def _level(self, frontier: List[_Account]) -> List[_Account]:
        routed = [x for x in frontier if x.route]
        plain = [x for x in frontier if not x.route]
        nxt: List[_Account] = []
        for x in routed:
            nxt.extend(await self._route_tail(x))
        if not plain:
            return nxt
        accounts = [{"agent_id": x.did, "since": (x.t_in - MATCH_WINDOW).isoformat(), "until": self.end.isoformat()}
                    for x in plain]
        # one account may appear twice on a level (two arrivals): its reads are keyed by account and window start
        outflows, journals = await asyncio.gather(self._batched(self.r.outflows, accounts),
                                                  self._batched(self.r.journal, accounts))
        party = await self._party_events([(x.did, x.t_in - MATCH_WINDOW) for x in plain])
        flows: List[tuple] = []
        txids: List[str] = []
        for x in plain:
            key = (x.did, (x.t_in - MATCH_WINDOW).isoformat())
            o, j = outflows.get(key) or outflows.get(x.did) or {}, journals.get(key) or journals.get(x.did) or {}
            for what, got in (("outflows", o), ("journal", j)):
                if "error" in got:
                    x.node["labels"].append(f"not measured: the TEG's {what} read failed ({got['error']})")
                elif got.get("truncated"):
                    x.node["labels"].append(f"cap: {what} rows")
            if "error" in o or "error" in j:
                continue
            flow = account_flow(j.get("rows") or [], o.get("rows") or [], x.t_in, x.b, x.a, arrival_ref=x.arrival_ref,
                                arrival_amount=x.arrival_amount,
                                opening=dec((j.get("opening") or {}).get("liquid")) if j.get("opening") else None)
            flows.append((x, flow, o.get("rows") or []))
            txids.extend(out.row["transaction_id"] for out in flow.outs)
        store_by_txid = await self._store_by_txid(sorted(set(txids))) if txids else {}
        for x, flow, rows in flows:
            n = x.node
            n["held"] = {"b": amt(flow.held_b), "a": amt(flow.held_a)}
            n["lowest_balance"], n["balance_end"] = amt(flow.lowest), amt(flow.balance_end)
            n["labels"].extend(flow.notes)
            rest = []
            for u in flow.unattributed:
                if len(self.nodes) >= MAX_NODES:          # a leaf is a node too: past the cap the rest is summed
                    rest.append(u)
                    continue
                self._node(n, "leaf", None, b=dec(u["b"]), a=dec(u["a"]),
                           edge={"via": "debit", "at": u["at"], "amount": u["amount"], "entry_type": u["entry_type"],
                                 "entry_ref": u["entry_ref"]},
                           labels=["left the account with no transaction row read (a lock, a slash, an escrow move)"])
            if rest:
                with localcontext(CTX):
                    self._spill(n, len(rest), "debits with no transaction row read", b=sum((dec(u["b"]) for u in rest), ZERO),
                                a=sum((dec(u["a"]) for u in rest), ZERO))
            self._store_only(n, x, rows, party.get(x.did) or [])
            nxt.extend(await self._children(n, flow.outs, store_by_txid=store_by_txid, party_events=party))
        return nxt

    def _store_only(self, n, x: _Account, teg_rows, events) -> None:
        """Ledger payments by this account that its TEG does not hold: shown, never followed."""
        known = {r.get("transaction_id") for r in teg_rows}
        rest = 0
        for e in events:
            d = e.get("data") or {}
            if e.get("event_type") not in _TRANSFER or ts(e.get("timestamp")) < x.t_in:
                continue
            tid = d.get("transaction_id")
            if tid and tid not in known:
                if len(self.nodes) >= MAX_NODES:
                    rest += 1
                    continue
                self._node(n, "leaf", d.get("to"), edge={"transaction_id": tid, "via": "transfer", "amount": d.get("amount"),
                                                         "at": e.get("timestamp"), "source": "store-only"},
                           labels=["store only: the ledger holds this payment, this frame's TEG does not (shown, not followed)"])
        if rest:
            self._spill(n, rest, "store-only payments")

    async def _children(self, n, outs, *, store_by_txid, party_events) -> List[_Account]:
        nxt: List[_Account] = []
        fees_b, fees_a = ZERO, ZERO
        below: List[Any] = []
        ranked = sorted(outs, key=lambda o: o.b, reverse=True)
        for i, o in enumerate(ranked):
            fees_b += o.fee_b
            fees_a += o.fee_a
            if o.b < self.p.floor:
                below.append(o)
                continue
            if i >= MAX_FANOUT or len(self.nodes) >= MAX_NODES:
                rest = [x for x in ranked[i:] if x.b >= self.p.floor]
                with localcontext(CTX):
                    tot_b, tot_a = sum((x.b for x in rest), ZERO), sum((x.a for x in rest), ZERO)
                cap = "cap: children per account" if i >= MAX_FANOUT else "cap: nodes"
                self._node(n, "leaf", None, b=tot_b, a=tot_a, labels=[cap, f"{len(rest)} more payments not followed"])
                self.caps.append(cap[5:])
                for x in ranked[i:]:
                    if x.b < self.p.floor:
                        below.append(x)
                break
            nxt.extend(await self._child(n, o, store_by_txid, party_events))
        if fees_b > 0 or fees_a > 0:
            self._node(n, "sink", FEE_COLLECTOR, b=fees_b, a=fees_a, labels=["sink: fees paid on these payments"])
        if below:
            with localcontext(CTX):
                self._node(n, "leaf", None, b=sum((x.b for x in below), ZERO), a=sum((x.a for x in below), ZERO),
                           labels=[f"below the floor: {len(below)} payments under {amt(self.p.floor)} not followed"])
        return nxt

    async def _child(self, n, o, store_by_txid, party_events) -> List[_Account]:
        row = o.row
        tid, rcv, typ = row.get("transaction_id"), row.get("receiver"), row.get("type") or ""
        evs = store_by_txid.get(tid) or []
        unread = self.store_unread.get(tid)
        edge = self._edge(row, via="transfer", tied_by=o.tied_by,
                          in_store=None if unread else (bool(evs) if store_by_txid is not None else None))
        if unread:
            labels = [f"not measured: the ledger's read of this payment failed ({unread})"]
        else:
            labels = [] if evs else ["TEG only: no ledger event for this payment"]
        if rcv in SINKS:
            self._node(n, "sink", rcv, b=o.b, a=o.a, edge=edge, labels=[f"sink: {SINKS[rcv]}"])
            return []
        if rcv == FX_RESERVE or typ.startswith("fx_"):
            return await self._from_lock(n, o, edge, party_events.get(row.get("sender")) or [])
        if rcv == EXCHANGE_ESCROW:
            return await self._exchange(n, o, edge)
        if typ == "cross_teg_send":
            memo = " ".join(str((e.get("data") or {}).get("memo") or "") for e in evs)
            m = _ROUTE_MEMO.search(memo)
            if m and m.group(2) == "ingress":
                got, err = await self._read_store_ids("route_id", [m.group(1)])
                rev = got.get(m.group(1)) or []
                r_ev = next((e for e in reversed(rev) if e["event_type"].startswith("FxRoute")), None)
                gw = self._node(n, "gateway", rcv, b=o.b, a=o.a, edge={**edge, "via": "route ingress"},
                                labels=labels + [f"route {m.group(1)}"])
                if r_ev is None:
                    gw["labels"].append(f"not measured: the ledger's read of the route failed ({err})" if err else
                                        "not measured: the route's ledger events were not read")
                    return []
                return await self._route(gw, m.group(1), r_ev, o.b, o.a, entered=True)
            target = None
            for e in evs:
                d = e.get("data") or {}
                target = target or d.get("target_frame") or d.get("target_teg")
            self._stub(n, "2pc", tid, rcv, target or _frame_of(rcv), dec(row.get("amount")), o.b, o.a,
                       {"send": _lite(row)}, edge=edge, labels=labels)
            return []
        child = self._node(n, "account", rcv, b=o.b, a=o.a, edge=edge, labels=labels)
        if self._ancestor_has(child, rcv):
            child["labels"].append("cycle: this account is already on the path")
        return [_Account(child, rcv, ts(row["at"]), o.b, o.a, arrival_amount=dec(row.get("amount")))]

    def _ancestor_has(self, node, did) -> bool:
        by_id = {x["id"]: x for x in self.nodes}
        p = by_id.get(node["parent"])
        while p is not None:
            if p.get("did") == did:
                return True
            p = by_id.get(p["parent"])
        return False

    def _stub(self, n, path, ident, to_did, to_frame, sent, b, a, facts, *, edge=None, labels=None, unit=None,
              arrives=None, arrives_unit=None) -> Dict[str, Any]:
        carry = {"path": path, "id": ident, "from_frame": self.r.frame, "from_did": n.get("did"), "to_did": to_did,
                 "sent": amt(sent), "b": amt(b), "a": amt(a), "hops": max(0, self.p.hops - n["depth"] - 1),
                 "horizon_end": self.end.isoformat(), "floor": amt(self.p.floor), **facts}
        return self._node(n, "stub", to_did, b=b, a=a, edge=edge, labels=list(labels or []) + [
            f"crosses to {to_frame or 'another frame'}: continue there by {path} id {ident}"],
            stub={"path": path, "id": ident, "to_frame": to_frame, "to_did": to_did, "sent": amt(sent), "unit": unit,
                  "arrives": amt(arrives) if arrives is not None else None, "arrives_unit": arrives_unit, "carry": carry})

    # ── the FX reserve, the exchange escrow, routes ────────────────────────────────────────────────────────────────────
    async def _from_lock(self, n, o, edge, events) -> List[_Account]:
        msg = o.row.get("attached_message") or ""
        key = msg[len("fxref:"):] if msg.startswith("fxref:") else None
        candidates: List[str] = []
        for e in events:
            d = e.get("data") or {}
            if d.get("swap_id"):
                candidates.append(str(d["swap_id"]))
            for h in d.get("hops") or []:
                if isinstance(h, dict) and h.get("swap_id"):
                    candidates.append(str(h["swap_id"]))
        swap_id = next((s for s in dict.fromkeys(candidates) if key and leg_key(s, "leg1-lock") == key), None)
        if swap_id is None:
            why = self.party_unread.get(str(o.row.get("sender")))
            self._node(n, "reserve", FX_RESERVE, b=o.b, a=o.a, edge={**edge, "via": "fx lock"},
                       labels=[f"not measured: the sender's ledger events were not read ({why})" if why else
                               "not measured: the swap this lock belongs to was not found in the ledger"])
            return []
        s_ev = next((e for e in events if (e.get("data") or {}).get("swap_id") == swap_id
                     and e["event_type"] in ("FxSwapSettled", "FxSwapRefunded")), None)
        ev_error = None
        if s_ev is None:
            got, ev_error = await self._read_store_ids("swap_id", [swap_id])
            s_ev = next((e for e in got.get(swap_id) or [] if e["event_type"] in ("FxSwapSettled", "FxSwapRefunded")), None)
        route = None
        for e in events:
            d = e.get("data") or {}
            if e["event_type"].startswith("FxRoute") and any(isinstance(h, dict) and h.get("swap_id") == swap_id
                                                             for h in d.get("hops") or []):
                route = await self._route_context(d)
        return await self._swap(n, swap_id, s_ev, o.b, o.a, route=route, edge=edge, lock=o.row, ev_error=ev_error)

    async def _swap(self, n, swap_id, s_ev, b, a, *, route, edge=None, lock=None, ev_error=None) -> List[_Account]:
        k = fx_keys(swap_id)
        rows, err = await self._read_rows(attached_messages=[f"fxref:{k[x]}" for x in ("leg1-lock", "refund", "leg2-credit")])
        res = self._node(n, "reserve", FX_RESERVE, b=b, a=a, edge={**(edge or {}), "via": "fx lock", "swap_id": swap_id},
                         labels=[f"swap {swap_id}"])
        if err:
            res["labels"].append(f"not measured: the TEG's read of the swap's legs failed ({err})")
            return []
        lock = lock or next((r for r in rows if r.get("attached_message") == f"fxref:{k['leg1-lock']}"), None)
        refund = next((r for r in rows if r.get("attached_message") == f"fxref:{k['refund']}"
                       and r.get("status") == "completed"), None)
        if s_ev is None or s_ev["event_type"] != "FxSwapSettled":
            if refund is not None:
                self._node(res, "returned", refund.get("receiver"), b=b, a=a, edge=self._edge(refund, via="fx refund"),
                           labels=["returned to the sender by the swap's refund leg"])
            elif s_ev is None and ev_error:
                res["labels"].append(f"not measured: the ledger's read of the swap failed ({ev_error})")
            else:
                res["labels"].append("not measured: the swap neither settled nor refunded in what was read")
            return []
        s = s_ev.get("data") or {}
        a_in, a_out = dec(s.get("amount_in")), dec(s.get("amount_out"))
        dest = s.get("dest_frame")
        facts = {"settled": {**s, "at": s_ev.get("timestamp")}, "lock": _lite(lock) if lock else None,
                 "refund": _lite(refund) if refund else None}
        if route:
            facts["route"] = route
        if dest and dest != self.r.frame:
            self._stub(res, "fx", swap_id, s.get("to"), dest, a_in, b, a, facts, unit=s.get("source_currency"),
                       arrives=a_out, arrives_unit=s.get("dest_currency"))
            return []
        credit = next((r for r in rows if r.get("attached_message") == f"fxref:{k['leg2-credit']}"), None)
        if credit is None:
            res["labels"].append("not measured: the swap's credit leg was not found on this frame's TEG")
            return []
        with localcontext(CTX):
            ratio = a_out / a_in if a_in > 0 else ZERO
        child = self._node(res, "account", credit.get("receiver"), b=b * ratio, a=a * ratio,
                           edge=self._edge(credit, via="fx credit"), unit=s.get("dest_currency"))
        return [_Account(child, credit["receiver"], ts(credit["at"]), b * ratio, a * ratio,
                         arrival_ref=k["leg2-credit"], arrival_amount=dec(credit.get("amount")), route=route)]

    async def _exchange(self, n, o, edge) -> List[_Account]:
        esc = self._node(n, "escrow", EXCHANGE_ESCROW, b=o.b, a=o.a, edge={**edge, "via": "exchange escrow"})
        at = ts(o.row["at"])
        try:
            trades = await self.r.trades(o.row.get("sender"), at - MATCH_WINDOW, self.end)
        except Exception as e:  # noqa: BLE001
            why = str(e)[:200]
            self.reads.append({"read": "exchange trades", "error": why})
            self.unread = True
            esc["labels"].append(f"not measured: {why}")
            return []
        paid = dec(o.row.get("amount"))
        left_b, left_a = o.b, o.a
        nxt: List[_Account] = []
        with localcontext(CTX):
            for t in trades:
                if left_b <= 0 or paid <= 0:
                    break
                share = min(dec(t.get("notional")) / paid, Decimal(1))
                tb, ta = min(o.b * share, left_b), min(o.a * share, left_a)
                left_b, left_a = left_b - tb, left_a - ta
                child = self._node(esc, "account", t.get("seller_did"), b=tb, a=ta,
                                   edge={"via": "exchange trade", "trade_id": t.get("id"), "at": t.get("created_at"),
                                         "amount": t.get("notional"), "settle_status": t.get("settle_status"),
                                         "transaction_id": (t.get("settle_tx_refs") or {}).get("pay")})
                if t.get("settle_status") == "settled":
                    nxt.append(_Account(child, t["seller_did"], ts(t.get("settled_at") or t.get("created_at")), tb, ta))
                else:
                    child["labels"].append(f"trade not settled ({t.get('settle_status')}): not followed")
        if left_b > 0 or left_a > 0:
            self._node(esc, "leaf", EXCHANGE_ESCROW, b=left_b, a=left_a,
                       labels=["held in the exchange escrow, or returned to the buyer (no trade read for it)"])
        return nxt

    async def _route_context(self, d: Dict[str, Any]) -> Dict[str, Any]:
        rid = d.get("route_id")
        dls: List[Dict[str, Any]] = []
        why = None
        if rid:
            try:
                dls = await self.r.dead_letters([rid])
            except Exception as e:  # noqa: BLE001
                why = str(e)[:200]
                self.reads.append({"read": "parked route deliveries", "route_id": rid, "error": why})
                self.unread = True
        return {"route_id": rid, "status": d.get("status"), "gateway": d.get("gateway"), "to": d.get("to"),
                "hops": d.get("hops") or [], "dead_letter": dls[0] if dls else None,
                **({"dead_letter_unread": why} if why else {})}

    async def _route(self, parent, route_id, r_ev, b, a, *, entered: bool = False) -> List[_Account]:
        """A route from its ledger event: the ingress (when the walk did not come by it), the swap, the egress, a dead
        letter and its resolution, a refund. The swap is a stub to the far frame, which follows the rest."""
        d = r_ev.get("data") or {}
        ctx = await self._route_context({**d, "route_id": route_id})
        parent["labels"].append(f"route {route_id}: {d.get('status')}")
        nxt: List[_Account] = []
        for h in ctx["hops"]:
            if not isinstance(h, dict):
                continue
            role = h.get("role")
            if role == "ingress":
                if entered:
                    continue
                rows, err = await self._read_rows(transaction_ids=[h["tid"]]) if h.get("tid") else ([], None)
                row = rows[0] if rows else None
                gw = self._node(parent, "gateway", ctx["gateway"], b=b, a=a,
                                edge=self._edge(row, via="route ingress") if row else {"transaction_id": h.get("tid"),
                                                                                    "via": "route ingress",
                                                                                    "amount": h.get("amount_in")},
                                labels=[] if row else [f"not measured: the TEG's read of the ingress failed ({err})" if err
                                                       else "ingress read from the ledger only"])
                parent = gw
                entered = True
            elif role == "fxcore" and h.get("swap_id"):
                got, ev_error = await self._read_store_ids("swap_id", [h["swap_id"]])
                s_ev = next((e for e in got.get(h["swap_id"]) or [] if e["event_type"] in ("FxSwapSettled", "FxSwapRefunded")),
                            None)
                nxt.extend(await self._swap(parent, h["swap_id"], s_ev, b, a, route=ctx, ev_error=ev_error))
                return nxt
            elif role == "egress" and h.get("tid"):
                rows, err = await self._read_rows(transaction_ids=[h["tid"]])
                if rows:
                    row = rows[0]
                    child = self._node(parent, "account", row.get("receiver"), b=b, a=a, edge=self._edge(row, via="route egress"))
                    nxt.append(_Account(child, row["receiver"], ts(row["at"]), b, a, arrival_amount=dec(row.get("amount"))))
                    return nxt
                if err:
                    self._node(parent, "leaf", None, b=b, a=a,
                               labels=[f"not measured: the TEG's read of the egress {h['tid']} failed ({err})"])
                    return nxt
        nxt.extend(await self._route_end(parent, ctx, b, a))
        return nxt

    async def _route_end(self, parent, ctx, b, a) -> List[_Account]:
        dl = ctx.get("dead_letter")
        if dl:
            txt = f"dead letter {dl.get('status')} ({dl.get('phase')})"
            res = dl.get("resolution_tx")
            rows, err = await self._read_rows(transaction_ids=[res]) if res else ([], None)
            if rows and rows[0].get("receiver") == dl.get("origin_did"):
                self._node(parent, "returned", dl.get("origin_did"), b=b, a=a, edge=self._edge(rows[0], via="route refund"),
                           labels=[txt, "returned to the route's origin"])
            elif rows:
                child = self._node(parent, "account", rows[0].get("receiver"), b=b, a=a,
                                   edge=self._edge(rows[0], via="route delivery"), labels=[txt, "delivered after the dead letter"])
                return [_Account(child, rows[0]["receiver"], ts(rows[0]["at"]), b, a, arrival_amount=dec(rows[0].get("amount")))]
            elif err:
                self._node(parent, "leaf", dl.get("parked_at_did"), b=b, a=a,
                           labels=[txt, f"not measured: the TEG's read of {res} failed ({err})"])
            else:
                self._node(parent, "leaf", dl.get("parked_at_did"), b=b, a=a,
                           labels=[txt, "parked at the gateway" if not res else
                                   f"resolved by {res}, a transaction this frame's TEG does not hold"])
            return []
        if ctx.get("dead_letter_unread"):
            self._node(parent, "leaf", ctx.get("gateway"), b=b, a=a,
                       labels=[f"route {ctx.get('status')}", f"not measured: {ctx['dead_letter_unread']}"])
            return []
        status = ctx.get("status")
        self._node(parent, "leaf", ctx.get("gateway"), b=b, a=a,
                   labels=[f"route {status}: no further hop read on this frame"])
        return []

    async def _route_tail(self, x: _Account) -> List[_Account]:
        """An arrival that came by a route's swap: the rest of the route (its egress or its dead letter) on this frame."""
        ctx = x.route or {}
        after = False
        for h in ctx.get("hops") or []:
            if not isinstance(h, dict):
                continue
            if h.get("role") == "fxcore":
                after = True
                continue
            if after and h.get("role") == "egress" and h.get("tid"):
                rows, err = await self._read_rows(transaction_ids=[h["tid"]])
                if rows:
                    row = rows[0]
                    child = self._node(x.node, "account", row.get("receiver"), b=x.b, a=x.a,
                                       edge=self._edge(row, via="route egress"))
                    return [_Account(child, row["receiver"], ts(row["at"]), x.b, x.a, arrival_amount=dec(row.get("amount")))]
                if err:
                    self._node(x.node, "leaf", None, b=x.b, a=x.a,
                               labels=[f"not measured: the TEG's read of the egress {h['tid']} failed ({err})"])
                    return []
        return await self._route_end(x.node, ctx, x.b, x.a)

    # ── the answer ─────────────────────────────────────────────────────────────────────────────────────────────────────
    def _result(self, **extra: Any) -> Dict[str, Any]:
        seed_amount = dec(self.seed.get("amount")) if self.seed.get("amount") is not None else None
        with localcontext(CTX):
            parents = {y["parent"] for y in self.nodes}
            leaves = [x for x in self.nodes if x["id"] not in parents and x["kind"] != "origin"]
            held_b = sum((dec((x.get("held") or {}).get("b")) for x in self.nodes), ZERO)
            leaf_b = sum((dec(x["taint"]["b"]) for x in leaves if x["kind"] != "account"), ZERO)
        holds: Dict[str, Decimal] = {}
        ends: Dict[str, Decimal] = {}
        for x in self.nodes:
            if x["kind"] == "account" and x.get("held"):
                holds[x["did"]] = holds.get(x["did"], ZERO) + dec(x["held"]["a"])
                ends[x["did"]] = dec(x.get("balance_end"))
        suggestions = [{"did": d, "frame": self.r.frame, "amount": amt(min(v, ends.get(d, v)))}
                       for d, v in sorted(holds.items(), key=lambda kv: -kv[1]) if v > 0]
        return {"frame": self.r.frame, "seed": self.seed, "rules": {"walk": "proportional", "hold": "lowest_balance"},
                "window": {"end": self.end.isoformat()}, "nodes": self.nodes,
                "totals": {"seed": amt(seed_amount), "held": amt(held_b), "left_the_walk": amt(leaf_b)},
                "hold_suggestions": suggestions, "caps": sorted(set(self.caps)), "reads": self.reads,
                "elapsed_ms": int((time.monotonic() - self.started) * 1000), **extra}


class _SeedOut:
    """The seed transaction as an outflow of its sender: everything it moved is followed (b = a = its amount)."""

    def __init__(self, row: Dict[str, Any]):
        self.row = row
        self.b = self.a = dec(row.get("amount"))
        self.fee_b = self.fee_a = ZERO          # the seed's fee was its sender's, not part of what is followed
        self.tied_by = "seed"
