"""V0677 77-XS (order gwo_752c07e74f3c185e929af5ab): the settlement sweep, the I-X3 escrow sum and the candles stop reading whole
histories, each with the same answer as before, on a REAL PostgreSQL.

Measured before on the sandbox (77-F8, read only): the refund sweep (refund_terminal_buys, every 2 s) was a parallel sequential scan
and a sort of Sandbox Beta's 587,412 orders to find none (215 ms a call); the I-X3 sum read the same history every 60 s; every
candles call aggregated a listing's whole tape (about 190,000 trades on each of Beta's two busy listings).

Pinned here:
  - the sweep finds exactly the orders the old query found, in its order, and its plan reads ix_exchange_orders_held_escrow
    (migration 0282's own statement), also as a GENERIC prepared plan (the predicate has no parameter);
  - the I-X3 sum is the old sum to the last digit, an over-refunded order's negative hold included, and reads the same index;
  - the candles are the old candles for every timeframe and limit, on a tape with gaps, and an empty listing has none;
  - and on trades exactly ON a bucket's edge, one microsecond before and after it, for every timeframe (session-planner's
    review probe, folded in: a bucket that also took its upper edge, or a walk that looked at or before a bucket's start,
    passed the gapped tape, whose trades sit off every edge).

RED before: no migration 0282, no terminal_buys_query / buy_holds_query / CANDLES_SQL. Skipped unless ORGS_TEST_DB names a throwaway
database it may WIPE.
"""
from __future__ import annotations

import datetime as dt
import importlib.util
import os
import pathlib
from decimal import Decimal
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import exchange_service as svc  # noqa: E402

MIG = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0282_exchange_held_escrow_ix.py"

OLD_SWEEP = ("SELECT id FROM exchange_orders WHERE side = 'buy' AND status IN ('cancelled', 'expired', 'filled') "
             "AND escrow_amount > (matched_notional + escrow_refunded) ORDER BY updated_at ASC LIMIT :n")
OLD_SUM = ("SELECT coalesce(sum(escrow_amount - matched_notional - escrow_refunded), 0) FROM exchange_orders "
           "WHERE side = 'buy' AND escrow_amount > 0 AND status NOT IN ('rejected', 'funding')")
OLD_CANDLES = """
        SELECT to_timestamp(floor(extract(epoch FROM created_at) / :sec) * :sec) AS bucket,
               (array_agg(price ORDER BY seq ASC))[1]  AS o,
               MAX(price)                              AS h,
               MIN(price)                              AS l,
               (array_agg(price ORDER BY seq DESC))[1] AS c,
               SUM(qty)                                AS v
        FROM exchange_trades
        WHERE listing_id = :lid
        GROUP BY 1 ORDER BY 1 DESC LIMIT :lim
"""
T0 = dt.datetime(2026, 10, 1, 0, 0, 7, 123456, tzinfo=dt.timezone.utc)   # not on any bucket's edge
N_OLD = 6000          # terminal orders whose escrow is all matched or refunded: the history the sweep must not read
N_TRADES = 4000


def _migration():
    spec = importlib.util.spec_from_file_location("m0282", MIG)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


ORDERS_SQL = """
INSERT INTO exchange_orders (id, listing_id, agent_did, side, order_type, price, qty, remaining, escrow_amount, escrow_refunded,
                             matched_notional, status, tif, post_only, created_at, updated_at)
SELECT 'o-' || i, :lid, 'did:theprotocol:xs:a' || (i % 17), CASE WHEN i % 2 = 0 THEN 'buy' ELSE 'sell' END, 'limit', 1.5, 10, 0,
       CASE WHEN i % 2 = 0 THEN 15 ELSE 0 END,
       CASE WHEN i % 2 = 0 AND i % 3 = 1 THEN 15 WHEN i % 2 = 0 AND i % 3 = 2 THEN 6 ELSE 0 END,
       CASE WHEN i % 2 = 0 AND i % 3 = 0 THEN 15 WHEN i % 2 = 0 AND i % 3 = 2 THEN 9 ELSE 0 END,
       (ARRAY['filled', 'expired', 'cancelled'])[1 + i % 3], 'gtc', false,
       CAST(:t0 AS timestamptz) + make_interval(secs => i), CAST(:t0 AS timestamptz) + make_interval(secs => i)
FROM generate_series(1, :n) AS i
"""
# the few that still hold escrow: (id, side, status, escrow, refunded, matched, minutes after t0)
HELD = [
    ("h-filled-1", "buy", "filled", "20.5", "0", "20.000000000000000001", 300),
    ("h-expired-1", "buy", "expired", "15", "4", "0", 10),
    ("h-cancelled-1", "buy", "cancelled", "15", "0", "3.25", 200),
    ("h-expired-2", "buy", "expired", "7", "0", "0", 50),
    ("h-open-1", "buy", "open", "40", "0", "10", 400),
    ("h-partial-1", "buy", "partial", "12", "0", "5", 401),
    ("h-rejected-1", "buy", "rejected", "9", "0", "0", 402),
    ("h-funding-1", "buy", "funding", "8", "0", "0", 403),
    # over-refunded: held is NEGATIVE (-2). I-X3 exists to see this: the old sum counts it, so the new one must too, and the
    # sweep must refund nothing for it (session-lead's review: a HELD_ESCROW narrowed to "escrow > matched + refunded" passed)
    ("h-overrefunded-1", "buy", "expired", "10", "12", "0", 20),
]


