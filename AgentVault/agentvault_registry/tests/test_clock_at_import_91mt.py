"""91-MT: no test adds less than three hours to a clock it read at import.

A module that reads the clock once at import (`NOW = dt.datetime.now(UTC)`) and builds a deadline from it (`NOW + dt.timedelta(hours=1)`)
turns red in any run that reaches that test later than the offset: a whole run imports every module at collection and may reach the
test 40 minutes or more after that (test_federation_ballot_db.py did, on V0690's image). A deadline is read at its use instead.

What counts, read from each test module's syntax tree:
- an import-time clock: a module-level name bound to a value that calls datetime's now()/utcnow()/today() or time.time() (any import
  spelling: `import datetime as dt`, `from datetime import datetime as D`), or to a value built from another such name
  (`YESTERDAY = NOW - timedelta(days=1)`);
- a short addition: that name plus a timedelta (or, for time.time(), a number of seconds) that is not a constant of at least three
  hours: a constant from 0 up to three hours, or any added offset the source does not state as a constant (`timedelta(minutes=minutes)`).
  A negative constant added, and anything subtracted but a negative constant, is a time already past and stays past: no deadline.

A place that cannot outlive its deadline stands in ALLOWED, one place at a time (never a whole module, so a new deadline in the same
module is still caught): the module and the line of the addition, why it is no deadline the code checks against its own clock, and a
line of the module that shows it (the clock handed to the code as `now=NOW`, a stand-in database whose now() answers NOW). The test
checks that both lines are still there.
"""
from __future__ import annotations

import ast
import pathlib
from typing import Dict, Iterable, List, Optional, Set, Tuple, Union

TESTS = pathlib.Path(__file__).resolve().parent
THREE_HOURS = 3 * 3600

# (module, the line of the addition, stripped) -> (why it is no deadline the code checks against its own clock, a line that shows it)
_APPROVALS_DB_CLOCK = 's.connection().connection.dbapi_connection.create_function("now", 0, lambda: NOW.isoformat(sep=" "))'
ALLOWED: Dict[Tuple[str, str], Tuple[str, str]] = {
    ("test_mandates_89lh.py", '"decays_at": (NOW + dt.timedelta(hours=1)).isoformat(), **over}}'): (
        "every consent is checked by liability.ceiling_covers with now=NOW",
        'return liab.ceiling_covers(limits, needed="a2a.pay", amount="5", currency="AVT", now=NOW)'),
    ("test_chat_approvals_waiting.py", 'facts_digest="0" * 64, status=status, created_at=NOW + dt.timedelta(minutes=created),'): (
        "the stand-in database's now() answers NOW", _APPROVALS_DB_CLOCK),
    ("test_chat_approvals_waiting.py", "expires_at=NOW + dt.timedelta(minutes=minutes)))"): (
        "the stand-in database's now() answers NOW", _APPROVALS_DB_CLOCK),
    ("test_physical_mvp_v0683_db.py", 'assert (await _take(w, did, _anchor(chip, pub, did, 2, alg="ES256"), NOW + timedelta(hours=1)))["taken"] is True'): (
        "the time is handed to take_with_token as its now", "out = await w.ea.take_with_token(s, agent, anchor, now=at)"),
    ("test_agent_key_sign_in_v0688.py", 'SAYS = {"iss": DID, "sub": DID, "aud": HERE + asi.SIGN_IN, "iat": NOW, "exp": NOW + 60, "jti": "1"}'): (
        "a statement only read, never timed: it has run out 60 seconds into any run, and its tests read it with asi._read or are refused "
        "before its time is read", 's = asi._read(GOOD, ("", "jwt"))'),
}

_UNITS = {"weeks": 604800, "days": 86400, "hours": 3600, "minutes": 60, "seconds": 1, "milliseconds": 0.001, "microseconds": 1e-6}
_POSITIONAL = ("days", "seconds", "microseconds", "milliseconds", "minutes", "hours", "weeks")


