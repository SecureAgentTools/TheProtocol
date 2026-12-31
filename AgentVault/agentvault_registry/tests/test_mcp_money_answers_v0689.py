"""V0689 89-MW: a tool that moves units says what became of the act, through the real dispatcher.

The registry's sentence stood in a side field the dispatcher does not print, and a tool that got no answer said "timed out" as if
nothing had happened: an agent whose payment was on its way read "failed" and could send it again. Every such tool now gives one of
three texts (mcp/money_answer.py): refused, not known or on its way, not sent. The walk at the end reads the tool modules for every
write to a route that moves units, so a tool that is added without these texts turns this file red.
"""
from __future__ import annotations

import ast
import contextlib
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from agentvault_registry.mcp import money_answer, server
from agentvault_registry.mcp.auth_bridge import MCPAuthContext

PKG = Path(money_answer.__file__).resolve().parent
CID = "ctr_0123456789abcdef01234567"
DID = "did:theprotocol:other-1"
KEY = {"idempotency_key": "k-1"}

# every tool that writes to a route that moves units, with arguments that bring it to that write (the walk below keeps this whole)
C = {"contract_id": CID}
O = {"order_id": "o1"}
ORG = {"org_id": "org1", "order_id": "o1"}
PR = {"contract_id": CID, "pr_url": "https://example.org/pr/1"}
TOOLS = {
    # units
    "transferUnits": {"recipient_did": DID, "amount": "1", **KEY}, "smartSend": {"receiver_did": DID, "amount": "1", **KEY},
    "tegCrossRegistryTransferDirect": {"receiver_did": DID, "amount": "1", **KEY}, "tegSystemTransfer": {"amount": "1"},
    "lockUnits": {"amount": "1", **KEY}, "unlockUnits": {"stake_id": "s1", **KEY}, "claimLockPayouts": {**KEY},
    "tegLockDirect": {"amount": "1"}, "tegUnlockDirect": {"stake_id": "s1"},
    "depositReputationBond": {"amount": 1}, "unlockReputationBond": {},
    "authorizePayment": {"target_agent_did": DID, "amount": "1", **KEY}, "settlePayment": {"token": "tk", **KEY},
    "releasePayment": {"token": "tk"}, "releasePaymentById": {"token_id": "t1", **KEY},
    "answerPaymentClaims": {"token_ids": ["t1"], "answer": "pay"},
    "claimTegPayouts": {"agent_did": DID}, "triggerLockPayoutRun": {},
    "logTegDispute": {"defendant_agent_did": DID, "reason_code": "r", "brief_description": "d"},
    "withdrawTegDispute": {"dispute_log_id": "d1"},
    # the exchange
    "createAgoraListing": {"organization_id": "org1", "symbol": "DEMO", "total_shares": 100, "ipo_float": 10, "ipo_price": "1",
                           "funding_agent_did": DID},
    "placeAgoraOrder": {"listing": "DEMO", "side": "buy", "qty": 1, "price": "1"}, "cancelAgoraOrder": {"order_id": "o1"},
    "buyAgoraLaunch": {"listing": "DEMO", "qty": 1}, "declareAgoraDistribution": {"listing": "DEMO", "per_share": "1"},
    # the Guild
    "guildPostOrder": {"title": "t", "bounty": "1"}, "guildBid": {**O, "price": "1"}, "guildAward": {**O, "bid_id": 1},
    "guildChangeBid": {**O, "action": "change", "price": "1"}, "guildChangeOrder": {**O, "action": "raise", "bounty": "2"}, "guildQuestion": {**O, "action": "ask", "text": "q"},
    "guildSubmitWork": {**O, "deliverable_text": "done"}, "guildVerify": {**O}, "guildCancelOrder": {**O}, "guildSetOrderRoom": {**O, "room_id": "r1"},
    "guildOrgPost": {"org_id": "org1", "title": "t", "bounty": "1", **KEY}, "guildOrgAward": {**ORG, "bid_id": 1},
    "guildOrgSetRoom": {**ORG, "room_id": "r1"}, "guildOrgVerify": {**ORG}, "guildOrgCancel": {**ORG},
    "guildOrgDisputePayout": {**ORG}, "guildOrgEndHeldPayout": {**ORG, "ending": "replay", "checked": True},
    # V0691 91-CH: a round of changes and more time, acts of the Guild and of a contract
    "guildAskChanges": {**O, "words": "w", "until": "2099-01-01T00:00:00+00:00"}, "guildChangesStay": {**O},
    "guildMoreTime": {**O, "until": "2099-01-01T00:00:00+00:00"},
    "guildOrgAskChanges": {**ORG, "words": "w", "until": "2099-01-01T00:00:00+00:00"},
    "guildOrgMoreTime": {**ORG, "until": "2099-01-01T00:00:00+00:00"},
    # contracts
    "createContract": {"title": "t", "total_amount": "1", "provider_did": DID}, "engageAgent": {"provider_did": DID},
    "acceptContract": {**C, "upgrader_agent_did": "did:theprotocol:caller-1"}, "acceptContractFederated": {**C},
    "submitContractWork": {**PR}, "submitContractWorkFederated": {**PR}, "submitContractMilestone": {**C, "seq": 1},
    "releaseContractMilestone": {**C, "seq": 1}, "rejectContractMilestone": {**C, "seq": 1},
    "approveContractCompletion": {**C}, "refuseContract": {**C, "reason": "r"}, "cancelContract": {**C},
    "markContractFailed": {**C}, "createMalpracticeDispute": {**C, "reason": "r"},
    "askContractChanges": {**C, "seq": 1, "words": "w", "until": "2099-01-01T00:00:00+00:00"},
    "contractChangesStay": {**C, "seq": 1}, "contractMoreTime": {**C, "seq": 1, "until": "2099-01-01T00:00:00+00:00"},
    "crossRegistryContractProxy": {"action_data": {"contract_id": CID, "action": "accept"}},
    # V0691 91-CP: a way out of a dispute without a ruling, and changed terms
    "payAfterDispute": {**C, "seq": 1, "delivery": 1}, "letDisputeGo": {**C}, "giveWorkBack": {**C},
    "proposeWorkChange": {**C, "kind": "split", "terms": {"to_worker": "1", "to_payer": "0"}},
    "answerWorkProposal": {**C, "number": 1, "answer": "sign", "digest": "d"},
    # what is bought
    "instantiateContractTemplate": {"template_id": "t1"}, "purchaseContractTemplate": {"template_id": "t1"},
    "purchaseWorkflowTemplate": {"template_id": "t1"}, "purchasePipelineTemplate": {"template_id": "t1", "buyer_did": DID},
}


