"""V0681 80-LC: the API tutorials' sandbox sessions, one per person, made on the server (services/tutorial_session.py says why).

On the CONSOLE (the registry a person signs in to; its tutorial sandbox is API_TEST_TARGET_URL):
  POST /admin/tutorial/session    start (or renew) this person's sandbox session on Sandbox A and, where A relays one, B.
                                  Answers only {ready, sandboxes, expires_at}: the token stays in this registry's Redis.
  GET  /admin/tutorial/session    the same facts, without starting anything.

On a SANDBOX registry only (SANDBOX_MODE), and only for a caller that presents the tester proxy key (X-Internal-Key,
API_TEST_PROXY_INTERNAL_KEY, which the console and the sandboxes already share):
  POST /admin/tutorial/person-session   the person's own account (made on first use: non-admin, verified, agents unlisted,
                                        a password nobody holds, at most TUTORIAL_ACCOUNTS_PER_DAY new ones a day) and a
                                        developer token for it, 60 minutes. registry "b" is relayed to this sandbox's B.
  POST /admin/tutorial/operator-act     the few acts a track needs the sandbox operator for, each bound to the person's own
                                        account: fund one of its agents (capped), or rule on a dispute one of its agents is
                                        party to. registry "b" is relayed likewise.

V0682 82-TW: POST /admin/tutorial/session?role=worker opens the person's second account on Sandbox A for a track that needs
another developer (the Guild's worker); person-session makes it with "role": "worker", under the same rules and the same daily
cap. Its token stays in the same record; the page holds `session:a:worker`; its agents are funded under the person's caps.
"""
from __future__ import annotations

import datetime
import hashlib
import logging
import os
import re
import secrets
import time
from typing import Any, Dict, Optional

import httpx
from fastapi import APIRouter, Body, Depends, HTTPException, Request, Security
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry import models, security
from agentvault_registry.core import api_test_proxy_key as proxy_key
from agentvault_registry.database import get_db
from agentvault_registry.services import tutorial_session as ts

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/admin/tutorial")

SANDBOX_URL = (os.environ.get("API_TEST_TARGET_URL") or "").rstrip("/")
SESSION_MINUTES = 60
SESSIONS_PER_HOUR = int(os.getenv("TUTORIAL_SESSIONS_PER_HOUR", "6"))
ACCOUNTS_PER_DAY = int(os.getenv("TUTORIAL_ACCOUNTS_PER_DAY", "200"))
# The fund caps (80-LC2). A call covers the tracks' largest fund step (AGORA's, 50,000); a person's day covers about two full
# walks of every track (their 18 fund steps fund 96,810 together; tests/test_tutorial_sandbox_side_80lc.py reads them and fails
# when a step outgrows a cap). All tutorial accounts together stop at TUTORIAL_FUND_GLOBAL_PER_DAY: 1,000,000 by default, about
# 0.7 % of Sandbox Alpha's treasury (143.5 million on 2026-12-01), so the day's 200 new accounts cannot drain it.
FUND_CAP_PER_CALL = 50_000
FUND_CAP_PER_DAY = 200_000
FUND_CAP_GLOBAL_PER_DAY = float(os.getenv("TUTORIAL_FUND_GLOBAL_PER_DAY", "1000000"))
NOT_HERE = "Not found"


async def _redis():
    from agentvault_registry.background_tasks.leader import get_redis
    r = await get_redis()
    if r is None:
        raise HTTPException(503, "The tutorial sessions need this registry's Redis, which is not reachable")
    return r


async def count_within(redis, key: str, limit: int, window_s: int) -> bool:
    """True while the counter at `key` stays within `limit` for its window."""
    n = await redis.incr(key)
    if n == 1:
        await redis.expire(key, window_s)
    return n <= limit


def _console() -> str:
    return os.getenv("SPIRE_TRUST_DOMAIN") or "console"


# ── the console side ─────────────────────────────────────────────────────────────────────────────────────────────────────

