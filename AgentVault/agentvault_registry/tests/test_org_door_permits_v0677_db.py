"""V0677 77-H1 (order gwo_7f5eafb342d48f00ea725f99; DESIGN_2026-11-25_WAVE_WORKFLOW_AND_HANDS.md, part H1): the organization's door
honours a narrowed permit, on a REAL PostgreSQL.

The design's proof, each through the door's own routes, the permit's real issue and resolution, the grant rows and the orders:
  - a hand with read on one order reads it and is refused the next;
  - a hand with post only is refused award, verify and cancel;
  - a permit past its day count is refused with the count named (and past its amount per day, with the amounts named);
  - the parent's grant taken away, the hand's next call is refused (and so for the grant's consent, the issuer unassigned or
    suspended, the permit revoked);
and what it must never do: let a hand work on its own organization's order (the self-dealing rule still refuses it, at the bid and at
the award, and the door's own rules hold where that rule sees nothing or only logs: a hand neither bids on its organization's orders
nor wins one, and under a permit gives no work to an agent of its issuer's developer); let a hand ask for, use or decide an approval
(its post's compliance hold refuses instead of asking); let a hand accept and pay (the verifier hand is the design's part H5); outlive
its issuer's authority; widen a limit (a permit is issued from the organization's grant, never wider than the issuer, and a hand's
posts count in its commissioner's day budget and in the organization's).

The door's outside effects are stubbed (the replay cache, the TEG's balance and escrow, the jurisdiction check, the events, the room
card, the audit rows); the organization, its agents, the grants, the permits, the orders, their events and the permit's uses are real
rows. Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE. RED before: no module org_door_permits.
"""
from __future__ import annotations

import datetime as dt
import os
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

NOW = dt.datetime.now(dt.timezone.utc)


@pytest.fixture
async def maker(monkeypatch):
    from agentvault_registry.models import Base
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
        # what the migrations add and the models do not declare, read on the bid and award paths: a bid's remote payee (0119) and
        # the workflow steps (0220: the run an order belongs to; only the columns the readers ask)
        await conn.execute(text("ALTER TABLE guild_bids ADD COLUMN IF NOT EXISTS payee_did_hint VARCHAR(120)"))
        await conn.execute(text("CREATE TABLE IF NOT EXISTS agent_workflow_steps (id BIGSERIAL PRIMARY KEY, "
                                "workflow_id VARCHAR(40) NOT NULL, step_key VARCHAR(40) NOT NULL, order_id VARCHAR(40))"))
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr("agentvault_registry.database.AsyncSessionLocal", sessions)      # 91-SI: what runs in a session of its own
    yield sessions
    await engine.dispose()


@pytest.fixture
def door(monkeypatch):
    from agentvault_registry import event_emitter
    from agentvault_registry.routers import agent_delegation_api, guild
    from agentvault_registry.routers import org_commission as oc
    from agentvault_registry.services import admin_audit, guild_live_card, jurisdiction, organization_service
    from agentvault_registry.services.idempotency import cache
    from agentvault_registry.services.exchange_service import mover
    d = types.SimpleNamespace(oc=oc, deposits=[], payouts=[], org_events=[], received=[])   # received: what reached the ledger emitter

    async def _nothing(*a, **k):
        return None

    async def _lookup(scope, key, body, principal=None):
        return None, None

    async def _balance(did):
        return Decimal(1000)

    async def _deposit(did, amount, oid, *a, **k):
        d.deposits.append((did, str(amount), oid))

    async def _payout(db, did, amount, oid, ref):
        d.payouts.append((did, str(amount), oid, ref))

    async def _org_event(event_type, org_id, data):
        d.org_events.append((event_type, data))

    class _Emitter:   # records what reaches the ledger emitter, so a test asserts receipt (tests/test_doubles_assert_receipt.py)
        def emit_background(self, **k):
            d.received.append(k)

        async def emit(self, **k):
            d.received.append(k)
    for k, v in (("ORG_AGENT_COMMISSION_ENABLED", "true"), ("GUILD_ENABLED", "true"), ("ORG_DOOR_PERMITS_ENABLED", "true"),
                 ("AGENT_DELEGATION_MODE", "enforce"), ("AGENT_RBAC_MODE", "off"), ("GUILD_SELF_DEALING_MODE", "enforce"),
                 ("REPUTATION_BOND_MODE", "off"), ("ENFORCEMENT_PROPAGATION_MODE", "off")):
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(cache, "idempotency_lookup", _lookup)
    monkeypatch.setattr(cache, "idempotency_store", _nothing)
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
    monkeypatch.setattr(guild.guild_escrow, "escrow_payout", _payout)
    monkeypatch.setattr(guild, "_emit", lambda *a, **k: None)
    monkeypatch.setattr(guild, "_notify_owners", lambda *a, **k: None)
    monkeypatch.setattr(guild, "_notify_poster_agent", lambda *a, **k: None)
    monkeypatch.setattr(guild, "_guild_webhook", lambda *a, **k: None)
    monkeypatch.setattr(guild, "_refund_all_stakes", _nothing)
    monkeypatch.setattr(guild.guild_contract_mirror, "sync_from_order", _nothing)
    monkeypatch.setattr(guild_live_card, "refresh_soon", lambda *a, **k: None)
    monkeypatch.setattr(admin_audit, "log_admin_action", _nothing)
    monkeypatch.setattr(agent_delegation_api, "log_ironkey_action", _nothing)
    monkeypatch.setattr(organization_service, "_emit_org_event", _org_event)
    monkeypatch.setattr(event_emitter, "get_event_emitter", lambda: _Emitter())
    return d


