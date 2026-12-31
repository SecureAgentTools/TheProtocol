"""THE SHARED ESCROW RAIL (P1, 2026-07-25) — extracted verbatim from ``guild_escrow`` so THE GUILD
and the CONTRACT SPINE move money through ONE mover instead of two.

Escrow = the TEG **treasury**, using the EXACT fee-free, Δ=0 primitives that eval_runner and the
reward waterfall already use — NO new money path (rule-13), NO TEG change, NO AGORA-escrow (I-X3)
interference:

  • DEPOSIT:  <source> ── TEG /admin/treasury/receive ──▶ treasury   (agent debited, fee-free)
  • PAYOUT :  treasury ── _fund_agent_from_treasury_internal ──▶ agent

Every leg is a zero-sum move between real balance accounts → the supply invariant is untouched
(Δ=0 by construction). Each domain's claim on the treasury is tracked authoritatively in its OWN
table (`guild_work_orders` Σ open bounties · `contracts` Σ escrowed-unreleased); the treasury is a
shared pool and each domain is net-neutral on it (deposits == payouts+refunds per ref).

The caller composes the FULL reference string and passes it as ``ref``:

    guildref:{order_id}:{leg}      (THE GUILD — unchanged on the wire)
    ctrref:{contract_id}:{leg}     (the contract spine)

Idempotency (two layers — the 2026-07-24 hardening, verbatim):
  1. STATE MACHINE (primary): every caller CLAIMS its status transition first (a guarded
     ``UPDATE … WHERE status=<prev>``, committed BEFORE the money leg) so a concurrent/retried call
     cannot re-pay. **Never add a money leg without a status claim in front of it.**
  2. TEG DURABLE RAIL (backstop): every leg carries ``Idempotency-Key: <ref>`` — the TEG
     treasury/reward-fund rails claim it in ``teg_idempotency_records`` in the same txn as the
     balance move, so a replayed leg returns the cached result and moves NOTHING. A replay with a
     DIFFERENT amount for the same key 409s (param-hash mismatch) instead of double-paying — which
     is what lets reapers safely RE-DRIVE crash-stranded money states exactly-once.
     The TEG keeps that record for 24 HOURS. A leg sent again after that moves again, so whoever re-drives one asks the
     ledger's rows first (``sent_already``), which carry the reference for good (V0686).
"""
from __future__ import annotations

import logging
from decimal import Decimal
from typing import Dict, Iterable, Set

import httpx

from ..core.typed_refusal import AGENT_SUSPENDED

logger = logging.getLogger(__name__)


def _teg():
    """Lazy import of TEG plumbing (avoids import cycles with teg_integration at module load)."""
    from agentvault_registry.routers.teg_integration import (
        TEG_API_BASE_URL, TEG_API_V1_PREFIX, TEG_ADMIN_API_KEY, get_httpx_verify,
    )
    return TEG_API_BASE_URL, TEG_API_V1_PREFIX, TEG_ADMIN_API_KEY, get_httpx_verify


async def escrow_deposit(source_did: str, amount: Decimal, ref: str, *,
                         reason: str = "escrow_hold", returns_stage: bool = False) -> dict:
    """<source> → treasury. Holds funds under ``ref`` (the FULL reference, caller-composed).
    ``returns_stage`` (89-LH): units staged on ``source`` go back; a suspended source does not keep them.
    Fee-free admin move (TEG admin/treasury/receive). Raises ``EscrowError`` on failure so the
    caller aborts (and, if it claimed a status first, reverts its claim)."""
    if amount <= 0:
        return {"status": "skipped_zero"}
    base, pfx, key, verify = _teg()
    async with httpx.AsyncClient(verify=verify()) as client:
        resp = await client.post(
            f"{base}{pfx}/admin/treasury/receive",
            json={"source_agent_id": source_did, "amount": str(amount),
                  "reason": reason, "reference_id": ref, **({"returns_stage": True} if returns_stage else {})},
            headers={"Authorization": f"Bearer {key}",
                     "Idempotency-Key": ref}, timeout=20.0,
        )
    if resp.status_code != 200:
        # §LEDGERGATE (V0598): the TEG's ledger gate refused the deposit (nothing moved): its sentence, as it came
        from agentvault_registry.services.ledger_unavailable import ledger_refusal
        _refusal = ledger_refusal(resp)
        if _refusal is not None:
            raise EscrowError(503, _refusal.detail, headers=_refusal.headers)
        detail = _detail(resp)
        from agentvault_registry.services.payout_outcome import refused_again
        raise EscrowError(resp.status_code, f"escrow deposit failed: {detail}", payer_stopped=_payer_is_stopped(resp),
                          again=refused_again(resp.status_code, _said(resp)))
    return resp.json()


async def escrow_payout(db, target_did: str, amount: Decimal, ref: str, *,
                        reason: str) -> dict:
    """Treasury → agent (settle / refund / split leg). Reuses the blessed reward-funding waterfall
    helper (fee-free, Δ=0). ``reason`` must be one of the waterfall-known families
    (guild_settle / guild_refund / contract_settle / contract_refund)."""
    if amount <= 0:
        return {"status": "skipped_zero"}
    from agentvault_registry.routers.teg_integration import (
        _fund_agent_from_treasury_internal, TreasuryFundAgentRequest,
    )
    req = TreasuryFundAgentRequest(
        target_agent_did=target_did, amount=str(amount),
        reason=reason, reference_id=ref,
    )
    return await _fund_agent_from_treasury_internal(
        db, req, actor_label=reason.split("_", 1)[0], idempotency_key=ref)


