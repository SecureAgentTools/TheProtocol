"""V0677 77-R2 (order gwo_1902995a7694aeb675b9795c): the design's proof for part R2, read off a COPY of a registry's books.

DESIGN_2026-11-25_INHOUSE_WORK.md, "What proves each part done", R2: on a copy of EU's books, session-release reads its jobs as in-house
and its marks follow; an agent with only outside work reads as before.

It writes nothing: its transaction is READ ONLY, and it calls only the record's own reads. Every agent with history is read twice, as
TRACK_RECORD_SPLIT_MODE=off and as =on (services/track_record.track_record_summaries with the mode named, whatever the switch says where it
runs), and it prints DIDs and counts only:
  - for each agent named (--did, or every agent of a developer with --developer): its jobs and its mark off and on, and the three groups;
  - for every agent with history: how many hold only work for others, and whether each of them reads the same off and on (the design's
    control: every field of the record, the split aside), and how many hold in-house or not-stated work.

Run it in a V0677 registry image with this file mounted (scripts/ is not in the image: .dockerignore) and DATABASE_URL naming the copy,
never a production database:
  docker run --rm --network <the copy's network> -e DATABASE_URL=<the copy> -e API_KEY_SECRET=<any> \
    -v <an AgentVault checkout>/agentvault_registry/scripts/track_record_split_reading.py:/app/track_record_split_reading.py:ro \
    <the V0677 registry image> python /app/track_record_split_reading.py --developer <id> [--did <did> ...]
Exit 0 when every agent with only work for others reads the same in both modes, 1 when one does not, 2 on a usage error.
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from typing import Any, Dict, List, Optional


async def reading(db, dids: Optional[List[str]] = None, developer: Optional[int] = None) -> Dict[str, Any]:
    """The reading, as data (the printed lines are drawn from it)."""
    from sqlalchemy import text
    from agentvault_registry.services import track_record as tr
    from agentvault_registry.services.pulse import tier_for

    await db.execute(text("SET TRANSACTION READ ONLY"))
    everyone = [r[0] for r in (await db.execute(text(
        "SELECT DISTINCT worker_did FROM guild_work_orders WHERE status = 'settled' AND worker_did <> '' "
        "UNION SELECT DISTINCT worker_did FROM guild_travel_credentials WHERE verified"))).all()]
    named = list(dids or [])
    if developer is not None:
        named += [r[0] for r in (await db.execute(text(
            "SELECT did FROM agents WHERE creator_developer_id = :d ORDER BY did"), {"d": int(developer)})).all()]
    off = await tr.track_record_summaries(db, everyone + named, mode="off")
    on = await tr.track_record_summaries(db, everyone + named, mode="on")

    def line(did: str) -> Dict[str, Any]:
        a, b = off.get(did), on.get(did)
        if a is None or b is None:
            return {"did": did, "history": False}
        return {"did": did, "history": True,
                "off": {"jobs": a["jobs_verified"], "mark": tier_for(a["jobs_verified"])},
                "on": {"jobs": b["jobs_verified"], "mark": tier_for(b["jobs_verified"])},
                "split": {g: b["split"][g]["jobs"] for g in tr.SPLIT_GROUPS}}

    only_outside, differ, with_in_house, with_not_stated = 0, [], 0, 0
    for did in everyone:
        a, b = off.get(did), on.get(did)
        if a is None or b is None:
            continue
        split = b["split"]
        with_in_house += bool(split["in_house"]["jobs"])
        with_not_stated += bool(split["not_stated"]["jobs"])
        if not split["in_house"]["jobs"] and not split["not_stated"]["jobs"]:
            only_outside += 1
            if {k: v for k, v in b.items() if k != "split"} != a:
                differ.append(did)
    return {"named": [line(d) for d in named], "agents": len(everyone), "only_outside": only_outside,
            "only_outside_same": only_outside - len(differ), "only_outside_differ": sorted(differ),
            "with_in_house": with_in_house, "with_not_stated": with_not_stated}


def _mark(m: Optional[str]) -> str:
    return m or "no mark"


async def main(argv: List[str]) -> int:
    ap = argparse.ArgumentParser(description="Read the record off a copy of the books in both modes of TRACK_RECORD_SPLIT_MODE; writes nothing.")
    ap.add_argument("--did", action="append", default=[], help="an agent to show (repeatable)")
    ap.add_argument("--developer", type=int, default=None, help="show every agent of this developer (its number on this registry)")
    try:
        args = ap.parse_args(argv)
    except SystemExit:
        return 2
    from agentvault_registry.database import AsyncSessionLocal
    async with AsyncSessionLocal() as db:
        r = await reading(db, args.did, args.developer)
        await db.rollback()
    for n in r["named"]:
        if not n["history"]:
            print(f"{n['did']}: no settled work")
            continue
        s = n["split"]
        print(f"{n['did']}: off {n['off']['jobs']} jobs ({_mark(n['off']['mark'])}); on {n['on']['jobs']} jobs ({_mark(n['on']['mark'])}); "
              f"for others {s['for_others']}, in-house {s['in_house']}, not stated {s['not_stated']}")
    print(f"agents with history: {r['agents']}; holding in-house work: {r['with_in_house']}; holding not-stated work: {r['with_not_stated']}")
    print(f"agents with only work for others: {r['only_outside']}, of which read the same in both modes: {r['only_outside_same']}")
    for did in r["only_outside_differ"]:
        print(f"READS DIFFERENTLY: {did}")
    return 0 if not r["only_outside_differ"] else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
