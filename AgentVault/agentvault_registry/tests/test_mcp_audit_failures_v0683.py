"""83-MA (V0683) — the MCP audit says what happened and who did it.

Two gaps, both found by 83-SB's sandbox proof (work room 5276):

1. A tool that ANSWERS with an error was audited as outcome success, severity info; the refusal (a 403) lived only in
   details.result_summary. Three answer shapes carry an error: the public server's payload with isError true, the admin
   server's raw {"error": ...} (is_failure), and an upstream refusal {"status_code": 4xx|5xx, "upstream_error": "..."}
   (adminRequest and the two read helpers). They are now outcome failure; severity warning for a caller-side refusal and
   error for an upstream 5xx; details.error and the row's error_message carry the answer's own words, details.result_summary
   stays (the organizations' call list reads is_error from it).
2. A key that is valid but not an admin's, refused on the admin surface, was audited as anonymous: the dispatcher set the
   auth context to None before the refusal rows were written. The refusal rows now carry the account that was refused.

Every case drives the real code: the writer (`audit._write_audit_row`, only the database context and the auditor's
`log_event` replaced by a recorder) and the real admin dispatcher (`server_admin.handle_admin_rpc`, only the emitter and
the token check replaced). Old rows are checked too: a success answer is still outcome success, severity info, and the
reader's row shape (details.result_summary.isError) is unchanged.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from starlette.requests import Request

from agentvault_registry.mcp import audit
from agentvault_registry.mcp import server_admin as SA
from agentvault_registry.mcp.auth_bridge import MCPAuthError
from agentvault_registry.security_oauth.audit_logger import SecurityEventType


@pytest.fixture(autouse=True)
def _leave_a_current_event_loop():
    yield
    try:
        asyncio.get_event_loop()
    except RuntimeError:
        asyncio.set_event_loop(asyncio.new_event_loop())


def _ctx(**kw):
    base = dict(is_anonymous=False, is_developer=False, is_agent=False, auth_type="anonymous", developer_id=None,
                agent_did=None, is_admin=False, raw_token="t", agent_id=None)
    base.update(kw)
    return SimpleNamespace(**base)


ADMIN = _ctx(is_developer=True, auth_type="developer", developer_id=1, is_admin=True)
ROLE_KEY = _ctx(is_developer=True, auth_type="developer", developer_id=77, is_admin=False)   # valid, not an admin's
AGENT = _ctx(is_agent=True, auth_type="agent", agent_did="did:theprotocol:eu.theprotocol.cloud:agent-5", agent_id=5)

# the three shapes of an error answer, as each server hands them to the audit
PUBLIC_ERROR = {"content": [{"type": "text", "text": "Error: staking/balance returned HTTP 403: the agent may not read this"}],
                "isError": True}
ADMIN_ERROR = {"error": "Transfer failed (HTTP 422): amount below the minimum"}
UPSTREAM_403 = {"status_code": 403, "endpoint": "/api/v1/admin/x", "method": "GET", "response": {"detail": "no"}, "ok": False,
                "upstream_error": "/api/v1/admin/x returned HTTP 403: admin access required"}
UPSTREAM_503 = {"status_code": 503, "path": "/api/v1/y", "ok": False, "upstream_error": "/api/v1/y returned HTTP 503"}
PUBLIC_UPSTREAM = {"content": [{"type": "text", "text": json.dumps(UPSTREAM_403)}], "isError": False,
                   "structuredContent": UPSTREAM_403}


# ---- the predicate: what is an error answer -------------------------------------------------------------------------

@pytest.mark.parametrize("answer,status", [
    (PUBLIC_ERROR, 403),
    (ADMIN_ERROR, 422),
    (UPSTREAM_403, 403),
    (UPSTREAM_503, 503),
    (PUBLIC_UPSTREAM, 403),
    ({"error": "Cannot reach registry at http://localhost:8000"}, None),
])
def test_every_shape_of_an_error_answer_is_read_as_one(answer, status):
    got = audit.answer_failure(answer)
    assert got is not None, answer
    assert got["status"] == status
    assert got["text"] and len(got["text"]) <= 500


@pytest.mark.parametrize("answer", [
    None,
    "plain text",
    ["a", "b"],
    {"agents": [], "total": 0},
    {"error": None, "ok": True},                      # a success body that says there was no error (mcp/tool_result.py)
    {"error": "  "},
    {"status_code": 200, "ok": True, "response": {}},
    {"status_code": 404, "ok": False},                # a bare status the tool did not call an error: not read into one
    {"upstream_error": None, "status_code": 200},
    {"content": [{"type": "text", "text": "{}"}], "isError": False},
    {"content": [{"type": "text", "text": "{}"}], "isError": False, "structuredContent": {"ok": True}},
])
def test_an_answer_that_is_not_an_error_is_not_read_as_one(answer):
    assert audit.answer_failure(answer) is None


# ---- the writer: what the row says -----------------------------------------------------------------------------------

@pytest.fixture
def rows(monkeypatch):
    out = []

    class _Db:
        async def commit(self):
            return None

    class _Ctx:
        async def __aenter__(self):
            return _Db()

        async def __aexit__(self, *a):
            return False

    async def log_event(**kw):
        out.append(kw)
    monkeypatch.setattr(audit, "get_db_context", lambda: _Ctx())
    monkeypatch.setattr(audit.security_auditor, "log_event", log_event)
    return out


def _write(outcome, answer, ctx=ADMIN, admin=False):
    asyncio.run(audit._write_audit_row(tool_name="theprotocol_zzTool", arguments={"a": 1}, auth_ctx=ctx, outcome=outcome,
                                       result_or_error=answer, latency_ms=3.0, actor_ip="203.0.113.9", user_agent="ua",
                                       request_id="rid-1", is_admin_server=admin))


def _details(row):
    d = row["details"]
    return d if isinstance(d, dict) else json.loads(d)


def test_a_tool_error_answer_is_a_failure_with_its_words_and_its_account(rows):
    _write("success", PUBLIC_ERROR, ctx=ROLE_KEY)
    (row,) = rows
    assert row["outcome"] == "failure" and row["severity"] == "warning"
    assert row["event_type"] == SecurityEventType.MCP_TOOL_INVOKED          # the call completed; it is not an unhandled fault
    assert "HTTP 403" in (row["error_message"] or "")
    assert (row["actor_type"], row["actor_id"]) == ("developer", "77")
    d = _details(row)
    assert "HTTP 403" in d["error"] and d["upstream_status"] == 403
    assert d["result_summary"]["isError"] is True, "the organizations' call list reads is_error from result_summary"


def test_the_admin_servers_raw_error_and_an_upstream_refusal_read_the_same(rows):
    _write("success", ADMIN_ERROR, admin=True)
    _write("success", UPSTREAM_403, admin=True)
    for row in rows:
        assert row["outcome"] == "failure" and row["severity"] == "warning", row
        assert _details(row)["result_summary"]["isError"] is True
    assert _details(rows[0])["upstream_status"] == 422 and _details(rows[1])["upstream_status"] == 403
    assert "admin access required" in rows[1]["error_message"]


def test_an_upstream_server_fault_is_an_error_severity_and_a_caller_refusal_is_a_warning(rows):
    _write("success", UPSTREAM_503, admin=True)
    _write("success", UPSTREAM_403, admin=True)
    assert [r["severity"] for r in rows] == ["error", "warning"]
    assert [r["outcome"] for r in rows] == ["failure", "failure"]


def test_the_public_servers_structured_refusal_is_a_failure_too(rows):
    _write("success", PUBLIC_UPSTREAM)
    (row,) = rows
    assert row["outcome"] == "failure" and _details(row)["upstream_status"] == 403


def test_a_success_answer_is_still_a_success_at_info_with_the_old_row_shape(rows):
    ok = {"content": [{"type": "text", "text": json.dumps({"balance": 5})}], "isError": False, "structuredContent": {"balance": 5}}
    _write("success", ok)
    (row,) = rows
    assert row["outcome"] == "success" and row["severity"] == "info" and row["error_message"] is None
    assert row["event_type"] == SecurityEventType.MCP_TOOL_INVOKED
    d = _details(row)
    assert "error" not in d and "upstream_status" not in d
    assert d["result_summary"]["isError"] is False and d["tool"] == "theprotocol_zzTool"


def test_the_outcomes_the_dispatchers_already_pass_are_untouched(rows):
    _write("failure", "Invalid params: x is required")
    _write("error", "TypeError('boom')")
    a, b = rows
    assert (a["outcome"], a["severity"], a["event_type"]) == ("failure", "warning", SecurityEventType.MCP_TOOL_INVOKED)
    assert (b["outcome"], b["severity"], b["event_type"]) == ("error", "error", SecurityEventType.MCP_TOOL_FAILED)
    assert _details(a)["error"] == "Invalid params: x is required" and "upstream_status" not in _details(a)


# ---- the admin surface: a refused key keeps its account -----------------------------------------------------------------

def _req(body, token="phase6-token"):
    raw = json.dumps(body).encode()

    async def receive():
        return {"type": "http.request", "body": raw, "more_body": False}
    headers = [(b"content-type", b"application/json")]
    if token:
        headers.append((b"authorization", b"Bearer " + token.encode()))
    return Request({"type": "http", "method": "POST", "path": "/mcp/admin/rpc", "query_string": b"", "headers": headers}, receive)


def _call(tool, args, token="phase6-token"):
    resp = asyncio.run(SA.handle_admin_rpc(_req({"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                                                 "params": {"name": tool, "arguments": args}}, token)))
    return json.loads(resp.body)


async def _admin_only(auth, needed: str):
    return {"ok": needed}


async def _refuses(auth, method: str, endpoint: str):
    raise MCPAuthError("no admin identity for this call")


class _Emitted(list):
    """The audit rows the dispatcher emitted, plus `as_caller` to choose who the token check answers with."""


@pytest.fixture
def surface(monkeypatch):
    emitted = _Emitted()

    async def rec(**kw):
        emitted.append(kw)
    monkeypatch.setattr(SA, "emit_mcp_audit", rec)
    monkeypatch.setitem(SA.ADMIN_TOOL_DISPATCH, "theprotocol_zzAdminOnly", _admin_only)
    monkeypatch.setitem(SA.ADMIN_TOOL_DISPATCH, "theprotocol_adminRequest", _refuses)

    def as_caller(ctx):
        async def auth(token, db):
            return ctx
        monkeypatch.setattr(SA, "authenticate_mcp_token", auth)
    emitted.as_caller = as_caller
    return emitted


@pytest.mark.parametrize("ctx,actor", [
    (ROLE_KEY, ("developer", "77")),
    (AGENT, ("agent", "did:theprotocol:eu.theprotocol.cloud:agent-5")),
])
def test_a_key_refused_on_the_admin_surface_is_audited_under_its_account(surface, ctx, actor):
    surface.as_caller(ctx)
    out = _call("theprotocol_zzAdminOnly", {"needed": "x"})
    assert out["error"]["code"] == -32001, out
    (row,) = surface
    assert row["outcome"] == "failure" and row["is_admin_server"] is True
    fields = audit._actor_fields(row["auth_ctx"])
    assert (fields["actor_type"], fields["actor_id"]) == actor, f"the refusal is audited as {fields}, not under the account refused"


def test_a_refusal_the_tool_raises_keeps_the_account_of_the_key_too(surface):
    surface.as_caller(ROLE_KEY)
    out = _call("theprotocol_adminRequest", {"method": "GET", "endpoint": "/api/v1/admin/x"})
    assert out["error"]["code"] == -32001, out
    (row,) = surface
    assert row["outcome"] == "failure"
    assert audit._actor_fields(row["auth_ctx"]) == {"actor_type": "developer", "actor_id": "77"}


def test_a_call_with_no_key_at_all_is_still_anonymous(surface):
    out = _call("theprotocol_zzAdminOnly", {"needed": "x"}, token=None)
    assert out["error"]["code"] == -32001, out
    (row,) = surface
    assert row["outcome"] == "failure"
    assert audit._actor_fields(row["auth_ctx"]) == {"actor_type": "anonymous", "actor_id": None}


def test_an_admin_call_that_is_allowed_is_audited_as_before(surface):
    surface.as_caller(ADMIN)
    out = _call("theprotocol_zzAdminOnly", {"needed": "x"})
    assert "error" not in out, out
    (row,) = surface
    assert row["outcome"] == "success" and row["auth_ctx"] is ADMIN


# ---- the review of 2026-12-06 (work room 5290): redaction, the outcome pin, the refused task call -----------------------

# built as the repository's other redaction tests build them (tests/test_mcp_audit_redacts_result_text.py)
API_KEY = "avreg_" + "k3Jd9sLq2Wm8xZ4v" * 3
JWT = ("eyJhbGciOiJFUzI1NiIsInR5cCI6IkpXVCJ9."
       "eyJzdWIiOiJkaWQ6dGhlcHJvdG9jb2w6YWJjIiwiZXhwIjoxOTAwMDAwMDAwfQ."
       "c2lnbmF0dXJlLXNpZ25hdHVyZS1zaWduYXR1cmU")


@pytest.mark.parametrize("name,answer,secret,admin", [
    ("public payload",
     {"content": [{"type": "text", "text": f"Error: the key {API_KEY} was refused: HTTP 403"}], "isError": True}, API_KEY, False),
    ("admin raw error", {"error": f"Transfer failed (HTTP 422): bearer {JWT} rejected"}, JWT, True),
    ("upstream refusal",
     {"status_code": 403, "ok": False, "upstream_error": f"/api/v1/x returned HTTP 403: {API_KEY}"}, API_KEY, True),
])
def test_an_error_answer_that_carries_a_credential_is_stored_without_it(rows, name, answer, secret, admin):
    _write("success", answer, admin=admin)
    (row,) = rows
    for where, text in (("error_message", row["error_message"]), ("details.error", _details(row)["error"])):
        assert text and secret not in text, f"{name}: {where} holds the credential"
        assert "HTTP 4" in text, f"{name}: {where} lost the words around the credential"
    assert secret not in json.dumps(row, default=str), f"{name}: another field of the row holds it"


def test_the_credential_is_redacted_before_the_words_are_cut_to_500(rows):
    """A key that straddles the cut leaves a prefix too short for any credential shape to match: redact first, then cut."""
    _write("success", {"error": "x" * 479 + " " + API_KEY + " tail HTTP 403"}, admin=True)   # a space: the shapes start at a word edge
    (row,) = rows
    for text in (row["error_message"], _details(row)["error"]):
        assert len(text) <= 500
        assert "avreg_k3Jd" not in text, "the cut ran first and left the head of the key"


CRASH = {"content": [{"type": "text", "text": "Error: RuntimeError('db down: HTTP 503')"}], "isError": True}


def test_a_crash_payload_stays_an_unhandled_error_row(rows):
    """The task path builds exactly this for a tool that RAISED (outcome error, isError true): not an error ANSWER."""
    _write("error", CRASH, admin=True)
    (row,) = rows
    assert (row["outcome"], row["severity"], row["event_type"]) == ("error", "error", SecurityEventType.MCP_TOOL_FAILED)
    assert "upstream_status" not in _details(row)


def test_a_refusal_payload_the_dispatcher_already_called_a_failure_is_not_read_again(rows):
    """The public task path hands a refused key's payload in with outcome failure: still a warning, never an upstream 5xx."""
    _write("failure", CRASH)
    (row,) = rows
    assert (row["outcome"], row["severity"], row["event_type"]) == ("failure", "warning", SecurityEventType.MCP_TOOL_INVOKED)
    assert "upstream_status" not in _details(row)


