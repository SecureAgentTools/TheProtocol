"""89-MT12: one guard where the MCP tester starts a flow (contracts/flow_guard.py).

A flow whose row says "makes": True starts only where the target itself states "sandbox", asked once per run; elsewhere
its own row says NOT MEASURED with the reason and the flow is never called. A flow that only reads starts everywhere.
Every place that starts a flow goes through the guard: no code of the tester calls a runner past it.

Red before: contracts/flow_guard.py does not exist, and the five places call lc["runner"] themselves.
"""
from __future__ import annotations

import ast
import asyncio
import pathlib
from types import SimpleNamespace

from agentvault_registry.api_tests.contracts import flow_guard as G
from agentvault_registry.api_tests.contracts.earned_ad_pair_last import PHASE8_PREFIXES, phase8_rows
from agentvault_registry.api_tests.categories.flow_mcp_lifecycle import test_flow_mcp_lifecycle as F

TESTER = pathlib.Path(G.__file__).resolve().parents[1]          # api_tests/
FLOW_FILE = TESTER / "categories" / "flow_mcp_lifecycle" / "test_flow_mcp_lifecycle.py"
PAIR_LAST = TESTER / "contracts" / "earned_ad_pair_last.py"


class Target:
    """A target's MCP bridge as the guard sees it: the config tool's answer, and every call counted."""

    def __init__(self, cfg=None, ok=True, code=200, raises=None):
        self.cfg, self.ok, self.code, self.raises, self.calls = cfg, ok, code, raises, []

    async def rpc(self, tool, args, jwt="", timeout=20):
        self.calls.append(tool)
        await asyncio.sleep(0)                         # a real ask yields, so flows started together overlap
        if self.raises:
            raise self.raises
        return self.ok, ({"cfg": self.cfg} if self.ok else {}), self.code

    @staticmethod
    def parse(body):
        return body.get("cfg")


def _flow(name, makes, ran):
    async def runner(rpc, parse, bag, outcomes):
        ran.append(name)
        outcomes[f"theprotocol_{name}"] = {"healthy": True}
    row = {"name": name, "runner": runner}
    if makes is not None:
        row[G.MAKES] = makes
    return row


def _start_all(target, flows, bag=None):
    bag = bag or SimpleNamespace(developer_jwt="jwt-of-the-run")
    outcomes = {}

    async def go():
        return await asyncio.gather(*(G.start(f, target.rpc, target.parse, bag, outcomes) for f in flows))
    return asyncio.run(go()), outcomes, bag


def test_a_flow_that_makes_is_not_started_where_the_target_states_production():
    ran = []
    target = Target({"environment": "production"})
    (made, read), outcomes, _ = _start_all(target, [_flow("maker", True, ran), _flow("reader", None, ran)])
    assert ran == ["reader"], "the maker was called on a target that states production"
    assert made[0] is False and read == (True, "")
    row = outcomes["flow: maker"]
    assert row["healthy"] is False and row["tool_name"] == "flow: maker" and row["contract_tier"] == G.TIER
    assert row["skip_reason"].startswith("NOT MEASURED: not started:") and "'production'" in row["skip_reason"]
    assert made[1] == row["skip_reason"][len("NOT MEASURED: "):]
    assert "theprotocol_maker" not in outcomes and outcomes["theprotocol_reader"] == {"healthy": True}


def test_on_a_target_that_states_sandbox_every_flow_starts():
    ran = []
    answers, outcomes, _ = _start_all(Target({"environment": "sandbox"}),
                                      [_flow("maker", True, ran), _flow("reader", None, ran), _flow("said_no", False, ran)])
    assert sorted(ran) == ["maker", "reader", "said_no"] and all(a == (True, "") for a in answers)
    assert not [k for k in outcomes if k.startswith(G.ROW_PREFIX)]


def test_the_target_is_asked_once_per_run_however_many_start_at_once():
    ran = []
    target = Target({"environment": "sandbox"})
    _answers, _outcomes, bag = _start_all(target, [_flow(f"maker{i}", True, ran) for i in range(6)])
    assert target.calls == [G.CONFIG_TOOL] and len(ran) == 6
    _start_all(target, [_flow("later", True, ran)], bag=bag)              # a later phase of the same run
    assert target.calls == [G.CONFIG_TOOL] and ran[-1] == "later"


