"""No password of an account of ours is written in api_tests (the testers ship with the product): a person a run needs is
made by the run, or comes from the settings. The finder names file and line, never a value."""
from __future__ import annotations

import ast
import re
from pathlib import Path

import agentvault_registry

API_TESTS = Path(agentvault_registry.__file__).resolve().parent / "api_tests"

OURS = re.compile(r"@(?:[a-z0-9-]+\.)*(?:theprotocol\.cloud|test\.sandbox)\b")
NAMES_NOBODY = ("no-such", "nonexistent", "placeholder")     # an address that says itself that it is no account


def _text(node, constants):
    """The text a node stands for, as far as the file alone says it."""
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else None
    if isinstance(node, ast.JoinedStr):
        return "".join(part.value if isinstance(part, ast.Constant) else "x" for part in node.values)
    name = getattr(node, "id", None) or getattr(node, "attr", None)
    return constants.get(name) if name else None


def _is_ours(text):
    return bool(text) and bool(OURS.search(text)) and not any(w in text for w in NAMES_NOBODY)


def _is_written(node):
    """A string in the source that is a value: not empty, not a `${placeholder}`, not the NAME of a setting."""
    if not (isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value):
        return False
    return not node.value.startswith("${") and not re.fullmatch(r"[A-Z][A-Z0-9_]+", node.value)


def _written_default(node, bound_to=""):
    """The value a setting falls back to, when it is a password written in the source: `_t("..._PASSWORD", "value")`, or any read
    of a setting by its NAME whose result is bound to a password (`admin_password=_t("NAME", "value")`)."""
    if not (isinstance(node, ast.Call) and len(node.args) == 2 and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str) and re.fullmatch(r"[A-Z][A-Z0-9_]+", node.args[0].value)
            and _is_written(node.args[1])):
        return None
    said = f"{node.args[0].value} {bound_to}".lower()
    return node.args[1] if "password" in said else None


def written_sign_ins(root: Path):
    trees = {p: ast.parse(p.read_text(encoding="utf-8")) for p in sorted(root.rglob("*.py"))}
    found, values, keyed = set(), set(), []

    def hit(path, node):
        found.add(f"{path.relative_to(root)}:{node.lineno}")
        values.add(node.value)

    for path, tree in trees.items():
        constants, holds_ours = {}, False
        for n in ast.walk(tree):
            if isinstance(n, ast.Assign) and isinstance(n.value, (ast.Constant, ast.JoinedStr)):
                for t in n.targets:
                    name = getattr(t, "id", None) or getattr(t, "attr", None)
                    if name and name.isupper() or (name or "").endswith(("_EMAIL", "_email")):
                        constants[name] = _text(n.value, {})
            if isinstance(n, (ast.Constant, ast.JoinedStr)):
                holds_ours = holds_ours or bool(OURS.search(_text(n, {}) or ""))

        for n in ast.walk(tree):
            if isinstance(n, ast.Dict):
                pairs = {_text(k, {}): v for k, v in zip(n.keys, n.values) if k is not None}
                account = next((pairs[k] for k in ("username", "email", "username_or_email") if k in pairs), None)
                for key, value in pairs.items():
                    if key and _written_default(value, key) is not None:
                        hit(path, _written_default(value, key))
                    if key and "password" in key.lower() and _is_written(value):
                        keyed.append((path, value))
                        if account is not None and _is_ours(_text(account, constants)):
                            hit(path, value)
            elif isinstance(n, ast.Tuple) and len(n.elts) == 2:
                if _is_ours(_text(n.elts[0], constants)) and _is_written(n.elts[1]):
                    hit(path, n.elts[1])
            elif isinstance(n, ast.Call):
                for first, second in zip(n.args, n.args[1:]):
                    if _is_ours(_text(first, constants)) and _is_written(second) and " " not in second.value:
                        hit(path, second)
                named = {kw.arg: kw.value for kw in n.keywords if kw.arg}
                if _written_default(n) is not None:
                    hit(path, _written_default(n))
                for name, value in named.items():
                    if _written_default(value, name) is not None:
                        hit(path, _written_default(value, name))
                if _is_ours(_text(named.get("email"), constants)) and _is_written(named.get("password")):
                    hit(path, named["password"])
            elif isinstance(n, ast.Assign) and holds_ours and _is_written(n.value):
                for t in n.targets:
                    name = getattr(t, "id", None) or getattr(t, "attr", None) or ""
                    if name.isupper() and ("PASSWORD" in name or name.endswith("PWD")):
                        hit(path, n.value)

    # a value that is a sign-in in one place is one wherever it is written
    for path, value in keyed:
        if value.value in values:
            found.add(f"{path.relative_to(root)}:{value.lineno}")
    return sorted(found)


def test_no_password_of_an_account_of_ours_is_written_in_api_tests():
    assert API_TESTS.is_dir()
    assert written_sign_ins(API_TESTS) == []


def test_the_finder_finds_each_way_of_writing_one(tmp_path):
    (tmp_path / "a.py").write_text(
        'class T:\n    SECOND_EMAIL = "second@theprotocol.cloud"\n    SECOND_PASSWORD = "made-up-1"\n'
        'body = {"username": SECOND_EMAIL, "password": "made-up-2"}\n'
        'pairs = [("third@test.sandbox", "made-up-3")]\n'
        'login(rig, "fourth@api.theprotocol.cloud", "made-up-4")\n'
        'register(email=f"fifth_{n}@test.sandbox", password="made-up-5")\n')
    (tmp_path / "b.py").write_text('bodies = {"/auth/2fa/setup": {"password": "made-up-2"}}\n')
    assert written_sign_ins(tmp_path) == ["a.py:3", "a.py:4", "a.py:5", "a.py:6", "a.py:7", "b.py:1"]


def test_the_finder_finds_a_password_a_setting_falls_back_to(tmp_path):
    (tmp_path / "d.py").write_text(
        'a = Target(admin_password=_t("API_TEST_X_PASSWORD", "made-up-6"))\n'
        'b = os.environ.get("API_TEST_Y_PASSWORD", "made-up-7")\n'
        'c = Target(admin_password=_t("API_TEST_Z", "made-up-8"))\n'
        'd = {"password": _env("API_TEST_W", "made-up-9")}\n')
    assert written_sign_ins(tmp_path) == ["d.py:1", "d.py:2", "d.py:3", "d.py:4"]
    (tmp_path / "d.py").write_text(
        'a = Target(admin_password=_t("API_TEST_X_PASSWORD", ""))\n'
        'b = os.environ.get("API_TEST_Y_PASSWORD")\n'
        'c = Target(admin_email=_t("API_TEST_Z_EMAIL", "who@theprotocol.cloud"))\n'
        'd = os.environ.get("API_TEST_PASSWORD_ENV", "API_TEST_OTHER_PASSWORD")\n')
    assert written_sign_ins(tmp_path) == []


def test_the_finder_leaves_what_is_no_sign_in(tmp_path):
    (tmp_path / "c.py").write_text(
        'a = {"username": "apitest-no-such-account@test.sandbox", "password": "not-a-password"}\n'
        'b = {"email": "who@example.com", "password": "made-up"}\n'
        'c = {"email": "${admin_email}", "password": "${admin_password}"}\n'
        'd = {"email": "x@test.sandbox", "password": PASSWORD_FROM_SETTINGS}\n'
        'seeded(container, "developer@test.sandbox", "SANDBOX_DEVELOPER_PASSWORD")\n'
        'e = {"password": "not-the-runners-password"}\n')
    assert written_sign_ins(tmp_path) == []
