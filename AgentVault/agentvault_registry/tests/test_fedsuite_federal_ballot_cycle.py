"""§MCPTEST30 (V0555, 2026-10-03): the cross-frame governance row drives §MEMBERSHIP D2's federal ballots, two-phase.

Cross-frame governance, broken until then, fixed after the voting work. The
row was red by design as §FEDPROOF F7 (an elevated proposal lived in the home's store; the peer tallied its own).
With FEDERATION_BALLOT_MODE=on a federation proposal is decided by registries, one signed ballot each, and a
member-mode registry's ballot is its members' result from an hour-long vote, so the row FINISHES the oldest cycle the
peer has not cast in and STARTS one when none is pending (agentvault2-33's spec). Pinned offline with a scripted rig:
what each phase asks, in which order, and what it must never ask (a tally before both ballots, a veto, a second
cycle while one is pending).
"""
from __future__ import annotations

import json

import pytest

from agentvault_registry.api_tests.federation_suite.rig import PreconditionUnmet
from agentvault_registry.api_tests.federation_suite.tests import test_federation_mechanisms_driven as drv

FID, LID = "11111111-2222-3333-4444-555555555555", 4242
HOME_NAME = "Sandbox Beta"


class _Script:
    """A rig's REST and MCP answers, by (method, endpoint prefix, label); every call is recorded."""

    def __init__(self, *, mode=True, open_=None, cast=None, tally=None, can_vote=True, elevate_ballot=True, home_cast=None):
        self.calls = []
        self.home_casts = list(home_cast or [])
        self.mode, self.open_ = mode, open_ or []
        self.cast = cast or (201, {"recorded": True, "choice": "for",
                                   "basis": {"mode": "members", "voters": 1, "points_for": 10.0, "points_against": 0.0}})
        self.tally = tally or (200, {"ballot_mode": True, "status": "PASSED", "cast": 2, "eligible": 3, "for": 2,
                                     "against": 0, "abstain": 0, "quorum_met": True, "participation_met": True,
                                     "multi_registry_met": True, "two_thirds_met": True, "not_counted": []})
        self.can_vote, self.elevate_ballot = can_vote, elevate_ballot
        self.vetoes: list = []
        self.veto_answers = [({"status": "VETOED"}, None),
                             ({"status_code": 400}, "HTTP 400: Can only veto PASSED proposals (current: VETOED)")]
        self.raised = ({"id": "99999999-0000-0000-0000-000000000000", "ballot_mode": elevate_ballot}, None)

    async def rest(self, rig, method, endpoint, *, label="sandbox-A-admin", body=None, jwt=None):
        self.calls.append((method, endpoint, label, json.dumps(body, sort_keys=True) if body is not None else None))
        if endpoint == "/api/v1/governance/federation-ballots":
            hosts = [{"host": "self", "name": "x", "proposals": []}]
            if label == "sandbox-A-admin":
                hosts.append({"host": HOME_NAME, "name": HOME_NAME, "proposals": self.open_, "error": None})
            return 200, {"ballot_mode": self.mode, "hosts": hosts}
        if endpoint == "/api/v1/admin/federation/ballots" and label == "sandbox-A-admin":
            return self.cast.pop(0) if isinstance(self.cast, list) else self.cast
        if endpoint == "/api/v1/admin/federation/ballots" and label == "sandbox-B-admin":
            if self.home_casts:
                return self.home_casts.pop(0)
            return 201, {"recorded": True, "host": "self", "choice": "for", "basis": {"mode": "operator"}}
        if endpoint.endswith("/tally"):
            return self.tally
        if endpoint == "/api/v1/governance/federation/propose":
            return 201, {"id": "99999999-0000-0000-0000-000000000000", "ballot_mode": self.elevate_ballot}
        if endpoint == "/api/v1/admin/federation/ballots/local-vote":
            return 201, {"local_proposal_id": LID, "ends_at": "2026-10-03T05:00:00+00:00"}
        if endpoint == "/api/v1/governance/voting-power":
            return 200, {"canVote": self.can_vote or any("reputation-bond" in c[1] for c in self.calls),
                         "votingPower": 10.0, "membership": {"missing": [] if self.can_vote else ["bond"]}}
        if endpoint.startswith("/api/v1/agents/") and endpoint.endswith("/authz/roles"):
            return 200, {"roles": ["trader", "client", "governor"]}
        if endpoint.endswith("/vote"):
            return 200, {"voting_power": 10.0}
        return 200, {"status": "locked"}

    async def call(self, rig, label, tool, args):
        self.calls.append(("MCP", tool, label, None))
        # 91-MT: as the two endpoints answer, an administrator's label (/mcp/admin/rpc) carries only the administrator's tools
        from agentvault_registry.mcp.server import TOOL_DISPATCH
        from agentvault_registry.mcp.server_admin import ADMIN_TOOL_DISPATCH
        if f"theprotocol_{tool}" not in (ADMIN_TOOL_DISPATCH if label.endswith("-admin") else TOOL_DISPATCH):
            return None, f"MCPError: MCP {label}/theprotocol_{tool} -> HTTP 404: Tool not found: 'theprotocol_{tool}'"
        if tool == "federationProposeRaise":
            self.calls.append(("MCPARGS", json.dumps(args, sort_keys=True), label, None))
            return self.raised
        if tool == "federationVetoProposal":
            self.vetoes.append((label, args["proposal_id"]))
            return self.veto_answers[min(len(self.vetoes), len(self.veto_answers)) - 1]
        return {"client_id": "c", "client_secret": "s", "did": "did:theprotocol:voter"}, None

    def asked(self, needle):
        return [c for c in self.calls if needle in c[1]]


