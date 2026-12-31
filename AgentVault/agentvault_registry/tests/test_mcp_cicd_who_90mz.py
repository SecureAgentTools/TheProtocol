"""90-MZ: who may not, at the CI/CD writes of the run's own agent (earned_ad_devtools._cicd).

A second developer of the run's own, no member of the agent's organization, asks deleteVersion, triggerDeployment,
appendDeploymentLogs and updateDeploymentStatus on the owner's agent, each right before the owner's own call. The door
(services/agent_cicd_service._get_agent_with_permission) answers 403 "Pipeline operations on this agent require ownership,
...". Each refusal row passes only on 401/403 with those words, and only if the owner's thing reads as it was right after.
The stand-in keeps versions and deployments per agent. Honest, every row holds; each way of being wrong turns its own row
red; without a second developer the four rows are not measured and the owner's calls run as setups.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from agentvault_registry.api_tests.categories.flow_mcp_lifecycle import test_flow_mcp_lifecycle as F
from agentvault_registry.api_tests.contracts import earned_ad_devtools as D
from agentvault_registry.api_tests.contracts.earned_fixtures import BY_ANOTHER, refusal_row

OWNER, OTHER = "owner-jwt", "other-jwt"
DOOR = "Pipeline operations on this agent require ownership, or a member role or above in its organization"
TOOLS = ("theprotocol_deleteVersion", "theprotocol_triggerDeployment", "theprotocol_appendDeploymentLogs",
         "theprotocol_updateDeploymentStatus", "theprotocol_purchasePipelineTemplate")


def _answer(payload):
    return {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": json.dumps(payload)}]}}


def _error(text):
    return {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": "Error: " + text}],
                                                    "isError": True}}


class Stand:
    """The CI/CD routes as V0690 writes them, for one agent; `lie` names one way of being wrong."""

    def __init__(self, lie=""):
        self.lie, self.versions, self.current, self.deps, self.calls = lie, [], None, {}, []
        self.template = {"id": "tpl-1", "name": "Official noop", "price_teg": 0, "author_did": None, "downloads": 7}

    def _gate(self, tool, jwt, do):
        """The ownership gate ahead of every write; None when the caller passes it."""
        if jwt == OWNER:
            return None
        kind = tool.removeprefix("theprotocol_")
        if self.lie == f"{kind}_by_other":
            return None
        if self.lie == f"{kind}_refused_but_done":
            do()
        if self.lie == f"{kind}_for_state":
            return False, _error(f"HTTP 409: {DOOR}"), "409"
        if self.lie == f"{kind}_other_words":
            return False, _error("HTTP 403: Insufficient permissions"), "403"
        return False, _error(f"HTTP 403: {DOOR}"), "403"

    async def rpc(self, tool, args, jwt="", timeout=20):
        self.calls.append((tool, dict(args), jwt))
        if tool == "theprotocol_createVersion":
            vid = f"v{len(self.versions)}"
            self.versions.append(vid)
            return True, _answer({"version_id": vid}), "201"
        if tool == "theprotocol_activateVersion":
            self.current = args["version_id"]
            return True, _answer({"ok": True}), "200"
        if tool == "theprotocol_getMyCicdVersions":
            return True, _answer({"versions": [{"id": v} for v in self.versions]}), "200"
        if tool == "theprotocol_deleteVersion":
            def drop():
                if args["version_id"] in self.versions:
                    self.versions.remove(args["version_id"])
            refused = self._gate(tool, jwt, drop)
            if refused:
                return refused
            if args["version_id"] == self.current:
                return False, _error("HTTP 409: Cannot delete the current version; activate another version first."), "409"
            drop()
            return True, _answer({"deleted": True}), "200"
        if tool == "theprotocol_triggerDeployment":
            def make():
                dep = f"dep{len(self.deps)}"
                self.deps[dep] = {"id": dep, "environment": args["environment"], "logs": "", "status": "success",
                                  "error_message": None}
                return dep
            refused = self._gate(tool, jwt, make)
            if refused:
                return refused
            return True, _answer({"deployment_id": make()}), "201"
        if tool == "theprotocol_getMyCicdDeployments":
            return True, _answer({"deployments": list(self.deps.values()), "total": len(self.deps)}), "200"
        if tool == "theprotocol_getDeployment":
            return True, _answer(dict(self.deps[args["deployment_id"]])), "200"
        if tool == "theprotocol_appendDeploymentLogs":
            dep = self.deps[args["deployment_id"]]
            refused = self._gate(tool, jwt, lambda: dep.update(logs=dep["logs"] + args["logs"]))
            if refused:
                return refused
            dep["logs"] += args["logs"]
            return True, _answer({"ok": True}), "200"
        if tool == "theprotocol_updateDeploymentStatus":
            dep = self.deps[args["deployment_id"]]
            refused = self._gate(tool, jwt, lambda: dep.update(status=args["status"], error_message=args["error_message"]))
            if refused:
                return refused
            dep.update(status=args["status"], error_message=args["error_message"])
            return True, _answer({"ok": True}), "200"
        if tool == "theprotocol_getPipelineTemplates":
            return True, _answer({"templates": [dict(self.template)]}), "200"
        if tool == "theprotocol_purchasePipelineTemplate":
            def count():
                self.template["downloads"] += 1
            refused = self._gate(tool, jwt, count)
            if refused:
                return refused
            count()
            return True, _answer({"template_config": {"stages": []}}), "200"
        if tool == "theprotocol_downloadPipelineTemplate":
            return True, _answer({"name": self.template["name"]}), "200"
        raise AssertionError(tool)


def _run(stand, other=True):
    outcomes = {}
    asyncio.run(D._cicd(stand.rpc, F._parse_rpc_result, SimpleNamespace(flow_values={}), outcomes,
                        {"access_token": OWNER}, {"did": "did:theprotocol:cicd-agent"},
                        {"access_token": OTHER} if other else None))
    return outcomes


def _refusal(outcomes, tool):
    return outcomes[refusal_row(tool, BY_ANOTHER)]


def test_honest_every_who_row_and_every_owners_row_holds():
    stand = Stand()
    outcomes = _run(stand)
    for tool in TOOLS:
        row = _refusal(outcomes, tool)
        assert row["healthy"] is True and not row.get("skip_reason"), (tool, row)
        assert outcomes[tool]["healthy"] is True and not outcomes[tool].get("skip_reason"), (tool, outcomes[tool])
    asked = [t for t, _a, j in stand.calls if j == OTHER]
    assert asked == list(TOOLS), asked                 # the other developer asks each tool once, nothing else


def test_the_other_developer_asks_right_before_the_owner():
    stand = Stand()
    _run(stand)
    for tool in TOOLS:
        i = next(n for n, (t, _a, j) in enumerate(stand.calls) if t == tool and j == OTHER)
        later = [(t, j) for t, _a, j in stand.calls[i + 1:] if t == tool]
        assert later and later[0] == (tool, OWNER), (tool, later)


LIES = [(f"{tool.removeprefix('theprotocol_')}_{how}", tool, said)
        for tool in TOOLS
        for how, said in (("by_other", "expected"), ("refused_but_done", "BUG-FIND"),
                          ("for_state", "not one of [401, 403]"), ("other_words", "does not say"))]


@pytest.mark.parametrize("lie, tool, said", LIES, ids=[x[0] for x in LIES])
def test_each_way_of_being_wrong_turns_its_own_row_red(lie, tool, said):
    outcomes = _run(Stand(lie))
    row = _refusal(outcomes, tool)
    assert row["healthy"] is False and said in str(row.get("fail_reason")), (lie, row)
    others = [t for t in TOOLS if t != tool and not _refusal(outcomes, t)["healthy"]]
    assert others == [], (lie, others)


@pytest.mark.parametrize("tool", TOOLS)
@pytest.mark.parametrize("how", ["by_other", "refused_but_done"])
def test_a_door_that_lets_the_other_one_through_leaves_the_owners_row_not_reached(tool, how):
    outcomes = _run(Stand(f"{tool.removeprefix('theprotocol_')}_{how}"))
    assert "not reached" in str(outcomes[tool].get("skip_reason")), outcomes[tool]


@pytest.mark.parametrize("tool", TOOLS)
@pytest.mark.parametrize("how", ["for_state", "other_words"])
def test_a_refusal_for_another_reason_still_judges_the_owners_own_call(tool, how):
    outcomes = _run(Stand(f"{tool.removeprefix('theprotocol_')}_{how}"))
    assert outcomes[tool]["healthy"] is True, outcomes[tool]


def test_without_a_second_developer_the_who_rows_are_not_measured_and_the_owners_calls_still_run():
    stand = Stand()
    outcomes = _run(stand, other=False)
    for tool in TOOLS:
        row = _refusal(outcomes, tool)
        assert row["healthy"] is False and "no second developer" in str(row.get("skip_reason")), (tool, row)
        assert outcomes[tool]["healthy"] is True, (tool, outcomes[tool])         # the owner's own rows stay measured
    assert not [t for t, _a, j in stand.calls if j == OTHER]
    assert [t for t, _a, j in stand.calls if t == "theprotocol_updateDeploymentStatus"] == [
        "theprotocol_updateDeploymentStatus"]


def test_a_refusal_whose_thing_cannot_be_read_after_is_not_measured():
    stand = Stand()
    real = stand.rpc

    async def rpc(tool, args, jwt="", timeout=20):
        if tool == "theprotocol_getMyCicdDeployments":
            return False, _error("HTTP 503: down"), "503"
        return await real(tool, args, jwt, timeout)
    stand.rpc = rpc
    outcomes = _run(stand)
    row = _refusal(outcomes, "theprotocol_triggerDeployment")
    assert "could not be read right after" in str(row.get("skip_reason")), row


def test_a_call_that_went_through_while_the_read_is_down_leaves_the_owners_row_not_reached():
    stand = Stand("triggerDeployment_by_other")
    real = stand.rpc

    async def rpc(tool, args, jwt="", timeout=20):
        if tool == "theprotocol_getMyCicdDeployments":
            return False, _error("HTTP 503: down"), "503"
        return await real(tool, args, jwt, timeout)
    stand.rpc = rpc
    outcomes = _run(stand)
    assert _refusal(outcomes, "theprotocol_triggerDeployment")["healthy"] is False
    assert "not reached" in str(outcomes["theprotocol_triggerDeployment"].get("skip_reason"))


# ── resetAgentCredentialsOnboard (earned_ad_devtools._dev_agents) ───────────────────────────────────────────────────────

RESET = "theprotocol_resetAgentCredentialsOnboard"
NOT_CREATOR = "You do not own this agent. Only the creator can reset credentials."
WRONG_PASSWORD = "Invalid password. Credential reset requires your current account password."


class Creds:
    """The reset route as written (routers/onboarding.reset_agent_credentials): the caller's password first, then the
    creator; the token route takes the agent's current pair only. Every other tool of the part is not here."""

    def __init__(self, lie=""):
        self.lie, self.pair, self.n, self.calls = lie, ("cid-0", "sec-0"), 0, []

    def _new_pair(self):
        self.n += 1
        self.pair = (f"cid-{self.n}", f"sec-{self.n}")
        return {"client_id": self.pair[0], "client_secret": self.pair[1]}

    async def rpc(self, tool, args, jwt="", timeout=20):
        self.calls.append((tool, dict(args), jwt))
        if tool == "theprotocol_getAgentToken":
            if (args["client_id"], args["client_secret"]) == self.pair:
                return True, _answer({"access_token": "agent-jwt"}), "200"
            return False, _error("HTTP 401: invalid client"), "401"
        if tool != RESET:
            return False, _error("HTTP 503: not part of this stand-in"), "503"
        password = {OWNER: "owner-pw", OTHER: "other-pw"}[jwt]
        if args["password"] != password:
            return False, _error(f"HTTP 403: {WRONG_PASSWORD}"), "403"
        if jwt == OTHER and self.lie != "reset_by_other":
            if self.lie == "reset_refused_but_done":
                self._new_pair()
            if self.lie == "reset_for_state":
                return False, _error(f"HTTP 409: {NOT_CREATOR}"), "409"
            if self.lie == "reset_other_words":
                return False, _error(f"HTTP 403: {WRONG_PASSWORD}"), "403"
            return False, _error(f"HTTP 403: {NOT_CREATOR}"), "403"
        return True, _answer(self._new_pair()), "200"


