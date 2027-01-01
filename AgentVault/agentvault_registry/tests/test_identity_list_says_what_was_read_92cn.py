"""V0692 92-CN point 1 (orders_v0692/DESIGN_92CN): the list of identities and an agent's own status say what was read.

`spire_entry_exists` is true or false only where this registry's identity server answered; it is null where there is none to
ask, where it did not answer, and for an agent whose own key this registry holds. Nothing is counted as missing or orphaned
that was not looked at.
"""
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from agentvault_registry.routers import agent_mtls
from agentvault_registry.services import agent_own_key, agent_spire

A, B, C = ("did:theprotocol:with-entry", "did:theprotocol:without-entry", "did:theprotocol:own-key")


def _agent(did):
    return SimpleNamespace(did=did, spiffe_id=f"spiffe://{agent_mtls._LOCAL_TRUST_DOMAIN}/agent/{did.replace(':', '-')}",
                           mtls_enabled=True, mtls_enrolled_at=datetime.now(timezone.utc), status="active")


class _Result:
    def __init__(self, rows):
        self.rows = rows

    def scalars(self):
        return SimpleNamespace(all=lambda: self.rows)

    def all(self):
        return self.rows


class _Db:
    """The list's own queries: the enrolled agents, the revoked ones, and the agent cards (none here)."""
    async def execute(self, stmt, *a, **k):
        sql = str(stmt)
        if "agent_cards" in sql:
            return _Result([])
        return _Result([] if "mtls_enrolled_at IS NOT NULL" in sql else [_agent(A), _agent(B), _agent(C)])


def _entry(spiffe_id):
    return f"Entry ID      : e-1\nSPIFFE ID     : {spiffe_id}\nSelector      : unix:uid:1\n"


@pytest.fixture()
def server(monkeypatch):
    """This registry's identity server: its mode, what it lists, and what it says to one question."""
    state = SimpleNamespace(mode="local", listing=("Found 1 entry", _entry(_agent(A).spiffe_id)), one=(0, ""), asked=[])

    def listing():
        state.asked.append("list")
        if isinstance(state.listing, Exception):
            raise state.listing
        return state.listing

    def one(argv):
        state.asked.append("one")
        if isinstance(state.one, Exception):
            raise state.one
        return state.one

    async def holders(db):
        return {C}

    monkeypatch.setattr(agent_spire, "ironhand_mode", lambda: state.mode)
    monkeypatch.setattr(agent_mtls, "_ironhand_spire_listing", listing)
    monkeypatch.setattr(agent_spire, "_spire_text", one)
    monkeypatch.setattr(agent_own_key, "holders", holders)
    return state


async def _list():
    out = await agent_mtls.ironhand_identities(current_admin=SimpleNamespace(id=1), db=_Db())
    return {a["did"]: a["spire_entry_exists"] for a in out["enrolled"]}, out["summary"]


@pytest.mark.asyncio
async def test_a_server_that_answered_says_there_and_missing(server):
    says, summary = await _list()
    assert says == {A: True, B: False, C: None}
    assert (summary["spire_read"], summary["missing_entries"], summary["orphan_entries"], summary["agent_entries"]) == (True, 1, 0, 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode, listing", [("local", RuntimeError("no answer")), ("runner", RuntimeError("no answer")),
                                           ("proxy", ("Found 0 entries", ""))])
async def test_what_was_not_looked_at_is_neither_there_nor_missing(server, mode, listing):
    server.mode, server.listing = mode, listing
    says, summary = await _list()
    assert says == {A: None, B: None, C: None}
    assert summary["spire_read"] is False
    assert [summary[k] for k in ("missing_entries", "orphan_entries", "agent_entries", "total_spire_entries")] == [None] * 4
    assert summary["db_enrolled"] == 3                                    # the registry's own rows are read either way
    if mode == "proxy":
        assert server.asked == []                                         # there is none of this registry's to ask


@pytest.mark.parametrize("mode", ["local", "runner"])
def test_a_command_the_server_failed_is_no_reading(monkeypatch, mode):
    monkeypatch.setattr(agent_spire, "ironhand_mode", lambda: mode)
    monkeypatch.setattr(agent_spire, "_spire_text", lambda argv: (1, ""))
    with pytest.raises(RuntimeError):
        agent_mtls._ironhand_spire_listing()


async def _own_status(monkeypatch, did):
    async def in_force(db, agent):
        return {"held_at": "2026-12-30T10:00:00+00:00"} if did == C else None
    monkeypatch.setattr(agent_own_key, "in_force", in_force)
    out = await agent_mtls.mtls_status(current_agent=_agent(did), db=None)
    return out["spire_entry_exists"]


@pytest.mark.asyncio
@pytest.mark.parametrize("mode, answer, says", [
    ("local", (0, "Found 1 entry\nEntry ID      : e-1\n"), True),
    ("local", (0, "Found 0 entries\n"), False),
    ("runner", (0, "Found 0 entries\n"), False),
    ("local", (1, ""), None),
    ("local", RuntimeError("no answer"), None),
    ("proxy", (0, "Found 0 entries\n"), None),
])
async def test_an_agents_own_status_follows_the_same_rule(server, monkeypatch, mode, answer, says):
    server.mode, server.one = mode, answer
    assert await _own_status(monkeypatch, A) is says
    assert await _own_status(monkeypatch, C) is None
