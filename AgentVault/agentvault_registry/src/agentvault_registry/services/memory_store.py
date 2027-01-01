"""V0692 92-M2: the lanes, the entries, the writes, the yes and the rights of a memory (design 3.1 to 3.3, 3.6, 3.7).

Every change takes the account's counter first (next_number): the row's lock is held until the commit, so the changes of one
account happen one after the other, their numbers become visible in order and a reader that asks "since n" misses none.
Nothing here commits: the route does. services/memory_rights decides who may, services/memory_marks what quotes a stranger.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from fastapi import HTTPException
from sqlalchemy import bindparam, text

from . import agent_roles as ar, memory_marks, memory_rights as mr, memory_search, memory_text as mt
from .memory_rights import Who

PROPOSAL_DAYS = 7
BODY_MOST, TITLE_MOST, TITLE_FROM_BODY = 4000, 200, 80
RULE_CEILING = ar.SIZES[max(ar.SIZES)][0]      # role and rules of the largest brief (design 3.3); a role brings its own
MAIN = "main"                           # the role of an agent that names none
ROLES_MOST, ROLE_RE, LANE_RE = ar.ROLES_MOST, ar.ROLE_RE, ar.LANE_RE
_WORD = {"waits": "waits", "force": "in force", "closed": "closed", "erased": "erased"}


def offered() -> bool:
    return os.getenv("MEMORY_MODE", "off").strip().lower() == "on"


def switched_on() -> None:
    if not offered():
        raise HTTPException(409, detail={"error": "memory_off", "message": "A memory is not offered on this registry (MEMORY_MODE)."})


def _number(value: Optional[str], default: int) -> int:
    try:
        return max(0, int(str(value or "").strip() or default))
    except ValueError:
        return default


def max_lanes() -> int:
    return _number(os.getenv("MEMORY_MAX_LANES", "20"), 20)


def max_entries() -> int:
    return _number(os.getenv("MEMORY_MAX_ENTRIES", "2000"), 2000)


def writes_per_day() -> int:
    return _number(os.getenv("MEMORY_WRITES_PER_DAY", "200"), 200)


def states_per_agent() -> int:
    return _number(os.getenv("MEMORY_STATES_PER_AGENT", "1000"), 1000)


def no(status: int, code: str, message: str, **more: Any) -> HTTPException:
    return HTTPException(status, detail={"error": code, "message": message, **more})


def now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def eid(value: Any) -> int:
    """An entry's number from "e204" or 204."""
    s = str(value or "").strip().lower()
    s = s[1:] if s.startswith("e") else s
    if not re.fullmatch(r"[0-9]{1,18}", s):
        raise no(422, "no_entry", f"{value!r} is not the id of an entry.")
    return int(s)


async def next_number(db: Any, account: int) -> int:
    return (await db.execute(text(
        "INSERT INTO memory_counters (account_id, n) VALUES (:a, 1) "
        "ON CONFLICT (account_id) DO UPDATE SET n = memory_counters.n + 1 RETURNING n"), {"a": account})).scalar_one()


async def who_is(db: Any, did: str) -> Who:
    """The agent with the account it belongs to today."""
    account = (await db.execute(text("SELECT creator_developer_id FROM agents WHERE did = :d AND status = 'active'"), {"d": did})).scalar()
    if account is None:
        raise no(403, "no_account", "Only an active agent of an account has a memory.")
    return Who(int(account), did)


def _row(found: Mapping[str, Any]) -> Dict[str, Any]:
    """A row of a plain statement, its JSON columns decoded."""
    out = dict(found)
    for name in ("rules", "confirms", "rests_on", "marks"):
        if isinstance(out.get(name), str):
            out[name] = json.loads(out[name])
    return out


# ── lanes and rights ─────────────────────────────────────────────────────────

async def lane(db: Any, account: int, ref: str) -> Optional[Dict[str, Any]]:
    """A lane of the account by its id or its name."""
    row = (await db.execute(text("SELECT * FROM memory_lanes WHERE account_id = :a AND (id = :r OR name = :r) "
                                 "ORDER BY (id = :r) DESC LIMIT 1"), {"a": account, "r": ref})).mappings().first()
    return _row(row) if row else None


async def lanes(db: Any, account: int) -> List[Dict[str, Any]]:
    return [_row(r) for r in (await db.execute(text("SELECT * FROM memory_lanes WHERE account_id = :a ORDER BY name"),
                                                {"a": account})).mappings().all()]


async def grants(db: Any, account: int, did: str) -> Dict[str, Dict[str, Any]]:
    rows = (await db.execute(text("SELECT * FROM memory_rights WHERE account_id = :a AND agent_did = :d AND revoked_at IS NULL"),
                             {"a": account, "d": did})).mappings().all()
    return {r["lane_id"]: _row(r) for r in rows}


async def readable(db: Any, who: Who) -> Dict[str, Dict[str, Any]]:
    """{lane id: lane} of every lane `who` may read."""
    mine = await grants(db, who.account, who.agent) if who.agent else {}
    return {ln["id"]: ln for ln in await lanes(db, who.account) if mr.may(who, ln, mine.get(ln["id"]), "read")}


def own_name(did: str, role: str) -> str:
    return f"{did.rsplit(':', 1)[-1]}/{role}"


def role_name(role: Optional[str]) -> str:
    role = (role or MAIN).strip().lower()
    if not ROLE_RE.fullmatch(role):
        raise no(422, "role", "A role's name is 1 to 32 small letters, digits and dashes, and starts with a letter.")
    return role


