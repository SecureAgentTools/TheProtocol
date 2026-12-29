"""V0682 82-S1: this TEG's one suspension check, which fails closed, and the routes that ask it.

A suspension lives in this TEG's own database: the agent's `account_status` reads "suspended" and one settings row,
`suspension_<agent>`, holds the reason and the end (database/crud.AgentCRUD.suspend_agent, behind the admin suspend
route the registry's coordinated suspension calls). The check:
  - reads both and writes nothing. The old read lifted an ended suspension and committed inside the money route's own
    transaction; an ended suspension now simply stops refusing, and the admin reinstate (or a new suspend) clears it;
  - fails closed. "suspended" with the row missing or unreadable is a suspension without an end, and a check that cannot
    read the database refuses (503, nothing moved) instead of reading "not suspended". The state is in the same database
    as the balance, so failing closed costs no availability the debit itself would have had.
Deactivate and reactivate never overwrite "suspended" (409): a suspension is lifted by the admin reinstate route only.

THE ROUTES. Every route of the ledger gate's value classes (core/ledger_gate.STARTING, FINISHING, IN_HANDLER) is in
exactly one class below; tests/test_suspension_census_v0682.py fails when a value route is in none, in two, or when a
CHECKED route's handler does not ask the check.
  CHECKED         takes a named agent's units out of its account to somewhere else: asks the check for that agent
  EXEMPT          takes a named agent's units elsewhere but must not be refused for a suspension (the reason is named)
  NO_AGENT_DEBIT  moves no named agent's units out of its account: credits, payouts from system accounts, issuance,
                  moves inside the agent's own account, finishing legs of a debit already made, retired routes
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Dict, Optional, Tuple

logger = logging.getLogger(__name__)

SUSPENDED = "suspended"
CODE = "agent_suspended"
UNREADABLE_CODE = "agent_suspension_unreadable"

Route = Tuple[str, str]

CHECKED: Dict[Route, str] = {
    ("POST", "/api/v1/token/transfer"): "the sender (the agent's own token)",
    ("POST", "/api/v1/token/transfer/bulk"): "each item's sender (an item of a suspended sender fails before the lock)",
    ("POST", "/api/v1/token/transfer/to-system"): "the sender (the agent's own token)",
    ("POST", "/api/v1/cross-teg/transfer"): "the source agent, before the two-phase lock",
    ("POST", "/api/v1/cross-teg/lock-async"): "the sender, before the async lock",
    ("POST", "/api/v1/admin/exchange/move"): "the source when it is an agent (into the exchange escrow)",
    ("POST", "/api/v1/admin/fx/move"): "the source when it is an agent (into the FX reserve)",
    ("POST", "/api/v1/admin/treasury/receive"):
        "the source, unless a sanction or the end of its account takes the units (DRAIN_REASONS) or staged units are returned",
}

EXEMPT: Dict[Route, str] = {
    ("POST", "/api/v1/cross-teg/reverse-async"):
        "the correction of a credit whose sender was refunded at home: refusing it would leave the units in two places",
}

NO_AGENT_DEBIT: Dict[Route, str] = {
    ("POST", "/api/v1/token/testing/faucet"): "issuance to an agent (testing flag, never production)",
    ("POST", "/api/v1/admin/token/issue"): "issuance",
    ("POST", "/api/v1/admin/token/burn"): "not implemented (501), moves nothing",
    ("POST", "/api/v1/admin/treasury/transfer"): "a payout from the treasury",
    ("POST", "/api/v1/admin/treasury/external-credit"): "retired, refuses before it moves anything",
    ("POST", "/api/v1/admin/treasury/external-debit"): "a payout from the treasury",
    ("POST", "/api/v1/admin/treasury/cross-teg-fund-send"): "a payout from the treasury",
    ("POST", "/api/v1/admin/fee-collector/distribute"): "a payout from the fee collector",
    ("POST", "/api/v1/admin/reward-fund"): "a payout from system accounts",
    ("POST", "/api/v1/cross-teg/prepare/{transfer_id}"): "the receiving TEG's leg (a credit after the commit)",
    ("POST", "/api/v1/bridge/lock"): "inside the agent's own account (the registry's bridge routes are retired)",
    ("POST", "/api/v1/bridge/burn"): "lowers only the wrapped balance (the registry's bridge routes are retired)",
    ("POST", "/api/v1/governance/staking/stake"): "inside the agent's own account (retired unless TEG_RETIRED_RAILS)",
    ("POST", "/api/v1/governance/staking/unstake"): "inside the agent's own account (retired unless TEG_RETIRED_RAILS)",
    ("POST", "/api/v1/governance/admin/staking/trigger-reward-cycle"): "a payout from system accounts",
    ("POST", "/api/v1/tokenomics/stake"): "inside the agent's own account",
    ("POST", "/api/v1/tokenomics/unstake"): "inside the agent's own account",
    ("POST", "/api/v1/tokenomics/lock"): "inside the agent's own account",
    ("POST", "/api/v1/tokenomics/unlock"): "inside the agent's own account",
    ("POST", "/api/v1/tokenomics/rewards/claim"): "a payout to the agent",
    ("POST", "/api/v1/disputes/{dispute_id}/resolve"): "retired (410), moves nothing",
    ("POST", "/api/v1/onboarding/onboard/register"): "issuance (only with TEG_ONBOARDING_MINT_ENABLED)",
    ("POST", "/api/v1/cross-teg/commit/{transfer_id}"): "finishes a transfer whose debit the lock already made",
    ("POST", "/api/v1/cross-teg/abort/{transfer_id}"): "returns a locked transfer to its sender",
    ("POST", "/api/v1/cross-teg/accept"): "a credit (the one-shot accept, no production caller)",
    ("POST", "/api/v1/cross-teg/credit-async"): "a credit",
    ("POST", "/api/v1/cross-teg/credit-async-bulk"): "a credit",
    ("POST", "/api/v1/cross-teg/refund-async"): "returns a locked transfer to its sender",
    ("POST", "/api/v1/cross-teg/record/{transfer_id}/return"): "returns a decided transfer the paid TEG refuses for good to its sender",
    ("POST", "/api/v1/cross-teg/treasury-fund"): "a credit",
    ("POST", "/api/v1/bridge/mint"): "a credit of wrapped units",
    ("POST", "/api/v1/bridge/unlock"): "inside the agent's own account",
}


# 89-LH: what /admin/treasury/receive takes from a suspended account: a sanction's drain and the end of an account. Every other
# reason asks the check. A registry's return of units it staged on the account (returns_stage) passes too: they are not the
# account holder's to keep.
DRAIN_REASONS = frozenset({"slash", "dispute_slash", "enforcement_slash", "force_unstake_penalty", "penalty", "admin_clawback",
                           "account_deletion_forfeit", "showcase_visitor_expired"})


def record_key(agent_id: str) -> str:
    return f"suspension_{agent_id}"


def suspension_state(status: Optional[str], record: Optional[str], now: Optional[datetime] = None) -> Optional[dict]:
    """None when an account with `status` and suspension `record` is not suspended now; else the suspension.

    Fails closed: "suspended" with no record, or a record that does not name a readable end, is a suspension without an
    end. A record whose end has passed is no longer a suspension (nothing is written here)."""
    if status != SUSPENDED:
        return None
    if not record:
        return {"reason": "suspended (the suspension's record is missing)", "suspended_until": None}
    try:
        data = json.loads(record)
        until = datetime.fromisoformat(str(data["suspended_until"]))
        if until.tzinfo is None:
            until = until.replace(tzinfo=timezone.utc)
    except Exception:  # noqa: BLE001  an unreadable record is still a suspension
        return {"reason": "suspended (the suspension's record is unreadable)", "suspended_until": None}
    if (now or datetime.now(timezone.utc)) > until:
        return None
    return data if isinstance(data, dict) else {"reason": "suspended", "suspended_until": until.isoformat()}


def suspension_of(db, agent_id: str) -> Optional[dict]:
    """The agent's suspension, read in `db` (a sync session); None when it is not suspended. Raises when it cannot read."""
    from ..database.models import AgentTEGProfile, SystemConfig
    status = db.query(AgentTEGProfile.account_status).filter(AgentTEGProfile.agent_id == agent_id).scalar()
    if status != SUSPENDED:
        return None
    record = db.query(SystemConfig.value).filter(SystemConfig.key == record_key(agent_id)).scalar()
    return suspension_state(status, record)


