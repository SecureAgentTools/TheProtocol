"""V0688 88-OS: what the source must keep true about row locks. Read from the source, no database (the last test calls the release itself).

  one place      a locking read is written only in database/row_locks: it flushes first and reads the row again, without
                 which a balance computed from it is the one of before the lock, or an unwritten change is dropped
  lock first     a function that writes token_balance or locked_balance locks a profile before its first such write
  released       an async route that locks rows in its sync session releases them when it ends
"""
import ast
import asyncio
import pathlib

import pytest

from src.teg_core_service.database.row_locks import releases_locks

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "teg_core_service"
HELPERS = SRC / "database" / "row_locks.py"
BALANCES = {"token_balance", "locked_balance"}
# these lock the profile(s) they are asked for
LOCKS_A_PROFILE = {"lock_profile", "lock_profiles", "lock_profile_async", "lock_profiles_async",
                   "_async_get_or_create_agent", "_get_or_create_profile"}
# these lock whatever their argument names
LOCKS_ITS_ARGUMENT = {"for_update", "for_update_async", "locking"}
# written as SQL text, returning ids only, never an object a session keeps
TEXT_LOCKS = {"core/cross_teg/coordinator.py": "FOR UPDATE SKIP LOCKED"}


def _sources():
    for path in sorted(SRC.rglob("*.py")):
        if "migrations" not in path.parts and "api_tests" not in path.parts:
            yield path.relative_to(SRC).as_posix(), ast.parse(path.read_text())


def _functions(tree):
    return [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]


def _called(node):
    f = node.func
    return f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""


def _names(node):
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)} | {n.attr for n in ast.walk(node) if isinstance(n, ast.Attribute)}


def _locks_profile(node):
    if not isinstance(node, ast.Call):
        return False
    name = _called(node)
    return name in LOCKS_A_PROFILE or (name in LOCKS_ITS_ARGUMENT and bool(_names(node) & {"AgentTEGProfile", "_AgentTEGProfile"}))


def _balance_writes(fn):
    for node in ast.walk(fn):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AugAssign) else []
        for t in targets:
            for leaf in ast.walk(t):
                if isinstance(leaf, ast.Attribute) and leaf.attr in BALANCES and isinstance(leaf.ctx, ast.Store):
                    yield node.lineno


def _updates(call):
    """`x.update(...)`, or `.values(...)` / `set_=` of a chain that updates (an insert's values are not a change)."""
    if _called(call) in ("update", "on_conflict_do_update"):
        return True
    return _called(call) == "values" and any(isinstance(n, ast.Call) and _called(n) == "update" for n in ast.walk(call.func))


def test_a_locking_read_is_written_in_one_place():
    found = []
    for rel, tree in _sources():
        if rel == "database/row_locks.py":
            continue
        prose = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr)}
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr in ("with_for_update", "populate_existing"):
                found.append(f"{rel}:{node.lineno} .{node.attr}")
            if isinstance(node, ast.keyword) and node.arg in ("with_for_update", "populate_existing"):
                found.append(f"{rel}: {node.arg}= keyword")
            if isinstance(node, ast.Constant) and id(node) not in prose and isinstance(node.value, str) \
                    and "FOR UPDATE" in node.value.upper():
                lock = TEXT_LOCKS.get(rel)
                is_sql = "SELECT" in node.value.upper()
                if is_sql and not (lock and lock in node.value):
                    found.append(f"{rel}:{node.lineno} SQL text with FOR UPDATE")
    assert not found, "use database/row_locks (flush, lock, read again): " + "; ".join(found)


def test_every_locking_helper_flushes_before_it_locks():
    tree = ast.parse(HELPERS.read_text())
    seen = 0
    for fn in _functions(tree):
        locks = [n.lineno for n in ast.walk(fn) if isinstance(n, ast.Attribute) and n.attr == "with_for_update"]
        if not locks:
            continue
        seen += 1
        flushes = [n.lineno for n in ast.walk(fn) if isinstance(n, ast.Call) and _called(n) == "flush"]
        assert flushes and min(flushes) < min(locks), f"{fn.name} locks and reads again without writing first"
    assert seen >= 3, "the helpers were not found"


