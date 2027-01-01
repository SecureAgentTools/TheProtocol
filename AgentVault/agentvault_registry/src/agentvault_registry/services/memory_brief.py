"""V0692 92-M2: the brief a session gets first (design 3.3), whole or only what changed since its last mark.

The order: the role, the rules, the own state, what fits the task (the search's, a later piece), the states of the shared lanes,
then titles. When it gets too long the end goes first; role and rules are never cut (the ceiling is checked where they grow).
By themselves load only rules in force and states of the account's own; all else, decisions too, is a title to open on purpose.
A marked entry never binds and never loads by itself, save the own state, which loads without the stranger's words.
The mark is read before the entries: what is committed in between comes again with the next call, never not at all.
"""
from __future__ import annotations

import json
import re
from datetime import timedelta
from typing import Any, Dict, List, Mapping, Optional

from sqlalchemy import bindparam, text

from . import agent_roles as ar, chat_board, chat_service as cs, memory_roles
from . import memory_rights as mr, memory_search, memory_store as ms, memory_text as mt
from .memory_rights import Who

SIZES = ar.SIZES            # size: (role and rules at most, own state at most); the rest has at least what is left
CUT = " ... [the rest: readMemory {id}]"
TASK_MOST = 5       # entries named for the task at hand, from the search's own ranking


def size_of(max_chars: Optional[int]) -> int:
    wanted = int(max_chars or 20000)
    return max((s for s in SIZES if s <= wanted), default=min(SIZES))


def _length(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str))


def _title(e: Mapping[str, Any], me: str) -> Dict[str, Any]:
    return {"id": f"e{e['id']}", "lane": e["lane_name"], "kind": e["kind"], "by": memory_search.by_of(e["author"], me),
            "title": "words of a stranger" if e["marks"] else e["title"]}


def _without_marks(e: Mapping[str, Any]) -> str:
    return mt.without(e["body"], [(a, b) for field, a, b in e["marks"] or [] if field == "text"])


async def _mark(db: Any, account: int) -> int:
    return (await db.execute(text("SELECT n FROM memory_counters WHERE account_id = :a"), {"a": account})).scalar() or 0


async def _entries(db: Any, account: int, lane_ids: List[str], statuses: str = "('force','waits')") -> List[Dict[str, Any]]:
    if not lane_ids:
        return []
    rows = (await db.execute(text(
        "SELECT e.*, l.name AS lane_name, l.rules AS lane_rules FROM memory_entries e JOIN memory_lanes l ON l.id = e.lane_id "
        f"WHERE e.account_id = :a AND e.lane_id IN :l AND e.status IN {statuses} ORDER BY e.lane_id, e.updated_at DESC, e.id"
    ).bindparams(bindparam("l", expanding=True)), {"a": account, "l": lane_ids})).mappings().all()
    out = []
    for row in rows:
        e = ms._row(row)
        if isinstance(e.get("lane_rules"), str):
            e["lane_rules"] = json.loads(e["lane_rules"])
        out.append(e)
    return out


async def _check_first(db: Any, account: int, loaded: List[Mapping[str, Any]]) -> List[str]:
    """A state past its date, and what rests on an entry that was replaced or closed since."""
    refs = sorted({x for e in loaded for x in e["rests_on"] or []})
    under = {}
    if refs:
        under = {r[0]: (r[1], r[2]) for r in (await db.execute(text(
            "SELECT id, status, updated_at FROM memory_entries WHERE account_id = :a AND id IN :i"
        ).bindparams(bindparam("i", expanding=True)), {"a": account, "i": refs})).all()}
    out = []
    for e in loaded:
        days = (e.get("lane_rules") or {}).get("check_after_days", 3)
        old = e["kind"] == "state" and e["updated_at"] < ms.now() - timedelta(days=days)
        moved = any(x not in under or under[x][0] != "force" or under[x][1] > e["updated_at"] for x in e["rests_on"] or [])
        if old or moved:
            out.append(f"e{e['id']}")
    return sorted(out, key=lambda i: int(i[1:]))


async def _only_ours(db: Any, account: int, conversation: Any) -> bool:
    """Whether nobody outside the account can write this room's board: its organization's owners and the editors named."""
    owners = [r[0] for r in (await db.execute(text(
        "SELECT owner_id FROM organizations WHERE id = :o AND owner_id IS NOT NULL UNION "
        "SELECT developer_id FROM organization_members WHERE organization_id = :o AND is_active AND lower(role) = 'owner'"),
        {"o": conversation.org_id})).all()]
    if any(int(o) != account for o in owners):
        return False
    for key in conversation.board_editors or []:
        kind, _, ident = str(key).partition(":")
        if kind == "dev" and ident == str(account):
            continue
        if kind == "agt" and (await db.execute(text("SELECT 1 FROM agents WHERE lower(did) = :d AND creator_developer_id = :a"),
                                               {"d": ident.lower(), "a": account})).first():
            continue
        return False
    return True


