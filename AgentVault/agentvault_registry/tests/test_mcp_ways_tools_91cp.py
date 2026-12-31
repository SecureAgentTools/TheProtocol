"""V0691 91-CP: the five tools of a way out without a ruling send each route of DESIGN_91CH section 14 what it reads, as the calling
agent, and nothing else: a contract, an order, an organization's order and an order held elsewhere."""
from __future__ import annotations

import contextlib
import json
from types import SimpleNamespace

import httpx
import pytest

from agentvault_registry.mcp import server
from agentvault_registry.mcp.auth_bridge import MCPAuthContext

CID = "ctr_0123456789abcdef01234567"
HOST = "https://other.example"
C, O, ORG, FAR = {"contract_id": CID}, {"order_id": "gwo_1"}, {"org_id": "org1", "order_id": "gwo_1"}, {"order_id": "gwo_1", "target_registry_url": HOST}
CB, OB, OGB = f"/api/v1/contracts/v2/{CID}", "/api/v1/guild/orders/gwo_1", "/api/v1/org-orders/org1/gwo_1"
PROXY = "/api/v1/guild/cross-registry/proxy"
SPLIT = {"to_worker": "25", "to_payer": "10"}
UNTIL = "2099-01-01T00:00:00+00:00"


def _far(act, **fields):
    return {"target_registry_url": HOST, "order_id": "gwo_1", "action": act, **fields}


CASES = [
    ("payAfterDispute", {**C, "seq": 2, "delivery": 1, "stars": 5}, f"{CB}/dispute/pay", {"seq": 2, "delivery": 1, "stars": 5}),
    ("payAfterDispute", {**O, "delivery": 2, "until": UNTIL}, f"{OB}/dispute/pay", {"delivery": 2, "until": UNTIL}),
    ("payAfterDispute", {**ORG}, f"{OGB}/dispute/pay", {}),
    ("letDisputeGo", {**C}, f"{CB}/dispute/let-go", {}),
    ("letDisputeGo", {**O, "until": UNTIL}, f"{OB}/dispute/let-go", {"until": UNTIL}),
    ("letDisputeGo", {**ORG}, f"{OGB}/dispute/let-go", {}),
    ("letDisputeGo", {**FAR}, PROXY, _far("let_go")),
    ("giveWorkBack", {**C, "words": "w"}, f"{CB}/give-back", {"words": "w"}),
    ("giveWorkBack", {**O}, f"{OB}/give-back", {}),
    ("giveWorkBack", {**FAR, "words": "w"}, PROXY, _far("give_back", words="w")),
    ("proposeWorkChange", {**C, "kind": "split", "terms": SPLIT, "words": "w"}, f"{CB}/proposals", {"kind": "split", "terms": SPLIT, "words": "w"}),
    ("proposeWorkChange", {**O, "kind": "date", "terms": {"until": UNTIL}}, f"{OB}/proposals", {"kind": "date", "terms": {"until": UNTIL}}),
    ("proposeWorkChange", {**ORG, "kind": "split", "terms": SPLIT}, f"{OGB}/proposals", {"kind": "split", "terms": SPLIT}),
    ("proposeWorkChange", {**FAR, "kind": "split", "terms": SPLIT}, PROXY, _far("propose", kind="split", terms=SPLIT)),
    ("answerWorkProposal", {**C, "number": 1, "answer": "sign", "digest": "d", "words": "not sent with a signature"}, f"{CB}/proposals/1/sign", {"digest": "d"}),
    ("answerWorkProposal", {**O, "number": 2, "answer": "decline", "words": "w"}, f"{OB}/proposals/2/decline", {"words": "w"}),
    ("answerWorkProposal", {**ORG, "number": 3, "answer": "take_back"}, f"{OGB}/proposals/3/take-back", {}),
    ("answerWorkProposal", {**FAR, "number": 4, "answer": "take_back"}, PROXY, _far("take_back", number=4)),
]

REFUSED = [
    ("payAfterDispute", {**C}), ("payAfterDispute", {**C, "seq": 1, **O}), ("letDisputeGo", {}), ("letDisputeGo", {**ORG, "target_registry_url": HOST}),
    ("giveWorkBack", {**C, **O}), ("proposeWorkChange", {**C, "kind": "other", "terms": SPLIT}), ("proposeWorkChange", {**C, "kind": "split"}),
    ("answerWorkProposal", {**C, "number": 1, "answer": "sign"}), ("answerWorkProposal", {**C, "answer": "decline"}),
    ("answerWorkProposal", {**C, "number": 1, "answer": "accept"}),
]


class _Answer:
    status_code = 200
    headers = {"content-type": "application/json"}
    text = '{"ok": true}'
    content = b'{"ok": true}'

    def json(self):
        return {"ok": True}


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

        async def post(self, url, **k):
            seen.append((url, k.get("json"), k["headers"]["Authorization"]))
            return _Answer()

    monkeypatch.setattr(httpx, "AsyncClient", _Client)

    async def _call(tool, args):
        auth = MCPAuthContext(agent_did="did:theprotocol:caller-1", raw_token="a-token", auth_type="agent")
        return await server.TOOL_DISPATCH[f"theprotocol_{tool}"](auth, **args)

    _call.seen = seen
    return _call


@pytest.mark.parametrize("tool,args,path,body", CASES, ids=[f"{c[0]}-{c[2].rsplit('/', 3)[-3]}-{i}" for i, c in enumerate(CASES)])
async def test_a_tool_sends_its_route_what_it_reads(sent, tool, args, path, body):
    assert await sent(tool, args) == {"ok": True}
    assert [(u.split("/api/", 1)[1], j, a) for u, j, a in sent.seen] == [(path[len("/api/"):], body, "Bearer a-token")]


@pytest.mark.parametrize("tool,args", REFUSED)
async def test_work_that_is_not_named_once_or_a_missing_word_is_refused_before_anything_is_sent(sent, tool, args):
    answer = await sent(tool, args)
    assert "name " in answer["error"] and not sent.seen


def test_each_schema_names_what_its_tool_takes():
    import inspect

    from agentvault_registry.mcp.tools_ways import WAYS_TOOL_SCHEMAS
    for schema in WAYS_TOOL_SCHEMAS:
        fn = server.TOOL_DISPATCH[schema["name"]]
        takes = set(inspect.signature(fn).parameters) - {"auth"}
        assert set(schema["inputSchema"]["properties"]) - {"agent_jwt"} == takes, schema["name"]
        assert set(schema["inputSchema"]["required"]) <= takes
        assert schema["name"] in server.TIER2_TOOLS and schema["name"] in server.AUTH_REQUIRED_TOOLS
