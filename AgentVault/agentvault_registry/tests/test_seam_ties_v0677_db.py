"""V0677 77-S1 (the seam, part 1): migration 0268_payout_transfer_ties on a REAL Postgres whose schema the MIGRATIONS
built (`alembic upgrade head` on an empty database, as every real registry's is), and a payout's tie through a real route.

  1. guild_work_orders.payout_transfer_id and contract_milestones.payout_transfer_id exist (varchar 160), are indexed
     where they are set, and take a value through services/payout_ties (the first written stays);
  2. 0268 is in the chain (the V0677 cut puts later revisions above it); the downgrade from 0268 to its parent removes
     exactly the two columns and their indexes (no policy row is touched), the upgrade puts them back, and a second
     upgrade over a schema that already has them succeeds;
  3. an organization's held payout replayed through the real route (routers/org_commission.end_held_payout, the
     schema the models build) keeps the transfer its answer names on the order.

RED before the change: there is no 0268 and no column. Skipped unless ORGS_TEST_DB names a throwaway database it may
WIPE (postgresql+asyncpg://...). Skipped, never silently passed.
"""
from __future__ import annotations

import os
import pathlib
import re
import subprocess
import sys

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from tests.test_org_commission_db import _end, _grant, _held_order, _seed, door, held, maker  # noqa: E402,F401 (fixtures)

ALEMBIC = pathlib.Path(__file__).resolve().parents[1] / "alembic"
#: 0268 and the revision it is chained on (read from the file: the V0677 cut re-chains it, and later revisions follow it)
HEAD = "0268_payout_transfer_ties"
BEFORE = re.search(r'^down_revision(?:: [^=]+)? = "([^"]+)"$', (ALEMBIC / "versions" / f"{HEAD}.py").read_text(), re.M).group(1)
XFER = "8a1f2c3d-4e5b-4c6d-9e7f-0a1b2c3d4e5f"


def alembic(verb: str, target: str) -> subprocess.CompletedProcess:
    """`alembic upgrade|downgrade <target>` against the test database, in a fresh interpreter (alembic/env.py reads
    settings.DATABASE_URL at import)."""
    code = ("from alembic.config import Config; from alembic import command; c = Config(); "
            f"c.set_main_option('script_location', {str(ALEMBIC)!r}); command.{verb}(c, {target!r})")
    return subprocess.run([sys.executable, "-c", code], env=dict(os.environ, DATABASE_URL=URL), capture_output=True,
                          text=True, timeout=900)


@pytest.fixture
async def migrated():
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
    up = alembic("upgrade", "head")
    assert up.returncode == 0, up.stderr[-3000:]
    yield engine
    await engine.dispose()


async def _scalar(engine, sql, **p):
    async with engine.connect() as c:
        return (await c.execute(text(sql), p)).scalar()


async def _columns(engine):
    async with engine.connect() as c:
        return {(r[0], r[1], r[2], r[3]) for r in (await c.execute(text(
            "SELECT table_name, column_name, data_type, character_maximum_length FROM information_schema.columns "
            "WHERE table_schema = 'public' AND column_name = 'payout_transfer_id'"))).all()}


async def _indexes(engine):
    async with engine.connect() as c:
        return {r[0] for r in (await c.execute(text(
            "SELECT indexname FROM pg_indexes WHERE schemaname = 'public' AND indexname IN "
            "('ix_gwo_payout_transfer_id', 'ix_ctm_payout_transfer_id')"))).all()}


async def test_the_two_columns_take_the_transfer_that_paid_and_keep_the_first(migrated):
    from agentvault_registry.services import payout_ties

    class _Answer:
        def __init__(self, tx):
            self.tx = tx

        def json(self):
            return {"status": "completed", "transfer_id": self.tx}
    assert await _columns(migrated) == {("guild_work_orders", "payout_transfer_id", "character varying", 160),
                                        ("contract_milestones", "payout_transfer_id", "character varying", 160)}
    assert await _indexes(migrated) == {"ix_gwo_payout_transfer_id", "ix_ctm_payout_transfer_id"}
    mk = async_sessionmaker(migrated, expire_on_commit=False)
    async with mk() as db:
        await db.execute(text(
            "INSERT INTO guild_work_orders (id, poster_did, title, bounty, currency, fee_bps, status, worker_did, worker_home_registry) "
            "VALUES ('gwo_seam0001', 'did:p', 't', 10, 'ECU', 250, 'settling', 'did:w', 'https://asia.example')"))
        await db.execute(text("INSERT INTO contracts (id, client_did, title, currency, total_amount) "
                              "VALUES ('ctr_seam0001', 'did:c', 't', 'ECU', 10)"))
        await db.execute(text("INSERT INTO contract_milestones (id, contract_id, seq, title, amount) "
                              "VALUES ('ctm_seam0001', 'ctr_seam0001', 1, 'm', 10)"))
        assert await payout_ties.record_order_payout(db, "gwo_seam0001", _Answer(XFER)) == XFER
        assert await payout_ties.record_milestone_payout(db, "ctr_seam0001", 1, _Answer(XFER)) == XFER
        await payout_ties.record_order_payout(db, "gwo_seam0001", _Answer("another-transfer"))      # never overwrites
        await payout_ties.record_milestone_payout(db, "ctr_seam0001", 1, _Answer("another-transfer"))
        await db.commit()
    assert await _scalar(migrated, "SELECT payout_transfer_id FROM guild_work_orders WHERE id = 'gwo_seam0001'") == XFER
    assert await _scalar(migrated, "SELECT payout_transfer_id FROM contract_milestones WHERE id = 'ctm_seam0001'") == XFER