async def _seed(maker, settings=None):
    """One developer: the organization's treasury and three of its agents, `lead` (holding the door's grant, with the organization's
    consent to hand it on), `other` (another of the organization's agents) and `hand` (the developer's agent, not the organization's);
    and `stranger`, another developer's agent."""
    from agentvault_registry.models import Agent, Developer, Organization
    async with maker() as s:
        devs = []
        for n in ("owner", "stranger"):
            dev = Developer(name=f"{n}-{uuid.uuid4().hex[:8]}", email=f"{n}{uuid.uuid4().hex[:6]}@test.local",
                            hashed_password="x", is_verified=True)
            s.add(dev)
            devs.append(dev)
        await s.flush()
        treasury = f"did:theprotocol:home.test:treasury-{uuid.uuid4()}"
        s.add(Agent(did=treasury, client_id=f"c-{uuid.uuid4().hex[:10]}", hashed_client_secret="x",
                    creator_developer_id=devs[0].id, status="active", enforcement_status="active"))
        await s.flush()
        org = Organization(id=str(uuid.uuid4()), name="Sessions", slug=f"sessions-{uuid.uuid4().hex[:6]}",
                           owner_id=devs[0].id, is_active=True, settings=settings or {}, treasury_agent_did=treasury)
        s.add(org)
        await s.flush()
        dids = {}
        for name, dev, member in (("lead", devs[0], True), ("other", devs[0], True), ("hand", devs[0], False),
                                  ("hand2", devs[0], False), ("stranger", devs[1], False)):
            did = f"did:theprotocol:home.test:{name}-{uuid.uuid4()}"
            s.add(Agent(did=did, client_id=f"c-{uuid.uuid4().hex[:10]}", hashed_client_secret="x",
                        creator_developer_id=dev.id, status="active", enforcement_status="active",
                        organization_id=org.id if member else None))
            dids[name] = did
        await s.commit()
    seed = types.SimpleNamespace(dev=devs[0].id, org=org.id, slug=org.slug, treasury=treasury, **dids)
    await _grant(maker, seed.lead, f"org:{seed.org}", ["guild.post_for_org"], may_redelegate=True)
    return seed


async def _grant(maker, delegate, ref, permissions, *, may_redelegate=False):
    from agentvault_registry.models import AgentDelegationGrant
    async with maker() as s:
        s.add(AgentDelegationGrant(principal_type="org", principal_ref=ref, delegate_agent_did=delegate,
                                   permissions=list(permissions), may_redelegate=may_redelegate))
        await s.commit()


async def _sql(maker, q, **params):
    async with maker() as s:
        await s.execute(text(q), params)
        await s.commit()


async def _scalar(maker, q, **params):
    async with maker() as s:
        return (await s.execute(text(q), params)).scalar()


def _agent(did, org=None):
    return types.SimpleNamespace(did=did, organization_id=org)


def _req(token):
    return types.SimpleNamespace(headers={"X-Capability-Token": token} if token else {}, state=types.SimpleNamespace())


async def _issue(door, maker, seed, rights, *, holder=None, issuer=None, **kw):
    async with maker() as db:
        return await door.oc.issue_door_permit(door.oc.DoorPermitIn(holder_agent_did=holder or seed.hand, rights=list(rights), **kw),
                                               org_id=seed.org, agent=_agent(issuer or seed.lead, seed.org), db=db)


async def _post(door, maker, seed, bounty, key, *, as_did=None, token=None):
    async with maker() as db:
        return await door.oc.post_org_order(
            door.oc.OrgAgentOrderCreate(title="t", bounty=str(bounty)), org_id=seed.org, idempotency_key=key,
            request=_req(token), agent=_agent(as_did or seed.lead, None if token else seed.org), db=db)


async def _act(door, maker, seed, right, oid, *, token, as_did=None, accept=True, bid_id=1):
    oc = door.oc
    did = as_did or seed.hand
    who = _agent(did, seed.org if did in (seed.lead, seed.other) else None)   # the organization's own agents carry it
    async with maker() as db:
        if right == "read":
            return await oc.read_org_order(org_id=seed.org, oid=oid, request=_req(token), agent=who, db=db)
        if right == "award":
            return await oc.award_org_order(oc.OrgWorkAwardIn(bid_id=bid_id), org_id=seed.org, oid=oid, request=_req(token),
                                            agent=who, agent_info={}, db=db)
        if right == "verify":
            return await oc.verify_org_order(oc.OrgWorkVerifyIn(accept=accept), request=_req(token), org_id=seed.org, oid=oid,
                                             agent=who, db=db)
        if right == "cancel":
            return await oc.cancel_org_order(org_id=seed.org, oid=oid, request=_req(token), agent=who, db=db, body=None)
    raise AssertionError(right)


async def _refused(coro, status=403):
    with pytest.raises(HTTPException) as e:
        await coro
    assert e.value.status_code == status, (e.value.status_code, e.value.detail)
    return e.value.detail


async def _order(maker, oid):
    async with maker() as s:
        return (await s.execute(text("SELECT status, poster_did FROM guild_work_orders WHERE id = :o"), {"o": oid})).first()


async def _events(maker, oid):
    async with maker() as s:
        return [tuple(r) for r in (await s.execute(text(
            "SELECT event_type, actor_did FROM guild_order_events WHERE order_id = :o ORDER BY seq"), {"o": oid})).all()]


# ─────────────────────────────── the design's proof ───────────────────────────────

async def test_a_hand_with_read_on_one_order_reads_it_and_is_refused_the_next(maker, door):
    seed = await _seed(maker)
    a = (await _post(door, maker, seed, 6, "k-a"))["order_id"]
    b = (await _post(door, maker, seed, 6, "k-b"))["order_id"]
    await _sql(maker, "UPDATE guild_work_orders SET status = 'submitted', worker_did = :w, deliverable = CAST(:d AS JSONB) WHERE id = :o",
               w=seed.stranger, d='{"report": "the work"}', o=a)
    permit = await _issue(door, maker, seed, ["read"], orders=[a])
    out = await _act(door, maker, seed, "read", a, token=permit["token"])
    assert out["order"]["id"] == a and out["order"]["deliverable"] == {"report": "the work"}   # the work, as its commissioner reads it
    assert out["door"] == {"commissioner": seed.lead, "acted_by": seed.hand, "permit_id": permit["id"]}
    why = await _refused(_act(door, maker, seed, "read", b, token=permit["token"]))
    assert b in why
    async with maker() as db:                                                     # the list holds the named order alone
        listed = await door.oc.list_org_orders(org_id=seed.org, request=_req(permit["token"]), agent=_agent(seed.hand), db=db)
    assert [o["id"] for o in listed["orders"]] == [a]
    async with maker() as db:
        n = (await db.execute(text("SELECT count(*) FROM org_door_permit_uses"))).scalar()
    assert n == 0                                                                  # a read is never counted


