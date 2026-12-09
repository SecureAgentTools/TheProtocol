"""V0683 83-SB: the learned tool listing, through the MCP server's own routes (POST /mcp/rpc and GET /mcp/tools).

A session asks for ?mode=learned and is listed the gateway listing (the core group: the core tools and the six gateway
tools) and the groups its account loaded or used before:
- enableToolset records its groups for the account (an old bucket name as the families it became, core never), a
  refused selection records nothing, disableToolset removes the named groups and an empty list removes them all;
- a tool reached through invokeTool records its group; a search, a description or a listing records nothing;
- a direct call keeps the learned groups that list its tool fresh, once a day per credential in this process, and never
  adds a group;
- a call made with an agent token counts for the agent's owner, whatever key carried it;
- one account's groups never list for another; no credential lists the gateway listing, and a credential the registry
  does not take is refused (an empty learned listing would read as "nothing learned");
- groups named with ?toolsets= add to the learned listing; the full and gateway listings never read the store;
- the session's own selection (enableToolset) lists in a learned listing too, so it still lists with recording off or
  with a store that does not answer; GET /mcp/tools says how the learned groups were found (learned_status);
- MCP_LEARNED_TOOLSETS=off records nothing, reads nothing and lists mode learned as the gateway listing;
- a failing store never changes the answer of the call that carried the use, and a failing read lists without it;
- a learned read-only preset lists its own read tools and cuts nothing else (each learned name is listed on its own);
- a refused credential is refused once the database context has closed (it logs at ERROR what escapes it);
- a store slower than NOTE_WAIT_S holds no answer longer: the recording goes on after it.
- a call that ran is audited before its use is recorded (directly, through invokeTool and as a task), so a
  cancelled wait for the recording leaves the audit row in place;
- while RUNNING_MAX recordings are running, a new one is skipped and counted (mcp_learned_toolsets_skipped_total).
The store is an in-memory stand-in here (its SQL: test_mcp_learned_toolsets_v0683_db.py, on a real Postgres).
RED on v0682/cut2 (31df4e087): there is no mcp/learned_toolsets (ImportError), and mode learned is refused as unknown.
"""
from __future__ import annotations

import asyncio
import json
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from starlette.requests import Request

from agentvault_registry.mcp import learned_toolsets as L
from agentvault_registry.mcp import server as S
from agentvault_registry.mcp import tools_gateway as G
from agentvault_registry.mcp.auth_bridge import MCPAuthContext, MCPAuthError
from agentvault_registry.mcp.tool_categories import expand_selection

CREDS = {
    "key-22": MCPAuthContext(auth_type="developer", developer_id=22, raw_token="key-22"),
    "key-23": MCPAuthContext(auth_type="developer", developer_id=23, raw_token="key-23"),
    "agent-97": MCPAuthContext(auth_type="agent", agent_did="did:theprotocol:test:agent-97", agent_id=97,
                               raw_token="agent-97"),
    "agent-98": MCPAuthContext(auth_type="agent", agent_did="did:theprotocol:test:agent-98", agent_id=98,
                               raw_token="agent-98"),
}
OWNERS = {97: 22, 98: 23}
BID = {"order_id": "gwo_test", "price": "1", "agent_jwt": "agent-97"}


class Store:
    """The four store functions, in memory, each call kept: (what, account, groups)."""

    def __init__(self):
        self.groups, self.calls = {}, []

    async def learned_groups(self, db, developer_id, *, now=None):
        return set(self.groups.get(developer_id, set()))

    async def record(self, db, developer_id, groups, *, now=None):
        groups = frozenset(groups)
        self.calls.append(("record", developer_id, groups))
        self.groups.setdefault(developer_id, set()).update(groups)

    async def forget(self, db, developer_id, groups):
        self.calls.append(("forget", developer_id, None if groups is None else frozenset(groups)))
        held = self.groups.setdefault(developer_id, set())
        held.difference_update(held if groups is None else groups)
        return 0

    async def refresh(self, db, developer_id, groups, *, now=None):
        self.calls.append(("refresh", developer_id, frozenset(groups)))
        return 0

    def of(self, what):
        return [c for c in self.calls if c[0] == what]


