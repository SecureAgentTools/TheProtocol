"""V0692 92-M4: what the owner's page of the memory reads (design 3.2, 3.6, 3.7).

The acts are 92-M2's (services/memory_store.py, routers/memory.py); here only reading, for the account's owner, signed in. A
stranger's line, or the line a proposal gives as its reason, is shown only where the owner, or an agent of the account that can
act, sits in its room. Only the try of a take-back runs an act, inside a savepoint that is always rolled back.
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Dict, Iterable, List, Mapping, Optional

from sqlalchemy import bindparam, text

from . import chat_service as cs, memory_brief, memory_rights as mr, memory_store as ms, memory_text as mt
from .memory_rights import Who

WORDS_MOST = 500            # of a stranger's line or a reason, as the page shows it
ROWS_MOST = 100             # of a list the page does not page

# the agents of an account that can act (as routers/developers.owner_mint_refusal refuses the others)
_CAN_ACT = ("a.status = 'active' AND COALESCE(a.enforcement_status, 'active') NOT IN ('suspended', 'revoked')")
_HELD = "(e.status = 'force' OR (e.status = 'waits' AND e.expires_at > now()))"
_ENTRY = ("SELECT e.*, l.name AS lane_name, l.agent_did AS lane_agent, l.rules AS lane_rules FROM memory_entries e "
          "JOIN memory_lanes l ON l.id = e.lane_id ")

# why the named agent may not answer a proposal, by the sentence memory_rights.stays_the_owners says (a test holds the two together)
WHY_CODES = {"you wrote it yourself": "own_writing", "it quotes a stranger": "stranger", "it holds the owner's own words": "owner_words",
             "the owner wrote or confirmed what it would replace": "owner_confirmed"}


def _iso(value: Optional[datetime]) -> Optional[str]:
    return value.isoformat() if value else None


def _decoded(found: Mapping[str, Any]) -> Dict[str, Any]:
    """ms._row, and a lane's rules that came beside an entry."""
    out = ms._row(found)
    if isinstance(out.get("lane_rules"), str):
        out["lane_rules"] = json.loads(out["lane_rules"])
    return out


async def _rows(db: Any, sql: str, **values: Any) -> List[Dict[str, Any]]:
    return [_decoded(r) for r in (await db.execute(text(sql), values)).mappings().all()]


async def names_of(db: Any, dids: Iterable[Optional[str]]) -> Dict[str, str]:
    """DID → the name a page shows; a DID without one stands as itself."""
    dids = sorted({d for d in dids if d and d != "owner"})
    keys = {d: cs.principal_key("agent", d) for d in dids}
    found = await cs.display_names(db, list(keys.values())) if keys else {}
    return {d: found.get(k) or d for d, k in keys.items()}


def _who(did: Optional[str], names: Mapping[str, str]) -> Optional[Dict[str, Any]]:
    """`owner` stays "owner" (the page says "you"); an agent comes with its DID and name."""
    if not did:
        return None
    return {"did": None if did == "owner" else did, "owner": did == "owner", "name": None if did == "owner" else names.get(did, did)}


async def agents_of(db: Any, account: int) -> List[Dict[str, Any]]:
    """The account's agents that can act, and any other that still holds a right (so that it can be taken away)."""
    rows = await _rows(db, f"""
        SELECT a.did, ({_CAN_ACT}) AS active FROM agents a WHERE a.creator_developer_id = :a AND (({_CAN_ACT})
            OR EXISTS (SELECT 1 FROM memory_rights r WHERE r.account_id = :a AND r.agent_did = a.did AND r.revoked_at IS NULL))
        ORDER BY a.did""", a=account)
    names = await names_of(db, [r["did"] for r in rows])
    return sorted([{"did": r["did"], "name": names[r["did"]], "active": bool(r["active"])} for r in rows], key=lambda a: a["name"].lower())


