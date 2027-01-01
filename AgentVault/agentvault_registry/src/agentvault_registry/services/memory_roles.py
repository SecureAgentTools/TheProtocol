"""V0692 92-M5: the roles of an agent's version in force, and an agent's proposals for them (design 3.2 and 3.5).

A version with roles becomes current only by a person: the owner signed in, or the agent the owner named for versions, and that
one only for a change that asks for no more than before. An agent that saves a version with roles leaves one proposal for each
role that differs. At the yes the role goes into the version that is current then, so two proposals never undo each other.
Nothing here commits: the route does.
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List, Mapping, Optional, Sequence

from fastapi import HTTPException
from sqlalchemy import text

from . import agent_roles as ar, memory_marks, memory_rights as mr, memory_store as ms
from .memory_rights import Who


def _config(value: Any) -> Dict[str, Any]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return dict(value) if isinstance(value, Mapping) else {}


async def version_row(db: Any, did: str, version_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """The agent's current version, or the one named: {id, version, configuration}."""
    where = "id = :v" if version_id is not None else "is_current"
    row = (await db.execute(text(
        f"SELECT id, version, configuration FROM agent_versions WHERE agent_did = :d AND {where} ORDER BY created_at DESC LIMIT 1"),
        {"d": did, **({"v": str(version_id)} if version_id is not None else {})})).mappings().first()
    return None if row is None else {"id": str(row["id"]), "version": row["version"], "configuration": _config(row["configuration"])}


async def current(db: Any, did: str) -> Optional[Dict[str, Any]]:
    """The version in force with its roles, or None where it names none."""
    row = await version_row(db, did)
    roles = ar.usable(ar.roles_of(row["configuration"])) if row else {}
    return {"id": row["id"], "version": row["version"], "roles": roles} if roles else None


async def current_of_account(db: Any, account: int) -> Dict[str, Dict[str, Dict[str, Any]]]:
    """{DID: roles} of every active agent of the account whose version in force names roles."""
    rows = (await db.execute(text(
        "SELECT v.agent_did, v.configuration FROM agent_versions v JOIN agents a ON a.did = v.agent_did "
        "WHERE a.creator_developer_id = :a AND a.status = 'active' AND v.is_current"), {"a": account})).all()
    out = {}
    for did, configuration in rows:
        roles = ar.usable(ar.roles_of(_config(configuration)))
        if roles:
            out[did] = roles
    return out


async def _owner_of(db: Any, did: str) -> Optional[int]:
    return (await db.execute(text("SELECT creator_developer_id FROM agents WHERE did = :d AND status = 'active'"), {"d": did})).scalar()


async def open_lanes(db: Any, account: int, did: str, roles: Sequence[str]) -> None:
    """A lane of its own for each role that has none yet. The caller has taken the account's number. A full account keeps its
    lanes as they are: the role's first write says so."""
    have = {ln["role"] for ln in await ms.lanes(db, account) if ln["agent_did"] == did}
    for role in roles:
        if role not in have:
            try:
                await ms.make_lane(db, account, ms.own_name(did, role), agent_did=did, role=role)
            except HTTPException:
                pass


# ── a version becomes current ────────────────────────────────────────────────

async def before_current(db: Any, did: str, version_id: str, *, developer_id: int, by_agent: bool,
                         by_key: bool) -> Optional[Dict[str, Any]]:
    """Before a version is made current: refuses where its roles, or those it would take away, are not this caller's to change.
    Returns the version that is current now (its roles are compared after the change)."""
    target = await version_row(db, did, version_id)
    before = await version_row(db, did)
    if target is None:
        return before
    new, old = ar.roles_of(target["configuration"]), ar.roles_of(before["configuration"]) if before else None
    if not new and not old:
        return before
    if by_agent:
        raise HTTPException(403, detail={"error": "owners_yes", "message": "A version with roles becomes current by your owner's "
                                         "yes, never by the agent itself. What you changed waits in the owner's list."})
    if by_key:
        raise HTTPException(403, detail={"error": "sign_in", "message": "A version with roles is made current signed in, in the "
                                         "console or in Pocket: never with an API key."})
    owner = await _owner_of(db, did)
    if owner is None or int(owner) != int(developer_id):
        raise HTTPException(403, detail={"error": "owner_only", "message": "A version with roles is made current by the agent's "
                                         "owner."})
    if ms.offered() and new:
        try:
            roles = ar.check_roles(new)
        except ar.RoleError as e:
            raise HTTPException(422, detail={"error": "role", "message": str(e)})
        over = await ms.over_the_ceiling(db, int(owner), {did: roles})
        if over:
            raise ms.no(409, "over_the_ceiling", f"With this version {over} would be longer than its brief takes. Shorten the "
                                                 "role or a rule, enlarge its brief, or take a lane from it.")
    return before


