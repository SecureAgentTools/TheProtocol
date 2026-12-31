"""V0683 83-TR: read-only reads of this TEG's transactions and balance journal for this frame's registry, mounted under
/api/v1/admin.

The registry's outflow walk (services/forensic_outflow) follows money from one transaction onward: which payments left an
account after a time, the rows behind named ids or attached messages, and the account's balance over a window (each share
it attributes rests on the balance at that moment). The admin scope (core/internal_auth) lets only this frame's own
services reach these routes. Nothing here writes: every request reads inside a READ ONLY transaction under a statement
timeout, every list has a cap and says when it reached it, and an account whose read did not finish is named with its
error instead of answered empty.

  POST /forensics/outflows   per account: the transactions it sent to another account in a window, oldest first
  POST /forensics/rows       the transactions named by id, or by their attached message; and (V0684 84-RR) the
                             two-phase transfers one account sent in a window under a named memo, with their rows; the
                             answer names this TEG's fee collector and each cap the read reached
  GET  /forensics/cross-fee-rule  (89-PF) the fee this TEG takes from a cross-registry credit: rate, places, rounding
  POST /forensics/journal    per account: its balance before a window and its journal rows inside it, oldest first
  POST /forensics/arrived    (V0688) what other TEGs' transfers have credited here: the completed receiving rows, by transfer id, or
                             by receiver (and sender and memo) in a window; the registry pays out and emits events only from these;
                             (F8) or by receiver in a window for named references, each with the senders it may come from: the
                             completed receiving rows and the completed local transfers whose memo is, or ends in, the reference
"""
import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Annotated, Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Security
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import text
from sqlalchemy.orm import Session

from ...core.cross_teg.coordination_store import BOTH_COMMITTED, EXPIRED_IN_COMMIT
from ...core.cross_teg.fee_rule import fee_rule
from ...core.security import verify_admin_token
from ...database.crud import SystemConfigCRUD
from ...database.db_session import get_db

logger = logging.getLogger(__name__)

router = APIRouter()

MAX_SPAN = timedelta(days=31)
STATEMENT_TIMEOUT_MS = 8000
TX_COLUMNS = ("transaction_id, sender_agent_id, receiver_agent_id, amount, fee_amount, status, transaction_type, "
              "timestamp, attached_message")


def _utc(v: datetime) -> datetime:
    return v.replace(tzinfo=timezone.utc) if v.tzinfo is None else v.astimezone(timezone.utc)


class AccountWindow(BaseModel):
    agent_id: str = Field(..., min_length=3, max_length=255)
    since: datetime
    until: Optional[datetime] = Field(default=None, description="empty: now")

    @model_validator(mode="after")
    def _window(self):
        self.since = _utc(self.since)
        self.until = _utc(self.until) if self.until is not None else datetime.now(timezone.utc)
        if self.since >= self.until:
            raise ValueError("since must be before until")
        if self.until - self.since > MAX_SPAN:
            raise ValueError(f"a window spans at most {MAX_SPAN.days} days")
        return self


class OutflowsRequest(BaseModel):
    accounts: List[AccountWindow] = Field(..., min_length=1, max_length=50)
    limit: int = Field(default=200, ge=1, le=500, description="rows per account")


MEMO_SPAN = timedelta(days=2)
SENT_WITH_MEMO_LIMIT = 20
ROWS_BY_MESSAGE_LIMIT = 400
# V0686 86-DS: `booked` asks for this TEG's own bookings alone, whatever text agents put on their transfers: what its treasury or fee collector
# sent, and what the treasury's routes booked. The cap above counts only these then.
BOOKED_SQL = ("AND (sender_agent_id = ANY(:own) OR starts_with(transaction_type, 'treasury_') "
              "OR starts_with(transaction_type, 'reward_fund_')) ")
