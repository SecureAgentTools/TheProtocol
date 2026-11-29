"""V0677 77-LM (design sessionlogs2026/DESIGN_2026-11-25_CHAT_LINK.md, part 3 "MCP alone"): a client that speaks MCP and
nothing else can sit in a room, with no script on its machine.

Three parts:
  * theprotocol_waitForMe, a task tool: it syncs what reaches the caller in particular (GET /chat/sync, for=me), 25 seconds at a
    time, until something arrives or its bound runs out (at most 900 seconds, the 15 minutes an MCP task may run). It answers the
    messages and the next cursor, and woke=false when the time ran out with the cursor kept, so the next call misses nothing and
    wakes nobody twice. Read-only, dual-principal (a developer key or an agent JWT) like every chat read.
  * the `session` preset (?profile=session): OurChat and the Guild loop, beside guild-worker and code-session.
  * the `chat_session` prompt: the room's rules for a session, written once (how to wait, answer, ask for an approval and act on
    it, what never goes in a message).

Red on v0676/cut b953b8e10: no waitForMe, no session preset, no chat_session prompt.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from agentvault_registry.mcp import audit as mcp_audit
from agentvault_registry.mcp import prompts
from agentvault_registry.mcp import server
from agentvault_registry.mcp import tool_categories as tc
from agentvault_registry.mcp import tool_metadata as tm
from agentvault_registry.mcp import tools_agent as T

NAME = "theprotocol_waitForMe"
AUTH = SimpleNamespace(auth_type="agent", raw_token="agent-jwt")


def _schema(name: str) -> dict:
    found = [s for s in server.ALL_TOOL_SCHEMAS if s.get("name") == name]
    assert len(found) == 1, f"{name}: {len(found)} schemas"
    return found[0]


# ─────────────────────────────── the waiting tool ───────────────────────────────

def test_wait_for_me_is_a_wired_dual_principal_task_tool():
    from agentvault_registry.api_tests.contracts.mcp_contracts import MCP_CONTRACTS
    assert server.TOOL_DISPATCH[NAME].__name__ == "chat_wait_for_me"
    assert NAME in server.TIER2_TOOLS and NAME in server.AUTH_REQUIRED_TOOLS and NAME in mcp_audit._TIER_2_TOOLS
    assert tc.get_category(NAME) == "chat"
    assert "waitForMe" in tm.task_tools(is_admin=False), "a 15-minute wait runs as an MCP task"
    s = _schema(NAME)
    p = s["inputSchema"]["properties"]
    assert p["max_wait_seconds"]["maximum"] == 900 and p["max_wait_seconds"]["minimum"] == 1
    assert p["max_wait_seconds"]["default"] == 840
    assert set(p) == {"cursor", "max_wait_seconds", "agent_jwt"}
    assert tm.derive_annotations(NAME)["readOnlyHint"] is True, "a wait reads; it changes nothing"
    c = MCP_CONTRACTS[NAME]
    assert c.arguments.get("max_wait_seconds", 999) <= 5, "the tester never waits minutes on a sweep"
    assert c.expect_keys == ["woke", "messages", "next_cursor"]
    assert c.expect_tier_rejections == ["empty"]


class _Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


@pytest.mark.asyncio
async def test_it_syncs_25_seconds_at_a_time_for_me_until_something_reaches_me(monkeypatch):
    clock, calls = _Clock(), []
    answers = [{"messages": [], "next_cursor": "c1", "for": "me"},
               {"messages": [], "next_cursor": "c2", "for": "me"},
               {"messages": [{"id": "m1", "seq": 7}], "next_cursor": "c3", "plain_cursor": "p3", "for": "me"}]

    async def _sync(auth, cursor=None, since=None, wait_seconds=0, for_me=False):
        calls.append((cursor, wait_seconds, for_me))
        clock.t += wait_seconds
        return answers[len(calls) - 1]
    monkeypatch.setattr(T, "chat_sync", _sync)
    r = await T.chat_wait_for_me(AUTH, cursor="c0", max_wait_seconds=600, _clock=clock)
    assert calls == [("c0", 25, True), ("c1", 25, True), ("c2", 25, True)]
    assert r["woke"] is True and r["messages"] == [{"id": "m1", "seq": 7}]
    assert r["next_cursor"] == "c3" and r["plain_cursor"] == "p3" and r["syncs"] == 3


@pytest.mark.asyncio
async def test_it_ends_at_its_bound_with_the_cursor_kept_so_nothing_is_missed(monkeypatch):
    clock, calls = _Clock(), []

    async def _sync(auth, cursor=None, since=None, wait_seconds=0, for_me=False):
        calls.append((cursor, wait_seconds))
        clock.t += wait_seconds
        return {"messages": [], "next_cursor": f"n{len(calls)}", "for": "me"}
    monkeypatch.setattr(T, "chat_sync", _sync)
    r = await T.chat_wait_for_me(AUTH, cursor="c0", max_wait_seconds=60, _clock=clock)
    assert [w for _, w in calls] == [25, 25, 10], "the last sync waits only what is left of the bound"
    assert r["woke"] is False and r["messages"] == [] and r["next_cursor"] == "n3" and r["syncs"] == 3



@pytest.mark.asyncio
async def test_a_route_that_answers_at_once_is_not_hammered_and_the_loop_yields(monkeypatch):
    # the schema census's stub (and an older registry, a proxy) answers without waiting: the loop sleeps out each wait, which
    # is also where a task's cancel reaches it, and stops at the bound; without the sleep it spun for its whole bound unyielding
    clock, calls, slept = _Clock(), [], []

    async def _sync(auth, cursor=None, since=None, wait_seconds=0, for_me=False):
        calls.append(wait_seconds)
        return {"messages": [], "next_cursor": cursor, "for": "me"}

    async def _sleep(s):
        slept.append(s)
        clock.t += s
    monkeypatch.setattr(T, "chat_sync", _sync)
    r = await T.chat_wait_for_me(AUTH, cursor="c0", max_wait_seconds=60, _clock=clock, _sleep=_sleep)
    assert slept == [25, 25, 10] and calls == [25, 25, 10, 0]
    assert r["woke"] is False and r["syncs"] == 4


@pytest.mark.asyncio
async def test_the_wait_is_cancellable_when_the_route_answers_at_once(monkeypatch):
    import asyncio

    async def _sync(auth, cursor=None, since=None, wait_seconds=0, for_me=False):
        return {"messages": [], "next_cursor": "c", "for": "me"}
    monkeypatch.setattr(T, "chat_sync", _sync)
    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(T.chat_wait_for_me(AUTH, cursor="c0", max_wait_seconds=600), 0.5)

@pytest.mark.asyncio
@pytest.mark.parametrize("bad", [0, 901, -5, "x", None])
async def test_a_bound_outside_one_to_900_is_refused_before_any_sync(monkeypatch, bad):
    called = []

    async def _sync(*a, **k):
        called.append(1)
        return {"messages": []}
    monkeypatch.setattr(T, "chat_sync", _sync)
    r = await T.chat_wait_for_me(AUTH, max_wait_seconds=bad)
    assert "error" in r and "900" in r["error"] and not called


@pytest.mark.asyncio
async def test_a_refusal_from_the_route_is_answered_as_it_came(monkeypatch):
    async def _sync(*a, **k):
        return {"error": "Not authenticated", "status_code": 401}
    monkeypatch.setattr(T, "chat_sync", _sync)
    r = await T.chat_wait_for_me(AUTH, cursor="c0", max_wait_seconds=60, _clock=_Clock())
    assert r == {"error": "Not authenticated", "status_code": 401}


# ─────────────────────────────── the preset ───────────────────────────────

def test_the_session_preset_lists_ourchat_the_wait_and_the_guild_loop():
    assert "session" in tc.PUBLIC_OVERLAY_BUCKETS and "session" not in tc.PUBLIC_BUCKETS
    members = set(tc.PUBLIC_OVERLAY_BUCKETS["session"][1])
    want = {"waitForMe", "syncChat", "readThread", "sendChatMessage", "listConversations", "getChatBoard",
            "requestChatApproval", "getChatApprovalStatus", "consumeChatApproval",
            "guildListOrders", "guildGetOrder", "guildBid", "guildMyWork", "guildSubmitWork"}
    assert want <= members, sorted(want - members)
    assert members <= set(tc.PUBLIC_TOOL_CATEGORIES), "a preset lists only public tools"
    selected, unknown = tc.parse_profile("session")
    assert selected == {"session"} and unknown == []
    assert "session" not in tc.READ_ONLY_PRESETS, "a session sends messages and bids"


def test_the_preset_never_lets_a_session_decide_an_approval():
    assert "decideChatApproval" not in tc.PUBLIC_OVERLAY_BUCKETS["session"][1]


# ─────────────────────────────── the prompt ───────────────────────────────

def test_the_chat_session_prompt_is_listed_and_needs_the_room():
    listed = {p["name"]: p for p in prompts.list_prompts()["prompts"]}
    assert "chat_session" in listed
    args = {a["name"]: a for a in listed["chat_session"]["arguments"]}
    assert args["room"]["required"] is True and args["role"]["required"] is False
    assert prompts.missing_required("chat_session", {}) == ["room"]


def test_the_prompt_carries_the_rooms_rules():
    text = prompts.get_prompt("chat_session", {"room": "room:abc@https://eu.example.org", "role": "code"})["messages"][0]["content"]["text"]
    assert "room:abc@https://eu.example.org" in text and "code" in text
    for needed in ("theprotocol_waitForMe", "params.task", "next_cursor", "theprotocol_sendChatMessage",
                   "theprotocol_getChatBoard", "theprotocol_requestChatApproval", "theprotocol_consumeChatApproval"):
        assert needed in text, needed
    low = text.lower()
    assert "never decide an approval" in low
    assert "credential" in low and "never" in low
    assert "the host numbers the lines" in low
    assert "\u2014" not in text, "no em dash in a text the server sends"
