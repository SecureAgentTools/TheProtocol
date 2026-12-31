"""V0670 70-T4 (Guild gwo_463471027cc8a8e09eadf902): the MCP tester's area map, and scoped runs as easy as the whole flow.

The map (api_tests/contracts/lifecycle_areas.py) names V0669's six areas exactly and one more area for every other lifecycle; a lifecycle that no area names
fails here, so a new lifecycle is placed in the commit that adds it. A scoped run (MCP_LIFECYCLE_AREAS=5,6) narrows only the lifecycle phase of the flow;
the rows of an area are the rows its lifecycles wrote, recorded by the lifecycle phase (RecordingOutcomes), so a scoped run and a whole run hold the same
rows for those areas. RED before: the module, the recording and the flow's switch did not exist.
"""
from __future__ import annotations

import asyncio
import inspect

import pytest

import agentvault_registry.main  # noqa: F401  (pins the import to THIS tree)
from agentvault_registry.api_tests.categories.flow_mcp_lifecycle import test_flow_mcp_lifecycle as F
from agentvault_registry.api_tests.contracts import lifecycle_areas as A
from agentvault_registry.api_tests.contracts.mcp_lifecycles import LIFECYCLES

# V0669's six areas as its scoped run named them (scratchpad/mcpsel/run_selected.py AREAS): pinned, so the map cannot drift from what the card said
V0669_AREAS = {
    "1": ["earned_code_changes"],
    "2": ["mcp_protocol_conformance", "agent_card_reads"],
    "3": ["earned_guild_local", "earn_guild_order_room", "dispute_paths", "earned_disputes"],
    "4": ["earn_workflow_templates", "earned_contracts", "contract_safe_paths", "contract_submit_paths"],
    "5": ["chat_requests_blocks_and_leave", "earn_chat_tools_v0652", "earn_chat_approvals"],
    "6": ["organization_full_crud", "org_team_full_crud", "org_assign_unassign", "org_member_invite", "earn_org"],
}
# lifecycles of other V0670 orders that are placed before they merge (an area may name a lifecycle the registry does not hold yet)
V0670_PLACED = {"earned_contract_template_purchase": "4", "earned_guild_org_door": "6", "earned_code_distributions": "1"}
# V0682 82-SL: the lifecycles that measure the workflow and acceptance tools join the area whose sources they are (area 4 proves
# {routers,services}/workflow*.py and {routers,services}/acceptance*.py), so a scoped run of a change there runs them
V0682_PLACED = {"earn_agent_workflows": "4", "earn_acceptance_tests": "4"}
# V0689: the lifecycles that measure the room-roles, status and presence tools join the area whose sources they are (area 5: {routers,services}/chat*.py
# and mcp/tools_presence.py), the backlog's to area 3 ({routers,services}/backlog*.py), and the swarm scanner's and the
# finding's to area 13 (routers/admin_health.py, where their routes are); the funds hold's to area 8 (routers/enforcement_admin.py)
V0689_PLACED = {"earn_chat_room_roles": "5", "earn_agent_presence": "5", "earn_backlog": "3",
               "earn_swarm_scanner": "13", "earn_forensic_finding": "13", "earn_funds_hold": "8",
               # 89-MT5: the quantum test named for an order joins area 4, whose sources hold routers/quantum_acceptance.py
               "earn_quantum_acceptance": "4",
               "earn_reads_money": "7", "earn_reads_accounts": "9", "earn_reads_federation": "11",
               "earn_reads_workers": "13", "earn_reads_events": "13",
               "earn_reads_health": "13", "earn_reads_simulator": "13", "earn_reads_tester_views": "13", "earn_reads_tools_mail": "13", "earn_reads_canaries": "13", "earn_reads_worker_events": "13", "earn_reads_operations": "13", "earn_reads_proxies": "13", "earn_reads_computed": "13",
               "earn_writes_admin": "8",
               "earn_writes_account": "9", "earn_writes_agent": "8", "earn_writes_money": "7",
               # 89-MT6: moves and private money reads join area 7, rights (keys, tokens, review grants) area 9
               "earn_compared_money": "7", "earn_compared_private": "7", "earn_compared_rights": "9",
               "earn_compared_trade": "7", "earn_compared_reads": "7", "earn_compared_access": "9",
               "earn_compared_market": "7", "earn_compared_held": "7",
               "earn_compared_doors": "9", "earn_compared_mine": "9",
               "earn_compared_limits": "7",
               # 90-MT: the V0690 tools batch joins area 5, whose sources hold the chat inbox, a thread's files and the support pictures
               "earn_v0690_tools": "5",
               # 90-MW: an offer refused or withdrawn and a milestone rejected join area 4 ({routers,services}/contract*.py), the
               # sign-out everywhere area 8 (routers/onboarding.py, services/agent_sign_out.py)
               "earn_v0690_mw_contracts": "4", "earn_v0690_mw_sign_out": "8",
               # 91-WR: the rounds of changes join area 3, whose sources hold services/work_steps.py and routers/guild*.py
               "earn_work_rounds": "3",
               # 91-OR: what can happen to an open order joins area 3, whose sources hold routers/guild*.py; its walk across
               # to the peer network area 11, with the other guild bid across
               "earn_open_order": "3", "earn_open_order_across": "11",
               # 91-MT: 91-IN's plan tools join area 5 with the other chat approvals
               "earn_chat_plans": "5",
               # 91-CP: the ways out of a dispute and a payment that is collected, contracts first
               "earn_ways_91cp": "4"}