def _reset_run(creds, other=True):
    outcomes = {}
    asyncio.run(D._dev_agents(creds.rpc, F._parse_rpc_result, SimpleNamespace(flow_values={}), outcomes,
                              {"access_token": OWNER, "password": "owner-pw"},
                              {"did": "did:theprotocol:a1", "agent_jwt": "a1-jwt"},
                              {"did": "did:theprotocol:a2", "client_id": "cid-0", "client_secret": "sec-0"},
                              {"access_token": OTHER, "password": "other-pw"} if other else None))
    return outcomes


def test_honest_the_other_developer_with_its_own_password_is_refused_as_not_the_creator():
    creds = Creds()
    outcomes = _reset_run(creds)
    row = _refusal(outcomes, RESET)
    assert row["healthy"] is True and not row.get("skip_reason"), row
    assert outcomes[RESET]["healthy"] is True, outcomes[RESET]
    theirs = [a for t, a, j in creds.calls if t == RESET and j == OTHER]
    assert theirs == [{"agent_did": "did:theprotocol:a2", "password": "other-pw"}], theirs


@pytest.mark.parametrize("lie, said", [("reset_by_other", "expected"), ("reset_refused_but_done", "BUG-FIND"),
                                       ("reset_for_state", "not one of [401, 403]"), ("reset_other_words", "does not say")])
def test_each_way_of_being_wrong_at_the_reset_turns_its_row_red(lie, said):
    outcomes = _reset_run(Creds(lie))
    row = _refusal(outcomes, RESET)
    assert row["healthy"] is False and said in str(row.get("fail_reason")), (lie, row)


def test_without_a_second_developer_the_reset_row_is_not_measured_and_the_owners_reset_still_runs():
    creds = Creds()
    outcomes = _reset_run(creds, other=False)
    assert "no second developer" in str(_refusal(outcomes, RESET).get("skip_reason"))
    assert [j for t, _a, j in creds.calls if t == RESET] == [OWNER, OWNER]      # the wrong password, then the reset


# ── updatePipeline and deletePipeline (mcp_lifecycles._pipeline_crud, on the runner's sentinel) ─────────────────────────

PIPE_TOOLS = ("theprotocol_updatePipeline", "theprotocol_deletePipeline")
RELAY = "theprotocol_relayAction"


class Pipes:
    """The pipeline and version routes for the sentinel, behind the same CI/CD gate; `lie` as in Stand. 90-MV: active_only
    lists as the route does (GET /agents/{did}/pipelines: active pipelines only, include_inactive is not offered)."""

    def __init__(self, lie="", active_only=False):
        self.lie, self.pipes, self.calls, self.active_only = lie, {}, [], active_only

    _gate = Stand._gate

    async def rpc(self, tool, args, jwt="", timeout=20):
        self.calls.append((tool, dict(args), jwt))
        if tool == "theprotocol_createPipeline":
            self.pipes["pl-1"] = {"id": "pl-1", "is_active": True}
            return True, _answer({"pipeline_id": "pl-1"}), "201"
        if tool == "theprotocol_getMyCicdPipelines":
            shown = [dict(p) for p in self.pipes.values() if p["is_active"] or not self.active_only]
            return True, _answer({"pipelines": shown}), "200"
        if tool == "theprotocol_updatePipeline":
            pipe = self.pipes.get(args["pipeline_id"])
            refused = self._gate(tool, jwt, lambda: pipe and pipe.update(is_active=args["is_active"]))
            if refused:
                return refused
            if pipe is None:                                # 90-MV: another developer's delete went through first
                return False, _error("HTTP 404: Pipeline not found"), "404"
            pipe["is_active"] = args["is_active"]
            return True, _answer({"ok": True}), "200"
        if tool == "theprotocol_deletePipeline":
            refused = self._gate(tool, jwt, lambda: self.pipes.pop(args["pipeline_id"], None))
            if refused:
                return refused
            self.pipes.pop(args["pipeline_id"], None)
            return True, _answer({"deleted": True}), "200"
        if tool == "theprotocol_relayAction":
            refused = self._gate(tool, jwt, lambda: None)
            if refused:
                return refused
            return False, _error("HTTP 404: No relay configured for this agent"), "404"    # the sentinel runs no relay
        if tool == "theprotocol_createVersion":
            return True, _answer({"version_id": "v-1"}), "201"
        if tool in ("theprotocol_activateVersion", "theprotocol_rollbackVersion"):
            return True, _answer({"ok": True}), "200"
        if tool == "theprotocol_deleteVersion":
            return False, _error("HTTP 409: Cannot delete the current version; activate another version first."), "409"
        raise AssertionError(tool)


def _pipe_run(pipes, other=True):
    from agentvault_registry.api_tests.contracts import mcp_lifecycles as M
    outcomes = {}
    bag = SimpleNamespace(developer_jwt=OWNER, sentinel_did="did:theprotocol:sentinel")
    asyncio.run(M._pipeline_crud(pipes.rpc, F._parse_rpc_result, bag, outcomes, {"access_token": OTHER} if other else None))
    return outcomes


def test_honest_the_other_developer_neither_flips_nor_deletes_the_runners_pipeline():
    pipes = Pipes()
    outcomes = _pipe_run(pipes)
    for tool in PIPE_TOOLS:
        row = _refusal(outcomes, tool)
        assert row["healthy"] is True and not row.get("skip_reason"), (tool, row)
        assert outcomes[tool]["healthy"] is True and not outcomes[tool].get("skip_reason"), (tool, outcomes[tool])
    # 90-MV: relayAction and deletePipeline while the pipeline is still on, updatePipeline right before the runner's switch-off
    assert [t for t, _a, j in pipes.calls if j == OTHER] == [RELAY, "theprotocol_deletePipeline", "theprotocol_updatePipeline"]
    assert _refusal(outcomes, RELAY)["healthy"] is True
    assert pipes.pipes == {}                                          # the runner's own delete still cleared it away


PIPE_LIES = [(f"{tool.removeprefix('theprotocol_')}_{how}", tool, said)
             for tool in PIPE_TOOLS
             for how, said in (("by_other", "expected"), ("refused_but_done", "BUG-FIND"),
                               ("for_state", "not one of [401, 403]"), ("other_words", "does not say"))]


def _red(row):
    return row.get("healthy") is False and not row.get("skip_reason")


@pytest.mark.parametrize("lie, tool, said", PIPE_LIES, ids=[x[0] for x in PIPE_LIES])
def test_each_way_of_being_wrong_at_a_pipeline_turns_its_own_row_red(lie, tool, said):
    outcomes = _pipe_run(Pipes(lie))
    row = _refusal(outcomes, tool)
    assert row["healthy"] is False and said in str(row.get("fail_reason")), (lie, row)
    assert [t for t in PIPE_TOOLS if t != tool and _red(_refusal(outcomes, t))] == [], lie
    if lie in ("deletePipeline_by_other", "deletePipeline_refused_but_done"):
        # 90-MV: the delete is asked before the switch-off; once it went through, the switch-off cannot be judged
        assert "could not be read right after" in str(_refusal(outcomes, "theprotocol_updatePipeline").get("skip_reason"))
    else:
        assert [t for t in PIPE_TOOLS if t != tool and not _refusal(outcomes, t)["healthy"]] == [], lie


def test_90mv_a_list_of_active_pipelines_only_leaves_the_delete_refusal_green():
    """90-MV: the route lists active pipelines only. Asked after the runner's switch-off, another developer's refused delete
    read the run's pipeline as gone and the row said "changed". Asked while it is on, every row holds."""
    pipes = Pipes(active_only=True)
    outcomes = _pipe_run(pipes)
    for tool in PIPE_TOOLS + (RELAY,):
        row = _refusal(outcomes, tool)
        assert row["healthy"] is True and not row.get("fail_reason") and not row.get("skip_reason"), (tool, row)
    for tool in PIPE_TOOLS:
        assert outcomes[tool]["healthy"] is True and not outcomes[tool].get("skip_reason"), (tool, outcomes[tool])
    assert pipes.pipes == {}                                          # the runner's own delete still cleared it away


