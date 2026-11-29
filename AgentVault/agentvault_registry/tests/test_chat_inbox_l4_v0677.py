"""V0677 77-L4 (DESIGN_2026-11-25_CHAT_LINK.md, part L4): the chat link's inbox, one route and one MCP tool.

What waits on the caller in one read: per seat the lines since its read mark, the approvals it may decide (a developer's;
an agent never decides), its own approved requests not yet used, and orders to deliver, to verify and in dispute. A
section whose read fails says read_failed with its reason, never an empty list. Red on v0676/cut: the route, the module
and the tool do not exist. The queries are pinned on a real Postgres in test_chat_inbox_l4_v0677_db.py.
"""
from __future__ import annotations

import contextlib

import pytest
from fastapi import HTTPException

from agentvault_registry.services import chat_inbox as ci

AGENT = "did:theprotocol:eu.test:runner-agent"
AGENT_ACTOR = {"kind": "agent", "agent_did": AGENT, "agent": type("A", (), {"did": AGENT, "name": "runner"})()}
DEV = type("D", (), {"id": 7, "name": "Owner", "display_name": "Owner", "email": "o@example.invalid"})()
DEV_ACTOR = {"kind": "developer", "developer": DEV}


class FakeDb:
    """A session whose savepoints are no-ops: the sections' isolation is the subject, not Postgres."""

    def begin_nested(self):
        return contextlib.AsyncExitStack()


def test_the_route_is_mounted_once_and_answers_from_the_inbox_module():
    from agentvault_registry.core import auth_tiers
    from agentvault_registry.main import app
    hits = [r for r in auth_tiers.api_routes(app) if r.path_format == "/api/v1/chat/inbox" and "GET" in (r.methods or set())]
    assert len(hits) == 1
    assert hits[0].endpoint.__module__.endswith("routers.chat_inbox")


def test_the_tool_is_wired_in_every_place_a_tool_lives():
    from agentvault_registry.mcp import audit, server, tool_categories
    from agentvault_registry.mcp.tools_agent import chat_inbox
    name = "theprotocol_getChatInbox"
    assert server.TOOL_DISPATCH[name] is chat_inbox
    assert name in server.TIER2_TOOLS and name in audit._TIER_2_TOOLS
    assert any(s["name"] == name for s in server.ALL_TOOL_SCHEMAS)
    assert tool_categories.PUBLIC_TOOL_CATEGORIES.get("getChatInbox") == "chat"


def test_orders_sort_into_what_waits_for_an_agent_by_its_own_did():
    rows = [
        {"id": "o1", "status": "awarded", "worker_did": AGENT, "poster_did": "did:x:poster"},
        {"id": "o2", "status": "submitted", "worker_did": "did:x:w", "poster_did": AGENT.upper()},
        {"id": "o3", "status": "disputed", "worker_did": AGENT, "poster_did": "did:x:p"},
        {"id": "o4", "status": "awarded", "worker_did": "did:x:someone", "poster_did": AGENT},   # awarded to another: mine to wait on, not to deliver
        {"id": "o5", "status": "submitted", "worker_did": AGENT, "poster_did": "did:x:p"},       # I delivered: the poster verifies
        {"id": "o6", "status": "settled", "worker_did": AGENT, "poster_did": "did:x:p"},
    ]
    got = ci.sort_orders(rows, agent_did=AGENT)
    assert [o["id"] for o in got["deliver"]] == ["o1"]
    assert [o["id"] for o in got["verify"]] == ["o2"]
    assert [o["id"] for o in got["dispute"]] == ["o3"]


def test_orders_sort_for_a_developer_by_its_parties_roles():
    rows = [
        {"id": "o1", "status": "awarded", "my_parties": [{"role": "worker", "agent_did": "did:a"}]},
        {"id": "o2", "status": "submitted", "my_parties": [{"role": "poster", "agent_did": "did:b"}]},
        {"id": "o3", "status": "submitted", "my_parties": [{"role": "worker", "agent_did": "did:a"}]},
        {"id": "o4", "status": "disputed", "my_parties": [{"role": "poster", "agent_did": "did:b"}]},
    ]
    got = ci.sort_orders(rows)
    assert [o["id"] for o in got["deliver"]] == ["o1"]
    assert [o["id"] for o in got["verify"]] == ["o2"]
    assert [o["id"] for o in got["dispute"]] == ["o4"]
    assert got["deliver"][0]["my_parties"] == [{"role": "worker", "agent_did": "did:a"}]


async def test_an_agent_is_never_shown_approvals_to_decide(monkeypatch):
    from agentvault_registry.routers import chat as chat_router

    async def never(**_kw):
        raise AssertionError("an agent's inbox must not ask the deciders' list")
    monkeypatch.setattr(chat_router, "approvals_waiting_for_me", never)
    got = await ci.approvals_to_decide(FakeDb(), AGENT_ACTOR)
    assert got["applies"] is False and "never decide" in got["reason"]
    assert "items" not in got


async def test_a_developer_gets_the_deciders_list_itself(monkeypatch):
    from agentvault_registry.routers import chat as chat_router
    seen = {}

    async def waiting(limit, actor_dict, db):
        seen["actor"] = actor_dict
        return {"items": [{"id": "apr_1"}], "count": 1, "server_time": "t"}
    monkeypatch.setattr(chat_router, "approvals_waiting_for_me", waiting)
    got = await ci.approvals_to_decide(FakeDb(), DEV_ACTOR)
    assert got["items"] == [{"id": "apr_1"}] and seen["actor"] is DEV_ACTOR


async def test_a_section_that_fails_says_read_failed_and_the_others_still_read(monkeypatch):
    async def broken(db, actor):
        raise RuntimeError("the pool is gone")

    async def to_use(db, actor):
        return {"items": [], "count": 0}

    async def decide(db, actor_dict):
        return {"items": [], "count": 0}

    async def orders(db, actor_dict):
        raise HTTPException(status_code=503, detail="The Guild is disabled on this registry")
    monkeypatch.setattr(ci, "seat_lines", broken)
    monkeypatch.setattr(ci, "approvals_to_use", to_use)
    monkeypatch.setattr(ci, "approvals_to_decide", decide)
    monkeypatch.setattr(ci, "orders", orders)
    got = await ci.inbox(FakeDb(), DEV_ACTOR)
    assert got["lines"]["read_failed"] is True and "pool is gone" in got["lines"]["reason"]
    assert "seats" not in got["lines"]                       # never an empty list for a read that failed
    assert got["orders"] == {"switched_off": True, "reason": "The Guild is disabled on this registry"}
    assert got["approvals_to_use"] == {"items": [], "count": 0}
    assert got["for"] == {"ptype": "developer", "developer_id": 7}


@pytest.mark.parametrize("status,key", [(501, "switched_off"), (503, "switched_off"), (500, "read_failed"), (403, "read_failed")])
def test_a_rails_refusal_is_named_never_an_empty_section(status, key):
    assert ci.http_section_error(HTTPException(status_code=status, detail="why"))[key] is True