async def now_current(db: Any, did: str, before: Optional[Mapping[str, Any]], version_id: str) -> None:
    """After a version became current: each role keeps the account's number of its last change (a running session hears that
    its role changed), and has its lane."""
    if not ms.offered():
        return
    row = await version_row(db, did, version_id)
    roles = ar.usable(ar.roles_of(row["configuration"])) if row else {}
    account = await _owner_of(db, did)
    if not roles or account is None:
        return
    number = await ms.next_number(db, int(account))
    was = ar.usable(ar.roles_of(before["configuration"])) if before else {}
    kept = _config(before["configuration"]).get("metadata", {}) if before else {}
    numbers = kept.get("role_numbers") if isinstance(kept, Mapping) else None
    numbers = numbers if isinstance(numbers, Mapping) else {}
    configuration = row["configuration"]
    configuration["metadata"] = {**_config(configuration.get("metadata")),
                                 "role_numbers": {r: numbers.get(r, 0) if was.get(r) == d else number for r, d in roles.items()}}
    await db.execute(text("UPDATE agent_versions SET configuration = :c WHERE id = :v"),
                     {"c": json.dumps(configuration), "v": row["id"]})
    await open_lanes(db, int(account), did, list(roles))


async def changed_since(db: Any, did: str, role: str, number: int) -> bool:
    """Whether this role changed after the account's number `number`."""
    row = await version_row(db, did)
    numbers = _config((row or {}).get("configuration", {}).get("metadata")).get("role_numbers") if row else None
    return bool(isinstance(numbers, Mapping) and int(numbers.get(role) or 0) > number)


def _next_version(version: str, taken: set) -> str:
    found = re.match(r"^(\d+)\.(\d+)\.(\d+)", version or "")
    major, minor, patch = (int(x) for x in found.groups()) if found else (0, 0, 0)
    while True:
        patch += 1
        candidate = f"{major}.{minor}.{patch}"
        if candidate not in taken:
            return candidate


async def apply(db: Any, did: str, changes: Mapping[str, Optional[Mapping[str, Any]]], *, by: str) -> str:
    """A new version from the one in force with these roles set (None takes one out), made current. Its id."""
    before = await version_row(db, did)
    configuration = dict(before["configuration"]) if before else {}
    artifacts = _config(configuration.get("artifacts"))
    roles = dict(ar.roles_of(configuration) or {})
    for name, definition in changes.items():
        if definition is None:
            roles.pop(name, None)
        else:
            roles[name] = dict(definition)
    if len(roles) > ar.ROLES_MOST:
        raise ms.no(409, "too_many_roles", f"An agent has at most {ar.ROLES_MOST} roles.")
    artifacts["roles"] = roles
    configuration["artifacts"] = artifacts
    configuration["metadata"] = {**_config(configuration.get("metadata")), "confirmed_by": by, "roles_changed": sorted(changes)}
    taken = {r[0] for r in (await db.execute(text("SELECT version FROM agent_versions WHERE agent_did = :d"), {"d": did})).all()}
    version_id = str(uuid.uuid4())
    await db.execute(text(
        "INSERT INTO agent_versions (id, agent_did, version, changelog, configuration, is_current, is_stable, deployment_count, "
        "rollback_count, published_at, created_at) VALUES (:i, :d, :v, :n, :c, false, true, 0, 0, now(), now())"),
        {"i": version_id, "d": did, "v": _next_version(before["version"] if before else "", taken),
         "n": f"roles {', '.join(sorted(changes))}: confirmed by {by}", "c": json.dumps(configuration)})
    await db.execute(text("UPDATE agent_versions SET is_current = (id = :i) WHERE agent_did = :d"), {"i": version_id, "d": did})
    await now_current(db, did, before, version_id)
    return version_id


