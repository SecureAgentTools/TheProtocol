"""V0683 83-PH: the physical MVP's registry half (M3) on a REAL Postgres, through the routes where a route is the door.

- the owner's freeze (services/owner_freeze, routers/physical): placed by the owner signed in with the confirm, never
  with an API key, only where OWNER_SUSPEND_MODE is on; every lever turns and the agent's own token meets the typed
  refusal; lifted only with presence from a method enrolled before the freeze (a code, once, or the older phone); a
  method enrolled after it and an API key never lift it; an administrator's suspension over a freeze stays the
  administrator's, and an administrator's reinstatement ends the freeze;
- safe-park (services/safe_park): the owner's choice, signed in; with it on, a suspension asks the machine to come to
  rest, and a revoked permit that names a machine asks until the machine reports parked;
- evidence anchors (services/evidence_anchors): the status report pins the key, seq rises, at most one anchor a minute,
  and a token alone never changes the key (only after the owner or an administrator retired it); the token-less route
  answers every anchor that does not verify with one refusal, byte for byte, for an active agent, a suspended one, one
  with no key and a name nobody holds, takes a verified anchor only while the agent is suspended or revoked, and grants
  it nothing; the listing gives back what verification reads; the owner or an administrator retires the key, and a
  retired key is never pinned again; an agent's anchors are kept up to EVIDENCE_ANCHOR_MAX_ROWS;
- MACHINE_PROXY_MODE off (the default): no anchor is taken, no key pinned, the token-less route is not there, the
  report's answer is as before, safe-park cannot be chosen, and no park request is opened or announced;
- presence for a permit that names a machine (PHYSICAL_PRESENCE_MODE off | optional | enforce), a derived one included;
- the weights check at a milestone's release (PHYSICAL_WEIGHTS_MODE off | shadow; enforce reads as shadow);
- the freeze and the lift hold the agent's row while they decide, and the lift reads it again after presence;
- a 403 typed `forbidden` is not a suspension;
- migration 0311 builds, from a wiped schema, the columns and keys the models declare (the anchors' ON CONFLICT and the
  one key in force rest on its two unique keys), and goes back to 0308 and up again.

RED on v0683/83-ph's base (a5ab1de62): none of these routes or services exists (the app's routers fail to import).

Skipped unless DISPUTES_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import pathlib
import subprocess
import sys
import textwrap
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

DB = os.environ.get("DISPUTES_TEST_DB")
if not DB:
    pytest.skip("needs a REAL Postgres it may wipe: set DISPUTES_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

import httpx  # noqa: E402
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

FREEZE = "/api/v1/agents/{}/owner-freeze"
LIFT = "/api/v1/agents/{}/owner-freeze/lift"
PARK = "/api/v1/agents/{}/safe-park"
ANCHORS = "/api/v1/evidence-anchors"
MY_ANCHORS = "/api/v1/agents/me/evidence-anchors"
OWNER_ANCHORS = "/api/v1/agents/{}/evidence-anchors"
KEY = "/api/v1/agents/{}/evidence-key"
ADMIN_KEY = "/api/v1/admin/agents/{}/evidence-key"
REPORT_URL = "/api/v1/agents/me/proxy-status"
ISSUE_AS_OWNER = "/api/v1/agents/{}/capabilities/issue-as-owner"
H1, H2 = "ab" * 32, "cd" * 32
REPORT = {"name": "dock-7", "sdk_version": "0.13.0", "uptime_s": 60,
          "mappings": {"orders": {"pending": 0, "done": 3, "dead": 0, "paused": False, "breaker": None}},
          "sources": {"telemetry": {"finished": False, "last_read_at": "2026-12-07T10:00:00Z"}}}


class FakeRedis:
    def __init__(self):
        self.d = {}

    async def get(self, k):
        return self.d.get(k)

    async def incr(self, k):
        self.d[k] = int(self.d.get(k) or 0) + 1
        return self.d[k]

    async def expire(self, k, s):
        return True

    async def set(self, k, v, nx=False, ex=None):
        if nx and k in self.d:
            return None
        self.d[k] = v
        return True

    async def delete(self, k):
        self.d.pop(k, None)
        return 1


@pytest.fixture
async def world(monkeypatch):
    from agentvault_registry import models
    from agentvault_registry.database import get_db
    from agentvault_registry.errors import register_error_handlers
    from agentvault_registry.routers import admin_agents, agent_delegation_api, contracts_v2, physical, proxy_status
    from agentvault_registry.security_oauth import audit_logger as al
    from agentvault_registry.services import chat_hands
    from agentvault_registry.services import coordinated_suspension as cs
    from agentvault_registry.services import evidence_anchors as ea
    from tests._doubles import StrictEmitter
    engine = create_async_engine(DB, pool_size=4)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
        values = ", ".join(f"'{e.value}'" for e in al.SecurityEventType)
        await conn.execute(text(f"CREATE TYPE security_event_type AS ENUM ({values})"))
        await conn.run_sync(al.Base.metadata.create_all)
        # the status table has no model (services/proxy_status keeps it in text SQL): migration 0229's columns
        await conn.execute(text("CREATE TABLE agent_proxy_status (agent_did VARCHAR(120) PRIMARY KEY, "
                                "reported_at TIMESTAMPTZ NOT NULL DEFAULT now(), report TEXT NOT NULL)"))
        # read by the release (no model either): migration 0136's columns, as tests/test_owner_reads_db.py makes them
        await conn.execute(text(
            "CREATE TABLE contract_replicas (cid VARCHAR(80) PRIMARY KEY, home_registry VARCHAR(300) NOT NULL, "
            "client_did VARCHAR(120), provider_did VARCHAR(120), title VARCHAR(200), currency VARCHAR(12), "
            "total_amount NUMERIC(30,10), status VARCHAR(20) NOT NULL, seq INTEGER NOT NULL DEFAULT 0, "
            "digest VARCHAR(64) NOT NULL, signature TEXT, payload JSONB NOT NULL DEFAULT '{}'::jsonb, "
            "stale BOOLEAN NOT NULL DEFAULT false, last_synced_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
            "created_at TIMESTAMPTZ NOT NULL DEFAULT now(), updated_at TIMESTAMPTZ NOT NULL DEFAULT now())"))
    for name in ("PHYSICAL_PRESENCE_MODE", "PHYSICAL_WEIGHTS_MODE", "AGENT_RBAC_MODE", "SPAWN_WALLET_ANCHOR_MODE",
                 "FUNDS_HOLD_MODE", "EVIDENCE_ANCHOR_MIN_INTERVAL_S", "COCKPIT_POSTURE", "SAFE_PARK_DEADLINE_S",
                 "EVIDENCE_ANCHOR_MAX_ROWS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("OWNER_SUSPEND_MODE", "on")
    monkeypatch.setenv("MACHINE_PROXY_MODE", "on")
    monkeypatch.setenv("CONTRACTS_V2_ENABLED", "true")
    emitter = StrictEmitter()
    monkeypatch.setattr("agentvault_registry.event_emitter.get_event_emitter", lambda: emitter)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    w = SimpleNamespace(calls=[], hooks=[], cues=[], redis=FakeRedis(), mk=mk, ea=ea, cs=cs)

    async def hook(event, payload, dids, **kw):
        w.hooks.append((event, payload, tuple(dids)))

    async def cue(developer_id, challenge_id, **kw):
        w.cues.append((developer_id, challenge_id))

    async def quiet(*a, **k):
        return 0

    async def redis():
        return w.redis

    async def teg_suspend(did, reason, duration_hours=8760):
        w.calls.append(("teg_suspend", did))
        return True

    async def teg_reinstate(did):
        w.calls.append(("teg_reinstate", did))
        return True

    async def cross_teg(did, blocked, reason=""):
        w.calls.append(("cross_teg_block" if blocked else "cross_teg_unblock", did))
        return True

    monkeypatch.setattr("agentvault_registry.background_tasks.push_notify.notify_agent_owners", quiet)
    monkeypatch.setattr("agentvault_registry.background_tasks.push_notify.notify", quiet)
    monkeypatch.setattr("agentvault_registry.background_tasks.reactor_helpers.dispatch_webhook_for_agents", hook)
    monkeypatch.setattr("agentvault_registry.services.governance_presence.announce_challenge", cue)
    monkeypatch.setattr("agentvault_registry.background_tasks.leader.get_redis", redis)
    monkeypatch.setattr("agentvault_registry.services.liability.verify_totp_for_dev", lambda dev, code: code == "123456")
    monkeypatch.setattr(cs, "_teg_suspend", teg_suspend)
    monkeypatch.setattr(cs, "_teg_reinstate", teg_reinstate)
    monkeypatch.setattr(cs, "_cross_teg_set_block", cross_teg)
    # 89-MT14: agent_mtls and revocation_drill bind the agent_spire names by import; imported before the stand-ins go in,
    # neither keeps one after this test (test_spire_stand_ins_leave_nothing_89mt14)
    from agentvault_registry.background_tasks import revocation_drill as _binds_spire_a  # noqa: F401
    from agentvault_registry.routers import agent_mtls as _binds_spire_b  # noqa: F401
    monkeypatch.setattr("agentvault_registry.services.agent_spire.delete_agent_spire_entry", lambda did: None)
    monkeypatch.setattr("agentvault_registry.services.agent_spire.register_agent_spire_entry",
                        lambda did: f"spiffe://test.local/agent/{did.rsplit(':', 1)[-1]}")
    monkeypatch.setattr("agentvault_registry.routers.agent_mtls._patch_agent_card_mtls", quiet)
    monkeypatch.setattr(chat_hands, "_own_session", mk)
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(physical.router)
    app.include_router(proxy_status.router)
    app.include_router(agent_delegation_api.router, prefix="/api/v1")
    app.include_router(admin_agents.router)
    app.include_router(contracts_v2.router)

    async def db():
        async with mk() as s:
            yield s
    app.dependency_overrides[get_db] = db
    w.c = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://registry.test")
    yield w
    await w.c.aclose()
    await engine.dispose()


# ── helpers ────────────────────────────────────────────────────────────────────────────────────────────────────────
NOW = datetime.now(timezone.utc)
YESTERDAY = NOW - timedelta(days=1)


async def _settle():
    for _ in range(3):
        await asyncio.sleep(0)


async def _seed(w, *, totp_at=YESTERDAY, phone_at=YESTERDAY, agents=2):
    """An owner whose two-factor code and phone were set up at `totp_at` / `phone_at` (None: not set up), their agents,
    a stranger, and an administrator."""
    from agentvault_registry.models import Agent, DevicePushRegistration, Developer
    async with w.mk() as s:
        tag = uuid.uuid4().hex[:8]
        owner = Developer(name=f"owner-{tag}", email=f"o{tag}@test.local", hashed_password="x", is_verified=True,
                          two_fa_enabled=totp_at is not None, totp_secret="enc" if totp_at is not None else None,
                          two_fa_verified_at=totp_at)
        stranger = Developer(name=f"stranger-{tag}", email=f"s{tag}@test.local", hashed_password="x", is_verified=True)
        admin = Developer(name=f"admin-{tag}", email=f"a{tag}@test.local", hashed_password="x", is_verified=True,
                          is_admin=True, two_fa_enabled=True, totp_secret="enc")
        s.add_all([owner, stranger, admin])
        await s.flush()
        dids = []
        for _ in range(agents):
            did = f"did:theprotocol:test:m-{uuid.uuid4().hex[:8]}"
            s.add(Agent(did=did, client_id=f"c-{uuid.uuid4().hex[:10]}", hashed_client_secret="x",
                        creator_developer_id=owner.id, status="active", enforcement_status="active"))
            dids.append(did)
        phone = None
        if phone_at is not None:
            phone = DevicePushRegistration(developer_id=owner.id, platform="android", rail="ntfy", target=f"t-{tag}",
                                           webauthn_public_key="cose-key", webauthn_enrolled_at=phone_at)
            s.add(phone)
        await s.commit()
        return SimpleNamespace(owner=owner.id, stranger=stranger.id, admin=admin.id, did=dids[0], dids=dids,
                               phone=phone.id if phone is not None else None)


async def _phone(w, developer_id, enrolled_at):
    from agentvault_registry.models import DevicePushRegistration
    async with w.mk() as s:
        p = DevicePushRegistration(developer_id=developer_id, platform="android", rail="ntfy",
                                   target=f"t-{uuid.uuid4().hex[:8]}", webauthn_public_key="cose-key-2",
                                   webauthn_enrolled_at=enrolled_at)
        s.add(p)
        await s.commit()
        return p.id


def _dev(i):
    from agentvault_registry import security
    return {"Authorization": f"Bearer {security.create_access_token(data={'sub': str(i)})}"}


async def _agent(w, did):
    from agentvault_registry.models import Agent
    async with w.mk() as s:
        return (await s.execute(select(Agent).where(Agent.did == did))).scalar_one()


async def _agt(w, did):
    from agentvault_registry import security
    a = await _agent(w, did)
    return {"Authorization": f"Bearer {security.create_access_token(data=security.agent_token_claims(a))}"}


async def _rows(w, sql, **p):
    async with w.mk() as s:
        return [dict(r) for r in (await s.execute(text(sql), p)).mappings().all()]


async def _audit(w, did):
    return [(r["action"], r["outcome"]) for r in await _rows(
        w, "SELECT action, outcome FROM security_audit_logs WHERE target_id = :d ORDER BY timestamp", d=did)]


async def _freeze(w, ids, did=None):
    r = await w.c.post(FREEZE.format(did or ids.did), json={"confirm": True, "reason": "stop it"}, headers=_dev(ids.owner))
    assert r.status_code == 200 and r.json()["frozen"] is True, r.text
    await _settle()
    return r.json()


async def _approve(w, challenge_id, method, device_id=None):
    async with w.mk() as s:
        await s.execute(text("UPDATE liability_challenges SET status = 'approved', method = :m, device_id = :dev "
                             "WHERE id = :c"), {"m": method, "dev": device_id, "c": challenge_id})
        await s.commit()


def _stamp(t):
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _key():
    k = Ed25519PrivateKey.generate()
    raw = k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return k, base64.b64encode(raw).decode()


def _chip_key():
    """A P-256 key as a chip holds it: it signs as the proxy writes it, r and s of 32 bytes each (V0688 87-HK)."""
    k = ec.generate_private_key(ec.SECP256R1())

    def sign(data):
        return b"".join(n.to_bytes(32, "big") for n in decode_dss_signature(k.sign(data, ec.ECDSA(hashes.SHA256()))))
    raw = k.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.CompressedPoint)
    return SimpleNamespace(sign=sign), base64.b64encode(raw).decode()


def _anchor(k, pub, did, seq, **over):
    from agentvault_registry.services import evidence_anchors as ea
    a = {"format": ea.FORMAT, "agent_did": did, "seq": seq, "hash": f"{seq:064x}", "manifest_sha256": "1" * 64,
         "key_id": ea.key_id_of(pub), "written_at": _stamp(datetime.now(timezone.utc)), "offset_ms": 3}
    a.update({x: v for x, v in over.items() if x not in ("sig", "public_key")})
    a["sig"] = base64.b64encode(k.sign(ea.canonical(ea.signed_body(a)).encode())).decode()
    a["public_key"] = pub
    for x in ("sig", "public_key"):
        if x in over:
            if over[x] is None:
                a.pop(x)
            else:
                a[x] = over[x]
    return a


async def _take(w, did, anchor, at):
    """The status report's anchor, at a chosen time (the rate cap reads received_at)."""
    async with w.mk() as s:
        agent = (await s.execute(select(w.ea.models.Agent).where(w.ea.models.Agent.did == did))).scalar_one()
        out = await w.ea.take_with_token(s, agent, anchor, now=at)
        await s.commit()
        return out


