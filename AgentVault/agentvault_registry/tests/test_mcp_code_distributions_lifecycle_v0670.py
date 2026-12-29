"""V0670 70-T3 (Guild gwo_a3a64b6dd51a6e541e2bc089): the four tools of an organization's release line earn their rows
(earned_agent_public.lifecycle_earned_code_distributions).

getCodeDistribution, listOrganizationCodeDistributions, proposeCodeDistributionChange and voteCodeDistributionChange passed only on a refusal in V0669's whole flow
(no explicit reason on the first three's rows). Where the target states "sandbox", governs code and has the line switch on, a throwaway owner founds an organization,
creates a line of the run's own, the two reads read it back, an agent of the owner's proposes a change into it and the run withdraws it; the vote needs a change in an
open ballot (a record only the host checker signs): NOT MEASURED with that said, the refusal on the run's own change kept beside it. No route removes a line, so the run
pauses it and deletes the organization. A fake registry keeps the rules; a control makes each false. RED before: the lifecycle did not exist.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from agentvault_registry.api_tests.categories.flow_mcp_lifecycle import test_flow_mcp_lifecycle as F
from agentvault_registry.api_tests.contracts import earned_agent_public as E
from agentvault_registry.api_tests.contracts import earned_fixtures as ef

GET, LIST = "theprotocol_getCodeDistribution", "theprotocol_listOrganizationCodeDistributions"
PROPOSE, VOTE = "theprotocol_proposeCodeDistributionChange", "theprotocol_voteCodeDistributionChange"
TOOLS = [GET, LIST, PROPOSE, VOTE]
CLOSED = "code_distributions: the run's line is paused and its change withdrawn"


def _answer(payload):
    return {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": json.dumps(payload)}]}}


class _World:
    def __init__(self, *, env="sandbox", governs=True, switch=True, propose_refused=False, get_names_other=False, list_omits=False, change_state="proposed",
                 withdraw_leaves_it=False, pause_refused=False, change_in_other_line=False):
        self.change_in_other_line = change_in_other_line
        self.env, self.governs, self.switch, self.propose_refused = env, governs, switch, propose_refused
        self.get_names_other, self.list_omits, self.change_state = get_names_other, list_omits, change_state
        self.withdraw_leaves_it, self.pause_refused = withdraw_leaves_it, pause_refused
        self.line, self.org, self.change, self.calls, self.paused, self.org_deleted = None, "org-1", None, [], False, False

    async def rpc(self, tool, args, jwt="", timeout=20):
        self.calls.append((tool, dict(args)))
        if tool == "theprotocol_getPublicRegistryConfig":
            return True, _answer({} if self.env is None else {"environment": self.env}), "200"
        if tool == "theprotocol_getCodeChangeAuthority":
            return True, _answer({"self": self.governs, "sentence": "Code changes are governed on EU"}), "200"
        if tool == "theprotocol_createOrganization":
            return True, _answer({"id": self.org}), "201"
        if tool == "theprotocol_assignAgentToOrg":
            return True, _answer({"ok": True}), "200"
        if tool == "theprotocol_deleteOrganization":
            self.org_deleted = True
            return True, _answer({"ok": True}), "200"
        if tool == GET:
            if args["slug"] != self.line:
                return False, _answer({"error": "HTTP 404: no code distribution with that name"}), "404"
            return True, _answer({"slug": "someone-else" if self.get_names_other else self.line, "state": "active", "organization_id": self.org}), "200"
        if tool == LIST:
            items = [] if self.list_omits else [{"slug": self.line}]
            return True, _answer({"items": items}), "200"
        if tool == PROPOSE:
            if self.propose_refused:
                return False, _answer({"error": "HTTP 403: a repository account on the governing registry"}), "403"
            # the route answers the line as an object (live, sbx-alpha V0669): {"slug": ..., "release_name": ..., "state": "active", ...}
            self.change = {"id": "cc_1", "state": self.change_state, "commit": args.get("commit"),
                           "code_distribution": {"slug": "other-line" if self.change_in_other_line else args["code_distribution"]}}
            return True, _answer(dict(self.change)), "200"
        if tool == VOTE:
            return False, _answer({"error": "HTTP 409: a vote needs a change in an open ballot"}), "409"
        if tool == "theprotocol_withdrawCodeChange":
            if not self.withdraw_leaves_it:
                self.change["state"] = "withdrawn"
            return True, _answer({"id": "cc_1", "state": "withdrawn" if not self.withdraw_leaves_it else "proposed"}), "200"
        if tool == "theprotocol_getCodeChange":
            return True, _answer(dict(self.change)), "200"
        raise AssertionError(f"unexpected tool {tool}")

    async def rest(self, bag, parse, method, endpoint, body=None, **kw):
        self.calls.append((method, endpoint))
        if method == "POST" and endpoint == "/api/v1/code-distributions":
            if not self.switch:
                return 404, {"detail": "Not Found"}
            assert body["slug"].startswith("mcp-tester-") and body["organization_id"] == self.org and body["base_release"].startswith("V")
            self.line = body["slug"]
            return 201, {"slug": self.line}
        if endpoint == f"/api/v1/admin/code-distributions/{self.line}/pause":
            if self.pause_refused:
                return 403, {"detail": "admin only"}
            self.paused = True
            return 200, {"ok": True}
        raise AssertionError(f"unexpected call {method} {endpoint}")


def _run(monkeypatch, world):
    closed = []

    class _Throwaways:
        def __init__(self, *a, **k):
            pass

        async def developer(self, role, verify=True):
            return {"access_token": f"dev-{role}", "developer_id": 9}

        async def agent(self, dev, label=""):
            return {"did": "did:proposer", "agent_jwt": "jwt-proposer", "owner_jwt": dev.get("access_token")}

        async def close(self):
            closed.append(True)

    monkeypatch.setattr(ef, "Throwaways", _Throwaways)
    monkeypatch.setattr(E, "_rest", world.rest)
    bag = SimpleNamespace(developer_jwt="admin-dev", developer_id="1", rpc_admin=None, flow_values={})
    outcomes = {}
    asyncio.run(E.lifecycle_earned_code_distributions(world.rpc, F._parse_rpc_result, bag, outcomes))
    return outcomes, closed


def _healthy(o, t):
    return o[t]["healthy"] is True and not o[t].get("skip_reason")


def _failed(o, t):
    return o[t]["healthy"] is False and not o[t].get("skip_reason")


def test_the_two_reads_and_the_proposal_are_healthy_the_vote_says_why_it_is_not_and_the_line_ends_paused(monkeypatch):
    w = _World()
    out, closed = _run(monkeypatch, w)
    for t in (GET, LIST, PROPOSE):
        assert _healthy(out, t), (t, out.get(t))
    assert str(out[VOTE]["skip_reason"]).startswith("NOT MEASURED") and "checker" in out[VOTE]["skip_reason"] and out[VOTE]["healthy"] is False
    assert out[CLOSED]["healthy"] is True
    assert w.paused and w.org_deleted and w.change["state"] == "withdrawn" and closed == [True]
    refusal = [k for k in out if k.startswith("refusal: ") and "voteCodeDistributionChange" in k]
    assert refusal and out[refusal[0]]["healthy"] is True, "the vote's refusal is kept beside its NOT MEASURED row, under its own name"


@pytest.mark.parametrize("kw,tool,word", [({"get_names_other": True}, GET, "not the line"), ({"list_omits": True}, LIST, "do not list"),
                                          ({"change_state": "accepted"}, PROPOSE, "not proposed")])
def test_CONTROL_a_wrong_answer_is_a_bug_find_on_its_own_row(monkeypatch, kw, tool, word):
    out, _ = _run(monkeypatch, _World(**kw))
    assert _failed(out, tool) and "BUG-FIND" in str(out[tool]["fail_reason"]) and word in str(out[tool]["fail_reason"])


def test_CONTROL_a_change_in_another_line_is_a_bug_find_and_the_line_object_the_route_answers_is_read_by_its_slug(monkeypatch):
    out, _ = _run(monkeypatch, _World(change_in_other_line=True))
    assert _failed(out, PROPOSE) and "not in the line" in str(out[PROPOSE]["fail_reason"])


def test_a_proposal_the_target_refuses_for_a_reason_of_its_own_is_not_measured_with_its_sentence_and_the_line_still_ends_paused(monkeypatch):
    w = _World(propose_refused=True)
    out, _ = _run(monkeypatch, w)
    assert str(out[PROPOSE]["skip_reason"]).startswith("NOT MEASURED") and "repository account" in out[PROPOSE]["skip_reason"]
    assert _healthy(out, GET) and _healthy(out, LIST) and out[CLOSED]["healthy"] is True and w.paused


def test_CONTROL_a_change_that_cannot_be_withdrawn_or_a_line_that_cannot_be_paused_fails_the_closing_row(monkeypatch):
    out, _ = _run(monkeypatch, _World(withdraw_leaves_it=True))
    assert out[CLOSED]["healthy"] is False and "cc_1" in str(out[CLOSED]["fail_reason"])
    out, _ = _run(monkeypatch, _World(pause_refused=True))
    assert out[CLOSED]["healthy"] is False and "not paused" in str(out[CLOSED]["fail_reason"])


@pytest.mark.parametrize("kw,word", [({"env": "production"}, "sandbox"), ({"env": None}, "sandbox"), ({"governs": False}, "governed on EU"),
                                     ({"switch": False}, "CODE_DISTRIBUTIONS_ENABLED")])
def test_where_it_must_not_run_it_makes_nothing_and_says_why(monkeypatch, kw, word):
    w = _World(**kw)
    out, _ = _run(monkeypatch, w)
    for t in TOOLS:
        assert str(out[t]["skip_reason"]).startswith("NOT MEASURED") and word in out[t]["skip_reason"], (t, out[t])
    assert w.change is None


def test_the_lifecycle_is_registered_and_its_row_prefix_is_kept_by_the_sweep():
    assert "earned_code_distributions" in {lc["name"] for lc in E.LIFECYCLES}
    kept = dict(F.kept_lifecycle_rows({CLOSED: {"healthy": True, "status_code": 200}}, set(), set(), lambda _n: False))
    assert CLOSED in kept
