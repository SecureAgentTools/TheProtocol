"""V0691: the listeners read their places a few at a time.

About sixty listeners start in the same second in every worker process, and each question to the database takes a connection of its
own. The double counts the sessions that are open at once; no database and no network. Red without the gate: sixty are open.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from agentvault_registry import database
from agentvault_registry.background_tasks import reactor_store

LISTENERS = 60


class _Result:
    def scalar_one_or_none(self):
        return None

    def fetchall(self):
        return []


class _Sessions:
    """Stands for database.AsyncSessionLocal: how many sessions were opened, and how many at once."""

    def __init__(self):
        self.opened = self.open = self.most = 0

    def __call__(self):
        outer = self

        class _Session:
            async def __aenter__(self):
                outer.opened += 1
                outer.open += 1
                outer.most = max(outer.most, outer.open)
                return self

            async def __aexit__(self, *exc):
                outer.open -= 1
                return False

            async def execute(self, *args, **kwargs):
                await asyncio.sleep(0.001)
                return _Result()

            async def commit(self):
                await asyncio.sleep(0)

        return _Session()


async def _start_of_a_process():
    """What the listeners ask at their start, and what they write once they run, all at once."""
    now = datetime.now(timezone.utc)
    calls = []
    for i in range(LISTENERS):
        name = f"gate-{i}"
        calls += [reactor_store.load_place(name), reactor_store.load_seen(name, 10),
                  reactor_store.save_place(name, now), reactor_store.note_seen(name, [f"evt-{i}"], 10)]
    await asyncio.wait_for(asyncio.gather(*calls), timeout=30)


def _run(monkeypatch):
    sessions = _Sessions()
    monkeypatch.setattr(database, "AsyncSessionLocal", sessions)
    asyncio.run(_start_of_a_process())
    return sessions


def test_the_store_holds_four_sessions_at_most_however_many_listeners_ask(monkeypatch):
    sessions = _run(monkeypatch)
    assert sessions.opened == 4 * LISTENERS      # every question was asked
    assert sessions.most == 4 and sessions.open == 0


def test_the_gate_belongs_to_the_running_loop(monkeypatch):
    """A second loop gets a gate of its own: with one semaphore for both, the waiting questions of the second would fail and, the
    store being fail-open, be left out without a word."""
    _run(monkeypatch)
    again = _run(monkeypatch)
    assert again.opened == 4 * LISTENERS and again.most == 4