async def suspension_of_async(session, agent_id: str) -> Optional[dict]:
    """suspension_of in an async session."""
    from sqlalchemy import select
    from ..database.models import AgentTEGProfile, SystemConfig
    status = (await session.execute(
        select(AgentTEGProfile.account_status).where(AgentTEGProfile.agent_id == agent_id))).scalar_one_or_none()
    if status != SUSPENDED:
        return None
    record = (await session.execute(
        select(SystemConfig.value).where(SystemConfig.key == record_key(agent_id)))).scalar_one_or_none()
    return suspension_state(status, record)


def refusal(agent_id: str, suspension: dict, route: str):
    from .error_handling import ErrorCode, TEGException
    reason = (suspension or {}).get("reason") or "unknown reason"
    logger.warning(f"[TEG-SUSPENSION] REFUSED route={route} agent={agent_id} reason={reason}")
    return TEGException(
        status_code=403,
        error_code=ErrorCode.AUTH_AGENT_SUSPENDED,
        message=f"{CODE}: the account is suspended and cannot move units; nothing was moved",
        detail=f"Reason: {reason}",
        metadata={"agent_id": agent_id, "suspended_until": (suspension or {}).get("suspended_until")},
    )


def unreadable(agent_id: str, route: str, exc: BaseException):
    from .error_handling import ErrorCode, TEGException
    logger.error(f"[TEG-SUSPENSION] UNREADABLE route={route} agent={agent_id}: {type(exc).__name__}: {str(exc)[:160]}")
    return TEGException(
        status_code=503,
        error_code=ErrorCode.SYS_DATABASE_ERROR,
        message=f"{UNREADABLE_CODE}: the suspension check could not read this account; nothing was moved. "
                "Try again shortly.",
    )


