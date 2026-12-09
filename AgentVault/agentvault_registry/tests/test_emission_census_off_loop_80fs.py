"""V0680 80-FS: the emission census never holds the federation suite's event loop.

The census reads and parses the whole registry tree (about 14 s on the box). Called straight from an async test it held the
suite runner's event loop for all of that, once per census test, so every test in flight beside it stopped too: on the
nightly pair of 2026-11-30 the cross-frame chat latency guardrail's poller and sends froze from 00:52:47 to 00:53:16 and it
reported 14 to 29 s "latencies" the product never had. Now the scan runs once per root and process, behind a lock, and an
async test awaits census_async(), which runs it in a thread.
    python3 -m pytest agentvault_registry/tests/test_emission_census_off_loop_80fs.py -q
"""
import ast
import asyncio
import pathlib
import time

import pytest

from agentvault_registry.api_tests.federation_suite.rig import PreconditionUnmet
from agentvault_registry.api_tests.federation_suite.tests import test_event_emission_contract as c

SUITE_TESTS = pathlib.Path(c.__file__).resolve().parent
SLOW_S = 1.0


@pytest.fixture
def fresh(monkeypatch, tmp_path):
    """A cache of this test's own and a root nobody else uses; returns the scan counter."""
    monkeypatch.setattr(c, "_CENSUS_CACHE", {})
    monkeypatch.setattr(c, "_registry_root", lambda: str(tmp_path))
    calls = {"n": 0}

    def slow_scan(root):
        calls["n"] += 1
        time.sleep(SLOW_S)          # a scan that holds whatever thread runs it, as the real one does
        return [{"event": "SomethingHappened", "file": "x.py", "line": 1}]
    monkeypatch.setattr(c, "_census_scan", slow_scan)
    return calls


def _ticks_while(coro_factory):
    """How often a 50 ms ticker ran while the coroutine ran, and the coroutine's result."""
    async def main():
        ticks = 0
        done = asyncio.Event()

        async def ticker():
            nonlocal ticks
            while not done.is_set():
                await asyncio.sleep(0.05)
                ticks += 1
        t = asyncio.create_task(ticker())
        await asyncio.sleep(0)
        try:
            return await coro_factory(), ticks
        finally:
            done.set()
            await t
    return asyncio.run(main())


def test_census_async_keeps_the_event_loop_running(fresh):
    async def via_thread():
        return await c.census_async()
    rows, ticks = _ticks_while(via_thread)
    assert rows == [{"event": "SomethingHappened", "file": "x.py", "line": 1}]
    assert ticks >= 10, f"the loop ticked {ticks} times in a {SLOW_S} s scan: the scan held it"


def test_CONTROL_the_ticker_sees_a_scan_on_the_loop(fresh):
    """The instrument can fail: the old shape (the census called on the loop) leaves the ticker almost silent."""
    async def on_the_loop():
        return c._census()
    rows, ticks = _ticks_while(on_the_loop)
    assert rows and ticks <= 2, f"the ticker ran {ticks} times while the loop was held: it cannot see a freeze"


def test_one_scan_per_root_and_each_caller_gets_its_own_rows(fresh, monkeypatch, tmp_path):
    first = c._census()
    first[0]["event"] = "Mutated"
    assert c._census()[0]["event"] == "SomethingHappened"      # a caller's edit never reaches the next caller
    assert fresh["n"] == 1
    other = tmp_path / "elsewhere"
    other.mkdir()
    monkeypatch.setattr(c, "_registry_root", lambda: str(other))
    c._census()
    assert fresh["n"] == 2                                       # another root is scanned on its own


def test_callers_in_flight_together_share_one_scan(fresh):
    async def three():
        return await asyncio.gather(c.census_async(), c.census_async(), c.census_async())
    rows, _ = _ticks_while(three)
    assert fresh["n"] == 1 and all(r == rows[0] for r in rows)


def test_a_tree_without_source_stays_a_named_skip_every_time(monkeypatch, tmp_path):
    monkeypatch.setattr(c, "_CENSUS_CACHE", {})
    monkeypatch.setattr(c, "_registry_root", lambda: str(tmp_path))
    calls = {"n": 0}

    def unmet(root):
        calls["n"] += 1
        raise PreconditionUnmet("this image ships bytecode only")
    monkeypatch.setattr(c, "_census_scan", unmet)
    for _ in range(2):
        with pytest.raises(PreconditionUnmet, match="bytecode only"):
            asyncio.run(c.census_async())
    assert calls["n"] == 1


# ── the gate: no async test in the suite reads the census on the loop ───────────────────────────────────────────────
_SYNC_SCANS = {"_census", "_census_scan"}
_ASYNC_READS = {"census_async", "_emitted_types"}


def _name(call: ast.Call) -> str:
    f = call.func
    return f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""


def on_loop_census_calls(src: str) -> list:
    """(line, name) for each census read an async function makes on its own loop."""
    tree = ast.parse(src)
    awaited = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Await)}
    out = []
    for fn in (n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef)):
        for node in ast.walk(fn):
            if not isinstance(node, ast.Call):
                continue
            nm = _name(node)
            if nm in _SYNC_SCANS or (nm in _ASYNC_READS and id(node) not in awaited):
                out.append((node.lineno, nm))
    return out


def test_no_async_test_in_the_suite_reads_the_census_on_its_loop():
    found = {}
    for p in sorted(SUITE_TESTS.glob("test_*.py")):
        hits = on_loop_census_calls(p.read_text(encoding="utf-8"))
        if hits:
            found[p.name] = hits
    assert not found, f"the census read on the suite's event loop (await census_async() instead): {found}"


def unawaited_async_census_calls(src: str) -> list:
    """(line, name) for each call to an async census reader that is neither awaited nor run by asyncio.run(): a plain call returns
    a coroutine, and a sync test that reads it as the census reads nothing (80-FS2: test_nightlytruth_coverage_baseline)."""
    tree = ast.parse(src)
    ok = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Await)}
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and _name(n) == "run" and n.args:
            ok.add(id(n.args[0]))
    return [(n.lineno, _name(n)) for n in ast.walk(tree)
            if isinstance(n, ast.Call) and _name(n) in _ASYNC_READS and id(n) not in ok]


def test_every_call_to_an_async_census_reader_is_awaited_or_run():
    unit_tests = pathlib.Path(__file__).resolve().parent
    found = {}
    for p in sorted(list(SUITE_TESTS.glob("test_*.py")) + list(unit_tests.glob("test_*.py"))):
        hits = unawaited_async_census_calls(p.read_text(encoding="utf-8"))
        if hits and p.name != pathlib.Path(__file__).name:
            found[p.name] = hits
    assert not found, f"an async census reader called without await or asyncio.run(): {found}"


def test_CONTROL_the_unawaited_gate_names_a_plain_call():
    src = "def t():\n    e = u._emitted_types()\n    f = asyncio.run(u._emitted_types())\nasync def a():\n    g = await census_async()\n"
    assert unawaited_async_census_calls(src) == [(2, "_emitted_types")]


def test_CONTROL_the_gate_names_the_old_shape():
    old = "async def t(rig):\n    rows = _census()\n    e = _emitted_types()\n    ok = await census_async()\n"
    assert on_loop_census_calls(old) == [(2, "_census"), (3, "_emitted_types")]