# ── the owner's freeze ─────────────────────────────────────────────────────────────────────────────────────────────
async def test_an_owner_freezes_signed_in_with_the_confirm_and_every_lever_turns(world):
    w = world
    ids = await _seed(w)
    agent_h = await _agt(w, ids.did)
    r = await w.c.post(FREEZE.format(ids.did), json={"confirm": False}, headers=_dev(ids.owner))
    assert (r.status_code, r.json()["code"]) == (422, "confirm_needed")
    r = await w.c.post(FREEZE.format(ids.did), json={"confirm": True}, headers=_dev(ids.stranger))
    assert (r.status_code, r.json()["code"]) == (404, "not_found")
    assert (await _agent(w, ids.did)).status == "active" and w.calls == []
    body = await _freeze(w, ids)
    assert body["safe_park"] == "freeze_only" and body["levers"]["teg"] == "suspended"
    assert body["levers"]["cross_teg"] == "blocked"
    a = await _agent(w, ids.did)
    assert (a.status, a.suspension_source) == ("suspended", "owner") and a.suspended_at is not None
    assert w.calls == [("teg_suspend", ids.did), ("cross_teg_block", ids.did)]
    assert len(await _rows(w, "SELECT id FROM agent_owner_freezes WHERE agent_did = :d AND lifted_at IS NULL",
                           d=ids.did)) == 1
    assert await _audit(w, ids.did) == [("owner_freeze.place", "success")]
    # the agent's own token meets the typed refusal at admission
    r = await w.c.get(MY_ANCHORS, headers=agent_h)
    assert r.status_code == 403 and r.json()["type"].endswith("/errors/agent_suspended"), r.text
    # placing again answers the freeze in place; the owner reads it, with the methods that can lift it
    r = await w.c.post(FREEZE.format(ids.did), json={"confirm": True}, headers=_dev(ids.owner))
    assert r.json()["already"] is True and len(w.calls) == 2
    r = await w.c.get(FREEZE.format(ids.did), headers=_dev(ids.owner))
    assert (r.json()["frozen_by_owner"], r.json()["lift_methods"]) == (True, ["device", "totp"])
    assert (await w.c.get(FREEZE.format(ids.did), headers=_dev(ids.stranger))).status_code == 404


