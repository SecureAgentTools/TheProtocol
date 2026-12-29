"""V0690: the contract tools drive the v2 routes since 89-CS. The activity bridge knew only the old routes' names
(ContractAccepted, ContractWorkSubmitted), none of the names the v2 routes record. RED control: against ba1ab3a42 the
four v2 names are missing from ACTIVITY_MAP."""
import ast
from pathlib import Path

from agentvault_registry import activity_bridge as AB

SRC = Path(AB.__file__).resolve().parent
V2 = ("ContractAgreed", "ContractMilestoneSubmitted", "ContractMilestoneReleased", "ContractCancelled")


def _emitted_by_the_v2_routes() -> set:
    names = set()
    for f in ("routers/contracts_v2.py", "services/contract_settlement.py"):
        for node in ast.walk(ast.parse((SRC / f).read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(node.func, "id", None)) == "emit" \
                    and node.args and isinstance(node.args[0], ast.Constant) and str(node.args[0].value).startswith("Contract"):
                names.add(node.args[0].value)
    return names


def test_the_v2_routes_record_the_four_names():
    assert set(V2) | {"ContractCompleted"} <= _emitted_by_the_v2_routes()


def test_the_bridge_knows_every_one_of_them():
    for name in (*V2, "ContractCompleted"):
        row = AB.ACTIVITY_MAP.get(name)
        assert row and row["event_type"] and row["title"] and row["description"], name


def test_the_released_milestone_says_its_amount_in_the_networks_unit():
    said = AB._format_template(AB.ACTIVITY_MAP["ContractMilestoneReleased"]["description"], "did:theprotocol:abc",
                               {"amount": "12.5"})
    assert "12.5" in said and "{" not in said
