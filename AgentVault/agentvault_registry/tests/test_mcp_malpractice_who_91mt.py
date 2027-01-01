"""91-MT: who may not file a malpractice dispute on the run's contract (earned_agent_public.lifecycle_earned_contracts).

An agent of a second developer of the run's own, no party of the legacy contract C_C, files a malpractice dispute on it
(routers/contracts.create_malpractice_dispute: 403, "Only contract parties (client or upgrader) can file malpractice
disputes"); the contract then still reads agreed to its client, and the client's own dispute is judged as before.

The double runs the whole flow: the v2 offers of C_A and C_B fail on purpose (their rows are not this file's), the legacy
contract C_C answers as the routes do. `lie` makes the door wrong in one way, and its own row must turn red and say why;
a dispute that agent was let file is dismissed by the run.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import inspect

import pytest

from agentvault_registry.mcp import tools_agent
from agentvault_registry.routers import contracts_v2
from agentvault_registry.api_tests.categories.flow_mcp_lifecycle import test_flow_mcp_lifecycle as F
from agentvault_registry.api_tests.contracts import earned_agent_public as P
from agentvault_registry.api_tests.contracts import earned_fixtures as ef

DIDS = {"jwt-s": "did:theprotocol:s", "jwt-p": "did:theprotocol:p", "jwt-x": "did:theprotocol:x"}
OTHER_DEV = "dev-other"
NEAR_MISS = "Cannot file dispute: contract has no opposing party assigned"


def _answer(payload):
    return {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": json.dumps(payload)}]}}


class _World:
    def __init__(self, lie="", second=True, legacy=True):
        self.lie, self.second, self.legacy = lie, second, legacy
        self.status, self.disputes, self.dismissed, self.calls = None, [], [], []

    def file(self, me):
        d = {"id": 51 + len(self.disputes), "filer": me, "contract_ref": "ctr_7",
             "defendant_did": DIDS["jwt-p"] if me == DIDS["jwt-s"] else DIDS["jwt-s"]}
        self.disputes.append(d)
        self.status = "disputed"
        return True, _answer({"dispute_id": d["id"], "defendant_did": d["defendant_did"]}), "201"

    async def rpc_admin(self, tool, args, jwt="", timeout=20):
        if tool == "theprotocol_updateDisputeRuling":
            self.dismissed.append(args["dispute_id"])
            return True, _answer({"status": "ok"}), "200"
        st, body = self.route(args["method"], args["endpoint"], args.get("developer_jwt") or jwt)
        return True, _answer({"status_code": st, "response": body}), "200"

    def route(self, method, path, jwt):
        if path.endswith("/reputation-bond/backstop"):
            return 200, {"status": "locked"}
        if method == "POST" and path == "/api/v1/contracts/":
            self.status = "open"
            return 201, {"id": 7, "ref": "ctr_7"}
        if method == "GET" and path == "/api/v1/contracts/v2/ctr_7":
            assert jwt == "jwt-s", "the client reads its contract"
            return (503, {"detail": "down"}) if self.lie == "contract_unread" else (200, {"status": self.status})
        if method == "GET" and path == f"/api/v1/disputes/agent/{DIDS['jwt-x']}":
            assert jwt == OTHER_DEV, "that agent's own developer lists its disputes"
            return 200, [{"id": d["id"], "contract_ref": d["contract_ref"]} for d in self.disputes
                         if d["filer"] == DIDS["jwt-x"]]
        return 503, {"detail": f"{method} {path} not in this test"}

    async def rpc(self, tool, args, jwt="", timeout=20):
        self.calls.append((tool, dict(args), jwt))
        ok = lambda body, code="200": (True, _answer(body), code)
        me = DIDS.get(args.get("agent_jwt", ""))
        if args.get("agent_jwt") == "jwt-x":
            assert jwt == OTHER_DEV, (tool, jwt)
        if tool == "theprotocol_getPublicRegistryConfig":
            return ok({"legacy_contracts_enabled": self.legacy})
        if tool == "theprotocol_crossRegistryContractProxy":
            self.status = "agreed"
            return ok({"status": "agreed"})
        if tool == P.MALPRACTICE:
            if me in (DIDS["jwt-s"], DIDS["jwt-p"]):
                return self.file(me)
            how = self.lie
            if how == "by_other":
                return self.file(me)
            if how == "said_yes":
                return ok({"dispute_id": None})
            if how == "refused_but_done":
                self.file(me)
            if how == "for_state":
                return False, _answer({"error": f"Error: HTTP 409: {P.NOT_A_PARTY}"}), "409"
            if how in ("hidden", "hidden_other"):      # the tool's own read of the contract answers first
                words = P.NOT_SHOWN if how == "hidden" else "Not Found"
                return False, _answer({"error": f"Error: createMalpracticeDispute returned HTTP 404: {words}"}), "404"
            text = NEAR_MISS if how == "other_words" else P.NOT_A_PARTY
            return False, _answer({"error": f"Error: HTTP 403: {text}"}), "403"
        if tool == "theprotocol_getDisputeById":
            d = next(x for x in self.disputes if str(x["id"]) == str(args["dispute_id"]))
            return ok({"id": d["id"], "defendant_did": d["defendant_did"]})
        if tool == "theprotocol_markContractFailed":
            self.status = "cancelled"
            return ok({"status": "cancelled"})
        return False, _answer({"error": f"Error: HTTP 400: {tool} not in this test"}), "400"


def _run(world, monkeypatch):
    agents = {"provider": {"did": DIDS["jwt-p"], "agent_jwt": "jwt-p"},
              "other": {"did": DIDS["jwt-x"], "agent_jwt": "jwt-x"}}

    class _Throwaways:
        def __init__(self, *a, **k):
            pass

        async def developer(self, role, verify=True):
            return {"access_token": OTHER_DEV, "developer_id": 9} if world.second else {"why": "no invite here"}

        async def agent(self, dev, label=""):
            return {"why": dev["why"]} if dev.get("why") else dict(agents[label])

        async def close(self):
            return None

    monkeypatch.setattr(ef, "Throwaways", _Throwaways)
    bag = SimpleNamespace(sentinel_jwt="jwt-s", sentinel_did=DIDS["jwt-s"], developer_jwt="d", developer_id="1",
                          rpc_admin=world.rpc_admin, flow_values={})
    outcomes = {}
    asyncio.run(P.lifecycle_earned_contracts(world.rpc, F._parse_rpc_result, bag, outcomes))
    return outcomes


def _who(out):
    return out.get(ef.refusal_row(P.MALPRACTICE, P.NO_PARTY_OF_IT)) or {}


def test_no_party_files_no_malpractice_dispute_and_the_clients_own_is_judged(monkeypatch):
    world = _World()
    out = _run(world, monkeypatch)
    assert _who(out).get("healthy") is True and not _who(out).get("skip_reason"), _who(out)
    row = out[P.MALPRACTICE]
    assert row.get("healthy") is True and not row.get("skip_reason"), row
    assert [d["filer"] for d in world.disputes] == [DIDS["jwt-s"]] and world.dismissed == [51]


LIES = [("by_other", "expected"), ("refused_but_done", "BUG-FIND"), ("for_state", "not one of"),
        ("other_words", "does not say"), ("said_yes", "expected"), ("hidden_other", "does not say")]


@pytest.mark.parametrize("lie, said", LIES, ids=[x[0] for x in LIES])
def test_each_way_of_being_wrong_at_the_malpractice_door_turns_its_own_row_red(lie, said, monkeypatch):
    world = _World(lie=lie)
    out = _run(world, monkeypatch)
    row = _who(out)
    assert row.get("healthy") is False and said in str(row.get("fail_reason")), (lie, row)
    if lie in ("by_other", "refused_but_done", "said_yes"):
        assert "not reached" in str(out[P.MALPRACTICE].get("skip_reason")), out[P.MALPRACTICE]
    theirs = [d["id"] for d in world.disputes if d["filer"] == DIDS["jwt-x"]]
    assert set(theirs) <= set(world.dismissed), ("a dispute that agent was let file is dismissed", theirs, world.dismissed)
    assert world.status == "cancelled", "the contract is refunded whatever the door did"


def test_a_contract_that_cannot_be_read_after_leaves_the_row_unmeasured_not_green(monkeypatch):
    out = _run(_World(lie="contract_unread"), monkeypatch)
    assert _who(out).get("healthy") is not True and "could not be read" in str(_who(out).get("skip_reason")), _who(out)


@pytest.mark.parametrize("world, words", [(dict(second=False), "no invite here"), (dict(legacy=False), "LEGACY_CONTRACTS")],
                         ids=["no second developer", "legacy surface off"])
def test_where_the_door_is_not_asked_the_row_stands_with_the_reason(world, words, monkeypatch):
    out = _run(_World(**world), monkeypatch)
    assert words in str(_who(out).get("skip_reason")), _who(out)


def test_the_reads_404_for_who_is_no_party_passes_because_the_clients_own_dispute_names_the_same_number(monkeypatch):
    world = _World(lie="hidden")
    out = _run(world, monkeypatch)
    assert _who(out).get("healthy") is True and not _who(out).get("skip_reason"), _who(out)
    filed = [a["contract_id"] for t, a, _ in world.calls if t == P.MALPRACTICE]
    assert len(filed) == 2 and filed[0] == filed[1] and [d["filer"] for d in world.disputes] == [DIDS["jwt-s"]]


def test_the_clients_own_dispute_is_held_to_the_event_the_route_of_the_tool_says(monkeypatch):
    asked, step = [], ef.step

    async def watched(rpc, parse, tool, *a, **k):
        if tool == P.MALPRACTICE and k.get("expect_events"):
            asked.extend(k["expect_events"])
        return await step(rpc, parse, tool, *a, **k)
    monkeypatch.setattr(ef, "step", watched)
    _run(_World(), monkeypatch)
    tool = inspect.getsource(tools_agent.create_malpractice_dispute)
    assert 'f"/api/v1/contracts/v2/{seg(cid)}/dispute"' in tool, "the tool files through the spine's route"
    assert asked == ["ContractDisputed"] and f'cs.emit("{asked[0]}"' in inspect.getsource(contracts_v2.dispute_as)
