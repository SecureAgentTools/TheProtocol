"""70-C17's red test (V0670/V0671): a host's copy of an agent card learns the agent's mTLS identity within one pull, and loses it within one
pull after the identity is disabled.

V0670's pair proof (run 2, K2 chat_rooms_mtls_rule_a_lapse_is_refused_and_the_rule_off_restores_the_held_seat) refused an enrolled remote
agent for its whole window: "the host's copy of your card shows no mTLS identity yet". On production the Shenzhen session agents' flags
reached EU's copies five hours after enrolment, with an unrelated logo change (work room seq 458).

Two REAL Postgres databases: the home runs the real feed (routers/federation_sync.get_agent_cards_for_sync, paged, as a peer pulls it); the
host runs the real ingest (crud_peer_registry.upsert_agent_cards_from_peer, from the card's home); the enrolment and the disable are the
home's own card patch (routers/agent_mtls._patch_agent_card_mtls, what enable-mtls and disable-mtls call). The host's answer is read from its
copy's card_data (federation_metadata.mtls_enabled). Since V0674 74-KS the room rule reads the agent's HOME's word and never this copy; the
copy still follows (what discovery and the agent's card show).

  1. the host mirrors the card before the agent enrols; the agent enrols; the next pull carries the card (its updated_at moved) and the host's
     copy then shows the identity;
  2. the identity disabled: the next pull, and the host's copy no longer shows it;
  3. the control: a repeated identical copy is still not written (a quiet mesh stays quiet).

Skipped unless ORGS_TEST_DB and ORGS_TEST_PEER_DB name two throwaway databases it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import datetime as dt
import os
import uuid

import pytest

HOME = os.environ.get("ORGS_TEST_DB")
PEER = os.environ.get("ORGS_TEST_PEER_DB")
if not (HOME and PEER):
    pytest.skip("needs two REAL Postgres databases it may wipe: set ORGS_TEST_DB and ORGS_TEST_PEER_DB. Skipped, "
                "never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

EPOCH = dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc)
PEER_SVID = "spiffe://peer.test/service/peer-registry"
HOME_SVID = "spiffe://home.test/service/home-registry"
SPIFFE = "spiffe://home.test/agent/session-code"


async def _fresh(url):
    from agentvault_registry.models import Base
    engine = create_async_engine(url)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


@pytest.fixture
async def home(monkeypatch):
    async def no_record(db, dids):
        return {}
    monkeypatch.setattr("agentvault_registry.services.track_record.compact_track_records", no_record)
    monkeypatch.setattr("agentvault_registry.core.public_url.public_ui_origin", lambda: "https://home.example")
    monkeypatch.setattr("agentvault_registry.core.public_url.public_ui_url_static", lambda: "https://home.example/ui")
    engine, maker = await _fresh(HOME)
    yield maker
    await engine.dispose()


@pytest.fixture
async def peer():
    engine, maker = await _fresh(PEER)
    yield maker
    await engine.dispose()


def _exportable_card(did):
    from agentvault import AgentCard
    card = {"protocolVersion": "0.3.0", "humanReadableId": "home/session-code", "agentVersion": "1.0.0", "name": "session-code",
            "description": "the implementation lane", "url": "https://home.example/a2a",
            "provider": {"name": "Acme Labs", "url": "https://home.example"}, "capabilities": {},
            "authSchemes": [{"scheme": "none"}], "defaultInputModes": ["text/plain"], "defaultOutputModes": ["text/plain"],
            "skills": [{"id": "implement", "name": "Implement", "description": "writes code", "tags": ["code"]}], "did": did}
    AgentCard.model_validate(card)
    return card


async def _seed(maker):
    from agentvault_registry.models import Agent, AgentCard, Developer
    async with maker() as s:
        dev = Developer(name=f"owner-{uuid.uuid4().hex[:8]}", email=f"o{uuid.uuid4().hex[:6]}@test.local", hashed_password="x",
                        is_verified=True)
        s.add(dev)
        await s.flush()
        did = f"did:theprotocol:home.test:{uuid.uuid4()}"
        s.add(Agent(did=did, client_id=f"c-{uuid.uuid4().hex[:10]}", hashed_client_secret="x", creator_developer_id=dev.id,
                    status="active", enforcement_status="active"))
        await s.flush()
        s.add(AgentCard(id=uuid.uuid4(), developer_id=dev.id, agent_did=did, name="session-code", description="the implementation lane",
                        is_active=True, card_data=_exportable_card(did)))
        await s.commit()
        return did


async def _flip(maker, did, enabled):
    """What enable-mtls and disable-mtls do to the card: the home's own patch, in a commit of its own."""
    from sqlalchemy import select
    from agentvault_registry.models import Agent
    from agentvault_registry.routers.agent_mtls import _patch_agent_card_mtls
    async with maker() as s:
        agent = (await s.execute(select(Agent).where(Agent.did == did))).scalar_one()
        agent.mtls_enabled = enabled
        agent.spiffe_id = SPIFFE if enabled else None
        await _patch_agent_card_mtls(s, did, SPIFFE if enabled else None, enabled=enabled)
        await s.commit()


