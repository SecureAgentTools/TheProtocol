"""V0686 86-TX: room in a partner root's frame's cap, kept for one payout that frame has promised (a reservation).

A payout under a treaty is a currency swap whose second leg leaves THIS TEG's FX reserve, inside the cap TEG_FX_PEERS
gives the paying frame (core/fx_peers). Between the hour a payment is promised and the hour it is paid, other moves may
use the cap up and the treaty may begin to wind down. So the paying frame asks for the room when it makes the promise
(POST /api/v1/admin/fx/reservation: the act, the payee, the most it will move here), and this TEG keeps its answer in
fx_reservations, one row per payout:

  - until it is paid or closed the room counts as taken for every other move of that frame, so what that frame moved in
    the window and what it holds reserved never pass its cap together;
  - one move may name it (fx/move's `reservation_id`): to its payee, once, up to its amount. Once is one pending or
    completed move, under whatever key; a failed move frees it again. More than its amount only from free room, and
    never while the treaty winds down;
  - while the treaty winds down here, a move that names its reservation is the only new move that frame makes, and the
    reserve is read by it only while it holds one open. Once the treaty has ended here, nothing new moves.

It is given only while the treaty is active here, this frame's registry has the act switched on (the registry's own
answer, core/licence_gate; a reservation already given is kept whatever the switch says later), the payee holds an account
here, the reserve holds that much, and there is room: everything that frame moved in the window and holds reserved within
its cap; the part of it under reservations within the share of the cap the paying frame names for such work; and, for an
act that names a share of its own, that act's open reservations within it.

The paying frame names what it still holds once per licence cycle (POST /api/v1/admin/fx/reservations): the others older
than FORGET_AFTER_SECONDS are closed here (a release that never arrived), and the answer says the numbers, what became of
each reservation it named, and whether the treaty winds down on this side and until when.

V0687 87-TG, a payout that never arrived: before its frame gives the units back to who set them aside it has to know that
the payout can not run any more, and the work it was promised for still has to be paid. So the frame names its reservation
with a new id (the same route, `renew`), and in one step, under the frame's lock, the old one is closed and the same room
goes on under the new id: no payout runs under the old one any more, whatever its key, and no other move can take the room
in between. One whose payout was made or is in flight is left to it, and the answer says so. It is the same promise, so
neither the treaty, nor the switch, nor the cap is weighed again; an end of the treaty closes both. Asked again, it says the
same.

A row carries no state of its own for the payment: whether its move completed is read from the ledger each time
(teg_transactions, by the move's key), so a move that failed leaves nothing to repair. One whose process stopped before it
moved the balances stays pending there: it is written down when the frame names its reservation (settle_list), as fx/move
does when the move is asked for again (core/move_replay.write_down_stale). Every step that reads the room and writes takes
the frame's own lock first (core/fx_peers LOCK_SQL), as its moves do.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Optional, Tuple

from . import fx_peers

logger = logging.getLogger(__name__)

ACTIVE, WINDING_DOWN, ENDED, UNTOLD = "active", "winding_down", "ended", "unknown"   # how the treaty stands here
OPEN, TAKEN, PAID, CLOSED, UNKNOWN = "open", "taken", "paid", "closed", "unknown"
MAX_OPEN_DEFAULT = 500
MAX_OPEN_SENDS_DEFAULT = 100        # of them, the reservations of plain sends (90-HS): a burst of small sends never shuts out an award
FORGET_AFTER_SECONDS = 600
MAX_IDS = 2000
MAX_RENEWED = 100
NOT_HELD = "its frame no longer holds it"
WAS_PAID = "paid"
RELEASED = "released by its frame"
GOES_ON = "its room goes on as"      # ... the id of the reservation it goes on under
TREATY_ENDED = "the treaty with its frame has ended here"
# 90-HS: the reservation of a plain send of a partner root's frame. No promise and no switch of its own: it holds room under the cap
# only, from the moment the send asks until its move takes it, and it never counts for the share for work, in either direction.
SEND_ACT = "send"

_MOVE = ("SELECT 1 FROM teg_transactions t WHERE t.attached_message = 'fxref:' || r.taken_key "
         "AND t.sender_agent_id = :reserve AND t.status {status}")
_LIVE = "EXISTS (" + _MOVE.format(status="IN ('pending', 'completed')") + ")"
_PAID = "EXISTS (" + _MOVE.format(status="= 'completed'") + ")"
# what counts as reserved: not closed, and no pending or completed move has taken it (that one counts as moved)
_HELD = f"r.peer_trust_domain = :peer AND r.closed_at IS NULL AND NOT {_LIVE}"

HELD_SQL = f"SELECT r.act, COUNT(*), COALESCE(SUM(r.amount), 0) FROM fx_reservations r WHERE {_HELD} GROUP BY r.act"
WORK_MOVED_SQL = ("SELECT COALESCE(SUM(t.amount), 0) FROM fx_peer_moves m "
                  "JOIN teg_transactions t ON t.attached_message = 'fxref:' || m.idempotency_key "
                  "JOIN fx_reservations r ON r.peer_trust_domain = m.peer_trust_domain AND r.taken_key = m.idempotency_key "
                  f"WHERE m.peer_trust_domain = :peer AND m.moved_at > now() - interval '{fx_peers.WINDOW_HOURS} hours' "
                  "AND t.sender_agent_id = :reserve AND t.status IN ('pending', 'completed')"
                  f" AND r.act <> '{SEND_ACT}'")
ROW_SQL = (f"SELECT r.reservation_id, r.act, r.payee_did, r.amount, r.placed_at, r.taken_key, r.closed_at, r.close_reason, "
           f"{_LIVE} AS live, {_PAID} AS paid FROM fx_reservations r WHERE r.peer_trust_domain = :peer ")
INSERT_SQL = ("INSERT INTO fx_reservations (peer_trust_domain, reservation_id, act, payee_did, amount, placed_at) "
              "VALUES (:peer, :id, :act, :payee, :amount, now())")
GO_ON_SQL = ("INSERT INTO fx_reservations (peer_trust_domain, reservation_id, act, payee_did, amount, placed_at) "
             f"SELECT r.peer_trust_domain, :new, r.act, r.payee_did, r.amount, now() FROM fx_reservations r WHERE {_HELD} "
             "AND r.reservation_id = :old ON CONFLICT DO NOTHING")
CLOSE_SQL = f"UPDATE fx_reservations r SET closed_at = now(), close_reason = :why WHERE {_HELD} AND r.reservation_id = ANY(:ids)"
MARK_SQL = ("UPDATE fx_reservations SET taken_key = :key, taken_at = now() "
            "WHERE peer_trust_domain = :peer AND reservation_id = :id AND closed_at IS NULL")
TAKEN_SQL = ("SELECT 'fxref:' || taken_key FROM fx_reservations "
             "WHERE peer_trust_domain = :peer AND reservation_id = ANY(:ids) AND taken_key IS NOT NULL")


def max_open() -> int:
    """How many reservations one frame may hold open here (TEG_FX_RESERVATIONS_MAX, default 500): from 1 to MAX_IDS, the most one
    list can name, so a frame can always say what it still holds."""
    try:
        return min(MAX_IDS, max(1, int(os.environ.get("TEG_FX_RESERVATIONS_MAX") or MAX_OPEN_DEFAULT)))
    except ValueError:
        return MAX_OPEN_DEFAULT


def max_open_sends() -> int:
    """How many of one frame's open reservations may be plain sends (TEG_FX_SEND_RESERVATIONS_MAX, default 100): from 0, which keeps
    none for them, to max_open()."""
    try:
        return min(max_open(), max(0, int(os.environ.get("TEG_FX_SEND_RESERVATIONS_MAX") or MAX_OPEN_SENDS_DEFAULT)))
    except ValueError:
        return min(max_open(), MAX_OPEN_SENDS_DEFAULT)


def plain(value) -> str:
    """13.000000000000000000 -> 13, 0E-18 -> 0."""
    text_ = format(Decimal(str(value or 0)), "f")
    return (text_.rstrip("0").rstrip(".") if "." in text_ else text_) or "0"


def _iso(value) -> Optional[str]:
    if value is None:
        return None
    value = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def standing(db, caller: Optional[str]) -> Tuple[str, Optional[str]]:
    """How the treaty with the partner root's frame `caller` (a SPIFFE id or a bare trust domain) stands here, and why
    when it is not active: ACTIVE (a new move and a read go on), WINDING_DOWN (only a move that names its reservation),
    ENDED (nothing new: this frame's registry said that it ended), UNTOLD (nothing new either, and no end: the stop list
    cannot be read, this worker's copy of the registry's lists is missing or old, or a fresh one names the frame neither
    active nor winding down). A stop the registry placed counts from the next request on (core/partner_stop), before this
    worker's copy of the registry's lists has caught up."""
    from . import partner_fence, partner_stop
    raw = str(caller or "")
    domain = fx_peers.domain_of(raw) if raw.startswith("spiffe://") else raw.strip().lower()
    kind, stopped = partner_stop.standing(db, domain)
    if kind == partner_stop.ENDED:
        return ENDED, stopped
    if kind == partner_stop.UNREADABLE:
        return UNTOLD, stopped
    inactive = partner_fence.active_refusal(raw)
    if inactive is None:
        return (ACTIVE, None) if kind is None else (WINDING_DOWN, stopped)
    if partner_fence.draining_refusal(raw) is None:
        return WINDING_DOWN, inactive
    return UNTOLD, inactive


@dataclass(frozen=True)
class Row:
    reservation_id: str
    act: str
    payee_did: str
    amount: Decimal
    placed_at: Any
    taken_key: Optional[str]
    closed_at: Any
    close_reason: Optional[str]
    live: bool
    paid: bool

    @property
    def state(self) -> str:
        """What became of it. CLOSED says that no move took it and none can any more, so one whose move is in flight reads TAKEN until that
        move is done, also when it was closed meanwhile (close_all)."""
        if self.paid:
            return PAID
        if self.live:
            return TAKEN
        return CLOSED if self.closed_at is not None else OPEN


def _row(got) -> Row:
    return Row(str(got[0]), str(got[1]), str(got[2]), Decimal(str(got[3])), got[4], got[5], got[6], got[7], bool(got[8]),
               bool(got[9]))


def lock(db, domain: str) -> None:
    """The frame's own lock, until this transaction ends: one frame's moves and reservations are taken one at a time."""
    from sqlalchemy import text
    db.execute(text(fx_peers.LOCK_SQL), {"lock": f"teg-fx-peer:{domain}"})


def read_row(db, domain: str, reservation_id: str, *, reserve: str) -> Optional[Row]:
    from sqlalchemy import text
    got = db.execute(text(ROW_SQL + "AND r.reservation_id = :id"),
                     {"peer": domain, "id": reservation_id, "reserve": reserve}).first()
    return _row(got) if got is not None else None


@dataclass(frozen=True)
class Numbers:
    cap: Optional[Decimal]
    moved: Decimal                  # out of the reserve in the window, the cap's own count (plain sends and payouts)
    work_moved: Decimal             # the part of it that moved under a reservation
    held: Dict[str, Tuple[int, Decimal]]   # act -> (open reservations, their sum)

    @property
    def reserved(self) -> Decimal:
        return sum((amount for _n, amount in self.held.values()), Decimal("0"))

    @property
    def open(self) -> int:
        return sum(n for n, _amount in self.held.values())

    def reserved_for(self, act: str) -> Decimal:
        return self.held.get(act, (0, Decimal("0")))[1]

    @property
    def reserved_for_work(self) -> Decimal:
        return self.reserved - self.reserved_for(SEND_ACT)

    @property
    def room(self) -> Decimal:
        return max(Decimal("0"), (self.cap or Decimal("0")) - self.moved - self.reserved)

    def said(self) -> Dict[str, Any]:
        return {"window_hours": fx_peers.WINDOW_HOURS, "cap": plain(self.cap), "moved": plain(self.moved),
                "work_moved": plain(self.work_moved), "reserved": plain(self.reserved), "room": plain(self.room),
                "reserved_by_act": {act: {"open": n, "amount": plain(amount)} for act, (n, amount) in sorted(self.held.items())}}


def numbers(db, domain: str, cap: Optional[Decimal], *, reserve: str) -> Numbers:
    """What this frame moved and holds here. Raises when it cannot be read: the caller refuses or says so."""
    from sqlalchemy import text
    who = {"peer": domain, "reserve": reserve}
    held = {str(act): (int(n), Decimal(str(amount))) for act, n, amount in db.execute(text(HELD_SQL), who).all()}
    work = Decimal(str(db.execute(text(WORK_MOVED_SQL), who).scalar() or 0))
    return Numbers(cap=cap, moved=fx_peers.used_in_window(db, domain, reserve=reserve), work_moved=work, held=held)


def reserved_total(db, domain: str, *, reserve: str) -> Decimal:
    """What this frame holds reserved here: the room its other moves may not use."""
    from sqlalchemy import text
    rows = db.execute(text(HELD_SQL), {"peer": domain, "reserve": reserve}).all()
    return sum((Decimal(str(amount)) for _act, _n, amount in rows), Decimal("0"))


def has_open(db, domain: str, *, reserve: str) -> bool:
    from sqlalchemy import text
    return db.execute(text(f"SELECT 1 FROM fx_reservations r WHERE {_HELD} LIMIT 1"),
                      {"peer": domain, "reserve": reserve}).first() is not None


def open_rows(db, domain: str, *, reserve: str, limit: int = MAX_OPEN_DEFAULT) -> List[Dict[str, Any]]:
    """The reservations this frame holds open here, the oldest first."""
    from sqlalchemy import text
    got = db.execute(text(ROW_SQL + f"AND r.closed_at IS NULL AND NOT {_LIVE} ORDER BY r.placed_at, r.reservation_id LIMIT :n"),
                     {"peer": domain, "reserve": reserve, "n": int(limit)}).all()
    return [{"reservation_id": r.reservation_id, "act": r.act, "payee_did": r.payee_did, "amount": plain(r.amount),
             "placed_at": _iso(r.placed_at)} for r in map(_row, got)]


def room_refusal(n: Numbers, act: str, amount: Decimal, *, work_share_pct: Decimal,
                 act_share_pct: Optional[Decimal]) -> Optional[str]:
    """Why there is no room for a reservation of `amount`; None when there is. The sentence names every number it was
    decided with. Pure."""
    cap = n.cap or Decimal("0")
    if act == SEND_ACT:
        return None if n.moved + n.reserved + amount <= cap else (
            f"This needs {plain(amount)} of room. The cap here is {plain(cap)} in {fx_peers.WINDOW_HOURS} hours. Moved: "
            f"{plain(n.moved)}; reserved: {plain(n.reserved)}. The cap leaves {plain(n.room)}")
    work = cap * work_share_pct / Decimal("100")
    moved = f"Moved in {fx_peers.WINDOW_HOURS} hours: {plain(n.moved)}, {plain(n.work_moved)} of it for such work"
    head = (f"This needs {plain(amount)} of room. The cap here is {plain(cap)} in {fx_peers.WINDOW_HOURS} hours and such work "
            f"may use {plain(work)} of it. {moved}; reserved: {plain(n.reserved)}")
    if n.moved + n.reserved + amount > cap:
        return f"{head}. The cap leaves {plain(n.room)}"
    if n.work_moved + n.reserved_for_work + amount > work:
        return f"{head}. The part for such work leaves {plain(max(Decimal('0'), work - n.work_moved - n.reserved_for_work))}"
    if act_share_pct is not None:
        own, mine = work * act_share_pct / Decimal("100"), n.reserved_for(act)
        if mine + amount > own:
            return (f"{head}, {plain(mine)} of it for {act}, which may hold {plain(own)} at once. That leaves "
                    f"{plain(max(Decimal('0'), own - mine))}")
    return None


def payee_refusal(db, payee: str, *, reserve: str, fee_collector: str, treasury: str) -> Optional[Tuple[int, str]]:
    """(status, sentence) when a reservation may not name this payee: fx/move's own rule for a partner root's frame
    without the fee collector (an agent that holds an account here, never a system account)."""
    from ..database.models import AgentTEGProfile
    if payee == fee_collector or payee.startswith("@") or fx_peers.shape_refusal(
            reserve, payee, reserve=reserve, fee_collector=fee_collector, treasury=treasury):
        return 403, "a reservation names an agent as its payee, never a system account"
    if db.query(AgentTEGProfile.agent_id).filter(AgentTEGProfile.agent_id == payee).first() is None:
        return 404, "the payee holds no account on this TEG"
    return None


def _refuse(status: int, why: Optional[str], *, code=None) -> None:
    from .error_handling import ErrorCode, TEGException
    raise TEGException(status_code=status, error_code=code or ErrorCode.VALIDATION_INVALID_INPUT,
                       message=f"fx/reservation: {why}; nothing was reserved")


def place(db, caller: str, cap: Optional[Decimal], *, reservation_id: str, act: str, payee: str, amount: Decimal,
          work_share_pct: Decimal, act_share_pct: Optional[Decimal], reserve: str, pool_balance) -> Dict[str, Any]:
    """Keep room for one payout of the partner root's frame `caller` (its SPIFFE id), or say why not. The route has checked
    the frame, the switch and the payee; the treaty is asked again under the frame's lock, which a stop for a treaty that
    ended takes too, so no reservation is placed after that stop closed the others. The same id with the same values is
    answered again; with other values, or once it was paid or closed, it is refused: an id is used once. `pool_balance`
    reads the reserve's balance: it is asked, not set aside."""
    from sqlalchemy import text
    from .error_handling import ErrorCode
    domain = fx_peers.domain_of(caller) or ""
    lock(db, domain)
    how, why = standing(db, caller)
    if how != ACTIVE:
        db.rollback()
        _refuse(403, why, code=ErrorCode.AUTH_INSUFFICIENT_PERMISSIONS)
    kept = read_row(db, domain, reservation_id, reserve=reserve)
    if kept is not None:
        if (kept.act, kept.payee_did, kept.amount) != (act, payee, amount):
            db.rollback()
            _refuse(409, f"reservation {reservation_id} is kept for another payout")
        if kept.state != OPEN:
            db.rollback()
            _refuse(409, f"reservation {reservation_id} is {kept.state}"
                         + (f" ({kept.close_reason})" if kept.state == CLOSED and kept.close_reason else ""))
        out = {"reservation": _said(kept), "room": numbers(db, domain, cap, reserve=reserve).said()}
        db.commit()
        return out
    now = numbers(db, domain, cap, reserve=reserve)
    if now.open >= max_open():
        db.rollback()
        _refuse(429, f"{domain} holds {now.open} reservations open here, and at most {max_open()} are kept at once",
                code=ErrorCode.SYS_RATE_LIMIT_EXCEEDED)
    if act == SEND_ACT and now.held.get(SEND_ACT, (0, None))[0] >= max_open_sends():
        db.rollback()
        _refuse(429, f"{domain} holds {now.held.get(SEND_ACT, (0, None))[0]} reservations of plain sends open here, and at most "
                     f"{max_open_sends()} are kept at once", code=ErrorCode.SYS_RATE_LIMIT_EXCEEDED)
    why = room_refusal(now, act, amount, work_share_pct=work_share_pct, act_share_pct=act_share_pct)
    if why:
        db.rollback()
        logger.warning(f"[TEG-FX-RESERVE] no room for {domain}: {why}")
        _refuse(429, why, code=ErrorCode.SYS_RATE_LIMIT_EXCEEDED)
    pool = Decimal(str(pool_balance()))
    if pool < amount:
        db.rollback()
        _refuse(409, f"this TEG's FX reserve does not hold {plain(amount)} now")
    db.execute(text(INSERT_SQL), {"peer": domain, "id": reservation_id, "act": act, "payee": payee, "amount": amount})
    placed = read_row(db, domain, reservation_id, reserve=reserve)
    out = {"reservation": _said(placed), "room": numbers(db, domain, cap, reserve=reserve).said()}
    db.commit()
    logger.info(f"[TEG-FX-RESERVE] {domain} holds {plain(amount)} for {act} ({reservation_id}) to {payee}")
    return out


