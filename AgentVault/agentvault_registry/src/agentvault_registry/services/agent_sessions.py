"""V0692 92-SP2: what an owner's sessions are at, for 24 hours.

A program on the owner's machine sends one form for each role of an agent: whether its session works, waits or is closed, and
what it used, in numbers and fixed words. Kept here: the last form of each role, what each role used by the hour (the growth of
the counters from form to form, so a lost form costs nothing and a repeated one counts once), and the changes and calls.
Everything goes 24 hours after it came, and with the agent. The owner reads it; nobody else does.

A form is LATE when a newer one was already kept: it changes no last word and no sum. Its calls are still noted.

No time is kept from the future: a clock that runs ahead counts as now, the same value for as long as it sends the same time.
What an agent reported belongs to the owner it had then: a new owner sees none of it, and the first form under them clears it.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from fastapi import HTTPException
from sqlalchemy import bindparam, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import AgentCard, AgentStatusLine
from . import agent_status_line

KEPT_FOR = timedelta(hours=24)
ROLES_AN_AGENT = 10
ROLES_AN_ACCOUNT = 50
FORMS_A_MINUTE = 10
EVENTS_A_ROLE = 300           # of each kind; the oldest go first
WORDS_BY = ("owner", "order", "other")


def _no(code: int, error: str, message: str) -> HTTPException:
    return HTTPException(code, detail={"error": error, "message": message})


def _moment(value: Any) -> Optional[datetime]:
    """A time out of a row: the drivers give a datetime, a JSON column gives its text."""
    if value is None or isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def _iso(value: Any) -> Optional[str]:
    moment = _moment(value)
    return None if moment is None else moment.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _grown(new: Sequence[float], seen: Optional[Sequence[float]]) -> List[float]:
    return [max(0, n - (seen[i] if seen else 0)) for i, n in enumerate(new)]


def _highest(new: Sequence[float], seen: Optional[Sequence[float]]) -> List[float]:
    return [max(n, seen[i]) if seen else n for i, n in enumerate(new)]


# ── taking a form ────────────────────────────────────────────────────────────

async def _known_agents(db: AsyncSession, owner: int, named: Sequence[str]) -> None:
    """`by` names the owner, an order, somebody else, or an agent of the same owner. A guest is never named."""
    dids = sorted({b for b in named if b not in WORDS_BY})
    if not dids:
        return
    found = (await db.execute(text("SELECT did FROM agents WHERE creator_developer_id = :o AND did IN :d")
                              .bindparams(bindparam("d", expanding=True)), {"o": owner, "d": dids})).all()
    if len(found) != len(dids):
        raise _no(422, "by", f"`by` is one of {', '.join(WORDS_BY)}, or the DID of an agent of the same owner.")


def _held(sent: Any, kept_sent: Any, kept: Any, now: datetime) -> Optional[datetime]:
    """A time as it is kept: at most now. The same time sent again keeps what it got the first time, so a session whose clock
    runs ahead does not look new with every form."""
    moment = _moment(sent)
    if moment is None:
        return None
    return _moment(kept) if kept_sent is not None and moment == _moment(kept_sent) else min(moment, now)


def _late(form: Mapping[str, Any], row: Mapping[str, Any]) -> bool:
    since, opened = _moment(form["since"]), _moment(form.get("opened"))
    kept_since, kept_opened = _moment(row["since"]), _moment(row["opened"])
    if since < kept_since:
        return True
    if opened is None or kept_opened is None:
        return False
    if opened < kept_opened:                       # of a session that ended before the one counted
        return True
    used, seen = form.get("used"), _json(row["used"])
    return since == kept_since and opened == kept_opened and bool(used and seen) and any(u < s for u, s in zip(used, seen))


async def _count(db: AsyncSession, did: str, role: str, form: Mapping[str, Any], row: Optional[Mapping[str, Any]],
                 now: datetime) -> Tuple[Optional[datetime], Optional[list], Optional[list]]:
    """Add what the counters grew by to this hour, and say what is counted now: (session, used, weighed)."""
    kept_opened = _moment(row["opened"]) if row else None
    kept_used, kept_weighed = (_json(row["used"]), _json(row["weighed"])) if row else (None, None)
    opened, used, weighed = _moment(form.get("opened")), form.get("used"), form.get("weighed")
    if opened is None or used is None:             # no session, or one whose numbers are not known: what was counted stands
        return kept_opened, kept_used, kept_weighed
    same = kept_opened is not None and opened == kept_opened and kept_used is not None
    if not same and opened < now - KEPT_FOR:
        # nothing is known of this session, and it is older than what is kept: its numbers hold use from before that
        return opened, used, weighed
    grown = _grown(used, kept_used if same else None)
    heavier: Optional[list] = None
    if weighed is not None and (kept_weighed is not None or not same):
        heavier = _grown(weighed, kept_weighed if same else None)
    if any(grown) or (heavier and any(heavier)):
        hour = now.replace(minute=0, second=0, microsecond=0)
        had = (await db.execute(text("SELECT used, weighed FROM agent_session_hours WHERE agent_did = :d AND role = :r AND hour = :h"),
                                {"d": did, "r": role, "h": hour})).first()
        total, total_w = grown, heavier
        if had is not None:
            before, before_w = _json(had[0]), _json(had[1])
            total = [a + b for a, b in zip(before, grown)]
            total_w = before_w if heavier is None else [a + b for a, b in zip(before_w or [0, 0, 0, 0], heavier)]
        await db.execute(text(
            "INSERT INTO agent_session_hours (agent_did, role, hour, used, weighed) VALUES (:d, :r, :h, CAST(:u AS JSONB), "
            "CAST(:w AS JSONB)) ON CONFLICT (agent_did, role, hour) DO UPDATE SET used = EXCLUDED.used, weighed = EXCLUDED.weighed"),
            {"d": did, "r": role, "h": hour, "u": json.dumps(total), "w": None if total_w is None else json.dumps(total_w)})
    counted_used = _highest(used, kept_used) if same else used
    # the weights are the program's own and may change: what it says now is what the next growth is measured from
    counted_weighed = weighed if weighed is not None else (kept_weighed if same else None)
    return opened, counted_used, counted_weighed


async def _keep_events(db: AsyncSession, did: str, role: str, kind: str) -> None:
    await db.execute(text(
        "DELETE FROM agent_session_events WHERE id IN (SELECT id FROM agent_session_events WHERE agent_did = :d AND role = :r "
        "AND kind = :k ORDER BY at DESC, id DESC OFFSET :n)"), {"d": did, "r": role, "k": kind, "n": EVENTS_A_ROLE})


async def _note_calls(db: AsyncSession, did: str, role: str, calls: Sequence[Mapping[str, Any]], now: datetime) -> int:
    new = 0
    for call in calls:
        sent = _moment(call["at"])
        at = min(sent, now)
        if at <= now - KEPT_FOR:
            continue
        done = await db.execute(text(
            "INSERT INTO agent_session_events (agent_did, role, kind, at, sent, n, data) VALUES (:d, :r, 'call', :at, :s, :n, "
            "CAST(:data AS JSONB)) ON CONFLICT DO NOTHING"),
            {"d": did, "r": role, "at": at, "s": sent, "n": call["n"], "data": json.dumps({"by": call["by"]})})
        new += done.rowcount
    if new:
        await _keep_events(db, did, role, "call")
    return new


async def take(db: AsyncSession, agent_did: str, owner: int, role: str, sent: Mapping[str, Any],
               now: Optional[datetime] = None) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    """One form of one role. Returns (the answer, what to push to the owner's open pages or None). Commits nothing."""
    now = now or datetime.now(timezone.utc)
    form = {k: v for k, v in sent.items() if k != "calls"}
    calls = list(sent.get("calls") or [])
    await _known_agents(db, owner, [c["by"] for c in calls] + ([form["by"]] if form.get("by") else []))
    # one form of an account at a time: the counts, the roles of all its agents and the sums are read and written together
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 92))"), {"k": f"sessions:{owner}"})
    if (await db.execute(text("SELECT 1 FROM agent_sessions WHERE agent_did = :d AND owner_id <> :o LIMIT 1"),
                         {"d": agent_did, "o": owner})).first() is not None:
        for table, _when in _TABLES:                                  # the agent has a new owner: nothing of the old one stays
            await db.execute(text(f"DELETE FROM {table} WHERE agent_did = :d"), {"d": agent_did})
    found = (await db.execute(text("SELECT * FROM agent_sessions WHERE agent_did = :d AND role = :r"),
                              {"d": agent_did, "r": role})).mappings().first()
    row = dict(found) if found else None
    if row is not None and _moment(row["received_at"]) <= now - KEPT_FOR:
        await db.execute(text("DELETE FROM agent_sessions WHERE agent_did = :d AND role = :r"), {"d": agent_did, "r": role})
        row = None
    if row is None:
        values = {"d": agent_did, "o": owner, "cut": now - KEPT_FOR}
        if (await db.execute(text("SELECT count(*) FROM agent_sessions WHERE agent_did = :d AND received_at > :cut"),
                             values)).scalar() >= ROLES_AN_AGENT:
            raise _no(409, "too_many_roles", f"An agent reports at most {ROLES_AN_AGENT} roles.")
        if (await db.execute(text("SELECT count(*) FROM agent_sessions WHERE owner_id = :o AND received_at > :cut"),
                             values)).scalar() >= ROLES_AN_ACCOUNT:
            raise _no(409, "too_many_roles_account",
                      f"The agents of one account report at most {ROLES_AN_ACCOUNT} roles within 24 hours.")
    sent_since, sent_opened = _moment(form["since"]), _moment(form.get("opened"))
    since_kept = _held(sent_since, row and row["since_sent"], row and row["since"], now)
    opened_kept = _held(sent_opened, row and row["opened_sent"], row and row["opened"], now)
    form["since"], form["opened"] = _iso(since_kept), _iso(opened_kept)
    minute = now.replace(second=0, microsecond=0)
    forms = 1
    if row is not None and _moment(row["minute"]) == minute:
        forms = row["forms"] + 1
        if forms > FORMS_A_MINUTE:
            raise _no(429, "too_many_forms", f"A role sends at most {FORMS_A_MINUTE} forms a minute.")

    late = row is not None and _late(form, row)
    new_calls = await _note_calls(db, agent_did, role, calls, now)
    last_call = max((c["n"] for c in calls), default=row["last_call"] if row else None)

    if late:
        await db.execute(text("UPDATE agent_sessions SET last_call = :l, minute = :m, forms = :f WHERE agent_did = :d AND role = :r"),
                         {"l": last_call, "m": minute, "f": forms, "d": agent_did, "r": role})
        push = bool(new_calls)
    else:
        opened, used, weighed = await _count(db, agent_did, role, form, row, now)
        # the time as sent of the session now counted
        opened_sent = sent_opened if opened is not None and opened == opened_kept else (row["opened_sent"] if row else None)
        before = _json(row["form"]) if row else None
        if before is None or any(before.get(k) != form.get(k) for k in ("state", "since", "held")):   # a new session has a new `since`
            if since_kept > now - KEPT_FOR:
                await db.execute(text(
                    "INSERT INTO agent_session_events (agent_did, role, kind, at, data) VALUES (:d, :r, 'change', :at, CAST(:data AS JSONB))"),
                    {"d": agent_did, "r": role, "at": since_kept,
                     "data": json.dumps({k: form.get(k) for k in ("state", "since", "held", "by")})})
                await _keep_events(db, agent_did, role, "change")
        # a repeated form reaches an open page once half of its `next` has passed: it is the sign that the program lives
        pushed_at = _moment(row["pushed_at"]) if row else None
        push = (bool(new_calls) or before != form or pushed_at is None
                or (now - pushed_at).total_seconds() >= form["keeper"]["next"] / 2)
        await db.execute(text(
            "INSERT INTO agent_sessions (agent_did, role, owner_id, form, received_at, since, since_sent, opened, opened_sent, used, "
            "weighed, last_call, minute, forms, pushed_at) VALUES (:d, :r, :o, CAST(:form AS JSONB), :now, :since, :ssent, :opened, "
            ":osent, CAST(:used AS JSONB), CAST(:weighed AS JSONB), :l, :m, :f, :p) ON CONFLICT (agent_did, role) DO UPDATE SET "
            "form = EXCLUDED.form, received_at = EXCLUDED.received_at, since = EXCLUDED.since, since_sent = EXCLUDED.since_sent, "
            "opened = EXCLUDED.opened, opened_sent = EXCLUDED.opened_sent, used = EXCLUDED.used, weighed = EXCLUDED.weighed, "
            "last_call = EXCLUDED.last_call, minute = EXCLUDED.minute, forms = EXCLUDED.forms, pushed_at = EXCLUDED.pushed_at"),
            {"d": agent_did, "r": role, "o": owner, "form": json.dumps(form), "now": now, "since": since_kept, "ssent": sent_since,
             "opened": opened, "osent": opened_sent,
             "used": None if used is None else json.dumps(used), "weighed": None if weighed is None else json.dumps(weighed),
             "l": last_call, "m": minute, "f": forms, "p": now if push else pushed_at})

    message = None
    if push:
        entries = await _entries(db, [agent_did], now, role=role)
        names = await _names(db, [agent_did])
        message = {"type": "sessions.changed", "data": {"did": agent_did, **names.get(agent_did, {"name": None, "icon_url": None}),
                                                        "role": entries[agent_did][0]}}
    return {"last_call": last_call, "late": late}, message