# V0684 84-RR: a two-phase transfer keeps its memo on the sending side's record only (an FX route's refund leg:
# fxroute:<route>:refund). Read through the sender-and-time index (idx_cross_teg_source): the sender and its window
# select the rows, the memo and the role only filter them.
SENT_WITH_MEMO_SQL = (
    "SELECT transfer_id, source_agent_id, target_agent_id, target_registry_id, amount, status, memo, initiated_at, "
    "completed_at, phase, error_message FROM cross_teg_transfers WHERE source_agent_id = :s AND initiated_at >= :a AND initiated_at <= :b "
    "AND role = 'source' AND memo = ANY(:m) ORDER BY initiated_at, transfer_id LIMIT :n")


class SentWithMemo(BaseModel):
    """The two-phase transfers `sender` sent in a window whose memo is one of `memos`."""
    sender: str = Field(..., min_length=3, max_length=255)
    since: datetime
    until: datetime
    memos: List[str] = Field(..., min_length=1, max_length=10)

    @field_validator("memos")
    @classmethod
    def _memos(cls, v: List[str]) -> List[str]:
        if any(not isinstance(x, str) or not 1 <= len(x) <= 500 for x in v):
            raise ValueError("a memo is 1 to 500 characters")
        return list(dict.fromkeys(v))

    @model_validator(mode="after")
    def _window(self):
        self.since, self.until = _utc(self.since), _utc(self.until)
        if self.since >= self.until:
            raise ValueError("since must be before until")
        if self.until - self.since > MEMO_SPAN:
            raise ValueError(f"a memo window spans at most {MEMO_SPAN.days} days")
        return self


class Between(BaseModel):
    """With `attached_messages`: only the rows `sender` sent to `receiver` of this amount, chosen before the cap."""
    sender: str = Field(..., min_length=3, max_length=255)
    receiver: str = Field(..., min_length=3, max_length=255)
    amount: Decimal = Field(..., gt=0)


class RowsRequest(BaseModel):
    transaction_ids: List[str] = Field(default_factory=list, max_length=200)
    attached_messages: List[str] = Field(default_factory=list, max_length=200)
    sent_with_memo: List[SentWithMemo] = Field(default_factory=list, max_length=10)
    between: Optional[Between] = None
    booked: bool = Field(default=False, description="by attached message, only the rows this TEG's own accounts sent or its treasury's "
                                                    "routes booked, never an agent's own transfer that carries the same text")

    @field_validator("transaction_ids")
    @classmethod
    def _ids(cls, v: List[str]) -> List[str]:
        if any(not isinstance(x, str) or not 1 <= len(x) <= 36 for x in v):
            raise ValueError("a transaction id is 1 to 36 characters")
        return list(dict.fromkeys(v))

    @field_validator("attached_messages")
    @classmethod
    def _messages(cls, v: List[str]) -> List[str]:
        if any(not isinstance(x, str) or not 1 <= len(x) <= 256 for x in v):
            raise ValueError("an attached message is 1 to 256 characters")
        return list(dict.fromkeys(v))

    @model_validator(mode="after")
    def _something(self):
        if not self.transaction_ids and not self.attached_messages and not self.sent_with_memo:
            raise ValueError("name at least one transaction id, attached message or sender with a memo")
        return self


ARRIVED_LIMIT = 100
ARRIVED_COLUMNS = ("c.transfer_id, c.source_agent_id, c.source_teg_id, c.target_agent_id, c.amount, c.memo, c.initiated_at, c.completed_at, "
                   "t.amount AS credited, t.fee_amount AS fee")
# the receiving rows of two-phase and asynchronous transfers (role 'target') that completed, with the credit they booked when it is on the row
ARRIVED_FROM = ("FROM cross_teg_transfers c LEFT JOIN teg_transactions t ON t.transaction_id = c.credit_transaction_id "
                "WHERE c.role = 'target' AND lower(CAST(c.status AS text)) = 'completed' ")


REFERENCES_LIMIT = 10
SENDERS_PER_REFERENCE = 4


