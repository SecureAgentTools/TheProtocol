"""
CRUD operations for the Decentralized Dispute Resolution (DDR) system.

This module provides database operations for managing disputes and evidence
in the decentralized justice system.
"""

from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional, List, Dict, Any, Tuple
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy import select, and_, or_

from ..models import Agent, Dispute, Evidence
from ..core import peer_reader, reputation_manager
from ..services import ruling_amount
from ..event_emitter import get_event_emitter
import asyncio
import uuid
import httpx
import logging

logger = logging.getLogger(__name__)


def _frame_unit() -> str:
    # D6-835 (2026-10-25): this frame's unit, asked where the amount is written (it said AVT on every frame)
    from agentvault_registry.core.frame_currency import frame_currency
    return frame_currency()


# FIX-28: Get all disputes (for admin listing)
async def get_all_disputes(
    db: AsyncSession,
    status_filter: Optional[str] = None,
    defendant_did: Optional[str] = None,
    complainant_did: Optional[str] = None,
    limit: int = 100,
    offset: int = 0,
    party_developer_id: Optional[int] = None,
) -> List[Dispute]:
    """Get all disputes, optionally filtered by status / defendant_did / complainant_did.

    P18-001: defendant_did + status filters added so SYBIL's prosecution Gate 6
    (`/api/v1/disputes/?defendant_did=X&status=open`) can filter at query time
    instead of pulling everything and filtering client-side.

    party_developer_id: only the disputes one of this developer's agents is a party to (§SECFIX D6-465).
    """
    result = await db.execute(all_disputes_stmt(status_filter, defendant_did, complainant_did, limit, offset,
                                                party_developer_id=party_developer_id))
    return list(result.scalars().all())


def developer_party_clause(developer_id: int):
    """A dispute one of this developer's agents is a party to: its complainant or its defendant is an agent the
    developer owns (agents.creator_developer_id)."""
    owned = select(Agent.did).where(Agent.creator_developer_id == developer_id)
    return or_(Dispute.complainant_did.in_(owned), Dispute.defendant_did.in_(owned))


def all_disputes_stmt(
    status_filter: Optional[str] = None,
    defendant_did: Optional[str] = None,
    complainant_did: Optional[str] = None,
    limit: int = 100,
    offset: int = 0,
    party_developer_id: Optional[int] = None,
):
    """The dispute list's statement: newest first, the id breaking a tie.

    §COCKPITDESK (2026-10-15): created_at alone is not unique, so two pages of this feed could repeat one dispute and
    drop another (the §DIRFEED-2 rule: a paginated feed needs a unique tiebreak or it is not a partition). The console
    now pages through it to count disputes (its tiles had counted the first page of 100 as the total).
    """
    query = select(Dispute).options(selectinload(Dispute.evidence))
    if status_filter:
        query = query.where(Dispute.status == status_filter)
    if defendant_did:
        query = query.where(Dispute.defendant_did == defendant_did)
    if complainant_did:
        query = query.where(Dispute.complainant_did == complainant_did)
    if party_developer_id is not None:
        query = query.where(developer_party_clause(party_developer_id))
    return query.order_by(Dispute.created_at.desc(), Dispute.id.desc()).limit(limit).offset(offset)


async def create_dispute(
    db: AsyncSession,
    complainant_did: str,
    defendant_did: str,
    referenced_attestations: Optional[List[str]] = None,
    contract_id: Optional[int] = None,
    *,
    guild_order_id: Optional[str] = None,
    reason: Optional[str] = None,
    filed_by: Optional[str] = None,
    amount_claimed: Optional[Decimal] = None,
    contract_ref: Optional[str] = None,
    payment_token_id: Optional[str] = None,
) -> Dispute:
    """
    Create a new dispute between two agents.

    Args:
        db: Database session
        complainant_did: DID of the agent filing the complaint
        defendant_did: DID of the agent being accused
        referenced_attestations: Phase 3 — UUID strings of verified attestations
            cited as exculpatory evidence, stored on the dispute. No slash path
            applies a reduction in this release (D6-440): the sandbox-only
            preview-slash-reduction route computes one without applying it.
        contract_id: X1 (2026-05-06) — optional soft int reference to the source
            RUC contract (refactoring_upgrade_contracts.id) when this dispute is
            filed via /api/v1/contracts/{id}/malpractice. Lets Disputes.vue render
            a "View source contract →" link. No FK constraint; cross-registry
            contracts may not exist locally.
        guild_order_id, reason, filed_by, amount_claimed, contract_ref: V0657 (a) — the Guild order or contract it is
            about (a ruling settles that escrow), why it opened, who filed it ('party' or 'system') and the amount the
            complainant claims (see services/dispute_rules.py).

    Returns:
        The newly created Dispute object
    """
    db_dispute = Dispute(
        complainant_did=complainant_did,
        defendant_did=defendant_did,
        status="OPEN",
        referenced_attestations=referenced_attestations,
        contract_id=contract_id,
        guild_order_id=guild_order_id,
        reason=reason,
        filed_by=filed_by,
        amount_claimed=amount_claimed,
        contract_ref=contract_ref,
        payment_token_id=payment_token_id,
    )
    db.add(db_dispute)
    await db.commit()
    await db.refresh(db_dispute)

    # A1 (2026-07-24): dispute.created was subscribable but never fired. Central here so
    # every path (router filings + guild DDR + reaper) notifies both parties' developers.
    try:
        import asyncio as _aio
        from agentvault_registry.background_tasks.reactor_helpers import dispatch_webhook_for_agents
        _aio.create_task(dispatch_webhook_for_agents(
            "dispute.created",
            {"dispute_id": db_dispute.id, "complainant_did": complainant_did,
             "defendant_did": defendant_did, "status": str(getattr(db_dispute, "status", "OPEN"))},
            [complainant_did, defendant_did], source_label="disputes.create"))
    except Exception:  # noqa: BLE001 — notification must never break dispute filing
        pass
    try:
        import asyncio as _aio
        _aio.create_task(notify_dispute_opened(db_dispute.id, complainant_did, defendant_did, reason, filed_by,
                                               contract=bool(contract_ref) and not guild_order_id))
    except Exception:  # noqa: BLE001 — notification must never break dispute filing
        pass
    return db_dispute


async def _rulers(db: AsyncSession) -> List[int]:
    """The developers who rule on disputes (admin_enforcement, or is_admin, which passes every flag check), not
    suspended and not deleted."""
    from ..models import Developer
    from sqlalchemy import or_
    q = (select(Developer.id)
         .where(or_(Developer.is_admin.is_(True), Developer.admin_enforcement.is_(True)))
         .where(Developer.is_suspended.is_(False))
         .where(Developer.deleted_at.is_(None)))
    return [int(r[0]) for r in (await db.execute(q)).all()]


