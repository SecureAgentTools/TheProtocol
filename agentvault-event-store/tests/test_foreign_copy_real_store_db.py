#!/usr/bin/env python3
"""87-ES2: the copy by the list of types, through a REAL Postgres (the file test_foreign_copy_87es2.py has no database).

  1. the filtered export reads a 40,000-event store: a window walk from seq 0 finds every listed event once and none twice, each request
     looking at no more than its window; a page cut by its limit says it looked only as far as its last event; the plan does not scan the table;
  2. one read-mode turn against the real tables: the listed events are stored, the position moves to what the peer scanned through, also when
     the page held nothing, and never past the settled bound;
  3. the copy points: one row when the store starts to copy by `read`, none when nothing changed, one when the list grows, one when it goes back to
     `all`; the peer facts and the audit's `copy` answer read them; a peer never switched has none;
  4. the nightly skip check's own SQL (copy_scope, source_sql) runs on the real tables and selects exactly what the mirror should hold.

Run it by hand or in CI (REPL_TEST_DATABASE_URL names a database called repl_throwaway: it DROPS events, foreign_events, cross_frame_peers and
cross_frame_copy_points):
  REPL_TEST_DATABASE_URL=postgresql+asyncpg://<user>:<password>@<host>:5432/repl_throwaway python tests/<this file>
Without REPL_TEST_DATABASE_URL it exits 3 and says NOT RUN: a missing database is never a pass.
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
STACK = ROOT.parent
URL = os.environ.get("REPL_TEST_DATABASE_URL", "")
THROWAWAY_DB = "repl_throwaway"
RESULTS = []
LISTED = ["CrossFrameTransferSettled", "TokensTransferred"]


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok)))
    print(("PASS  " if ok else "FAIL  ") + name + (f"   [{detail}]" if detail and not ok else ""))


def _skip_module():
    spec = importlib.util.spec_from_file_location("replicator_skips_nightly", STACK / "scripts" / "replicator_skips" / "replicator_skips_nightly.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["replicator_skips_nightly"] = mod
    spec.loader.exec_module(mod)
    return mod


async def main() -> int:
    os.environ["DATABASE_URL"] = URL
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from fastapi import Response
    from sqlalchemy import text
    from src.database.connection import AsyncSessionLocal, engine
    from src.models.db_models import CrossFrameCopyPointModel, CrossFramePeerModel, EventModel, ForeignEventModel
    import src.routers.events as ev
    import src.services.cross_frame_replicator as rep
    from src.services import foreign_copy as fc

    async def scalar(sql: str, **params):
        async with engine.connect() as c:
            return (await c.execute(text(sql), params)).scalar()

    async def rows(sql: str, **params):
        async with engine.connect() as c:
            return (await c.execute(text(sql), params)).fetchall()

    async with engine.begin() as c:
        for t in ("cross_frame_copy_points", "foreign_events", "cross_frame_peers", "events"):
            await c.execute(text(f"DROP TABLE IF EXISTS {t} CASCADE"))
        await c.execute(text("DROP SEQUENCE IF EXISTS events_seq_seq CASCADE"))
        await c.execute(text("DROP SEQUENCE IF EXISTS foreign_events_local_seq CASCADE"))
        for m in (EventModel, ForeignEventModel, CrossFramePeerModel, CrossFrameCopyPointModel):
            await c.run_sync(lambda s, m=m: m.__table__.create(s))

    # a store of 40,000 events: a listed type every 1000th (seq 1000, 2000, ...: 40 of them) and every 7th a TokensTransferred
    async with engine.begin() as c:
        await c.execute(text(
            "INSERT INTO events (id, event_type, aggregate_id, aggregate_type, data, event_metadata, timestamp, version, source_service, seq) "
            "SELECT gen_random_uuid(), CASE WHEN g % 1000 = 0 THEN 'CrossFrameTransferSettled' WHEN g % 7 = 0 THEN 'TokensTransferred' "
            "ELSE 'LedgerBalanceChanged' END, 'a', 'Agent', '{}', '{}', now(), 1, 't', g FROM generate_series(1, 40000) g"))
        await c.execute(text("SELECT setval('events_seq_seq', 40000)"))
        await c.execute(text("ANALYZE events"))
    only_settled = int(await scalar("SELECT count(*) FROM events WHERE event_type = 'CrossFrameTransferSettled'"))
    check("the store holds 40 events of the rare listed type", only_settled == 40, repr(only_settled))

    async def export(since_seq, types, **kw):
        resp = Response()
        async with AsyncSessionLocal() as db:
            out = await ev.export_events(since=None, since_seq=since_seq, limit=kw.pop("limit", 1000), event_type=None, event_types=types,
                                         window=kw.pop("window", None), settled=kw.pop("settled", True), response=resp, db=db, auth={})
        return out, resp.headers

    # 1. the window walk
    seen, pos, requests = [], 0, 0
    while True:
        page, headers = await export(pos, "CrossFrameTransferSettled", window=10_000)
        requests += 1
        seen += [e.seq for e in page]
        through = int(headers["X-Scanned-Through-Seq"])
        check_ok = through > pos and all(pos < e.seq <= pos + 10_000 for e in page)
        if not check_ok:
            check("each request moves on and looks at no more than its window", False, f"pos {pos} through {through} {[e.seq for e in page][:5]}")
            break
        pos = through
        if pos >= int(headers["X-Settled-Seq"]):
            break
    check("a walk by windows of 10,000 finds every listed event once and none twice", seen == list(range(1000, 40001, 1000)), repr(seen[:6]))
    check("it took four requests, each one window", requests == 4, repr(requests))
    check("and it ended at the settled seq", pos == 40_000, repr(pos))

    page, headers = await export(0, "CrossFrameTransferSettled", limit=5, window=50_000)
    check("a page cut by its limit says it looked only as far as its last event",
          [e.seq for e in page] == [1000, 2000, 3000, 4000, 5000] and headers["X-Scanned-Through-Seq"] == "5000", f"{[e.seq for e in page]} {dict(headers)}")
    page, headers = await export(0, "TokensTransferred,CrossFrameTransferSettled", limit=1000, window=1000)
    check("two types, one window: both appear, in seq order",
          [e.event_type for e in page][:3] == ["TokensTransferred", "TokensTransferred", "TokensTransferred"] and [e.seq for e in page] == sorted(e.seq for e in page)
          and any(e.event_type == "CrossFrameTransferSettled" for e in page), repr([(e.seq, e.event_type) for e in page][:4]))
    check("the answer names this list", headers["X-Event-Types-Applied"] == fc.applied_header(["TokensTransferred", "CrossFrameTransferSettled"]))
    page, headers = await export(0, None, limit=10, settled=False)
    check("a caller with none of the new parameters gets the first ten events and none of the new headers",
          [e.seq for e in page] == list(range(1, 11)) and "X-Event-Types-Applied" not in headers and "X-Scanned-Through-Seq" not in headers)

    # the plan of the filtered statement: a window of the seq index, not a scan of the table
    async with engine.connect() as c:
        plan = "\n".join(r[0] for r in (await c.execute(text(
            "EXPLAIN SELECT * FROM events WHERE seq IS NOT NULL AND seq > 20000 AND seq <= 21000 AND event_type IN ('CrossFrameTransferSettled') "
            "ORDER BY seq ASC LIMIT 1000"))).fetchall())
    check("the filtered statement reads a window of the seq index and does not scan the table", "Seq Scan on events" not in plan, plan[:300])

    # 2. one read turn on the real tables
    async with AsyncSessionLocal() as db:
        db.add(CrossFramePeerModel(frame_id="frame-x", url="https://peer.invalid", status="active", last_seq=0))
        await db.commit()

    async def peer_row():
        async with AsyncSessionLocal() as db:
            return (await db.execute(text("SELECT frame_id, last_seq FROM cross_frame_peers WHERE frame_id = 'frame-x'"))).fetchone()

    def _ev(seq, etype):
        return {"id": str(uuid.uuid4()), "seq": seq, "event_type": etype, "aggregate_id": "a", "data": {}, "source_service": "t",
                "timestamp": datetime.now(timezone.utc).isoformat()}

    class _Row:
        last_timestamp = None

    async def turn(page, last_seq):
        async def _fetch(url, since_seq, types, limit=1000):
            return page
        saved = rep._fetch_remote_page
        rep._fetch_remote_page = _fetch
        try:
            return await rep._read_turn("frame-x", _Row(), "https://peer.invalid", last_seq, tuple(LISTED))
        finally:
            rep._fetch_remote_page = saved

    page = rep.FetchedPage(ok=True, events=[_ev(10, "TokensTransferred"), _ev(20, "CrossFrameTransferSettled")], applied=True, scanned_through=500, settled=500)
    position, *_ = await turn(page, 0)
    held = int(await scalar("SELECT count(*) FROM foreign_events WHERE frame_id = 'frame-x'"))
    check("the two listed events are stored and the position is what the peer scanned through", position == 500 and held == 2, f"{position} {held}")
    check("the peer row holds that position", (await peer_row())[1] == 500, repr(await peer_row()))
    position, *_ = await turn(rep.FetchedPage(ok=True, events=[], applied=True, scanned_through=900, settled=900), 500)
    check("an empty filtered page moves the position and stores nothing",
          position == 900 and (await peer_row())[1] == 900 and int(await scalar("SELECT count(*) FROM foreign_events")) == 2)
    position, *_ = await turn(rep.FetchedPage(ok=True, events=[], applied=True, scanned_through=5000, settled=950), 900)
    check("the position never passes the peer's settled seq", position == 950 and (await peer_row())[1] == 950, repr(position))
    old_peer = rep.FetchedPage(ok=True, events=[_ev(960, "LedgerBalanceChanged"), _ev(970, "TokensTransferred"), _ev(980, "ExchangeOrderPlaced")], applied=False)
    position, *_ = await turn(old_peer, 950)
    types_held = sorted(r[0] for r in await rows("SELECT event_type FROM foreign_events WHERE frame_id = 'frame-x'"))
    check("an older peer's page is filtered here: one more event, and the position is the page's top",
          position == 980 and types_held == ["CrossFrameTransferSettled", "TokensTransferred", "TokensTransferred"], f"{position} {types_held}")
    same = await turn(old_peer, 950)
    check("the same page again stores nothing twice", int(await scalar("SELECT count(*) FROM foreign_events")) == 3 and same[0] == 980)

    # 3. the copy points
    os.environ["CROSS_FRAME_COPY_MODE"] = "read"
    list_path = Path("/tmp/foreign_copy_types_real_test.json")
    os.environ["FOREIGN_COPY_TYPES_FILE"] = str(list_path)
    list_path.write_text(json.dumps({"version": 1, "types": LISTED}))
    rep._copy_point_seen.clear()
    answer = await rep._copy_setting_for_turn("frame-x", 980)
    check("a store that starts to read gets `read` and the list, and records its point at its position",
          answer == ("read", tuple(sorted(LISTED))) and int(await scalar("SELECT count(*) FROM cross_frame_copy_points")) == 1)
    point = (await rows("SELECT mode, from_seq, types_sha FROM cross_frame_copy_points"))[0]
    check("the point holds the mode, the position and the digest of the list",
          point[0] == "read" and point[1] == 980 and point[2] == fc.digest(LISTED), repr(point))
    await rep._copy_setting_for_turn("frame-x", 985)
    rep._copy_point_seen.clear()                      # a restart: the process forgets what it recorded
    await rep._copy_setting_for_turn("frame-x", 985)
    check("the same setting again, also after a restart, records nothing", int(await scalar("SELECT count(*) FROM cross_frame_copy_points")) == 1)
    list_path.write_text(json.dumps({"version": 1, "types": LISTED + ["ReputationChanged"]}))
    await rep._copy_setting_for_turn("frame-x", 1200)
    check("a type added to the list is a new point at the position of that moment, not backwards",
          [tuple(r) for r in await rows("SELECT mode, from_seq FROM cross_frame_copy_points ORDER BY id")] == [("read", 980), ("read", 1200)])
    async with AsyncSessionLocal() as db:
        facts = await rep.replication_peer_facts(db)
    c = (facts.get("frame-x") or {}).get("copy") or {}
    check("the peer facts say it is partial, from which seq, by how many types",
          c.get("partial") is True and c.get("from_seq") == 1200 and len(c.get("types") or []) == 3 and len(c.get("history") or []) == 2, repr(c)[:300])
    os.environ["CROSS_FRAME_COPY_MODE"] = "all"
    answer = await rep._copy_setting_for_turn("frame-x", 1500)
    async with AsyncSessionLocal() as db:
        facts = await rep.replication_peer_facts(db)
    c = (facts.get("frame-x") or {}).get("copy") or {}
    check("back to `all` is a third point, and the peer STAYS partial (what was not on the list in between is missing for good; the history says where)",
          answer == ("all", None) and c.get("partial") is True and c.get("mode") == "all" and c.get("from_seq") == 1500 and len(c.get("history")) == 3,
          repr(c)[:300])
    async with AsyncSessionLocal() as db:
        db.add(CrossFramePeerModel(frame_id="frame-never", url="https://never.invalid", status="active", last_seq=5))
        await db.commit()
    async with AsyncSessionLocal() as db:
        facts = await rep.replication_peer_facts(db)
    check("a peer that was never switched has no point and is not partial", (facts["frame-never"]["copy"]) == {"partial": False}, repr(facts["frame-never"]))
    os.environ.pop("CROSS_FRAME_COPY_MODE", None)
    os.environ.pop("FOREIGN_COPY_TYPES_FILE", None)
    setting = rep.copy_setting_facts()
    check("the audit's copy setting says `all` with no list when nothing is set", setting["mode"] == "all" and setting["types_count"] is None, repr(setting))

    # 4. the nightly check's own SQL on the real tables
    rs = _skip_module()

    # the injectable query is synchronous; the sync wrapper runs the statement on a thread with its own loop
    import concurrent.futures

    def sync_query(store, sql):
        async def _go():
            from sqlalchemy.ext.asyncio import create_async_engine
            eng = create_async_engine(URL)
            try:
                async with eng.connect() as c:
                    r = await c.execute(text(sql))
                    rowsx = r.fetchall() if r.returns_rows else []
                    cell = lambda v: "" if v is None else ("t" if v is True else "f" if v is False else str(v))  # as psql -At prints them
                    return "\n".join("|".join(cell(v) for v in row) for row in rowsx) + "\n"
            finally:
                await eng.dispose()
        with concurrent.futures.ThreadPoolExecutor(1) as ex:
            return ex.submit(lambda: asyncio.run(_go())).result()

    lo, types = await asyncio.get_running_loop().run_in_executor(None, lambda: rs.copy_scope(sync_query, "dst", "frame-x"))
    check("the check reads the newest point: `all` from seq 1500", (lo, types) == (1500, None), repr((lo, types)))
    os.environ["CROSS_FRAME_COPY_MODE"] = "read"
    os.environ["FOREIGN_COPY_TYPES_FILE"] = str(list_path)
    rep._copy_point_seen.clear()
    await rep._copy_setting_for_turn("frame-x", 20_000)
    lo, types = await asyncio.get_running_loop().run_in_executor(None, lambda: rs.copy_scope(sync_query, "dst", "frame-x"))
    check("after `read` again it reads that point and its list", lo == 20_000 and types == sorted(LISTED + ["ReputationChanged"]), repr((lo, types)))
    sql = rs.source_sql(40_000, lo, types, 100_000)
    ids = (await asyncio.get_running_loop().run_in_executor(None, lambda: sync_query("src", sql))).split()
    expected = int(await scalar("SELECT count(*) FROM events WHERE seq > 20000 AND seq <= 40000 AND event_type IN ('CrossFrameTransferSettled','TokensTransferred','ReputationChanged')"))
    check("its source statement selects exactly the listed events above the point", len(ids) == expected and expected > 2000, f"{len(ids)} vs {expected}")
    absent = await asyncio.get_running_loop().run_in_executor(None, lambda: sync_query("dst", rs.missing_sql("frame-x", ids[:3])))
    check("and the mirror, which holds none of them, lacks them", len(absent.split()) == 3, repr(absent))

    async with engine.begin() as c:
        for t in ("cross_frame_copy_points", "foreign_events", "cross_frame_peers", "events"):
            await c.execute(text(f"DROP TABLE IF EXISTS {t} CASCADE"))
    await engine.dispose()
    failed = [n for n, ok in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} passed" + (f"; FAILED: {failed}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    if not URL:
        print("NOT RUN: REPL_TEST_DATABASE_URL is not set (a missing database is never a pass)")
        sys.exit(3)
    if urlsplit(URL).path.lstrip("/") != THROWAWAY_DB:
        print(f"REFUSED: the database must be named {THROWAWAY_DB}")
        sys.exit(2)
    sys.exit(asyncio.run(main()))
