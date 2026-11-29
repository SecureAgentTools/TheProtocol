"""V0677 77-A11 (order gwo_f6b156c4bb0c7c6acaa74ecb; DESIGN_2026-11-25_AGREED_TESTS.md, part A11): an organization's compliance pack requires an agreed
test on its own Guild orders at or above an amount, on a REAL PostgreSQL.

The design's proof for A11: in shadow the rule counts the orders it would refuse; in enforce an order without a test above the amount is refused with the
rule named. Pinned, at the Guild's award (both organization doors award through it), each decision ONE row of the organization's record
(org_compliance_events, through record_event):
  * an order of the organization's treasury at or above the amount with no agreed test is refused under enforce, naming the pack and the rule
    (agreed_tests.order_amount); nothing is awarded, the bid stays open, and a second try adds no row (the rule counts orders, not attempts);
  * the same order through the organization's developer door is refused the same way;
  * an order whose test was agreed before the first bid (services/acceptance.agree, as the treasury), and an order under the amount, are awarded with no row;
    another order's test does not carry this one;
  * shadow awards and counts each order once; the organization page counts them under agreed_tests;
  * an order of one of the organization's agents (agents.organization_id) meets the same rule; a pack-free organization and a poster with no organization
    are never asked;
  * the switches: COMPLIANCE_PACKS_MODE off, or GUILD_ACCEPTANCE_MODE off (the design's never-do 6), awards with no row; GUILD_ACCEPTANCE_MODE shadow only counts.
  * the review's fixes: an order carrying a QUANTUM acceptance test (services/quantum_acceptance, the same log) is awarded while QUANTUM_WORKLOADS_MODE
    runs and refused while it is off; the page while agreed tests are off lists the four rules as before this part (unless a pack carries agreed_tests or
    its rows are in the window); data_residency at the award meets an order its organization's TREASURY posted, as it meets a member's (73-P5's gap).
RED before: agreed_tests is outside the allowed set and no gate exists (every award goes through).
Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import json
import os
import types

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.routers import guild  # noqa: E402
from agentvault_registry.services import acceptance as acc  # noqa: E402
from agentvault_registry.services import pack_rules as pr  # noqa: E402
from agentvault_registry.services import quantum_receipts as qr  # noqa: E402

ORG, FREE_ORG = "org-a", "org-free"
TREASURY = "did:theprotocol:orgtreasury-firm-a"
FREE_TREASURY = "did:theprotocol:orgtreasury-firm-free"
MEMBER, WORKER, STRANGER, ATTESTOR = "did:a:member", "did:a:worker", "did:a:stranger", "did:a:attestor"
ATTESTED = {"kind": "attested", "checker": {"kind": "agent", "did": ATTESTOR}}


def pack(amount=1000, mode="enforce"):
    return {"compliance_packs": {"supervisor": {"agreed_tests": {"order_amount": amount, "mode": mode}}}}


@pytest.fixture
async def world(monkeypatch):
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
        await conn.execute(text("ALTER TABLE guild_bids ADD COLUMN payee_did_hint varchar(120)"))      # a migration's column the models do not carry
    mk = async_sessionmaker(engine, expire_on_commit=False)
    ed25519, _s, _i = qr._crypto()
    async with mk() as s:
        for i in (1, 2, 3, 4):
            s.add(models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.org", hashed_password="x", handle=f"d{i}", is_verified=True))
        await s.flush()
        s.add(models.Organization(id=ORG, name="Firm A", slug="firm-a", owner_id=1, is_active=True, settings=pack(), treasury_agent_did=TREASURY))
        s.add(models.Organization(id=FREE_ORG, name="Firm Free", slug="firm-free", owner_id=1, is_active=True, settings={},
                                  treasury_agent_did=FREE_TREASURY))
        await s.flush()
        # a treasury carries no organization_id (services/org_treasury.ensure_org_treasury): it is the organization's through organizations.treasury_agent_did
        for did, dev, org, key in ((TREASURY, 1, None, None), (FREE_TREASURY, 1, None, None), (MEMBER, 1, ORG, None), (WORKER, 2, None, None),
                                   (STRANGER, 4, None, None), (ATTESTOR, 3, None, ed25519.Ed25519PrivateKey.generate())):
            s.add(models.Agent(did=did, client_id=f"c-{did.split(':')[-1]}", hashed_client_secret="x", creator_developer_id=dev, status="active",
                               enforcement_status="active", organization_id=org, public_key_jwk=qr.public_jwk(key) if key else None))
        # 77-A4: an attested test's checker holds the attestor role, granted by an admin of this registry (developer 90)
        s.add(models.Developer(id=90, name="admin", email="admin@example.org", hashed_password="x", handle="admin", is_verified=True,
                               is_admin=True))
        await s.flush()
        s.add(models.AgentRoleGrant(agent_did=ATTESTOR, grant_type="role", value="attestor", granted_by_dev_id=90))
        await s.commit()

    async def _iso():
        return mk()

    async def nothing(*a, **k):
        return None
    monkeypatch.setattr(pr, "_isolated", _iso)
    monkeypatch.setattr(guild, "_require_enabled", lambda: None)
    monkeypatch.setattr(guild, "_refund_all_stakes", nothing)
    monkeypatch.setattr(guild, "_emit", lambda *a, **k: None)
    monkeypatch.setattr(guild, "_notify_owners", lambda *a, **k: None)
    monkeypatch.setattr(guild, "_guild_webhook", lambda *a, **k: None)
    monkeypatch.setattr(guild, "_ship_guild_notice", lambda *a, **k: None)
    monkeypatch.setattr(guild.guild_contract_mirror, "sync_from_order", nothing)
    from agentvault_registry.background_tasks import push_notify
    from agentvault_registry.services import guild_live_card, guild_self_dealing, organization_service, workflows
    monkeypatch.setattr(push_notify, "notify_agent_owners", nothing)
    monkeypatch.setattr(guild_live_card, "refresh_soon", lambda *a, **k: None)
    monkeypatch.setattr(organization_service, "_emit_org_event", nothing)
    monkeypatch.setattr(workflows, "gate", nothing)                                      # their own tests pin them; their tables are a migration's
    monkeypatch.setattr(guild_self_dealing, "gate", nothing)
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "enforce")
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "on")
    monkeypatch.delenv("QUANTUM_WORKLOADS_MODE", raising=False)
    yield mk
    await engine.dispose()


async def order_with_bid(mk, oid, *, poster=TREASURY, bounty=5000, tested=False):
    """An open order and one open bid on it; `tested`: its test agreed by its poster BEFORE the bid (the agreement's own rule)."""
    async with mk() as s:
        await s.execute(text("INSERT INTO guild_work_orders (id, poster_did, title, spec, bounty, currency, fee_bps, status) "
                             "VALUES (:i, :p, :t, 'deliver a report', :b, 'ECU', 250, 'open')"), {"i": oid, "p": poster, "t": f"order {oid}", "b": bounty})
        await s.commit()
    if tested:
        async with mk() as s:
            await acc.agree(s, rail="guild_work_order", ref=oid, seq=None, actor_did=poster, doc=ATTESTED)
            await s.commit()
    async with mk() as s:
        await s.execute(text("INSERT INTO guild_bids (order_id, bidder_did, price, status, reputation) VALUES (:i, :w, 10, 'open', 0)"),
                        {"i": oid, "w": WORKER})
        await s.commit()
        return (await s.execute(text("SELECT id FROM guild_bids WHERE order_id = :i"), {"i": oid})).scalar_one()


async def award(mk, oid, bid_id, poster=TREASURY):
    """The award as both organization doors make it: guild._award with the poster (the treasury) as the acting agent."""
    async with mk() as db:
        return await guild._award(oid, guild.AwardIn(bid_id=bid_id), types.SimpleNamespace(did=poster), db)


async def state(mk, oid):
    async with mk() as s:
        o = (await s.execute(text("SELECT status FROM guild_work_orders WHERE id = :i"), {"i": oid})).scalar_one()
        b = (await s.execute(text("SELECT status FROM guild_bids WHERE order_id = :i"), {"i": oid})).scalar_one()
        return o, b


async def rows(mk):
    async with mk() as s:
        out = (await s.execute(select(models.OrgComplianceEvent).where(models.OrgComplianceEvent.rule == "agreed_tests")
                               .order_by(models.OrgComplianceEvent.id))).scalars().all()
        return [(r.org_id, r.outcome, r.pack, r.rail, r.actor, (r.detail or {}).get("ref"), r.act_sha256) for r in out]


async def refused(coro):
    with pytest.raises(HTTPException) as e:
        await coro
    return e.value


async def test_an_order_without_a_test_at_or_above_the_amount_is_refused_naming_the_rule_and_nothing_is_awarded(world):
    bid = await order_with_bid(world, "gwo_big")
    e = await refused(award(world, "gwo_big", bid))
    assert e.status_code == 403 and e.detail.startswith("compliance_test_required:"), e.detail
    for words in ("Firm A's compliance pack 'supervisor'", "agreed_tests.order_amount", "at or above 1000 ECU", "bounty is 5000 ECU"):
        assert words in e.detail, (words, e.detail)
    assert await state(world, "gwo_big") == ("open", "open"), "nothing was awarded and the bid stands"
    (org, outcome, p, rail, actor, ref, sha), = await rows(world)
    assert (org, outcome, p, rail, actor, ref) == (ORG, "refused", "supervisor", "guild award", TREASURY, "gwo_big") and len(sha) == 64
    await refused(award(world, "gwo_big", bid))                                              # tried again: refused again, counted once
    assert len(await rows(world)) == 1
    at = await order_with_bid(world, "gwo_at", bounty=1000)                                  # at the amount: refused (at or above)
    assert (await refused(award(world, "gwo_at", at))).status_code == 403
    assert [r[5] for r in await rows(world)] == ["gwo_big", "gwo_at"]


async def test_the_organizations_developer_door_refuses_it_the_same_way(world):
    from agentvault_registry.routers import organizations as orgs
    bid = await order_with_bid(world, "gwo_door")
    async with world() as db:
        owner = await db.get(models.Developer, 1)
        e = await refused(orgs.award_org_work_order(body=orgs.OrgWorkAwardIn(bid_id=bid), org_id=ORG, oid="gwo_door", current_developer=owner, db=db))
    assert e.status_code == 403 and "agreed_tests.order_amount" in e.detail and "'supervisor'" in e.detail
    assert await state(world, "gwo_door") == ("open", "open")
    ok = await order_with_bid(world, "gwo_door_ok", tested=True)
    async with world() as db:
        owner = await db.get(models.Developer, 1)
        out = await orgs.award_org_work_order(body=orgs.OrgWorkAwardIn(bid_id=ok), org_id=ORG, oid="gwo_door_ok", current_developer=owner, db=db)
    assert out["status"] == "awarded" and await state(world, "gwo_door_ok") == ("awarded", "awarded")
    assert [(r[1], r[5]) for r in await rows(world)] == [("refused", "gwo_door")]


async def test_an_order_with_its_test_or_under_the_amount_is_awarded_and_another_orders_test_does_not_carry_it(world):
    tested = await order_with_bid(world, "gwo_tested", tested=True)
    assert (await award(world, "gwo_tested", tested))["status"] == "awarded"
    small = await order_with_bid(world, "gwo_small", bounty=999)
    assert (await award(world, "gwo_small", small))["status"] == "awarded"
    assert await rows(world) == []
    untested = await order_with_bid(world, "gwo_untested")                                    # the same poster, the same work: its own test or none
    assert (await refused(award(world, "gwo_untested", untested))).status_code == 403
    assert [(r[1], r[5]) for r in await rows(world)] == [("refused", "gwo_untested")]


async def test_shadow_awards_and_counts_each_order_once_and_the_organization_page_counts_them(world):
    async with world() as s:
        await s.execute(text("UPDATE organizations SET settings = CAST(:v AS JSON) WHERE id = :o"), {"v": json.dumps(pack(mode="shadow")), "o": ORG})
        await s.commit()
    for oid in ("gwo_s1", "gwo_s2"):
        bid = await order_with_bid(world, oid)
        assert (await award(world, oid, bid))["status"] == "awarded"
    async with world() as db:                                                                # the same order asked again (its award re-tried): no second row
        o = dict((await db.execute(text("SELECT * FROM guild_work_orders WHERE id = 'gwo_s1'"))).mappings().one())
        assert await pr.agreed_tests_gate(db, order=o, rail="guild award", actor=TREASURY) is None
    assert [(r[1], r[5]) for r in await rows(world)] == [("would_refuse", "gwo_s1"), ("would_refuse", "gwo_s2")]
    async with world() as db:
        view = await pr.compliance_view(db, ORG, pack(mode="shadow"))
    assert view["counts"]["agreed_tests"]["would_refuse"] == 2 and view["counts"]["agreed_tests"]["refused"] == 0
    rule = next(r for r in view["rules"] if r["rule"] == "agreed_tests")
    assert rule["packs"] == [{"pack": "supervisor", "own_mode": "shadow", "effective_mode": "shadow", "values": {"order_amount": 1000}}]


async def test_an_order_of_one_of_the_organizations_agents_meets_the_same_rule(world):
    bid = await order_with_bid(world, "gwo_member", poster=MEMBER)
    assert (await refused(award(world, "gwo_member", bid, poster=MEMBER))).status_code == 403
    assert [(r[1], r[4], r[5]) for r in await rows(world)] == [("refused", MEMBER, "gwo_member")]


async def test_a_pack_free_organization_and_a_poster_with_no_organization_are_never_asked(world):
    free = await order_with_bid(world, "gwo_free", poster=FREE_TREASURY)
    assert (await award(world, "gwo_free", free, poster=FREE_TREASURY))["status"] == "awarded"
    stranger = await order_with_bid(world, "gwo_stranger", poster=STRANGER)
    assert (await award(world, "gwo_stranger", stranger, poster=STRANGER))["status"] == "awarded"
    assert await rows(world) == []


@pytest.mark.parametrize("packs,acceptance,want", [
    ("off", "on", None),                     # the frame's packs off: nothing
    ("enforce", "off", None),                # agreed tests off: nothing (never-do 6)
    ("enforce", "bogus", None),              # an unknown word is off
    ("shadow", "on", "would_refuse"),        # the frame's shadow lowers the enforced rule: counted, awarded
    ("enforce", "shadow", "would_refuse"),   # agreed tests in shadow: counted, awarded
])
async def test_each_switch_lowers_the_rule_and_off_changes_nothing(world, monkeypatch, packs, acceptance, want):
    bid = await order_with_bid(world, "gwo_sw")
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", packs)
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", acceptance)
    assert (await award(world, "gwo_sw", bid))["status"] == "awarded"
    assert [r[1] for r in await rows(world)] == ([want] if want else [])


async def quantum_order_with_bid(mk, oid, *, poster=MEMBER, bounty=5000):
    """An open order whose poster agreed a QUANTUM acceptance test on it (the event services/quantum_acceptance records on the order's own log, before
    the award), then one open bid."""
    from agentvault_registry.services import quantum_acceptance as qa
    async with mk() as s:
        await s.execute(text("INSERT INTO guild_work_orders (id, poster_did, title, spec, bounty, currency, fee_bps, status) "
                             "VALUES (:i, :p, :t, 'run a circuit', :b, 'ECU', 250, 'open')"), {"i": oid, "p": poster, "t": f"order {oid}", "b": bounty})
        await s.execute(text("INSERT INTO guild_order_events (order_id, seq, event_type, actor_did, payload) VALUES (:i, 1, :e, :a, CAST(:p AS JSONB))"),
                        {"i": oid, "e": qa.AGREED_EVENT, "a": poster,
                         "p": json.dumps({"acceptance_digest": "sha256:" + "b" * 64, "template": "independent-repeat/v1.0", "rung": 2, "agreement": {}})})
        await s.execute(text("INSERT INTO guild_bids (order_id, bidder_did, price, status, reputation) VALUES (:i, :w, 10, 'open', 0)"),
                        {"i": oid, "w": WORKER})
        await s.commit()
        return (await s.execute(text("SELECT id FROM guild_bids WHERE order_id = :i"), {"i": oid})).scalar_one()


@pytest.mark.parametrize("quantum_mode,awarded", [("on", True), ("shadow", True), ("off", False)])
async def test_an_order_carrying_a_quantum_acceptance_test_meets_the_rule_as_tested_while_quantum_workloads_run(world, monkeypatch, quantum_mode, awarded):
    """The review's probe (scratchpad work-review-77-A11/probe_quantum.py.txt): quantum's acceptance test is an agreed test; while its switch is off its
    gate reads nothing, so it gates nothing and does not count."""
    monkeypatch.setenv("QUANTUM_WORKLOADS_MODE", quantum_mode)
    bid = await quantum_order_with_bid(world, "gwo_q")
    if awarded:
        assert (await award(world, "gwo_q", bid, poster=MEMBER))["status"] == "awarded"
        assert await rows(world) == []
    else:
        e = await refused(award(world, "gwo_q", bid, poster=MEMBER))
        assert e.status_code == 403 and "carries no agreed test (theprotocol.acceptance/1)" in e.detail, e.detail
        assert await state(world, "gwo_q") == ("open", "open") and [(r[1], r[5]) for r in await rows(world)] == [("refused", "gwo_q")]


async def test_while_agreed_tests_are_off_the_page_lists_the_rules_it_listed_before_this_part(world, monkeypatch):
    """The design's never-do 6 on the organization's page: with GUILD_ACCEPTANCE_MODE off and no pack carrying agreed_tests, the rules and the counts
    are the four of V0676; a pack that carries it (stored while agreed tests were on), or its rows in the window, put it back, honestly at off."""
    four = ["data_residency", "retention", "approval_thresholds", "reporting"]
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "off")
    async with world() as db:
        view = await pr.compliance_view(db, FREE_ORG, {})
    assert [r["rule"] for r in view["rules"]] == four and list(view["counts"]) == four
    async with world() as db:
        view = await pr.compliance_view(db, ORG, pack())
    assert [r["rule"] for r in view["rules"]] == four + ["agreed_tests"]
    assert next(r for r in view["rules"] if r["rule"] == "agreed_tests")["packs"][0]["effective_mode"] == "off"
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "on")                                     # a row written while agreed tests were on, then off again
    bid = await order_with_bid(world, "gwo_row")
    await refused(award(world, "gwo_row", bid))
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "off")
    async with world() as db:
        view = await pr.compliance_view(db, ORG, {})
    assert [r["rule"] for r in view["rules"]] == four + ["agreed_tests"] and view["counts"]["agreed_tests"]["refused"] == 1