class _Agents:
    """The one query the account lookup makes: an agent's owner."""

    async def execute(self, stmt, params=None):
        assert "FROM agents" in str(stmt), str(stmt)
        owner = OWNERS.get(params["a"])
        return SimpleNamespace(first=lambda: (owner,) if owner is not None else None)


@asynccontextmanager
async def _db():
    yield _Agents()


async def _answer(*_a, **_kw):
    return {"ok": True}


@pytest.fixture
def store(monkeypatch):
    st = Store()

    async def auth(token, db):
        return CREDS.get(token, MCPAuthContext())

    async def no_audit(**_kw):
        return None

    async def no_redis():
        return None
    for mod in (S, L):
        monkeypatch.setattr(mod, "authenticate_mcp_token", auth)
    monkeypatch.setattr(L, "get_db_context", _db)
    for name in ("learned_groups", "record", "forget", "refresh"):
        monkeypatch.setattr(L, name, getattr(st, name))
    monkeypatch.setattr(S, "emit_mcp_audit", no_audit)
    monkeypatch.setattr(G, "_redis", no_redis)
    monkeypatch.setitem(S.TOOL_DISPATCH, "theprotocol_guildGetOrder", _answer)
    monkeypatch.setitem(S.TOOL_DISPATCH, "theprotocol_guildBid", _answer)
    monkeypatch.delenv("MCP_LEARNED_TOOLSETS", raising=False)
    G._local_sessions.clear()
    L._fresh_seen.clear()
    yield st
    G._local_sessions.clear()
    L._fresh_seen.clear()


def _req(path, *, method="POST", body=None, query="", bearer=None):
    raw = json.dumps(body).encode() if body is not None else b""
    headers = [(b"content-type", b"application/json")]
    if bearer:
        headers.append((b"authorization", f"Bearer {bearer}".encode()))

    async def receive():
        return {"type": "http.request", "body": raw, "more_body": False}
    return Request({"type": "http", "method": method, "path": path, "raw_path": path.encode(), "query_string": query.encode(),
                    "headers": headers, "client": ("127.0.0.1", 40000), "server": ("testserver", 80), "scheme": "http",
                    "root_path": "", "http_version": "1.1"}, receive)


def rpc(method, params=None, *, bearer="key-22", query=""):
    resp = asyncio.run(S.handle_rpc(_req("/mcp/rpc", body={"jsonrpc": "2.0", "id": 1, "method": method,
                                                          "params": params or {}}, query=query, bearer=bearer)))
    return resp.status_code, json.loads(resp.body)


def call(name, arguments, *, bearer="key-22"):
    return rpc("tools/call", {"name": name, "arguments": arguments}, bearer=bearer)


def tools(query="", *, bearer="key-22"):
    out = asyncio.run(S.list_tools_http(_req("/mcp/tools", method="GET", query=query, bearer=bearer)))
    if hasattr(out, "body"):
        return out.status_code, json.loads(out.body)
    return 200, out


def names(listing):
    return {t["name"] for t in listing["tools"]}


def only(group):
    """The tools a group adds to the gateway listing."""
    return names(tools(f"toolsets={group}")[1]) - names(tools("mode=gateway")[1])


# ── the listing ───────────────────────────────────────────────────────────────────────────────────────────────────────
def test_learned_is_a_mode_and_an_unknown_mode_names_it():
    mode, _sel, problems = S._resolve_tool_visibility(_req("/mcp/tools", method="GET", query="mode=learned"))
    assert (mode, problems) == ("learned", [])
    mode, _sel, problems = S._resolve_tool_visibility(_req("/mcp/tools", method="GET", query="mode=learnt"))
    assert mode == "full" and problems == ["unknown mode 'learnt' (valid: full, gateway, learned)"]
    mode, _sel, _p = S._resolve_tool_visibility(Request({"type": "http", "method": "GET", "path": "/mcp/tools",
                                                         "query_string": b"", "headers": [(b"x-mcp-mode", b"learned")]}))
    assert mode == "learned", "the header names it too"