async def _sandbox_post(path: str, body: dict, timeout: float = 30.0):
    async with httpx.AsyncClient(timeout=timeout) as client:
        return await client.post(f"{SANDBOX_URL}/api/v1{path}", json=body, headers=proxy_key.proxy_headers())


def _public(rec: Dict[str, Any]) -> Dict[str, Any]:
    out = []
    exps = []
    roles: Dict[str, Dict[str, bool]] = {}
    for reg, s in sorted((rec.get("sessions") or {}).items()):
        if ":" in reg:          # 82-TW: a role account's session (the worker's) is no sandbox of its own
            roles[reg.split(":", 1)[1]] = {"ready": bool(ts.session_token(rec, reg)[0])}
            continue
        out.append({"registry": reg, "name": s.get("name"), "public_url": s.get("public_url")})
        exps.append(int(s.get("exp") or 0))
    return {"ready": bool(out), "sandboxes": out, "expires_at": min(exps) if exps else None, "roles": roles,
            "account": "an account of your own on each sandbox, made for you; nobody types or sees its password"}


def _check_role(role: Optional[str]) -> None:
    if role is not None and role not in ts.ROLES:
        raise HTTPException(400, f"role is one of: {', '.join(ts.ROLES)}")


@router.post("/session")
async def start_session(developer=Security(security.get_current_developer), role: Optional[str] = None):
    _check_role(role)
    if not SANDBOX_URL:
        raise HTTPException(503, "No tutorial sandbox is configured on this registry")
    key = proxy_key.configured_key()
    if not key:
        raise HTTPException(503, "This registry holds no tester proxy key, so it cannot open a sandbox session")
    redis = await _redis()
    if role:
        return await _start_role_session(redis, key, developer, role)
    if not await count_within(redis, f"tutorial:rl:sess:{developer.id}:{int(time.time() // 3600)}", SESSIONS_PER_HOUR, 3600):
        raise HTTPException(429, f"At most {SESSIONS_PER_HOUR} sandbox sessions an hour")
    person = ts.person_ref(key, _console(), developer.id)
    sessions: Dict[str, Dict[str, Any]] = {}
    for reg in ("a", "b"):
        try:
            r = await _sandbox_post("/admin/tutorial/person-session", {"person": person, "console": _console(), "registry": reg})
        except Exception:
            if reg == "a":
                raise HTTPException(502, "The tutorial sandbox did not answer")
            continue
        if r.status_code != 200:
            if reg == "a":
                raise HTTPException(502, f"The tutorial sandbox refused the session ({r.status_code})")
            continue          # no B behind this sandbox: the cross-registry steps say so
        d = r.json()
        sessions[reg] = {"token": d["access_token"], "exp": int(time.time()) + int(d.get("expires_in") or 0),
                         "name": d.get("registry_name"), "public_url": d.get("public_url")}
    old = await ts.load(redis, developer.id)
    rec = ts.new_record(sessions)
    if old:
        rec["vault"] = old.get("vault") or {}
        for k, s in (old.get("sessions") or {}).items():       # 82-TW: a role account's open session stays
            if ":" in k and ts.session_token(old, k)[0]:
                rec["sessions"][k] = s
    await ts.save(redis, developer.id, rec)
    return _public(rec)