async def notify_dispute_opened(dispute_id: int, complainant_did: str, defendant_did: str,
                                reason: Optional[str], filed_by: Optional[str], *, contract: bool = False) -> None:
    """V0657 (a), items 4 and 12: who hears that a dispute opened, with why and how to add evidence.
    - the defendant, always ("dispute.filed_against_you");
    - the complainant too when the system filed it ("dispute.opened"): it accused nobody, so it does not know;
    - the developers who rule ("dispute.desk", the rulers' own notice), on every filing.
    Its own session: it runs after the filing's commit. Never raises (a missed notice is a display bug)."""
    from ..services.dispute_rules import is_system_filed, reason_words
    why = reason_words(reason, contract=contract) or "A dispute was filed"
    evidence = "Add your evidence on the dispute (Disputes page) until it is ruled."
    click = f"/ui/#/disputes?id={int(dispute_id)}"
    try:
        from ..background_tasks.push_notify import notify, notify_agent_owners
        await notify_agent_owners("dispute.filed_against_you", [defendant_did],
                                  title=f"Dispute #{dispute_id} opened about your work",
                                  message=f"{why}. {evidence}", tags="scales", priority="high", click=click)
        if is_system_filed(filed_by):
            await notify_agent_owners("dispute.opened", [complainant_did],
                                      title=f"Dispute #{dispute_id} opened on your {'contract' if contract else 'order'}",
                                      message=f"{why}. Nobody accused anybody: a ruler decides. {evidence}",
                                      tags="scales", click=click)
        from ..database import AsyncSessionLocal
        async with AsyncSessionLocal() as s:
            rulers = await _rulers(s)
        if rulers:
            await notify("dispute.desk", rulers, title=f"Dispute #{dispute_id} waits for a ruling",
                         message=why, tags="scales", click=click)
    except Exception as e:  # noqa: BLE001
        logger.warning("dispute #%s: the opening notices failed: %s", dispute_id, e)


async def get_dispute_by_id(
    db: AsyncSession,
    dispute_id: int
) -> Optional[Dispute]:
    """
    Retrieve a dispute by its ID.
    
    Args:
        db: Database session
        dispute_id: ID of the dispute to retrieve
        
    Returns:
        The Dispute object if found, None otherwise
    """
    query = select(Dispute).options(
        selectinload(Dispute.evidence)
    ).where(Dispute.id == dispute_id)
    result = await db.execute(query)
    return result.scalar_one_or_none()


async def add_evidence_to_dispute(
    db: AsyncSession,
    dispute_id: int,
    submitter_did: str,
    evidence_data: Dict[str, Any],
    under_lock=None,
) -> Optional[Evidence]:
    """
    Add evidence to an existing dispute.

    D5: Lock the dispute row + re-check status inside the lock so a concurrent
    ruling can't transition status to CLOSED between the router's pre-check
    and our INSERT.

    D9: Cap to 10 evidence rows per submitter per dispute to prevent DoS.

    Args:
        db: Database session
        dispute_id: ID of the dispute
        submitter_did: DID of the agent submitting the evidence
        evidence_data: JSON data containing the evidence details

    Returns:
        The newly created Evidence object if dispute exists and is OPEN, None otherwise
    """
    from sqlalchemy import func

    # D5: Lock + re-check status inside the lock
    query = select(Dispute).where(Dispute.id == dispute_id).with_for_update()
    result = await db.execute(query)
    dispute = result.scalar_one_or_none()
    if not dispute:
        return None
    if dispute.status == "CLOSED":
        # Caller's pre-check passed but a concurrent ruling closed it.
        # Surface as "not open" — caller will translate to 400.
        return None

    # D9: Per-submitter row cap
    count_q = await db.execute(
        select(func.count(Evidence.id)).where(
            Evidence.dispute_id == dispute_id,
            Evidence.submitter_did == submitter_did,
        )
    )
    existing = count_q.scalar() or 0
    MAX_EVIDENCE_PER_SUBMITTER = 10
    if existing >= MAX_EVIDENCE_PER_SUBMITTER:
        # Special sentinel: caller will translate to 429.
        raise ValueError(
            f"Evidence cap reached: {existing}/{MAX_EVIDENCE_PER_SUBMITTER} "
            f"submissions by {submitter_did} on dispute {dispute_id}"
        )

    # V0689 89-CS: what a piece needs beside its row (its file) is made here, after every refusal and under the dispute's lock: a refused
    # piece leaves nothing, and nothing has to be taken away that another piece may name
    if under_lock is not None:
        under_lock()

    # Create the evidence
    db_evidence = Evidence(
        dispute_id=dispute_id,
        submitter_did=submitter_did,
        evidence_data=evidence_data
    )
    db.add(db_evidence)

    # Update the dispute's updated_at timestamp
    dispute.updated_at = datetime.now(timezone.utc)

    await db.commit()
    await db.refresh(db_evidence)
    return db_evidence


async def update_dispute_status(
    db: AsyncSession,
    dispute_id: int,
    new_status: str
) -> Optional[Dispute]:
    """
    Update the status of a dispute.
    
    Args:
        db: Database session
        dispute_id: ID of the dispute to update
        new_status: New status value (OPEN, VOTING, CLOSED)
        
    Returns:
        The updated Dispute object if found, None otherwise
    """
    query = select(Dispute).where(Dispute.id == dispute_id)
    result = await db.execute(query)
    dispute = result.scalar_one_or_none()
    if not dispute:
        return None
    
    dispute.status = new_status
    dispute.updated_at = datetime.now(timezone.utc)
    
    await db.commit()
    await db.refresh(dispute)
    return dispute


async def get_disputes_by_agent(
    db: AsyncSession,
    agent_did: str,
    role: Optional[str] = None  # "complainant", "defendant", or None for both
) -> List[Dispute]:
    """
    Retrieve all disputes involving a specific agent.
    
    Args:
        db: Database session
        agent_did: DID of the agent
        role: Optional filter for the agent's role in disputes
        
    Returns:
        List of Dispute objects involving the agent
    """
    query = select(Dispute).options(selectinload(Dispute.evidence))
    
    if role == "complainant":
        query = query.where(Dispute.complainant_did == agent_did)
    elif role == "defendant":
        query = query.where(Dispute.defendant_did == agent_did)
    else:
        # Get disputes where agent is either complainant or defendant
        query = query.where(
            or_(
                Dispute.complainant_did == agent_did,
                Dispute.defendant_did == agent_did
            )
        )
    
    query = query.order_by(Dispute.created_at.desc())
    result = await db.execute(query)
    return result.scalars().all()


class DisputeAlreadyRuled(ValueError):
    """Sentinel raised when a ruling is attempted on an already-CLOSED dispute (D6)."""


def is_escrow_dispute(dispute) -> bool:
    """A dispute about an escrow (a Guild order, a spine contract by contract_ref): the escrow split is its settlement,
    so a ruling moves nothing from a wallet (the discovery's item 2: one settlement authority). A legacy contract_id
    alone proves no escrow: the ruling route asks the spine, as before."""
    return bool(getattr(dispute, "guild_order_id", None) or getattr(dispute, "contract_ref", None))