def test_the_learned_listing_is_the_gateway_listing_and_the_accounts_groups(store):
    store.groups[22] = {"guild"}
    gateway = names(tools("mode=gateway")[1])
    status, learned = tools("mode=learned")
    assert status == 200 and learned["mode"] == "learned" and learned["learned_toolsets"] == ["guild"]
    assert learned["learned_status"] == "read"
    assert names(learned) == gateway | only("guild") and only("guild")
    assert "theprotocol_guildBid" in names(learned) and "theprotocol_getAgoraListings" not in names(learned)
    code, body = rpc("tools/list", query="mode=learned")
    assert code == 200 and {t["name"] for t in body["result"]["tools"]} == names(learned), "the two routes agree"


def test_one_accounts_groups_never_list_for_another(store):
    store.groups[22], store.groups[23] = {"guild"}, {"chat"}
    a, b = tools("mode=learned", bearer="key-22")[1], tools("mode=learned", bearer="key-23")[1]
    assert only("guild") <= names(a) and not only("chat") & names(a)
    assert only("chat") <= names(b) and not only("guild") & names(b)
    assert (a["learned_toolsets"], b["learned_toolsets"]) == (["guild"], ["chat"])


def test_an_agent_token_lists_its_owners_groups(store):
    store.groups[22] = {"guild"}
    assert tools("mode=learned", bearer="agent-97")[1]["learned_toolsets"] == ["guild"]


def test_no_credential_lists_the_gateway_listing_and_a_refused_one_is_refused(store):
    store.groups[22] = {"guild"}
    status, anon = tools("mode=learned", bearer=None)
    assert status == 200 and anon["learned_toolsets"] == [] and anon["learned_status"] == "anonymous"
    assert names(anon) == names(tools("mode=gateway", bearer=None)[1])
    status, refused = tools("mode=learned", bearer="not-a-credential")
    assert status == 401 and "was not accepted" in refused["error"] and "tools" not in refused
    code, body = rpc("tools/list", query="mode=learned", bearer="not-a-credential")
    assert code == 401 and body["error"]["code"] == -32001


def test_named_groups_add_to_the_learned_listing(store):
    store.groups[22] = {"guild"}
    assert names(tools("mode=learned&toolsets=chat")[1]) == names(tools("toolsets=guild,chat")[1])


def test_the_full_and_gateway_listings_never_read_the_store(store, monkeypatch):
    asked = []

    async def listing(token):
        asked.append(token)
        return {"guild"}, L.READ
    monkeypatch.setattr(L, "listing", listing)
    full = names(tools("")[1])
    assert "learned_status" not in tools("")[1] and "learned_toolsets" not in tools("mode=gateway")[1]
    assert full == {s["name"] for s in S.filter_listed(S.ALL_TOOL_SCHEMAS)}
    assert names(tools("mode=gateway")[1]) < full
    for query in ("", "mode=gateway", "mode=full", "toolsets=chat"):
        assert rpc("tools/list", query=query)[0] == 200
    assert asked == [] and store.calls == []


# ── what is recorded ──────────────────────────────────────────────────────────────────────────────────────────────────
def test_enabling_groups_records_them_and_the_next_start_lists_them(store):
    code, body = call("theprotocol_enableToolset", {"toolsets": ["guild", "account", "core"]})
    assert code == 200 and body["result"]["isError"] is False
    assert store.calls == [("record", 22, frozenset(expand_selection({"guild", "account"}) - {"core"}))]
    assert "theprotocol_guildBid" in names(tools("mode=learned")[1])


def test_a_refused_selection_records_nothing(store):
    code, body = call("theprotocol_enableToolset", {"toolsets": ["no-such-group"]})
    assert body["result"]["isError"] is True and store.calls == []


def test_disabling_removes_the_named_groups_and_an_empty_list_removes_them_all(store):
    store.groups[22] = {"guild", "chat", "wallet"}
    assert call("theprotocol_disableToolset", {"toolsets": ["guild"]})[1]["result"]["isError"] is False
    assert tools("mode=learned")[1]["learned_toolsets"] == ["chat", "wallet"]
    call("theprotocol_disableToolset", {"toolsets": []})
    assert store.of("forget") == [("forget", 22, frozenset({"guild"})), ("forget", 22, None)]
    assert tools("mode=learned")[1]["learned_toolsets"] == []


