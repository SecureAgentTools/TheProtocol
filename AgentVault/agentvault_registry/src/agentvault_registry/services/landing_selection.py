"""V0685 85-LA2: the landing page's own selection of agents, the six its discovery section shows.

The frame's admin pins up to six agents; a rule fills the rest. Only a discover page that asks for it gets it
(GET /api/v1/agent-cards/discover?selection=landing, routers/agent_cards.py); /explore's pages and their order are
the ones they were.

The rule reads discovery's public population (what a visitor may see, whoever asks) and takes:
  - an agent of this registry: a mirror's developer is not known here, so "one per developer" cannot hold for it,
  - answerable: its card has described itself and no health probe came back unreachable (discover's answerable_only),
  - seen alive in the last 24 hours (discover's active_24h), so an agent with settled work that is not alive is not taken,
  - in this order: first the agent that settled the most Guild orders as the worker in the last SETTLED_DAYS days (work
    for its own organization counts: the landing page shows work done, it is not a reputation score), then discover's
    proven order (the order /explore opens with, bonded first where the reputation bond is on); a session's agent is a
    candidate like any other, and the work it settled puts it where that work puts it,
  - at most one agent per developer: a developer the selection already shows, by a pin or by the rule, is passed over.

The pins live in the registry's per-frame text store (exchange_flags, key `landing_pins`, where the jurisdiction
profile keeps its document): a JSON list of up to six agent DIDs, in the order they show. ONE writer: set_pins, called
by the admin route (routers/admin_landing.py). A pin shows while its agent is in the public population (listed and
active); a pin that is not is left out, and the rule fills its place. Nothing here moves a unit.
"""
from __future__ import annotations

import json
from typing import Any, Iterable, List, Mapping, Optional, Sequence, Tuple

from sqlalchemy.ext.asyncio import AsyncSession

#: how many agents the landing shows
SIZE = 6
#: the per-frame text store's key for the pins
FLAG_KEY = "landing_pins"
#: the window, in days, of the Guild orders an agent settled as the worker that the rule counts
SETTLED_DAYS = 30
#: how many rule candidates are read, in order, before the per-developer filter
CANDIDATES = 200
#: the column the candidates' statement carries: the orders the agent settled as the worker in the last SETTLED_DAYS days
SETTLED_COLUMN = "settled_30d"
#: the join that gives each candidate that count (one grouped read of the Guild's table, :landing_days bound to SETTLED_DAYS)
SETTLED_JOIN_SQL = (
    "LEFT JOIN (SELECT worker_did, COUNT(*) AS settled_n FROM guild_work_orders\n"
    "                       WHERE status = 'settled' AND settled_at >= now() - make_interval(days => :landing_days)\n"
    "                       GROUP BY worker_did) landing_settled ON landing_settled.worker_did = base.agent_did"
)
#: the column the statement reads it as
SETTLED_SELECT_SQL = f"COALESCE(landing_settled.settled_n, 0) AS {SETTLED_COLUMN}"
_DID_MAX = 255   # agent_cards.agent_did


def clean_pins(value: Any) -> Tuple[List[str], List[str]]:
    """An admin's pins, checked: (the pins, []) or ([], the problems). Up to SIZE agent DIDs, each once."""
    if not isinstance(value, list):
        return [], ["pins: a list of agent DIDs"]
    pins: List[str] = []
    problems: List[str] = []
    if len(value) > SIZE:
        problems.append(f"pins: at most {SIZE}")
    for i, v in enumerate(value):
        did = v.strip() if isinstance(v, str) else ""
        if not did.startswith("did:") or len(did) > _DID_MAX or any(c.isspace() for c in did):
            problems.append(f"pins[{i}]: an agent DID")
        elif did in pins:
            problems.append(f"pins[{i}]: {did} is pinned twice")
        else:
            pins.append(did)
    return ([], problems) if problems else (pins, [])


def parse_pins(raw: Optional[str]) -> List[str]:
    """The stored text read back: the pins, or [] for no row, an empty value or anything that is not a clean list."""
    if not raw:
        return []
    try:
        pins, problems = clean_pins(json.loads(raw))
    except (TypeError, ValueError):
        return []
    return [] if problems else pins


def settled_of(row: Mapping[str, Any]) -> int:
    """The Guild orders a candidate settled as the worker in the last SETTLED_DAYS days, as its row states them
    (0 for a row that states none, or states something that is not a whole number of at least 0)."""
    n = row.get(SETTLED_COLUMN)
    return n if isinstance(n, int) and not isinstance(n, bool) and n > 0 else 0


def pick(pins: Sequence[Mapping[str, Any]], candidates: Iterable[Mapping[str, Any]], size: int = SIZE) -> List[str]:
    """The selection's agent DIDs in the order they show: the pins as given, then the rule's candidates, the one with
    the most settled orders first and discover's proven order (the order the rows come in) between equals.

    `pins` are the pinned agents the public population holds, in the admin's order; `candidates` the rows the rule's
    query read (already answerable and alive in the last 24 hours), each {agent_did, developer_id, is_local,
    settled_30d}. A candidate is taken when it is an agent of this registry with a developer and its developer is not
    shown yet; a session's agent is taken like any other."""
    out: List[str] = []
    shown_developers = set()
    for row in pins:
        did = row.get("agent_did")
        if not did or did in out or len(out) >= size:
            continue
        out.append(did)
        if row.get("developer_id") is not None:
            shown_developers.add(row.get("developer_id"))
    for row in sorted(candidates, key=lambda r: -settled_of(r)):   # stable: equals keep the proven order
        if len(out) >= size:
            break
        did, developer = row.get("agent_did"), row.get("developer_id")
        if not did or did in out or developer is None or developer in shown_developers:
            continue
        if not row.get("is_local"):
            continue
        out.append(did)
        shown_developers.add(developer)
    return out


async def get_pins(db: AsyncSession) -> List[str]:
    """The pins as stored ([] when none)."""
    from agentvault_registry.services.exchange_service import get_flag
    return parse_pins(await get_flag(db, FLAG_KEY))


async def set_pins(db: AsyncSession, pins: Sequence[str]) -> List[str]:
    """Store the pins (checked by clean_pins first; an empty list clears them). COMMITS. Returns what was stored."""
    clean, problems = clean_pins(list(pins))
    if problems:
        raise ValueError("; ".join(problems))
    from agentvault_registry.services.exchange_service import set_flag
    await set_flag(db, FLAG_KEY, json.dumps(clean) if clean else "")
    return clean
