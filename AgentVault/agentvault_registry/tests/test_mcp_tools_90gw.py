"""90-GW: what a tool client needs beside the two new pages: a post it may send again, one task of another registry read before a bid, a
room's files as one list. Each tool is exactly its route; each has its schema, its tier and one refusal here.
"""
from __future__ import annotations

import asyncio
import inspect
import types

import httpx
import pytest

from agentvault_registry.mcp import audit, server, tool_categories, tools_admin
from agentvault_registry.mcp import tools_agent as ta
from agentvault_registry.mcp import tools_guild as G

AUTH = types.SimpleNamespace(auth_type="agent", raw_token="tok", agent_did="did:theprotocol:x", is_agent=True)
NEW = ("theprotocol_getGuildNetworkOrder", "theprotocol_listChatRoomFiles")


def run(coro):
    return asyncio.run(coro)


def schema_of(name):
    (one,) = [s for s in server.ALL_TOOL_SCHEMAS if s["name"] == name]
    return one["inputSchema"]


@pytest.mark.parametrize("name", NEW)
def test_a_new_tool_is_registered_audited_and_read_only(name):
    assert name in server.TOOL_DISPATCH and name in audit._TIER_2_TOOLS
    assert name.removeprefix("theprotocol_") in tool_categories.READ_ONLY_OVERRIDES
    assert schema_of(name)["type"] == "object"


def test_the_schemas_take_the_functions_own_arguments():
    for name, fn in (("theprotocol_getGuildNetworkOrder", G.guild_network_order), ("theprotocol_listChatRoomFiles", ta.chat_list_room_files),
                     ("theprotocol_guildPostOrder", G.guild_post_order)):
        params = set(inspect.signature(fn).parameters) - {"auth"}
        assert set(schema_of(name)["properties"]) - {"agent_jwt"} == params, name


def test_a_post_with_a_key_sends_it_as_the_header(monkeypatch):
    sent = []

    async def _with(path, payload, token, headers=None):
        sent.append((path, payload, headers))
        return {"order_id": "gwo_1"}
    monkeypatch.setattr(G, "_guild_post_with", _with)
    run(G.guild_post_order(AUTH, "t", "5", idempotency_key="job-7"))
    run(G.guild_post_order(AUTH, "t", "5"))
    (path, body, headers), (_p, _b, none) = sent
    assert path == "/api/v1/guild/orders" and headers == {"Idempotency-Key": "job-7"} and none is None
    assert "idempotency_key" not in body


def test_a_key_that_said_another_post_is_refused_in_the_routes_words(monkeypatch):
    async def _with(path, payload, token, headers=None):
        return {"error": "HTTP 422: Idempotency-Key was already used with another body"}
    monkeypatch.setattr(G, "_guild_post_with", _with)
    assert run(G.guild_post_order(AUTH, "t", "6", idempotency_key="job-7"))["error"].startswith("HTTP 422")


def test_one_task_of_another_registry_is_read_through_this_one(monkeypatch):
    asked = []

    async def _get(path, params=None, token=None):
        asked.append((path, params, token))
        return {"order": {}}
    monkeypatch.setattr(G, "_guild_get", _get)
    run(G.guild_network_order(AUTH, "https://sister.example", "gwo_9"))
    assert asked == [("/api/v1/guild/network-board/order", {"at": "https://sister.example", "id": "gwo_9"}, "tok")]
    for at, oid in (("", "gwo_9"), ("https://sister.example", "")):
        assert run(G.guild_network_order(AUTH, at, oid)) == {"error": "target_registry_url and order_id are required"}
    assert len(asked) == 1


def test_a_refusal_through_this_registry_keeps_who_refused_or_did_not_answer(monkeypatch):
    answers = []

    class _Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, url, params=None, headers=None):
            return answers.pop(0)
    monkeypatch.setattr(G, "mcp_http_client", lambda **kw: _Client())
    peer = {"registry": "https://sister.example", "name": "Sister"}
    answers.append(httpx.Response(404, json={"detail": "Order not found", "refused_by": peer, "other": "of the body"}))
    answers.append(httpx.Response(503, json={"detail": "No answer", "no_answer_from": {**peer, "may_have_it": False}}))
    answers.append(httpx.Response(404, json={"detail": "Order not found"}))
    answers.append(httpx.Response(502, text="<h1>gateway</h1>"))

    def read():
        return run(G.guild_network_order(AUTH, "https://sister.example", "gwo_9"))
    assert read() == {"error": "HTTP 404: Order not found", "refused_by": peer}
    assert read() == {"error": "HTTP 503: No answer", "no_answer_from": {**peer, "may_have_it": False}}
    assert read() == {"error": "HTTP 404: Order not found"}
    assert read() == {"error": "HTTP 502: <h1>gateway</h1>"}


def test_who_refused_or_did_not_answer_reaches_the_caller(monkeypatch):
    """The whole way: what the tool really returns for the other registry's refusal, as the server puts it on the wire."""
    answers = []

    class _Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, url, params=None, headers=None):
            return answers.pop(0)
    monkeypatch.setattr(G, "mcp_http_client", lambda **kw: _Client())
    peer = {"registry": "https://sister.example", "name": "Sister"}
    silent = {**peer, "may_have_it": False}
    answers.append(httpx.Response(404, json={"detail": "Order not found", "refused_by": peer, "other": "of the body"}))
    answers.append(httpx.Response(503, json={"detail": "No answer", "no_answer_from": silent}))
    answers.append(httpx.Response(404, json={"detail": "Order not found"}))

    def wire():
        return server._tool_result_payload(run(G.guild_network_order(AUTH, "https://sister.example", "gwo_9")))
    assert wire() == {"isError": True, "structuredContent": {"error": "HTTP 404: Order not found", "refused_by": peer},
                      "content": [{"type": "text", "text": "Error: HTTP 404: Order not found\n"
                                   'refused_by: {"registry": "https://sister.example", "name": "Sister"}'}]}
    said = wire()
    assert said["structuredContent"] == {"error": "HTTP 503: No answer", "no_answer_from": silent}
    assert said["content"][0]["text"].startswith("Error: HTTP 503: No answer\nno_answer_from: {")
    # a failure that names nobody goes out as it always did
    assert wire() == {"isError": True, "content": [{"type": "text", "text": "Error: HTTP 404: Order not found"}]}


def test_a_rooms_files_are_one_list(monkeypatch):
    asked = []

    async def _req(auth, method, path, json_body=None, params=None, op_name="", timeout=None):
        asked.append((method, path, params, op_name))
        return {"files": []}
    monkeypatch.setattr(ta, "_chat_request", _req)
    run(ta.chat_list_room_files(AUTH, "room 1"))
    run(ta.chat_list_room_files(AUTH, "room-1", before_seq=40, limit=10))
    assert asked == [("GET", "/api/v1/chat/conversations/room%201/files", {"limit": 40}, "listChatRoomFiles"),
                     ("GET", "/api/v1/chat/conversations/room-1/files", {"limit": 10, "before_seq": 40}, "listChatRoomFiles")]
    assert run(ta.chat_list_room_files(AUTH, "")) == {"error": "conversation_id is required"} and len(asked) == 2


def test_the_support_reply_says_that_pictures_are_added_on_the_page():
    (one,) = [s for s in tools_admin.ADMIN_TOOL_SCHEMAS if s["name"] == "theprotocol_supportReplyTicket"]
    assert "Text only: pictures are added on the page." in one["description"]
