"""V0682 82-FH: the funds hold's admin routes on this TEG (core/funds_hold), mounted under /api/v1/admin.

The registry is the only caller (its own frame's identity: the admin scope lets no peer and no other owner reach these
routes). It keeps the act behind each call, the person who placed, renewed, released or escalated a hold, why, and the
presence proof, and names that act here (act_id); a repeated act is answered from the row it wrote. None of these routes
moves a unit (core/ledger_gate NO_VALUE): they write the hold rows the route checks and the database check read.

  POST /funds-holds                        place: the whole account (no amount) or a stated amount, until expires_at
  POST /funds-holds/{hold_id}/renew        a later end
  POST /funds-holds/{hold_id}/release      the end of the hold (released, expired, resolved); answers in every mode
  POST /funds-holds/{hold_id}/escalate     the most the drain into the treasury may take out of the held account,
                                           for one named slash (slash_ref)
  GET  /funds-holds?agent_id=              an account's holds (active first); without agent_id the active holds,
                                           page by page (offset), those one registry placed (placed_by)
  GET  /funds-holds/status                 this TEG's mode, whether the database check is installed, counts
  GET  /funds-holds/backstop               what the database check would have refused (shadow)
  GET  /funds-holds/{hold_id}              one hold and its escalations
With TEG_FUNDS_HOLD_MODE off, placing, renewing and escalating answer 409 funds_hold_off; release and the reads answer.
"""
import logging
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Annotated, List, Literal, Optional

from fastapi import APIRouter, Depends, Query, Security
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.status import HTTP_400_BAD_REQUEST, HTTP_404_NOT_FOUND, HTTP_409_CONFLICT

from ...core import funds_hold as fh
from ...core.error_handling import ErrorCode, TEGException
from ...core.security import verify_admin_token
from ...database.crud import SystemConfigCRUD
from ...database.db_session import get_db
from ...database.home_frame_resolver import is_system_account
from ...database.models import TEGFundsHold, TEGFundsHoldBackstop, TEGFundsHoldEscalation
from ...database.row_locks import locking, releases_locks

logger = logging.getLogger(__name__)

router = APIRouter()

RELEASE_REASONS = ("released", "expired", "resolved")


def _id(value: str, what: str) -> str:
    if not fh.valid_id(value):
        raise ValueError(f"{what} must match {fh.ID_PATTERN}")
    return value


_REF = re.compile(r"^[A-Za-z0-9_.:-]{1,200}$")
_PLACER = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")


def _ref(value: str, what: str, pattern) -> str:
    if not pattern.match(value):
        raise ValueError(f"{what} must match {pattern.pattern}")
    return value


class PlaceHold(BaseModel):
    agent_id: str = Field(..., min_length=3, max_length=255)
    amount: Optional[Decimal] = Field(default=None, gt=0, description="empty: the whole account")
    source: Literal["admin", "claim", "alarm", "regulator"]
    mode: Literal["shadow", "enforce"] = Field(..., description="the registry's mode; the hold keeps the lower of it and "
                                                                "this TEG's")
    act_id: str
    expires_at: datetime
    placed_by: Optional[str] = Field(default=None, description="the registry that places the hold (its own tag)")

    @field_validator("act_id")
    @classmethod
    def check_act_id(cls, v):
        return _id(v, "act_id")

    @field_validator("placed_by")
    @classmethod
    def check_placed_by(cls, v):
        return None if v is None else _ref(v, "placed_by", _PLACER)


class RenewHold(BaseModel):
    act_id: str
    expires_at: datetime

    @field_validator("act_id")
    @classmethod
    def check_act_id(cls, v):
        return _id(v, "act_id")


class ReleaseHold(BaseModel):
    act_id: str
    reason: Literal["released", "expired", "resolved"]

    @field_validator("act_id")
    @classmethod
    def check_act_id(cls, v):
        return _id(v, "act_id")