def test_a_balance_is_written_only_after_its_row_is_locked():
    found, writers = [], 0
    for rel, tree in _sources():
        for fn in _functions(tree):
            writes = list(_balance_writes(fn))
            if not writes:
                continue
            writers += 1
            locks = [n.lineno for n in ast.walk(fn) if _locks_profile(n)]
            if not locks or min(locks) > min(writes):
                found.append(f"{rel}::{fn.name} writes at line {min(writes)}")
    assert writers > 30, f"only {writers} writers were found: the census reads the wrong tree"
    assert not found, "a balance is changed from a value read without the row's lock: " + "; ".join(found)


def test_no_balance_is_written_by_a_bulk_statement():
    """An UPDATE that names a balance column goes round the rule above."""
    found = []
    for rel, tree in _sources():
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                text = " ".join(node.value.split()).lower()
                if "update agent_teg_profiles set" in text and any(f"{b} =" in text or f"{b}=" in text for b in BALANCES):
                    found.append(f"{rel}:{node.lineno}")
            if isinstance(node, ast.Call) and _updates(node):
                named = {k.arg for k in node.keywords}
                named |= {n.value for a in node.args for n in ast.walk(a) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
                named |= {n.attr for a in node.args for n in ast.walk(a) if isinstance(n, ast.Attribute)}
                if named & BALANCES:
                    found.append(f"{rel}:{node.lineno}")
    assert not found, found


LOCKS_IN_A_ROUTE = ("lock_profile", "lock_profiles", "locking", "for_update")


def _locks_for_its_caller():
    """The functions that lock rows in a session they are given as `db` and do not commit it, so their caller holds the lock
    when they return (V0689 89-HC): {name: locks only when asked to}."""
    found = {}
    for rel, tree in _sources():
        for fn in _functions(tree):
            args = {a.arg for a in fn.args.args + fn.args.kwonlyargs}
            calls = {_called(n) for n in ast.walk(fn) if isinstance(n, ast.Call)}
            if rel != "database/row_locks.py" and "db" in args and calls & set(LOCKS_IN_A_ROUTE) and "commit" not in calls:
                found[fn.name] = "lock" in args
    return found


def _locks_in_the_session(call, others):
    name = _called(call)
    if name in LOCKS_IN_A_ROUTE:
        return True
    if name not in others or "db" not in {a.id for a in call.args + [k.value for k in call.keywords] if isinstance(a, ast.Name)}:
        return False
    return not others[name] or any(k.arg == "lock" and getattr(k.value, "value", None) is not False for k in call.keywords)


def test_an_async_route_on_a_sync_session_releases_its_locks():
    found, routes, others = [], 0, _locks_for_its_caller()
    assert "_hold" in others, "the lock one call further was not found"
    for rel, tree in _sources():
        for fn in _functions(tree):
            if not isinstance(fn, ast.AsyncFunctionDef):
                continue
            if "db" not in {a.arg for a in fn.args.args + fn.args.kwonlyargs}:
                continue
            is_route = any("router" in _names(d) for d in fn.decorator_list)
            locks = any(isinstance(n, ast.Call) and _locks_in_the_session(n, others) for n in ast.walk(fn))
            if not locks or not is_route:
                continue
            routes += 1
            if "releases_locks" not in {getattr(d, "id", "") for d in fn.decorator_list}:
                found.append(f"{rel}::{fn.name}")
    assert routes >= 10, f"only {routes} such routes were found"
    assert not found, "add @releases_locks: " + ", ".join(found)


def test_who_uses_a_locking_helper_imports_it():
    helpers = {fn.name for fn in _functions(ast.parse(HELPERS.read_text()))} - {"released"}
    found = []
    for rel, tree in _sources():
        if rel == "database/row_locks.py":
            continue
        used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id in helpers}
        imported = {a.asname or a.name for n in ast.walk(tree)
                    if isinstance(n, ast.ImportFrom) and (n.module or "").endswith("row_locks") for a in n.names}
        if used - imported:
            found.append(f"{rel}: {sorted(used - imported)}")
    assert not found, found


def test_the_release_finds_the_session_given_by_name_or_by_position():
    class Session:
        released = 0

        def rollback(self):
            self.released += 1

    @releases_locks
    async def route(request, is_admin=False, db=None):
        if request == "refuse":
            raise ValueError("refused after its lock")
        return request

    session = Session()
    assert asyncio.run(route("a", True, session)) == "a"
    assert asyncio.run(route(request="b", db=session)) == "b"
    with pytest.raises(ValueError):
        asyncio.run(route("refuse", db=session))
    assert session.released == 3