async def _boards(db: Any, who: Who, names: List[str]) -> List[Dict[str, Any]]:
    """The status boards a role names, by their rooms' names, in the rooms the agent sits in. A board loads by itself only
    where nobody outside the account can write it; else the room is named, to be read on purpose."""
    out: List[Dict[str, Any]] = []
    actor = cs.Actor("agent", agent_did=who.agent)
    for name in names:
        rows = (await db.execute(text(
            "SELECT c.id FROM conversations c JOIN conversation_participants p ON p.conversation_id = c.id "
            "WHERE p.ptype = 'agent' AND p.agent_did = :d AND p.state = 'active' AND lower(c.title) = lower(:n) "
            "ORDER BY c.id LIMIT 3"), {"d": who.agent, "n": name})).all()
        for (cid,) in rows:
            try:
                board = await chat_board.read_board(db, cid, actor)
                conversation = await cs._get_conversation(db, cid)
            except cs.ChatError:
                continue
            if not board["text"]:
                continue
            if await _only_ours(db, who.account, conversation):
                out.append({"room": name, "id": cid, "text": board["text"]})
            else:
                out.append({"room": name, "id": cid, "open": "others can edit this board: read it on purpose"})
    return out


async def brief(db: Any, who: Who, *, role: Optional[str] = None, max_chars: Optional[int] = None, mark: Optional[str] = None,
                task: Optional[str] = None) -> Dict[str, Any]:
    """`task`: what the session is about to do; the entries that fit it are named by their titles, from the search's ranking."""
    me = who.agent
    every = await ms.lanes(db, who.account)
    grants = await ms.grants(db, who.account, me)
    own = {ln["role"]: ln for ln in every if ln["agent_did"] == me}
    wanted = ms.role_name(role) if role else None
    version = await memory_roles.current(db, me)
    definition = None
    if version:                                                                 # the roles of the version in force
        roles = version["roles"]
        if wanted is None and len(roles) == 1:
            wanted = next(iter(roles))
        if wanted not in roles:
            return {"choose_a_role": [{"role": r, "for": roles[r].get("for", "")} for r in sorted(roles)]}
        definition = roles[wanted]
        if wanted not in own:                                                   # its own lane is always there
            await ms.next_number(db, who.account)
            await memory_roles.open_lanes(db, who.account, me, [wanted])
            every = await ms.lanes(db, who.account)
            own = {ln["role"]: ln for ln in every if ln["agent_did"] == me}
    else:
        if own and ((wanted is None and len(own) > 1) or (wanted is not None and wanted not in own)):
            return {"choose_a_role": [{"role": r} for r in sorted(own)]}        # nothing is loaded on a guess
        wanted = wanted or (next(iter(own)) if own else ms.MAIN)
    mine = own.get(wanted)
    others = [ln for ln in every if ln["agent_did"] != me and mr.may(who, ln, grants.get(ln["id"]), "read")]
    if definition is not None:          # a role opens its own lane and those it names, nothing else
        named = set(definition.get("lanes") or [])
        others = [ln for ln in every if ln["name"] in named and ln is not mine and (not mine or ln["id"] != mine["id"])
                  and mr.may(who, ln, grants.get(ln["id"]), "read")]
    lanes = ([mine] if mine else []) + others
    # rules bind, and states load by themselves, in the own lane, in shared lanes read by right and in the other own lanes a
    # role names; of another agent's own lane, and of a lane read only for the yes, there are titles
    bound = {mine["id"]} if mine else set()
    bound |= {ln["id"] for ln in others if ln["agent_did"] == me
              or (ln["agent_did"] is None and mr.reads_by_right(grants.get(ln["id"])))}
    number = await _mark(db, who.account)                                       # before the entries
    rows = await _entries(db, who.account, [ln["id"] for ln in lanes])
    live = [e for e in rows if e["status"] == "force"]
    waiting = sum(1 for e in rows if ms.status_of(e) == "waits") + await memory_roles.count_for(db, who)
    states = [e for e in live if mine and e["lane_id"] == mine["id"] and e["kind"] == "state"]
    binds = [e for e in live if e["kind"] == "rule" and not e["marks"] and e["lane_id"] in bound]
    shared = [e for e in live if e["kind"] == "state" and not e["marks"] and e["lane_id"] in bound
              and not (mine and e["lane_id"] == mine["id"])]
    taken = {e["id"] for e in states + binds + shared}
    fits: List[Dict[str, Any]] = []
    if task:
        ids = await memory_search.find(db, who.account, [ln["id"] for ln in lanes], task, most=TASK_MOST, skip=sorted(taken),
                                       telling=True)
        fits = [ms._row(e) for e in await memory_search.rows_of(db, who.account, ids)]
        taken |= {e["id"] for e in fits}
    titles = sorted((e for e in live if e["id"] not in taken), key=lambda e: (e["updated_at"], e["id"]), reverse=True)

    whole = size_of(max_chars)
    if definition is not None:          # the role says which size; the call may ask for a smaller rest
        whole = min(ar.brief_of(definition), whole)
    cap = SIZES[whole][1]
    head: Dict[str, Any] = {"name": wanted}
    if definition is not None:
        head.update(version=version["version"], text=definition["text"],
                    **({"tools": definition["tools"]} if definition.get("tools") else {}))
    out: Dict[str, Any] = {"you": me, "role": head, "binds": [{"id": f"e{e['id']}", "lane": e["lane_name"], "text": e["body"]}
                                                                       for e in binds],
                           "state": [], "for_this_task": [], "shared_states": [], "titles": [], "changed_lanes": [], "check_first": [],
                           "waiting_for_a_yes": waiting, "left_out": 0, "mark": f"v{number}"}
    since = max((e["updated_at"] for e in states), default=ms.now() - timedelta(days=1))
    out["changed_lanes"] = sorted({e["lane_name"] for e in live if not (mine and e["lane_id"] == mine["id"]) and e["updated_at"] > since})
    out["check_first"] = await _check_first(db, who.account, states + binds + shared)
    used = 0
    for e in states:
        body = _without_marks(e)
        item = {"id": f"e{e['id']}", "version": e["version"], "text": body, **({"marked": True} if e["marks"] else {})}
        room = cap - used
        if room <= 120:
            out["left_out"] += 1
            continue
        if len(body) > room:
            tail = CUT.format(id=item["id"])
            item["text"] = body[:room - len(tail)] + tail
        used += len(item["text"])
        out["state"].append(item)
    full = False
    boards = await _boards(db, who, (definition or {}).get("boards") or [])
    if boards:
        out["boards"] = []
    for name, items in (("for_this_task", [_title(e, me) for e in fits]),
                        ("boards", boards),
                        ("shared_states", [{"id": f"e{e['id']}", "lane": e["lane_name"], "text": e["body"]} for e in shared]),
                        ("titles", [_title(e, me) for e in titles])):
        for item in items:
            if not full and _length(out) + _length(item) + 1 <= whole:
                out[name].append(item)
            else:
                full = True                                                     # the end goes first
                out["left_out"] += 1
    if mark:
        changes = await _changes(db, who, mark, out, lanes, grants, every, bound)
        if changes is not None:
            if definition is not None and await memory_roles.changed_since(db, me, wanted, int(str(mark).strip().lower().lstrip("v"))):
                changes["role"] = version["version"]        # it counts from the next start
            if _length(changes) < _length(out):
                return changes
            # the whole brief is shorter: a running session still has to hear what it must not use any more
            out["gone"] = changes["gone"]
            if "lanes" in changes:
                out["lanes"] = changes["lanes"]
    return out


