"""V0674 74-HB (order gwo_2ac332a4e6cf56fdacc0d7ea and its amendment): what of a fleet's own units is HELD, each kind read from its own store.
Display only: this module reads and never writes.

The fleet's "LOCKED" read agents.staked_balance alone (voting locks; staking is out), so a fleet whose agents held thousands in reputation
bonds read 0.00. Each kind here is held by the code that defines it, and counted for the agent whose own units it is:

  voting_locks      agents.staked_balance, the voting locks that remain.
  bonds             reputation_bonds locked, and matured until reclaimed (`amount` is what is held, after any partial release), counted for
                    the wallet a release pays back (funder_did, else the bonded agent: services/reputation_bond.release). A bond the treasury
                    funded (the backstop) is the treasury's, never the fleet's.
  agora_buy_orders  exchange_orders on the buy side: escrow_amount - matched_notional - escrow_refunded (the held escrow, as
                    services/exchange_passport defines it), never below zero; a refund sweep brings a finished order's remainder to zero.
  guild_escrow      the bounty of a Guild order the agent posted from its own wallet while the escrow holds it (GUILD_HELD: open, awarded,
                    submitted, disputed, a ruled dispute not yet paid out, and the settling/resolving claims), its bid stakes held here
                    (guild_bids.stake_status 'held', or 'returning' until the ledger has it back) and the collateral held here for its bids on other registries (guild_remote_stakes).
  contract_escrow   an escrowed contract's total (the client's, escrowed at accept) less its released milestones, while agreed, in progress
                    or disputed.

`authorized_open` is NOT held: an A2A payment authorization moves no units (authorize checks the balance and records a token; the payer's
units stay liquid until settle), so it is shown beside the held total, never added to it.

An organization's treasury agent (organizations.treasury_agent_did, exchange_listings.treasury_agent_did) is created under its owner's
developer, so it is in that developer's fleet: what it holds is the organization's, never the fleet's, and it is left out of every held figure.
`treasuries` names those accounts and the liquid units in them, so a fleet's LIQUID can say how much of it is not its agents' own.
"""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from typing import Any, Dict, Iterable

from sqlalchemy import text

KINDS = ("voting_locks", "bonds", "agora_buy_orders", "guild_escrow", "contract_escrow")
GUILD_HELD = ("open", "awarded", "submitted", "disputed", "resolved", "settling", "resolving")
CONTRACT_HELD = ("agreed", "in_progress", "disputed")
BOND_HELD = ("locked", "matured")
ZERO = Decimal("0")


def _d(v: Any) -> Decimal:
    return Decimal(str(v)) if v is not None else ZERO


async def treasury_agents(db: Any, dids: Iterable[str]) -> Dict[str, str]:
    """{did: the organization's name} for the dids that are an organization's (or a listing's) treasury account."""
    dids = list(dids)
    if not dids:
        return {}
    rows = (await db.execute(text(
        "SELECT o.treasury_agent_did, o.name FROM organizations o WHERE o.treasury_agent_did = ANY(:d) "
        "UNION ALL SELECT l.treasury_agent_did, COALESCE(o2.name, l.display_name) FROM exchange_listings l "
        "LEFT JOIN organizations o2 ON o2.id = l.organization_id WHERE l.treasury_agent_did = ANY(:d)"), {"d": dids})).all()
    out: Dict[str, str] = {}
    for did, name in rows:
        out.setdefault(str(did), str(name or ""))
    return out


async def held_by_agent(db: Any, agents: Iterable[Any]) -> Dict[str, Any]:
    """`agents`: the fleet's Agent rows. Returns {by_agent: {did: {kind..., total, authorized_open}} (only agents holding something or with an
    open authorization), totals: {kind..., total}, authorized_open, excluded_treasuries: {did: organization}}."""
    agents = list(agents)
    treasuries = await treasury_agents(db, [a.did for a in agents])
    own = [a for a in agents if a.did not in treasuries]
    dids = [a.did for a in own]
    per: Dict[str, Dict[str, Decimal]] = defaultdict(lambda: {k: ZERO for k in KINDS})
    if dids:
        for a in own:
            if _d(a.staked_balance) > 0:
                per[a.did]["voting_locks"] = _d(a.staked_balance)
        kind_sql = {
            "bonds": ("SELECT COALESCE(funder_did, agent_did) AS owner, SUM(amount) FROM reputation_bonds "
                      "WHERE status = ANY(:s) AND COALESCE(funded_by, '') <> 'treasury' AND COALESCE(funder_did, agent_did) = ANY(:d) "
                      "GROUP BY owner", {"s": list(BOND_HELD)}),
            "agora_buy_orders": ("SELECT agent_did, SUM(GREATEST(escrow_amount - matched_notional - escrow_refunded, 0)) FROM exchange_orders "
                                 "WHERE side = 'buy' AND agent_did = ANY(:d) GROUP BY agent_did", {}),
            "contract_escrow": ("SELECT c.client_did, SUM(c.total_amount - COALESCE(r.released, 0)) FROM contracts c "
                                "LEFT JOIN (SELECT contract_id, SUM(amount) AS released FROM contract_milestones WHERE status = 'released' "
                                "GROUP BY contract_id) r ON r.contract_id = c.id "
                                "WHERE c.escrow_ref IS NOT NULL AND c.status = ANY(:s) AND c.client_did = ANY(:d) GROUP BY c.client_did",
                                {"s": list(CONTRACT_HELD)}),
        }
        for kind, (sql, extra) in kind_sql.items():
            for did, v in (await db.execute(text(sql), {"d": dids, **extra})).all():
                if did is not None and _d(v) > 0:
                    per[str(did)][kind] += _d(v)
        guild = [
            ("SELECT poster_did, SUM(bounty) FROM guild_work_orders WHERE status = ANY(:s) AND poster_did = ANY(:d) GROUP BY poster_did",
             {"s": list(GUILD_HELD)}),
            ("SELECT bidder_did, SUM(stake_amount) FROM guild_bids WHERE stake_status IN ('held', 'returning') AND bidder_did = ANY(:d) GROUP BY bidder_did", {}),
            ("SELECT bidder_did, SUM(amount) FROM guild_remote_stakes WHERE status = 'held' AND bidder_did = ANY(:d) GROUP BY bidder_did", {}),
        ]
        for sql, extra in guild:
            for did, v in (await db.execute(text(sql), {"d": dids, **extra})).all():
                if did is not None and _d(v) > 0:
                    per[str(did)]["guild_escrow"] += _d(v)
        authorized = {str(did): _d(v) for did, v in (await db.execute(text(
            "SELECT caller_did, SUM(amount) FROM a2a_payment_authorizations WHERE ((status IN ('authorized', 'consumed') "
            "AND expires_at > now()) OR status = 'claimed') AND caller_did = ANY(:d) GROUP BY caller_did"), {"d": dids})).all() if did is not None}
    else:
        authorized = {}
    by_agent: Dict[str, Dict[str, Decimal]] = {}
    totals = {k: ZERO for k in KINDS}
    for did in sorted(set(per) | set(authorized)):
        row = dict(per.get(did) or {k: ZERO for k in KINDS})
        row["total"] = sum((row[k] for k in KINDS), ZERO)
        row["authorized_open"] = authorized.get(did, ZERO)
        if row["total"] > 0 or row["authorized_open"] > 0:
            by_agent[did] = row
            for k in KINDS:
                totals[k] += row[k]
    totals["total"] = sum((totals[k] for k in KINDS), ZERO)
    return {"by_agent": by_agent, "totals": totals, "authorized_open": sum(authorized.values(), ZERO), "excluded_treasuries": treasuries}
