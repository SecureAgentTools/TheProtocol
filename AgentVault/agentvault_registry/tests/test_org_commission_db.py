"""Batch B P1, orders O1 and O2 (session-code, 2026-11-20): the organization's agent door on a REAL Postgres.

1. The grant: only a live `org:` grant row carrying `guild.post_for_org` (by the organization's id or its slug) lets the
   organization's agent commission; a revoked or expired one, one carrying only `guild.bid_for_org`, another
   organization's and another agent's do not. The row check is Postgres's own (`= ANY(permissions)`), and the Guild's
   `guild.bid_for_org` check, which now shares it, still answers as before (the control).
2. A post through the agent door is the treasury's order: guild_work_orders.poster_did is the treasury, the `posted`
   event's actor is the agent, and the day budget counts it beside the developer door's orders.
3. A cancel through the agent door cancels the order, refunds the treasury and names the agent in the `cancelled` event.

The door's outside effects are stubbed (the replay cache in Redis, the TEG's balance and escrow, the jurisdiction check,
the event, the room card, the audit row); the organization, its agents, the grants, the orders and their events are real
rows.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import types
import uuid
from decimal import Decimal

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

NOW = dt.datetime.now(dt.timezone.utc)


@pytest.fixture
async def maker(monkeypatch):
    from agentvault_registry.models import Base
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
        # a dispute ruling's two shares are migration-only columns (0119_guild_v2_remote_money), not on the model
        await conn.execute(text("ALTER TABLE guild_work_orders ADD COLUMN IF NOT EXISTS resolved_worker_amt NUMERIC(30,10)"))
        await conn.execute(text("ALTER TABLE guild_work_orders ADD COLUMN IF NOT EXISTS resolved_poster_amt NUMERIC(30,10)"))
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr("agentvault_registry.database.AsyncSessionLocal", sessions)      # 91-SI: what runs in a session of its own
    yield sessions
    await engine.dispose()


async def _seed(maker, settings=None):
    """A member, the organization with its own treasury, and two of its agents: `agent` and `other`."""
    from agentvault_registry.models import Agent, Developer, Organization
    async with maker() as s:
        dev = Developer(name=f"owner-{uuid.uuid4().hex[:8]}", email=f"o{uuid.uuid4().hex[:6]}@test.local",
                        hashed_password="x", is_verified=True)
        s.add(dev)
        await s.flush()
        treasury = f"did:theprotocol:home.test:treasury-{uuid.uuid4()}"
        s.add(Agent(did=treasury, client_id=f"c-{uuid.uuid4().hex[:10]}", hashed_client_secret="x",
                    creator_developer_id=dev.id, status="active", enforcement_status="active"))
        await s.flush()
        org = Organization(id=str(uuid.uuid4()), name="Sessions", slug=f"sessions-{uuid.uuid4().hex[:6]}",
                           owner_id=dev.id, is_active=True, settings=settings or {}, treasury_agent_did=treasury)
        s.add(org)
        await s.flush()
        dids = {}
        for name in ("agent", "other"):
            did = f"did:theprotocol:home.test:{name}-{uuid.uuid4()}"
            s.add(Agent(did=did, client_id=f"c-{uuid.uuid4().hex[:10]}", hashed_client_secret="x",
                        creator_developer_id=dev.id, status="active", enforcement_status="active",
                        organization_id=org.id))
            dids[name] = did
        await s.commit()
        return types.SimpleNamespace(dev=dev.id, org=org.id, slug=org.slug, treasury=treasury, **dids)


async def _grant(maker, delegate, ref, permissions, *, expires_at=None, revoked_at=None):
    from agentvault_registry.models import AgentDelegationGrant
    async with maker() as s:
        s.add(AgentDelegationGrant(principal_type="org", principal_ref=ref, delegate_agent_did=delegate,
                                   permissions=list(permissions), expires_at=expires_at, revoked_at=revoked_at))
        await s.commit()


async def _asks(maker, seed, did, permission="guild.post_for_org"):
    from agentvault_registry.routers import guild
    async with maker() as db:
        return await guild._org_grant_exists(db, did, seed.org, permission)


# ─────────────────────────────── 1. the grant ───────────────────────────────

async def _set(maker, delegate, ref, **cols):
    """Change the one grant row of (ref, delegate): the table keeps one per principal and delegate (uq_agent_delegation)."""
    sets = ", ".join(f"{k} = :{k}" for k in cols)
    async with maker() as s:
        await s.execute(text(f"UPDATE agent_delegation_grants SET {sets} WHERE principal_ref = :ref "
                             "AND delegate_agent_did = :d"), {**cols, "ref": ref, "d": delegate})
        await s.commit()


async def test_only_a_live_org_grant_carrying_the_permission_lets_the_agent_commission(maker):
    seed = await _seed(maker)
    by_id = f"org:{seed.org}"
    assert await _asks(maker, seed, seed.agent) is False                       # no grant yet
    await _grant(maker, seed.agent, by_id, ["guild.bid_for_org"])
    assert await _asks(maker, seed, seed.agent) is False                       # the worker's half only
    await _set(maker, seed.agent, by_id, permissions=["teg.transfer", "guild.post_for_org"], revoked_at=NOW)
    assert await _asks(maker, seed, seed.agent) is False                       # revoked
    await _set(maker, seed.agent, by_id, revoked_at=None, expires_at=NOW - dt.timedelta(minutes=1))
    assert await _asks(maker, seed, seed.agent) is False                       # expired
    await _grant(maker, seed.other, by_id, ["guild.post_for_org"])             # another agent's
    await _grant(maker, seed.agent, "org:another-organization", ["guild.post_for_org"])
    assert await _asks(maker, seed, seed.agent) is False
    await _grant(maker, seed.agent, f"org:{seed.slug}", ["teg.transfer_xreg", "guild.post_for_org"],
                 expires_at=NOW + dt.timedelta(days=1))                         # by its slug, live
    assert await _asks(maker, seed, seed.agent) is True
    await _set(maker, seed.agent, f"org:{seed.slug}", expires_at=None)
    await _set(maker, seed.agent, by_id, expires_at=None)                      # and by its id, live
    assert await _asks(maker, seed, seed.agent) is True


async def test_control_the_guilds_firm_bid_check_answers_as_before(maker):
    from agentvault_registry.routers import guild
    seed = await _seed(maker)
    await _grant(maker, seed.agent, f"org:{seed.org}", ["guild.post_for_org"])
    async with maker() as db:
        assert await guild._org_bid_grant_exists(db, seed.agent, seed.org) is False
    await _set(maker, seed.agent, f"org:{seed.org}", permissions=["guild.post_for_org", "guild.bid_for_org"])
    async with maker() as db:
        assert await guild._org_bid_grant_exists(db, seed.agent, seed.org) is True


# ─────────────────────────────── 2 and 3. the door's orders ───────────────────────────────

@pytest.fixture
def door(monkeypatch):
    from agentvault_registry.routers import guild
    from agentvault_registry.routers import org_commission as oc
    from agentvault_registry.services import admin_audit, escrow, guild_live_card, jurisdiction
    from agentvault_registry.services.idempotency import cache
    from agentvault_registry.services.exchange_service import mover
    d = types.SimpleNamespace(oc=oc, deposits=[], payouts=[])

    async def _nothing(*a, **k):
        return None

    async def _lookup(scope, key, body, principal=None):
        return None, None

    async def _balance(did):
        return Decimal(1000)

    async def _deposit(did, amount, oid, *a, **k):
        d.deposits.append((did, str(amount), oid))

    real_moved = escrow.moved_under

    async def _moved(db, refs):                  # the ledger's rows: asked for a sent order id, a short balance, a used-up limit
        refs = list(refs)
        if not all(r.endswith((":hold", ":hold_back")) for r in refs):
            return await real_moved(db, refs)    # a payout's references: the held payout tests stub what is under this
        return {f"guildref:{o}:hold": Decimal(a) for _, a, o in d.deposits if f"guildref:{o}:hold" in refs}
    monkeypatch.setattr(escrow, "moved_under", _moved)
    async def _payout(db, did, amount, oid, ref):
        d.payouts.append((did, str(amount), oid, ref))
    monkeypatch.setenv("ORG_AGENT_COMMISSION_ENABLED", "true")
    monkeypatch.setenv("GUILD_ENABLED", "true")
    monkeypatch.setattr(cache, "idempotency_lookup", _lookup)
    monkeypatch.setattr(cache, "idempotency_store", _nothing)
    monkeypatch.setattr(mover, "agent_balance", _balance)
    monkeypatch.setattr(jurisdiction, "check_jurisdiction", _nothing)
    monkeypatch.setattr(guild.guild_escrow, "escrow_deposit", _deposit)
    monkeypatch.setattr(guild.guild_escrow, "escrow_payout", _payout)
    monkeypatch.setattr(guild, "_emit", lambda *a, **k: None)
    monkeypatch.setattr(guild, "_notify_owners", lambda *a, **k: None)
    monkeypatch.setattr(guild, "_refund_all_stakes", _nothing)
    monkeypatch.setattr(guild.guild_contract_mirror, "sync_from_order", _nothing)
    monkeypatch.setattr(guild_live_card, "refresh_soon", lambda *a, **k: None)
    monkeypatch.setattr(admin_audit, "log_admin_action", _nothing)
    return d


async def _agent_post(door, maker, seed, bounty, key, did=None):
    async with maker() as db:
        return await door.oc.post_org_order(
            door.oc.OrgAgentOrderCreate(title="t", bounty=str(bounty)), org_id=seed.org, idempotency_key=key,
            agent=types.SimpleNamespace(did=did or seed.agent, organization_id=seed.org), db=db)


async def _events(maker, oid):
    async with maker() as s:
        return [tuple(r) for r in (await s.execute(text(
            "SELECT event_type, actor_did FROM guild_order_events WHERE order_id = :o ORDER BY seq"), {"o": oid})).all()]


async def test_the_agents_post_is_the_treasurys_order_and_its_event_names_the_agent(maker, door):
    seed = await _seed(maker)
    await _grant(maker, seed.agent, f"org:{seed.org}", ["guild.post_for_org"])
    res = await _agent_post(door, maker, seed, 6, "k-1")
    async with maker() as s:
        poster = (await s.execute(text("SELECT poster_did FROM guild_work_orders WHERE id = :o"),
                                  {"o": res["order_id"]})).scalar()
    assert poster == seed.treasury and res["commissioned_by"] == seed.agent
    assert await _events(maker, res["order_id"]) == [("posted", seed.agent)]
    assert [(did, Decimal(amt), oid) for did, amt, oid in door.deposits] == [(seed.treasury, Decimal(6), res["order_id"])]


async def test_the_day_budget_counts_the_agent_doors_orders(maker, door):
    seed = await _seed(maker, {"procurement_limit_day": "10"})
    await _grant(maker, seed.agent, f"org:{seed.org}", ["guild.post_for_org"])
    await _agent_post(door, maker, seed, 6, "k-1")
    with pytest.raises(HTTPException) as e:
        await _agent_post(door, maker, seed, 6, "k-2")
    assert e.value.status_code == 403
    assert e.value.detail.startswith("the organization's budget is 10 a day: 6 is committed in the last 24 h")


async def test_an_agents_own_limit_binds_it_at_the_door(maker, door):
    seed = await _seed(maker)
    async with maker() as s:
        await s.execute(text("UPDATE organizations SET settings = CAST(:s AS JSON) WHERE id = :o"),
                        {"s": f'{{"procurement_limits": {{"{seed.agent}": "5"}}}}', "o": seed.org})
        await s.commit()
    await _grant(maker, seed.agent, f"org:{seed.org}", ["guild.post_for_org"])
    with pytest.raises(HTTPException) as e:
        await _agent_post(door, maker, seed, 6, "k-1")
    assert e.value.status_code == 403 and e.value.detail.startswith("procurement limit 5 for this agent: this draw is 6.")
    assert (await _agent_post(door, maker, seed, 5, "k-2"))["status"] == "open"


async def test_the_agents_cancel_refunds_the_treasury_and_names_the_agent(maker, door):
    seed = await _seed(maker)
    await _grant(maker, seed.agent, f"org:{seed.org}", ["guild.post_for_org"])
    res = await _agent_post(door, maker, seed, 6, "k-1")
    async with maker() as db:
        out = await door.oc.cancel_org_order(org_id=seed.org, oid=res["order_id"],
                                             agent=types.SimpleNamespace(did=seed.agent, organization_id=seed.org),
                                             db=db, body=door.oc.OrgOrderCancelIn(reason="scope changed"))
    assert out["status"] == "cancelled"
    assert [(did, Decimal(amt), oid, ref) for did, amt, oid, ref in door.payouts] == [
        (seed.treasury, Decimal(6), res["order_id"], "refund")]
    # V0677 77-B2: the refund's own record follows the cancel once the money moved (routers/guild._refunded)
    assert await _events(maker, res["order_id"]) == [("posted", seed.agent), ("cancelled", seed.agent), ("refunded", seed.agent)]


async def test_an_agent_of_the_organization_without_the_grant_cannot_post(maker, door):
    seed = await _seed(maker)
    await _grant(maker, seed.agent, f"org:{seed.org}", ["guild.post_for_org"])
    with pytest.raises(HTTPException) as e:
        await _agent_post(door, maker, seed, 6, "k-1", did=seed.other)
    assert e.value.status_code == 403 and "guild.post_for_org grant" in e.value.detail
    async with maker() as s:
        assert (await s.execute(text("SELECT count(*) FROM guild_work_orders"))).scalar() == 0


# ─────────────────────────────── 4. a held payout's two endings ───────────────────────────────

REMOTE = "did:theprotocol:asia.test:remote-worker"


class _LedgerAndStore:
    """What an ending asks first (V0687 87-SP2): the ledger shows the units of every held payout leaving the escrow for the agent it is held
    with, and nothing else, and this registry keeps nothing under the transfer's key."""
    base_url, api_prefix = "http://teg", "/api/v1"

    def __init__(self, maker):
        self.maker, self._client = maker, self

    async def get(self, name):
        return None

    async def post(self, url, json=None, **kw):
        import httpx
        from agentvault_registry.config import settings
        async with self.maker() as s:
            held = (await s.execute(text("SELECT order_id, payload, created_at FROM guild_order_events WHERE event_type = 'xf_stage_retained'"))).all()
        rows = [{"transaction_id": f"t-{oid}", "sender": settings.TEG_SYSTEM_TREASURY_DID, "receiver": said["stage_agent"], "amount": said["amount"],
                 "fee": "0", "status": "completed", "type": "reward_fund_guild_settle", "at": at.isoformat(), "attached_message":
                 f"ref:guildref:{oid}:{'xfd_stage' if said.get('leg') else 'xf_stage'}:n1|via:treasury"} for oid, said, at in held]
        if url.endswith("/admin/forensics/rows") and "sent_with_memo" in json:      # 91-AR: asked by the order's note
            said = {"sent": [], "rows": [], "sent_truncated": False}
        elif url.endswith("/admin/forensics/rows"):
            said = {"rows": [r for r in rows if r["attached_message"] in json["attached_messages"]], "missing_ids": [], "fee_collector": "fees",
                    "messages_truncated": False}
        else:
            assert url.endswith("/admin/forensics/outflows"), url
            said = {"limit": 200, "accounts": [{**a, "truncated": False, "rows": [r for r in rows if r["sender"] == a["agent_id"]]}
                                               for a in json["accounts"]]}
        return httpx.Response(200, json=said, request=httpx.Request("POST", url))