@pytest.fixture
async def mk():
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
        await conn.execute(text(_migration().CREATE_SQL))
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as db:
        db.add(models.Developer(id=1, name="owner", email="owner@example.org", hashed_password="x", handle="owner", is_verified=True))
        await db.flush()
        await db.execute(text("INSERT INTO organizations (id, name, slug, owner_id, is_active, settings, treasury_agent_did, created_at, "
                              "updated_at) VALUES ('org-xs', 'Firm XS', 'firm-xs', 1, true, '{}'::jsonb, 'did:theprotocol:xs:t', now(), now())"))
        for lid, sym in (("L1", "XSA"), ("L2", "XSB")):
            db.add(models.ExchangeListing(id=lid, organization_id="org-xs", symbol=sym, display_name=sym, total_shares=1000,
                                          treasury_agent_did="did:theprotocol:xs:t", ipo_price=Decimal("1"), ipo_float=100, created_by_dev=1))
        await db.flush()
        await db.execute(text(ORDERS_SQL), {"lid": "L1", "t0": T0, "n": N_OLD})
        for oid, side, st, esc, ref, mat, mins in HELD:
            await db.execute(text(
                "INSERT INTO exchange_orders (id, listing_id, agent_did, side, order_type, price, qty, remaining, escrow_amount, "
                "escrow_refunded, matched_notional, status, tif, post_only, created_at, updated_at) VALUES (:id, 'L1', "
                "'did:theprotocol:xs:h', :side, 'limit', 1.5, 10, 0, :e, :r, :m, :st, 'gtc', false, :t, :t)"),
                {"id": oid, "side": side, "e": Decimal(esc), "r": Decimal(ref), "m": Decimal(mat), "st": st,
                 "t": T0 + dt.timedelta(minutes=mins)})
        # a tape with gaps: four days of trades, none in any hour whose number is 2 or 3 modulo 7 and none on the second day
        await db.execute(text("""
            INSERT INTO exchange_trades (id, listing_id, buy_order_id, sell_order_id, buyer_did, seller_did, price, qty, notional,
                                         fee_total, fee_org, fee_proto, fee_maker_rebate, settle_status, settle_attempts, created_at)
            SELECT 't-' || i, 'L1', 'o-2', 'o-1', 'did:theprotocol:xs:b', 'did:theprotocol:xs:s', 1 + (i * 7919 % 1000) / 100.0,
                   1 + i % 13, 1, 0, 0, 0, 0, 'settled', 0, ts
            FROM (SELECT i, CAST(:t0 AS timestamptz) + make_interval(secs => i * 83) AS ts FROM generate_series(1, :n) AS i) g
            WHERE extract(hour FROM ts)::int % 7 NOT IN (2, 3) AND date_trunc('day', ts) <> date_trunc('day', CAST(:t0 AS timestamptz)) + interval '1 day'
        """), {"t0": T0, "n": N_TRADES})
        await db.commit()
        await db.execute(text("ANALYZE exchange_orders"))
        await db.execute(text("ANALYZE exchange_trades"))
        await db.commit()
    yield maker
    await engine.dispose()


async def _plan(db, sql, **p) -> str:
    return "\n".join(r[0] for r in (await db.execute(text("EXPLAIN " + sql), p)).all())


async def test_the_sweep_finds_the_same_orders_and_reads_the_held_escrow_index(mk):
    async with mk() as db:
        old = [r[0] for r in (await db.execute(text(OLD_SWEEP), {"n": 50})).all()]
        new = [o.id for o in (await db.execute(svc.terminal_buys_query(50))).scalars().all()]
        assert old == new == ["h-expired-1", "h-expired-2", "h-cancelled-1", "h-filled-1"]   # oldest first, the open ones untouched
        assert "h-overrefunded-1" not in new                       # a negative hold is never refunded
        await db.rollback()
        compiled = svc.terminal_buys_query(50).compile(dialect=db.bind.dialect, compile_kwargs={"literal_binds": True})
        plan = await _plan(db, str(compiled))
        assert "ix_exchange_orders_held_escrow" in plan and "Seq Scan on exchange_orders" not in plan, plan


