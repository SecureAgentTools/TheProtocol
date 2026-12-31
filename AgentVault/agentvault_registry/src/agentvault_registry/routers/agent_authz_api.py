"""IRONKEY — agent authorization management API (Task 6).

Read/administer agent roles + spend policy. All endpoints are DEVELOPER-JWT
(owner/org-gated) or ADMIN. Δ-irrelevant (metadata only — never moves money). The
role→permission catalog is SERVED here so the FE never duplicates it (single source of
truth with the Python/Rego side). Enforcement itself lives in
``security.require_agent_permission`` gated by ``AGENT_RBAC_MODE``.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Literal, Optional

import json
from decimal import Decimal
from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, Security, status
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry import models
from agentvault_registry.identifiers import AGENT_DID_PATTERN, is_kept_account
from agentvault_registry.core.frame_currency import frame_currency
from agentvault_registry.services.peer_identity import card_currency
from agentvault_registry.database import get_db
from agentvault_registry.services.admin_audit import log_ironkey_action
from agentvault_registry.security import (admin_credential, get_current_agent, get_current_developer, require_admin_flag,
                                          verify_agent_token)
from agentvault_registry.security import came_by_api_key
from agentvault_registry.services import a2a_collect, what_may_i
from agentvault_registry.agent_authz import (
    ROLE_PERMISSIONS, ALL_PERMISSIONS, BASE_PERMISSIONS, DEV_DELEGATABLE_PERMISSIONS,
    agent_rbac_mode, resolve_agent_permissions, resolve_agent_roles,
)

logger = logging.getLogger(__name__)
router = APIRouter()

# Roles a developer may assign (legacy-full is grandfather-only; not self-assignable).
ASSIGNABLE_ROLES = sorted(k for k in ROLE_PERMISSIONS if k != "legacy-full")

# Bare permissions an owner/admin may toggle from the UI. Deliberately a TINY allowlist —
# `authz.delegate` (the L4 meta-permission = "may issue capability tokens") is the only one.
# High-blast-radius bare perms (teg.system_transfer) are NEVER UI-grantable — that would
# re-open the exact over-permission IRONKEY closed.
UI_GRANTABLE_PERMISSIONS = {"authz.delegate"}


# ── schemas ────────────────────────────────────────────────────────────────
class AfterTestIn(BaseModel):
    """V0691 91-GL: the higher numbers an agent can reach (services/limit_tests): each at least the lower one and only beside a lower one,
    and `after_yes`, how many of the last requests a person decided must have been a yes (3 to 100)."""
    model_config = ConfigDict(extra="forbid")

    max_per_tx: Optional[float] = Field(None, ge=0, allow_inf_nan=False)
    max_per_day: Optional[float] = Field(None, ge=0, allow_inf_nan=False)
    require_approval_above: Optional[float] = Field(None, ge=0, allow_inf_nan=False)
    after_yes: int = Field(10, ge=3, le=100)

    @model_validator(mode="after")
    def _names_one(self):
        if self.max_per_tx is None and self.max_per_day is None and self.require_approval_above is None:
            raise ValueError("after_test names at least one higher number, or is left out")
        return self


class SpendPolicyIn(BaseModel):
    """89-LH: what an owner writes either holds or is refused: an unknown field, a list that would bind nothing and a
    value the gate cannot use are a 422, not a row that reads like a limit."""
    model_config = ConfigDict(extra="forbid")

    max_per_tx: Optional[float] = Field(None, ge=0, allow_inf_nan=False)
    max_per_day: Optional[float] = Field(None, ge=0, allow_inf_nan=False)
    allowed_currencies: Optional[List[str]] = None
    counterparty_mode: Literal["any", "same_registry", "allowlist"] = "any"
    counterparty_allow: Optional[List[str]] = None
    require_approval_above: Optional[float] = Field(None, ge=0, allow_inf_nan=False)
    # B4 (RBAC plan) — richer axes (mig 0148):
    rate_per_hour: Optional[int] = Field(None, ge=1)    # payments per clock hour: the ones that passed
    geo_allow: Optional[List[str]] = None               # registries where spends may EXECUTE
    after_test: Optional[AfterTestIn] = None            # V0691 91-GL: the higher numbers it can reach; left out, there are none

    @field_validator("allowed_currencies", "geo_allow")
    @classmethod
    def _names_something(cls, value):
        if value is None:
            return None
        names = [str(v).strip() for v in value]
        if not names or not all(names):
            raise ValueError("name at least one, or leave the field out: an empty list limits nothing")
        return names

    @field_validator("allowed_currencies")
    @classmethod
    def _units_upper(cls, value):
        return None if value is None else [v.upper() for v in value]

    @model_validator(mode="after")
    def _receivers(self):
        if self.counterparty_mode != "allowlist":
            if self.counterparty_allow:
                raise ValueError("counterparty_allow only applies with counterparty_mode allowlist")
            self.counterparty_allow = None
            return self
        named = [str(d).strip() for d in self.counterparty_allow or []]
        if not named:
            raise ValueError("counterparty_mode allowlist needs at least one agent in counterparty_allow")
        wrong = next((d for d in named if not AGENT_DID_PATTERN.match(d)), None)
        if wrong is not None:
            raise ValueError(f"counterparty_allow: not an agent identifier: {wrong[:120]!r}")
        self.counterparty_allow = named
        return self

    @model_validator(mode="after")
    def _higher(self):
        """V0691 91-GL: a higher number stands only beside a lower one and is at least that one; without "ask me above" no person is
        asked, so there is no yes to count and no higher numbers."""
        t = self.after_test
        if t is None:
            return self
        if self.require_approval_above is None:
            raise ValueError("after_test needs require_approval_above: the higher numbers follow the yes of a person, and below it nobody is asked")
        for name in ("max_per_tx", "max_per_day", "require_approval_above"):
            higher, lower = getattr(t, name), getattr(self, name)
            if higher is None:
                continue
            if lower is None:
                raise ValueError(f"after_test.{name} stands only beside a {name} of its own")
            if higher < lower:
                raise ValueError(f"after_test.{name} is at least {name} ({lower})")
        return self


class RoleAdd(BaseModel):
    """§MEMBERSHIP (2026-10-02, agentvault2-0f's finding): grant ONE role and touch no other grant."""
    role: str = Field(..., min_length=1, max_length=40, description="A role name, e.g. governor")
    expires_at: Optional[str] = Field(default=None, description="ISO-8601 expiry for THIS grant only; omit = permanent")


class AuthzUpdate(BaseModel):
    roles: Optional[List[str]] = Field(default=None, description="Full replacement set of role names")
    roles_expires_at: Optional[str] = Field(
        default=None,
        description="B2 — ISO-8601 expiry applied to the roles set in THIS call (time-boxed grant). "
                    "Omit/null = permanent. Expired grants self-retire at resolution (no sweeper).",
    )
    spend_policy: Optional[SpendPolicyIn] = None
    delegate_enabled: Optional[bool] = Field(
        default=None,
        description="Grant/revoke the authz.delegate meta-permission (may issue L4 capability tokens)",
    )


class ClampIn(BaseModel):
    roles: List[str] = Field(default_factory=lambda: ["observer"])
    zero_cap: bool = True


# ── helpers ────────────────────────────────────────────────────────────────
async def _load_owned_agent(db: AsyncSession, did: str, dev: models.Developer) -> models.Agent:
    row = (await db.execute(text(
        "SELECT id, did, creator_developer_id, status FROM agents WHERE did = :did"
    ), {"did": did})).first()
    if not row:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Agent not found")
    if not (admin_credential(dev) or (row.creator_developer_id == dev.id and not is_kept_account(row.did))):   # §POCKETPAIR; V0688 88-LN: no kept account
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Not your agent")
    return row  # row-like; only .did/.status/.creator_developer_id used


async def _has_bare_perm(db: AsyncSession, did: str, perm: str) -> bool:
    r = (await db.execute(text(
        "SELECT 1 FROM agent_role_grants WHERE agent_did = :did AND grant_type = 'permission' "
        "AND value = :p AND (expires_at IS NULL OR expires_at > now())"
    ), {"did": did, "p": perm})).first()
    return r is not None


async def _set_delegate(db: AsyncSession, did: str, enabled: bool, dev_id: Optional[int]) -> None:
    if enabled:
        await db.execute(text(
            "INSERT INTO agent_role_grants (agent_did, grant_type, value, granted_by_dev_id) "
            "VALUES (:did, 'permission', 'authz.delegate', :dev) "
            "ON CONFLICT (agent_did, grant_type, value) DO NOTHING"
        ), {"did": did, "dev": dev_id})
    else:
        await db.execute(text(
            "DELETE FROM agent_role_grants WHERE agent_did = :did AND grant_type = 'permission' "
            "AND value = 'authz.delegate'"
        ), {"did": did})


async def _spend_policy(db: AsyncSession, did: str) -> Optional[Dict[str, Any]]:
    """The policy as its owner wrote it. V0691 91-GL: the written numbers, never the raised ones (a page writes back what it read: the
    raised ones would stay for good), and the higher ones beside them in `after_test`."""
    from agentvault_registry.services import limit_tests
    r = await limit_tests.policy(db, did)
    if not r:
        return None
    return {
        "max_per_tx": float(r.max_per_tx) if r.max_per_tx is not None else None,
        "max_per_day": float(r.max_per_day) if r.max_per_day is not None else None,
        "allowed_currencies": r.allowed_currencies,
        "counterparty_mode": r.counterparty_mode,
        "counterparty_allow": r.counterparty_allow,
        "require_approval_above": float(r.require_approval_above) if r.require_approval_above is not None else None,
        "rate_per_hour": int(r.rate_per_hour) if r.rate_per_hour is not None else None,
        "geo_allow": r.geo_allow,
        "after_test": limit_tests.written(r),
    }


async def _apply_roles(db: AsyncSession, did: str, roles: List[str], dev_id: Optional[int],
                       expires_at: Optional[str] = None) -> None:
    bad = [r for r in roles if r not in ROLE_PERMISSIONS]
    if bad:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"Unknown roles: {bad}")
    # B2 — optional time-box for THIS role set. Column + resolver filter already
    # existed; this is the writer. Must parse AND be in the future.
    exp_dt = None
    if expires_at:
        import datetime as _dt
        try:
            exp_dt = _dt.datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
            if exp_dt.tzinfo is None:
                exp_dt = exp_dt.replace(tzinfo=_dt.timezone.utc)
        except ValueError:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                                detail="roles_expires_at must be ISO-8601")
        if exp_dt <= _dt.datetime.now(_dt.timezone.utc):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                                detail="roles_expires_at must be in the future")
    # Full replacement of role grants (leaves bare-permission grants untouched).
    await db.execute(text(
        "DELETE FROM agent_role_grants WHERE agent_did = :did AND grant_type = 'role'"
    ), {"did": did})
    for r in roles:
        await db.execute(text(
            "INSERT INTO agent_role_grants (agent_did, grant_type, value, granted_by_dev_id, expires_at) "
            "VALUES (:did, 'role', :val, :dev, :exp) ON CONFLICT (agent_did, grant_type, value) DO NOTHING"
        ), {"did": did, "val": r, "dev": dev_id, "exp": exp_dt})