def _datetime_names(tree: ast.Module) -> Tuple[Set[str], Set[str], Set[str]]:
    """(names of the datetime module, names of its datetime/date classes, names of the time module) as this module imports them."""
    mods, classes, times = {"datetime"}, set(), set()
    for st in ast.walk(tree):
        if isinstance(st, ast.Import):
            for a in st.names:
                if a.name == "datetime":
                    mods.add(a.asname or a.name)
                elif a.name == "time":
                    times.add(a.asname or a.name)
        elif isinstance(st, ast.ImportFrom) and st.module == "datetime":
            classes |= {a.asname or a.name for a in st.names if a.name in ("datetime", "date")}
    return mods, classes, times


def _clock_kind(call: ast.AST, mods: Set[str], classes: Set[str], times: Set[str]) -> Optional[str]:
    """'datetime' or 'time' when `call` reads the clock, else None."""
    if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute):
        return None
    f, base = call.func, call.func.value
    if f.attr in ("now", "utcnow", "today"):
        if isinstance(base, ast.Name) and base.id in classes:
            return "datetime"
        if isinstance(base, ast.Attribute) and base.attr in ("datetime", "date") and isinstance(base.value, ast.Name) and base.value.id in mods:
            return "datetime"
    if f.attr == "time" and isinstance(base, ast.Name) and base.id in times:
        return "time"
    return None


def import_clocks(tree: ast.Module) -> Dict[str, str]:
    """Module-level names bound to a clock read at import, or to a value built from one: name -> 'datetime' | 'time'."""
    mods, classes, times = _datetime_names(tree)
    found: Dict[str, str] = {}
    changed = True
    while changed:
        changed = False
        for st in tree.body:
            value = st.value if isinstance(st, (ast.Assign, ast.AnnAssign)) else None
            if value is None:
                continue
            kind = None
            for n in ast.walk(value):
                kind = kind or _clock_kind(n, mods, classes, times) or (found.get(n.id) if isinstance(n, ast.Name) else None)
            if not kind:
                continue
            targets = st.targets if isinstance(st, ast.Assign) else [st.target]
            for t in targets:
                if isinstance(t, ast.Name) and t.id not in found:
                    found[t.id] = kind
                    changed = True
    return found


_FOLD = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b, ast.Mult: lambda a, b: a * b, ast.Pow: lambda a, b: a ** b}


def _number(node: ast.AST) -> Optional[float]:
    """A number the source states as constants (`3600`, `-1`, `4 * 3600`, `10 ** 6`), else None."""
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return float(node.value)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        v = _number(node.operand)
        return None if v is None else -v
    if isinstance(node, ast.BinOp) and type(node.op) in _FOLD:
        a, b = _number(node.left), _number(node.right)
        if a is not None and b is not None and not (isinstance(node.op, ast.Pow) and abs(b) > 64):
            return float(_FOLD[type(node.op)](a, b))
    return None


def _seconds(node: ast.AST, kind: str) -> Union[float, str, None]:
    """The offset `node` adds, in seconds; 'unstated' when the source does not state it as a constant; None when it is no offset."""
    if kind == "time":
        v = _number(node)
        if v is not None:
            return v
        return None if isinstance(node, (ast.Constant, ast.Call)) and not _is_timedelta(node) else "unstated"
    if not _is_timedelta(node):
        return None
    total = 0.0
    parts = [(name, a) for name, a in zip(_POSITIONAL, node.args)] + [(k.arg, k.value) for k in node.keywords]
    for name, a in parts:
        v = _number(a)
        if name not in _UNITS or v is None:
            return "unstated"
        total += v * _UNITS[name]
    return total