class Reference(BaseModel):
    """One deposit reference and the accounts a deposit for it may come from. A row counts only when its memo is the reference, or ends
    in a space and the reference (a route's leg names itself first: `fxroute:<route>:egress agdep:<order>`), and its sender is one of
    these."""
    ref: str = Field(..., min_length=1, max_length=256)
    senders: List[str] = Field(..., min_length=1, max_length=SENDERS_PER_REFERENCE)

    @field_validator("senders")
    @classmethod
    def _senders(cls, v: List[str]) -> List[str]:
        if any(not isinstance(x, str) or not 3 <= len(x) <= 255 for x in v):
            raise ValueError("a sender is 3 to 255 characters")
        return list(dict.fromkeys(v))


class ArrivedRequest(BaseModel):
    """What arrived here: the completed receiving rows named by `transfer_ids`, or those to `receiver` in a window (narrowed by `sender` and
    `memos`). The window runs through the receiver-and-time index (idx_cross_teg_target). (F8) Or, for `references`, what arrived at
    `receiver` in the window under each reference from the senders named for it: the receiving rows and the local transfers (the
    sender, the memo and the pair are filtered in the query, so a sender nobody named cannot fill the cap)."""
    transfer_ids: List[str] = Field(default_factory=list, max_length=50)
    receiver: Optional[str] = Field(default=None, min_length=3, max_length=255)
    sender: Optional[str] = Field(default=None, min_length=3, max_length=255)
    memos: List[str] = Field(default_factory=list, max_length=10)
    references: List[Reference] = Field(default_factory=list, max_length=REFERENCES_LIMIT)
    rows: bool = Field(default=False, description="with references: also list the rows, one page of at most ARRIVED_LIMIT in transfer id "
                                                  "order (`truncated` says there are more after it); without it only the total per "
                                                  "reference, which has no cap")
    after: str = Field(default="", max_length=36, description="with rows: the page starts after this transfer id")
    since: Optional[datetime] = None
    until: Optional[datetime] = None

    @field_validator("transfer_ids")
    @classmethod
    def _ids(cls, v: List[str]) -> List[str]:
        if any(not isinstance(x, str) or not 1 <= len(x) <= 36 for x in v):
            raise ValueError("a transfer id is 1 to 36 characters")
        return list(dict.fromkeys(v))

    @field_validator("memos")
    @classmethod
    def _memos(cls, v: List[str]) -> List[str]:
        if any(not isinstance(x, str) or not 1 <= len(x) <= 500 for x in v):
            raise ValueError("a memo is 1 to 500 characters")
        return list(dict.fromkeys(v))

    @model_validator(mode="after")
    def _what(self):
        if not self.transfer_ids and not self.receiver:
            raise ValueError("name transfer ids or a receiver")
        if (self.rows or self.after) and not self.references:
            raise ValueError("rows and after belong to a read by references")
        if self.after and not self.rows:
            raise ValueError("after belongs to a read of rows")
        if self.references:
            if self.transfer_ids or self.sender or self.memos:
                raise ValueError("references are read alone: no transfer ids, sender or memos with them")
        if self.receiver:
            if self.since is None:
                raise ValueError("a receiver is read inside a window: name since")
            self.since = _utc(self.since)
            self.until = _utc(self.until) if self.until is not None else datetime.now(timezone.utc)
            if self.since >= self.until:
                raise ValueError("since must be before until")
            if self.until - self.since > MAX_SPAN:
                raise ValueError(f"a window spans at most {MAX_SPAN.days} days")
        return self


class JournalRequest(BaseModel):
    accounts: List[AccountWindow] = Field(..., min_length=1, max_length=50)
    limit: int = Field(default=1000, ge=1, le=5000, description="journal rows per account")


def _amount(v: Any) -> Optional[str]:
    return None if v is None else format(v, "f")


