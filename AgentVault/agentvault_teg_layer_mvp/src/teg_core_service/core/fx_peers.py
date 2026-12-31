"""V0682 82-S1 (D32 B, F16): the frames that may pay out of this TEG's FX reserve, and how much.

Every frame this TEG trusts counted as a peer on its FX routes (GET fx/reserve and POST fx/move, the default
TEG_PEER_ADMIN_ROUTES), and the FX mover needs the reserve on one side only: any trusted frame, a regulator frame
included, could move a local agent's units into the reserve and take reserve units to any local account. A swap's
paying frame needs neither. On the receiving frame's TEG it reads the reserve (the pool's price), pays the receiver out
of the reserve and pays the fee collector out of it; its own legs (the payer's lock, the refund) run on its own TEG. So
each TEG names its FX peers, each with a cap:

    TEG_FX_PEERS = "<trust domain>=<cap>,..."      e.g. on EU's TEG: asia.theprotocol.cloud=20000

  - a frame it does not name may call neither FX route (core/internal_auth refuses it, as the admin scope refuses);
  - a named frame may read the reserve, and may move units only OUT of the reserve, to an agent or to the fee
    collector: never into the reserve, never from an agent, never to the treasury or another system account (403);
  - its moves out of the reserve in any 24 hours stay within its cap, in this TEG's units (429 past it). A cap of 0
    names a frame that may read the reserve and move nothing.
The cap counts from the ledger. fx_peer_moves names the frame that asked for each move (by the move's key, fx/move's
fxref:<key>), and only the pending and completed moves out of the reserve count, so a failed move frees its amount and a
replay counts once (a replay is answered before this check; one that races its first attempt is not counted against
itself and meets that attempt's row at the transfer: 409 while it is in flight). One frame's moves are taken one at a time (an advisory lock per frame,
held until the move's first commit), so concurrent moves cannot pass the cap together.

Unset or empty: no FX peer. This frame's own identities are no peers: their moves are neither capped nor counted.
TEG_ADMIN_SCOPE_MODE applies as on every admin route: shadow logs what enforce would refuse and lets it through (and
still records each move, so the cap starts from the truth when enforce follows); off is the old rule. V0685 85-B2: a
partner root's frame (TEG_FX_PARTNERS, core/partner_fence) is held to these rules in every mode.
V0686 86-TX: a partner root's frame may ask for room in its cap for a payout it has promised (a reservation,
core/fx_reservations): what it holds reserved counts as taken for its other moves, and a move that names its reservation
uses that room, once. A frame that holds none is counted as before.
"""
from __future__ import annotations

import logging
import os
from decimal import Decimal, InvalidOperation
from typing import Dict, Optional, Tuple

logger = logging.getLogger(__name__)

FX_ROUTES = frozenset({("GET", "/api/v1/admin/fx/reserve"), ("POST", "/api/v1/admin/fx/move"), ("POST", "/api/v1/admin/fx/move/outcome"),
                       ("POST", "/api/v1/admin/fx/reservation"), ("POST", "/api/v1/admin/fx/reservations")})   # V0686 86-TX
WINDOW_HOURS = 24

USED_SQL = ("SELECT COALESCE(SUM(t.amount), 0) FROM fx_peer_moves m "
            "JOIN teg_transactions t ON t.attached_message = 'fxref:' || m.idempotency_key "
            f"WHERE m.peer_trust_domain = :peer AND m.moved_at > now() - interval '{WINDOW_HOURS} hours' "
            "AND m.idempotency_key <> :key AND t.sender_agent_id = :reserve AND t.status IN ('pending', 'completed')")
RECORD_SQL = ("INSERT INTO fx_peer_moves (idempotency_key, peer_trust_domain, moved_at) VALUES (:key, :peer, now()) "
              "ON CONFLICT (idempotency_key) DO UPDATE SET peer_trust_domain = EXCLUDED.peer_trust_domain, "
              "moved_at = EXCLUDED.moved_at")
LOCK_SQL = "SELECT pg_advisory_xact_lock(hashtext(:lock))"
# V0685 85-B2: the frame that asked for the move under a key (None: no frame did, this frame's own callers record nothing)
RECORDED_SQL = "SELECT peer_trust_domain FROM fx_peer_moves WHERE idempotency_key = :key"

_BAD_ENTRIES: set = set()