def test_a_flow_that_only_reads_never_asks():
    target = Target({"environment": "production"})
    _start_all(target, [_flow("reader", None, [])])
    assert target.calls == []


def test_what_is_no_answer_starts_nothing_that_makes():
    for target, words in ((Target(ok=False, code=503), "could not be read (HTTP 503)"),
                          (Target(raises=TimeoutError()), "could not be read (TimeoutError)"),
                          (Target({"name": "a release before V0644"}), "states no environment"),
                          (Target({"environment": "Sandbox"}), "'Sandbox', not 'sandbox'")):
        ran = []
        _answers, outcomes, _ = _start_all(target, [_flow("maker", True, ran)])
        assert ran == [] and words in outcomes["flow: maker"]["skip_reason"], (words, outcomes)


def _runner_calls(path):
    """Calls of the form X["runner"](...) in a file: a flow started past the guard."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Subscript)
            and isinstance(n.func.slice, ast.Constant) and n.func.slice.value == "runner"]


def _guard_starts(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and n.func.attr == "start" and isinstance(n.func.value, ast.Name) and n.func.value.id == "flow_guard"]


def test_every_place_that_starts_a_flow_goes_through_the_guard():
    past = {str(p.relative_to(TESTER)): _runner_calls(p) for p in sorted(TESTER.rglob("*.py")) if p.name != "flow_guard.py"}
    past = {k: v for k, v in past.items() if v}
    assert not past, f"these start a flow past the guard (call its runner themselves): {past}"
    assert len(_guard_starts(FLOW_FILE)) == 4, "the public and admin lifecycles, and both on a cloud operator"
    assert len(_guard_starts(PAIR_LAST)) == 1, "the pair's last step"


def test_the_search_for_a_runner_call_finds_one(tmp_path):
    bad = tmp_path / "bad.py"
    bad.write_text("async def go(lc, rpc, parse, bag, out):\n    await lc['runner'](rpc, parse, bag, out)\n", encoding="utf-8")
    assert _runner_calls(bad) == [2]


def test_the_cloud_operator_run_names_a_flow_it_did_not_start():
    src = FLOW_FILE.read_text(encoding="utf-8")
    assert '_cop_lc_not_run[str(lc.get("name"))] = why' in src


def test_the_guards_row_is_kept_by_every_sweep_and_by_the_last_step():
    row = {"tool_name": "flow: maker", "healthy": False, "skip_reason": "NOT MEASURED: not started: x"}
    assert G.ROW_PREFIX in F._SYNTHETIC_ROW_PREFIXES and G.ROW_PREFIX in PHASE8_PREFIXES
    kept = F.kept_lifecycle_rows({"flow: maker": row}, set(), set(), lambda name: False, lambda name: None)
    assert kept == [("flow: maker", row)]
    assert phase8_rows({"flow: maker": row}, set()) == [("flow: maker", row)]


def test_a_flow_not_started_leaves_no_row_under_a_tools_name():
    """The sweeps count a tool as decided by a flow only where a row stands under the tool's own name; a flow that was
    not started writes its own row alone, so each of its tools is judged by its own contract and counted there."""
    _answers, outcomes, _ = _start_all(Target({"environment": "production"}), [_flow("maker", True, [])])
    assert list(outcomes) == ["flow: maker"]
    src = FLOW_FILE.read_text(encoding="utf-8").splitlines()
    marks = [i for i, line in enumerate(src) if '_decided_by["lifecycle"] += 1' in line]
    assert marks, "the sweep no longer counts what a flow decided: read this test again"
    for i in marks:
        assert "if tool_name in lifecycle_outcomes" in " ".join(src[max(0, i - 2):i]), src[i - 2:i + 1]


def test_a_guard_row_counts_as_no_explicit_contract():
    """explicit_contracts counts the rows that carry a contract of their own; the guard's row is a flow not started."""
    src = FLOW_FILE.read_text(encoding="utf-8")
    blocks = [src[i:i + 1200] for i in range(len(src)) if src.startswith(("for _lname, _d in kept_lifecycle_rows(",
                                                                           "for _lname, _d in _last.phase8_rows("), i)]
    assert len(blocks) == 5, len(blocks)
    for b in blocks:
        assert "has_explicit_contract=not _lname.startswith(flow_guard.ROW_PREFIX)" in b.split("args_used=", 1)[0], b[:200]
