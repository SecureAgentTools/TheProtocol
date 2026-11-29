"""V0669 (Batch B, the T9 review): a boolean argument sent as a word means that word.

The argument gate takes "true"/"false", "1"/"0", "yes"/"no" and 0/1 for a boolean (mcp/arguments.py, V0524), and handed them
to the tool as they came. A tool reading bool(accept) then took the STRING "false" as True: guildVerify, and the organization
door's verify, accepted and paid when the caller rejected the work. Both dispatchers now convert a declared boolean's word
to the boolean it names, right after the gate. RED before: guildVerify reached its tool with accept "false".
"""
from __future__ import annotations

import asyncio
import json
import pathlib

import pytest
from starlette.requests import Request

from agentvault_registry.mcp import server as S
from agentvault_registry.mcp.arguments import coerce_arguments

SCHEMA = {"properties": {"accept": {"type": "boolean"}, "flag": {"type": ["boolean", "null"]},
                         "either": {"type": ["boolean", "string"]}, "name": {"type": "string"}, "n": {"type": "integer"}}}


@pytest.mark.parametrize("word,expect", [("false", False), ("FALSE", False), (" no ", False), ("0", False), (0, False),
                                         ("true", True), ("Yes", True), ("1", True), (1, True), (True, True), (False, False)])
def test_a_boolean_word_becomes_the_boolean_it_names(word, expect):
    out = coerce_arguments(SCHEMA, {"accept": word, "flag": word})
    assert out["accept"] is expect and out["flag"] is expect


def test_everything_else_is_left_as_sent_and_the_callers_dict_is_untouched():
    args = {"either": "false", "name": "false", "n": "0", "unknown": "false", "accept": None}
    out = coerce_arguments(SCHEMA, args)
    assert out == {"either": "false", "name": "false", "n": "0", "unknown": "false", "accept": None}
    sent = {"accept": "false"}
    coerce_arguments(SCHEMA, sent)
    assert sent == {"accept": "false"}


def _req(body):
    raw = json.dumps(body).encode()
    hs = [(b"content-type", b"application/json"), (b"accept", b"application/json"), (b"authorization", b"Bearer agent-token")]
    sent = {"done": False}

    async def receive():
        if sent["done"]:
            return {"type": "http.disconnect"}
        sent["done"] = True
        return {"type": "http.request", "body": raw, "more_body": False}
    scope = {"type": "http", "method": "POST", "path": "/mcp/rpc", "raw_path": b"/mcp/rpc", "headers": hs, "query_string": b"",
             "client": ("127.0.0.1", 40000), "server": ("testserver", 80), "scheme": "http", "root_path": "", "http_version": "1.1"}
    return Request(scope, receive)


def test_guild_verify_rejecting_with_the_word_false_reaches_its_tool_as_a_rejection(monkeypatch):
    seen = []

    async def verify(auth, order_id, accept=True, stars=5, feedback=None):
        seen.append(accept)
        return {"ok": True}

    class Ctx:
        auth_type, agent_did, raw_token, developer_id, is_admin, agent_id = "agent", "did:theprotocol:x:a", "agent-token", None, False, None

        @property
        def is_agent(self):
            return True

        @property
        def is_developer(self):
            return False

        @property
        def is_anonymous(self):
            return False

    async def authenticate(token, db):
        return Ctx()

    class _Db:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *a):
            return False

    async def no_audit(*a, **k):
        return None
    monkeypatch.setitem(S.TOOL_DISPATCH, "theprotocol_guildVerify", verify)
    monkeypatch.setattr(S, "authenticate_mcp_token", authenticate)
    monkeypatch.setattr(S, "get_db_context", lambda: _Db())
    monkeypatch.setattr(S, "emit_mcp_audit", no_audit, raising=False)
    for word, expect in (("false", False), ("no", False), ("true", True)):
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": "theprotocol_guildVerify", "arguments": {"order_id": "gwo_1", "accept": word}}}
        asyncio.run(S.handle_rpc(_req(body)))
        assert seen[-1] is expect, (word, seen)


def test_both_dispatchers_convert_right_after_the_gate():
    root = pathlib.Path(S.__file__).resolve().parent
    for f in ("server.py", "server_admin.py"):
        src = (root / f).read_text(encoding="utf-8")
        gate = src.index("_arg_problems = argument_problems(_input_schema(tool_name), arguments)")
        conv = src.index("arguments = coerce_arguments(_input_schema(tool_name), arguments)")
        assert gate < conv < gate + 400, f