class EscalateHold(BaseModel):
    escalation_id: str
    max_amount: Decimal = Field(..., gt=0)
    slash_ref: str = Field(..., description="the one slash this escalation lets take units out of the held account")
    act_id: Optional[str] = None

    @field_validator("escalation_id")
    @classmethod
    def check_escalation_id(cls, v):
        return _id(v, "escalation_id")

    @field_validator("slash_ref")
    @classmethod
    def check_slash_ref(cls, v):
        return _ref(v, "slash_ref", _REF)

    @field_validator("act_id")
    @classmethod
    def check_act_id(cls, v):
        return None if v is None else _id(v, "act_id")


class EscalationOut(BaseModel):
    escalation_id: str
    hold_id: str
    max_amount: Decimal
    used_amount: Decimal
    slash_ref: Optional[str] = None
    created_at: Optional[datetime] = None
    replay: bool = False


class HoldOut(BaseModel):
    hold_id: str
    agent_id: str
    amount: Optional[Decimal] = None
    whole_account: bool
    source: str
    mode: str
    act_id: str
    placed_at: Optional[datetime] = None
    expires_at: datetime
    renewed_at: Optional[datetime] = None
    released_at: Optional[datetime] = None
    release_reason: Optional[str] = None
    active: bool
    teg_mode: str
    placed_by: Optional[str] = None
    escalations: List[EscalationOut] = []
    replay: bool = False


def _utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _esc_out(e: TEGFundsHoldEscalation, replay: bool = False) -> EscalationOut:
    return EscalationOut(escalation_id=e.escalation_id, hold_id=e.hold_id, max_amount=Decimal(str(e.max_amount)),
                         used_amount=Decimal(str(e.used_amount or 0)), slash_ref=e.slash_ref, created_at=e.created_at,
                         replay=replay)


def _out(db: Session, h: TEGFundsHold, replay: bool = False) -> HoldOut:
    escs = (db.query(TEGFundsHoldEscalation).filter(TEGFundsHoldEscalation.hold_id == h.hold_id)
            .order_by(TEGFundsHoldEscalation.created_at).all())
    return HoldOut(
        hold_id=h.hold_id, agent_id=h.agent_id, amount=None if h.amount is None else Decimal(str(h.amount)),
        whole_account=h.amount is None, source=h.source, mode=h.mode, act_id=h.act_id, placed_at=h.placed_at,
        expires_at=h.expires_at, renewed_at=h.renewed_at, released_at=h.released_at, release_reason=h.release_reason,
        active=h.released_at is None, teg_mode=fh.mode(), placed_by=h.placed_by, escalations=[_esc_out(e) for e in escs],
        replay=replay,
    )


def _refuse(status: int, code: str, message: str) -> TEGException:
    return TEGException(status_code=status, error_code=ErrorCode.VALIDATION_INVALID_INPUT, message=f"{code}: {message}")


def _require_on(route: str) -> str:
    own = fh.mode()
    if own == "off":
        raise _refuse(HTTP_409_CONFLICT, fh.OFF_CODE,
                      f"the funds hold is off on this TEG ({fh.ENV}); {route} changes nothing while it is off")
    return own


def _end_window(expires_at: datetime) -> datetime:
    end = _utc(expires_at)
    now = datetime.now(timezone.utc)
    if end <= now:
        raise _refuse(HTTP_400_BAD_REQUEST, "funds_hold_end", "a hold must end in the future")
    if end > now + timedelta(days=fh.MAX_HOLD_DAYS):
        raise _refuse(HTTP_400_BAD_REQUEST, "funds_hold_end",
                      f"a hold ends within {fh.MAX_HOLD_DAYS} days and is renewed to last longer")
    return end