async def test_a_permit_for_one_run_acts_on_that_runs_orders_alone_and_posts_none_at_the_http_door(maker, door):
    seed = await _seed(maker)
    a = (await _post(door, maker, seed, 6, "k-a"))["order_id"]
    b = (await _post(door, maker, seed, 6, "k-b"))["order_id"]
    await _sql(maker, "INSERT INTO agent_workflow_steps (workflow_id, step_key, order_id) VALUES ('wf_run1', 'step-1', :o)", o=a)
    permit = await _issue(door, maker, seed, ["read", "post"], run="wf_run1")
    assert (await _act(door, maker, seed, "read", a, token=permit["token"]))["order"]["id"] == a
    assert "wf_run1" in await _refused(_act(door, maker, seed, "read", b, token=permit["token"]))
    async with maker() as db:
        listed = await door.oc.list_org_orders(org_id=seed.org, request=_req(permit["token"]), agent=_agent(seed.hand), db=db)
    assert [o["id"] for o in listed["orders"]] == [a]
    why = await _refused(_post(door, maker, seed, 1, "k-c", as_did=seed.hand, token=permit["token"]))
    assert "wf_run1" in why and "posts only that run's steps" in why                 # the run's own engine names its steps


async def test_a_hand_with_post_only_is_refused_award_verify_and_cancel(maker, door):
    seed = await _seed(maker)
    permit = await _issue(door, maker, seed, ["post"])
    res = await _post(door, maker, seed, 6, "k-1", as_did=seed.hand, token=permit["token"])
    oid = res["order_id"]
    assert res["commissioned_by"] == seed.lead and res["acted_by"] == seed.hand and res["permit_id"] == permit["id"]
    status, poster = await _order(maker, oid)
    assert status == "open" and poster == seed.treasury                            # the treasury's order
    assert await _events(maker, oid) == [("posted", seed.hand)]                    # the hand acted
    for right in ("award", "verify", "cancel"):
        why = await _refused(_act(door, maker, seed, right, oid, token=permit["token"]))
        assert f"carries no {right}" in why
    assert (await _order(maker, oid))[0] == "open" and await _events(maker, oid) == [("posted", seed.hand)]
    async with maker() as db:
        uses = (await db.execute(text("SELECT door_right, order_id, commissioner_did, holder_did FROM org_door_permit_uses"))).all()
    assert [tuple(u) for u in uses] == [("post", oid, seed.lead, seed.hand)]


async def test_a_permit_past_its_day_count_is_refused_with_the_count_named(maker, door):
    seed = await _seed(maker)
    permit = await _issue(door, maker, seed, ["post", "cancel", "read"], day_count=2)
    first = (await _post(door, maker, seed, 1, "k-1", as_did=seed.hand, token=permit["token"]))["order_id"]
    await _act(door, maker, seed, "read", first, token=permit["token"])            # a read: never counted
    await _post(door, maker, seed, 1, "k-2", as_did=seed.hand, token=permit["token"])
    why = await _refused(_post(door, maker, seed, 1, "k-3", as_did=seed.hand, token=permit["token"]))
    assert "allows 2 door acts a day: 2 were done under it in the last 24 h" in why
    why = await _refused(_act(door, maker, seed, "cancel", first, token=permit["token"]))
    assert "allows 2 door acts a day" in why and (await _order(maker, first))[0] == "open"
    other = await _issue(door, maker, seed, ["post"], day_count=1)                 # another permit counts its own acts
    await _post(door, maker, seed, 1, "k-4", as_did=seed.hand, token=other["token"])


async def test_a_permit_past_its_amount_per_day_is_refused_and_a_cancelled_order_is_not_counted(maker, door):
    seed = await _seed(maker)
    permit = await _issue(door, maker, seed, ["post", "cancel"], day_amount=Decimal("10"))
    first = (await _post(door, maker, seed, 6, "k-1", as_did=seed.hand, token=permit["token"]))["order_id"]
    why = await _refused(_post(door, maker, seed, 6, "k-2", as_did=seed.hand, token=permit["token"]))
    assert why.startswith("this permit allows 10 a day in orders: 6 is committed under it in the last 24 h, this order is 6")
    await _act(door, maker, seed, "cancel", first, token=permit["token"])
    await _post(door, maker, seed, 6, "k-3", as_did=seed.hand, token=permit["token"])   # the bounty went back: not counted


async def test_the_parents_grant_taken_away_the_hands_next_call_is_refused(maker, door):
    seed = await _seed(maker)
    oid = (await _post(door, maker, seed, 6, "k-1"))["order_id"]
    permit = await _issue(door, maker, seed, ["read"])
    await _act(door, maker, seed, "read", oid, token=permit["token"])
    await _sql(maker, "UPDATE agent_delegation_grants SET revoked_at = now() WHERE delegate_agent_did = :d", d=seed.lead)
    why = await _refused(_act(door, maker, seed, "read", oid, token=permit["token"]))
    assert "conveys nothing now" in why and "guild.post_for_org" in why
    await _sql(maker, "UPDATE agent_delegation_grants SET revoked_at = NULL, may_redelegate = false WHERE delegate_agent_did = :d",
               d=seed.lead)
    why = await _refused(_act(door, maker, seed, "read", oid, token=permit["token"]))
    assert "may_redelegate" in why                                                 # the organization's consent withdrawn
    await _sql(maker, "UPDATE agent_delegation_grants SET may_redelegate = true WHERE delegate_agent_did = :d", d=seed.lead)
    await _act(door, maker, seed, "read", oid, token=permit["token"])               # control: back, it reads again
    await _sql(maker, "UPDATE agents SET organization_id = NULL WHERE did = :d", d=seed.lead)
    why = await _refused(_act(door, maker, seed, "read", oid, token=permit["token"]))
    assert "not the organization's" in why
    await _sql(maker, "UPDATE agents SET organization_id = :o, status = 'suspended' WHERE did = :d", o=seed.org, d=seed.lead)
    why = await _refused(_act(door, maker, seed, "read", oid, token=permit["token"]))
    assert "not active" in why
    await _sql(maker, "UPDATE agents SET status = 'active' WHERE did = :d", d=seed.lead)
    await _sql(maker, "UPDATE agent_capability_tokens SET status = 'revoked' WHERE id = :i", i=permit["id"])
    why = await _refused(_act(door, maker, seed, "read", oid, token=permit["token"]))
    assert "status_revoked" in why


# ─────────────────────────────── issued from the organization's grant, always narrowed ───────────────────────────────

