"""V0690 90-HL: the caller's own transaction id.

A registry may name the id a move is booked under (`teg_transactions.transaction_id`, the primary key). The id then
stands with the move from the same commit, a second booking under it is impossible by the key, and a caller whose answer
was lost can ask what became of it. THE QUESTION CLOSES THE ID: asked about an id it does not know, the ledger writes a
row under it with status `failed` and says `never`, so a send that arrives afterwards finds its id taken and moves
nothing. The primary key decides the race: whoever inserts first wins, and the other one reads what stands there.
"""
import logging
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID

from sqlalchemy import event, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from ..database.models import TEGTransaction, TransactionStatus
from .error_handling import ErrorCode, TEGException
from .move_replay import _as_stored, same_move

logger = logging.getLogger(__name__)

# what the closing row says. A `failed` row under a caller's id comes from the question only: the list writes a row in the
# commit that moves, and so does the single route when it is given an id.
CLOSED_MESSAGE = "closed: its answer was lost and nothing had moved"

# the codes an item's error or a refusal's message starts with
CODE_CLOSED = "move_id_closed"
CODE_OTHER = "IDEM_002"
CODE_UNKNOWN = "move_id_unknown"
UNKNOWN_SAID = f"{CODE_UNKNOWN}: whether this move was made is not known; ask again under the same transaction id"
_SENT = "move_id_commit_sent"
SAID = {
    CODE_CLOSED: f"{CODE_CLOSED}: this transaction id is closed and nothing moves under it",
    CODE_OTHER: f"{CODE_OTHER}: this transaction id belongs to a different move; nothing moved for this request",
}
PRIMARY_KEY = "teg_transactions_pkey"


class Taken(Exception):
    """The single route's row met another row under its id: rolled back, and the row that is there answers."""


class NotKnown(TEGException):
    """V0692 92-CN point 13: the COMMIT of a move was sent and neither its answer nor its row can be read. Never a 4xx (a
    caller reads one as "nothing moved"), and nothing is written down as failed."""

    def __init__(self, transaction_id: str = None):
        super().__init__(status_code=503, error_code=ErrorCode.SYS_DATABASE_ERROR,
                         message="whether this move was made is not known; look it up before it is made again",
                         metadata={"transaction_id": transaction_id} if transaction_id else {})


class Refused(ValueError):
    """A move under an id that is taken: nothing moves for this request. `code` is one of the two above."""

    def __init__(self, code: str):
        super().__init__(SAID[code])
        self.code = code


def canonical(value: str) -> str:
    """The id as the column holds it: a uuid in its canonical form, else ValueError."""
    try:
        if str(UUID(value)) == value:
            return value
    except (ValueError, TypeError, AttributeError):
        pass
    raise ValueError("transaction_id is not a canonical uuid")


def facts(row) -> dict:
    """What a row says, read now: the session's objects expire with the next commit."""
    return {"transaction_id": row.transaction_id, "status": getattr(row.status, "value", row.status),
            "sender_agent_id": row.sender_agent_id, "receiver_agent_id": row.receiver_agent_id, "amount": row.amount,
            "fee_amount": row.fee_amount if row.fee_amount is not None else Decimal("0"), "timestamp": row.timestamp,
            "attached_message": row.attached_message, "error_message": row.error_message}


def _asked(db):
    """The query `facts` reads: the columns and not the object, so that it is the database's row and never a copy the
    session still holds."""
    t = TEGTransaction
    return db.query(t.transaction_id, t.status, t.sender_agent_id, t.receiver_agent_id, t.amount, t.fee_amount, t.timestamp,
                    t.attached_message, t.error_message)


def rows_of(db, ids) -> dict:
    """The rows that stand under these ids, by id. An id that is not canonical has none and is left to its item."""
    wanted = set()
    for value in ids:
        try:
            wanted.add(canonical(value))
        except ValueError:
            continue
    if not wanted:
        return {}
    rows = _asked(db).filter(TEGTransaction.transaction_id.in_(sorted(wanted))).all()
    return {r.transaction_id: facts(r) for r in rows}