async def named_agent(db: Any, account: int) -> Optional[Dict[str, Any]]:
    """The one agent that may say yes today: an active agent of the account with a naming whose end lies ahead."""
    rows = await _rows(db, """
        SELECT r.lane_id, l.name AS lane_name, r.agent_did, r.confirms, r.yes_until FROM memory_rights r
        JOIN memory_lanes l ON l.id = r.lane_id
        JOIN agents a ON a.did = r.agent_did AND a.creator_developer_id = r.account_id AND a.status = 'active'
        WHERE r.account_id = :a AND r.revoked_at IS NULL AND r.confirms IS NOT NULL AND r.yes_until > now()
        ORDER BY r.agent_did, l.name""", a=account)
    if not rows:
        return None
    did = rows[0]["agent_did"]
    mine = [r for r in rows if r["agent_did"] == did]
    count = (await db.execute(text(
        "SELECT (SELECT count(*) FROM memory_entries WHERE account_id = :a AND confirmed_by = :d) + "
        "(SELECT count(*) FROM memory_versions v JOIN memory_entries e ON e.id = v.entry_id WHERE e.account_id = :a "
        "AND v.confirmed_by = :d)"), {"a": account, "d": did})).scalar()
    return {"agent": did, "name": (await names_of(db, [did]))[did], "lanes": [{"id": r["lane_id"], "name": r["lane_name"]} for r in mine],
            "kinds": sorted({k for r in mine for k in r["confirms"]}), "until": _iso(max(r["yes_until"] for r in mine)),
            "said_yes": int(count or 0)}


async def overview(db: Any, account: int) -> Dict[str, Any]:
    """The lanes with what stands in them, who may use each, the limits, the agents and who says yes."""
    lanes = await ms.lanes(db, account)
    counts: Dict[str, Dict[str, int]] = {}
    for r in await _rows(db, f"SELECT e.lane_id, e.kind, e.status, count(*) AS n FROM memory_entries e WHERE e.account_id = :a "
                             f"AND {_HELD} GROUP BY e.lane_id, e.kind, e.status", a=account):
        got = counts.setdefault(r["lane_id"], {**dict.fromkeys(mr.KINDS, 0), "waiting": 0})
        if r["status"] == "waits":
            got["waiting"] += r["n"]
        else:
            got[r["kind"]] += r["n"]
    changed = {r["lane_id"]: r for r in await _rows(
        db, "SELECT DISTINCT ON (lane_id) lane_id, author, updated_at FROM memory_entries WHERE account_id = :a "
            "AND status <> 'erased' ORDER BY lane_id, updated_at DESC, id DESC", a=account)}
    rights = await _rows(db, "SELECT * FROM memory_rights WHERE account_id = :a AND revoked_at IS NULL", a=account)
    agents = await agents_of(db, account)
    names = await names_of(db, [a["did"] for a in agents] + [c["author"] for c in changed.values()]
                           + [ln["agent_did"] for ln in lanes] + [r["agent_did"] for r in rights])
    out = []
    for ln in lanes:
        use = []
        if ln["agent_did"]:
            use.append({"did": ln["agent_did"], "name": names.get(ln["agent_did"], ln["agent_did"]), "own": True,
                        "read": True, "add": True, "change": True, "until": None})
        for r in rights:
            if r["lane_id"] == ln["id"] and mr.holds(r) and r["agent_did"] != ln["agent_did"] and (
                    r["can_read"] or r["can_add"] or r["can_change"]):
                use.append({"did": r["agent_did"], "name": names.get(r["agent_did"], r["agent_did"]), "own": False,
                            "read": r["can_read"], "add": r["can_add"], "change": r["can_change"], "until": _iso(r["until"])})
        held = counts.get(ln["id"], {**dict.fromkeys(mr.KINDS, 0), "waiting": 0})
        last = changed.get(ln["id"])
        out.append({"id": ln["id"], "name": ln["name"], "agent": ln["agent_did"], "role": ln["role"], "rules": ln["rules"],
                    "counts": {k: held[k] for k in mr.KINDS}, "waiting": held["waiting"],
                    "changed_at": _iso(last["updated_at"]) if last else None, "changed_by": _who(last["author"], names) if last else None,
                    "may_use": use})
    entries = sum(sum(c.values()) for c in counts.values())
    return {"lanes": out, "waiting": sum(c["waiting"] for c in counts.values()), "agents": agents, "named": await named_agent(db, account),
            "limits": {"lanes": {"used": len(lanes), "most": ms.max_lanes()}, "entries": {"used": entries, "most": ms.max_entries()}}}