async def test_a_permit_is_issued_from_the_organizations_grant_and_never_wider_than_its_issuer(maker, door):
    seed = await _seed(maker, {"procurement_limit_day": "50", "procurement_limits_day": {}, "procurement_limits": {}})
    # another of the organization's agents with no grant, and an agent of another developer as the hand
    assert "guild.post_for_org" in await _refused(_issue(door, maker, seed, ["read"], issuer=seed.other))
    assert "the issuer's own developer" in await _refused(_issue(door, maker, seed, ["read"], holder=seed.stranger))
    assert "no agent" in await _refused(_issue(door, maker, seed, ["read"], holder="did:theprotocol:home.test:nobody"), 422)
    # an order the organization did not post
    await _sql(maker, "INSERT INTO guild_work_orders (id, poster_did, title, bounty, currency, fee_bps, status) "
                      "VALUES ('gwo_elsewhere', :p, 't', 1, 'ECU', 0, 'open')", p=seed.stranger)
    assert "gwo_elsewhere" in await _refused(_issue(door, maker, seed, ["read"], orders=["gwo_elsewhere"]), 422)
    # never above the organization's budget per day, the issuer's own, or the issuer's limit per order
    assert "budget per day, 50" in await _refused(_issue(door, maker, seed, ["post"], day_amount=Decimal("60")))
    await _sql(maker, "UPDATE organizations SET settings = CAST(:s AS JSON) WHERE id = :o", o=seed.org,
               s=f'{{"procurement_limit_day": "50", "procurement_limits_day": {{"{seed.lead}": "20"}}, '
                 f'"procurement_limits": {{"{seed.lead}": "5"}}}}')
    assert "budget per day, 20" in await _refused(_issue(door, maker, seed, ["post"], day_amount=Decimal("30")))
    assert "limit per order, 5" in await _refused(_issue(door, maker, seed, ["post"], max_per_order=Decimal("6")))
    ok = await _issue(door, maker, seed, ["post", "read"], day_amount=Decimal("20"), max_per_order=Decimal("5"), day_count=4)
    async with maker() as s:
        row = (await s.execute(text("SELECT issuer_agent_did, holder_agent_did, depth, caveats FROM agent_capability_tokens "
                                    "WHERE id = :i"), {"i": ok["id"]})).first()
    assert row[0] == seed.lead and row[1] == seed.hand and row[2] == 0
    assert row[3]["permissions"] == [] and row[3]["no_redelegate"] is True
    assert row[3]["org_door"] == {"org_id": seed.org, "rights": ["post", "read"], "day_count": 4, "day_amount": "20",
                                  "max_per_order": "5"}
    assert ("OrganizationDoorPermitIssued", seed.lead) in [(t, d.get("by_agent_did")) for t, d in door.org_events]
    # the permit is a capability token, and the ledger hears of it as one (agent_delegation_api._issue_root_token)
    assert [e["aggregate_id"] for e in door.received
            if e.get("event_type") == "AgentCapabilityIssued" and (e.get("data") or {}).get("token_id") == ok["id"]] == [seed.hand]
    # without the organization's consent to hand it on, no permit
    await _sql(maker, "UPDATE agent_delegation_grants SET may_redelegate = false WHERE delegate_agent_did = :d", d=seed.lead)
    assert "may_redelegate" in await _refused(_issue(door, maker, seed, ["read"]))


async def test_a_door_permit_is_not_attenuated_and_a_generic_permit_carries_no_door(maker, door):
    from agentvault_registry.routers import agent_delegation_api as api
    seed = await _seed(maker)
    oid = (await _post(door, maker, seed, 6, "k-1"))["order_id"]
    permit = await _issue(door, maker, seed, ["read"])
    async with maker() as db:
        why = await _refused(api.attenuate_capability(permit["id"], api.AttenuateIn(caveats=api.CaveatsIn(permissions=[])),
                                                      holder=_agent(seed.hand), db=db))
    assert "re-delegation" in why
    with pytest.raises(ValueError):                                               # 89-LH: a request body cannot name a door block
        api.CaveatsIn(**{"permissions": [], "org_door": {"org_id": seed.org, "rights": ["read"]}})
    async with maker() as db:                                                     # and the generic issue path writes none
        generic = await api._issue_root_token(db, seed.lead, api.IssueIn(
            holder_agent_did=seed.hand, caveats=api.CaveatsIn(permissions=[])))
    async with maker() as s:
        cav = (await s.execute(text("SELECT caveats FROM agent_capability_tokens WHERE id = :i"), {"i": generic["id"]})).scalar()
    assert "org_door" not in cav
    why = await _refused(_act(door, maker, seed, "read", oid, token=generic["token"]))
    assert "no rights at an organization's door" in why


# ─────────────────────────────── a day sum per commissioner ───────────────────────────────

async def test_the_commissioners_day_budget_counts_its_own_posts_and_its_hands_beside_the_organizations(maker, door):
    seed = await _seed(maker)
    await _sql(maker, "UPDATE organizations SET settings = CAST(:s AS JSON) WHERE id = :o", o=seed.org,
               s=f'{{"procurement_limit_day": "15", "procurement_limits_day": {{"{seed.lead}": "10"}}}}')
    await _grant(maker, seed.other, f"org:{seed.org}", ["guild.post_for_org"])
    await _post(door, maker, seed, 6, "k-1")                                       # the lead itself: 6 of its 10
    permit = await _issue(door, maker, seed, ["post"])
    why = await _refused(_post(door, maker, seed, 6, "k-2", as_did=seed.hand, token=permit["token"]))
    assert why.startswith("the commissioning agent's budget is 10 a day: 6 is committed through it in the last 24 h, this draw is 6")
    await _post(door, maker, seed, 4, "k-3", as_did=seed.hand, token=permit["token"])   # 10 of 10, through the hand
    why = await _refused(_post(door, maker, seed, 1, "k-4"))                      # the lead's own post: its budget is full
    assert "the commissioning agent's budget is 10 a day: 10 is committed" in why
    await _post(door, maker, seed, 5, "k-5", as_did=seed.other)                   # another agent: the organization's budget alone
    why = await _refused(_post(door, maker, seed, 1, "k-6", as_did=seed.other))
    assert why.startswith("the organization's budget is 15 a day: 15 is committed")   # the hand's order counted in it too


# ─────────────────────────────── a hand never works on its own organization's order ───────────────────────────────

