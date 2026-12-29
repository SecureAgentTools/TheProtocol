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

from sqlalchemy import select, func, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ...database.row_locks import for_update
from ...database.models import (
    CrossTEGTransfer,
    CrossTEGTransferStatus,
    AgentTEGProfile,
    SystemConfig,
    TEGTransaction, TransactionType,
)
from ..funds_hold import is_backstop_refusal

logger = logging.getLogger(__name__)


class DebitShort(Exception):
    """The payer no longer has the amount: the debit was not written."""


class DebitHeld(Exception):
    """The funds hold's database check refused the debit: it was not written."""

# What an earlier release wrote on a transfer that broke off after it was decided and that its sweep ended; still read
EXPIRED_IN_COMMIT = "expired_in_commit_phase_operator_review_required"
# The phase of a transfer whose two TEGs both said that they committed. The debit alone completes the sender's record in its own step
# (protocol._complete_transfer) and leaves the phase at "commit": the far TEG's credit is not confirmed then.
BOTH_COMMITTED = "done"
# How long the read after a lost answer waits for a write of the decision that the database has not ended yet
DECISION_READ_WAIT = "5s"
# Decided: the debit is written or about to be, and it is never undone.
DECIDED = ("commit", BOTH_COMMITTED)
# 90-HS. REFUSED: the phase of a paid side's record that this ledger will never credit (it said so to the paying side). RETURNED:
# the phase of a decided source record whose paid side said that, so the units went back to the payer and it is asked no more.
REFUSED = "refused"
RETURNED = "returned"
# What a send under the id of a returned transfer is told: its debit is booked, so a second run of it would take nothing
# here while the paid side credits.
GIVEN_BACK = "the units of this transfer were given back to the sender: send it under a new id"
# What a paid ledger answers to "will you ever credit this one?"
NEVER, CREDITED, NOT_KNOWN = "never", "credited", "not_known"


def lock_transfer(session, transfer_id: str) -> None:
    """One transfer at a time, whether or not a record of it exists yet (90-HS): the credit and the word "never" take the same
    lock, held to the commit."""
    session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"xteg-transfer:{transfer_id}"})
# This ledger's own note (system_config): records with phase "commit" that started before this time are finished transfers of
# a release that never wrote "done". "" for a ledger that had none. Written once, never moved.
REPEAT_SINCE_KEY = "cross_teg_repeat_since"


def outcome_of(row, from_before: bool) -> str:
    """What a source record says became of its move (89-LA). ``from_before``: a release that never wrote "done" made it, so
    its "completed" is all it can say."""
    if row is None:
        return "no_record"
    if row.phase in DECIDED:
        confirmed = row.phase == BOTH_COMMITTED or (row.status == CrossTEGTransferStatus.COMPLETED and from_before)
        return "arrived" if confirmed else "on_its_way"
    if row.status == CrossTEGTransferStatus.COMPLETED:
        return "arrived"
    if row.status in (CrossTEGTransferStatus.FAILED, CrossTEGTransferStatus.COMPENSATED):
        return "nothing"
    return "open"