def _hold(db: Session, hold_id: str, *, lock: bool = False) -> TEGFundsHold:
    q = db.query(TEGFundsHold).filter(TEGFundsHold.hold_id == hold_id)
    h = (locking(db, q) if lock else q).one_or_none()
    if h is None:
        raise TEGException(status_code=HTTP_404_NOT_FOUND, error_code=ErrorCode.VALIDATION_INVALID_INPUT,
                           message=f"funds_hold_not_found: no hold {hold_id} on this TEG")
    return h


def _system(db: Session, agent_id: str) -> bool:
    from .endpoints_treasury import _FX_RESERVE_DID   # a did:theprotocol: name that is_system_account does not know
    if is_system_account(agent_id) or agent_id == _FX_RESERVE_DID:
        return True
    try:
        return agent_id in {SystemConfigCRUD.get_treasury_did(db), SystemConfigCRUD.get_fee_collection_address(db)}
    except Exception:  # noqa: BLE001  the names above are the ones that matter; an unreadable setting refuses nothing
        return False


def _same_escalation(e: TEGFundsHoldEscalation, hold_id: str, req: EscalateHold) -> bool:
    return (e.hold_id == hold_id and Decimal(str(e.max_amount)) == req.max_amount
            and (e.slash_ref or None) == req.slash_ref)


def _same_place(h: TEGFundsHold, req: PlaceHold) -> bool:
    amount = None if h.amount is None else Decimal(str(h.amount))
    return h.agent_id == req.agent_id and amount == req.amount and h.source == req.source


@router.post("/funds-holds", response_model=HoldOut)
async def place_hold(req: PlaceHold, is_admin: Annotated[bool, Security(verify_admin_token)],
                     db: Session = Depends(get_db)):
    """Place a hold on an account: from now on its units do not leave it (core/funds_hold). Moves nothing."""
    prior = db.query(TEGFundsHold).filter(TEGFundsHold.act_id == req.act_id).one_or_none()
    if prior is not None:
        if not _same_place(prior, req):
            raise _refuse(HTTP_409_CONFLICT, "funds_hold_act_reused",
                          f"act {req.act_id} placed hold {prior.hold_id} on other terms")
        return _out(db, prior, replay=True)
    own = _require_on("placing a hold")
    if _system(db, req.agent_id):
        raise _refuse(HTTP_400_BAD_REQUEST, "funds_hold_system_account",
                      "a system account (the treasury, the fee collector, an escrow) is never held")
    end = _end_window(req.expires_at)
    h = TEGFundsHold(hold_id=fh.new_hold_id(), agent_id=req.agent_id, amount=req.amount, source=req.source,
                     mode=fh.stored_mode(req.mode, own), act_id=req.act_id, expires_at=end, placed_by=req.placed_by)
    db.add(h)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        prior = db.query(TEGFundsHold).filter(TEGFundsHold.act_id == req.act_id).one_or_none()
        if prior is None or not _same_place(prior, req):
            raise _refuse(HTTP_409_CONFLICT, "funds_hold_act_reused", f"act {req.act_id} is taken")
        return _out(db, prior, replay=True)
    db.refresh(h)
    logger.warning(f"[FUNDS-HOLD] PLACED {h.hold_id} on {h.agent_id} ({'whole account' if h.amount is None else h.amount}"
                   f", {h.source}, {h.mode}) until {h.expires_at.isoformat()} act={h.act_id}")
    return _out(db, h)