def _when(v: Optional[datetime]) -> Optional[str]:
    return _utc(v).isoformat() if v is not None else None


def _tx(r: Any) -> Dict[str, Any]:
    status = r.status.value if hasattr(r.status, "value") else r.status
    return {"transaction_id": r.transaction_id, "sender": r.sender_agent_id, "receiver": r.receiver_agent_id,
            "amount": _amount(r.amount), "fee": _amount(r.fee_amount) or "0", "status": status,
            "type": r.transaction_type, "at": _when(r.timestamp), "attached_message": r.attached_message}


def _sent(t: Any, window: int) -> Dict[str, Any]:
    status = t.status.value if hasattr(t.status, "value") else t.status
    return {"transfer_id": t.transfer_id, "sender": t.source_agent_id, "receiver": t.target_agent_id,
            "receiver_registry": t.target_registry_id, "amount": _amount(t.amount),
            "status": str(status or "").lower() or None, "memo": t.memo, "initiated_at": _when(t.initiated_at),
            "completed_at": _when(t.completed_at), "window": window, **_how_far(str(status or "").lower(), t)}


def _how_far(status: str, t: Any) -> Dict[str, bool]:
    """How far a transfer got, whatever its record ended as (V0686 86-DS). `commit_decided`: somebody was told to commit it. When nobody was,
    one that ended moved nothing; else the far TEG may have credited it, without a debit here too. A record the sweep ended in an earlier
    release says so in its reason only. `confirmed`: both TEGs said that they committed; a debit alone does not say that of the far one."""
    return {"commit_decided": status in ("committed", "completed") or t.phase == "commit" or (t.error_message or "").startswith(EXPIRED_IN_COMMIT),
            "confirmed": status == "completed" and t.phase == BOTH_COMMITTED}


def _begin_read_only(db: Session) -> None:
    # the first statements of the request's transaction: nothing after them can write, and none can run away
    db.execute(text("SET TRANSACTION READ ONLY"))
    db.execute(text(f"SET LOCAL statement_timeout = {STATEMENT_TIMEOUT_MS}"))


def _per_account(db: Session, read) -> Dict[str, Any]:
    """One account's read inside its own savepoint, so a read that times out names that account and the others still
    answer (a failed statement aborts the transaction it runs in, and the savepoint keeps that to this account)."""
    sp = db.begin_nested()
    try:
        out = read()
        sp.commit()
        return out
    except Exception as e:  # noqa: BLE001
        sp.rollback()
        first = (str(e).splitlines() or [""])[0][:200]
        logger.warning(f"[forensics] an account's read did not finish: {type(e).__name__}: {first}")
        return {"error": "timeout" if "statement timeout" in str(e) else type(e).__name__}


@router.post("/forensics/outflows")
def forensic_outflows(req: OutflowsRequest, is_admin: Annotated[bool, Security(verify_admin_token)],
                            db: Session = Depends(get_db)) -> Dict[str, Any]:
    """The transactions each account sent to another account in its window, oldest first (every status: the reader
    decides what counts). A row whose receiver is its sender (an inbound cross-TEG credit, a lock) is not an outflow."""
    _begin_read_only(db)
    out: List[Dict[str, Any]] = []
    try:
        for a in req.accounts:
            def read(a=a):
                rows = db.execute(text(
                    f"SELECT {TX_COLUMNS} FROM teg_transactions WHERE sender_agent_id = :a AND timestamp >= :s "
                    "AND timestamp <= :u AND receiver_agent_id <> sender_agent_id "
                    "ORDER BY timestamp, transaction_id LIMIT :n"),
                    {"a": a.agent_id, "s": a.since, "u": a.until, "n": req.limit + 1}).fetchall()
                return {"rows": [_tx(r) for r in rows[:req.limit]], "truncated": len(rows) > req.limit}
            out.append({"agent_id": a.agent_id, "since": _when(a.since), "until": _when(a.until), **_per_account(db, read)})
    finally:
        db.rollback()
    return {"accounts": out, "limit": req.limit, "read_at": datetime.now(timezone.utc).isoformat()}