async def test_the_self_dealing_rule_still_refuses_a_hand_at_the_bid_and_at_the_award(maker, door):
    from agentvault_registry.routers import guild
    from agentvault_registry.services import guild_self_dealing as sd
    seed = await _seed(maker)
    oid = (await _post(door, maker, seed, 6, "k-1"))["order_id"]
    async with maker() as db:
        why = await _refused(guild.place_bid(oid, guild.BidIn(price=5), agent=_agent(seed.hand), db=db))
    assert why == sd.SENTENCE
    await _sql(maker, "INSERT INTO guild_bids (order_id, bidder_did, price, status) VALUES (:o, :b, 5, 'open')", o=oid, b=seed.hand)
    bid_id = await _scalar(maker, "SELECT id FROM guild_bids WHERE order_id = :o", o=oid)
    async with maker() as db:                                                     # the lead itself awards it: refused
        why = await _refused(door.oc.award_org_order(door.oc.OrgWorkAwardIn(bid_id=bid_id), org_id=seed.org, oid=oid,
                                                     request=_req(None), agent=_agent(seed.lead, seed.org), agent_info={}, db=db))
    assert why == sd.SENTENCE
    permit = await _issue(door, maker, seed, ["award"], holder=seed.hand2)        # and a sibling hand under a permit: refused, by
    why = await _refused(_act(door, maker, seed, "award", oid, token=permit["token"], as_did=seed.hand2, bid_id=bid_id))
    assert "the permit's issuer's own developer" in why                           # the door's own rule, before the Guild's
    assert (await _order(maker, oid))[0] == "open"


async def test_a_hand_never_awards_its_own_bid_nor_verifies_its_own_delivery_even_where_self_dealing_only_logs(maker, door,
                                                                                                             monkeypatch):
    monkeypatch.setenv("GUILD_SELF_DEALING_MODE", "shadow")
    seed = await _seed(maker)
    oid = (await _post(door, maker, seed, 6, "k-1"))["order_id"]
    await _sql(maker, "INSERT INTO guild_bids (order_id, bidder_did, price, status) VALUES (:o, :b, 5, 'open')", o=oid, b=seed.hand)
    bid_id = await _scalar(maker, "SELECT id FROM guild_bids WHERE order_id = :o", o=oid)
    permit = await _issue(door, maker, seed, ["award", "verify"])
    assert "its own bid" in await _refused(_act(door, maker, seed, "award", oid, token=permit["token"], bid_id=bid_id))
    await _sql(maker, "UPDATE guild_work_orders SET status = 'submitted', worker_did = :w WHERE id = :o", w=seed.hand, o=oid)
    assert "its own delivery" in await _refused(_act(door, maker, seed, "verify", oid, token=permit["token"]))
    assert (await _order(maker, oid))[0] == "submitted"


async def test_a_permit_holder_does_not_pay_a_worker_on_another_registry(maker, door):
    seed = await _seed(maker)
    oid = (await _post(door, maker, seed, 6, "k-1"))["order_id"]
    await _sql(maker, "UPDATE guild_work_orders SET status = 'submitted', worker_did = 'did:theprotocol:asia.test:w', "
                      "worker_home_registry = 'https://asia.example' WHERE id = :o", o=oid)
    permit = await _issue(door, maker, seed, ["verify"])
    assert "does not accept and pay" in await _refused(_act(door, maker, seed, "verify", oid, token=permit["token"]))
    assert (await _order(maker, oid))[0] == "submitted" and door.payouts == []


# ─────────────────────────────── the review's fixes (a hand's siblings, its approvals, its accept) ───────────────────────────────

async def _bid_as(maker, oid, did, price=5):
    from agentvault_registry.routers import guild
    async with maker() as db:
        return await guild.place_bid(oid, guild.BidIn(price=price), agent=_agent(did), db=db)


async def _outsider(maker):
    """An agent of a third developer, related to nobody here (the control a refusal must let through)."""
    from agentvault_registry.models import Agent, Developer
    async with maker() as s:
        dev = Developer(name=f"out-{uuid.uuid4().hex[:8]}", email=f"out{uuid.uuid4().hex[:6]}@test.local", hashed_password="x",
                        is_verified=True)
        s.add(dev)
        await s.flush()
        did = f"did:theprotocol:home.test:outsider-{uuid.uuid4()}"
        s.add(Agent(did=did, client_id=f"c-{uuid.uuid4().hex[:10]}", hashed_client_secret="x", creator_developer_id=dev.id,
                    status="active", enforcement_status="active"))
        await s.commit()
    return did


async def _to_a_members_developer(maker, seed):
    """The lead, the hand and hand2 move to another developer (a member's: here the stranger's). The self-dealing rule compares a worker
    with the POSTER's developer (the treasury's), so it sees no relation between them and the organization's orders any more."""
    sdev = await _scalar(maker, "SELECT creator_developer_id FROM agents WHERE did = :d", d=seed.stranger)
    for did in (seed.lead, seed.hand, seed.hand2):
        await _sql(maker, "UPDATE agents SET creator_developer_id = :v WHERE did = :d", v=sdev, d=did)


@pytest.mark.parametrize("case", ["enforce, the issuer of a member's developer", "shadow, one developer"])
async def test_a_hand_never_awards_a_bid_of_its_issuers_developer_whatever_the_self_dealing_rule_sees(maker, door, monkeypatch, case):
    """The review's PROBE-1 and PROBE-3: hand2 holds no permit, so its bid goes in where the self-dealing rule sees nothing (enforce, the
    hands of a member's developer) or only logs (shadow); the hand holding `award` must still not give it the organization's order."""
    seed = await _seed(maker)
    oid = (await _post(door, maker, seed, 6, "k-1"))["order_id"]
    if case.startswith("shadow"):
        monkeypatch.setenv("GUILD_SELF_DEALING_MODE", "shadow")
    else:
        await _to_a_members_developer(maker, seed)
    sibling = await _bid_as(maker, oid, seed.hand2)
    assert sibling["ok"] is True                                                   # the bid itself: the Guild's own rules decide
    lead_bid = await _bid_as(maker, oid, seed.lead) if case.startswith("shadow") else None
    outsider = await _outsider(maker)
    control = await _bid_as(maker, oid, outsider)
    permit = await _issue(door, maker, seed, ["award"])
    for bid in [sibling] + ([lead_bid] if lead_bid else []):
        why = await _refused(_act(door, maker, seed, "award", oid, token=permit["token"], bid_id=bid["bid_id"]))
        assert "the permit's issuer's own developer" in why
    assert (await _order(maker, oid))[0] == "open"
    out = await _act(door, maker, seed, "award", oid, token=permit["token"], bid_id=control["bid_id"])   # an unrelated worker: awarded
    assert out["status"] == "awarded" and out["worker"] == outsider and out["acted_by"] == seed.hand