def enforcement_amount(dispute) -> int:
    """The amount the enforcement step's slash is computed from: the complainant's explicit claim (V0657 (a), item 2),
    0 for a dispute about an escrow (its split settles it; a slash would charge the defendant twice)."""
    if is_escrow_dispute(dispute) or getattr(dispute, "payment_token_id", None):
        return 0
    claimed = getattr(dispute, "amount_claimed", None)
    try:
        return max(0, int(Decimal(str(claimed)))) if claimed is not None else 0
    except Exception:  # noqa: BLE001
        return 0


async def ruling_slash_reduction(db: AsyncSession, dispute, slash: Any) -> Tuple[Optional[Dict[str, Any]], Any]:
    """V0685 85-SR: the attestation reduction of a local ruling's slash: (the record, the slash the enforcement step
    takes). `slash` is the slash the enforcement engine planned from enforcement_amount as filed (its level, volume tier
    and correlation are that amount's); the reduction comes off it (the credit whole units rounded down, so a slash of at
    least one unit stays at least one unit at the 0.5 cap), and the record names the slash before and after. Only for a
    defendant this registry holds: a foreign defendant's slash is its home's, which computes the reduction from the
    attestations the slash request cites. Nothing cited, no slash, or the mode off: (None, slash). The cited attestations
    unreadable: the slash unreduced, and the record says so (crud/attestation.slash_reduction_for)."""
    from . import attestation as crud_attestation
    from ..core.slash_attestation_mode import slash_attestation_mode
    cited = getattr(dispute, "referenced_attestations", None)
    if slash is None or Decimal(str(slash)) <= 0 or slash_attestation_mode() == "off" or not crud_attestation.cited_ids(cited):
        return None, slash
    local = (await db.execute(select(Agent.id).where(Agent.did == dispute.defendant_did))).first()
    if local is None:
        return None, slash
    return await crud_attestation.slash_reduction_for(db, defendant_did=dispute.defendant_did, cited=cited, amount=slash)


class RulingReduction:
    """V0685 85-SR: a local ruling's attestation reduction as the enforcement engine takes it
    (plan_dispute_outcome(slash_reduction=...)): the engine calls it with the slash it planned, and it keeps the record
    it made for the dispute's outcome. The ruling and its preview hand the engine the same, so the two agree."""

    def __init__(self, db: AsyncSession, dispute):
        self.db, self.dispute = db, dispute
        self.record: Optional[Dict[str, Any]] = None

    async def __call__(self, slash: Any) -> Tuple[Optional[Dict[str, Any]], Any]:
        self.record, after = await ruling_slash_reduction(self.db, self.dispute, slash)
        return self.record, after


def _jsonable(v):
    """A value for the outcome column: Decimals and datetimes as strings, everything else as it is."""
    import json as _json
    return _json.loads(_json.dumps(v, default=str)) if v is not None else None


async def update_dispute_ruling(
    db: AsyncSession,
    dispute_id: int,
    ruling: str,
    *,
    ruled_by: Optional[int] = None,
    note: Optional[str] = None,
    money: Optional[Dict[str, Any]] = None,
    closes_alone: bool = False,
    contract_ruling: Optional[Dict[str, Any]] = None,
) -> Optional[Dispute]:
    """
    Update the ruling of a dispute and close it.

    closes_alone (V0686 86-MR): the record is closed and nothing else follows, no reputation and no trust signal
    (services/dispute_settlement.closes_alone: a dismissed record about a contract that mirrors a Guild order).

    D2 fix: SELECT FOR UPDATE row-level lock prevents the race where two
    admins submit a ruling concurrently and compensation is applied twice.

    D6 fix: idempotency guard — if dispute already has a ruling, raise
    DisputeAlreadyRuled (caller translates to 409). This prevents double
    compensation when the same ruling is retried.

    Args:
        db: Database session
        dispute_id: ID of the dispute
        ruling: The final ruling (IN_FAVOR_OF_COMPLAINANT, IN_FAVOR_OF_DEFENDANT, DISMISSED)

    Returns:
        The updated Dispute object if found and unruled, None if not found.
        Raises DisputeAlreadyRuled if dispute already CLOSED.
    """
    # D2: SELECT FOR UPDATE
    query = select(Dispute).where(Dispute.id == dispute_id).with_for_update()
    result = await db.execute(query)
    dispute = result.scalar_one_or_none()
    if not dispute:
        return None

    # D6: Idempotency guard
    if dispute.ruling is not None or dispute.status == "CLOSED":
        raise DisputeAlreadyRuled(
            f"Dispute {dispute_id} is already CLOSED with ruling={dispute.ruling}"
        )

    dispute.ruling = ruling
    dispute.status = "CLOSED"
    now = datetime.now(timezone.utc)
    dispute.updated_at = now
    # V0657 (a), item 5: who ruled, when and why are the record's, not a log line's
    dispute.ruled_by = ruled_by
    dispute.ruled_at = now
    dispute.ruling_note = (note or "").strip() or None
    # V0691 91-PC: a ruling about a payment moves it in the same transaction: for the service it is claimed again
    if dispute.payment_token_id:
        from ..services import a2a_collect
        money = await a2a_collect.ruled(db, dispute.payment_token_id, ruling)

    # V0691 91-CH2: what the ruler chose for the contract is written with the ruling, for a split that is made later
    if contract_ruling is not None:
        dispute.outcome = {"contract_ruling": _jsonable(contract_ruling)}

    await db.commit()
    await db.refresh(dispute)

    # Update reputation scores based on the dispute outcome (services/dispute_rules.py: a system-filed dispute has
    # rules of its own)
    reputation = [] if closes_alone else await reputation_manager.record_dispute_outcome(db, dispute)

    # §4.12: EnforcementEngine escalation when ruling goes against defendant. V0657 (a): when the shared rule says so
    # (a system-filed dispute that was nobody's fault opens none), and the amount is the complainant's explicit claim,
    # never a key in free-form evidence; a dispute about an escrow (a Guild order, a contract) slashes nothing here: the
    # escrow split is its settlement, so the step is a warning
    from ..services.dispute_rules import enforcement_applies
    enforcement: Optional[Dict[str, Any]] = None
    if enforcement_applies(ruling, getattr(dispute, "filed_by", None), getattr(dispute, "reason", None)):
        try:
            from ..services.enforcement_engine import get_enforcement_engine
            disputed_amount = enforcement_amount(dispute)
            # V0685 85-SR: the engine plans from the amount as filed; the attestations the dispute cites take their
            # reduction off the slash it planned (enforce), or are recorded beside it (shadow)
            reduction = RulingReduction(db, dispute)
            engine = get_enforcement_engine()
            action = await engine.evaluate_dispute_outcome(
                db=db,
                defendant_did=dispute.defendant_did,
                dispute_id=dispute.id,
                disputed_amount=disputed_amount,
                slash_reduction=reduction,
            )
            enforcement = {"action_id": getattr(action, "id", None), "action": getattr(action, "action_type", None),
                           "status": getattr(action, "status", None),
                           "escalation_level": getattr(action, "escalation_level", None),
                           "amount": str(getattr(action, "amount", None)) if getattr(action, "amount", None) else None}
            if reduction.record is not None:
                enforcement["attestation_reduction"] = reduction.record
            logger.info(
                f"[DisputeRuling] EnforcementEngine evaluated dispute #{dispute.id}: "
                f"defendant={dispute.defendant_did}, disputed_amount={disputed_amount}"
            )
        except Exception as e:
            # Non-fatal: log and continue
            logger.error(
                f"[DisputeRuling] EnforcementEngine evaluation failed for dispute #{dispute.id}: {e}",
                exc_info=True,
            )

    # V0657 (a), item 22: what the ruling did, kept with it (a reload shows the consequences)
    dispute.outcome = {"reputation": _jsonable(reputation), "enforcement": enforcement, "money": _jsonable(money),
                       **({"contract_ruling": _jsonable(contract_ruling)} if contract_ruling is not None else {})}
    await db.commit()

    await emit_resolved(dispute, ruling, ruled_by=ruled_by, now=now)
    return dispute


