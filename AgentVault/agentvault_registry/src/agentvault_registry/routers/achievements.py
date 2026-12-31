"""
f038: Developer Achievement System
===================================
Rewards for completing tutorials and platform milestones.
Achievements are REWARDS, not GATES — never block any functionality.
Payouts are idempotent — UNIQUE(developer_id, achievement_type) prevents duplicates.
"""
import logging
from typing import Dict, Any, List, Optional
from datetime import datetime, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Security
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry import models
from agentvault_registry.database import get_db
from agentvault_registry.security import get_current_developer
from agentvault_registry.core.caller_errors import internal_detail   # V0653 (am) item 2: no exception text
from agentvault_registry.teg_client import TEGClientError
from agentvault_registry.services import escrow
from agentvault_registry.services.ledger_unavailable import refusal_from_error

logger = logging.getLogger(__name__)

router = APIRouter()  # §pass56 PR-5: tags= via main.py "Achievements"

# V0686 86-TR: ONE reason and ONE key for an achievement's payout, whichever path pays it (record, or claim-pending for a
# row left pending). The TEG's idempotency record hashes the reason with the rest of the request, so a claim under another
# reason was a different request for the same key: refused inside 24 hours, and paid a second time after them.
PAYOUT_REASON = "achievement"


def payout_key(developer_id: Any, achievement_type: str) -> str:
    return f"achievement-{developer_id}-{achievement_type}"


def is_idempotency_refusal(err: BaseException) -> bool:
    """The TEG answered 409 to the payout: the same key is being paid by another request right now, or an earlier
    request under it is still on the TEG's books with other parameters. Whether money moved is not known here."""
    return getattr(err, "teg_status_code", None) == 409


# V0691 90-SM C11: why a payout waits, the code a page reads and the sentence
WAITING = {"funds": "The registry's funds did not cover it.",
           "ledger": "The ledger cannot record payments right now.",
           "not_known": "Not known yet: ask again in a minute.",
           "refused": "The ledger refused the payment."}


# V0691 90-SM C11: the ledger books each source of a payout on its own, so a part that was booked a moment ago may belong to a try
# that is still sending its rest
REST_AFTER_S = 300


def _the_first_try_may_still_run(rows: List[Dict[str, Any]]) -> bool:
    """Is the newest of these rows younger than REST_AFTER_S? A row without a readable time counts as new."""
    newest: Optional[datetime] = None
    for row in rows:
        try:
            at = datetime.fromisoformat(str(row.get("at")).replace("Z", "+00:00"))
        except ValueError:
            return True
        at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
        newest = at if newest is None or at > newest else newest
    return newest is None or (datetime.now(timezone.utc) - newest).total_seconds() < REST_AFTER_S


async def _history_lines(rows: List[Dict[str, Any]]) -> None:
    """Every row the ledger holds under the reference gets its history line, under the ledger's own transaction id, so a line that is
    already there is not written twice: a payment whose answer got lost would else have none."""
    from ..services import reward_funding
    for row in rows:
        source = str(row.get("attached_message") or "").partition("|via:")[2]
        source = source if source in ("treasury", "fee_collector") else "?"      # the memo names a payer, never a free text
        await reward_funding._emit_leg_events(row.get("receiver"), PAYOUT_REASON, [
            {"transaction_id": row.get("transaction_id"), "source_did": row.get("sender"), "source": source,
             "amount": row.get("amount")}])


