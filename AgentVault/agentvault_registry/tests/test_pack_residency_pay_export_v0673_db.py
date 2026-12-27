"""V0673 73-P5b (order gwo_23db76f2a3ee13b6f447bf5c; design 2 section 3.4, amendment 2), on a REAL PostgreSQL: the last two rails of data_residency and the accept gap.

The registries: this one (https://a.example, namespace a.example, declares `de`), b (`be`, namespace b.example), c (`us`, c.example), d (a card with no region, d.example); x.example is nobody's.
The organization's pack names `de` and `be`.
Pinned:
  * a PAYMENT by one of the organization's agents (the spend gate every payment rail calls, with the receiver's registry): a receiver on c, on d or on a registry nobody knows is refused 403
    under enforce, one on b, a local one and one in this registry's own namespace go through; a legacy DID (no namespace) is placed through its mirrored card's origin; same_registry=True
    skips; shadow pays and counts would_refuse; a pack that cannot be read fails closed 503 (shadow proceeds); the frame's off reads nothing; an agent of no organization and an
    organization with no residency pack are untouched. Every decision is ONE org_compliance_events row through record_event.
  * the CARD EXPORT (the real federation feed): to a peer outside the regions (or one with no region, or one the feed cannot place) the organization's native cards leave as the content-free
    unlisted tombstone, never dropped and never carried in full, whatever the puller asked; every other card leaves as before; shadow exports in full and counts; one event per feed read.
  * the ACCEPT: an operator's accept of a room request made before the pack tightened is refused 403 (the request stays pending), allowed inside the regions, counted in shadow.
RED before: the spend gate and the feed never asked, and the accept seated whoever asked.
Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import json
import os
import uuid

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException, Response  # noqa: E402
from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.middleware import request_facts as rq  # noqa: E402
from agentvault_registry.services import chat_federation as fed  # noqa: E402
from agentvault_registry.services import chat_rooms as rooms  # noqa: E402
from agentvault_registry.services import chat_service as cs  # noqa: E402
from agentvault_registry.services import pack_rules as pr  # noqa: E402

ME, B, C, D = "https://a.example", "https://b.example", "https://c.example", "https://d.example"
ORG, FREE_ORG = "org-a", "org-free"
OWNER = cs.Actor("developer", developer_id=1, display_name="d1")
PAYER = f"did:theprotocol:a.example:{uuid.UUID(int=1)}"
LONER = f"did:theprotocol:a.example:{uuid.UUID(int=2)}"
FREE_PAYER = f"did:theprotocol:a.example:{uuid.UUID(int=3)}"
LOCAL_RCV = f"did:theprotocol:a.example:{uuid.UUID(int=4)}"
OWN_NS_GONE = f"did:theprotocol:a.example:{uuid.UUID(int=5)}"          # this registry's namespace, no row: one of ours that was deleted
FROM_B = f"did:theprotocol:b.example:{uuid.UUID(int=6)}"
FROM_C = f"did:theprotocol:c.example:{uuid.UUID(int=7)}"
FROM_D = f"did:theprotocol:d.example:{uuid.UUID(int=8)}"
FROM_X = f"did:theprotocol:x.example:{uuid.UUID(int=9)}"
LEGACY_C = "did:theprotocol:0c0c0c0c0c0c0c0c0c0c"                       # no namespace: placed through its mirrored card
LEGACY_B = "did:theprotocol:0b0b0b0b0b0b0b0b0b0b"
LEGACY_NOBODY = "did:theprotocol:0e0e0e0e0e0e0e0e0e0e"


def pack(regions=("de", "be"), mode="enforce"):
    return {"compliance_packs": {"supervisor": {"data_residency": {"regions": list(regions), "mode": mode}}}}


def peer_card(region, ns, name):
    return {"identity": {"public_url": "x", "did_namespace": ns, "registry_name": name},
            "operator": ({"region": region} if region else {"display_name": "no region"}),
            "signature": {"signed_canonical": ["identity.public_url", *(["operator.region"] if region else [])]}}


def exportable(did, name):
    from agentvault import AgentCard
    card = {"protocolVersion": "0.3.0", "humanReadableId": f"a/{name}", "agentVersion": "1.0.0", "name": name, "description": f"{name} secret skills",
            "url": "https://a.example/a2a", "provider": {"name": "Acme Labs", "url": "https://a.example"}, "capabilities": {},
            "authSchemes": [{"scheme": "none"}], "defaultInputModes": ["text/plain"], "defaultOutputModes": ["text/plain"],
            "skills": [{"id": "work", "name": "Work", "description": "writes code", "tags": ["code"]}], "did": did}
    AgentCard.model_validate(card)
    return card


@pytest.fixture
async def world(monkeypatch):
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
        await conn.execute(text("ALTER TABLE agents ADD COLUMN IF NOT EXISTS is_federated_mirror boolean"))       # a migration's column the model does not carry
    mk = async_sessionmaker(engine, expire_on_commit=False)
    async with mk() as s:
        for i in (1, 2):
            s.add(models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.org", hashed_password="x", handle=f"d{i}", is_verified=True))
        await s.flush()
        s.add(models.Organization(id=ORG, name="Firm A", slug="firm-a", owner_id=1, is_active=True, settings=pack()))
        s.add(models.Organization(id=FREE_ORG, name="Firm Free", slug="firm-free", owner_id=1, is_active=True, settings={}))
        s.add(models.RegistryCard(id=1, card_json={"operator": {"region": "de"}}, card_etag="etag"))
        for name, url, region, ns in (("B", B, "be", "b.example"), ("C", C, "us", "c.example"), ("D", D, None, "d.example")):
            s.add(models.PeerRegistry(name=name, base_url=url, admin_contact_email=f"ops@{name.lower()}.test", status="ACTIVE", discovery_auth_info={}, owner_developer_id=1,
                                      cached_registry_card=peer_card(region, ns, f"Registry {name}"), card_signature_verified=True, peer_type="frame",
                                      trust_domain=f"{ns}", spiffe_id=f"spiffe://{ns}/registry/{name.lower()}"))
        await s.flush()
        for did, org in ((PAYER, ORG), (LONER, None), (FREE_PAYER, FREE_ORG), (LOCAL_RCV, None)):
            s.add(models.Agent(did=did, client_id=f"c-{did[-3:]}", hashed_client_secret="x", creator_developer_id=1, status="active", enforcement_status="active",
                               organization_id=org))
        await s.flush()
        for did, name in ((PAYER, "Org Agent"), (LONER, "Loner"), (FREE_PAYER, "Free Agent")):
            s.add(models.AgentCard(id=uuid.uuid4(), developer_id=1, agent_did=did, name=name, description=f"{name} secret skills", is_active=True,
                                   card_data=exportable(did, name)))
        # a legacy-DID agent of C and of B, known here only through the card the feed mirrored (its origin named in federation_metadata)
        for did, origin in ((LEGACY_C, "Registry C"), (LEGACY_B, "Registry B")):
            cd = exportable(did, f"legacy {origin}")
            cd["federation_metadata"] = {"origin_registry_name": origin, "source_registry": f"spiffe://{origin[-1].lower()}.example/registry/{origin[-1].lower()}"}
            s.add(models.AgentCard(id=uuid.uuid4(), developer_id=2, agent_did=did, name=f"legacy {origin}", is_active=True, card_data=cd))
        await s.commit()

    async def _iso():
        return mk()

    async def _yes(*a, **k):
        return True

    async def no_record(db, dids):
        return {}
    monkeypatch.setattr(pr, "_isolated", _iso)
    monkeypatch.setattr(fed, "self_base_url", lambda: ME)
    monkeypatch.setattr(fed, "assert_peer_allowed", lambda db_, base: _yes())
    monkeypatch.setattr(fed, "caller_is", lambda db_, peer, origin: _yes())
    monkeypatch.setattr(fed, "fed_rate_ok", _yes)
    monkeypatch.setattr(fed, "wake_after_commit", lambda db_: None)
    monkeypatch.setattr(cs, "deliver", lambda *a, **k: None)
    monkeypatch.setattr(cs, "spawn", lambda coro, what=None: coro.close())
    monkeypatch.setattr("agentvault_registry.services.track_record.compact_track_records", no_record)     # a table only a migration creates
    monkeypatch.setattr("agentvault_registry.core.public_url.public_ui_origin", lambda: "https://a.example")
    monkeypatch.setattr("agentvault_registry.core.public_url.public_ui_url_static", lambda: "https://a.example/ui")
    from agentvault_registry.security_oauth import audit_logger as _al

    async def _no_audit(*a, **k):
        return None
    monkeypatch.setattr(_al.SecurityAuditor, "log_event", _no_audit)
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "enforce")
    monkeypatch.setenv("AGENT_RBAC_MODE", "off")
    monkeypatch.setenv("DID_ISSUER_NAMESPACE", "a.example")
    yield mk
    await engine.dispose()


async def set_pack(mk, regions=("de", "be"), mode="enforce", org=ORG):
    async with mk() as s:
        await s.execute(text("UPDATE organizations SET settings = CAST(:v AS JSON) WHERE id = :o"), {"v": json.dumps(pack(regions, mode)), "o": org})
        await s.commit()


async def events(mk):
    async with mk() as s:
        rows = (await s.execute(select(models.OrgComplianceEvent).order_by(models.OrgComplianceEvent.id))).scalars().all()
        return [(r.outcome, r.rail, r.actor, dict(r.detail or {})) for r in rows]


# ── the payment ──────────────────────────────────────────────────────────────────────────────────────────────

def _facts(path="/api/v1/teg/cross-registry-transfer"):
    return rq._FACTS.set(rq.RequestFacts("POST", path, {}))


async def pay(mk, receiver, *, payer=PAYER, same_registry=None, path="/api/v1/teg/cross-registry-transfer"):
    """The spend gate as a payment rail calls it: None when the payment may go, else the HTTPException."""
    from agentvault_registry.security import enforce_agent_spend
    token = _facts(path)
    try:
        async with mk() as db:
            await enforce_agent_spend(db, payer, "5", currency="ECU", counterparty_did=receiver, same_registry=same_registry,
                                      request=None)
        return None
    except HTTPException as e:
        return e
    finally:
        rq._FACTS.reset(token)


@pytest.mark.parametrize("receiver", [LOCAL_RCV, FROM_B, OWN_NS_GONE, LEGACY_B])
async def test_a_receiver_in_this_registry_or_inside_the_regions_is_paid(world, receiver):
    assert await pay(world, receiver) is None
    assert await events(world) == []


@pytest.mark.parametrize("receiver,why", [(FROM_C, "declares us"), (FROM_D, "declares no region"), (FROM_X, "declares no region"),
                                          (LEGACY_C, "declares us"), (LEGACY_NOBODY, "declares no region")])
async def test_a_receiver_outside_the_regions_or_with_no_region_or_unplaceable_is_refused_under_enforce(world, receiver, why):
    e = await pay(world, receiver)
    assert e is not None and e.status_code == 403 and isinstance(e.detail, str), e
    assert "supervisor" in e.detail and "de, be" in e.detail and why in e.detail, e.detail
    (outcome, rail, actor, detail), = await events(world)
    assert outcome == "refused" and rail == "POST /api/v1/teg/cross-registry-transfer" and actor == PAYER
    assert detail["receiver"] == receiver and detail["kind"] == "payment" and detail["regions"] == ["de", "be"]


async def test_the_a2a_and_the_cross_registry_rails_both_reach_the_same_gate(world):
    for path, same in (("/api/v1/a2a-payment/authorize", None), ("/api/v1/teg/cross-registry-transfer", False)):
        e = await pay(world, FROM_C, path=path, same_registry=same)
        assert e is not None and e.status_code == 403, path
        assert await pay(world, FROM_B, path=path, same_registry=same) is None, path
    assert [x[1] for x in await events(world)] == ["POST /api/v1/a2a-payment/authorize", "POST /api/v1/teg/cross-registry-transfer"]


async def test_a_rail_that_says_the_payment_stays_in_this_registry_is_not_asked(world):
    assert await pay(world, FROM_C, same_registry=True) is None
    assert await events(world) == []


async def test_shadow_pays_and_counts(world):
    await set_pack(world, mode="shadow")
    for receiver in (FROM_C, FROM_D, FROM_X):
        assert await pay(world, receiver) is None
    assert [x[0] for x in await events(world)] == ["would_refuse"] * 3


async def test_a_pack_that_cannot_be_read_fails_closed_under_enforce_and_proceeds_in_shadow(world, monkeypatch):
    async def broken(db, did):
        raise RuntimeError("the peer table is unreadable")
    monkeypatch.setattr(pr, "receiver_registry", broken)
    e = await pay(world, FROM_C)
    assert e is not None and e.status_code == 503 and "nothing moved" in e.detail
    await set_pack(world, mode="shadow")
    assert await pay(world, FROM_C) is None
    assert await events(world) == []


async def test_what_the_gate_does_not_reach_on_the_payment_rail(world, monkeypatch):
    assert await pay(world, FROM_C, payer=LONER) is None                  # an agent of no organization
    assert await pay(world, FROM_C, payer=FREE_PAYER) is None             # an organization with no residency pack
    await set_pack(world, org=FREE_ORG, mode="shadow")                    # (it gets one: shadow counts, never refuses)
    assert await pay(world, FROM_C, payer=FREE_PAYER) is None
    assert [x[0] for x in await events(world)] == ["would_refuse"]
    async def boom(*a, **k):
        raise AssertionError("the frame's off must read nothing")
    monkeypatch.setattr(pr, "receiver_registry", boom)
    monkeypatch.setattr(pr, "region_of", boom)
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "off")
    assert await pay(world, FROM_C) is None
    assert len(await events(world)) == 1


# ── the card export ─────────────────────────────────────────────────────────────────────────────────────────

PEER_SVID = {"B": "spiffe://b.example/registry/b", "C": "spiffe://c.example/registry/c", "D": "spiffe://d.example/registry/d"}


async def pull(mk, peer, *, carry=True, svid=None):
    """The real federation feed, as a peer reads it: {did: exported card as a dict}."""
    from agentvault_registry.routers.federation_sync import get_agent_cards_for_sync
    async with mk() as db:
        page = await get_agent_cards_for_sync(since=None, limit=100, paged=False, peer_protocol_version="1.0", listing_carry=carry, db=db,
                                              spiffe_id=svid or PEER_SVID[peer], response=Response())
    out = {}
    for c in page:
        c = c.model_dump(mode="json") if hasattr(c, "model_dump") else dict(c)
        out[(c["card_data"] or {}).get("did")] = c
    return out


def is_tombstone(c):
    body = c["card_data"]
    return c["name"] == "(unlisted)" and c["is_active"] is False and set(body) <= {"extensions", "did", "federation_metadata"} and "skills" not in body


async def test_to_a_peer_inside_the_regions_every_card_leaves_in_full(world):
    got = await pull(world, "B")
    assert {PAYER, LONER, FREE_PAYER} <= set(got) and not any(is_tombstone(got[d]) for d in (PAYER, LONER, FREE_PAYER))
    assert await events(world) == []


@pytest.mark.parametrize("peer", ["C", "D"])
async def test_to_a_peer_outside_the_regions_or_with_none_the_organizations_cards_leave_as_the_unlisted_tombstone(world, peer):
    got = await pull(world, peer, carry=True)                              # even a puller that asked for the dark-sync carry is not given the card
    assert PAYER in got and is_tombstone(got[PAYER]), "the card is served as unlisted, never dropped and never in full"
    assert "secret" not in json.dumps(got[PAYER]), "nothing of the agent's content leaves"
    for did in (LONER, FREE_PAYER):
        assert did in got and not is_tombstone(got[did]) and got[did]["name"], did
    (outcome, rail, actor, detail), = await events(world)
    assert outcome == "refused" and rail == "card export" and detail["cards"] == 1 and detail["regions"] == ["de", "be"]
    assert detail["far_registry"] in (C, D)


async def test_a_peer_the_feed_cannot_place_is_outside_every_list_under_enforce(world):
    got = await pull(world, "B", svid="spiffe://stranger.example/registry/stranger")
    assert is_tombstone(got[PAYER]) and not is_tombstone(got[LONER])
    assert [x[0] for x in await events(world)] == ["refused"]


async def test_shadow_exports_in_full_and_counts_the_cards_it_would_withhold(world):
    await set_pack(world, mode="shadow")
    got = await pull(world, "C")
    assert not is_tombstone(got[PAYER]) and "secret" in json.dumps(got[PAYER])
    (outcome, rail, actor, detail), = await events(world)
    assert outcome == "would_refuse" and rail == "card export" and detail["cards"] == 1


async def test_the_frames_off_and_an_organization_with_no_residency_pack_export_as_before(world, monkeypatch):
    async def boom(*a, **k):
        raise AssertionError("the frame's off must read nothing")
    real = pr.export_residency
    monkeypatch.setattr(pr, "export_residency", boom)
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "off")
    got = await pull(world, "C")
    assert not is_tombstone(got[PAYER]) and await events(world) == []
    monkeypatch.setattr(pr, "export_residency", real)
    await set_pack(world, org=ORG, regions=("de", "be", "us"))              # the pack now names us: nothing to withhold from c
    monkeypatch.setenv("COMPLIANCE_PACKS_MODE", "enforce")
    got = await pull(world, "C")
    assert not is_tombstone(got[PAYER]) and await events(world) == []


# ── the accept ──────────────────────────────────────────────────────────────────────────────────────────────

async def room_with_request_from(mk, home):
    async with mk() as db:
        conv = await rooms.create_room(db, OWNER, "Work room", None, "request")
        await db.execute(text("UPDATE conversations SET org_id = :o WHERE id = :c"), {"o": ORG, "c": conv.id})
        await db.commit()
    async with mk() as db:
        await rooms.seat_remote(db, conv.id, f"ada@{home}", "Ada", home)          # the pack allowed it when it asked
    return conv.id


async def seat_state(mk, room):
    async with mk() as s:
        return (await s.execute(text("SELECT state FROM conversation_participants WHERE conversation_id = :c AND ptype = 'remote'"), {"c": room})).scalar_one()


async def accept(mk, room, home):
    async with mk() as db:
        return await rooms.room_action(db, room, OWNER, "accept", f"ada@{home}")


async def test_an_accept_of_a_request_made_before_the_pack_tightened_is_refused_and_the_request_stays(world):
    room = await room_with_request_from(world, B)
    assert await seat_state(world, room) == "pending"
    await set_pack(world, regions=("de",))                                  # b (be) is now outside
    with pytest.raises(cs.ChatError) as e:
        await accept(world, room, B)
    assert e.value.status_code == 403 and "supervisor" in e.value.detail and "declares be" in e.value.detail, e.value.detail
    assert await seat_state(world, room) == "pending"
    (outcome, rail, actor, detail), = await events(world)
    assert outcome == "refused" and rail == "room accept" and detail["far_registry"] == B
    await set_pack(world)                                                   # the pack widens again: the same accept now seats it
    await accept(world, room, B)
    assert await seat_state(world, room) == "active"
    assert len(await events(world)) == 1


async def test_shadow_accepts_and_counts_and_an_accept_inside_the_regions_writes_nothing(world):
    room = await room_with_request_from(world, B)
    await accept(world, room, B)
    assert await seat_state(world, room) == "active" and await events(world) == []
    room2 = await room_with_request_from(world, B)
    await set_pack(world, regions=("de",), mode="shadow")
    await accept(world, room2, B)
    assert [x[0] for x in await events(world)] == ["would_refuse"]