@router.post("/forensics/rows")
def forensic_rows(req: RowsRequest, is_admin: Annotated[bool, Security(verify_admin_token)],
                        db: Session = Depends(get_db)) -> Dict[str, Any]:
    """The transactions named by id, and those carrying one of the attached messages (an FX leg's fxref:<key>, a
    trade's exref:<ref>, a fee collector's ref:<reference>), each once, at most ROWS_BY_MESSAGE_LIMIT by message, oldest
    first, the cap named (`messages_truncated`); with `booked`, agents' own transfers are left out before it, and with
    `between`, everything but that sender's transfers of that amount to that receiver. With
    `sent_with_memo`, the two-phase transfers a sender sent in its window under one of the memos (`sent`, each with its
    window's index and how far it got, the cap named) and their rows. `fee_collector` is the account this TEG's fees are
    collected in and its fee collector pays from."""
    _begin_read_only(db)
    try:
        rows: Dict[str, Any] = {}
        if req.transaction_ids:
            for r in db.execute(text(f"SELECT {TX_COLUMNS} FROM teg_transactions WHERE transaction_id = ANY(:ids)"),
                                {"ids": req.transaction_ids}).fetchall():
                rows[r.transaction_id] = _tx(r)
        messages_truncated = False
        fee_collector = SystemConfigCRUD.get_fee_collection_address(db)
        if req.attached_messages:
            own = {"own": [SystemConfigCRUD.get_treasury_did(db), fee_collector]} if req.booked else {}
            pair = req.between
            narrow = "AND sender_agent_id = :bs AND receiver_agent_id = :br AND amount = :ba " if pair else ""
            own.update({"bs": pair.sender, "br": pair.receiver, "ba": pair.amount} if pair else {})
            got = db.execute(text(f"SELECT {TX_COLUMNS} FROM teg_transactions WHERE attached_message = ANY(:m) "
                                  f"{narrow}{BOOKED_SQL if req.booked else ''}ORDER BY timestamp, transaction_id LIMIT :n"),
                             {"m": req.attached_messages, "n": ROWS_BY_MESSAGE_LIMIT + 1, **own}).fetchall()
            messages_truncated = len(got) > ROWS_BY_MESSAGE_LIMIT
            for r in got[:ROWS_BY_MESSAGE_LIMIT]:
                rows.setdefault(r.transaction_id, _tx(r))
        sent: List[Dict[str, Any]] = []
        truncated = False
        for i, w in enumerate(req.sent_with_memo):
            got = db.execute(text(SENT_WITH_MEMO_SQL), {"s": w.sender, "a": w.since, "b": w.until, "m": w.memos,
                                                        "n": SENT_WITH_MEMO_LIMIT + 1}).fetchall()
            truncated = truncated or len(got) > SENT_WITH_MEMO_LIMIT
            sent += [_sent(t, i) for t in got[:SENT_WITH_MEMO_LIMIT]]
        legs = sorted({t["transfer_id"] for t in sent} - set(rows))
        if legs:
            for r in db.execute(text(f"SELECT {TX_COLUMNS} FROM teg_transactions WHERE transaction_id = ANY(:ids)"),
                                {"ids": legs}).fetchall():
                rows.setdefault(r.transaction_id, _tx(r))
    except Exception as e:  # noqa: BLE001
        first = (str(e).splitlines() or [""])[0][:200]
        logger.warning(f"[forensics] a rows read did not finish: {type(e).__name__}: {first}")
        raise HTTPException(status_code=503, detail="the rows could not be read in time")
    finally:
        db.rollback()
    found = list(rows.values())
    return {"rows": found, "missing_ids": [i for i in req.transaction_ids if i not in rows], "fee_collector": fee_collector,
            **({"messages_truncated": messages_truncated} if req.attached_messages else {}),
            **({"sent": sent, "sent_truncated": truncated} if req.sent_with_memo else {}),
            "read_at": datetime.now(timezone.utc).isoformat()}


