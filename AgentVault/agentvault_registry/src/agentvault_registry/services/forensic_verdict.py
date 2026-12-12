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
(why)"), and no absence is claimed from it: a frame counts as read for a source only where that read succeeded. A read
that reached its cap is named the same way, and keeps the verdict UNDECIDABLE. A side read on another registry is
labelled peer-asserted: this registry did not read it.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from decimal import localcontext
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..core import ledger_names
from .forensic_flow import CTX, ZERO, amt, dec
from .forensic_outflow import FEE_COLLECTOR
from .forensic_readers import PARENT_STORE, FrameReaders
from .forensic_seam import classify_fx, classify_saga, fx_keys

# a ledger payment, under every name it may be stored under (the old, the new, the legacy spellings)
_TRANSFER = ledger_names.names_of("TokensTransferred")

KINDS = ("transaction_id", "transfer_id", "swap_id", "route_id")
_HOST = re.compile(r"^did:theprotocol:([a-z0-9.-]+\.[a-z]{2,}):")
_ROUTE_EVENTS = ("FxRouteSettled", "FxRouteRefunded", "FxRouteStranded", "FxRouteDeadLettered")
_SOURCES = ("teg", "store", "registry")
_DONE = "completed"

# V0684 84-RR: a route's legs one side found, passed to the other sides (each reads them by exact id), and the window a
# gateway reads its refund leg in: the leg starts after the route's first leg and before the route's final event
FOUND_IDS_MAX = 20
FOUND_ID_MAX_LEN = 36
REFUND_BEFORE = timedelta(minutes=10)
REFUND_AFTER = timedelta(minutes=30)       # the leg goes out inside the gateway's answer (its caller waits 90 s at most)
REFUND_SPAN = timedelta(days=2)


def refund_memo(route_id: str) -> str:
    """The memo a route's gateway sends its refund leg under (kept on its TEG's record of the leg)."""
    return f"fxroute:{route_id}:refund"


def fee_back_message(route_id: str) -> str:
    """The attached message of a route's fee-back on the origin's TEG (the fee collector's reference, ref:<reference>)."""
    return f"ref:fee-back:route-{route_id}"


# a refund leg whose transfer record reads one of these moved nothing
_LEG_UNDONE = ("failed", "compensated")


def _no_refund_leg(f: "_Facts", rid: str, legs: List[Dict[str, Any]]) -> str:
    """What is missing when a route reads refunded and no refund moved: the gateway's refund leg or its parked delivery,
    naming the memo windows that were read."""
    memo = refund_memo(rid)
    if legs:
        return (f"the refund: each transfer under {memo} on the gateway's TEG reads failed or compensated there and none "
                f"was read credited to the payer ({', '.join(sorted(str(t['transfer_id']) for t in legs))}), and no "
                f"parked delivery names a refund")
    if f.memo_reads:
        where = "; ".join(f"{x.get('side')}: from {x.get('router')} between {x.get('since')} and {x.get('until')}"
                          for x in f.memo_reads)
        return f"the refund leg: no transfer under {memo} on the gateway's TEG ({where}), and no parked delivery"
    return f"the gateway frame's side: the route's refund leg ({memo} on its TEG) or its parked delivery"


def found_ids_of(v: Optional[Sequence[Any]]) -> List[str]:
    """The ids a side reads by exact id: each once, none empty or longer than a transaction id, at most FOUND_IDS_MAX."""
    out: List[str] = []
    for x in v or []:
        s = str(x or "").strip()
        if s and len(s) <= FOUND_ID_MAX_LEN and s not in out:
            out.append(s)
    return out[:FOUND_IDS_MAX]


def _where(did: Optional[str]) -> str:
    m = _HOST.match(did or "")
    return m.group(1) if m else f"the frame that holds {did}"


def _at(v: Any) -> Optional[datetime]:
    try:
        t = datetime.fromisoformat(str(v).replace("Z", "+00:00")) if v else None
    except ValueError:
        return None
    return (t.replace(tzinfo=timezone.utc) if t.tzinfo is None else t) if t else None