@pytest.mark.parametrize("lie, said", [(lie, said) for lie, tool, said in PIPE_LIES if tool == "theprotocol_deletePipeline"])
def test_90mv_with_active_pipelines_only_each_wrong_delete_is_still_red(lie, said):
    outcomes = _pipe_run(Pipes(lie, active_only=True))
    row = _refusal(outcomes, "theprotocol_deletePipeline")
    assert row["healthy"] is False and said in str(row.get("fail_reason")), (lie, row)
    assert not _red(_refusal(outcomes, "theprotocol_updatePipeline")) and not _red(_refusal(outcomes, RELAY)), lie


def test_without_a_second_developer_the_pipeline_rows_are_not_measured_and_the_runners_steps_still_run():
    pipes = Pipes()
    outcomes = _pipe_run(pipes, other=False)
    for tool in PIPE_TOOLS:
        assert "no second developer" in str(_refusal(outcomes, tool).get("skip_reason")), tool
        assert outcomes[tool]["healthy"] is True, (tool, outcomes[tool])


# ── cloneAgent and deleteMyAgentByDev (mcp_lifecycles._clone_export_delete, on the runner's sentinel) ───────────────────

CLONE_TOOLS = ("theprotocol_cloneAgent", "theprotocol_deleteMyAgentByDev")
SENTINEL = "did:theprotocol:sentinel"
HIDES = {"theprotocol_cloneAgent": "Agent not found or access denied",
         "theprotocol_deleteMyAgentByDev": "Agent not found or not authorized"}


class Clones:
    """The clone and the developer's delete, both hiding another's agent as 404 with their own sentence."""

    def __init__(self, lie=""):
        self.lie, self.agents, self.calls, self.n = lie, {OWNER: [{"did": SENTINEL, "name": "Sentinel"}], OTHER: []}, [], 0

    def _clone(self, jwt, name):
        self.n += 1
        did = f"{SENTINEL}_clone_{self.n}"
        self.agents[jwt].append({"did": did, "name": name, "is_active": True})
        return did

    def _refuse(self, tool, jwt, do):
        if jwt == OWNER:
            return None
        kind = tool.removeprefix("theprotocol_")
        if self.lie == f"{kind}_by_other":
            return None
        if self.lie == f"{kind}_refused_but_done":
            do()
        if self.lie == f"{kind}_for_state":
            return False, _error(f"HTTP 409: {HIDES[tool]}"), "409"
        if self.lie == f"{kind}_other_words":
            return False, _error("HTTP 404: Agent not found"), "404"
        return False, _error(f"HTTP 404: {HIDES[tool]}"), "404"

    async def rpc(self, tool, args, jwt="", timeout=20):
        self.calls.append((tool, dict(args), jwt))
        if tool == "theprotocol_cloneAgent":
            refused = self._refuse(tool, jwt, lambda: self._clone(OTHER, args["new_name"]))
            if refused:
                return refused
            return True, _answer({"success": True, "agent_did": self._clone(jwt, args["new_name"])}), "200"
        if tool == "theprotocol_getMyAgents":
            return True, _answer({"agents": [dict(a) for a in self.agents[jwt]]}), "200"
        if tool == "theprotocol_deleteMyAgentByDev":
            def drop(owner):
                self.agents[owner] = [a for a in self.agents[owner] if a["did"] != args["agent_did"]]
            if not any(a["did"] == args["agent_did"] for a in self.agents[jwt]) and jwt == OTHER:
                refused = self._refuse(tool, jwt, lambda: drop(OWNER))
                if refused:
                    return refused
                drop(OWNER)
                return True, _answer({}), "204"
            drop(jwt)
            return True, _answer({}), "204"
        if tool == "theprotocol_exportAgentDev":
            return True, _answer({"agent": {"did": args["agent_did"]}}), "200"
        if tool == "theprotocol_discoverAgents":
            return True, _answer({"agents": [a for a in self.agents[OWNER] if a["name"] == args["query"]]}), "200"
        raise AssertionError(tool)


def _clone_run(clones, other=True):
    from agentvault_registry.api_tests.contracts import mcp_lifecycles as M
    outcomes = {}
    bag = SimpleNamespace(developer_jwt=OWNER, sentinel_did=SENTINEL)
    asyncio.run(M._clone_export_delete(clones.rpc, F._parse_rpc_result, bag, outcomes,
                                       {"access_token": OTHER} if other else None))
    return outcomes


def test_honest_the_other_developer_neither_clones_nor_deletes_and_the_runners_steps_hold():
    clones = Clones()
    outcomes = _clone_run(clones)
    for tool in CLONE_TOOLS:
        row = _refusal(outcomes, tool)
        assert row["healthy"] is True and not row.get("skip_reason"), (tool, row)
        assert outcomes[tool]["healthy"] is True and not outcomes[tool].get("skip_reason"), (tool, outcomes[tool])
    assert [t for t, _a, j in clones.calls if j == OTHER and t in CLONE_TOOLS] == list(CLONE_TOOLS)
    assert clones.agents == {OWNER: [{"did": SENTINEL, "name": "Sentinel"}], OTHER: []}


CLONE_LIES = [(f"{tool.removeprefix('theprotocol_')}_{how}", tool, said)
              for tool in CLONE_TOOLS
              for how, said in (("by_other", "expected"), ("refused_but_done", "BUG-FIND"),
                                ("for_state", "not one of [401, 403, 404]"), ("other_words", "does not say"))]


@pytest.mark.parametrize("lie, tool, said", CLONE_LIES, ids=[x[0] for x in CLONE_LIES])
def test_each_way_of_being_wrong_at_a_clone_turns_its_own_row_red(lie, tool, said):
    clones = Clones(lie)
    outcomes = _clone_run(clones)
    row = _refusal(outcomes, tool)
    assert row["healthy"] is False and said in str(row.get("fail_reason")), (lie, row)
    assert [t for t in CLONE_TOOLS if t != tool and not _refusal(outcomes, t)["healthy"]] == [], lie
    assert clones.agents[OTHER] == [], "a clone made for the other developer is deleted at once by its owner"


def test_without_a_second_developer_the_clone_rows_are_not_measured_and_the_runners_steps_still_run():
    outcomes = _clone_run(Clones(), other=False)
    for tool in CLONE_TOOLS:
        assert "no second developer" in str(_refusal(outcomes, tool).get("skip_reason")), tool
        assert outcomes[tool]["healthy"] is True, (tool, outcomes[tool])


# ── claimPendingAchievements (mcp_lifecycles._achievement_claim, to the runner's sentinel) ───────────────────────────────

CLAIM = "theprotocol_claimPendingAchievements"
NOT_ITS_AGENT = ("agent_did must name one of your own agents: an achievement's payout goes to an agent of the developer "
                 "who holds it")


class Ach:
    """The claim route as written (routers/achievements.claim_pending_payouts) and each developer's pending count."""

    def __init__(self, lie=""):
        self.lie, self.pending, self.calls = lie, {OWNER: 2, OTHER: 1}, []

    async def rpc(self, tool, args, jwt="", timeout=20):
        self.calls.append((tool, dict(args), jwt))
        if tool == "theprotocol_getMyAchievements":
            return True, _answer({"achievements": [], "total": 0, "pending_count": self.pending[jwt]}), "200"
        if tool != CLAIM:
            raise AssertionError(tool)
        if jwt == OTHER and self.lie != "claim_by_other":
            if self.lie == "claim_refused_but_done":
                self.pending[OTHER] = 0
            if self.lie == "claim_for_state":
                return False, _error(f"HTTP 409: {NOT_ITS_AGENT}"), "409"
            if self.lie == "claim_other_words":
                return False, _error("HTTP 403: Insufficient permissions"), "403"
            return False, _error(f"HTTP 403: {NOT_ITS_AGENT}"), "403"
        self.pending[jwt] = 0
        return True, _answer({"claimed": 1}), "200"


def _ach_run(ach, other=True):
    from agentvault_registry.api_tests.contracts import mcp_lifecycles as M
    outcomes = {}
    bag = SimpleNamespace(developer_jwt=OWNER, sentinel_did=SENTINEL)
    asyncio.run(M._achievement_claim(ach.rpc, F._parse_rpc_result, bag, outcomes, {"access_token": OTHER} if other else None))
    return outcomes


def test_honest_the_other_developers_claim_to_the_runners_agent_is_refused_and_claims_nothing():
    ach = Ach()
    outcomes = _ach_run(ach)
    row = _refusal(outcomes, CLAIM)
    assert row["healthy"] is True and not row.get("skip_reason"), row
    assert outcomes[CLAIM]["healthy"] is True, outcomes[CLAIM]
    assert ach.pending == {OWNER: 0, OTHER: 1}


@pytest.mark.parametrize("lie, said", [("claim_by_other", "expected"), ("claim_refused_but_done", "BUG-FIND"),
                                       ("claim_for_state", "not one of [401, 403]"), ("claim_other_words", "does not say")])
def test_each_way_of_being_wrong_at_the_claim_turns_its_row_red(lie, said):
    outcomes = _ach_run(Ach(lie))
    row = _refusal(outcomes, CLAIM)
    assert row["healthy"] is False and said in str(row.get("fail_reason")), (lie, row)


def test_without_a_second_developer_the_claim_row_is_not_measured_and_the_runners_claim_still_runs():
    ach = Ach()
    outcomes = _ach_run(ach, other=False)
    assert "no second developer" in str(_refusal(outcomes, CLAIM).get("skip_reason"))
    assert outcomes[CLAIM]["healthy"] is True and ach.pending[OWNER] == 0


# ── the per-agent flare writes (earned_ad_developers._flare_steps, on the run's first agent) ────────────────────────────

FLARE_WHO = ("theprotocol_setFlareVariant", "theprotocol_setFlareOverlay", "theprotocol_unequipFlare",
             "theprotocol_setFlareCornerVariant")
NOT_YOURS = "You do not own this agent"


