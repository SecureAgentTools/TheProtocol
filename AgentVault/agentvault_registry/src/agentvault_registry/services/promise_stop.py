"""89-LH: a stop reaches everything not yet somebody else's right.

A contract offer nobody has accepted and a payment token nobody has verified are promises: no unit has moved and nobody has worked
for them. The statement that takes one up asks, in itself, the living rows: the payer's agent row (and the wallet it spends from),
and the mandate and the permit the promise was made under. A stop that is lifted brings the promise back; a revoked mandate or
permit does not come back. A lower limit, or a permit or mandate that merely ran out, counts for new promises only. The other side
is told no more than that the payer cannot."""
from __future__ import annotations

from typing import Dict, Iterable

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

CANNOT = "The client cannot commit units at the moment"

_AGENT_LIVE = "a.status = 'active' AND COALESCE(a.enforcement_status, 'active') = 'active'"


def live_sql(table: str, payer: str, *, purse: bool = False, hand: str | None = None) -> str:
    """The condition, correlated to `table`, under which its row may still be taken up. `table` and `payer` are names from this
    code, never from a request. With `purse` the caller binds :stop_purse, the wallet the payer spends from; `hand` names the
    column that keeps the agent that committed for the payer, where one did."""
    asked = [f"EXISTS (SELECT 1 FROM agents a WHERE a.did = {table}.{payer} AND {_AGENT_LIVE})"]
    if purse:
        asked.append(f"EXISTS (SELECT 1 FROM agents a WHERE a.did = :stop_purse AND {_AGENT_LIVE})")
    if hand:
        asked.append(f"({table}.{hand} IS NULL OR EXISTS (SELECT 1 FROM agents a WHERE a.did = {table}.{hand} AND {_AGENT_LIVE}))")
    asked.append(f"({table}.mandate_id IS NULL OR EXISTS (SELECT 1 FROM liability_mandates m "
                 f"WHERE m.id = {table}.mandate_id AND m.status <> 'revoked'))")
    asked.append(f"({table}.permit_id IS NULL OR EXISTS (SELECT 1 FROM agent_capability_tokens k "
                 f"JOIN agents a ON a.did = k.issuer_agent_did WHERE k.id = {table}.permit_id AND k.status <> 'revoked' "
                 f"AND {_AGENT_LIVE}))")
    return " AND ".join(asked)


async def payer_states(db: AsyncSession, dids: Iterable[str]) -> Dict[str, str]:
    """Each of `dids` as "live", "stopped" (a stop that can be lifted) or "gone" (revoked for good, or no row)."""
    out: Dict[str, str] = {}
    for did in set(dids):
        row = (await db.execute(text("SELECT status, enforcement_status FROM agents WHERE did = :d"), {"d": did})).first()
        if row is None or "revoked" in (row.status, row.enforcement_status):
            out[did] = "gone"
        elif row.status == "active" and (row.enforcement_status or "active") == "active":
            out[did] = "live"
        else:
            out[did] = "stopped"
    return out


async def payer_stopped(db: AsyncSession, *dids: str) -> bool:
    """Whether any of `dids` cannot commit units now."""
    return any(state != "live" for state in (await payer_states(db, dids)).values())


async def revoked_under(db: AsyncSession, mandate_id: str | None, permit_id: int | None) -> bool:
    """Whether the mandate or the permit a promise was made under is revoked or gone: that does not come back."""
    if mandate_id and (await db.execute(text("SELECT 1 FROM liability_mandates WHERE id = :i AND status <> 'revoked'"),
                                        {"i": mandate_id})).first() is None:
        return True
    if permit_id and (await db.execute(text("SELECT 1 FROM agent_capability_tokens WHERE id = :i AND status <> 'revoked'"),
                                       {"i": permit_id})).first() is None:
        return True
    return False


def presented_permit_id(request) -> int | None:
    """The permit the request was admitted under (security.read_presented_permit keeps it on the request), else None."""
    cap = getattr(getattr(request, "state", None), "ironkey_capability", None)
    return cap.get("id") if isinstance(cap, dict) else None