def _route_events(evs: List[Dict[str, Any]], rid: str) -> List[Dict[str, Any]]:
    return [e for e in evs if e.get("event_type") in _ROUTE_EVENTS and str((e.get("data") or {}).get("route_id")) == rid]


def _route_found(rid: str, evs: List[Dict[str, Any]], dls: List[Dict[str, Any]], legs: List[Dict[str, Any]]) -> List[str]:
    """The route's legs this side found: the transaction ids its own events name, its parked deliveries' resolutions and
    the refund legs found by their memo."""
    out: List[str] = []
    for e in _route_events(evs, rid):
        out += [str(h["tid"]) for h in (e.get("data") or {}).get("hops") or []
                if isinstance(h, dict) and h.get("tid") and h.get("tid") != "returned"]
    out += [str(x["resolution_tx"]) for x in dls if str(x.get("route_id")) == rid and x.get("resolution_tx")]
    out += [str(t["transfer_id"]) for t in legs if t.get("transfer_id")]
    return found_ids_of(sorted(dict.fromkeys(out)))


async def _refund_legs(r: FrameReaders, rid: str, evs: List[Dict[str, Any]], rows: List[Dict[str, Any]],
                       reads: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]], List[Dict[str, Any]]]:
    """The route's refund leg on this frame's TEG, found by its memo. Asked only on the route's gateway: a frame whose own
    router the route's event names as its gateway, or (its event not read here) at whose router the route's ingress
    arrived. The sender is that router and the window the route's own times (its events and the ingress's arrival),
    so the read goes through the TEG's sender-and-time index. Returns (the legs, what was read, their rows); a failed read
    is named in `reads` and claims nothing absent, and a read that reached the TEG's cap says so (`truncated`)."""
    router = r.router_did() if callable(getattr(r, "router_did", None)) else ""
    if not router:
        return [], None, []
    route_evs = _route_events(evs, rid)
    gateways = {str((e.get("data") or {}).get("gateway") or "") for e in route_evs} - {""}
    arrived = [x for x in rows if x.get("receiver") == router and x.get("type") == "cross_teg_receive"]
    if (gateways and router not in gateways) or (not gateways and not arrived):
        return [], None, []
    ts = sorted(t for t in [_at(e.get("timestamp")) for e in route_evs] + [_at(x.get("at")) for x in arrived] if t)
    if not ts:
        return [], None, []
    lo, hi = ts[0] - REFUND_BEFORE, ts[-1] + REFUND_AFTER
    lo = max(lo, hi - REFUND_SPAN)
    memo = refund_memo(rid)
    try:
        sent, more, capped = await r.sent_with_memo(router, lo, hi, [memo])
    except Exception as e:  # noqa: BLE001
        reads["teg"] = reads.get("teg") or str(e)[:200]
        return [], None, []
    legs = [t for t in sent if t.get("memo") == memo and t.get("sender") == router]
    read = {"router": router, "since": lo.isoformat(), "until": hi.isoformat(), "found": len(legs)}
    return legs, ({**read, "truncated": True} if capped else read), more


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