@pytest.fixture()
def script(monkeypatch):
    holder = {}

    def use(**kw):
        sc = _Script(**kw)
        holder["s"] = sc
        monkeypatch.setattr(drv, "_rest", sc.rest)
        monkeypatch.setattr(drv, "_call", sc.call)

        async def _cycle(rig):
            return {"at": 0, "notes": {"home": "sandbox-B", "peer": "sandbox-A-admin", "proposal_id": 77,
                                       "local_status": "PASSED"}}

        async def _switches(rig, label):
            return {"governance_weight_mode": "member" if label == "sandbox-A" else "lock"}

        async def _name(rig, label):
            return HOME_NAME

        async def _jwt(rig, label, cid, sec, tag):
            return "agent.jwt.value"
        monkeypatch.setattr(drv, "_policy_cycle", _cycle)
        monkeypatch.setattr(drv, "target_switches", _switches)
        monkeypatch.setattr(drv, "_card_name", _name)
        monkeypatch.setattr(drv, "_agent_jwt", _jwt)
        return sc
    return use


async def _run():
    # awaited, never asyncio.run(): a sync test that runs a loop leaves the next file without one
    return await drv.test_elevation_reaches_the_peer_floor(object())


def _open(cast_here=False, fid=FID, end="2026-10-04T03:00:00+00:00"):
    return {"id": fid, "title": "federation suite: standard quorum 10 to 11 (probe, restored after)",
            "end_timestamp": end, "cast_here": cast_here}


async def test_switched_off_reads_not_measured_and_asks_nothing(script):
    sc = script(mode=False)
    with pytest.raises(PreconditionUnmet, match="switched_off"):
        await _run()
    assert not sc.asked("/federation/propose") and not sc.asked("/tally") and not sc.asked("/admin/federation/ballots")


async def test_no_pending_cycle_starts_one_and_tallies_nothing(script):
    sc = script(open_=[])
    with pytest.raises(PreconditionUnmet, match="cycle_started"):
        await _run()
    elevate = sc.asked("/federation/propose")
    assert len(elevate) == 1 and '"duration_seconds": 172800' in elevate[0][3] and elevate[0][2] == "sandbox-B-admin"
    lv = sc.asked("/ballots/local-vote")
    assert len(lv) == 1 and lv[0][2] == "sandbox-A-admin" and f'"host": "{HOME_NAME}"' in lv[0][3]
    assert [c[1] for c in sc.calls if c[1].endswith("/vote")] == [f"/api/v1/governance/proposals/{LID}/vote"]
    assert not sc.asked("/tally") and not sc.asked("/veto")
    assert not sc.asked("reputation-bond"), "a developer that already is a member bonds nothing"
    roles = sc.asked("/authz")
    assert [(c[0], c[1].rsplit("/", 2)[-2:], c[3]) for c in roles] == [("POST", ["authz", "roles"], '{"role": "governor"}')], \
        "governor is added through the one-role rail, no other grant touched"


async def test_a_cycle_whose_members_vote_is_open_waits_and_starts_no_other(script):
    sc = script(open_=[_open()], cast=(409, {"error": "local_vote_open", "ends_at": "2026-10-03T05:00:00+00:00"}))
    with pytest.raises(PreconditionUnmet, match="cycle_pending.*closes at 2026-10-03T05:00"):
        await _run()
    assert not sc.asked("/tally") and not sc.asked("/federation/propose")