@pytest.fixture
def held(monkeypatch, maker, door):
    """A remote worker's payout held with the commissioning agent: the transfer and the treasury's remit recorded."""
    from agentvault_registry import teg_client
    from agentvault_registry.background_tasks import leader
    from agentvault_registry.routers import guild
    from agentvault_registry.services import org_treasury
    import httpx
    h = types.SimpleNamespace(posts=[], remits=[], answer=None, delay=0.0)
    asked = _LedgerAndStore(maker)

    async def _redis():
        return asked
    monkeypatch.setattr(teg_client, "get_teg_client", lambda: asked)
    monkeypatch.setattr(leader, "get_redis", _redis)

    class _Resp:
        def __init__(self, status_code, body):
            self.status_code, self._body = status_code, body
            self.text = json.dumps(body)

        def json(self):
            return self._body

    class _Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, headers=None, content=None):
            if json is None and content is not None:   # V0680 79-RB: a settlement sends its exact bytes (content=), with its marker
                import json as _j; json = _j.loads(content)
            h.posts.append((url, json, headers))
            await asyncio.sleep(h.delay)
            return h.answer or _Resp(200, {"status": "completed"})

    async def _remit(db, *, org_id, agent_did, amount, idempotency_key):
        h.remits.append((org_id, agent_did, Decimal(str(amount)), idempotency_key))
        await asyncio.sleep(h.delay)
        return {"ok": True}

    async def _stake(*a, **k):
        return None
    monkeypatch.setattr(httpx, "AsyncClient", _Client)
    monkeypatch.setattr(org_treasury, "remit_agent_to_org", _remit)
    monkeypatch.setattr(guild, "_resolve_worker_stake", _stake)
    h.Resp = _Resp
    return h