# ── a line of a room, beside a mark or as a proposal's reason ────────────────

async def lines_shown(db: Any, account: int, ids: Iterable[str]) -> Dict[str, Dict[str, Any]]:
    """{message id: {by, room, at, words}} of the lines that still stand in a room where the owner or an agent of the account
    that can act holds a seat today. Any other line is not named at all."""
    ids = sorted({str(i) for i in ids if i})
    if not ids:
        return {}
    rows = await _rows_in(db, f"""
        SELECT m.id, m.sender_ptype, m.sender_id, m.body, m.created_at, c.title, c.kind FROM chat_messages m
        JOIN conversations c ON c.id = m.conversation_id
        WHERE m.id IN :ids AND m.deleted_at IS NULL AND m.erased_at IS NULL AND m.body IS NOT NULL AND EXISTS (
            SELECT 1 FROM conversation_participants p LEFT JOIN agents a ON a.did = p.agent_did
            WHERE p.conversation_id = m.conversation_id AND p.state = 'active' AND (
                (p.ptype = 'developer' AND p.developer_id = :a)
                OR (p.ptype = 'agent' AND a.creator_developer_id = :a AND {_CAN_ACT})))""", ids=ids, a=account)
    rows = [r for r in rows if r["sender_ptype"] in ("developer", "agent", "remote")]     # a line somebody said
    keys = {r["id"]: cs.principal_key(r["sender_ptype"], r["sender_id"]) for r in rows}
    names = await cs.display_names(db, list(keys.values())) if keys else {}
    return {r["id"]: {"by": names.get(keys[r["id"]]) or r["sender_id"], "room": r["title"], "at": _iso(r["created_at"]),
                      "words": r["body"][:WORDS_MOST], "cut": len(r["body"]) > WORDS_MOST, "own": await _is_own(db, account, r)}
            for r in rows}


async def _is_own(db: Any, account: int, line: Mapping[str, Any]) -> bool:
    """Whether the owner or an agent of the account said the line."""
    if line["sender_ptype"] == "developer":
        return line["sender_id"] == str(account)
    if line["sender_ptype"] != "agent":
        return False
    return bool((await db.execute(text("SELECT 1 FROM agents WHERE did = :d AND creator_developer_id = :a"),
                                  {"d": line["sender_id"], "a": account})).scalar())


async def _rows_in(db: Any, sql: str, *, ids: List[str], **values: Any) -> List[Dict[str, Any]]:
    got = await db.execute(text(sql).bindparams(bindparam("ids", expanding=True)), {"ids": ids, **values})
    return [dict(r) for r in got.mappings().all()]


def _marked_runs(e: Mapping[str, Any]) -> set:
    runs: set = set()
    for field, start, end in e.get("marks") or []:
        runs |= mt.hashes(((e.get("title") if field == "title" else e.get("body")) or "")[start:end])
    return runs


async def stranger_lines(db: Any, account: int, entries: List[Mapping[str, Any]]) -> Dict[int, Dict[str, Any]]:
    """{entry id: the stranger's line} for the marked entries whose line is still known and may be shown. The line a write
    named as its source is the stranger's line where it was a stranger's; else the line that shares the most marked words."""
    marked = {e["id"]: e for e in entries if e.get("marks")}
    if not marked:
        return {}
    runs = {i: _marked_runs(e) for i, e in marked.items()}
    wanted = sorted(set().union(*runs.values()))
    found: Dict[str, set] = {}
    if wanted:
        rows = await db.execute(text(
            "SELECT message_id, run FROM memory_foreign_runs WHERE NOT own AND run IN :r AND agent_did IN "
            "(SELECT did FROM agents WHERE creator_developer_id = :a)").bindparams(bindparam("r", expanding=True)),
            {"r": wanted, "a": account})
        for message_id, run in rows.all():
            found.setdefault(message_id, set()).add(run)
    lines = await lines_shown(db, account, list(found) + [e["source_line"] for e in marked.values()])
    out: Dict[int, Dict[str, Any]] = {}
    for i, e in marked.items():
        best = sorted((m for m in found if m in lines and found[m] & runs[i]), key=lambda m: (-len(found[m] & runs[i]), lines[m]["at"], m))
        if best:
            out[i] = lines[best[0]]
        elif not e.get("copied") and _covers_whole(e) and e.get("source_line") in lines and not lines[e["source_line"]]["own"]:
            out[i] = lines[e["source_line"]]
    return out


