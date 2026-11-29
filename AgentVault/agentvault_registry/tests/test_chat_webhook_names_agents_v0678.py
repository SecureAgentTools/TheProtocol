"""77-L6 (DESIGN_2026-11-25_CHAT_LINK.md, part L6): a chat webhook names its agent.

chat.message.received goes once per owner of the agent recipients (owner-scoped, dispatch_webhook_for_agents). An owner with
several agents in a conversation could not tell which one a line was for. Each owner's copy now carries `agent_dids`: the
recipients among that owner's own agents, in the recipients' order; another owner's agents are never named in it. Other events
on the same rail keep their shape. Cases marked BASE fail on 77-L5's branch (e53cba37c); test_control_* pass on both.
"""
from __future__ import annotations

import contextlib

from agentvault_registry.background_tasks import reactor_helpers as rh

A1, A2, B1 = "did:theprotocol:eu.test:alice-one", "did:theprotocol:eu.test:alice-two", "did:theprotocol:eu.test:bob-one"


class _Res:
    def __init__(self, rows):
        self.rows = rows

    def all(self):
        return self.rows

    def scalars(self):
        return _Res(sorted({r[1] for r in self.rows}))


class _Db:
    async def execute(self, stmt, params=None):
        owners = {A1: 7, A2: 7, B1: 9}
        return _Res([(d, owners[d]) for d in params["d"] if d in owners])


def _rig(monkeypatch):
    sent = []

    @contextlib.asynccontextmanager
    async def _ctx():
        yield _Db()

    async def _dispatch(event, data, *, source_label="endpoint", developer_id=None):
        sent.append((developer_id, data))
        return 1
    from agentvault_registry import database
    monkeypatch.setattr(database, "get_db_context", _ctx)
    monkeypatch.setattr(rh, "dispatch_webhook_event", _dispatch)
    return sent


async def test_each_owners_copy_names_its_own_agents_in_the_recipients_order(monkeypatch):
    # BASE: the copies are one payload, naming nobody
    sent = _rig(monkeypatch)
    told = await rh.dispatch_webhook_for_agents("chat.message.received", {"conversation_id": "c1", "message": {"id": "m1"}},
                                                [B1, A2, A1], source_label="chat", name_agents="agent_dids")
    assert told == 2
    by_owner = {dev: data for dev, data in sent}
    assert by_owner[7]["agent_dids"] == [A2, A1] and by_owner[9]["agent_dids"] == [B1]
    assert by_owner[7]["message"] == {"id": "m1"} and by_owner[7]["conversation_id"] == "c1"


async def test_control_without_a_key_every_owner_gets_the_event_as_before(monkeypatch):
    sent = _rig(monkeypatch)
    data = {"agent_did": A1, "x": 1}
    await rh.dispatch_webhook_for_agents("agent.updated", data, [A1, B1])
    assert sorted(dev for dev, _ in sent) == [7, 9] and all(d == data for _, d in sent)


async def test_the_chat_delivery_asks_for_the_names(monkeypatch):
    # BASE: the delivery does not ask
    from agentvault_registry.services import chat_service as cs
    calls = []

    async def _fake(event, data, dids, **kw):
        calls.append((event, dids, kw))
        return 1
    monkeypatch.setattr(rh, "dispatch_webhook_for_agents", _fake)
    await cs._tell_agent_owners("c1", "org", {"id": "m1", "seq": 3}, [A1, B1])
    assert calls == [("chat.message.received", [A1, B1], {"source_label": "chat", "name_agents": "agent_dids"})]
