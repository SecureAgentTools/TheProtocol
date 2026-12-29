"""V0673 73-P5a (order gwo_758d1bb1589c8666e29e7729; design 2 section 3.4, his answer 3, amendment 2), on a REAL PostgreSQL with TWO other registries beside this one: an
organization's data_residency pack refuses (enforce) or counts (shadow) a registry outside its regions and one that declares none, at the first two rails: a room seat (the invite
and the join) and a Guild award. P5b (the payment and the card export) calls the same gate.

The registries: this one (https://a.example, declares `de` on its own card), b (`be`, its verified cached card), c (`us`), d (a card with no region), e (no card cached), f (`be` on a card
whose signature was NOT verified: no declaration), g (`be` on a verified card whose signature does not cover the region: no declaration). The pack
names `de` and `be`. Pinned:
  * the region of a registry: this one's from its own card, a peer's from its cached card; a card with none, an unknown registry and a malformed value are None
  * a seat on c or on d is refused under enforce, a seat on b is not; the refusal names the pack, its regions and what the far registry declares ("declares none" for d); shadow
    seats the member and records would_refuse; every decision is ONE org_compliance_events row (refused, would_refuse) through record_event, with the rail and the far registry
  * an award of a bid whose firm lives on c or d is refused under enforce (nothing is awarded), a bid from b or from this registry is awarded, shadow awards and records
  * unaffected: a room no organization owns, an organization with no residency pack, the frame's off (no read, no row), a local member
RED before: no gate existed (every seat and every award went through).
Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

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
from agentvault_registry.services import chat_federation as fed  # noqa: E402
from agentvault_registry.services import chat_rooms as rooms  # noqa: E402
from agentvault_registry.services import chat_service as cs  # noqa: E402
from agentvault_registry.services import pack_rules as pr  # noqa: E402

ME, B, C, D, E, F, G = ("https://a.example", "https://b.example", "https://c.example", "https://d.example", "https://e.example", "https://f.example",
                        "https://g.example")
ORG, FREE_ORG = "org-a", "org-free"
OWNER = cs.Actor("developer", developer_id=1, display_name="d1")


def pack(regions=("de", "be"), mode="enforce"):
    return {"compliance_packs": {"supervisor": {"data_residency": {"regions": list(regions), "mode": mode}}}}


def card(region, signed=True):
    """A peer's cached card: the region in its operator block, named in the paths its own signature covers (signed=False: the card carries it, the signature does not cover it)."""
    return {"identity": {"public_url": "x"}, "operator": ({"region": region} if region is not None else {"display_name": "no region"}),
            "signature": {"signed_canonical": ["identity.public_url", *(["operator.region"] if region is not None and signed else [])]}}