async def test_data_residency_at_the_award_meets_an_order_its_organizations_treasury_posted(world, monkeypatch):
    """73-P5's gap, found while building this part (the probe scratchpad work-77-A11/probe_residency_treasury.py, now this test): the residency gate at
    the award read the poster's organization through agents.organization_id, which a treasury does not carry, so an order the organization's own
    treasury posted (both organization doors) passed a pack allowing only `de` to a firm on a registry declaring `us`, while a member's was refused."""
    from agentvault_registry.services import chat_federation as fed
    far = "https://c.example"
    monkeypatch.setattr(fed, "self_base_url", lambda: "https://a.example")
    async with world() as s:
        await s.execute(text("UPDATE organizations SET settings = CAST(:v AS JSON) WHERE id = :o"),
                        {"v": json.dumps({"compliance_packs": {"supervisor": {"data_residency": {"regions": ["de"], "mode": "enforce"}}}}), "o": ORG})
        s.add(models.PeerRegistry(name="C", base_url=far, admin_contact_email="ops@c.test", status="ACTIVE", discovery_auth_info={}, owner_developer_id=1,
                                  cached_registry_card={"identity": {"public_url": "x"}, "operator": {"region": "us"},
                                                        "signature": {"signed_canonical": ["identity.public_url", "operator.region"]}},
                                  card_signature_verified=True))
        await s.commit()

    async def far_order(oid, poster):
        async with world() as s:
            await s.execute(text("INSERT INTO guild_work_orders (id, poster_did, title, spec, bounty, currency, fee_bps, status) "
                                 "VALUES (:i, :p, 't', 's', 10, 'ECU', 250, 'open')"), {"i": oid, "p": poster})
            await s.execute(text("INSERT INTO guild_bids (order_id, bidder_did, price, status, reputation, home_registry_url) "
                                 "VALUES (:i, :w, 10, 'open', 0, :h)"), {"i": oid, "w": WORKER, "h": far})
            await s.commit()
            return (await s.execute(text("SELECT id FROM guild_bids WHERE order_id = :i"), {"i": oid})).scalar_one()

    member = await refused(award(world, "gwo_res_member", await far_order("gwo_res_member", MEMBER), poster=MEMBER))
    treasury = await refused(award(world, "gwo_res_treasury", await far_order("gwo_res_treasury", TREASURY), poster=TREASURY))
    for e in (member, treasury):
        assert e.status_code == 403 and "'supervisor'" in e.detail, e.detail
    assert await state(world, "gwo_res_treasury") == ("open", "open")
    async with world() as s:
        got = (await s.execute(select(models.OrgComplianceEvent.org_id, models.OrgComplianceEvent.outcome, models.OrgComplianceEvent.actor)
                               .where(models.OrgComplianceEvent.rule == "data_residency").order_by(models.OrgComplianceEvent.id))).all()
    assert [tuple(r) for r in got] == [(ORG, "refused", MEMBER), (ORG, "refused", TREASURY)]