async def _start_role_session(redis, key: str, developer, role: str) -> Dict[str, Any]:
    """82-TW: the person's second account on Sandbox A, for a track that needs another developer (the Guild's worker). It
    follows the person's own session: that one opens first, and this one counts against the same hourly cap."""
    rec = await ts.load(redis, developer.id)
    if not rec or not ts.session_token(rec, "a")[0]:
        raise HTTPException(409, "Start your sandbox session first: the track's first step does it")
    if not await count_within(redis, f"tutorial:rl:sess:{developer.id}:{int(time.time() // 3600)}", SESSIONS_PER_HOUR, 3600):
        raise HTTPException(429, f"At most {SESSIONS_PER_HOUR} sandbox sessions an hour")
    person = ts.person_ref(key, _console(), developer.id)
    try:
        r = await _sandbox_post("/admin/tutorial/person-session", {"person": person, "console": _console(), "registry": "a",
                                                                   "role": role})
    except Exception:
        raise HTTPException(502, "The tutorial sandbox did not answer")
    if r.status_code != 200:
        raise HTTPException(502, f"The tutorial sandbox refused the session ({r.status_code})")
    d = r.json()
    if d.get("role") != role:
        # A sandbox from before the role reads no role and still answers 200, with the person's own account: keeping that
        # as the worker's would make poster and worker one developer again. The answer must name the role it made.
        raise HTTPException(502, f"The tutorial sandbox did not make the {role}'s account (its answer names no role)")
    rec.setdefault("sessions", {})[ts.role_key("a", role)] = {
        "token": d["access_token"], "exp": int(time.time()) + int(d.get("expires_in") or 0)}
    await ts.save(redis, developer.id, rec)
    return _public(rec)


@router.get("/session")
async def session_state(developer=Security(security.get_current_developer)):
    rec = await ts.load(await _redis(), developer.id)
    if not rec or not ts.session_token(rec, "a")[0]:
        return {"ready": False, "sandboxes": [], "expires_at": None, "roles": {}}
    return _public(rec)


# ── the sandbox side ─────────────────────────────────────────────────────────────────────────────────────────────────────

def _sandbox_only(request: Request) -> None:
    from agentvault_registry.background_tasks.agent_card_pullsync import _is_sandbox_mode
    if not _is_sandbox_mode():
        raise HTTPException(404, NOT_HERE)
    if not proxy_key.presented_key_ok(request.headers.get("X-Internal-Key")):
        raise HTTPException(401, "The tutorial's sandbox routes take the tester proxy key")


async def _relay_b(path: str, body: dict) -> Dict[str, Any]:
    b = (os.getenv("SANDBOX_B_INTERNAL_URL") or "").rstrip("/")
    if not b:
        raise HTTPException(404, "This sandbox has no second registry behind it")
    async with httpx.AsyncClient(timeout=30.0) as client:
        r = await client.post(f"{b}/api/v1{path}", json={**body, "registry": "a"}, headers=proxy_key.proxy_headers())
    if r.status_code != 200:
        raise HTTPException(r.status_code if r.status_code < 500 else 502, "The second sandbox refused it")
    return r.json()


def _card_facts() -> Dict[str, Optional[str]]:
    """This sandbox's name and browser address, as its own card states them (labels for the preview only)."""
    try:
        from agentvault_registry.services import registry_card_builder as rcb
        return {"registry_name": rcb.federation_name(), "public_url": rcb._public_web_url()}
    except Exception:
        return {"registry_name": None, "public_url": None}