def _covers_whole(e: Mapping[str, Any]) -> bool:
    """A stranger's line named as the source marks all of the entry (memory_store.write): the whole text is one span."""
    body = e.get("body") or ""
    return any(field == "text" and start == 0 and end >= len(body) for field, start, end in e.get("marks") or [])


# ── one lane, one entry ──────────────────────────────────────────────────────

async def _shown_entries(db: Any, account: int, entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """ms.shown with what the page needs beside it: names, when the yes was given, what it rests on, whether to check it first,
    the stranger's line beside a mark."""
    names = await names_of(db, [e["author"] for e in entries] + [e["confirmed_by"] for e in entries])
    rests = sorted({x for e in entries for x in e["rests_on"] or []})
    titles: Dict[int, Dict[str, Any]] = {}
    if rests:
        for r in (await db.execute(text("SELECT id, title, status, marks FROM memory_entries WHERE account_id = :a AND id IN :i"
                                        ).bindparams(bindparam("i", expanding=True)), {"a": account, "i": rests})).all():
            titles[r[0]] = {"title": None if r[3] else r[1], "marked": bool(r[3]), "stands": r[2] == "force"}
    check = set(await memory_brief._check_first(db, account, entries))
    lines = await stranger_lines(db, account, entries)
    out = []
    for e in entries:
        got = ms.shown(e)
        got.update(role=e.get("role"), author=_who(e["author"], names), confirmed=_who(e["confirmed_by"], names),
                   confirmed_at=_iso(e.get("confirmed_at")), written_at=_iso(e.get("written_at")),
                   expires_at=_iso(e.get("expires_at")) if got["status"] == "waits" else None,
                   check_first=got["status"] == "in force" and got["id"] in check,
                   rests=[{"id": f"e{x}", **titles.get(x, {"title": None, "marked": False, "stands": False})} for x in e["rests_on"] or []],
                   line=lines.get(e["id"]))
        out.append(got)
    return out


async def lane_view(db: Any, account: int, lane: Mapping[str, Any]) -> Dict[str, Any]:
    """The lane, what stands in it or waits, what an administrator looked at last, and who may use it."""
    rows = await _rows(db, _ENTRY + f"WHERE e.lane_id = :l AND e.account_id = :a AND {_HELD} ORDER BY e.id DESC",
                       l=lane["id"], a=account)
    look = (await db.execute(text(
        "SELECT reader, at FROM memory_reads WHERE account_id = :a AND lane_id = :l AND as_admin AND NOT names_only "
        "ORDER BY at DESC, id DESC LIMIT 1"), {"a": account, "l": lane["id"]})).first()
    admins = await _admins(db, [look[0]] if look else [])
    names = await names_of(db, [lane["agent_did"]])
    return {"lane": {"id": lane["id"], "name": lane["name"], "agent": lane["agent_did"], "role": lane["role"], "rules": lane["rules"],
                     "agent_name": names.get(lane["agent_did"]) if lane["agent_did"] else None},
            "entries": await _shown_entries(db, account, rows),
            "looked": {"by": admins.get(look[0], look[0]), "at": _iso(look[1])} if look else None}


async def entry_view(db: Any, account: int, number: int) -> Optional[Dict[str, Any]]:
    """One entry with all its versions. An erased one is gone in all of them."""
    rows = await _rows(db, _ENTRY + "WHERE e.id = :i AND e.account_id = :a AND e.status <> 'erased'", i=number, a=account)
    if not rows:
        return None
    (now,) = await _shown_entries(db, account, rows)
    older = await _rows(db, "SELECT * FROM memory_versions WHERE entry_id = :i ORDER BY version DESC", i=number)
    names = await names_of(db, [v["author"] for v in older] + [v["confirmed_by"] for v in older])
    lines = await stranger_lines(db, account, [{**v, "id": v["version"]} for v in older])
    reason = await lines_shown(db, account, [rows[0]["source_line"]] if rows[0]["source_line"] else [])
    now["reason"] = reason.get(rows[0]["source_line"]) if rows[0]["source_line"] else None
    return {"entry": now,
            "versions": [{"version": v["version"], "title": v["title"], "text": v["body"], "author": _who(v["author"], names),
                          "confirmed": _who(v["confirmed_by"], names), "confirmed_at": _iso(v["confirmed_at"]),
                          "written_at": _iso(v["changed_at"]), "taken_back": bool(v["taken_back"]), "marked": bool(v["marks"]),
                          "marks": v["marks"] or [], "line": lines.get(v["version"])} for v in older]}


# ── what waits for a yes ─────────────────────────────────────────────────────

async def why_only_you(db: Any, account: int, named: Optional[str], proposal: Mapping[str, Any], target: Optional[Mapping[str, Any]]
                       ) -> Optional[str]:
    """A code that says why the named agent may not answer this proposal; None where it may, or where no agent is named."""
    if not named:
        return None
    lane = (await db.execute(text("SELECT * FROM memory_lanes WHERE id = :i AND account_id = :a"),
                             {"i": proposal["lane_id"], "a": account})).mappings().first()
    if lane is None:
        return "not_named_here"
    lane = ms._row(lane)
    agent = Who(account, named)
    grant = (await ms.grants(db, account, named)).get(lane["id"])
    if mr.own_lane(agent, lane):
        return "own_lane"
    if not mr.may_confirm(agent, lane, grant, proposal["kind"]):
        return "not_named_here"
    why = mr.stays_the_owners(agent, author=proposal["author"], marked=bool(proposal["marks"]), target=target, copied=proposal["copied"])
    return WHY_CODES.get(why, "not_named_here") if why else None


async def waiting_view(db: Any, account: int, only: Optional[int] = None) -> List[Dict[str, Any]]:
    """What waits for a yes, oldest first, each with what it would replace beside it, the line it gives as its reason and, while
    an agent is named, why that one may not answer. `only` narrows to one proposal."""
    rows = await _rows(db, _ENTRY + "WHERE e.account_id = :a AND e.status = 'waits' AND e.expires_at > now() "
                              "AND (CAST(:i AS BIGINT) IS NULL OR e.id = CAST(:i AS BIGINT)) ORDER BY e.created_at, e.id",
                       a=account, i=only)
    named = await named_agent(db, account)
    lines = await lines_shown(db, account, [r["source_line"] for r in rows])
    shown = await _shown_entries(db, account, rows)
    out = []
    for p, got in zip(rows, shown):
        old = None
        if p["replaces"]:
            found = await _rows(db, _ENTRY + "WHERE e.id = :i AND e.account_id = :a", i=p["replaces"], a=account)
            old = found[0] if found else None
        why = await why_only_you(db, account, named["agent"] if named else None, p, old)
        got.update(plain=p["source"] == "plain model", reason=lines.get(p["source_line"]), only_you=why,
                   named=named["name"] if named else None, until=_iso(p["expires_at"]),
                   old=(await _shown_entries(db, account, [old]))[0] if old else None)
        out.append(got)
    return out


# ── the other lists ──────────────────────────────────────────────────────────

async def confirmed(db: Any, account: int) -> Dict[str, Any]:
    """What an agent said yes to and what stands: in force or waiting, with its name on it."""
    rows = await _rows(db, _ENTRY + f"WHERE e.account_id = :a AND {_HELD} AND e.confirmed_by IS NOT NULL "
                              "AND e.confirmed_by <> 'owner' ORDER BY e.confirmed_at DESC NULLS LAST, e.id DESC "
                              f"LIMIT {ROWS_MOST}", a=account)
    return {"entries": await _shown_entries(db, account, rows)}


async def unopened(db: Any, account: int) -> Dict[str, Any]:
    """What no session opened for the longest time, never opened first. Rules and states load by themselves, so only decisions
    and lessons, which a session opens on purpose, are in it."""
    rows = await _rows(db, "SELECT e.*, l.name AS lane_name, l.agent_did AS lane_agent, l.rules AS lane_rules, "
                           "max(r.at) AS opened_at FROM memory_entries e JOIN memory_lanes l ON l.id = e.lane_id "
                           "LEFT JOIN memory_reads r ON r.entry_id = e.id AND NOT r.as_admin "
                           "WHERE e.account_id = :a AND e.status = 'force' AND e.kind IN ('decision', 'lesson') "
                           "GROUP BY e.id, l.name, l.agent_did, l.rules "
                           f"ORDER BY (max(r.at) IS NOT NULL), COALESCE(max(r.at), e.created_at), e.id LIMIT {ROWS_MOST}", a=account)
    opened = {r["id"]: (r.pop("opened_at"), r["created_at"]) for r in rows}
    shown = await _shown_entries(db, account, rows)
    for e, got in zip(rows, shown):
        at, created = opened[e["id"]]
        got.update(opened_at=_iso(at), since=_iso(at or created))
    return {"entries": shown}


async def _admins(db: Any, readers: Iterable[str]) -> Dict[str, str]:
    """"admin:<id>" → the administrator's name."""
    ids = sorted({r.split(":", 1)[1] for r in readers if r.startswith("admin:")})
    keys = {i: cs.principal_key("developer", int(i)) for i in ids if i.isdigit()}
    names = await cs.display_names(db, list(keys.values())) if keys else {}
    return {f"admin:{i}": names.get(k) or f"admin {i}" for i, k in keys.items()}


async def looks(db: Any, account: int) -> Dict[str, Any]:
    """Every look an administrator of the network took, newest first, one look a row."""
    rows = (await db.execute(text(
        "SELECT r.reader, r.at, l.name, r.names_only, r.lane_id FROM memory_reads r LEFT JOIN memory_lanes l ON l.id = r.lane_id "
        f"WHERE r.account_id = :a AND r.as_admin ORDER BY r.at DESC, r.id DESC LIMIT {ROWS_MOST}"), {"a": account})).all()
    names = await _admins(db, [r[0] for r in rows])
    return {"looks": [{"by": names.get(r[0], r[0]), "at": _iso(r[1]), "lane": r[2], "lane_id": r[4], "names_only": r[3]} for r in rows]}


# ── taking back, tried first ─────────────────────────────────────────────────

async def take_back_try(db: Any, owner: Who, *, since: datetime, author: Optional[str] = None,
                        confirmed_by: Optional[str] = None) -> Dict[str, Any]:
    """What a take-back would do, and nothing done: it runs inside a savepoint that is always rolled back."""
    savepoint = await db.begin_nested()
    try:
        would = await ms.take_back(db, owner, since=since, author=author, confirmed_by=confirmed_by)
    finally:
        await savepoint.rollback()
    ids = [int(x[1:]) for x in would["restored"] + would["closed"]]
    entries: List[Dict[str, Any]] = []
    if ids:
        got = await db.execute(text(_ENTRY + "WHERE e.account_id = :a AND e.id IN :i ORDER BY e.updated_at DESC, e.id DESC"
                                    ).bindparams(bindparam("i", expanding=True)), {"a": owner.account, "i": ids})
        entries = await _shown_entries(db, owner.account, [_decoded(r) for r in got.mappings().all()])
    back = set(would["restored"])
    for e in entries:
        e["effect"] = "restored" if e["id"] in back else "closed"
    return {"restored": len(would["restored"]), "closed": len(would["closed"]),
            "kinds": {k: sum(1 for e in entries if e["kind"] == k) for k in mr.KINDS},
            **({"over_the_ceiling": would["over_the_ceiling"]} if would.get("over_the_ceiling") else {}), "entries": entries}