def _said(row: Row) -> Dict[str, Any]:
    return {"reservation_id": row.reservation_id, "act": row.act, "payee_did": row.payee_did, "amount": plain(row.amount),
            "placed_at": _iso(row.placed_at), "state": row.state}


def move_refusal(row: Optional[Row], reservation_id: str, *, key: str, payee: str, amount: Decimal,
                 winding_down: bool) -> Optional[Tuple[int, str]]:
    """(status, sentence) when a move that names this reservation may not take it; None when it may. 409 only when the move
    under this very `key` has taken it: that attempt may still complete, or has just done so, and the frame asks again under
    the key. Every other refusal is a 403: nothing moved and nothing will under this key, so the paying frame returns its
    first leg. The amount past the reservation is the cap's to decide while the treaty is active, and refused while it winds
    down. Pure."""
    if row is None:
        return 403, f"this TEG keeps no reservation {reservation_id} for that frame"
    if row.live and row.taken_key == key:
        return 409, (f"the move under this key has taken reservation {reservation_id} and "
                     f"{'is done' if row.paid else 'is in flight'}; ask again under the same key")
    if row.state == PAID:
        return 403, f"reservation {reservation_id} was paid already (move {row.taken_key})"
    if row.state == TAKEN:
        return 403, f"a move under reservation {reservation_id} is in flight (move {row.taken_key})"
    if row.state == CLOSED:
        return 403, f"reservation {reservation_id} is closed ({row.close_reason or 'no reason kept'})"
    if row.payee_did != payee:
        return 403, f"reservation {reservation_id} is kept for another payee"
    if winding_down and amount > row.amount:
        return 403, (f"reservation {reservation_id} keeps {plain(row.amount)} and the move asks {plain(amount)}: while the "
                     f"treaty winds down only the amount it keeps moves")
    return None


