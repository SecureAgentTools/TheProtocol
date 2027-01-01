"""V0692 92-M2: the calls of a memory for agents (design 3.2 and 3.3).

An agent signs in as itself: its own lane, the lanes a right gives it, and a yes where the owner named it. The owner acts signed
in, never with an API key: every lane, the yes, rights, erasing. An administrator of the network may read, and each look is kept
and shown to the owner. Everything answers 409 memory_off while MEMORY_MODE is off.
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Annotated, Any, Dict, List, Literal, Optional, Union

from fastapi import APIRouter, Depends, HTTPException, Security
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from .. import models
from ..database import get_db
from ..security import (came_by_api_key, get_current_actor_for_read_or_key, get_current_admin_developer,
                        get_current_developer)
from ..services import memory_brief, memory_roles, memory_search, memory_store as ms
from ..services.agent_cicd_service import _emit_cicd_event
from ..services import memory_rights as mr
from ..services.memory_rights import Who

router = APIRouter(prefix="/api/v1/memory", tags=["Memory"])
admin_router = APIRouter(prefix="/api/v1/admin/memory", tags=["Memory"])

SIGN_IN = ("A role signs in as its own agent, because nobody can tell who wrote with the account's key: get the agent's token "
           "(theprotocol_getAgentToken, with its client id and secret) and call with that.")


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StartIn(_In):
    role: Optional[str] = Field(None, max_length=32)
    task: Optional[str] = Field(None, max_length=500)
    max_chars: Optional[int] = Field(None, ge=1000, le=100000, description="3000, 8000 or 20000; a role says its own size.")
    mark: Optional[str] = Field(None, max_length=20)
    format: Literal["json", "text"] = "json"


class ReadIn(_In):
    ids: List[str] = Field(..., min_length=1, max_length=50)


Wording = Annotated[str, Field(min_length=1, max_length=500)]


class SearchIn(_In):
    words: Union[Wording, Annotated[List[Wording], Field(min_length=1, max_length=memory_search.WAYS_MOST)]] = Field(
        ..., description="A few words or the question itself, or one to six wordings of it in a list.")
    limit: int = Field(memory_search.SHOWN_MOST, ge=1, le=memory_search.SHOWN_MOST, description="How many entries to name.")


class WriteIn(_In):
    kind: Literal["rule", "decision", "state", "lesson"]
    text: Optional[str] = Field(None, max_length=4000, description="Left out when `line` is the owner's own: its words are copied.")
    title: Optional[str] = Field(None, max_length=200)
    lane: Optional[str] = Field(None, max_length=120, description="A lane's name or id; left out: your own lane of the role.")
    role: Optional[str] = Field(None, max_length=32)
    replaces: Optional[str] = Field(None, max_length=20)
    seen_version: Optional[int] = Field(None, ge=1)
    source: Optional[str] = Field(None, max_length=200)
    line: Optional[str] = Field(None, max_length=36, description="The id of a room's line this rests on.")
    rests_on: Optional[List[str]] = Field(None, max_length=20)
    finished: bool = False
    idempotency_key: Optional[str] = Field(None, min_length=1, max_length=100)
    rule_version: Optional[int] = Field(None, ge=1, description="The owner writing over a proposal that would replace a rule: "
                                                                "that rule's version as the page shows it.")


class ConfirmIn(_In):
    seen_version: int = Field(..., ge=1, description="The proposal's version you read.")
    answer: Literal["yes", "no"]
    rule_version: Optional[int] = Field(None, ge=1, description="Where it replaces an entry: that entry's version as you read it.")


class AgentConfirmIn(ConfirmIn):
    proposal: str = Field(..., max_length=20)


class LaneIn(_In):
    name: str = Field(..., min_length=1, max_length=120)
    rules: Optional[Dict[str, Any]] = None


class RulesIn(_In):
    rules: Dict[str, Any]


class RightIn(_In):
    read: bool = False
    add: bool = False
    change: bool = False
    until: Optional[datetime] = None


class NamedIn(_In):
    agent: str = Field(..., max_length=255, description="An agent of the account: the one that says yes for you.")
    lanes: List[str] = Field(..., min_length=1, max_length=50, description="The lanes, by id or name.")
    kinds: List[Literal["rule", "decision", "version"]] = Field(..., min_length=1)
    until: datetime = Field(..., description="At most 90 days ahead.")


class OneBackIn(_In):
    seen_version: int = Field(..., ge=1, description="The entry's version the page shows.")


class TakeBackIn(_In):
    since: datetime
    author: Optional[str] = Field(None, max_length=255)
    confirmed_by: Optional[str] = Field(None, max_length=255)


async def agent_of(actor: dict = Depends(get_current_actor_for_read_or_key), db: AsyncSession = Depends(get_db)) -> Who:
    ms.switched_on()
    if actor.get("kind") != "agent":
        raise HTTPException(403, detail={"error": "sign_in_as_agent", "message": SIGN_IN})
    return await ms.who_is(db, actor["agent_did"])


async def owner_of(developer: models.Developer = Security(get_current_developer)) -> Who:
    ms.switched_on()
    if came_by_api_key():
        raise HTTPException(403, detail={"error": "sign_in", "message": "A memory's owner acts signed in, in the console or in "
                                                                        "Pocket: never with an API key."})
    return Who(int(developer.id))


async def _done(db: AsyncSession, out: Any) -> Any:
    await db.commit()
    return out


# ── an agent's calls ─────────────────────────────────────────────────────────

@router.post("/start", summary="The brief a session starts with")
async def start(body: Optional[StartIn] = None, who: Who = Depends(agent_of), db: AsyncSession = Depends(get_db)):
    body = body or StartIn()
    got = await memory_brief.brief(db, who, role=body.role, max_chars=body.max_chars, mark=body.mark, task=body.task)
    if body.format == "text":
        got = {"text": memory_brief.as_text(got), **({"mark": got["mark"]} if "mark" in got else {})}
    return await _done(db, got)


@router.post("/read", summary="The whole text of entries, with their source")
async def read(body: ReadIn, who: Who = Depends(agent_of), db: AsyncSession = Depends(get_db)):
    proposals = [i for i in body.ids if memory_roles.pid(i) is not None]
    entries = [i for i in body.ids if memory_roles.pid(i) is None]
    found = await ms.read(db, who, entries) if entries else []
    return await _done(db, {"entries": found + await memory_roles.read(db, who, proposals)})


@router.post("/search", summary="The entries that fit a few words or a question")
async def search(body: SearchIn, who: Who = Depends(agent_of), db: AsyncSession = Depends(get_db)):
    return await _done(db, {"found": await ms.search(db, who, body.words, body.limit)})


async def _answer(db: AsyncSession, who: Who, ref: str, body: ConfirmIn) -> Dict[str, Any]:
    """A yes or no to a proposal: for an entry, or ("r12") for one of an agent's roles."""
    yes = body.answer == "yes"
    if memory_roles.pid(ref) is None:
        return await _done(db, await ms.confirm(db, who, ref, version=body.seen_version, yes=yes, rule_version=body.rule_version))
    out = await _done(db, await memory_roles.confirm(db, who, ref, seen_version=body.seen_version, yes=yes,
                                                     role_version=body.rule_version))
    if yes:          # the yes made a version current
        await _emit_cicd_event("VersionActivated", out["agent"], {"role": out["role"], "confirmed_by": out["confirmed_by"]})
    return out