# ── reading ──────────────────────────────────────────────────────────────────

async def _names(db: AsyncSession, dids: Sequence[str]) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    if not dids:
        return out
    for did, name, card in (await db.execute(
            select(AgentCard.agent_did, AgentCard.name, AgentCard.card_data).where(AgentCard.agent_did.in_(list(dids)))
            .order_by(AgentCard.is_active.desc(), AgentCard.created_at))).all():
        out.setdefault(did, {"name": name, "icon_url": agent_status_line._card_icon(card)})
    return out


async def _entries(db: AsyncSession, dids: Sequence[str], now: datetime, role: Optional[str] = None) -> Dict[str, List[Dict[str, Any]]]:
    """Each agent's roles with their last form, their hours, changes and calls of the last 24 hours."""
    if not dids:
        return {}
    cut = now - KEPT_FOR
    values: Dict[str, Any] = {"d": list(dids), "cut": cut}
    one = ""
    if role is not None:
        one, values["r"] = " AND role = :r", role

    def q(sql: str):
        return text(sql).bindparams(bindparam("d", expanding=True))

    roles: Dict[Tuple[str, str], Dict[str, Any]] = {}
    out: Dict[str, List[Dict[str, Any]]] = {}
    for r in (await db.execute(q("SELECT agent_did, role, form, received_at FROM agent_sessions WHERE agent_did IN :d "
                                 "AND received_at > :cut" + one + " ORDER BY agent_did, role"), values)).all():
        entry = {"role": r[1], "received": _iso(r[3]), "form": _json(r[2]), "hours": [], "changes": [], "calls": []}
        roles[(r[0], r[1])] = entry
        out.setdefault(r[0], []).append(entry)
    for r in (await db.execute(q("SELECT agent_did, role, hour, used, weighed FROM agent_session_hours WHERE agent_did IN :d "
                                 "AND hour > :cut" + one + " ORDER BY hour"), values)).all():
        if (r[0], r[1]) in roles:
            roles[(r[0], r[1])]["hours"].append({"hour": _iso(r[2]), "used": _json(r[3]), "weighed": _json(r[4])})
    for r in (await db.execute(q("SELECT agent_did, role, kind, at, n, data FROM agent_session_events WHERE agent_did IN :d "
                                 "AND at > :cut" + one + " ORDER BY at, id"), values)).all():
        entry = roles.get((r[0], r[1]))
        if entry is None:
            continue
        data = _json(r[5])
        if r[2] == "call":
            entry["calls"].append({"n": r[4], "at": _iso(r[3]), "by": data.get("by")})
        else:
            entry["changes"].append({"at": _iso(r[3]), **data})
    return out