async def _claim_event(maker, oid, seq, event, payload):
    async with maker() as s:
        await s.execute(text(
            "INSERT INTO guild_order_events (order_id, seq, event_type, actor_did, payload, created_at) "
            "VALUES (:o, :s, :t, 'did:x:poster', CAST(:p AS JSONB), now() - interval '1 hour')"),
            {"o": oid, "s": seq, "t": event, "p": json.dumps(payload)})
        await s.commit()


async def _held_order(maker, seed, *, stage_agent, status="disputed", amount="9.75", leg=None, claim=None):
    """An order of the organization whose remote payout is held with `stage_agent` (as verify and the reaper leave it)."""
    oid = f"gwo_{uuid.uuid4().hex[:24]}"
    async with maker() as s:
        await s.execute(text(
            "INSERT INTO guild_work_orders (id, poster_did, title, bounty, currency, fee_bps, status, worker_did, "
            "worker_home_registry) VALUES (:i, :p, 't', 10, 'ECU', 250, :st, :w, 'https://asia.example')"),
            {"i": oid, "p": seed.treasury, "st": status, "w": REMOTE})
        if claim is not None:       # the claim of the try that is held, before the word that it is held
            await s.execute(text(
                "INSERT INTO guild_order_events (order_id, seq, event_type, actor_did, payload, created_at) "
                "VALUES (:o, 0, :t, :a, CAST(:p AS JSONB), now() - interval '1 hour')"),
                {"o": oid, "a": stage_agent, "t": "resolving" if claim.get("via") else "settling", "p": json.dumps(claim)})
        await s.execute(text(
            "INSERT INTO guild_order_events (order_id, seq, event_type, actor_did, payload) "
            "VALUES (:o, 1, 'xf_stage_retained', :a, CAST(:p AS JSONB))"),
            {"o": oid, "a": stage_agent, "p": json.dumps({"amount": amount, "stage_agent": stage_agent, "held_for": "admin",
                                                          **({"leg": leg} if leg else {})})})
        await s.commit()
    return oid


