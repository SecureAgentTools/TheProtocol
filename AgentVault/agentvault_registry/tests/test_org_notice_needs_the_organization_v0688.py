"""V0688 87-FU: an organization this registry does not hold tells nobody here.

An operator's event is stored at its parent, whose reactor reads it with the operator's developer numbers, and an account's number counts only in its own
database: a person on the parent got a notice naming an organization by its bare id. The three organization notices (invited, joined, removed) are now sent
only for an organization the registry holds, with its name.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from agentvault_registry.background_tasks import reactor_org_lifecycle_notification as R


class _Db:
    def __init__(self, org_name):
        self.org_name = org_name

    async def execute(self, stmt):
        text = str(stmt)
        if "organizations.name" in text:
            row = None if self.org_name is None else (self.org_name,)
            return SimpleNamespace(first=lambda: row)
        if "organization_members" in text:
            return SimpleNamespace(fetchall=lambda: [(7,)])
        return SimpleNamespace(first=lambda: ("Person",))


class _Ctx:
    def __init__(self, org_name):
        self.db = _Db(org_name)

    async def __aenter__(self):
        return self.db

    async def __aexit__(self, *a):
        return False


@pytest.fixture()
def sent(monkeypatch):
    out = []

    async def notify_user(dev_id, title, message, notification_type="info"):
        out.append(("toast", dev_id, title))

    async def notice(type_key, dev_id, title, message):
        out.append(("bell", dev_id, title))
    monkeypatch.setattr(R, "_notify_user", notify_user)
    monkeypatch.setattr(R, "_notice", notice)

    def hold(org_name):
        monkeypatch.setattr(R, "get_db_context", lambda: _Ctx(org_name))
    return SimpleNamespace(out=out, hold=hold)


EVENTS = [
    (R.OrgMemberInvitedReactor, {"organization_id": "o-1", "invitee_developer_id": 5}),
    (R.OrgMemberJoinedReactor, {"organization_id": "o-1", "developer_id": 5, "invited_by": 6}),
    (R.OrgMemberRemovedReactor, {"organization_id": "o-1", "developer_id": 5}),
]


@pytest.mark.parametrize("cls, event", EVENTS)
def test_an_organization_this_registry_does_not_hold_tells_nobody(sent, cls, event):
    sent.hold(None)
    asyncio.run(cls.handle_event(SimpleNamespace(name=cls.name), dict(event)))
    assert sent.out == []


@pytest.mark.parametrize("cls, event", EVENTS)
def test_an_organization_it_holds_tells_its_people_by_its_name(sent, cls, event):
    sent.hold("Halden Analytics")
    asyncio.run(cls.handle_event(SimpleNamespace(name=cls.name), dict(event)))
    assert sent.out, "the people of a held organization are told"
    assert all("o-1" not in title for _k, _d, title in sent.out)
    assert any("Halden Analytics" in title for _k, _d, title in sent.out) or cls is not R.OrgMemberInvitedReactor