async def emit_resolved(dispute: Dispute, ruling: str, *, ruled_by: Optional[int], now: datetime) -> None:
    """The event of a record that was closed, after its transaction committed."""
    # Phase 1: Emit DisputeResolved event to EventStore for audit trail
    # D7: synchronous emit (was fire-and-forget; tasks could be GC'd).
    # D15: aggregate_id="dispute:N", aggregate_type="Dispute" (normalized).
    # V0687 87-DR: the event store's feed is public, so an event about a dispute carries ids, the parties, the ruling,
    # codes and times, never a text a person typed: the ruler's reason stays on the record, for those who read that.
    event_emitter = get_event_emitter()
    try:
        await event_emitter.emit(
            event_type="DisputeResolved",
            aggregate_id=f"dispute:{dispute.id}",
            aggregate_type="Dispute",
            data={
                "dispute_id": dispute.id,
                "ruling": ruling,
                "complainant_did": dispute.complainant_did,
                "defendant_did": dispute.defendant_did,
                # when it was ruled (ruled_at): the save above lets the database write updated_at again, so that is not
                # readable here
                "resolved_at": now.isoformat(),
                # V0657 (a): who ruled, and what the dispute was about (`reason` is its code, services/dispute_rules)
                "ruled_by": ruled_by,
                "reason": getattr(dispute, "reason", None),
                "filed_by": getattr(dispute, "filed_by", None),
                "guild_order_id": getattr(dispute, "guild_order_id", None),
                "contract_ref": getattr(dispute, "contract_ref", None),
            }
        )
        logger.info(f"Emitted DisputeResolved event for dispute #{dispute.id}")
    except Exception as e:
        logger.error(f"Failed to emit DisputeResolved event: {e}")


async def close_alone(db: AsyncSession, dispute_id: int, *, money: Dict[str, Any]) -> Optional[Dispute]:
    """V0691 91-CH2: the sides ended a dispute without a ruling (DESIGN_91CH.md section 6): the record is closed as dismissed, with no
    reputation, no trust signal and no enforcement, and `money` says what they did. NOT committed: the caller claims the work in the
    same transaction and tells of it afterwards (emit_resolved). None where the record is not open any more."""
    dispute = (await db.execute(select(Dispute).where(Dispute.id == dispute_id).with_for_update())).scalar_one_or_none()
    if dispute is None or dispute.ruling is not None or dispute.status == "CLOSED":
        return None
    now = datetime.now(timezone.utc)
    dispute.ruling, dispute.status, dispute.updated_at, dispute.ruled_at = "DISMISSED", "CLOSED", now, now
    dispute.outcome = {"reputation": [], "enforcement": None, "money": _jsonable(money)}
    return dispute


async def extract_disputed_amount(db: AsyncSession, dispute_id: int) -> int:
    """
    Extract the disputed AVT amount from evidence attached to a dispute.
    
    Searches evidence_data for amount fields like:
    - amount_disputed
    - disputed_amount  
    - amount
    - impact.total_avt_at_risk
    
    Returns:
        The disputed amount in AVT, or 0 if not found
    """
    query = select(Evidence).where(Evidence.dispute_id == dispute_id)
    result = await db.execute(query)
    evidence_list = result.scalars().all()
    
    for ev in evidence_list:
        data = ev.evidence_data or {}
        
        # Check common amount field names
        for key in ['amount_disputed', 'disputed_amount', 'amount', 'avt_amount']:
            if key in data:
                try:
                    return int(float(str(data[key])))
                except (ValueError, TypeError):
                    continue
        
        # Check nested impact structure
        impact = data.get('impact', {})
        if isinstance(impact, dict):
            for key in ['total_avt_at_risk', 'amount', 'avt_lost']:
                if key in impact:
                    try:
                        return int(float(str(impact[key])))
                    except (ValueError, TypeError):
                        continue
    
    return 0


async def process_compensation(
    db: AsyncSession,
    dispute: Dispute,
    ruling: str
) -> Dict[str, Any]:
    """
    Process AVT compensation after a dispute ruling.
    
    OWL25 Sovereign Settlement Protocol:
    - SAME-REGISTRY: Both agents local → real DB debit/credit + TokensTransferred event
    - CROSS-REGISTRY: Defendant foreign → emit DisputeCompensationRequest (no balance effect)
      → send slash request to defendant's home registry → it slashes the defendant; when it confirms, the
        complainant is paid here from this registry's payout funding (a transfer, never an issuance). V0660 (k): only
        where CROSS_REGISTRY_SETTLEMENT_DELIVERY is on; off, nothing is sent and the settlement says so
    
    Args:
        db: Database session
        dispute: The resolved dispute
        ruling: The ruling value
        
    Returns:
        Dict with compensation details
    """
    compensation_result = {
        "applied": False,
        "amount": 0,
        "amount_requested": 0,
        "from_did": None,
        "to_did": None,
        "reason": None,
        "event_emitted": False,
        "partial": False,
        "deferred_amount": 0,
        "cross_registry": False,
        "settlement_status": None
    }
    
    # Only compensate when ruling is in favor of complainant
    if ruling != "IN_FAVOR_OF_COMPLAINANT":
        compensation_result["reason"] = f"No compensation for ruling: {ruling}"
        return compensation_result
    
    # V0657 (a), item 2: the complainant's explicit claim (set when filing), never a key in free-form evidence; and no
    # wallet moves for a dispute about an escrow (its split is the settlement)
    if is_escrow_dispute(dispute):
        compensation_result["reason"] = "The escrow split is this dispute's settlement"
        return compensation_result
    if getattr(dispute, "payment_token_id", None):   # V0691 91-PC: the payment it names is its settlement
        compensation_result["reason"] = "The payment this dispute is about is its settlement"
        compensation_result["payment"] = (dispute.outcome or {}).get("money")
        return compensation_result
    # V0692 92-CN point 8: the claim as it was filed, at the ledger's scale (services/ruling_amount)
    disputed_amount = ruling_amount.exact(getattr(dispute, "amount_claimed", None) or 0)

    if disputed_amount <= 0:
        compensation_result["reason"] = "No amount was claimed when the dispute was filed"
        return compensation_result
    
    compensation_result["amount_requested"] = ruling_amount.wire(disputed_amount)
    compensation_result["from_did"] = dispute.defendant_did
    compensation_result["to_did"] = dispute.complainant_did
    
    # Determine if defendant is local or cross-registry
    from ..models import Agent, CrossRegistrySettlement
    defendant_result = await db.execute(
        select(Agent).where(Agent.did == dispute.defendant_did)
    )
    defendant = defendant_result.scalar_one_or_none()
    
    if defendant:
        # ============================================================
        # SAME-REGISTRY PATH: Full jurisdiction over both agents
        # ============================================================
        return await _process_local_compensation(
            db, dispute, ruling, defendant, disputed_amount, compensation_result
        )
    else:
        # ============================================================
        # CROSS-REGISTRY PATH: Defendant is foreign — sovereign settlement
        # ============================================================
        return await _process_cross_registry_compensation(
            db, dispute, ruling, disputed_amount, compensation_result
        )


