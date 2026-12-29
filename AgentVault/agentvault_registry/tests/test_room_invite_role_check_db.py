"""Batch B, the cut (migration 0242_conv_part_role_invited), on a REAL PostgreSQL: the room invite through the real act.

Tables come from the model, which carries no role check, so the test adds ck_conv_part_role as the migrations leave it:
with 0214's check the invite fails with a check violation (the bug the act route hid until C3 opened `invite`), with
0242's it seats the invitee pending. Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import importlib.util
import os
import pathlib
import types

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.exc import IntegrityError  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import chat_rooms as rooms  # noqa: E402
from agentvault_registry.services import chat_service as cs  # noqa: E402

MIG = pathlib.Path(__file__).resolve().parent.parent / "alembic" / "versions" / "0242_conv_part_role_invited.py"
OWNER = cs.Actor("developer", developer_id=1, display_name="owner")


def _mig():
    spec = importlib.util.spec_from_file_location("m0242", MIG)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


async def _db(check: str):
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
        await conn.execute(text(f"ALTER TABLE conversation_participants ADD CONSTRAINT ck_conv_part_role CHECK ({check})"))
        # a person's contact rule (migration 0160, no model): an invitation reads it (V0690 90-RM)
        await conn.execute(text("ALTER TABLE developers ADD COLUMN contact_policy varchar(16) NOT NULL DEFAULT 'open', "
                                "ADD COLUMN contact_price numeric(24,8), ADD COLUMN contact_currency varchar(12), "
                                "ADD COLUMN contact_purse_did varchar(255), ADD COLUMN genesis jsonb"))
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as s:
        for i in (1, 3):
            s.add(models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.org", hashed_password="x"))
        await s.commit()
    return engine, maker


@pytest.fixture
def quiet(monkeypatch):
    async def _post(db_, conv, actor, actor_row, action, target_name=None, value=None, **_kw):   # V0670 70-C7: target_key, outcome_for
        await db_.commit()                                   # as the real one does: the act's rows are written here
        return types.SimpleNamespace(seq=1, card=None)
    monkeypatch.setattr(rooms, "_post_system", _post)       # the act's visible row is not this test's subject
    monkeypatch.setattr(cs, "serialize_message", lambda m: {"seq": m.seq})


async def _invite(maker):
    async with maker() as db:
        conv = await rooms.create_room(db, OWNER, "Work room", "topic", "invited")
        conv_id = conv.id
    async with maker() as db:
        await rooms.room_action(db, conv_id, OWNER, "invite", target_key="dev:3")
    return conv_id


async def test_control_with_0214s_check_the_invite_is_refused_by_the_database(quiet):
    engine, maker = await _db(_mig().PREVIOUS_ROLE_CHECK)
    try:
        with pytest.raises(IntegrityError, match="ck_conv_part_role"):
            await _invite(maker)
    finally:
        await engine.dispose()


async def test_with_0242s_check_the_invite_seats_the_invitee_pending(quiet):
    engine, maker = await _db(_mig().ROLE_CHECK)
    try:
        conv_id = await _invite(maker)
        async with maker() as db:
            row = (await db.execute(select(models.ConversationParticipant).where(
                models.ConversationParticipant.conversation_id == conv_id,
                models.ConversationParticipant.developer_id == 3))).scalars().one()
            assert (row.role, row.state) == ("invited", "pending")
    finally:
        await engine.dispose()