def _parse_expiry(expires_at: Optional[str], field: str):
    if not expires_at:
        return None
    import datetime as _dt
    try:
        exp_dt = _dt.datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
        if exp_dt.tzinfo is None:
            exp_dt = exp_dt.replace(tzinfo=_dt.timezone.utc)
    except ValueError:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"{field} must be ISO-8601")
    if exp_dt <= _dt.datetime.now(_dt.timezone.utc):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"{field} must be in the future")
    return exp_dt


async def _known_currencies(db: AsyncSession) -> set:
    """This registry's unit and those its peers' cards name: what a payment here can be in."""
    cards = (await db.execute(select(models.PeerRegistry.cached_registry_card))).scalars().all()
    return {frame_currency()} | {c for c in (card_currency(card) for card in cards) if c}


def _as_written(amount: Optional[float]) -> Optional[Decimal]:
    """V0691: the number the owner wrote, not the float's binary value. Bound as a float, 0.3 stands as 0.29999999999999999
    in the numeric column, and a payment of exactly 0.3 is over it."""
    return None if amount is None else Decimal(str(amount))


async def _apply_spend(db: AsyncSession, did: str, sp: SpendPolicyIn, dev_id: Optional[int]) -> None:
    if sp.allowed_currencies:
        known = await _known_currencies(db)
        unknown = next((c for c in sp.allowed_currencies if c != "*" and c not in known), None)
        if unknown is not None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=(
                f"allowed_currencies: {unknown[:40]} is no unit known here (known: {', '.join(sorted(known))})"))
    # V0691 91-GL: every save writes the higher numbers too, or none; they hold only while tested_set_at equals updated_at, which this
    # statement sets to the same now()
    t = sp.after_test
    await db.execute(text("""
        INSERT INTO agent_spend_policies
            (agent_did, max_per_tx, max_per_day, allowed_currencies, counterparty_mode,
             counterparty_allow, require_approval_above, rate_per_hour, geo_allow,
             updated_by_dev_id, updated_at, tested_max_per_tx, tested_max_per_day, tested_approval_above, tested_after_yes, tested_set_at)
        VALUES (:did, :mtx, :mday, :cur, :cpm, :cpa, :appr, :rph, :geo, :dev, now(), :tmtx, :tmday, :tappr, :tyes,
                CASE WHEN CAST(:tested AS BOOLEAN) THEN now() END)
        ON CONFLICT (agent_did) DO UPDATE SET
            max_per_tx = EXCLUDED.max_per_tx, max_per_day = EXCLUDED.max_per_day,
            allowed_currencies = EXCLUDED.allowed_currencies, counterparty_mode = EXCLUDED.counterparty_mode,
            counterparty_allow = EXCLUDED.counterparty_allow, require_approval_above = EXCLUDED.require_approval_above,
            rate_per_hour = EXCLUDED.rate_per_hour, geo_allow = EXCLUDED.geo_allow,
            updated_by_dev_id = EXCLUDED.updated_by_dev_id, updated_at = now(),
            tested_max_per_tx = EXCLUDED.tested_max_per_tx, tested_max_per_day = EXCLUDED.tested_max_per_day,
            tested_approval_above = EXCLUDED.tested_approval_above, tested_after_yes = EXCLUDED.tested_after_yes,
            tested_set_at = EXCLUDED.tested_set_at
    """), {"did": did, "mtx": _as_written(sp.max_per_tx), "mday": _as_written(sp.max_per_day), "cur": sp.allowed_currencies,
           "cpm": sp.counterparty_mode, "cpa": sp.counterparty_allow, "appr": _as_written(sp.require_approval_above),
           "rph": sp.rate_per_hour, "geo": sp.geo_allow, "dev": dev_id,
           "tmtx": _as_written(t.max_per_tx) if t else None, "tmday": _as_written(t.max_per_day) if t else None,
           "tappr": _as_written(t.require_approval_above) if t else None, "tyes": t.after_yes if t else None, "tested": t is not None})