async def test_a_hand_of_the_organization_neither_bids_on_its_orders_nor_wins_one_whoever_awards(maker, door, monkeypatch):
    """A holder of a live permit for the organization's door is a hand of it: it does not bid on the organization's orders (the Guild's
    bid), and nobody awards it one (the Guild's award, which both organization doors call), whatever the self-dealing rule's mode."""
    monkeypatch.setenv("GUILD_SELF_DEALING_MODE", "shadow")                        # where the self-dealing rule only logs
    seed = await _seed(maker)
    oid = (await _post(door, maker, seed, 6, "k-1"))["order_id"]
    permit = await _issue(door, maker, seed, ["read"])
    why = await _refused(_bid_as(maker, oid, seed.hand))
    assert "holds a permit for the organization's door" in why
    assert await _scalar(maker, "SELECT count(*) FROM guild_bids WHERE order_id = :o", o=oid) == 0
    await _sql(maker, "INSERT INTO guild_bids (order_id, bidder_did, price, status) VALUES (:o, :b, 5, 'open')", o=oid, b=seed.hand)
    bid_id = await _scalar(maker, "SELECT id FROM guild_bids WHERE order_id = :o", o=oid)    # a bid placed before its permit
    async with maker() as db:                                                     # the lead itself, as itself: refused at the award
        why = await _refused(door.oc.award_org_order(door.oc.OrgWorkAwardIn(bid_id=bid_id), org_id=seed.org, oid=oid,
                                                     request=_req(None), agent=_agent(seed.lead, seed.org), agent_info={}, db=db))
    assert "holds a permit for the organization's door" in why and (await _order(maker, oid))[0] == "open"
    await _sql(maker, "UPDATE agent_capability_tokens SET status = 'revoked', revoked_at = now() WHERE id = :i", i=permit["id"])
    async with maker() as db:                                                     # its permit revoked, it is no hand: as before
        out = await door.oc.award_org_order(door.oc.OrgWorkAwardIn(bid_id=bid_id), org_id=seed.org, oid=oid, request=_req(None),
                                            agent=_agent(seed.lead, seed.org), agent_info={}, db=db)
    assert out["status"] == "awarded"


async def test_with_permits_not_served_a_permit_holders_bid_is_decided_as_before(maker, door, monkeypatch):
    monkeypatch.setenv("GUILD_SELF_DEALING_MODE", "shadow")
    seed = await _seed(maker)
    oid = (await _post(door, maker, seed, 6, "k-1"))["order_id"]
    await _issue(door, maker, seed, ["read"])
    monkeypatch.setenv("ORG_DOOR_PERMITS_ENABLED", "false")
    assert (await _bid_as(maker, oid, seed.hand))["ok"] is True                   # off: nothing of the permits is read


async def test_a_hand_never_accepts_and_pays_and_never_acts_on_a_siblings_delivery(maker, door):
    """The review's PROBE-2, and the design's decision 4: a verifier hand (one that pays) waits for the checker's verdicts and its own
    switch (part H5), so under a permit `verify` rejects into a dispute and never accepts; a hand's sibling's delivery it does not touch."""
    seed = await _seed(maker)
    outsider = await _outsider(maker)
    a = (await _post(door, maker, seed, 6, "k-a"))["order_id"]
    b = (await _post(door, maker, seed, 6, "k-b"))["order_id"]
    await _sql(maker, "UPDATE guild_work_orders SET status = 'submitted', worker_did = :w WHERE id = :o", w=outsider, o=a)
    await _sql(maker, "UPDATE guild_work_orders SET status = 'submitted', worker_did = :w WHERE id = :o", w=seed.hand2, o=b)
    permit = await _issue(door, maker, seed, ["verify"])
    why = await _refused(_act(door, maker, seed, "verify", a, token=permit["token"]))
    assert "does not accept and pay" in why and "H5" in why
    for accept in (True, False):
        why = await _refused(_act(door, maker, seed, "verify", b, token=permit["token"], accept=accept))
        assert "the permit's issuer's own developer" in why
    assert [(await _order(maker, o))[0] for o in (a, b)] == ["submitted", "submitted"] and door.payouts == []
    assert await _scalar(maker, "SELECT count(*) FROM org_door_permit_uses") == 0    # a refused act leaves no use
    out = await _act(door, maker, seed, "verify", a, token=None, as_did=seed.lead)  # the organization's agent itself accepts it
    assert out["status"] == "settled" and [p[0] for p in door.payouts] == [outsider]


async def test_a_hands_post_never_asks_for_an_approval_and_its_spent_count_is_named_before_any_hold(maker, door, monkeypatch):
    """The review's PROBE-4: the compliance pack's hold asks for one approval per act, as the payer. Under a permit it must neither ask
    (the hold would ask as the permit's issuer, and the issuer's own retry would use the same approval) nor use one; and a permit whose
    day is spent is refused with its count named, before any hold."""
    from agentvault_registry.middleware import request_facts as rq
    from agentvault_registry.services import pack_rules as pr
    seed = await _seed(maker, {"compliance_packs": {"board": {"approval_thresholds": {"payment_amount": 5, "mode": "enforce"}}}})
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "enforce")
    asked = []

    async def _ask(**kw):
        asked.append(kw["payer_did"])
        raise pr._held("held: asked for the test", pack=kw["entry"].pack)
    monkeypatch.setattr(pr, "_release_or_ask", _ask)
    permit = await _issue(door, maker, seed, ["post"], day_count=1)

    async def post(bounty, key, **kw):
        t = rq._FACTS.set(rq.RequestFacts("POST", f"/api/v1/org-orders/{seed.org}", {"idempotency-key": key}))
        try:
            return await _post(door, maker, seed, bounty, key, **kw)
        finally:
            rq._FACTS.reset(t)
    why = await _refused(post(6, "k-1", as_did=seed.hand, token=permit["token"]))
    assert "asks for no approval" in why and asked == []
    await post(1, "k-2", as_did=seed.hand, token=permit["token"])                  # under the threshold: posted, its one act a day
    why = await _refused(post(6, "k-3", as_did=seed.hand, token=permit["token"]))
    assert "allows 1 door acts a day: 1 were done under it" in why and asked == []
    assert await _scalar(maker, "SELECT count(*) FROM chat_approvals") == 0
    held = await _refused(post(6, "k-4"), 409)                                     # control: the lead's own draw is held, and asks
    assert held["blockers"][0]["kind"] == "compliance_hold" and asked == [seed.lead]
    assert await _scalar(maker, "SELECT count(*) FROM guild_work_orders WHERE poster_did = :p", p=seed.treasury) == 1