# (F8) a reference and its sender as pairs, filtered in the query: a memo that is the reference or ends in a space and the reference
# (right(), not LIKE: "_" is a wildcard there)
_PAIR_MATCH = ("EXISTS (SELECT 1 FROM unnest(CAST(:rrefs AS text[]), CAST(:rsnd AS text[])) AS p(ref, snd) "
               "WHERE {sender} = p.snd AND ({memo} = p.ref OR right({memo}, length(p.ref) + 1) = ' ' || p.ref)) ")
ARRIVED_BY_REFERENCE_SQL = (f"SELECT {ARRIVED_COLUMNS} {ARRIVED_FROM}AND c.target_agent_id = :r AND c.initiated_at >= :a AND c.initiated_at <= :b "
                            "AND " + _PAIR_MATCH.format(sender="c.source_agent_id", memo="c.memo") +
                            "AND c.transfer_id COLLATE \"C\" > :after ORDER BY c.transfer_id COLLATE \"C\" LIMIT :n")
# the local transfers to the receiver (an FX route's egress to an account of its own registry is a plain transfer, not a two-phase row)
LOCAL_COLUMNS = "transaction_id, sender_agent_id, receiver_agent_id, amount, fee_amount, attached_message, timestamp"
LOCAL_BY_REFERENCE_SQL = (f"SELECT {LOCAL_COLUMNS} FROM teg_transactions WHERE transaction_type = 'transfer' "
                          "AND lower(CAST(status AS text)) = 'completed' AND receiver_agent_id = :r AND timestamp >= :a AND timestamp <= :b "
                          "AND " +
                          _PAIR_MATCH.format(sender="sender_agent_id", memo="attached_message") +
                          "AND transaction_id COLLATE \"C\" > :after ORDER BY transaction_id COLLATE \"C\" LIMIT :n")


# (F8) what arrived under each reference as a TOTAL, in the query: the distinct completed transfers (both sources) from the senders named for
# that reference, counted and summed. It has no row cap, so a reference that many small sends name answers like any other, and it never
# makes another reference's answer wait or fail. A receiving row that names no credit leg counts 0 (the reader sees the same in the rows).
_PAIR_JOIN = ("JOIN unnest(CAST(:rrefs AS text[]), CAST(:rsnd AS text[])) AS p(ref, snd) ON {sender} = p.snd "
              "AND ({memo} = p.ref OR right({memo}, length(p.ref) + 1) = ' ' || p.ref) ")
ARRIVED_TOTALS_SQL = (
    "SELECT d.ref, count(*) AS n, COALESCE(sum(d.credited), 0) AS total FROM ("
    "SELECT DISTINCT ON (h.ref, h.tid) h.ref, h.tid, h.credited FROM ("
    "SELECT p.ref AS ref, c.transfer_id AS tid, COALESCE(t.amount, 0) AS credited "
    "FROM cross_teg_transfers c LEFT JOIN teg_transactions t ON t.transaction_id = c.credit_transaction_id "
    + _PAIR_JOIN.format(sender="c.source_agent_id", memo="c.memo") +
    "WHERE c.role = 'target' AND lower(CAST(c.status AS text)) = 'completed' AND c.target_agent_id = :r "
    "AND c.initiated_at >= :a AND c.initiated_at <= :b "
    "UNION ALL "
    "SELECT p.ref AS ref, l.transaction_id AS tid, l.amount AS credited FROM teg_transactions l "
    + _PAIR_JOIN.format(sender="l.sender_agent_id", memo="l.attached_message") +
    "WHERE l.transaction_type = 'transfer' AND lower(CAST(l.status AS text)) = 'completed' AND l.receiver_agent_id = :r "
    "AND l.timestamp >= :a AND l.timestamp <= :b"
    ") h ORDER BY h.ref, h.tid) d GROUP BY d.ref")


