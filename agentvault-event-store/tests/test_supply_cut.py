"""V0671 71-A4 (TPSA-2's store half, src/services/supply_cut.py): the settled seq and the supply folded at it, on a REAL Postgres.

Integration test of the REAL projection trigger (src/migrations/materialized_balances.sql, applied whole) and the real service, against a
THROWAWAY database from DATABASE_URL, inside its own schema, dropped at the end. Events are inserted the way the store inserts them, the seq
drawn from `events_seq_seq` (cache 1) at INSERT.

  1. a writer holding a LOWER seq in an open transaction while a later one commits (an event the trigger does not fold, so it takes no
     lock on the supply row): the highest seq one can see skips it; the settled seq is refused while that writer is open (503) and, once it
     commits, is answered and its event is in the fold;
  2. the fold at N equals the projection the trigger kept, captured at N (every term and every account, system accounts keyed per frame),
     with every kind the trigger knows, an untagged one and an entry without an account; and again at a later N;
  3. the fold is additive: (0, N2] equals (0, N1] plus (N1, N2], terms and accounts;
  4. refused, never answered: a store still projecting the legacy typed events, a seq above the settled one, since above seq, a sequence
     that hands out more than one value at a time;
  5. the balances' root is canonical: the order of the accounts does not move it, one amount does.

Run:  python tests/test_supply_cut.py   (DATABASE_URL names a throwaway Postgres; asyncpg and SQLAlchemy installed)
The scenarios are named case_* so a whole-directory pytest run collects none of them; this file is its own runner, as
test_projection_negative_mark.py is.
"""
import asyncio
import json
import os
import re
import sys
import time
import uuid
from decimal import Decimal
from pathlib import Path

import asyncpg
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.services import supply_cut as sc  # noqa: E402

SQL = (ROOT / "src" / "migrations" / "materialized_balances.sql").read_text()
DSN = re.sub(r"^postgresql\+\w+://", "postgresql://", os.environ.get("DATABASE_URL", ""))

EVENTS_DDL = """
CREATE SEQUENCE events_seq_seq;
CREATE TABLE events (
    id UUID PRIMARY KEY,
    event_type VARCHAR(100) NOT NULL,
    aggregate_id VARCHAR(255) NOT NULL,
    aggregate_type VARCHAR(50) NOT NULL DEFAULT 'Ledger',
    data JSONB NOT NULL,
    timestamp TIMESTAMPTZ NOT NULL DEFAULT now(),
    version INTEGER NOT NULL DEFAULT 1,
    source_service VARCHAR(50) NOT NULL DEFAULT 'teg-balance-outbox',
    seq BIGINT DEFAULT nextval('events_seq_seq')
)
"""


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


async def _with_store(body, single_writer=True):
    schema = f"scut_{uuid.uuid4().hex[:10]}"
    admin = await asyncpg.connect(DSN)
    await admin.execute(f"CREATE SCHEMA {schema}")
    con = await asyncpg.connect(DSN, server_settings={"search_path": schema})
    engine = create_async_engine("postgresql+asyncpg://" + DSN.split("://", 1)[1],
                                 connect_args={"server_settings": {"search_path": schema}})
    maker = async_sessionmaker(engine, expire_on_commit=False)
    try:
        await con.execute(EVENTS_DDL)
        await con.execute(SQL)
        await con.execute("UPDATE projection_config SET single_writer = $1 WHERE id = 1", single_writer)
        return await body(con, maker)
    finally:
        await engine.dispose()
        await con.close()
        await admin.execute(f"DROP SCHEMA {schema} CASCADE")
        await admin.close()


def _data(entries, kind, frame):
    return json.dumps({"txid": 1, "frame": frame, "kind": kind,
                       "entries": [({"agent_did": e[0]} if e[0] is not None else {}) | {"delta_liquid": str(e[1]),
                                   "delta_staked": str(e[2] if len(e) > 2 else 0)} for e in entries]})


async def _ledger(con, entries, kind="transfer", frame="teg-a"):
    """One LedgerBalanceChanged, one transaction, as the store inserts it; returns its seq."""
    async with con.transaction():
        return await con.fetchval("INSERT INTO events (id, event_type, aggregate_id, data) VALUES ($1, 'LedgerBalanceChanged', $2, $3) "
                                  "RETURNING seq", uuid.uuid4(), f"ledger-tx-{uuid.uuid4().hex[:8]}", _data(entries, kind, frame))


def _p(v):
    return sc._plain(Decimal(str(v)))


