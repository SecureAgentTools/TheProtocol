"""V0670 70-C9: the stated identity of a member on another registry, read back from a REAL Postgres (the JSONB column of migration 0247).

`chat_service.remote_identities` reads `conversation_participants.remote_identity` with raw SQL (a JSONB value comes back as a dict on Postgres, as text on SQLite): the seat joined
last says the identity now, as it says the name; a member with none, and a local principal, are absent. The SQLite tests (test_chat_remote_faces_v0670.py) pin the rules; this one
pins the store.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import datetime as dt
import os
import uuid

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

KEY = "commander@https://eu.theprotocol.cloud"
OLD = {"flare_tier": "nova"}
NEW = {"flare_tier": "blackhole", "flare_encirclement_variant": "event-horizon"}


@pytest.fixture
async def maker():
    from agentvault_registry.models import Base
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def _seat(s, conv_id, key, identity, joined):
    from agentvault_registry.models import ConversationParticipant
    s.add(ConversationParticipant(id=str(uuid.uuid4()), conversation_id=conv_id, ptype="remote", remote_key=key, role="member", state="active",
                                  remote_identity=identity, joined_at=joined))


async def test_the_seat_joined_last_states_the_identity_and_a_member_with_none_is_absent(maker):
    from agentvault_registry.models import Conversation
    from agentvault_registry.services import chat_service as cs
    now = dt.datetime.now(dt.timezone.utc)
    async with maker() as s:
        convs = []
        for _ in range(3):
            c = Conversation(id=str(uuid.uuid4()), kind="room", title="r", created_by_ptype="developer", created_by_id="1")
            s.add(c)
            convs.append(c.id)
        await s.flush()
        await _seat(s, convs[0], KEY, OLD, now - dt.timedelta(days=2))
        await _seat(s, convs[1], KEY, NEW, now)
        await _seat(s, convs[2], "ada@https://asia.theprotocol.cloud", None, now)
        await s.commit()
    async with maker() as s:
        got = await cs.remote_identities(s, [f"rem:{KEY}", "rem:ada@https://asia.theprotocol.cloud", "dev:5", "agt:did:x:y"])
    assert got == {f"rem:{KEY}": NEW}, "the later seat wins; a member with no stated identity and the local principals read none"
    async with maker() as s:
        assert await cs.remote_identities(s, ["dev:5"]) == {} and await cs.remote_identities(s, []) == {}