class _Answer:
    def __init__(self, status, body):
        self.status_code = status
        self.text = body if isinstance(body, str) else json.dumps(body)
        self.content = self.text.encode()
        self.headers = {"content-type": "application/json"}

    def json(self):
        return json.loads(self.text)


CONTRACT = {"id": CID, "contract_id": CID, "status": "in_progress", "client_did": "did:theprotocol:caller-1", "provider_did": DID,
            "total_amount": "1", "currency": "SBXA", "title": "t", "events": [], "seq": 1,
            "milestones": [{"seq": 1, "status": "submitted", "amount": "1", "title": "m"}]}


DEVELOPERS_TOOLS = ("declareAgoraDistribution", "purchasePipelineTemplate", "createAgoraListing",
                    "claimTegPayouts", "triggerLockPayoutRun")


def _wire(monkeypatch, write, who="agent"):
    """Every write of the tool gets `write` (an answer, or an exception to raise); every read gets a running contract."""
    sent = []

    class _Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def request(self, method, url, **k):
            if str(method).upper() == "GET":
                if url.endswith("/staking/my-positions"):
                    return _Answer(200, {"positions": [{"id": "s1", "amount": "1", "status": "active"}]})
                return _Answer(200, CONTRACT)
            sent.append((str(method).upper(), url))
            if isinstance(write, BaseException):
                raise write
            return write

        async def get(self, url, **k):
            return await self.request("GET", url)

        async def post(self, url, **k):
            return await self.request("POST", url)

        async def put(self, url, **k):
            return await self.request("PUT", url)

        async def delete(self, url, **k):
            return await self.request("DELETE", url)

    async def _auth(token, db):
        return MCPAuthContext(auth_type=who, developer_id=7, agent_did="did:theprotocol:caller-1", agent_id=1, is_admin=True,
                              raw_token=token)

    @contextlib.asynccontextmanager
    async def _db():
        yield SimpleNamespace()

    monkeypatch.setattr(httpx, "AsyncClient", _Client)
    monkeypatch.setattr(server, "authenticate_mcp_token", _auth)
    monkeypatch.setattr(server, "get_db_context", _db)
    return sent