@pytest.fixture
async def world(monkeypatch):
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
        await conn.execute(text("ALTER TABLE guild_bids ADD COLUMN payee_did_hint varchar(120)"))      # a migration's column the models do not carry
        # a person's contact rule (migration 0160): an invitation reads it (V0690 90-RM)
        await conn.execute(text("ALTER TABLE developers ADD COLUMN contact_policy varchar(16) NOT NULL DEFAULT 'open', "
                                "ADD COLUMN contact_price numeric(24,8), ADD COLUMN contact_currency varchar(12), "
                                "ADD COLUMN contact_purse_did varchar(255), ADD COLUMN genesis jsonb"))
    mk = async_sessionmaker(engine, expire_on_commit=False)
    async with mk() as s:
        for i in (1, 2):
            s.add(models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.org", hashed_password="x", handle=f"d{i}", is_verified=True))
        await s.flush()
        s.add(models.Organization(id=ORG, name="Firm A", slug="firm-a", owner_id=1, is_active=True, settings=pack()))
        s.add(models.Organization(id=FREE_ORG, name="Firm Free", slug="firm-free", owner_id=1, is_active=True, settings={}))
        s.add(models.RegistryCard(id=1, card_json={"operator": {"region": "de"}}, card_etag="etag"))
        for name, url, region in (("B", B, "be"), ("C", C, "us"), ("D", D, None), ("E", E, "unset")):
            s.add(models.PeerRegistry(name=name, base_url=url, admin_contact_email=f"ops@{name.lower()}.test", status="ACTIVE", discovery_auth_info={},
                                      owner_developer_id=1, cached_registry_card=(None if region == "unset" else card(region)), card_signature_verified=True))
        s.add(models.PeerRegistry(name="F", base_url=F, admin_contact_email="ops@f.test", status="ACTIVE", discovery_auth_info={}, owner_developer_id=1,
                                  cached_registry_card=card("be"), card_signature_verified=False))
        s.add(models.PeerRegistry(name="G", base_url=G, admin_contact_email="ops@g.test", status="ACTIVE", discovery_auth_info={}, owner_developer_id=1,
                                  cached_registry_card=card("be", signed=False), card_signature_verified=True))
        await s.commit()

    async def _iso():
        return mk()

    async def _peer(db_, base):
        return base

    async def _yes(*a, **k):
        return True
    monkeypatch.setattr(pr, "_isolated", _iso)
    monkeypatch.setattr(fed, "self_base_url", lambda: ME)
    monkeypatch.setattr(fed, "assert_peer_allowed", _peer)
    monkeypatch.setattr(fed, "caller_is", lambda db_, peer, origin: _yes())
    monkeypatch.setattr(fed, "fed_rate_ok", _yes)
    monkeypatch.setattr(fed, "wake_after_commit", lambda db_: None)
    monkeypatch.setattr(cs, "deliver", lambda *a, **k: None)
    monkeypatch.setattr(cs, "spawn", lambda coro, what=None: coro.close())
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "enforce")
    yield mk
    await engine.dispose()


async def make_room(mk, org=ORG, join_rule="anyone"):
    async with mk() as db:
        conv = await rooms.create_room(db, OWNER, "Work room", None, join_rule)
        if org:
            await db.execute(text("UPDATE conversations SET org_id = :o WHERE id = :c"), {"o": org, "c": conv.id})
            await db.commit()
        return conv.id


async def events(mk):
    async with mk() as s:
        rows = (await s.execute(select(models.OrgComplianceEvent).order_by(models.OrgComplianceEvent.id))).scalars().all()
        return [(r.outcome, r.pack, r.rail, (r.detail or {})) for r in rows]


async def seats(mk, room):
    async with mk() as s:
        return sorted(r[0] for r in (await s.execute(text("SELECT remote_key FROM conversation_participants WHERE conversation_id = :c AND ptype = 'remote'"),
                                                         {"c": room})).all())


# ── the region of a registry ────────────────────────────────────────────────────────────────────────────────

async def test_the_region_of_a_registry_is_its_own_declaration(world):
    async with world() as db:
        assert await pr.region_of(db, ME) == "de", "this registry's own card"
        assert await pr.region_of(db, B) == "be" and await pr.region_of(db, C + "/") == "us", "a peer's cached card, a trailing slash tolerated"
        assert await pr.region_of(db, D) is None, "a card with no region declares none"
        assert await pr.region_of(db, E) is None and await pr.region_of(db, "https://nobody.example") is None, "no card cached, and an unknown registry"
        assert await pr.region_of(db, F) is None, "a card whose signature was not verified is no declaration"
        assert await pr.region_of(db, G) is None, "a verified card whose signature does not cover the region is no declaration"
        assert await pr.region_of(db, None) is None
        await db.execute(text("UPDATE peer_registries SET cached_registry_card = CAST(:v AS JSONB) WHERE base_url = :u"),
                         {"v": '{"operator": {"region": "GERMANY"}}', "u": B})
        await db.commit()
        assert await pr.region_of(db, B) is None, "a malformed value is no declaration"


