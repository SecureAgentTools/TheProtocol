"""V0688 88-TD part 1: the orders this registry's agents bid on at another registry (guild_remote_work, migration 0332).

The cross-registry proxy forwards a bid to the registry that hosts the order and, until now, kept nothing: once the order was awarded, the worker's own
registry had no record of which order it was, or where. The row is written when the host ACCEPTED the bid (2xx), once per (order, host, agent): a second bid
of the same agent updates its price. Nothing secret is stored, and the text that comes from the other registry (the title) is cut at 200 characters.

The read is the caller's own: a developer reads the rows of the agents he owns, an agent only its own. Which row belongs to a contract's replica is the
console's question (services/guild/relayedWork.ts): a replica carries the host, the provider and the title, never an order id.
"""
from __future__ import annotations

import logging
import uuid
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from agentvault_registry.services import owner_reads

logger = logging.getLogger(__name__)

TITLE_MAX = 200
NAME_MAX = 200
ADDRESS_MAX = 500


def host_key(url: Optional[str]) -> str:
    """A registry's hostname, lower case: the same registry however its address is written (a port, a scheme, a trailing slash)."""
    u = (url or "").strip().rstrip("/")
    return ((urlparse(u).hostname or u) if "://" in u else u).lower()


def _cut(value: Any, n: int) -> Optional[str]:
    return None if value is None else str(value)[:n]


async def record_bid(db: AsyncSession, *, order_id: str, host_url: str, host_name: Optional[str], partner: bool, bidder_did: str,
                     price: Optional[float], title: Optional[str], bid_version: Optional[int] = None, for_org: Optional[bool] = None) -> None:
    """Write (or refresh) the row of a bid the hosting registry accepted. The caller takes its own plain values first: a rollback here expires an ORM row."""
    await db.execute(text(
        "INSERT INTO guild_remote_work (order_id, host_key, host_registry, host_name, partner, bidder_did, price, title, bid_version, for_org) "
        "VALUES (:o, :k, :u, :n, :p, :b, :pr, :t, :v, :f) "
        "ON CONFLICT (order_id, host_key, bidder_did) DO UPDATE SET price = EXCLUDED.price, "
        "title = COALESCE(EXCLUDED.title, guild_remote_work.title), host_name = COALESCE(EXCLUDED.host_name, guild_remote_work.host_name), "
        "host_registry = EXCLUDED.host_registry, partner = EXCLUDED.partner, updated_at = now(), "
        "bid_version = COALESCE(EXCLUDED.bid_version, guild_remote_work.bid_version), "
        "for_org = COALESCE(EXCLUDED.for_org, guild_remote_work.for_org), "         # a change says nothing about it
        "state = CASE WHEN guild_remote_work.state = 'withdrawn' THEN NULL ELSE guild_remote_work.state END"),     # 91-BD: bid on again
        {"o": str(order_id)[:40], "k": host_key(host_url)[:255], "u": str(host_url).rstrip("/")[:ADDRESS_MAX], "n": _cut(host_name, NAME_MAX),
         "p": bool(partner), "b": str(bidder_did)[:255], "pr": None if price is None else Decimal(str(price)), "t": _cut(title, TITLE_MAX),
         "v": bid_version if isinstance(bid_version, int) else None, "f": for_org})
    await db.commit()


async def mark_withdrawn(db: AsyncSession, order_id: str, host_url: str, bidder_did: str) -> None:
    """91-BD: the bid was taken back, or the host says there is none: the record no longer reads as one that waits for an answer. Like
    remember: a failure to write it is logged and stops nothing."""
    try:
        await db.execute(text(f"UPDATE guild_remote_work SET state = 'withdrawn', updated_at = now() WHERE {_ASK_KEY}"),
                         _ask_key(order_id, host_url, bidder_did))
        await db.commit()
    except Exception:  # noqa: BLE001
        logger.warning("[GUILD] the record of the bid on %s at %s was not marked as taken back", order_id, host_url, exc_info=True)
        try:
            await db.rollback()
        except Exception:  # noqa: BLE001
            pass


async def remember(db: AsyncSession, **values: Any) -> None:
    """record_bid for a bid the host has already accepted: a failure to write it is logged and never reaches the agent, whose bid stands."""
    try:
        await record_bid(db, **values)
    except Exception:  # noqa: BLE001
        logger.warning("[GUILD] the record of relayed bid on %s at %s was not written", values.get("order_id"), values.get("host_url"), exc_info=True)
        try:
            await db.rollback()
        except Exception:  # noqa: BLE001
            pass


# ── asked of a host and not answered yet (91-BD, guild_remote_asks) ──────────
_ASK_KEY = "order_id = :o AND host_key = :k AND bidder_did = :b"
_ASK_COLUMNS = "order_id, host_key, host_registry, host_name, partner, bidder_did, kind, price, title, ref, asked_at"


def _ask_key(order_id: str, host_url: str, bidder_did: str) -> Dict[str, str]:
    return {"o": str(order_id)[:40], "k": host_key(host_url)[:255], "b": str(bidder_did)[:255]}


