"""V0687 87-EV: the words of an administrative act are kept in the audit log, and the event names the row.

An event about an act on a person, an agent, an application or a registry carries ids, codes and times, never a text that
somebody typed and never an e-mail address: an event is stored for good, is sent to other registries and is shown to the
public. What was typed is a row of `security_audit_logs` instead, written by `keep` in the act's OWN transaction, so neither
can exist without the other, and the event that follows the commit carries the row's id as `audit_id`. An act whose record
has a place for the words (a suspended account's reason, a revoked licence's) keeps them there as before.

Who may read the words reads them by that id: an administrator's page through `beside`, a reactor through `told`, a person in
their own activity (`beside` with `own` and `person`), an administrator in the audit log itself. The id is no secret and other
registries write to the same store, so the row decides who gets its words: a reactor with an event of the row's own act and
subject, a person where the row is about them or their agent. Another registry holds no such row, so it learns the act and
never the words. An event written before V0687 carries its words itself; every reader still takes them from there (`said`).

The words are stored under the name the event once carried them by (`reason`, `note`, ...), so a reader finds one name in
both places. The rows leave with the log's retention (background_tasks/audit_retention_worker).
"""
from __future__ import annotations

import json
import logging
import uuid
from typing import Any, Dict, Iterable, List, Optional, Tuple

logger = logging.getLogger(__name__)

# what an event names the row by, and what a page finds beside an event
AUDIT_ID = "audit_id"
WORDS = "words"
BY = "by"
_CHUNK = 500


def administrator(developer: Any) -> Tuple[str, str]:
    """The actor of an administrator's act, as the audit log names one: the account's id, never its address."""
    return "admin", str(getattr(developer, "id", "") or "")


def code(value: Any, otherwise: Optional[str] = None) -> Optional[str]:
    """`value` when it is one of the registry's own words for why (identifiers.ACT_CODES), `otherwise` for anything else:
    what an event may say where a caller hands over a reason that can be typed."""
    from ..identifiers import ACT_CODES
    return value if isinstance(value, str) and value in ACT_CODES else otherwise


def keep(db: Any, *, action: str, actor: Tuple[str, Optional[str]], target_type: str, target_id: Any,
         words: Dict[str, Any], severity: str = "info", actor_ip: Optional[str] = None, **facts: Any) -> str:
    """Add the act's row to the caller's transaction and answer its id.

    Nothing is committed here and nothing is swallowed: the caller's commit writes the act and its words together, and a row
    that cannot be written stops the act. `actor` is (kind, id): `administrator(admin)`, ("agent", did), ("system", name).
    `facts` are more ids and codes for the log's reader. A value longer than its column is cut and the row says so."""
    from ..security_oauth.audit_logger import SecurityAuditLog, SecurityEventType, clip_to_columns, correlation_id_var

    kind, who = actor
    row_id = str(uuid.uuid4())
    details: Dict[str, Any] = {**facts, WORDS: {k: v for k, v in words.items() if v not in (None, "")}}
    columns: Dict[str, Any] = dict(
        correlation_id=correlation_id_var.get(), actor_type=kind, actor_id=None if who is None else str(who),
        actor_ip=actor_ip, target_type=target_type, target_id=None if target_id is None else str(target_id),
        action=f"{'admin' if kind == 'admin' else kind}.{action}", outcome="success", severity=severity)
    clipped = clip_to_columns(columns)
    if clipped:
        details["clipped"] = clipped
    db.add(SecurityAuditLog(id=row_id, event_type=SecurityEventType.SUSPICIOUS_ACTIVITY,
                            details=json.dumps(details, default=str), **columns))
    return row_id


async def keep_after(**act: Any) -> Optional[str]:
    """`keep` for an act that another service has done already (units the ledger moved): the row is a transaction of its own,
    and one that cannot be written is logged and answers None, because the act stands and its answer must not fail."""
    try:
        from ..database import get_db_context
        async with get_db_context() as own:
            row_id = keep(own, **act)
            await own.commit()
            return row_id
    except Exception as exc:  # noqa: BLE001 - the act is done
        logger.error("[act-words] the words of %s on %s could not be kept: %s", act.get("action"), act.get("target_id"),
                     type(exc).__name__)
        return None