def _local_arrived_row(r: Any) -> Dict[str, Any]:
    # the receiver is credited the whole amount; the fee of a local transfer is charged to the sender on top of it
    return {"kind": "local", "transfer_id": r.transaction_id, "sender": r.sender_agent_id, "source_teg_id": None,
            "receiver": r.receiver_agent_id, "amount": _amount(r.amount), "credited": _amount(r.amount), "fee": _amount(r.fee_amount),
            "memo": r.attached_message, "initiated_at": _when(r.timestamp), "completed_at": _when(r.timestamp)}


def _arrived_row(r: Any) -> Dict[str, Any]:
    return {"kind": "cross", "transfer_id": r.transfer_id, "sender": r.source_agent_id, "source_teg_id": r.source_teg_id, "receiver": r.target_agent_id,
            "amount": _amount(r.amount), "credited": _amount(r.credited), "fee": _amount(r.fee), "memo": r.memo,
            "initiated_at": _when(r.initiated_at), "completed_at": _when(r.completed_at)}


@router.post("/forensics/arrived")
def forensic_arrived(req: ArrivedRequest, is_admin: Annotated[bool, Security(verify_admin_token)],
                           db: Session = Depends(get_db)) -> Dict[str, Any]:
    """The transfers other TEGs completed into this one, as this TEG's own rows hold them: by transfer id, or by receiver in a window
    (narrowed by sender and memo), oldest first, at most ARRIVED_LIMIT, the cap named. A transfer with no completed row here is
    simply not listed: it did not arrive (yet), whatever its sender says."""
    _begin_read_only(db)
    try:
        rows: Dict[str, Any] = {}
        truncated = False
        totals: List[Dict[str, Any]] = []
        if req.transfer_ids:
            for r in db.execute(text(f"SELECT {ARRIVED_COLUMNS} {ARRIVED_FROM}AND c.transfer_id = ANY(:ids)"),
                                {"ids": req.transfer_ids}).fetchall():
                rows[r.transfer_id] = _arrived_row(r)
        if req.references:
            pairs = [(x.ref, snd) for x in req.references for snd in x.senders]
            bind = {"r": req.receiver, "a": req.since, "b": req.until, "rrefs": [p[0] for p in pairs], "rsnd": [p[1] for p in pairs],
                    "n": ARRIVED_LIMIT + 1}
            tot = {r.ref: (int(r.n), r.total) for r in db.execute(text(ARRIVED_TOTALS_SQL),
                                                                    {k: v for k, v in bind.items() if k != "n"}).fetchall()}
            totals = [{"ref": x.ref, "count": tot.get(x.ref, (0, 0))[0], "credited_total": _amount(tot.get(x.ref, (0, 0))[1])}
                      for x in req.references]
            if req.rows:
                bind["after"] = req.after
                for sql, row in ((ARRIVED_BY_REFERENCE_SQL, _arrived_row), (LOCAL_BY_REFERENCE_SQL, _local_arrived_row)):
                    for r in db.execute(text(sql), bind).fetchall():
                        out = row(r)
                        rows.setdefault(out["transfer_id"], out)
                # one page: the first ARRIVED_LIMIT of both kinds together in transfer id order, which is the order each query
                # reads in (each took its own first ARRIVED_LIMIT + 1), so the next page starts after the last id of this one
                page = sorted(rows.values(), key=lambda a: a["transfer_id"])
                truncated = len(page) > ARRIVED_LIMIT
                rows = {a["transfer_id"]: a for a in page[:ARRIVED_LIMIT]}
        elif req.receiver:
            got = db.execute(text(
                f"SELECT {ARRIVED_COLUMNS} {ARRIVED_FROM}AND c.target_agent_id = :r AND c.initiated_at >= :a AND c.initiated_at <= :b "
                "AND (CAST(:s AS text) IS NULL OR c.source_agent_id = CAST(:s AS text)) "
                "AND (cardinality(CAST(:m AS text[])) = 0 OR c.memo = ANY(CAST(:m AS text[]))) "
                "ORDER BY c.initiated_at, c.transfer_id LIMIT :n"),
                {"r": req.receiver, "a": req.since, "b": req.until, "s": req.sender, "m": req.memos, "n": ARRIVED_LIMIT + 1}).fetchall()
            truncated = len(got) > ARRIVED_LIMIT
            for r in got[:ARRIVED_LIMIT]:
                rows.setdefault(r.transfer_id, _arrived_row(r))
    except Exception as e:  # noqa: BLE001
        first = (str(e).splitlines() or [""])[0][:200]
        logger.warning(f"[forensics] an arrived read did not finish: {type(e).__name__}: {first}")
        raise HTTPException(status_code=503, detail="the arrivals could not be read in time")
    finally:
        db.rollback()
    return {"arrived": list(rows.values()), "truncated": truncated, "limit": ARRIVED_LIMIT,
            **({"references": totals, "paged": True} if req.references else {}),
            "read_at": datetime.now(timezone.utc).isoformat()}


