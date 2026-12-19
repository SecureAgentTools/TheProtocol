"""V0686 86-TR: the tutorial rewards a frame's admin can set.

Migration 0314 seeds one `achievement_rewards` row per tutorial track and one for finishing all of them, each paying 0.
This module is the rule for changing one: which rows an admin may set (the tutorial rows only), what an amount may be
(a decimal in the frame's units, never negative, at most MAX_PAYOUT, at most MAX_DECIMALS places), and the audit row each
change writes in the same transaction as the change.

It adds no money path. A payout is still made by POST /achievements/record and /achievements/claim-pending, once per
developer and achievement, only to an agent the developer owns, through services/reward_funding.fund_reward_via_waterfall.
What the admin sets is the amount those two read.
"""
from __future__ import annotations

import json
import math
import uuid
from decimal import Decimal, InvalidOperation
from typing import Any, Dict

# The most one row may pay, per developer, once. The column is a float and the payout path sends str(float) to the
# funding rail: a bound below 1e16 and places down to 1e-4 keep that string a plain decimal (never "1e-05").
MAX_PAYOUT = Decimal("1000")
MAX_DECIMALS = 4

ALL_TRACKS_TYPE = "all_tutorials_complete"
TRACK_PREFIX = "tutorial_"


def is_tutorial_type(achievement_type: str) -> bool:
    """A row the tutorials record: one per track (`tutorial_<track id>`) and the one for finishing them all."""
    return isinstance(achievement_type, str) and (achievement_type.startswith(TRACK_PREFIX) or achievement_type == ALL_TRACKS_TYPE)


def parse_amount(raw: Any) -> Decimal:
    """An amount as the admin sent it: a number or a decimal string. Raises ValueError with the reason a caller may show."""
    if isinstance(raw, bool) or raw is None:
        raise ValueError("payout_avt must be a number")
    if isinstance(raw, float):
        if not math.isfinite(raw):
            raise ValueError("payout_avt must be a finite number")
        text = repr(raw)
    elif isinstance(raw, (int, Decimal)):
        text = str(raw)
    elif isinstance(raw, str):
        text = raw.strip()
    else:
        raise ValueError("payout_avt must be a number")
    try:
        value = Decimal(text)
    except (InvalidOperation, ValueError):
        raise ValueError("payout_avt must be a number") from None
    if not value.is_finite():
        raise ValueError("payout_avt must be a finite number")
    if value < 0:
        raise ValueError("payout_avt must not be negative")
    if value > MAX_PAYOUT:
        raise ValueError(f"payout_avt must be at most {MAX_PAYOUT}")
    if value != value.quantize(Decimal(1).scaleb(-MAX_DECIMALS)):
        raise ValueError(f"payout_avt may have at most {MAX_DECIMALS} decimal places")
    if value.is_zero():
        return Decimal(0)           # "-0" and -0.0 are not negative, and are stored as the plain 0 the catalog prints
    return value


def view(row: Any) -> Dict[str, Any]:
    """One row as the admin routes answer it."""
    return {
        "achievement_type": row.achievement_type,
        "achievement_name": row.achievement_name,
        "description": getattr(row, "description", None),
        "payout_avt": float(row.payout_avt or 0),
        "enabled": bool(row.enabled),
    }


def audit_values(admin: Any, request: Any, achievement_type: str) -> Dict[str, Any]:
    """The audit row's columns: who, which row. The old and the new amount go in its details."""
    from agentvault_registry.security_oauth.audit_logger import SecurityEventType, clip_to_columns
    values = {"event_type": SecurityEventType.SUSPICIOUS_ACTIVITY, "action": "admin.achievement_reward.set",
              "outcome": "success", "severity": "info", "actor_type": "admin", "actor_id": str(getattr(admin, "id", "")),
              "actor_ip": getattr(getattr(request, "client", None), "host", None), "target_type": "achievement_reward",
              "target_id": achievement_type, "user_agent": (getattr(request, "headers", None) or {}).get("user-agent")}
    clip_to_columns(values)
    return values


def audit_row(admin: Any, request: Any, achievement_type: str, old: Dict[str, Any], new: Dict[str, Any]) -> Any:
    from agentvault_registry.security_oauth.audit_logger import SecurityAuditLog
    details = {"achievement_type": achievement_type, "old_payout_avt": old["payout_avt"], "new_payout_avt": new["payout_avt"],
               "old_enabled": old["enabled"], "new_enabled": new["enabled"]}
    return SecurityAuditLog(id=str(uuid.uuid4()), details=json.dumps(details), **audit_values(admin, request, achievement_type))


__all__ = ["MAX_PAYOUT", "MAX_DECIMALS", "ALL_TRACKS_TYPE", "TRACK_PREFIX", "is_tutorial_type", "parse_amount", "view", "audit_row",
           "audit_values"]