# ── proposals ────────────────────────────────────────────────────────────────

_SELECT = "SELECT * FROM memory_role_proposals WHERE account_id = :a"


def _open(p: Mapping[str, Any]) -> bool:
    return p["status"] == "waits" and p["expires_at"] > ms.now()


def pid(ref: Any) -> Optional[int]:
    """A proposal's number from "r12", else None."""
    found = re.fullmatch(r"r([0-9]{1,18})", str(ref or "").strip().lower())
    return int(found.group(1)) if found else None


async def _proposal(db: Any, account: int, ref: Any, *, lock: bool = False) -> Optional[Dict[str, Any]]:
    number = pid(ref)
    if number is None:
        return None
    row = (await db.execute(text(f"{_SELECT} AND id = :i" + (" FOR UPDATE" if lock else "")),
                            {"a": account, "i": number})).mappings().first()
    return ms._row(row) if row else None


def shown(p: Mapping[str, Any], old: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    state = p["status"] if p["status"] != "waits" or _open(p) else "closed"
    return {"id": f"r{p['id']}", "kind": "version", "agent": p["agent_did"], "role": p["role"],
            "lane": ms.own_name(p["agent_did"], p["role"]), "title": f"role {p['role']}", "text": p["definition"].get("text"),
            "new": p["definition"], "old": {**old, "version": ar.digest(old)} if old is not None else None,
            "by": p["agent_did"], "version": 1, "marked": bool(p["marks"]), "marks": p["marks"] or [],
            "status": {"waits": "waits", "yes": "confirmed", "no": "refused", "closed": "closed"}[state],
            "confirmed_by": p["answered_by"] if p["status"] == "yes" else None, "until": p["expires_at"].isoformat()}


async def _in_force(db: Any, p: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    version = await current(db, p["agent_did"])
    return version["roles"].get(p["role"]) if version else None


async def propose(db: Any, did: str, version_id: str, roles: Mapping[str, Mapping[str, Any]]) -> List[str]:
    """After an agent saved a version with roles: one proposal for each role that differs from the one in force. An older one
    that still waits for the same role is closed. The ids."""
    account = await _owner_of(db, did)
    if account is None:
        return []
    account = int(account)
    number = await ms.next_number(db, account)
    version = await current(db, did)
    in_force = version["roles"] if version else {}
    made = []
    for name, definition in roles.items():
        if in_force.get(name) == definition:
            continue
        marks = await memory_marks.marks_for(db, Who(account, did), {"title": definition.get("for", ""),
                                                                     "text": definition["text"]})
        await db.execute(text("UPDATE memory_role_proposals SET status = 'closed', number = :n WHERE account_id = :a "
                              "AND agent_did = :d AND role = :r AND status = 'waits'"),
                         {"n": number, "a": account, "d": did, "r": name})
        kept = (await db.execute(text(
            "INSERT INTO memory_role_proposals (account_id, agent_did, role, definition, marks, version_id, expires_at, number) "
            "VALUES (:a, :d, :r, CAST(:f AS JSONB), CAST(:m AS JSONB), :v, :e, :n) RETURNING id"),
            {"a": account, "d": did, "r": name, "f": json.dumps(definition), "m": json.dumps(marks) if marks else None,
             "v": version_id, "e": ms.now() + timedelta(days=ms.PROPOSAL_DAYS), "n": number})).scalar_one()
        made.append(f"r{kept}")
    if made:
        await open_lanes(db, account, did, [r for r in roles if r in in_force])
    return made


async def _lane_and_grant(db: Any, who: Who, p: Mapping[str, Any]):
    """The lane of the role that would change (a named agent is named for lanes), and the caller's right in it."""
    ln = next((x for x in await ms.lanes(db, who.account) if x["agent_did"] == p["agent_did"] and x["role"] == p["role"]), None)
    grant = (await ms.grants(db, who.account, who.agent)).get(ln["id"]) if who.agent and ln else None
    return ln, grant


def _owners_reason(who: Who, p: Mapping[str, Any], old: Optional[Mapping[str, Any]]) -> Optional[str]:
    why = mr.stays_the_owners(who, author=p["agent_did"], marked=bool(p["marks"]), target=None)
    if why is None and not who.is_owner:
        more = ar.asks_more(old, p["definition"])
        why = f"it asks for more than before ({more})" if more else None
    return why


async def confirm(db: Any, who: Who, ref: Any, *, seen_version: int, yes: bool,
                  role_version: Optional[int] = None) -> Dict[str, Any]:
    """The owner's or the named agent's yes or no. `role_version`: the role in force as the page showed it (old.version);
    where it changed meanwhile nothing happens."""
    number = await ms.next_number(db, who.account)
    p = await _proposal(db, who.account, ref, lock=True)
    ln, grant = await _lane_and_grant(db, who, p) if p else (None, None)
    may = who.is_owner or bool(ln and mr.may_confirm(who, ln, grant, "version"))
    if p is None or not (may or p["agent_did"] == who.agent or (ln and mr.may(who, ln, grant, "read"))):
        raise ms.no(404, "no_entry", "There is no such proposal.")
    if not may:
        raise ms.no(403, "no_yes", "The yes is the owner's, or the agent's the owner named for this lane and for versions.")
    if not _open(p):
        raise ms.no(409, "not_waiting", "This proposal does not wait any more.")
    if await _owner_of(db, p["agent_did"]) != who.account:
        raise ms.no(409, "not_waiting", "The agent of this proposal is not this account's any more.")
    old = await _in_force(db, p)
    if seen_version != 1:
        raise ms.no(409, "changed_since", "The proposal changed since you read it.", entry=shown(p, old))
    why = _owners_reason(who, p, old)
    if why:
        raise ms.no(403, "owners", f"This stays the owner's: {why}.")
    confirmer = who.agent or "owner"
    if yes:
        if p["marks"]:
            raise ms.no(409, "marked", "It quotes a stranger: take the mark off first, beside the stranger's line.")
        if (role_version or 1) != ar.digest(old):             # 1 = the page showed no such role
            raise ms.no(409, "changed_since", "The role changed since the page showed it: read it again.", entry=shown(p, old))
        try:
            definition = ar.check_role(p["role"], p["definition"])
        except ar.RoleError as e:
            raise ms.no(422, "role", str(e))
        await apply(db, p["agent_did"], {p["role"]: definition}, by=confirmer)
        over = await ms.over_the_ceiling(db, who.account)
        if over:
            raise ms.no(409, "over_the_ceiling", f"With this role {over} would be longer than its brief takes. Shorten the role "
                                                 "or a rule, enlarge its brief, or take a lane from it.")
    await db.execute(text("UPDATE memory_role_proposals SET status = :s, answered_by = :b, answered_at = now(), "
                          "previous = CAST(:p AS JSONB), number = :n WHERE id = :i"),
                     {"s": "yes" if yes else "no", "b": confirmer, "p": json.dumps(old) if yes and old is not None else None,
                      "n": number, "i": p["id"]})
    return shown(await _proposal(db, who.account, f"r{p['id']}"), old)


async def unmark(db: Any, owner: Who, ref: Any) -> Dict[str, Any]:
    number = await ms.next_number(db, owner.account)
    p = await _proposal(db, owner.account, ref, lock=True)
    if p is None:
        raise ms.no(404, "no_entry", "There is no such proposal.")
    await db.execute(text("UPDATE memory_role_proposals SET marks = NULL, number = :n WHERE id = :i"),
                     {"n": number, "i": p["id"]})
    p = await _proposal(db, owner.account, ref)
    return shown(p, await _in_force(db, p))


async def read(db: Any, who: Who, refs: Sequence[Any]) -> List[Dict[str, Any]]:
    """A proposal with the role in force beside it, for the owner, the agent it is from and the one that may answer it."""
    out = []
    for ref in refs:
        p = await _proposal(db, who.account, ref)
        ln, grant = await _lane_and_grant(db, who, p) if p else (None, None)
        if p is None or not (who.is_owner or p["agent_did"] == who.agent or (ln and mr.may_confirm(who, ln, grant, "version"))):
            out.append({"id": str(ref)[:20], "gone": True})
            continue
        out.append(shown(p, await _in_force(db, p)))
    return out


async def _waiting_rows(db: Any, account: int) -> List[Dict[str, Any]]:
    return [ms._row(r) for r in (await db.execute(text(
        "SELECT p.* FROM memory_role_proposals p JOIN agents a ON a.did = p.agent_did AND a.creator_developer_id = p.account_id "
        "AND a.status = 'active' WHERE p.account_id = :a AND p.status = 'waits' AND p.expires_at > now() ORDER BY p.created_at, p.id"),
        {"a": account})).mappings().all()]


async def waiting(db: Any, account: int, named: Optional[str]) -> List[Dict[str, Any]]:
    """One line for each role that would change, old and new side by side. `only_you`: an agent is named for the yes (`named`)
    and may not answer this one."""
    out = []
    for p in await _waiting_rows(db, account):
        old = await _in_force(db, p)
        only_you = False
        if named:
            agent = Who(account, named)
            ln, grant = await _lane_and_grant(db, agent, p)
            only_you = not (ln and mr.may_confirm(agent, ln, grant, "version")) or _owners_reason(agent, p, old) is not None
        out.append({**shown(p, old), "only_you": only_you})
    return out


async def count_for(db: Any, who: Who) -> int:
    """How many waiting role proposals this agent is told of in its brief: its own, and those it may answer."""
    number = 0
    for p in await _waiting_rows(db, who.account):
        if p["agent_did"] == who.agent:
            number += 1
            continue
        ln, grant = await _lane_and_grant(db, who, p)
        number += bool(ln and mr.may_confirm(who, ln, grant, "version"))
    return number


async def take_back(db: Any, owner: Who, *, since: datetime, confirmed_by: str) -> List[str]:
    """The roles a named agent said yes to since a time go back to what they were before its first yes, unless somebody
    changed one later. The lanes of the roles that went back."""
    await ms.next_number(db, owner.account)
    rows = [ms._row(r) for r in (await db.execute(text(
        f"{_SELECT} AND status = 'yes' AND answered_by = :x AND answered_at >= :s ORDER BY answered_at, id FOR UPDATE"),
        {"a": owner.account, "x": confirmed_by, "s": since})).mappings().all()]
    first: Dict[tuple, Mapping[str, Any]] = {}
    last: Dict[tuple, Mapping[str, Any]] = {}
    for p in rows:
        first.setdefault((p["agent_did"], p["role"]), p)
        last[(p["agent_did"], p["role"])] = p
    changes: Dict[str, Dict[str, Any]] = {}
    for key, p in last.items():
        did, role = key
        if await _owner_of(db, did) == owner.account and await _in_force(db, p) == p["definition"]:
            changes.setdefault(did, {})[role] = first[key]["previous"]
    for did, roles in changes.items():
        await apply(db, did, roles, by="owner")
    if rows:
        await db.execute(text("UPDATE memory_role_proposals SET status = 'closed' WHERE account_id = :a AND status = 'yes' "
                              "AND answered_by = :x AND answered_at >= :s"), {"a": owner.account, "x": confirmed_by, "s": since})
    return sorted(ms.own_name(did, role) for did, roles in changes.items() for role in roles)
