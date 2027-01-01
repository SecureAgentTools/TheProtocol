"""92-FN: why a task fits an agent, and who could do a task. Reads only: nothing is written and no gate counts anything.

Three things make a task fit, in this order: a skill the task names that the agent's card has; words the task shares with the titles of work
this agent has finished FOR OTHERS (by the answer recorded at each award, services/related_party); words it shares with the skills on its
card. A word is a whole word of three letters or more. A word that more than one agent in ten carries (and more than two) says nothing and does not count.

Whether the agent may bid at all is not decided here: services/guild_bid_rules says it, in the words the bid itself would use.
"""
from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Dict, FrozenSet, Iterable, List, Mapping, Optional, Sequence, Tuple

from sqlalchemy import bindparam, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from .. import models
from . import guild_bid_rules as _br

logger = logging.getLogger(__name__)

WORD = re.compile(r"[^\W\d_]{3,}")
#: words of grammar, English and German: they say nothing about a kind of work, however few agents happen to carry them
STOP = frozenset((
    "the and for with from into onto that this these those your our their its his her you are was were not all any per one two "
    "new has have had can will shall may must about over under after before than then each other some such more most less only "
    "der die das den dem des ein eine einen einem eines und oder mit von vom zur zum für bei aus auf über unter nach vor ist sind "
    "nicht alle jede jeden jeder neu neue neuen").split())
TTL_S = 600
#: how many of the best by words are asked whether they may bid, for "Who could do this"
ASKED_WHO = 25
#: how many skill names a writer of a task is offered to pick from
SKILLS_OFFERED = 2000


def words_of(*texts: Any) -> FrozenSet[str]:
    return frozenset(w for t in texts if t for w in WORD.findall(str(t).lower()) if w not in STOP)


def _tags(raw: Any) -> List[str]:
    """A task's required_skills as a list of texts, whether the database hands a list or its JSON text."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return []
    return [t for t in raw if isinstance(t, str) and t] if isinstance(raw, list) else []


def named_skills(order: Mapping[str, Any]) -> List[str]:
    """The skills a task names, without the registry's own tags (they carry a colon: for-org:, fixture:)."""
    return [s for s in _tags(order.get("required_skills")) if ":" not in s]


def card_skills(skills: Any) -> Tuple[FrozenSet[str], FrozenSet[str]]:
    """(the skills a card names, lowercased; the words of their names and tags)."""
    if isinstance(skills, str):
        try:
            skills = json.loads(skills)
        except ValueError:
            return frozenset(), frozenset()
    names: set = set()
    texts: List[str] = []
    for s in skills if isinstance(skills, list) else ():
        if isinstance(s, str):
            names.add(s.strip().lower())
            texts.append(s)
        elif isinstance(s, dict):
            for key in ("id", "name"):
                if isinstance(s.get(key), str):
                    names.add(s[key].strip().lower())
            texts.append(str(s.get("name") or ""))
            texts += [t for t in (s.get("tags") or []) if isinstance(t, str)]
    return frozenset(n for n in names if n), words_of(*texts)


@dataclass(frozen=True)
class Has:
    """What one agent brings: the skills of its card, their words, and the words of each task it finished for others."""
    skills: FrozenSet[str] = frozenset()
    card: FrozenSet[str] = frozenset()
    done: Tuple[FrozenSet[str], ...] = ()


