"""
Database-backed coordination store for cross-TEG 2PC state.

Replaces the in-memory `active_coordinations` dict so that coordination
state is visible across all uvicorn workers. Uses the existing
`cross_teg_transfers` table — no new migration needed.

State transitions of the source's record:
  INITIATED → COMPLETED, phase "commit"   the decision and the payer's debit, written together (V0688 88-OS)
  COMPLETED, "commit" → phase "done"      the paid TEG said that it committed
Of the paid TEG's record:
  INITIATED → PREPARED → COMMITTED → COMPLETED
  INITIATED → PREPARED → FAILED (abort)
  INITIATED → FAILED (prepare failed)
"""
import logging
from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional, Dict, Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ...database.row_locks import for_update
from ...database.models import (
    CrossTEGTransfer,
    CrossTEGTransferStatus,
)
from ..funds_hold import is_backstop_refusal

logger = logging.getLogger(__name__)


class DebitShort(Exception):
    """The payer no longer has the amount: the debit was not written."""


class DebitHeld(Exception):
    """The funds hold's database check refused the debit: it was not written."""

# Why the sweep ends a transfer that broke off after it was decided: the far TEG may have credited it, so an operator looks
EXPIRED_IN_COMMIT = "expired_in_commit_phase_operator_review_required"
# The phase of a transfer whose two TEGs both said that they committed. The debit alone completes the sender's record in its own step
# (protocol._complete_transfer) and leaves the phase at "commit": the far TEG's credit is not confirmed then.
BOTH_COMMITTED = "done"
# How long the read after a lost answer waits for a write of the decision that the database has not ended yet
DECISION_READ_WAIT = "5s"