async def moved_under(db, refs: Iterable[str]) -> Dict[str, Decimal]:
    """What the ledger's own rows say moved under these references, whatever their age: {reference: amount}, the rows of
    `rows_under` summed. A reference it holds nothing under is absent."""
    return {ref: sum((Decimal(str(row["amount"])) for row in rows), Decimal(0))
            for ref, rows in (await rows_under(db, refs)).items()}


async def rows_under(db, refs: Iterable[str]) -> Dict[str, list]:
    """The ledger's completed rows under these references, whatever their age: {reference: [row, ...]}. A reference it
    holds nothing under is absent. The TEG forgets an Idempotency-Key after 24 hours and the reference stays on the row, so a
    leg that an earlier attempt may have sent is asked for here before it is sent.

    Only a row this rail wrote counts. A payout names its source (``ref:<reference>|via:<source>``, in the move's own
    transaction) and comes from the treasury or the fee account; a deposit is ``ref:<reference>`` under the treasury's own
    type. An agent may write any text on a transfer of its own, as often as it likes: such a row is neither, and the TEG
    leaves it out of the answer.

    Raises forensic_readers.ReadFailed when the ledger gave no whole answer, which never means that nothing moved."""
    from agentvault_registry.config import settings
    from agentvault_registry.services.forensic_readers import FrameReaders, ReadFailed
    marks: Dict[str, str] = {}
    for ref in refs:
        marks.update({f"ref:{ref}": ref, f"ref:{ref}|via:treasury": ref, f"ref:{ref}|via:fee_collector": ref})
    if not marks:
        return {}
    rows, said = await FrameReaders(db).rows_read(attached_messages=list(marks), booked=True)
    if said["messages_truncated"]:
        raise ReadFailed("TEG rows: more rows carry these references than one answer holds")
    payers = {settings.TEG_SYSTEM_TREASURY_DID, said["fee_collector"]}
    found: Dict[str, list] = {}
    for row in rows:
        mark, kind = str(row.get("attached_message") or ""), str(row.get("type") or "")
        if mark not in marks or str(row.get("status") or "").lower() != "completed":
            continue
        payout = row.get("sender") in payers or kind.startswith("reward_fund_")
        if payout if "|via:" in mark else kind.startswith("treasury_"):
            found.setdefault(marks[mark], []).append(row)
    return found


class OtherAmount(Exception):
    """The ledger holds another amount under a leg's reference than the leg is due. Nothing is sent: an administrator looks."""

    def __init__(self, ref: str, due: Decimal, moved: Decimal):
        self.ref, self.due, self.moved = ref, due, moved
        super().__init__(f"the ledger shows {moved} under {ref}, where {due} is due")


async def sent_already(db, due: Dict[str, Decimal]) -> Set[str]:
    """Of these legs ({reference: amount due}) the ones the ledger shows as moved: an earlier attempt sent them, and they are not
    sent again. Asked before any leg is sent a second time. Raises ReadFailed as moved_under does, and OtherAmount when the
    ledger shows another amount than the leg is due."""
    moved = await moved_under(db, due)
    for ref, took in moved.items():
        if took != due[ref]:
            raise OtherAmount(ref, due[ref], took)
    return set(moved)


async def moved_before(db, refs: Iterable[str]) -> Dict[str, Decimal]:
    """moved_under for a request that sends again: rows that cannot be read are the request's answer, 503, and nothing is sent."""
    from fastapi import HTTPException
    from agentvault_registry.services.forensic_readers import ReadFailed
    try:
        return await moved_under(db, refs)
    except ReadFailed as e:
        logger.warning("[escrow] the ledger's rows could not be read before a repeat: %s", e)
        raise HTTPException(503, "Whether this was paid before could not be read on the ledger, so nothing was sent now; try again")


async def sent_before(db, due: Dict[str, Decimal]) -> Set[str]:
    """sent_already for a request that sends again (90-HS): the legs ({reference: amount due}) the ledger shows as moved, which are
    not sent again, whatever their age. Rows that cannot be read: 503. Another amount under a reference: 409, an administrator
    looks. Either way nothing is sent."""
    from fastapi import HTTPException
    moved = await moved_before(db, due)
    for ref, took in moved.items():
        if took != due[ref]:
            logger.error("[escrow] the ledger shows %s under %s, where %s is due: nothing is sent", took, ref, due[ref])
            raise HTTPException(409, f"The ledger shows another amount than is due for this, so nothing was sent now; "
                                     f"an administrator has to look at it (reference {ref})")
    return set(moved)


def _detail(resp) -> str:
    try:
        return resp.json().get("detail", resp.text[:200])
    except Exception:  # noqa: BLE001
        return resp.text[:200]


def _said(resp) -> str:
    """The ledger's own sentence, or nothing: its errors carry it as `detail`, and as `message` where one of its own writes it."""
    try:
        body = resp.json()
        said = body.get("message") or body.get("detail")
        return said if isinstance(said, str) else ""
    except Exception:  # noqa: BLE001 - a body that says nothing
        return ""


def _payer_is_stopped(resp) -> bool:
    """The ledger's refusal of a suspended account: 403 with a sentence that starts "agent_suspended:"."""
    from .payout_outcome import ledger_sentence
    return resp.status_code == 403 and ledger_sentence(resp).startswith(f"{AGENT_SUSPENDED}:")


class EscrowError(Exception):
    def __init__(self, status_code: int, message: str, headers=None, payer_stopped: bool = False, again: bool = False):
        self.payer_stopped = payer_stopped   # 89-LH: the paying account is stopped: the reason is not for the other side
        # 91-SI: of a deposit: whether this answer, given to a repeat, proves that no send under the key took anything
        self.again = again
        self.status_code = status_code
        self.message = message
        self.headers = headers   # §LEDGERGATE (V0598): the TEG's Retry-After when its ledger refused
        super().__init__(message)
