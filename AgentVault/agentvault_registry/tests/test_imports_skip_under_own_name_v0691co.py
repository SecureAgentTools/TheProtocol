"""CI counts skips by the file pytest names, and a module that skips at import is named there whoever imported it. So a test
file that imports such a module, straight or through a helper, has to skip itself first, under its own name: without that the
count lands on the imported file, one more than its allowance, and the run ends red for a database that was never there.

Read from the files alone, so it turns red before a push does."""
import ast
import pathlib

HERE = pathlib.Path(__file__).resolve().parent


def _calls_skip_at_import(tree: ast.Module):
    """Lines of the module-level `pytest.skip(..., allow_module_level=True)` calls (inside an `if` too, not inside a def)."""
    todo, lines = list(tree.body), []
    while todo:
        node = todo.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if isinstance(node, ast.Call) and any(k.arg == "allow_module_level" for k in node.keywords):
            lines.append(node.lineno)
        todo.extend(ast.iter_child_nodes(node))
    return lines


def _imports(tree: ast.Module):
    """(name of a module of this folder, line) for every import anywhere in the file, inside a function too."""
    for node in ast.walk(tree):
        names = []
        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module in ("tests", ""):
                names = [a.name for a in node.names]
            elif module.startswith("tests.") or node.level:
                names = [module.split(".")[-1]]
        elif isinstance(node, ast.Import):
            names = [a.name.split(".", 1)[1] for a in node.names if a.name.startswith("tests.")]
        elif isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(node.func, "id", "")) == "import_module":
            first = node.args[0] if node.args else None
            if isinstance(first, ast.Constant) and str(first.value).startswith("tests."):
                names = [str(first.value).split(".", 1)[1]]
        for name in names:
            yield name, node.lineno


def counted_elsewhere(folder: pathlib.Path):
    """(test file, line, module) for every import whose skip would be counted under the imported file."""
    trees = {p.stem: ast.parse(p.read_text(encoding="utf-8")) for p in sorted(folder.glob("*.py"))}
    own = {name: _calls_skip_at_import(tree) for name, tree in trees.items()}
    imports = {name: [(m, line) for m, line in _imports(tree) if m in trees and m != name] for name, tree in trees.items()}
    skipping = {name for name, lines in own.items() if lines}
    while True:     # a helper that imports such a module skips with it
        more = {name for name in trees if name.startswith("_") and name not in skipping
                and any(m in skipping for m, _ in imports[name])}
        if not more:
            break
        skipping |= more
    return [(name, line, m) for name, found in imports.items() if name.startswith("test_")
            for m, line in found if m in skipping and not any(s < line for s in own[name])]


def test_no_test_file_lets_another_files_skip_count_for_it():
    assert any(_calls_skip_at_import(ast.parse(p.read_text(encoding="utf-8"))) for p in HERE.glob("test_*_db.py")), \
        "no file that skips at import was found: the reading is broken, not the tree clean"
    found = counted_elsewhere(HERE)
    assert not found, "\n".join(f"{f}.py line {n} imports {m}.py, which skips at import: skip first, under your own name" for f, n, m in found)


SKIPPER = 'import pytest\nif True:\n    pytest.skip("no database", allow_module_level=True)\n'


def test_the_reading_names_a_file_that_would_be_counted_elsewhere(tmp_path):
    """Its own red: straight, through a helper, and inside a function; the one that skips first is left alone."""
    files = {"test_a_db.py": SKIPPER,
             "_helper.py": "from tests.test_a_db import x\n",
             "test_straight.py": "from tests.test_a_db import x\n",
             "test_through.py": "from tests import _helper\n",
             "test_inside.py": "def test_x():\n    from tests import test_a_db\n",
             "test_first.py": SKIPPER + "from tests.test_a_db import x\nfrom tests import _helper\n",
             "test_plain.py": "import json\n"}
    for name, text in files.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    assert sorted((f, m) for f, _, m in counted_elsewhere(tmp_path)) == [
        ("test_inside", "test_a_db"), ("test_straight", "test_a_db"), ("test_through", "_helper")]