async def _end(door, maker, seed, oid, ending, did=None):
    req = types.SimpleNamespace(headers={"Authorization": "Bearer the-agents-own-token"})
    async with maker() as db:
        return await door.oc.end_held_payout(door.oc.OrgHeldPayoutIn(ending=ending), request=req, org_id=seed.org, oid=oid,
                                             agent=types.SimpleNamespace(did=did or seed.agent, organization_id=seed.org),
                                             db=db)


async def _order_row(maker, oid):
    async with maker() as s:
        return (await s.execute(text("SELECT status, fee_charged FROM guild_work_orders WHERE id = :o"), {"o": oid})).first()


async def test_a_replay_sends_the_held_payout_under_its_own_key_and_settles_the_order(maker, door, held):
    seed = await _seed(maker)
    await _grant(maker, seed.agent, f"org:{seed.org}", ["guild.post_for_org"])
    oid = await _held_order(maker, seed, stage_agent=seed.agent)
    out = await _end(door, maker, seed, oid, "replay")
    assert out["status"] == "settled"
    (url, body, headers), = held.posts
    assert headers["Idempotency-Key"] == f"guild-{oid}-xfsettle" and headers["Authorization"] == "Bearer the-agents-own-token"
    assert body["receiver_did"] == REMOTE and Decimal(body["amount"]) == Decimal("9.75")
    status, fee = await _order_row(maker, oid)
    assert status == "settled" and Decimal(str(fee)) == Decimal("0.25")
    assert [e for e, _a in await _events(maker, oid)] == ["xf_stage_retained", "held_payout_ending", "settled"]
    with pytest.raises(HTTPException) as e:
        await _end(door, maker, seed, oid, "replay")
    assert e.value.status_code == 409