def _is_timedelta(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call):
        return False
    f = node.func
    return (f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")) == "timedelta"


def short_additions(src: str) -> List[Tuple[int, str, str]]:
    """(line, the clock's name, the offset as the source states it) for each import-time clock plus less than three hours."""
    return [(line, name, offset) for line, name, offset, _ in _places(src)]


def _places(src: str) -> List[Tuple[int, str, str, str]]:
    """short_additions with the stripped source line of each place."""
    tree = ast.parse(src)
    lines = src.splitlines()
    clocks = import_clocks(tree)
    out: List[Tuple[int, str, str, str]] = []
    for n in ast.walk(tree):
        if not isinstance(n, ast.BinOp) or not isinstance(n.op, (ast.Add, ast.Sub)):
            continue
        pairs = [(n.left, n.right)] + ([(n.right, n.left)] if isinstance(n.op, ast.Add) else [])
        for name, other in pairs:
            if not isinstance(name, ast.Name) or name.id not in clocks:
                continue
            s = _seconds(other, clocks[name.id])
            if s is None or (s == "unstated" and isinstance(n.op, ast.Sub)):
                continue
            if s != "unstated" and isinstance(n.op, ast.Sub):
                s = -s
            if s == "unstated" or 0 <= s < THREE_HOURS:
                out.append((n.lineno, name.id, ("- " if isinstance(n.op, ast.Sub) else "+ ") + ast.unparse(other), lines[n.lineno - 1].strip()))
    return sorted(out)


def _modules() -> Iterable[pathlib.Path]:
    return sorted(p for p in TESTS.rglob("test*.py") if "__pycache__" not in p.parts)


# ── the reader, on what it is for ────────────────────────────────────────────────────────────

def test_the_reader_finds_a_short_deadline_in_every_spelling_and_lets_the_rest_be():
    src = '''
import datetime as dt
import time as _t
from datetime import datetime as D, timedelta, timezone
NOW = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
LATER = D.now(timezone.utc)
YESTERDAY = NOW - timedelta(days=1)
T0 = _t.time()
FIXED = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)
a = NOW + dt.timedelta(hours=1)
b = NOW + dt.timedelta(hours=3)
c = timedelta(minutes=5) + LATER
d = YESTERDAY + timedelta(hours=2, minutes=59)
e = NOW + timedelta(minutes=-1)
f = NOW - timedelta(minutes=-30)
g = NOW + timedelta(minutes=minutes)
h = FIXED + timedelta(minutes=5)
i = T0 + 60
j = T0 + 4 * 3600
l = NOW - timedelta(days=days_ago)
m = T0 + 10 ** 6
n = NOW + timedelta(seconds=2 * 3600)
def k():
    now = dt.datetime.now(dt.timezone.utc)
    return now + dt.timedelta(minutes=5)
'''
    assert short_additions(src) == [
        (10, "NOW", "+ dt.timedelta(hours=1)"), (12, "LATER", "+ timedelta(minutes=5)"), (13, "YESTERDAY", "+ timedelta(hours=2, minutes=59)"),
        (15, "NOW", "- timedelta(minutes=-30)"), (16, "NOW", "+ timedelta(minutes=minutes)"), (18, "T0", "+ 60"),
        (22, "NOW", "+ timedelta(seconds=2 * 3600)")]


# ── the tests ─────────────────────────────────────────────────────────────────────────────────

def test_no_test_module_adds_less_than_three_hours_to_a_clock_it_read_at_import():
    bad = []
    for p in _modules():
        if p.resolve() == pathlib.Path(__file__).resolve():
            continue
        name = str(p.relative_to(TESTS))
        bad += [f"{name}:{line}: {clock} {offset}" for line, clock, offset, text in _places(p.read_text(encoding="utf-8"))
                if (name, text) not in ALLOWED]
    assert bad == [], "a deadline built from a clock read at import outlives a long run; read the clock at its use:\n" + "\n".join(bad)


def test_each_allowed_place_is_still_there_and_still_shows_why():
    for (name, text), (why, shows) in ALLOWED.items():
        src = (TESTS / name).read_text(encoding="utf-8")
        assert text in [t for _, _, _, t in _places(src)], f"{name}: the allowed place is gone or no short deadline any more: {text}"
        assert shows in src, f"{name}: the line that shows why the place is allowed ({why}) is gone: {shows}"