async def test_a_freeze_is_offered_only_where_switched_on_and_never_with_an_api_key(world, monkeypatch):
    w = world
    ids = await _seed(w)
    monkeypatch.setenv("OWNER_SUSPEND_MODE", "off")
    r = await w.c.post(FREEZE.format(ids.did), json={"confirm": True}, headers=_dev(ids.owner))
    assert (r.status_code, r.json()["code"]) == (409, "owner_freeze_off")
    r = await w.c.get(FREEZE.format(ids.did), headers=_dev(ids.owner))
    assert (r.json()["mode"], r.json()["frozen_by_owner"]) == ("off", False)
    monkeypatch.setenv("OWNER_SUSPEND_MODE", "on")
    monkeypatch.setattr("agentvault_registry.security.presented_api_key_id", lambda: 7)
    r = await w.c.post(FREEZE.format(ids.did), json={"confirm": True}, headers=_dev(ids.owner))
    assert (r.status_code, r.json()["code"]) == (403, "owner_freeze_api_key")
    r = await w.c.put(PARK.format(ids.did), json={"park": True}, headers=_dev(ids.owner))
    assert (r.status_code, r.json()["code"]) == (403, "safe_park_api_key")
    assert (await _agent(w, ids.did)).status == "active" and w.calls == []
    assert await _audit(w, ids.did) == [("owner_freeze.place", "failure")]
    monkeypatch.setattr("agentvault_registry.security.presented_api_key_id", lambda: None)
    async with w.mk() as s:
        await s.execute(text("UPDATE agents SET status = 'revoked' WHERE did = :d"), {"d": ids.dids[1]})
        await s.commit()
    r = await w.c.post(FREEZE.format(ids.dids[1]), json={"confirm": True}, headers=_dev(ids.owner))
    assert (r.status_code, r.json()["code"]) == (409, "agent_revoked")


async def test_lifting_takes_presence_once_from_a_method_older_than_the_freeze(world, monkeypatch):
    w = world
    ids = await _seed(w)
    await _freeze(w, ids)
    r = await w.c.post(LIFT.format(ids.did), json={}, headers=_dev(ids.owner))
    assert (r.status_code, r.json()["code"]) == (428, "step_up_required")
    assert r.json()["step_up"]["methods"] == ["device", "totp"] and w.cues[-1][0] == ids.owner
    monkeypatch.setattr("agentvault_registry.security.presented_api_key_id", lambda: 7)
    r = await w.c.post(LIFT.format(ids.did), json={"totp_code": "123456"}, headers=_dev(ids.owner))
    assert (r.status_code, r.json()["code"]) == (403, "presence_api_key")
    monkeypatch.setattr("agentvault_registry.security.presented_api_key_id", lambda: None)
    r = await w.c.post(LIFT.format(ids.did), json={"totp_code": "654321"}, headers=_dev(ids.owner))
    assert (r.status_code, r.json()["code"]) == (403, "presence_failed")
    assert (await _agent(w, ids.did)).status == "suspended"
    r = await w.c.post(LIFT.format(ids.did), json={"totp_code": "123456"}, headers=_dev(ids.owner))
    assert r.status_code == 200 and (r.json()["frozen"], r.json()["method"]) == (False, "totp"), r.text
    a = await _agent(w, ids.did)
    assert (a.status, a.suspension_source, a.suspended_at) == ("active", None, None)
    assert w.calls[-2:] == [("teg_reinstate", ids.did), ("cross_teg_unblock", ids.did)]
    assert await _rows(w, "SELECT lift_method, lifted_by FROM agent_owner_freezes WHERE agent_did = :d", d=ids.did) == [
        {"lift_method": "totp", "lifted_by": ids.owner}]
    # a code proves presence once
    await _freeze(w, ids)
    r = await w.c.post(LIFT.format(ids.did), json={"totp_code": "123456"}, headers=_dev(ids.owner))
    assert (r.status_code, r.json()["code"]) == (403, "presence_replayed")
    assert await _audit(w, ids.did) == [
        ("owner_freeze.place", "success"), ("owner_freeze.lift", "failure"), ("owner_freeze.lift", "failure"),
        ("owner_freeze.lift", "success"), ("owner_freeze.place", "success"), ("owner_freeze.lift", "failure")]


async def test_a_method_enrolled_after_the_freeze_never_lifts_it_and_an_administrators_reinstatement_does(world):
    from agentvault_registry.models import Developer
    w = world
    ids = await _seed(w, totp_at=None, phone_at=None)
    await _freeze(w, ids)
    assert (await w.c.get(FREEZE.format(ids.did), headers=_dev(ids.owner))).json()["lift_methods"] == []
    later = datetime.now(timezone.utc)
    async with w.mk() as s:
        dev = await s.get(Developer, ids.owner)
        dev.two_fa_enabled, dev.totp_secret, dev.two_fa_verified_at = True, "enc", later
        await s.commit()
    await _phone(w, ids.owner, later)
    for body in ({"totp_code": "123456"}, {}):
        r = await w.c.post(LIFT.format(ids.did), json=body, headers=_dev(ids.owner))
        assert (r.status_code, r.json()["code"]) == (403, "no_presence_method_before"), r.text
    assert (await w.c.get(FREEZE.format(ids.did), headers=_dev(ids.owner))).json()["lift_methods"] == []
    assert (await _agent(w, ids.did)).status == "suspended" and w.cues == []
    async with w.mk() as s:
        agent = (await s.execute(select(w.ea.models.Agent).where(w.ea.models.Agent.did == ids.did))).scalar_one()
        await w.cs.coordinated_agent_reinstate(s, agent, actor=await s.get(Developer, ids.admin))
        await s.commit()
    assert (await _agent(w, ids.did)).status == "active"
    assert await _rows(w, "SELECT lift_method, lifted_by FROM agent_owner_freezes WHERE agent_did = :d", d=ids.did) == [
        {"lift_method": "reinstated", "lifted_by": ids.admin}]


