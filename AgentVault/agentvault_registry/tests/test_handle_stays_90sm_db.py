"""V0691 90-SM C17: a public name is kept while other registries know somebody by it."""
from __future__ import annotations

import os

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import chat_service as cs  # noqa: E402

ME, OTHER = 1, 2
ELSEWHERE = "https://b.example"


@pytest.fixture
async def db():
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        for i, name in ((ME, "ada"), (OTHER, "bo")):
            session.add(models.Developer(id=i, name=name, email=f"{name}@example.org", hashed_password="x", is_verified=True,
                                         handle=name))
        await session.commit()
        yield session
    await engine.dispose()


async def _thread(db, *seats, host=None):
    """A room with the seats (ptype, id, state); `host` set: this registry holds a mirror of a room elsewhere."""
    conv = models.Conversation(kind="room", title="t", created_by_ptype="developer", created_by_id=str(OTHER),
                               host_registry=host, remote_ref="r1" if host else None)
    db.add(conv)
    await db.flush()
    for ptype, who, state in seats:
        db.add(models.ConversationParticipant(conversation_id=conv.id, ptype=ptype, state=state,
                                              developer_id=who if ptype == "developer" else None,
                                              remote_key=who if ptype == "remote" else None))
    await db.commit()


async def _refused(db, name, who=ME) -> str:
    with pytest.raises(cs.ChatError) as refusal:
        await cs.claim_handle(db, who, name)
    await db.rollback()
    assert refusal.value.status_code == 409
    return refusal.value.detail


async def _name(db, who=ME):
    return (await db.execute(text("SELECT handle FROM developers WHERE id = :i"), {"i": who})).scalar()


@pytest.mark.parametrize("state", ["active", "pending", "left"])
@pytest.mark.parametrize("where", ["a-room-elsewhere", "a-room-here-with-somebody-from-elsewhere"])
async def test_a_name_others_know_stays(db, state, where):
    if where == "a-room-elsewhere":
        await _thread(db, ("developer", ME, state), host=ELSEWHERE)
    else:
        await _thread(db, ("developer", ME, state), ("remote", f"eve@{ELSEWHERE}", "active"))
    assert await _refused(db, "adele") == "Other registries know you by this name, so it stays."
    assert await _name(db) == "ada"
    assert (await cs.claim_handle(db, ME, "Ada"))["claimed"]                  # letter case names nobody new


async def test_without_such_a_seat_a_name_changes(db):
    await _thread(db, ("developer", ME, "active"), ("developer", OTHER, "active"))
    await _thread(db, ("developer", OTHER, "active"), host=ELSEWHERE)         # somebody else's seat is not mine
    assert (await cs.claim_handle(db, ME, "adele"))["claimed"]
    assert await _name(db) == "adele"


@pytest.mark.parametrize("state", ["active", "pending"])
async def test_a_first_name_waits_while_a_seat_elsewhere_is_held(db, state):
    await db.execute(text("UPDATE developers SET handle = NULL WHERE id = :i"), {"i": ME})
    await db.commit()
    await _thread(db, ("developer", ME, state), host=ELSEWHERE)
    said = await _refused(db, "adele")
    assert said.startswith("You hold a seat in 1 conversation that reaches another registry") and said.endswith("Leave it first, then choose a name.")
    await _thread(db, ("developer", ME, state), ("remote", f"eve@{ELSEWHERE}", "active"))
    assert (await _refused(db, "adele")).startswith("You hold a seat in 2 conversations that reach ")
    assert await _name(db) is None
    await db.execute(text("UPDATE conversation_participants SET state = 'left' WHERE developer_id = :i"), {"i": ME})
    await db.commit()
    assert (await cs.claim_handle(db, ME, "adele"))["claimed"]
