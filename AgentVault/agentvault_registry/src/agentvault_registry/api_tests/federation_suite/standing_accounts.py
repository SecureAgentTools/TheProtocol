"""The federation suite's standing accounts: the same on every run from one tester node, and written nowhere. Their
password, and the mark in their address, are derived from that node's own secret, so two testers aimed at one sandbox
each keep their own. A test gives one an admin right when it needs it (`sign_in`), and the run's end takes every
right back (`take_rights_back`): between two runs no standing account holds one (89-AM)."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
from typing import List, Optional, Tuple

from agentvault_registry.api_tests.federation_suite.rig import PreconditionUnmet

logger = logging.getLogger(__name__)

ADMIN_FLAGS = ("admin_treasury", "admin_support", "admin_enforcement", "admin_federation", "admin_platform")
ROLES = ("rbac_operator_candidate",) + tuple(flag.replace("admin_", "rbac_") for flag in ADMIN_FLAGS)
_LABEL = "sandbox-A-admin"


def _secret() -> str:
    return os.environ.get("API_KEY_SECRET", "")


def _derive(what: str) -> str:
    return hmac.new(_secret().encode(), f"apitest-standing-account:{what}".encode(), hashlib.sha256).hexdigest()


def email_for(role: str) -> str:
    return f"{role}-{_derive('mark')[:8]}@test.sandbox"


def name_for(role: str) -> str:
    """The display name carries the node's mark as the address does: a developer name is unique on a registry, and an
    older account may hold the plain role's name (TESTER_NIGHT_20261229.md: 409 on every sign-in)."""
    return f"{role}-{_derive('mark')[:8]}"


def password_for(email: str) -> str:
    if not _secret():
        raise PreconditionUnmet("API_KEY_SECRET is not set: this node cannot derive its standing accounts' passwords")
    return "Fx!" + _derive(email)[:32]


def _developer_id(token: str) -> Optional[int]:
    try:
        payload = token.split(".")[1]
        return int(json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))["sub"])
    except Exception:
        return None


async def _token(admin, email: str) -> Optional[str]:
    try:
        answer = await admin.call("adminGetDeveloperToken", {"email": email, "password": password_for(email)})
    except PreconditionUnmet:
        raise
    except Exception:
        return None
    return answer.get("access_token") if isinstance(answer, dict) else None


async def set_flags(admin, developer_id: int, only: Optional[str] = None) -> None:
    """The account holds exactly `only`, or no admin right at all; never `is_admin`."""
    flags = {flag: flag == only for flag in ADMIN_FLAGS}
    flags["is_admin"] = False
    await admin.call("updateDeveloperAdminFlags", {"developer_id": int(developer_id), "admin_flags": flags})


async def sign_in(rig, role: str, flag: Optional[str] = None) -> Optional[Tuple[str, int]]:
    """(token, developer id) of this node's standing account for `role`, made on first use; None when that fails.
    With `flag` it holds exactly that admin right until the run's end."""
    admin = rig.mcp(_LABEL)
    email = email_for(role)
    token = await _token(admin, email)
    fresh = not token
    if fresh:
        try:
            await admin.call("adminRequest", {
                "method": "POST", "endpoint": "/api/v1/auth/register",
                "body": {"name": name_for(role), "email": email, "password": password_for(email)}})
        except PreconditionUnmet:
            raise
        except Exception as e:  # it may exist already: the sign-in below says
            logger.info(f"standing account {role}: register: {type(e).__name__}")
        token = await _token(admin, email)
    developer_id = _developer_id(token) if token else None
    if developer_id is None:
        return None
    if fresh:
        try:
            await admin.call("forceEmailVerify", {"developer_id": developer_id})
        except Exception as e:  # verified already
            logger.info(f"standing account {role}: verify: {type(e).__name__}")
    if flag:
        await set_flags(admin, developer_id, flag)
    return token, developer_id


async def _holding(admin) -> Optional[List[int]]:
    """The ids of this node's standing accounts that hold an admin right; None when the registry could not say."""
    answer = await admin.call("adminRequest", {
        "method": "GET", "endpoint": f"/api/v1/admin/developers?search=-{_derive('mark')[:8]}@test.sandbox&limit=200"})
    listed = answer.get("response") if isinstance(answer, dict) else None
    if not isinstance(listed, dict) or not isinstance(listed.get("developers"), list):
        return None
    mine = {email_for(role) for role in ROLES}
    return sorted(row["id"] for row in listed["developers"]
                  if row.get("email") in mine and any(row.get(flag) for flag in ADMIN_FLAGS))


async def take_rights_back(rig) -> Optional[List[int]]:
    """Every standing account of this node gives back every admin right. Returns the ids that still hold one ([] is
    the good answer), or None when the registry could not be asked. Never raises: it runs at the end of a run."""
    try:
        admin = rig.mcp(_LABEL)
        holding = await _holding(admin)
        if not holding:
            return holding
        for developer_id in holding:
            try:
                await set_flags(admin, developer_id)
            except Exception as e:  # the read-back below says who still holds one
                logger.warning(f"standing account {developer_id}: rights not taken back: {type(e).__name__}")
        left = await _holding(admin)
    except Exception as e:
        logger.warning(f"standing accounts: could not check their rights: {type(e).__name__}")
        return None
    if left:
        logger.warning(f"standing accounts {left} still hold an admin right after the run")
    return left
