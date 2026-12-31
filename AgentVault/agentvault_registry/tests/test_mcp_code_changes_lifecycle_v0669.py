"""V0669 C6b (Guild gwo_27c25a1460887e0c3aac5889, session-lead's verify of C6, room seq 6258): the four code-change write tools earn
their success legs in the MCP lifecycle (earned_agent_public.lifecycle_earned_code_changes).

proposeCodeChange then withdrawCodeChange run for real on a registry that states "sandbox" AND governs code (sbx-alpha), by a
member's agent, in one run: the change is proposed as a branch with a commit and withdrawn at the end, so nothing is left behind.
openCodeChangeBallot and reviewCodeChange stay NOT MEASURED, each saying why: a ballot opens only on a change whose commit the host
checker signed as accepted, and the checker's key is held on the host, never in the target a run executes in. What a run CAN prove
about both, on its own change, is kept as a refusal row under its own name (`refusal: <tool> <what>`), never as the tool's pass.

A fake registry keeps the routes' state machine (routers/code_changes.py over services/code_changes.py): proposed, withdrawn, the
refusals in the routes' words. RED before: the lifecycle did not exist (the import of lifecycle_earned_code_changes fails) and the four
contracts held refusals only.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from agentvault_registry.api_tests.categories.flow_mcp_lifecycle import test_flow_mcp_lifecycle as F
from agentvault_registry.api_tests.contracts import earned_agent_public as E
from agentvault_registry.api_tests.contracts import earned_fixtures as ef
from agentvault_registry.api_tests.contracts.mcp_contracts import get_contract

PROPOSE, BALLOT, WITHDRAW, REVIEW = (
    "theprotocol_proposeCodeChange", "theprotocol_openCodeChangeBallot", "theprotocol_withdrawCodeChange",
    "theprotocol_reviewCodeChange")
FOUR = (PROPOSE, BALLOT, WITHDRAW, REVIEW)
OPEN = "agentvault_registry/src/agentvault_registry/static/new_registry_frontend/src/"
SHA = __import__("re").compile(r"^[0-9a-f]{40}$")


def _answer(payload):
    return {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": json.dumps(payload)}]}}


class _Registry:
    """The target as the four routes see it. `members` names the developer tokens that are members; `agents` maps an agent
    token to (did, developer token). `refuse_withdraw` makes the first withdrawal fail (a run that must still clear its change)."""

    def __init__(self, env="sandbox", governing=True, members=("dev-code-change",), refuse_withdraw=0, proposer_lies=False,
                 membership_read=True, accepts_any_path=False, lie=""):
        self.lie = lie                                  # 91-MT: <ballot|withdraw|review>_<how>: one door wrong in one way
        self.env, self.governing, self.members = env, governing, set(members)
        self.refuse_withdraw, self.proposer_lies, self.membership_read = refuse_withdraw, proposer_lies, membership_read
        self.accepts_any_path = accepts_any_path        # a registry whose path rule is broken: the refusal the run probes unexpectedly SUCCEEDS
        self.changes, self.calls, self.n = {}, [], 0
        self.agents = {}

    def attach(self, agent):
        self.agents[agent["agent_jwt"]] = (agent["did"], agent["owner_jwt"])

    async def rpc(self, tool, args, jwt="", timeout=20):
        self.calls.append((tool, dict(args), jwt))
        if tool == "theprotocol_getPublicRegistryConfig":
            return True, _answer({} if self.env is None else {"environment": self.env}), "200"
        if tool == "theprotocol_getCodeChangeAuthority":
            gov = {"governing": "Sandbox Alpha", "self": self.governing, "name": "Sandbox Alpha", "own_name": "x",
                   "sentence": None if self.governing else "Code changes are governed on Sandbox Alpha; open them there"}
            return True, _answer(gov), "200"
        if tool == "theprotocol_getMyMembership":
            if not self.membership_read:
                return False, _answer({"detail": "membership is not on here"}), "503"
            return True, _answer({"mode": "member", "is_member": jwt in self.members}), "200"
        if tool == "theprotocol_listCodeChanges":
            rows = [dict(c) for c in self.changes.values() if not args.get("state") or c["state"] == args["state"]]
            return True, _answer({"code_changes": rows}), "200"
        if tool == "theprotocol_getCodeChange":
            c = self.changes.get(args["code_change_id"])
            if not c:
                return False, _answer({"detail": "no code change with that id"}), "404"
            return True, _answer(dict(c)), "200"
        if tool == PROPOSE:
            did, dev = self.agents[args["agent_jwt"]]
            if dev not in self.members:
                return False, _answer({"code": "not_a_member", "detail": "only a member of this registry may do this"}), "403"
            if not self.accepts_any_path and not all(p.startswith(OPEN) for p in args["paths"]):
                return False, _answer({"code": "path_refused", "detail": f"{args['paths'][0]} is not open in this phase "
                                       f"(open: {OPEN})"}), "422"
            self.n += 1
            cid = f"cc_{self.n:024d}"
            self.changes[cid] = {"id": cid, "state": "proposed", "mode": "branch", "branch": args["branch"], "title": args["title"],
                                 "commit": args["commit"], "paths": list(args["paths"]), "repository": args["repository"],
                                 "proposer_did": "did:theprotocol:someone-else" if self.proposer_lies else did,
                                 "proposer_developer_id": 1, "reviews": []}
            self.proposer_dev = dev
            return True, _answer(dict(self.changes[cid])), "201"
        c = self.changes.get(args.get("code_change_id", ""))
        if tool in (BALLOT, WITHDRAW, REVIEW) and not c:
            return False, _answer({"code": "not_found", "detail": "no code change with that id"}), "404"
        refused = self._who(tool, args, jwt, c)                  # 91-MT: services/code_changes asks who before state
        if refused is not None:
            return refused
        if tool == BALLOT:
            return False, _answer({"code": "wrong_state", "detail": "a ballot opens on an accepted change (this one is "
                                   f"{c['state']})"}), "409"
        if tool == REVIEW:      # 91-MT: the proposer's own developer was refused above; anybody else meets the state
            return False, _answer({"code": "wrong_state", "detail": "a change is reviewed once its commit is accepted, before "
                                   "its ballot"}), "409"
        if tool == WITHDRAW:
            if self.refuse_withdraw > 0:
                self.refuse_withdraw -= 1
                return False, _answer({"code": "x", "detail": "refused by the test"}), "500"
            if c["state"] not in ("proposed", "accepted"):
                return False, _answer({"code": "wrong_state", "detail": "a change is withdrawn before its ballot (this one "
                                       f"is {c['state']}: the members decide it now)" if c["state"] != "withdrawn" else
                                       "a change is withdrawn before its ballot (this one is withdrawn)"}), "409"
            c["state"] = "withdrawn"
            return True, _answer(dict(c)), "200"
        return False, _answer({"detail": f"unexpected {tool}"}), "500"


def _who_door(reg, tool, args, jwt, c):
    """91-MT: CodeChangeFlow asks who first. A ballot or a withdrawal by another than the proposer's agent: 403 not_yours; a
    review by the proposer's own developer: 403 not_independent. `reg.lie` lets one through, or refuses it otherwise."""
    kind = {BALLOT: "ballot", WITHDRAW: "withdraw", REVIEW: "review"}.get(tool)
    if kind is None:
        return None
    if tool == REVIEW:
        wrong, code = jwt == reg.proposer_dev, "not_independent"
        words = "the proposer and the worker do not review their own change"
    else:
        did = reg.agents.get(args.get("agent_jwt", ""), ("",))[0]
        wrong, code = did != c["proposer_did"], "not_yours"
        words = ("the proposer or a platform admin opens the ballot" if tool == BALLOT else
                 "the proposer or a platform admin withdraws a change")
    if not wrong:
        return None
    how = reg.lie[len(kind) + 1:] if reg.lie.startswith(kind + "_") else ""
    if how in ("by_other", "refused_but_done"):
        if tool == REVIEW:
            c["reviews"].append({"reviewer_developer_id": 1, "verdict": args["verdict"]})
        elif tool == WITHDRAW:
            c["state"] = "withdrawn"
        else:
            c["state"] = "balloting"
        if how == "by_other":
            return True, _answer(dict(c)), "200"
    if how == "said_yes":
        return True, _answer({"status": "ok"}), "200"
    if how == "for_state":
        return False, _answer({"code": "wrong_state", "detail": words}), "409"
    if how == "other_words":
        return False, _answer({"code": code, "detail": "a change is reviewed once its commit is accepted, before its ballot"
                               if tool == REVIEW else "the line's ballot is not open (this change is proposed)"}), "403"
    return False, _answer({"code": code, "detail": words}), "403"