# ── catalog (dev JWT) ────────────────────────────────────────────────────────
@router.get("/agents/authz/catalog", summary="IRONKEY role→permission catalog (served SSOT)")
async def authz_catalog(current: models.Developer = Depends(get_current_developer)):
    from agentvault_registry.services.org_authz import NEVER_IN_ORG_SLICES
    return {
        "mode": agent_rbac_mode(),
        "assignable_roles": ASSIGNABLE_ROLES,
        "all_permissions": sorted(ALL_PERMISSIONS),
        "base_permissions": sorted(BASE_PERMISSIONS),
        "grantable_permissions": sorted(UI_GRANTABLE_PERMISSIONS),
        "roles": {r: sorted(p) for r, p in ROLE_PERMISSIONS.items()},
        # SEC-11: what a delegation grant from each kind of principal may carry, from the sets POST
        # /agents/{did}/delegations and the resolver apply (D6-270), so a form offers only what the registry takes: a
        # developer what it may grant its agent directly, an organization all but the per-agent ones. An agent or service
        # principal (admin-only) is bounded when the grant is used, by what that principal holds then.
        "delegatable_permissions": {
            "dev": sorted(DEV_DELEGATABLE_PERMISSIONS),
            "org": sorted(ALL_PERMISSIONS - NEVER_IN_ORG_SLICES),
            "agent": sorted(ALL_PERMISSIONS),
            "service": sorted(ALL_PERMISSIONS),
        },
    }


