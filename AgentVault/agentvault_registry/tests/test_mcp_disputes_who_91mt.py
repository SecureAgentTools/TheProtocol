"""91-MT: who may not, on the run's own disputes (contracts/earned_agent_public.lifecycle_earned_disputes).

An agent of a second developer of the run's own, no party of anything, adds evidence to the run's dispute (routers/disputes:
403, "Only agents involved in the dispute can submit evidence") and withdraws the run's TEG dispute (the TEG: 403, "Only the
dispute's claimant can withdraw it"); resolveTegDispute left the list of tools in 90-TL. After each the thing
reads as before: the evidence, the dispute OPEN. submitDispute files as the calling agent whatever complainant_did names:
the run names the other developer's agent there, and the answer must name the caller.

The double answers as the routes do; `lie` makes one door wrong in one way, and its own row must turn red and say why.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from agentvault_registry.api_tests.categories.flow_mcp_lifecycle import test_flow_mcp_lifecycle as F
from agentvault_registry.api_tests.contracts import earned_agent_public as P
from agentvault_registry.api_tests.contracts import earned_fixtures as ef

LOG = "7b0c1d2e-3f40-4a5b-8c6d-7e8f9a0b1c2d"
NIL = "00000000-0000-4000-8000-000000000000"
DIDS = {"jwt-a": "did:theprotocol:a", "jwt-b": "did:theprotocol:b", "jwt-x": "did:theprotocol:x",
        "jwt-sentinel": "did:theprotocol:sentinel"}
OTHER_DEV = "dev-other"
# a refusal for another reason whose words come close to the door's: the check must hold the whole sentence
NEAR_MISS = {"evidence": "Cannot submit evidence to a closed dispute",
             "withdraw": "Only an OPEN dispute can be withdrawn; this one is RESOLVED"}


def _answer(payload):
    return {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": json.dumps(payload)}]}}


class _World:
    def __init__(self, lie="", second=True):
        self.lie, self.second = lie, second
        self.dispute = None                      # the dispute A files: {"id", "complainant", "defendant", "evidence"}
        self.teg = None                          # the TEG dispute A files: {"id", "claimant", "status"}
        self.calls = []

    def _lie(self, kind):
        return self.lie[len(kind) + 1:] if self.lie.startswith(kind + "_") else ""

    async def door(self, kind, status, words, act, args, jwt):
        """The door refuses; a lie lets it through (by_other), acts and refuses (refused_but_done), refuses for the
        thing's state (for_state, 409) or with other words (other_words), or answers yes and does nothing (said_yes)."""
        how = self._lie(kind)
        if how == "by_other":
            return act()
        if how == "said_yes":
            return True, _answer({"status": "ok"}), "200"
        if how == "refused_but_done":
            act()
        if how == "for_state":
            return False, _answer({"error": f"Error: HTTP 409: {words}"}), "409"
        text = NEAR_MISS[kind] if how == "other_words" else words
        return False, _answer({"error": f"Error: HTTP {status}: {text}"}), str(status)

    async def rpc(self, tool, args, jwt="", timeout=20):
        self.calls.append((tool, dict(args), jwt))
        ok = lambda body, code="200": (True, _answer(body), code)
        me = DIDS.get(args.get("agent_jwt", ""))
        if args.get("agent_jwt") == "jwt-x":
            assert jwt == OTHER_DEV, (tool, jwt)             # the other developer acts with its own agent only
        if tool == "theprotocol_submitDispute":
            filed = args["complainant_did"] if self.lie == "complainant_named" else me
            self.dispute = {"id": 41, "complainant": filed, "defendant": args["defendant_did"], "evidence": []}
            return ok({"dispute_id": 41, "complainant_did": filed}, "201")
        if tool == "theprotocol_submitDisputeEvidence":
            d = self.dispute

            def add():
                d["evidence"].append({"id": len(d["evidence"]) + 1, "submitter_did": me})
                return ok({"dispute_id": d["id"]}, "201")
            if me in (d["complainant"], d["defendant"]):
                return add()
            return await self.door("evidence", 403, P.NOT_INVOLVED, add, args, jwt)
        if tool == "theprotocol_getDisputeById":
            assert jwt == "d", "the runner's administrator reads the dispute"
            if self.lie == "evidence_unread":
                return False, _answer({"error": "Error: HTTP 503: down"}), "503"
            return ok({"id": self.dispute["id"], "evidence": [dict(e) for e in self.dispute["evidence"]]})
        if tool == "theprotocol_logEnhancedDispute":
            return ok({"id": 42}, "201")
        if tool == "theprotocol_logTegDispute":
            self.teg = {"id": LOG, "claimant": me, "status": "OPEN"}
            return ok({"dispute_log_id": LOG, "status": "logged"}, "201")
        if tool == "theprotocol_getTegDisputeDetail":
            return ok({"dispute_log_id": args["dispute_log_id"], "status": self.teg["status"]})
        if tool == "theprotocol_withdrawTegDispute":
            def withdraw():
                if self.teg["status"] != "OPEN":
                    return False, _answer({"error": "Error: HTTP 409: Only an OPEN dispute can be withdrawn"}), "409"
                self.teg["status"] = "WITHDRAWN"
                return ok({"status": "WITHDRAWN"})
            if me == self.teg["claimant"]:
                return withdraw()
            return await self.door("withdraw", 403, P.NOT_CLAIMANT, withdraw, args, jwt)
        return False, _answer({"error": f"Error: HTTP 400: {tool} not in this test"}), "400"


