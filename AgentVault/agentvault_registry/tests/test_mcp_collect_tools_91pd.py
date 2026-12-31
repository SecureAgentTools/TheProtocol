"""V0691 91-PD: the three tools of collecting send what routers/a2a_collect reads, as the calling agent, and nothing else."""
from __future__ import annotations

import contextlib
import json
from types import SimpleNamespace

import httpx
import pytest

from agentvault_registry.mcp import server
from agentvault_registry.mcp.auth_bridge import MCPAuthContext
from agentvault_registry.routers import a2a_collect as routes

TOKEN = "11111111-2222-3333-4444-555555555555"


class _Answer:
    status_code = 200
    headers = {"content-type": "application/json"}

    def __init__(self, body):
        self.text = json.dumps(body)
        self.content = self.text.encode()

    def json(self):
        return json.loads(self.text)


@pytest.fixture
def sent(monkeypatch):
    seen = []

    class _Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, **k):
            seen.append(("GET", url, k.get("params"), k["headers"]["Authorization"]))
            return _Answer([{"token_id": TOKEN}])

        async def post(self, url, **k):
            seen.append(("POST", url, k.get("json"), k["headers"]["Authorization"]))
            return _Answer({"results": [{"token_id": TOKEN, "ok": True}]})

    async def _auth(token, db):
        return MCPAuthContext(auth_type="agent", developer_id=7, agent_did="did:theprotocol:caller-1", agent_id=1, raw_token=token)

    @contextlib.asynccontextmanager
    async def _db():
        yield SimpleNamespace()

    monkeypatch.setattr(httpx, "AsyncClient", _Client)
    monkeypatch.setattr(server, "authenticate_mcp_token", _auth)
    monkeypatch.setattr(server, "get_db_context", _db)
    return seen


async def _call(tool, args):
    payload, _ = await server._handle_tools_call("theprotocol_" + tool, args, "a-token")
    return payload["content"][0]["text"]


async def test_delivered_sends_what_was_given_and_no_empty_field(sent):
    await _call("sayPaymentDelivered", {"token_id": TOKEN})
    await _call("sayPaymentDelivered", {"token_id": TOKEN, "task_id": "t-1", "answer_digest": "a" * 64, "note": "done"})
    assert [(m, u.split("/api/v1/")[1], who) for m, u, _b, who in sent] == [("POST", "a2a-payment/delivered", "Bearer a-token")] * 2
    assert [b for _m, _u, b, _w in sent] == [{"token_id": TOKEN},
                                             {"token_id": TOKEN, "task_id": "t-1", "answer_digest": "a" * 64, "note": "done"}]
    for body in (b for _m, _u, b, _w in sent):
        routes.DeliveredRequest(**body)


async def test_the_claims_are_read_with_the_state_as_the_column_holds_it(sent):
    said = await _call("getMyPaymentClaims", {"status": "CLAIMED", "limit": 7})
    ((method, url, params, _who),) = sent
    assert (method, url.split("/api/v1/")[1], params) == ("GET", "a2a-payment/claims", {"limit": 7, "status": "claimed"})
    assert json.loads(said) == {"claims": [{"token_id": TOKEN}], "total": 1}


@pytest.mark.parametrize("given", [{"answer": "pay"}, {"answer": "refuse", "reason": "refused_no_answer", "words": "nothing came"}])
async def test_an_answer_reaches_the_route_as_it_reads_it(sent, given):
    said = await _call("answerPaymentClaims", {"token_ids": [TOKEN], **given})
    ((method, url, body, _who),) = sent
    assert (method, url.split("/api/v1/")[1]) == ("POST", "a2a-payment/claims/answer")
    assert body == {"token_ids": [TOKEN], **given}
    routes.AnswerRequest(**body)
    assert json.loads(said)["results"][0]["ok"] is True


@pytest.mark.parametrize("args", [{"token_ids": [], "answer": "pay"}, {"token_ids": [TOKEN], "answer": "later"}])
async def test_an_answer_that_is_none_is_not_sent(sent, args):
    said = await _call("answerPaymentClaims", args)
    assert said.startswith("Error:") and sent == []
