"""V0682 82-S3 (F8): a class-based worker can say its cycle failed without raising, and the vitals stamp says so.

The worker base (background_tasks/_worker_base.py) stamped a cycle ok unless `_cycle_once()` raised. A worker that
carries on past a source it could not read (the forensic scanner skipped a rail or the store's scan and kept the rest)
had no way to say so, and its cycle read as a clean one: last success fresh, nothing to see. `self._fail(reason)` inside
the cycle is that way now (vitals.CycleContext.fail for class-based workers): the cycle is stamped an error with the
reason, and the next cycle starts clean.

Through the base's real loop, leadership granted and the vitals stamp recorded. RED on F7 (053806d02): the base has no
`_fail`, so the cycle dies of an AttributeError instead of stamping the reason. Controls: a cycle that reads everything
is stamped ok; a cycle after a failed one is stamped ok again.
"""
from __future__ import annotations

import pytest

from agentvault_registry.background_tasks import _worker_base as wb


class _Worker(wb.BackgroundWorker):
    worker_id = "test_cycle_failure_worker"
    leader_key = "test_cycle_failure_worker:leader"
    cold_start_delay_sec = 0
    interval_sec = 0

    def __init__(self, plan):
        super().__init__()
        self.plan = list(plan)          # one entry per cycle: a reason to fail with, or None

    async def _cycle_once(self) -> None:
        reason = self.plan.pop(0)
        self._stats = {"cycle": "ran"}
        if reason:
            self._fail(reason)


async def _run(monkeypatch, plan):
    stamps = []
    worker = _Worker(plan)

    async def leader(_key):
        return True

    async def stamp(worker_id, outcome, *, duration_ms=None, error=None, stats=None):
        stamps.append((worker_id, outcome, error))
        if not worker.plan:
            worker.running = False

    monkeypatch.setattr(wb, "try_acquire_leadership", leader)
    monkeypatch.setattr(wb._vitals, "stamp", stamp)
    worker.running = True
    await wb.asyncio.wait_for(worker._run_loop(), timeout=10)
    return stamps


async def test_a_cycle_that_could_not_read_a_source_is_stamped_an_error_with_the_reason(monkeypatch):
    stamps = await _run(monkeypatch, ["could not read: store scan answered 503"])
    assert stamps == [("test_cycle_failure_worker", wb._vitals.OUTCOME_ERROR, "could not read: store scan answered 503")]


async def test_control_a_cycle_that_read_everything_is_stamped_ok(monkeypatch):
    stamps = await _run(monkeypatch, [None])
    assert stamps == [("test_cycle_failure_worker", wb._vitals.OUTCOME_OK, None)]


async def test_control_the_cycle_after_a_failed_one_starts_clean(monkeypatch):
    stamps = await _run(monkeypatch, ["rail x: ProgrammingError", None])
    assert [s[1] for s in stamps] == [wb._vitals.OUTCOME_ERROR, wb._vitals.OUTCOME_OK], stamps
    assert stamps[1][2] is None
