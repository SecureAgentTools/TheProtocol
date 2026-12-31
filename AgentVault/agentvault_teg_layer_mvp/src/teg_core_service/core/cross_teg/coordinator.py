"""
Distributed Transaction Coordinator for Cross-TEG Transfers.

Implements two-phase commit protocol with compensation support.
"""

import asyncio
import logging
from typing import Dict, Optional, List, Callable, Awaitable, Any
from datetime import datetime, timedelta, timezone
from enum import Enum
import uuid

from decimal import Decimal

from sqlalchemy import select, text

from .messages import (
    CrossTEGTransferRequest,
    CrossTEGTransferResponse,
    TransferAcceptRequest,
    TransferStatus,
    TransferStatusUpdate
)
from ...database.models import CrossTEGTransfer, CrossTEGTransferStatus
from . import partner_rule as _partner_rule
from .client import unanswered
from .protocol import CrossTEGTransferProtocol, TransferState
from .coordination_store import (BOTH_COMMITTED, CREDITED, DECIDED, GIVEN_BACK, NEVER, RETURNED, CoordinationStore, DebitHeld,
                                 DebitShort)

logger = logging.getLogger(__name__)

# §SECFIX-13 (2026-09-25): the remote prepare, commit and abort carried the SENDING AGENT'S TEG JWT as their bearer. The
# peer never validates it (protocol.accept_transfer: "For now, we'll assume it's valid"; the caller is authenticated by
# its mTLS SVID), and the token is live at this TEG's own /cross-teg/transfer for 15 minutes, which a peer can reach
# through this frame's nginx-federation. A fixed placeholder keeps every receiver working (a pre-V0452 receiver slices
# `authorization[7:]` and stores the result unread) and no longer hands a peer a credential.
PEER_BEARER_PLACEHOLDER = "mtls-authenticated"
# V0688 88-OS: the answer when the debit was not written. It begins as the registry knows a clean abort.
DEBIT_NOT_WRITTEN = "Failed to lock funds: the debit was not written, nothing was committed"

# V0689 89-HC: a decided transfer is carried out, however long that takes. The answer keeps the words "partial commit", by
# which the paying registry knows that money may have moved.
NOT_CONFIRMED = ("Partial commit: the transfer is decided, the paid ledger has not confirmed it yet. "
                 "This ledger goes on asking.")
DECISION_UNKNOWN = ("Partial commit: whether the transfer was decided could not be read. This ledger's record says it, and a "
                    "decided transfer is carried out.")
OPEN_COMMIT_QUIET_SEC = 20   # an open transfer is asked again when nobody has touched it for this long
FINISH_BATCH = 50            # at most this many in one round

# §MONEY-R31 — Prometheus (lazy, best-effort; mirrors core/balance_outbox.py).
# A PARTIAL COMMIT: the payer is debited and the paid TEG has not said that it committed. Since 89-HC it is asked again until
# it does (finish_open_commits); the counter says how often the first attempt did not get the answer.
try:
    from prometheus_client import Counter as _C

    CROSS_TEG_PARTIAL_COMMIT_TOTAL = _C(
        "teg_cross_teg_partial_commit_total",
        "2PC transfers whose paid TEG did not confirm the commit at the first attempt",
        ["teg_id"],
    )
except Exception:  # pragma: no cover
    CROSS_TEG_PARTIAL_COMMIT_TOTAL = None


def _row_status(row) -> str:
    s = row.status
    return (s.value if hasattr(s, "value") else str(s)).lower()


def _build_audit_payload(row, expired_at: datetime, *, prior_status: str) -> Dict[str, Any]:
    """Shape the audit payload for sweeper-emitted events. Shared between
    CrossTEGCoordinationAbortedByExpiry and CrossTEGCoordinationCommitResumed."""
    return {
        "transfer_id": row.transfer_id,
        "correlation_id": row.correlation_id,
        "source_agent_id": row.source_agent_id,
        "target_agent_id": row.target_agent_id,
        "source_teg_id": row.source_teg_id,
        "target_teg_id": row.target_teg_id,
        "amount": str(row.amount),
        "currency": row.currency,
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
        "expired_by_sweep_at": expired_at.isoformat(),
        "prior_status": prior_status,
    }


class CoordinatorRole(str, Enum):
    """Role of the coordinator in a transfer."""
    SOURCE = "source"      # Initiating the transfer
    TARGET = "target"      # Receiving the transfer
    OBSERVER = "observer"  # Monitoring only


class TransferPhase(str, Enum):
    """Phases of the two-phase commit protocol."""
    PREPARE = "prepare"
    COMMIT = "commit"
    ABORT = "abort"
    COMPENSATE = "compensate"