# ── rail 1: a room seat ──────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("far,why", [(C, "declares us"), (D, "declares no region"), (F, "declares no region"), (G, "declares no region")])
async def test_an_invite_to_a_registry_outside_the_regions_or_with_none_is_refused_under_enforce(world, far, why):
    room = await make_room(world)
    async with world() as db:
        with pytest.raises(cs.ChatError) as e:
            await rooms.room_action(db, room, OWNER, "invite", f"ada@{far}")
    assert e.value.status_code == 403 and "supervisor" in e.value.detail and "de, be" in e.value.detail and why in e.value.detail, e.value.detail
    assert await seats(world, room) == []
    (outcome, pack_name, rail, detail), = await events(world)
    assert outcome == "refused" and pack_name == "supervisor" and "invite" in rail and detail["far_registry"] == far


async def test_an_invite_inside_the_regions_goes_through_and_writes_no_event(world):
    room = await make_room(world)
    async with world() as db:
        await rooms.room_action(db, room, OWNER, "invite", f"ada@{B}")
    assert len(await seats(world, room)) == 1 and await events(world) == []


@pytest.mark.parametrize("far", [C, D, E])
async def test_a_join_from_a_registry_outside_is_refused_and_one_inside_is_seated(world, far):
    room = await make_room(world)
    async with world() as db:
        with pytest.raises(cs.ChatError) as e:
            await rooms.seat_remote(db, room, f"ada@{far}", "Ada", far)
    assert e.value.status_code == 403
    assert await seats(world, room) == []
    assert [x[0] for x in await events(world)] == ["refused"]
    async with world() as db:
        await rooms.seat_remote(db, room, f"bob@{B}", "Bob", B)
    assert len(await seats(world, room)) == 1


async def test_shadow_seats_the_member_and_counts_the_refusal(world):
    async with world() as s:
        await s.execute(text("UPDATE organizations SET settings = CAST(:v AS JSON) WHERE id = :o"),
                        {"v": __import__("json").dumps(pack(mode="shadow")), "o": ORG})
        await s.commit()
    room = await make_room(world)
    async with world() as db:
        await rooms.seat_remote(db, room, f"ada@{C}", "Ada", C)
    assert len(await seats(world, room)) == 1, "shadow never refuses"
    (outcome, _pack, rail, detail), = await events(world)
    assert outcome == "would_refuse" and detail["far_region"] == "us"


async def test_what_the_gate_does_not_reach_on_the_seat_rail(world, monkeypatch):
    # a room no organization owns, and an organization with no residency pack
    free_room = await make_room(world, org=None)
    no_pack = await make_room(world, org=FREE_ORG)
    for room in (free_room, no_pack):
        async with world() as db:
            await rooms.seat_remote(db, room, f"ada@{C}", "Ada", C)
        assert len(await seats(world, room)) == 1
    # a local member is not data leaving the registry
    room = await make_room(world)
    async with world() as db:
        await rooms.room_action(db, room, OWNER, "invite", "dev:2")
    # the frame's off: no read, no row
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "off")
    off_room = await make_room(world)
    async with world() as db:
        await rooms.seat_remote(db, off_room, f"ada@{C}", "Ada", C)
    assert len(await seats(world, off_room)) == 1 and await events(world) == []


# ── rail 2: a Guild award ────────────────────────────────────────────────────────────────────────────────────

POSTER = "did:theprotocol:a.example:0000000a-0000-4000-8000-0000000000e1"
POSTER_FREE = "did:theprotocol:a.example:0000000a-0000-4000-8000-0000000000e2"
WORKER = "did:theprotocol:far.example:0000000a-0000-4000-8000-0000000000f1"


async def order_with_bid(mk, home, *, oid="gwo_p5", org=ORG):
    poster = POSTER if org == ORG else POSTER_FREE
    async with mk() as s:
        if not (await s.execute(text("SELECT 1 FROM agents WHERE did = :d"), {"d": poster})).first():
            s.add(models.Agent(did=poster, client_id=f"c-{poster[-2:]}", hashed_client_secret="x", creator_developer_id=1, status="active", enforcement_status="active",
                               organization_id=org))
            await s.flush()
        await s.execute(text(
            "INSERT INTO guild_work_orders (id, poster_did, title, bounty, currency, fee_bps, status) "
            "VALUES (:i, :p, 't', 10, 'ECU', 250, 'open')"), {"i": oid, "p": poster})
        await s.execute(text(
            "INSERT INTO guild_bids (order_id, bidder_did, price, status, home_registry_url, reputation) "
            "VALUES (:i, :w, 10, 'open', :h, 0)"), {"i": oid, "w": WORKER, "h": home})
        await s.commit()
        return (await s.execute(text("SELECT id FROM guild_bids WHERE order_id = :i"), {"i": oid})).scalar_one()