async def _projection(con):
    s = await con.fetchrow("SELECT tokens_issued + tokens_minted_compensation AS i, tokens_destroyed AS d, transit_net AS t FROM supply_summary")
    rows = await con.fetch("SELECT agent_did, liquid_balance, staked_balance FROM materialized_balances")
    circ = sum((Decimal(r["liquid_balance"]) + Decimal(r["staked_balance"]) for r in rows), Decimal(0))
    bal = sorted(({"account": r["agent_did"], "liquid": _p(r["liquid_balance"]), "staked": _p(r["staked_balance"])} for r in rows),
                 key=lambda b: b["account"])
    return {"tokens_issued": _p(s["i"]), "tokens_destroyed": _p(s["d"]), "transit_net": _p(s["t"]), "total_circulating": _p(circ),
            "balances": bal}


async def _cut(maker, n, **kw):
    async with maker() as db:
        return await sc.supply_at(db, n, with_balances=True, **kw)


async def _settled(maker, **kw):
    async with maker() as db:
        return await sc.settled_seq(db, **kw)


async def _economy(con):
    """Every kind the trigger knows, two frames' system accounts, an untagged event and an entry without an account."""
    await _ledger(con, [("did:theprotocol:teg_system_treasury", 1000)], kind="mint", frame="teg-a")
    await _ledger(con, [("did:theprotocol:teg_system_treasury", 500)], kind="mint", frame="teg-b")
    await _ledger(con, [("did:theprotocol:teg_system_treasury", -300), ("did:alice", 300)], kind="fund", frame="teg-a")
    await _ledger(con, [("did:alice", -100.5), ("did:bob", 100), ("teg:system:fee_collector", 0.5)], kind="transfer", frame="teg-a")
    await _ledger(con, [("did:bob", -40, 40)], kind="stake", frame="teg-a")
    await _ledger(con, [("did:alice", -10)], kind="slash", frame="teg-a")
    await _ledger(con, [("did:bob", -5)], kind="burn", frame="teg-a")
    await _ledger(con, [("did:carol", 7)], kind="dispute_comp", frame="teg-a")
    await _ledger(con, [("did:alice", 3), ("did:dave", -3)], kind=None, frame="teg-a")      # untagged: the trigger books it as transit
    await _ledger(con, [(None, 99), ("did:dave", 1)], kind="transfer", frame="teg-b")       # an entry without an account is skipped


def _terms(c):
    return {k: c[k] for k in ("tokens_issued", "tokens_destroyed", "transit_net", "total_circulating")}


def case_a_writer_holding_a_lower_seq_keeps_the_seq_unsettled_until_it_ends():
    async def body(con, maker):
        dsn_conn = await asyncpg.connect(DSN, server_settings={"search_path": (await con.fetchval("SELECT current_schema()"))})
        try:
            tr = dsn_conn.transaction()
            await tr.start()
            s1 = await dsn_conn.fetchval("INSERT INTO events (id, event_type, aggregate_id, data) VALUES ($1, 'LedgerBalanceChanged', 'x', $2) "
                                         "RETURNING seq", uuid.uuid4(), _data([("did:early", 4)], "mint", "teg-a"))
            # The later writer is an event the trigger does not fold (a balance event would queue behind the open one on the single
            # supply_summary row): it commits first, with the higher seq. This is the window 71-M1 named.
            s2 = await con.fetchval("INSERT INTO events (id, event_type, aggregate_id, data) VALUES ($1, 'FederationProposalCreated', 'p', '{}') "
                                    "RETURNING seq", uuid.uuid4())
            assert s1 < s2, (s1, s2)
            assert await con.fetchval("SELECT max(seq) FROM events") == s2, "the highest seq one can see is the later writer's"
            assert await con.fetchval("SELECT count(*) FROM events WHERE seq = $1", s1) == 0, "the lower one is not visible yet"
            try:
                await _settled(maker, timeout_s=0.4)
                raise AssertionError("a seq was called settled while a writer holding a lower one was open")
            except sc.CutRefusal as r:
                assert (r.status, r.code) == (503, "unsettled") and r.extra["seq"] >= s2, (r.status, r.code, r.extra)

            async def commit_later():
                await asyncio.sleep(0.3)
                await tr.commit()
            started = time.monotonic()
            got, _ = await asyncio.gather(_settled(maker, timeout_s=5), commit_later())
            assert got["settled_seq"] >= s2 and got["waited_for"] >= 1 and time.monotonic() - started >= 0.25, got
            c = await _cut(maker, got["settled_seq"])
            assert c["events_folded"] == 1 and c["tokens_issued"] == _p(4), c
        finally:
            await dsn_conn.close()
    _run(_with_store(body))


