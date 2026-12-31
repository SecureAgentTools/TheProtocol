"""90-ER: the record of a room tool's call keeps ids, numbers and lengths, never the words of a room.

The writer is the real one (mcp/audit._write_audit_row); only the database session and the insert are stood in for, so every
column the row would carry is looked at. A word that stands nowhere else is put into every text a caller or an answer can
carry, and no column may hold it. The positive control is a tool that is not a room's: there the word is found, so an empty
result says something about the rule and not about the look.
"""
from __future__ import annotations

import contextlib
import json
import re

import pytest

from agentvault_registry.background_tasks import audit_words_cleanup as cleanup
from agentvault_registry.mcp import audit, audit_words
from agentvault_registry.mcp.server import ALL_TOOL_SCHEMAS
from agentvault_registry.mcp.server_admin import ADMIN_TOOL_SCHEMAS

WORD = "zyxmarker"
CONV = "3f2b6c1e-9a4d-4f0e-8c1a-2b7d5e9f0a11"
MSG = "7a1c9e42-5b3f-4d8a-9f10-6c2e8b4d1a22"
DID = "did:theprotocol:eu.example:someone"


@pytest.fixture
def rows(monkeypatch):
    """Every column of every row the writer would insert."""
    written = []

    class _Db:
        async def commit(self):
            return None

    @contextlib.asynccontextmanager
    async def _ctx():
        yield _Db()

    async def _log_event(db, **columns):
        written.append(columns)

    monkeypatch.setattr(audit, "get_db_context", _ctx)
    monkeypatch.setattr(audit.security_auditor, "log_event", _log_event)
    return written


async def _write(tool, arguments, answer, outcome="success", admin=False):
    await audit._write_audit_row(tool_name=tool, arguments=arguments, auth_ctx=None, outcome=outcome, result_or_error=answer,
                                 latency_ms=3.0, actor_ip=None, user_agent="t", request_id="r", is_admin_server=admin)


def _payload(doc, error=False):
    """An answer as the public server hands it to the writer (server._tool_result_payload)."""
    out = {"content": [{"type": "text", "text": json.dumps(doc) if not error else f"Error: {doc}"}], "isError": error}
    if not error:
        out["structuredContent"] = doc
    return out


def _line(**extra):
    return {"id": MSG, "conversation_id": CONV, "seq": 41, "kind": "text", "created_at": "2026-12-27T10:11:12+00:00",
            "body": f"the {WORD} stands in the line", "mentions": [f"{WORD}-name"], "sender_name": f"{WORD} name",
            "card": {"v": 1, "type": "media", "data": {"name": f"{WORD}.txt", "preview": f"{WORD} in the first lines"}},
            f"{WORD} as a key": 1, **extra}


