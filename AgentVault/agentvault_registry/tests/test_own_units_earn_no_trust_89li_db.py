"""V0689 89-LI (X8): units between one's own agents earn no trust, by the one related-party rule.

Under TRUST_FOLD_MODE=on a transfer between two agents of one person or one organization writes nothing to their trust pair; where the
registry cannot tell whose an agent is, the transfer counts as before, and under off everything does. The rebuild from the event store
(an empty table) keeps the same rule.

Skipped unless FIRMS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://..., its name starting with test_).
"""
from __future__ import annotations

import os
from decimal import Decimal
from urllib.parse import urlparse

import pytest

PG = os.environ.get("FIRMS_TEST_DB")
if not PG:
    pytest.skip("needs a REAL Postgres database it may wipe: set FIRMS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from tests._doubles import StrictEmitter  # noqa: E402

A1, A2 = "did:theprotocol:ada-one", "did:theprotocol:ada-two"        # one person's
B = "did:theprotocol:ben"                                             # another person's
M1, M2 = "did:theprotocol:mia", "did:theprotocol:noa"                 # two people of one organization
TREASURY = "did:theprotocol:org-x-treasury"                           # made by someone outside, so only its organization ties it
OWNERS = "did:theprotocol:orla"                                       # of the organization's owner, itself no member
FAR = "did:theprotocol:elsewhere.test:00000000-0000-4000-8000-000000000001"   # no row here: another registry's


@pytest.fixture()
async def world(monkeypatch):
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from agentvault_registry import models
    assert urlparse(PG).path.lstrip("/").startswith("test_"), "name a database whose name starts with test_"
    monkeypatch.setenv("TRUST_FOLD_MODE", "on")
    engine = create_async_engine(PG)
    async with engine.begin() as c:
        await c.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await c.execute(text("CREATE SCHEMA public"))
        await c.run_sync(models.Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as s:
        for n in (1, 2, 3, 4, 5):
            s.add(models.Developer(id=n, name=f"dev{n}", email=f"dev{n}@example.org", hashed_password="x", is_verified=True))
        await s.flush()
        s.add(models.Organization(id="org-x", name="X", slug="x", owner_id=3, treasury_agent_did=TREASURY))
        await s.flush()
        for did, dev, org in ((A1, 1, None), (A2, 1, None), (B, 2, None), (M1, 4, "org-x"), (M2, 2, "org-x"), (TREASURY, 5, None),
                              (OWNERS, 3, None)):
            s.add(models.Agent(did=did, client_id=f"c-{did[-12:]}", hashed_client_secret="x", creator_developer_id=dev, organization_id=org))
        await s.commit()
    yield maker
    await engine.dispose()


async def _pairs(maker):
    async with maker() as s:
        return sorted(tuple(r) for r in (await s.execute(text("SELECT from_did, to_did FROM local_trust_scores"))).all())


async def _pay(maker, sender, receiver):
    from agentvault_registry.services import local_trust_updater as lt
    async with maker() as s:
        await lt.on_transfer_completed(s, from_did=sender, to_did=receiver, amount=Decimal("5"))
        await s.commit()


@pytest.mark.parametrize("sender,receiver", [(A1, A2), (M1, M2), (M1, TREASURY), (TREASURY, M2), (OWNERS, TREASURY)],
                         ids=["one person", "one organization", "to its treasury", "from its treasury", "its owner to its treasury"])
async def test_units_between_ones_own_agents_earn_no_trust(world, sender, receiver):
    await _pay(world, sender, receiver)
    assert await _pairs(world) == []


@pytest.mark.parametrize("sender,receiver", [(A1, B), (M1, B), (A1, FAR), (FAR, A1)],
                         ids=["another person", "outside the organization", "receiver unknown here", "sender unknown here"])
async def test_units_to_another_or_to_an_unknown_one_count_as_before(world, sender, receiver):
    await _pay(world, sender, receiver)
    assert await _pairs(world) == [(sender, receiver)]


async def test_the_pairs_an_agent_has_stay_and_only_a_new_unit_of_its_own_adds_nothing(world, monkeypatch):
    """A bond matures by the agent's standing among all, so what is written stays as it is."""
    async def rows():
        async with world() as s:
            return sorted(tuple(r) for r in (await s.execute(text(
                "SELECT from_did, to_did, satisfactory, tx_volume, local_trust FROM local_trust_scores"))).all())
    monkeypatch.setenv("TRUST_FOLD_MODE", "off")
    await _pay(world, A1, A2)
    await _pay(world, B, A2)
    before = await rows()
    monkeypatch.setenv("TRUST_FOLD_MODE", "on")
    await _pay(world, A1, A2)
    assert await rows() == before
    await _pay(world, B, A2)
    after = await rows()
    assert after[0] == before[0] and after[1][2] == before[1][2] + 1, (before, after)


async def test_where_the_switch_is_off_every_transfer_counts(world, monkeypatch):
    monkeypatch.setenv("TRUST_FOLD_MODE", "off")
    await _pay(world, A1, A2)
    assert await _pairs(world) == [(A1, A2)]


async def test_a_read_that_fails_leaves_the_transfer_counted_and_the_session_whole(world, monkeypatch):
    from agentvault_registry.services import related_party

    async def broken(db, did, **kw):
        await db.execute(text("SELECT 1 FROM no_such_table"))
    monkeypatch.setattr(related_party, "side", broken)
    await _pay(world, A1, A2)
    assert await _pairs(world) == [(A1, A2)]


async def test_the_record_after_a_transfer_keeps_the_rule(world):
    from agentvault_registry.routers import teg_integration as ti
    async with world() as s:
        await ti._record_transfer_ancillary(s, A1, A2, "5", "tx-own", Decimal("0"), None)
        await ti._record_transfer_ancillary(s, A1, B, "5", "tx-other", Decimal("0"), None)
    assert await _pairs(world) == [(A1, B)]


async def test_the_rebuild_from_the_event_store_keeps_the_rule(world, monkeypatch):
    from agentvault_registry.services import local_trust_updater as lt
    moved = [{"data": {"from": a, "to": b, "amount": "5"}} for a, b in ((A1, A2), (M1, M2), (A1, B))]

    class _Store:
        def __init__(self, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, *, params, **kw):
            from types import SimpleNamespace
            events = moved if params["event_type"] == "TokensTransferred" else []
            return SimpleNamespace(status_code=200, json=lambda: events, headers={})

    monkeypatch.setattr(lt.httpx, "AsyncClient", _Store)
    emitter = StrictEmitter()      # the rebuild takes the store's address and key from it, and writes nothing to it
    emitter.event_store_url, emitter.internal_api_key = "https://store.test", "k"
    monkeypatch.setattr("agentvault_registry.event_emitter.get_event_emitter", lambda: emitter)
    async with world() as s:
        assert await lt.backfill_from_event_store(s) == 1
        await s.commit()
    assert await _pairs(world) == [(A1, B)] and emitter.received == []