async def read_side(r: FrameReaders, kind: str, anchor: str, *, found_ids: Sequence[str] = ()) -> Dict[str, Any]:
    """This frame's side of one move: what its TEG, its ledger and its registry hold for the anchor and the legs the
    anchor names. Read-only.

    A route's side (V0684 84-RR) also reads the route's legs other sides found (`found_ids`), each by its exact id and
    nothing searched from it, finds the route's refund leg by its memo where this frame is the route's gateway
    (_refund_legs), and names the legs it found itself (`found`) for the other sides' next round."""
    reads: Dict[str, Any] = {}
    evs = await _events(r, kind, [anchor], reads)
    tids, swaps, routes = set(), set(), set()
    if kind in ("transaction_id", "transfer_id"):
        tids.add(anchor)
    (swaps if kind == "swap_id" else routes if kind == "route_id" else set()).add(anchor)
    if kind == "route_id":
        tids.update(found_ids_of(found_ids))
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
    if kind == "route_id":
        keys.append(fee_back_message(anchor))       # the route's fee-back, on the origin's TEG
    rows: List[Dict[str, Any]] = []
    teg_said: Dict[str, Any] = {}
    try:
        if tids or keys:
            rows, teg_said = await r.rows_read(transaction_ids=sorted(tids), attached_messages=keys)
    except Exception as e:  # noqa: BLE001
        reads["teg"] = str(e)[:200]
    legs: List[Dict[str, Any]] = []
    memo_read: Optional[Dict[str, Any]] = None
    if kind == "route_id" and not reads.get("teg"):
        legs, memo_read, more = await _refund_legs(r, anchor, evs, rows, reads)
        new = sorted({str(t["transfer_id"]) for t in legs if t.get("transfer_id")} - tids)
        if new:
            evs += [e for e in await _events(r, "transaction_id", new, reads) if e not in evs]
        had = {(x.get("transaction_id"), x.get("type"), x.get("sender"), x.get("receiver")) for x in rows}
        rows += [x for x in more if (x.get("transaction_id"), x.get("type"), x.get("sender"), x.get("receiver")) not in had]
    seen, uniq = set(), []
    for e in evs:
        k = e.get("id") or e.get("idempotency_key") or (e.get("event_type"), e.get("timestamp"), e.get("aggregate_id"))
        if k not in seen:
            seen.add(k)
            uniq.append({x: e.get(x) for x in ("id", "event_type", "aggregate_id", "timestamp", "idempotency_key", "data")})
    out = {"frame": r.frame, "kind": kind, "anchor": anchor, "rows": rows, "events": uniq, "dead_letters": dls,
           "sagas": sagas, "fee_collector": teg_said.get("fee_collector"),
           "reads": {"teg": reads.get("teg") or "ok", "store": reads.get("store") or "ok",
                     "registry": "; ".join(registry_failed) or "ok",
                     **({"store_truncated": True} if reads.get("store_truncated") else {}),
                     **({"messages_truncated": True} if teg_said.get("messages_truncated") else {})}}
    if kind == "route_id":
        out.update({"refund_legs": legs, "refund_leg_read": memo_read, "found": _route_found(anchor, uniq, dls, legs)})
    return out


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
        # V0684 84-RR: a route's refund legs found by their memo (one per transfer, whichever side found it) and the
        # memo reads the gateways' sides made
        self.refund_legs: List[Dict[str, Any]] = []
        self.memo_reads: List[Dict[str, Any]] = []
        seen_r, seen_e, seen_d, seen_l = set(), set(), set(), set()
        for s in sides:
            # the account the side's TEG pays its fee collector's payments from (V0684 84-RR); a TEG that names none
            # pays from the default one
            fee_collector = str(s.get("fee_collector") or "").strip() or FEE_COLLECTOR
            for t in s.get("refund_legs") or []:
                if t.get("transfer_id") and t["transfer_id"] not in seen_l:
                    seen_l.add(t["transfer_id"])
                    self.refund_legs.append({**t, "_frame": s.get("frame")})
            if s.get("refund_leg_read"):
                self.memo_reads.append({**s["refund_leg_read"], "side": _side_name(s)})
            for r in s.get("rows") or []:
                k = (r.get("transaction_id"), r.get("type"), r.get("sender"), r.get("receiver"), r.get("attached_message"))
                if k not in seen_r:
                    seen_r.add(k)
                    self.rows.append({**r, "_frame": s.get("frame"), "_fee_collector": fee_collector})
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
        # V0684 84-RR: a read that reached its cap read only part of what it asked, and what lies past the cap is never
        # claimed absent
        for s in sides:
            rd, name = s.get("reads") or {}, _side_name(s)
            if rd.get("store_truncated"):
                self.unread.append(f"{name}: the store's read by id reached its cap, so not every event was read")
            if rd.get("messages_truncated"):
                self.unread.append(f"{name}: the TEG's read by attached message reached its cap, so not every row was read")
            if (s.get("refund_leg_read") or {}).get("truncated"):
                self.unread.append(f"{name}: the TEG's read under the route's refund memo reached its cap, so the latest "
                                   "transfers under it were not read")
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
    legs = [t for t in f.refund_legs if t.get("memo") == refund_memo(rid) and t.get("receiver") == origin]
    elsewhere = [t for t in f.refund_legs if t.get("memo") == refund_memo(rid) and t.get("receiver") != origin]
    if not evs and not dls:
        return _verdict("route_id", rid, missing=[] if f.failed & {"store", "registry"} else [
            "the route's record: no ledger event and no parked delivery for it on the frames read"], facts=f, local=local)
    ingress = next((h.get("tid") for h in d.get("hops") or [] if isinstance(h, dict) and h.get("role") == "ingress"), None)
    missing, checks, notes = [], [], []
    # a side answered without `found` came from a registry that does not read a route's legs by id (V0684 84-RR): the
    # legs the other sides found were not read there
    if any(s.get("found") for s in f.sides):
        notes += [f"{_side_name(s)}: its registry does not read a route's legs by id, so the legs the other sides found "
                  "were not read there" for s in f.sides if "found" not in s]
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
    # the refunds: a parked delivery that names its refund, and (V0684 84-RR) a refund leg its gateway's TEG holds under
    # the route's memo; one transfer is one refund, whichever records name it
    refunds: Dict[str, Dict[str, Any]] = {}
    for x in dls:
        if x.get("resolution_tx") and x.get("status") == "refunded" and (x.get("origin_did") in (None, origin)):
            refunds.setdefault(str(x["resolution_tx"]), {})["dl"] = x
    for t in legs:
        refunds.setdefault(str(t["transfer_id"]), {})["leg"] = t
    for t in elsewhere:
        notes.append(f"the transfer {t.get('transfer_id')} under the route's refund memo went to {t.get('receiver')}, not "
                     f"to the route's payer: it is not counted")
    for x in dls:
        if x.get("resolution_tx") and x.get("status") != "refunded":
            notes.append(f"the parked delivery was resolved ({x.get('status')}) by {x['resolution_tx']}, not as a refund")
    returned = ZERO
    moved = 0
    went_out: List[str] = []
    for tid, src in refunds.items():
        x, leg = src.get("dl"), src.get("leg")
        sender = (leg or {}).get("sender") or (x or {}).get("parked_at_did")
        back = f.row(tid=tid, type="cross_teg_receive", receiver=origin) or next(
            (r for r in f.rows if r.get("transaction_id") == tid and r.get("receiver") == origin
             and r.get("type") != "cross_teg_send"), None)
        out = f.row(tid=tid, type="cross_teg_send") or f.row(tid=tid, sender=sender)
        if leg is not None:
            checks.append(_check(f"the refund leg {tid} carries the route's memo (TEG)", True, leg["_frame"]))
            if x is None and str(leg.get("status") or "") in _LEG_UNDONE and not (back and back.get("status") == _DONE):
                # a stale two-phase record is marked failed even when its credit landed: only a credit read and not
                # completed says that nothing moved
                st = leg.get("status")
                notes.append(f"the refund leg {tid} reads {st} on the gateway's TEG and its credit to {origin} reads "
                             f"{back.get('status')}: nothing moved on it" if back is not None else
                             f"the refund leg {tid} reads {st} on the gateway's TEG and no credit of it to {origin} was "
                             f"read: it is not counted, though a leg can read {st} after its credit landed")
                continue
        moved += 1
        went_out.append(tid)
        checks += [_check(f"the refund {tid} left the gateway (TEG)", out is not None and out.get("status") == _DONE,
                          out and out["_frame"]),
                   _check(f"the refund {tid} reached {origin} (TEG)", back is not None and back.get("status") == _DONE,
                          back and back["_frame"]),
                   _check(f"the refund {tid} in the ledger", f.ledger_has(tid))]
        if x is not None:
            checks.append(_check(f"the parked delivery names the refund {tid} (registry)", True))
        if back is None:
            missing.append(f"the origin's TEG: the refund {tid} credited to {origin} ({_where(origin)})")
        elif back.get("status") == _DONE:
            with localcontext(CTX):
                returned += dec(back.get("amount"))
                fees += dec(back.get("fee"))
        if out is None:
            missing.append(f"the gateway's TEG: the refund {tid} sent from {sender}")
        if not f.ledger_has(tid):
            missing.append(f"the ledger event of the refund {tid}")
    # the fee-back (V0684 84-RR): the fees a returned route cost its payer, paid back from the origin frame's fee collector
    # under ref:fee-back:route-<route>; it moves on the origin's TEG only, and the route's event names it by id. A
    # transfer's message is free text, so a row found by the message counts only when the fee collector of the TEG that
    # holds it sent it
    fb_hops = [h for h in d.get("hops") or [] if isinstance(h, dict) and h.get("role") == "fee-back"]
    fb_ids = {str(h["tid"]) for h in fb_hops if h.get("tid") and h.get("tid") != "returned"}
    fb_msg = fee_back_message(rid)
    fb_rows: Dict[str, Dict[str, Any]] = {}
    for r in f.rows:
        tid = str(r.get("transaction_id"))
        if r.get("receiver") != origin or (tid not in fb_ids and r.get("attached_message") != fb_msg):
            continue
        if tid in fb_ids or r.get("sender") == r.get("_fee_collector"):
            fb_rows.setdefault(tid, r)
        else:
            notes.append(f"the transfer {tid} to {origin} carries the route's fee-back message but was sent by "
                         f"{r.get('sender')}, not by the fee collector of the TEG that holds it: it is not counted")
    for tid, r in fb_rows.items():
        done = r.get("status") == _DONE
        checks.append(_check(f"the fee-back {tid} reached {origin} (TEG)", done, r["_frame"]))
        if done:
            with localcontext(CTX):
                returned += dec(r.get("amount"))
        else:
            notes.append(f"the fee-back {tid} reads {r.get('status')} on the origin's TEG: it is not counted")
    if not fb_rows:
        for h in fb_hops:
            if not h.get("tid"):
                notes.append(f"the route's event says its fees did not go back to {origin}: no fee-back is counted")
            elif "teg" not in f.failed:
                named = (f"says was paid to {origin}" if h.get("tid") == "returned"
                         else f"names ({h['tid']}), paid to {origin}")
                missing.append(f"the origin's TEG: the fee-back the route's event {named} under {fb_msg} ({_where(origin)})")
    status = d.get("status")
    delivered = status == "settled" or bool(f.of("FxRouteSettled", route_id=rid))
    open_dl = [x for x in dls if not x.get("resolution_tx")]
    if moved:
        # a delivery still parked beside a refund that went out: resolved by a refund of its own, it would pay twice
        by = ("the refund " if len(went_out) == 1 else "the refunds ") + ", ".join(went_out)
        notes += [f"the parked delivery ({x.get('status')}, {x.get('phase')}) is still open, though {by} went out to "
                  f"{origin}: resolve it as returned by {by}, since refunding it would return the payment a second time"
                  for x in open_dl]
    else:
        if open_dl:
            missing.append(f"a final state: the delivery is parked ({open_dl[0].get('status')}, "
                           f"{open_dl[0].get('phase')}), nothing has come back yet")
        elif "registry" in f.failed:
            pass            # the parked deliveries were not read: the failure is named, and nothing rests on their absence
        elif not dls and (status == "refunded" or f.of("FxRouteRefunded", route_id=rid)):
            if "teg" not in f.failed:   # a failed TEG read is named, and no refund leg is claimed absent from it
                missing.append(_no_refund_leg(f, rid, legs))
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