async def test_a_finished_cycle_is_green_and_the_next_one_starts(script):
    sc = script(open_=[_open()])
    r = await _run()
    assert r.passed, r.failure_detail
    order = [c[1] for c in sc.calls if c[1] in ("/api/v1/admin/federation/ballots",) or c[1].endswith("/tally")
             or c[1] == "/api/v1/governance/federation/propose"]
    assert order == ["/api/v1/admin/federation/ballots", "/api/v1/admin/federation/ballots",
                     f"/api/v1/governance/federation/proposals/{FID}/tally", "/api/v1/governance/federation/propose"]
    peer_cast, home_cast = [c for c in sc.calls if c[1] == "/api/v1/admin/federation/ballots"]
    assert peer_cast[2] == "sandbox-A-admin" and '"choice"' not in peer_cast[3], "the members decide; no choice is sent"
    assert home_cast[2] == "sandbox-B-admin" and '"choice": "for"' in home_cast[3] and '"host": "self"' in home_cast[3]
    assert not sc.asked("/veto")


async def test_a_failed_tally_is_red_with_the_ballots_in_the_sentence(script):
    script(open_=[_open()], tally=(200, {"ballot_mode": True, "status": "FAILED", "cast": 1, "eligible": 3, "for": 1,
                                         "multi_registry_met": False}))
    r = await _run()
    assert not r.passed and "FAILED" in r.failure_detail and FID in r.failure_detail


_PASSED_TALLY = {"ballot_mode": True, "status": "PASSED", "cast": 2, "eligible": 3, "for": 2, "against": 0, "abstain": 0,
                 "quorum_met": True, "participation_met": True, "multi_registry_met": True, "two_thirds_met": True,
                 "not_counted": []}


@pytest.mark.parametrize("http,wrong", [(200, {"status": "FAILED"}), (200, {"status": "VOTING"}), (200, {"ballot_mode": False}),
                                        (200, {"multi_registry_met": False}), (200, {"cast": 1}), (500, {})],
                         ids=["failed", "still-voting", "not-a-ballot-tally", "one-registry", "one-ballot", "http-500"])
async def test_one_wrong_thing_in_the_tally_is_enough_to_turn_the_row_red(script, http, wrong):
    """Everything else right: each condition of the verdict has to hold by itself."""
    script(open_=[_open()], tally=(http, {**_PASSED_TALLY, **wrong}))
    r = await _run()
    assert not r.passed and FID in r.failure_detail, r.failure_detail


async def test_the_same_tally_with_nothing_wrong_is_green(script):
    script(open_=[_open()], tally=(200, dict(_PASSED_TALLY)))
    r = await _run()
    assert r.passed, r.failure_detail


async def test_a_home_with_members_whose_ballot_was_its_operators_is_red(script, monkeypatch):
    script(open_=[_open()], tally=(200, dict(_PASSED_TALLY)))

    async def both(rig, label):
        return {"governance_weight_mode": "member"}
    monkeypatch.setattr(drv, "target_switches", both)
    r = await _run()
    assert not r.passed and "the home's ballot was not its members' result" in r.failure_detail


async def test_a_peer_ballot_no_member_voted_in_is_not_its_members_result(script):
    script(open_=[_open()], cast=(201, {"recorded": True, "choice": "abstain",
                                        "basis": {"mode": "members", "voters": 0, "points_for": 0.0}}))
    r = await _run()
    assert not r.passed and "not its members' result" in r.failure_detail


async def test_a_second_pending_cycle_is_finished_first_and_none_is_started(script):
    sc = script(open_=[_open(fid="22222222-0000-0000-0000-000000000000", end="2026-10-05T03:00:00+00:00"),
                       _open(end="2026-10-04T03:00:00+00:00")])
    r = await _run()
    assert r.passed
    assert sc.asked(f"/federation/proposals/{FID}/tally"), "the OLDEST cycle is finished"
    assert not sc.asked("/federation/propose"), "no new cycle while another is pending"


async def test_a_peer_that_already_cast_is_not_asked_again(script):
    sc = script(open_=[_open(cast_here=True)])
    with pytest.raises(PreconditionUnmet, match="cycle_started"):
        await _run()
    assert not [c for c in sc.calls if c[1] == "/api/v1/admin/federation/ballots"]


async def test_a_developer_that_is_no_member_bonds_once_from_the_agents_own_wallet(script):
    sc = script(open_=[], can_vote=False)
    with pytest.raises(PreconditionUnmet, match="cycle_started"):
        await _run()
    bond = sc.asked("reputation-bond")
    assert len(bond) == 1 and '"funder_did": "did:theprotocol:voter"' in bond[0][3]
    assert sc.asked("/teg/treasury/fund-agent")