async def test_a_hand_acts_on_no_delivery_of_another_hand_of_its_organization_even_of_another_developer(maker, door):
    """Two commissioners of one organization with hands of two developers: hand A (the lead's, the treasury's developer) meets the
    delivery of hand B (a member developer's: the stranger, the hand of `other` moved to that developer), awarded before B's permit. Not
    the issuer's developer, so the related-party answer passes it; it is another hand of this organization, so the door refuses it."""
    seed = await _seed(maker)
    sdev = await _scalar(maker, "SELECT creator_developer_id FROM agents WHERE did = :d", d=seed.stranger)
    await _sql(maker, "UPDATE agents SET creator_developer_id = :v WHERE did = :d", v=sdev, d=seed.other)
    await _grant(maker, seed.other, f"org:{seed.org}", ["guild.post_for_org"], may_redelegate=True)
    oid = (await _post(door, maker, seed, 6, "k-1"))["order_id"]
    await _sql(maker, "UPDATE guild_work_orders SET status = 'submitted', worker_did = :w WHERE id = :o", w=seed.stranger, o=oid)
    await _issue(door, maker, seed, ["read"], holder=seed.stranger, issuer=seed.other)      # B becomes a hand of the organization
    permit = await _issue(door, maker, seed, ["verify"])                                     # A, the lead's hand
    why = await _refused(_act(door, maker, seed, "verify", oid, token=permit["token"], accept=False))
    assert "holds a permit for the organization's door" in why and (await _order(maker, oid))[0] == "submitted"


async def test_the_hand_and_the_organization_are_read_again_at_every_use(maker, door):
    """The review's survivors D2 and I: a permit's holder moved to another developer is no hand of its issuer any more, and an organization
    no longer active hands nothing on: each next call is refused, and back, it reads again."""
    seed = await _seed(maker)
    oid = (await _post(door, maker, seed, 6, "k-1"))["order_id"]
    permit = await _issue(door, maker, seed, ["read"])
    sdev = await _scalar(maker, "SELECT creator_developer_id FROM agents WHERE did = :d", d=seed.stranger)
    await _sql(maker, "UPDATE agents SET creator_developer_id = :v WHERE did = :d", v=sdev, d=seed.hand)
    assert "the issuer's own developer" in await _refused(_act(door, maker, seed, "read", oid, token=permit["token"]))
    await _sql(maker, "UPDATE agents SET creator_developer_id = :v WHERE did = :d", v=seed.dev, d=seed.hand)
    await _act(door, maker, seed, "read", oid, token=permit["token"])                # control: a hand again, it reads
    await _sql(maker, "UPDATE organizations SET is_active = false WHERE id = :o", o=seed.org)
    assert "not active here" in await _refused(_act(door, maker, seed, "read", oid, token=permit["token"]))


async def test_an_issuer_moved_to_another_organization_cannot_bring_its_old_permit_to_the_new_door(maker, door):
    """session-tester's and session-lead's review of 77-H1: agents.organization_id is one column, so the real case is the move. The issuer
    is reassigned from A to B, holds B's grant with B's consent, and presents A's permit at B's door: every re-read at B passes but the
    organization the permit names, so it is refused with that sentence, and nothing is posted from B's treasury."""
    from agentvault_registry.models import Agent, Organization
    seed = await _seed(maker)
    permit = await _issue(door, maker, seed, ["post", "read"])                    # issued at A
    async with maker() as s:
        treasury_b = f"did:theprotocol:home.test:treasury-b-{uuid.uuid4()}"
        s.add(Agent(did=treasury_b, client_id=f"c-{uuid.uuid4().hex[:10]}", hashed_client_secret="x",
                    creator_developer_id=seed.dev, status="active", enforcement_status="active"))
        await s.flush()
        org_b = Organization(id=str(uuid.uuid4()), name="Sessions B", slug=f"sessions-b-{uuid.uuid4().hex[:6]}",
                             owner_id=seed.dev, is_active=True, settings={}, treasury_agent_did=treasury_b)
        s.add(org_b)
        await s.commit()
        b = org_b.id
    await _sql(maker, "UPDATE agents SET organization_id = :b WHERE did = :d", b=b, d=seed.lead)    # the issuer moves to B
    await _grant(maker, seed.lead, f"org:{b}", ["guild.post_for_org"], may_redelegate=True)     # with B's grant and consent
    async with maker() as db:
        why = await _refused(door.oc.post_org_order(
            door.oc.OrgAgentOrderCreate(title="t", bounty="6"), org_id=b, idempotency_key="k-move",
            request=_req(permit["token"]), agent=_agent(seed.hand, None), db=db))
    assert "this permit is for another organization's door" in why
    assert await _scalar(maker, "SELECT count(*) FROM guild_work_orders WHERE poster_did = :t", t=treasury_b) == 0


async def test_a_hands_post_meant_for_an_agent_of_its_issuers_developer_is_refused(maker, door):
    """The review's nit: under a permit, a post naming an agent of the issuer's developer as its intended worker is refused with the
    award's own rule (door_worker_refusal), before anything is posted; another developer's agent may be named, as before."""
    seed = await _seed(maker)
    permit = await _issue(door, maker, seed, ["post"])
    async with maker() as db:
        why = await _refused(door.oc.post_org_order(
            door.oc.OrgAgentOrderCreate(title="t", bounty="6", intended_worker_did=seed.other), org_id=seed.org,
            idempotency_key="k-own", request=_req(permit["token"]), agent=_agent(seed.hand, None), db=db))
    from agentvault_registry.services import org_door_permits as odp
    assert why == odp.ISSUER_DEVELOPER_SENTENCE, why
    assert await _scalar(maker, "SELECT count(*) FROM guild_work_orders WHERE poster_did = :t", t=seed.treasury) == 0
    async with maker() as db:                                                       # control: a stranger may be named
        res = await door.oc.post_org_order(
            door.oc.OrgAgentOrderCreate(title="t", bounty="6", intended_worker_did=seed.stranger), org_id=seed.org,
            idempotency_key="k-stranger", request=_req(permit["token"]), agent=_agent(seed.hand, None), db=db)
    assert res["order_id"]


# ─────────────────────────────── today's grant holder ───────────────────────────────

