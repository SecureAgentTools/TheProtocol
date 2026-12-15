"""D6-294 and D6-201 (V0666 docs package, gwo_3e8149aa1bbcfaab7f7c4300, session-tester): the supply summary's fee and
compensation figures, on the REAL trigger (src/migrations/materialized_balances.sql, applied whole) against a THROWAWAY
database from DATABASE_URL, one schema per case, dropped at the end, as tests/test_ledger_names_trigger.py does.

D6-294: /projections/supply-audit reports tokens_fees_collected ("cumulative fees routed to fee_collector") and nothing
ever wrote it (the trigger said "tracked lazily, not in hot path"): it read 0 on every store (EU, ASIA, sbx-alpha and
sbx-beta, read 2026-11-15), and the registry copies it into its supply audits. Now the trigger counts it: under
single_writer every positive delta_liquid a LedgerBalanceChanged entry gives teg:system:fee_collector (a distribution out
of the fee account is not a fee); without single_writer each TransactionFeeCollected's fee_amount. The total is
recomputed from the store's own events, by the same rule, every time the file is applied (each boot), so a fee booked
while an older image ran (a rollback window) is counted at the next boot; supply_summary.fees_backfilled says it ran.
D6-201: without single_writer (a fresh store's default: the standalone kit), a DisputeCompensationMinted raised the
agent's balance and only tokens_minted_compensation, which the audit formula never reads, so circulation rose without
issuance and delta moved. Now it adds to tokens_issued as well, as the single-writer branch books a dispute_comp; the
breakdown counter stays. Nothing is backfilled for it: every running store is under single_writer with 0 compensation.
Every case checks the supply invariant, tokens_issued - tokens_destroyed + transit_net = sum(liquid + staked).
Red on master a6c508ce: the fee cases read 0, the compensation case's delta is the compensation.

Run:  python tests/test_fees_and_compensation_trigger.py   (DATABASE_URL names a throwaway Postgres; asyncpg installed)
The scenarios are named case_* so a whole-directory pytest run collects none of them; this file is its own runner.
"""
import asyncio
import json
import os
import re
import sys
import uuid
from decimal import Decimal
from pathlib import Path

import asyncpg

SQL = (Path(__file__).resolve().parents[1] / "src" / "migrations" / "materialized_balances.sql").read_text()
DSN = re.sub(r"^postgresql\+\w+://", "postgresql://", os.environ.get("DATABASE_URL", ""))

EVENTS_DDL = """
CREATE TABLE events (
    id UUID PRIMARY KEY,
    event_type VARCHAR(100) NOT NULL,
    aggregate_id VARCHAR(255) NOT NULL,
    aggregate_type VARCHAR(50) NOT NULL DEFAULT 'Agent',
    data JSONB NOT NULL,
    timestamp TIMESTAMPTZ NOT NULL DEFAULT now(),
    version INTEGER NOT NULL DEFAULT 1,
    source_service VARCHAR(50) NOT NULL DEFAULT 'registry'
)
"""
PRECONFIG = """
CREATE TABLE projection_config (id INTEGER PRIMARY KEY DEFAULT 1, single_writer BOOLEAN NOT NULL DEFAULT false,
                                updated_at TIMESTAMPTZ DEFAULT NOW(), CHECK (id = 1));
INSERT INTO projection_config (id, single_writer) VALUES (1, true);
"""
A, B = "did:theprotocol:fee-a", "did:theprotocol:fee-b"
FEE = "teg:system:fee_collector"


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


async def _with_store(body, single_writer=False, history_before_apply=None):
    schema = f"fee_{uuid.uuid4().hex[:10]}"
    admin = await asyncpg.connect(DSN)
    await admin.execute(f"CREATE SCHEMA {schema}")
    con = await asyncpg.connect(DSN, server_settings={"search_path": schema})
    try:
        await con.execute(EVENTS_DDL)
        if history_before_apply is not None:          # a store with a history, the file applied after it (a boot)
            if single_writer:
                await con.execute(PRECONFIG)
            await _insert(con, history_before_apply)
            await con.execute(SQL)
        else:
            await con.execute(SQL)
            await con.execute("UPDATE projection_config SET single_writer = $1 WHERE id = 1", single_writer)
        return await body(con)
    finally:
        await con.close()
        await admin.execute(f"DROP SCHEMA {schema} CASCADE")
        await admin.close()


async def _insert(con, rows):
    for t, agg, data in rows:
        await con.execute("INSERT INTO events (id, event_type, aggregate_id, data) VALUES ($1, $2, $3, $4)",
                          uuid.uuid4(), t, agg, json.dumps(data))


def _lbc(kind, frame, *entries):
    return ("LedgerBalanceChanged", f"tx-{uuid.uuid4().hex[:6]}",
            {"kind": kind, "frame": frame, "entries": [{"agent_did": d, "delta_liquid": dl, "delta_staked": "0"}
                                                       for d, dl in entries]})


async def _supply(con):
    s = await con.fetchrow("SELECT tokens_issued, tokens_destroyed, tokens_fees_collected, tokens_minted_compensation, "
                           "transit_net FROM supply_summary WHERE id = 1")
    circ = await con.fetchval("SELECT COALESCE(SUM(liquid_balance + staked_balance), 0) FROM materialized_balances")
    delta = abs(s["tokens_issued"] - s["tokens_destroyed"] + s["transit_net"] - circ)
    return dict(s), delta