def test_v0669s_six_areas_are_kept_exactly_and_v0670s_lifecycles_only_added():
    for aid, names in V0669_AREAS.items():
        have = list(A.BY_ID[aid].lifecycles)
        assert have[:len(names)] == names, aid
        assert set(have[len(names):]) <= {n for n, a in {**V0670_PLACED, **V0682_PLACED, **V0689_PLACED}.items() if a == aid}, (aid, have)


def test_every_lifecycle_of_the_registry_is_in_exactly_one_area():
    assert A.unnamed(LIFECYCLES) == [], "a lifecycle no area names: place it in lifecycle_areas.AREAS in the commit that adds it"
    assert A.duplicated() == []
    named = {n for a in A.AREAS for n in a.lifecycles}
    assert {lc["name"] for lc in LIFECYCLES} <= named
    assert len(LIFECYCLES) == len({lc["name"] for lc in LIFECYCLES}), "lifecycle names are unique"
    # what an area names that the registry does not hold is only a lifecycle another order adds (V0670_PLACED): nothing is named by typo
    assert named - {lc["name"] for lc in LIFECYCLES} <= set(V0670_PLACED)


def test_CONTROL_a_lifecycle_no_area_names_fails_the_check_and_a_scoped_run():
    ghost = {"name": "earned_a_lifecycle_nobody_placed", "runner": None}
    assert A.unnamed([*LIFECYCLES, ghost]) == ["earned_a_lifecycle_nobody_placed"]
    with pytest.raises(ValueError, match="no area names"):
        A.selected([*LIFECYCLES, ghost], "5")
    # a whole run is never refused for it: it runs every lifecycle as before
    assert len(A.selected([*LIFECYCLES, ghost], "all")) == len(LIFECYCLES) + 1


def test_parse_selection_and_the_loud_refusals():
    assert A.parse_areas(None) == list(A.ALL_IDS) == A.parse_areas("") == A.parse_areas("all")
    assert A.parse_areas("6, 5,6") == ["6", "5"]
    with pytest.raises(ValueError, match="no such area: 99"):
        A.parse_areas("5,99")