_Registry._who = _who_door


def _run(monkeypatch, reg, *, admin_member=False):
    """The lifecycle on `reg`; the run's subjects are stubs (a throwaway developer 'dev-code-change', and the runner's admin
    developer 'admin-dev'), as test_mcp_guild_local stubs them."""
    closed, made = [], []

    class _Throwaways:
        def __init__(self, *a, **k):
            pass

        async def developer(self, role, verify=True):
            if role == "code-change-other":                      # 91-MT: a second developer of the run's own
                return {"access_token": "dev-other", "developer_id": 10}
            return {"access_token": "dev-code-change", "developer_id": 9}

        async def agent(self, dev, label=""):
            tok = dev["access_token"]
            a = {"did": f"did:theprotocol:agent-of-{tok}", "agent_jwt": f"agent-jwt-{tok}", "owner_jwt": tok}
            reg.attach(a)
            made.append(tok)
            return a

        async def close(self):
            closed.append(True)

    monkeypatch.setattr(ef, "Throwaways", _Throwaways)
    if admin_member:
        reg.members.add("admin-dev")
    bag = SimpleNamespace(developer_jwt="admin-dev", developer_id="1", rpc_admin=None, flow_values={})
    outcomes = {}
    asyncio.run(E.lifecycle_earned_code_changes(reg.rpc, F._parse_rpc_result, bag, outcomes))
    return outcomes, closed, made