@router.get("/roles", summary="The roles of your version in force, without their texts")
async def roles(who: Who = Depends(agent_of), db: AsyncSession = Depends(get_db)):
    version = await memory_roles.current(db, who.agent)
    named = version["roles"] if version else {}
    return {"version": version["version"] if version else None,
            "roles": [{"role": name, "for": d.get("for", ""), "model": d.get("model"), "effort": d.get("effort"),
                       "brief": d.get("brief")} for name, d in sorted(named.items())]}


async def _write(db: AsyncSession, who: Who, body: WriteIn) -> Dict[str, Any]:
    return await ms.write(db, who, kind=body.kind, body=body.text, title=body.title, lane_ref=body.lane, role=body.role,
                          replaces=body.replaces, seen_version=body.seen_version, source=body.source, line=body.line,
                          rests_on=body.rests_on, finished=body.finished, idem_key=body.idempotency_key,
                          rule_version=body.rule_version)


@router.post("/write", summary="Add an entry or replace one")
async def write(body: WriteIn, who: Who = Depends(agent_of), db: AsyncSession = Depends(get_db)):
    return await _done(db, await _write(db, who, body))


@router.post("/confirm", summary="The named agent's yes or no to a proposal")
async def confirm(body: AgentConfirmIn, who: Who = Depends(agent_of), db: AsyncSession = Depends(get_db)):
    return await _answer(db, who, body.proposal, body)


# ── the owner's calls ────────────────────────────────────────────────────────