# ---- the admin task branch: the real dispatcher, the real writer ----------------------------------------------------------

TASK_TOOL = "theprotocol_runAllDiagnostics"      # one of tool_metadata.TASK_TOOLS_ADMIN


async def _boom(auth, **kw):
    raise RuntimeError("db down")


async def _fine(auth, **kw):
    return {"ok": True}


class _Tasks:
    """What the admin task branch did: the tasks it created, the work it handed to the background, the rows the writer got."""

    def __init__(self, rows, monkeypatch):
        self.rows, self.created, self.spawned, self._mp = rows, [], [], monkeypatch

    def as_caller(self, ctx):
        async def auth(token, db):
            return ctx
        self._mp.setattr(SA, "authenticate_mcp_token", auth)

    def tool(self, fn):
        self._mp.setitem(SA.ADMIN_TOOL_DISPATCH, TASK_TOOL, fn)

    def call(self, token="phase6-token", run=False):
        body = {"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                "params": {"name": TASK_TOOL, "arguments": {}, "task": {"ttl": 60000}}}

        async def go():
            resp = await SA.handle_admin_rpc(_req(body, token))
            if run:
                for work in self.spawned:
                    await work()
            return json.loads(resp.body)
        return asyncio.run(go())


@pytest.fixture
def tasks(monkeypatch, rows):
    t = _Tasks(rows, monkeypatch)

    async def emit(**kw):                       # the real writer, awaited here instead of scheduled
        await audit._write_audit_row(**kw)

    async def create_task(ctx, ttl_ms, tool_name):
        t.created.append(tool_name)
        return {"taskId": "task-1", "status": "working", "createdAt": "t0", "lastUpdatedAt": "t0", "ttl": 60000, "pollInterval": 1}
    monkeypatch.setattr(SA, "emit_mcp_audit", emit)
    monkeypatch.setattr(SA.mcp_tasks, "create_task", create_task)
    monkeypatch.setattr(SA.mcp_tasks, "spawn", lambda task_id, work: t.spawned.append(work))
    return t


def test_a_task_whose_tool_raised_is_an_error_row_through_the_real_writer(tasks):
    tasks.as_caller(ADMIN)
    tasks.tool(_boom)
    out = tasks.call(run=True)
    assert "error" not in out, out
    (row,) = tasks.rows
    assert (row["outcome"], row["event_type"]) == ("error", SecurityEventType.MCP_TOOL_FAILED)
    assert row["actor_id"] == "1"


def test_an_allowed_task_call_makes_its_task_and_writes_its_row_when_the_work_runs(tasks):
    tasks.as_caller(ADMIN)
    tasks.tool(_fine)
    out = tasks.call()
    assert "error" not in out, out
    assert tasks.created == [TASK_TOOL] and len(tasks.spawned) == 1
    assert tasks.rows == [], "nothing is audited at acceptance: the row is the work's"
    asyncio.run(tasks.spawned[0]())
    (row,) = tasks.rows
    assert row["outcome"] == "success"


@pytest.mark.parametrize("ctx,actor", [
    (ROLE_KEY, ("developer", "77")),
    (AGENT, ("agent", "did:theprotocol:eu.theprotocol.cloud:agent-5")),
    (None, ("anonymous", None)),
])
def test_a_refused_task_call_is_audited_under_its_account_and_starts_no_task(tasks, ctx, actor):
    """It wrote no row at all: the plain path's refusals did, the task variant's did not."""
    tasks.tool(_fine)
    if ctx is not None:
        tasks.as_caller(ctx)
    out = tasks.call(token="phase6-token" if ctx is not None else None)
    assert out["error"]["code"] == -32001, out
    assert tasks.created == [] and tasks.spawned == [], "a refused call must not leave a task behind"
    (row,) = tasks.rows
    assert row["outcome"] == "failure" and row["severity"] == "warning"
    assert (row["actor_type"], row["actor_id"]) == actor
    assert "task-augmented" in (row["error_message"] or "")
    assert _details(row)["tool"] == TASK_TOOL