def test_selected_is_the_whole_registry_by_default_and_the_named_areas_in_registry_order(monkeypatch):
    monkeypatch.delenv(A.ENV_NAME, raising=False)
    assert [lc["name"] for lc in A.selected(LIFECYCLES)] == [lc["name"] for lc in LIFECYCLES]
    monkeypatch.setenv(A.ENV_NAME, "5,6")
    got = [lc["name"] for lc in A.selected(LIFECYCLES)]
    want = set(A.lifecycle_names(["5", "6"]))
    assert got == [lc["name"] for lc in LIFECYCLES if lc["name"] in want]
    assert len(got) == len(want & {lc["name"] for lc in LIFECYCLES}) and got, "both areas' lifecycles, nothing else"


def test_the_flow_asks_the_map_at_its_lifecycle_phase_and_returns_the_owners():
    src = inspect.getsource(F)
    assert "lifecycle_areas.selected(LIFECYCLES)" in src and "RecordingOutcomes()" in src and "lifecycle_areas.running(" in src
    assert '"lifecycle_row_owners": ' in src or "OWNERS_KEY" in src, "the owners reach the flow's values"


# ── the recording ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_recording_notes_the_running_lifecycle_under_the_phases_concurrency():
    out = A.RecordingOutcomes()

    async def lifecycle(name, keys, delay):
        with A.running(name):
            for k in keys:
                await asyncio.sleep(delay)
                out[k] = {"healthy": True}
            out.setdefault(f"{name}-extra", {"healthy": True})
            out.update({f"{name}-bulk": {"healthy": True}})

    async def main():
        await asyncio.gather(lifecycle("alpha", ["a1", "a2", "a3"], 0.002), lifecycle("beta", ["b1", "b2", "b3"], 0.003))
    asyncio.run(main())
    assert {k: v for k, v in out.owners.items() if k.startswith("a")} == {"a1": ["alpha"], "a2": ["alpha"], "a3": ["alpha"], "alpha-extra": ["alpha"], "alpha-bulk": ["alpha"]}
    assert {k: v for k, v in out.owners.items() if k.startswith("b")} == {"b1": ["beta"], "b2": ["beta"], "b3": ["beta"], "beta-extra": ["beta"], "beta-bulk": ["beta"]}
    out["outside"] = {}
    assert "outside" not in out.owners, "a write outside any lifecycle belongs to none"


def test_a_key_two_lifecycles_wrote_is_owned_by_both_and_its_row_is_in_both_areas():
    out = A.RecordingOutcomes()
    with A.running("organization_full_crud"):          # area 6
        out["theprotocol_getOrganizationTeam"] = {"healthy": True}
    with A.running("owner_scoping"):                   # area 13
        out["theprotocol_getOrganizationTeam"] = {"healthy": True}
    assert out.owners["theprotocol_getOrganizationTeam"] == ["organization_full_crud", "owner_scoping"]
    result = {"results": [_row("theprotocol_getOrganizationTeam")], "flow_values": {A.OWNERS_KEY: {k: list(v) for k, v in out.owners.items()}}}
    got = A.rows_by_area(result, ["6", "13", "5"])
    assert [k for _s, k, _w in got["6"]] == ["theprotocol_getOrganizationTeam"] and [k for _s, k, _w in got["13"]] == ["theprotocol_getOrganizationTeam"]
    assert got["5"] == []


def test_the_recording_is_a_plain_dict_for_the_lifecycles_that_read_it_and_pop_from_it():
    out = A.RecordingOutcomes()
    with A.running("x"):
        out["k"] = {"healthy": True}
        assert isinstance(out, dict) and "k" in out and out.get("k") == {"healthy": True} and len(out) == 1
        assert out.pop("k") == {"healthy": True} and out.pop("k", None) is None
    assert "k" not in out.owners


# ── the report ────────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def _row(key, healthy=True, skip=None, error=None):
    return {"name": f"MCP tool: {key} (tier=2)", "healthy": healthy, "error": error,
            "responseData": {"tool": key, "skip_reason": skip}}