def mark(db, domain: str, reservation_id: str, key: str) -> None:
    """Name the move that takes the reservation, in the move's own first commit (fx_peers.take_within_cap)."""
    from sqlalchemy import text
    done = db.execute(text(MARK_SQL), {"key": key, "peer": domain, "id": reservation_id})
    if done.rowcount != 1:
        raise RuntimeError("the reservation could not be marked")


def settle_list(db, domain: str, cap: Optional[Decimal], *, close: Iterable[str], holds: Optional[Iterable[str]],
                reserve: str, renew: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Close what the frame releases (`close`), and, with the whole list of what it still holds (`holds`), the others that
    are older than FORGET_AFTER_SECONDS; a reservation a move has taken is left to that move, and one whose move completed
    is put away as paid. Each one `renew` names is closed as well, and its room goes on under the id beside it. Returns the
    numbers and what each named reservation is now."""
    from sqlalchemy import text
    from .move_replay import write_down_stale
    goes_on = {str(old): str(new) for old, new in (renew or {}).items()}
    closing = sorted({str(i) for i in close or ()} | set(goes_on))
    kept = None if holds is None else sorted({str(i) for i in holds})
    named = sorted(set(closing) | set(kept or ()) | set(goes_on.values()))
    lock(db, domain)
    who = {"peer": domain, "reserve": reserve}
    done = 0
    # the paying swap stopped asking long ago, so nobody but this list would ever end a move that its process left pending
    write_down_stale(db, db.execute(text(TAKEN_SQL), {"peer": domain, "ids": named}).scalars().all())
    db.execute(text(f"UPDATE fx_reservations r SET closed_at = now(), close_reason = :why "
                    f"WHERE r.peer_trust_domain = :peer AND r.closed_at IS NULL AND {_PAID}"), {**who, "why": WAS_PAID})
    renewed = 0
    for old, new in sorted(goes_on.items()):
        if db.execute(text(GO_ON_SQL), {**who, "old": old, "new": new}).rowcount:   # only one that is still held, and only under an unused id
            renewed += db.execute(text(CLOSE_SQL), {**who, "why": f"{GOES_ON} {new}", "ids": [old]}).rowcount
            logger.info(f"[TEG-FX-RESERVE] {domain}: a payout under {old} never arrived, its room goes on as {new}")
    if closing:
        done += db.execute(text(CLOSE_SQL), {**who, "why": RELEASED, "ids": closing}).rowcount
    forgotten = 0
    if kept is not None:
        forgotten = db.execute(text(
            f"UPDATE fx_reservations r SET closed_at = now(), close_reason = :why WHERE {_HELD} "
            f"AND NOT (r.reservation_id = ANY(:ids)) AND r.placed_at < now() - interval '{FORGET_AFTER_SECONDS} seconds'"),
            {**who, "why": NOT_HELD, "ids": kept}).rowcount
    rows = {r.reservation_id: r for r in map(_row, db.execute(text(ROW_SQL + "AND r.reservation_id = ANY(:ids)"),
                                                              {**who, "ids": named}).all())} if named else {}
    out = {"room": numbers(db, domain, cap, reserve=reserve).said(), "closed": int(done), "forgotten": int(forgotten), "renewed": int(renewed),
           "reservations": {i: ({"state": rows[i].state, "reason": rows[i].close_reason if rows[i].state == CLOSED else None,
                                 "move": rows[i].taken_key if rows[i].state in (PAID, TAKEN) else None}
                                if i in rows else {"state": UNKNOWN, "reason": None, "move": None}) for i in named}}
    db.commit()
    if forgotten:
        logger.warning(f"[TEG-FX-RESERVE] closed {forgotten} reservation(s) {domain} no longer holds")
    return out


def close_all(db, domains: Iterable[str], *, reason: str = TREATY_ENDED) -> int:
    """Close every reservation of these frames, in the caller's transaction (a treaty that ended here). One whose move is
    in flight is closed as well: the move itself runs on, and counts as the payment when it completes."""
    from sqlalchemy import text
    done = 0
    for domain in sorted({str(d or "").strip().lower() for d in domains} - {""}):
        lock(db, domain)
        done += db.execute(text("UPDATE fx_reservations SET closed_at = now(), close_reason = :why "
                                "WHERE peer_trust_domain = :peer AND closed_at IS NULL"),
                           {"peer": domain, "why": reason}).rowcount
    return done


def utc(epoch) -> Optional[str]:
    """An epoch time as ISO 8601 in UTC; None for none."""
    try:
        return datetime.fromtimestamp(float(epoch), tz=timezone.utc).isoformat() if epoch else None
    except (TypeError, ValueError, OverflowError, OSError):
        return None


__all__ = ["ACTIVE", "WINDING_DOWN", "ENDED", "UNTOLD", "OPEN", "TAKEN", "PAID", "CLOSED", "UNKNOWN", "FORGET_AFTER_SECONDS", "MAX_IDS",
           "MAX_RENEWED", "max_open", "plain", "standing", "lock", "read_row", "numbers", "reserved_total", "has_open", "open_rows",
           "room_refusal", "payee_refusal", "place", "move_refusal", "mark", "settle_list", "close_all", "utc"]