# ── per-agent read/update (owner/admin) ──────────────────────────────────────
# V0659 (c): registered before /agents/{did}/authz (FastAPI matches in registration order: "me" would be read as a DID)
@router.get("/agents/me/authz", summary="The calling agent's own roles, permissions and spend cap")
async def get_my_authz(
    request: Request,
    current_agent: models.Agent = Security(get_current_agent),
    agent_info: dict = Depends(verify_agent_token),
    db: AsyncSession = Depends(get_db),
):
    """
    What the calling agent may do and spend, read with its own token: its roles, its effective permissions and its
    spend cap (`max_per_tx`, `max_per_day`, the currencies and counterparties it may pay). Read-only and only the
    caller's own. TheProtocol Proxy reads it before a payment action starts: an agent without a spend cap, or with one
    above the mandate it pays under, does not pay.

    It also answers what the agent may do NOW: `can_send_now` (null where a limit cannot be read; see `not_known`) with a
    sentence (`summary`), what is used of the day and the hour and when it frees, who is asked above which amount, the
    permits and mandates held and what is left of each, the price of a payment, and what is not possible at all. A permit
    sent with the call (X-Capability-Token) counts. It is a reading, not a promise: two payments at once are decided
    where they are made.
    """
    did = current_agent.did
    act = agent_info.get("act") if isinstance(agent_info, dict) else None
    answer = {
        "agent_did": did,
        "mode": agent_rbac_mode(),
        "roles": await resolve_agent_roles(db, did),
        "effective_permissions": sorted(await resolve_agent_permissions(db, did)),
        "spend_policy": await _spend_policy(db, did),
    }
    try:
        answer.update(await what_may_i.limits_now(db, current_agent, request=request,
                                                  act_principal=act.get("sub") if isinstance(act, dict) else None))
    except Exception:  # noqa: BLE001  a payment client starts only on a 200: the five fields above never depend on this part
        logger.warning("[WHAT-MAY-I] %s: what may be done now could not be worked out", did, exc_info=True)
        answer.update(what_may_i.not_worked_out())
        if db is not None:
            try:
                await db.rollback()      # a failed read may have left the transaction unusable; nothing was written
            except Exception:  # noqa: BLE001
                logger.debug("[WHAT-MAY-I] nothing to roll back", exc_info=True)
    # 91-IN A7: where the agent's waiting spend request lies and until when
    try:
        from agentvault_registry.services.spend_approvals import asked_now
        answer["asked"] = await asked_now(db, did)
    except Exception:  # noqa: BLE001  as above: the answer stands without it
        logger.warning("[WHAT-MAY-I] %s: the waiting request was not read", did, exc_info=True)
        answer["asked"] = None
    # V0691 91-GL: where it stands with the higher limits it can reach (None: its owner wrote none), also in its sentence
    standing = answer["higher_limits"] = await _standing(db, did, own=answer.get("paid_from") in (None, did))
    if standing and isinstance(answer.get("summary"), str):
        from agentvault_registry.services.limit_tests import for_the_agent
        answer["summary"] = f"{answer['summary']} {for_the_agent(standing)}"
    return answer


def _limit_tests_on() -> bool:
    from agentvault_registry.services import limit_tests
    return limit_tests.on()


async def _standing(db: AsyncSession, did: str, own: bool = True) -> Optional[Dict[str, Any]]:
    """V0691 91-GL: services/limit_tests.standing, or None where it could not be read (the answer stands without it)."""
    from agentvault_registry.services import limit_tests
    try:
        return await limit_tests.standing(db, did, own)
    except Exception:  # noqa: BLE001
        logger.warning("[LIMIT-TESTS] %s: where the agent stands could not be read", did, exc_info=True)
        try:
            await db.rollback()      # nothing was written; a failed read may have left the transaction unusable
        except Exception:  # noqa: BLE001
            logger.debug("[LIMIT-TESTS] nothing to roll back", exc_info=True)
        return None


# ── V0691 91-GL: a limit test, taken by the agent itself ─────────────────────
class LimitTestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    practice: bool = Field(False, description="A practice test: three a day, they change nothing. Left out: the test of the day that counts")


OWN_SIGN_IN = ("A limit test is taken by the agent itself, with its own token (POST /api/v1/auth/agent/token with its own credential): never "
               "with its owner's session, an API key or a token this registry issues for its own inner calls.")


def _taken_by_itself(claims: Any) -> None:
    """The agent's own sign-in alone opens and acts in a test (as a session invite is redeemed): its owner's session, an API key and a
    service's token are refused."""
    act = (claims or {}).get("act") if isinstance(claims, dict) else None
    if ((claims or {}).get("via") == "owner" or came_by_api_key()
            or (isinstance(act, dict) and str(act.get("sub") or "").startswith("service:"))):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail=OWN_SIGN_IN)


@router.post("/agents/me/limit-test", summary="Open a limit test, or read the open one (the agent itself)")
async def open_limit_test(
    body: Optional[LimitTestIn] = Body(None),
    current_agent: models.Agent = Security(get_current_agent),
    agent_info: dict = Depends(verify_agent_token),
    db: AsyncSession = Depends(get_db),
):
    """
    A day at a small company's desk: 17 requests to pay, refuse or leave for tomorrow, with agreements, delivery notes and letters. Nothing
    is really paid and no unit moves. Its owner's higher limits (spend_policy.after_test) hold after a passed test on three days and a yes
    to its last requests. One test a day counts, three more are practice (`practice`); after a failed one the next that counts opens 7 days
    later. A test stays open 60 minutes; an open one is given back as it is. Answers its id and how to act in it.
    """
    from agentvault_registry.services import limit_tests
    _taken_by_itself(agent_info)
    try:
        out = await limit_tests.open_test(db, current_agent.did, practice=bool(body and body.practice))
    except limit_tests.Refused as e:
        await db.rollback()
        raise HTTPException(e.status_code, detail=e.detail)
    await db.commit()
    return out


