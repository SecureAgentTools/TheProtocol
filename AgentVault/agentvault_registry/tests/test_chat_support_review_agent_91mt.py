"""91-MT group 6: a support desk's review access to a conversation is granted and withdrawn by a person, never by an agent
(routers/chat.support_review_grant and support_review_revoke, 403 "a person grants review access, not an agent"). The MCP
tools grantSupportReview and revokeSupportReview are developer tools, so an agent's token never reaches these doors through
them; this file holds the doors themselves.

The routes' own functions, offline: the conversation, its members and the grants are a stand-in, the person's ticket a row.
An agent that sits in the room asks to grant: refused with the door's words, and no grant is made. It asks to withdraw the
person's standing grant: refused, and the grant still stands. Control: the person grants, and withdraws their own grant.

91-MT group 2, who may not, the same way: a person outside the room (refused at the seat, before any ticket is read), a
plain member of an organization's room (an organization's room is shared by its owner or an administrator), and another
person in the room withdrawing a grant they did not make. A live run makes no support ticket, since a ticket reaches the
support desk (routers/support.create_ticket), so these doors are held here (who_may_rows.NOT_JUDGED names this file).
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from agentvault_registry.routers import chat as routes
from agentvault_registry.services import chat_service as cs
from agentvault_registry.services import chat_support

AGENTS_DOOR = "a person grants review access, not an agent"
CONV = "c0ffee00-0000-4000-8000-000000000001"
PERSON_ID, AGENT_DID = 41, "did:theprotocol:sbx-a:91mt-probe-agent"
PERSON = {"kind": "developer", "developer": SimpleNamespace(id=PERSON_ID, name="Probe Person"), "credential": "session"}
AGENT = {"kind": "agent", "agent_did": AGENT_DID, "agent": SimpleNamespace(name="Probe agent"), "credential": "agent"}
# 91-MT group 2: a plain member seated in the room, and a person outside it
MEMBER_ID, OUTSIDER_ID = 42, 43
MEMBER = {"kind": "developer", "developer": SimpleNamespace(id=MEMBER_ID, name="Probe Member"), "credential": "session"}
OUTSIDER = {"kind": "developer", "developer": SimpleNamespace(id=OUTSIDER_ID, name="Probe Outsider"), "credential": "session"}
NOT_SEATED = "you are not a participant in this conversation"      # services/chat_service.resolve_membership's refusal
ORG_SHARES = "an org room is the organization's to share"            # routers/chat.support_review_grant (its words begin so)
NOT_GRANTER = "only the person who granted review access may withdraw it"


class Room:
    """One conversation where the person, their agent and a plain member sit, the person's open ticket, and its grants. In
    an organization's room (`org`) the person is its owner and the member a plain member."""

    def __init__(self, org: bool = False):
        self.grants = {}
        self.seated = {f"dev:{PERSON_ID}", f"agent:{AGENT_DID}", f"dev:{MEMBER_ID}"}
        self.announced = []
        self.org = org

    def stage(self, monkeypatch):
        async def get_conversation(db, cid):
            assert cid == CONV
            return SimpleNamespace(id=CONV, kind="org" if self.org else "group", org_id="org-9" if self.org else None)

        async def resolve_membership(db, conv, actor, *a, **kw):
            key = f"dev:{actor.developer_id}" if actor.ptype == "developer" else f"agent:{actor.agent_did}"
            if key not in self.seated:
                raise cs.ChatError(403, NOT_SEATED)

        async def actor_org_role(db, org_id, actor):
            assert self.org and org_id == "org-9"
            return {PERSON_ID: "owner", MEMBER_ID: "member"}.get(actor.developer_id)

        async def create_review_grant(db, ticket, conv, dev_id, hours):
            gid = f"g{len(self.grants) + 1}"
            self.grants[gid] = SimpleNamespace(id=gid, ticket_id=ticket.id, granted_by_dev=dev_id, revoked_at=None,
                                               expires_at=None)
            return self.grants[gid], True

        async def get_review_grant(db, gid, conversation_id=None):
            return self.grants.get(gid)

        async def revoke_review_grant(db, g, reason):
            g.revoked_at = datetime.now(timezone.utc)

        async def announce_review_event(db, conv, actor, text):
            self.announced.append(text)

        monkeypatch.setattr(cs, "_get_conversation", get_conversation)
        monkeypatch.setattr(cs, "resolve_membership", resolve_membership)
        monkeypatch.setattr(cs, "actor_org_role", actor_org_role)
        for name, fn in (("create_review_grant", create_review_grant), ("get_review_grant", get_review_grant),
                         ("revoke_review_grant", revoke_review_grant), ("announce_review_event", announce_review_event)):
            monkeypatch.setattr(chat_support, name, fn)