def _sent(reg, tool):
    """The calls the lifecycle sent to `tool`; for the proposal, only the real ones (a path the console opens), never its refusal."""
    return [a for t, a, _j in reg.calls if t == tool and not (tool == PROPOSE and not all(p.startswith(OPEN) for p in a["paths"]))]


# ── the member's agent proposes and withdraws, for real, and leaves nothing ────────────────────────

def test_propose_and_withdraw_earn_their_rows_and_nothing_is_left(monkeypatch):
    reg = _Registry()
    out, closed, _ = _run(monkeypatch, reg)
    for tool in (PROPOSE, WITHDRAW):
        assert out[tool]["healthy"] is True and not out[tool].get("skip_reason"), (tool, out[tool])
        assert str(out[tool]["status_code"]).startswith("2"), tool
    (sent,) = _sent(reg, PROPOSE)
    assert SHA.match(sent["commit"]) and sent["branch"] and sent["paths"] and all(p.startswith(OPEN) for p in sent["paths"])
    assert "bounty" not in sent, "a branch with its commit moves no money: a bounty would post a Guild order"
    assert [c["state"] for c in reg.changes.values()] == ["withdrawn"], "the one change the run proposed is withdrawn"
    assert out[E.CODE_CHANGES_CLOSED_ROW]["healthy"] is True
    assert closed == [True]


def test_the_change_is_the_members_agents_and_read_back_before_the_withdrawal(monkeypatch):
    reg = _Registry()
    _run(monkeypatch, reg)
    order = [t for t, _a, _j in reg.calls if t in (PROPOSE, "theprotocol_getCodeChange", WITHDRAW)]
    assert order.index(PROPOSE) < order.index("theprotocol_getCodeChange") < order.index(WITHDRAW)
    (propose_call,) = [c for c in reg.calls if c[0] == PROPOSE and c[1]["paths"][0].startswith(OPEN)]
    assert propose_call[1]["agent_jwt"] == "agent-jwt-dev-code-change"


def test_a_proposer_that_is_not_the_asking_agent_is_a_bug_find(monkeypatch):
    out, _, _ = _run(monkeypatch, _Registry(proposer_lies=True))
    assert out[PROPOSE]["healthy"] is False and "BUG-FIND" in str(out[PROPOSE]["fail_reason"])


# ── ballot and review: NOT MEASURED, saying why, and the refusals kept under their own names ──────────────

def test_ballot_and_review_stay_not_measured_and_say_the_checker_holds_the_key(monkeypatch):
    out, _, _ = _run(monkeypatch, _Registry())
    for tool in (BALLOT, REVIEW):
        row = out[tool]
        assert row["healthy"] is False and str(row["skip_reason"]).startswith("NOT MEASURED"), (tool, row)
        text = str(row["skip_reason"])
        assert "checker" in text and "signed" in text and "host" in text, text
    assert "independent" in str(out[BALLOT]["skip_reason"]) or "approv" in str(out[BALLOT]["skip_reason"])


def test_their_refusals_on_the_runs_own_change_are_rows_under_their_own_names(monkeypatch):
    out, _, _ = _run(monkeypatch, _Registry())
    for name in (ef.refusal_row(BALLOT, "a change that is not accepted"),
                 ef.refusal_row(REVIEW, "a review of the proposer's own change"),
                 ef.refusal_row(PROPOSE, "a path outside the open paths"),
                 ef.refusal_row(WITHDRAW, "a change already withdrawn")):
        assert name in out and out[name]["healthy"] is True, name
    # a refusal is never the tool's own row
    assert out[BALLOT]["healthy"] is False and out[REVIEW]["healthy"] is False


