"""The treaty suite's flow (87-TS): the federation suite between two networks that hold a treaty.

It is offered only where this console's registry has a treaty with a network whose root the console names as a test root
(MCP_TESTER_TEST_GENESIS), and never on production. The relation is read from the two public cards, never from a setting. Every check of the
suite that uses both sides carries one mark (treaty_marks.json); the checks marked works or own run as they are, the refused table is run
row by row (refused.py, rows.py), the others are counted under their mark with their reason. Nothing that could not be measured is counted as
passed, and the exit code is 0 only when nothing failed and nothing is left unmeasured.

What the registry's own database and the other network's certificate are needed for (the doors, what arrives, what stays) runs from the host:
the console holds no Docker socket. Those parts report into the same page through `host_verdicts` when the host side is run with this flow.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from agentvault_registry.api_tests.federation_suite import runner as fed_runner
from agentvault_registry.api_tests.federation_suite import own_developer, throwaways
from agentvault_registry.api_tests.federation_suite.decorator import REGISTRY
from agentvault_registry.api_tests.federation_suite.rig import SANDBOX_REGISTRIES, FederationTestRig

from . import marks as mk
from . import fixtures, life, open_acts, refused, relation, rows
from . import report as rp
from .sides import Side

logger = logging.getLogger(__name__)

FLOW_NAME = "flow_treaty_suite_complete"


def _flow_result(verdicts: List[rp.Verdict], *, header: Dict[str, str], problems: Dict[str, List[str]], error: Optional[str] = None,
                 wall_s: float = 0.0, candidate_count: int = 0, fixture_report: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    c = rp.counts(verdicts)
    code = rp.exit_code(verdicts) if not error else 1
    if any(problems.values()):
        code = 1
    total = len(rp.checks_of(verdicts))
    passed = c["works"] + c["own"] + c["refused_as_expected"] + c["one_network"]
    text = rp.render(verdicts, header=header, problems=problems)
    results = [{
        "step": i + 1, "name": f"treaty_suite: {v.kind}/{v.id}", "path": "/admin/api-test/test-flow", "method": "POST", "authRequired": "developer",
        "healthy": v.outcome != rp.FAILED and v.outcome != rp.NOT_MEASURED, "statusCode": 200 if v.outcome != rp.NOT_MEASURED else 0,
        "responseData": v.as_dict(), "error": (v.got if v.outcome == rp.FAILED else (v.reason if v.outcome == rp.NOT_MEASURED else None)),
        "expected_failure": v.outcome in (rp.NOT_MEASURED, rp.ONE_NETWORK), "expected_red": False,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    } for i, v in enumerate(verdicts)]
    return {
        "flow_name": FLOW_NAME,
        "success": code == 0,
        "total_steps": total,
        "successful_steps": passed,
        "error": error,
        "results": results,
        "flow_values": {
            "summary": {
                "total": total, "passed": passed, "failed": c["failed"], "skipped": c["not_measured"], "errored": 0, "vacuous": 0,
                "pass_pct": round(100.0 * passed / total, 2) if total else 0.0, "skip_census": {"not_measured": c["not_measured"]},
                "skips_ok": c["not_measured"] == 0, "skip_complaints": [], "counts": c,
            },
            "report": text, "exit_code": code, "header": header, "problems": problems,
            "candidate_count": candidate_count, "registered_total": len(REGISTRY), "wall_s": round(wall_s, 1),
            "fixtures": fixture_report or {},
        },
    }


def _refusal(why: str, header: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """The run did not start: the flow says why and counts nothing as passed."""
    logger.warning("[TreatySuite] not run: %s", why)
    return _flow_result([], header=header or {}, problems={}, error=f"treaty suite NOT run: {why}")


async def _card(side: Side) -> Optional[Dict[str, Any]]:
    a = await side.rest("GET", "/.well-known/registry-card.json")
    return a.body if (a.status == 200 and isinstance(a.body, dict)) else None


def _name_side(side: Side, card: Dict[str, Any]) -> None:
    ident = card.get("identity") if isinstance(card.get("identity"), dict) else {}
    side.name = str(ident.get("display_name") or ident.get("registry_name") or side.key)
    side.base_url = str(ident.get("public_url") or ident.get("base_url") or side.base_url or "").rstrip("/")
    side.names = [x for x in (ident.get("registry_name"), ident.get("trust_domain"), relation.root_of(card)) if x]


def _outcome_verdict(spec: Any, outcome: Any, mark: str) -> rp.Verdict:
    cid = mk.check_id(spec)
    state = outcome.state
    if state == "passed":
        return rp.Verdict(cid, "check", rp.PASSED, mark=mark)
    if state in ("skipped", "vacuous"):
        why = outcome.skip_reason or ("it passed on nothing: no leg observed anything" if state == "vacuous" else "skipped")
        return rp.Verdict(cid, "check", rp.NOT_MEASURED, mark=mark, reason=f"{why} ({outcome.skip_code or state})")
    return rp.Verdict(cid, "check", rp.FAILED, mark=mark, expected="the check as the federation suite states it (it passes as it is)",
                      got=str(outcome.failure_detail or outcome.error_repr or state)[:600])


PHASES = ("standing", "acts_off", "ended", "reopened", "state")


async def _state_row(a: Side, b: Side, card_a: Dict[str, Any], card_b: Dict[str, Any]) -> rp.Verdict:
    """The partners page of both registries, read into the numbers that must come back after a life run (never counted)."""
    state: Dict[str, Any] = {}
    for side, other in ((a, card_b), (b, card_a)):
        ans = await side.rest("GET", "/api/v1/admin/federation/partners")
        state[side.key] = life.state_of(ans.body if ans.status == 200 else None, relation.root_of(other) or "")
    return rp.Verdict("life/state", rp.DATA, rp.PASSED, extra={"state": state})


async def run_treaty_suite(*, checks: bool = True, run_rows: bool = True, names: Optional[List[str]] = None,
                           host_verdicts: Optional[List[rp.Verdict]] = None, phase: str = "standing", fixtures_on: bool = True) -> Dict[str, Any]:
    """The whole flow. `checks` and `run_rows` select the two halves (a gate may run one); `names` limits the checks run to those ids;
    `host_verdicts` are the doors, arrivals and stays the host side measured (they join the page).

    `phase` is for the life run (--life, once per release): `standing` (the default: the treaty as it is), `acts_off` and `reopened` (the same
    rows, the switches read as they are then), `ended` (every row is expected REFUSED, the plain payment included; the treaty need not read
    active) and `state` (no rows: only the partners page of both registries). `fixtures_on` False leaves the fixtures out (the life run
    searches no values)."""
    if phase not in PHASES:
        return _refusal(f"unknown phase {phase!r}; the phases are {', '.join(PHASES)}")
    ended = phase == "ended"
    if ended or phase == "state":
        checks = False                          # the checks work only on an active treaty; after the end nothing of them is meant to run
    fed_runner._discover_tests()
    specs = list(REGISTRY)
    marks = mk.load_marks()
    problems = mk.problems(specs, SANDBOX_REGISTRIES, marks)

    rig = FederationTestRig()
    a = Side(rig, key="A", admin="sandbox-A-admin", agent_label="sandbox-A")
    b = Side(rig, key="B", admin="sandbox-B-admin", agent_label="sandbox-B")
    card_a, card_b = await _card(a), await _card(b)
    if card_a is None or card_b is None:
        return _refusal("a registry's public card could not be read: " + ", ".join(
            n for n, c in (("side A", card_a), ("side B", card_b)) if c is None))
    _name_side(a, card_a)
    _name_side(b, card_b)

    from agentvault_registry.services import mcp_tester_targets as tt
    ok, why = relation.offered(card_a, card_b, tt.test_genesis_domains(), ended=ended or phase == "state")
    header = {"side A": f"{a.name} ({relation.root_of(card_a)})", "side B": f"{b.name} ({relation.root_of(card_b)})",
              "relation": relation.relation(card_a, card_b)[1], "treaty": relation.treaty_between(card_a, card_b)[1], "phase": phase}
    if not host_verdicts:       # a console run: it has no Docker socket, so the page says what only the host can measure
        header["not measured by this run"] = "the doors, what arrives, what stays and the lost answer (89-VL): they need the host"
    if not ok:
        return _refusal(why, header)
    if phase == "state":
        return _flow_result([await _state_row(a, b, card_a, card_b)], header=header, problems={}, wall_s=0.0)

    t0 = time.time()
    by_mark = mk.split(specs, marks)
    verdicts: List[rp.Verdict] = []
    candidates = [s for s in by_mark.get(mk.WORKS, []) + by_mark.get(mk.OWN, []) if (not names or mk.check_id(s) in names)]
    for s in by_mark.get(mk.ONE_NETWORK, []):
        if not names or mk.check_id(s) in names:
            verdicts.append(rp.Verdict(mk.check_id(s), "check", rp.ONE_NETWORK, mark=mk.ONE_NETWORK, reason=marks[mk.check_id(s)]["reason"],
                                       extra={"doors": mk.doors_of(marks, mk.check_id(s))}))
    for s in by_mark.get(mk.NOT_MEASURED, []):
        if not names or mk.check_id(s) in names:
            verdicts.append(rp.Verdict(mk.check_id(s), "check", rp.NOT_MEASURED, mark=mk.NOT_MEASURED, reason=marks[mk.check_id(s)]["reason"]))

    if checks and candidates:
        pre = await fed_runner._preflight_credentials(rig, candidates)
        if pre is not None:
            return _refusal("credential preflight failed: " + str(pre.get("error")), header)
        outcomes = await fed_runner.execute_all(candidates, rig, fed_runner._fed_concurrency())
        for s, o in zip(candidates, outcomes):
            verdicts.append(_outcome_verdict(s, o, marks[mk.check_id(s)]["mark"]))
    elif candidates:
        for s in candidates:
            verdicts.append(rp.Verdict(mk.check_id(s), "check", rp.NOT_MEASURED, mark=marks[mk.check_id(s)]["mark"], reason="checks not run in this invocation"))

    if run_rows:
        table = rows.ended_rows() if ended else rows.table() + rows.payment_rows()
        ctx = refused.Ctx(a, b)
        if ended:
            ctx.modes = {k: "off" for k in life.ACTS}       # no switch carries anything over a treaty that is over
            header["act switches"] = "all off (the treaty is over)"
        else:
            ctx.modes = await refused.read_modes(a, b)
            header["act switches"] = ", ".join(f"{k} {v}" for k, v in sorted(ctx.modes.items()))
        run = throwaways.begin(rig)
        owners: List[Any] = []
        try:
            for side in ((a, b) if fixtures_on else ()):
                await fixtures.open_fixtures(rig, side, owners)       # the run's own account and organization, with values nothing else carries
            row_verdicts = await refused.run_rows(ctx, table)
            if not ended:    # 90-MT: an act on at both registries is measured against a real counterpart, in each direction
                row_verdicts = open_acts.supersede(row_verdicts, table, open_acts.opened(ctx)) + await open_acts.run_open(ctx)
        finally:
            await throwaways.close(run)
            fixture_left: List[str] = []
            for side in ((a, b) if fixtures_on else ()):
                fixture_left += await fixtures.close_fixtures(rig, side)
            fixture_left += await own_developer.retire(rig, owners)
        for v in row_verdicts:
            v.extra.setdefault("covers", [c for r in table if r.id == v.id for c in r.covers])
        verdicts += row_verdicts
        _, uncovered = refused.covering(table, marks)
        for cid in uncovered:                      # a check marked refused that no row measures is named, never counted as refused
            verdicts.append(rp.Verdict(cid, "check", rp.NOT_MEASURED, mark=mk.REFUSED, reason="marked refused, but no row of the table measures it"))
        for why in fixture_left:
            verdicts.append(rp.Verdict("fixtures", "control", rp.NOT_MEASURED, reason=f"a fixture of the run could not be taken back: {why}"))
        for note in ctx.note.get("undo_failed", []):
            verdicts.append(rp.Verdict(note.split(":")[0], "control", rp.NOT_MEASURED, reason=f"a probe's own leftover could not be taken back: {note}"))
    else:
        for s in by_mark.get(mk.REFUSED, []):
            verdicts.append(rp.Verdict(mk.check_id(s), "check", rp.NOT_MEASURED, mark=mk.REFUSED, reason="rows not run in this invocation"))

    verdicts += list(host_verdicts or [])
    if run_rows and fixtures_on:      # the host searches the other network's databases for these values: they ride the run's record as one row that is never counted
        verdicts.append(rp.Verdict("fixtures/values", rp.DATA, rp.PASSED, extra={"fixtures": fixtures.report(a, b)}))
    if run_rows:
        verdicts.append(await _state_row(a, b, card_a, card_b))
    return _flow_result(verdicts, header=header, problems=problems, wall_s=time.time() - t0, candidate_count=len(candidates),
                        fixture_report=fixtures.report(a, b) if (run_rows and fixtures_on) else None)
