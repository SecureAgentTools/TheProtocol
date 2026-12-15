"""V0670 70-C17 (Guild gwo_931c8a3dfccb895caf4a228b): a home's mTLS identity change reaches its mirrors, on a REAL Postgres through the real ingest.

K2 (V0669's federation test of a room that asks every agent for an active mTLS identity) refused an enrolled agent for its whole 150 s window on the V0670 pair
proof's run 2: "the host's copy of your card shows no mTLS identity yet; it updates within hours". The host decides from its own copy of the card (services/chat_rooms.
_mirrored_mtls reads card_data.federation_metadata.mtls_enabled). Enrolment, disable and revoke at the home DO move the home card (every flip calls
_patch_agent_card_mtls, which rewrites card_data.federation_metadata with flag_modified), so the question was what the host does with the home's copy.

Read in the source (crud/crud_peer_registry.upsert_agent_cards_from_peer): the change-detection gate compares a copy with the stored mirror after `_norm_card` has dropped
the WHOLE `federation_metadata` block (it carries per-registry bookkeeping that differs across the mesh). `spiffe_id` and `mtls_enabled` live in that same block, so a home
copy whose only change is the identity reads "unchanged" and is never written. Only a first-time insert carries the flags, and a later write brings them only when some OTHER
field changed. Production fits it, read-only: the four session agents enrolled on Shenzhen at 09:03-09:04Z; EU's copies of their cards show mtls_enabled true but were last
written at 14:10Z, a minute after the home cards changed at 14:09Z with the logo (iconUrl, a field the comparison keeps): the flags rode the logo five hours after enrolment.

Pinned here, through the real ingest on real rows:
  * a mirror without the flags, then the home's copy with them, is UPDATED and the mirror carries them (RED before the fix: "unchanged");
  * a revoke or disable (the flags gone from the home's copy) reaches a mirror that held them;
  * a changed spiffe_id reaches it;
  * the churn guard stays: a copy that differs only in the per-registry bookkeeping of federation_metadata is "unchanged" and writes nothing (§2026-06-16, the relay churn
    it ended), and so is a copy identical in its identity;
  * a NATIVE card is never overwritten by a peer's copy (the OWL24 rule), whatever its identity says.
The ingest's own transport (the federation channel) is the only stand-in: the function is called as the pull calls it, with `from_origin` true (the copy is from the card's home).

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...). Skipped, never silently passed.
"""
from __future__ import annotations

import copy
import datetime as dt
import os
import uuid

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402

PEER = "spiffe://sandbox-b.theprotocol.cloud/service/registry"
TD = "sandbox-b.theprotocol.cloud"
DID = "did:theprotocol:sandbox-b.theprotocol.cloud:915dd121-04ef-4c15-a6fa-227869d91e94"


def _meta(**over):
    m = {"origin_registry_name": "Sandbox Beta", "source_registry": PEER, "first_synced_from": PEER}
    m.update(over)
    return m


def _card(meta, *, name="k2-agent"):
    return {"name": name, "description": "probe", "url": "https://agent.example.test/a2a", "version": "1.0", "capabilities": {}, "skills": [],
            "did": DID, "federation_metadata": meta}


def _copy(card_id, cd, minutes=0):
    t = dt.datetime(2026, 11, 22, 5, 0, 0, tzinfo=dt.timezone.utc) + dt.timedelta(minutes=minutes)
    return {"id": card_id, "name": cd["name"], "description": "probe", "is_active": True, "updated_at": t.isoformat(), "card_data": copy.deepcopy(cd)}


@pytest.fixture(autouse=True)
def _plain_ingest(monkeypatch):
    monkeypatch.setenv("LISTING_PROPAGATION_MODE", "off")
    monkeypatch.delenv("FEDERATION_INGEST_FAIL_CLOSED", raising=False)


@pytest.fixture
async def maker():
    base = create_async_engine(URL)
    async with base.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS mirror CASCADE"))
        await conn.execute(text("CREATE SCHEMA mirror"))
    await base.dispose()
    eng = create_async_engine(URL, connect_args={"server_settings": {"search_path": "mirror"}})
    async with eng.begin() as conn:
        await conn.run_sync(models.Base.metadata.create_all)
    yield async_sessionmaker(eng, expire_on_commit=False)
    await eng.dispose()
    base = create_async_engine(URL)   # the schemas this fixture built go when it ends: a later test on this database must not meet their tables
    async with base.begin() as conn:
        for schema in ("mirror",):
            await conn.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
    await base.dispose()