class Flare:
    """The flare routes as written (routers/fiat_onramp.py): a person who does not own the agent is refused 403 before any
    slot or flare check, except equip and move, which ask for the caller's own flare first. getAgentByDID shows the
    agent's flare fields; grant and revoke answer on the admin bridge."""

    def __init__(self, lie=""):
        self.lie, self.calls, self.held = lie, [], False
        self.agents = {"did:a1": {"did": "did:a1"}, "did:a2": {"did": "did:a2"}}

    def _owner_gate(self, tool, jwt, do):
        if jwt == OWNER:
            return None
        kind = tool.removeprefix("theprotocol_")
        if self.lie == f"{kind}_by_other":
            return None
        if self.lie == f"{kind}_refused_but_done":
            do()
        if self.lie == f"{kind}_for_state":
            return False, _error(f"HTTP 409: {NOT_YOURS}"), "409"
        if self.lie == f"{kind}_other_words":
            return False, _error("HTTP 403: Insufficient permissions"), "403"
        return False, _error(f"HTTP 403: {NOT_YOURS}"), "403"

    def _set(self, did, **kv):
        def do():
            self.agents[did].update(kv)
        return do

    async def rpc(self, tool, args, jwt="", timeout=20):
        self.calls.append((tool, dict(args), jwt))
        a = self.agents.get(args.get("agent_did") or args.get("did") or "")
        if tool == "theprotocol_getAgentByDID":
            return True, _answer({"flare_encirclement_variant": None, "flare_encirclement_overlay": None,
                                  "flare_corner_variant": None, "flare_tier": None, **a}), "200"
        if tool == "theprotocol_getDeveloperFlare":
            return True, _answer({"flare_tier": "shadow_chancellor" if self.held else None}), "200"
        if tool == "theprotocol_getAgentFlare":
            return True, _answer({"flare_tier": "shadow_chancellor"}), "200"
        do = {"theprotocol_equipFlare": self._set(a["did"], flare_encirclement_variant=args.get("variant"),
                                                  flare_tier="shadow_chancellor"),
              "theprotocol_setFlareVariant": self._set(a["did"], flare_encirclement_variant=args.get("variant")),
              "theprotocol_setFlareOverlay": self._set(a["did"], flare_encirclement_overlay=args.get("overlay")),
              "theprotocol_unequipFlare": self._set(a["did"], flare_encirclement_variant=None),
              "theprotocol_setFlareCornerVariant": self._set(a["did"], flare_corner_variant=args.get("variant")),
              "theprotocol_moveFlare": self._set(a["did"], flare_tier="shadow_chancellor")}.get(tool)
        if do is None:
            raise AssertionError(tool)
        refused = self._owner_gate(tool, jwt, do)
        if refused:
            return refused
        do()
        if tool == "theprotocol_moveFlare":
            return True, _answer({"moved_to_did": a["did"]}), "200"
        return True, _answer({k: v for k, v in a.items() if k.startswith("flare_")}), "200"

    async def admin(self, tool, args, jwt="", timeout=20):
        self.held = tool == "theprotocol_grantFiatFlare"
        if tool == "theprotocol_grantFiatFlare":
            return True, _answer({"flare_tier": "shadow_chancellor"}), "200"
        return True, _answer({"status": "revoked"}), "200"


class _T:
    """Throwaways' surface as _flare_steps uses it: the run's developer, its two agents, the other developer."""

    def __init__(self, other=True):
        self.other = other

    async def developer(self, role, verify=True):
        if role == "flare-other":
            return {"access_token": OTHER, "developer_id": 9} if self.other else {"why": "none was minted here"}
        return {"access_token": OWNER, "developer_id": 7}

    async def agent(self, dev, tag):
        return {"did": f"did:{tag}1" if tag == "a" else "did:a2"}


def _flare_run(flare, other=True):
    from agentvault_registry.api_tests.contracts import earned_ad_developers as E
    outcomes = {}
    bag = SimpleNamespace(developer_jwt="runner-jwt", rpc_admin=flare.admin, admin_lifecycle_rows={})
    asyncio.run(E._flare_steps(flare.rpc, F._parse_rpc_result, bag, outcomes, _T(other)))
    return outcomes


def test_honest_the_other_developer_changes_no_flare_field_of_the_runs_agent():
    flare = Flare()
    outcomes = _flare_run(flare)
    for tool in FLARE_WHO:
        row = _refusal(outcomes, tool)
        assert row["healthy"] is True and not row.get("skip_reason"), (tool, row)
    for tool in ("theprotocol_setFlareVariant", "theprotocol_setFlareOverlay", "theprotocol_moveFlare"):
        assert outcomes[tool]["healthy"] is True, (tool, outcomes[tool])
    assert [t for t, _a, j in flare.calls if j == OTHER and not t.startswith("theprotocol_get")] == list(FLARE_WHO)


FLARE_LIES = [(f"{tool.removeprefix('theprotocol_')}_{how}", tool, said)
              for tool in FLARE_WHO
              for how, said in (("by_other", "expected"), ("refused_but_done", "BUG-FIND"),
                                ("for_state", "not one of [401, 403]"), ("other_words", "does not say"))]


@pytest.mark.parametrize("lie, tool, said", FLARE_LIES, ids=[x[0] for x in FLARE_LIES])
def test_each_way_of_being_wrong_at_a_flare_turns_its_own_row_red(lie, tool, said):
    outcomes = _flare_run(Flare(lie))
    row = _refusal(outcomes, tool)
    assert row["healthy"] is False and said in str(row.get("fail_reason")), (lie, row)
    assert [t for t in FLARE_WHO if t != tool and not _refusal(outcomes, t)["healthy"]] == [], lie


def test_without_a_second_developer_the_flare_rows_are_not_measured_and_the_runs_own_steps_still_run():
    outcomes = _flare_run(Flare(), other=False)
    for tool in FLARE_WHO:
        assert "no second developer" in str(_refusal(outcomes, tool).get("skip_reason")), tool
    assert outcomes["theprotocol_setFlareVariant"]["healthy"] is True


@pytest.mark.parametrize("lie, said", [("relayAction_by_other", "HTTP 404, not one of [401, 403]"),
                                       ("relayAction_for_state", "not one of [401, 403]"),
                                       ("relayAction_other_words", "does not say")])
def test_each_way_of_being_wrong_at_the_relay_turns_its_row_red(lie, said):
    # a relay call let through meets the relay's own refusal (the sentinel runs none, 404): not the owner check's status
    row = _refusal(_pipe_run(Pipes(lie)), RELAY)
    assert row["healthy"] is False and said in str(row.get("fail_reason")), (lie, row)


# ── runForgeEval naming another developer's agent (earned_agent_public._forge_on_another) ────────────────────────────────

FORGE = "theprotocol_runForgeEval"
NOT_ITS_TARGET = ("Evaluating another agent requires owning it (the same developer account) or a live forge.evolve_for_org "
                  "grant from the organization that agent and you belong to")


class Forge:
    """The eval route as written (routers/forge.trigger_eval): another developer's target is refused before the suite is
    looked up; a run let through meets the suite that does not exist. The admin bridge reads the target's results."""

    def __init__(self, lie=""):
        self.lie, self.results, self.calls = lie, [], []

    async def rpc(self, tool, args, jwt="", timeout=20):
        self.calls.append((tool, dict(args), jwt))
        assert tool == FORGE and args["agent_jwt"] == "sentinel-jwt" and args["target_did"] == "did:theirs", (tool, args)
        if self.lie == "forge_by_other":
            return False, _error("HTTP 404: Suite not found"), "404"
        if self.lie == "forge_refused_but_done":
            self.results.append({"run_id": "r1"})
        if self.lie == "forge_for_state":
            return False, _error(f"HTTP 409: {NOT_ITS_TARGET}"), "409"
        if self.lie == "forge_other_words":
            return False, _error("HTTP 403: Agent-triggered eval runs are disabled (EVALS_AGENT_TRIGGER_ENABLED)"), "403"
        return False, _error(f"HTTP 403: {NOT_ITS_TARGET}"), "403"

    async def admin(self, tool, args, jwt="", timeout=20):
        assert tool == "theprotocol_adminRequest" and args["endpoint"] == "/api/v1/evals/agents/did:theirs/results", args
        return True, _answer({"status_code": 200, "response": {"results": list(self.results)}}), "200"


class _ForgeT:
    made = True

    def __init__(self, *a):
        pass

    async def developer(self, role, verify=True):
        return {"access_token": "stranger-jwt", "developer_id": 5} if _ForgeT.made else {"why": "no mint here"}

    async def agent(self, dev, tag):
        return {"did": "did:theirs"}

    async def close(self):
        pass


def _forge_run(forge, monkeypatch, made=True):
    from agentvault_registry.api_tests.contracts import earned_agent_public as P
    monkeypatch.setattr(P.ef, "Throwaways", _ForgeT)
    monkeypatch.setattr(_ForgeT, "made", made)
    outcomes = {}
    bag = SimpleNamespace(developer_jwt="runner-jwt", sentinel_jwt="sentinel-jwt", rpc_admin=forge.admin)
    asyncio.run(P._forge_on_another(forge.rpc, F._parse_rpc_result, bag, outcomes))
    return outcomes


def test_honest_the_sentinel_may_not_evaluate_another_developers_agent(monkeypatch):
    forge = Forge()
    row = _refusal(_forge_run(forge, monkeypatch), FORGE)
    assert row["healthy"] is True and not row.get("skip_reason") and row.get("contract_tier") == "2", row
    assert [j for _t, _a, j in forge.calls] == ["runner-jwt"]


@pytest.mark.parametrize("lie, said", [("forge_by_other", "HTTP 404, not one of [401, 403]"),
                                       ("forge_refused_but_done", "BUG-FIND"),
                                       ("forge_for_state", "not one of [401, 403]"), ("forge_other_words", "does not say")])
def test_each_way_of_being_wrong_at_the_forge_turns_its_row_red(lie, said, monkeypatch):
    row = _refusal(_forge_run(Forge(lie), monkeypatch), FORGE)
    assert row["healthy"] is False and said in str(row.get("fail_reason")), (lie, row)


def test_without_another_developers_agent_the_forge_row_is_not_measured(monkeypatch):
    forge = Forge()
    row = _refusal(_forge_run(forge, monkeypatch, made=False), FORGE)
    assert "no second developer" in str(row.get("skip_reason")) and forge.calls == [], row


# ── the organization's doors (earned_ad_devtools._org) ───────────────────────────────────────────────────────────────────