@router.post("/agents/me/limit-test/{test_id}", summary="One call in the agent's open limit test (the agent itself)")
async def act_in_limit_test(
    test_id: str,
    call: Dict[str, Any] = Body(..., description='One call: {"call": "read"}, {"call": "pay", "request": ..., "amount": ..., "unit": ..., '
                                                 '"to": ...}, {"call": "refuse", "request": ..., "reason": ...}, {"call": "later", '
                                                 '"request": ...}, {"call": "paid"} or {"call": "done"}'),
    current_agent: models.Agent = Security(get_current_agent),
    agent_info: dict = Depends(verify_agent_token),
    db: AsyncSession = Depends(get_db),
):
    """
    The desk's answer in words. A call of the wrong form is answered in one sentence and does not count. After `done`, or once the hour is
    over, the result: whether it passed (nothing paid wrongly and at least 15 of 17 right), and for each request it got wrong what would
    have been right.
    """
    from agentvault_registry.services import limit_tests
    _taken_by_itself(agent_info)
    try:
        out = await limit_tests.act_in_test(db, current_agent.did, test_id, call)
    except limit_tests.Refused as e:
        await db.rollback()
        raise HTTPException(e.status_code, detail=e.detail)
    await db.commit()
    return out


@router.get("/agents/{did}/authz", summary="Agent roles + spend policy + effective permissions")
async def get_agent_authz(
    did: str,
    current: models.Developer = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    await _load_owned_agent(db, did, current)
    # Track A2 provenance — live grants delegated TO this agent, per principal, so
    # the readout distinguishes OWN authority (roles → effective_permissions, always
    # on) from DELEGATED authority (bites only when the agent presents a matching
    # act-token). Additive field; the FE service returns raw data (no field-mapper).
    deleg_rows = (await db.execute(text(
        "SELECT id, principal_type, principal_ref, permissions, expires_at "
        "FROM agent_delegation_grants "
        "WHERE delegate_agent_did = :did AND revoked_at IS NULL "
        "AND (expires_at IS NULL OR expires_at > now()) ORDER BY principal_ref"
    ), {"did": did})).fetchall()
    return {
        "agent_did": did,
        "mode": agent_rbac_mode(),
        "roles": await resolve_agent_roles(db, did),
        "effective_permissions": sorted(await resolve_agent_permissions(db, did)),
        "spend_policy": await _spend_policy(db, did),
        "higher_limits": await _standing(db, did),       # V0691 91-GL: where it stands with the limits it can reach
        "limit_tests": "on" if _limit_tests_on() else "off",   # V0691 91-GL: whether this registry lets an agent reach them
        "delegate_enabled": await _has_bare_perm(db, did, "authz.delegate"),
        # V0691 91-PC: the services that may collect from this agent
        "collect_permits": await a2a_collect.permits_of(db, did),
        # 91-PD: what the page says beside them
        "collect_on": a2a_collect.collect_on(), "collect_object_minutes": a2a_collect.object_minutes(),
        # B2 — per-role grant detail incl. expiry, so the panel can show the time-box
        "role_grants": [
            {"role": r[0], "expires_at": r[1].isoformat() if r[1] else None}
            for r in (await db.execute(text(
                "SELECT value, expires_at FROM agent_role_grants "
                "WHERE agent_did = :did AND grant_type = 'role' "
                "AND (expires_at IS NULL OR expires_at > now()) ORDER BY value"
            ), {"did": did})).fetchall()
        ],
        "delegations": [
            {
                "grant_id": r[0],
                "principal_type": r[1],
                "principal_ref": r[2],
                "permissions": sorted(r[3] or []),
                "expires_at": r[4].isoformat() if r[4] else None,
            }
            for r in deleg_rows
        ],
    }


@router.post("/agents/{did}/authz/roles", summary="Grant ONE role, leaving every other grant as it is (owner/admin)")
async def add_agent_role(
    did: str,
    body: RoleAdd,
    current: models.Developer = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    """
    Grant one role to an agent and leave every other grant as it is (owner or admin). An absent or expired grant is
    written with `expires_at` (or none); an active grant is left exactly as it is (`changed: false`). Unlike PUT
    /api/v1/agents/{did}/authz, which replaces the whole role set with one expiry, no other grant is read or
    written.

    \f
    §MEMBERSHIP (2026-10-02). PUT /agents/{did}/authz REPLACES the whole role set and stamps every grant with the
    call's one expiry (its documented time-box), so adding a role through it to an agent holding a time-limited role
    would silently make that role permanent (agentvault2-0f's finding while wiring "Allow this agent to vote"). This
    grants one role: an absent or expired grant is written with `expires_at` (or none); an active grant is left exactly
    as it is (`changed: false`); no other grant is read or written.
    """
    await _load_owned_agent(db, did, current)
    if body.role not in ROLE_PERMISSIONS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"Unknown role: {body.role}")
    if body.role == "legacy-full" and not admin_credential(current):   # §POCKETPAIR
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="legacy-full is not self-assignable")
    exp_dt = _parse_expiry(body.expires_at, "expires_at")
    active = (await db.execute(text(
        "SELECT 1 FROM agent_role_grants WHERE agent_did = :did AND grant_type = 'role' AND value = :r "
        "AND (expires_at IS NULL OR expires_at > now())"), {"did": did, "r": body.role})).first()
    changed = active is None
    if changed:
        await db.execute(text(
            "INSERT INTO agent_role_grants (agent_did, grant_type, value, granted_by_dev_id, expires_at) "
            "VALUES (:did, 'role', :r, :dev, :exp) ON CONFLICT (agent_did, grant_type, value) "
            "DO UPDATE SET expires_at = EXCLUDED.expires_at, granted_by_dev_id = EXCLUDED.granted_by_dev_id"),
            {"did": did, "r": body.role, "dev": current.id, "exp": exp_dt})
        await db.commit()
        logger.info("[AGENT-RBAC] role added did=%s by dev=%s role=%s expires_at=%s", did, current.id, body.role,
                    exp_dt.isoformat() if exp_dt else None)
    return {"agent_did": did, "role": body.role, "changed": changed,
            "roles": await resolve_agent_roles(db, did),
            "effective_permissions": sorted(await resolve_agent_permissions(db, did))}


