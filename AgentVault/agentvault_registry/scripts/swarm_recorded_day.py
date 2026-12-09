#!/usr/bin/env python3
"""One recorded day of one developer's agents' payments, read-only, for the swarm scanner's never-fire test.

Two modes:

  record     run inside a registry container (any release: it needs only the registry's database and its store);
             it reads the developer's agents from the registry (one SELECT, in a read-only transaction) and the day's
             events from the store's export route, and writes to stdout, one event per line in the export's own form:
               * TokensTransferred / UnitsTransferred and FxSwapSettled whose two sides are each one of the
                 developer's agents or one of the frame's system accounts, with at least one of the agents;
               * every LedgerBalanceChanged whose named accounts are all such, with at least one of the agents.
             The registry image does not carry this folder, so it is piped in:
               docker exec -i <registry> sh -c 'cd /app && PYTHONPATH=/app/src python - record --developer <id> \\
                 --day 2026-12-07' < agentvault_registry/scripts/swarm_recorded_day.py > day.jsonl
             A summary (counts only) goes to stderr. Nothing is written anywhere.

  pseudonyms reads such a file and writes it again with every agent's DID replaced by a stable pseudonym
             (did:theprotocol:recorded.day:a01, ...), every transfer, swap and ledger id by a stable number, and only
             the fields the scanner reads kept (times, amounts, units and the frame's system account names as they
             are), so the day can sit in the repository as a test fixture:
               python3 scripts/swarm_recorded_day.py pseudonyms day.jsonl > tests/fixtures/swarm_recorded_day.jsonl
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as _dt
import json
import os
import sys
from typing import Any, Callable, Dict, Iterable, List, Optional, Set

TRANSFER_NAMES = ("TokensTransferred", "UnitsTransferred")
FX_NAME = "FxSwapSettled"
LEDGER_NAME = "LedgerBalanceChanged"
NAMES = TRANSFER_NAMES + (FX_NAME, LEDGER_NAME)
PAGE = 1000
MARGIN = 2000                       # sequence numbers read before the day's first event: commit order is not time order
LATE = _dt.timedelta(hours=1)       # read on until a page lies wholly this far past the day's end


def is_system_account(account: str, treasury_did: str = "") -> bool:
    """The same rule as services/swarm_detect.is_system_account (a test holds the two equal); a copy because the day is
    recorded on registries whose release does not carry that module."""
    a = (account or "").strip()
    if not a.startswith("did:"):
        return True
    if treasury_did and a == treasury_did:
        return True
    return any(part.startswith("teg_system") for part in a.split(":")[2:])


def _at(event: Dict[str, Any]) -> Optional[_dt.datetime]:
    try:
        t = _dt.datetime.fromisoformat(str(event.get("timestamp")).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=_dt.timezone.utc)


def named_accounts(event: Dict[str, Any]) -> List[str]:
    d = event.get("data") or {}
    if event.get("event_type") == LEDGER_NAME:
        return [str(e.get("agent_did") or "") for e in (d.get("entries") or []) if isinstance(e, dict)]
    return [str(d.get("from") or ""), str(d.get("to") or "")]


def keep(event: Dict[str, Any], agents: Set[str], treasury_did: str = "") -> bool:
    """Every named account is one of the agents or a system account, and at least one is one of the agents."""
    if event.get("event_type") not in NAMES:
        return False
    names = named_accounts(event)
    if not names or not any(n in agents for n in names):
        return False
    return all(n in agents or is_system_account(n, treasury_did) for n in names)


async def read_day(fetch: Callable[..., Any], day: _dt.date, agents: Set[str], treasury_did: str = "",
                   counts: Optional[Dict[str, int]] = None) -> List[Dict[str, Any]]:
    """The day's kept events of every name, in sequence order. `fetch(name, since_seq=..|since=..)` is one page of the
    store's export."""
    start = _dt.datetime.combine(day, _dt.time(0), tzinfo=_dt.timezone.utc)
    end = start + _dt.timedelta(days=1)
    out: List[Dict[str, Any]] = []
    counts = counts if counts is not None else {}
    for name in NAMES:
        first = await fetch(name, since=start.isoformat())
        seqs = [e["seq"] for e in first if isinstance(e.get("seq"), int)]
        if not seqs:
            continue
        cursor = max(min(seqs) - 1 - MARGIN, 0)
        read = kept = 0
        while True:
            page = await fetch(name, since_seq=cursor)
            if not page:
                break
            read += len(page)
            for e in page:
                t = _at(e)
                if t is not None and start <= t < end and keep(e, agents, treasury_did):
                    out.append(e)
                    kept += 1
            cursor = max(e["seq"] for e in page if isinstance(e.get("seq"), int))
            times = [t for t in (_at(e) for e in page) if t is not None]
            if len(page) < PAGE or (times and min(times) >= end + LATE):
                break
        counts[name] = kept
        counts[name + " read"] = read
    out.sort(key=lambda e: e.get("seq") or 0)
    return out


# ── pseudonyms ─────────────────────────────────────────────────────────────────────────────────────────────────────