SW_HISTORY = [
    _lbc("mint", "eu-registry", (A, "100")),
    _lbc("transfer", "eu-registry", (A, "-30"), (B, "29.5"), (FEE, "0.5")),
    _lbc("transfer", "op-amsterdam", (B, "-10"), (A, "9.9"), (FEE, "0.1")),
    _lbc("transfer", "eu-registry", (FEE, "-0.3"), (A, "0.3")),          # a distribution out of the fee account
]


def case_under_single_writer_the_fees_into_the_fee_account_are_counted_and_delta_stays_0():
    async def body(con):
        await _insert(con, SW_HISTORY)
        return await _supply(con)
    s, delta = _run(_with_store(body, single_writer=True))
    assert s["tokens_fees_collected"] == Decimal("0.6"), s
    assert delta == 0, (s, delta)


def case_without_single_writer_each_fee_event_is_counted_and_delta_stays_0():
    async def body(con):
        await _insert(con, [("TokensIssued", A, {"amount": "100"}),
                            ("TokensTransferred", A, {"from": A, "to": B, "amount": "30"}),
                            ("TransactionFeeCollected", A, {"fee_amount": "0.15"})])
        return await _supply(con)
    s, delta = _run(_with_store(body))
    assert s["tokens_fees_collected"] == Decimal("0.15"), s
    assert delta == 0, (s, delta)


def case_without_single_writer_a_compensation_is_issuance():
    async def body(con):
        await _insert(con, [("TokensIssued", A, {"amount": "100"}),
                            ("DisputeCompensationMinted", B, {"amount": "7"})])
        return await _supply(con)
    s, delta = _run(_with_store(body))
    assert s["tokens_issued"] == Decimal("107") and s["tokens_minted_compensation"] == Decimal("7"), s
    assert delta == 0, (s, delta)


def case_a_store_with_a_history_gets_its_past_fees_once_and_counts_on_after():
    async def body(con):
        s1, d1 = await _supply(con)
        await con.execute(SQL)                       # the next boot: the file applied again, never counted twice
        s2, _ = await _supply(con)
        await _insert(con, [_lbc("transfer", "eu-registry", (A, "-1"), (B, "0.99"), (FEE, "0.01"))])
        s3, d3 = await _supply(con)
        return s1, d1, s2, s3, d3
    s1, d1, s2, s3, d3 = _run(_with_store(body, single_writer=True, history_before_apply=SW_HISTORY))
    assert s1["tokens_fees_collected"] == Decimal("0.6"), s1
    assert s2["tokens_fees_collected"] == Decimal("0.6"), s2
    assert s3["tokens_fees_collected"] == Decimal("0.61"), s3
    # the balances of a history inserted before the trigger existed are not projected (no backfill of balances here):
    # the invariant is asked of what the trigger itself applied, after the apply
    assert d3 == d1, (d1, d3)


def case_a_legacy_store_with_a_history_gets_its_past_fees_from_its_fee_events():
    async def body(con):
        return await _supply(con)
    s, _ = _run(_with_store(body, single_writer=False, history_before_apply=[
        ("TransactionFeeCollected", A, {"fee_amount": "0.15"}), ("TransactionFeeCollected", B, {"fee_amount": "0.05"})]))
    assert s["tokens_fees_collected"] == Decimal("0.2"), s


def case_a_fee_booked_while_an_older_trigger_ran_is_counted_at_the_next_apply():
    """A rollback window (the store image back on one whose trigger counts no fees: esdeps1 on the sandbox, 2026-11-15),
    then the image again: the fees booked meanwhile must be in the total. A one-time backfill guarded by a flag would
    skip them (the flag stays true through the rollback); the total is recomputed at every apply."""
    async def body(con):
        await _insert(con, SW_HISTORY)
        s1, _ = await _supply(con)
        # the older image's trigger: it moves balances and books no fee figure
        await con.execute("ALTER TABLE events DISABLE TRIGGER USER")
        await _insert(con, [_lbc("transfer", "eu-registry", (A, "-2"), (B, "1.98"), (FEE, "0.02"))])
        await con.execute("ALTER TABLE events ENABLE TRIGGER USER")
        s2, _ = await _supply(con)
        await con.execute(SQL)                           # the image again: its boot applies the file
        s3, _ = await _supply(con)
        return s1, s2, s3
    s1, s2, s3 = _run(_with_store(body, single_writer=True))
    assert s1["tokens_fees_collected"] == Decimal("0.6"), s1
    assert s2["tokens_fees_collected"] == Decimal("0.6"), s2         # nothing counted the window's fee
    assert s3["tokens_fees_collected"] == Decimal("0.62"), s3        # counted at the next apply


CASES = [
    case_a_fee_booked_while_an_older_trigger_ran_is_counted_at_the_next_apply,
    case_under_single_writer_the_fees_into_the_fee_account_are_counted_and_delta_stays_0,
    case_without_single_writer_each_fee_event_is_counted_and_delta_stays_0,
    case_without_single_writer_a_compensation_is_issuance,
    case_a_store_with_a_history_gets_its_past_fees_once_and_counts_on_after,
    case_a_legacy_store_with_a_history_gets_its_past_fees_from_its_fee_events,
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
        except Exception as e:  # noqa: BLE001
            failed += 1
            import traceback
            print(f"FAIL  {t.__name__}: {e}")
            traceback.print_exc()
    print(f"\n{len(CASES) - failed}/{len(CASES)} passed")
    sys.exit(1 if failed else 0)