async def _pull(home_maker, peer_maker, since):
    """One pull cycle from `since`: the host reads the home's feed and ingests each card from the card's home. Returns the ingest's answers
    for the agent's card and the cursor after the page."""
    from fastapi import Response
    from agentvault_registry.crud import crud_peer_registry
    from agentvault_registry.routers.federation_sync import get_agent_cards_for_sync
    async with home_maker() as h:
        page = await get_agent_cards_for_sync(since=since, limit=100, paged=True, peer_protocol_version="1.0", listing_carry=True,
                                              db=h, spiffe_id=PEER_SVID, response=Response())
    cards = [c.model_dump(mode="json") if hasattr(c, "model_dump") else dict(c) for c in page]
    answers = []
    async with peer_maker() as p:
        for c in cards:
            answers.append(await crud_peer_registry.upsert_agent_cards_from_peer(p, HOME_SVID, c, peer_trust_domain="home.test",
                                                                                 from_origin=True))
    cursor = max((dt.datetime.fromisoformat(str(c["updated_at"])) for c in cards), default=since)
    return answers, cursor


async def _host_sees(peer_maker, did):
    """What the host's copy of the card says of its mTLS identity: True or False, or None when it holds no copy."""
    import json
    from sqlalchemy import text
    async with peer_maker() as p:
        row = (await p.execute(text("SELECT card_data FROM agent_cards WHERE agent_did IN (:d, :dl) AND is_active = true "
                                    "ORDER BY updated_at DESC LIMIT 1"), {"d": did, "dl": did.lower()})).first()
    if row is None:
        return None
    card = json.loads(row[0]) if isinstance(row[0], str) else (row[0] or {})
    return bool(((card or {}).get("federation_metadata") or {}).get("mtls_enabled"))


async def test_the_hosts_copy_follows_an_mtls_flip_within_one_pull(home, peer):
    did = await _seed(home)
    answers, cursor = await _pull(home, peer, EPOCH)
    assert answers == ["created"], answers
    assert await _host_sees(peer, did) is False                    # mirrored before it enrols

    await _flip(home, did, True)
    answers, cursor = await _pull(home, peer, cursor - dt.timedelta(seconds=60))   # the pull's own overlap
    assert answers, "the enrolled card was not in the next page: its updated_at did not move"
    assert await _host_sees(peer, did) is True, f"the host's copy shows no identity one pull after enrolment (ingest said {answers})"

    await _flip(home, did, False)
    answers, cursor = await _pull(home, peer, cursor - dt.timedelta(seconds=60))
    assert await _host_sees(peer, did) is False, f"the host's copy still shows the identity one pull after it was disabled ({answers})"


async def test_a_repeated_identical_copy_is_still_not_written(home, peer):
    did = await _seed(home)
    await _pull(home, peer, EPOCH)
    await _flip(home, did, True)
    await _pull(home, peer, EPOCH)
    answers, _ = await _pull(home, peer, EPOCH)                   # the same copy again
    assert answers == ["unchanged"], answers