async def make_lane(db: Any, account: int, name: str, *, agent_did: Optional[str] = None, role: Optional[str] = None,
                    rules: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """A new lane, in the caller's transaction, which has taken the account's number."""
    name = (name or "").strip()
    if not LANE_RE.fullmatch(name):
        raise no(422, "lane_name", "A lane's name is 1 to 120 letters, digits, spaces and _ . / : -")
    if await lane(db, account, name):
        raise no(409, "lane_exists", f"There is a lane {name!r} already.")
    count = (await db.execute(text("SELECT COUNT(*) FROM memory_lanes WHERE account_id = :a"), {"a": account})).scalar()
    if count >= max_lanes():
        raise no(409, "too_many_lanes", f"An account has at most {max_lanes()} lanes.")
    row = {"id": "lane_" + secrets.token_hex(12), "a": account, "n": name, "d": agent_did, "r": role,
           "rules": json.dumps(lane_rules(rules))}
    await db.execute(text("INSERT INTO memory_lanes (id, account_id, name, agent_did, role, rules) "
                          "VALUES (:id, :a, :n, :d, :r, CAST(:rules AS JSONB))"), row)
    return await lane(db, account, row["id"])


def lane_rules(rules: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """What a lane keeps, after how many days a state asks to be checked, and whether a plain model's notes wait for a yes."""
    rules = dict(rules or {})
    kinds = rules.get("kinds", list(mr.KINDS))
    if not isinstance(kinds, list) or not kinds or not all(isinstance(k, str) and k in mr.KINDS for k in kinds):
        raise no(422, "lane_rules", f"kinds is a list out of {', '.join(mr.KINDS)}.")
    days = rules.get("check_after_days", 3)
    if not isinstance(days, int) or not 1 <= days <= 365:
        raise no(422, "lane_rules", "check_after_days is 1 to 365.")
    return {"kinds": [k for k in mr.KINDS if k in kinds], "check_after_days": days,
            "plain_notes_wait": bool(rules.get("plain_notes_wait", False))}


# ── entries ──────────────────────────────────────────────────────────────────

async def entry(db: Any, account: int, number: int, *, lock: bool = False) -> Optional[Dict[str, Any]]:
    row = (await db.execute(text(
        "SELECT e.*, l.name AS lane_name FROM memory_entries e JOIN memory_lanes l ON l.id = e.lane_id "
        f"WHERE e.id = :i AND e.account_id = :a{' FOR UPDATE OF e' if lock else ''}"), {"i": number, "a": account})).mappings().first()
    return _row(row) if row else None


def status_of(e: Mapping[str, Any]) -> str:
    """A proposal that nobody answered in time is closed (design 3.6)."""
    if e["status"] == "waits" and e["expires_at"] is not None and e["expires_at"] <= now():
        return "closed"
    return e["status"]


def shown(e: Mapping[str, Any]) -> Dict[str, Any]:
    return {"id": f"e{e['id']}", "lane": e["lane_name"], "kind": e["kind"], "title": e["title"], "text": e["body"], "by": e["author"],
            "source": e["source"], "rests_on": [f"e{x}" for x in e["rests_on"] or []], "version": e["version"],
            "status": _WORD[status_of(e)], "finished": e["finished"], "marked": bool(e["marks"]), "marks": e["marks"] or [],
            "confirmed_by": e["confirmed_by"], "replaces": f"e{e['replaces']}" if e["replaces"] else None,
            "updated_at": e["updated_at"].isoformat() if e["updated_at"] else None}


async def least_opened(db: Any, account: int, lane_id: Optional[str] = None, most: int = 3) -> List[str]:
    rows = (await db.execute(text(
        "SELECT e.id FROM memory_entries e LEFT JOIN memory_reads r ON r.entry_id = e.id WHERE e.account_id = :a AND e.status = 'force' "
        "AND (CAST(:l AS TEXT) IS NULL OR e.lane_id = CAST(:l AS TEXT)) GROUP BY e.id ORDER BY COALESCE(max(r.at), e.created_at), e.id LIMIT :n"),
        {"a": account, "l": lane_id, "n": most})).all()
    return [f"e{r[0]}" for r in rows]


async def _room_for_one_more(db: Any, who: Who, kind: str) -> None:
    held = (await db.execute(text("SELECT COUNT(*) FROM memory_entries WHERE account_id = :a AND (status = 'force' "
                                  "OR (status = 'waits' AND expires_at > now()))"), {"a": who.account})).scalar()
    if held >= max_entries():
        raise no(409, "memory_full", f"An account keeps at most {max_entries()} entries. Nobody opened these for longest.",
                 entries=await least_opened(db, who.account))
    if kind == "state" and who.agent:
        mine = (await db.execute(text("SELECT COUNT(*) FROM memory_entries WHERE account_id = :a AND author = :d AND kind = 'state' "
                                      "AND status = 'force'"), {"a": who.account, "d": who.agent})).scalar()
        if mine >= states_per_agent():
            raise no(409, "too_many_states", f"An agent keeps at most {states_per_agent()} states of its own: replace one.")


async def over_the_ceiling(db: Any, account: int,
                           changed: Optional[Mapping[str, Mapping[str, Any]]] = None) -> Optional[str]:
    """The role and agent whose role text and rules would not fit into a brief any more, else None. Neither is ever cut
    (design 3.3). An agent whose version names roles is counted role by role: its text, the rules of its own lane and of the
    lanes it names. `changed`: {DID: roles} of a version that is about to become current."""
    from . import memory_roles
    sizes = {r[0]: int(r[1]) for r in (await db.execute(text(
        "SELECT lane_id, SUM(length(body)) FROM memory_entries WHERE account_id = :a AND kind = 'rule' AND status = 'force' "
        "AND marks IS NULL GROUP BY lane_id"), {"a": account})).all()}
    every = await lanes(db, account)
    read: Dict[str, set] = {}
    for r in (await db.execute(text(          # another agent's own lane binds nobody else: its rules count for nobody else
            "SELECT r.agent_did, r.lane_id FROM memory_rights r JOIN memory_lanes l ON l.id = r.lane_id WHERE r.account_id = :a "
            "AND r.revoked_at IS NULL AND r.can_read AND l.agent_did IS NULL AND (r.until IS NULL OR r.until > now())"),
            {"a": account})).all():
        read.setdefault(r[0], set()).add(r[1])
    versions = {**await memory_roles.current_of_account(db, account), **(changed or {})}
    for did in sorted({ln["agent_did"] for ln in every if ln["agent_did"]} | set(read) | set(versions)):
        own_lanes = [ln for ln in every if ln["agent_did"] == did]
        if did in versions:
            own = {ln["role"]: ln["id"] for ln in own_lanes}
            for role, definition in versions[did].items():
                named = set(definition.get("lanes") or [])
                loaded = {own.get(role)} | {ln["id"] for ln in every if ln["name"] in named
                                             and (ln["agent_did"] == did or ln["id"] in read.get(did, ()))}
                if len(definition["text"]) + sum(sizes.get(i, 0) for i in loaded if i) > ar.ceiling(definition):
                    return f"the role {role!r} of {did}"
            continue
        given = sum(sizes.get(i, 0) for i in read.get(did, ()))
        for role, own_id in [(ln["role"], ln["id"]) for ln in own_lanes] or [(MAIN, None)]:
            if given + sizes.get(own_id, 0) > RULE_CEILING:
                return f"the role {role!r} of {did}"
    return None


async def _fits(db: Any, account: int) -> None:
    who = await over_the_ceiling(db, account)
    if who:
        raise no(409, "over_the_ceiling", f"Role and rules of {who} would be longer than its brief takes. "
                                          "Shorten a rule or the role, or take a lane from it.")


_KEPT = ("title", "body", "author", "source", "source_line", "copied", "rests_on", "marks", "confirmed_by", "confirmed_at")


async def _keep_version(db: Any, e: Mapping[str, Any], *, taken_back: bool = False) -> None:
    """The words that stand in the entry, with all that is said about them, as an older version."""
    values = {k: e.get(k) for k in _KEPT}
    values.update({k: None if e.get(k) is None else json.dumps(e[k]) for k in _JSON})
    names = ", ".join(_KEPT)
    marks = ", ".join(f"CAST(:{k} AS JSONB)" if k in _JSON else f":{k}" for k in _KEPT)
    await db.execute(text(f"INSERT INTO memory_versions (entry_id, version, changed_at, taken_back, {names}) "
                          f"VALUES (:i, :v, :at, :gone, {marks})"),
                     {**values, "i": e["id"], "v": e["version"], "at": e["written_at"], "gone": taken_back})
    if e["kind"] == "state":      # old states: after 7 days only the last one of each day stays (design 3.7)
        await db.execute(text(
            "DELETE FROM memory_versions v WHERE v.entry_id = :i AND v.changed_at < now() - interval '7 days' AND v.version <> "
            "(SELECT max(o.version) FROM memory_versions o WHERE o.entry_id = v.entry_id "
            "AND (o.changed_at AT TIME ZONE 'UTC')::date = (v.changed_at AT TIME ZONE 'UTC')::date)"), {"i": e["id"]})


_SET = ("title", "body", "author", "role", "source", "source_line", "copied", "finished", "status", "confirmed_by", "expires_at",
        "replaces", "number")
_JSON = ("rests_on", "marks")


def _values(v: Mapping[str, Any]) -> Dict[str, Any]:
    out = {k: v.get(k) for k in _SET}
    out.update({k: None if v.get(k) is None else json.dumps(v[k]) for k in _JSON})
    out["confirmed_at"] = (v.get("confirmed_at") or now()) if v.get("confirmed_by") else None
    out["written_at"] = v.get("written_at") or now()
    return out


async def _change(db: Any, number: int, v: Mapping[str, Any]) -> None:
    """A new version of an entry."""
    sets = ", ".join([f"{k} = :{k}" for k in _SET] + [f"{k} = CAST(:{k} AS JSONB)" for k in _JSON])
    lane_id = (await db.execute(text(f"UPDATE memory_entries SET {sets}, confirmed_at = :confirmed_at, written_at = :written_at, "
                                     "version = version + 1, updated_at = now() WHERE id = :id RETURNING lane_id"),
                                {**_values(v), "id": number})).scalar_one()
    await memory_search.index(db, number, lane_id, v.get("title"), v.get("body"))


async def _add(db: Any, account: int, lane_id: str, kind: str, v: Mapping[str, Any]) -> int:
    names = ["account_id", "lane_id", "kind", "confirmed_at", "written_at", *_SET, *_JSON]
    marks = [f"CAST(:{n} AS JSONB)" if n in _JSON else f":{n}" for n in names]
    added = (await db.execute(text(f"INSERT INTO memory_entries ({', '.join(names)}) VALUES ({', '.join(marks)}) RETURNING id"),
                              {**_values(v), "account_id": account, "lane_id": lane_id, "kind": kind})).scalar_one()
    await memory_search.index(db, added, lane_id, v.get("title"), v.get("body"))
    return added


def _digest(asked: Mapping[str, Any]) -> str:
    return hashlib.sha256(json.dumps(asked, sort_keys=True, default=str).encode("utf-8")).hexdigest()


async def _may_read(db: Any, who: Who, e: Mapping[str, Any]) -> bool:
    if who.is_owner:
        return True
    ln = await lane(db, who.account, e["lane_id"])
    return mr.may(who, ln, (await grants(db, who.account, who.agent)).get(e["lane_id"]), "read")


async def write(db: Any, who: Who, *, kind: str, body: Optional[str] = None, title: Optional[str] = None, lane_ref: Optional[str] = None,
                role: Optional[str] = None, replaces: Any = None, seen_version: Optional[int] = None, source: Optional[str] = None,
                line: Optional[str] = None, rests_on: Optional[Sequence[Any]] = None, finished: bool = False,
                idem_key: Optional[str] = None, rule_version: Optional[int] = None) -> Dict[str, Any]:
    """Add an entry or replace one. A rule or decision an agent writes waits for a yes, unless the words are the owner's own,
    copied from a line the owner said signed in. Such a line adds at once, once and while it is recent; it never takes the place of
    a rule or decision in force without a yes (design 3.6: until a yes the old one stays)."""
    if kind not in mr.KINDS:
        raise no(422, "kind", f"kind is one of: {', '.join(mr.KINDS)}.")
    actor = who.agent or "owner"
    number = await next_number(db, who.account)
    asked = None
    if idem_key:
        asked = _digest({"kind": kind, "text": body, "title": title, "lane": lane_ref, "role": role, "replaces": replaces,
                         "seen_version": seen_version, "source": source, "line": line, "rests_on": rests_on, "finished": finished,
                         **({"rule_version": rule_version} if rule_version is not None else {})})
        done = (await db.execute(text("SELECT entry_id, asked FROM memory_writes WHERE account_id = :a AND actor = :w AND idem_key = :k"),
                                 {"a": who.account, "w": actor, "k": idem_key})).first()
        if done is not None:
            if done[1] is None:                              # its entry was erased: nothing of the call is kept to compare
                return {"id": f"e{done[0]}", "repeated": True}
            if done[1] != asked:
                raise no(409, "key_used", "This idempotency key was used for another write.")
            kept = await entry(db, who.account, done[0])
            if not await _may_read(db, who, kept):        # a right that ended since: the key tells no newer words
                return {"id": f"e{done[0]}", "repeated": True}
            return {**shown(kept), "repeated": True}
    if who.agent:
        today = (await db.execute(text("SELECT COUNT(*) FROM memory_writes WHERE account_id = :a AND actor = :w "
                                       "AND at > now() - interval '24 hours'"), {"a": who.account, "w": actor})).scalar()
        if today >= writes_per_day():
            raise no(429, "writes_today", f"An agent writes at most {writes_per_day()} times in 24 hours.")

    said = None
    if line:
        said = await memory_marks.line_of(db, who, line)
        if said is None:
            raise no(404, "no_line", "There is no such line in a room of yours.")
    copied = bool(said and said["owners_own"])
    if copied:                                     # the platform copies the words: nothing the writer sent in their place
        body, title = said["body"], None
    body = (body or "").strip()
    if not body or len(body) > BODY_MOST:
        raise no(422, "text", f"text is 1 to {BODY_MOST} characters.")
    title = " ".join((title or body.splitlines()[0]).split())
    title = title[:TITLE_MOST if title and len(title) <= TITLE_MOST else TITLE_FROM_BODY]
    found = mt.refusal(f"{title}\n{body}\n{source or ''}")
    if found:
        raise no(422, "refused", f"A memory does not keep {found}.")

    old = None
    if replaces is not None:
        old = await entry(db, who.account, eid(replaces), lock=True)
        if old is None:
            raise no(404, "no_entry", "There is no such entry.")
        ln = await lane(db, who.account, old["lane_id"])
    else:
        ln = await lane(db, who.account, lane_ref) if lane_ref else None
        if ln is None:
            if who.is_owner:
                raise no(404, "no_lane", "There is no such lane. Make it first.")
            from . import memory_roles
            version = await memory_roles.current(db, who.agent)
            asked_for = role or (lane_ref.rsplit("/", 1)[-1] if lane_ref else None)
            if version and not asked_for:                       # a version with roles: no guess
                if len(version["roles"]) > 1:
                    raise no(422, "role", f"Name your role: {', '.join(sorted(version['roles']))}.")
                asked_for = next(iter(version["roles"]))
            mine = role_name(asked_for)
            if lane_ref and lane_ref != own_name(who.agent, mine):
                raise no(404, "no_lane", "There is no such lane.")
            ln = await lane(db, who.account, own_name(who.agent, mine))
            if ln is None:
                if version and mine not in version["roles"]:
                    raise no(404, "no_role", f"Your version in force names no role {mine!r}.")
                roles = 0 if version else (await db.execute(text(
                    "SELECT COUNT(*) FROM memory_lanes WHERE account_id = :a AND agent_did = :d"),
                    {"a": who.account, "d": who.agent})).scalar()      # with roles, the version says how many
                if roles >= ROLES_MOST:
                    raise no(409, "too_many_roles", f"An agent has at most {ROLES_MOST} roles.")
                ln = await make_lane(db, who.account, own_name(who.agent, mine), agent_did=who.agent, role=mine)
    grant = (await grants(db, who.account, who.agent)).get(ln["id"]) if who.agent else None
    need = "change" if old is not None and old["author"] != actor else "add"
    if not (mr.may(who, ln, grant, need) or (need == "add" and old is not None and mr.may(who, ln, grant, "change"))):
        if not (mr.own_lane(who, ln) or mr.yes_holds(grant)                 # without any right there, not told to exist
                or (mr.holds(grant) and (grant["can_read"] or grant["can_add"] or grant["can_change"]))):
            raise no(404, "no_entry", "There is no such entry.") if old is not None else no(404, "no_lane", "There is no such lane.")
        raise no(403, "no_right", "Your right in this lane does not reach that: 'add' never touches what somebody else wrote.")
    rules = lane_rules(ln["rules"])
    if kind not in rules["kinds"]:
        raise no(422, "kind", f"This lane keeps {', '.join(rules['kinds'])}.")
    if old is not None:
        if lane_ref and lane_ref not in (ln["id"], ln["name"]):
            raise no(422, "lane", "The entry stands in another lane.")
        if status_of(old) not in ("force", "waits"):
            raise no(409, "gone", "That entry is closed: write a new one.")
        if seen_version != old["version"]:
            seen = {"entry": shown(old)} if await _may_read(db, who, old) else {}
            raise no(409, "changed_since", "The entry changed since you read it.", **seen)
        if old["status"] == "waits" and old["author"] != actor and not who.is_owner:
            raise no(403, "no_right", "Another agent's proposal is not yours to rewrite.")
        if kind != old["kind"]:
            raise no(422, "kind", "An entry keeps its kind.")
    refs = [eid(x) for x in rests_on or []][:20]
    for ref in refs:
        other = await entry(db, who.account, ref)
        if other is None or not mr.may(who, await lane(db, who.account, other["lane_id"]),
                                       (await grants(db, who.account, who.agent)).get(other["lane_id"]) if who.agent else None, "read"):
            raise no(422, "rests_on", f"e{ref} is not an entry you can read.")

    if said and said["stranger"]:                  # the source is a stranger's line: all of it is theirs
        marks = [["title", 0, len(title)], ["text", 0, len(body)]]
    else:
        marks = [] if copied else await memory_marks.marks_for(db, who, {"title": title, "text": body})
    # the owner's line binds at once where it adds: once, and while it is recent
    binds_now = copied and (who.is_owner or (said["fresh"] and not (await db.execute(text(
        "SELECT 1 FROM memory_entries WHERE account_id = :a AND source_line = :m AND copied LIMIT 1"),
        {"a": who.account, "m": line})).first()))
    over_binding = old is not None and old["kind"] in mr.BINDING and (old["status"] == "force" or old["replaces"] is not None)
    if who.is_owner:
        waits = False
    elif binds_now:
        waits = over_binding
    elif copied:
        waits = kind in mr.BINDING
    else:
        waits = kind in mr.BINDING or (source == "plain model" and rules["plain_notes_wait"])
    value = {"title": title, "body": body, "author": actor, "role": ln["role"], "source": f"line:{line}" if said else (source or None),
             "source_line": line if said else None, "copied": copied, "finished": bool(finished), "rests_on": refs or None,
             "marks": marks or None, "number": number, "replaces": None, "expires_at": None,
             "status": "waits" if waits else "force", "confirmed_by": "owner" if (who.is_owner or (binds_now and not waits)) else None}
    if waits:
        value["expires_at"] = now() + timedelta(days=PROPOSAL_DAYS)

    async def apply(value: Dict[str, Any]) -> int:
        waits = value["status"] == "waits"
        if old is not None and old["status"] == "waits":
            # a proposal written anew: what was never in force leaves no version behind that a take-back could bring back
            target = None if waits or not old["replaces"] else await entry(db, who.account, old["replaces"], lock=True)
            if target is not None and target["status"] == "force":      # written over by words that hold: they replace the rule
                if rule_version != target["version"]:                   # which, as for a yes, the writer has to have seen
                    raise no(409, "changed_since", "Name the version of the rule these words replace: read it again.", entry=shown(target))
                await _keep_version(db, target)
                await _change(db, target["id"], value)
                await db.execute(text("UPDATE memory_entries SET status = 'closed', number = :n, updated_at = now() WHERE id = :i"),
                                 {"n": number, "i": old["id"]})
                return target["id"]
            await _change(db, old["id"], {**value, "replaces": old["replaces"] if waits else None})
            return old["id"]
        if old is not None and not waits:
            await _keep_version(db, old)
            await _change(db, old["id"], value)
            return old["id"]
        await _room_for_one_more(db, who, kind)
        return await _add(db, who.account, ln["id"], kind, {**value, "replaces": old["id"] if old else None})

    if kind == "rule" and not waits and not marks:
        tried = await db.begin_nested()
        kept = await apply(value)
        over = await over_the_ceiling(db, who.account)
        if over:
            await tried.rollback()
            if not copied:
                raise no(409, "over_the_ceiling", f"With this rule, role and rules of {over} would be longer than its brief "
                                                  "takes. Shorten a rule or the role, or take a lane from an agent.")
            # the owner's line that does not fit waits, and what is in force stays
            kept = await apply({**value, "status": "waits", "confirmed_by": None, "expires_at": now() + timedelta(days=PROPOSAL_DAYS)})
        else:
            await tried.commit()
    else:
        kept = await apply(value)
    await db.execute(text("INSERT INTO memory_writes (account_id, actor, entry_id, idem_key, asked) VALUES (:a, :w, :i, :k, :d)"),
                     {"a": who.account, "w": actor, "i": kept, "k": idem_key, "d": asked})
    got = shown(await entry(db, who.account, kept))
    similar = await _similar(db, who, got, {kept} | ({old["id"], old["replaces"]} - {None} if old else set()))
    return {**got, "similar": similar} if similar else got


async def _similar(db: Any, who: Who, written: Mapping[str, Any], skip: set) -> List[Dict[str, Any]]:
    """Up to three entries in force that sound like the one just written, in lanes the writer may read; nothing is refused for it."""
    may = await readable(db, who)
    ids = await memory_search.alike(db, who.account, list(may), written["title"], written["text"], skip=sorted(skip))
    return [{"id": f"e{e['id']}", "lane": e["lane_name"], "title": "words of a stranger" if e["marks"] else e["title"]}
            for e in await memory_search.rows_of(db, who.account, ids)]


async def confirm(db: Any, who: Who, ref: Any, *, version: int, yes: bool, rule_version: Optional[int] = None) -> Dict[str, Any]:
    """The owner's or the named agent's yes or no to a proposal, for the version it saw (and, where the proposal replaces a
    rule in force, the version of that rule as the page showed it: if the rule changed meanwhile, nothing happens)."""
    number = await next_number(db, who.account)
    p = await entry(db, who.account, eid(ref), lock=True)
    grant, ln = None, None
    if p is not None:
        ln = await lane(db, who.account, p["lane_id"])
        grant = (await grants(db, who.account, who.agent)).get(ln["id"]) if who.agent else None
    if p is None or not (who.is_owner or mr.may(who, ln, grant, "read") or mr.may_confirm(who, ln, grant, p["kind"])):
        raise no(404, "no_entry", "There is no such proposal.")
    if not mr.may_confirm(who, ln, grant, p["kind"]):
        raise no(403, "no_yes", "The yes is the owner's, or the agent's the owner named for this lane and kind.")
    if status_of(p) != "waits":
        raise no(409, "not_waiting", "This proposal does not wait any more.")
    if version != p["version"]:
        raise no(409, "changed_since", "The proposal changed since you read it.", entry=shown(p))
    target = await entry(db, who.account, p["replaces"], lock=True) if p["replaces"] else None
    why = mr.stays_the_owners(who, author=p["author"], marked=bool(p["marks"]), target=target, copied=p["copied"])
    if why:
        raise no(403, "owners", f"This stays the owner's: {why}.")
    if not yes:
        await db.execute(text("UPDATE memory_entries SET status = 'closed', number = :n, updated_at = now() WHERE id = :i"),
                         {"n": number, "i": p["id"]})
        return shown(await entry(db, who.account, p["id"]))
    if p["marks"]:
        raise no(409, "marked", "It quotes a stranger: take the mark off first, beside the stranger's line.")
    confirmer = who.agent or "owner"
    if p["replaces"]:
        if target is None or target["status"] != "force":
            raise no(409, "not_waiting", "What this proposal would replace is not in force any more.")
        if rule_version != target["version"]:
            raise no(409, "changed_since", "The rule changed since the page showed it: read it again.", entry=shown(target))
        await _keep_version(db, target)
        await _change(db, target["id"], {**p, "status": "force", "confirmed_by": confirmer, "confirmed_at": None, "expires_at": None,
                                         "replaces": None, "written_at": None, "number": number})
        await db.execute(text("UPDATE memory_entries SET status = 'closed', number = :n, updated_at = now() WHERE id = :i"),
                         {"n": number, "i": p["id"]})
        done = target["id"]
    else:
        await db.execute(text("UPDATE memory_entries SET status = 'force', confirmed_by = :c, confirmed_at = now(), expires_at = NULL, "
                              "number = :n, updated_at = now() WHERE id = :i"), {"c": confirmer, "n": number, "i": p["id"]})
        done = p["id"]
    if p["kind"] == "rule":
        await _fits(db, who.account)
    return shown(await entry(db, who.account, done))


# ── the owner's own acts (the route asks for a signed-in person) ─────────────

async def _owners(db: Any, owner: Who, ref: Any) -> Dict[str, Any]:
    e = await entry(db, owner.account, eid(ref), lock=True)
    if e is None:
        raise no(404, "no_entry", "There is no such entry.")
    return e


async def close(db: Any, owner: Who, ref: Any) -> Dict[str, Any]:
    number = await next_number(db, owner.account)
    e = await _owners(db, owner, ref)
    if status_of(e) not in ("force", "waits"):
        raise no(409, "gone", "That entry is closed already.")
    await db.execute(text("UPDATE memory_entries SET status = 'closed', number = :n, updated_at = now() WHERE id = :i"),
                     {"n": number, "i": e["id"]})
    return shown(await entry(db, owner.account, e["id"]))


async def unmark(db: Any, owner: Who, ref: Any) -> Dict[str, Any]:
    number = await next_number(db, owner.account)
    e = await _owners(db, owner, ref)
    await db.execute(text("UPDATE memory_entries SET marks = NULL, number = :n, updated_at = now() WHERE id = :i"),
                     {"n": number, "i": e["id"]})
    if e["kind"] == "rule" and e["status"] == "force":
        await _fits(db, owner.account)
    return shown(await entry(db, owner.account, e["id"]))


async def _forget_asked(db: Any, ids: Sequence[int]) -> None:
    """A write keeps a hash of what was asked; a hash of few words can be guessed, so it goes with the words."""
    await db.execute(text("UPDATE memory_writes SET asked = NULL WHERE entry_id IN :i").bindparams(bindparam("i", expanding=True)),
                     {"i": list(ids)})


async def erase_entries(db: Any, account: int, numbers: Sequence[int], by: str, number: int) -> int:
    """The words of these entries go in every version, and those of the proposals that would replace them. Who and when stay."""
    ids = [r[0] for r in (await db.execute(text(
        "SELECT id FROM memory_entries WHERE account_id = :a AND status <> 'erased' AND (id IN :i OR replaces IN :i)"
    ).bindparams(bindparam("i", expanding=True)), {"a": account, "i": list(numbers)})).all()]
    if not ids:
        return 0
    await db.execute(text("DELETE FROM memory_versions WHERE entry_id IN :i").bindparams(bindparam("i", expanding=True)), {"i": ids})
    await _forget_asked(db, ids)
    await memory_search.forget(db, ids)
    await db.execute(text(
        "UPDATE memory_entries SET status = 'erased', title = NULL, body = NULL, source = NULL, marks = NULL, word_count = 0, "
        "confirmed_by = :by, confirmed_at = now(), number = :n, updated_at = now() WHERE id IN :i"
    ).bindparams(bindparam("i", expanding=True)), {"by": by, "n": number, "i": ids})
    return len(ids)


async def erase(db: Any, owner: Who, ref: Any) -> Dict[str, Any]:
    number = await next_number(db, owner.account)
    e = await _owners(db, owner, ref)
    await erase_entries(db, owner.account, [e["id"]], "owner", number)
    return shown(await entry(db, owner.account, e["id"]))


async def take_back(db: Any, owner: Who, *, since: datetime, author: Optional[str] = None,
                    confirmed_by: Optional[str] = None) -> Dict[str, Any]:
    """All that one author wrote, or one named agent confirmed, since a time (the lead's decision of 30 December): the version
    before a taken-back change is in force again at once, unless that one is taken back too; without an earlier version the entry
    is out. What rests on either asks to be checked (memory_brief)."""
    since = _aware(since)
    if bool(author) == bool(confirmed_by):
        raise no(422, "take_back", "Name the author, or the agent that confirmed: one of the two.")
    number = await next_number(db, owner.account)
    who_col, when, when_kept = ("author", "written_at", "changed_at") if author else ("confirmed_by", "confirmed_at", "confirmed_at")
    values = {"a": owner.account, "x": author or confirmed_by, "since": since}
    # nothing of that work comes back, not by this take-back and not by a later one
    await db.execute(text(f"UPDATE memory_versions SET taken_back = true WHERE {who_col} = :x AND {when_kept} >= :since "
                          "AND entry_id IN (SELECT id FROM memory_entries WHERE account_id = :a)"), values)
    rows = (await db.execute(text(f"SELECT * FROM memory_entries WHERE account_id = :a AND status IN ('force','waits') "
                                  f"AND {who_col} = :x AND {when} >= :since ORDER BY id FOR UPDATE"), values)).mappings().all()
    return await _taken_back(db, owner.account, [_row(found) for found in rows], number)


async def take_back_one(db: Any, owner: Who, ref: Any, *, seen_version: int) -> Dict[str, Any]:
    """The version of one entry that stands is taken back and the one before comes back; without one the entry is out."""
    number = await next_number(db, owner.account)
    e = await _owners(db, owner, ref)
    if status_of(e) not in ("force", "waits"):
        raise no(409, "gone", "That entry is closed already.")
    if seen_version != e["version"]:
        raise no(409, "changed_since", "The entry changed since the page showed it.", entry=shown(e))
    return await _taken_back(db, owner.account, [e], number)


async def _before(db: Any, entry_id: int) -> Optional[Dict[str, Any]]:
    """The newest older version of an entry that may come back."""
    row = (await db.execute(text("SELECT * FROM memory_versions WHERE entry_id = :i AND NOT taken_back ORDER BY version DESC LIMIT 1"),
                            {"i": entry_id})).mappings().first()
    return _row(row) if row else None


async def _restore(db: Any, e: Mapping[str, Any], old: Mapping[str, Any], number: int) -> None:
    """An older version stands again. It moves out of the history, which keeps it anew when something takes its place: else a
    second step back would bring the same words once more."""
    await _change(db, e["id"], {**e, **{k: old[k] for k in _KEPT}, "written_at": old["changed_at"], "number": number})
    await db.execute(text("DELETE FROM memory_versions WHERE entry_id = :i AND version = :v"), {"i": e["id"], "v": old["version"]})


async def _taken_back(db: Any, account: int, entries: List[Dict[str, Any]], number: int) -> Dict[str, Any]:
    """Each entry's words go to its history for good; the version before stands again, else the entry is closed. A longer rule
    that comes back is never refused: the answer names the role that is then over its ceiling."""
    restored, closed = [], []
    for e in entries:
        old = None if e["status"] == "waits" else await _before(db, e["id"])
        await _keep_version(db, e, taken_back=True)
        if old is None:
            await db.execute(text("UPDATE memory_entries SET status = 'closed', version = version + 1, number = :n, updated_at = now() "
                                  "WHERE id = :i"), {"n": number, "i": e["id"]})
            closed.append(f"e{e['id']}")
            continue
        await _restore(db, e, old, number)
        restored.append(f"e{e['id']}")
    over = await over_the_ceiling(db, account) if restored else None
    return {"restored": restored, "closed": closed, **({"over_the_ceiling": over} if over else {})}


# ── a lane goes ──────────────────────────────────────────────────────────────

async def delete_lane(db: Any, owner: Who, lane_ref: str) -> Dict[str, Any]:
    """The lane, its entries in all versions, its rights and its place in who says yes, in one step. What went is noted for the
    sessions that could read it, so that their next brief tells them not to use it."""
    number = await next_number(db, owner.account)
    ln = await lane(db, owner.account, lane_ref)
    if ln is None:
        raise no(404, "no_lane", "There is no such lane.")
    readers = {r[0] for r in (await db.execute(text(
        "SELECT agent_did FROM memory_rights WHERE lane_id = :l AND revoked_at IS NULL AND (can_read OR confirms IS NOT NULL)"),
        {"l": ln["id"]})).all()} | ({ln["agent_did"]} if ln["agent_did"] else set())
    ids = [r[0] for r in (await db.execute(text("SELECT id FROM memory_entries WHERE lane_id = :l"), {"l": ln["id"]})).all()]
    await db.execute(text("INSERT INTO memory_gone (account_id, entry_id, number, readers) "
                          "SELECT account_id, id, :n, CAST(:r AS JSONB) FROM memory_entries WHERE lane_id = :l AND status <> 'erased'"),
                     {"n": number, "r": json.dumps(sorted(readers)), "l": ln["id"]})
    if ids:
        await _forget_asked(db, ids)
    await db.execute(text("DELETE FROM memory_lanes WHERE id = :l"), {"l": ln["id"]})
    return {"lane": ln["name"], "entries": len(ids)}


# ── rights, and who says yes ─────────────────────────────────────────────────

_RIGHT = "account_id, lane_id, agent_did, can_read, can_add, can_change, confirms, until, yes_until, number"


async def _open_right(db: Any, lane_id: str, did: str) -> Optional[Dict[str, Any]]:
    row = (await db.execute(text("SELECT * FROM memory_rights WHERE lane_id = :l AND agent_did = :d AND revoked_at IS NULL"),
                            {"l": lane_id, "d": did})).mappings().first()
    return _row(row) if row else None


async def _new_right(db: Any, account: int, lane_id: str, did: str, number: int, *, read: bool = False, add: bool = False,
                     change: bool = False, until: Optional[datetime] = None, confirms: Optional[List[str]] = None,
                     yes_until: Optional[datetime] = None) -> None:
    """The right that holds from now, in place of the one that stood; the old row stays, ended, for the sessions that had it."""
    await db.execute(text("UPDATE memory_rights SET revoked_at = now(), number = :n WHERE lane_id = :l AND agent_did = :d "
                          "AND revoked_at IS NULL"), {"n": number, "l": lane_id, "d": did})
    if not (read or add or change or confirms):
        return
    await db.execute(text(f"INSERT INTO memory_rights ({_RIGHT}) VALUES (:a, :l, :d, :r, :ad, :ch, CAST(:c AS JSONB), :u, :y, :n)"),
                     {"a": account, "l": lane_id, "d": did, "r": read, "ad": add, "ch": change,
                      "c": json.dumps(confirms) if confirms else None, "u": until, "y": yes_until, "n": number})


async def give(db: Any, owner: Who, lane_ref: str, did: str, *, read: bool = False, add: bool = False, change: bool = False,
               until: Optional[datetime] = None) -> Dict[str, Any]:
    """An agent's right to read, add and change in one lane, in place of the one it had there. A naming for the yes stays."""
    until = None if until is None else _aware(until)
    number = await next_number(db, owner.account)
    ln = await lane(db, owner.account, lane_ref)
    if ln is None:
        raise no(404, "no_lane", "There is no such lane.")
    if (await who_is(db, did)).account != owner.account:
        raise no(422, "agent", "Rights go to agents of your own account.")
    if ln["agent_did"] == did:
        raise no(422, "agent", "This is the agent's own lane: it may read and write there already.")
    if until is not None and until <= now():
        raise no(422, "until", "The end lies ahead.")
    old = await _open_right(db, ln["id"], did)
    yes = {"confirms": old["confirms"], "yes_until": old["yes_until"]} if mr.yes_holds(old) else {}
    await _new_right(db, owner.account, ln["id"], did, number, read=read, add=add, change=change, until=until, **yes)
    if read:
        await _fits(db, owner.account)
    return {"lane": ln["name"], "agent": did, "read": read, "add": add, "change": change,
            "until": until.isoformat() if until else None}


async def _end_yes(db: Any, account: int, number: int) -> List[str]:
    """Stopping takes only the yes: what the agent could read, add and change without it stays. The agents it was named to."""
    rows = (await db.execute(text("SELECT * FROM memory_rights WHERE account_id = :a AND revoked_at IS NULL AND confirms IS NOT NULL"),
                             {"a": account})).mappings().all()
    for r in (_row(x) for x in rows):
        await _new_right(db, account, r["lane_id"], r["agent_did"], number, read=r["can_read"], add=r["can_add"],
                         change=r["can_change"], until=r["until"])
    return sorted({r["agent_did"] for r in rows})


async def name_agent(db: Any, owner: Who, did: str, lane_refs: Sequence[str], kinds: Sequence[str], until: datetime) -> Dict[str, Any]:
    """Name the one agent that says yes for the owner: the lanes, the kinds and an end of at most 90 days, in one step. A
    naming that stood before ends with it."""
    until = _aware(until)
    number = await next_number(db, owner.account)
    if (await who_is(db, did)).account != owner.account:
        raise no(422, "agent", "Rights go to agents of your own account.")
    kinds = sorted(set(kinds or []))
    if not kinds or set(kinds) - set(mr.CONFIRMABLE):
        raise no(422, "kinds", f"kinds is a list out of {', '.join(mr.CONFIRMABLE)}.")
    if not now() < until <= now() + mr.NAMED_LONGEST + timedelta(minutes=5):
        raise no(422, "until", "A yes is given to an agent for at most 90 days.")
    found = []
    for ref in lane_refs:
        ln = await lane(db, owner.account, ref)
        if ln is None:
            raise no(404, "no_lane", "There is no such lane.")
        if ln["agent_did"] == did:
            raise no(422, "lanes", "An agent never says yes about its own lanes.")
        found.append(ln)
    if not found:
        raise no(422, "lanes", "Name at least one lane.")
    await _end_yes(db, owner.account, number)
    for ln in {x["id"]: x for x in found}.values():
        old = await _open_right(db, ln["id"], did)
        kept = {"read": old["can_read"], "add": old["can_add"], "change": old["can_change"], "until": old["until"]} if mr.holds(old) else {}
        await _new_right(db, owner.account, ln["id"], did, number, confirms=kinds, yes_until=until, **kept)
    return {"agent": did, "lanes": sorted({x["name"] for x in found}), "kinds": kinds, "until": until.isoformat()}


async def stop_naming(db: Any, owner: Who) -> Dict[str, Any]:
    number = await next_number(db, owner.account)
    ended = await _end_yes(db, owner.account, number)
    return {"stopped": ended}


async def take(db: Any, owner: Who, lane_ref: str, did: str) -> Dict[str, Any]:
    number = await next_number(db, owner.account)
    ln = await lane(db, owner.account, lane_ref)
    if ln is None:
        raise no(404, "no_lane", "There is no such lane.")
    done = await db.execute(text("UPDATE memory_rights SET revoked_at = now(), number = :n WHERE lane_id = :l AND agent_did = :d "
                                 "AND revoked_at IS NULL"), {"n": number, "l": ln["id"], "d": did})
    if not done.rowcount:
        raise no(404, "no_right", "That agent has no right in this lane.")
    return {"lane": ln["name"], "agent": did, "taken": True}


# ── reading ──────────────────────────────────────────────────────────────────

async def read(db: Any, who: Who, refs: Sequence[Any]) -> List[Dict[str, Any]]:
    """The whole text of each entry the reader may read, with its source. What is closed, erased or not its own to read any
    more says only that it is gone."""
    may = await readable(db, who)
    out: List[Dict[str, Any]] = []
    for ref in list(refs)[:50]:
        e = await entry(db, who.account, eid(ref))
        if e is None or e["lane_id"] not in may or status_of(e) not in ("force", "waits"):
            out.append({"id": f"e{eid(ref)}", "gone": True})
            continue
        got = shown(e)
        if e["marks"]:
            got["title"] = "words of a stranger"
        out.append(got)
        if who.agent:
            await db.execute(text("INSERT INTO memory_reads (account_id, lane_id, entry_id, reader) VALUES (:a, :l, :e, :r)"),
                             {"a": who.account, "l": e["lane_id"], "e": e["id"], "r": who.agent})
    return out


async def search(db: Any, who: Who, question: Union[str, Sequence[str]], most: int) -> List[Dict[str, Any]]:
    """The entries in force that fit a few words or a question, or several wordings of it, from every lane `who` may read
    (design 3.4)."""
    may = await readable(db, who)
    ways = [question] if isinstance(question, str) else list(question)
    ids = await memory_search.find(db, who.account, list(may), *ways, most=most)
    found = [_row(e) for e in await memory_search.rows_of(db, who.account, ids)]
    # an entry with a stranger's words shows its number and nothing of what it says
    return [{"id": f"e{e['id']}", "title": "words of a stranger"} if e["marks"] else
            {"id": f"e{e['id']}", "lane": e["lane_name"], "kind": e["kind"], "by": memory_search.by_of(e["author"], who.agent),
             "title": e["title"]} for e in found]


async def named_for_yes(db: Any, account: int) -> Optional[str]:
    """The one agent that says yes for the owner now, or None."""
    return (await db.execute(text(
        "SELECT r.agent_did FROM memory_rights r JOIN agents a ON a.did = r.agent_did AND a.creator_developer_id = r.account_id "
        "AND a.status = 'active' WHERE r.account_id = :a AND r.revoked_at IS NULL AND r.confirms IS NOT NULL "
        "AND r.yes_until > now() LIMIT 1"), {"a": account})).scalar()


async def waiting(db: Any, account: int) -> List[Dict[str, Any]]:
    """The proposals that wait for a yes, each with what it would replace, side by side. `only_you`: an agent is named for the
    yes and may not answer this one (design 3.2), said by the server so that no page works it out."""
    named = await named_for_yes(db, account)
    mine = await grants(db, account, named) if named else {}
    every = {ln["id"]: ln for ln in await lanes(db, account)}
    rows = (await db.execute(text(
        "SELECT e.*, l.name AS lane_name FROM memory_entries e JOIN memory_lanes l ON l.id = e.lane_id "
        "WHERE e.account_id = :a AND e.status = 'waits' AND e.expires_at > now() ORDER BY e.created_at, e.id"),
        {"a": account})).mappings().all()
    out = []
    for r in rows:
        p = _row(r)
        old = await entry(db, account, p["replaces"]) if p["replaces"] else None
        only_you = False
        if named:
            agent, ln = Who(account, named), every[p["lane_id"]]
            only_you = not mr.may_confirm(agent, ln, mine.get(ln["id"]), p["kind"]) or mr.stays_the_owners(
                agent, author=p["author"], marked=bool(p["marks"]), target=old, copied=p["copied"]) is not None
        out.append({**shown(p), "only_you": only_you, "until": p["expires_at"].isoformat(), "old": shown(old) if old else None})
    return out


# ── with the account, and with a room's line ─────────────────────────────────

ERASED_WORDS = mt.ERASED_WORDS
_OF_ACCOUNT = ("memory_lanes", "memory_counters", "memory_writes", "memory_reads", "memory_gone",    # the rest goes with a lane
               "memory_role_proposals")


async def export(db: Any, account: int) -> Dict[str, Any]:
    """Everything an account's memory holds, for its download."""
    async def rows(statement: str) -> List[Dict[str, Any]]:
        return [_row(r) for r in (await db.execute(text(statement), {"a": account})).mappings().all()]
    versions = await rows("SELECT v.* FROM memory_versions v JOIN memory_entries e ON e.id = v.entry_id WHERE e.account_id = :a "
                          "ORDER BY v.entry_id, v.version")
    older: Dict[int, List[Dict[str, Any]]] = {}
    for v in versions:
        older.setdefault(v["entry_id"], []).append({"version": v["version"], "title": v["title"], "text": v["body"], "by": v["author"],
                                                    "written_at": v["changed_at"], "taken_back": v["taken_back"]})
    entries = await rows("SELECT e.*, l.name AS lane_name FROM memory_entries e JOIN memory_lanes l ON l.id = e.lane_id "
                         "WHERE e.account_id = :a ORDER BY e.id")
    return {"lanes": await rows("SELECT id, name, agent_did, role, rules, created_at FROM memory_lanes WHERE account_id = :a ORDER BY name"),
            "entries": [{**shown(e), "older": older.get(e["id"], [])} for e in entries],
            "rights": await rows("SELECT lane_id, agent_did, can_read, can_add, can_change, confirms, until, yes_until, given_at, "
                                 "revoked_at FROM memory_rights WHERE account_id = :a ORDER BY id"),
            "role_proposals": await rows("SELECT agent_did, role, definition, status, answered_by, previous, created_at, answered_at "
                                         "FROM memory_role_proposals WHERE account_id = :a ORDER BY id"),
            "looks_of_administrators": await rows("SELECT lane_id, names_only, reader, at FROM memory_reads WHERE account_id = :a "
                                                  "AND as_admin ORDER BY id")}


async def forget_accounts(db: Any) -> int:
    """The memory of every deleted account goes (the account-deletion worker asks after its anonymizations). The lanes counted."""
    gone = "(SELECT id FROM developers WHERE deletion_status = 'anonymized')"
    for table in ("memory_foreign_runs", "memory_scans"):
        await db.execute(text(f"DELETE FROM {table} WHERE agent_did IN (SELECT did FROM agents WHERE creator_developer_id IN {gone})"))
    lanes_gone = 0
    for table in _OF_ACCOUNT:
        done = await db.execute(text(f"DELETE FROM {table} WHERE account_id IN {gone}"))
        lanes_gone += done.rowcount if table == "memory_lanes" else 0
    return lanes_gone


async def line_erased(db: Any, *, conversation_id: str, message_id: str, said: Sequence[Tuple[str, datetime]], sender_ptype: str,
                      sender_id: str, by_author: bool) -> None:
    """A room's line is erased for good (design 3.7). `said`: each wording it had, with the moment that wording appeared.
    Where its author erased it, the versions the platform copied from it go. Where somebody outside the account said it, the
    words of it that an entry repeats are taken out, in every version: never words that stood in the memory before they stood in
    the line, and never what the owner wrote or a yes was given to. So nobody outside can change an owner's rule, not by erasing
    a line either. In the eraser's transaction; commits nothing."""
    accounts = [r[0] for r in (await db.execute(text(
        "SELECT account_id FROM memory_counters WHERE account_id IN ("
        " SELECT a.creator_developer_id FROM conversation_participants p JOIN agents a ON a.did = p.agent_did "
        "  WHERE p.conversation_id = :c AND p.ptype = 'agent'"
        " UNION SELECT account_id FROM memory_entries WHERE source_line = :m"
        " UNION SELECT a.creator_developer_id FROM memory_foreign_runs r JOIN agents a ON a.did = r.agent_did WHERE r.message_id = :m) "
        "ORDER BY account_id"), {"c": conversation_id, "m": message_id})).all()]
    for account in accounts:
        number = await next_number(db, account)       # first the lock: a copy that is being written waits, or is seen below
        if by_author:
            await _copies_go(db, account, message_id, number)
        own = (sender_ptype == "developer" and sender_id == str(account)) or (sender_ptype == "agent" and bool((await db.execute(
            text("SELECT 1 FROM agents WHERE did = :d AND creator_developer_id = :a"), {"d": sender_id, "a": account})).first()))
        if not own:
            await _take_out(db, account, message_id, [(x, at) for x, at in said if x], number)
    await db.execute(text("DELETE FROM memory_foreign_runs WHERE message_id = :m"), {"m": message_id})


async def _copies_go(db: Any, account: int, message_id: str, number: int) -> None:
    """The versions the platform copied from the line lose their words. Where one stands, the version before stands again, as in
    taking back; without one the entry is erased."""
    await db.execute(text("DELETE FROM memory_versions WHERE source_line = :m AND copied AND entry_id IN "
                          "(SELECT id FROM memory_entries WHERE account_id = :a)"), {"a": account, "m": message_id})
    rows = (await db.execute(text("SELECT * FROM memory_entries WHERE account_id = :a AND source_line = :m AND copied "
                                  "AND status <> 'erased' ORDER BY id FOR UPDATE"), {"a": account, "m": message_id})).mappings().all()
    erase = []
    for e in (_row(x) for x in rows):
        old = None if e["status"] == "waits" else await _before(db, e["id"])
        if old is None:
            erase.append(e["id"])
            continue
        await _restore(db, e, old, number)
        await _forget_asked(db, [e["id"]])
    if erase:
        await erase_entries(db, account, erase, "line erased", number)


_OWNERS_WORDS = "(COALESCE({t}.author, '') = 'owner' OR {t}.confirmed_by IS NOT NULL)"     # a yes given for the owner is the owner's


async def _stood_before(db: Any, account: int, moment: datetime) -> set:
    """The runs that are not a line's words: what stood in the memory before `moment`, what the owner wrote or a yes was given
    to, and what the owner had said in a room by then."""
    found: set = set()
    values = {"a": account, "s": moment}
    for title, body in (await db.execute(text(
            f"SELECT e.title, e.body FROM memory_entries e WHERE e.account_id = :a AND e.body IS NOT NULL "
            f"AND (e.written_at < :s OR {_OWNERS_WORDS.format(t='e')}) UNION ALL "
            f"SELECT v.title, v.body FROM memory_versions v JOIN memory_entries e ON e.id = v.entry_id WHERE e.account_id = :a "
            f"AND v.body IS NOT NULL AND (v.changed_at < :s OR {_OWNERS_WORDS.format(t='v')})"), values)).all():
        found |= mt.hashes(body) | mt.hashes(title or "")
    return found | {r[0] for r in (await db.execute(text(
        "SELECT r.run FROM memory_foreign_runs r JOIN agents a ON a.did = r.agent_did "
        "WHERE a.creator_developer_id = :a AND r.own AND r.at <= :s"), values)).all()}


# what an erased line's words may be cut out of, and the two writes; each statement names its table itself
_ENTRIES_SINCE = ("SELECT t.id AS entry, 0 AS version, t.title, t.body, t.source, t.source_line, t.marks FROM memory_entries t "
                  "WHERE t.account_id = :a AND t.body IS NOT NULL AND t.written_at >= :s AND NOT " + _OWNERS_WORDS.format(t="t"))
_VERSIONS_SINCE = ("SELECT t.entry_id AS entry, t.version, t.title, t.body, t.source, t.source_line, t.marks FROM memory_versions t "
                   "JOIN memory_entries e ON e.id = t.entry_id WHERE e.account_id = :a AND t.body IS NOT NULL AND t.changed_at >= :s "
                   "AND NOT " + _OWNERS_WORDS.format(t="t"))
_CUT_ENTRY = ("UPDATE memory_entries SET title = :t, body = :b, source = :src, marks = CAST(:m AS JSONB), number = :n, "
              "updated_at = now() WHERE id = :i RETURNING lane_id")
_CUT_VERSION = ("UPDATE memory_versions SET title = :t, body = :b, source = :src, marks = CAST(:m AS JSONB) "
                "WHERE entry_id = :i AND version = :v")


async def _take_out(db: Any, account: int, message_id: str, said: Sequence[Tuple[str, datetime]], number: int) -> None:
    texts = [x for x, _at in said]
    theirs = set().union(set(), *(mt.hashes(x) for x in texts))
    named = (await db.execute(text(
        "SELECT 1 FROM memory_entries WHERE account_id = :a AND source_line = :m UNION ALL SELECT 1 FROM memory_versions v "
        "JOIN memory_entries e ON e.id = v.entry_id WHERE e.account_id = :a AND v.source_line = :m LIMIT 1"),
        {"a": account, "m": message_id})).first()
    if not theirs and not named:      # a short line that no entry names: nothing can be found, and an erased account erases many
        return
    if theirs:
        theirs = set()
        for value, appeared in said:          # words an edit brought count from that edit, not from the line's first day
            theirs |= mt.hashes(value) - await _stood_before(db, account, appeared)
    first = min(at for _x, at in said) if said else now()

    for entries, statement in ((True, _ENTRIES_SINCE), (False, _VERSIONS_SINCE)):
        rows = (await db.execute(text(statement), {"a": account, "s": first})).mappings().all()
        for found in rows:
            row = _row(found)
            new, spans = {}, {}
            for field in ("title", "body", "source"):
                value = row[field] or ""
                cuts = mt.spans_of(value, theirs)
                if row["source_line"] == message_id and field != "source":       # it names the line: however short the words
                    cuts = mt.merged(cuts + [s for x in texts for s in mt.phrase_spans(value, x)])
                spans["text" if field == "body" else field] = cuts
                new[field] = mt.cut(value, cuts) if cuts else row[field]
            if not any(spans.values()):
                continue
            marks = []
            for field, a, b in row["marks"] or []:
                stands = mt.after_cut(a, b, spans.get(field, []))
                if stands:
                    marks.append([field, *stands])
            head = " ".join((row["body"] or "").splitlines()[0].split()) if row["body"] else ""
            if spans["text"] and row["title"] and head.startswith(row["title"]):      # a title made of the text is made anew,
                new["title"] = " ".join(new["body"].splitlines()[0].split())[:TITLE_FROM_BODY]      # with the marks of its words
                marks = [m for m in marks if m[0] != "title"]
                marks += [["title", a, min(b, len(new["title"]))] for f, a, b in marks if f == "text" and a < len(new["title"])]
            done = await db.execute(text(_CUT_ENTRY if entries else _CUT_VERSION),
                                    {"t": new["title"], "b": new["body"], "src": new["source"], "m": json.dumps(marks) if marks else None,
                                     "i": row["entry"], **({"n": number} if entries else {"v": row["version"]})})
            if entries:      # what was cut out of the entry goes out of the search too
                await memory_search.index(db, row["entry"], done.scalar_one(), new["title"], new["body"])
            await _forget_asked(db, [row["entry"]])