async def _ingest(maker, card_id, cd, minutes=0):
    from agentvault_registry.crud import crud_peer_registry as crud
    async with maker() as db:
        res = await crud.upsert_agent_cards_from_peer(db=db, peer_svid=PEER, agent_card=_copy(card_id, cd, minutes), peer_trust_domain=TD, from_origin=True)
        await db.commit()
    return res


async def _stored(maker, card_id):
    async with maker() as db:
        row = (await db.execute(select(models.AgentCard).where(models.AgentCard.id == uuid.UUID(card_id)))).scalar_one()
        return copy.deepcopy(row.card_data), row.updated_at


async def _mirror_without_the_flags(maker):
    cid = str(uuid.uuid4())
    assert await _ingest(maker, cid, _card(_meta())) == "created"
    return cid


async def test_a_mirror_without_the_flags_takes_the_homes_enrolment(maker):
    cid = await _mirror_without_the_flags(maker)
    enrolled = _card(_meta(spiffe_id="spiffe://sandbox-b.theprotocol.cloud/agent/a1", mtls_enabled=True))
    res = await _ingest(maker, cid, enrolled, minutes=5)
    stored, _ = await _stored(maker, cid)
    assert res == "updated", f"the home's copy, whose only change is the enrolment, answered {res!r}: the identity never reaches the mirror"
    assert stored["federation_metadata"].get("mtls_enabled") is True and stored["federation_metadata"].get("spiffe_id", "").endswith("/a1")


async def test_a_revoke_or_disable_reaches_a_mirror_that_held_the_flags(maker):
    cid = str(uuid.uuid4())
    assert await _ingest(maker, cid, _card(_meta(spiffe_id="spiffe://x/a1", mtls_enabled=True))) == "created"
    res = await _ingest(maker, cid, _card(_meta()), minutes=5)        # the home popped both keys
    stored, _ = await _stored(maker, cid)
    assert res == "updated" and "mtls_enabled" not in stored["federation_metadata"] and "spiffe_id" not in stored["federation_metadata"], (res, stored["federation_metadata"])


async def test_a_changed_spiffe_id_reaches_the_mirror(maker):
    cid = str(uuid.uuid4())
    await _ingest(maker, cid, _card(_meta(spiffe_id="spiffe://x/a1", mtls_enabled=True)))
    res = await _ingest(maker, cid, _card(_meta(spiffe_id="spiffe://x/a2", mtls_enabled=True)), minutes=5)
    stored, _ = await _stored(maker, cid)
    assert res == "updated" and stored["federation_metadata"]["spiffe_id"] == "spiffe://x/a2"


async def test_CONTROL_bookkeeping_alone_is_still_unchanged_and_writes_nothing(maker):
    cid = str(uuid.uuid4())
    await _ingest(maker, cid, _card(_meta(spiffe_id="spiffe://x/a1", mtls_enabled=True)))
    before_cd, before_at = await _stored(maker, cid)
    res = await _ingest(maker, cid, _card(_meta(spiffe_id="spiffe://x/a1", mtls_enabled=True, last_synced_at="2026-11-22T05:09:00", protocol_version="9")), minutes=9)
    after_cd, after_at = await _stored(maker, cid)
    assert res == "unchanged" and after_at == before_at and after_cd == before_cd, "the relay-churn guard (§2026-06-16) must keep ignoring per-registry bookkeeping"


async def test_CONTROL_an_identical_copy_is_unchanged(maker):
    cid = await _mirror_without_the_flags(maker)
    assert await _ingest(maker, cid, _card(_meta()), minutes=3) == "unchanged"


async def test_CONTROL_a_native_card_is_never_overwritten_by_a_peers_copy(maker):
    cid = str(uuid.uuid4())
    native = _card({})          # no source_registry: it originated here
    async with maker() as db:
        db.add(models.Developer(id=1, name="owner", email="owner@example.org", hashed_password="x", handle="owner", is_verified=True))
        await db.flush()
        db.add(models.AgentCard(id=uuid.UUID(cid), developer_id=1, agent_did=DID, name="native", description="probe", card_data=native, is_active=True))
        await db.commit()
    res = await _ingest(maker, cid, _card(_meta(spiffe_id="spiffe://x/a1", mtls_enabled=True)), minutes=5)
    stored, _ = await _stored(maker, cid)
    assert res == "skipped" and "mtls_enabled" not in (stored.get("federation_metadata") or {})
