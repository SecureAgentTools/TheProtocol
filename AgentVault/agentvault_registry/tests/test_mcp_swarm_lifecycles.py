"""The MCP tester's lifecycles for the swarm scanner's exclusions and settings and for a finding's state
(contracts/earned_ad_swarm).

A fake target answers the tools and the database writes the way the product does; each test that says "turns red" makes
one answer wrong and asserts the tool's own effect row fails and says why. A target that does not state "sandbox" gets no
write and no call that changes anything. The cleanup is asserted: no exclusion left, the saved version removed, the
finding removed, and what an interrupted run left is removed first.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from agentvault_registry.api_tests.categories.flow_mcp_lifecycle import test_flow_mcp_lifecycle as F
from agentvault_registry.api_tests.contracts import earned_ad_swarm as S
from agentvault_registry.api_tests.contracts.earned_fixtures import effect_name

THREE = (S.ADD, S.REMOVE, S.SET)
DEFAULTS = {"small": {"percentile": 0.1}, "retention_days": 8}


def _answer(payload):
    return {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": json.dumps(payload)}]}}


class _Target:
    """The scanner's rules in small: an exclusion is one per account, a version holds every change in force and the newest
    is in force; a finding's state is what was last set. `lie` makes one answer wrong."""

    def __init__(self, lie="", env="sandbox", days=8):
        self.lie, self.env, self.n = lie, env, 0
        self.exclusions, self.findings, self.writes, self.changed = [], {}, [], []
        self.versions = [{"version": 1, "config": {"retention_days": days}, "note": "a person's"}]
        self.agents, self.deleted_agents = [], []

    def _next(self):
        self.n += 1
        return self.n

    async def mint(self, role):
        i = self._next() + 100
        return {"email": f"mcp-throwaway-{i}@example.com", "password": "x" * 16, "developer_id": i, "access_token": f"dev-{i}"}

    async def target_db(self, sql, params, write=False):
        self.writes.append(sql)
        if sql == S.CONFIG_LEFTOVERS_SQL:
            if self.lie == "not_removed" and len(self.writes) > 1:
                return 0, None
            mine = [v for v in self.versions if str(v["note"]).startswith(S.MARK)]
            self.versions = [v for v in self.versions if v not in mine]
            return len(mine), None
        if sql == S.FINDING_LEFTOVERS_SQL:
            mine = [k for k, f in self.findings.items() if f["source"] == "mcp_tester"]
            for k in mine:
                del self.findings[k]
            return len(mine), None
        if sql == S.FINDING_SQL:
            self.findings[params["k"]] = {"source": "mcp_tester", "status": "open", "note": None}
            return 1, None
        if sql == S.FINDING_REMOVE_SQL:
            return (1, None) if self.findings.pop(params["k"], None) else (0, None)
        raise AssertionError(f"an unexpected write: {sql}")

    def settings(self):
        newest = max(self.versions, key=lambda v: v["version"]) if self.versions else None
        config = {**DEFAULTS, **(newest["config"] if newest else {})}
        return {"version": newest["version"] if newest else 0, "config": config,
                "versions": sorted(self.versions, key=lambda v: -v["version"])}

    async def rpc_admin(self, tool, args, jwt="", timeout=20):
        ok = lambda body: (True, _answer(body), "200")
        no = lambda body, code: (False, _answer(body), str(code))
        if tool == "theprotocol_forceEmailVerify":
            return ok({"status": "ok"})
        if tool == S.SETTINGS:
            listed = [] if self.lie == "not_listed" else list(self.exclusions)
            return ok({"settings": self.settings(), "exclusions": {"exclusions": listed, "count": len(listed)}})
        if tool == S.ADD:
            self.changed.append(tool)
            row = {"id": self._next(), "kind": args["kind"], "value": args["value"], "reason": args["reason"]}
            self.exclusions.append(row)
            return ok({**row, "value": "did:theprotocol:Other"} if self.lie == "add_value" else row)
        if tool == S.REMOVE:
            self.changed.append(tool)
            mine = [x for x in self.exclusions if x["id"] == args["exclusion_id"]]
            if not mine:
                return no({"error": "Error: HTTP 404: no exclusion has that id"}, 404)
            if self.lie != "stays":
                self.exclusions.remove(mine[0])
            return ok({"removed": mine[0]})
        if tool == S.SET:
            self.changed.append(tool)
            version = max([v["version"] for v in self.versions] or [0]) + 1
            if self.lie != "not_saved":
                self.versions.append({"version": version, "config": args["changes"], "note": args["note"]})
            return ok({"version": version, "changes": args["changes"], "config": {**DEFAULTS, **args["changes"]}})
        if tool == S.STATE:
            self.changed.append(tool)
            f = self.findings[args["finding_key"]]
            if self.lie != "not_acked":
                f["status"], f["note"] = args["state"], args["note"]
            return ok({"finding_key": args["finding_key"], "status": args["state"], "note": args["note"],
                       "acked_at": "2026-01-01T00:00:00+00:00"})
        if tool == S.FINDINGS:
            return ok({"findings": [{"finding_key": k, **f} for k, f in self.findings.items()
                                    if f["status"] == args.get("status", f["status"])]})
        return no({"error": f"Error: HTTP 404: no tool {tool}"}, 404)

    async def rpc(self, tool, args, jwt="", timeout=20):
        ok = lambda body, code="200": (True, _answer(body), code)
        if tool == "theprotocol_getPublicRegistryConfig":
            return ok({"environment": self.env})
        if tool == "theprotocol_createAgent":
            did = f"did:theprotocol:Agent{self._next()}"
            self.agents.append(did)
            return ok({"did": did, "client_id": "c", "client_secret": "s"}, "201")
        if tool == "theprotocol_getAgentToken":
            return ok({"access_token": "agent-jwt"})
        if tool == "theprotocol_getBatchAgentBalances":
            return ok({"balances": {d: {"balance": "0"} for d in args["agent_dids"]}})
        if tool == "theprotocol_deleteMyAgentByDev":
            self.deleted_agents.append(args["agent_did"])
            return ok({})
        if tool == "theprotocol_requestAccountDeletion":
            return ok({})
        return False, _answer({"error": f"Error: HTTP 404: no tool {tool}"}), "404"