async def _pay(db: AsyncSession, developer_id: Any, achievement_type: str, amount: float, agent_did: str) -> Dict[str, Any]:
    """The payout of an achievement, for both doors (90-SM C11). The ledger's own rows are asked first, whatever their
    age: the TEG forgets an Idempotency-Key after 24 hours, the reference stays on the row. The whole amount there:
    nothing is sent. A part there: only the rest, under a key with the moved amount behind it, and not before its newest row
    is REST_AFTER_S old. Rows that cannot be read: nothing is sent. Whatever rows are there get their history line.

    Returns `paid` (what the ledger is known to hold for it, None when unread), `tx`, `via` and `why`: None when it is
    paid whole, else a key of WAITING, or "busy" for the TEG's 409 (another request is paying it)."""
    ref, whole = payout_key(developer_id, achievement_type), Decimal(str(amount))
    try:
        rows = (await escrow.rows_under(db, [ref])).get(ref, [])
    except Exception as e:  # noqa: BLE001  ReadFailed or anything else: what moved is not known, so nothing is sent
        logger.warning(f"[Achievement] the ledger's rows for {ref} could not be read, nothing sent: {e}")
        return {"paid": None, "tx": None, "via": [], "why": "not_known"}
    moved = sum((Decimal(str(row["amount"])) for row in rows), Decimal(0))
    tx = rows[0].get("transaction_id") if rows else None
    await _history_lines(rows)
    if moved >= whole:
        return {"paid": whole, "tx": tx, "via": [], "why": None}
    if rows and _the_first_try_may_still_run(rows):
        return {"paid": moved, "tx": tx, "via": [], "why": "not_known"}
    try:
        # §REWARDEVENTS: the shared rail — per-leg TokensTransferred emission + cache sync
        from ..services.reward_funding import fund_reward_via_waterfall
        res = await fund_reward_via_waterfall(
            db,
            target_agent_did=agent_did,
            amount=f"{(whole - moved).normalize():f}" if moved else str(amount),
            reason=PAYOUT_REASON,
            reference_id=ref,
            idempotency_key=f"{ref}-after-{moved.normalize():f}" if moved else ref,
        )
    except Exception as e:  # noqa: BLE001  the row waits, whatever it was
        status_code = getattr(e, "teg_status_code", None) or 0
        why = ("busy" if isinstance(e, TEGClientError) and is_idempotency_refusal(e)
               else "ledger" if refusal_from_error(e) is not None
               else "refused" if 400 <= status_code < 500 else "not_known")
        logger.warning(f"[Achievement] payout {ref} not made ({why}): {e}")
        return {"paid": moved, "tx": tx, "via": [], "why": why}
    tx = tx or res.get("first_transaction_id")
    via = [leg.get("source") for leg in res.get("legs") or []]
    if res["status"] == "completed":
        logger.info(f"[Achievement] payout {ref}: {whole} to {agent_did} via {via} (tx={tx})")
        return {"paid": whole, "tx": tx, "via": via, "why": None}
    paid = moved + Decimal(str(res.get("funded_amount") or 0))
    logger.warning(f"[Achievement] payout {ref} PARTIAL: {paid} of {whole}; the rest waits")
    return {"paid": paid, "tx": tx, "via": via, "why": "funds"}


class RecordAchievementRequest(BaseModel):
    achievement_type: str = Field(..., description="Achievement type key (e.g., tutorial_agent_lifecycle)")
    metadata: Optional[Dict[str, Any]] = Field(None, description="Extra data: completion time, steps, etc.")
    agent_did: Optional[str] = Field(None, description="Agent DID for payout (if payout enabled)")


async def _owns_agent(db: AsyncSession, developer: models.Developer, agent_did: str) -> bool:
    """D6-056: an achievement pays its developer's OWN agent (one this developer created), never whatever DID a request
    names: the payout comes from the treasury's reward funding, once per (developer, achievement)."""
    row = (await db.execute(
        select(models.Agent.creator_developer_id).where(models.Agent.did == agent_did))).first()
    return row is not None and row[0] == developer.id