async def _changes(db: Any, who: Who, mark: str, whole: Mapping[str, Any], lanes: List[Mapping[str, Any]],
                   grants: Mapping[str, Any], every: List[Mapping[str, Any]], bound: set) -> Optional[Dict[str, Any]]:
    """What a running session has to know since `mark`, or None where the mark says nothing."""
    s = str(mark).strip().lower().lstrip("v")
    if not re.fullmatch(r"[0-9]{1,18}", s) or int(s) > int(whole["mark"][1:]):
        return None
    since, me = int(s), who.agent
    now_readable = {ln["id"] for ln in lanes}
    lost_rows = (await db.execute(text(
        "SELECT lane_id, COALESCE(revoked_at, CASE WHEN can_read THEN until ELSE yes_until END) FROM memory_rights "
        "WHERE account_id = :a AND agent_did = :d AND (can_read OR confirms IS NOT NULL) "
        "AND ((revoked_at IS NOT NULL AND number > :n) OR (revoked_at IS NULL AND (CASE WHEN can_read THEN until ELSE yes_until END) "
        "<= now()))"), {"a": who.account, "d": me, "n": since})).all()
    ended = {r[0]: r[1] for r in lost_rows}
    lost = sorted(set(ended) - now_readable - {ln["id"] for ln in every if ln["agent_did"] == me})
    new = {i for i, g in grants.items() if g["number"] > since}      # a lane given since the mark: all of it is news
    rows = await _entries(db, who.account, sorted(now_readable), "('force','closed','erased')")
    changed, gone = [], []
    for e in sorted((e for e in rows if e["number"] > since or (e["lane_id"] in new and e["status"] == "force")),
                    key=lambda e: e["number"]):
        if e["status"] != "force":
            gone.append(f"e{e['id']}")
        elif e["kind"] == "rule" and not e["marks"] and e["lane_id"] in bound:
            changed.append({"id": f"e{e['id']}", "lane": e["lane_name"], "kind": e["kind"], "text": e["body"]})
        elif e["kind"] == "state" and e["lane_id"] in bound and (e["author"] == me or not e["marks"]):
            changed.append({"id": f"e{e['id']}", "lane": e["lane_name"], "kind": e["kind"], "version": e["version"],
                            "text": _without_marks(e)})
        else:
            changed.append(_title(e, me))
    gone += [f"e{e['id']}" for e in await _entries(db, who.account, lost, "('force','waits','closed','erased')")
             if e["created_at"] < ended[e["lane_id"]]]      # what came after the end is not this session's to hear of
    gone += [f"e{r[0]}" for r in (await db.execute(text(      # what went with a deleted lane, for those who could read it
        "SELECT entry_id FROM memory_gone WHERE account_id = :a AND number > :n AND jsonb_exists(readers, :d) ORDER BY entry_id"),
        {"a": who.account, "n": since, "d": me})).all()]
    names = {ln["id"]: ln["name"] for ln in every}
    out = {"mark": whole["mark"], "changed": changed, "gone": gone, "check_first": whole["check_first"],
           "waiting_for_a_yes": whole["waiting_for_a_yes"]}
    if whole["for_this_task"]:          # a new task in a running session: what fits it is news whatever the mark
        out["for_this_task"] = whole["for_this_task"]
    if lost:
        out["lanes"] = {names[i]: "no longer" for i in lost if i in names}
    return out