async def test_the_older_phone_lifts_the_freeze_and_a_newer_one_does_not(world):
    w = world
    ids = await _seed(w, totp_at=None)
    await _freeze(w, ids)
    newer = await _phone(w, ids.owner, datetime.now(timezone.utc))
    r = await w.c.post(LIFT.format(ids.did), json={}, headers=_dev(ids.owner))
    assert r.status_code == 428 and r.json()["step_up"]["methods"] == ["device"]
    first = r.json()["step_up"]["challenge_id"]
    await _approve(w, first, "webauthn_uv", newer)
    r = await w.c.post(LIFT.format(ids.did), json={"challenge_id": first}, headers=_dev(ids.owner))
    assert r.status_code == 428 and r.json()["reason"] == "the phone that approved is not enrolled from before this freeze"
    second = r.json()["step_up"]["challenge_id"]
    assert second != first and (await _agent(w, ids.did)).status == "suspended"
    await _approve(w, second, "webauthn_uv", ids.phone)
    r = await w.c.post(LIFT.format(ids.did), json={"challenge_id": second}, headers=_dev(ids.owner))
    assert r.status_code == 200 and r.json()["method"] == "webauthn_uv", r.text
    assert await _rows(w, "SELECT lift_method, lift_device_id FROM agent_owner_freezes WHERE agent_did = :d",
                       d=ids.did) == [{"lift_method": "webauthn_uv", "lift_device_id": ids.phone}]


async def test_an_administrators_or_the_policys_suspension_over_a_freeze_stays_theirs(world):
    from agentvault_registry.models import EnforcementAction
    from agentvault_registry.services.enforcement_engine import get_enforcement_engine
    w = world
    ids = await _seed(w)
    await _freeze(w, ids)
    r = await w.c.post("/api/v1/admin/agents/bulk/suspend", headers=_dev(ids.admin),
                       json={"agent_dids": [ids.did], "reason": "a review of this agent's work"})
    assert r.status_code == 200 and r.json()["results"][0]["status"] == "succeeded", r.text
    assert (await _agent(w, ids.did)).suspension_source == "admin"
    r = await w.c.post(LIFT.format(ids.did), json={"totp_code": "123456"}, headers=_dev(ids.owner))
    assert (r.status_code, r.json()["code"]) == (409, "not_frozen_by_owner")
    r = await w.c.post(FREEZE.format(ids.did), json={"confirm": True}, headers=_dev(ids.owner))
    assert (r.status_code, r.json()["code"]) == (409, "suspended_by_registry")
    r = await w.c.get(FREEZE.format(ids.did), headers=_dev(ids.owner))
    assert (r.json()["frozen_by_owner"], r.json()["suspension_source"]) == (False, "admin")
    assert (await _agent(w, ids.did)).status == "suspended"
    # the enforcement policy's top level over a freeze: the policy's suspension, no longer the owner's to lift
    policy = ids.dids[1]
    await _freeze(w, ids, policy)
    async with w.mk() as s:
        for _ in range(3):
            s.add(EnforcementAction(id=f"ea_{uuid.uuid4().hex[:10]}", agent_did=policy, action_type="warn",
                                    trigger="dispute_ruling", trigger_reference="earlier", status="executed",
                                    escalation_level=1, policy_version=0))
        await s.commit()
    async with w.mk() as s:
        action = await get_enforcement_engine().evaluate_dispute_outcome(db=s, defendant_did=policy, dispute_id="d-4",
                                                                         disputed_amount=0)
    await _settle()
    assert action.escalation_level == 4
    assert (await _agent(w, policy)).suspension_source == "enforcement"
    r = await w.c.post(LIFT.format(policy), json={"totp_code": "123456"}, headers=_dev(ids.owner))
    assert (r.status_code, r.json()["code"]) == (409, "not_frozen_by_owner")


# ── safe-park ──────────────────────────────────────────────────────────────────────────────────────────────────────
async def test_with_the_park_choice_a_suspension_asks_the_machine_to_come_to_rest(world):
    w = world
    ids = await _seed(w)
    parked, plain = ids.dids
    keys = {}
    for did in ids.dids:
        keys[did] = _key()
        out = await _take(w, did, _anchor(*keys[did], did, 1), at=NOW - timedelta(hours=1))
        assert out["taken"] is True and out["pinned"] == "first", out
    r = await w.c.put(PARK.format(parked), json={"park": True}, headers=_dev(ids.owner))
    assert r.status_code == 200 and r.json()["safe_park"] == "freeze_and_park"
    r = await w.c.get(PARK.format(parked), headers=_dev(ids.owner))
    assert (r.json()["park"], r.json()["park_deadline_s"]) == (True, 300)
    assert (await w.c.get(PARK.format(plain), headers=_dev(ids.owner))).json()["park"] is False
    assert ("owner_freeze.safe_park_choice", "success") in await _audit(w, parked)
    for did in ids.dids:
        await _freeze(w, ids, did)
    asked = [(e, p["agent_did"], p["reason"]) for e, p, _ in w.hooks if e == "agent.safe_park_requested"]
    assert asked == [("agent.safe_park_requested", parked, "suspended")]
    # the suspended machine reads its state from a signed anchor
    since = _stamp((await _agent(w, parked)).suspended_at)
    r = await w.c.post(ANCHORS, json=_anchor(*keys[parked], parked, 2))
    assert r.status_code == 200 and r.json()["state"] == {
        "status": "suspended", "safe_park": "freeze_and_park",
        "park": {"required": True, "reasons": [{"class": "suspended", "since": since}]}}, r.text
    r = await w.c.post(ANCHORS, json=_anchor(*keys[plain], plain, 2))
    assert r.json()["state"] == {"status": "suspended", "safe_park": "freeze_only",
                                 "park": {"required": False, "reasons": []}}


async def test_a_revoked_permit_that_names_a_machine_asks_for_a_park_until_the_machine_reports_parked(world):
    w = world
    ids = await _seed(w)
    issuer, machine = ids.dids
    assert (await w.c.put(PARK.format(machine), json={"park": True}, headers=_dev(ids.owner))).status_code == 200
    permits = {}
    for name, extra in (("machine", {"zone_ids": ["Z1"]}), ("plain", {})):
        r = await w.c.post(ISSUE_AS_OWNER.format(issuer), headers=_dev(ids.owner), json={
            "holder_agent_did": machine, "caveats": {"permissions": ["read.profile"], **extra}})
        assert r.status_code == 200, r.text
        permits[name] = r.json()["id"]
        assert ("physical" in r.json()) is (name == "machine")
    r = await w.c.delete(f"/api/v1/agents/{issuer}/capabilities/{permits['plain']}", headers=_dev(ids.owner))
    assert r.status_code == 200, r.text
    assert await _rows(w, "SELECT id FROM agent_park_requests") == []
    r = await w.c.delete(f"/api/v1/agents/{issuer}/capabilities/{permits['machine']}", headers=_dev(ids.owner))
    assert r.status_code == 200, r.text
    await _settle()
    assert await _rows(w, "SELECT agent_did, reason, token_id FROM agent_park_requests WHERE cleared_at IS NULL") == [
        {"agent_did": machine, "reason": "permit_revoked", "token_id": permits["machine"]}]
    assert [p["reason"] for e, p, _ in w.hooks if e == "agent.safe_park_requested"] == ["permit_revoked"]
    h = await _agt(w, machine)
    r = await w.c.post(REPORT_URL, json=REPORT, headers=h)
    assert r.status_code == 200 and r.json()["state"]["park"]["required"] is True, r.text
    assert [x["class"] for x in r.json()["state"]["park"]["reasons"]] == ["permit_revoked"]
    # a report of another state clears nothing; the machine's report that it is parked does
    r = await w.c.post(REPORT_URL, headers=h, json={
        **REPORT, "machine": {"state": "working", "read_at": _stamp(datetime.now(timezone.utc) + timedelta(seconds=2))}})
    assert r.json()["state"]["park"]["required"] is True
    r = await w.c.post(REPORT_URL, headers=h, json={
        **REPORT, "park": {"outcome": "parked", "at": _stamp(datetime.now(timezone.utc) + timedelta(seconds=2))}})
    assert r.json()["state"]["park"] == {"required": False, "reasons": []}, r.text
    assert await _rows(w, "SELECT cleared_how FROM agent_park_requests") == [{"cleared_how": "reported_parked"}]