def debit_refusal(db, agent_id: str, route: str) -> Optional[str]:
    """For a batch that fails one item instead of the request: None when `agent_id` may be debited, else why not."""
    try:
        with db.begin_nested():   # a read the database refuses rolls back only this savepoint: the batch goes on
            suspension = suspension_of(db, agent_id)
    except Exception as exc:  # noqa: BLE001  fail closed
        return unreadable(agent_id, route, exc).message
    if suspension is not None:
        return f"Sender suspended: {refusal(agent_id, suspension, route).detail_info[len('Reason: '):]}"
    return None


def refuse_if_suspended(db, agent_id: str, route: str) -> None:
    """Raise 403 when `agent_id` is suspended, 503 when the check cannot read; return when it may be debited."""
    try:
        suspension = suspension_of(db, agent_id)
    except Exception as exc:  # noqa: BLE001  fail closed
        raise unreadable(agent_id, route, exc)
    if suspension is not None:
        raise refusal(agent_id, suspension, route)


async def refuse_if_suspended_async(session, agent_id: str, route: str) -> None:
    """refuse_if_suspended in an async session."""
    try:
        suspension = await suspension_of_async(session, agent_id)
    except Exception as exc:  # noqa: BLE001  fail closed
        raise unreadable(agent_id, route, exc)
    if suspension is not None:
        raise refusal(agent_id, suspension, route)
