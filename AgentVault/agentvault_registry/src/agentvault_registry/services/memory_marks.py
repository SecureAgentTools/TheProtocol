"""V0692 92-M2: the lines of an agent's rooms, as far as its memory needs them (design 3.6).

A writer may name a line as its source, and a stranger's words that are copied get a mark. Who a stranger is says the registry's
own word for the speaker (services/chat_speaker): "stranger", or "guest", who is nobody of the household or the organization.
The runs of eight words of such lines are kept 30 days as hashes, read into the table when somebody writes (no job of its own).
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Mapping, Optional

from sqlalchemy import bindparam, text

from . import chat_service as cs, chat_speaker, memory_text as mt
from .memory_rights import Who

DAYS = 30
ROUND = 1000            # lines read at a time
OUTSIDE = ("stranger", "guest")

# The lines of the rooms the agent holds or held a seat in, its own left out, with every former wording: an agent reads a request
# it has not answered, and a line that was edited or taken back may have been read before. Each room has its own "read up to", so
# a room the agent comes to later is read from 30 days back.
_LINES = text(f"""
    SELECT m.id, m.conversation_id, m.sender_ptype, m.sender_id, x.body, m.sent_by_developer_id, m.created_at
    FROM conversation_participants p
    JOIN chat_messages m ON m.conversation_id = p.conversation_id
    LEFT JOIN memory_scans s ON s.agent_did = p.agent_did AND s.conversation_id = p.conversation_id
    JOIN LATERAL (SELECT m.body AS body UNION ALL SELECT e.body_before FROM chat_message_edits e WHERE e.message_id = m.id) x
      ON x.body IS NOT NULL
    WHERE p.ptype = 'agent' AND p.agent_did = :did AND m.erased_at IS NULL AND m.created_at > now() - interval '{DAYS} days'
      AND (s.upto IS NULL OR m.created_at > s.upto OR m.edited_at > s.upto OR m.deleted_at > s.upto)
      AND NOT (m.sender_ptype = 'agent' AND m.sender_id = :did)
    ORDER BY m.created_at, m.id, x.body LIMIT {ROUND} OFFSET :skip""")


async def _relations(db: Any, did: str, lines: List[Dict[str, Any]]) -> None:
    typed = {str(m["id"]): m["sent_by_developer_id"] for m in lines if m.get("sent_by_developer_id") is not None}
    await chat_speaker.mark(db, cs.Actor("agent", agent_did=did), lines, typed)


async def line_of(db: Any, who: Who, message_id: str) -> Optional[Dict[str, Any]]:
    """The line a write names as its source, if the writer may read it: its words, whether a stranger said them, and whether
    they are the account owner's own, said signed in (design 3.6: only those bind at once). A line the platform composes under a
    person's name, such as an approval's, holds somebody else's words and is not the owner's own."""
    seat = ("p.ptype = 'agent' AND p.agent_did = :who" if who.agent else "p.ptype = 'developer' AND p.developer_id = :who")
    row = (await db.execute(text(f"""
        SELECT m.id, m.conversation_id, m.sender_ptype, m.sender_id, m.body, m.sent_by_developer_id, m.sent_with, m.created_at,
               m.kind, m.client_ref, m.origin_registry
        FROM chat_messages m JOIN conversation_participants p ON p.conversation_id = m.conversation_id
        WHERE m.id = :m AND m.deleted_at IS NULL AND m.body IS NOT NULL AND p.state = 'active' AND {seat} LIMIT 1"""),
        {"m": str(message_id), "who": who.agent or who.account})).mappings().first()
    if row is None:
        return None
    line = dict(row)
    line["owners_own"] = (line["sender_ptype"] == "developer" and line["sender_id"] == str(who.account) and line["sent_with"] == "session"
                          and line["kind"] == "text" and line["origin_registry"] is None and not str(line["client_ref"]).startswith("apr"))
    line["fresh"] = line["created_at"] > datetime.now(timezone.utc) - timedelta(days=DAYS)
    line["stranger"] = False
    if who.agent:
        await _relations(db, who.agent, [line])
        line["stranger"] = line.get("sender_relation") in OUTSIDE
    return line


async def scan(db: Any, did: str) -> None:
    """Read what came since the last time into the runs. Runs inside the writer's transaction."""
    await db.execute(text(f"DELETE FROM memory_foreign_runs WHERE agent_did = :d AND at < now() - interval '{DAYS} days'"), {"d": did})
    skip = 0
    while True:
        lines = [dict(r) for r in (await db.execute(_LINES, {"did": did, "skip": skip})).mappings().all()]
        if lines:
            await _relations(db, did, lines)
            rows = [{"d": did, "r": run, "m": str(m["id"]), "own": m.get("sender_relation") == "owner", "at": m["created_at"]}
                    for m in lines if m.get("sender_relation") in OUTSIDE + ("owner",) for run in mt.hashes(m["body"])]
            if rows:
                await db.execute(text("INSERT INTO memory_foreign_runs (agent_did, run, message_id, own, at) "
                                      "VALUES (:d, :r, :m, :own, :at) ON CONFLICT DO NOTHING"), rows)
        if len(lines) < ROUND:
            break
        skip += ROUND
    # a minute's overlap: a line of a transaction that was still open when we read is read the next time
    await db.execute(text("INSERT INTO memory_scans (agent_did, conversation_id, upto) "
                          "SELECT DISTINCT p.agent_did, p.conversation_id, now() - interval '1 minute' FROM conversation_participants p "
                          "WHERE p.ptype = 'agent' AND p.agent_did = :d "
                          "ON CONFLICT (agent_did, conversation_id) DO UPDATE SET upto = EXCLUDED.upto"), {"d": did})