async def _say(monkeypatch, tool, write, args=None):
    """The text a client reads, and the writes the tool made."""
    sent = _wire(monkeypatch, write, "developer" if tool in DEVELOPERS_TOOLS else "agent")
    payload, _ = await server._handle_tools_call("theprotocol_" + tool, dict(TOOLS[tool] if args is None else args), "a-token")
    return payload["content"][0]["text"], sent


def _problem(detail):
    return {"type": "about:blank", "title": "Conflict", "status": 409, "detail": detail}


def _wrapped(inner):
    """routers/teg_send.py's wrapper around the inner rail's answer; the problem body carries a dict detail as JSON text."""
    return _problem(json.dumps({"smart_send_method": "fx_route", "via": "/api/v1/teg/cross-registry-transfer", "inner": inner}))


PARKED = ("FX route egress to sandbox-beta failed post-conversion; 18.955600 SBXB parked at did:theprotocol:sbxb:fx-router "
          "(route_id=11111111-2222-3333-4444-555555555555). It is delivered from there: do not send it again")


@pytest.mark.parametrize("tool", sorted(TOOLS))
async def test_a_refusal_reads_as_one(monkeypatch, tool):
    said, sent = await _say(monkeypatch, tool, _Answer(400, _problem("Insufficient balance for this act")))
    assert sent, "the tool did not reach its route: give it arguments that do"
    assert said.startswith("Error: ") and said.endswith("Insufficient balance for this act"), said
    assert "HTTP 400" in said and "not known" not in said and "nothing moved" not in said, said


@pytest.mark.parametrize("tool", sorted(TOOLS))
async def test_a_refusal_that_proves_it_says_nothing_moved(monkeypatch, tool):
    said, _ = await _say(monkeypatch, tool, _Answer(402, _problem("Insufficient balance for this act")))
    assert said.endswith("Insufficient balance for this act (nothing moved)"), said


@pytest.mark.parametrize("tool", sorted(TOOLS))
async def test_money_that_is_on_its_way_is_not_read_as_failed(monkeypatch, tool):
    said, _ = await _say(monkeypatch, tool, _Answer(409, _wrapped(PARKED)))
    assert "not known yet, or on its way (HTTP 409): FX route egress to sandbox-beta" in said, said
    assert said.lower().count("send it again") == 1 and "smart_send_method" not in said and "failed (HTTP" not in said, said
    assert "do not send it again. " in said, said   # the registry's sentence is closed, and only the way to find out follows it


@pytest.mark.parametrize("tool", sorted(TOOLS))
async def test_a_request_that_was_not_sent_says_that(monkeypatch, tool):
    said, _ = await _say(monkeypatch, tool, _Answer(503, _problem("The idempotency key could not be kept (not sent)")))
    assert "not sent (HTTP 503)" in said and "(not sent). " in said, said
    assert ("The same idempotency_key can be used again" in said) or ("It can be sent again" in said), said


