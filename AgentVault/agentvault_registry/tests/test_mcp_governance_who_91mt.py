"""91-MT: who may not vote on or tally the run's proposal (earned_agent_public.lifecycle_earned_tally).

An agent of a second developer of the run's own votes on the sentinel's five-second proposal (routers/governance: 403
"Only agents with locked units can vote"; where votes count by membership, 403 not_a_member for a developer who is no
member) and tallies it once its window has closed (403 "Only the proposal creator can trigger the tally"). After each the
proposal reads as before: no vote of that agent's, the same status. Where a fresh developer is a member already, it may
vote, and the vote row says that nobody without the right asked.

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

DIDS = {"jwt-s": "did:theprotocol:s", "jwt-x": "did:theprotocol:x"}
OTHER_DEV = "dev-other"
NEAR_MISS = {"vote": "Voting period for proposal 77 has ended", "tally": "Proposal 77 is still open for voting"}


def _answer(payload):
    return {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": json.dumps(payload)}]}}


class _World:
    def __init__(self, lie="", mode="lock", member=False, second=True, grant="ok"):
        self.lie, self.mode, self.member, self.second, self.grant, self.roles = lie, mode, member, second, grant, []
        self.status, self.votes, self.calls = "VOTING", [], []

    def _how(self, kind):
        return self.lie[len(kind) + 1:] if self.lie.startswith(kind + "_") else ""

    async def door(self, kind, act):
        how = self._how(kind)
        if how == "by_other":
            return act()
        if how == "said_yes":
            return True, _answer({"status": "ok"}), "200"
        if how == "refused_but_done":
            act()
        if kind == "vote" and self.mode == "member":
            status, body = 403, {"error": "not_a_member", "message": "Only members vote here."}
        else:
            status, body = 403, {"detail": P.NO_LOCKED_UNITS if kind == "vote" else P.NOT_THE_CREATOR}
        if how == "for_state":
            status = 409
        if how == "other_words":
            body = {"detail": NEAR_MISS[kind]}
        return False, _answer({"error": f"Error: HTTP {status}: {json.dumps(body)}"}), str(status)

    async def rpc_admin(self, tool, args, jwt="", timeout=20):
        who, path = args.get("developer_jwt") or jwt, args["endpoint"]
        if args["method"] == "POST" and path == "/api/v1/governance/proposals":
            assert who == "jwt-s"
            st, body = 201, {"id": 77}
        elif args["method"] == "POST" and path == f"/api/v1/agents/{DIDS['jwt-x']}/authz/roles":
            assert who == OTHER_DEV, "that agent's own developer gives the role"
            if self.grant == "refused":
                st, body = 403, {"detail": "no"}
            else:
                self.roles.append(args["body"]["role"])
                st, body = 201, {"role": args["body"]["role"]}
        elif path == "/api/v1/membership/me":
            assert who == OTHER_DEV, "that developer reads its own membership"
            st, body = (503, {"detail": "down"}) if self.lie == "membership_unread" else (200, {"is_member": self.member})
        else:
            st, body = 503, {"detail": f"{path} not in this test"}
        return True, _answer({"status_code": st, "response": body}), "200"

    async def rpc(self, tool, args, jwt="", timeout=20):
        self.calls.append((tool, dict(args), jwt))
        ok = lambda body, code="200": (True, _answer(body), code)
        me = DIDS.get(args.get("agent_jwt", ""))
        if args.get("agent_jwt") == "jwt-x":
            assert jwt == OTHER_DEV, (tool, jwt)
        if tool == "theprotocol_whatMayIDo":
            may = "governor" in self.roles and self.grant != "never_shown"
            return ok({"effective_permissions": ["units.hold"] + (["gov.vote"] if may else [])})
        if args.get("agent_jwt") == "jwt-x" and tool in (P.VOTE, P.TALLY) and "governor" not in self.roles:
            return False, _answer({"error": "Error: HTTP 403: Agent lacks required permission: gov.vote"}), "403"
        if tool == "theprotocol_getPublicRegistryConfig":
            return ok({"governance_weight_mode": self.mode})
        if tool == P.VOTE:
            def vote():
                self.votes.append({"voter_did": me, "vote": args["vote_in_favor"]})
                return ok({"proposal_id": 77, "voter_did": me})
            return vote() if me == DIDS["jwt-s"] else await self.door("vote", vote)
        if tool == "theprotocol_getProposalVotes":
            return ok({"votes": [dict(v) for v in self.votes], "total": len(self.votes)})
        if tool == "theprotocol_getProposalDetail":
            return ok({"id": 77, "status": self.status})
        if tool == P.TALLY:
            def tally():
                if self.status != "VOTING":
                    return False, _answer({"error": "Error: HTTP 409: already tallied"}), "409"
                self.status = "PASSED"
                return ok({"proposal_id": 77, "status": "PASSED"})
            return tally() if me == DIDS["jwt-s"] else await self.door("tally", tally)
        return False, _answer({"error": f"Error: HTTP 400: {tool} not in this test"}), "400"


class _NoWait:
    def __getattr__(self, name):
        return getattr(asyncio, name)

    @staticmethod
    async def sleep(*_a, **_k):
        return None


def _run(world, monkeypatch):
    class _Throwaways:
        def __init__(self, *a, **k):
            pass

        async def developer(self, role, verify=True):
            return {"access_token": OTHER_DEV, "developer_id": 9} if world.second else {"why": "no invite here"}

        async def agent(self, dev, label=""):
            return {"why": dev["why"]} if dev.get("why") else {"did": DIDS["jwt-x"], "agent_jwt": "jwt-x"}

        async def close(self):
            return None

    monkeypatch.setattr(ef, "Throwaways", _Throwaways)
    monkeypatch.setattr(P, "asyncio", _NoWait())
    bag = SimpleNamespace(sentinel_jwt="jwt-s", sentinel_did=DIDS["jwt-s"], developer_jwt="d", developer_id="1",
                          rpc_admin=world.rpc_admin, flow_values={})
    outcomes = {}
    asyncio.run(P.lifecycle_earned_tally(world.rpc, F._parse_rpc_result, bag, outcomes))
    return outcomes


def _who(out, tool):
    return out.get(ef.refusal_row(tool, P.GOV_BY_OTHER)) or {}


@pytest.mark.parametrize("mode", ["lock", "member"])
def test_no_vote_and_no_tally_by_another_developers_agent_and_the_sentinels_tally_is_judged(mode, monkeypatch):
    world = _World(mode=mode)
    out = _run(world, monkeypatch)
    for tool in (P.VOTE, P.TALLY):
        assert _who(out, tool).get("healthy") is True and not _who(out, tool).get("skip_reason"), (tool, _who(out, tool))
    assert out[P.TALLY].get("healthy") is True and not out[P.TALLY].get("skip_reason"), out[P.TALLY]
    assert [v["voter_did"] for v in world.votes] == [DIDS["jwt-s"]] and world.status == "PASSED"


def test_where_a_fresh_developer_is_a_member_its_vote_is_not_asked_and_the_row_says_why(monkeypatch):
    world = _World(mode="member", member=True)
    out = _run(world, monkeypatch)
    assert "a member already" in str(_who(out, P.VOTE).get("skip_reason")), _who(out, P.VOTE)
    assert not [c for c in world.calls if c[0] == P.VOTE and c[1].get("agent_jwt") == "jwt-x"]
    assert _who(out, P.TALLY).get("healthy") is True


def test_a_membership_that_cannot_be_read_leaves_the_vote_unasked_with_the_reason(monkeypatch):
    out = _run(_World(mode="member", lie="membership_unread"), monkeypatch)
    assert "could not be read (HTTP 503)" in str(_who(out, P.VOTE).get("skip_reason")), _who(out, P.VOTE)


LIES = [(f"{k}_{how}", t, said, mode) for k, t in (("vote", P.VOTE), ("tally", P.TALLY)) for mode in ("lock", "member")
        for how, said in (("by_other", "expected"), ("refused_but_done", "BUG-FIND"), ("for_state", "not one of"),
                          ("other_words", "does not say"), ("said_yes", "expected"))]


@pytest.mark.parametrize("lie, tool, said, mode", LIES, ids=[f"{x[0]}-{x[3]}" for x in LIES])
def test_each_way_of_being_wrong_at_a_governance_door_turns_its_own_row_red(lie, tool, said, mode, monkeypatch):
    world = _World(lie=lie, mode=mode)
    out = _run(world, monkeypatch)
    row = _who(out, tool)
    assert row.get("healthy") is False and said in str(row.get("fail_reason")), (lie, mode, row)
    if tool == P.TALLY and lie.endswith(("by_other", "refused_but_done", "said_yes")):
        assert "not reached" in str(out[P.TALLY].get("skip_reason")), out[P.TALLY]
    assert world.status != "VOTING", "the proposal is tallied whatever the door did"


def test_without_a_second_developer_the_rows_stand_with_the_reason(monkeypatch):
    out = _run(_World(second=False), monkeypatch)
    for tool in (P.VOTE, P.TALLY):
        assert "no invite here" in str(_who(out, tool).get("skip_reason")), (tool, _who(out, tool))
    assert out[P.TALLY].get("healthy") is True


@pytest.mark.parametrize("grant, words", [("refused", "could not be given"), ("never_shown", "does not hold gov.vote")])
def test_an_agent_that_could_not_be_given_gov_vote_leaves_both_rows_unmeasured(grant, words, monkeypatch):
    out = _run(_World(grant=grant), monkeypatch)
    for tool in (P.VOTE, P.TALLY):
        assert words in str(_who(out, tool).get("skip_reason")), _who(out, tool)