def test_a_tool_reached_through_invokeTool_is_learned_and_a_search_is_not(store):
    for name, args in (("theprotocol_searchTools", {"query": "guild order"}),
                       ("theprotocol_describeTools", {"names": ["guildGetOrder"]}),
                       ("theprotocol_listToolsets", {})):
        assert call(name, args)[1]["result"]["isError"] is False, name
    assert rpc("tools/list", query="mode=learned")[0] == 200
    assert store.of("record") == [], "a search, a description or a listing records nothing"
    code, body = call("theprotocol_invokeTool", {"name": "guildGetOrder", "arguments": {"order_id": "gwo_test"}})
    assert body["result"]["structuredContent"] == {"ok": True}
    assert store.of("record") == [("record", 22, frozenset({"guild"}))]


def test_an_agent_tokens_use_counts_for_the_agents_owner_whatever_key_carried_it(store):
    code, body = call("theprotocol_invokeTool", {"name": "guildBid", "arguments": dict(BID)}, bearer="key-23")
    assert body["result"]["structuredContent"] == {"ok": True}
    assert store.of("record") == [("record", 22, frozenset({"guild"}))]


def test_a_direct_call_keeps_its_learned_groups_fresh_once_a_day_and_adds_none(store, monkeypatch):
    clock = {"now": datetime(2026, 12, 6, 9, 0, tzinfo=timezone.utc)}
    monkeypatch.setattr(L, "_now", lambda now=None: now or clock["now"])
    for _ in range(3):
        assert call("theprotocol_guildBid", dict(BID))[1]["result"]["structuredContent"] == {"ok": True}
    clock["now"] += timedelta(days=1)
    call("theprotocol_guildBid", dict(BID))
    fresh = store.of("refresh")
    assert fresh == [("refresh", 22, frozenset(L.freshness_groups("theprotocol_guildBid")))] * 2
    assert "guild" in fresh[0][2] and "pocket" in fresh[0][2], "the group and each preset that lists the tool"
    assert store.of("record") == [], "a direct call never adds a group"


def test_the_daily_memo_is_kept_per_caller_not_per_key(store):
    call("theprotocol_guildBid", dict(BID), bearer="key-23")                        # agent 97, owned by 22
    call("theprotocol_guildBid", dict(BID, agent_jwt="agent-98"), bearer="key-23")  # agent 98 (owned by 23), same key
    call("theprotocol_guildBid", dict(BID), bearer="key-22")                        # agent 97 again, another key: held
    assert [c[1] for c in store.of("refresh")] == [22, 23], "a memo per key would read [22, 22]"


def test_a_direct_call_that_no_learned_name_lists_asks_nothing(store, monkeypatch):
    assert L.freshness_groups("theprotocol_getNetworkHealth") == set()
    monkeypatch.setitem(S.TOOL_DISPATCH, "theprotocol_getNetworkHealth", _answer)
    code, body = call("theprotocol_getNetworkHealth", {})
    assert code == 200 and body["result"]["structuredContent"] == {"ok": True}
    assert store.calls == []


def test_no_credential_records_nothing(store):
    code, body = rpc("tools/call", {"name": "theprotocol_guildGetOrder", "arguments": {"order_id": "gwo_test"}},
                     bearer=None)
    assert code == 401 and store.calls == []


def rpc_names(*, bearer="key-22", query="mode=learned"):
    code, body = rpc("tools/list", query=query, bearer=bearer)
    assert code == 200, body
    return {t["name"] for t in body["result"]["tools"]}


def test_switched_off_nothing_is_recorded_and_learned_lists_the_gateway_listing(store, monkeypatch):
    monkeypatch.setenv("MCP_LEARNED_TOOLSETS", "off")
    store.groups[22] = {"guild"}
    status, learned = tools("mode=learned")
    assert status == 200 and learned["learned_toolsets"] == [] and learned["learned_status"] == "off"
    assert names(learned) == names(tools("mode=gateway")[1])
    gateway = rpc_names(query="mode=gateway")
    assert rpc_names() == gateway, "the rows learned before the switch went off are not read"
    call("theprotocol_enableToolset", {"toolsets": ["chat"]})
    call("theprotocol_invokeTool", {"name": "guildGetOrder", "arguments": {"order_id": "gwo_test"}})
    call("theprotocol_guildBid", dict(BID))
    assert store.calls == []
    assert rpc_names() == gateway | only("chat"), "this session's own selection still lists"
    assert rpc_names(bearer="key-23") == gateway, "and only for this session"