class CoordinationStore:
    """
    Persists 2PC coordination state to the cross_teg_transfers table.
    Each worker can read/write coordination state via DB queries.
    """

    def __init__(self, db_session_factory, teg_id: str):
        self._db_factory = db_session_factory
        self.teg_id = teg_id

    def _get_session(self) -> Session:
        """Get a sync DB session from the factory generator."""
        gen = self._db_factory()
        session = next(gen)
        return session, gen

    def _close_session(self, session, gen):
        try:
            next(gen)
        except StopIteration:
            pass

    def save_source_coordination(
        self,
        transfer_id: str,
        correlation_id: str,
        source_agent_id: str,
        target_agent_id: str,
        target_teg_id: str,
        target_registry_id: str,
        source_registry_id: str,
        amount: Decimal,
        currency: str,
        expires_at: datetime,
        memo: str = "",
    ):
        """Persist coordination state when source TEG initiates prepare."""
        session, gen = self._get_session()
        try:
            # Use merge to handle re-entry (idempotent)
            record = CrossTEGTransfer(
                transfer_id=transfer_id,
                correlation_id=correlation_id,
                source_teg_id=self.teg_id,
                source_registry_id=source_registry_id,
                source_agent_id=source_agent_id,
                target_teg_id=target_teg_id,
                target_registry_id=target_registry_id,
                target_agent_id=target_agent_id,
                amount=amount,
                currency=currency,
                status=CrossTEGTransferStatus.INITIATED,
                role="source",
                phase="prepare",
                memo=memo,
                expires_at=expires_at,
            )
            session.merge(record)
            session.commit()
            logger.debug(f"[CoordStore] Saved source coordination {transfer_id}")
        except Exception as e:
            session.rollback()
            logger.error(f"[CoordStore] Failed to save source coordination {transfer_id}: {e}")
            raise
        finally:
            self._close_session(session, gen)

    def save_target_coordination(
        self,
        transfer_id: str,
        data: Dict[str, Any],
    ):
        """Persist coordination state when target TEG receives prepare request."""
        session, gen = self._get_session()
        try:
            record = CrossTEGTransfer(
                transfer_id=transfer_id,
                correlation_id=data.get("correlation_id", transfer_id),
                source_teg_id=data.get("source_teg_id", "unknown"),
                source_registry_id=data.get("source_registry_id", "unknown"),
                source_agent_id=data.get("source_agent_id", "unknown"),
                target_teg_id=self.teg_id,
                target_registry_id=data.get("target_registry_id", "unknown"),
                target_agent_id=data.get("target_agent_id", "unknown"),
                amount=Decimal(str(data.get("amount", 0))),
                currency=data.get("currency", "TEG"),
                memo=(str(data["memo"])[:500] if data.get("memo") else None),
                status=CrossTEGTransferStatus.PREPARED,
                role="target",
                phase="prepare",
                expires_at=datetime.fromisoformat(data["expires_at"]) if "expires_at" in data else datetime.now(timezone.utc),
            )
            session.merge(record)
            session.commit()
            logger.debug(f"[CoordStore] Saved target coordination {transfer_id}")
        except Exception as e:
            session.rollback()
            logger.error(f"[CoordStore] Failed to save target coordination {transfer_id}: {e}")
            raise
        finally:
            self._close_session(session, gen)

    def get_coordination(self, transfer_id: str) -> Optional[CrossTEGTransfer]:
        """Load coordination state from DB. Returns the ORM object or None."""
        session, gen = self._get_session()
        try:
            result = session.execute(
                select(CrossTEGTransfer).where(
                    CrossTEGTransfer.transfer_id == transfer_id
                )
            )
            record = result.scalar_one_or_none()
            if record:
                # Detach from session so it can be used after close
                session.expunge(record)
            return record
        except Exception as e:
            logger.error(f"[CoordStore] Failed to load coordination {transfer_id}: {e}")
            return None
        finally:
            self._close_session(session, gen)

    def decide_commit(self, transfer_id: str, debit) -> Optional[bool]:
        """Keep the decision to commit together with the payer's debit (V0688 88-OS): `debit(session)` books it in the same
        transaction, under the row locks of the transfer's record and then of the payer, so nobody is ever told to commit a
        transfer whose debit is not written. True: written, and only then may the other TEG be told. False: nothing was
        written (a transfer that ended meanwhile stays ended, V0686 86-DS; a debit the database refused; a write that
        failed). None: it is not known whether it was written. DebitShort and DebitHeld say why a debit was refused."""
        session, gen = self._get_session()
        try:
            row = for_update(session, select(CrossTEGTransfer).where(
                CrossTEGTransfer.transfer_id == transfer_id, CrossTEGTransfer.role == "source",
            )).scalar_one_or_none()
            if row is None or row.status != CrossTEGTransferStatus.INITIATED:
                session.rollback()
                return False
            debit(session)
            row.phase = "commit"
            row.status = CrossTEGTransferStatus.COMPLETED
            row.debit_transaction_id = transfer_id
            row.completed_at = datetime.now(timezone.utc)
            session.commit()
            return True
        except DebitShort:
            session.rollback()
            raise
        except Exception as e:
            session.rollback()
            if is_backstop_refusal(e):
                raise DebitHeld(str(transfer_id)) from e
            logger.error(f"[CoordStore] The decision to commit {transfer_id} could not be kept: {e}")
            return self._decision_kept(transfer_id)   # a commit whose answer was lost may still have been written
        finally:
            self._close_session(session, gen)

    def _decision_kept(self, transfer_id: str) -> Optional[bool]:
        """After a write whose answer was lost: whether the decision stands. The record is read under its row lock, so a
        commit the database is still finishing is waited for; a plain read would still see the state before it and call a
        written debit not written. None: not known (the wait ran out, or the read failed)."""
        try:
            session, gen = self._get_session()
        except Exception as e:
            logger.error(f"[CoordStore] The decision of {transfer_id} could not be read back: {e}")
            return None
        try:
            session.execute(text("SELECT set_config('lock_timeout', :wait, true)"), {"wait": DECISION_READ_WAIT})
            row = for_update(session, select(CrossTEGTransfer).where(
                CrossTEGTransfer.transfer_id == transfer_id, CrossTEGTransfer.role == "source",
            )).scalar_one_or_none()
            return None if row is None else row.phase in ("commit", BOTH_COMMITTED)
        except Exception as e:
            logger.error(f"[CoordStore] The decision of {transfer_id} could not be read back: {e}")
            return None
        finally:
            session.rollback()
            self._close_session(session, gen)

    def update_phase(self, transfer_id: str, phase: str, status: CrossTEGTransferStatus):
        """Update the 2PC phase and status."""
        session, gen = self._get_session()
        try:
            result = for_update(session, select(CrossTEGTransfer).where(
                    CrossTEGTransfer.transfer_id == transfer_id
            ))
            record = result.scalar_one_or_none()
            if record:
                record.phase = phase
                record.status = status
                session.commit()
        except Exception as e:
            session.rollback()
            logger.error(f"[CoordStore] Failed to update phase for {transfer_id}: {e}")
        finally:
            self._close_session(session, gen)

    def mark_completed(self, transfer_id: str):
        """Mark coordination as completed: both TEGs committed."""
        self.update_phase(transfer_id, BOTH_COMMITTED, CrossTEGTransferStatus.COMPLETED)
        session, gen = self._get_session()
        try:
            result = session.execute(
                select(CrossTEGTransfer).where(
                    CrossTEGTransfer.transfer_id == transfer_id
                )
            )
            record = result.scalar_one_or_none()
            if record:
                record.completed_at = datetime.now(timezone.utc)
                session.commit()
        except Exception:
            session.rollback()
        finally:
            self._close_session(session, gen)

    def mark_failed(self, transfer_id: str, error_message: str, phase: str = "abort"):
        """Mark coordination as failed/aborted. `phase` is "commit" for a transfer that was decided (decide_commit) and broke
        off afterwards. One that has ended stays as it ended: marked failed, it would have its funds released again."""
        session, gen = self._get_session()
        try:
            result = for_update(session, select(CrossTEGTransfer).where(
                    CrossTEGTransfer.transfer_id == transfer_id
            ))
            record = result.scalar_one_or_none()
            if record and record.status not in (CrossTEGTransferStatus.COMPENSATED, CrossTEGTransferStatus.COMPLETED):
                record.status = CrossTEGTransferStatus.FAILED
                record.phase = phase
                record.error_message = error_message[:1000]
                record.completed_at = datetime.now(timezone.utc)
                session.commit()
        except Exception:
            session.rollback()
        finally:
            self._close_session(session, gen)