@pytest.mark.parametrize("tool", sorted(TOOLS))
async def test_no_answer_is_not_known(monkeypatch, tool):
    said, _ = await _say(monkeypatch, tool, httpx.ReadTimeout("read timed out"))
    assert "not known yet, or on its way: no answer came back (ReadTimeout)" in said, said
    assert "Do not send it again" in said, said


@pytest.mark.parametrize("tool", sorted(TOOLS))
async def test_a_connection_never_made_is_not_sent(monkeypatch, tool):
    said, _ = await _say(monkeypatch, tool, httpx.ConnectError("refused"))
    assert "not sent: the registry was not reached (ConnectError), nothing moved" in said, said


KEYED = [t for t, a in sorted(TOOLS.items()) if "idempotency_key" in a]


@pytest.mark.parametrize("tool", KEYED)
async def test_with_a_key_the_way_on_is_to_ask_with_it(monkeypatch, tool):
    said, _ = await _say(monkeypatch, tool, httpx.ReadTimeout("read timed out"))
    assert "ask with the same idempotency_key, or read your transactions first" in said, said


async def test_without_a_key_the_way_on_is_to_read_first(monkeypatch):
    said, _ = await _say(monkeypatch, "transferUnits", httpx.ReadTimeout("x"), {"recipient_did": DID, "amount": "1"})
    assert "idempotency_key" not in said and "before you have read what became of it" in said, said


@pytest.mark.parametrize("tool", ["smartSend", "transferUnits"])
async def test_a_200_that_says_failed(monkeypatch, tool):
    moved = {"status": "failed", "detail": {"error_message": "the receiving leg timed out (outcome not known)"}}
    said, _ = await _say(monkeypatch, tool, _Answer(200, moved))
    assert "not known yet, or on its way: the receiving leg timed out" in said and "Do not send it again" in said, said
    none = {"status": "failed", "detail": {"error_message": "the far side refused it (no funds moved)"}}
    said, _ = await _say(monkeypatch, tool, _Answer(200, none))
    assert said.endswith("failed: the far side refused it (no funds moved)") and "not known" not in said, said


@pytest.mark.parametrize("tool", ["smartSend", "releaseContractMilestone", "guildVerify"])
async def test_a_long_reason_keeps_the_end_that_says_what_happened(monkeypatch, tool):
    if tool not in TOOLS:
        pytest.fail(f"{tool} is not in the table")
    long = "the registry says more than a tool can carry. " * 60 + "The units are parked (outcome not known)"
    said, _ = await _say(monkeypatch, tool, _Answer(409, _wrapped(long)))
    assert "[...]" in said and "The units are parked (outcome not known)" in said and len(said) < 1600, (len(said), said[-200:])


async def test_the_exchange_names_its_reason_on_a_read_too(monkeypatch):
    sent = _wire(monkeypatch, _Answer(200, {}))

    class _Refused(httpx.AsyncClient):
        pass

    async def _no(self, method, url, **k):
        return _Answer(404, _problem("No such listing"))

    monkeypatch.setattr(httpx.AsyncClient, "request", _no, raising=False)
    payload, _ = await server._handle_tools_call("theprotocol_getMyAgoraHoldings", {}, "a-token")
    assert "No such listing" in payload["content"][0]["text"] and not sent, payload


# ── the walk ───────────────────────────────────────────────────────────────

WRITERS = {"post": ("POST", 0), "put": ("PUT", 0), "delete": ("DELETE", 0), "patch": ("PATCH", 0),
           "_agent_post": ("POST", 1), "_agent_delete": ("DELETE", 1), "_guild_post": ("POST", 0),
           "_guild_post_with": ("POST", 0), "_admin_post": ("POST", 1), "request": (None, 1),
           "_agora_request": (None, 2), "_chat_request": (None, 2), "_dev_request": (None, 2)}


