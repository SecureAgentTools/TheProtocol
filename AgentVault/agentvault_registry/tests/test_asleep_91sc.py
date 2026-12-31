"""V0691 91-SC: the loops that take something away on a date ask first whether the network was off, and from how long a gap it
counts is a setting. The counting itself runs on a real database (test_asleep_91sc_db.py)."""
from __future__ import annotations

import asyncio
import datetime as dt
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from agentvault_registry.background_tasks import a2a_payment_expiry, contract_reaper, guild_order_reaper, leader, vitals
from agentvault_registry.services import asleep, spend_approvals, step_notices, step_outbox


@pytest.mark.parametrize("set_to, minutes", [(None, 15), ("60", 60), ("1", 5), ("nonsense", 15), ("0", None), ("-3", None)])
def test_from_how_long_a_gap_it_counts(monkeypatch, set_to, minutes):
    if set_to is None:
        monkeypatch.delenv("ASLEEP_COUNTS_AFTER_MINUTES", raising=False)
    else:
        monkeypatch.setenv("ASLEEP_COUNTS_AFTER_MINUTES", set_to)
    assert asleep.threshold() == (None if minutes is None else dt.timedelta(minutes=minutes))


async def _one_cycle(monkeypatch, loop, sweeps, ok):
    """Run one cycle of a loop and say in which order it asked and swept."""
    did = []

    async def awake():
        did.append("asked")
        return ok

    async def leads(_name):
        return True

    async def nothing(*a, **k):
        return 0

    @asynccontextmanager
    async def cycle(_name):
        yield SimpleNamespace(note=lambda **k: None)

    async def stop(_seconds):
        raise asyncio.CancelledError

    monkeypatch.setattr(asleep, "awake", awake)
    monkeypatch.setattr(leader, "try_acquire_leadership", leads)
    monkeypatch.setattr(vitals, "register", nothing)
    monkeypatch.setattr(vitals, "cycle", cycle)
    for module, name in sweeps:
        async def swept(*a, _name=name, **k):
            did.append(_name)
            return 0
        monkeypatch.setattr(module, name, swept)
    for module, name in ((step_notices, "sweep_spend"), (spend_approvals, "ring_owners")):
        monkeypatch.setattr(module, name, nothing)
    for module in (guild_order_reaper, contract_reaper):
        monkeypatch.setattr(module, "_mend_cards", nothing)
        monkeypatch.setattr(module, "_stop", False)
    monkeypatch.setattr(guild_order_reaper, "_resend_notices", nothing)
    monkeypatch.setattr(guild_order_reaper, "close_code_changes", nothing)
    monkeypatch.setattr(asyncio, "sleep", stop)
    with pytest.raises(asyncio.CancelledError):
        await loop()
    return did


LOOPS = {
    "orders": (lambda: guild_order_reaper._loop(), ((guild_order_reaper, "_sweep_once"), (guild_order_reaper, "remind_deadlines"))),
    "contracts": (lambda: contract_reaper._loop(), ((contract_reaper, "_sweep_once"), (contract_reaper, "remind_deadlines"))),
    "payments": (lambda: a2a_payment_expiry.a2a_payment_expiry_loop(), ((a2a_payment_expiry, "_expire_stale_tokens"),)),
}


@pytest.mark.parametrize("which", sorted(LOOPS))
async def test_a_loop_asks_first_and_then_sweeps(monkeypatch, which):
    loop, sweeps = LOOPS[which]
    assert await _one_cycle(monkeypatch, loop, sweeps, True) == ["asked"] + [name for _m, name in sweeps]


@pytest.mark.parametrize("which", sorted(LOOPS))
async def test_a_loop_that_cannot_be_told_sweeps_nothing(monkeypatch, which):
    loop, sweeps = LOOPS[which]
    assert await _one_cycle(monkeypatch, loop, sweeps, False) == ["asked"]


async def test_a_count_that_fails_says_no(monkeypatch):
    from agentvault_registry import database

    @asynccontextmanager
    async def broken():
        raise RuntimeError("no database")
        yield

    monkeypatch.setattr(database, "get_db_context", broken)
    assert await asleep.awake() is False


# ── who reads why ─────────────────────────────────────────────────────────

_SAID = {"before": "2026-12-01T10:00:00+00:00", "until": "2026-12-01T20:00:00+00:00"}
_SAME = {"before": "2026-12-01T10:00:00+00:00", "until": "2026-12-01T10:00:00+00:00"}
_PARTIES = {"poster_did": "did:a:poster", "worker_did": "did:a:worker", "client_did": "did:a:client", "provider_did": "did:a:provider"}


def test_both_sides_hear_of_a_date_that_moved_and_nobody_of_one_that_stayed():
    assert step_notices.order_steps("dates_moved", "registry", _SAID, _PARTIES, []) == [("O23", "did:a:worker"), ("O23", "did:a:poster")]
    assert step_notices.contract_steps("dates_moved", "registry", _SAID, _PARTIES, []) == [("C18", "did:a:client"), ("C18", "did:a:provider")]
    assert step_notices.order_steps("dates_moved", "registry", _SAME, _PARTIES, []) == []
    assert step_notices.contract_steps("dates_moved", "registry", _SAME, _PARTIES, []) == []
    assert "dates_moved" in step_notices.ORDER_EVENTS and "dates_moved" in step_notices.CONTRACT_EVENTS


def test_the_line_says_the_new_date_also_where_it_lies_behind():
    for code, ref in (("O23", "(order x1)"), ("C18", "(contract x1)")):
        said = step_notices.sentence(code, {"id": "x1", "title": "the work", "until": _SAID["until"]})
        assert "network that holds it was off" in said and "New date: 01 Dec 20:00 UTC." in said and said.endswith(ref), said
    assert "New date" not in step_notices.sentence("O23", {"id": "x1", "title": "t", "until": "nonsense"})


def test_an_agent_of_another_network_is_told_and_no_state_of_its_work_moves():
    from agentvault_registry.routers.guild import GuildNoticeIn
    assert step_outbox.row_at_home("dates_moved", None, None) == ("O23", None)
    assert step_notices.ROWS["O23"].kind == "dates_moved" and step_notices.ROWS["C18"].kind is None
    body = GuildNoticeIn(order_id="gwo_1", kind="dates_moved", worker_did="did:a:worker", again_until=_SAID["until"])
    assert body.kind == "dates_moved"


def test_a_time_off_is_said_in_minutes_hours_or_days():
    assert [asleep._span(dt.timedelta(**k)) for k in ({"minutes": 20}, {"minutes": 119}, {"hours": 3}, {"hours": 47}, {"days": 3})] == [
        "20 minutes", "119 minutes", "3 hours", "47 hours", "3 days"]