class CoordinationStore:
    """
    Persists 2PC coordination state to the cross_teg_transfers table.
    Each worker can read/write coordination state via DB queries.
    """

    def __init__(self, db_session_factory, teg_id: str):
        self._db_factory = db_session_factory
        self.teg_id = teg_id
        self._since: Optional[str] = None   # repeat_since, read once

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
    ) -> str:
        """Persist coordination state when source TEG initiates prepare. "saved": this request drives the transfer now. A
        record that is decided or completed is never written over ("decided"), one whose units were given back never either
        ("returned", 90-HS), and one another request is driving is left to it ("in_flight"). One that ended before any
        decision is taken up again without the compensation and the end of its
        first run (89-HC). Its lock mark says whether a lock is held: a released record loses it, so this run locks again (a
        mark kept would skip the lock, and the debit would release somebody else's)."""
        fields = dict(
            correlation_id=correlation_id, source_teg_id=self.teg_id, source_registry_id=source_registry_id,
            source_agent_id=source_agent_id, target_teg_id=target_teg_id, target_registry_id=target_registry_id,
            target_agent_id=target_agent_id, amount=amount, currency=currency, status=CrossTEGTransferStatus.INITIATED,
            role="source", phase="prepare", memo=memo, expires_at=expires_at)
        session, gen = self._get_session()
        try:
            record = for_update(session, select(CrossTEGTransfer).where(
                CrossTEGTransfer.transfer_id == transfer_id)).scalar_one_or_none()
            if record is None:
                record = CrossTEGTransfer(transfer_id=transfer_id)
                session.add(record)
            elif record.phase in DECIDED or record.status == CrossTEGTransferStatus.COMPLETED:
                session.rollback()
                return "decided"
            elif record.phase == RETURNED:
                session.rollback()
                return "returned"
            elif record.status not in (CrossTEGTransferStatus.FAILED, CrossTEGTransferStatus.COMPENSATED):
                session.rollback()
                return "in_flight"
            else:
                if record.status == CrossTEGTransferStatus.COMPENSATED:
                    record.lock_transaction_id = None   # released then (an earlier release left the mark standing)
                # FAILED with its mark: the lock is still held (the first run is still in its abort, or ended there): kept
                record.compensation_transaction_id = record.completed_at = record.error_message = None
            for name, value in fields.items():
                setattr(record, name, value)
            session.commit()
            logger.debug(f"[CoordStore] Saved source coordination {transfer_id}")
            return "saved"
        except IntegrityError as e:
            session.rollback()
            if getattr(e.orig, "pgcode", "") == "23505":   # two requests made the record at the same moment
                return "in_flight"
            logger.error(f"[CoordStore] Failed to save source coordination {transfer_id}: {e}")
            raise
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
        """Persist coordination state when target TEG receives prepare request. A record this TEG leads is not the other
        side's to prepare (refused), and a completed one stays as it is: the commit finds its own booking (89-HC)."""
        session, gen = self._get_session()
        try:
            lock_transfer(session, transfer_id)   # 90-HS: with the credit and the word "never": no row to lock yet
            kept = for_update(session, select(CrossTEGTransfer).where(
                CrossTEGTransfer.transfer_id == transfer_id)).scalar_one_or_none()
            if kept is not None and kept.role == "source":
                raise ValueError(f"transfer {transfer_id} is one this ledger leads: no prepare of it is taken from another")
            if kept is not None and kept.phase == REFUSED:
                raise ValueError(f"transfer {transfer_id} was refused here for good: it is not prepared again")
            if kept is not None and kept.status == CrossTEGTransferStatus.COMPLETED:
                session.rollback()
                return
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
                completed_at=None, error_message=None,   # 89-HD: prepared anew after an abort, it keeps nothing of that end
                # 90-HS: who prepared it first stays, whoever prepares it again: only that ledger may end it for good
                source_identity=(kept.source_identity if kept is not None and kept.source_identity else data.get("source_identity")),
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

    def end_prepared(self, transfer_id: str, reason: str) -> None:
        """The paid side's record of a transfer its paying side aborted (89-HD): FAILED, phase abort. Only a prepared one of
        the paid side; a completed one is never touched, and a commit takes the record whatever its status says."""
        session, gen = self._get_session()
        try:
            record = for_update(session, select(CrossTEGTransfer).where(
                CrossTEGTransfer.transfer_id == transfer_id)).scalar_one_or_none()
            if record is None or record.role != "target" or record.status != CrossTEGTransferStatus.PREPARED:
                session.rollback()
                return
            record.status, record.phase = CrossTEGTransferStatus.FAILED, "abort"
            record.error_message = reason[:1000]
            record.completed_at = datetime.now(timezone.utc)
            session.commit()
        except Exception as e:
            session.rollback()
            logger.error(f"[CoordStore] The prepared record of the aborted transfer {transfer_id} could not be ended: {e}")
        finally:
            self._close_session(session, gen)

    def refuse_for_good(self, transfer_id: str, asked_by: str, *, is_payer=None, keep_unknown: bool = True) -> str:
        """The paid side's word about a transfer its paying side cannot get confirmed (90-HS): CREDITED when this ledger booked
        its credit, NOT_KNOWN when its books and its record do not agree on that, else NEVER, after the record ends as refused,
        under the lock the credit takes: no later prepare or commit books it. It only ever takes the power to credit away.

        `is_payer(record)`: whether the asker is the ledger the record names as the payer (PermissionError when not).
        `keep_unknown`: a transfer this ledger holds no record of gets one, so that a prepare that arrives later is refused; a
        caller that is no current partner gets its answer without one (nobody outside fills the table)."""
        session, gen = self._get_session()
        try:
            lock_transfer(session, transfer_id)
            record = for_update(session, select(CrossTEGTransfer).where(
                CrossTEGTransfer.transfer_id == transfer_id)).scalar_one_or_none()
            if record is not None and record.role != "target":
                raise ValueError(f"transfer {transfer_id} is one this ledger leads: it is not refused from another")
            if record is not None and is_payer is not None and not is_payer(record):
                raise PermissionError(f"the record of transfer {transfer_id} names another ledger as its payer")
            credit = TransactionType.CROSS_TEG_RECEIVE.value

            def booked_as(transaction_id):
                return session.execute(select(TEGTransaction.transaction_type).where(
                    TEGTransaction.transaction_id == transaction_id)).scalar_one_or_none()

            own = booked_as(transfer_id)
            # An older release could book the credit under another id than the transfer's, and names it on the record
            other = record.credit_transaction_id if record is not None else None
            if own == credit or (other and booked_as(other) == credit):
                session.rollback()
                return CREDITED
            if own is not None or (record is not None and (record.status == CrossTEGTransferStatus.COMPLETED or other)):
                session.rollback()
                return NOT_KNOWN
            now = datetime.now(timezone.utc)
            if record is None:
                if not keep_unknown:
                    session.rollback()
                    return NEVER
                record = CrossTEGTransfer(
                    transfer_id=transfer_id, correlation_id=transfer_id, source_teg_id="unknown", source_registry_id="unknown",
                    source_agent_id="unknown", target_teg_id=self.teg_id, target_registry_id="unknown", target_agent_id="unknown",
                    amount=Decimal("0"), role="target", expires_at=now, source_identity=str(asked_by)[:255])
                session.add(record)
            record.status, record.phase = CrossTEGTransferStatus.FAILED, REFUSED
            record.error_message = f"refused for good, asked by {asked_by}"[:1000]
            record.completed_at = now
            session.commit()
            return NEVER
        except Exception:
            session.rollback()
            raise
        finally:
            self._close_session(session, gen)

    def open_commit(self, transfer_id: str):
        """The record of a decided transfer of this ledger that its paid side has not confirmed, detached, or None."""
        since = self.repeat_since()
        session, gen = self._get_session()
        try:
            row = session.execute(select(CrossTEGTransfer).where(
                CrossTEGTransfer.transfer_id == transfer_id, *self._open_where(since))).scalar_one_or_none()
            if row is not None:
                session.expunge(row)
            return row
        finally:
            self._close_session(session, gen)

    def ended(self, transfer_id: str):
        """How a decided transfer of this ledger ended: "returned", "arrived", or None (not one that did)."""
        session, gen = self._get_session()
        try:
            row = session.execute(select(CrossTEGTransfer.status, CrossTEGTransfer.phase).where(
                CrossTEGTransfer.transfer_id == transfer_id, CrossTEGTransfer.role == "source")).first()
            if row is None:
                return None
            if row.status == CrossTEGTransferStatus.COMPENSATED and row.phase == RETURNED:
                return "returned"
            if row.status == CrossTEGTransferStatus.COMPLETED:
                return "arrived"
            return None
        finally:
            self._close_session(session, gen)

    def return_decided(self, transfer_id: str, note: str, book_return) -> bool:
        """A decided transfer the paid side will never credit (its NEVER, 90-HS): what was taken from the payer goes back and
        the record ends, in one commit under the record's lock. `book_return(session, row)` writes the money. False: the record
        is not an open one any more (nothing is written)."""
        since = self.repeat_since()
        session, gen = self._get_session()
        try:
            row = for_update(session, select(CrossTEGTransfer).where(
                CrossTEGTransfer.transfer_id == transfer_id, *self._open_where(since))).scalar_one_or_none()
            if row is None:
                session.rollback()
                return False
            book_return(session, row)
            row.status, row.phase = CrossTEGTransferStatus.COMPENSATED, RETURNED
            row.error_message = note[:1000]
            row.completed_at = datetime.now(timezone.utc)
            session.commit()
            return True
        except Exception:
            session.rollback()
            raise
        finally:
            self._close_session(session, gen)

    def has_account(self, agent_id: str) -> bool:
        """Whether this TEG holds an account of this agent. A failed read raises."""
        session, gen = self._get_session()
        try:
            return session.execute(select(AgentTEGProfile.agent_id).where(AgentTEGProfile.agent_id == agent_id)).first() is not None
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
        written (a transfer that ended meanwhile stays ended, V0686 86-DS; one whose end time has passed, which whoever
        reads its record may by now have written off (89-LA); a debit the database refused; a write that failed). None: it is not known whether it was written. DebitShort and DebitHeld say why a debit was refused."""
        session, gen = self._get_session()
        try:
            row = for_update(session, select(CrossTEGTransfer).where(
                CrossTEGTransfer.transfer_id == transfer_id, CrossTEGTransfer.role == "source",
            )).scalar_one_or_none()
            ends = None if row is None else row.expires_at
            if ends is not None and ends.tzinfo is None:
                ends = ends.replace(tzinfo=timezone.utc)
            if row is None or row.status != CrossTEGTransferStatus.INITIATED or (ends is not None and ends <= datetime.now(timezone.utc)):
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
            return None if row is None else row.phase in DECIDED
        except Exception as e:
            logger.error(f"[CoordStore] The decision of {transfer_id} could not be read back: {e}")
            return None
        finally:
            session.rollback()
            self._close_session(session, gen)

    def book_decided(self, transfer_id: str, debit) -> bool:
        """A transfer that was decided without its debit (an earlier release wrote the two apart): `debit(session, row)`
        books it now, under the record's lock. True when the debit is written."""
        session, gen = self._get_session()
        try:
            row = for_update(session, select(CrossTEGTransfer).where(
                CrossTEGTransfer.transfer_id == transfer_id, CrossTEGTransfer.role == "source",
            )).scalar_one_or_none()
            if row is None or row.phase not in DECIDED:
                session.rollback()
                return False
            if row.status != CrossTEGTransferStatus.COMMITTED:
                written = row.status == CrossTEGTransferStatus.COMPLETED
                session.rollback()
                return written
            debit(session, row)
            row.status = CrossTEGTransferStatus.COMPLETED
            row.debit_transaction_id = transfer_id
            row.completed_at = datetime.now(timezone.utc)
            session.commit()
            return True
        except Exception as e:
            session.rollback()
            logger.error(f"[CoordStore] The debit of the decided transfer {transfer_id} could not be booked: {e}")
            return False
        finally:
            self._close_session(session, gen)

    # ── V0689 89-HC: the decided transfers whose credit is not confirmed ─────────────
    def repeat_since(self) -> Optional[datetime]:
        """The age from which a record with phase "commit" is open and is asked again; None: every one (89-HC). Fixed once
        per ledger, before this release writes its first "done": the start of the first transfer it has a "done" record of.
        Read off the records at every round, the repeat's own writes would move it past older open ones."""
        if self._since is None:
            session, gen = self._get_session()
            try:
                note = select(SystemConfig.value).where(SystemConfig.key == REPEAT_SINCE_KEY)
                value = session.execute(note).scalar_one_or_none()
                if value is None:
                    first = session.execute(select(func.min(CrossTEGTransfer.initiated_at)).where(
                        CrossTEGTransfer.phase == BOTH_COMMITTED)).scalar()
                    session.execute(pg_insert(SystemConfig.__table__).values(
                        key=REPEAT_SINCE_KEY, value=first.isoformat() if first else "").on_conflict_do_nothing(
                        index_elements=["key"]))
                    session.commit()
                    value = session.execute(note).scalar_one()
                self._since = value
            finally:
                self._close_session(session, gen)
        return datetime.fromisoformat(self._since) if self._since else None

    def _open_where(self, since):
        where = [CrossTEGTransfer.role == "source", CrossTEGTransfer.source_teg_id == self.teg_id,
                 CrossTEGTransfer.phase == "commit",
                 CrossTEGTransfer.status.in_([CrossTEGTransferStatus.COMMITTED, CrossTEGTransferStatus.COMPLETED])]
        if since is not None:
            where.append(CrossTEGTransfer.initiated_at >= since)
        return where

    def is_from_before(self, record) -> bool:
        """True for a record that a release which never wrote "done" made."""
        since = self.repeat_since()
        return since is not None and record.initiated_at is not None and record.initiated_at < since

    def open_commits(self):
        """(how many decided transfers are not confirmed, when the oldest of them was started)."""
        since = self.repeat_since()
        session, gen = self._get_session()
        try:
            count, oldest = session.execute(select(func.count(), func.min(CrossTEGTransfer.initiated_at)).where(
                *self._open_where(since))).one()
            return int(count or 0), oldest
        finally:
            self._close_session(session, gen)

    def failed_with_a_lock(self, before: datetime, limit: int):
        """This TEG's failed source records past their end that still carry a lock mark and whose lock the balance journal
        knows (89-HD), detached. A compensated one is never taken: releases before 89-HC left its mark standing."""
        session, gen = self._get_session()
        try:
            rows = session.execute(
                select(CrossTEGTransfer).where(
                    CrossTEGTransfer.role == "source", CrossTEGTransfer.source_teg_id == self.teg_id,
                    CrossTEGTransfer.status == CrossTEGTransferStatus.FAILED, CrossTEGTransfer.lock_transaction_id.is_not(None),
                    CrossTEGTransfer.expires_at < before,
                    (CrossTEGTransfer.phase.is_(None)) | (CrossTEGTransfer.phase.not_in(DECIDED)),
                    text("EXISTS (SELECT 1 FROM balance_ledger_journal j WHERE j.entry_ref = cross_teg_transfers.transfer_id "
                         "AND j.agent_id = cross_teg_transfers.source_agent_id)"),
                ).order_by(CrossTEGTransfer.expires_at.asc()).limit(limit)).scalars().all()
            for row in rows:
                session.expunge(row)
            return rows
        finally:
            self._close_session(session, gen)

    def claim_open_commit(self, older_than_s: float, excluding_tegs=()):
        """The open transfer that has been left alone longest, at least `older_than_s` seconds, marked as touched now; its
        record, detached, or None. `excluding_tegs` are the paid TEGs not to ask in this round."""
        since = self.repeat_since()
        session, gen = self._get_session()
        try:
            where = [*self._open_where(since),
                     CrossTEGTransfer.updated_at <= func.now() - func.make_interval(0, 0, 0, 0, 0, 0, older_than_s)]
            if excluding_tegs:
                where.append(CrossTEGTransfer.target_teg_id.not_in(list(excluding_tegs)))
            row = for_update(session, select(CrossTEGTransfer).where(*where)
                             .order_by(CrossTEGTransfer.updated_at, CrossTEGTransfer.transfer_id).limit(1),
                             skip_locked=True).scalar_one_or_none()
            if row is None:
                session.rollback()
                return None
            row.updated_at = func.now()
            session.flush()
            session.refresh(row)
            session.expunge(row)
            session.commit()
            return row
        finally:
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
        self.repeat_since()   # fixed before this ledger's records say "done" one more time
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
                record.error_message = None   # 89-HD: an abort that came before the commit leaves no word on a completed one
                session.commit()
        except Exception:
            session.rollback()
        finally:
            self._close_session(session, gen)

    def mark_failed(self, transfer_id: str, error_message: str):
        """Mark coordination as failed/aborted. One that has ended stays as it ended: marked failed, it would have its funds
        released again. A decided one is never marked (89-HC): it is carried out."""
        session, gen = self._get_session()
        try:
            result = for_update(session, select(CrossTEGTransfer).where(
                    CrossTEGTransfer.transfer_id == transfer_id
            ))
            record = result.scalar_one_or_none()
            if (record and record.phase not in DECIDED
                    and record.status not in (CrossTEGTransferStatus.COMPENSATED, CrossTEGTransferStatus.COMPLETED)):
                record.status = CrossTEGTransferStatus.FAILED
                record.phase = "abort"
                record.error_message = error_message[:1000]
                record.completed_at = datetime.now(timezone.utc)
                session.commit()
        except Exception:
            session.rollback()
        finally:
            self._close_session(session, gen)