# ── evidence anchors ───────────────────────────────────────────────────────────────────────────────────────────────
async def test_the_status_report_pins_the_evidence_key_and_a_token_alone_never_changes_it(world):
    w = world
    ids = await _seed(w)
    did, other = ids.dids
    k1, pub1 = _key()
    k2, pub2 = _key()
    r = await w.c.post(REPORT_URL, json={**REPORT, "anchor": _anchor(k1, pub1, did, 1)}, headers=await _agt(w, did))
    assert r.status_code == 200, r.text
    got = r.json()["anchor"]
    assert (got["taken"], got["seq"], got["key_id"], got["pinned"]) == (True, 1, w.ea.key_id_of(pub1), "first")
    t0 = datetime.now(timezone.utc)

    async def take(anchor, minutes):
        return await _take(w, did, anchor, t0 + timedelta(minutes=minutes))
    assert await take(_anchor(k1, pub1, did, 1), 2) == {"taken": False, "why": "seq_not_rising"}
    assert (await take(_anchor(k1, pub1, did, 2), 3))["taken"] is True
    assert await take(_anchor(k1, pub1, did, 3), 3.5) == {"taken": False, "why": "rate"}
    assert await take(_anchor(k1, pub1, other, 3), 5) == {"taken": False, "why": "names_another_agent"}
    assert await take(_anchor(k2, pub1, did, 3), 5) == {"taken": False, "why": "signature"}
    assert await take(_anchor(k1, pub1, did, 3, hash="no"), 5) == {"taken": False, "why": "malformed"}
    # while a key is in force, an anchor under another key is refused, however well it is signed
    assert await take(_anchor(k2, pub2, did, 1), 6) == {"taken": False, "why": "key_in_force"}

    async def keys():
        return [(k["key_id"], k["retired_by"]) for k in
                (await w.c.get(OWNER_ANCHORS.format(did), headers=_dev(ids.owner))).json()["keys"]]
    assert await keys() == [(w.ea.key_id_of(pub1), None)]
    # the owner retires it; the next anchor with the token pins the new key, and the old one is refused from then on
    assert (await w.c.delete(KEY.format(did), headers=_dev(ids.owner))).status_code == 200
    assert await take(_anchor(k2, pub2, did, 1, public_key=None), 7) == {"taken": False, "why": "public_key_needed"}
    assert await take(_anchor(k2, pub2, did, 1, public_key=pub1), 7) == {"taken": False,
                                                                       "why": "key_id_not_of_public_key"}
    out = await take(_anchor(k2, pub2, did, 1), 7)
    assert (out["taken"], out["pinned"]) == (True, "first"), out
    assert await keys() == [(w.ea.key_id_of(pub1), f"owner:{ids.owner}"), (w.ea.key_id_of(pub2), None)]
    assert await take(_anchor(k1, pub1, did, 4), 9) == {"taken": False, "why": "key_in_force"}


async def test_the_tokenless_route_answers_every_anchor_that_does_not_verify_alike_and_grants_nothing(world):
    w = world
    ids = await _seed(w, agents=3)
    active, frozen, keyless = ids.dids
    ka, puba = _key()
    kf, pubf = _key()
    stranger_key, _ = _key()
    for did, k, pub in ((active, ka, puba), (frozen, kf, pubf)):
        assert (await _take(w, did, _anchor(k, pub, did, 1), NOW - timedelta(hours=1)))["taken"] is True
    await _freeze(w, ids, frozen)
    calls = list(w.calls)
    before = dict(w.ea._COUNTS)
    seen = []
    for did, k, pub in ((active, ka, puba), (frozen, kf, pubf), (keyless, ka, puba),
                        ("did:theprotocol:test:nobody", ka, puba)):
        for a in (_anchor(k, pub, did, 5, sig=base64.b64encode(bytes(64)).decode()),     # not signed
                  _anchor(stranger_key, pub, did, 5),                                     # signed by another key
                  _anchor(k, pub, did, 1)):                                               # replayed
            r = await w.c.post(ANCHORS, json=a)
            seen.append((r.status_code, r.headers["content-type"], r.content))
    for raw in (b"not json", b"[]", json.dumps({"format": "theprotocol-evidence-anchor/1"}).encode()):
        r = await w.c.post(ANCHORS, content=raw, headers={"content-type": "application/json"})
        seen.append((r.status_code, r.headers["content-type"], r.content))
    assert len(set(seen)) == 1, set(seen)
    status, ctype, content = seen[0]
    assert (status, ctype, json.loads(content)) == (401, "application/problem+json", w.ea.REFUSAL)
    assert w.ea._COUNTS["signed:not_verified"] - before.get("signed:not_verified", 0) == len(seen)
    # a verified anchor from the suspended agent is taken; it changes nothing about the agent
    a = _anchor(kf, pubf, frozen, 2, machine={"state": "parked", "read_at": _stamp(datetime.now(timezone.utc))})
    r = await w.c.post(ANCHORS, json=a)
    assert r.status_code == 200 and (r.json()["taken"], r.json()["seq"]) == (True, 2), r.text
    assert r.json()["state"]["status"] == "suspended"
    agent = await _agent(w, frozen)
    assert (agent.status, agent.suspension_source) == ("suspended", "owner") and w.calls == calls
    # the next one inside the minute: 429, counted
    r = await w.c.post(ANCHORS, json=_anchor(kf, pubf, frozen, 3))
    assert (r.status_code, r.headers["retry-after"], r.json()["code"]) == (429, "60", "anchor_rate")
    assert w.ea._COUNTS["signed:rate"] == before.get("signed:rate", 0) + 1
    r = await w.c.post(ANCHORS, content=b"{" + b" " * 5000 + b"}", headers={"content-type": "application/json"})
    assert r.status_code == 413
    # the listing gives back what verification reads: every anchor verifies under its listed key
    r = await w.c.get(OWNER_ANCHORS.format(frozen), headers=_dev(ids.owner))
    keys = {k["key_id"]: k["public_key"] for k in r.json()["keys"]}
    listed = r.json()["anchors"]
    assert [(x["seq"], x["via"], x["agent_status"]) for x in listed] == [(2, "signed", "suspended"),
                                                                        (1, "report", "active")]
    assert listed[0]["machine"]["state"] == "parked"
    assert all(w.ea.signature_ok(x, keys[x["key_id"]]) for x in listed)
    assert (await w.c.get(OWNER_ANCHORS.format(frozen), headers=_dev(ids.stranger))).status_code == 404
    r = await w.c.get(MY_ANCHORS, headers=await _agt(w, active))
    assert r.status_code == 200 and [x["seq"] for x in r.json()["anchors"]] == [1]


async def test_a_chips_key_is_pinned_listed_and_verified_like_a_files_key(world):
    """V0688 87-HK: an anchor under a P-256 key names ES256. It goes through both doors, the listing gives back what verifies it,
    and neither kind of key follows the other without the owner."""
    w = world
    ids = await _seed(w, agents=2)
    did, plain = ids.dids
    (chip, pub), (file, old), (other, pub2) = _chip_key(), _key(), _chip_key()
    r = await w.c.post(REPORT_URL, json={**REPORT, "anchor": _anchor(chip, pub, did, 1)}, headers=await _agt(w, did))
    assert r.json()["anchor"] == {"taken": False, "why": "malformed"}                     # the algorithm is named, never guessed
    r = await w.c.post(REPORT_URL, json={**REPORT, "anchor": _anchor(chip, pub, did, 1, alg="ES256")}, headers=await _agt(w, did))
    assert (r.json()["anchor"]["taken"], r.json()["anchor"]["pinned"]) == (True, "first"), r.text
    later = datetime.now(timezone.utc) + timedelta(minutes=2)
    for anchor, why in ((_anchor(chip, pub, did, 2, public_key=None), "signature"), (_anchor(file, old, did, 2), "key_in_force"),
                        (_anchor(other, pub2, did, 2, alg="ES256"), "key_in_force"),
                        (_anchor(other, pub, did, 2, alg="ES256"), "signature")):
        assert await _take(w, did, anchor, later) == {"taken": False, "why": why}
    assert (await _take(w, did, _anchor(chip, pub, did, 2, alg="ES256"), NOW + timedelta(hours=1)))["taken"] is True
    assert (await _take(w, plain, _anchor(file, old, plain, 1), NOW - timedelta(hours=1)))["taken"] is True
    assert await _take(w, plain, _anchor(chip, pub, plain, 1, alg="ES256"), later) == {"taken": False, "why": "key_in_force"}
    async with w.mk() as s:                                                               # the next one is a minute and more away
        await s.execute(text("UPDATE agent_evidence_anchors SET received_at = received_at - interval '2 hours'"))
        await s.commit()
    await _freeze(w, ids, did)
    seen = set()
    for anchor in (_anchor(chip, pub, did, 3), _anchor(other, pub, did, 3, alg="ES256"), _anchor(chip, pub, did, 2, alg="ES256"),
                   _anchor(file, old, did, 3)):
        r = await w.c.post(ANCHORS, json=anchor)
        seen.add((r.status_code, r.content))
    assert {s for s, _ in seen} == {401} and len(seen) == 1
    r = await w.c.post(ANCHORS, json=_anchor(chip, pub, did, 3, alg="ES256"))
    assert r.status_code == 200 and r.json()["seq"] == 3, r.text
    for who, want, n in ((did, ("ES256", pub), 3), (plain, ("Ed25519", old), 1)):
        got = (await w.c.get(OWNER_ANCHORS.format(who), headers=_dev(ids.owner))).json()
        assert [(k["alg"], k["public_key"]) for k in got["keys"]] == [want] and len(got["anchors"]) == n
        assert all(w.ea.signature_ok(a, want[1]) and a.get("alg", "Ed25519") == want[0] for a in got["anchors"])