@router.post("/record", summary="Record an achievement")
async def record_achievement(
    request: RecordAchievementRequest,
    current_developer: models.Developer = Security(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    """
    Record an achievement of the calling developer. Idempotent: an achievement already recorded is returned as it
    is, and a payout is made once at most. Where the achievement carries a payout and `agent_did` is given, the
    payout in the frame's units is paid to that agent from the treasury's payout funding; otherwise it stays pending
    (see claim-pending).
    """
    # Check if already earned (idempotent — no duplicate payouts ever)
    existing = await db.execute(
        select(models.DeveloperAchievement).where(
            models.DeveloperAchievement.developer_id == current_developer.id,
            models.DeveloperAchievement.achievement_type == request.achievement_type,
        )
    )
    existing_achievement = existing.scalar_one_or_none()
    if existing_achievement:
        logger.info(f"[Achievement] Already earned: {request.achievement_type} by dev {current_developer.id}")
        return {
            "status": "already_earned",
            "achievement": {
                "type": existing_achievement.achievement_type,
                "name": existing_achievement.achievement_name,
                "awarded_at": existing_achievement.awarded_at.isoformat(),
                "payout_avt": existing_achievement.payout_avt,
                "payout_status": existing_achievement.payout_status,
            }
        }

    # Look up reward config
    reward_result = await db.execute(
        select(models.AchievementReward).where(
            models.AchievementReward.achievement_type == request.achievement_type
        )
    )
    reward = reward_result.scalar_one_or_none()
    if not reward:
        raise HTTPException(status_code=404, detail=f"Unknown achievement type: {request.achievement_type}")

    if not reward.enabled:
        return {"status": "disabled", "message": "This achievement is currently disabled"}

    # Attempt payout if configured and agent_did provided
    payout_avt = 0.0
    payout_tx_id = None
    payout_held = None
    paid_whole = False
    # D6-056: the payout goes only to one of the caller's own agents. The console records with the agent selected at
    # the top, which may be an agent the developer acts as and did not create (an organisation's): the achievement is
    # recorded all the same and its payout stays pending, for claim-pending to one of the developer's own agents.
    if reward.payout_avt > 0 and request.agent_did and not await _owns_agent(db, current_developer, request.agent_did):
        payout_held = ("agent_did is not one of your own agents: the payout stays pending; claim it to one of yours "
                       "(POST /achievements/claim-pending)")
        logger.info(f"[Achievement] {request.agent_did} is not one of developer {current_developer.id}'s agents: "
                    f"the payout for {request.achievement_type} stays pending")
    if reward.payout_avt > 0 and request.agent_did and payout_held is None:
        got = await _pay(db, current_developer.id, request.achievement_type, reward.payout_avt, request.agent_did)
        if got["why"] == "busy":
            # V0686 86-TR: another request is paying this same achievement, or an earlier one is still on the TEG's
            # books. Storing a pending row here could leave a paid achievement claimable a second time, so nothing is
            # stored and nothing more is asked of the TEG: the caller asks again, and gets the stored answer.
            raise HTTPException(
                status_code=409,
                detail=("This achievement's payout is being settled by another request, so nothing was recorded. "
                        "Wait a moment and record it again."),
                headers={"Retry-After": "30"},
            )
        payout_avt = float(got["paid"] or 0)
        payout_tx_id = got["tx"]
        paid_whole = got["why"] is None

    # A part paid stays pending with what was paid so far (90-SM C11); claim-pending sends the rest
    payout_status = "paid" if paid_whole else "pending"

    # Record achievement (UNIQUE constraint is the safety net)
    achievement = models.DeveloperAchievement(
        developer_id=current_developer.id,
        achievement_type=request.achievement_type,
        achievement_name=reward.achievement_name,
        payout_avt=payout_avt,
        payout_transaction_id=payout_tx_id,
        payout_status=payout_status,
        metadata_json=request.metadata,
    )
    db.add(achievement)
    try:
        await db.commit()
    except Exception as e:
        await db.rollback()
        # Race condition — another request beat us. Return existing.
        existing2 = await db.execute(
            select(models.DeveloperAchievement).where(
                models.DeveloperAchievement.developer_id == current_developer.id,
                models.DeveloperAchievement.achievement_type == request.achievement_type,
            )
        )
        existing_ach = existing2.scalar_one_or_none()
        if existing_ach:
            return {
                "status": "already_earned",
                "achievement": {
                    "type": existing_ach.achievement_type,
                    "name": existing_ach.achievement_name,
                    "awarded_at": existing_ach.awarded_at.isoformat(),
                    "payout_avt": existing_ach.payout_avt,
                }
            }
        raise HTTPException(status_code=500, detail=internal_detail(e, 'Failed to record achievement', logger))

    logger.info(
        f"[Achievement] Awarded: {request.achievement_type} ({reward.achievement_name}) "
        f"to dev {current_developer.id}, payout={payout_avt} AVT"
    )

    out = {
        "status": "awarded",
        "achievement": {
            "type": achievement.achievement_type,
            "name": achievement.achievement_name,
            "awarded_at": achievement.awarded_at.isoformat(),
            "payout_avt": achievement.payout_avt,
            "payout_transaction_id": achievement.payout_transaction_id,
        }
    }
    if payout_held:
        out["payout_held"] = payout_held
    return out


@router.get("/me", summary="My achievements")
async def get_my_achievements(
    current_developer: models.Developer = Security(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    """List all achievements the current developer has reached."""
    result = await db.execute(
        select(models.DeveloperAchievement)
        .where(models.DeveloperAchievement.developer_id == current_developer.id)
        .order_by(models.DeveloperAchievement.awarded_at.desc())
    )
    achievements = result.scalars().all()

    # V0683 83-TU: "pending" counts what claim-pending would pay: a record whose catalog row is on and pays something (a
    # finished tutorial is recorded with no payout, and nothing is there to claim)
    pending = [a.achievement_type for a in achievements if a.payout_status == 'pending']
    claimable = set()
    if pending:
        claimable = set((await db.execute(
            select(models.AchievementReward.achievement_type).where(
                models.AchievementReward.achievement_type.in_(pending),
                models.AchievementReward.enabled.is_(True),
                models.AchievementReward.payout_avt > 0))).scalars())
    pending_count = len(claimable)
    return {
        "achievements": [
            {
                "type": a.achievement_type,
                "name": a.achievement_name,
                "awarded_at": a.awarded_at.isoformat(),
                "payout_avt": a.payout_avt,
                "payout_status": a.payout_status,
                "metadata": a.metadata_json,
            }
            for a in achievements
        ],
        "total": len(achievements),
        "total_payout": sum(a.payout_avt for a in achievements),
        "pending_count": pending_count,
    }


class ClaimPendingRequest(BaseModel):
    agent_did: str = Field(..., description="Agent DID to receive pending payouts")


@router.post("/claim-pending", summary="Claim pending achievement payouts")
async def claim_pending_payouts(
    request: ClaimPendingRequest,
    current_developer: models.Developer = Security(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    """
    Claim all pending achievement payouts for the current developer.
    Pays out to the specified agent_did, one of the developer's own agents (D6-056). Idempotent: already-paid
    achievements are skipped. `status` is `claimed` when at least one was paid, else `waiting`; `waiting` lists what
    could not be paid yet, each with a reason: funds, ledger, not_known or refused.
    """
    if not await _owns_agent(db, current_developer, request.agent_did):
        raise HTTPException(status_code=403, detail=("agent_did must name one of your own agents: an achievement's payout goes "
                                                     "to an agent of the developer who holds it"))
    # Get all pending achievements
    result = await db.execute(
        select(models.DeveloperAchievement).where(
            models.DeveloperAchievement.developer_id == current_developer.id,
            models.DeveloperAchievement.payout_status == 'pending',
        )
    )
    pending = result.scalars().all()

    if not pending:
        return {"status": "no_pending", "message": "No pending payouts to claim", "claimed": 0}

    claimed, waiting = [], []
    total_paid = 0.0

    for achievement in pending:
        # Look up reward amount from catalog
        reward_result = await db.execute(
            select(models.AchievementReward).where(
                models.AchievementReward.achievement_type == achievement.achievement_type
            )
        )
        reward = reward_result.scalar_one_or_none()
        if not reward or not reward.enabled or reward.payout_avt <= 0:
            continue

        got = await _pay(db, achievement.developer_id, achievement.achievement_type, reward.payout_avt, request.agent_did)
        if got["why"] is None:
            achievement.payout_avt = reward.payout_avt
            achievement.payout_transaction_id = got["tx"]
            achievement.payout_status = "paid"
            total_paid += reward.payout_avt
            claimed.append({
                "type": achievement.achievement_type,
                "name": achievement.achievement_name,
                "payout_avt": reward.payout_avt,
                "transaction_id": got["tx"],
                "funded_via": got["via"],
            })
            continue
        if got["paid"]:                       # a part: the row says what was paid so far and waits for the rest
            achievement.payout_avt = float(got["paid"])
            achievement.payout_transaction_id = got["tx"]
        why = "not_known" if got["why"] == "busy" else got["why"]
        waiting.append({"type": achievement.achievement_type, "name": achievement.achievement_name,
                        "reason": why, "message": WAITING[why]})

    await db.commit()

    if not claimed and not waiting:
        return {"status": "no_pending", "message": "No pending payouts to claim", "claimed": 0}
    return {
        "status": "claimed" if claimed else "waiting",
        "agent_did": request.agent_did,
        "claimed": len(claimed),
        "total_paid": total_paid,
        "details": claimed,
        "waiting": waiting,
    }


@router.get("/catalog", summary="Achievement catalog")
async def get_achievement_catalog(
    db: AsyncSession = Depends(get_db),
):
    """List all available achievements with payout info. Public endpoint."""
    result = await db.execute(
        select(models.AchievementReward)
        .where(models.AchievementReward.enabled == True)
        .order_by(models.AchievementReward.payout_avt.desc())
    )
    rewards = result.scalars().all()

    return {
        "achievements": [
            {
                "type": r.achievement_type,
                "name": r.achievement_name,
                "payout_avt": r.payout_avt,
                "description": r.description,
            }
            for r in rewards
        ],
        "total": len(rewards),
    }