def said(event: Any, name: str) -> Any:
    """What was typed in an act, for a reader of `beside`'s events: the kept words, else what an event of before V0687
    carries, else the event's own code."""
    words = event.get(WORDS) if isinstance(event, dict) else None
    data = event.get("data") if isinstance(event, dict) else None
    return (words or {}).get(name) or (data.get(name) if isinstance(data, dict) else None)


def _kept(details: Any) -> Tuple[Dict[str, Any], List[str]]:
    """(the words of a row, the agents it names beside its target)."""
    try:
        kept = json.loads(details or "{}")
    except (ValueError, TypeError):
        return {}, []
    words, agents = (kept.get(WORDS), kept.get("agent_dids")) if isinstance(kept, dict) else (None, None)
    return words if isinstance(words, dict) else {}, [str(a) for a in agents] if isinstance(agents, list) else []


async def rows(db: Any, ids: Iterable[Any]) -> Dict[str, Dict[str, Any]]:
    """{id: {"words", "agents", "action", "actor_type", "actor_id", "target_type", "target_id"}} of the rows this registry
    holds; an id of no row is left out. `agents` are the agents an act names beside its target."""
    from sqlalchemy import select

    from ..security_oauth.audit_logger import SecurityAuditLog as Log

    wanted = sorted({str(i) for i in ids if i})
    out: Dict[str, Dict[str, Any]] = {}
    for at in range(0, len(wanted), _CHUNK):
        for r in (await db.execute(select(Log.id, Log.details, Log.action, Log.actor_type, Log.actor_id, Log.target_type,
                                          Log.target_id).where(Log.id.in_(wanted[at:at + _CHUNK])))).all():
            words, agents = _kept(r.details)
            out[str(r.id)] = {WORDS: words, "agents": agents, "action": r.action, "actor_type": r.actor_type,
                              "actor_id": r.actor_id, "target_type": r.target_type, "target_id": r.target_id}
    return out


def _named(event: Any) -> Optional[str]:
    data = event.get("data") if isinstance(event, dict) else None
    named = data.get(AUDIT_ID) if isinstance(data, dict) else None
    return str(named) if named else None


async def _addresses(db: Any, ids: Iterable[str]) -> Dict[str, str]:
    from sqlalchemy import select

    from .. import models

    numbers = sorted({int(i) for i in ids if str(i).isdigit()})
    if not numbers:
        return {}
    got = (await db.execute(select(models.Developer.id, models.Developer.email)
                            .where(models.Developer.id.in_(numbers)))).all()
    return {str(i): email for i, email in got if email}


def _concerns(row: Dict[str, Any], own: Iterable[str], person: Any) -> bool:
    """Whether an act is about, or by, one of these agents, or about this person's own account."""
    if row["target_type"] == "developer" and person is not None and row["target_id"] == str(person):
        return True
    named = [row["target_id"]] if row["target_type"] == "agent" else []
    named += [row["actor_id"]] if row["actor_type"] == "agent" else []
    return any(did in own for did in named + row["agents"])