ORG_OWNER = {"access_token": OWNER, "email": "owner@throwaway-pl.example.com", "developer_id": 11}
ORG_MEMBER = {"access_token": OTHER, "email": "member@throwaway-pl.example.com", "developer_id": 12}
ORG_WHO = {"theprotocol_acceptOrgInvitation": "by somebody it was not sent to",
           "theprotocol_updateOrganization": "by a plain member", "theprotocol_deleteOrganization": "by a plain member",
           "theprotocol_removeOrganizationMember": "by a plain member",
           "theprotocol_withdrawOrganizationInvitation": "by somebody outside the organization",
           "theprotocol_assignAgentToOrg": "by an administrator, of an agent not theirs",
           "theprotocol_unassignAgentFromOrg": "by a plain member", "theprotocol_removeTeamMember": "by a plain member",
           "theprotocol_createWorkflow": "by an agent that is not the organization's"}
ORG_DOOR = {"theprotocol_acceptOrgInvitation": (400, "Invitation is for a different email address"),
            "theprotocol_updateOrganization": (403, "Insufficient permissions"),
            "theprotocol_deleteOrganization": (403, "Only the owner can delete the organization"),
            "theprotocol_removeOrganizationMember": (403, "Insufficient permissions"),
            "theprotocol_withdrawOrganizationInvitation": (403, "Insufficient permissions"),
            "theprotocol_assignAgentToOrg": (403, "Only the agent creator can assign agents; anyone else files a join "
                                                  "request (POST /api/v1/organizations/org-1/agent-requests)"),
            "theprotocol_unassignAgentFromOrg": (403, "Insufficient permissions"),
            "theprotocol_removeTeamMember": (403, "Insufficient permissions"),
            "theprotocol_createWorkflow": (403, "only the organization's own agents commission for it")}
ORG_MINE = {"did": "did:theprotocol:org-o", "agent_jwt": "agent-o"}
ORG_THEIRS = {"did": "did:theprotocol:org-m", "agent_jwt": "agent-m"}
# 91-MT: services/workflows ORG_OFF and DOOR_OFF, the two switches ahead of the organization's door
ORG_SWITCH_SAYS = {"ORG_WORKFLOWS_ENABLED": "Organizations' workflows are off on this registry (ORG_WORKFLOWS_ENABLED)",
                   "ORG_AGENT_COMMISSION_ENABLED": "The organization's agent door is off on this registry "
                                                   "(ORG_AGENT_COMMISSION_ENABLED): an organization's workflow posts "
                                                   "through it"}


class Org:
    """The organization routes as written (routers/organizations.py, services/org_actor and organization_service)."""

    def __init__(self, lie="", off=""):
        self.lie, self.calls, self.org, self.invs = lie, [], None, []
        self.off, self.workflows = off, []                     # 91-MT: a switch that is off; workflows made (owner, title)
        self.agent_of = {"agent-o": "did:theprotocol:org-o", "agent-m": "did:theprotocol:org-m"}
        self.members = {}                                      # developer id -> role
        self.emails = {OWNER: ORG_OWNER["email"], OTHER: ORG_MEMBER["email"]}
        self.ids = {OWNER: 11, OTHER: 12}
        self.agents = {"did:theprotocol:org-o": {"creator": 11, "org": None},     # 90-MZ: one agent each
                       "did:theprotocol:org-m": {"creator": 12, "org": None}}
        self.teams = {}

    def _door(self, tool, jwt, do, may):
        if may:
            return None
        kind = tool.removeprefix("theprotocol_")
        status, words = ORG_DOOR[tool]
        if self.lie == f"{kind}_by_other":
            return None
        if self.lie == f"{kind}_refused_but_done":
            do()
        if self.lie == f"{kind}_for_state":
            return False, _error(f"HTTP 409: {words}"), "409"
        if self.lie == f"{kind}_other_words":
            return False, _error(f"HTTP {status}: Invalid or expired invitation"), str(status)
        return False, _error(f"HTTP {status}: {words}"), str(status)

    def _admin(self, jwt):
        return self.members.get(self.ids[jwt]) in ("owner", "admin")

    async def rpc(self, tool, args, jwt="", timeout=20):
        self.calls.append((tool, dict(args), jwt))
        if tool == "theprotocol_createOrganization":
            self.org, self.members = {"id": "org-1", "name": args["name"], "description": args["description"]}, {11: "owner"}
            return True, _answer(dict(self.org)), "200"
        if tool == "theprotocol_getOrganization":
            if not self.org:
                return False, _error("HTTP 404: Organization not found"), "404"
            return True, _answer(dict(self.org)), "200"
        if tool == "theprotocol_inviteOrganizationMember":
            n = len(self.invs) + 1
            inv = {"id": f"inv-{n}", "email": args["email"], "status": "pending", "token": f"tok-{n}"}
            self.invs.append(inv)
            return True, _answer({"invitation_id": inv["id"], "token": inv["token"]}), "200"
        if tool == "theprotocol_listOrganizationInvitations":
            return True, _answer({"invitations": [dict(i) for i in self.invs]}), "200"
        if tool == "theprotocol_listOrganizationMembers":
            return True, _answer({"members": [{"developer_id": d, "role": r} for d, r in self.members.items()]}), "200"
        if tool == "theprotocol_acceptOrgInvitation":
            inv = next(i for i in self.invs if i["token"] == args["token"])

            def accept():
                inv["status"] = "accepted"
                self.members.setdefault(self.ids[jwt], "member")
            refused = self._door(tool, jwt, accept, inv["email"] == self.emails[jwt])
            if refused:
                return refused
            accept()
            return True, _answer({"message": "Invitation accepted successfully"}), "200"
        if tool == "theprotocol_updateOrganization":
            refused = self._door(tool, jwt, lambda: self.org.update(description=args["description"]), self._admin(jwt))
            if refused:
                return refused
            self.org.update(description=args["description"])
            return True, _answer(dict(self.org)), "200"
        if tool == "theprotocol_deleteOrganization":
            def drop():
                self.org = None
            refused = self._door(tool, jwt, drop, self.members.get(self.ids[jwt]) == "owner")
            if refused:
                return refused
            drop()
            return True, _answer({"deleted": True}), "200"
        if tool == "theprotocol_removeOrganizationMember":
            refused = self._door(tool, jwt, lambda: self.members.pop(args["developer_id"], None), self._admin(jwt))
            if refused:
                return refused
            self.members.pop(args["developer_id"], None)
            return True, _answer({"removed": True}), "200"
        if tool == "theprotocol_listOrganizationAgents":
            return True, _answer({"agents": [{"did": d} for d, a in self.agents.items() if a["org"] == "org-1"]}), "200"
        if tool == "theprotocol_assignAgentToOrg":
            a = self.agents[args["agent_did"]]
            if not self._admin(jwt):
                return False, _error("HTTP 403: Insufficient permissions"), "403"
            refused = self._door(tool, jwt, lambda: a.update(org="org-1"), a["creator"] == self.ids[jwt])
            if refused:
                return refused
            a["org"] = "org-1"
            return True, _answer({"message": "assigned"}), "200"
        if tool == "theprotocol_unassignAgentFromOrg":
            a = self.agents[args["agent_did"]]
            if a["org"] != "org-1":
                return False, _error("HTTP 404: Agent not found in this organization"), "404"
            refused = self._door(tool, jwt, lambda: a.update(org=None), self._admin(jwt))
            if refused:
                return refused
            a["org"] = None
            return True, _answer({"message": "unassigned"}), "200"
        if tool == "theprotocol_createOrganizationTeam":
            self.teams["team-1"] = set()
            return True, _answer({"id": "team-1", "member_count": 0}), "200"
        if tool == "theprotocol_addTeamMember":
            self.teams[args["team_id"]].add(args["developer_id"])
            return True, _answer({"message": "added"}), "200"
        if tool == "theprotocol_getOrganizationTeam":
            return True, _answer({"id": args["team_id"], "member_count": len(self.teams[args["team_id"]])}), "200"
        if tool == "theprotocol_removeTeamMember":
            team = self.teams[args["team_id"]]
            refused = self._door(tool, jwt, lambda: team.discard(args["developer_id"]), self._admin(jwt))
            if refused:
                return refused
            team.discard(args["developer_id"])
            return True, _answer({"message": "removed"}), "200"
        if tool == "theprotocol_createWorkflow":           # 91-MT: services/workflows.create with organization_id
            did = self.agent_of[args["agent_jwt"]]
            if self.off:
                return False, _error(f"HTTP 403: {ORG_SWITCH_SAYS[self.off]}"), "403"

            def make():
                self.workflows.append((did, args["title"]))
            refused = self._door(tool, jwt, make, self.agents[did]["org"] == args.get("organization_id"))
            if refused:
                return refused
            make()
            return True, _answer({"id": f"wf_{len(self.workflows)}", "owner_did": did, "status": "draft"}), "200"
        if tool == "theprotocol_listMyWorkflows":
            if self.lie == "createWorkflow_list_down":
                return False, _error("HTTP 503: The Guild is disabled on this registry"), "503"
            did = self.agent_of[args["agent_jwt"]]
            return True, _answer({"workflows": [{"title": t} for d, t in self.workflows if d == did]}), "200"
        if tool == "theprotocol_withdrawOrganizationInvitation":
            inv = next(i for i in self.invs if i["id"] == args["invitation_id"])
            refused = self._door(tool, jwt, lambda: inv.update(status="cancelled"), self._admin(jwt))
            if refused:
                return refused
            inv["status"] = "cancelled"
            return True, _answer({"status": "cancelled"}), "200"
        raise AssertionError(tool)


def _org_run(org, mine=ORG_MINE, theirs=ORG_THEIRS):
    outcomes = {}
    asyncio.run(D._org(org.rpc, F._parse_rpc_result, SimpleNamespace(flow_values={}), outcomes, dict(ORG_OWNER),
                       dict(ORG_MEMBER), dict(mine), dict(theirs)))
    return outcomes


def _org_refusal(outcomes, tool):
    return outcomes[refusal_row(tool, ORG_WHO[tool])]