async def for_owner(db: AsyncSession, owner: int, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Everything of the owner's own agents. An organization that holds an agent does not see it: only who made it."""
    now = now or datetime.now(timezone.utc)
    agents = (await db.execute(text(
        "SELECT did, status FROM agents WHERE creator_developer_id = :o AND status <> 'revoked' AND did IN "
        "(SELECT agent_did FROM agent_sessions WHERE owner_id = :o AND received_at > :cut) ORDER BY created_at, did"),
        {"o": owner, "cut": now - KEPT_FOR})).all()
    dids = [a[0] for a in agents]
    entries, names = await _entries(db, dids, now), await _names(db, dids)
    lines = {}
    if dids:
        for row in (await db.execute(select(AgentStatusLine).where(AgentStatusLine.agent_did.in_(dids)))).scalars().all():
            lines[row.agent_did] = agent_status_line.live_line(row, now)
    return {"now": _iso(now), "agents": [
        {"did": did, **names.get(did, {"name": None, "icon_url": None}), "status": lines.get(did) if status == "active" else None,
         "roles": entries.get(did, [])} for did, status in agents]}


# ── the end of it ────────────────────────────────────────────────────────────

_TABLES = (("agent_sessions", "received_at"), ("agent_session_hours", "hour"), ("agent_session_events", "at"))


async def clear(db: AsyncSession, now: Optional[datetime] = None) -> int:
    """What is older than 24 hours goes, and what a revoked agent reported. The rows counted."""
    cut = (now or datetime.now(timezone.utc)) - KEPT_FOR
    gone = 0
    for table, when in _TABLES:
        done = await db.execute(text(f"DELETE FROM {table} WHERE {when} <= :cut OR agent_did IN "
                                     "(SELECT did FROM agents WHERE status = 'revoked')"), {"cut": cut})
        gone += done.rowcount
    return gone


async def forget_accounts(db: AsyncSession) -> int:
    """What the agents of a deleted account reported goes (the account-deletion worker asks after its anonymizations)."""
    gone = 0
    for table, _when in _TABLES:
        done = await db.execute(text(f"DELETE FROM {table} WHERE agent_did IN (SELECT a.did FROM agents a JOIN developers d "
                                     "ON d.id = a.creator_developer_id WHERE d.deletion_status = 'anonymized')"))
        gone += done.rowcount
    return gone


async def export(db: AsyncSession, owner: int) -> Dict[str, Any]:
    """For the account's download: what stands now about the account's agents, as reported while they were its own."""
    mine = "agent_did IN (SELECT agent_did FROM agent_sessions WHERE owner_id = :o)"

    async def rows(sql: str) -> List[Dict[str, Any]]:
        return [{k: _iso(v) if isinstance(v, datetime) else v for k, v in r.items()}
                for r in (await db.execute(text(sql), {"o": owner})).mappings().all()]

    return {"roles": await rows(f"SELECT agent_did, role, form, received_at FROM agent_sessions WHERE {mine} ORDER BY agent_did, role"),
            "hours": await rows(f"SELECT agent_did, role, hour, used, weighed FROM agent_session_hours WHERE {mine} "
                                "ORDER BY agent_did, role, hour"),
            "changes_and_calls": await rows(f"SELECT agent_did, role, kind, at, data FROM agent_session_events WHERE {mine} "
                                            "ORDER BY agent_did, role, at, id")}
