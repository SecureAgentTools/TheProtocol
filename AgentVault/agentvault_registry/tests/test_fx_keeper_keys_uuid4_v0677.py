"""V0677 77-S3 (the seam, part 3): the FX keepers' reserve moves carry uuid4 keys, never a version-5 key.

The auditor's seam step (TPSA-SEAM-1.0, sessionlogs2026/CONTRACT_2026-11-25_SEAM_VERDICT.md §2.3) reads a payout from a
frame's FX reserve whose `ref` is a version-5 UUID and that no swap names as an orphan: a breach. The booth's four legs carry
version-5 keys (services/fx_leg_keys.py); the two keepers move the reserve through the same fx/move, and only their key's
version keeps their payouts out of that rule. This reads both keepers' source and fails the day either gives an fx/move any
key but str(uuid.uuid4()), as test_fx_leg_keys_and_reserves_v0677 pins the booth's derivation.
"""
import ast
import pathlib

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "agentvault_registry" / "background_tasks"
KEEPERS = ("fx_reserve_keeper.py", "fx_router_keeper.py")


def _moves(path: pathlib.Path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            f = node.func
            name = f.id if isinstance(f, ast.Name) else (f.attr if isinstance(f, ast.Attribute) else None)
            if name == "_fx_teg_move":
                yield node


def _is_str_uuid4(expr) -> bool:
    """str(uuid.uuid4()) or str(uuid4()), nothing else."""
    if not (isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name) and expr.func.id == "str" and len(expr.args) == 1):
        return False
    inner = expr.args[0]
    if not (isinstance(inner, ast.Call) and not inner.args):
        return False
    f = inner.func
    return (isinstance(f, ast.Attribute) and f.attr == "uuid4" and isinstance(f.value, ast.Name) and f.value.id == "uuid") or (
        isinstance(f, ast.Name) and f.id == "uuid4")


def test_every_keeper_fx_move_carries_a_fresh_uuid4_key():
    seen = 0
    for name in KEEPERS:
        for call in _moves(SRC / name):
            kw = {k.arg: k.value for k in call.keywords}
            assert "idem_key" in kw, f"{name}:{call.lineno}: an fx/move with no key"
            assert _is_str_uuid4(kw["idem_key"]), (
                f"{name}:{call.lineno}: an fx/move keyed {ast.unparse(kw['idem_key'])}; a keeper's reserve move must carry "
                "str(uuid.uuid4()): a version-5 key on a reserve payout reads as an FX orphan (a breach) in the seam verdict")
            seen += 1
    assert seen == 4, f"the keepers' fx/move calls were {seen}, not the four this test was written against: read them again"


def test_the_rule_refuses_a_version_5_key():
    """The control: the same check refuses the booth's derivation."""
    bad = ast.parse('str(uuid.uuid5(uuid.NAMESPACE_URL, f"fx:{swap_id}:leg2-credit"))', mode="eval").body
    good = ast.parse("str(uuid.uuid4())", mode="eval").body
    assert not _is_str_uuid4(bad) and _is_str_uuid4(good)