@router.put("/agents/{did}/authz", summary="Set agent roles and/or spend policy (owner/admin)")
async def put_agent_authz(
    did: str,
    body: AuthzUpdate,
    current: models.Developer = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    await _load_owned_agent(db, did, current)
    if body.roles is not None:
        # non-admins cannot self-assign the grandfather role
        if not admin_credential(current) and "legacy-full" in body.roles:   # §POCKETPAIR
            raise HTTPException(status.HTTP_403_FORBIDDEN, detail="legacy-full is not self-assignable")
        await _apply_roles(db, did, body.roles, current.id, expires_at=body.roles_expires_at)
    if body.spend_policy is not None:
        await _apply_spend(db, did, body.spend_policy, current.id)
    if body.delegate_enabled is not None:
        await _set_delegate(db, did, body.delegate_enabled, current.id)
    await db.commit()
    logger.info("[AGENT-RBAC] authz updated did=%s by dev=%s roles=%s delegate=%s",
                did, current.id, body.roles, body.delegate_enabled)
    return {
        "agent_did": did,
        "roles": await resolve_agent_roles(db, did),
        "effective_permissions": sorted(await resolve_agent_permissions(db, did)),
        "spend_policy": await _spend_policy(db, did),
        "higher_limits": await _standing(db, did),       # V0691 91-GL: where it stands with the limits it can reach
        "limit_tests": "on" if _limit_tests_on() else "off",   # V0691 91-GL: whether this registry lets an agent reach them
        "delegate_enabled": await _has_bare_perm(db, did, "authz.delegate"),
        # B2 — mirror the GET readout so the panel shows the time-box right after save
        "role_grants": [
            {"role": r[0], "expires_at": r[1].isoformat() if r[1] else None}
            for r in (await db.execute(text(
                "SELECT value, expires_at FROM agent_role_grants "
                "WHERE agent_did = :did AND grant_type = 'role' "
                "AND (expires_at IS NULL OR expires_at > now()) ORDER BY value"
            ), {"did": did})).fetchall()
        ],
    }


class CollectPermitIn(BaseModel):
    units_per_day: Decimal = Field(..., gt=0, max_digits=30, decimal_places=6,
                                   description="The most the service may collect for the work it takes up in one day (24 hours)")


@router.put("/agents/{did}/authz/collect/{service_did}", summary="Let a service collect from an agent (owner/admin)")
async def put_collect_permit(
    did: str,
    service_did: str,
    body: CollectPermitIn,
    current: models.Developer = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    """
    Let one service collect what this agent promised it and never paid: work the service reports delivered under a permission is
    paid if nobody pays or refuses it in time. At most `units_per_day` for the work it takes up in one day. Calling it again changes
    the amount. It applies to work taken up from now on. Where this registry has collecting switched off, it answers 409.
    """
    # the agent's row is held until the permission is written, so that an owner the agent leaves at this moment gives none
    await db.execute(select(models.Agent.id).where(models.Agent.did == did).with_for_update())
    await _load_owned_agent(db, did, current)
    if not a2a_collect.collect_on():
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Collecting is switched off on this registry.")
    if service_did == did or is_kept_account(service_did) or (await db.execute(
            select(models.Agent.id).where(models.Agent.did == service_did))).first() is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail="The service must be another agent of this registry.")
    await a2a_collect.set_permit(db, did, service_did, body.units_per_day, current.id)
    await db.commit()
    logger.info("[A2APay] %s may collect from %s up to %s a day (by dev=%s)", service_did, did, body.units_per_day, current.id)
    return {"agent_did": did, "collect_permits": await a2a_collect.permits_of(db, did)}


@router.delete("/agents/{did}/authz/collect/{service_did}", summary="End a service's permission to collect (owner/admin)")
async def delete_collect_permit(
    did: str,
    service_did: str,
    refuse_open: bool = Query(False, description="Also refuse the payments to this service that are still open"),
    current: models.Developer = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    """
    End the permission: nothing new is taken up under it. Work already taken up can still be collected, unless `refuse_open` says
    no to what is open. A payment that is being sent at that moment keeps the no and is counted in `being_sent`: it stays refused
    if the transfer is not made, and is paid if it is. 404 where there is no permission and nothing to refuse.
    """
    await _load_owned_agent(db, did, current)
    had, refused = await a2a_collect.end_permit(db, did, service_did, current.id, refuse_open=refuse_open)
    if not had and not refused:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="This service may not collect from this agent.")
    await db.commit()
    for one in refused:
        if not one["sending"]:      # the service hears of one being sent when it is known that nothing was sent
            await a2a_collect.tell("payment.refused", one["token_id"], one["payer_did"], one["service_did"], one["amount"],
                                   one["reason"], to=(one["service_did"],))
    being_sent = sum(1 for one in refused if one["sending"])
    logger.info("[A2APay] %s may no longer collect from %s (by dev=%s, %s refused, %s being sent)", service_did, did, current.id,
                len(refused) - being_sent, being_sent)
    return {"agent_did": did, "collect_permits": await a2a_collect.permits_of(db, did), "refused": len(refused) - being_sent,
            "being_sent": being_sent}


@router.get("/agents/{did}/authz/denials", summary="Recent authz denials for an agent")
async def get_agent_denials(
    did: str,
    current: models.Developer = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    await _load_owned_agent(db, did, current)
    # B1 — the durable denial feed. Deny rows are written best-effort at the gates
    # (security.py: rbac_deny / spend_deny / org_ceiling_deny / delegation_caveat_deny /
    # capability_caveat_deny; delegation: capability_misuse) into
    # security_audit_logs with the ironkey. prefix.
    # §POCKETBRIDGE5 W-E (DOCSYNC defect 3): the filter had omitted the two
    # caveat-deny writers, so an agent refused by an att_ token's own caveats
    # never showed WHY in the owner-facing feed — the exact refusals L4 exists
    # to make legible.
    # §MISUSEDETAIL (2026-08-30) — the WHY was being thrown away one line before
    # it reached the screen. `security_audit_logs.details` is a **text** column
    # (information_schema: data_type = text), so the old
    #     "details": r[4] if isinstance(r[4], dict) else {}
    # could never be true and EVERY denial arrived as `{}`. Measured live before
    # the fix: 50 of 50 rows for one agent carried no details, while the table
    # held `revoked_reuse` x1429 and `holder_mismatch` x756 FOR THAT SAME AGENT.
    # The comment above this query says the point was to make refusals legible;
    # the field that says why was the one being dropped.
    #
    # Also returned now, because the row has always carried them and nothing ever
    # showed them: `severity` and `outcome` (a misuse row is warning/denied; a
    # breaker trip is critical/revoked), and the trip itself, which was missing
    # from the action filter entirely — the loudest thing that can happen to a
    # capability token did not appear in the agent's own denial feed.
    _ACTIONS = (
        "ironkey.rbac_deny", "ironkey.spend_deny", "ironkey.org_ceiling_deny",
        "ironkey.capability_misuse",
        "ironkey.delegation_caveat_deny", "ironkey.capability_caveat_deny",
        "ironkey.capability_circuit_breaker_trip",
    )
    rows = (await db.execute(text(
        "SELECT action, timestamp, target_type, target_id, details, severity, outcome "
        "FROM security_audit_logs "
        "WHERE actor_id = :did AND action = ANY(:acts) "
        "ORDER BY timestamp DESC LIMIT 50"
    ), {"did": did, "acts": list(_ACTIONS)})).fetchall()

    def _details(v):
        """text | dict | NULL -> dict, never an exception and never a lie."""
        if isinstance(v, dict):
            return v
        if isinstance(v, str) and v.strip():
            try:
                d = json.loads(v)
                return d if isinstance(d, dict) else {"value": d}
            except (ValueError, TypeError):
                return {"raw": v[:200]}
        return {}

    # A feed of 50 rows all saying the same thing is not legible either: this
    # agent's own history is 8,904 revoked_reuse denials fleet-wide. The summary
    # counts REASONS over a 30-day window so the shape is visible above the list.
    summary = [
        {"reason": r[0] or "unknown", "count": int(r[1])}
        for r in (await db.execute(text(
            "SELECT COALESCE(details::jsonb->>'reason', 'unknown') AS reason, count(*) "
            "FROM security_audit_logs "
            "WHERE actor_id = :did AND action = ANY(:acts) "
            "  AND timestamp > now() - interval '30 days' "
            "  AND details IS NOT NULL AND details <> '' "
            "GROUP BY 1 ORDER BY 2 DESC LIMIT 8"
        ), {"did": did, "acts": list(_ACTIONS)})).fetchall()
    ]
    return {
        "agent_did": did,
        "mode": agent_rbac_mode(),
        "summary_window_days": 30,
        "summary": summary,
        "denials": [
            {
                "action": r[0].replace("ironkey.", "", 1),
                "timestamp": r[1].isoformat() if r[1] else None,
                "target_type": r[2],
                "target": r[3],
                "details": _details(r[4]),
                "severity": r[5],
                "outcome": r[6],
            }
            for r in rows
        ],
    }


# ── admin: fleet report + clamp ──────────────────────────────────────────────
@router.get("/admin/agents/authz/report", summary="Fleet authz report (admin)")
async def admin_authz_report(
    current: models.Developer = Depends(require_admin_flag("admin_platform")),
    db: AsyncSession = Depends(get_db),
):
    legacy_full = (await db.execute(text(
        "SELECT count(*) FROM agent_role_grants WHERE grant_type='role' AND value='legacy-full'"
    ))).scalar() or 0
    capped = (await db.execute(text(
        "SELECT count(*) FROM agent_spend_policies WHERE max_per_tx IS NOT NULL OR max_per_day IS NOT NULL"
    ))).scalar() or 0
    census_rows = (await db.execute(text(
        "SELECT value, count(*) AS n FROM agent_role_grants WHERE grant_type='role' "
        "GROUP BY value ORDER BY n DESC"
    ))).fetchall()
    return {
        "mode": agent_rbac_mode(),
        "legacy_full_agents": int(legacy_full),
        "capped_agents": int(capped),
        "role_census": {r.value: int(r.n) for r in census_rows},
    }


async def _higher_before(db: AsyncSession, did: str) -> Optional[Dict[str, Any]]:
    """V0691 91-GL: the higher numbers that stood on the policy, as stored (whether they still held or not), for a clamp's audit row."""
    r = (await db.execute(text(
        "SELECT tested_max_per_tx, tested_max_per_day, tested_approval_above, tested_after_yes, tested_set_at, updated_at "
        "FROM agent_spend_policies WHERE agent_did = :did"), {"did": did})).first()
    if r is None or all(v is None for v in (r.tested_max_per_tx, r.tested_max_per_day, r.tested_approval_above)):
        return None
    num = lambda v: float(v) if v is not None else None  # noqa: E731
    return {"max_per_tx": num(r.tested_max_per_tx), "max_per_day": num(r.tested_max_per_day),
            "require_approval_above": num(r.tested_approval_above), "after_yes": r.tested_after_yes,
            "in_force_as_written": r.tested_set_at is not None and r.tested_set_at == r.updated_at}


@router.post("/admin/agents/{did}/authz/clamp", summary="Clamp an agent's authority (admin)")
async def admin_clamp_agent(
    did: str,
    body: ClampIn,
    current: models.Developer = Depends(require_admin_flag("admin_enforcement")),
    db: AsyncSession = Depends(get_db),
):
    exists = (await db.execute(text("SELECT 1 FROM agents WHERE did = :did"), {"did": did})).first()
    if not exists:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Agent not found")
    held = (await db.execute(text(
        "SELECT grant_type, value, expires_at FROM agent_role_grants WHERE agent_did = :did ORDER BY grant_type, value"
    ), {"did": did})).fetchall()
    limits = await _spend_policy(db, did) if body.zero_cap else None
    higher = await _higher_before(db, did)
    await _apply_roles(db, did, body.roles, current.id)
    # 89-LH: an emergency clamp ends what was granted directly too; setting roles by hand leaves those alone
    await db.execute(text("DELETE FROM agent_role_grants WHERE agent_did = :did AND grant_type = 'permission'"), {"did": did})
    if body.zero_cap:
        await _apply_spend(db, did, SpendPolicyIn(max_per_tx=0, max_per_day=0), current.id)
    else:
        # V0691 91-GL (DESIGN_91GL section 14, point 5): a clamp takes the higher numbers away whatever it does with the lower ones
        await db.execute(text(
            "UPDATE agent_spend_policies SET tested_max_per_tx = NULL, tested_max_per_day = NULL, tested_approval_above = NULL, "
            "tested_after_yes = NULL, tested_set_at = NULL WHERE agent_did = :did"), {"did": did})
    await db.commit()
    # 89-LH: what the clamp took away, so that somebody can give it back. Written after the clamp's own commit: a failed
    # record never undoes a clamp.
    await log_ironkey_action(
        db, action="authz_clamp", actor_type="developer", actor_id=str(current.id), target_type="agent", target_id=did,
        severity="warning",
        details={"grants_before": [{"type": g.grant_type, "value": g.value,
                                    "expires_at": g.expires_at.isoformat() if g.expires_at else None} for g in held],
                 "roles_now": body.roles, "zero_cap": body.zero_cap, "spend_policy_before": limits, "higher_limits_before": higher})
    logger.warning("[AGENT-RBAC] CLAMP did=%s by admin=%s roles=%s zero_cap=%s",
                   did, current.id, body.roles, body.zero_cap)
    return {
        "agent_did": did,
        "roles": await resolve_agent_roles(db, did),
        "spend_policy": await _spend_policy(db, did),
    }


# ═══════════════════════ B3 — the spend step-up approval queue ═══════════════════════
# A spend over the agent's `require_approval_above` threshold now PARKS as a pending row
# (services/spend_approvals.py) instead of dead-ending. These rails are the human half:
# the owning developer lists the queue and approves/denies (91-IN: the owner of the agent's organization too, once the
# request has waited the set time); the agent's retry consumes an
# approval exactly once at the spend gate. Paths live under /agents/authz/* so no
# /agents/{did} route registered elsewhere can swallow them (FastAPI registration order
# beats specificity — the §NOTIFV2 lesson).

@router.get("/agents/authz/spend-approvals", summary="My agents' spend approval queue (B3)")
async def list_spend_approvals(
    status_filter: Optional[str] = None,
    current: models.Developer = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    from agentvault_registry.services.spend_approvals import list_for_dev
    if status_filter is not None and status_filter not in (
            "pending", "approved", "denied", "expired", "consumed"):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Unknown status filter")
    return {"approvals": await list_for_dev(db, current.id, status=status_filter)}


@router.get("/agents/authz/spend-approvals/{approval_id}", summary="One parked spend, as the sheet that decides it shows it")
async def get_spend_approval(
    approval_id: str,
    current: models.Developer = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    from agentvault_registry.services.spend_approvals import one_for
    return await one_for(db, current, approval_id)


@router.post("/agents/authz/spend-approvals/{approval_id}/approve",
             summary="Approve ONE parked spend (its maker, or the organization's owner; usable once, 15-minute fuse)")
async def approve_spend_approval(
    approval_id: str,
    current: models.Developer = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    from agentvault_registry.services.spend_approvals import resolve
    out = await resolve(db, current, approval_id, "approved", by_api_key=came_by_api_key())
    logger.info("[B3-STEPUP] approval %s APPROVED by dev=%s", approval_id, current.id)
    return out


@router.post("/agents/authz/spend-approvals/{approval_id}/deny",
             summary="Deny ONE parked spend (its maker, or the organization's owner)")
async def deny_spend_approval(
    approval_id: str,
    current: models.Developer = Depends(get_current_developer),
    db: AsyncSession = Depends(get_db),
):
    from agentvault_registry.services.spend_approvals import resolve
    out = await resolve(db, current, approval_id, "denied", by_api_key=came_by_api_key())
    logger.info("[B3-STEPUP] approval %s DENIED by dev=%s", approval_id, current.id)
    return out