async def _carried(db: Any, account: int) -> set:
    """The runs that stand marked in an entry of the account, now or in an older version: the words stay a stranger's when they
    are copied from the memory itself, by another agent that never saw the line or after the line's 30 days."""
    found: set = set()
    rows = await db.execute(text(
        "SELECT title, body, marks FROM memory_entries WHERE account_id = :a AND marks IS NOT NULL AND body IS NOT NULL "
        "UNION ALL SELECT v.title, v.body, v.marks FROM memory_versions v JOIN memory_entries e ON e.id = v.entry_id "
        "WHERE e.account_id = :a AND v.marks IS NOT NULL AND v.body IS NOT NULL"), {"a": account})
    for title, body, marks in rows.all():
        for field, start, end in (json.loads(marks) if isinstance(marks, str) else marks) or []:
            found |= mt.hashes(((title if field == "title" else body) or "")[start:end])
    return found


async def marks_for(db: Any, who: Who, fields: Mapping[str, str]) -> List[List[Any]]:
    """[[field, from, to]] where an agent's text repeats a stranger's words that neither the owner nor a rule in force used
    first."""
    if who.is_owner:
        return []
    mine = {name: value for name, value in fields.items() if value and mt.hashes(value)}
    if not mine:
        return []
    await scan(db, who.agent)
    wanted = sorted(set().union(*(mt.hashes(v) for v in mine.values())))
    rows = (await db.execute(text(
        "SELECT run, min(at) FILTER (WHERE NOT own) AS theirs, min(at) FILTER (WHERE own) AS ours FROM memory_foreign_runs "
        "WHERE agent_did = :d AND run IN :runs GROUP BY run").bindparams(bindparam("runs", expanding=True)),
        {"d": who.agent, "runs": wanted})).all()
    foreign = {r[0] for r in rows if r[1] is not None and not (r[2] is not None and r[2] <= r[1])}
    foreign |= (await _carried(db, who.account)) & set(wanted)
    if foreign:
        for body, title in (await db.execute(text(
                "SELECT body, title FROM memory_entries WHERE account_id = :a AND status = 'force' AND marks IS NULL "
                "AND (kind = 'rule' OR author = 'owner')"), {"a": who.account})).all():
            foreign -= mt.hashes(body or "") | mt.hashes(title or "")
    return [[name, a, b] for name, value in mine.items() for a, b in mt.spans_of(value, foreign)]
