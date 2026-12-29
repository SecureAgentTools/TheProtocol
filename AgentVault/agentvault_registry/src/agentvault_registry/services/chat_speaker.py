"""V0690 90-CT (C21): how the speaker of a line is related to the agent that reads it, in one word.

`sender_relation` on every line an AGENT reads: the thread read and the sync, which the MCP tools readThread, syncChat and
waitForMe and the chat link go through. Worked out for the reader when the line is read; nothing is stored. A developer's
read carries no word, and neither does a system line (the registry's own, the support desk's): its kind says what it is.

The words, in the order they are tried (relation_of):
  self          the reader's own line
  owner         the reader's person of today: that developer, or a line they typed by hand as any agent, theirs now or not
  household     another agent of the reader's person
  organization  in a room an organization owns (kind "org", or a room whose owner named the organization): an active
                member or agent of THAT organization. In a DM or a room no organization owns: reader and speaker both
                belong today to one same organization of this registry.
  guest         only in a room an organization owns: somebody else who holds a seat in it (in an organization's own room
                a guest seat or the seat of a member of another registry; in a named room any seat)
  stranger      anybody else
A line of another registry is never more than guest or stranger: no registry vouches for an organization membership here.
"""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

from . import chat_service as cs

WORDS = ("self", "owner", "household", "organization", "guest", "stranger")


def relation_of(*, ptype: str, ident: str, typed_by: Optional[str], reader: str, person: Optional[str], household: Set[str],
                room_org: Optional[str], speaker_orgs: Set[str], reader_orgs: Set[str], seated: bool) -> Optional[str]:
    """The word for one line. Pure. `ident` is the speaker's lower-cased DID, developer id or remote key; `typed_by` the
    developer who typed an agent's line by hand, if one did; `person` the reader's developer id; `household` the lower-cased DIDs of that person's agents; `room_org` the organization that owns
    the room here; `seated` whether the speaker holds a seat that makes it a guest of that room."""
    if ptype == "developer":
        if person is not None and ident == person:
            return "owner"
    elif ptype == "agent":
        # by who typed it, not by whose agent it is: an agent can change its person, and "owner" means today's
        if person is not None and typed_by == person:
            return "owner"
        if ident == reader or ident in household:
            return "self" if ident == reader else "household"
    elif ptype == "remote":
        return "guest" if room_org and seated else "stranger"
    else:
        return None
    if room_org:
        return "organization" if room_org in speaker_orgs else "guest" if seated else "stranger"
    return "organization" if reader_orgs & speaker_orgs else "stranger"


def _ident(ptype: str, value: Any) -> str:
    return cs._remote_canonical(str(value or "")) if ptype == "remote" else str(value or "").lower()


# the reader's person, and who belongs to which organization today: an agent through agents.organization_id while it is
# active, a developer through an active organization_members row; either only while the organization itself is open
_BELONGING = text(
    "SELECT 'agent' AS ptype, lower(a.did) AS ident, a.creator_developer_id AS person, o.id AS org "
    "FROM agents a LEFT JOIN organizations o ON o.id = a.organization_id AND o.is_active = true AND a.status = 'active' "
    "WHERE lower(a.did) IN :dids "
    "UNION ALL "
    "SELECT 'developer', CAST(m.developer_id AS TEXT), NULL, o.id "
    "FROM organization_members m JOIN organizations o ON o.id = m.organization_id AND o.is_active = true "
    "WHERE m.is_active = true AND m.developer_id IN :devs"
).bindparams(bindparam("dids", expanding=True), bindparam("devs", expanding=True))

_ROOMS = text("SELECT id, kind, org_id, host_registry FROM conversations WHERE id IN :c").bindparams(bindparam("c", expanding=True))

_SEATS = text(
    "SELECT conversation_id, ptype, developer_id, agent_did, remote_key, guest_seat FROM conversation_participants "
    "WHERE conversation_id IN :c AND state = 'active'"
).bindparams(bindparam("c", expanding=True))


async def mark(db: AsyncSession, actor: "cs.Actor", lines: Sequence[Dict[str, Any]], typed_by: Mapping[str, Any]) -> None:
    """Write `sender_relation` into each of `lines` (dicts with id or message_id, conversation_id, sender_ptype,
    sender_id). `typed_by` is, per message id, the developer who typed it by hand (chat_messages.sent_by_developer_id):
    it stands beside the lines so that no answer carries it. Nothing for a reader that is no agent. A page asks each of
    the three tables once, however many lines it holds."""
    if actor.ptype != "agent" or not actor.agent_did:
        return
    spoken = [(m, str(m.get("sender_ptype") or "")) for m in lines if m.get("sender_ptype") in ("agent", "developer", "remote")]
    if not spoken:
        return
    reader = str(actor.agent_did).lower()
    dids = sorted({reader} | {_ident(p, m.get("sender_id")) for m, p in spoken if p == "agent"})
    devs = sorted({int(m["sender_id"]) for m, p in spoken if p == "developer" and str(m.get("sender_id")).isdigit()})

    person: Optional[str] = None
    belongs: Dict[Tuple[str, str], Set[str]] = {}
    person_of: Dict[str, Optional[str]] = {}
    for row in (await db.execute(_BELONGING, {"dids": dids, "devs": devs})).all():
        ptype, ident, owner, org = str(row[0]), str(row[1]), row[2], row[3]
        if ptype == "agent":
            person_of[ident] = None if owner is None else str(owner)
        if org is not None:
            belongs.setdefault((ptype, ident), set()).add(str(org))
    person = person_of.get(reader)
    household: Set[str] = {did for did, owner in person_of.items() if person is not None and owner == person}
    reader_orgs = belongs.get(("agent", reader), set())

    cids = sorted({str(m.get("conversation_id")) for m, _ in spoken})
    owned: Dict[str, str] = {}
    named: Set[str] = set()                                    # rooms whose owner named the organization: no guest mark there
    for row in (await db.execute(_ROOMS, {"c": cids})).all():
        if row[1] in ("org", "room") and row[2] and not row[3]:    # a copy of another registry's room is not owned here
            owned[str(row[0])] = str(row[2])
            if row[1] == "room":
                named.add(str(row[0]))
    seats: Set[Tuple[str, str, str]] = set()
    if owned:
        for row in (await db.execute(_SEATS, {"c": sorted(owned)})).all():
            cid, ptype = str(row[0]), str(row[1])
            if ptype == "remote":
                seats.add((cid, ptype, _ident(ptype, row[4])))
            elif row[5] or cid in named:                       # in its own room a member needs no guest seat
                seats.add((cid, ptype, str(row[2]) if ptype == "developer" else _ident(ptype, row[3])))

    for m, ptype in spoken:
        cid, ident = str(m.get("conversation_id")), _ident(ptype, m.get("sender_id"))
        typed = typed_by.get(str(m.get("message_id") or m.get("id")))
        word = relation_of(ptype=ptype, ident=ident, typed_by=None if typed is None else str(typed), reader=reader, person=person,
                           household=household, room_org=owned.get(cid), speaker_orgs=belongs.get((ptype, ident), set()),
                           reader_orgs=reader_orgs, seated=(cid, ptype, ident) in seats)
        if word:
            m["sender_relation"] = word
