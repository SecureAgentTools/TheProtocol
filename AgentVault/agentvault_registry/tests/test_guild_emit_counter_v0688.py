"""V0688 87-FU: the Guild's event counter says what happened.

`_emit` counted every settle and every resolve as a failed emission (the counting line stood inside the branch that wakes a run), and a real
failure of any other event counted nothing. Now a failed emission counts under its own event type, for every type, and a successful one counts nothing.
"""
from __future__ import annotations

import inspect
import types

import pytest

from agentvault_registry.event_emitter import EventEmitter
from agentvault_registry.routers import guild

_SIGNATURE = inspect.signature(EventEmitter.emit_background)


class _Emitter:
    """Stands in for the event emitter: every call is bound against the real emit_background signature (a call the real one would refuse
    fails here), and what arrived is in `received`."""

    def __init__(self, fail: bool):
        self.fail, self.received = fail, []

    def emit_background(self, *args, **kw):
        bound = _SIGNATURE.bind(self, *args, **kw)
        bound.apply_defaults()
        if self.fail:
            raise RuntimeError("the emitter is down")
        self.received.append({k: v for k, v in bound.arguments.items() if k != "self"})

    def types(self):
        return [r["event_type"] for r in self.received]


@pytest.fixture()
def rig(monkeypatch):
    counted = []
    monkeypatch.setattr(guild, "_count_silent", lambda kind: counted.append(kind))
    monkeypatch.setattr("agentvault_registry.services.workflows.wake_for_order", lambda agg: None, raising=False)

    def use(fail: bool):
        em = _Emitter(fail)
        monkeypatch.setattr("agentvault_registry.event_emitter.get_event_emitter", lambda: em)
        return em
    return types.SimpleNamespace(counted=counted, use=use)


def test_a_settle_that_was_emitted_counts_nothing(rig):
    em = rig.use(False)
    guild._emit("GuildOrderSettled", "o1", {})
    guild._emit("GuildOrderResolved", "o2", {})
    assert em.types() == ["GuildOrderSettled", "GuildOrderResolved"] and rig.counted == []
    assert [r["aggregate_id"] for r in em.received] == ["o1", "o2"] and all(r["data"] == {} for r in em.received)


def test_a_failed_emission_of_another_event_counts_under_its_own_type(rig):
    em = rig.use(True)
    guild._emit("GuildBidPlaced", "o1", {})
    assert rig.counted == ["emit_failed:GuildBidPlaced"] and em.received == []


def test_a_failed_settle_emission_counts_once(rig):
    em = rig.use(True)
    guild._emit("GuildOrderSettled", "o1", {})
    assert rig.counted == ["emit_failed:GuildOrderSettled"] and em.received == []