async def test_a_return_gives_the_held_units_to_the_treasury_and_closes_the_order_unpaid(maker, door, held):
    seed = await _seed(maker)
    await _grant(maker, seed.agent, f"org:{seed.org}", ["guild.post_for_org"])
    oid = await _held_order(maker, seed, stage_agent=seed.agent)
    out = await _end(door, maker, seed, oid, "return")
    assert out["status"] == "cancelled" and held.posts == []
    assert held.remits == [(seed.org, seed.agent, Decimal("9.75"), f"guild-{oid}-held-return")]
    assert (await _order_row(maker, oid))[0] == "cancelled"
    assert [e for e, _a in await _events(maker, oid)] == ["xf_stage_retained", "held_payout_ending", "stage_returned", "refunded"]
    # the rest of the bounty (the settle's fee) never left the escrow: the treasury gets it too, all 10, nothing twice
    assert [(d, Decimal(a), ref) for d, a, _o, ref in door.payouts] == [(seed.treasury, Decimal("0.25"), "held_return_rest")]
    assert sum(r[2] for r in held.remits) + sum(Decimal(a) for _d, a, _o, _r in door.payouts) == Decimal(10)


async def test_a_held_rulings_share_returned_gives_the_treasury_the_whole_bounty(maker, door, held):
    seed = await _seed(maker)
    await _grant(maker, seed.agent, f"org:{seed.org}", ["guild.post_for_org"])
    oid = await _held_order(maker, seed, stage_agent=seed.agent, status="resolving", amount="6", leg="dispute_payout")
    async with maker() as s:
        await s.execute(text("UPDATE guild_work_orders SET resolved_worker_amt = 6, resolved_poster_amt = 4 WHERE id = :o"),
                        {"o": oid})
        await s.commit()
    await _end(door, maker, seed, oid, "return")
    assert [(a, k) for _o, _d, a, k in held.remits] == [(Decimal(6), f"guild-{oid}-held-return")]
    assert [(d, Decimal(a), ref) for d, a, _o, ref in door.payouts] == [(seed.treasury, Decimal(4), "held_return_rest")]