RESULT = {
    "results": [
        _row("theprotocol_guildOrgPost"), _row("theprotocol_guildOrgVerify", healthy=False, error="BUG-FIND: guildOrgVerify: status 'open'"),
        _row("theprotocol_guildOrgDisputePayout", healthy=False, skip="NOT MEASURED: a worker on another registry"),
        _row("theprotocol_sendChatMessage"), _row("theprotocol_getMyBalance"), _row("guild_org: every order ends settled or cancelled"),
    ],
    "flow_values": {"passed": 4, "skipped": 1, "failed": 1, "tier_drift": 0, "contract_gap": 0, "auth_matrix_violations": 0, "wall_s": 12.3,
                    A.OWNERS_KEY: {"theprotocol_guildOrgPost": "earned_guild_org_door", "theprotocol_guildOrgVerify": "earned_guild_org_door",
                                   "theprotocol_guildOrgDisputePayout": "earned_guild_org_door", "guild_org: every order ends settled or cancelled": "earned_guild_org_door",
                                   "theprotocol_sendChatMessage": "earn_chat_tools_v0652"}},
}


def test_rows_by_area_are_the_rows_the_areas_lifecycles_wrote_and_nothing_else():
    got = A.rows_by_area(RESULT, ["5", "6"])
    assert [(s, k) for s, k, _w in got["6"]] == [("healthy", "theprotocol_guildOrgPost"), ("failed", "theprotocol_guildOrgVerify"),
                                                 ("not measured", "theprotocol_guildOrgDisputePayout"), ("healthy", "guild_org: every order ends settled or cancelled")]
    assert [(s, k) for s, k, _w in got["5"]] == [("healthy", "theprotocol_sendChatMessage")]
    assert "theprotocol_getMyBalance" not in {k for rows in got.values() for _s, k, _w in rows}, "a row no lifecycle of these areas wrote is in neither"


def test_the_report_counts_each_state_names_the_reasons_and_ends_with_the_flows_verdict_line():
    text = A.render_report(RESULT, ["5", "6"], target="sbx-alpha")
    assert "Area 6: Organizations: 2 healthy, 1 failed, 1 not measured" in text
    assert "Area 5: Rooms and chat: 1 healthy, 0 failed, 0 not measured" in text
    assert "failed: theprotocol_guildOrgVerify | BUG-FIND" in text and "not measured: theprotocol_guildOrgDisputePayout | NOT MEASURED: a worker" in text
    last = text.splitlines()[-1]
    assert last == ("Done. passed=4 skipped=1 failed=1 tier_drift=0 contract_gap=0 auth_matrix_violations=0 cross_frame_drift=0 latency_regressions=0 "
                    "wrapper_drift=0 bug_finds=1 wall=12.3s")


def test_CONTROL_an_area_whose_lifecycles_wrote_no_row_says_so_and_is_not_a_pass():
    text = A.render_report(RESULT, ["1"])
    assert "Area 1: Code changes: 0 healthy, 0 failed, 0 not measured" in text and "NO ROW" in text


def test_the_verdict_line_matches_the_routers_own_run_log_line():
    from agentvault_registry.routers import mcp_tester
    src = inspect.getsource(mcp_tester)
    for field in ("passed=", "skipped=", "failed=", "tier_drift=", "contract_gap=", "auth_matrix_violations=", "cross_frame_drift=", "latency_regressions=",
                  "wrapper_drift=", "bug_finds=", "wall="):
        assert field in src and field in A.verdict_line({}), field


# ── the command ───────────────────────────────────────────────────────────────────────────────────────────────────────────────────