FOR_TASK = "Fits what you are about to do, open with readMemory:"


def _line(t: Mapping[str, Any]) -> str:
    return f"- {t['id']} {t['kind']} ({t['by']}): {t['title']}"


def as_text(b: Mapping[str, Any]) -> str:
    """The same brief as plain text, for a model that is given text."""
    if "choose_a_role" in b:
        return "Name a role: " + ", ".join(r["role"] + (f" ({r['for']})" if r.get("for") else "") for r in b["choose_a_role"])
    lines: List[str] = []

    def block(title: str, items: List[str]) -> None:
        if items:      # a further line of an entry is set in, so that no entry can write a heading of its own
            lines.extend([title, *("\n    ".join(item.splitlines()) for item in items), ""])
    if "changed" in b:
        if "role" in b:
            lines.extend([f"Your role changed (version {b['role']}): it counts from your next start.", ""])
        block("Changed:", [f"- [{c['id']} {c.get('kind', '')}] {c.get('text') or c.get('title')}" for c in b["changed"]])
        block("Gone, do not use any more:", [f"- {i}" for i in b["gone"]])
        block("No longer yours to read:", [f"- {n}" for n in (b.get("lanes") or {})])
        block(FOR_TASK, [_line(t) for t in b.get("for_this_task", [])])
    else:
        lines.extend([f"You are {b['you']}, role {b['role']['name']}.", ""])
        block("Your role:", [b["role"]["text"]] if b["role"].get("text") else [])
        block("Rules that bind:", [f"- [{r['id']}] {r['text']}" for r in b["binds"]])
        block("Your state:", [f"[{s['id']} v{s['version']}] {s['text']}" for s in b["state"]])
        block(FOR_TASK, [_line(t) for t in b["for_this_task"]])
        block("Status boards:", [f"[{x['room']}] {x.get('text') or x.get('open')}" for x in b.get("boards", [])])
        block("States in shared lanes:", [f"[{s['id']} {s['lane']}] {s['text']}" for s in b["shared_states"]])
        block("Titles, open with readMemory:", [_line(t) for t in b["titles"]])
        if b["left_out"]:
            lines.append(f"{b['left_out']} more left out.")
        block("Gone, do not use any more:", [f"- {i}" for i in b.get("gone", [])])
        block("No longer yours to read:", [f"- {n}" for n in (b.get("lanes") or {})])
    block("Check before you rely on it:", [f"- {i}" for i in b["check_first"]])
    lines.append(f"Waiting for a yes: {b['waiting_for_a_yes']}. Mark: {b['mark']}")
    return "\n".join(lines)