def _run(target, lifecycle=S.lifecycle_earn_swarm_scanner):
    bag = SimpleNamespace(developer_jwt="admin-jwt", developer_id="1", rpc_admin=target.rpc_admin,
                          mint_throwaway=target.mint, target_db=target.target_db, throwaway_balances=[])
    outcomes: dict = {}
    asyncio.run(lifecycle(target.rpc, F._parse_rpc_result, bag, outcomes))
    return outcomes


def _row(outcomes, tool):
    return outcomes[effect_name(tool)]


def test_an_honest_target_earns_the_three_rows_and_the_settings_from_before_are_back():
    t = _Target()
    before = t.settings()
    out = _run(t)
    for tool in THREE:
        assert _row(out, tool)["healthy"] is True and not _row(out, tool).get("skip_reason"), _row(out, tool)
    assert t.exclusions == [] and t.settings() == before
    assert t.changed == [S.ADD, S.REMOVE, S.SET]
    assert t.deleted_agents == t.agents and len(t.agents) == 1


def test_what_an_interrupted_run_left_is_removed_first_and_retention_does_not_grow():
    t = _Target()
    t.versions.append({"version": 2, "config": {"retention_days": 9}, "note": f"{S.MARK} left behind"})
    t.exclusions.append({"id": 77, "kind": "agent", "value": "did:theprotocol:Old", "reason": f"{S.MARK} left behind"})
    t.exclusions.append({"id": 78, "kind": "agent", "value": "did:theprotocol:Kept", "reason": "a person's"})
    out = _run(t)
    assert _row(out, S.SET)["healthy"] is True, _row(out, S.SET)
    assert [x["id"] for x in t.exclusions] == [78]                   # a person's exclusion stays
    assert t.settings()["version"] == 1 and t.settings()["config"]["retention_days"] == 8


