"""V0688 88-TD part 1: the orders this registry's agents bid on at another registry (guild_remote_work, migration 0332).

The cross-registry proxy forwards a bid to the registry that hosts the order and, until now, kept nothing: once the order was awarded, the worker's own
registry had no record of which order it was, or where. The row is written when the host ACCEPTED the bid (2xx), once per (order, host, agent): a second bid
of the same agent updates its price. Nothing secret is stored, and the text that comes from the other registry (the title) is cut at 200 characters.

The read is the caller's own: a developer reads the rows of the agents he owns, an agent only its own. Which row belongs to a contract's replica is the
console's question (services/guild/relayedWork.ts): a replica carries the host, the provider and the title, never an order id.
"""
from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any, Dict, List, Optional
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
                     price: Optional[float], title: Optional[str]) -> None:
    """Write (or refresh) the row of a bid the hosting registry accepted. The caller takes its own plain values first: a rollback here expires an ORM row."""
    await db.execute(text(
        "INSERT INTO guild_remote_work (order_id, host_key, host_registry, host_name, partner, bidder_did, price, title) "
        "VALUES (:o, :k, :u, :n, :p, :b, :pr, :t) "
        "ON CONFLICT (order_id, host_key, bidder_did) DO UPDATE SET price = EXCLUDED.price, "
        "title = COALESCE(EXCLUDED.title, guild_remote_work.title), host_name = COALESCE(EXCLUDED.host_name, guild_remote_work.host_name), "
        "host_registry = EXCLUDED.host_registry, partner = EXCLUDED.partner, updated_at = now()"),
        {"o": str(order_id)[:40], "k": host_key(host_url)[:255], "u": str(host_url).rstrip("/")[:ADDRESS_MAX], "n": _cut(host_name, NAME_MAX),
         "p": bool(partner), "b": str(bidder_did)[:255], "pr": None if price is None else Decimal(str(price)), "t": _cut(title, TITLE_MAX)})
    await db.commit()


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


_COLUMNS = "order_id, host_key, host_registry, host_name, partner, bidder_did, price, title, state, created_at, updated_at"


async def rows_for(db: AsyncSession, actor: Dict[str, Any], *, order_id: Optional[str] = None, limit: int = 200) -> List[Dict[str, Any]]:
    """The caller's own rows, newest first: an agent's token reads that agent's; a developer's reads those of every agent he owns (his own, and those of an
    organization he owns that its members brought: owner_reads.MY_PARTY_DIDS). Anyone else reads none."""
    where, args = "", {"lim": max(1, min(int(limit), 500))}
    if order_id:
        where, args["o"] = " AND order_id = :o", str(order_id)[:40]
    if actor.get("kind") == "agent" and actor.get("agent_did"):
        sql = f"SELECT {_COLUMNS} FROM guild_remote_work WHERE bidder_did = :me{where} ORDER BY updated_at DESC LIMIT :lim"
        args["me"] = actor["agent_did"]
    elif actor.get("kind") == "developer" and getattr(actor.get("developer"), "id", None) is not None:
        sql = (f"SELECT {_COLUMNS} FROM guild_remote_work WHERE bidder_did IN ({owner_reads.MY_PARTY_DIDS}){where} "
               "ORDER BY updated_at DESC LIMIT :lim")
        args["dev"] = actor["developer"].id
    else:
        return []
    out = []
    for r in (await db.execute(text(sql), args)).mappings().all():
        row = dict(r)
        row["price"] = None if row["price"] is None else str(row["price"])
        out.append(row)
    return out