def named() -> Dict[str, Decimal]:
    """{trust domain: cap} from TEG_FX_PEERS, read on every call. An entry without "=<cap>", or whose cap is not a number
    of 0 or more, names no peer (logged once)."""
    out: Dict[str, Decimal] = {}
    for item in (os.environ.get("TEG_FX_PEERS") or "").split(","):
        item = item.strip()
        if not item:
            continue
        domain, sep, raw = item.partition("=")
        domain = domain.strip().lower()
        cap: Optional[Decimal] = None
        if sep:
            try:
                cap = Decimal(raw.strip())
            except (InvalidOperation, ValueError):
                cap = None
        if not domain or cap is None or not cap.is_finite() or cap < 0:
            if item not in _BAD_ENTRIES:
                _BAD_ENTRIES.add(item)
                logger.error(f"[TEG-FX-PEER] TEG_FX_PEERS entry {item!r} names no peer: write <trust domain>=<cap>, the "
                             f"cap a number of 0 or more (this TEG's units per {WINDOW_HOURS} hours)")
            continue
        out[domain] = cap
    return out


def domain_of(spiffe_id: Optional[str]) -> Optional[str]:
    if not spiffe_id or not spiffe_id.startswith("spiffe://"):
        return None
    return spiffe_id[len("spiffe://"):].split("/", 1)[0].lower() or None


def is_fx_route(method: str, path: str) -> bool:
    return ((method or "").upper(), (path or "").rstrip("/") or "/") in FX_ROUTES


def names(spiffe_id: Optional[str]) -> bool:
    """True when this TEG names the caller's frame as an FX peer (with any cap, 0 included)."""
    return (domain_of(spiffe_id) or "") in named()


def note_caller(request, relation: str, spiffe_id: Optional[str]) -> None:
    """Leave the admin check's answer on the request for the FX mover (core/internal_auth calls this)."""
    try:
        request.state.teg_caller = {"relation": relation, "spiffe": spiffe_id}
    except Exception:  # noqa: BLE001  a request without state is a direct call: no peer
        pass


def peer_of(request) -> Optional[Tuple[str, Optional[Decimal]]]:
    """(frame, cap) when the admin check found the caller a peer frame (cap None: a frame this TEG does not name, which
    only shadow lets this far). None for this frame's own callers, the shared key, a direct call, and the scope off."""
    try:
        caller = getattr(request.state, "teg_caller", None) if request is not None else None
    except Exception:  # noqa: BLE001
        caller = None
    if not isinstance(caller, dict) or caller.get("relation") != "peer":
        return None
    domain = domain_of(caller.get("spiffe"))
    return (domain, named().get(domain)) if domain else None


def _enforcing(domain: Optional[str] = None) -> bool:
    """True under TEG_ADMIN_SCOPE_MODE=enforce, and always for a partner root's frame (V0685 85-B2: core/partner_fence;
    its shape rule and its cap hold in every scope mode)."""
    from .internal_auth import admin_scope_mode
    if domain:
        from .partner_fence import is_partner_domain
        if is_partner_domain(domain):
            return True
    return admin_scope_mode() == "enforce"


def _system_account(did: str) -> bool:
    from ..database.home_frame_resolver import is_system_account
    return is_system_account(did) or "teg_system_" in (did or "").lower()


def shape_refusal(from_did: str, to_did: str, *, reserve: str, fee_collector: str, treasury: str) -> Optional[str]:
    """Why a peer frame may not make this move; None when it may (out of the reserve, to an agent or the fee collector)."""
    if from_did != reserve:
        return "a peer frame may move units only out of this TEG's FX reserve, never into it and never from an account"
    if to_did == fee_collector:
        return None
    if not to_did or to_did in (reserve, treasury) or _system_account(to_did):
        return "a peer frame may pay out of this TEG's FX reserve only to an agent or to the fee collector"
    return None


def refuse_shape(peer: Tuple[str, Optional[Decimal]], why: str) -> None:
    """Enforce: refuse the move (403, before anything is read or moved). Shadow: log what enforce would refuse."""
    from .error_handling import ErrorCode, TEGException
    domain = peer[0]
    if _enforcing(domain):
        logger.warning(f"[TEG-FX-PEER] REFUSED {domain}: {why}")
        raise TEGException(status_code=403, error_code=ErrorCode.AUTH_INSUFFICIENT_PERMISSIONS,
                           message=f"fx/move: {why}; nothing was moved")
    logger.warning(f"[TEG-FX-PEER] WOULD-DENY {domain}: {why}")


