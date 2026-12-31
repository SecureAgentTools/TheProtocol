"""V0678 78-CF (the join of 77-WF1 and 77-H1): an organization's run posts its steps under the authority that started it, on a REAL Postgres.

Session-lead's ruling (work room 2774): a run started by a hand, under its narrowed permit, posts each step under that permit, its limit
per order and its amount a day binding and read again at every post; a revoked or expired permit parks the step with the door's
sentence; a run a full commissioner started posts as before. The run keeps the permit's id (migration 0299), never the token.

  - a hand starts a run with its permit: the run names the hand as its commissioner and keeps the permit's id; the step is posted with
    the treasury as poster, the permit's issuer the commissioner of record, a use recorded for the step's order, the event naming it;
  - the permit's limit per order, and its amount a day across the run's steps, park the step that would pass them;
  - a permit revoked, or expired, after the start parks the next step with the door's sentence, when the run advances by itself too;
  - a permit for another run, or naming orders, starts nothing; a hand with no permit starts nothing;
  - a full commissioner's run keeps no permit and records no use.

Through the services' own functions (services/workflows.advance and advance_as_commissioner, routers/org_commission.issue_door_permit)
on the migrations' schema (`alembic upgrade head`); the door's outside effects are stubbed as in tests/test_org_workflows_v0677_db.py.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import types
import uuid
from decimal import Decimal

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

ALEMBIC = pathlib.Path(__file__).resolve().parents[1] / "alembic"
_BUILT: dict = {}


def _alembic(fn: str, rev: str) -> None:
    code = ("from alembic.config import Config; from alembic import command; c = Config(); "
            f"c.set_main_option('script_location', {str(ALEMBIC)!r}); command.{fn}(c, {rev!r})")
    r = subprocess.run([sys.executable, "-c", code], env=dict(os.environ, DATABASE_URL=URL), capture_output=True, text=True, timeout=900)
    assert r.returncode == 0, r.stderr[-3000:]


@pytest.fixture
async def mk(monkeypatch):
    """The schema the migrations build, once for this file (every test seeds its own organization)."""
    engine = create_async_engine(URL)
    if not _BUILT:
        async with engine.begin() as conn:
            await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
            await conn.execute(text("CREATE SCHEMA public"))
        _alembic("upgrade", "head")
        _BUILT["head"] = True
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr("agentvault_registry.database.AsyncSessionLocal", sessions)      # 91-SI: what runs in a session of its own
    yield sessions
    await engine.dispose()


class _Redis:
    def __init__(self):
        self.kv = {}

    async def set(self, key, value, ex=None, nx=False):
        if nx and key in self.kv:
            return None
        self.kv[key] = value
        return True

    async def get(self, key):
        return self.kv.get(key)

    async def delete(self, key):
        self.kv.pop(key, None)


@pytest.fixture
def door(monkeypatch):
    from agentvault_registry import event_emitter
    from agentvault_registry.background_tasks import leader
    from agentvault_registry.routers import agent_delegation_api, guild
    from agentvault_registry.routers import org_commission as oc
    from agentvault_registry.services import admin_audit, guild_live_card, jurisdiction, organization_service, workflow_live_card
    from agentvault_registry.services import workflows as W
    from agentvault_registry.services.idempotency import cache
    from agentvault_registry.services.exchange_service import mover
    d = types.SimpleNamespace(W=W, oc=oc, deposits=[], org_events=[], replay={}, received=[], redis=_Redis())

    async def _nothing(*a, **k):
        return None

    async def _lookup(scope, key, body, principal=None):
        rec = d.replay.get((scope, key, principal))
        if rec is None:
            return None, None
        return (rec[1], None) if rec[0] == json.dumps(body, sort_keys=True) else (None, "a different body")

    async def _store(scope, key, body, response, principal=None):
        d.replay[(scope, key, principal)] = (json.dumps(body, sort_keys=True), dict(response))

    async def _balance(did):
        return Decimal(1000)

    async def _deposit(did, amount, oid, *a, **k):
        d.deposits.append((did, Decimal(str(amount)), oid))

    async def _org_event(event_type, org_id, data):
        d.org_events.append((event_type, org_id, data))

    async def _get_redis():
        return d.redis

    class _Emitter:   # records what reaches the ledger emitter, so a test asserts receipt (tests/test_doubles_assert_receipt.py)
        def emit_background(self, **k):
            d.received.append(k)

        async def emit(self, **k):
            d.received.append(k)
    for k, v in (("GUILD_ENABLED", "true"), ("ORG_AGENT_COMMISSION_ENABLED", "true"), ("ORG_WORKFLOWS_ENABLED", "true"),
                 ("ORG_DOOR_PERMITS_ENABLED", "true"), ("AGENT_DELEGATION_MODE", "enforce"), ("AGENT_RBAC_MODE", "off"),
                 ("REPUTATION_BOND_MODE", "off"), ("ENFORCEMENT_PROPAGATION_MODE", "off")):
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(leader, "get_redis", _get_redis)
    monkeypatch.setattr(cache, "idempotency_lookup", _lookup)
    monkeypatch.setattr(cache, "idempotency_store", _store)
    monkeypatch.setattr(mover, "agent_balance", _balance)
    monkeypatch.setattr(jurisdiction, "check_jurisdiction", _nothing)
    monkeypatch.setattr(guild.guild_escrow, "escrow_deposit", _deposit)
    from agentvault_registry.services import escrow as escrow_rail
    real_moved = escrow_rail.moved_under

    async def _moved(db, refs):                  # the ledger's rows: a post with an order id asks before it sends its bounty (90-GW)
        refs = list(refs)
        if not all(r.endswith((":hold", ":hold_back")) for r in refs):
            return await real_moved(db, refs)
        return {f"guildref:{o}:hold": Decimal(a) for _, a, o in d.deposits if f"guildref:{o}:hold" in refs}
    monkeypatch.setattr(escrow_rail, "moved_under", _moved)
    monkeypatch.setattr(guild, "_emit", lambda *a, **k: None)
    monkeypatch.setattr(guild_live_card, "refresh_soon", lambda *a, **k: None)
    monkeypatch.setattr(admin_audit, "log_admin_action", _nothing)
    monkeypatch.setattr(agent_delegation_api, "log_ironkey_action", _nothing)
    monkeypatch.setattr(organization_service, "_emit_org_event", _org_event)
    monkeypatch.setattr(workflow_live_card, "refresh_soon", lambda wid: None)
    monkeypatch.setattr(event_emitter, "get_event_emitter", lambda: _Emitter())
    return d


async def _seed(mk):
    """An organization with its treasury; `lead`, its agent holding its guild.post_for_org grant with the consent to hand it on; `hand`,
    the same developer's agent outside the organization (a hand); `stranger`, another developer's agent."""
    from agentvault_registry.models import Agent, AgentDelegationGrant, Developer, Organization
    u = uuid.uuid4().hex[:8]
    async with mk() as s:
        devs = []
        for n in ("owner", "other"):
            dev = Developer(name=f"{n}-{u}", email=f"{n}{u}@test.local", hashed_password="x", is_verified=True)
            s.add(dev)
            devs.append(dev)
        await s.flush()
        treasury = f"did:theprotocol:home.test:treasury-{uuid.uuid4()}"
        s.add(Agent(did=treasury, client_id=f"c-{uuid.uuid4().hex[:10]}", hashed_client_secret="x", creator_developer_id=devs[0].id,
                    status="active", enforcement_status="active"))
        await s.flush()
        org = Organization(id=str(uuid.uuid4()), name="Sessions", slug=f"sessions-{u}", owner_id=devs[0].id, is_active=True, settings={},
                           treasury_agent_did=treasury)
        s.add(org)
        await s.flush()
        dids = {}
        for name, dev, member in (("lead", devs[0], True), ("hand", devs[0], False), ("stranger", devs[1], False)):
            did = f"did:theprotocol:home.test:{name}-{uuid.uuid4()}"
            s.add(Agent(did=did, client_id=f"c-{uuid.uuid4().hex[:10]}", hashed_client_secret="x", creator_developer_id=dev.id,
                        status="active", enforcement_status="active", organization_id=org.id if member else None))
            dids[name] = did
        await s.flush()
        s.add(AgentDelegationGrant(principal_type="org", principal_ref=f"org:{org.id}", delegate_agent_did=dids["lead"],
                                   permissions=["guild.post_for_org"], may_redelegate=True))
        await s.commit()
    return types.SimpleNamespace(org=org.id, treasury=treasury, **dids)


def _agent(seed, name):
    did = getattr(seed, name)
    return types.SimpleNamespace(did=did, organization_id=seed.org if name == "lead" else None, name=None, status="active",
                                 enforcement_status="active")


async def _make(door, mk, seed, *budgets, chained=False):
    """A run of the organization, made by its lead: one step per budget, each on its own (or each after the one before, `chained`)."""
    steps = [{"key": f"s{i}", "role": f"worker {i}", "budget": x, "spec": f"part {i}"} for i, x in enumerate(budgets, start=1)]
    if not chained:
        for st in steps:
            st["depends_on"] = []
    body = {"title": "The wave", "total_budget": sum(budgets), "organization_id": seed.org, "steps": steps}
    async with mk() as db:
        return (await door.W.create(db, seed.lead, body, agent=_agent(seed, "lead")))["id"]


async def _permit(door, mk, seed, **kw):
    async with mk() as db:
        out = await door.oc.issue_door_permit(door.oc.DoorPermitIn(holder_agent_did=seed.hand, **{"rights": ["post"], **kw}),
                                              org_id=seed.org, agent=_agent(seed, "lead"), db=db)
    return out


def _req(token):
    return types.SimpleNamespace(headers={"X-Capability-Token": token} if token else {})


async def _start(door, mk, seed, wid, *, who="hand", token=None):
    async with mk() as db:
        return await door.W.advance(db, _agent(seed, who), wid, permit=token)


async def _rows(mk, sql, **params):
    async with mk() as s:
        return [tuple(r) for r in (await s.execute(text(sql), params)).all()]


async def _steps(mk, wid):
    return {k: (o, p) for k, o, p in await _rows(mk, "SELECT step_key, order_id, parked_reason FROM agent_workflow_steps "
                                                     "WHERE workflow_id = :w ORDER BY step_key", w=wid)}


async def _settle(mk, oid):
    async with mk() as s:
        await s.execute(text("UPDATE guild_work_orders SET status = 'settled', worker_did = 'did:theprotocol:home.test:a-worker', "
                             "deliverable = CAST(:d AS JSONB), settled_at = now() WHERE id = :o"), {"d": json.dumps({"text": "done"}), "o": oid})
        await s.commit()


async def test_a_hand_starts_a_run_under_its_permit_and_its_step_posts_under_it(mk, door):
    seed = await _seed(mk)
    wid = await _make(door, mk, seed, 4)
    p = await _permit(door, mk, seed, max_per_order=Decimal("5"), day_amount=Decimal("20"))
    # the permit is a capability token, and the ledger hears of it as one
    assert [e["aggregate_id"] for e in door.received
            if e.get("event_type") == "AgentCapabilityIssued" and (e.get("data") or {}).get("token_id") == p["id"]] == [seed.hand]
    out = await _start(door, mk, seed, wid, token=p["token"])
    oid = out["posted_order_id"]
    assert oid and out["organization"]["commissioner_did"] == seed.hand and out["organization"]["permit_id"] == p["id"], out.get("parked_steps")
    assert await _rows(mk, "SELECT commissioner_did, commissioner_permit_id FROM agent_workflows WHERE id = :w", w=wid) == \
        [(seed.hand, p["id"])]
    assert await _rows(mk, "SELECT poster_did FROM guild_work_orders WHERE id = :o", o=oid) == [(seed.treasury,)]
    # the use names the step's own order, the permit's issuer as the commissioner of record and the hand as the holder
    assert await _rows(mk, "SELECT order_id, commissioner_did, holder_did, door_right FROM org_door_permit_uses WHERE permit_id = :p",
                       p=p["id"]) == [(oid, seed.lead, seed.hand, "post")]
    posted = [x for t, _o, x in door.org_events if t == "OrganizationWorkOrderPosted" and x.get("order_id") == oid]
    assert posted and posted[0].get("permit_id") == p["id"] and posted[0].get("workflow_id") == wid, posted


async def test_the_permits_limit_per_order_parks_the_step_that_passes_it(mk, door):
    seed = await _seed(mk)
    wid = await _make(door, mk, seed, 4, 6)
    p = await _permit(door, mk, seed, max_per_order=Decimal("5"))
    await _start(door, mk, seed, wid, token=p["token"])
    steps = await _steps(mk, wid)
    assert steps["s1"][0] and steps["s1"][1] is None
    assert steps["s2"][0] is None and steps["s2"][1] and "5" in steps["s2"][1], steps["s2"]


async def test_the_permits_amount_a_day_binds_across_the_runs_steps(mk, door):
    seed = await _seed(mk)
    wid = await _make(door, mk, seed, 4, 4)
    p = await _permit(door, mk, seed, day_amount=Decimal("7"))
    await _start(door, mk, seed, wid, token=p["token"])
    steps = await _steps(mk, wid)
    assert steps["s1"][0] and steps["s1"][1] is None
    assert steps["s2"][0] is None and "allows 7 a day in orders" in (steps["s2"][1] or ""), steps["s2"]


@pytest.mark.parametrize("how", ["revoked", "expired"])
async def test_a_permit_revoked_or_expired_after_the_start_parks_the_next_step_with_the_doors_sentence(mk, door, how):
    seed = await _seed(mk)
    wid = await _make(door, mk, seed, 3, 3, chained=True)
    p = await _permit(door, mk, seed)
    first = (await _start(door, mk, seed, wid, token=p["token"]))["posted_order_id"]
    async with mk() as s:
        if how == "revoked":
            await s.execute(text("UPDATE agent_capability_tokens SET status = 'revoked' WHERE id = :i"), {"i": p["id"]})
        else:
            await s.execute(text("UPDATE agent_capability_tokens SET expires_at = now() - interval '1 hour' WHERE id = :i"), {"i": p["id"]})
        await s.commit()
    await _settle(mk, first)
    async with mk() as db:   # the run advancing by itself (an order settled, or the sweep) reads the permit again too
        out = await door.W.advance_as_commissioner(db, wid, why="test")
    steps = await _steps(mk, wid)
    want = "status_revoked" if how == "revoked" else "expired"
    assert steps["s2"][0] is None and f"the permit was not accepted ({want})" in (steps["s2"][1] or ""), (steps["s2"], out)
    assert await _rows(mk, "SELECT count(*) FROM guild_work_orders WHERE poster_did = :p", p=seed.treasury) == [(1,)]


async def test_a_permit_for_another_run_or_naming_orders_starts_nothing(mk, door):
    seed = await _seed(mk)
    wid = await _make(door, mk, seed, 3)
    other = await _make(door, mk, seed, 3)
    for kw, said in (({"run": other}, f"this permit is for run {other}"),):
        p = await _permit(door, mk, seed, **kw)
        with pytest.raises(HTTPException) as e:
            await _start(door, mk, seed, wid, token=p["token"])
        assert e.value.status_code == 403 and said in e.value.detail, e.value.detail
    async with mk() as s:
        await s.execute(text("INSERT INTO guild_work_orders (id, poster_did, title, bounty, currency, fee_bps, status) "
                             "VALUES (:i, :p, 't', 1, 'ECU', 0, 'open')"), {"i": f"gwo_{uuid.uuid4().hex[:12]}", "p": seed.treasury})
        await s.commit()
    [(named,)] = await _rows(mk, "SELECT id FROM guild_work_orders WHERE poster_did = :p", p=seed.treasury)
    p = await _permit(door, mk, seed, rights=["post", "read"], orders=[named])
    with pytest.raises(HTTPException) as e:
        await _start(door, mk, seed, wid, token=p["token"])
    assert e.value.status_code == 403 and "a permit naming orders posts no order" in e.value.detail, e.value.detail
    assert await _rows(mk, "SELECT commissioner_did, commissioner_permit_id FROM agent_workflows WHERE id = :w", w=wid) == [(None, None)]


async def test_a_hand_with_no_permit_starts_nothing(mk, door):
    seed = await _seed(mk)
    wid = await _make(door, mk, seed, 3)
    with pytest.raises(HTTPException) as e:
        await _start(door, mk, seed, wid)
    assert e.value.status_code == 403 and "only the organization's own agents commission for it" in e.value.detail, e.value.detail


async def test_a_full_commissioners_run_keeps_no_permit_and_records_no_use(mk, door):
    seed = await _seed(mk)
    wid = await _make(door, mk, seed, 3)
    out = await _start(door, mk, seed, wid, who="lead")
    assert out["posted_order_id"] and out["organization"]["permit_id"] is None
    assert await _rows(mk, "SELECT commissioner_did, commissioner_permit_id FROM agent_workflows WHERE id = :w", w=wid) == [(seed.lead, None)]
    assert await _rows(mk, "SELECT count(*) FROM org_door_permit_uses WHERE order_id = :o", o=out["posted_order_id"]) == [(0,)]


async def test_a_permit_for_this_very_run_starts_it_and_posts_its_steps(mk, door):
    """A permit naming one run (77-H1's `run`) posts that run's steps: the start and every post name the run to the door."""
    seed = await _seed(mk)
    wid = await _make(door, mk, seed, 3)
    p = await _permit(door, mk, seed, run=wid)
    out = await _start(door, mk, seed, wid, token=p["token"])
    assert out["posted_order_id"] and out["organization"]["permit_id"] == p["id"], out.get("parked_steps")


async def test_a_retry_of_a_step_whose_deposit_may_have_moved_posts_the_same_id_under_the_permit(mk, door, monkeypatch):
    """The escrow answered 400 after its deposit may have moved: the step keeps its id (77-WF1's rule). Its retry, under the run's permit,
    posts that same id, so the escrow key answers the deposit and never takes a second one, and the permit's use names that id."""
    from agentvault_registry.routers import guild
    seed = await _seed(mk)
    wid = await _make(door, mk, seed, 3)
    p = await _permit(door, mk, seed)
    tries = []

    async def _deposit_moved_then_answered(did, amount, oid, *a, **k):
        tries.append(oid)
        if len(tries) == 1:
            raise guild.guild_escrow.GuildEscrowError(400, "escrow deposit failed: Treasury receive failed")
        door.deposits.append((did, Decimal(str(amount)), oid))
    monkeypatch.setattr(guild.guild_escrow, "escrow_deposit", _deposit_moved_then_answered)
    first = await _start(door, mk, seed, wid, token=p["token"])
    [kept] = [s["parked"]["kept_order_id"] for s in first["steps"] if s.get("parked")]
    async with mk() as db:
        again = await door.W.post_again(db, _agent(seed, "hand"), wid, "s1")
    assert again["posted_order_id"] == kept and tries == [kept, kept], (again.get("parked_steps"), tries)
    assert await _rows(mk, "SELECT order_id FROM org_door_permit_uses WHERE permit_id = :p", p=p["id"]) == [(kept,)]