async def _ask_twice(url: str, body: Dict[str, Any], admin_key: str, key: str) -> Tuple[Any, bool]:
    """(the ledger's last answer or None, whether it is not known what moved). V0692 92-CN, as slash_order.move_to_treasury
    does: an answer that does not say (none, a 5xx, a 409) is asked for once more under the same key."""
    from ..es_ssl_helper import get_httpx_verify
    from ..services.payout_outcome import never_sent
    answer, unknown = None, False
    for _ in (1, 2):
        try:
            async with httpx.AsyncClient(timeout=15.0, verify=get_httpx_verify()) as client:
                answer = await client.post(url, json=body, headers={"Authorization": f"Bearer {admin_key}",
                                                                    "Content-Type": "application/json",
                                                                    "Idempotency-Key": key})
        except Exception as e:  # noqa: BLE001
            answer, unknown = None, unknown or not never_sent(e)
            logger.error(f"[DisputeComp] {url.rsplit('/', 1)[-1]} under {key} failed: {type(e).__name__}")
            continue
        unknown = answer.status_code >= 500 or answer.status_code == 409
        if not unknown:
            break
        logger.error(f"[DisputeComp] {url.rsplit('/', 1)[-1]} under {key} answered {answer.status_code}")
    return answer, unknown


async def _process_local_compensation(
    db: AsyncSession,
    dispute: Dispute,
    ruling: str,
    defendant: "Agent",
    disputed_amount: Decimal,
    compensation_result: Dict[str, Any]
) -> Dict[str, Any]:
    """
    Same-registry compensation: full jurisdiction.
    Deducts from defendant DB, credits complainant DB, emits TokensTransferred.
    """
    from ..models import Agent
    wire, words = ruling_amount.wire, ruling_amount.words
    actual_amount = disputed_amount
    # ROD2 (2026-07-24): slash floors at 0 — max() guards a mirror that has
    # already gone negative from legacy debt writes.
    # V0692 92-CN: the ledger's balance, as the slash order reads it: the registry's copy holds 6 places and may be rounded
    # up, and a payment of more than the ledger holds is refused whole. Where the ledger cannot be read, the copy.
    from ..services import slash_order
    try:
        available_balance = ruling_amount.exact((await slash_order.read_balances(defendant.did))[0])
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[DisputeComp] the ledger's balance could not be read for dispute #{dispute.id}: {type(e).__name__}")
        available_balance = ruling_amount.exact(defendant.liquid_balance or 0)

    if available_balance <= 0:
        # ROD2: never drive a balance negative. The full amount stays owed
        # (deferred debt trail) and no money moves.
        actual_amount = Decimal(0)
        logger.warning(
            f"Defendant {dispute.defendant_did} has 0 AVT liquid balance. "
            f"Compensation of {words(disputed_amount)} AVT deferred — no negative-balance debt."
        )
        compensation_result["defendant_balance_warning"] = (
            f"Defendant had 0 {_frame_unit()}. Compensation deferred in full ({words(disputed_amount)} {_frame_unit()} owed)."
        )
        try:
            await reputation_manager.update_reputation(
                db, dispute.defendant_did, -5,
                f"Insufficient balance for dispute #{dispute.id} compensation"
            )
        except Exception as e:
            logger.error(f"Failed to apply insufficient-funds rep penalty: {e}")
                
    elif available_balance < disputed_amount:
        actual_amount = available_balance
        deferred = disputed_amount - available_balance
        compensation_result["partial"] = True
        compensation_result["deferred_amount"] = wire(deferred)
        logger.warning(
            f"Partial compensation for dispute #{dispute.id}: "
            f"defendant has {words(available_balance)} AVT of {words(disputed_amount)} requested."
        )
        try:
            await reputation_manager.update_reputation(
                db, dispute.defendant_did, -3,
                f"Partial compensation for dispute #{dispute.id} ({words(deferred)} {_frame_unit()} deferred)"
            )
        except Exception as e:
            logger.error(f"Failed to apply partial-compensation rep penalty: {e}")
    
    compensation_result["amount"] = wire(actual_amount)
    event_emitter = get_event_emitter()

    if actual_amount <= 0:
        # ROD2: nothing to move. Record the full debt trail and stop.
        compensation_result["applied"] = False
        compensation_result["deferred_amount"] = wire(disputed_amount)
        compensation_result["reason"] = (
            "Defendant has zero balance; compensation deferred (no negative-balance debt)"
        )
        try:
            await event_emitter.emit(
                event_type="DisputeCompensationDeferred",
                aggregate_id=f"dispute:{dispute.id}",
                aggregate_type="Dispute",
                data={
                    "dispute_id": dispute.id,
                    "deferred_amount": wire(disputed_amount),
                    "paid_amount": 0,
                    "total_owed": wire(disputed_amount),
                    "creditor_did": dispute.complainant_did,
                    "debtor_did": dispute.defendant_did,
                },
            )
        except Exception as e:
            logger.error(f"Failed to emit deferred compensation event: {e}")
        return compensation_result

    # ROD1 (2026-07-24): route the money through TEG rails instead of mutating
    # the registry's liquid_balance mirror. TEG is the source of truth -- a
    # direct mirror write is silently reverted by the next balance sync and the
    # TEG ledger never sees the move (Rule 10). Two legs, each under a key of
    # this dispute, so asking a leg again moves it once:
    #   slash: defendant -> treasury    (admin/treasury/receive, ddr-slash-{id})
    #   comp:  treasury  -> complainant (admin/reward-fund,      ddr-comp-{id})
    # Balance events reach the EventStore via the TEG outbox; the old synthetic
    # defendant->complainant TokensTransferred emit is intentionally GONE -- it
    # would double-count against the outbox legs in the balance projection.
    # V0692 92-CN: a ruling is not asked again (the dispute is closed), so each leg is asked once more here, and what the
    # ledger did not confirm is said to be not known.
    from ..config import settings
    from ..services.slash_order import move_to_treasury

    teg_url = settings.TEG_API_BASE_URL.rstrip('/')
    comp_ok = False
    comp_tx_id = None
    unit = _frame_unit()

    taken = await move_to_treasury(dispute.defendant_did, Decimal(words(actual_amount)), key=f"ddr-slash-{dispute.id}",
                                   reason="dispute_slash", reference_id=f"ddr-{dispute.id}")
    slash_ok = taken.ok
    if taken.ok and taken.new_source_balance is not None:
        defendant.liquid_balance = taken.new_source_balance

    complainant_result = await db.execute(
        select(Agent).where(Agent.did == dispute.complainant_did)
    )
    complainant = complainant_result.scalar_one_or_none()

    paid, unconfirmed = Decimal(0), False
    if slash_ok:
        answer, unconfirmed = await _ask_twice(
            f"{teg_url}/api/v1/admin/reward-fund",
            {
                "target_agent_id": dispute.complainant_did,
                # §MONEY-R15: str(float(Decimal)) truncates; the TEG takes a Decimal.
                "amount": words(actual_amount),
                "reason": "dispute_compensation",
                "reference_id": f"ddr-{dispute.id}-comp",
            },
            settings.TEG_ADMIN_API_KEY, f"ddr-comp-{dispute.id}")
        try:
            body = answer.json() if answer is not None else {}
            if answer is not None and answer.status_code in (200, 201):
                comp_ok, paid = True, actual_amount
                _legs = body.get("legs") or []
                comp_tx_id = ((_legs[0].get("transaction_id") if _legs else None) or body.get("transaction_id"))
                if complainant is not None and body.get("new_target_balance") is not None:
                    complainant.liquid_balance = Decimal(str(body["new_target_balance"]))
            elif answer is not None and body.get("status") == "exhausted":
                paid = ruling_amount.exact(body.get("funded_amount") or 0)
        except Exception as e:  # noqa: BLE001 - an answer that cannot be read says nothing
            logger.error(f"[DisputeComp] the payout's answer for dispute #{dispute.id} could not be read: {e}")
            unconfirmed = True

    await db.commit()

    compensation_result["applied"] = comp_ok
    compensation_result["transaction_id"] = comp_tx_id
    compensation_result["teg_slash"] = slash_ok
    compensation_result["teg_comp"] = comp_ok

    if not slash_ok:
        if taken.unknown:
            compensation_result["slash_unknown"] = True
            compensation_result["reason"] = (
                f"Whether the {words(actual_amount)} {unit} were taken from the defendant is not known: the ledger did not "
                f"confirm it. The complainant was not paid. The ledger's rows under ddr-{dispute.id} show what moved."
            )
        else:
            compensation_result["reason"] = (
                "The ledger refused the slash, so nothing was taken from the defendant and the complainant was not paid."
            )
        return compensation_result
    if not comp_ok:
        compensation_result["comp_failed"] = True
        parked = f"{words(actual_amount)} {unit} were taken from the defendant into the treasury"
        if unconfirmed:
            compensation_result["reason"] = (
                f"{parked}; whether the complainant was paid is not known: the ledger did not confirm it. Its rows under "
                f"ddr-{dispute.id}-comp show what was paid."
            )
        elif paid > 0:
            compensation_result["reason"] = (
                f"{parked}; {words(paid)} of the {words(actual_amount)} {unit} were paid to the complainant and the rest "
                f"stays in the treasury."
            )
        else:
            compensation_result["reason"] = f"{parked}; the payout to the complainant was refused, so nothing was paid."
        logger.error(f"[DisputeComp] dispute #{dispute.id}: {compensation_result['reason']}")
        return compensation_result

    logger.info(
        f"Local compensation complete via TEG rails: {words(actual_amount)} AVT from "
        f"{dispute.defendant_did} to {dispute.complainant_did} "
        f"(dispute #{dispute.id}, tx: {comp_tx_id})"
    )

    # Audit-trail event (projection-inert custom type -- the balance movement is
    # already recorded by the TEG outbox legs).
    try:
        await event_emitter.emit(
            event_type="DisputeCompensationApplied",
            aggregate_id=f"dispute:{dispute.id}",
            aggregate_type="Dispute",
            data={
                "dispute_id": dispute.id,
                "amount": words(actual_amount),
                "from_did": dispute.defendant_did,
                "to_did": dispute.complainant_did,
                "ruling": ruling,
                "comp_transaction_id": comp_tx_id,
                "rails": "teg:treasury-receive+reward-fund",
            },
        )
        compensation_result["event_emitted"] = True
    except Exception as e:
        logger.error(f"Error emitting compensation audit event for dispute #{dispute.id}: {e}")
        compensation_result["event_emitted"] = False

    if compensation_result["partial"] and ruling_amount.exact(compensation_result["deferred_amount"]) > 0:
        try:
            # D15: normalize aggregate_id="dispute:N", aggregate_type="Dispute"
            await event_emitter.emit(
                event_type="DisputeCompensationDeferred",
                aggregate_id=f"dispute:{dispute.id}",
                aggregate_type="Dispute",
                data={
                    "dispute_id": dispute.id,
                    "deferred_amount": compensation_result["deferred_amount"],
                    "paid_amount": wire(actual_amount),
                    "total_owed": wire(disputed_amount),
                    "creditor_did": dispute.complainant_did,
                    "debtor_did": dispute.defendant_did
                }
            )
        except Exception as e:
            logger.error(f"Failed to emit deferred compensation event: {e}")

    return compensation_result