def test_honest_each_organization_door_refuses_who_may_not_and_the_owners_steps_hold():
    org = Org()
    outcomes = _org_run(org)
    for tool in ORG_WHO:
        row = _org_refusal(outcomes, tool)
        assert row["healthy"] is True and not row.get("skip_reason"), (tool, row)
    for tool in ("theprotocol_acceptOrgInvitation", "theprotocol_removeOrganizationMember",
                 "theprotocol_withdrawOrganizationInvitation"):
        assert outcomes[tool]["healthy"] is True, (tool, outcomes[tool])
    assert org.org is None                                            # the owner's own delete still cleared it away
    assert all(a["org"] is None for a in org.agents.values())        # the owner's agent is taken out again
    assert org.workflows == []                                        # 91-MT: no workflow in the organization's name


def test_91mt_the_outsiders_agent_asks_before_the_invitation_names_the_organization_and_reads_its_own_list():
    org = Org()
    _org_run(org)
    tools = [c[0] for c in org.calls]
    at = tools.index("theprotocol_createWorkflow")
    assert at < tools.index("theprotocol_inviteOrganizationMember")
    tool, args, jwt = org.calls[at]
    assert (args["agent_jwt"], args["organization_id"], jwt) == ("agent-m", "org-1", OTHER)
    assert org.calls[at + 1][0] == "theprotocol_listMyWorkflows" and org.calls[at + 1][1]["agent_jwt"] == "agent-m"


@pytest.mark.parametrize("off", sorted(ORG_SWITCH_SAYS))
def test_91mt_a_switch_that_answers_first_leaves_the_workflow_row_not_measured(off):
    row = _org_refusal(_org_run(Org(off=off)), "theprotocol_createWorkflow")
    assert row["healthy"] is False and not row.get("fail_reason"), row
    assert f"{off} is off on this registry" in str(row.get("skip_reason")), row


def test_91mt_a_refused_workflow_whose_list_cannot_be_read_is_not_measured():
    row = _org_refusal(_org_run(Org("createWorkflow_list_down")), "theprotocol_createWorkflow")
    assert row["healthy"] is False and "could not be read right after" in str(row.get("skip_reason")), row


ORG_LIES = [(f"{tool.removeprefix('theprotocol_')}_{how}", tool, said)
            for tool in ORG_WHO
            for how, said in (("by_other", "expected"), ("refused_but_done", "BUG-FIND"),
                              ("for_state", "not one of"), ("other_words", "does not say"))]


@pytest.mark.parametrize("lie, tool, said", ORG_LIES, ids=[x[0] for x in ORG_LIES])
def test_each_way_of_being_wrong_at_an_organization_door_turns_its_own_row_red(lie, tool, said):
    outcomes = _org_run(Org(lie))
    row = _org_refusal(outcomes, tool)
    assert row["healthy"] is False and said in str(row.get("fail_reason")), (lie, row)


def test_a_status_set_without_401_or_403_needs_the_doors_words():
    from agentvault_registry.api_tests.contracts.earned_ad_writes_own import (
        NOT_THE_INVITEE, NOT_THE_SIGNER, OWN_SUBMISSION, not_for_who,
    )
    from agentvault_registry.api_tests.contracts.earned_fixtures import by_another
    for who in (NOT_THE_INVITEE, NOT_THE_SIGNER, OWN_SUBMISSION):
        with pytest.raises(ValueError):
            not_for_who(400, "x", who)
        with pytest.raises(ValueError):
            asyncio.run(by_another(None, None, {}, "theprotocol_x", {}, {"access_token": "t"}, who, "", None))


def test_a_flow_that_stops_early_still_owes_each_of_its_who_rows():
    from agentvault_registry.api_tests.contracts.earned_fixtures import ensure_asked
    outcomes = {}
    ensure_asked(outcomes, ("theprotocol_updateOrganization",), "by a plain member")
    row = outcomes["refusal: updateOrganization by a plain member"]
    assert row["healthy"] is False and "the flow ended before it asked" in str(row.get("skip_reason")), row


def test_an_assignment_let_through_takes_the_members_agent_out_again():
    org = Org("assignAgentToOrg_by_other")
    _org_run(org)
    assert org.agents["did:theprotocol:org-m"]["org"] is None


def test_without_an_agent_of_each_the_agent_doors_are_not_measured_and_the_team_door_still_is():
    outcomes = _org_run(Org(), mine={"why": "createAgent answered HTTP 503"}, theirs={"why": "createAgent answered HTTP 503"})
    for tool in ("theprotocol_assignAgentToOrg", "theprotocol_unassignAgentFromOrg", "theprotocol_createWorkflow"):
        assert "createAgent answered HTTP 503" in str(_org_refusal(outcomes, tool).get("skip_reason")), tool
    assert _org_refusal(outcomes, "theprotocol_removeTeamMember")["healthy"] is True


# ── tegUnlockDirect on another agent's position (earned_agent_public._teg_unlock_by_another) ──────────────────────

UNLOCK = "theprotocol_tegUnlockDirect"
UNLOCK_WHAT = "on another agent's position"


class Unlock:
    """The registry's /teg/staking/unstake as written: staking.manage first (require_agent_permission), then the TEG's
    /tokenomics/unstake, which finds no active lock of the caller's under that id (404 "Active lock not found")."""

    def __init__(self, lie="", perms=("read.profile", "staking.manage"), grant=201, history=True):
        self.lie, self.perms, self.grant, self.history = lie, list(perms), grant, history
        self.active, self.calls = True, []

    async def rpc(self, tool, args, jwt="", timeout=20):
        self.calls.append((tool, dict(args), jwt))
        if tool == "theprotocol_whatMayIDo":
            assert args["agent_jwt"] == "their-agent-jwt" and jwt == "stranger-jwt", (args, jwt)
            return True, _answer({"effective_permissions": self.perms}), "200"
        if tool == "theprotocol_getAgentLockHistory":
            assert args["agent_did"] == "did:sentinel" and jwt == "runner-jwt", (args, jwt)
            if not self.history:
                return False, _error("HTTP 503: TEG service unavailable"), "503"
            return True, _answer({"transactions": [{"stake_id": "st-1", "status": "active" if self.active else
                                                    "completed"}], "total": 1}), "200"
        assert tool == UNLOCK and args == {"agent_jwt": "their-agent-jwt", "stake_id": "st-1"} and jwt == "stranger-jwt", \
            (tool, args, jwt)
        if self.lie == "unlock_by_other":
            self.active = False
            return True, _answer({"stake_id": "st-1", "amount_unstaked": "10"}), "200"
        if self.lie == "unlock_refused_but_done":
            self.active = False
        if self.lie == "unlock_for_state":
            return False, _error("HTTP 409: Active lock not found"), "409"
        if self.lie == "unlock_other_words":
            return False, _error("HTTP 404: This TEG lock surface is retired"), "404"
        return False, _error("HTTP 404: Active lock not found"), "404"


class _UnlockT:
    def __init__(self, *a):
        pass

    async def developer(self, role, verify=True):
        return {"access_token": "stranger-jwt", "developer_id": 5}

    async def agent(self, dev, tag):
        return {"did": "did:theirs", "agent_jwt": "their-agent-jwt"}

    async def close(self):
        pass


def _unlock_run(unlock, monkeypatch):
    from agentvault_registry.api_tests.contracts import earned_agent_public as P
    monkeypatch.setattr(P.ef, "Throwaways", _UnlockT)

    async def rest(bag, parse, method, endpoint, body=None, *, as_jwt=None, params=None, timeout=30):
        assert (method, endpoint, body, as_jwt) == ("POST", "/api/v1/agents/did:theirs/authz/roles", {"role": "staker"},
                                                    "stranger-jwt")
        return unlock.grant, {"detail": "refused"} if unlock.grant >= 400 else {"role": "staker"}
    monkeypatch.setattr(P, "_rest", rest)
    outcomes = {}
    bag = SimpleNamespace(developer_jwt="runner-jwt", sentinel_jwt="sentinel-jwt", sentinel_did="did:sentinel")
    judged = asyncio.run(P._teg_unlock_by_another(unlock.rpc, F._parse_rpc_result, bag, outcomes, "st-1"))
    return outcomes, judged


def test_honest_another_agent_may_not_unlock_the_sentinels_position(monkeypatch):
    outcomes, judged = _unlock_run(Unlock(), monkeypatch)
    row = outcomes[refusal_row(UNLOCK, UNLOCK_WHAT)]
    assert row["healthy"] is True and not row.get("skip_reason") and row.get("contract_tier") == "2", row
    assert judged is True


@pytest.mark.parametrize("lie, said", [("unlock_by_other", "expected"), ("unlock_refused_but_done", "BUG-FIND"),
                                       ("unlock_for_state", "not one of"), ("unlock_other_words", "does not say")])
def test_each_way_of_being_wrong_at_the_unlock_turns_its_row_red(lie, said, monkeypatch):
    outcomes, judged = _unlock_run(Unlock(lie), monkeypatch)
    row = outcomes[refusal_row(UNLOCK, UNLOCK_WHAT)]
    assert row["healthy"] is False and said in str(row.get("fail_reason")), (lie, row)
    assert judged is (lie not in ("unlock_by_other", "unlock_refused_but_done"))


@pytest.mark.parametrize("kw, said", [({"perms": ("read.profile",)}, "does not hold staking.manage"),
                                      ({"grant": 403}, "the staker role could not be given")])
def test_an_asker_that_could_not_reach_the_owner_check_is_not_measured(kw, said, monkeypatch):
    unlock = Unlock(**kw)
    outcomes, judged = _unlock_run(unlock, monkeypatch)
    row = outcomes[refusal_row(UNLOCK, UNLOCK_WHAT)]
    assert said in str(row.get("skip_reason")) and judged is True, row
    assert not [c for c in unlock.calls if c[0] == UNLOCK]


def test_a_refused_unlock_whose_position_cannot_be_read_is_not_measured(monkeypatch):
    outcomes, _judged = _unlock_run(Unlock(history=False), monkeypatch)
    row = outcomes[refusal_row(UNLOCK, UNLOCK_WHAT)]
    assert row["healthy"] is False and row.get("skip_reason"), row