async def test_0268_downgrades_taking_out_exactly_its_columns_and_the_upgrade_restores_them(migrated):
    to = alembic("downgrade", HEAD)   # from the chain's head (the cut's, later than 0268) to 0268 itself
    assert to.returncode == 0, to.stderr[-3000:]
    assert await _scalar(migrated, "SELECT version_num FROM alembic_version") == HEAD
    assert len(await _columns(migrated)) == 2 and len(await _indexes(migrated)) == 2
    policies = await _scalar(migrated, "SELECT count(*) FROM event_emission_policies")
    down = alembic("downgrade", BEFORE)
    assert down.returncode == 0, down.stderr[-3000:]
    assert await _scalar(migrated, "SELECT version_num FROM alembic_version") == BEFORE
    assert await _columns(migrated) == set() and await _indexes(migrated) == set()
    assert await _scalar(migrated, "SELECT count(*) FROM event_emission_policies") == policies, "no policy row is touched"
    up = alembic("upgrade", HEAD)
    assert up.returncode == 0, up.stderr[-3000:]
    assert len(await _columns(migrated)) == 2 and len(await _indexes(migrated)) == 2
    # idempotent: a schema that already has the columns (an interrupted upgrade, a model-built database) upgrades again
    async with migrated.begin() as c:
        await c.execute(text("UPDATE alembic_version SET version_num = :v"), {"v": BEFORE})
    up = alembic("upgrade", "head")
    assert up.returncode == 0, up.stderr[-3000:]
    assert len(await _columns(migrated)) == 2 and len(await _indexes(migrated)) == 2


async def test_a_replayed_held_payout_keeps_the_transfer_on_the_order(maker, door, held):
    seed = await _seed(maker)
    await _grant(maker, seed.agent, f"org:{seed.org}", ["guild.post_for_org"])
    oid = await _held_order(maker, seed, stage_agent=seed.agent)
    held.answer = held.Resp(200, {"status": "completed", "transfer_id": XFER})
    out = await _end(door, maker, seed, oid, "replay")
    assert out["status"] == "settled", out
    async with maker() as s:
        status, tx = (await s.execute(text("SELECT status, payout_transfer_id FROM guild_work_orders WHERE id = :o"),
                                      {"o": oid})).first()
    assert (status, tx) == ("settled", XFER)


async def test_a_tie_write_that_fails_cannot_abort_the_transaction_it_rides_in(migrated, monkeypatch):
    """Real Postgres, asyncpg: the tie's write names a column that does not exist. Inside its SAVEPOINT the failure is
    rolled back alone and the transaction goes on to commit; the control shows the same statement without a savepoint
    aborts the whole transaction, which is what would leave an order unsettled after its money moved."""
    import types as _types

    from agentvault_registry.services import payout_ties

    answer = _types.SimpleNamespace(json=lambda: {"transfer_id": "xfer-savepoint-probe"})
    broken = "UPDATE guild_work_orders SET no_such_column = :t WHERE id = :o"
    mk = async_sessionmaker(migrated, expire_on_commit=False)

    monkeypatch.setattr(payout_ties, "_ORDER_SQL", broken)
    async with mk() as db:
        await db.execute(text("SELECT set_config('seam.probe', 'before-the-tie', true)"))   # this transaction's own mark
        assert await payout_ties.record_order_payout(db, "gwo_none", answer) is None
        # the settle's own statements still run in the SAME transaction, and it commits
        assert (await db.execute(text("SELECT current_setting('seam.probe', true)"))).scalar() == "before-the-tie"
        await db.execute(text("SELECT count(*) FROM guild_work_orders"))
        await db.commit()

    # control: the same failing statement with no savepoint aborts the transaction
    async with mk() as db:
        await db.execute(text("SELECT set_config('seam.probe', 'before-the-tie', true)"))
        with pytest.raises(Exception):
            await db.execute(text(broken), {"t": "x", "o": "gwo_none"})
        with pytest.raises(Exception) as aborted:
            await db.execute(text("SELECT 1"))
        assert "abort" in str(aborted.value).lower(), str(aborted.value)[:200]
        await db.rollback()