class _Names:
    def __init__(self, prefix: str, fmt: str):
        self.map: Dict[str, str] = {}
        self.prefix, self.fmt = prefix, fmt

    def __call__(self, value: Any) -> Any:
        if value in (None, ""):
            return value
        v = str(value)
        if v not in self.map:
            self.map[v] = self.prefix + format(len(self.map) + 1, self.fmt)
        return self.map[v]


def pseudonyms(lines: Iterable[Dict[str, Any]], treasury_did: str = "") -> List[Dict[str, Any]]:
    """The events with every agent DID a stable pseudonym, every id a stable number, and only the fields the scanner
    reads (see the module docstring)."""
    agent = _Names("did:theprotocol:recorded.day:a", "02d")
    ident = _Names("r", "05d")

    def acct(a: Any) -> Any:
        return a if is_system_account(str(a or ""), treasury_did) else agent(a)

    out = []
    for e in lines:
        name, d = e.get("event_type"), e.get("data") or {}
        if name in TRANSFER_NAMES:
            data = {"from": acct(d.get("from")), "to": acct(d.get("to")), "amount": d.get("amount"),
                    "transaction_id": ident(d.get("transaction_id"))}
        elif name == FX_NAME:
            data = {"from": acct(d.get("from")), "to": acct(d.get("to")), "amount_in": d.get("amount_in"),
                    "amount_out": d.get("amount_out"), "swap_id": ident(d.get("swap_id")),
                    "source_currency": d.get("source_currency"), "dest_currency": d.get("dest_currency")}
        elif name == LEDGER_NAME:
            data = {"txid": ident(d.get("txid")), "kind": d.get("kind"), "unit": d.get("unit"), "net": d.get("net"),
                    "entries": [{"agent_did": acct(x.get("agent_did")), "delta_liquid": x.get("delta_liquid"),
                                 "delta_staked": x.get("delta_staked")}
                                for x in (d.get("entries") or []) if isinstance(x, dict)]}
        else:
            continue
        out.append({"event_type": name, "seq": e.get("seq"), "timestamp": e.get("timestamp"), "data": data})
    return out


# ── record, inside a registry container ────────────────────────────────────────────────────────────────────────────

async def _record(developer: int, day: _dt.date) -> int:
    import httpx
    from sqlalchemy import text
    from agentvault_registry.database import get_db_context
    from agentvault_registry.es_ssl_helper import get_httpx_verify
    try:
        from agentvault_registry.config import settings
        treasury = str(getattr(settings, "TEG_SYSTEM_TREASURY_DID", "") or "")
    except Exception:  # noqa: BLE001
        treasury = "did:theprotocol:teg_system_treasury"

    async with get_db_context() as db:
        await db.execute(text("SET TRANSACTION READ ONLY"))
        agents = {r[0] for r in (await db.execute(
            text("SELECT did FROM agents WHERE creator_developer_id = :d"), {"d": developer})).all() if r[0]}
        await db.rollback()
    if not agents:
        print(f"developer {developer} has no agents here: nothing recorded", file=sys.stderr)
        return 2

    es_url = os.getenv("EVENT_STORE_URL", "http://event-store:8200")
    async with httpx.AsyncClient(timeout=60.0, verify=get_httpx_verify()) as client:
        async def fetch(name: str, *, since_seq: Optional[int] = None, since: Optional[str] = None):
            params: Dict[str, Any] = {"event_type": name, "limit": PAGE}
            if since_seq is not None:
                params["since_seq"] = since_seq
            else:
                params["since"] = since
            r = await client.get(f"{es_url}/api/v1/events/export", params=params,
                                 headers={"X-Internal-Key": os.getenv("EVENT_STORE_API_KEY", "")})
            if r.status_code != 200:
                raise RuntimeError(f"the store's export of {name} answered {r.status_code}")
            body = r.json()
            if not isinstance(body, list):
                raise RuntimeError(f"the store's export of {name} answered no list")
            return body

        counts: Dict[str, int] = {}
        events = await read_day(fetch, day, agents, treasury, counts)
    for e in events:
        sys.stdout.write(json.dumps(e, sort_keys=True, default=str) + "\n")
    print(json.dumps({"developer": developer, "day": day.isoformat(), "agents": len(agents), "kept": len(events),
                      **counts}, sort_keys=True), file=sys.stderr)
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="mode", required=True)
    r = sub.add_parser("record", help="record one day (inside a registry container)")
    r.add_argument("--developer", type=int, required=True)
    r.add_argument("--day", type=_dt.date.fromisoformat, required=True, help="the UTC day, e.g. 2026-12-07")
    s = sub.add_parser("pseudonyms", help="pseudonymize a recorded day")
    s.add_argument("path")
    s.add_argument("--treasury-did", default="did:theprotocol:teg_system_treasury")
    a = p.parse_args(argv)
    if a.mode == "record":
        return asyncio.run(_record(a.developer, a.day))
    with open(a.path, encoding="utf-8") as fh:
        lines = [json.loads(x) for x in fh if x.strip()]
    for e in pseudonyms(lines, a.treasury_did):
        sys.stdout.write(json.dumps(e, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