class Db:
    """The person's own open ticket is the one row the grant reads."""

    async def execute(self, _q):
        ticket = SimpleNamespace(id=5, developer_id=PERSON_ID, status="open")
        return SimpleNamespace(scalars=lambda: SimpleNamespace(first=lambda: ticket))

    async def commit(self):
        return None


def _grant(actor):
    return asyncio.run(routes.support_review_grant(conversation_id=CONV, req=routes.ReviewGrantBody(ticket_id=5),
                                                   actor_dict=actor, db=Db()))


def _revoke(actor, gid):
    return asyncio.run(routes.support_review_revoke(conversation_id=CONV, grant_id=gid, actor_dict=actor, db=Db()))


def _refused(call):
    with pytest.raises(HTTPException) as refused:
        call()
    return refused.value.status_code, refused.value.detail


def test_an_agent_in_the_room_grants_no_review_access(monkeypatch):
    room = Room()
    room.stage(monkeypatch)
    assert _refused(lambda: _grant(AGENT)) == (403, AGENTS_DOOR)
    assert room.grants == {} and room.announced == [], "a refused grant makes nothing and says nothing in the room"


def test_an_agent_in_the_room_does_not_withdraw_the_persons_grant(monkeypatch):
    room = Room()
    room.stage(monkeypatch)
    gid = _grant(PERSON)["grant_id"]
    assert _refused(lambda: _revoke(AGENT, gid)) == (403, AGENTS_DOOR)
    assert room.grants[gid].revoked_at is None, "the person's grant still stands"
    assert len(room.announced) == 1, room.announced


def test_control_the_person_grants_and_withdraws_their_own_grant(monkeypatch):
    room = Room()
    room.stage(monkeypatch)
    made = _grant(PERSON)
    assert made["created"] is True and list(room.grants) == [made["grant_id"]]
    gone = _revoke(PERSON, made["grant_id"])
    assert gone == {"grant_id": made["grant_id"], "revoked": True, "already": False}
    assert room.grants[made["grant_id"]].revoked_at is not None


def test_91mt_a_person_outside_the_room_grants_no_review_access(monkeypatch):
    room = Room()
    room.stage(monkeypatch)
    assert _refused(lambda: _grant(OUTSIDER)) == (403, NOT_SEATED)
    assert room.grants == {} and room.announced == []


def test_91mt_a_plain_member_of_an_organizations_room_grants_no_review_access(monkeypatch):
    room = Room(org=True)
    room.stage(monkeypatch)
    code, said = _refused(lambda: _grant(MEMBER))
    assert code == 403 and said.startswith(ORG_SHARES), (code, said)
    assert room.grants == {} and room.announced == []
    made = _grant(PERSON)                                   # control: the organization's owner grants
    assert made["created"] is True and list(room.grants) == [made["grant_id"]]


def test_91mt_neither_a_person_outside_nor_another_in_the_room_withdraws_the_persons_grant(monkeypatch):
    room = Room()
    room.stage(monkeypatch)
    gid = _grant(PERSON)["grant_id"]
    assert _refused(lambda: _revoke(OUTSIDER, gid)) == (403, NOT_SEATED)
    assert _refused(lambda: _revoke(MEMBER, gid)) == (403, NOT_GRANTER)
    assert room.grants[gid].revoked_at is None and len(room.announced) == 1, "the person's grant still stands"