def test_a_refusal_for_another_reason_is_not_the_rule(monkeypatch):
    reg = _Registry()
    orig = reg.rpc

    async def wrong_reason(tool, args, jwt="", timeout=20):
        if tool == BALLOT:
            return False, _answer({"code": "x", "detail": "the registry is busy"}), "409"
        return await orig(tool, args, jwt=jwt, timeout=timeout)
    reg.rpc = wrong_reason
    out, _, _ = _run(monkeypatch, reg)
    assert out[ef.refusal_row(BALLOT, "a change that is not accepted")]["healthy"] is False


# ── where it must not run: nothing is proposed ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("env", ["production", None, "Sandbox"])
def test_a_target_that_does_not_state_sandbox_proposes_nothing(monkeypatch, env):
    reg = _Registry(env=env)
    out, _, _ = _run(monkeypatch, reg)
    assert not _sent(reg, PROPOSE) and not reg.changes
    for tool in FOUR:
        assert str(out[tool]["skip_reason"]).startswith("NOT MEASURED") and "sandbox" in out[tool]["skip_reason"], tool


def test_a_registry_that_does_not_govern_code_proposes_nothing_and_names_who_does(monkeypatch):
    reg = _Registry(governing=False)
    out, _, _ = _run(monkeypatch, reg)
    assert not _sent(reg, PROPOSE)
    for tool in FOUR:
        assert "governed on Sandbox Alpha" in out[tool]["skip_reason"], tool


def test_no_member_means_not_measured_naming_the_membership(monkeypatch):
    reg = _Registry(members=())
    out, closed, _ = _run(monkeypatch, reg)
    assert not _sent(reg, PROPOSE)
    for tool in FOUR:
        assert str(out[tool]["skip_reason"]).startswith("NOT MEASURED") and "member" in out[tool]["skip_reason"], tool
    assert closed == [True], "the subjects it made are cleared away"


def test_the_runners_admin_developer_is_the_fallback_member(monkeypatch):
    reg = _Registry(members=())
    out, _, made = _run(monkeypatch, reg, admin_member=True)
    (call,) = [c for c in reg.calls if c[0] == PROPOSE and c[1]["paths"][0].startswith(OPEN)]
    assert call[1]["agent_jwt"] == "agent-jwt-admin-dev"
    assert out[PROPOSE]["healthy"] is True and out[WITHDRAW]["healthy"] is True


def test_an_unreadable_membership_is_not_a_no(monkeypatch):
    reg = _Registry(membership_read=False)
    out, _, _ = _run(monkeypatch, reg)
    assert not _sent(reg, PROPOSE)
    assert "could not be read" in out[PROPOSE]["skip_reason"]


# ── nothing is left behind, and the run's own row says so ────────────────────────────────────────────────

def test_a_withdrawal_that_failed_once_is_tried_again_before_the_run_ends(monkeypatch):
    reg = _Registry(refuse_withdraw=1)
    out, _, _ = _run(monkeypatch, reg)
    assert out[WITHDRAW]["healthy"] is False, "the step that failed is red, not hidden by the retry"
    assert [c["state"] for c in reg.changes.values()] == ["withdrawn"]
    assert out[E.CODE_CHANGES_CLOSED_ROW]["healthy"] is True


def test_a_change_that_cannot_be_withdrawn_fails_the_runs_own_row(monkeypatch):
    reg = _Registry(refuse_withdraw=99)
    out, _, _ = _run(monkeypatch, reg)
    row = out[E.CODE_CHANGES_CLOSED_ROW]
    assert row["healthy"] is False and "proposed" in str(row["fail_reason"])


# ── the contracts and the registration ────────────────────────────────────────────────────────────────

def test_the_lifecycle_is_registered_and_its_row_prefix_is_kept_by_the_sweep():
    assert "earned_code_changes" in {lc["name"] for lc in E.LIFECYCLES}
    assert E.CODE_CHANGES_CLOSED_ROW.startswith("code_changes: ")
    row = {"healthy": True, "status_code": 200}
    kept = dict(F.kept_lifecycle_rows({E.CODE_CHANGES_CLOSED_ROW: row}, set(), set(), lambda _n: False))
    assert E.CODE_CHANGES_CLOSED_ROW in kept, "a prefix missing from the sweep's list drops the row unread"


def test_the_contracts_say_where_each_success_is_measured_or_why_it_is_not():
    for tool in (PROPOSE, WITHDRAW):
        c = get_contract(tool)
        assert "earned_code_changes" in (c.success_path_unmeasured or ""), tool
        assert c.expect_status == "error_4xx", "the sweep's own call stays a refusal that writes nothing"
    for tool in (BALLOT, REVIEW):
        said = get_contract(tool).success_path_unmeasured or ""
        assert "checker" in said and "signed" in said, tool