def case_the_fold_at_n_equals_the_projection_the_trigger_kept_at_n():
    async def body(con, maker):
        await _economy(con)
        n1 = (await _settled(maker))["settled_seq"]
        at_n1 = await _projection(con)
        await _ledger(con, [("did:bob", 20), ("did:alice", -20)], kind="transfer")
        await _ledger(con, [("did:erin", 50)], kind="mint", frame="teg-b")
        c1 = await _cut(maker, n1)
        assert _terms(c1) == {k: at_n1[k] for k in _terms(c1)}, (c1, at_n1)
        assert c1["balances"] == at_n1["balances"], (c1["balances"], at_n1["balances"])
        assert c1["delta"] == _p(0) and c1["events_folded"] == 10
        assert "did:theprotocol:teg_system_treasury@teg-a" in {b["account"] for b in c1["balances"]}
        assert "did:theprotocol:teg_system_treasury@teg-b" in {b["account"] for b in c1["balances"]}
        n2 = (await _settled(maker))["settled_seq"]
        c2, now = await _cut(maker, n2), await _projection(con)
        assert _terms(c2) == {k: now[k] for k in _terms(c2)} and c2["balances"] == now["balances"], (c2, now)
        assert c2["balances_root"] != c1["balances_root"] and c2["tokens_issued"] == _p(1557)
    _run(_with_store(body))


def case_the_fold_is_additive_over_since():
    async def body(con, maker):
        await _economy(con)
        n1 = (await _settled(maker))["settled_seq"]
        await _ledger(con, [("did:bob", 20), ("did:alice", -20)], kind="transfer")
        await _ledger(con, [("did:bob", -2)], kind="slash")
        n2 = (await _settled(maker))["settled_seq"]
        whole, first, rest = await _cut(maker, n2), await _cut(maker, n1), await _cut(maker, n2, since=n1)
        for k in _terms(whole):
            assert Decimal(whole[k]) == Decimal(first[k]) + Decimal(rest[k]), (k, whole[k], first[k], rest[k])
        acc = {}
        for part in (first, rest):
            for b in part["balances"]:
                l0, s0 = acc.get(b["account"], (Decimal(0), Decimal(0)))
                acc[b["account"]] = (l0 + Decimal(b["liquid"]), s0 + Decimal(b["staked"]))
        assert {b["account"]: (Decimal(b["liquid"]), Decimal(b["staked"])) for b in whole["balances"]} == acc
        assert rest["events_folded"] == 2 and rest["since_seq"] == n1
    _run(_with_store(body))


def case_refused_never_answered():
    async def legacy(con, maker):
        await _ledger(con, [("did:a", 1)], kind="mint")
        try:
            await _cut(maker, 1)
            raise AssertionError("a store projecting the legacy typed events was answered")
        except sc.CutRefusal as r:
            assert (r.status, r.code) == (409, "not_single_writer"), (r.status, r.code)
    _run(_with_store(legacy, single_writer=False))

    async def body(con, maker):
        s = await _ledger(con, [("did:a", 1)], kind="mint")
        for kw, want in (({"n": s + 50}, (409, "not_settled")), ({"n": s, "since": s + 1}, (422, "range"))):
            try:
                await _cut(maker, kw.pop("n"), **kw)
                raise AssertionError(f"answered: {want}")
            except sc.CutRefusal as r:
                assert (r.status, r.code) == want, (r.status, r.code)
        await con.execute("ALTER SEQUENCE events_seq_seq CACHE 2")
        try:
            await _settled(maker)
            raise AssertionError("a sequence that caches two values was called settled")
        except sc.CutRefusal as r:
            assert (r.status, r.code) == (409, "sequence_cache"), (r.status, r.code)
    _run(_with_store(body))


def case_the_balances_root_is_canonical():
    a = [{"account": "did:b", "liquid": _p(2), "staked": _p(0)}, {"account": "did:a", "liquid": _p(1.5), "staked": _p(3)}]
    assert sc.balances_root(a) == sc.balances_root(list(reversed(a)))
    assert sc.balances_root(a) != sc.balances_root([a[0], dict(a[1], liquid=_p(1.6))])
    assert _p(1.5) == "1.500000000000000000" and _p(-0.000000000000000001) == "-0.000000000000000001"


CASES = [
    case_a_writer_holding_a_lower_seq_keeps_the_seq_unsettled_until_it_ends,
    case_the_fold_at_n_equals_the_projection_the_trigger_kept_at_n,
    case_the_fold_is_additive_over_since,
    case_refused_never_answered,
    case_the_balances_root_is_canonical,
]

if __name__ == "__main__":
    if not DSN:
        print("DATABASE_URL is not set: this test needs a throwaway Postgres")
        sys.exit(2)
    failed = 0
    for t in CASES:
        try:
            t()
            print(f"PASS  {t.__name__}")
        except Exception as e:
            failed += 1
            import traceback
            print(f"FAIL  {t.__name__}: {e}")
            traceback.print_exc()
    print(f"\n{len(CASES) - failed}/{len(CASES)} passed")
    sys.exit(1 if failed else 0)