async def test_a_held_payouts_agent_gives_it_back_after_its_grant_is_revoked_and_with_the_switch_off(maker, door, held,
                                                                                                    monkeypatch):
    seed = await _seed(maker)
    await _grant(maker, seed.agent, f"org:{seed.org}", ["guild.post_for_org"])
    oid = await _held_order(maker, seed, stage_agent=seed.agent)
    await _set(maker, seed.agent, f"org:{seed.org}", revoked_at=NOW)
    monkeypatch.setenv("ORG_AGENT_COMMISSION_ENABLED", "false")
    assert (await _end(door, maker, seed, oid, "return"))["status"] == "cancelled"


async def test_the_first_ending_is_the_orders_a_retry_of_it_passes_the_other_is_refused(maker, door, held):
    seed = await _seed(maker)
    await _grant(maker, seed.agent, f"org:{seed.org}", ["guild.post_for_org"])
    oid = await _held_order(maker, seed, stage_agent=seed.agent)
    held.answer = held.Resp(503, {"detail": "unavailable"})
    with pytest.raises(HTTPException) as e:
        await _end(door, maker, seed, oid, "replay")
    assert e.value.status_code == 502 and (await _order_row(maker, oid))[0] == "disputed"     # still held
    with pytest.raises(HTTPException) as e:
        await _end(door, maker, seed, oid, "return")
    assert e.value.status_code == 409 and "being ended by replay" in e.value.detail
    assert held.remits == []
    held.answer = None
    assert (await _end(door, maker, seed, oid, "replay"))["status"] == "settled"
    assert [e for e, _a in await _events(maker, oid)] == ["xf_stage_retained", "held_payout_ending", "held_payout_ending", "settled"]      # each attempt says so