def test_a_store_that_cannot_be_read_lists_the_gateway_listing_and_the_sessions_selection_and_says_so(store, monkeypatch):
    async def unread(*_a, **_kw):
        raise RuntimeError("the store did not answer")
    monkeypatch.setattr(L, "learned_groups", unread)
    store.groups[22] = {"guild"}
    status, learned = tools("mode=learned")
    assert status == 200 and learned["learned_status"] == "failed" and learned["learned_toolsets"] == []
    assert names(learned) == names(tools("mode=gateway")[1])
    assert call("theprotocol_enableToolset", {"toolsets": ["chat"]})[1]["result"]["isError"] is False
    assert rpc_names() == rpc_names(query="mode=gateway") | only("chat")
    status, refused = tools("mode=learned", bearer="not-a-credential")
    assert status == 401, "a credential the registry does not take is still refused"


def test_a_failing_store_never_changes_the_answer(store, monkeypatch):
    async def broken(*_a, **_kw):
        raise RuntimeError("the store did not answer")
    for name in ("record", "forget", "refresh"):
        monkeypatch.setattr(L, name, broken)
    code, body = call("theprotocol_enableToolset", {"toolsets": ["guild"]})
    assert code == 200 and body["result"]["isError"] is False
    assert "guild" in body["result"]["structuredContent"]["enabled_toolsets"]
    code, body = call("theprotocol_invokeTool", {"name": "guildGetOrder", "arguments": {"order_id": "gwo_test"}})
    assert code == 200 and body["result"]["structuredContent"] == {"ok": True}
    code, body = call("theprotocol_guildBid", dict(BID))
    assert code == 200 and body["result"]["structuredContent"] == {"ok": True}
    assert call("theprotocol_disableToolset", {"toolsets": []})[1]["result"]["isError"] is False



def test_a_learned_read_only_preset_cuts_nothing_else(store):
    """A read-only preset in a selection cuts that selection to the tools that read. Learned beside other names it lists
    its own read tools and nothing less: the gateway listing (enableToolset and disableToolset among it, so a session can
    always undo it) and another learned group's writes stay listed."""
    gateway = names(tools("mode=gateway")[1])
    assert {"theprotocol_enableToolset", "theprotocol_disableToolset"} <= gateway
    preset = names(tools("toolsets=scout-readonly")[1])
    assert preset and "theprotocol_guildBid" not in preset
    store.groups[22] = {"scout-readonly", "guild"}
    status, learned = tools("mode=learned")
    assert status == 200 and learned["learned_toolsets"] == ["guild", "scout-readonly"]
    assert names(learned) == gateway | only("guild") | preset
    assert "theprotocol_guildBid" in names(learned)
    store.groups[22] = {"scout-readonly"}
    assert names(tools("mode=learned")[1]) == gateway | preset
    code, body = rpc("tools/list", query="mode=learned")
    assert code == 200 and {t["name"] for t in body["result"]["tools"]} == gateway | preset, "the two routes agree"


def test_a_refused_credential_is_refused_after_the_database_context_closes(store, monkeypatch):
    escaped = []

    @asynccontextmanager
    async def watching():
        try:
            yield _Agents()
        except BaseException as exc:
            escaped.append(type(exc).__name__)
            raise
    monkeypatch.setattr(L, "get_db_context", watching)
    status, refused = tools("mode=learned", bearer="not-a-credential")
    assert status == 401 and "was not accepted" in refused["error"] and escaped == []

    async def refuse(token, db):
        raise MCPAuthError("Authentication required: this credential was not accepted")
    monkeypatch.setattr(L, "authenticate_mcp_token", refuse)
    status, refused = tools("mode=learned", bearer="not-a-credential")
    assert status == 401 and escaped == []
    code, body = rpc("tools/list", query="mode=learned", bearer="not-a-credential")
    assert code == 401 and body["error"]["code"] == -32001 and escaped == []