class DistributedTransactionCoordinator:
    """
    Coordinates distributed transactions across TEG layers.
    
    Implements a two-phase commit protocol with compensation:
    1. Prepare Phase: All participants prepare the transaction
    2. Commit Phase: If all prepared, commit; otherwise abort
    3. Compensation: Rollback in case of failures
    """
    
    def __init__(
        self,
        teg_id: str,
        protocol: CrossTEGTransferProtocol,
        teg_client_factory: Callable[..., any],
        db_session_factory=None,
    ):
        self.teg_id = teg_id
        self.protocol = protocol
        self.teg_client_factory = teg_client_factory

        # DB-backed coordination store (cross-worker visibility)
        self.store = CoordinationStore(
            db_session_factory or protocol.db_session_factory,
            teg_id,
        )

        # Local cache for active request lifecycle (fast reads within one request)
        self.active_coordinations: Dict[str, Dict] = {}
        self._lock = asyncio.Lock()
        self._told_open: set = set()   # 90-HS: the moves whose refusal this process has already logged as an error
        self.phase_timeouts = {
            TransferPhase.PREPARE: timedelta(seconds=30),
            TransferPhase.COMMIT: timedelta(seconds=60),
            TransferPhase.COMPENSATE: timedelta(seconds=120)
        }
        
        # Message handlers
        self.message_handlers = {
            "prepare_request": self._handle_prepare_request,
            "prepare_response": self._handle_prepare_response,
            "commit_request": self._handle_commit_request,
            "commit_response": self._handle_commit_response,
            "abort_request": self._handle_abort_request,
            "status_update": self._handle_status_update
        }
    
    async def coordinate_transfer(
        self,
        request: CrossTEGTransferRequest
    ) -> CrossTEGTransferResponse:
        """
        Coordinate a cross-TEG transfer as the source coordinator.
        
        This implements the full two-phase commit protocol:
        1. Local prepare (lock funds)
        2. Remote prepare (notify target)
        3. Decision (commit or abort)
        4. Execute decision on all participants
        """
        coordination_id = request.transfer_id

        # ── §P2 (2026-06-09): source-side idempotent-replay guard ──────────────────
        # A re-POST of /cross-teg/transfer with the SAME transfer_id (the registry retries on 5xx,
        # and the FX route legs retry connection drops, both with a stable transfer_id) must
        # NOT re-prepare: a decided transfer is only ever carried out (89-HC), never prepared again.
        # A connection-drop retry typically arrives ~100ms later, while the first attempt is still
        # before its decision, so that branch briefly polls instead of refusing.
        _existing = self.store.get_coordination(coordination_id)
        if _existing is not None and getattr(_existing, "role", None) == "source":
            if _existing.phase == RETURNED:     # 90-HS: given back is final
                return self._create_failure_response(request, GIVEN_BACK, "GIVEN_BACK")

            def _settled(row) -> bool:
                return row.phase in DECIDED or _row_status(row).endswith(("completed", "failed", "compensated"))

            if not _settled(_existing):
                for _ in range(40):  # 40 × 0.25s = 10s
                    await asyncio.sleep(0.25)
                    _existing = self.store.get_coordination(coordination_id)
                    if _existing is None or _settled(_existing):
                        break
                else:
                    logger.warning(f"[SOURCE] {coordination_id} still in-flight after wait — refusing re-drive")
                    return self._create_failure_response(
                        request, f"transfer {coordination_id} already in progress", "IN_FLIGHT")
            if _existing is not None and (_existing.phase in DECIDED or _row_status(_existing).endswith("completed")):
                return await self._replayed(request)
            # FAILED / COMPENSATED before any decision → a prior attempt aborted cleanly
            # (funds released) → fall through to a fresh re-drive of the same transfer_id.
        # ───────────────────────────────────────────────────────────────────────────

        # Persist coordination to DB (visible to all workers)
        try:
            saved = self.store.save_source_coordination(
                transfer_id=coordination_id,
                correlation_id=request.correlation_id,
                source_agent_id=request.source_agent_id,
                target_agent_id=request.target_agent_id,
                target_teg_id=request.target_teg_id,
                target_registry_id=request.target_registry_id,
                source_registry_id=request.source_registry_id,
                amount=request.amount,
                currency=request.currency,
                expires_at=request.expires_at,
                memo=request.memo or "",
            )
        except Exception as e:
            logger.error(f"Failed to persist coordination {coordination_id}: {e}")
            return self._create_failure_response(request, str(e), "DB_ERROR")
        # 89-HC: two requests of one id can both pass the guard above
        if saved == "decided":
            return await self._replayed(request)
        if saved == "returned":     # 90-HS: given back after the guard above had looked
            return self._create_failure_response(request, GIVEN_BACK, "GIVEN_BACK")
        if saved == "in_flight":
            return self._create_failure_response(request, f"transfer {coordination_id} already in progress", "IN_FLIGHT")

        # Local cache for this request's lifecycle
        async with self._lock:
            self.active_coordinations[coordination_id] = {
                "role": CoordinatorRole.SOURCE,
                "request": request,
                "phase": TransferPhase.PREPARE,
                "participants": {
                    self.teg_id: {"status": "preparing", "prepared_at": None},
                    request.target_teg_id: {"status": "waiting", "prepared_at": None}
                },
                "decision": None,
                "started_at": datetime.now(timezone.utc),
                "completed_at": None
            }

        try:
            # Phase 1: Prepare
            logger.info(f"Starting prepare phase for transfer {coordination_id}")
            
            # Local prepare (lock funds)
            local_prepared = await self._prepare_local(request)
            if not local_prepared:
                # Read the captured reason BEFORE _abort_coordination clears state.
                _perr = (self.active_coordinations.get(coordination_id) or {}).get("prepare_error", "") or ""
                await self._abort_coordination(coordination_id, "Local prepare failed")
                # Insufficient balance is a business/client condition → surface it distinctly
                # so the router returns 402 (not 500). _lock_funds error text starts with
                # "Insufficient balance. Available: …".
                if "insufficient balance" in _perr.lower():
                    return self._create_failure_response(request, _perr, "INSUFFICIENT_BALANCE")
                return self._create_failure_response(
                    request, "Failed to lock funds", "PREPARE_FAILED"
                )
            
            # Remote prepare (notify target TEG)
            remote_prepared = await self._prepare_remote(request)
            if not remote_prepared:
                silent = bool((self.active_coordinations.get(coordination_id) or {}).get("remote_unanswered"))   # read before the abort clears it
                await self._abort_coordination(coordination_id, "Remote prepare failed")
                if silent:
                    # 91-QR: the same clean abort, and the sentence says that nobody answered: a sender that waits tries again
                    return self._create_failure_response(
                        request, "Target TEG rejected transfer (no answer from the target ledger)", "REMOTE_PREPARE_FAILED"
                    )
                return self._create_failure_response(
                    request, "Target TEG rejected transfer", "REMOTE_PREPARE_FAILED"
                )
            
            # Phase 2: the decision and the payer's debit, in one step of the database (V0688 88-OS; V0686 86-DS: kept before
            # anyone is told to commit). A debit that cannot be written ends the transfer with nothing moved: the lock is no
            # reservation, so the funds may have been spent since it was set.
            logger.info(f"All participants prepared for transfer {coordination_id}")
            try:
                async with await self.protocol._acquire_agent_lock(request.source_agent_id):
                    decided = self.store.decide_commit(
                        coordination_id, lambda session: self.protocol.book_debit(session, request))
            except DebitShort as short:
                await self._abort_coordination(coordination_id, "The debit was refused: the funds are not there any more")
                return self._create_failure_response(request, str(short), "INSUFFICIENT_BALANCE")
            except DebitHeld:
                await self._abort_coordination(coordination_id, "The debit was refused: the funds are held")
                return self._create_failure_response(request, DEBIT_NOT_WRITTEN, "FUNDS_HELD")
            if decided is False:
                await self._abort_coordination(coordination_id, "The debit was not written")
                return self._create_failure_response(request, DEBIT_NOT_WRITTEN, "DECISION_NOT_KEPT")
            self.active_coordinations[coordination_id]["decision"] = "commit"
            self.active_coordinations[coordination_id]["phase"] = TransferPhase.COMMIT
            self.protocol.transfer_locks.pop(coordination_id, None)
            if decided is None:
                self._note_partial_commit(coordination_id, "whether its debit was written is not known")
                return self._create_failure_response(request, DECISION_UNKNOWN, "PARTIAL_COMMIT")

            # Phase 3: Commit
            commit_success = await self._commit_all_participants(coordination_id)
            if not commit_success:
                self._note_partial_commit(coordination_id, "debited here, not confirmed by the paid TEG yet")
                return self._create_failure_response(request, NOT_CONFIRMED, "PARTIAL_COMMIT")
            
            # Success! — persist to DB
            self.active_coordinations[coordination_id]["completed_at"] = datetime.now(timezone.utc)
            self.store.mark_completed(coordination_id)
            
            return CrossTEGTransferResponse(
                transfer_id=request.transfer_id,
                correlation_id=request.correlation_id,
                status=TransferStatus.COMPLETED,
                processing_teg_id=self.teg_id,
                success=True,
                message="Transfer completed successfully",
                # §PlanB-②: canonical cross-TEG id = bare transfer_id (== ES
                # TokensTransferred.data.transaction_id == both leg rows). Dropped the
                # cosmetic "tx_" prefix so getTegTransactionDetail resolves the listed leg id.
                transaction_hash=request.transfer_id
            )
            
        except asyncio.TimeoutError:
            logger.error(f"Coordination timeout for transfer {coordination_id}")
            if self._decided_here(coordination_id):
                self._note_partial_commit(coordination_id, "the coordination timed out after the decision")
                return self._create_failure_response(request, NOT_CONFIRMED, "PARTIAL_COMMIT")
            await self._abort_coordination(coordination_id, "Coordination timeout")
            return self._create_failure_response(
                request, "Transfer coordination timeout", "TIMEOUT"
            )
            
        except Exception as e:
            logger.error(f"Unexpected error in coordination {coordination_id}: {str(e)}")
            if self._decided_here(coordination_id):
                self._note_partial_commit(coordination_id, f"{type(e).__name__} after the decision")
                return self._create_failure_response(request, NOT_CONFIRMED, "PARTIAL_COMMIT")
            await self._abort_coordination(coordination_id, f"Unexpected error: {str(e)}")
            return self._create_failure_response(
                request, str(e), "UNEXPECTED_ERROR"
            )
            
        finally:
            # Cleanup coordination state
            async with self._lock:
                self.active_coordinations.pop(coordination_id, None)
    
    async def _prepare_local(self, request: CrossTEGTransferRequest) -> bool:
        """Prepare local resources (lock funds)."""
        try:
            lock_result = await self.protocol._lock_funds(
                transfer_id=request.transfer_id,
                agent_id=request.source_agent_id,
                amount=request.amount,
                expires_at=request.expires_at
            )
            
            if lock_result.locked:
                coordination = self.active_coordinations[request.transfer_id]
                coordination["participants"][self.teg_id] = {
                    "status": "prepared",
                    "prepared_at": datetime.now(timezone.utc)
                }
                return True

            # Capture WHY the local lock failed so coordinate_transfer can classify it
            # (insufficient-balance is a client/business condition → 402, not a 500).
            # _lock_funds returns locked=False WITHOUT raising for insufficient balance,
            # so this is the only place the reason is visible.
            _co = self.active_coordinations.get(request.transfer_id)
            if _co is not None:
                _co["prepare_error"] = getattr(lock_result, "error", None) or "local prepare failed"
            return False

        except Exception as e:
            _co = self.active_coordinations.get(request.transfer_id)
            if _co is not None:
                _co["prepare_error"] = f"exception: {e}"
            logger.error(f"Local prepare failed: {str(e)}")
            return False
    
    async def _prepare_remote(self, request: CrossTEGTransferRequest) -> bool:
        """Request remote TEG to prepare for incoming transfer."""
        try:
            target_client = self.teg_client_factory(
                request.target_teg_id,
                url_hint=getattr(request, 'target_teg_url', None)
            )

            request_data = {
                "source_teg_id": request.source_teg_id,
                "source_registry_id": request.source_registry_id,
                "source_agent_id": request.source_agent_id,
                "target_agent_id": request.target_agent_id,
                "amount": str(request.amount),
                "currency": request.currency,
                "correlation_id": request.correlation_id,
                "memo": request.memo,
                "expires_at": request.expires_at.isoformat(),
            }

            logger.info(
                f"Sending prepare to target TEG {request.target_teg_id} "
                f"for transfer {request.transfer_id}"
            )

            result = await target_client.prepare_transfer(
                transfer_id=request.transfer_id,
                request_data=request_data,
                auth_token=PEER_BEARER_PLACEHOLDER
            )

            if result.get("status") == "prepared":
                coordination = self.active_coordinations[request.transfer_id]
                coordination["participants"][request.target_teg_id] = {
                    "status": "prepared",
                    "prepared_at": datetime.now(timezone.utc)
                }
                logger.info(f"Remote TEG {request.target_teg_id} prepared for transfer {request.transfer_id}")
                return True

            logger.error(f"Remote prepare rejected for transfer {request.transfer_id}: {result}")
            return False

        except Exception as e:
            logger.error(f"Remote prepare failed for TEG {request.target_teg_id}: {str(e)}")
            if unanswered(e):
                self.active_coordinations.get(request.transfer_id, {})["remote_unanswered"] = True
            return False
    
    async def _replayed(self, request) -> CrossTEGTransferResponse:
        """The answer to a transfer id that is already decided or completed: finished first, then told as completed."""
        if not await self.confirm(request.transfer_id):
            return self._create_failure_response(request, NOT_CONFIRMED, "PARTIAL_COMMIT")
        logger.info(f"[SOURCE] idempotent replay: {request.transfer_id} already completed")
        return CrossTEGTransferResponse(
            transfer_id=request.transfer_id, correlation_id=request.correlation_id,
            status=TransferStatus.COMPLETED, processing_teg_id=self.teg_id, success=True,
            message="Transfer already completed (idempotent replay)", transaction_hash=request.transfer_id,
        )

    def _decided_here(self, coordination_id: str) -> bool:
        return (self.active_coordinations.get(coordination_id) or {}).get("decision") == "commit"

    def _note_partial_commit(self, coordination_id: str, what: str) -> None:
        """§MONEY-R31: a move that stands on one side only for now. Counted where an alert can watch it; the repeat carries
        it out, so no person has to act on this line."""
        if CROSS_TEG_PARTIAL_COMMIT_TOTAL is not None:
            try:
                CROSS_TEG_PARTIAL_COMMIT_TOTAL.labels(teg_id=str(self.teg_id)).inc()
            except Exception:  # noqa: BLE001 (never let telemetry mask the money state)
                logger.exception("[CROSS-TEG] partial-commit counter failed")
        logger.warning(
            "[CROSS-TEG] PARTIAL COMMIT for transfer %s: %s; the record says how far it is, and a decided transfer is "
            "asked again until both TEGs said so.",
            coordination_id, what,
        )

    async def _commit_all_participants(self, coordination_id: str) -> bool:
        """Ask the paid TEG to commit. This TEG's own part, the debit, is written with the decision (V0688 88-OS), so a
        credit without a debit cannot happen."""
        request = self.active_coordinations[coordination_id]["request"]
        try:
            return await asyncio.wait_for(
                self._commit_remote(request), timeout=self.phase_timeouts[TransferPhase.COMMIT].total_seconds())
        except asyncio.TimeoutError:
            logger.error(f"Commit phase timeout for {coordination_id}")
            return False
    
    async def confirm(self, transfer_id: str) -> bool:
        """True when this decided transfer counts as finished: both TEGs said so, or it is from a release that never wrote
        that down. An open one is carried out now."""
        row = self.store.get_coordination(transfer_id)
        if row is None or row.role != "source":
            return False
        if row.phase != "commit":   # "done", or a record that carries no phase
            return _row_status(row) == "completed"
        if _row_status(row) == "completed" and self.store.is_from_before(row):
            return True
        if await self.finish_decided(row):
            return True
        again = self.store.get_coordination(transfer_id)   # the first attempt may have had its answer meanwhile
        return again is not None and again.phase == BOTH_COMMITTED

    async def finish_decided(self, row, *, repeat: bool = False) -> bool:
        """Carry a decided transfer out: the debit if an earlier release left it unwritten, then ask the paid TEG, and
        write "done" when it says that it committed. False leaves the record as it is, to be asked again. Every step can be
        repeated: both TEGs book a transfer under its own id, once."""
        if _row_status(row) not in ("committed", "completed"):
            return False
        try:
            if _row_status(row) == "committed":
                async with await self.protocol._acquire_agent_lock(row.source_agent_id):
                    if not self.store.book_decided(row.transfer_id, self.protocol.book_debit):
                        return False
            if not await self._commit_remote(row, repeat=repeat):
                return False
            self.store.mark_completed(row.transfer_id)
            return True
        except Exception as e:  # noqa: BLE001
            logger.error(f"[CROSS-TEG] the decided transfer {row.transfer_id} is still open: {type(e).__name__}: {e}")
            return False

    async def finish_open_commits(self, older_than_s: float = OPEN_COMMIT_QUIET_SEC, limit: int = FINISH_BATCH) -> List[Any]:
        """One round of the repeat (89-HC): the open transfers nobody has touched for a while, one at a time. A paid TEG that
        did not confirm one is left alone for the rest of the round. Returns the records it finished."""
        finished: List[Any] = []
        silent: set = set()
        for _ in range(limit):
            row = self.store.claim_open_commit(older_than_s, silent)
            if row is None:
                break
            if await self.finish_decided(row, repeat=True):
                logger.info(f"[CROSS-TEG] the open transfer {row.transfer_id} is confirmed by {row.target_teg_id}")
                finished.append(row)
            else:
                silent.add(row.target_teg_id)
        return finished

    async def return_refused(self, transfer_id: str, reason: str) -> str:
        """An administrator's act on a decided transfer the paid TEG does not confirm (90-HS). The paid TEG is asked whether it
        will ever credit it; only its own "never" moves units back to the payer, and its "credited" finishes the record.
        Returns "returned", "arrived", "no_word" (it did not say: nothing changed) or "not_open"."""
        row = self.store.open_commit(transfer_id)
        if row is None:
            return self.store.ended(transfer_id) or "not_open"     # pressed again: the same answer
        try:
            client = self.teg_client_factory(row.target_teg_id, url_hint=None)
            said = await client.refuse_transfer(transfer_id=transfer_id, auth_token=PEER_BEARER_PLACEHOLDER)
            # the word counts only about this transfer and under the paid ledger's own name
            asked_about = (said.get("transfer_id") == transfer_id
                           and _partner_rule.peer_key(said.get("teg_id")) == _partner_rule.peer_key(row.target_teg_id))
            answer = said.get("answer") if asked_about else None
        except Exception as e:  # noqa: BLE001  no answer, a refusal of the call, a ledger that has no such leg: no word
            logger.warning(f"[CROSS-TEG] {row.target_teg_id} did not say what it will do with {transfer_id}: {type(e).__name__}: {e}")
            return "no_word"
        if answer == CREDITED:
            self.store.mark_completed(transfer_id)
            return "arrived"
        if answer != NEVER:
            return "no_word"
        note = f"returned to the payer: {row.target_teg_id} will never credit it. {reason}"
        async with await self.protocol._acquire_agent_lock(row.source_agent_id):
            done = self.store.return_decided(transfer_id, note, self.protocol.book_return)
        if not done:
            return self.store.ended(transfer_id) or "not_open"
        logger.warning(f"[CROSS-TEG] {transfer_id}: {note}")
        return "returned"

    async def _commit_remote(self, request, *, repeat: bool = False) -> bool:
        """Request remote TEG to commit the transfer (credit recipient). `request` names the transfer and the TEG: the
        request itself, or its record when it is asked again."""
        try:
            target_client = self.teg_client_factory(
                request.target_teg_id,
                url_hint=getattr(request, 'target_teg_url', None)
            )

            logger.info(
                f"Sending commit to target TEG {request.target_teg_id} "
                f"for transfer {request.transfer_id}"
            )

            result = await target_client.commit_transfer(
                transfer_id=request.transfer_id,
                auth_token=PEER_BEARER_PLACEHOLDER,
                **({"asked_again": True} if repeat else {}),
            )

            if result.get("status") == "committed":
                logger.info(f"Remote TEG {request.target_teg_id} committed transfer {request.transfer_id}")
                return True

            self._not_confirmed(request.transfer_id, repeat, f"Remote commit rejected for transfer {request.transfer_id}: {result}")
            return False

        except Exception as e:
            self._not_confirmed(request.transfer_id, repeat, f"Remote commit failed for TEG {request.target_teg_id}: {str(e)}")
            return False

    def _not_confirmed(self, transfer_id: str, repeat: bool, said: str) -> None:
        """One error per move and process: the repeats after it are asked every few seconds and say the same (90-HS)."""
        if repeat and transfer_id in self._told_open:
            logger.debug(said)
            return
        self._told_open.add(transfer_id)
        logger.error(said)

    async def _abort_coordination(self, coordination_id: str, reason: str):
        """Abort the coordination and compensate all prepared participants."""
        coordination = self.active_coordinations.get(coordination_id)
        if not coordination:
            return

        if coordination["decision"] == "commit":   # 89-HC: a decided transfer is never undone
            logger.warning(f"Coordination {coordination_id} broke off after its decision ({reason}): it stays open")
            self.active_coordinations.pop(coordination_id, None)
            return

        logger.warning(f"Aborting coordination {coordination_id}: {reason}")
        self.store.mark_failed(coordination_id, reason)
        
        coordination["phase"] = TransferPhase.ABORT
        coordination["decision"] = "abort"
        
        # Compensate all prepared participants
        request = coordination["request"]
        for teg_id, participant in coordination["participants"].items():
            if participant["status"] == "prepared":
                if teg_id == self.teg_id:
                    # Compensate local
                    await self.protocol._compensate_transfer(
                        transfer_id=request.transfer_id,
                        agent_id=request.source_agent_id,
                        amount=request.amount,
                        reason=reason
                    )
                else:
                    # Send abort to remote TEG
                    try:
                        remote_client = self.teg_client_factory(teg_id)
                        await remote_client.abort_transfer(
                            transfer_id=request.transfer_id,
                            reason=reason,
                            auth_token=PEER_BEARER_PLACEHOLDER
                        )
                        logger.info(f"Abort sent to remote TEG {teg_id}")
                    except Exception as abort_err:
                        logger.error(f"Failed to send abort to TEG {teg_id}: {str(abort_err)}")

        # Clean up coordination state to prevent memory leak
        self.active_coordinations.pop(coordination_id, None)

    def _create_failure_response(
        self,
        request: CrossTEGTransferRequest,
        message: str,
        error_code: str
    ) -> CrossTEGTransferResponse:
        """Create a failure response."""
        return CrossTEGTransferResponse(
            transfer_id=request.transfer_id,
            correlation_id=request.correlation_id,
            status=TransferStatus.FAILED,
            processing_teg_id=self.teg_id,
            success=False,
            message=message,
            error_code=error_code
        )
    
    async def handle_incoming_message(self, message_type: str, message: Dict):
        """Handle incoming coordination messages from other TEGs."""
        handler = self.message_handlers.get(message_type)
        if handler:
            await handler(message)
        else:
            logger.warning(f"Unknown message type: {message_type}")
    
    async def _handle_prepare_request(self, message: Dict):
        """Handle incoming prepare request as target TEG.

        Validates the transfer data and stores it as a pending coordination
        so the subsequent commit can credit the recipient.
        """
        transfer_id = message["transfer_id"]
        data = message.get("data", {})

        logger.info(f"[TARGET] Received prepare request for transfer {transfer_id}")

        # 89-HD: a receiver with no account here whose home is another network is refused now, while nothing has moved: at the
        # commit, after the payer is debited, the same guard would refuse the credit for good.
        if not self.store.has_account(data.get("target_agent_id")):
            from ...database.home_frame_resolver import async_check_home_or_raise
            await async_check_home_or_raise(data["target_agent_id"])

        # Persist to DB (visible to all workers for the commit phase). 89-HC: "prepared" is said only when this is written; a
        # failure here is the answer, and the paying TEG ends the transfer with nothing moved.
        self.store.save_target_coordination(transfer_id, {**data, "source_identity": message.get("caller")})

        # Also cache locally for fast access within this worker
        async with self._lock:
            self.active_coordinations[transfer_id] = {
                "role": CoordinatorRole.TARGET,
                "data": data,
                "auth_token": message.get("auth_token"),
                "phase": TransferPhase.PREPARE,
                "participants": {
                    data.get("source_teg_id", "unknown"): {"status": "prepared"},
                    self.teg_id: {"status": "prepared", "prepared_at": datetime.now(timezone.utc)}
                },
                "decision": None,
                "started_at": datetime.now(timezone.utc),
                "completed_at": None
            }

        logger.info(
            f"[TARGET] Prepared for incoming transfer {transfer_id}: "
            f"{data.get('amount')} from {data.get('source_agent_id')} "
            f"to {data.get('target_agent_id')}"
        )

    async def _handle_prepare_response(self, message: Dict):
        """Handle prepare response from participant (source coordinator only)."""
        transfer_id = message.get("transfer_id")
        coordination = self.active_coordinations.get(transfer_id)
        if coordination:
            teg_id = message.get("teg_id", "unknown")
            coordination["participants"][teg_id] = {
                "status": "prepared",
                "prepared_at": datetime.now(timezone.utc)
            }
            logger.info(f"[SOURCE] Prepare response received from {teg_id} for {transfer_id}")

    async def _handle_commit_request(self, message: Dict):
        """Handle incoming commit request — credit the recipient via accept_transfer.

        This is the critical step where the target TEG actually credits
        the recipient's balance, completing the distributed transaction.

        DB-backed: if the in-memory cache doesn't have the coordination
        (prepare was on a different worker), load it from the DB.
        """
        transfer_id = message["transfer_id"]

        # 89-HD: a record of this side that says completed was credited, however its credit was booked (releases before one id
        # booked once wrote it under another one): it is said again and nothing is booked.
        done = self.store.get_coordination(transfer_id)
        if done is not None and done.role == "target" and done.status == CrossTEGTransferStatus.COMPLETED:
            self.active_coordinations.pop(transfer_id, None)
            logger.info(f"[TARGET] Transfer {transfer_id} is completed here: said again")
            return

        coordination = self.active_coordinations.get(transfer_id)

        if not coordination:
            # Cross-worker scenario: prepare was on a different worker.
            # Load coordination from DB.
            db_record = self.store.get_coordination(transfer_id)
            if db_record and db_record.role == "target":
                logger.info(f"[TARGET] Loaded coordination from DB for {transfer_id} (cross-worker)")
                coordination = {
                    "role": CoordinatorRole.TARGET,
                    "data": {
                        "source_teg_id": db_record.source_teg_id,
                        "source_agent_id": db_record.source_agent_id,
                        "target_agent_id": db_record.target_agent_id,
                        "amount": str(db_record.amount),
                        "correlation_id": db_record.correlation_id,
                        "currency": db_record.currency,
                    },
                    "auth_token": message.get("auth_token"),
                    "phase": TransferPhase.PREPARE,
                }
            else:
                raise Exception(f"No prepared coordination found for transfer {transfer_id} (checked local + DB)")

        if coordination.get("role") != CoordinatorRole.TARGET:
            raise Exception(f"Unexpected commit request — this TEG is {coordination.get('role')}, not TARGET")

        data = coordination["data"]

        logger.info(f"[TARGET] Committing transfer {transfer_id}: crediting {data.get('target_agent_id')}")

        # Build the accept request and credit the recipient
        accept_request = TransferAcceptRequest(
            transfer_id=transfer_id,
            correlation_id=data.get("correlation_id", transfer_id),
            source_teg_id=data.get("source_teg_id", "unknown"),
            amount=Decimal(data["amount"]),
            recipient_agent_id=data["target_agent_id"],
            authorization_token=message.get("auth_token", "")
        )

        result = await self.protocol.accept_transfer(accept_request)

        if not result.accepted:
            raise Exception(f"Failed to accept transfer {transfer_id}: {result.error}")

        # Mark completed — DB + local cache
        coordination["phase"] = TransferPhase.COMMIT
        coordination["decision"] = "commit"
        coordination["completed_at"] = datetime.now(timezone.utc)
        self.store.mark_completed(transfer_id)
        async with self._lock:
            self.active_coordinations.pop(transfer_id, None)

        logger.info(
            f"[TARGET] Successfully committed transfer {transfer_id}: "
            f"credited {data['amount']} to {data['target_agent_id']}"
        )

    async def _handle_commit_response(self, message: Dict):
        """Handle commit response from participant (source coordinator only)."""
        transfer_id = message.get("transfer_id")
        coordination = self.active_coordinations.get(transfer_id)
        if coordination:
            teg_id = message.get("teg_id", "unknown")
            coordination["participants"][teg_id] = {
                "status": "committed",
                "committed_at": datetime.now(timezone.utc)
            }
            logger.info(f"[SOURCE] Commit response received from {teg_id} for {transfer_id}")

    async def _handle_abort_request(self, message: Dict):
        """Handle incoming abort request — clean up any prepared state."""
        transfer_id = message["transfer_id"]
        reason = message.get("reason", "Unknown")
        self.store.end_prepared(transfer_id, str(reason))   # 89-HD: the stored record ends too, not the memory alone

        coordination = self.active_coordinations.get(transfer_id)
        if coordination:
            coordination["phase"] = TransferPhase.ABORT
            coordination["decision"] = "abort"
            async with self._lock:
                self.active_coordinations.pop(transfer_id, None)
            logger.info(f"[TARGET] Aborted transfer {transfer_id}: {reason}")
        else:
            logger.warning(f"[TARGET] Abort for unknown transfer {transfer_id} (already cleaned up?)")

    async def _handle_status_update(self, message: Dict):
        """Handle status update from participant."""
        transfer_id = message.get("transfer_id")
        new_status = message.get("new_status")
        updated_by = message.get("updated_by_teg")

        coordination = self.active_coordinations.get(transfer_id)
        if coordination:
            logger.info(
                f"Status update for {transfer_id}: {new_status} (from TEG {updated_by})"
            )
        else:
            logger.debug(f"Status update for unknown/completed transfer {transfer_id}")
    
    async def sweep_expired_coordinations(
        self,
        batch_limit: int = 100,
        emit_audit: Optional[Callable[[str, str, Dict[str, Any]], Awaitable[None]]] = None,
    ) -> Dict[str, int]:
        """DB-backed sweep for expired source-side coordinations (§pass26).

        Ends what was never decided: an INITIATED record past its expires_at has its funds released
        (`protocol._compensate_transfer`, marks it COMPENSATED) and emits CrossTEGCoordinationAbortedByExpiry.
        So does a record that was marked failed and still carries its lock mark (89-HD: the process ended between the
        mark and the release, or the release failed): released by what the balance journal says is still locked for it.
        A decided record is not this sweep's business (89-HC): it is carried out by finish_open_commits, without
        a last try and without an expiry. "resumed" stays 0 here; the sweeper counts what the repeat finished.

        Per-row errors are isolated and emit CrossTEGSweepErrored.

        Args:
            batch_limit: maximum rows to process per cycle
            emit_audit: async callback (event_type, aggregate_id, data) for
                audit event emission. None disables emission (useful for tests).

        Returns:
            Dict with keys: checked, aborted, resumed, errors (all int).
        """
        stats: Dict[str, int] = {"checked": 0, "aborted": 0, "resumed": 0, "errors": 0}
        cutoff = datetime.now(timezone.utc)

        # 1. Snapshot expired source-side rows (this TEG's rows only).
        db_factory = self.store._db_factory
        gen = db_factory()
        session = next(gen)
        try:
            result = session.execute(
                select(CrossTEGTransfer)
                .where(
                    CrossTEGTransfer.role == "source",
                    CrossTEGTransfer.source_teg_id == self.teg_id,
                    CrossTEGTransfer.expires_at < cutoff,
                    CrossTEGTransfer.status == CrossTEGTransferStatus.INITIATED,
                    CrossTEGTransfer.completed_at.is_(None),
                )
                .order_by(CrossTEGTransfer.expires_at.asc())
                .limit(batch_limit)
            )
            expired_rows = []
            for row in result.scalars():
                # Detach so attributes remain accessible after session close.
                session.expunge(row)
                expired_rows.append(row)
        finally:
            try:
                next(gen)
            except StopIteration:
                pass

        stats["checked"] = len(expired_rows)
        try:
            left_behind = self.store.failed_with_a_lock(cutoff, batch_limit)
        except Exception as e:
            stats["errors"] += 1
            logger.error(f"[CrossTegSweeper] The failed records that hold a lock could not be read: {e}")
            left_behind = []
        stats["checked"] += len(left_behind)
        for row in left_behind:
            try:
                if not await self.protocol._compensate_transfer(transfer_id=row.transfer_id, agent_id=row.source_agent_id,
                                                                amount=row.amount, reason="expired_by_sweep", left_behind=True):
                    continue
                stats["aborted"] += 1
                logger.info(f"[CrossTegSweeper] Closed the failed transfer {row.transfer_id} that held a lock (agent={row.source_agent_id})")
                if emit_audit:
                    await emit_audit("CrossTEGCoordinationAbortedByExpiry", row.source_agent_id,
                                     _build_audit_payload(row, cutoff, prior_status="failed"))
            except Exception as e:
                stats["errors"] += 1
                logger.error(f"[CrossTegSweeper] Failed to release {row.transfer_id}: {e}", exc_info=True)

        # 2. Process each row.
        for row in expired_rows:
            try:
                await self.protocol._compensate_transfer(
                    transfer_id=row.transfer_id,
                    agent_id=row.source_agent_id,
                    amount=row.amount,
                    reason="expired_by_sweep",
                )
                stats["aborted"] += 1
                logger.info(
                    f"[CrossTegSweeper] Aborted expired INITIATED transfer "
                    f"{row.transfer_id} (agent={row.source_agent_id}, amount={row.amount})"
                )
                if emit_audit:
                    await emit_audit(
                        "CrossTEGCoordinationAbortedByExpiry",
                        row.source_agent_id,
                        _build_audit_payload(row, cutoff, prior_status="initiated"),
                    )
            except Exception as e:
                stats["errors"] += 1
                logger.error(
                    f"[CrossTegSweeper] Failed to sweep {row.transfer_id}: {e}",
                    exc_info=True,
                )
                if emit_audit:
                    try:
                        await emit_audit(
                            "CrossTEGSweepErrored",
                            row.source_agent_id,
                            {
                                "transfer_id": row.transfer_id,
                                "source_agent_id": row.source_agent_id,
                                "amount": str(row.amount),
                                "prior_status": (
                                    row.status.value
                                    if hasattr(row.status, "value")
                                    else str(row.status)
                                ),
                                "error": str(e)[:1000],
                            },
                        )
                    except Exception:
                        pass

        return stats

    async def sweep_stale_bookkeeping(
        self,
        batch_limit: int = 2000,
        age_hours: int = 24,
    ) -> Dict[str, int]:
        """Status-only write-down of stale FUNDS_LOCKED bookkeeping rows (§V0050).

        The async lock leg (`/cross-teg/lock-async`) debits the sender into the
        cross-frame escrow system account and records a FUNDS_LOCKED row
        (expires_at=+5min) -- but no source-side code ever advances that row,
        even on successful settlement, so every async cross-registry transfer
        leaks one permanent row (~7k/day; 268k backlog found 2026-06-10). The
        VALUE is settled or refunded by the escrow/refund machinery; only the
        coordination row is stale.

        Rows expired for more than `age_hours` are marked SWEPT. Deliberately
        STATUS-ONLY: this path never touches locked_balance, so routing rows
        through `_compensate_transfer` would decrement locks that were never
        taken (the F1 failure class). The escrow_lock_reconciler already
        excludes expired rows (`expires_at > now()` filter in its in-flight
        CTE), so this changes its arithmetic by exactly zero. Replay guards
        are unaffected: lock-async idempotency keys on row EXISTENCE, credit
        dedup keys on COMPLETED.

        Returns:
            Dict with keys: swept (rows written down this call), remaining
            (rows still matching the stale predicate after the write-down).
        """
        stats: Dict[str, int] = {"swept": 0, "remaining": 0}
        db_factory = self.store._db_factory
        gen = db_factory()
        session = next(gen)
        try:
            result = session.execute(
                text("""
                    WITH c AS (
                        SELECT transfer_id FROM cross_teg_transfers
                         WHERE role = 'source'
                           AND source_teg_id = :teg
                           AND status = 'FUNDS_LOCKED'
                           AND completed_at IS NULL
                           AND expires_at < now() - make_interval(hours => :age)
                         ORDER BY expires_at ASC
                         LIMIT :batch
                         FOR UPDATE SKIP LOCKED
                    )
                    UPDATE cross_teg_transfers t
                       SET status = 'SWEPT',
                           completed_at = now(),
                           updated_at = now(),
                           error_message = '[STALE-SWEEP V0050] async-leg bookkeeping; value settled/refunded via escrow ledger'
                      FROM c
                     WHERE t.transfer_id = c.transfer_id
                """),
                {"teg": self.teg_id, "age": age_hours, "batch": batch_limit},
            )
            session.commit()
            stats["swept"] = int(result.rowcount or 0)

            remaining = session.execute(
                text("""
                    SELECT count(*) FROM cross_teg_transfers
                     WHERE role = 'source'
                       AND source_teg_id = :teg
                       AND status = 'FUNDS_LOCKED'
                       AND completed_at IS NULL
                       AND expires_at < now() - make_interval(hours => :age)
                """),
                {"teg": self.teg_id, "age": age_hours},
            ).scalar()
            stats["remaining"] = int(remaining or 0)
        finally:
            try:
                next(gen)
            except StopIteration:
                pass
        return stats

    async def sweep_stale_exchange_legs(
        self,
        batch_limit: int = 500,
        age_hours: int = 24,
    ) -> Dict[str, int]:
        """Status-only write-down of ORPHANED `exref:ord-...` deposit legs (2026-07-29).

        `/admin/exchange/move` already writes down a stale PENDING row — but only when a
        NEW attempt arrives with the same idempotency key. An order that was rejected is
        terminal: no retry ever comes, so its pending leg sits forever. Four such rows
        were found on frame-a, the oldest from 2026-06-13, totalling 86.79 AVT NOMINAL —
        and moving no money at all.

        That last point is the whole safety argument and it was MEASURED, not assumed:
        the escrow invariant read exactly 0 (nothing extra had landed in escrow) and the
        supply delta read 0.0 (nothing had vanished), so these legs never touched a
        balance. Hence status-only. A refund here would invent money and break Δ=0 —
        the opposite of a fix.

        Rows are matched on the `exref:ord-` prefix so this can use the index, and only
        those older than `age_hours` (a live leg is written down by the endpoint's own
        120-second rule long before this).
        """
        stats: Dict[str, int] = {"swept": 0, "remaining": 0}
        db_factory = self.store._db_factory
        gen = db_factory()
        session = next(gen)
        try:
            result = session.execute(
                text("""
                    WITH c AS (
                        SELECT transaction_id FROM teg_transactions
                         WHERE attached_message LIKE 'exref:ord-%'
                           AND status = 'pending'
                           AND timestamp < now() - make_interval(hours => :age)
                         ORDER BY timestamp ASC
                         LIMIT :batch
                         FOR UPDATE SKIP LOCKED
                    )
                    UPDATE teg_transactions t
                       SET status = 'failed',
                           error_message = LEFT(
                               COALESCE(t.error_message, '')
                               || ' | ORPHAN-EXREF-SWEEP: order terminal, no retry will come; '
                                  'status-only, balances untouched',
                               256)
                      FROM c
                     WHERE t.transaction_id = c.transaction_id
                """),
                {"age": age_hours, "batch": batch_limit},
            )
            session.commit()
            stats["swept"] = int(result.rowcount or 0)
            remaining = session.execute(
                text("""
                    SELECT count(*) FROM teg_transactions
                     WHERE attached_message LIKE 'exref:ord-%'
                       AND status = 'pending'
                       AND timestamp < now() - make_interval(hours => :age)
                """),
                {"age": age_hours},
            ).scalar()
            stats["remaining"] = int(remaining or 0)
        finally:
            try:
                next(gen)
            except StopIteration:
                pass
        return stats

    async def sweep_stale_outflows(
        self,
        batch_limit: int = 500,
        age_hours: int = 72,
    ) -> Dict[str, int]:
        """Status-only write-down of stale cross-TEG fund-send rows (2026-07-29).

        `/admin/treasury/cross-teg-fund-send` debits the treasury and inserts the
        TEGTransaction in ONE commit, then calls the peer. Three ways to end up
        with a permanent `pending` row:
          - peer 5xx / network → left pending ON PURPOSE for a retry (Phase 3c);
          - peer 4xx → the compensation path re-credits and marks the row, but
            for a long time that write could not commit at all (invalid enum,
            then a VARCHAR(256) overflow) and took the re-credit down with it;
          - peer 2xx → the success write hit the same overflow, so a transfer the
            peer HAD already settled stayed recorded as `pending`.
        13 such rows were found fleet-wide on 2026-07-29 (frame-a 8, b 2, c 3),
        the oldest from 2026-05-16, and nothing had ever swept them.

        Rows older than `age_hours` are marked `failed`. Deliberately STATUS-ONLY:
        it never re-credits. Re-crediting would ADD to circulating without a
        matching issuance and BREAK Δ=0 — returning that value is a supply
        operation, not a sweep, and must be done deliberately.

        The age floor is generous (default 72h) precisely because the transient
        path leaves rows pending on purpose; a swept row is one no retry came
        back for. Sweeping is NOT terminal for retryability: the fund-send resume
        branch treats `failed` like `pending` (re-attempt delivery, no re-debit),
        so a swept row can still be driven to completion later.

        Returns:
            Dict with keys: swept (rows written down this call), remaining
            (rows still matching the stale predicate afterwards).
        """
        stats: Dict[str, int] = {"swept": 0, "remaining": 0}
        db_factory = self.store._db_factory
        gen = db_factory()
        session = next(gen)
        try:
            result = session.execute(
                text("""
                    WITH c AS (
                        SELECT transaction_id FROM teg_transactions
                         WHERE transaction_type LIKE 'cross_teg_outflow%'
                           AND status = 'pending'
                           AND timestamp < now() - make_interval(hours => :age)
                         ORDER BY timestamp ASC
                         LIMIT :batch
                         FOR UPDATE SKIP LOCKED
                    )
                    UPDATE teg_transactions t
                       SET status = 'failed',
                           attached_message = LEFT(
                               COALESCE(t.attached_message, '')
                               || ' | STALE-SWEEP: no terminal outcome recorded; status-only, balances untouched',
                               256)
                      FROM c
                     WHERE t.transaction_id = c.transaction_id
                """),
                {"age": age_hours, "batch": batch_limit},
            )
            session.commit()
            stats["swept"] = int(result.rowcount or 0)

            remaining = session.execute(
                text("""
                    SELECT count(*) FROM teg_transactions
                     WHERE transaction_type LIKE 'cross_teg_outflow%'
                       AND status = 'pending'
                       AND timestamp < now() - make_interval(hours => :age)
                """),
                {"age": age_hours},
            ).scalar()
            stats["remaining"] = int(remaining or 0)
        finally:
            try:
                next(gen)
            except StopIteration:
                pass
        return stats
