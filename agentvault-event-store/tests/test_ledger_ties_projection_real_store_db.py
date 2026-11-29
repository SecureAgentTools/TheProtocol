#!/usr/bin/env python3
"""V0677 77-S1: the balance event's two new keys (`ref`, `unit`) through the REAL projection on a real Postgres.

77-S1 lets the TEG's balance outbox add `ref` (the movement's journal reference) and `unit` (the ledger's unit) to
LedgerBalanceChanged. The claim to prove: they change no projected balance and no supply figure, so the supply delta
reads what it read before. This file installs the store's own projection (src/migrations/materialized_balances.sql,
applied the way main.py applies it) on a real Postgres and inserts the same five events twice, once in the old shape and
once with the two keys, under both settings of the single-writer flag:

  1. every projected balance and every supply figure is equal, and the delta is 0 in both;
  2. control: one changed amount makes the two runs differ (the comparison can fail);
  3. control: a single-sided leg whose `kind` reads "mint" instead of "unknown" moves the amount from transit_net to
     tokens_issued. The kind comes from the journal's entry type, which is why the fx mover stamps the reference ONLY
     and never the type.

Run it by hand (the store has no test job in CI):
  REPL_TEST_DATABASE_URL=postgresql+asyncpg://<user>:<password>@<host>:5432/repl_throwaway python tests/<this file>
It DROPS the public schema, so it refuses any database not named repl_throwaway. Without REPL_TEST_DATABASE_URL it
exits 3 and says NOT RUN: a missing database is never a pass.
"""
from __future__ import annotations

import asyncio
import copy
import os
import sys
import uuid
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
URL = os.environ.get("REPL_TEST_DATABASE_URL", "")
THROWAWAY_DB = "repl_throwaway"
FRAME = "frame-t"
RESULTS = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok)))
    print(("PASS  " if ok else "FAIL  ") + name + (f"   [{detail}]" if detail and not ok else ""))


def _entry(did: str, liquid: str, staked: str = "0") -> dict:
    return {"agent_did": did, "delta_liquid": liquid, "delta_staked": staked}


def _events() -> list:
    """Five balance events in the shape the outbox wrote before V0677: (kind, net, entries)."""
    return [
        ("mint", "1000", [_entry("did:t:treasury", "1000")]),
        ("transfer", "0", [_entry("did:t:treasury", "-100"), _entry("did:t:alice", "100")]),
        ("unknown", "0", [_entry("teg:system:fx_reserve", "-40"), _entry("did:t:bob", "40")]),   # an fx leg
        ("unknown", "7", [_entry("did:t:carol", "7")]),                                          # a single-sided leg
        ("slash", "-5", [_entry("did:t:alice", "-5")]),
    ]


def _payload(i: int, kind: str, net: str, entries: list, ties: bool) -> dict:
    data = {"txid": 1000 + i, "frame": FRAME, "entries": entries, "net": net, "kind": kind}
    if ties:
        data["ref"] = f"ref-{i}"
        data["unit"] = "TST"
    return data