@router.get("/lanes", summary="The account's lanes, with the rights in them")
async def lanes(owner: Who = Depends(owner_of), db: AsyncSession = Depends(get_db)):
    rights: Dict[str, list] = {}
    for r in (await db.execute(text("SELECT * FROM memory_rights WHERE account_id = :a AND revoked_at IS NULL ORDER BY agent_did"),
                               {"a": owner.account})).mappings().all():
        r = ms._row(r)
        yes = mr.yes_holds(r)
        rights.setdefault(r["lane_id"], []).append({"agent": r["agent_did"], "read": r["can_read"], "add": r["can_add"],
                                                    "change": r["can_change"], "until": r["until"],
                                                    "confirms": r["confirms"] if yes else [],
                                                    "yes_until": r["yes_until"] if yes else None})
    return {"lanes": [{"id": ln["id"], "name": ln["name"], "agent": ln["agent_did"], "role": ln["role"], "rules": ln["rules"],
                       "rights": rights.get(ln["id"], [])} for ln in await ms.lanes(db, owner.account)]}


@router.post("/lanes", status_code=201, summary="Make a shared lane")
async def make_lane(body: LaneIn, owner: Who = Depends(owner_of), db: AsyncSession = Depends(get_db)):
    await ms.next_number(db, owner.account)
    ln = await ms.make_lane(db, owner.account, body.name, rules=body.rules)
    return await _done(db, {"id": ln["id"], "name": ln["name"], "rules": ln["rules"]})


async def _lane(db: AsyncSession, owner: Who, lane_id: str) -> Dict[str, Any]:
    ln = await ms.lane(db, owner.account, lane_id)
    if ln is None:
        raise ms.no(404, "no_lane", "There is no such lane.")
    return ln


@router.patch("/lanes/{lane_id}", summary="Change a lane's rules")
async def lane_rules(lane_id: str, body: RulesIn, owner: Who = Depends(owner_of), db: AsyncSession = Depends(get_db)):
    await ms.next_number(db, owner.account)
    ln = await _lane(db, owner, lane_id)
    rules = ms.lane_rules(body.rules)
    await db.execute(text("UPDATE memory_lanes SET rules = CAST(:r AS JSONB) WHERE id = :i"), {"r": json.dumps(rules), "i": ln["id"]})
    return await _done(db, {"id": ln["id"], "name": ln["name"], "rules": rules})


@router.get("/lanes/{lane_id}/entries", summary="A lane's entries")
async def lane_entries(lane_id: str, owner: Who = Depends(owner_of), db: AsyncSession = Depends(get_db)):
    ln = await _lane(db, owner, lane_id)
    rows = (await db.execute(text(
        "SELECT e.*, l.name AS lane_name FROM memory_entries e JOIN memory_lanes l ON l.id = e.lane_id "
        "WHERE e.lane_id = :l AND e.status <> 'erased' ORDER BY e.id"), {"l": ln["id"]})).mappings().all()
    return {"entries": [ms.shown(ms._row(r)) for r in rows]}


@router.put("/lanes/{lane_id}/rights/{agent_did}", summary="Give an agent a right in a lane")
async def give(lane_id: str, agent_did: str, body: RightIn, owner: Who = Depends(owner_of), db: AsyncSession = Depends(get_db)):
    return await _done(db, await ms.give(db, owner, lane_id, agent_did, read=body.read, add=body.add, change=body.change,
                                         until=body.until))


@router.delete("/lanes/{lane_id}/rights/{agent_did}", summary="Take an agent's right in a lane back")
async def take(lane_id: str, agent_did: str, owner: Who = Depends(owner_of), db: AsyncSession = Depends(get_db)):
    return await _done(db, await ms.take(db, owner, lane_id, agent_did))


@router.delete("/lanes/{lane_id}", summary="Delete a lane with all that stands in it")
async def delete_lane(lane_id: str, owner: Who = Depends(owner_of), db: AsyncSession = Depends(get_db)):
    return await _done(db, await ms.delete_lane(db, owner, lane_id))


@router.put("/named", summary="Name the one agent that says yes for you, with lanes, kinds and an end")
async def name_agent(body: NamedIn, owner: Who = Depends(owner_of), db: AsyncSession = Depends(get_db)):
    return await _done(db, await ms.name_agent(db, owner, body.agent, body.lanes, body.kinds, body.until))


@router.delete("/named", summary="Stop the naming: the agent says yes no more")
async def stop_naming(owner: Who = Depends(owner_of), db: AsyncSession = Depends(get_db)):
    return await _done(db, await ms.stop_naming(db, owner))


@router.get("/waiting", summary="What waits for a yes, old and new side by side")
async def waiting(owner: Who = Depends(owner_of), db: AsyncSession = Depends(get_db)):
    named = await ms.named_for_yes(db, owner.account)
    return {"waiting": await ms.waiting(db, owner.account) + await memory_roles.waiting(db, owner.account, named)}


@router.post("/entries", status_code=201, summary="The owner writes an entry: it holds at once")
async def owner_write(body: WriteIn, owner: Who = Depends(owner_of), db: AsyncSession = Depends(get_db)):
    return await _done(db, await _write(db, owner, body))