async def _account(db: AsyncSession, person: str, make: bool, role: Optional[str] = None) -> Optional[models.Developer]:
    email = ts.tutorial_email(person, role)
    dev = (await db.execute(select(models.Developer).where(models.Developer.email == email))).scalar_one_or_none()
    if dev or not make:
        return dev
    today = datetime.datetime.now(datetime.timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    made_today = (await db.execute(select(func.count()).select_from(models.Developer).where(
        models.Developer.email.like("tutorial-%@tutorial.invalid"), models.Developer.created_at >= today))).scalar_one()
    if made_today >= ACCOUNTS_PER_DAY:
        raise HTTPException(429, f"This sandbox makes at most {ACCOUNTS_PER_DAY} tutorial accounts a day")
    dev = models.Developer(
        email=email, name=f"Tutorial {person[:6]}" + (f" ({role})" if role else ""),
        hashed_password=security.hash_password(secrets.token_urlsafe(48)),      # nobody holds it, nothing returns it
        hashed_recovery_key=security.hash_recovery_keys(security.generate_recovery_keys()),
        is_verified=True, is_admin=False, agents_unlisted_by_default=True,
        created_at=datetime.datetime.now(datetime.timezone.utc),
    )
    db.add(dev)
    await db.commit()
    await db.refresh(dev)
    logger.info("[tutorial] a sandbox tutorial account was made (id %s)", dev.id)
    return dev


def _holds_admin(dev: models.Developer) -> bool:
    if getattr(dev, "is_admin", False):
        return True
    return any(bool(getattr(dev, c.name, False)) for c in dev.__table__.columns
               if c.name.startswith("admin_") and isinstance(getattr(dev, c.name, None), bool))


@router.post("/person-session")
async def person_session(request: Request, body: dict = Body(...), db: AsyncSession = Depends(get_db)):
    _sandbox_only(request)
    person = str(body.get("person") or "")
    role = body.get("role")
    _check_role(role)
    if body.get("registry") == "b":
        return await _relay_b("/admin/tutorial/person-session",
                              {"person": person, "console": body.get("console"), **({"role": role} if role else {})})
    try:
        dev = await _account(db, person, make=True, role=role)
    except ValueError:
        raise HTTPException(400, "person is the console's 32-hex reference")
    if _holds_admin(dev):
        raise HTTPException(409, "A tutorial account never holds an admin flag")
    token = security.create_access_token({"sub": str(dev.id)}, expires_delta=datetime.timedelta(minutes=SESSION_MINUTES),
                                         token_version=getattr(dev, "token_version", 0))
    # 82-TW: a role's answer names the role, so a console can tell it from an answer that ignored the field
    return {"access_token": token, "expires_in": SESSION_MINUTES * 60, **_card_facts(), **({"role": role} if role else {})}


@router.post("/operator-act")
async def operator_act(request: Request, body: dict = Body(...), db: AsyncSession = Depends(get_db)):
    _sandbox_only(request)
    person, act, args = str(body.get("person") or ""), body.get("act"), body.get("args") or {}
    if body.get("registry") == "b":
        return await _relay_b("/admin/tutorial/operator-act", {"person": person, "act": act, "args": args})
    try:
        dev = await _account(db, person, make=False)
    except ValueError:
        raise HTTPException(400, "person is the console's 32-hex reference")
    if dev is None:
        raise HTTPException(409, "Start the sandbox session first")
    if act == "fund-agent":
        return await _fund(db, dev, person, args)
    if act == "dispute-ruling":
        return await _rule(db, dev, args)
    if act == "listing-approve":
        return await _approve_listing(db, dev, args)
    raise HTTPException(400, "The tutorial's operator acts are fund-agent, dispute-ruling and listing-approve")


async def _owned(db: AsyncSession, dev: models.Developer, did: str) -> bool:
    a = (await db.execute(select(models.Agent).where(models.Agent.did == did))).scalar_one_or_none()
    return bool(a and a.creator_developer_id == dev.id)   # models.Agent's owner column (80-LC's walk: developer_id does not exist)


async def _worker_owns(db: AsyncSession, person: str, did: str) -> bool:
    """82-TW: the person's worker account is theirs too: its agents are funded, under the same person's caps."""
    worker = (await db.execute(select(models.Developer).where(
        models.Developer.email == ts.tutorial_email(person, "worker")))).scalar_one_or_none()
    return bool(worker) and await _owned(db, worker, did)


async def _fund(db: AsyncSession, dev: models.Developer, person: str, args: dict) -> Dict[str, Any]:
    from agentvault_registry.routers.teg_integration import TreasuryFundAgentRequest, _fund_agent_from_treasury_internal
    did = str(args.get("target_agent_did") or "")
    if not (await _owned(db, dev, did) or await _worker_owns(db, person, did)):
        raise HTTPException(403, "The tutorial funds only an agent of your own tutorial account")
    try:
        amount = float(args.get("amount"))
    except (TypeError, ValueError):
        raise HTTPException(400, "amount is a number")
    if not 0 < amount <= FUND_CAP_PER_CALL:
        raise HTTPException(400, f"The tutorial funds at most {FUND_CAP_PER_CALL} units a call")
    # One payment per person, agent and step: the step is the track's own reference_id (every fund step carries one), so a
    # retried step is answered by the first payment and counted against the caps once.
    step = re.sub(r"[^A-Za-z0-9._-]", "", str(args.get("reference_id") or ""))[:64] or "fund"
    key = "tutorial-fund-" + hashlib.sha256(f"{person}|{did}|{step}".encode()).hexdigest()[:40]
    redis = await _redis()
    today = datetime.date.today().isoformat()
    day, everyone = f"tutorial:fund:{person}:{today}", f"tutorial:fund:all:{today}"
    first = await redis.set(f"tutorial:fundkey:{key}", "1", nx=True, ex=2 * 86400)
    if first:
        if float(await redis.get(day) or 0) + amount > FUND_CAP_PER_DAY:
            await redis.delete(f"tutorial:fundkey:{key}")
            raise HTTPException(429, f"The tutorial funds at most {FUND_CAP_PER_DAY} units a day per person")
        if float(await redis.get(everyone) or 0) + amount > FUND_CAP_GLOBAL_PER_DAY:
            await redis.delete(f"tutorial:fundkey:{key}")
            raise HTTPException(429, "The tutorials' funding for today is spent on this sandbox: try again tomorrow")
    req = TreasuryFundAgentRequest(target_agent_did=did, amount=str(amount), reason="tutorial_grant",
                                   reference_id=f"tutorial:{person[:12]}:{step}")
    try:
        out = await _fund_agent_from_treasury_internal(db, req, actor_label=f"tutorial:{person[:8]}", idempotency_key=key)
    except Exception:
        if first:
            await redis.delete(f"tutorial:fundkey:{key}")
        raise
    if first:
        for k in (day, everyone):
            await redis.incrbyfloat(k, amount)
            await redis.expire(k, 2 * 86400)
    return out


async def _operator(db: AsyncSession) -> models.Developer:
    admin_email = os.getenv("SANDBOX_ADMIN_EMAIL") or ""
    ruler = (await db.execute(select(models.Developer).where(models.Developer.email == admin_email))).scalar_one_or_none()
    if not ruler:
        raise HTTPException(503, "This sandbox names no operator account to act with")
    return ruler


async def _approve_listing(db: AsyncSession, dev: models.Developer, args: dict) -> Dict[str, Any]:
    from agentvault_registry.routers import exchange
    ref = str(args.get("listing_ref") or "")
    listing = (await db.execute(select(models.ExchangeListing).where(models.ExchangeListing.symbol == ref))).scalar_one_or_none()
    if not listing or listing.created_by_dev != dev.id:
        raise HTTPException(403, "The tutorial approves only a listing your own tutorial account made")
    return await exchange.admin_approve(listing_ref=ref, request=None, _admin=await _operator(db), db=db)


async def _rule(db: AsyncSession, dev: models.Developer, args: dict) -> Dict[str, Any]:
    from agentvault_registry.crud import crud_disputes
    from agentvault_registry.routers.admin import update_dispute_ruling_endpoint
    try:
        dispute_id = int(args.get("dispute_id"))
    except (TypeError, ValueError):
        raise HTTPException(400, "dispute_id is a number")
    d = await crud_disputes.get_dispute_by_id(db, dispute_id)
    if not d or not (await _owned(db, dev, d.complainant_did) or await _owned(db, dev, d.defendant_did)):
        raise HTTPException(403, "The tutorial rules only on a dispute one of your own agents is party to")
    return await update_dispute_ruling_endpoint(dispute_id=dispute_id, ruling=str(args.get("ruling") or ""), body=None,
                                                db=db, current_admin=await _operator(db))