async def test_the_tokenless_route_takes_an_anchor_only_while_the_agent_is_suspended_or_revoked(world, monkeypatch):
    w = world
    monkeypatch.setenv("EVIDENCE_ANCHOR_MIN_INTERVAL_S", "1")
    ids = await _seed(w)
    did = ids.did
    k, pub = _key()
    assert (await _take(w, did, _anchor(k, pub, did, 1), NOW - timedelta(hours=1)))["taken"] is True
    assert (await w.c.put(PARK.format(did), json={"park": True}, headers=_dev(ids.owner))).status_code == 200
    async with w.mk() as s:
        await s.execute(text("INSERT INTO agent_park_requests (agent_did, reason, since) "
                             "VALUES (:d, 'permit_revoked', now() - interval '1 hour')"), {"d": did})
        await s.commit()
    at = _stamp(datetime.now(timezone.utc))
    parked = {"machine": {"state": "parked", "read_at": at}, "park": {"outcome": "parked", "at": at}}
    # the agent can report: its signed anchor is not taken, and it writes nothing into the owner's view
    r = await w.c.post(ANCHORS, json=_anchor(k, pub, did, 2, **parked))
    assert (r.status_code, r.json()["code"]) == (409, "anchor_with_report"), r.text
    assert await _rows(w, "SELECT seq FROM agent_evidence_anchors") == [{"seq": 1}]
    assert await _rows(w, "SELECT cleared_at FROM agent_park_requests") == [{"cleared_at": None}]
    assert await _rows(w, "SELECT agent_did FROM agent_proxy_status") == []
    seq = 2
    for word in ("suspended", "revoked"):
        async with w.mk() as s:
            await s.execute(text("UPDATE agents SET status = :s WHERE did = :d"), {"s": word, "d": did})
            await s.commit()
        await asyncio.sleep(1.1)
        r = await w.c.post(ANCHORS, json=_anchor(k, pub, did, seq, **parked))
        assert r.status_code == 200 and r.json()["taken"] is True and r.json()["state"]["status"] == word, r.text
        seq += 1
    assert [x["seq"] for x in (await w.c.get(OWNER_ANCHORS.format(did), headers=_dev(ids.owner))).json()["anchors"]] == [
        3, 2, 1]
    assert await _rows(w, "SELECT cleared_how FROM agent_park_requests") == [{"cleared_how": "reported_parked"}]


async def test_an_agents_anchors_are_kept_up_to_the_cap(world, monkeypatch):
    w = world
    monkeypatch.setenv("EVIDENCE_ANCHOR_MAX_ROWS", "100")
    ids = await _seed(w)
    k, pub = _key()
    t0 = NOW - timedelta(days=2)
    for seq in range(1, 106):
        out = await _take(w, ids.did, _anchor(k, pub, ids.did, seq), t0 + timedelta(minutes=seq))
        assert out["taken"] is True, (seq, out)
    assert await _rows(w, "SELECT MIN(seq) AS lo, MAX(seq) AS hi, COUNT(*) AS n FROM agent_evidence_anchors") == [
        {"lo": 6, "hi": 105, "n": 100}]


async def test_off_no_anchor_is_taken_and_no_park_request_is_offered_opened_or_announced(world, monkeypatch):
    w = world
    ids = await _seed(w)
    did, other = ids.dids
    k, pub = _key()
    async with w.mk() as s:     # a choice kept from a time the switch was on
        await s.execute(text("INSERT INTO agent_safe_park (agent_did, park, updated_at, updated_by) "
                             "VALUES (:d, true, now(), :by)"), {"d": did, "by": ids.owner})
        await s.commit()
    monkeypatch.delenv("MACHINE_PROXY_MODE")
    r = await w.c.post(REPORT_URL, json={**REPORT, "anchor": _anchor(k, pub, did, 1)}, headers=await _agt(w, did))
    assert r.status_code == 200 and r.json()["anchor"] == {"taken": False, "why": "off"}, r.text
    assert "state" not in r.json()
    r = await w.c.post(REPORT_URL, json=REPORT, headers=await _agt(w, other))
    assert r.status_code == 200 and sorted(r.json()) == ["ok", "reported_at"], r.text
    assert await _rows(w, "SELECT agent_did FROM agent_evidence_keys") == []
    assert await _rows(w, "SELECT agent_did FROM agent_evidence_anchors") == []
    r = await w.c.post(ANCHORS, json=_anchor(k, pub, did, 2))
    assert (r.status_code, r.json()["code"]) == (404, "anchors_off")
    r = await w.c.put(PARK.format(other), json={"park": True}, headers=_dev(ids.owner))
    assert (r.status_code, r.json()["code"]) == (409, "safe_park_off")
    got = (await w.c.get(PARK.format(did), headers=_dev(ids.owner))).json()
    assert (got["offered"], got["park"], got["safe_park"]) == (False, False, "freeze_only")
    r = await w.c.post(ISSUE_AS_OWNER.format(other), headers=_dev(ids.owner), json={
        "holder_agent_did": did, "caveats": {"permissions": ["read.profile"], "zone_ids": ["Z1"]}})
    assert r.status_code == 200, r.text
    r = await w.c.delete(f"/api/v1/agents/{other}/capabilities/{r.json()['id']}", headers=_dev(ids.owner))
    assert r.status_code == 200, r.text
    await _freeze(w, ids, did)
    await _settle()
    assert await _rows(w, "SELECT agent_did FROM agent_park_requests") == []
    assert [e for e, _p, _d in w.hooks if e == "agent.safe_park_requested"] == []


async def test_the_owner_or_an_administrator_retires_the_key(world, monkeypatch):
    w = world
    ids = await _seed(w)
    k1, pub1 = _key()
    k2, pub2 = _key()
    assert (await _take(w, ids.did, _anchor(k1, pub1, ids.did, 1), NOW - timedelta(hours=2)))["taken"] is True
    monkeypatch.setattr("agentvault_registry.security.presented_api_key_id", lambda: 7)
    r = await w.c.delete(KEY.format(ids.did), headers=_dev(ids.owner))
    assert (r.status_code, r.json()["code"]) == (403, "evidence_key_api_key")
    monkeypatch.setattr("agentvault_registry.security.presented_api_key_id", lambda: None)
    assert (await w.c.delete(KEY.format(ids.did), headers=_dev(ids.stranger))).status_code == 404
    r = await w.c.delete(KEY.format(ids.did), headers=_dev(ids.owner))
    assert r.status_code == 200 and r.json()["retired"] == w.ea.key_id_of(pub1), r.text
    r = await w.c.post(ANCHORS, json=_anchor(k1, pub1, ids.did, 2))
    assert r.status_code == 401 and r.json() == w.ea.REFUSAL
    out = await _take(w, ids.did, _anchor(k1, pub1, ids.did, 3), NOW - timedelta(minutes=30))
    assert out == {"taken": False, "why": "key_retired"}
    out = await _take(w, ids.did, _anchor(k2, pub2, ids.did, 1), NOW - timedelta(minutes=20))
    assert (out["taken"], out["pinned"]) == (True, "first")
    assert (await w.c.delete(ADMIN_KEY.format(ids.did), headers=_dev(ids.owner))).status_code == 403
    r = await w.c.delete(ADMIN_KEY.format(ids.did), headers=_dev(ids.admin))
    assert r.status_code == 200 and r.json()["retired"] == w.ea.key_id_of(pub2)
    r = await w.c.delete(ADMIN_KEY.format(ids.did), headers=_dev(ids.admin))
    assert (r.status_code, r.json()["code"]) == (404, "no_key")
    assert [a for a in await _audit(w, ids.did) if a[0] == "evidence_anchor.retire_key"] == [
        ("evidence_anchor.retire_key", "success")] * 2


