"""V0691 91-AO: the pass that looks for the first days reports its outcome to the worker vitals: ok where every row was looked for,
an error where some could not be, so a loop that turns while the record does not answer does not look healthy."""
import asyncio

import pytest

from agentvault_registry import database
from agentvault_registry.background_tasks import leader, vitals
from agentvault_registry.services import org_times


class _Stop(BaseException):
    pass


class _Rows:
    def first(self):
        return ("a row",)


class _Db:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def execute(self, *a, **k):
        return _Rows()

    async def commit(self):
        pass


@pytest.mark.asyncio
@pytest.mark.parametrize("left,outcome", [(0, vitals.OUTCOME_OK), (3, vitals.OUTCOME_ERROR)])
async def test_each_pass_stamps_what_became_of_it(monkeypatch, left, outcome):
    stamped, slept = [], []

    async def sleep(seconds):
        slept.append(seconds)
        if len(slept) > 1:          # a second wait: the pass left rows, and the loop goes on
            raise _Stop

    async def leads(_worker):
        return True

    async def seek(_db):
        return left

    async def stamp(worker_id, what, **_more):
        stamped.append((worker_id, what))

    monkeypatch.setattr(asyncio, "sleep", sleep)
    monkeypatch.setattr(database, "AsyncSessionLocal", _Db)
    monkeypatch.setattr(leader, "try_acquire_leadership", leads)
    monkeypatch.setattr(org_times, "seek_first_days", seek)
    monkeypatch.setattr(vitals, "stamp", stamp)
    if left:
        with pytest.raises(_Stop):
            await org_times.first_days_once()
    else:
        await org_times.first_days_once()
    assert stamped == [("org_times_first_days", outcome)]