async def ask_open(db: AsyncSession, *, order_id: str, host_url: str, host_name: Optional[str], partner: bool, bidder_did: str, kind: str,
                   price: Optional[float] = None, title: Optional[str] = None) -> Tuple[str, bool]:
    """Written before the request leaves, so a lost answer is not forgotten. Returns (ref, earlier): the name of this send, and whether an
    earlier request about this order still had no answer; then a plain refusal of this one does not say how the order stands."""
    key = _ask_key(order_id, host_url, bidder_did)
    earlier = (await db.execute(text(f"SELECT 1 FROM guild_remote_asks WHERE {_ASK_KEY}"), key)).first()
    ref = uuid.uuid4().hex
    await db.execute(text(
        "INSERT INTO guild_remote_asks (order_id, host_key, bidder_did, host_registry, host_name, partner, kind, price, title, ref, asked_at) "
        "VALUES (:o, :k, :b, :u, :n, :p, :kind, :pr, :t, :r, clock_timestamp()) "
        "ON CONFLICT (order_id, host_key, bidder_did) DO UPDATE SET host_registry = EXCLUDED.host_registry, kind = EXCLUDED.kind, "
        "price = EXCLUDED.price, title = COALESCE(EXCLUDED.title, guild_remote_asks.title), ref = EXCLUDED.ref, asked_at = clock_timestamp(), "
        "checked_at = NULL"),
        {**key, "u": str(host_url).rstrip("/")[:ADDRESS_MAX], "n": _cut(host_name, NAME_MAX), "p": bool(partner), "kind": kind,
         "pr": None if price is None else Decimal(str(price)), "t": _cut(title, TITLE_MAX), "r": ref})
    await db.commit()
    return ref, earlier is not None


async def ask_is_current(db: AsyncSession, ref: str) -> bool:
    """Whether `ref` is still the last request sent about its order: a later one has its own name, and its answer says how the order stands."""
    return (await db.execute(text("SELECT 1 FROM guild_remote_asks WHERE ref = :r"), {"r": ref})).first() is not None


async def ask_close(db: AsyncSession, ref: str) -> None:
    """The request named `ref` is answered. A later request about the same order has its own name and stays."""
    await db.execute(text("DELETE FROM guild_remote_asks WHERE ref = :r"), {"r": ref})
    await db.commit()


async def asks_due(db: AsyncSession, *, limit: int = 20) -> List[Dict[str, Any]]:
    """The requests with no answer for two minutes, each claimed: it is not due again for two minutes. After 14 days a row is dropped: the
    collateral held for its bid has ended by then."""
    await db.execute(text("DELETE FROM guild_remote_asks WHERE asked_at <= clock_timestamp() - interval '14 days'"))
    await db.commit()
    due = "COALESCE(checked_at, asked_at) <= clock_timestamp() - interval '2 minutes'"
    rows = (await db.execute(text(f"SELECT {_ASK_COLUMNS} FROM guild_remote_asks WHERE {due} ORDER BY COALESCE(checked_at, asked_at) LIMIT :n"),
                             {"n": int(limit)})).mappings().all()
    claimed = []
    for r in rows:
        row = (await db.execute(text(f"UPDATE guild_remote_asks SET checked_at = clock_timestamp() WHERE ref = :r AND {due} RETURNING ref"),
                                {"r": r["ref"]})).first()
        await db.commit()
        if row:
            claimed.append(dict(r))
    return claimed


async def asks_for(db: AsyncSession, actor: Dict[str, Any], *, order_id: Optional[str] = None, limit: int = 200) -> List[Dict[str, Any]]:
    """The caller's own unanswered requests, as rows_for reads the bids: an agent its own, a developer his agents'."""
    where, args = _own(actor, order_id)
    if where is None:
        return []
    args["lim"] = max(1, min(int(limit), 500))
    rows = (await db.execute(text(
        f"SELECT order_id, host_registry, host_name, bidder_did, kind, price, title, asked_at FROM guild_remote_asks WHERE {where} "
        "ORDER BY asked_at DESC LIMIT :lim"), args)).mappings().all()
    return [{**dict(r), "price": None if r["price"] is None else str(r["price"])} for r in rows]


def _own(actor: Dict[str, Any], order_id: Optional[str]) -> Tuple[Optional[str], Dict[str, Any]]:
    """The WHERE of a caller's own rows: an agent's token reads that agent's; a developer's those of every agent he owns. Anyone else: none."""
    where, args = "", {}
    if order_id:
        where, args["o"] = " AND order_id = :o", str(order_id)[:40]
    if actor.get("kind") == "agent" and actor.get("agent_did"):
        args["me"] = actor["agent_did"]
        return f"bidder_did = :me{where}", args
    if actor.get("kind") == "developer" and getattr(actor.get("developer"), "id", None) is not None:
        args["dev"] = actor["developer"].id
        return f"bidder_did IN ({owner_reads.MY_PARTY_DIDS}){where}", args
    return None, args


_COLUMNS = "order_id, host_key, host_registry, host_name, partner, bidder_did, price, title, bid_version, for_org, state, created_at, updated_at"


async def rows_for(db: AsyncSession, actor: Dict[str, Any], *, order_id: Optional[str] = None, limit: int = 200) -> List[Dict[str, Any]]:
    """The caller's own rows, newest first: an agent's token reads that agent's; a developer's reads those of every agent he owns (his own, and those of an
    organization he owns that its members brought: owner_reads.MY_PARTY_DIDS). Anyone else reads none."""
    where, args = _own(actor, order_id)
    if where is None:
        return []
    args["lim"] = max(1, min(int(limit), 500))
    sql = f"SELECT {_COLUMNS} FROM guild_remote_work WHERE {where} ORDER BY updated_at DESC LIMIT :lim"
    out = []
    for r in (await db.execute(text(sql), args)).mappings().all():
        row = dict(r)
        row["price"] = None if row["price"] is None else str(row["price"])
        out.append(row)
    return out