def row_of(db, transaction_id: str):
    """The row under one id, read from the database now, or None."""
    row = _asked(db).filter(TEGTransaction.transaction_id == transaction_id).first()
    return None if row is None else facts(row)


def is_this_move(row: dict, sender: str, receiver: str, amount, fee) -> bool:
    """The row names exactly this move: the same source, target and amount, and the same fee where one is named."""
    if not same_move(SimpleNamespace(**row), sender, receiver, amount):
        return False
    return fee is None or _as_stored(row["fee_amount"]) == _as_stored(fee)


def answer_from_row(db, row: dict, sender: str, receiver: str, amount, fee) -> dict:
    """What a send under a taken id gets: the row, when it is this move and was made; else Refused. Nothing moves and
    nothing is written."""
    if row["status"] == TransactionStatus.FAILED.value:
        raise Refused(CODE_CLOSED)
    if not is_this_move(row, sender, receiver, amount, fee) or row["status"] != TransactionStatus.COMPLETED.value:
        raise Refused(CODE_OTHER)
    return row


def close(db, transaction_id: str, sender: str, receiver: str, amount, fee) -> None:
    """Write the closing row, unless something stands under the id already. The insert waits for a batch that is just
    finishing under the id; a wait that runs out raises, and is never an answer. Commits."""
    db.execute(text("SELECT set_config('lock_timeout', '10s', true)"))
    db.execute(pg_insert(TEGTransaction.__table__).values(
        transaction_id=transaction_id, sender_agent_id=sender, receiver_agent_id=receiver, amount=amount,
        fee_amount=fee if fee is not None else Decimal("0"), transaction_type="transfer", status=TransactionStatus.FAILED,
        error_message=CLOSED_MESSAGE, timestamp=datetime.now(timezone.utc),
    ).on_conflict_do_nothing(index_elements=["transaction_id"]))
    db.commit()


def outcome(db, transaction_id: str, sender: str, receiver: str, amount, fee, closing: bool) -> tuple:
    """(what became of the id, the row or None): `moved`, `never`, `open`, `other_move`, or `none` (only when not
    closing: no such row, nothing written). `never` with `closing` holds from then on."""
    row = row_of(db, transaction_id)
    if row is None:
        if not closing:
            return "none", None
        close(db, transaction_id, sender, receiver, amount, fee)
        row = row_of(db, transaction_id)
    if not is_this_move(row, sender, receiver, amount, fee):
        return "other_move", row
    if row["status"] == TransactionStatus.PENDING.value:
        # no send with an id leaves a `pending` row behind: one that stands here is for a person to look at
        logger.error("[move_ids] a pending row stands under the asked id %s; nothing is written", transaction_id)
        return "open", row
    if row["status"] == TransactionStatus.COMPLETED.value:
        return "moved", row
    if row["status"] == TransactionStatus.FAILED.value:
        return "never", row
    return "other_move", row


def watch_commit(db) -> list:
    """A list that gets an entry when the COMMIT of the session's open transaction is about to be sent: after the flush and
    the database's own checks. From then on a failure does not say whether the move was made. Also read by `commit_sent`."""
    sent = db.info.setdefault(_SENT, [])
    sent.clear()
    event.listen(db.connection(), "commit", lambda connection: sent.append(True))
    return sent


def unwatch(db) -> None:
    """A move starts: an earlier one's COMMIT in this session says nothing about it."""
    db.info.pop(_SENT, None)


def commit_sent(db) -> bool:
    return bool(db.info.get(_SENT))


def id_taken(exc) -> bool:
    """The database refused a row because its id is taken."""
    orig = getattr(exc, "orig", None)
    diag = getattr(orig, "diag", None)
    return getattr(diag, "constraint_name", None) == PRIMARY_KEY