def test_the_command_lists_dry_runs_and_refuses_a_wrong_area_without_running_anything(capsys, monkeypatch):
    from agentvault_registry.api_tests import run_areas as R
    ran = []

    async def boom(areas_text):
        ran.append(areas_text)
        raise AssertionError("a listing or a dry run never starts the flow")
    monkeypatch.setattr(R, "_run_flow", boom)
    assert R.main(["--list"]) == 0
    out = capsys.readouterr().out
    assert "1: Code changes: earned_code_changes" in out and "13:" in out
    assert R.main(["--areas", "5,6", "--dry"]) == 0
    out = capsys.readouterr().out
    assert "areas 5, 6:" in out and "earn_chat_tools_v0652" in out and "earn_org" in out and "earned_code_changes" not in out
    assert R.main(["--areas", "5,99"]) == 2
    assert "no such area: 99" in capsys.readouterr().err
    assert ran == []


def test_the_command_runs_the_flow_with_the_areas_prints_the_report_and_exits_on_a_failed_row(capsys, monkeypatch, tmp_path):
    from agentvault_registry.api_tests import run_areas as R
    seen = {}

    async def flow(areas_text):
        seen["areas"] = areas_text
        return RESULT
    monkeypatch.setattr(R, "_run_flow", flow)
    out_file = tmp_path / "r.json"
    code = R.main(["--areas", "6,5", "--out", str(out_file)])
    text = capsys.readouterr().out
    assert seen["areas"] == "6,5" and code == 1, "area 6 holds a failed row"
    assert "Area 6: Organizations: 2 healthy, 1 failed, 1 not measured" in text and text.strip().splitlines()[-1].startswith("Done. passed=4")
    assert "outside the named areas" not in text, "every failed row the verdict counts is a row of the areas"
    assert out_file.exists()


# V0682 82-SR follow-up (session-lead, work room seq 5118): the exit follows the verdict. A failed row fails the run wherever it sits: the flow's setup and its
# contract sweep run whole, so a whole run fails on such a row, and a scoped run must too. The run says how many failed rows lie outside the named areas.
OUTSIDE = ("the verdict counts failed=1 and the areas' rows 0 failed: at least 1 failed row(s) are outside the named areas (the flow's setup and contract "
           "sweep run whole, as in a whole run), and they fail this run as they fail a whole run")


def _clean(result):
    rows = [r for r in result["results"] if r.get("healthy") or (r.get("responseData") or {}).get("skip_reason")]
    return {**result, "results": rows, "flow_values": {**result["flow_values"], "failed": 0}}


def test_a_failed_row_outside_the_named_areas_fails_the_scoped_run_as_it_fails_a_whole_run(capsys, monkeypatch):
    from agentvault_registry.api_tests import run_areas as R
    got = {"result": RESULT}

    async def flow(areas_text):
        return got["result"]
    monkeypatch.setattr(R, "_run_flow", flow)
    code = R.main(["--areas", "5"])                         # area 5's one row is healthy; area 6's failed row is in the verdict
    text = capsys.readouterr().out
    assert "Area 5: Rooms and chat: 1 healthy, 0 failed, 0 not measured" in text
    assert code == 1, "the verdict counts a failed row outside area 5"
    assert text.strip().splitlines()[-1] == OUTSIDE
    got["result"] = _clean(RESULT)                         # the same run with no failed row anywhere: green
    code = R.main(["--areas", "5"])
    text = capsys.readouterr().out
    assert code == 0 and "outside the named areas" not in text and text.strip().splitlines()[-1].startswith("Done. passed=4 skipped=1 failed=0")


def test_CONTROL_a_verdict_that_counts_no_failed_value_leaves_the_exit_to_the_areas_rows(capsys, monkeypatch):
    """A result whose flow values carry no failed count (none is read as a number) exits on the areas' rows alone, and says nothing more."""
    from agentvault_registry.api_tests import run_areas as R
    fv = {k: v for k, v in RESULT["flow_values"].items() if k != "failed"}

    async def flow(areas_text):
        return {**RESULT, "flow_values": fv}
    monkeypatch.setattr(R, "_run_flow", flow)
    assert R.main(["--areas", "5"]) == 0 and "outside the named areas" not in capsys.readouterr().out
    assert R.main(["--areas", "6"]) == 1