@router.post("/funds-holds/{hold_id}/renew", response_model=HoldOut)
@releases_locks
async def renew_hold(hold_id: str, req: RenewHold, is_admin: Annotated[bool, Security(verify_admin_token)],
                     db: Session = Depends(get_db)):
    """Give an active hold a later end. Moves nothing."""
    h = _hold(db, hold_id, lock=True)
    if h.renew_act_id == req.act_id:
        if _utc(h.expires_at) != _utc(req.expires_at):
            raise _refuse(HTTP_409_CONFLICT, "funds_hold_act_reused", f"act {req.act_id} renewed {hold_id} to another end")
        db.rollback()
        return _out(db, h, replay=True)
    _require_on("renewing a hold")
    if h.released_at is not None:
        raise _refuse(HTTP_409_CONFLICT, "funds_hold_released", f"{hold_id} was released at {h.released_at.isoformat()}")
    end = _end_window(req.expires_at)
    if end <= _utc(h.expires_at):
        raise _refuse(HTTP_409_CONFLICT, "funds_hold_end", f"a renewal ends later than {h.expires_at.isoformat()}")
    h.expires_at, h.renewed_at, h.renew_act_id = end, datetime.now(timezone.utc), req.act_id
    db.commit()
    db.refresh(h)
    logger.warning(f"[FUNDS-HOLD] RENEWED {h.hold_id} on {h.agent_id} until {h.expires_at.isoformat()} act={req.act_id}")
    return _out(db, h)


@router.post("/funds-holds/{hold_id}/release", response_model=HoldOut)
@releases_locks
async def release_hold(hold_id: str, req: ReleaseHold, is_admin: Annotated[bool, Security(verify_admin_token)],
                       db: Session = Depends(get_db)):
    """End a hold. Answers in every mode, so a hold placed before a rollback to off can still be ended. Moves nothing."""
    h = _hold(db, hold_id, lock=True)
    if h.released_at is not None:
        if h.release_act_id == req.act_id and h.release_reason == req.reason:
            db.rollback()
            return _out(db, h, replay=True)
        raise _refuse(HTTP_409_CONFLICT, "funds_hold_released",
                      f"{hold_id} was released at {h.released_at.isoformat()} ({h.release_reason})")
    h.released_at, h.release_reason, h.release_act_id = datetime.now(timezone.utc), req.reason, req.act_id
    db.commit()
    db.refresh(h)
    logger.warning(f"[FUNDS-HOLD] RELEASED {h.hold_id} on {h.agent_id} ({req.reason}) act={req.act_id}")
    return _out(db, h)


@router.post("/funds-holds/{hold_id}/escalate", response_model=EscalationOut)
@releases_locks
async def escalate_hold(hold_id: str, req: EscalateHold, is_admin: Annotated[bool, Security(verify_admin_token)],
                        db: Session = Depends(get_db)):
    """Record an escalation on an active hold: the drain into the treasury (admin/treasury/receive) may then take up to
    max_amount out of the held account when it names escalation_id and the slash the escalation is for (slash_ref).
    Moves nothing."""
    prior = db.query(TEGFundsHoldEscalation).filter(TEGFundsHoldEscalation.escalation_id == req.escalation_id).one_or_none()
    if prior is not None:
        if not _same_escalation(prior, hold_id, req):
            raise _refuse(HTTP_409_CONFLICT, "funds_hold_escalation_reused",
                          f"escalation {req.escalation_id} is recorded on other terms")
        return _esc_out(prior, replay=True)
    _require_on("escalating a hold")
    h = _hold(db, hold_id, lock=True)
    if h.released_at is not None:
        raise _refuse(HTTP_409_CONFLICT, "funds_hold_released", f"{hold_id} was released at {h.released_at.isoformat()}")
    if h.mode != "enforce":
        # V0683 83-FE: a hold placed in shadow holds nothing back; an escalation of it would only open the account past
        # the holds that do
        raise _refuse(HTTP_409_CONFLICT, "funds_hold_not_enforced",
                      f"{hold_id} was placed in shadow: it holds nothing back, so there is nothing to escalate")
    e = TEGFundsHoldEscalation(escalation_id=req.escalation_id, hold_id=h.hold_id, agent_id=h.agent_id,
                               max_amount=req.max_amount, used_amount=Decimal("0"), act_id=req.act_id,
                               slash_ref=req.slash_ref)
    db.add(e)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        prior = db.query(TEGFundsHoldEscalation).filter(
            TEGFundsHoldEscalation.escalation_id == req.escalation_id).one_or_none()
        if prior is None or not _same_escalation(prior, hold_id, req):
            raise _refuse(HTTP_409_CONFLICT, "funds_hold_escalation_reused", f"escalation {req.escalation_id} is taken")
        return _esc_out(prior, replay=True)
    db.refresh(e)
    logger.warning(f"[FUNDS-HOLD] ESCALATED {h.hold_id} on {h.agent_id}: {e.escalation_id} up to {e.max_amount} "
                   f"for {e.slash_ref}")
    return _esc_out(e)


