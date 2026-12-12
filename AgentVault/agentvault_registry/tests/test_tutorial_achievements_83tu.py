"""V0683 83-TU: every frame's achievement catalog holds the rows the tutorials record, and a record with no payout is not
shown as one to claim.

Before: nothing seeded the catalog, so the console's record of each finished track answered 404 ("Unknown achievement
type") and nothing was kept. RED on fe0bba062: no migration, the record is a 404, and /achievements/me counts every
record that paid nothing as pending.
    python3 -m pytest agentvault_registry/tests/test_tutorial_achievements_83tu.py -q
"""
from __future__ import annotations

import asyncio
import importlib
import importlib.util
import pathlib
import types

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi import HTTPException
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from agentvault_registry import models

ach = importlib.import_module("agentvault_registry.routers.achievements")
funding = importlib.import_module("agentvault_registry.services.reward_funding")

PATH = pathlib.Path(models.__file__).resolve().parents[2] / "alembic" / "versions" / "0314_tutorial_achievements.py"
ME = types.SimpleNamespace(id=7)


@compiles(JSONB, "sqlite")
def _jsonb_on_sqlite(_type, _compiler, **_kw):
    return "JSON"


def _migration():
    spec = importlib.util.spec_from_file_location("mig0314", PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.down_revision == "0313_audit_read_question" and len(mod.revision) <= 32
    return mod


def _run_step(engine, step):
    with engine.begin() as conn, Operations.context(MigrationContext.configure(conn)):
        step()


class Db:
    """The calls the routes make on their async session, on a plain one."""

    def __init__(self, session):
        self.s = session

    async def execute(self, stmt):
        return self.s.execute(stmt)

    def add(self, obj):
        self.s.add(obj)

    async def commit(self):
        self.s.commit()

    async def rollback(self):
        self.s.rollback()


@pytest.fixture
def engine(monkeypatch):
    async def no_money(*a, **k):
        raise AssertionError("a tutorial record pays nothing: the treasury was asked")
    monkeypatch.setattr(funding, "fund_reward_via_waterfall", no_money)
    e = sa.create_engine("sqlite://")
    for table in (models.AchievementReward.__table__, models.DeveloperAchievement.__table__):
        table.create(e)
    return e


def _catalog(engine) -> dict:
    with Session(engine) as s:
        return {r.achievement_type: r for r in s.scalars(sa.select(models.AchievementReward))}


def _record(session, kind):
    return asyncio.run(ach.record_achievement(request=ach.RecordAchievementRequest(achievement_type=kind),
                                              current_developer=ME, db=Db(session)))


def _mine(session):
    return asyncio.run(ach.get_my_achievements(current_developer=ME, db=Db(session)))


def test_the_catalog_has_every_track_and_a_finished_one_is_recorded(engine):
    with Session(engine) as s, pytest.raises(HTTPException) as e:
        _record(s, "tutorial_agent_lifecycle")                 # before: nothing to record into
    assert e.value.status_code == 404
    mig = _migration()
    _run_step(engine, mig.upgrade)
    rows = _catalog(engine)
    assert len(rows) == 18 and "all_tutorials_complete" in rows
    assert all(r.enabled and r.payout_avt == 0 and r.achievement_name for r in rows.values())
    with Session(engine) as s:
        out = _record(s, "tutorial_agent_lifecycle")
        assert out["status"] == "awarded" and out["achievement"]["payout_avt"] == 0
        assert _record(s, "tutorial_agent_lifecycle")["status"] == "already_earned"
        mine = _mine(s)
        assert mine["total"] == 1 and mine["pending_count"] == 0      # nothing to claim


def test_only_a_record_that_would_be_paid_is_pending(engine):
    _run_step(engine, _migration().upgrade)
    with Session(engine) as s:
        for kind in ("tutorial_federation", "tutorial_jurisdiction", "tutorial_organizations"):
            _record(s, kind)
        s.execute(sa.update(models.AchievementReward).where(
            models.AchievementReward.achievement_type == "tutorial_federation").values(payout_avt=2.0))
        s.execute(sa.update(models.AchievementReward).where(
            models.AchievementReward.achievement_type == "tutorial_jurisdiction").values(payout_avt=2.0, enabled=False))
        s.commit()
        assert _mine(s)["pending_count"] == 1                      # the one claim-pending would pay


def test_a_second_run_adds_nothing_and_an_admins_own_row_is_left_as_it_is(engine):
    with Session(engine) as s:
        s.add(models.AchievementReward(achievement_type="tutorial_federation", achievement_name="Our federation badge",
                                       payout_avt=3.0, enabled=False))
        s.commit()
    mig = _migration()
    _run_step(engine, mig.upgrade)
    _run_step(engine, mig.upgrade)
    rows = _catalog(engine)
    assert len(rows) == 18
    mine = rows["tutorial_federation"]
    assert (mine.achievement_name, mine.payout_avt, mine.enabled) == ("Our federation badge", 3.0, False)
    _run_step(engine, mig.downgrade)
    assert set(_catalog(engine)) == {"tutorial_federation"}      # the paying row stays


def test_the_downgrade_leaves_what_members_earned(engine):
    mig = _migration()
    _run_step(engine, mig.upgrade)
    with Session(engine) as s:
        _record(s, "tutorial_agent_lifecycle")
    _run_step(engine, mig.downgrade)
    assert _catalog(engine) == {}
    with Session(engine) as s:
        assert [a.achievement_type for a in s.scalars(sa.select(models.DeveloperAchievement))] == ["tutorial_agent_lifecycle"]