def take_within_cap(db, peer: Tuple[str, Optional[Decimal]], key: str, amount: Decimal, *, reserve: str,
                    moving_out: bool, payee: str = "", reservation: str = "", winding_down: bool = False) -> None:
    """The last step before a peer frame's move: take the frame's lock, read what it moved out of the reserve in the last
    24 hours under its other keys, refuse a move out of the reserve past its cap (429), and record which frame asked for
    this move. The lock
    and the record are committed by the transfer's first commit (TransactionCRUD.create_transfer), so nothing may commit
    between this step and the transfer. A cap or a record that cannot be read or written refuses the move (503) under
    enforce; shadow logs it and goes on.

    V0686 86-TX: what the frame holds reserved (core/fx_reservations) counts as taken. A move that names its
    `reservation` uses that room: to its `payee`, once, and while the treaty winds down not past its amount (403
    otherwise; 409 only while the move under this very key has it, core/fx_reservations.move_refusal); its row names the
    move in the same commit as the record."""
    from sqlalchemy import text
    from . import fx_reservations
    from .error_handling import ErrorCode, TEGException
    domain, cap = peer
    enforce = _enforcing(domain)
    row = None
    try:
        db.execute(text(LOCK_SQL), {"lock": f"teg-fx-peer:{domain}"})
        used = Decimal(str(db.execute(text(USED_SQL), {"peer": domain, "reserve": reserve, "key": key}).scalar() or 0))
        reserved = fx_reservations.reserved_total(db, domain, reserve=reserve)
        if reservation:
            row = fx_reservations.read_row(db, domain, reservation, reserve=reserve)
    except Exception as exc:  # noqa: BLE001  fail closed
        db.rollback()
        logger.error(f"[TEG-FX-PEER] the cap of {domain} could not be read: {type(exc).__name__}: {str(exc)[:160]}")
        if enforce:
            raise TEGException(status_code=503, error_code=ErrorCode.SYS_DATABASE_ERROR,
                               message="fx/move: this frame's FX cap could not be read; nothing was moved. Try again shortly.")
        return
    if reservation:
        refused = fx_reservations.move_refusal(row, reservation, key=key, payee=payee, amount=amount, winding_down=winding_down)
        if refused:
            db.rollback()
            status, why = refused
            logger.warning(f"[TEG-FX-RESERVE] REFUSED a move of {domain} ({status}): {why}")
            raise TEGException(status_code=status, error_code=ErrorCode.AUTH_INSUFFICIENT_PERMISSIONS if status == 403
                               else ErrorCode.VALIDATION_INVALID_INPUT,
                               message=f"fx/move: {why}" + ("; nothing was moved" if status == 403 else ""))
        reserved -= row.amount   # its own room is what this move uses
    if moving_out and (cap is None or used + reserved + amount > cap):
        why = (f"{domain} is not named as an FX peer of this TEG (TEG_FX_PEERS)" if cap is None else
               f"{domain}'s cap on this TEG's FX reserve is {cap} per {WINDOW_HOURS} hours: it moved {used}"
               + (f", holds {fx_reservations.plain(reserved)} reserved for other payouts" if reserved else "")
               + f" and asked {amount}")
        if enforce:
            db.rollback()
            logger.warning(f"[TEG-FX-PEER] REFUSED {why}")
            raise TEGException(status_code=429, error_code=ErrorCode.SYS_RATE_LIMIT_EXCEEDED,
                               message=f"fx/move: {why}; nothing was moved")
        logger.warning(f"[TEG-FX-PEER] WOULD-DENY {why}")
    try:
        db.execute(text(RECORD_SQL), {"key": key, "peer": domain})
        if reservation:
            fx_reservations.mark(db, domain, reservation, key)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        logger.error(f"[TEG-FX-PEER] the move of {domain} could not be recorded: {type(exc).__name__}: {str(exc)[:160]}")
        if enforce:
            raise TEGException(status_code=503, error_code=ErrorCode.SYS_DATABASE_ERROR,
                               message="fx/move: this frame's move could not be recorded; nothing was moved. Try again shortly.")


def used_in_window(db, domain: str, *, reserve: str) -> Decimal:
    """V0685 85-B3: what the peer frame `domain` took out of the reserve in the last WINDOW_HOURS (the cap's own count,
    take_within_cap). Raises when it cannot be read: the caller says so."""
    from sqlalchemy import text
    got = db.execute(text(USED_SQL), {"peer": str(domain or "").strip().lower(), "reserve": reserve, "key": ""}).scalar()
    return Decimal(str(got or 0))


def recorded_by(db, key: str) -> Optional[str]:
    """V0685 85-B2: the trust domain fx_peer_moves names for the move under `key`, lower-cased; None when no frame asked
    for it. Raises when the record cannot be read: the caller refuses."""
    from sqlalchemy import text
    got = db.execute(text(RECORDED_SQL), {"key": key}).scalar()
    return str(got).strip().lower() if got else None


__all__ = ["FX_ROUTES", "WINDOW_HOURS", "named", "domain_of", "is_fx_route", "names", "note_caller", "peer_of",
           "shape_refusal", "refuse_shape", "take_within_cap", "used_in_window", "recorded_by"]