async def beside(events: List[Dict[str, Any]], *, own: Optional[Iterable[str]] = None, person: Any = None,
                 db: Any = None) -> List[Dict[str, Any]]:
    """For an ADMINISTRATOR's page: the same events, and beside each one that names a row of this registry's audit log
    `words` (what was typed, under the event's own names) and `by` (who acted: an administrator's address, another actor's id).
    With `own` (a person's agents) it is that person's page, `person` their account's id: only acts about or by one of those
    agents, or about that account, get their words, and nobody's address is shown.

    The stored event itself is shown as it is. An event that names a row of another registry (an operator writes to its
    parent's store) is left as it is too. A log that cannot be read costs the page nothing but the words."""
    events = list(events or [])
    own = None if own is None else {str(did) for did in own}
    named = {i for i in map(_named, events) if i}
    if not named:
        return events
    try:
        if db is None:
            from ..database import get_db_context
            async with get_db_context() as session:
                return await beside(events, own=own, person=person, db=session)
        kept = await rows(db, named)
        if own is not None:
            return [{**e, WORDS: kept[i][WORDS]} if (i := _named(e) or "") in kept and _concerns(kept[i], own, person) else e
                    for e in events]
        people = await _addresses(db, [r["actor_id"] for r in kept.values() if r["actor_type"] == "admin" and r["actor_id"]])
    except Exception as exc:  # noqa: BLE001 - the events are shown without their words
        logger.warning("[act-words] the words of %d event(s) could not be read: %s", len(named), type(exc).__name__)
        return events
    out: List[Dict[str, Any]] = []
    for e in events:
        row = kept.get(_named(e) or "")
        if row is None:
            out.append(e)
            continue
        who = row["actor_id"]
        if row["actor_type"] == "admin" and who:
            who = people.get(who) or f"developer {who}"
        out.append({**e, WORDS: row[WORDS], BY: who})
    return out


def _is(row: Dict[str, Any], act: str, about: Any) -> bool:
    """Whether the row is of this act on this subject (`keep` writes who acted before the act: admin.agent.suspended)."""
    return str(row["action"]).partition(".")[2] == act and about is not None and row["target_id"] == str(about)


async def told(data: Dict[str, Any], *, act: str, about: Any, actor_as: Optional[str] = None, target_as: Optional[str] = None,
               db: Any = None) -> Tuple[Dict[str, Any], bool]:
    """For a REACTOR that tells the person concerned: (the event's data with the words back under their names, whether the
    act is this registry's own). Programs read what such a person is sent, so it reads as it did before V0687.

    `act` and `about` are what the event says happened and to whom (an agent's name, an account's or a request's id), as
    `keep` was given them. `actor_as` and `target_as` are the names under which the administrator's and the account's own
    address once stood in the event; they are read from the accounts now. An event that names a row this registry does not
    hold, or a row of another act or of another subject, is another registry's (an operator's, in its parent's store; a
    partner frame's): its account ids are that registry's, so nobody here may be told by them, and it gets no words. An event
    of before V0687 names no row: it carries its words itself and answers as it did. Never raises: what else the reactor does
    for the act does not wait for the log."""
    data = dict(data or {})
    named = data.get(AUDIT_ID)
    if not named:
        return data, True
    if data.get("_foreign_frame_id"):       # the bridge brought it from a partner frame
        return data, False
    try:
        if db is None:
            from ..database import get_db_context
            async with get_db_context() as own:
                row, people = await _row_and_people(own, str(named))
        else:
            row, people = await _row_and_people(db, str(named))
    except Exception as exc:  # noqa: BLE001 - whose act it is stays unknown: nobody is told by an account's id
        logger.warning("[act-words] the words of an event could not be read: %s", type(exc).__name__)
        return data, False
    if row is None or not _is(row, act, about):
        return data, False
    for name, kind, who in ((actor_as, "admin", (row["actor_type"], row["actor_id"])),
                            (target_as, "developer", (row["target_type"], row["target_id"]))):
        if name and who[0] == kind and people.get(who[1] or ""):
            data.setdefault(name, people[who[1]])
    return {**data, **row[WORDS]}, True


async def _row_and_people(db: Any, named: str) -> Tuple[Optional[Dict[str, Any]], Dict[str, str]]:
    row = (await rows(db, [named])).get(named)
    if row is None:
        return None, {}
    ids = [i for kind, i in ((row["actor_type"], row["actor_id"]), (row["target_type"], row["target_id"]))
           if kind in ("admin", "developer") and i]
    return row, await _addresses(db, ids)