@router.get("/forensics/cross-fee-rule")
def forensic_cross_fee_rule(is_admin: Annotated[bool, Security(verify_admin_token)]) -> Dict[str, Any]:
    """The fee this TEG takes from a credit that arrives from another registry (core/cross_teg/fee_rule): the rate in percent, the places
    and the rounding, read from the same module the credit paths call. The registry in front of this TEG sizes a buyer's funding send
    with it. Reads nothing from the database and writes nothing."""
    return {**fee_rule(), "read_at": datetime.now(timezone.utc).isoformat()}


@router.post("/forensics/journal")
def forensic_journal(req: JournalRequest, is_admin: Annotated[bool, Security(verify_admin_token)],
                           db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Each account's balance before its window (the last journal row before `since`; null when it has none) and its
    journal rows inside the window, oldest first. new_liquid after each row is the balance the walk's shares rest on."""
    _begin_read_only(db)
    out: List[Dict[str, Any]] = []
    try:
        for a in req.accounts:
            def read(a=a):
                opening = db.execute(text(
                    "SELECT id, changed_at, new_liquid, new_locked FROM balance_ledger_journal WHERE agent_id = :a "
                    "AND changed_at < :s ORDER BY changed_at DESC, id DESC LIMIT 1"), {"a": a.agent_id, "s": a.since}).first()
                rows = db.execute(text(
                    "SELECT id, changed_at, delta_liquid, delta_locked, new_liquid, new_locked, entry_type, entry_ref "
                    "FROM balance_ledger_journal WHERE agent_id = :a AND changed_at >= :s AND changed_at <= :u "
                    "ORDER BY changed_at, id LIMIT :n"), {"a": a.agent_id, "s": a.since, "u": a.until, "n": req.limit + 1}).fetchall()
                return {
                    "opening": None if opening is None else {"at": _when(opening.changed_at),
                                                             "liquid": _amount(opening.new_liquid),
                                                             "locked": _amount(opening.new_locked)},
                    "rows": [{"id": r.id, "at": _when(r.changed_at), "delta_liquid": _amount(r.delta_liquid),
                              "delta_locked": _amount(r.delta_locked), "liquid": _amount(r.new_liquid),
                              "locked": _amount(r.new_locked), "entry_type": r.entry_type, "entry_ref": r.entry_ref}
                             for r in rows[:req.limit]],
                    "truncated": len(rows) > req.limit,
                }
            out.append({"agent_id": a.agent_id, "since": _when(a.since), "until": _when(a.until), **_per_account(db, read)})
    finally:
        db.rollback()
    return {"accounts": out, "limit": req.limit, "read_at": datetime.now(timezone.utc).isoformat()}