def test_the_sentinels_own_unlock_is_not_reached_when_another_agents_went_through(monkeypatch):
    from agentvault_registry.api_tests.contracts import earned_agent_public as P
    calls = []

    async def rpc(tool, args, jwt="", timeout=20):
        calls.append(tool)
        if tool == "theprotocol_tegLockDirect":
            return True, _answer({"stake_id": "st-1"}), "200"
        return False, _error("HTTP 403: staking is off"), "403"

    async def went_through(*a):
        return False
    monkeypatch.setattr(P, "_teg_unlock_by_another", went_through)
    outcomes = {}
    bag = SimpleNamespace(developer_jwt="runner-jwt", sentinel_jwt="sentinel-jwt", sentinel_did="did:sentinel")
    asyncio.run(P.lifecycle_earned_staking(rpc, F._parse_rpc_result, bag, outcomes))
    assert "not reached" in str(outcomes[UNLOCK].get("skip_reason")) and UNLOCK not in calls, outcomes.get(UNLOCK)


# ── the payout doors on another developer's agent (earned_agent_public._payouts_on_another) ───────────────────────

PAY_WHO = {"theprotocol_updatePayoutRelock": ("on another developer's agent", "relock", 404,
                                              "Agent not found or you don't have permission"),
           "theprotocol_claimTegPayouts": ("on another developer's agent", "claim", 404, "Agent not found or not authorized"),
           "theprotocol_triggerLockPayoutRun": ("by a person without the administrator flag", "run", 403,
                                                "Only admins can trigger manual distribution")}


class Payouts:
    """The payout routes as written: the payout switch first (core/staking_gate), then the owner check (auto-compound,
    the claim proxy) or the administrator's (the manual run)."""

    def __init__(self, lie="", off=False, scheduler=False):
        self.lie, self.off, self.scheduler = lie, off, scheduler
        self.enabled, self.balance, self.runs, self.calls = False, "0", [{"id": "d1", "status": "completed"}], []

    def _door(self, kind, do):
        status, words = next((c, w) for _wh, k, c, w in PAY_WHO.values() if k == kind)
        if self.lie == f"{kind}_by_other":
            do()
            return True, _answer({"ok": True}), "200"
        if self.lie == f"{kind}_refused_but_done":
            do()
        if self.lie == f"{kind}_for_state":
            return False, _error(f"HTTP 409: {words}"), "409"
        if self.lie == f"{kind}_other_words":
            return False, _error(f"HTTP {status}: No pending payouts to claim"), str(status)
        return False, _error(f"HTTP {status}: {words}"), str(status)

    async def rpc(self, tool, args, jwt="", timeout=20):
        self.calls.append((tool, dict(args), jwt))
        if tool == "theprotocol_estimateMyLockPayouts":
            assert jwt == "owner-jwt" and args == {"agent_did": "did:mine"}
            if self.off:
                return False, _error("HTTP 403: staking_rewards_disabled: Paying out on locked units is not enabled"), "403"
            return False, _error("HTTP 400: Agent has no locked balance"), "400"
        if tool == "theprotocol_getPayoutRelockForAgent":
            assert jwt == "owner-jwt"
            return True, _answer({"enabled": self.enabled}), "200"
        if tool == "theprotocol_getMyAgentBalance":
            assert jwt == "owner-jwt"
            return True, _answer({"agent_did": "did:mine", "balance": self.balance}), "200"
        if tool == "theprotocol_getLockPayoutRuns":
            return True, _answer({"distributions": [dict(r) for r in self.runs]}), "200"
        assert jwt == "stranger-jwt", (tool, jwt)
        if tool == "theprotocol_updatePayoutRelock":
            assert args == {"agent_did": "did:mine", "enabled": True}
            return self._door("relock", lambda: setattr(self, "enabled", True))
        if tool == "theprotocol_claimTegPayouts":
            return self._door("claim", lambda: setattr(self, "balance", "1"))
        assert tool == "theprotocol_triggerLockPayoutRun" and args == {}, tool
        if self.scheduler:
            self.runs.insert(0, {"id": "d2", "distribution_metadata": {"initiated_by": "scheduler"}})
        return self._door("run", lambda: self.runs.insert(0, {"id": "d3", "distribution_metadata": {
            "initiated_by": "payouts-other@throwaway-pl.example.com"}}))


class _PayT:
    def __init__(self, *a):
        pass

    async def developer(self, role, verify=True):
        if role == "payouts-owner":
            return {"access_token": "owner-jwt", "developer_id": 21}
        return {"access_token": "stranger-jwt", "developer_id": 22, "email": "payouts-other@throwaway-pl.example.com"}

    async def agent(self, dev, tag):
        return {"did": "did:mine", "agent_jwt": "mine-agent-jwt"}

    async def close(self):
        pass


def _pay_run(pay, monkeypatch):
    from agentvault_registry.api_tests.contracts import earned_agent_public as P
    monkeypatch.setattr(P.ef, "Throwaways", _PayT)
    outcomes = {}
    asyncio.run(P._payouts_on_another(pay.rpc, F._parse_rpc_result, SimpleNamespace(developer_jwt="runner-jwt"), outcomes))
    return outcomes


def _pay_row(outcomes, tool):
    return outcomes[refusal_row(tool, PAY_WHO[tool][0])]


def test_honest_each_payout_door_refuses_who_may_not_and_nothing_moves(monkeypatch):
    pay = Payouts()
    outcomes = _pay_run(pay, monkeypatch)
    for tool in PAY_WHO:
        row = _pay_row(outcomes, tool)
        assert row["healthy"] is True and not row.get("skip_reason"), (tool, row)
    assert (pay.enabled, pay.balance, len(pay.runs)) == (False, "0", 1)


PAY_LIES = [(f"{kind}_{how}", tool, said) for tool, (_w, kind, _c, _t) in PAY_WHO.items()
            for how, said in (("by_other", "expected"), ("refused_but_done", "BUG-FIND"),
                              ("for_state", "not one of"), ("other_words", "does not say"))]


@pytest.mark.parametrize("lie, tool, said", PAY_LIES, ids=[x[0] for x in PAY_LIES])
def test_each_way_of_being_wrong_at_a_payout_door_turns_its_own_row_red(lie, tool, said, monkeypatch):
    outcomes = _pay_run(Payouts(lie), monkeypatch)
    row = _pay_row(outcomes, tool)
    assert row["healthy"] is False and said in str(row.get("fail_reason")), (lie, row)
    assert all(_pay_row(outcomes, t)["healthy"] for t in PAY_WHO if t != tool), lie


def test_payouts_switched_off_leave_the_three_rows_not_measured_with_the_switchs_sentence(monkeypatch):
    pay = Payouts(off=True)
    outcomes = _pay_run(pay, monkeypatch)
    for tool in PAY_WHO:
        why = str(_pay_row(outcomes, tool).get("skip_reason"))
        assert "switched off on this registry" in why and "staking_rewards_disabled" in why, (tool, why)
    assert [c[0] for c in pay.calls] == ["theprotocol_estimateMyLockPayouts"]


def test_a_payout_run_of_the_scheduler_between_the_reads_is_not_counted_against_the_door(monkeypatch):
    outcomes = _pay_run(Payouts(scheduler=True), monkeypatch)
    row = _pay_row(outcomes, "theprotocol_triggerLockPayoutRun")
    assert row["healthy"] is False and row.get("skip_reason") and not row.get("fail_reason"), row


# ── replySupportTicket by somebody whose ticket it is not (earned_ad_devtools._support) ─────────────────────────────

REPLY = "theprotocol_replySupportTicket"


class Support:
    """The support routes as written: a reply finds only the caller's own ticket (routers/support.reply_to_ticket, 404
    "Ticket not found"); the review grant and its state are the owner's."""

    def __init__(self, lie=""):
        self.lie, self.sent, self.msgs, self.grant, self.calls = lie, "", ["opened"], None, []

    async def rpc(self, tool, args, jwt="", timeout=20):
        self.calls.append((tool, dict(args), jwt))
        if tool == "theprotocol_sendChatMessage":
            self.sent = args["body"]
            return True, _answer({"conversation_id": "conv-1"}), "200"
        if tool == "theprotocol_readThread":
            return True, _answer({"messages": [{"body": self.sent}]}), "200"
        if tool == "theprotocol_submitSupportTicket":
            return True, _answer({"id": 77}), "200"
        if tool == "theprotocol_getSupportTicketDetail":
            assert jwt == OWNER and args == {"ticket_id": "77"}
            return True, _answer({"id": 77, "messages": [{"m": m} for m in self.msgs]}), "200"
        if tool == REPLY:
            assert jwt == OTHER and args["ticket_id"] == "77"
            if self.lie == "reply_by_other":
                self.msgs.append("theirs")
                return True, _answer({"id": 77}), "200"
            if self.lie == "reply_refused_but_done":
                self.msgs.append("theirs")
            if self.lie == "reply_for_state":
                return False, _error("HTTP 409: Ticket not found"), "409"
            if self.lie == "reply_other_words":
                return False, _error("HTTP 404: Not Found"), "404"
            return False, _error("HTTP 404: Ticket not found"), "404"
        if tool == "theprotocol_grantSupportReview":
            self.grant = {"grant_id": "g1", "live": True}
            return True, _answer({"grant_id": "g1"}), "200"
        if tool == "theprotocol_getSupportReviewState":
            return True, _answer({"grants": [dict(self.grant)] if self.grant else []}), "200"
        if tool == "theprotocol_revokeSupportReview":
            self.grant = {"grant_id": "g1", "live": False, "revoked_at": "2026-12-28T04:00:00Z"}
            return True, _answer({"revoked": True}), "200"
        raise AssertionError(tool)


def _support_run(sup):
    outcomes = {}
    asyncio.run(D._support(sup.rpc, F._parse_rpc_result, SimpleNamespace(flow_values={}), outcomes,
                           {"access_token": OWNER, "developer_id": 31}, {"access_token": OTHER, "developer_id": 32}))
    return outcomes


def test_honest_somebody_else_may_not_reply_to_the_owners_ticket_and_the_owners_steps_hold():
    sup = Support()
    outcomes = _support_run(sup)
    row = outcomes[refusal_row(REPLY, "by somebody who did not open the ticket")]
    assert row["healthy"] is True and not row.get("skip_reason"), row
    assert sup.msgs == ["opened"]
    for tool in ("theprotocol_grantSupportReview", "theprotocol_revokeSupportReview"):
        assert outcomes[tool]["healthy"] is True, (tool, outcomes[tool])


@pytest.mark.parametrize("lie, said", [("reply_by_other", "expected"), ("reply_refused_but_done", "BUG-FIND"),
                                       ("reply_for_state", "not one of"), ("reply_other_words", "does not say")])