async def main() -> int:
    os.environ["DATABASE_URL"] = URL
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from sqlalchemy import text
    from src.database.connection import AsyncSessionLocal, engine
    from src.models.db_models import EventModel

    projection_sql = (ROOT / "src" / "migrations" / "materialized_balances.sql").read_text()

    async def fresh(single_writer: bool) -> None:
        async with engine.begin() as c:
            await c.execute(text("DROP SCHEMA public CASCADE"))
            await c.execute(text("CREATE SCHEMA public"))
            await c.run_sync(lambda s: EventModel.__table__.create(s))
            raw = await c.get_raw_connection()          # the way main.py applies the projection
            await raw.driver_connection.execute(projection_sql)
            await c.execute(text("UPDATE projection_config SET single_writer = :w WHERE id = 1"), {"w": single_writer})
        await engine.dispose()

    async def run(events: list, ties: bool) -> dict:
        async with AsyncSessionLocal() as db:
            for i, (kind, net, entries) in enumerate(events):
                db.add(EventModel(event_type="LedgerBalanceChanged", aggregate_id=f"ledger:{FRAME}:{1000 + i}",
                                  aggregate_type="Ledger", data=_payload(i, kind, net, entries, ties), version=1,
                                  source_service="teg", idempotency_key=f"lbc-{uuid.uuid4()}"))
                await db.commit()
        async with engine.connect() as c:
            balances = [(r[0], str(r[1]), str(r[2]), r[3]) for r in (await c.execute(text(
                "SELECT agent_did, liquid_balance, staked_balance, event_count "
                "FROM materialized_balances ORDER BY agent_did"))).fetchall()]
            s = (await c.execute(text(
                "SELECT tokens_issued, tokens_destroyed, transit_net, total_events FROM supply_summary WHERE id = 1"
            ))).one()
            delta = (await c.execute(text(
                "SELECT (s.tokens_issued - s.tokens_destroyed + s.transit_net) "
                "- (SELECT COALESCE(SUM(liquid_balance + staked_balance), 0) FROM materialized_balances) "
                "FROM supply_summary s WHERE s.id = 1"))).scalar()
        return {"balances": balances, "issued": str(s[0]), "destroyed": str(s[1]), "transit": str(s[2]),
                "events": s[3], "delta": str(delta)}

    for single_writer in (False, True):
        label = f"single_writer={str(single_writer).lower()}"
        await fresh(single_writer)
        old = await run(_events(), ties=False)
        await fresh(single_writer)
        new = await run(_events(), ties=True)
        # supply_summary.total_events is declared and never counted by the projection, so it is not asserted here
        check(f"{label}: the old shape projects five accounts, issued 1000, destroyed 5, in transit 7",
              len(old["balances"]) == 5 and float(old["issued"]) == 1000.0 and float(old["destroyed"]) == 5.0
              and float(old["transit"]) == 7.0, repr(old))
        check(f"{label}: the delta is 0 in the old shape", float(old["delta"]) == 0.0, old["delta"])
        check(f"{label}: the delta is 0 with the two keys", float(new["delta"]) == 0.0, new["delta"])
        check(f"{label}: every balance and every supply figure is equal with and without the two keys",
              old == new, f"{old!r} != {new!r}")

        # control: the comparison can fail
        changed = _events()
        changed[1] = ("transfer", "0", [_entry("did:t:treasury", "-101"), _entry("did:t:alice", "101")])
        await fresh(single_writer)
        other = await run(changed, ties=True)
        check(f"{label}: control, one changed amount makes the runs differ", other != old)

        # control: the kind decides the supply bucket
        typed = copy.deepcopy(_events())
        typed[3] = ("mint", "7", typed[3][2])
        await fresh(single_writer)
        minted = await run(typed, ties=True)
        check(f"{label}: control, a leg typed as a mint moves 7 from transit to issued",
              float(minted["issued"]) - float(old["issued"]) == 7.0
              and float(old["transit"]) - float(minted["transit"]) == 7.0
              and float(minted["delta"]) == 0.0, f"{minted!r} vs {old!r}")

    async with engine.begin() as c:
        await c.execute(text("DROP SCHEMA public CASCADE"))
        await c.execute(text("CREATE SCHEMA public"))
    await engine.dispose()

    failed = [name for name, ok in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)} PASS, {len(failed)} FAIL")
    return 1 if failed else 0


if __name__ == "__main__":
    if not URL:
        print("NOT RUN: REPL_TEST_DATABASE_URL is not set (this file needs a real, throwaway Postgres)")
        sys.exit(3)
    if urlsplit(URL).path.lstrip("/") != THROWAWAY_DB:
        print(f"REFUSED: this file drops the public schema; it runs only against a database named {THROWAWAY_DB!r}")
        sys.exit(2)
    sys.exit(asyncio.run(main()))
