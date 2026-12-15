"""V0685 85-LA2: the landing page's own selection of agents, the six its discovery section shows.

The frame's admin pins up to six agents; a rule fills the rest. Only a discover page that asks for it gets it
(GET /api/v1/agent-cards/discover?selection=landing, routers/agent_cards.py); /explore's pages and their order are
the ones they were.

The rule reads discovery's public population (what a visitor may see, whoever asks) and takes, in discover's proven
order (the order /explore opens with, bonded first where the reputation bond is on):
  - an agent of this registry: a mirror's developer is not known here, so "one per developer" cannot hold for it,
  - answerable: its card has described itself and no health probe came back unreachable (discover's answerable_only),
  - seen alive in the last 24 hours (discover's active_24h),
  - never a session agent: a card that declares a session (one of its skills carries the tag `session`, as the
    sessions' own cards do),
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
#: the skill tag a session's card carries
SESSION_TAG = "session"
#: how many rule candidates are read, in order, before the per-developer and session filters
CANDIDATES = 200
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


def is_session_card(card_data: Any) -> bool:
    """Whether a card declares a session: one of its skills carries the tag `session`."""
    if isinstance(card_data, (str, bytes)):
        try:
            card_data = json.loads(card_data)
        except (TypeError, ValueError):
            return False
    skills = card_data.get("skills") if isinstance(card_data, dict) else None
    if not isinstance(skills, list):
        return False
    for skill in skills:
        tags = skill.get("tags") if isinstance(skill, dict) else None
        if isinstance(tags, list) and any(isinstance(t, str) and t.strip().lower() == SESSION_TAG for t in tags):
            return True
    return False


def pick(pins: Sequence[Mapping[str, Any]], candidates: Iterable[Mapping[str, Any]], size: int = SIZE) -> List[str]:
    """The selection's agent DIDs in the order they show: the pins as given, then the rule's candidates in their order.

    `pins` are the pinned agents the public population holds, in the admin's order; `candidates` the rows the rule's
    query read (already answerable and alive in the last 24 hours), each {agent_did, developer_id, is_local, card_data}.
    A candidate is taken when it is an agent of this registry with a developer, declares no session, and its developer
    is not shown yet."""
    out: List[str] = []
    shown_developers = set()
    for row in pins:
        did = row.get("agent_did")
        if not did or did in out or len(out) >= size:
            continue
        out.append(did)
        if row.get("developer_id") is not None:
            shown_developers.add(row.get("developer_id"))
    for row in candidates:
        if len(out) >= size:
            break
        did, developer = row.get("agent_did"), row.get("developer_id")
        if not did or did in out or developer is None or developer in shown_developers:
            continue
        if not row.get("is_local") or is_session_card(row.get("card_data")):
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