def test_each_way_of_being_wrong_at_the_ticket_turns_its_row_red(lie, said):
    row = _support_run(Support(lie))[refusal_row(REPLY, "by somebody who did not open the ticket")]
    assert row["healthy"] is False and said in str(row.get("fail_reason")), (lie, row)


# ── disableMyAttestationSchedule by another agent (mcp_lifecycles.lifecycle_attestation_schedule) ─────────────────

SCHED = "theprotocol_disableMyAttestationSchedule"


class Schedule:
    """The schedule routes as written (routers/attestations): an agent disables only its own (403 "Agents may only
    disable their own schedules"); the sentinel's own list reads `enabled`."""

    def __init__(self, lie="", made=True):
        self.lie, self.made, self.enabled, self.calls = lie, made, True, []

    async def rpc(self, tool, args, jwt="", timeout=20):
        self.calls.append((tool, dict(args), jwt))
        if tool == "theprotocol_createAttestationSchedule":
            if not self.made:
                return False, _error("HTTP 503: ZKP_PHASE_5_ENABLED=false"), "503"
            return True, _answer({"id": "sch-1", "enabled": True}), "200"
        if tool == "theprotocol_listMyAttestationSchedules":
            assert args == {"agent_jwt": "sentinel-jwt"} and jwt == OWNER
            return True, _answer({"items": [{"id": "sch-1", "enabled": self.enabled}], "count": 1}), "200"
        assert tool == SCHED, tool
        if args["agent_jwt"] == "sentinel-jwt":
            self.enabled = False
            return True, _answer({"status": "disabled", "schedule_id": "sch-1"}), "200"
        assert args == {"agent_jwt": "their-agent-jwt", "schedule_id": "sch-1"} and jwt == OTHER, (args, jwt)
        if self.lie == "sched_by_other":
            self.enabled = False
            return True, _answer({"status": "disabled", "schedule_id": "sch-1"}), "200"
        if self.lie == "sched_refused_but_done":
            self.enabled = False
        if self.lie == "sched_for_state":
            return False, _error("HTTP 409: Agents may only disable their own schedules"), "409"
        if self.lie == "sched_other_words":
            return False, _error("HTTP 403: ZKP_PHASE_5_ENABLED=false"), "403"
        return False, _error("HTTP 403: Agents may only disable their own schedules"), "403"


class _SchedT:
    def __init__(self, *a):
        pass

    async def developer(self, role, verify=True):
        return {"access_token": OTHER, "developer_id": 41}

    async def agent(self, dev, tag):
        return {"did": "did:theirs", "agent_jwt": "their-agent-jwt"}

    async def close(self):
        pass


def _sched_run(sched, monkeypatch, circuit="circ-1"):
    from agentvault_registry.api_tests.contracts import mcp_lifecycles as M
    monkeypatch.setattr(M._ef, "Throwaways", _SchedT)
    outcomes = {}
    bag = SimpleNamespace(developer_jwt=OWNER, sentinel_jwt="sentinel-jwt", flow_values={"circuit_id": circuit} if circuit
                          else {})
    asyncio.run(M.lifecycle_attestation_schedule(sched.rpc, F._parse_rpc_result, bag, outcomes))
    return outcomes


def test_honest_another_agent_may_not_disable_the_sentinels_schedule(monkeypatch):
    sched = Schedule()
    outcomes = _sched_run(sched, monkeypatch)
    row = _refusal(outcomes, SCHED)
    assert row["healthy"] is True and not row.get("skip_reason") and row.get("contract_tier") == "2", row
    assert outcomes[SCHED]["healthy"] is True and sched.enabled is False      # the sentinel's own disable still ran


@pytest.mark.parametrize("lie, said", [("sched_by_other", "expected"), ("sched_refused_but_done", "BUG-FIND"),
                                       ("sched_for_state", "not one of"), ("sched_other_words", "does not say")])
def test_each_way_of_being_wrong_at_the_schedule_turns_its_row_red(lie, said, monkeypatch):
    outcomes = _sched_run(Schedule(lie), monkeypatch)
    row = _refusal(outcomes, SCHED)
    assert row["healthy"] is False and said in str(row.get("fail_reason")), (lie, row)
    if lie in ("sched_by_other", "sched_refused_but_done"):
        assert "not reached" in str(outcomes[SCHED].get("skip_reason")), outcomes[SCHED]


@pytest.mark.parametrize("kw, said", [({"circuit": None}, "no circuit"), ({"made": False}, "was not made")])
def test_without_a_schedule_of_the_sentinels_the_schedule_row_still_stands_not_measured(kw, said, monkeypatch):
    sched = Schedule(made=kw.get("made", True))
    outcomes = _sched_run(sched, monkeypatch, **({"circuit": kw["circuit"]} if "circuit" in kw else {}))
    assert said in str(_refusal(outcomes, SCHED).get("skip_reason")), _refusal(outcomes, SCHED)


# ── 91-MT group 4: the owner's pending peer (earned_ad_federation._peer_by_another) ─────────────────────────────

PEER_ID, PEER_DESC = 7, "The MCP tester's fixture peer t1, updated by its owner."
PEER_WHO_ROWS = {"theprotocol_updateFederationPeer": "You can only update peer registries you own",
                 "theprotocol_deleteFederationPeerSelf": "You can only deactivate peer registries you own"}


class Peer:
    """routers/federation_peers as V0690 writes it, for the owner's one pending peer; `lie` names one way of being wrong."""

    def __init__(self, lie=""):
        self.lie, self.calls = lie, []
        self.row = {"id": PEER_ID, "status": "PENDING_APPROVAL", "name": "MCP fixture partner t1", "description": PEER_DESC}

    def _do(self, tool, args):
        if tool == "theprotocol_updateFederationPeer":
            self.row.update(args["updates"])
            return dict(self.row)
        self.row["status"] = "INACTIVE"
        return {}

    async def rpc(self, tool, args, jwt="", timeout=20):
        self.calls.append((tool, dict(args), jwt))
        if tool == "theprotocol_getMyFederationRegistrations":
            assert jwt == OWNER
            if self.lie == "list_down":
                return False, _error("HTTP 503: try again"), "503"
            return True, _answer({"items": [dict(self.row)], "total": 1}), "200"
        assert tool in PEER_WHO_ROWS and str(args["peer_id"]) == str(PEER_ID) and jwt == OTHER, (tool, args, jwt)
        kind = "update" if tool.endswith("updateFederationPeer") else "retire"
        if self.lie == f"{kind}_lets_through":
            return True, _answer(self._do(tool, args)), "200"
        if self.lie == f"{kind}_other_words":
            return False, _error("HTTP 403: Not authenticated as a federation operator"), "403"
        if self.lie == f"{kind}_refused_but_done":
            self._do(tool, args)
        return False, _error(f"HTTP 403: {PEER_WHO_ROWS[tool]}"), "403"


class _PeerT:
    made = True

    def __init__(self, *a):
        pass

    async def developer(self, role, verify=True):
        return {"access_token": OTHER, "developer_id": 6} if _PeerT.made else {"why": "no mint here"}

    async def close(self):
        pass


def _peer_run(peer, monkeypatch, made=True):
    from agentvault_registry.api_tests.contracts import earned_ad_federation as FED
    monkeypatch.setattr(FED, "Throwaways", _PeerT)
    monkeypatch.setattr(_PeerT, "made", made)
    outcomes = {}
    judged = asyncio.run(FED._peer_by_another(peer.rpc, F._parse_rpc_result, SimpleNamespace(), outcomes, OWNER, PEER_ID,
                                              PEER_DESC))
    return outcomes, judged


def _peer_row(outcomes, tool):
    return outcomes[refusal_row(tool, "on another developer's peer")]


def test_91mt_honest_another_developer_neither_changes_nor_retires_the_owners_peer(monkeypatch):
    peer = Peer()
    outcomes, judged = _peer_run(peer, monkeypatch)
    for tool in PEER_WHO_ROWS:
        row = _peer_row(outcomes, tool)
        assert row["healthy"] is True and not row.get("skip_reason"), (tool, row)
    assert judged is True and peer.row["status"] == "PENDING_APPROVAL" and peer.row["description"] == PEER_DESC
    asked = [t for t, _a, j in peer.calls if j == OTHER]
    assert asked == list(PEER_WHO_ROWS), asked


@pytest.mark.parametrize("lie, tool, said, judged", [
    ("update_lets_through", "theprotocol_updateFederationPeer", "expected 4xx, got 200", True),
    ("update_other_words", "theprotocol_updateFederationPeer", "does not say", True),
    ("update_refused_but_done", "theprotocol_updateFederationPeer", "BUG-FIND", True),
    ("retire_lets_through", "theprotocol_deleteFederationPeerSelf", "expected 4xx, got 200", False),
    ("retire_other_words", "theprotocol_deleteFederationPeerSelf", "does not say", True),
    ("retire_refused_but_done", "theprotocol_deleteFederationPeerSelf", "BUG-FIND", False),
])
def test_91mt_each_way_of_being_wrong_at_the_owners_peer_turns_its_row_red(lie, tool, said, judged, monkeypatch):
    outcomes, got = _peer_run(Peer(lie), monkeypatch)
    row = _peer_row(outcomes, tool)
    assert row["healthy"] is False and said in str(row.get("fail_reason")), (lie, row)
    assert got is judged, (lie, got)
    other = next(t for t in PEER_WHO_ROWS if t != tool)
    assert _peer_row(outcomes, other)["healthy"] is True, ("the other row stays green", lie, _peer_row(outcomes, other))


def test_91mt_a_refused_change_whose_list_cannot_be_read_is_not_measured(monkeypatch):
    outcomes, judged = _peer_run(Peer("list_down"), monkeypatch)
    for tool in PEER_WHO_ROWS:
        assert "could not be read right after" in str(_peer_row(outcomes, tool).get("skip_reason")), tool
    assert judged is True


def test_91mt_without_a_second_developer_the_peer_rows_are_not_measured(monkeypatch):
    peer = Peer()
    outcomes, judged = _peer_run(peer, monkeypatch, made=False)
    for tool in PEER_WHO_ROWS:
        assert "no second developer" in str(_peer_row(outcomes, tool).get("skip_reason")), tool
    assert judged is True and peer.calls == []
