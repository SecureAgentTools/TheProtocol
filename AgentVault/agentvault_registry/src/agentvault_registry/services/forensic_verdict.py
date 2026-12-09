"""V0683 83-TR: was the first transaction fully returned to the account it left? (the made-whole verdict)

The question is about one move only, never the money downstream of it: what left the sender for this move, and what came
back to the sender tied to it by id (a swap's refund leg, a route's dead-letter refund, a saga's refund). Each frame
reads its own side of the move (`read_side`): its TEG's rows, its ledger's events and its own registry's rows (a parked
route delivery, a saga's record). A move between two frames needs both sides; the console fetches the other frame's side
with that frame's own admin session and `combine` reduces them:

  MADE_WHOLE      what came back is at least what left, and each leg it rests on was found on the TEG and in the ledger,
                  on the frame that holds it (and the receiving frame confirms it kept nothing)
  NOT_MADE_WHOLE  every side was read and less came back (the shortfall, and whether it is only the fees the legs
                  recorded), or nothing came back and the move was delivered
  UNDECIDABLE     a side or a leg the answer rests on was not read or not found; `missing` names each one

A side is named by the registry it was read on: its registry key, where it carries one (an operator shares its frame's
trust domain), else its frame. A read that failed is named on its side ("<name>: the <teg|store|registry> read failed
(why)"), and no absence is claimed from it: a frame counts as read for a source only where that read succeeded. A side
read on another registry is labelled peer-asserted: this registry did not read it.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from decimal import localcontext
from typing import Any, Dict, List, Optional

from ..core import ledger_names
from .forensic_flow import CTX, ZERO, amt, dec
from .forensic_readers import PARENT_STORE, FrameReaders
from .forensic_seam import classify_fx, classify_saga, fx_keys

# a ledger payment, under every name it may be stored under (the old, the new, the legacy spellings)
_TRANSFER = ledger_names.names_of("TokensTransferred")

KINDS = ("transaction_id", "transfer_id", "swap_id", "route_id")
_HOST = re.compile(r"^did:theprotocol:([a-z0-9.-]+\.[a-z]{2,}):")
_ROUTE_EVENTS = ("FxRouteSettled", "FxRouteRefunded", "FxRouteStranded", "FxRouteDeadLettered")
_SOURCES = ("teg", "store", "registry")
_DONE = "completed"


def _where(did: Optional[str]) -> str:
    m = _HOST.match(did or "")
    return m.group(1) if m else f"the frame that holds {did}"


async def _events(r: FrameReaders, field: str, ids: List[str], reads: Dict[str, Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for i in range(0, len(ids), 100):
        got = await r.edges(ids={field: ids[i:i + 100]})
        part = (got.get("ids") or {}).get(field) or {}
        if "error" in part or "error" in got:
            reads["store"] = part.get("error") or got.get("error")
            continue
        if part.get("truncated"):
            reads["store_truncated"] = True
        for evs in (part.get("events") or {}).values():
            out.extend(evs)
    return out


async def read_side(r: FrameReaders, kind: str, anchor: str) -> Dict[str, Any]:
    """This frame's side of one move: what its TEG, its ledger and its registry hold for the anchor and the legs the
    anchor names. Read-only."""
    reads: Dict[str, Any] = {}
    evs = await _events(r, kind, [anchor], reads)
    tids, swaps, routes = set(), set(), set()
    if kind in ("transaction_id", "transfer_id"):
        tids.add(anchor)
    (swaps if kind == "swap_id" else routes if kind == "route_id" else set()).add(anchor)
    for e in evs:
        d = e.get("data") or {}
        for h in d.get("hops") or []:
            if isinstance(h, dict):
                if h.get("tid"):
                    tids.add(str(h["tid"]))
                if h.get("swap_id"):
                    swaps.add(str(h["swap_id"]))
        for f in ("transaction_id", "refund_transaction_id"):
            if d.get(f):
                tids.add(str(d[f]))
    registry_failed: List[str] = []
    dls: List[Dict[str, Any]] = []
    if routes:
        try:
            dls = await r.dead_letters(sorted(routes))
        except Exception as e:  # noqa: BLE001
            registry_failed.append(str(e)[:200])
    for dl in dls:
        if dl.get("resolution_tx"):
            tids.add(str(dl["resolution_tx"]))
    sagas: List[Dict[str, Any]] = []
    if kind == "transfer_id":
        try:
            sagas = await r.saga_rows([anchor])
        except Exception as e:  # noqa: BLE001
            registry_failed.append(str(e)[:200])
    for s in sorted(swaps):
        evs += [e for e in await _events(r, "swap_id", [s], reads) if e not in evs]
    evs += [e for e in await _events(r, "transaction_id", sorted(tids), reads) if e not in evs]
    keys = [f"fxref:{k}" for s in sorted(swaps) for k in fx_keys(s).values()]
    rows: List[Dict[str, Any]] = []
    try:
        if tids or keys:
            rows = await r.rows(transaction_ids=sorted(tids), attached_messages=keys)
    except Exception as e:  # noqa: BLE001
        reads["teg"] = str(e)[:200]
    seen, uniq = set(), []
    for e in evs:
        k = e.get("id") or e.get("idempotency_key") or (e.get("event_type"), e.get("timestamp"), e.get("aggregate_id"))
        if k not in seen:
            seen.add(k)
            uniq.append({x: e.get(x) for x in ("id", "event_type", "aggregate_id", "timestamp", "idempotency_key", "data")})
    return {"frame": r.frame, "kind": kind, "anchor": anchor, "rows": rows, "events": uniq, "dead_letters": dls,
            "sagas": sagas, "reads": {"teg": reads.get("teg") or "ok", "store": reads.get("store") or "ok",
                                      "registry": "; ".join(registry_failed) or "ok",
                                      **({"store_truncated": True} if reads.get("store_truncated") else {})}}


def _side_name(side: Dict[str, Any]) -> Optional[str]:
    """The registry a side was read on: its registry key where it carries one (an operator shares its frame's trust
    domain), else its frame."""
    return str(side.get("registry_key") or "").strip() or side.get("frame")


def _dead_letter_key(x: Dict[str, Any]) -> tuple:
    # one parked delivery per route and resolution: the same row read on two sides is one row, never two refunds
    return (str(x.get("route_id")), str(x.get("resolution_tx"))) if x.get("resolution_tx") else \
        (str(x.get("route_id")), None, str(x.get("id")))


class _Facts:
    def __init__(self, sides: List[Dict[str, Any]]):
        self.sides = sides
        self.frames = {s.get("frame") for s in sides}
        self.rows: List[Dict[str, Any]] = []
        self.events: List[Dict[str, Any]] = []
        self.dead_letters: List[Dict[str, Any]] = []
        self.sagas: List[Dict[str, Any]] = []
        seen_r, seen_e, seen_d = set(), set(), set()
        for s in sides:
            for r in s.get("rows") or []:
                k = (r.get("transaction_id"), r.get("type"), r.get("sender"), r.get("receiver"), r.get("attached_message"))
                if k not in seen_r:
                    seen_r.add(k)
                    self.rows.append({**r, "_frame": s.get("frame")})
            for e in s.get("events") or []:
                k = e.get("id") or e.get("idempotency_key")
                if k not in seen_e:
                    seen_e.add(k)
                    self.events.append(e)
            for x in s.get("dead_letters") or []:
                k = _dead_letter_key(x)
                if k not in seen_d:
                    seen_d.add(k)
                    self.dead_letters.append(x)
            self.sagas += s.get("sagas") or []
        self.unread = [f"{_side_name(s)}: the {what} read failed ({v})" for s in sides
                       for what, v in (s.get("reads") or {}).items()
                       if what in _SOURCES and v not in ("ok", PARENT_STORE)]
        # an operator's ledger events are on its parent frame's store: a side whose store refused for that reason is
        # covered only by a side of the same frame that read its store; without one, that frame's side is missing
        stores_read = {s.get("frame") for s in sides if (s.get("reads") or {}).get("store") == "ok"}

        def covered(side: Dict[str, Any]) -> bool:
            return side.get("frame") in stores_read
        for frame in dict.fromkeys(s.get("frame") for s in sides
                                   if (s.get("reads") or {}).get("store") == PARENT_STORE and not covered(s)):
            self.unread.append(f"the parent frame's side ({frame}): an operator's ledger events are kept on its parent "
                               "frame's store, and no side here read it")

        def failed(side: Dict[str, Any], what: str) -> bool:
            v = (side.get("reads") or {}).get(what)
            return v not in (None, "ok") and not (v == PARENT_STORE and covered(side))
        # the frames each source was read on, and the sources a failed read left unread somewhere: no absence is claimed
        # from those (the failure is named in `unread`, which keeps the verdict UNDECIDABLE)
        self.read_on = {w: {s.get("frame") for s in sides if not failed(s, w)} for w in _SOURCES}
        self.failed = {w for w in _SOURCES if any(failed(s, w) for s in sides)}

    def row(self, *, tid: Optional[str] = None, msg: Optional[str] = None, **want: Any) -> Optional[Dict[str, Any]]:
        for r in self.rows:
            if tid is not None and r.get("transaction_id") != tid:
                continue
            if msg is not None and r.get("attached_message") != msg:
                continue
            if all(r.get(k) == v for k, v in want.items()):
                return r
        return None

    def ledger_has(self, tid: str) -> bool:
        return any(e.get("event_type") in _TRANSFER
                   and str((e.get("data") or {}).get("transaction_id")) == tid for e in self.events)

    def of(self, *names: str, **match: Any) -> List[Dict[str, Any]]:
        # every name each event may be stored under (core/ledger_names), never only the one asked
        wanted = ledger_names.expand(names)
        return [e for e in self.events if e.get("event_type") in wanted
                and all(str((e.get("data") or {}).get(k)) == str(v) for k, v in match.items())]


def _verdict(kind, anchor, *, origin=None, taken=None, returned=ZERO, fees=ZERO, missing=(), checks=(), notes=(),
             delivered=False, facts: Optional[_Facts] = None, local: Optional[str] = None) -> Dict[str, Any]:
    missing = list(missing) + (facts.unread if facts else [])
    with localcontext(CTX):
        if missing or taken is None:
            v = "UNDECIDABLE"
        elif returned >= taken:
            v = "MADE_WHOLE"
        else:
            v = "NOT_MADE_WHOLE"
        shortfall = max(taken - returned, ZERO) if taken is not None else None
    out = {"verdict": v, "kind": kind, "anchor": anchor, "origin": origin, "taken": amt(taken),
           "returned": amt(returned) if taken is not None else None, "shortfall": amt(shortfall),
           "fees_on_the_legs": amt(fees) if taken is not None else None,
           "principal_returned": (shortfall is not None and shortfall <= fees and returned > 0),
           "delivered": delivered, "missing": missing, "checks": list(checks), "notes": list(notes),
           "sides": [{"frame": s.get("frame"), "registry_key": s.get("registry_key"), "reads": s.get("reads"),
                      "peer_asserted": (local is not None and _side_name(s) != local)} for s in (facts.sides if facts else [])]}
    return out


def _check(what: str, found: bool, frame: Optional[str] = None) -> Dict[str, Any]:
    return {"what": what, "found": bool(found), **({"frame": frame} if frame else {})}


def combine(sides: List[Dict[str, Any]], kind: str, anchor: str, *, now: Optional[datetime] = None,
            local: Optional[str] = None) -> Dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    f = _Facts(sides)
    if kind == "route_id":
        return _route(f, anchor, now, local)
    if kind == "swap_id":
        return _swap(f, anchor, now, local)
    if kind == "transfer_id" and (f.of("CrossFrameTransferInitiated", transfer_id=anchor) or f.sagas):
        return _saga(f, anchor, now, local)
    return _twophase(f, kind, anchor, now, local)


def _route(f: _Facts, rid: str, now, local) -> Dict[str, Any]:
    evs = [e for e in f.events if e.get("event_type") in _ROUTE_EVENTS and str((e.get("data") or {}).get("route_id")) == rid]
    d = (sorted(evs, key=lambda e: e.get("timestamp") or "")[-1].get("data") or {}) if evs else {}
    dls = [x for x in f.dead_letters if str(x.get("route_id")) == rid]
    origin = d.get("from") or (dls[0].get("origin_did") if dls else None)
    if not evs and not dls:
        return _verdict("route_id", rid, missing=[] if f.failed & {"store", "registry"} else [
            "the route's record: no ledger event and no parked delivery for it on the frames read"], facts=f, local=local)
    ingress = next((h.get("tid") for h in d.get("hops") or [] if isinstance(h, dict) and h.get("role") == "ingress"), None)
    missing, checks, notes = [], [], []
    taken = None
    fees = ZERO
    if ingress:
        sent = f.row(tid=ingress, type="cross_teg_send", sender=origin) or f.row(tid=ingress, sender=origin)
        recv = f.row(tid=ingress, type="cross_teg_receive")
        checks += [_check(f"the ingress {ingress} left {origin} (TEG)", sent is not None and sent.get("status") == _DONE,
                          sent and sent["_frame"]),
                   _check(f"the ingress {ingress} arrived at the gateway (TEG)", recv is not None, recv and recv["_frame"]),
                   _check(f"the ingress {ingress} in the ledger", f.ledger_has(ingress))]
        if sent is None:
            missing.append(f"the origin's TEG: the ingress {ingress} from {origin} ({_where(origin)})")
        elif sent.get("status") != _DONE:
            notes.append(f"the ingress {ingress} is {sent.get('status')} on the origin's TEG: nothing left the origin")
            taken = ZERO
        else:
            with localcontext(CTX):
                taken = dec(sent.get("amount")) + dec(sent.get("fee"))
                fees += dec(sent.get("fee"))
        if recv is not None:
            fees += dec(recv.get("fee"))
        if not f.ledger_has(ingress):
            missing.append(f"the ledger event of the ingress {ingress}")
    else:
        missing.append("the route's ingress: its ledger event names no ingress transaction")
    refunds = [x for x in dls if x.get("resolution_tx") and x.get("status") == "refunded"
               and (x.get("origin_did") in (None, origin))]
    for x in dls:
        if x.get("resolution_tx") and x.get("status") != "refunded":
            notes.append(f"the parked delivery was resolved ({x.get('status')}) by {x['resolution_tx']}, not as a refund")
    returned = ZERO
    for x in refunds:
        tid = x["resolution_tx"]
        back = f.row(tid=tid, type="cross_teg_receive", receiver=origin) or next(
            (r for r in f.rows if r.get("transaction_id") == tid and r.get("receiver") == origin
             and r.get("type") != "cross_teg_send"), None)
        out = f.row(tid=tid, type="cross_teg_send") or f.row(tid=tid, sender=x.get("parked_at_did"))
        checks += [_check(f"the refund {tid} left the gateway (TEG)", out is not None and out.get("status") == _DONE,
                          out and out["_frame"]),
                   _check(f"the refund {tid} reached {origin} (TEG)", back is not None and back.get("status") == _DONE,
                          back and back["_frame"]),
                   _check(f"the refund {tid} in the ledger", f.ledger_has(tid)),
                   _check(f"the parked delivery names the refund {tid} (registry)", True)]
        if back is None:
            missing.append(f"the origin's TEG: the refund {tid} credited to {origin} ({_where(origin)})")
        elif back.get("status") == _DONE:
            with localcontext(CTX):
                returned += dec(back.get("amount"))
                fees += dec(back.get("fee"))
        if out is None:
            missing.append(f"the gateway's TEG: the refund {tid} sent from {x.get('parked_at_did')}")
        if not f.ledger_has(tid):
            missing.append(f"the ledger event of the refund {tid}")
    status = d.get("status")
    delivered = status == "settled" or bool(f.of("FxRouteSettled", route_id=rid))
    if not refunds:
        open_dl = [x for x in dls if not x.get("resolution_tx")]
        if open_dl:
            missing.append(f"a final state: the delivery is parked ({open_dl[0].get('status')}, "
                           f"{open_dl[0].get('phase')}), nothing has come back yet")
        elif "registry" in f.failed:
            pass            # the parked deliveries were not read: the failure is named, and nothing rests on their absence
        elif not dls and (status == "refunded" or f.of("FxRouteRefunded", route_id=rid)):
            missing.append("the gateway frame's registry: the route's parked delivery, which names its refund")
        elif not delivered:
            missing.append(f"a final state: the route reads {status or 'unknown'} and names no refund")
        else:
            notes.append("the route delivered to its receiver; nothing came back to the origin")
    return _verdict("route_id", rid, origin=origin, taken=taken, returned=returned, fees=fees, missing=missing,
                    checks=checks, notes=notes, delivered=delivered, facts=f, local=local)


def _swap(f: _Facts, sid: str, now, local) -> Dict[str, Any]:
    k = fx_keys(sid)
    settled = next((e for e in f.events if e.get("event_type") == "FxSwapSettled"
                    and str((e.get("data") or {}).get("swap_id")) == sid), None)
    refunded_ev = next((e for e in f.events if e.get("event_type") == "FxSwapRefunded"
                        and str((e.get("data") or {}).get("swap_id")) == sid), None)
    s = (settled or refunded_ev or {}).get("data") or {}
    lock = f.row(msg=f"fxref:{k['leg1-lock']}")
    origin = s.get("from") or (lock or {}).get("sender")
    credits = [r for r in f.rows if r.get("attached_message") == f"fxref:{k['leg2-credit']}"]
    fees_rows = [r for r in f.rows if r.get("attached_message") == f"fxref:{k['leg2-fee']}"]
    refunds = [r for r in f.rows if r.get("attached_message") == f"fxref:{k['refund']}"]
    seam = classify_fx({**s, "at": (settled or {}).get("timestamp")} if settled else None, lock, credits, fees_rows,
                       refunds, now=now)
    missing, checks, notes = [], [], [f"seam: {seam['class']}" + (f" ({seam['reason']})" if seam.get("reason") else "")]
    if lock is None:
        return _verdict("swap_id", sid, origin=origin, missing=[f"the source TEG: the swap's lock leg ({_where(origin)})"],
                        notes=notes, facts=f, local=local)
    taken = dec(lock.get("amount")) + dec(lock.get("fee")) if lock.get("status") == _DONE else ZERO
    checks.append(_check(f"the lock leg of {sid} left {origin} (TEG)", lock.get("status") == _DONE, lock["_frame"]))
    returned = ZERO
    for r in refunds:
        if r.get("status") == _DONE and r.get("receiver") == origin:
            returned += dec(r.get("amount"))
            checks.append(_check(f"the refund leg {r.get('transaction_id')} reached {origin} (TEG)", True, r["_frame"]))
    if refunded_ev is not None:
        checks.append(_check(f"FxSwapRefunded for {sid} in the ledger", True))
    dest = s.get("dest_frame")
    if dest and dest not in f.read_on["teg"]:
        missing.append(f"the receiving frame's side ({dest}): whether its credit leg exists")
    delivered = any(r.get("status") == _DONE for r in credits)
    if delivered:
        notes.append("the swap credited its receiver" + ("; the sender was also refunded" if returned > 0 else ""))
    if returned == 0 and not delivered and seam["class"] == "in_flight" and "teg" not in f.failed:
        missing.append("a final state: the swap is in flight")
    return _verdict("swap_id", sid, origin=origin, taken=taken, returned=returned, missing=missing, checks=checks,
                    notes=notes, delivered=delivered, facts=f, local=local)


def _saga(f: _Facts, tid: str, now, local) -> Dict[str, Any]:
    def data(names):
        return [{**(e.get("data") or {}), "at": e.get("timestamp")} for e in f.of(*names, transfer_id=tid)]
    init = (data(("CrossFrameTransferInitiated",)) or [None])[0]
    settled, refunded = data(("CrossFrameTransferSettled",)), data(("CrossFrameTransferRefunded",))
    reversed_ = data(("CrossFrameTransferReversed",))
    out_row = next((x for x in f.sagas if x.get("table") == "cross_frame_transfers"), None)
    in_row = next((x for x in f.sagas if x.get("table") == "cross_frame_transfers_inbound"), None)
    origin = (init or {}).get("sender_did") or (init or {}).get("from") or (out_row or {}).get("sender_did")
    seam = classify_saga(init, settled, refunded, reversed_, now=now)
    notes = [f"seam: {seam['class']}" + (f" ({seam['reason']})" if seam.get("reason") else ""),
             "the saga's TEG legs carry no id of the transfer: the ledger and the registry record are what is checked"]
    missing, checks = [], []
    if init is None:
        return _verdict("transfer_id", tid, origin=origin, missing=["the sending frame's ledger: CrossFrameTransferInitiated"],
                        notes=notes, facts=f, local=local)
    taken = dec(init.get("amount"))
    returned = sum((dec(x.get("amount")) for x in refunded), ZERO)
    checks += [_check("CrossFrameTransferInitiated in the ledger", True),
               _check("the sender's record of the transfer (registry)", out_row is not None),
               _check("CrossFrameTransferRefunded in the ledger", bool(refunded))]
    if out_row is None:
        missing.append(f"the sending registry's record of {tid} ({init.get('source_frame') or _where(origin)})")
    elif refunded and out_row.get("status") != "refunded":
        missing.append(f"agreement: the ledger has the refund, the sender's record reads {out_row.get('status')}")
    target = init.get("target_frame")
    if refunded and settled:
        checks.append(_check("CrossFrameTransferReversed in the ledger", bool(reversed_)))
        if not reversed_:
            missing.append(f"the receiving frame's reversal ({target}): the transfer was credited and refunded")
    if target and target not in f.read_on["registry"] and in_row is None:
        missing.append(f"the receiving frame's side ({target})")
    delivered = bool(settled) and not reversed_
    if not refunded and not settled and seam["class"] == "in_flight" and "store" not in f.failed:
        missing.append("a final state: the transfer is in flight")
    return _verdict("transfer_id", tid, origin=origin, taken=taken, returned=returned, missing=missing, checks=checks,
                    notes=notes, delivered=delivered, facts=f, local=local)


def _twophase(f: _Facts, kind: str, tid: str, now, local) -> Dict[str, Any]:
    send = f.row(tid=tid, type="cross_teg_send")
    recv = f.row(tid=tid, type="cross_teg_receive")
    if send is None and recv is None:
        plain = f.row(tid=tid)
        if plain is not None:
            return _verdict(kind, tid, origin=plain.get("sender"), missing=[
                "a refund leg tied to this transfer by id: a payment on one frame is returned, if at all, by an ordinary "
                "payment that names no id of it"], facts=f, local=local)
        return _verdict(kind, tid, missing=[] if "teg" in f.failed else ["the transfer: no TEG on the frames read holds it"],
                        facts=f, local=local)
    origin = (send or {}).get("sender")
    missing, checks, notes = [], [], []
    if send is None:
        return _verdict(kind, tid, origin=(recv or {}).get("sender"),
                        missing=["the sending frame's TEG: the send leg of this transfer"], facts=f, local=local)
    checks += [_check(f"the send leg {tid} (TEG)", True, send["_frame"]),
               _check(f"the receive leg {tid} (TEG)", recv is not None, recv and recv["_frame"]),
               _check(f"{tid} in the ledger", f.ledger_has(tid))]
    other_read = len(f.read_on["teg"] - {send["_frame"]}) > 0
    if send.get("status") != _DONE:
        if recv is not None and recv.get("status") == _DONE:
            notes.append("the receiver was credited although the send leg is not complete")
            return _verdict(kind, tid, origin=origin, taken=ZERO, notes=notes, checks=checks, delivered=True,
                            facts=f, local=local)
        if not other_read:
            missing.append("the receiving frame's side: whether it credited this transfer")
        notes.append(f"the send leg is {send.get('status')}: its lock was released, nothing left the sender")
        return _verdict(kind, tid, origin=origin, taken=ZERO, missing=missing, checks=checks, notes=notes,
                        facts=f, local=local)
    taken = dec(send.get("amount")) + dec(send.get("fee"))
    if recv is None:
        missing.append("the receiving frame's side: the receive leg of this transfer" if not other_read or "teg" in f.failed
                       else "the receive leg: not found on the frames read")
    if not f.ledger_has(tid):
        missing.append(f"the ledger event of {tid}")
    notes.append("a completed two-phase transfer names no refund leg; nothing tied to it came back")
    return _verdict(kind, tid, origin=origin, taken=taken, returned=ZERO, missing=missing, checks=checks, notes=notes,
                    delivered=recv is not None, facts=f, local=local)
