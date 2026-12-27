"""89-PF: the fee this TEG takes from a cross-registry credit is one rule, and the TEG states it.

A transfer arriving from another registry credits the receiver `amount - fee`. The buyer's registry of a passport order must send an
amount that still covers the order after that fee, so it asks this TEG for the rule (GET /api/v1/admin/forensics/cross-fee-rule) and
computes with the rate, the places and the rounding stated there. This file holds the TEG's side:
  golden     the fee of a set of amounts, written out as literals; the registry's test (tests/test_passport_sizing_89pf.py) holds the
             same literals against its own copy of the arithmetic, so a change of the rate or the rounding on one side turns one red
  ties       a fee exactly half a place wide rounds half even (the rounding the credit paths always used)
  states     the rule the route answers is the module's own constants, and a different rate changes both the fee and the rule
  one rule   the two-phase accept (and its replay) and the asynchronous credit (single, bulk) and its reversal call the one function,
             and no other fee expression stays in either file
  route      a GET behind the admin token, reading nothing from the database

No database: the route function is called directly. Runner style (python tests/test_cross_fee_rule_89pf.py) for the CI job's
"<passed>/<total> passed".
"""
import ast
import os
import pathlib
import sys
from decimal import Decimal

sys.path.insert(0, "/app")

os.environ.setdefault("AUDITED_BALANCE_ENABLED", "false")
os.environ.setdefault("TEG_HOME_FRAME_GUARD_ENABLED", "false")

import src.teg_core_service.api.v1.endpoints_forensics as fr          # noqa: E402
import src.teg_core_service.core.cross_teg.fee_rule as fee_rule       # noqa: E402
from src.teg_core_service.core.security import verify_admin_token     # noqa: E402

# (amount, fee) at the rule's 0.5 % and 6 places. THE SAME ROWS ARE IN tests/test_passport_sizing_89pf.py OF THE REGISTRY.
GOLDEN = (
    ("12", "0.060000"),
    ("12.060302", "0.060302"),
    ("0.335008", "0.001675"),
    ("100.502513", "0.502513"),
    ("1240.771750", "6.203859"),
    ("0.000001", "0.000000"),
    ("999999999.999999", "5000000.000000"),   # 4999999.999999995 rounds up to the next place
    ("0.333333", "0.001667"),
    ("1234.567891", "6.172839"),
    ("7.537688", "0.037688"),
    ("0.0001", "0.000000"),       # 0.0000005: a tie, to the even place (0)
    ("0.0003", "0.000002"),       # 0.0000015: a tie, to the even place (2)
    ("0.0005", "0.000002"),       # 0.0000025: a tie, to the even place (2)
    ("0.0007", "0.000004"),       # 0.0000035: a tie, to the even place (4)
)

TESTS = []


def test(fn):
    TESTS.append(fn)
    return fn


@test
def golden_fees():
    for amount, fee in GOLDEN:
        got = fee_rule.cross_registry_fee(Decimal(amount))
        assert got == Decimal(fee), f"{amount}: fee {got}, expected {fee}"


@test
def the_credit_is_what_is_left():
    for amount, fee in GOLDEN:
        a = Decimal(amount)
        assert a - fee_rule.cross_registry_fee(a) == a - Decimal(fee)


@test
def the_route_states_the_modules_own_rule():
    got = fr.forensic_cross_fee_rule(True)
    assert got["rate_pct"] == str(fee_rule.RATE_PCT) == "0.5", got
    assert got["places"] == fee_rule.PLACES == 6, got
    assert got["rounding"] == fee_rule.ROUNDING == "ROUND_HALF_EVEN", got
    assert "read_at" in got


@test
def a_different_rate_changes_the_fee_and_the_rule():
    was = fee_rule.RATE_PCT
    try:
        fee_rule.RATE_PCT = Decimal("1.5")
        assert fee_rule.cross_registry_fee(Decimal("100")) == Decimal("1.500000")
        assert fr.forensic_cross_fee_rule(True)["rate_pct"] == "1.5"
    finally:
        fee_rule.RATE_PCT = was
    assert fee_rule.cross_registry_fee(Decimal("100")) == Decimal("0.500000")


@test
def a_different_rounding_changes_the_fee():
    was = fee_rule.ROUNDING
    try:
        fee_rule.ROUNDING = "ROUND_UP"
        assert fee_rule.cross_registry_fee(Decimal("0.0001")) == Decimal("0.000001")
        assert fr.forensic_cross_fee_rule(True)["rounding"] == "ROUND_UP"
    finally:
        fee_rule.ROUNDING = was
    assert fee_rule.cross_registry_fee(Decimal("0.0001")) == Decimal("0.000000")


def _calls(path, name):
    tree = ast.parse(pathlib.Path(path).read_text(encoding="utf-8"))
    return sum(1 for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "id", getattr(n.func, "attr", "")) == name)


@test
def every_credit_path_reads_the_one_rule():
    root = pathlib.Path(fee_rule.__file__).resolve().parents[2]
    proto, router = root / "core/cross_teg/protocol.py", root / "api/cross_teg_router.py"
    # the accept and its replay; the asynchronous credit (single, bulk) and its reversal
    assert _calls(proto, "cross_registry_fee") == 2, _calls(proto, "cross_registry_fee")
    assert _calls(router, "_cross_registry_fee") == 3, _calls(router, "_cross_registry_fee")
    for f in (proto, router):
        src = f.read_text(encoding="utf-8")
        assert "0.000001" not in src, f"{f.name} still quantizes a fee by itself"
        for lit in ("Decimal('0.5')", 'Decimal("0.5")', "_CROSS_REG_FEE_RATE", "cross_reg_fee_rate"):
            assert lit not in src, f"{f.name} still holds {lit}"


@test
def the_route_is_a_get_behind_the_admin_token():
    routes = [r for r in fr.router.routes if getattr(r, "path", "") == "/forensics/cross-fee-rule"]
    assert len(routes) == 1, routes
    r = routes[0]
    assert set(r.methods) == {"GET"}, r.methods
    calls = [d.call for d in r.dependant.dependencies]
    assert verify_admin_token in calls, calls


if __name__ == "__main__":
    failed = 0
    for t in TESTS:
        try:
            t()
            print(f"PASS  {t.__name__}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            import traceback
            print(f"FAIL  {t.__name__}: {e}")
            traceback.print_exc()
    print(f"\n{len(TESTS) - failed}/{len(TESTS)} passed")
    sys.exit(1 if failed else 0)