# -- 89-MT4: a target torn down after its run finishes the cycle it starts -------------------------------------------------

NEW_FID = "99999999-0000-0000-0000-000000000000"


@pytest.fixture()
def torn_down(script, monkeypatch):
    """The scripted rig on a torn-down target, with a record of what was written into the frames' databases."""
    def use(written=None, **kw):
        sc = script(**kw)
        monkeypatch.setenv("MCP_TESTER_EPHEMERAL_TARGET", "true")

        def psql(container, sql):
            sc.calls.append(("SQL", sql, container, None))
            return (0, f"{LID}\nUPDATE 1\n") if written is None else written
        monkeypatch.setattr(drv, "run_psql_in_db_container", psql)
        monkeypatch.setattr(drv, "REG_DB_A", "a-db")
        monkeypatch.setattr(drv, "REG_DB_B", "b-db")
        return sc
    return use


async def test_without_a_teardown_no_vote_is_ended_and_the_row_says_why(script, monkeypatch):
    monkeypatch.delenv("MCP_TESTER_EPHEMERAL_TARGET", raising=False)
    sc = script(open_=[])
    monkeypatch.setattr(drv, "run_psql_in_db_container", lambda *a: pytest.fail("a database was written"))
    with pytest.raises(PreconditionUnmet, match="cycle_started.*only where the target is torn down"):
        await _run()
    assert not sc.asked("/tally")


async def test_a_torn_down_target_ends_the_vote_and_finishes_the_cycle_it_started(torn_down):
    sc = torn_down(open_=[])
    r = await _run()
    assert r.passed, r.failure_detail
    said = "the run ended the members' vote by moving its end time in the pair's databases; the hour of waiting is not measured"
    assert said in r.description and r.last_state["waiting"] == said
    (sql,) = [c for c in sc.calls if c[0] == "SQL"]
    assert sql[2] == "a-db" and f"WHERE id = {LID} " in sql[1] and f"federation_ref LIKE '%/{NEW_FID}'" in sql[1]
    assert sql[1].startswith("UPDATE governance_proposals SET end_timestamp ")
    order = [c[1] for c in sc.calls if c[0] == "SQL" or c[1] == "/api/v1/admin/federation/ballots" or c[1].endswith("/tally")]
    assert order == [sql[1], "/api/v1/admin/federation/ballots", "/api/v1/admin/federation/ballots",
                     f"/api/v1/governance/federation/proposals/{NEW_FID}/tally"]


async def test_both_members_votes_are_ended_where_both_frames_count_members(torn_down, monkeypatch):
    sc = torn_down(open_=[])

    async def both(rig, label):
        return {"governance_weight_mode": "member"}
    monkeypatch.setattr(drv, "target_switches", both)
    sc.tally = (200, {"ballot_mode": True, "status": "PASSED", "cast": 2, "multi_registry_met": True})

    async def rest(rig, method, endpoint, **kw):
        st, body = await _Script.rest(sc, rig, method, endpoint, **kw)
        if endpoint == "/api/v1/admin/federation/ballots":
            body = {**body, "basis": {"mode": "members", "voters": 1}}
        return st, body
    monkeypatch.setattr(drv, "_rest", rest)
    r = await _run()
    assert r.passed, r.failure_detail
    assert [c[2] for c in sc.calls if c[0] == "SQL"] == ["b-db", "a-db"], "the home's vote, then the peer's"
    assert "the two members' votes by moving their end time" in r.description


async def test_a_wrong_tally_still_turns_the_row_red_on_a_torn_down_target(torn_down):
    torn_down(open_=[], tally=(200, {"ballot_mode": True, "status": "FAILED", "cast": 1, "multi_registry_met": False}))
    r = await _run()
    assert not r.passed and "FAILED" in r.failure_detail and NEW_FID in r.failure_detail


async def test_a_refused_ballot_is_red_on_a_torn_down_target(torn_down):
    torn_down(open_=[], cast=(403, {"error": "not_eligible"}))
    r = await _run()
    assert not r.passed and "was refused: HTTP 403" in r.failure_detail


@pytest.mark.parametrize("written", [(0, "UPDATE 0\n"), (2, "psql: error"), (-1, "")], ids=["no-row", "psql", "no-docker"])
async def test_a_vote_that_cannot_be_ended_is_not_measured(torn_down, written):
    sc = torn_down(written=written, open_=[])
    with pytest.raises(PreconditionUnmet, match="could not be ended early"):
        await _run()
    assert not sc.asked("/tally") and not [c for c in sc.calls if c[1] == "/api/v1/admin/federation/ballots"]


