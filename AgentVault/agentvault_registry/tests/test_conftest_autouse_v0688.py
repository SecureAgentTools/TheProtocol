"""V0688 87-CR: the autouse fixtures of tests/conftest.py ask for no fixture of their own order.

Run 4865 of the branch failed three tests of the whole suite that passed alone: tests/test_reference_docs_v0669.py (its teardown check of the process
environment) and two rows of tests/test_mtls_state_isolation_v0686_pj.py (the restore of core/mtls_auth's state). The cause was one conftest autouse
fixture that asked for `monkeypatch`: a conftest autouse fixture is brought up before every autouse fixture of a test module, so the monkeypatch it
asked for was undone AFTER the module's own teardown checks. An autouse fixture here takes `request` and nothing else, and patches by hand.
"""
import ast
from pathlib import Path

CONFTEST = Path(__file__).resolve().parent / "conftest.py"


def _autouse_fixtures():
    tree = ast.parse(CONFTEST.read_text(encoding="utf-8"))
    found = []
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for dec in node.decorator_list:
            if (isinstance(dec, ast.Call) and getattr(dec.func, "attr", "") == "fixture"
                    and any(k.arg == "autouse" and isinstance(k.value, ast.Constant) and k.value.value is True for k in dec.keywords)):
                found.append((node.name, [a.arg for a in node.args.args]))
    return found


def test_an_autouse_fixture_of_the_shared_conftest_asks_for_nothing_but_request():
    found = _autouse_fixtures()
    assert len(found) >= 3 and "_mtls_auth_state_ends_with_the_test" in {n for n, _ in found}      # a control: the file was read
    wrong = {name: args for name, args in found if set(args) - {"request"}}
    assert not wrong, f"an autouse fixture that asks for a fixture changes the order they are undone in (monkeypatch most of all): {wrong}"