def _text(node, local, module):
    """A route as the code writes it: literals, f-strings, a sum of them, a name set from one, or the organization's door (_org_path)."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        out = ""
        for part in node.values:
            if isinstance(part, ast.Constant):
                out += str(part.value)
            else:
                name = getattr(part.value, "id", "")
                out += "" if name == "REGISTRY_SELF_URL" else (_text(module[name], {}, {}) or "x") if name in module else "x"
        return out
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):      # a route and its last steps, each encoded on its own
        begin = _text(node.left, local, module)
        return None if begin is None else begin + (_text(node.right, local, module) or "")
    if isinstance(node, ast.Name):
        source = local.get(node.id) or module.get(node.id)
        return _text(source, {}, module) if source is not None else None
    if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "_org_path":
        tail = node.args[2].value if len(node.args) > 2 and isinstance(node.args[2], ast.Constant) else ""
        return "/api/v1/org-orders/x" + tail
    return None


def _money_writers():
    """The names of the functions in the tool modules that write to a route that moves units, their callers included."""
    writes, calls = set(), {}
    for path in PKG.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        module = {t.id: n.value for n in tree.body if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name)}
        for fn in [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
            local = {t.id: n.value for n in ast.walk(fn) if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name)}
            for call in [n for n in ast.walk(fn) if isinstance(n, ast.Call)]:
                name = getattr(call.func, "attr", getattr(call.func, "id", ""))
                calls.setdefault(fn.name, set()).add(name)
                if name not in WRITERS:
                    continue
                method, at = WRITERS[name]
                if len(call.args) <= at:
                    continue
                if method is None:
                    verb = call.args[at - 1]
                    method = verb.value if isinstance(verb, ast.Constant) else "POST"
                route = _text(call.args[at], local, module)
                if route and money_answer.moves_units(method, route):
                    writes.add(fn.name)
    while True:   # a private step's callers write what it writes
        more = {fn for fn, called in calls.items() if fn not in writes and any(c.startswith("_") and c in writes for c in called)}
        if not more:
            return writes
        writes |= more


def test_every_tool_that_writes_where_units_move_is_in_the_table():
    writers = _money_writers()
    found = {name[len("theprotocol_"):] for name, fn in server.TOOL_DISPATCH.items()
             if name.startswith("theprotocol_") and getattr(fn, "__name__", "") in writers}
    assert {"transferUnits", "guildOrgVerify", "purchaseWorkflowTemplate", "acceptContract"} <= found, sorted(found)
    assert found - set(TOOLS) == set(), sorted(found - set(TOOLS))
    assert set(TOOLS) - found == set(), sorted(set(TOOLS) - found)


def test_the_rails_sentence_for_converted_money_says_not_to_send_again():
    rail = (PKG.parent / "routers" / "teg_integration.py").read_text(encoding="utf-8")
    for opening in ("FX route: egress delegation to {gd_reg} failed post-conversion; ",
                    "FX route egress to {gd_reg} failed post-conversion; "):
        sentence = rail[rail.index(opening):]
        assert "(route_id={route_id}). It is delivered from there: do not send it again\"" in sentence[:300], opening
    # the sending registry quotes the gateway's sentence: what it keeps of it holds that end, with long names and a long amount
    quoted = len(f"FX route egress to {'r' * 40} failed post-conversion; {'9' * 24}.{'9' * 18} SBXBB parked at "
                 f"did:theprotocol:{'r' * 40}:fx-router (route_id={'0' * 36}). It is delivered from there: do not send it again")
    cut = int(rail.split('_why = str((onward or {}).get("detail") or "gateway unreachable")[:')[1].split("]")[0])
    assert quoted <= cut, (quoted, cut)


@pytest.mark.parametrize("tool", ["smartSend", "releaseContractMilestone"])
async def test_the_registrys_sentence_and_the_tools_do_not_run_into_each_other(monkeypatch, tool):
    said, _ = await _say(monkeypatch, tool, _Answer(409, _problem("The units are parked (outcome not known)")))
    assert "(outcome not known). Do not send it again" in said, said
    said, _ = await _say(monkeypatch, tool, _Answer(409, _problem("The units are parked (outcome not known).")))
    assert "(outcome not known). Do not send it again" in said and ".." not in said, said