async def _process_cross_registry_compensation(
    db: AsyncSession,
    dispute: Dispute,
    ruling: str,
    disputed_amount: Decimal,
    compensation_result: Dict[str, Any]
) -> Dict[str, Any]:
    """
    Cross-registry compensation: sovereign settlement protocol.

    Defendant is NOT in local registry → we have NO jurisdiction over their units.
    Instead of ghost transfer, we:
    1. Emit DisputeCompensationRequest (informational, no balance effect)
    2. Create a CrossRegistrySettlement record
    3. Look up defendant's home registry from PeerRegistry table
    4. Send slash request to defendant's home registry

    The defendant's registry slashes and calls back; then the complainant is paid here from this registry's payout
    funding (routers/federation_disputes.receive_slash_confirmation: a transfer, never an issuance).

    V0660 (k), Guild order gwo_9230be3d156cc3ce58699aaf: where no request can go out (CROSS_REGISTRY_SETTLEMENT_DELIVERY
    off, or no address a peer can dial: core/settlement_origin.why_not_delivered) nothing is sent and the settlement
    ends at once as NOT_DELIVERED; where every peer refuses it (a 4xx other than 408, 425 or 429) it ends at once as
    REFUSED with each answer. The compensation's settlement_status and reason say which, and that nothing moved. A
    transport error, a 5xx or a 408, 425 or 429 from any peer leaves it to the periodic reconciliation, as before, and
    so does a missing mTLS client certificate (nothing is sent to an https peer without it).

    V0687 87-TG: a defendant who lives on a partner network ends it as NOT_DELIVERED too (why_not_sent), and the request
    goes to this network's registries alone, the defendant's own frame first (peers_to_ask).
    """
    from ..models import CrossRegistrySettlement, PeerRegistry

    compensation_result["cross_registry"] = True
    compensation_result["amount"] = ruling_amount.wire(disputed_amount)

    event_emitter = get_event_emitter()
    # OWL25 named the origin by FEDERATION_BASE_URL, the stack's internal proxy, which no peer knows: every slash
    # request was refused (§MCPTEST30 V0639). core/settlement_origin names the address the card publishes when
    # CROSS_REGISTRY_SETTLEMENT_DELIVERY is on, the internal one otherwise.
    from ..core import settlement_origin
    origin_registry_url = settlement_origin.origin_url()
    not_delivered = await why_not_sent(db, dispute.defendant_did)

    # Step 1: Emit DisputeCompensationRequest (no balance effect — public record only)
    try:
        await event_emitter.emit_dispute_compensation_request(
            dispute_id=dispute.id,
            complainant_did=dispute.complainant_did,
            defendant_did=dispute.defendant_did,
            amount=ruling_amount.wire(disputed_amount),
            origin_registry_url=origin_registry_url,
            ruling=ruling
        )
        compensation_result["event_emitted"] = True
        logger.info(
            f"Emitted DisputeCompensationRequest for dispute #{dispute.id}: "
            f"{ruling_amount.words(disputed_amount)} units (cross-registry, no balance effect)"
        )
    except Exception as e:
        logger.error(f"Failed to emit DisputeCompensationRequest: {e}")

    # Step 2: Create settlement record
    settlement_id = str(uuid.uuid4())
    settlement = CrossRegistrySettlement(
        id=settlement_id,
        dispute_id=dispute.id,
        origin_registry_url=origin_registry_url,
        defendant_registry_url="",  # Will be filled when we find the peer
        complainant_did=dispute.complainant_did,
        defendant_did=dispute.defendant_did,
        requested_amount=disputed_amount,
        slashed_amount=0,
        minted_amount=0,
        status="PENDING_SLASH",
        ruling=ruling,
        # S2 (2026-05-06): evidence_hash column dropped via migration 0030.
        callback_url=f"{origin_registry_url}/api/v1/federation/disputes/slash-confirmation"
    )
    if not_delivered:
        # V0660 (k): no request goes out; the settlement ends here, visibly, and nobody is told a payout is coming
        settlement.status = settlement_origin.NOT_DELIVERED
        settlement.error_message = f"Not delivered: {not_delivered}, so no slash request was sent. Nothing moved."
        settlement.saga_state = "SLASH_FAILED"
    db.add(settlement)
    await db.commit()
    await db.refresh(settlement)

    logger.info(f"Created CrossRegistrySettlement {settlement_id} for dispute #{dispute.id}")
    compensation_result["settlement_id"] = settlement_id

    if not_delivered:
        compensation_result["settlement_status"] = "not_delivered"
        compensation_result["reason"] = (
            f"Cross-registry: no slash request was sent, because {not_delivered}. "
            f"{settlement_origin.NOTHING_MOVED}"
        )
        logger.warning(f"Settlement {settlement_id} for dispute #{dispute.id} NOT_DELIVERED: {not_delivered}")
        return compensation_result

    # Step 3: Build list of peer mTLS URLs from PeerRegistry (populated by federation sync)
    from ..identity import svid_client

    peer_result = await db.execute(
        select(PeerRegistry).where(PeerRegistry.status == "ACTIVE")
    )
    peers = peers_to_ask(peer_result.scalars().all(), dispute.defendant_did)
    peer_targets = [(peer.name, peer.base_url.rstrip('/'), peer.federation_access_token) for peer in peers]

    logger.info(f"Peer targets for slash request (mTLS): {[(n, u) for n, u, _ in peer_targets]}")

    # Build mTLS client config (same pattern as federation_sync.py)
    client_config = {'timeout': 15.0}
    if settlement_origin.needs_client_cert(u for _, u, _ in peer_targets):
        cert_config = svid_client.get_client_cert_config()
        if cert_config:
            client_config.update(cert_config)
            logger.info("Using mTLS certificates for slash request")
        else:
            # V0660 (k) review: a slash request never goes out without our client certificate (it went out anyway,
            # and the peer could not tell who asked); the settlement waits and the reconciliation sends it later
            settlement.status = "PENDING_SLASH"
            settlement.defendant_registry_url = ""
            settlement.error_message = (
                f"Not sent: {settlement_origin.NO_CLIENT_CERT}, so no slash request went out. The periodic "
                f"reconciliation sends it once the certificate is back. Nothing has moved.")
            await db.commit()
            compensation_result["settlement_status"] = "pending_remote_slash"
            compensation_result["reason"] = (
                f"Cross-registry: the slash request was not sent, because {settlement_origin.NO_CLIENT_CERT}. "
                f"The periodic reconciliation sends it once the certificate is back, and the settlement expires after "
                f"24 hours without a confirmation. Nothing has moved.")
            logger.error(f"Settlement {settlement_id} for dispute #{dispute.id}: not sent, "
                         f"{settlement_origin.NO_CLIENT_CERT}")
            return compensation_result

    # Step 4: Send slash request to each peer via mTLS
    slash_sent = False
    answers: list = []          # each peer's answer, kept on the settlement if none takes it (settlement_origin)
    may_pass = False            # a transport error or a 5xx: the reconciliation sends it again
    for peer_name, peer_url, peer_token in peer_targets:
        slash_endpoint = f"{peer_url}/api/v1/federation/disputes/slash-request"
        # The registry asked is recorded BEFORE the request goes out: the defendant's home calls the confirmation back
        # while it is still answering, and a confirmation is accepted only from the registry recorded here
        # (routers/federation_disputes._bind_confirmation_to_caller). V0660 (k): only while the settlement still waits
        # (an administrator may close one no peer holds): a closed settlement is never sent.
        if not await record_registry_asked(db, settlement, peer_url):
            logger.info(f"Settlement {settlement_id} was closed while it was being sent; nothing more is sent")
            compensation_result["settlement_status"] = "closed"
            compensation_result["reason"] = (
                f"Cross-registry: the settlement was closed by an administrator. {settlement_origin.NOTHING_MOVED}")
            return compensation_result

        payload = {
            "settlement_id": settlement_id,
            "dispute_id": dispute.id,
            "ruling": ruling,
            "amount": ruling_amount.wire(disputed_amount),
            "complainant_did": dispute.complainant_did,
            "defendant_did": dispute.defendant_did,
            "origin_registry_url": origin_registry_url,
            "callback_url": settlement.callback_url,
            "takes_parts": True,     # V0692 92-CN: this registry reads a part of a unit in the confirmation
        }
        # V0685 85-SR: the attestations the dispute cites, for the defendant's home to check against its own records
        # (sent only when there are any, so a home that predates the field sees the request it always saw)
        from . import attestation as crud_attestation
        cited = crud_attestation.cited_for_request(getattr(dispute, "referenced_attestations", None))
        if cited:
            payload["referenced_attestations"] = cited

        try:
            async with peer_reader.client("dispute_slash_request", cls="A1", mode="row", **client_config) as client:
                resp, asked = await ruling_amount.post_slash_request(client, slash_endpoint, payload)
                # V0692 92-CN: a home that reads whole units only; the row says what was asked of it
                short = "" if asked == disputed_amount else ruling_amount.whole_units_note(asked, disputed_amount)
                settlement.error_message = short or None
                if resp.status_code in (200, 201, 202):
                    resp_data = resp.json()
                    settlement.defendant_registry_url = peer_url
                    await db.commit()
                    slash_sent = True
                    logger.info(
                        f"Slash request sent via mTLS to {peer_name} ({peer_url}) "
                        f"for dispute #{dispute.id}: {resp_data}"
                    )
                    break
                elif resp.status_code == 409 and "already received" in resp.text:
                    # §MCPTEST30 V0639: the home claimed this settlement id already (a delivery whose answer was
                    # lost): it holds the request, so it is the registry a confirmation may come from
                    settlement.defendant_registry_url = peer_url
                    await db.commit()
                    slash_sent = True
                    logger.info(f"Slash request already held by {peer_name} ({peer_url}) for dispute #{dispute.id}")
                    break
                elif resp.status_code == 404:
                    logger.debug(f"Defendant not on {peer_name}, trying next peer")
                    answers.append(settlement_origin.peer_answer(peer_name, 404))
                    continue
                else:
                    logger.warning(
                        f"Slash request to {peer_name} returned {resp.status_code}: {resp.text[:200]}"
                    )
                    answers.append(f"{peer_name}: {short}" if short and asked <= 0
                                   else settlement_origin.peer_answer(peer_name, resp.status_code, resp.text))
                    may_pass = may_pass or not settlement_origin.is_definite_refusal(resp.status_code)
        except Exception as e:
            logger.warning(f"Failed to send slash request to {peer_name}: {e}")
            answers.append(f"{peer_name}: {type(e).__name__}")
            may_pass = True
            continue

    if slash_sent:
        compensation_result["settlement_status"] = "pending_remote_slash"
        compensation_result["reason"] = (
            "Cross-registry: the slash request went to the defendant's home registry, which slashes the defendant. "
            "When it confirms the slash, the complainant is paid here from this registry's payout funding "
            "(the fee collector, then the treasury), by a transfer: no new units are issued."
        )
        if settlement.error_message:
            compensation_result["reason"] += " " + settlement.error_message
        return compensation_result

    settlement.defendant_registry_url = ""   # no registry took the request: none may confirm it
    note = settlement_origin.answers_note(answers)
    if answers and not may_pass:
        # V0660 (k): every peer refused (a 4xx): sending again cannot change that, so it ends here, visibly
        settlement.status = settlement_origin.REFUSED
        settlement.error_message = f"Refused by every peer registry: {note}. Nothing moved."
        settlement.saga_state = "SLASH_FAILED"
        await db.commit()
        compensation_result["settlement_status"] = "refused"
        compensation_result["reason"] = (
            f"Cross-registry: every peer registry refused the slash request ({note}). "
            f"{settlement_origin.NOTHING_MOVED} An administrator can close the settlement."
        )
        logger.warning(f"Settlement {settlement_id} for dispute #{dispute.id} REFUSED by every peer: {note}")
        return compensation_result

    settlement.status = "PENDING_SLASH"  # Will be picked up by periodic check
    settlement.error_message = "Could not reach defendant's home registry" + (f": {note}" if answers else "")
    await db.commit()
    compensation_result["settlement_status"] = "pending_remote_slash"
    compensation_result["reason"] = (
        "Cross-registry: the slash request could not be delivered yet"
        + (f" ({note})" if answers else " (no active peer registry to ask)")
        + ". It is retried by the periodic reconciliation, up to 3 times, and the settlement expires after 24 hours "
          "without a confirmation. Nothing has moved."
    )
    logger.warning(
        f"Could not deliver slash request for dispute #{dispute.id}. "
        f"Settlement {settlement_id} will await periodic reconciliation."
    )
    return compensation_result