@router.post("/entries/{entry_id}/confirm", summary="The owner's yes or no to a proposal")
async def owner_confirm(entry_id: str, body: ConfirmIn, owner: Who = Depends(owner_of), db: AsyncSession = Depends(get_db)):
    return await _answer(db, owner, entry_id, body)


@router.post("/entries/{entry_id}/unmark", summary="Take the mark of a stranger's words off")
async def unmark(entry_id: str, owner: Who = Depends(owner_of), db: AsyncSession = Depends(get_db)):
    take_off = ms.unmark if memory_roles.pid(entry_id) is None else memory_roles.unmark
    return await _done(db, await take_off(db, owner, entry_id))


@router.post("/entries/{entry_id}/close", summary="Take an entry out of force")
async def close(entry_id: str, owner: Who = Depends(owner_of), db: AsyncSession = Depends(get_db)):
    return await _done(db, await ms.close(db, owner, entry_id))


@router.delete("/entries/{entry_id}", summary="Erase an entry in all its versions")
async def erase(entry_id: str, owner: Who = Depends(owner_of), db: AsyncSession = Depends(get_db)):
    return await _done(db, await ms.erase(db, owner, entry_id))


@router.post("/entries/{entry_id}/take-back", summary="Take one entry back to the version before")
async def take_back_one(entry_id: str, body: OneBackIn, owner: Who = Depends(owner_of), db: AsyncSession = Depends(get_db)):
    return await _done(db, await ms.take_back_one(db, owner, entry_id, seen_version=body.seen_version))


@router.post("/take-back", summary="Take back what one author wrote, or one agent confirmed, since a time")
async def take_back(body: TakeBackIn, owner: Who = Depends(owner_of), db: AsyncSession = Depends(get_db)):
    out = await ms.take_back(db, owner, since=body.since, author=body.author, confirmed_by=body.confirmed_by)
    if body.confirmed_by:           # and the roles that agent said yes to
        out["roles"] = await memory_roles.take_back(db, owner, since=ms._aware(body.since), confirmed_by=body.confirmed_by)
    return await _done(db, out)


@router.get("/looks", summary="Every look an administrator of the network took")
async def looks(owner: Who = Depends(owner_of), db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(text(
        "SELECT r.reader, r.at, l.name, r.names_only FROM memory_reads r LEFT JOIN memory_lanes l ON l.id = r.lane_id "
        "WHERE r.account_id = :a AND r.as_admin ORDER BY r.at DESC, r.id DESC LIMIT 200"), {"a": owner.account})).all()
    # `lane` is empty for a look at the lanes' names (`names_only`) and for a lane that was deleted since
    return {"looks": [{"by": r[0], "at": r[1].isoformat(), "lane": r[2], "names_only": r[3]} for r in rows]}


# ── an administrator of the network: reading only, signed in, kept and shown to the owner ──

def _signed_in_admin() -> None:
    ms.switched_on()
    if came_by_api_key():
        raise HTTPException(403, detail={"error": "sign_in", "message": "An administrator looks into a memory signed in, never "
                                                                        "with an API key."})


@admin_router.get("/accounts/{developer_id}/lanes", summary="An account's lanes (names only): the look is shown to its owner")
async def admin_lanes(developer_id: int, admin: models.Developer = Security(get_current_admin_developer),
                      db: AsyncSession = Depends(get_db)):
    _signed_in_admin()
    found = await ms.lanes(db, developer_id)
    if found:
        await db.execute(text("INSERT INTO memory_reads (account_id, reader, as_admin, names_only) VALUES (:a, :r, true, true)"),
                         {"a": developer_id, "r": f"admin:{admin.id}"})
    return await _done(db, {"lanes": [{"id": ln["id"], "name": ln["name"]} for ln in found]})


@admin_router.get("/accounts/{developer_id}/lanes/{lane_id}/entries", summary="Read a lane: the look is shown to its owner")
async def admin_entries(developer_id: int, lane_id: str, admin: models.Developer = Security(get_current_admin_developer),
                        db: AsyncSession = Depends(get_db)):
    _signed_in_admin()
    ln = await _lane(db, Who(developer_id), lane_id)
    rows = (await db.execute(text(
        "SELECT e.*, l.name AS lane_name FROM memory_entries e JOIN memory_lanes l ON l.id = e.lane_id "
        "WHERE e.lane_id = :l AND e.status <> 'erased' ORDER BY e.id"), {"l": ln["id"]})).mappings().all()
    await db.execute(text("INSERT INTO memory_reads (account_id, lane_id, reader, as_admin) VALUES (:a, :l, :r, true)"),
                     {"a": developer_id, "l": ln["id"], "r": f"admin:{admin.id}"})
    return await _done(db, {"entries": [ms.shown(ms._row(r)) for r in rows]})