# -- 89-MT5: raised through its tool, and vetoed once it passed, only where the target is torn down ------------------------

async def test_a_torn_down_target_raises_through_the_tool_and_vetoes_what_passed(torn_down):
    sc = torn_down(open_=[])
    r = await _run()
    assert r.passed, r.failure_detail
    assert not sc.asked("/federation/propose"), "raised through the tool, not the route"
    # 91-MT: both are a developer's tools, asked on the developer's endpoint of the home under its administrator's login
    assert [(c[1], c[2]) for c in sc.calls if c[0] == "MCPARGS"] == [('{"proposal_id": 77}', "sandbox-B")]
    assert sc.vetoes == [("sandbox-B", NEW_FID)] * 2
    assert "a second veto was refused" in r.description and r.last_state["veto"]["first"] == "VETOED"


@pytest.mark.parametrize("answers,says", [
    ([({"status": "PASSED"}, None)], "did not take"),
    ([(None, "HTTP 403: not the commander")], "did not take"),
    ([({"status": "VETOED"}, None), ({"status": "VETOED"}, None)], "was not refused"),
    ([({"status": "VETOED"}, None), ({}, "HTTP 500: boom")], "was not refused"),
], ids=["still-passed", "refused", "vetoed-twice", "refused-for-another-reason"])
async def test_a_veto_that_is_not_once_turns_the_row_red(torn_down, answers, says):
    sc = torn_down(open_=[])
    sc.veto_answers = answers
    r = await _run()
    assert not r.passed and says in r.failure_detail and NEW_FID in r.failure_detail, r.failure_detail


async def test_a_refused_raise_is_said(torn_down):
    sc = torn_down(open_=[])
    sc.raised = (None, "HTTP 400: Local proposal must be PASSED")
    with pytest.raises(PreconditionUnmet, match="the elevation answered HTTP 0 .*must be PASSED"):
        await _run()
    assert not sc.vetoes and not sc.asked("/tally")


async def test_a_red_cycle_is_not_vetoed(torn_down):
    sc = torn_down(open_=[], tally=(200, {"ballot_mode": True, "status": "FAILED", "cast": 1}))
    r = await _run()
    assert not r.passed and sc.vetoes == []


async def test_a_standing_target_is_neither_raised_through_the_tool_nor_vetoed(script, monkeypatch):
    monkeypatch.delenv("MCP_TESTER_EPHEMERAL_TARGET", raising=False)
    sc = script(open_=[_open()])
    r = await _run()
    assert r.passed and sc.vetoes == [] and not [c for c in sc.calls if c[0] == "MCPARGS"]
    assert len(sc.asked("/federation/propose")) == 1


NO_MEMBERS = (422, {"error": "choice_required", "message": "this registry has no members: the operator's choice is the ballot"})
AS_OPERATOR = (201, {"recorded": True, "choice": "for", "basis": {"mode": "operator"}})


async def test_a_peer_that_counts_by_members_and_has_none_casts_its_operators_choice(script):
    sc = script(open_=[_open()], cast=[NO_MEMBERS, AS_OPERATOR])
    r = await _run()
    assert r.passed, r.failure_detail
    first, second = [c for c in sc.calls if c[1] == "/api/v1/admin/federation/ballots" and c[2] == "sandbox-A-admin"]
    assert '"choice"' not in first[3] and '"choice": "for"' in second[3]


async def test_a_home_that_counts_by_members_and_has_none_casts_its_operators_choice(script, monkeypatch):
    sc = script(open_=[_open()], home_cast=[NO_MEMBERS, AS_OPERATOR])

    async def _switches(rig, label):
        return {"governance_weight_mode": "member"}
    monkeypatch.setattr(drv, "target_switches", _switches)
    r = await _run()
    assert r.passed, r.failure_detail
    home = [c for c in sc.calls if c[1] == "/api/v1/admin/federation/ballots" and c[2] == "sandbox-B-admin"]
    assert len(home) == 2 and '"choice": "for"' in home[1][3]


async def test_any_other_422_is_still_a_refused_ballot(script):
    script(open_=[_open()], cast=[(422, {"error": "bad_host", "message": "no"}), AS_OPERATOR])
    r = await _run()
    assert not r.passed and "ballot" in r.failure_detail and "refused" in r.failure_detail