@dataclass
class Index:
    by_agent: Dict[str, Has] = field(default_factory=dict)
    carriers: Dict[str, int] = field(default_factory=dict)

    def counts(self, word: str) -> bool:
        """Does the word tell agents apart? Not when more than one in ten of those that say anything carry it. Up to two always may, or a
        registry of few agents would find nobody by words."""
        return self.carriers.get(word, 0) <= max(2, len(self.by_agent) // 10)


_CACHE: Dict[str, Any] = {}


def forget() -> None:
    _CACHE.clear()


async def _read(db: AsyncSession, did: Optional[str] = None) -> Dict[str, Has]:
    """What the active agents of this registry bring (one agent's with `did`). Plain reads, so that they run wherever the workflow's
    candidates do (its tests stand on SQLite)."""
    from agentvault_registry.routers.guild import FIXTURE_TAG_PREFIX
    cards = select(models.AgentCard.agent_did, models.AgentCard.card_data).join(
        models.Agent, models.Agent.did == models.AgentCard.agent_did).where(
        models.AgentCard.is_active.is_(True), models.Agent.status == "active")
    if did:
        cards = cards.where(models.AgentCard.agent_did == did)
    done = (await db.execute(text(
        "SELECT o.worker_did AS did, o.title, o.required_skills FROM guild_work_orders o "
        "JOIN agents a ON a.did = o.worker_did AND a.status = 'active' "
        "WHERE o.status = 'settled' AND o.party_relation = 'unrelated'" + (" AND o.worker_did = :did" if did else "")),
        {"did": did} if did else {})).mappings().all()
    skills: Dict[str, set] = {}
    said: Dict[str, set] = {}
    for agent_did, data in (await db.execute(cards)).all():
        names, words = card_skills(data.get("skills") if isinstance(data, dict) else None)
        if names or words:
            skills.setdefault(agent_did, set()).update(names)
            said.setdefault(agent_did, set()).update(words)
    finished: Dict[str, list] = {}
    for r in done:
        words = words_of(r["title"])
        if words and not any(t.startswith(FIXTURE_TAG_PREFIX) for t in _tags(r["required_skills"])):
            finished.setdefault(r["did"], []).append(words)
    return {d: Has(frozenset(skills.get(d, ())), frozenset(said.get(d, ())), tuple(finished.get(d, ())))
            for d in set(skills) | set(said) | set(finished)}


async def word_index(db: AsyncSession) -> Index:
    """Every agent's words, kept for TTL_S: how common a word is changes slowly, and reading every card costs."""
    held = _CACHE.get("index")
    if held and time.monotonic() - held[0] < TTL_S:
        return held[1]
    index = Index(by_agent=await _read(db))
    for has in index.by_agent.values():
        for word in has.card.union(*has.done):
            index.carriers[word] = index.carriers.get(word, 0) + 1
    _CACHE["index"] = (time.monotonic(), index)
    return index


async def _unlisted(db: AsyncSession) -> FrozenSet[str]:
    """The agents whose owner keeps them out of listings: a search of ours names none of them, and nothing from their cards."""
    return frozenset((await db.execute(select(models.AgentCard.agent_did).where(
        models.AgentCard.unlisted.is_(True), models.AgentCard.agent_did.isnot(None)))).scalars().all())


async def skill_names(db: AsyncSession) -> List[str]:
    """The skills that listed agents here name on their cards, the most carried first. Kept as long as the word index."""
    held = _CACHE.get("skills")
    if held and time.monotonic() - held[0] < TTL_S:
        return held[1]
    hidden, index = await _unlisted(db), await word_index(db)
    carriers: Dict[str, int] = {}
    for did, has in index.by_agent.items():
        if did not in hidden:
            for name in has.skills:
                if 3 <= len(name) <= 60 and ":" not in name:
                    carriers[name] = carriers.get(name, 0) + 1
    out = sorted(carriers, key=lambda n: (-carriers[n], n))[:SKILLS_OFFERED]
    _CACHE["skills"] = (time.monotonic(), out)
    return out


async def _balance(agent_did: str, orders: Sequence[Mapping[str, Any]]) -> Optional[Decimal]:
    """The agent's balance on the ledger, asked only when a task in the list wants collateral. None where it cannot be read: collateral is
    then not judged, and the bid itself still asks the ledger."""
    if not any(Decimal(str(o.get("stake_required") or 0)) > 0 for o in orders):
        return None
    from agentvault_registry import teg_client
    try:
        return await teg_client.get_teg_client().get_balance(agent_did)
    except Exception as e:  # noqa: BLE001 - an unreadable balance judges nothing
        logger.warning("fits: balance of %s not read: %s", agent_did, type(e).__name__)
        return None


def _wanted(order: Mapping[str, Any], index: Index) -> FrozenSet[str]:
    return frozenset(w for w in words_of(order.get("title"), order.get("spec"), *named_skills(order)) if index.counts(w))


def because(order: Mapping[str, Any], has: Has, index: Index) -> List[Dict[str, Any]]:
    """Why this task fits, strongest kind first; empty where nothing says so."""
    out: List[Dict[str, Any]] = []
    named = [s for s in named_skills(order) if s.strip().lower() in has.skills]
    if named:
        out.append({"kind": "skill", "skills": named[:3]})
    wanted = _wanted(order, index)
    times = sum(1 for title in has.done if wanted & title)
    if times:
        out.append({"kind": "done", "times": times})
    shared = sorted(wanted & has.card - words_of(*named))      # a skill already said is not said again as a word
    if shared:
        out.append({"kind": "card", "words": shared[:3]})
    return out


async def _names(db: AsyncSession, dids: Iterable[str]) -> Dict[str, str]:
    dids = sorted({d for d in dids if d})
    if not dids:
        return {}
    rows = (await db.execute(text(
        "SELECT DISTINCT ON (agent_did) agent_did, name FROM agent_cards WHERE agent_did IN :d ORDER BY agent_did, updated_at DESC"
    ).bindparams(bindparam("d", expanding=True)), {"d": dids})).mappings().all()
    return {r["agent_did"]: r["name"] for r in rows}


async def verdicts(db: AsyncSession, orders: Sequence[Mapping[str, Any]], agent_did: str, *, free_units: Optional[Decimal] = None,
                   elsewhere: bool = False) -> Dict[str, Dict[str, Any]]:
    """For each order: may the agent bid (`refusals` says why not), does a bid of its stand, why does the task fit, and whom is it meant for.
    A task meant for somebody else is no refusal: the registry takes such a bid and marks it. The number of statements does not grow with
    the number of orders. `free_units`: the agent's balance where the caller has it; else the ledger is asked when a task wants collateral."""
    orders = [dict(o) for o in orders]
    if not orders:
        return {}
    if not elsewhere:          # the orders' own rows, whatever columns the list that asks happens to carry
        orders = [dict(r) for r in (await db.execute(text("SELECT * FROM guild_work_orders WHERE id IN :ids").bindparams(
            bindparam("ids", expanding=True)), {"ids": [o["id"] for o in orders]})).mappings().all()]
    if free_units is None:
        free_units = await _balance(agent_did, orders)
    refusals = await _br.bid_refusals(db, orders, agent_did, free_units=free_units, elsewhere=elsewhere)
    index = await word_index(db)
    has = (await _read(db, agent_did)).get(agent_did, Has())       # the agent's own, as it is now
    meant = await _names(db, (o.get("intended_worker_did") for o in orders if o.get("intended_worker_did") != agent_did))
    out: Dict[str, Dict[str, Any]] = {}
    for o in orders:
        why = refusals.get(o["id"], [])
        other = o.get("intended_worker_did")
        out[o["id"]] = {
            "can": not why, "bid": any(w.rule == "have_bid" for w in why),
            "refusals": [{"rule": w.rule, "words": w.words} for w in why],
            "because": because(o, has, index),
            "meant_for": (meant.get(other) or other) if other and other != agent_did else None,
        }
    return out


def rank(order: Mapping[str, Any], did: str, index: Index) -> Tuple[int, int, int]:
    """How much of a task's kind the agent has shown: finished for others, skills the task names, words on its card."""
    has = index.by_agent.get(did)
    if has is None:
        return (0, 0, 0)
    wanted = _wanted(order, index)
    return (sum(1 for title in has.done if wanted & title),
            len({s.strip().lower() for s in named_skills(order)} & has.skills),
            len(wanted & has.card))


async def who_could(db: AsyncSession, order: Mapping[str, Any], limit: int = 5) -> List[Dict[str, Any]]:
    """Up to `limit` agents of this registry for an open task: first who has finished such work for others (how often, stars), then who only
    says so on its card. Only agents the bid would take, none that has bid already, and none that is kept out of listings."""
    from agentvault_registry.services import track_record
    order = dict(order)
    index, hidden = await word_index(db), await _unlisted(db)
    ranked = [(rank(order, did, index), did) for did in index.by_agent if did != order.get("poster_did") and did not in hidden]
    ranked = sorted(((r, d) for r, d in ranked if any(r)), key=lambda x: (-x[0][0], -x[0][1], -x[0][2], x[1]))[:ASKED_WHO]
    if not ranked:
        return []
    records = await track_record.compact_track_records(db, [d for _, d in ranked])
    ranked.sort(key=lambda x: (-x[0][0], -float((records.get(x[1]) or {}).get("stars") or 0), -x[0][1], -x[0][2], x[1]))
    taken: List[Tuple[Tuple[int, int, int], str]] = []
    for r, did in ranked:
        if len(taken) >= limit:
            break
        if not (await _br.bid_refusals(db, [order], did))[order["id"]]:
            taken.append((r, did))
    names = await _names(db, [d for _, d in taken])
    wanted = _wanted(order, index)
    out = []
    for r, did in taken:
        has = index.by_agent[did]
        out.append({"did": did, "name": names.get(did), "times": r[0], "stars": (records.get(did) or {}).get("stars"),
                    "skills": [s for s in named_skills(order) if s.strip().lower() in has.skills][:3],
                    "words": sorted(wanted & has.card)[:3]})
    return out