async def test_even_a_generic_prepared_plan_of_the_sweep_reads_the_index(mk):
    """asyncpg prepares the sweep; after five runs PostgreSQL may keep a GENERIC plan, which cannot read a partial index whose
    predicate needs a parameter. The held-escrow predicate names no parameter, so the generic plan reads it too."""
    async with mk() as db:
        await db.execute(text("SET plan_cache_mode = force_generic_plan"))
        await db.execute(text(
            "PREPARE xs_sweep(text, text, text, text, int) AS SELECT id FROM exchange_orders WHERE side = $1 AND status IN ($2, $3, $4) "
            "AND escrow_amount > (matched_notional + escrow_refunded) AND escrow_amount != (matched_notional + escrow_refunded) "
            "ORDER BY updated_at ASC LIMIT $5"))
        plan = "\n".join(r[0] for r in (await db.execute(text("EXPLAIN EXECUTE xs_sweep('buy', 'cancelled', 'expired', 'filled', 50)"))).all())
        assert "ix_exchange_orders_held_escrow" in plan, plan


async def test_the_ix3_sum_is_the_old_sum_and_reads_the_index(mk):
    async with mk() as db:
        old = (await db.execute(text(OLD_SUM))).scalar_one()
        new = (await db.execute(svc.buy_holds_query())).scalar_one()
        assert Decimal(new) == Decimal(old) == Decimal("65.249999999999999999"), (old, new)   # the -2 hold counted
        compiled = svc.buy_holds_query().compile(dialect=db.bind.dialect, compile_kwargs={"literal_binds": True})
        plan = await _plan(db, str(compiled))
        assert "ix_exchange_orders_held_escrow" in plan and "Seq Scan on exchange_orders" not in plan, plan


async def test_the_candles_are_the_old_candles_for_every_timeframe_and_limit(mk):
    async with mk() as db:
        compared = 0
        for tf, sec in sorted(svc._TF_SECONDS.items()):
            for lim in (1, 2, 7, 120, 500):
                old_rows = (await db.execute(text(OLD_CANDLES), {"sec": sec, "lid": "L1", "lim": lim})).all()
                old = [{"t": r.bucket.isoformat(), "o": str(r.o), "h": str(r.h), "l": str(r.l), "c": str(r.c), "v": int(r.v)}
                       for r in reversed(old_rows)]
                new = await svc.candles(db, SimpleNamespace(id="L1"), tf, lim)
                assert new == old, (tf, lim)
                compared += len(old)
        assert compared > 500                                                    # the fixture's tape really has buckets
        assert await svc.candles(db, SimpleNamespace(id="L2"), "1h", 120) == []  # a listing that never traded


EDGE = dt.datetime(2026, 10, 10, 0, 0, 0, tzinfo=dt.timezone.utc)   # a UTC midnight: an edge of all four timeframes
US = dt.timedelta(microseconds=1)


def _edge_stamps():
    out = [EDGE + dt.timedelta(seconds=59, microseconds=999999), EDGE + dt.timedelta(days=3), EDGE - dt.timedelta(days=2, microseconds=1)]
    for sec in (60, 900, 3600, 86400):
        for base in (EDGE, EDGE + dt.timedelta(seconds=sec), EDGE - dt.timedelta(seconds=sec), EDGE + dt.timedelta(seconds=2 * sec)):
            out += [base - US, base, base + US]
    return sorted(set(out))


async def test_trades_on_and_beside_every_bucket_edge_give_the_old_candles(mk):
    async with mk() as db:
        stamps = _edge_stamps()
        for i, ts in enumerate(stamps):
            await db.execute(text(
                "INSERT INTO exchange_trades (id, listing_id, buy_order_id, sell_order_id, buyer_did, seller_did, price, qty, "
                "notional, fee_total, fee_org, fee_proto, fee_maker_rebate, settle_status, settle_attempts, created_at) VALUES "
                "(:id, 'L2', 'o-2', 'o-1', 'did:theprotocol:xs:b', 'did:theprotocol:xs:s', :p, :q, 1, 0, 0, 0, 0, 'settled', 0, :ts)"),
                {"id": f"e-{i}", "p": Decimal("1") + Decimal(i) / 100, "q": 1 + i, "ts": ts})
        await db.commit()
        diffs, compared = [], 0
        for tf, sec in sorted(svc._TF_SECONDS.items()):
            for lim in (1, 2, 3, 5, 6, 7, 8, 120, 500):          # below, at and above the number of buckets that hold a trade
                old_rows = (await db.execute(text(OLD_CANDLES), {"sec": sec, "lid": "L2", "lim": lim})).all()
                old = [{"t": r.bucket.isoformat(), "o": str(r.o), "h": str(r.h), "l": str(r.l), "c": str(r.c), "v": int(r.v)}
                       for r in reversed(old_rows)]
                new = await svc.candles(db, SimpleNamespace(id="L2"), tf, lim)
                compared += len(old)
                if new != old:
                    diffs.append((tf, lim, len(old), len(new)))
        assert len(stamps) == 41 and compared > 100 and not diffs, diffs