async def why_not_sent(db: AsyncSession, defendant_did: str) -> Optional[str]:
    """Why no slash request goes out about this defendant now (a clause: "<why>, so no slash request was sent"), or None.
    V0687 87-TG: a defendant whose DID names a partner network lives where this registry has no say, and the treaty with that
    network does not cover disputes; otherwise the reason is this registry's own (core/settlement_origin.why_not_delivered).
    Asked before the first send and before the reconciliation sends again (tasks/settlement_reconciliation)."""
    from ..core import settlement_origin
    from ..routers import teg_integration as _ti
    if await _ti._partner_rows_held() is not False:
        network = await _ti._partner_target(db, defendant_did)
        if network:
            return f"the defendant lives on another network ({network}) and the treaty with it does not cover disputes"
    return settlement_origin.why_not_delivered()


def peers_to_ask(peers, defendant_did: str) -> List[Any]:
    """The peers a slash request goes to, in order: the registries of this network alone, those of the trust domain the
    defendant's DID names first. The first one that takes it ends the round, so no other registry reads the ruling then."""
    from ..core.peer_credentials import is_partner
    from ..routers.teg_integration import _did_issuer_td, _norm_td
    home = _did_issuer_td(defendant_did)
    ours = [p for p in peers if not is_partner(p)]
    return sorted(ours, key=lambda p: _norm_td(getattr(p, "trust_domain", None)) != home) if home else ours


# A settlement still waiting for a peer to take its slash request (V0660 (k): the only states it is sent in)
WAITING_STATES = ("PENDING_SLASH", "SLASHING")


async def record_registry_asked(db: AsyncSession, settlement, peer_url: str) -> bool:
    """Records the registry a slash request is about to go to, only while the settlement still waits (one statement,
    so it never lands on a settlement an administrator closed meanwhile); False when it no longer waits. Shared by the
    first send and the reconciliation's retry (tasks/settlement_reconciliation)."""
    from sqlalchemy import update
    from ..models import CrossRegistrySettlement
    res = await db.execute(
        update(CrossRegistrySettlement)
        .where(CrossRegistrySettlement.id == settlement.id,
               CrossRegistrySettlement.status.in_(WAITING_STATES))
        .values(defendant_registry_url=peer_url)
    )
    await db.commit()
    if getattr(res, "rowcount", 1) == 0:
        return False
    settlement.defendant_registry_url = peer_url
    return True