CALLS = [
    ("theprotocol_sendChatMessage", {"conversation_id": CONV, "body": f"a {WORD}", "client_ref": f"{WORD}-ref"}, _line()),
    ("theprotocol_sendChatMessage", {"target_agent_did": DID, "body": WORD}, {"conversation_id": CONV, "message": _line()}),
    ("theprotocol_readThread", {"conversation_id": CONV, "limit": 2}, {"messages": [_line(), _line(reply_preview=WORD)]}),
    ("theprotocol_syncChat", {"cursor": WORD, "since": "2026-12-27T00:00:00Z"}, {"messages": [_line()], "next_cursor": WORD}),
    ("theprotocol_waitForMe", {"cursor": WORD}, {"woke": True, "messages": [_line()]}),
    ("theprotocol_getChatInbox", {"room": CONV}, {"lines": [_line()], "board": {"text": WORD}, "pins": [_line()]}),
    ("theprotocol_listConversations", {}, {"conversations": [{"id": CONV, "title": f"{WORD} room", "last_preview": WORD}]}),
    ("theprotocol_getChatCardHistory", {"conversation_id": CONV, "message_id": MSG}, {"updates": [{"card": _line()["card"]}]}),
    ("theprotocol_updateChatBoard", {"conversation_id": CONV, "text": json.dumps({"id": WORD, "kind": WORD}), "base_rev": 2},
     {"text": WORD, "rev": 3}),
    ("theprotocol_postChatProgress", {"conversation_id": CONV, "title": WORD, "steps": [{"label": WORD, "state": "done"}],
                                      "note": WORD}, _line()),
    ("theprotocol_getChatAttachment", {"attachment_id": MSG}, {"attachment_id": MSG, "name": f"{WORD}.txt", "text": WORD}),
    ("theprotocol_listChatRoomFiles", {"conversation_id": CONV}, {"files": [{"id": MSG, "name": f"{WORD}.txt"}]}),
    ("theprotocol_adminReviewMessages", {"grant_id": MSG}, {"messages": [_line()]}),
    ("theprotocol_getWebhookDeliveries", {"webhook_id": MSG},
     {"deliveries": [{"id": MSG, "payload": {"event": "chat.message.received", "data": _line()}, "response_body": WORD}]}),
    ("theprotocol_adminRequest", {"method": "POST", "path": f"/api/v1/chat/conversations/{CONV}/messages", "body": {"body": WORD}},
     {"message": _line()}),
    # the record itself is read by tools: their rows would repeat what the rows they read hold
    ("theprotocol_getMyMcpAuditLog", {"limit": 5}, {"items": [{"id": MSG, "details": {"args": {"body": WORD}, "result_summary": WORD},
                                                               "error_message": WORD}]}),
    ("theprotocol_adminRequest", {"method": "GET", "path": "/api/v1/admin/audit-logs"},
     {"items": [{"details": {"args": {"title": WORD}}}]}),
    # names of fields that whoever wrote the data chose: a card's further fields, a body and a query of the caller's own
    ("theprotocol_readThread", {"conversation_id": CONV}, {"messages": [{"id": MSG, "card": {"v": 1, "type": "media",
     "data": {WORD: 1, "facts": {WORD: "x"}}, "refs": {WORD: "y"}}}]}),
    ("theprotocol_adminRequest", {"method": "POST", "path": f"/api/v1/chat/rooms?topic={WORD}", "body": {"facts": {WORD: 1}},
                                  "params": {WORD: "z"}}, {"ok": True}),
    # 91-BD: the reads of an order answer with its questions and answers, and the tool that writes one takes the words
    ("theprotocol_guildGetOrder", {"order_id": "gwo_0123456789ab"}, {"order": {"id": "gwo_0123456789ab", "questions": [{"id": 1, "question": WORD, "answer": WORD}]}}),
    ("theprotocol_getGuildNetworkOrder", {"target_registry_url": "https://eu.example", "order_id": "gwo_0123456789ab"},
     {"order": {"id": "gwo_0123456789ab", "questions": [{"id": 1, "question": WORD, "answer": WORD, "asker_name": WORD}]}}),
    ("theprotocol_guildQuestion", {"order_id": "gwo_0123456789ab", "action": "ask", "text": WORD}, {"ok": True, "question": {"id": 2, "question": WORD}}),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("tool,arguments,doc", CALLS, ids=[f"{n}-{c[0][12:]}" for n, c in enumerate(CALLS)])
async def test_a_room_tools_row_keeps_no_words(rows, tool, arguments, doc):
    admin = tool.startswith("theprotocol_admin")
    await _write(tool, arguments, doc if admin else _payload(doc), admin=admin)
    (row,) = rows
    stored = json.dumps(row, default=str)
    assert WORD not in stored
    assert row["details"]["words"] == "removed" and row["details"]["args"].keys() == arguments.keys()


@pytest.mark.asyncio
async def test_the_ids_the_numbers_and_the_lengths_stay(rows):
    sent = {"conversation_id": CONV, "body": "twelve bytes", "reply_to": MSG}
    await _write("theprotocol_sendChatMessage", sent, _payload(_line()))
    d = rows[0]["details"]
    assert d["args"] == {"conversation_id": CONV, "body": "<12 chars>", "reply_to": MSG}
    head = json.loads(d["result_summary"]["content_head"][0]["text"])
    assert (head["id"], head["conversation_id"], head["seq"], head["kind"], head["created_at"]) == (
        MSG, CONV, 41, "text", "2026-12-27T10:11:12+00:00")
    assert re.fullmatch(r"<\d+ chars>", head["body"])


@pytest.mark.asyncio
async def test_a_query_inside_the_path_leaves_the_room_readable(rows):
    path = f"/api/v1/chat/conversations/{CONV}/messages?limit=5&q={WORD}"
    await _write("theprotocol_adminRequest", {"method": "GET", "path": path}, {"messages": []}, admin=True)
    kept = rows[0]["details"]["args"]["path"]
    assert kept == f"/api/v1/chat/conversations/{CONV}/messages?<{len(path.split('?')[1])} chars>"
    assert audit_words.arguments_without_words(rows[0]["details"]["args"]) == rows[0]["details"]["args"]


@pytest.mark.asyncio
@pytest.mark.parametrize("answer,outcome,kept", [
    (_payload(f"readThread returned HTTP 404: no line says {WORD}", error=True), "success", "readThread returned HTTP 404: <"),
    (_payload(f"readThread returned HTTP 422: {WORD}", error=True), "failure", "readThread returned HTTP 422: <"),
    (_payload(f"Invalid params: {WORD} is not a whole number", error=True), "failure", "Invalid params: <"),
    (RuntimeError(f"a driver's words about {WORD}"), "error", "<"),
    (f"something broke on {WORD}", "failure", "<"),
])
async def test_an_error_keeps_the_call_and_the_status_only(rows, answer, outcome, kept):
    await _write("theprotocol_readThread", {"conversation_id": CONV}, answer, outcome=outcome)
    (row,) = rows
    assert WORD not in json.dumps(row, default=str)
    # a refusal that came as a failure is stored as the whole answer's text, so the call and the status stand inside it
    assert kept in row["details"]["error"], row["details"]["error"]
    assert row["outcome"] == ("failure" if outcome == "success" else outcome)


@pytest.mark.asyncio
async def test_a_tool_that_is_no_rooms_keeps_its_words(rows):
    """The positive control: the same look finds the word where the rule does not apply."""
    await _write("theprotocol_discoverAgents", {"query": WORD}, _payload({"agents": [{"name": WORD}]}))
    await _write("theprotocol_adminRequest", {"method": "GET", "path": "/api/v1/developers/me"}, {"name": WORD}, admin=True)
    assert [WORD in json.dumps(r, default=str) for r in rows] == [True, True]
    assert all("words" not in r["details"] for r in rows)


def test_every_tool_of_a_chat_is_in_the_list():
    """A new tool of a chat, a thread or a conversation writes words until somebody lists it, so this reads every name."""
    names = {t["name"] for t in [*ALL_TOOL_SCHEMAS, *ADMIN_TOOL_SCHEMAS]}
    rooms = {n for n in names if re.search(r"chat|thread|conversation|waitforme|reviewmessages|room", n, re.IGNORECASE)}
    rooms.discard("theprotocol_getChatLinkPy")           # hands out the client script, no room's words
    rooms.discard("theprotocol_guildSetOrderRoom")       # takes an order and a room id, answers ids and the order's status
    rooms.discard("theprotocol_guildOrgSetRoom")         # the same through the organization's agent door: ids and a status
    assert len(rooms) >= 30, sorted(rooms)
    assert sorted(rooms - audit_words.ROOM_TOOLS) == []
    assert "theprotocol_getWhatWaits" in audit_words.ROOM_TOOLS    # 91-IN: its rows carry what a room's card asks, under another name
    assert sorted(audit_words.ROOM_TOOLS - names) == []  # a renamed tool would leave the list naming nothing


def test_the_room_tools_of_v0691_are_held_and_a_round_of_changes_adds_none():
    """V0691 join: the plan and waiting-list tools carry a room's words. The words of a round of changes stay on the order or the part
    and never become a line of a room, so its eight tools keep them as a hand-in's words are kept."""
    names = {t["name"] for t in ALL_TOOL_SCHEMAS}
    plans = {"theprotocol_" + n for n in "changeChatApproval decideChatPlan getWhatWaits".split()}
    rounds = {"theprotocol_" + n for n in ("askContractChanges contractChangesStay contractMoreTime guildAskChanges guildChangesStay "
                                           "guildMoreTime guildOrgAskChanges guildOrgMoreTime").split()}
    assert plans | rounds <= names
    assert plans <= audit_words.ROOM_TOOLS
    assert not rounds & audit_words.ROOM_TOOLS


def _old_row(tool, arguments, answer, outcome="success"):
    """A row as V0689 wrote it: the sanitizer's cut texts, the words in them."""
    details = {"tool": tool, "tier": "2", "args": audit.sanitize_args(arguments), "latency_ms": 1.0}
    if outcome == "success":
        details["result_summary"] = audit._summarize_result(answer)
    else:
        details["error"] = str(answer)[:500]
    return audit.cap_details_json(details)


@pytest.mark.parametrize("tool,arguments,doc", CALLS, ids=[f"{n}-{c[0][12:]}" for n, c in enumerate(CALLS)])
def test_the_cleaning_leaves_no_words_in_an_old_row(tool, arguments, doc):
    admin = tool.startswith("theprotocol_admin")
    old = json.dumps(_old_row(tool, arguments, doc if admin else _payload(doc)), default=str)
    assert WORD in old                                   # the row really held it
    details, message = cleanup.cleaned(tool, old, f"sendChatMessage returned HTTP 409: {WORD}")
    assert WORD not in details and WORD not in message
    assert message.startswith("sendChatMessage returned HTTP 409: <")
    assert cleanup.cleaned(tool, details, message) is None       # a second run passes it over


def test_the_cleaning_of_a_cut_answer_and_of_an_unreadable_row():
    long = _payload({"messages": [_line(body=(WORD + " ") * 400) for _ in range(8)]})
    old = json.dumps(_old_row("theprotocol_readThread", {"conversation_id": CONV}, long), default=str)
    details, message = cleanup.cleaned("theprotocol_readThread", old, None)
    assert WORD not in details and message is None
    details, message = cleanup.cleaned("theprotocol_readThread", '{"args": {"body": "' + WORD, f"words about {WORD}")
    assert WORD not in details and WORD not in message and json.loads(details)["words"] == "removed"
    assert cleanup.cleaned("theprotocol_adminRequest", json.dumps({"args": {"path": "/api/v1/developers/me"}}), None) is None


def test_the_cleaning_waits_for_its_switch(monkeypatch):
    for value, on in ((None, False), ("false", False), ("", False), ("true", True), ("1", True)):
        monkeypatch.delenv(cleanup.SWITCH, raising=False)
        if value is not None:
            monkeypatch.setenv(cleanup.SWITCH, value)
        assert cleanup.enabled() is on, value