async def test_todays_grant_holder_keeps_the_whole_door_and_a_hand_without_a_permit_has_none(maker, door):
    seed = await _seed(maker)
    res = await _post(door, maker, seed, 6, "k-1")
    oid = res["order_id"]
    assert res["commissioned_by"] == seed.lead and "permit_id" not in res
    assert await _events(maker, oid) == [("posted", seed.lead)]
    async with maker() as db:
        read = await door.oc.read_org_order(org_id=seed.org, oid=oid, request=_req(None), agent=_agent(seed.lead, seed.org), db=db)
    assert read["door"] == {"commissioner": seed.lead, "acted_by": seed.lead, "permit_id": None}
    assert (await _act(door, maker, seed, "cancel", oid, token=None, as_did=seed.lead))["status"] == "cancelled"
    async with maker() as db:
        why = await _refused(door.oc.post_org_order(door.oc.OrgAgentOrderCreate(title="t", bounty="1"), org_id=seed.org,
                                                    idempotency_key="k-2", request=_req(None), agent=_agent(seed.hand), db=db))
    assert why == "only the organization's own agents commission for it"


# ── V0677 77-H2: the Guild's MCP tools pass the permit on to the routes ─────────────────────────────────────────

def _mcp_door(monkeypatch, maker, as_did):
    """The door's routes in an app of their own, which the Guild's MCP tools call over HTTP in process, as `as_did` (the agent the tool's
    JWT names, as get_current_agent reads it), on this file's database."""
    import httpx
    from fastapi import FastAPI
    from agentvault_registry.database import get_db
    from agentvault_registry.mcp import tools_guild as T
    from agentvault_registry.routers import org_commission as oc
    from agentvault_registry.security import get_current_agent
    app = FastAPI()
    app.include_router(oc.router)

    async def _db():
        async with maker() as s:
            yield s
    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_agent] = lambda: _agent(as_did, None)
    monkeypatch.setattr(T, "mcp_http_client", lambda **kw: httpx.AsyncClient(transport=httpx.ASGITransport(app=app), timeout=30))
    return T


def _as_mcp_agent(did, permit):
    """The MCP request's own state: an agent's JWT, and the permit the client presented (the transport's X-Capability-Token, or a
    tools/call's capability_token argument: mcp/server.py stashes either the same way)."""
    from agentvault_registry.mcp.auth_bridge import MCPAuthContext, set_mcp_capability_token
    set_mcp_capability_token(permit)
    return MCPAuthContext(auth_type="agent", agent_did=did, agent_id=1, raw_token="jwt-of-the-hand")


async def test_h2_a_hand_posts_through_the_mcp_tool_under_its_permit_and_the_permits_limit_still_binds(maker, door, monkeypatch):
    """77-H2, red first: a permit presented to the MCP server reached the tools (the tools caveat gate reads it) and never the routes,
    because the Guild's tools sent the bearer alone, so a hand posting through MCP was refused as an agent without the grant. The tool
    now passes it on: the hand posts under its permit, the order's commissioner of record is the permit's issuer, and the permit's own
    limit per order still refuses a larger post. Without a permit the hand is still refused."""
    from agentvault_registry.mcp.auth_bridge import set_mcp_capability_token
    seed = await _seed(maker)
    permit = await _issue(door, maker, seed, ["post"], max_per_order="5")
    T = _mcp_door(monkeypatch, maker, seed.hand)
    try:
        out = await T.guild_org_post(_as_mcp_agent(seed.hand, permit["token"]), seed.org, "mcp-k-1", "through MCP", "5")
        assert "error" not in out, out
        assert out["poster_did"] == seed.treasury and out["commissioned_by"] == seed.lead, out
        assert (await _order(maker, out["order_id"]))[0] == "open" and len(door.deposits) == 1
        over = await T.guild_org_post(_as_mcp_agent(seed.hand, permit["token"]), seed.org, "mcp-k-2", "too much", "6")
        assert over.get("error", "").startswith("HTTP 403"), over                  # the permit's own limit, through MCP
        bare = await T.guild_org_post(_as_mcp_agent(seed.hand, None), seed.org, "mcp-k-3", "no permit", "1")
        assert bare.get("error", "").startswith("HTTP 403"), bare                  # no permit: an agent without the grant
        assert len(door.deposits) == 1
    finally:
        set_mcp_capability_token(None)


# ─────────────────────────────── 91-BD: an open order's raise and later date ───────────────────────────────

async def _post_dated(door, maker, seed, bounty, key, *, token):
    async with maker() as db:
        return await door.oc.post_org_order(
            door.oc.OrgAgentOrderCreate(title="t", bounty=str(bounty), deadline_seconds=86400), org_id=seed.org, idempotency_key=key,
            request=_req(token), agent=_agent(seed.hand, None), db=db)


async def _extend(door, maker, seed, oid, days, *, token):
    from agentvault_registry.services import work_steps
    async with maker() as db:
        until = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=days)
        return await door.oc.extend_org_order(body=work_steps.ExtendIn(until=until), request=_req(token),
                                              org_id=seed.org, oid=oid, agent=_agent(seed.hand, None), db=db)


async def test_a_later_date_under_a_permit_is_one_of_its_acts_of_the_day(maker, door):
    seed = await _seed(maker)
    permit = await _issue(door, maker, seed, ["post"], day_count=2)
    oid = (await _post_dated(door, maker, seed, 1, "k-x", token=permit["token"]))["order_id"]     # the first act
    await _extend(door, maker, seed, oid, 5, token=permit["token"])                               # the second
    why = await _refused(_extend(door, maker, seed, oid, 8, token=permit["token"]))
    assert "allows 2 door acts a day: 2 were done under it in the last 24 h" in why
    async with maker() as s:
        rows = [tuple(r) for r in (await s.execute(text("SELECT door_right, order_id FROM org_door_permit_uses ORDER BY id"))).all()]
    assert rows == [("post", oid), ("extend", oid)], rows


async def test_an_organizations_order_is_raised_at_its_own_door(maker, door):
    from agentvault_registry.services import work_steps
    seed = await _seed(maker)
    oid = (await _post(door, maker, seed, 1, "k-r"))["order_id"]
    async with maker() as db:
        out = await door.oc.raise_org_order(body=work_steps.RaiseIn(bounty=3), request=_req(None), org_id=seed.org, oid=oid,
                                            agent=_agent(seed.lead, seed.org), db=db)
    assert (out["bounty"], out["added"]) == (3.0, 2.0), out
    payer, amount, order = door.deposits[-1]
    assert (payer, Decimal(amount), order) == (seed.treasury, Decimal(2), oid), door.deposits
    assert await _scalar(maker, "SELECT bounty FROM guild_work_orders WHERE id = :o", o=oid) == Decimal(3)