@pytest.fixture
def award_env(monkeypatch):
    async def nothing(*a, **k):
        return None

    async def seq(db, oid):
        return 3
    monkeypatch.setattr(guild, "_require_enabled", lambda: None)
    monkeypatch.setattr(guild, "_refund_all_stakes", nothing)
    monkeypatch.setattr(guild, "_audit", nothing)
    monkeypatch.setattr(guild, "_next_seq", seq)
    monkeypatch.setattr(guild, "_emit", lambda *a, **k: None)
    monkeypatch.setattr(guild, "_notify_owners", lambda *a, **k: None)
    monkeypatch.setattr(guild, "_guild_webhook", lambda *a, **k: None)
    monkeypatch.setattr(guild.guild_contract_mirror, "sync_from_order", nothing)
    monkeypatch.setattr(guild, "_ship_guild_notice", lambda *a, **k: None)
    from agentvault_registry.background_tasks import push_notify
    monkeypatch.setattr(push_notify, "notify_agent_owners", nothing)
    from agentvault_registry.services import guild_self_dealing, workflows        # their own tests pin them; their tables are a migration's
    monkeypatch.setattr(workflows, "gate", nothing)
    monkeypatch.setattr(guild_self_dealing, "gate", nothing)


async def award(mk, bid_id, oid="gwo_p5", poster=POSTER):
    async with mk() as db:
        return await guild._award(oid, guild.AwardIn(bid_id=bid_id), types.SimpleNamespace(did=poster), db)


async def order_status(mk, oid="gwo_p5"):
    async with mk() as s:
        return (await s.execute(text("SELECT status FROM guild_work_orders WHERE id = :i"), {"i": oid})).scalar_one()


@pytest.mark.parametrize("home,why", [(C, "declares us"), (D, "declares no region")])
async def test_an_award_to_a_firm_outside_the_regions_or_with_none_is_refused_and_nothing_is_awarded(world, award_env, home, why):
    bid = await order_with_bid(world, home)
    with pytest.raises(HTTPException) as e:
        await award(world, bid)
    assert e.value.status_code in (403, 409) and why in str(e.value.detail) and "supervisor" in str(e.value.detail), e.value.detail
    assert await order_status(world) == "open", "nothing was awarded"
    (outcome, _p, rail, detail), = await events(world)
    assert outcome == "refused" and "award" in rail and detail["far_registry"] == home


async def test_an_award_inside_the_regions_or_to_a_local_bid_is_awarded_with_no_event(world, award_env):
    bid = await order_with_bid(world, B)
    await award(world, bid)
    assert await order_status(world) == "awarded"
    bid2 = await order_with_bid(world, "", oid="gwo_p5b")
    await award(world, bid2, "gwo_p5b")
    assert await order_status(world, "gwo_p5b") == "awarded"
    assert await events(world) == []


async def test_shadow_awards_and_counts_and_a_pack_free_organization_is_untouched(world, award_env):
    async with world() as s:
        await s.execute(text("UPDATE organizations SET settings = CAST(:v AS JSON) WHERE id = :o"),
                        {"v": __import__("json").dumps(pack(mode="shadow")), "o": ORG})
        await s.commit()
    bid = await order_with_bid(world, C)
    await award(world, bid)
    assert await order_status(world) == "awarded"
    assert [x[0] for x in await events(world)] == ["would_refuse"]
    free = await order_with_bid(world, C, oid="gwo_free", org=FREE_ORG)
    await award(world, free, "gwo_free", poster=POSTER_FREE)
    assert await order_status(world, "gwo_free") == "awarded" and len(await events(world)) == 1