async def test_two_endings_at_once_one_is_refused(maker, door, held, monkeypatch):
    from agentvault_registry.routers import guild
    seed = await _seed(maker)
    await _grant(maker, seed.agent, f"org:{seed.org}", ["guild.post_for_org"])
    oid = await _held_order(maker, seed, stage_agent=seed.agent)
    audit = guild._audit

    async def _slow_claim(db, o, seq, etype, actor, payload):
        if etype == "held_payout_ending":
            await asyncio.sleep(0.3)          # the window a second request would pass its checks through without the lock
        return await audit(db, o, seq, etype, actor, payload)
    monkeypatch.setattr(guild, "_audit", _slow_claim)
    results = await asyncio.gather(_end(door, maker, seed, oid, "replay"), _end(door, maker, seed, oid, "return"),
                                   return_exceptions=True)
    ended = [r for r in results if isinstance(r, dict)]
    refused = [r for r in results if isinstance(r, HTTPException)]
    assert len(ended) == 1 and len(refused) == 1 and refused[0].status_code == 409, results
    assert len(held.posts) + len(held.remits) == 1          # the agent's units moved once


async def test_only_the_agent_holding_the_payout_ends_it_and_only_while_it_is_held(maker, door, held):
    seed = await _seed(maker)
    for did in (seed.agent, seed.other):
        await _grant(maker, did, f"org:{seed.org}", ["guild.post_for_org"])
    oid = await _held_order(maker, seed, stage_agent=seed.agent)
    with pytest.raises(HTTPException) as e:
        await _end(door, maker, seed, oid, "replay", did=seed.other)
    assert e.value.status_code == 409 and e.value.detail == "no payout of this order is held with this agent"
    settled = await _held_order(maker, seed, stage_agent=seed.agent, status="settled")
    with pytest.raises(HTTPException) as e:
        await _end(door, maker, seed, settled, "return")
    assert e.value.status_code == 409 and "no payout of it is held" in e.value.detail
    assert held.posts == [] and held.remits == []


@pytest.mark.parametrize("claim,noted", [({"note": True}, True), ({}, False), (None, False)],
                         ids=["its claim said it", "a claim from before", "no claim"])
async def test_a_held_payout_is_replayed_with_the_body_its_first_try_sent(maker, door, held, claim, noted):
    """91-AR: the transfer's key keeps the body, so a replay sends the note only where the claim of the held try said it."""
    seed = await _seed(maker)
    await _grant(maker, seed.agent, f"org:{seed.org}", ["guild.post_for_org"])
    oid = await _held_order(maker, seed, stage_agent=seed.agent, claim=claim)
    await _end(door, maker, seed, oid, "replay")
    (_url, body, _headers), = held.posts
    assert body.get("message") == (f"guildref:{oid}:xf" if noted else None)


async def test_what_a_claim_says_about_the_note_follows_every_earlier_claim_of_its_leg(maker):
    """91-AR: every try of one payment sends one body. A claim from before the note, however old, keeps the later tries of its
    leg without it; the other leg and a split's own claim say nothing about it."""
    from agentvault_registry.services import held_payout as hp
    seed = await _seed(maker)
    oid = await _held_order(maker, seed, stage_agent=seed.agent)

    async def said():
        async with maker() as s:
            return await hp.claim_note(s, oid, hp.SETTLE), await hp.claim_note(s, oid, hp.DISPUTE_PAYOUT)
    yes = {"note": True}
    assert await said() == (yes, yes)                                    # no claim yet
    await _claim_event(maker, oid, 2, "settling", {"note": True})
    await _claim_event(maker, oid, 3, "resolving", {})                   # a split's claim: nothing is sent under this key
    assert await said() == (yes, yes)
    await _claim_event(maker, oid, 4, "settling", {})
    assert await said() == ({}, yes)
    await _claim_event(maker, oid, 5, "resolving", {"via": hp.DISPUTE_PAYOUT})
    assert await said() == ({}, {})


async def test_a_held_dispute_share_replayed_also_pays_the_organizations_share(maker, door, held):
    seed = await _seed(maker)
    await _grant(maker, seed.agent, f"org:{seed.org}", ["guild.post_for_org"])
    oid = await _held_order(maker, seed, stage_agent=seed.agent, status="resolving", amount="6", leg="dispute_payout")
    async with maker() as s:
        await s.execute(text("UPDATE guild_work_orders SET resolved_worker_amt = 6, resolved_poster_amt = 4 WHERE id = :o"),
                        {"o": oid})
        await s.commit()
    await _end(door, maker, seed, oid, "replay")
    (_url, _body, headers), = held.posts
    assert headers["Idempotency-Key"] == f"guild-{oid}-xfdispute"
    assert [(d, Decimal(a), ref) for d, a, _o, ref in door.payouts] == [(seed.treasury, Decimal(4), "split_poster")]