# ── presence for a permit that names a machine ─────────────────────────────────────────────────────────────────────
async def test_a_permit_that_names_a_machine_takes_presence_where_the_mode_asks(world, monkeypatch):
    w = world
    ids = await _seed(w)
    issuer, machine = ids.dids
    url = ISSUE_AS_OWNER.format(issuer)
    body = {"holder_agent_did": machine,
            "caveats": {"permissions": ["read.profile"], "zone_ids": ["Z1"], "max_speed_mps": 1.5}}

    async def issue(extra=None, headers=None):
        return await w.c.post(url, json={**body, **(extra or {})}, headers=headers or _dev(ids.owner))
    r = await issue()
    assert r.status_code == 200, r.text
    phys = r.json()["physical"]
    assert phys["presence"] == {"mode": "off", "method": "none", "credential": "session"}
    assert phys["envelope"] == {"zone_ids": ["Z1"], "max_speed_mps": "1.5"} and len(phys["declared"]) == 2
    assert r.json()["caveats"]["max_speed_mps"] == "1.5"
    monkeypatch.setenv("PHYSICAL_PRESENCE_MODE", "optional")
    assert (await issue()).json()["physical"]["presence"]["method"] == "none"
    assert (await issue({"totp_code": "123456"})).json()["physical"]["presence"]["method"] == "totp"
    monkeypatch.setenv("PHYSICAL_PRESENCE_MODE", "enforce")
    r = await issue()
    assert (r.status_code, r.json()["code"]) == (428, "step_up_required")
    challenge = r.json()["step_up"]["challenge_id"]
    await _approve(w, challenge, "webauthn_uv", ids.phone)
    r = await issue({"challenge_id": challenge})
    assert r.status_code == 200 and r.json()["physical"]["presence"] == {
        "mode": "enforce", "method": "webauthn_uv", "credential": "session", "device_id": ids.phone}, r.text
    r = await issue({"totp_code": "123456"})                                       # a code proves presence once
    assert (r.status_code, r.json()["code"]) == (403, "presence_replayed")
    monkeypatch.setattr("agentvault_registry.security.presented_api_key_id", lambda: 7)
    r = await issue({"totp_code": "123456"})
    assert (r.status_code, r.json()["code"]) == (403, "presence_api_key")
    monkeypatch.setattr("agentvault_registry.security.presented_api_key_id", lambda: None)
    agent_h = await _agt(w, issuer)
    r = await w.c.post("/api/v1/agents/capabilities", json=body, headers=agent_h)
    assert (r.status_code, r.json()["code"]) == (403, "physical_presence_needs_a_person")
    r = await w.c.post("/api/v1/agents/capabilities", headers=agent_h,
                       json={"holder_agent_did": machine, "caveats": {"permissions": ["read.profile"]}})
    assert r.status_code == 200 and "physical" not in r.json()
    issued = await _rows(w, "SELECT COUNT(*) AS n FROM agent_capability_tokens")
    assert issued == [{"n": 5}]


async def test_a_permit_derived_by_attenuation_that_names_a_machine_takes_presence_too(world, monkeypatch):
    w = world
    ids = await _seed(w)
    issuer, machine = ids.dids
    monkeypatch.setenv("PHYSICAL_PRESENCE_MODE", "enforce")
    r = await w.c.post(ISSUE_AS_OWNER.format(issuer), headers=_dev(ids.owner), json={
        "holder_agent_did": machine, "caveats": {"permissions": ["read.profile"]}})       # names no machine
    assert r.status_code == 200 and "physical" not in r.json(), r.text
    url = f"/api/v1/agents/capabilities/{r.json()['id']}/attenuate"
    h = await _agt(w, machine)
    narrower = {"caveats": {"permissions": ["read.profile"], "zone_ids": ["Z1"], "max_speed_mps": 0.5}}
    r = await w.c.post(url, headers=h, json=narrower)
    assert (r.status_code, r.json()["code"]) == (403, "physical_presence_needs_a_person"), r.text
    r = await w.c.post(url, headers=h, json={"caveats": {"permissions": ["read.profile"]}})
    assert r.status_code == 200, r.text                                                   # one that names none: as before
    monkeypatch.setenv("PHYSICAL_PRESENCE_MODE", "optional")
    r = await w.c.post(url, headers=h, json=narrower)
    assert r.status_code == 200, r.text
    rows = await _rows(w, "SELECT details FROM security_audit_logs WHERE action = 'ironkey.capability_attenuate' "
                          "ORDER BY timestamp")
    details = [json.loads(x["details"]) if isinstance(x["details"], str) else x["details"] for x in rows]
    assert [d.get("physical", {}).get("presence") for d in details] == [
        None, {"mode": "optional", "method": "none", "credential": "agent"}]
    assert await _rows(w, "SELECT COUNT(*) AS n FROM agent_capability_tokens") == [{"n": 3}]


# ── the weights gate at a milestone's release ──────────────────────────────────────────────────────────────────────
async def test_the_release_checks_the_evidence_against_the_model_the_permit_certified(world, monkeypatch):
    from agentvault_registry.models import Contract, ContractMilestone
    from agentvault_registry.services import contract_settlement
    w = world
    ids = await _seed(w)
    client, provider = ids.dids
    r = await w.c.post(ISSUE_AS_OWNER.format(client), headers=_dev(ids.owner), json={
        "holder_agent_did": provider, "caveats": {"permissions": ["read.profile"], "certified_weights_sha256": H1}})
    assert r.status_code == 200, r.text
    permit = r.json()["id"]
    async with w.mk() as s:
        s.add(Contract(id="ctr_ph", client_did=client, provider_did=provider, title="dock moves", currency="ECU",
                       total_amount=0, status="in_progress"))
        await s.flush()
        for seq, reported in ((1, H2), (2, H2), (3, H2), (4, H1)):
            s.add(ContractMilestone(id=f"ctm_ph{seq}", contract_id="ctr_ph", seq=seq, title=f"move {seq}", amount=0,
                                    status="submitted",
                                    deliverable={"physical": {"permit_id": permit, "weights_sha256": reported}}))
        await s.commit()

    async def paid(db, c, m, **kw):
        return {"released": m["seq"]}
    monkeypatch.setattr(contract_settlement, "drive_release", paid)
    h = await _agt(w, client)

    async def release(seq, mode):
        monkeypatch.setenv("PHYSICAL_WEIGHTS_MODE", mode)
        return await w.c.post(f"/api/v1/contracts/v2/ctr_ph/milestones/{seq}/release", json={}, headers=h)

    async def found():
        return [(r["event_type"], r["payload"].get("seq"), r["payload"].get("mode")) for r in await _rows(
            w, "SELECT event_type, payload FROM contract_events WHERE event_type LIKE 'physical_weights_%' ORDER BY seq")]
    r = await release(1, "enforce")        # not offered in this version: it reads as shadow and never refuses
    assert r.status_code == 200 and r.json()["released"] == 1, r.text
    assert await found() == [("physical_weights_mismatch", 1, "shadow")]
    r = await release(2, "shadow")
    assert r.status_code == 200 and r.json()["released"] == 2, r.text
    assert await found() == [("physical_weights_mismatch", 1, "shadow"), ("physical_weights_mismatch", 2, "shadow")]
    assert (await release(3, "off")).status_code == 200
    assert (await release(4, "shadow")).status_code == 200                        # the certified model: nothing found
    assert len(await found()) == 2


