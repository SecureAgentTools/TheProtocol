"""V0690 90-MW: the list of MCP tools that write and have no row looking at what they changed is made by a tool, again before each
release, and shows what came without a row.

tests/mcp_effect_row_survey.py makes the list (in a process of its own: it loads the request survey, which replaces httpx's send);
its rules live in tests/mcp_effect_row_rules.py and are tested here on a contracts tree of this file's own. The list is held both
ways to tests/mcp_effect_row_census.json: a writer without a row that is not on it is red and named, and a tool on it that got its
row (or a counted row, or a reason in api_tests/contracts/effect_rows.py) is red until it is taken off in the same commit.
RED on the code before: none of this existed; the first list (sessionlogs2026/handins_v0690/90-MV_WRITERS_WITHOUT_EFFECT_ROW.md)
was made by a script outside the tree.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import mcp_effect_row_rules as R  # noqa: E402

from agentvault_registry.api_tests.contracts import effect_rows as ER  # noqa: E402

CENSUS = HERE / "mcp_effect_row_census.json"

# ---- the rules, on a contracts tree of this file's own

TREE = '''
ROW = "theprotocol_toolKept"
WRAPPED, PAIRED = _t("toolWrapped"), _t("toolPaired")


def _t(name):
    return "theprotocol_" + name


async def _balance(run, who):
    return await run.call("theprotocol_toolReader", {"who": who})


async def _write_and_look(run, tool, args):
    ok, _ = await run.write(tool, args)
    after = await run.db("theprotocol_toolReader", "SELECT 1")
    if after != 1:
        run.fault(tool, "the row does not read what was asked")


async def lifecycle(env, side, run):
    await step("theprotocol_toolStepped", {})
    await effect("theprotocol_toolLooked", {}, lambda a: True)          # the answer and its check: nothing read
    await _exec_step("theprotocol_toolRead", {}, verify_against=ROW)
    await refusal_step("theprotocol_toolRefused", {})
    await effect_unmeasured("theprotocol_toolStated", "switched off here")
    await step("theprotocol_toolWithEvents", {}, expect_events=["x.made"])
    await step("theprotocol_toolNoEvents", {}, expect_events=None)
    await other("theprotocol_toolElsewhere", {})
    before = await _balance(run, side)
    ok, _ = await run.write(WRAPPED, {})
    after = await _balance(run, side)
    if after == before:
        run.fault(WRAPPED, "the balance did not move")                   # call, read, judge: an effect
    await step("theprotocol_toolJudged", {})
    _bug(outcomes, "theprotocol_toolJudged", "the answer says no")       # judged on its answer alone
    seen = await _balance(run, side)
    await step("theprotocol_toolReadFirst", {})
    _bug(outcomes, "theprotocol_toolReadFirst", "a read before the call")  # the read came first: its answer alone
    for tool, want in ((PAIRED, 1), ("theprotocol_toolPairedToo", 2)):
        await _write_and_look(run, tool, {"want": want})                 # a helper of the tester's own: call, read, judge
'''
NAMES = {f"theprotocol_{n}" for n in ("toolKept", "toolStepped", "toolLooked", "toolRead", "toolRefused", "toolStated",
                                      "toolWithEvents", "toolNoEvents", "toolElsewhere", "toolNever", "toolWrapped",
                                      "toolJudged", "toolReadFirst", "toolPaired", "toolPairedToo", "toolReader")}
READERS = {"theprotocol_toolReader"}


@pytest.fixture()
def calls(tmp_path):
    (tmp_path / "lc.py").write_text(TREE)
    (tmp_path / "mcp_contracts.py").write_text('effect("theprotocol_toolNever", {})\n')   # the contract table is not read
    return R.lifecycle_calls(NAMES, tmp_path, readers=READERS)


def kinds(calls, name):
    return {k for k, v in calls.get(f"theprotocol_{name}", {}).items() if v}


def test_each_kind_of_call_is_filed_as_what_it_is(calls):
    assert kinds(calls, "toolStepped") == {"called"}
    assert kinds(calls, "toolLooked") == {"called"}           # effect() records the answer: no read, no effect
    assert kinds(calls, "toolKept") == {"effect"}             # the read that names its row with verify_against=
    assert kinds(calls, "toolRead") == {"called"}
    assert kinds(calls, "toolRefused") == {"refusal"}
    assert kinds(calls, "toolStated") == {"unmeasured"}
    assert kinds(calls, "toolWithEvents") == {"effect"}
    assert kinds(calls, "toolNoEvents") == {"called"}
    assert kinds(calls, "toolElsewhere") == set()             # a function that is no call helper files nothing
    assert kinds(calls, "toolNever") == set()                 # nor does the contract table


def test_an_effect_is_a_judgement_after_a_read_after_the_call(calls):
    assert "effect" in kinds(calls, "toolWrapped")            # _t(...) constant, run.write, a reading function, run.fault
    assert kinds(calls, "toolJudged") == {"called", "judged"}  # judged on the answer: no effect
    assert kinds(calls, "toolReadFirst") == {"called", "judged"}
    assert kinds(calls, "toolPaired") == {"effect"}           # through the tester's own helper, from a loop's table
    assert kinds(calls, "toolPairedToo") == {"effect"}


def test_the_groups_come_in_their_order():
    none = {"effect": [], "called": [], "refusal": [], "unmeasured": []}
    g = R.group_of
    assert g("effect", none, "reason", True) == "effect"
    assert g("generic", {**none, "effect": ["x"]}, "", False) == "effect"
    for declared in ("database", "counted", "reason"):
        assert g("refusal", {**none, "called": ["x"]}, declared, True) == declared
    assert g("refusal", {**none, "called": ["x"]}, "", True) == "success answer only"
    assert g("refusal", none, "", True) == "refusal only"
    assert g("generic", {**none, "refusal": ["x"]}, "", False) == "refusal only"
    assert g("generic", none, "", True) == "stated not measured"
    assert g("skip", none, "", False) == "never called"
    assert g("none (DEFAULT_CONTRACT)", none, "", False) == "generic contract only"
    assert set(R.WITHOUT) == {"success answer only", "refusal only", "stated not measured", "never called", "generic contract only"}


# ---- the list of the whole registry

@pytest.fixture(scope="module")
def survey():
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "effect_rows.json"
        env = dict(os.environ)
        env["PYTHONPATH"] = str(HERE.parent / "src") + os.pathsep + env.get("PYTHONPATH", "")
        r = subprocess.run([sys.executable, str(HERE / "mcp_effect_row_survey.py"), str(out)],
                           env=env, cwd=str(HERE), capture_output=True, text=True, timeout=900)
        assert r.returncode == 0, f"the survey did not run:\n{r.stderr[-3000:]}"
        return json.loads(out.read_text())


def test_the_survey_finds_what_it_must(survey):
    assert len(survey) > 800, f"the survey read {len(survey)} tools: the reader is wrong, not the registry"
    t = survey["theprotocol_transferUnits"]
    assert t["writes"] and t["group"] == "effect" and any(r.startswith("POST ") for r in t["requests"])
    assert survey["theprotocol_getMyBalance"]["writes"] is False
    assert survey["theprotocol_adminGrafanaQuery"]["writes"] is True        # its annotation says destructive (90-MW)
    assert sum(1 for v in survey.values() if v["writes"]) > 300


def test_every_declared_row_and_reason_names_a_tool_that_writes(survey):
    for table in (ER.COUNTED, ER.NOT_MEASURED):
        for name, sentence in table.items():
            full = f"theprotocol_{name}"
            assert full in survey, f"{name}: no such tool"
            assert survey[full]["writes"], f"{name}: it writes nothing, so it needs no row"
            assert len(sentence.split()) >= 6, f"{name}: say what it is in a sentence"
    assert not set(ER.COUNTED) & set(ER.NOT_MEASURED)


def test_the_list_is_the_census_both_ways(survey):
    found = sorted(R.bare(n) for n, v in survey.items() if v["without"])
    census = json.loads(CENSUS.read_text())["without"]
    new = sorted(set(found) - set(census))
    gone = sorted(set(census) - set(found))
    assert not new, f"{len(new)} tool(s) write and have no row that looks at their effect: {', '.join(new)}"
    assert not gone, f"{len(gone)} tool(s) got a row (or a counted row, or a reason): take them off {CENSUS.name}: {', '.join(gone)}"
    assert census == sorted(census)
