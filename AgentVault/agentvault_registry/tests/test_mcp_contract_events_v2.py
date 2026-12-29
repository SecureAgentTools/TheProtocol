"""Every contract event the MCP tester waits for is one the routes behind the contract tools record.

Since 89-CS the contract tools drive the v2 routes only (routers/contracts_v2.py, services/contract_settlement.py). The
tester still waited for the old routes' ContractAccepted, ContractWorkSubmitted and ContractFailed, and V0689's pair
proof read three silent no-ops where the v2 routes had recorded ContractAgreed, ContractMilestoneSubmitted and
ContractCancelled.
"""
from __future__ import annotations

import ast
import pathlib
import re

import agentvault_registry

PKG = pathlib.Path(agentvault_registry.__file__).parent
V2_SURFACE = (PKG / "routers" / "contracts_v2.py", PKG / "services" / "contract_settlement.py")
EMITTED = re.compile(r"\bemit\(\s*\"(Contract[A-Za-z]+)\"")
CONTRACT_ROUTE = re.compile(r"/api/v1/contracts/(?!v2\b|templates\b)[A-Za-z0-9_{}(./-]+")


def v2_events() -> set:
    return {name for path in V2_SURFACE for name in EMITTED.findall(path.read_text(encoding="utf-8"))}


def expected_contract_events() -> dict:
    """{event: [file:line, ...]} for every Contract* name in an expect_events list of the tester's contracts."""
    out: dict = {}
    for path in sorted((PKG / "api_tests" / "contracts").glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            for kw in node.keywords:
                if kw.arg == "expect_events" and isinstance(kw.value, (ast.List, ast.Tuple)):
                    for item in kw.value.elts:
                        if isinstance(item, ast.Constant) and str(item.value).startswith("Contract"):
                            out.setdefault(item.value, []).append(f"{path.name}:{item.lineno}")
    return out


def test_no_contract_tool_drives_an_old_route():
    found = {f"{p.name}: {m}" for p in sorted((PKG / "mcp").glob("*.py"))
             for m in CONTRACT_ROUTE.findall(p.read_text(encoding="utf-8"))}
    assert not found, found


def test_every_contract_event_the_tester_waits_for_is_recorded_by_the_v2_routes():
    expected, recorded = expected_contract_events(), v2_events()
    assert len(expected) >= 5, expected
    assert {name: where for name, where in expected.items() if name not in recorded} == {}, sorted(recorded)


def test_the_v2_routes_record_the_new_names_and_not_the_old_ones():
    recorded = v2_events()
    assert {"ContractAgreed", "ContractMilestoneSubmitted", "ContractCancelled", "ContractCompleted"} <= recorded
    assert not recorded & {"ContractAccepted", "ContractWorkSubmitted", "ContractFailed"}