# ── the freeze and the lift hold the agent's row ───────────────────────────────────────────────
async def test_the_freeze_and_the_lift_hold_the_agents_row_while_they_decide(world, monkeypatch):
    from agentvault_registry.services import physical_presence as pp
    w = world
    ids = await _seed(w)
    outside = []

    async def an_administrator_writes(did):
        """An administrator's suspension of the agent, committed from another transaction, waiting at most 300 ms."""
        async with w.mk() as s:
            try:
                await s.execute(text("SET LOCAL lock_timeout = '300ms'"))
                await s.execute(text("UPDATE agents SET status = 'suspended', suspension_source = 'admin' "
                                     "WHERE did = :d"), {"d": did})
                await s.commit()
                outside.append("written")
            except Exception:  # noqa: BLE001  the row is held
                await s.rollback()
                outside.append("held")
    real_suspend = w.cs.coordinated_agent_suspend

    async def suspend(db, agent, **kw):
        await an_administrator_writes(agent.did)
        return await real_suspend(db, agent, **kw)
    monkeypatch.setattr(w.cs, "coordinated_agent_suspend", suspend)
    await _freeze(w, ids)
    monkeypatch.setattr(w.cs, "coordinated_agent_suspend", real_suspend)

    async def prove(db, dev, **kw):
        await an_administrator_writes(ids.did)
        return "totp", None
    monkeypatch.setattr(pp, "prove", prove)
    r = await w.c.post(LIFT.format(ids.did), json={"totp_code": "123456"}, headers=_dev(ids.owner))
    assert r.status_code == 200 and r.json()["frozen"] is False, r.text
    assert outside == ["held", "held"]
    agent = await _agent(w, ids.did)
    assert (agent.status, agent.suspension_source) == ("active", None)
    # presence that ends the transaction (a challenge minted and committed) lets the administrator's suspension in: the
    # lift reads the row again and leaves it theirs
    await _freeze(w, ids)

    async def prove_committing(db, dev, **kw):
        await db.commit()
        await an_administrator_writes(ids.did)
        return "totp", None
    monkeypatch.setattr(pp, "prove", prove_committing)
    r = await w.c.post(LIFT.format(ids.did), json={"totp_code": "123456"}, headers=_dev(ids.owner))
    assert (r.status_code, r.json()["code"]) == (409, "not_frozen_by_owner"), r.text
    assert outside == ["held", "held", "written"]
    agent = await _agent(w, ids.did)
    assert (agent.status, agent.suspension_source) == ("suspended", "admin")


# ── refusal types at the real gates ────────────────────────────────────────────────────────────────────────────────
async def test_a_policy_refusal_is_typed_forbidden_and_only_a_stopped_agent_is_typed_by_its_state(world, monkeypatch):
    w = world
    ids = await _seed(w, agents=2)
    active, stopped = ids.dids
    monkeypatch.setenv("AGENT_RBAC_MODE", "enforce")
    body = {"caveats": {"permissions": ["read.profile"]}}
    r = await w.c.post("/api/v1/agents/capabilities", json=body, headers=await _agt(w, active))
    assert r.status_code == 403 and r.json()["type"].endswith("/errors/forbidden"), r.text
    h = await _agt(w, stopped)
    for status_word in ("suspended", "revoked"):
        async with w.mk() as s:
            await s.execute(text("UPDATE agents SET status = :s WHERE did = :d"), {"s": status_word, "d": stopped})
            await s.commit()
        r = await w.c.post("/api/v1/agents/capabilities", json=body, headers=h)
        assert r.status_code == 403 and r.json()["type"].endswith(f"/errors/agent_{status_word}"), r.text
    assert (await _agent(w, active)).status == "active"


# ── the migration ────────────────────────────────────────────────────────────────────────────────────────────────────
ALEMBIC = pathlib.Path(__file__).resolve().parents[1] / "alembic"
NEW_TABLES = ("agent_safe_park", "agent_park_requests", "agent_evidence_keys", "agent_evidence_anchors", "agent_owner_freezes")


def _migrated_schema(steps):
    """A wiped schema, then each alembic step in a process of its own (as tests/test_work_items_v0677_db.py runs it); after
    each step the new tables' columns (name: nullable), their indexes and whether agents.suspended_at exists."""
    code = textwrap.dedent(f"""
        import asyncio, json
        from sqlalchemy import text
        from sqlalchemy.ext.asyncio import create_async_engine
        from alembic.config import Config
        from alembic import command
        URL = {DB!r}
        TABLES = {list(NEW_TABLES)!r}
        async def sql(stmt, **p):
            e = create_async_engine(URL)
            async with e.begin() as c:
                rows = (await c.execute(text(stmt), p)).all()
            await e.dispose()
            return rows
        async def wipe():
            e = create_async_engine(URL)
            async with e.begin() as c:
                await c.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
                await c.execute(text("CREATE SCHEMA public"))
            await e.dispose()
        asyncio.run(wipe())
        c = Config()
        c.set_main_option("script_location", {str(ALEMBIC)!r})
        out = []
        for verb, target in {list(steps)!r}:
            getattr(command, verb)(c, target)
            cols = asyncio.run(sql("SELECT table_name, column_name, is_nullable FROM information_schema.columns "
                                   "WHERE table_schema = 'public' AND (table_name = ANY(:t) OR "
                                   "(table_name = 'agents' AND column_name = 'suspended_at'))", t=TABLES))
            idx = asyncio.run(sql("SELECT tablename, indexname, indexdef FROM pg_indexes WHERE schemaname = 'public' "
                                  "AND tablename = ANY(:t)", t=TABLES))
            head = asyncio.run(sql("SELECT version_num FROM alembic_version"))
            out.append({{"step": [verb, target], "head": [r[0] for r in head],
                         "columns": [list(r) for r in cols], "indexes": [list(r) for r in idx]}})
        print("RESULT " + json.dumps(out))
    """)
    r = subprocess.run([sys.executable, "-c", code], env=dict(os.environ, DATABASE_URL=DB), capture_output=True, text=True,
                       timeout=900)
    assert r.returncode == 0, r.stderr[-3000:]
    line = [x for x in r.stdout.splitlines() if x.startswith("RESULT ")][-1]
    return json.loads(line[len("RESULT "):])


def test_the_migration_builds_what_the_models_declare_and_goes_back_to_0308():
    import sqlalchemy as sa
    from agentvault_registry import models
    # V0683 cut: 0311 is not the chain's head (0312, 0313 follow it), so the test goes to 0311 itself.
    up, down, again = _migrated_schema([("upgrade", "0311_physical_mvp"), ("downgrade", "0308_conversation_copy_unique"),
                                        ("upgrade", "0311_physical_mvp")])
    assert up["head"] == ["0311_physical_mvp"] and down["head"] == ["0308_conversation_copy_unique"]
    want = {(t, c.name): ("YES" if c.nullable else "NO") for t in NEW_TABLES
            for c in models.Base.metadata.tables[t].columns}
    want[("agents", "suspended_at")] = "YES"
    assert {(t, c): n for t, c, n in up["columns"]} == want
    defs = {name: d for _t, name, d in up["indexes"]}
    declared = {i.name for t in NEW_TABLES for i in models.Base.metadata.tables[t].indexes}
    declared |= {c.name for t in NEW_TABLES for c in models.Base.metadata.tables[t].constraints
                 if isinstance(c, sa.UniqueConstraint)}
    assert declared <= set(defs), declared - set(defs)
    # the anchors' ON CONFLICT (agent_did, key_id, seq) and the one key in force per agent
    assert "UNIQUE" in defs["uq_agent_evidence_anchors_seq"] and "(agent_did, key_id, seq)" in defs["uq_agent_evidence_anchors_seq"]
    assert "UNIQUE" in defs["ux_agent_evidence_keys_in_force"] and "WHERE (retired_at IS NULL)" in defs["ux_agent_evidence_keys_in_force"]
    assert "WHERE (lifted_at IS NULL)" in defs["ix_agent_owner_freezes_open"]
    assert down["columns"] == [] and down["indexes"] == []          # the downgrade takes exactly these away
    assert sorted(map(tuple, again["columns"])) == sorted(map(tuple, up["columns"]))

