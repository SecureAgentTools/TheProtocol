"""V0674 74-RT (order gwo_799148a78ab0b5425e4f81a3; V0674 row 11, 73-P5b's finding, session-tester, work room seq 987): a residency pack reaches the
copies peers already hold. On a REAL PostgreSQL through the REAL pack write (services/content_changes.DbStore.apply and .undo, the one writer of
organizations.settings.compliance_packs) and the REAL federation feed (routers/federation_sync.get_agent_cards_for_sync, 73-P5b's harness).

Measured on V0673: the card feed is incremental, so when an organization's data_residency pack started to enforce, or its regions narrowed, a peer
outside the regions kept the full copies it had pulled before, until each card next changed.

Pinned (CLAUDE.md §ENFPROP: touch the card at every flip): when the organization's residency starts to apply or tightens (a pack enforced, a region
removed), its NATIVE cards move once on the pack write's own transaction, so a peer's next incremental pull carries the tombstones; an undo that
narrows does the same. Widening touches nothing, a shadow pack touches nothing, and no other card moves (another organization's, an agent of none,
a mirrored copy of another registry's card).

RED before: no card moved, and the peer's next incremental pull carried nothing for the organization's agent.
Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import datetime as dt
import os

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import Response  # noqa: E402
from sqlalchemy import text  # noqa: E402

from tests.test_pack_residency_pay_export_v0673_db import (  # noqa: E402,F401  (`world` is 73-P5b's fixture)
    FREE_PAYER, LEGACY_C, LONER, ORG, PAYER, PEER_SVID, is_tombstone, set_pack, world,
)

TARGET = "supervisor"


def rules(regions=("de", "be"), mode="enforce"):
    return {"data_residency": {"regions": list(regions), "mode": mode}}


@pytest.fixture(autouse=True)
def _governed(monkeypatch):
    from agentvault_registry.services import code_changes

    async def _ok(self):
        return None
    monkeypatch.setattr(code_changes.DbStore, "check_governing", _ok)                    # the pack write as the governing registry applies it


async def apply(mk, after):
    from agentvault_registry.services import content_changes as cc
    async with mk() as db:
        return await cc.DbStore(db).apply(ORG, "compliance_pack", TARGET, {}, {"after": after}, "a residency pack")


async def undo(mk, before, after):
    from agentvault_registry.services import content_changes as cc
    async with mk() as db:
        await cc.DbStore(db).undo(ORG, "compliance_pack", TARGET, before, after)


async def stamps(mk):
    async with mk() as s:
        return {r[0]: r[1] for r in (await s.execute(text("SELECT agent_did, updated_at FROM agent_cards"))).all()}


def moved(before, after):
    return {d for d in after if before.get(d) != after[d]}


async def pull_since(mk, peer, since):
    from agentvault_registry.routers.federation_sync import get_agent_cards_for_sync
    async with mk() as db:
        page = await get_agent_cards_for_sync(since=since, limit=100, paged=False, peer_protocol_version="1.0", listing_carry=True, db=db,
                                              spiffe_id=PEER_SVID[peer], response=Response())
    out = {}
    for c in page:
        c = c.model_dump(mode="json") if hasattr(c, "model_dump") else dict(c)
        out[(c["card_data"] or {}).get("did")] = c
    return out


@pytest.mark.asyncio
async def test_a_pack_moved_to_enforce_moves_every_native_card_of_the_organization_once(world):
    await set_pack(world, mode="shadow")
    t0 = await stamps(world)
    await apply(world, rules(mode="enforce"))
    t1 = await stamps(world)
    assert moved(t0, t1) == {PAYER}, moved(t0, t1)                                          # red before: nothing moved
    assert t1[LONER] == t0[LONER] and t1[FREE_PAYER] == t0[FREE_PAYER] and t1[LEGACY_C] == t0[LEGACY_C]


@pytest.mark.asyncio
async def test_a_narrowed_region_moves_them(world):
    t0 = await stamps(world)                                                                 # enforced on de and be
    await apply(world, rules(("de",)))
    assert moved(t0, await stamps(world)) == {PAYER}


@pytest.mark.asyncio
async def test_a_widened_region_and_a_shadow_pack_move_nothing(world):
    t0 = await stamps(world)
    await apply(world, rules(("de", "be", "fr")))                                            # widening
    assert moved(t0, await stamps(world)) == set()
    await set_pack(world, mode="shadow")
    t1 = await stamps(world)
    await apply(world, rules(("de",), mode="shadow"))                                        # a shadow pack narrows: it acts on nothing
    assert moved(t1, await stamps(world)) == set()


@pytest.mark.asyncio
async def test_an_undo_that_narrows_moves_them_and_one_that_widens_does_not(world):
    t0 = await stamps(world)
    before, after = await apply(world, rules(("de", "be", "fr")))                            # widened: nothing moves
    assert moved(t0, await stamps(world)) == set()
    t1 = await stamps(world)
    await undo(world, before, after)                                                         # back to de and be: it narrows
    assert moved(t1, await stamps(world)) == {PAYER}


@pytest.mark.asyncio
async def test_a_peer_outside_the_regions_gets_the_tombstone_on_its_next_incremental_pull(world):
    await set_pack(world, mode="shadow")
    first = await pull_since(world, "C", None)                                               # C declares us: shadow, so it reads the card in full
    assert PAYER in first and not is_tombstone(first[PAYER])
    cursor = max(dt.datetime.fromisoformat(str(c["updated_at"])) for c in first.values()) + dt.timedelta(microseconds=1)   # past every card it read
    await apply(world, rules(mode="enforce"))
    nxt = await pull_since(world, "C", cursor)
    assert PAYER in nxt and is_tombstone(nxt[PAYER]), sorted(nxt)                          # red before: the card did not change, so nothing came
    assert LONER not in nxt and FREE_PAYER not in nxt                                        # nothing else moved for the peer