@pytest.mark.parametrize("env", ["production", None, "Sandbox"])
def test_a_target_that_does_not_state_sandbox_is_not_changed(env):
    t = _Target(env=env)
    out = {**_run(t), **_run(t, S.lifecycle_earn_forensic_finding)}
    assert t.writes == [] and t.changed == [] and t.agents == []
    for tool in THREE + (S.STATE,):
        assert _row(out, tool)["skip_reason"].startswith("NOT MEASURED") and "sandbox" in _row(out, tool)["skip_reason"]


@pytest.mark.parametrize("days", [60, "8"])
def test_retention_with_no_day_to_add_is_not_measured_and_nothing_is_saved(days):
    t = _Target(days=days)
    out = _run(t)
    assert _row(out, S.SET)["skip_reason"].startswith("NOT MEASURED") and S.SET not in t.changed
    assert _row(out, S.ADD)["healthy"] is True


@pytest.mark.parametrize("lie,tool,words", [
    ("add_value", S.ADD, "not the one added"),
    ("not_listed", S.ADD, "0 time(s)"),
    ("stays", S.REMOVE, "still left out"),
    ("not_saved", S.SET, "is in force"),
    ("not_removed", S.SET, "not back"),
])
def test_one_wrong_answer_turns_the_tools_row_red(lie, tool, words):
    t = _Target(lie=lie)
    out = _run(t)
    row = _row(out, tool)
    assert row["healthy"] is False and "BUG-FIND" in row["fail_reason"] and words in row["fail_reason"], row
    assert t.deleted_agents == t.agents                              # the cleanup still ran


def test_an_honest_finding_is_acked_read_back_and_removed():
    t = _Target()
    out = _run(t, S.lifecycle_earn_forensic_finding)
    assert _row(out, S.STATE)["healthy"] is True and t.findings == {}, _row(out, S.STATE)


def test_an_ack_that_changes_nothing_turns_the_row_red_and_the_finding_is_still_removed():
    t = _Target(lie="not_acked")
    out = _run(t, S.lifecycle_earn_forensic_finding)
    row = _row(out, S.STATE)
    assert row["healthy"] is False and "0 time(s)" in row["fail_reason"] and t.findings == {}, row


def test_the_runner_keeps_the_effect_rows():
    assert effect_name(S.ADD).startswith(F._SYNTHETIC_ROW_PREFIXES)


@pytest.mark.parametrize("problem,words", [
    (S.added_problem({}, "did:a", "r"), "no exclusion id"),
    (S.removed_problem({"removed": {"id": 2, "value": "did:a"}}, 1, "did:a"), "not 1"),
    (S.gone_problem([{"id": 1, "value": "did:b"}], 1, "did:a"), "still left out"),
    (S.saved_problem({"version": 2, "changes": {"retention_days": 8}, "config": {"retention_days": 8}},
                     {"retention_days": 9}, 9), "retention"),
    (S.saved_problem({"changes": {}}, {"retention_days": 9}, 9), "no version"),
    (S.read_saved_problem({"version": 2, "config": {"retention_days": 9}, "versions": [{"version": 2, "note": "x"}]},
                          2, 9, "n"), "note reads"),
    (S.restored_problem({"version": 1, "config": {"retention_days": 8}},
                        {"version": 2, "config": {"retention_days": 9}}), "version 2 is in force"),
    (S.acked_problem({"finding_key": "k", "status": "open"}, "k", "n"), "not the ack"),
    (S.acked_problem({"finding_key": "k", "status": "acked", "note": "m", "acked_at": "t"}, "k", "n"), "note"),
    (S.read_finding_problem({}, "k", "n"), "0 time(s)"),
    (S.read_finding_problem({"findings": [{"finding_key": "k", "status": "open", "note": "n"}]}, "k", "n"), "read back"),
])
def test_each_check_names_what_is_wrong(problem, words):
    assert problem and words in problem, problem