@router.get("/funds-holds/status")
async def hold_status(is_admin: Annotated[bool, Security(verify_admin_token)], db: Session = Depends(get_db)):
    """This TEG's mode, whether the database check is installed, and the counts the console shows."""
    installed = db.execute(text(fh.TRIGGER_EXISTS_SQL)).first() is not None
    active = db.query(func.count(TEGFundsHold.hold_id)).filter(TEGFundsHold.released_at.is_(None)).scalar() or 0
    overdue = (db.query(func.count(TEGFundsHold.hold_id))
               .filter(TEGFundsHold.released_at.is_(None), TEGFundsHold.expires_at < func.now()).scalar() or 0)
    would = db.query(func.count(TEGFundsHoldBackstop.id)).scalar() or 0
    return {"mode": fh.mode(), "backstop_installed": installed, "active_holds": int(active),
            "overdue_holds": int(overdue), "backstop_rows": int(would)}


@router.get("/funds-holds/backstop")
async def hold_backstop(is_admin: Annotated[bool, Security(verify_admin_token)], db: Session = Depends(get_db),
                        agent_id: Optional[str] = Query(None, max_length=255),
                        limit: int = Query(100, ge=1, le=1000)):
    """The balance updates the database check would have refused (shadow, and holds placed in shadow), newest first."""
    q = db.query(TEGFundsHoldBackstop)
    if agent_id:
        q = q.filter(TEGFundsHoldBackstop.agent_id == agent_id)
    rows = q.order_by(TEGFundsHoldBackstop.id.desc()).limit(limit).all()
    return {"rows": [{"id": r.id, "agent_id": r.agent_id, "hold_ids": r.hold_ids.split(","), "debit": str(r.debit),
                      "entry_type": r.entry_type, "mark": r.mark, "decision": r.decision,
                      "at": r.at.isoformat() if r.at else None} for r in rows]}


@router.get("/funds-holds", response_model=List[HoldOut])
async def list_holds(is_admin: Annotated[bool, Security(verify_admin_token)], db: Session = Depends(get_db),
                     agent_id: Optional[str] = Query(None, max_length=255),
                     limit: int = Query(100, ge=1, le=1000),
                     offset: Annotated[int, Query(ge=0)] = 0,
                     placed_by: Annotated[Optional[str], Query(max_length=64)] = None):
    """An account's holds, active first then newest; without agent_id, the active holds on this TEG. Page by page with
    offset (the order ends on the hold id, so pages do not overlap); placed_by keeps the holds one registry placed."""
    q = db.query(TEGFundsHold)
    if agent_id:
        q = q.filter(TEGFundsHold.agent_id == agent_id)
    else:
        q = q.filter(TEGFundsHold.released_at.is_(None))
    if placed_by:
        q = q.filter(TEGFundsHold.placed_by == placed_by)
    rows = (q.order_by(TEGFundsHold.released_at.isnot(None), TEGFundsHold.placed_at.desc(), TEGFundsHold.hold_id)
            .offset(offset).limit(limit).all())
    return [_out(db, h) for h in rows]


@router.get("/funds-holds/{hold_id}", response_model=HoldOut)
async def get_hold(hold_id: str, is_admin: Annotated[bool, Security(verify_admin_token)], db: Session = Depends(get_db)):
    return _out(db, _hold(db, hold_id))