# ── the follow-up session-code and session-lead named: a refusal that unexpectedly SUCCEEDS leaves a second change ────────────────

def test_when_the_path_refusal_unexpectedly_succeeds_that_second_change_is_withdrawn_too_and_the_refusal_row_is_red():
    """RED before: the closing row read only the first change, so the second (README.md) stayed proposed on the registry and the run called itself clean."""
    import pytest as _pt
    mp = _pt.MonkeyPatch()
    try:
        reg = _Registry(accepts_any_path=True)
        out, _, _ = _run(mp, reg)
    finally:
        mp.undo()
    assert len(reg.changes) == 2, "the broken path rule let the probe's second proposal in"
    assert [c["state"] for c in reg.changes.values()] == ["withdrawn", "withdrawn"], "both are withdrawn before the run ends"
    assert out[ef.refusal_row(PROPOSE, "a path outside the open paths")]["healthy"] is False, "the refusal that succeeded is a failure"
    closed = out[E.CODE_CHANGES_CLOSED_ROW]
    assert closed["healthy"] is True and closed["result_excerpt"]["changes"] == 2


def test_a_second_change_that_cannot_be_withdrawn_fails_the_closing_row(monkeypatch):
    reg = _Registry(accepts_any_path=True, refuse_withdraw=99)
    out, _, _ = _run(monkeypatch, reg)
    assert out[E.CODE_CHANGES_CLOSED_ROW]["healthy"] is False


def test_with_the_rule_working_there_is_one_change_and_the_row_counts_one(monkeypatch):
    out, _, _ = _run(monkeypatch, _Registry())
    assert out[E.CODE_CHANGES_CLOSED_ROW]["result_excerpt"]["changes"] == 1


# ── 91-MT: who may not, on the run's own change ─────────────────────────────────────────

WHO = {BALLOT: E.CC_BY_OTHER, WITHDRAW: E.CC_BY_OTHER, REVIEW: E.CC_OWN_REVIEW}


def _who(out, tool):
    return out.get(ef.refusal_row(tool, WHO[tool])) or {}


def test_another_developers_agent_neither_opens_the_ballot_nor_withdraws_and_the_own_review_reads_nothing_new(monkeypatch):
    reg = _Registry()
    out, _, made = _run(monkeypatch, reg)
    for tool in WHO:
        assert _who(out, tool).get("healthy") is True and not _who(out, tool).get("skip_reason"), (tool, _who(out, tool))
    assert out[WITHDRAW]["healthy"] is True and not out[WITHDRAW].get("skip_reason")
    other = [a for t, a, j in reg.calls if t in (BALLOT, WITHDRAW) and a.get("agent_jwt") == "agent-jwt-dev-other"]
    assert len(other) == 2 and all(j == "dev-other" for t, a, j in reg.calls if a.get("agent_jwt") == "agent-jwt-dev-other")
    assert [c["state"] for c in reg.changes.values()] == ["withdrawn"] and "dev-other" in made


LIES = [(f"{k}_{how}", t, said) for k, t in (("ballot", BALLOT), ("withdraw", WITHDRAW), ("review", REVIEW))
        for how, said in (("by_other", "expected"), ("refused_but_done", "BUG-FIND"), ("for_state", "not one of"),
                          ("other_words", "does not say"), ("said_yes", "expected"))]


@pytest.mark.parametrize("lie, tool, said", LIES, ids=[x[0] for x in LIES])
def test_each_way_of_being_wrong_at_a_change_door_turns_its_own_row_red(lie, tool, said, monkeypatch):
    reg = _Registry(lie=lie)
    out, _, _ = _run(monkeypatch, reg)
    row = _who(out, tool)
    assert row.get("healthy") is False and said in str(row.get("fail_reason")), (lie, row)
    if tool == WITHDRAW and lie.endswith(("by_other", "refused_but_done", "said_yes")):
        assert "not reached" in str(out[WITHDRAW].get("skip_reason")), out[WITHDRAW]
    assert out[E.CODE_CHANGES_CLOSED_ROW]["healthy"] is True or tool == BALLOT, out[E.CODE_CHANGES_CLOSED_ROW]


def test_where_nothing_is_proposed_the_who_rows_stand_with_the_reason(monkeypatch):
    out, _, _ = _run(monkeypatch, _Registry(env="production"))
    for tool in WHO:
        assert "sandbox" in str(_who(out, tool).get("skip_reason")), (tool, _who(out, tool))
