"""A federation row that measures speed runs with no other row beside it (TESTER_NIGHT_20261229.md).

On V0690's image the chat speed row was slow only in its first burst, when eleven lines of other chat rows went through the same queue;
alone it passed four times. Pinned here: the runner runs an `alone` row after every bounded row has finished, one such row at a time,
rows stay in candidate order, a start_first row still acts first; and the chat speed row is declared alone.
"""
from __future__ import annotations

import asyncio

from agentvault_registry.api_tests.federation_suite import decorator as dec
from agentvault_registry.api_tests.federation_suite.rig import AssertionResult
from agentvault_registry.api_tests.federation_suite.runner import execute_all


def _ok():
    return AssertionResult(passed=True, description="ok", budget_sec=1.0, elapsed_sec=0.0, polling_attempts=1)


def _spec(name, fn, **kw):
    return dec.FederationTestSpec(name=name, category="chat_federation", budget_sec=1.0, severity="low", requires=[],
                                  tags=["no-probe"], runner=fn, **kw)


def _row(name, log, running, pause=0.05):
    async def run(rig):
        log.append(("start", name, frozenset(running)))
        running.add(name)
        await asyncio.sleep(pause)
        running.discard(name)
        log.append(("end", name))
        return _ok()
    return run


async def test_an_alone_row_runs_after_every_bounded_row_and_nothing_runs_beside_it():
    log, running = [], set()
    specs = [_spec("n1", _row("n1", log, running)), _spec("speed", _row("speed", log, running), alone=True),
             _spec("n2", _row("n2", log, running)), _spec("other_speed", _row("other_speed", log, running), alone=True),
             _spec("n3", _row("n3", log, running)), _spec("n4", _row("n4", log, running))]
    outcomes = await execute_all(specs, rig=object(), concurrency=4)
    assert [o.spec.name for o in outcomes] == ["n1", "speed", "n2", "other_speed", "n3", "n4"], "rows stay in candidate order"
    assert all(o.state == "passed" for o in outcomes), [o.state for o in outcomes]
    starts = {e[1]: (i, e[2]) for i, e in enumerate(log) if e[0] == "start"}
    ends = {e[1]: i for i, e in enumerate(log) if e[0] == "end"}
    for alone in ("speed", "other_speed"):
        at, beside = starts[alone]
        assert beside == frozenset(), (alone, beside)
        assert all(ends[n] < at for n in ("n1", "n2", "n3", "n4")), log
        assert not [e for e in log[at + 1:ends[alone]] if e[0] == "start"], log
    assert ends["speed"] < starts["other_speed"][0], "one alone row at a time"


async def test_an_early_act_is_over_before_an_alone_row_and_its_verdict_comes_after_it():
    from agentvault_registry.api_tests.federation_suite.rig import DeferredCheck
    log, running = [], set()

    async def early(rig):
        log.append(("start", "early", frozenset(running)))
        running.add("early")
        await asyncio.sleep(0.05)
        running.discard("early")
        log.append(("end", "early"))

        async def check():
            log.append(("start", "verdict", frozenset(running)))
            return _ok()
        return DeferredCheck(check=check)
    specs = [_spec("speed", _row("speed", log, running), alone=True), _spec("early", early, start_first=True)]
    outcomes = await execute_all(specs, rig=object(), concurrency=1)
    assert [e[:2] for e in log] == [("start", "early"), ("end", "early"), ("start", "speed"), ("end", "speed"), ("start", "verdict")], log
    assert [o.state for o in outcomes] == ["passed", "passed"]


def test_the_chat_speed_row_is_declared_alone_and_no_other_is():
    from agentvault_registry.api_tests.federation_suite.tests import test_chat_latency_federation  # noqa: F401  (registers its rows)
    spec = next(s for s in dec.REGISTRY if s.name == "chat_latency_cross_frame_under_traffic")
    assert spec.alone is True
    assert [s.name for s in dec.REGISTRY if s.alone] == ["chat_latency_cross_frame_under_traffic"]