def _run(world, monkeypatch):
    agents = {"complainant": {"did": DIDS["jwt-a"], "agent_jwt": "jwt-a"},
              "defendant": {"did": DIDS["jwt-b"], "agent_jwt": "jwt-b"},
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

    async def target_db(sql, params, write=False):
        return '{"complainant": "did:theprotocol:a", "defendant": "did:theprotocol:b", "status": "OPEN"}', None

    monkeypatch.setattr(ef, "Throwaways", _Throwaways)
    bag = SimpleNamespace(sentinel_jwt="jwt-sentinel", sentinel_did=DIDS["jwt-sentinel"], developer_jwt="d",
                          developer_id="1", rpc_admin=None, flow_values={}, target_db=target_db)
    outcomes = {}
    asyncio.run(P.lifecycle_earned_disputes(world.rpc, F._parse_rpc_result, bag, outcomes))
    return outcomes


def _who(out, tool):
    return out.get(ef.refusal_row(tool, P.DISPUTE_BY_OTHER)) or {}


def test_no_party_neither_adds_evidence_nor_withdraws_and_the_caller_files_its_own_dispute(monkeypatch):
    world = _World()
    out = _run(world, monkeypatch)
    for tool in P.DISPUTE_WHO:
        row = _who(out, tool)
        assert row.get("healthy") is True and not row.get("skip_reason"), (tool, row)
    for tool in ("theprotocol_submitDispute", P.EVIDENCE, P.TEG_WITHDRAW):
        assert out[tool].get("healthy") is True and not out[tool].get("skip_reason"), (tool, out[tool])
    filed = [a for t, a, _j in world.calls if t == "theprotocol_submitDispute"]
    assert filed[0]["complainant_did"] == DIDS["jwt-x"], "complainant_did names another developer's agent"
    assert world.teg["status"] == "WITHDRAWN" and len(world.dispute["evidence"]) == 1


def test_a_dispute_filed_in_the_named_agents_name_is_a_finding(monkeypatch):
    out = _run(_World(lie="complainant_named"), monkeypatch)
    row = out["theprotocol_submitDispute"]
    assert row.get("healthy") is False and "not the calling agent" in row.get("fail_reason", ""), row


LIES = [(f"{k}_{how}", t, said) for k, t in (("evidence", P.EVIDENCE), ("withdraw", P.TEG_WITHDRAW))
        for how, said in (("by_other", "expected"), ("refused_but_done", "BUG-FIND"), ("for_state", "not one of"),
                          ("other_words", "does not say"), ("said_yes", "expected"))]


@pytest.mark.parametrize("lie, tool, said", LIES, ids=[x[0] for x in LIES])
def test_each_way_of_being_wrong_at_a_dispute_door_turns_its_own_row_red(lie, tool, said, monkeypatch):
    world = _World(lie=lie)
    out = _run(world, monkeypatch)
    row = _who(out, tool)
    assert row.get("healthy") is False and said in str(row.get("fail_reason")), (lie, row)
    if tool == P.TEG_WITHDRAW and lie.endswith(("by_other", "refused_but_done", "said_yes")):
        assert "not reached" in str(out[P.TEG_WITHDRAW].get("skip_reason")), out[P.TEG_WITHDRAW]
    for t in P.DISPUTE_WHO:
        assert _who(out, t), (lie, t)
    assert world.teg["status"] != "OPEN", "nothing the run filed stays open"


def test_evidence_that_cannot_be_read_after_leaves_the_row_unmeasured_not_green(monkeypatch):
    out = _run(_World(lie="evidence_unread"), monkeypatch)
    row = _who(out, P.EVIDENCE)
    assert row.get("healthy") is not True and "could not be read" in str(row.get("skip_reason")), row


def test_without_a_second_developer_the_rows_stand_with_the_reason(monkeypatch):
    world = _World(second=False)
    out = _run(world, monkeypatch)
    for tool in P.DISPUTE_WHO:
        assert "no invite here" in str(_who(out, tool).get("skip_reason")), (tool, _who(out, tool))
    assert out[P.TEG_WITHDRAW].get("healthy") is True, "the claimant's own withdrawal is judged as before"
    filed = [a for t, a, _j in world.calls if t == "theprotocol_submitDispute"]
    assert filed[0]["complainant_did"] == DIDS["jwt-sentinel"], "without that agent the sentinel is named"