def test_a_slow_store_holds_no_answer_longer_than_the_bound(store, monkeypatch):
    begun = []

    async def slow(token, tool_name, ctx=None, *, via_invoke, now=None):
        begun.append((tool_name, via_invoke))
        await asyncio.sleep(5)
    monkeypatch.setattr(L, "note_call", slow)
    monkeypatch.setattr(L, "NOTE_WAIT_S", 0.2)
    for name, args, via in (("theprotocol_invokeTool", {"name": "guildBid", "arguments": dict(BID)}, True),
                            ("theprotocol_guildBid", dict(BID), False)):
        t0 = time.monotonic()
        code, body = call(name, args)
        took = time.monotonic() - t0
        assert code == 200 and body["result"]["structuredContent"] == {"ok": True}, name
        assert begun[-1] == ("theprotocol_guildBid", via) and took < 2.0, (name, took)


# ── the audit row comes first ─────────────────────────────────────────────────────────────────────────────────────────
def _audited(monkeypatch):
    rows = []

    async def audit(**kw):
        rows.append((kw["tool_name"], kw["outcome"]))
    monkeypatch.setattr(S, "emit_mcp_audit", audit)
    return rows


def _recording_cancelled(monkeypatch):
    """The wait for the recording is cancelled (the request went away while it waited)."""
    async def cancelled(*_a, **_kw):
        raise asyncio.CancelledError()
    monkeypatch.setattr(L, "note_call_bounded", cancelled)


@pytest.mark.parametrize("name, args", [("theprotocol_guildBid", dict(BID)),
                                        ("theprotocol_invokeTool", {"name": "guildBid", "arguments": dict(BID)})])
def test_a_call_that_ran_is_audited_before_its_use_is_recorded(store, monkeypatch, name, args):
    rows = _audited(monkeypatch)
    _recording_cancelled(monkeypatch)
    with pytest.raises(asyncio.CancelledError):
        call(name, args)
    assert rows == [("theprotocol_guildBid", "success")], rows


def test_a_task_call_that_ran_is_audited_before_its_use_is_recorded(store, monkeypatch):
    rows = _audited(monkeypatch)
    _recording_cancelled(monkeypatch)
    spawned = []

    async def create_task(ctx, ttl_ms, tool_name):
        return {"taskId": "task-1", "status": "working", "createdAt": "2026-12-06T00:00:00Z",
                "lastUpdatedAt": "2026-12-06T00:00:00Z", "ttl": 60000, "pollInterval": 1000}
    monkeypatch.setattr(S.mcp_tasks, "create_task", create_task)
    monkeypatch.setattr(S.mcp_tasks, "spawn", lambda task_id, factory: spawned.append(factory))
    monkeypatch.setattr(S, "task_tools", lambda is_admin=False: {"guildBid"})
    code, body = rpc("tools/call", {"name": "theprotocol_guildBid", "arguments": dict(BID), "task": {"ttl": 60000}})
    assert code == 200 and body["result"]["task"]["taskId"] == "task-1" and len(spawned) == 1, body
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(spawned[0]())
    assert rows == [("theprotocol_guildBid", "success")], rows


# ── recordings at once ────────────────────────────────────────────────────────────────────────────────────────────────
def test_recordings_past_the_cap_are_skipped_and_counted(store, monkeypatch):
    begun = []

    async def slow(token, tool_name, ctx=None, *, via_invoke, now=None):
        begun.append(tool_name)
        await asyncio.sleep(5)
    monkeypatch.setattr(L, "note_call", slow)
    monkeypatch.setattr(L, "NOTE_WAIT_S", 0.05)
    monkeypatch.setattr(L, "RUNNING_MAX", 2, raising=False)
    counter = getattr(L, "SKIPPED_TOTAL", None)
    before = counter._value.get() if counter is not None else 0.0

    async def four_uses():
        for _ in range(4):
            await L.note_call_bounded("key-22", "theprotocol_guildBid", via_invoke=True)
        return len(L._running)
    try:
        running = asyncio.run(four_uses())
    finally:
        L._running.clear()
    assert len(begun) == 2 and running == 2, (begun, running)
    assert counter is not None and counter._value.get() - before == 2
