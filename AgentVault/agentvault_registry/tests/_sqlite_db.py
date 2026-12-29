"""An in-memory SQLite database behind the AsyncSession calls a router makes, for route tests that must read REAL rows.

A filter that leaks shows only when rows are actually filtered: a fake session that answers canned rows, or a compiled
statement, cannot tell a WHERE clause that removes another person's row from one that keeps it. The registry's models
are Postgres-typed, so SQLite renders JSONB and ARRAY as JSON and INET as TEXT here (DDL only; the tests write plain
values). The shim answers the AsyncSession surface the routers use, synchronously underneath (one connection, so a
request served on another thread sees the same rows).
"""
from __future__ import annotations

from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import ARRAY, INET, JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool


@compiles(JSONB, "sqlite")
def _jsonb(_type, _compiler, **_kw):
    return "JSON"


@compiles(ARRAY, "sqlite")
def _array(_type, _compiler, **_kw):
    return "JSON"


@compiles(INET, "sqlite")
def _inet(_type, _compiler, **_kw):
    return "TEXT"


class _Savepoint:
    """What AsyncSession.begin_nested answers: `async with` it, and `rollback` gives back inside the block what was done since it began."""

    def __init__(self, session: Session):
        self.session = session

    async def __aenter__(self):
        self.sync = self.session.begin_nested()
        self.sync.__enter__()
        return self

    async def __aexit__(self, *error):
        return self.sync.__exit__(*error)

    async def rollback(self):
        self.sync.rollback()


class AsyncSessionShim:
    """The AsyncSession methods the routers await, over a synchronous Session."""

    def __init__(self, session: Session):
        self.sync = session

    async def execute(self, *a, **k):
        return self.sync.execute(*a, **k)

    async def scalar(self, *a, **k):
        return self.sync.scalar(*a, **k)

    async def get(self, *a, **k):
        return self.sync.get(*a, **k)

    def add(self, obj):
        self.sync.add(obj)

    def add_all(self, objs):
        self.sync.add_all(objs)

    async def delete(self, obj):
        self.sync.delete(obj)

    def begin_nested(self):
        return _Savepoint(self.sync)

    async def flush(self, *a, **k):
        self.sync.flush(*a, **k)

    async def commit(self):
        self.sync.commit()

    async def rollback(self):
        self.sync.rollback()

    def get_bind(self, *a, **k):              # V0690 90-RM: a row lock is taken only where the database has one
        return self.sync.get_bind(*a, **k)

    async def refresh(self, obj, *a, **k):
        self.sync.refresh(obj, *a, **k)

    async def close(self):
        pass


def sqlite_db(*models) -> AsyncSessionShim:
    """A fresh in-memory database holding the tables of `models`, and a session over it (objects stay loaded after a
    commit, as with the registry's own sessions)."""
    from agentvault_registry.models import Base

    from agentvault_registry.models import ChatRoomRole, ConversationParticipant

    models = list(models)
    if ConversationParticipant in models and ChatRoomRole not in models:
        models.append(ChatRoomRole)       # V0678 77-L5: the mention roster reads a room's roles with its participants
    from agentvault_registry.models import ChatBlock
    if ConversationParticipant in models and ChatBlock not in models:
        models.append(ChatBlock)          # V0690 90-RM: an invitation asks the invited person's blocks
    from agentvault_registry.models import Agent, ChatMessage, Organization, OrganizationMember
    if ChatMessage in models:             # V0690 90-CT: an agent's read asks which organization a speaker belongs to
        models += [m for m in (Agent, Organization, OrganizationMember) if m not in models]
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine, tables=[m.__table__ for m in models])
    from agentvault_registry.models import Developer
    if ConversationParticipant in models and Developer in models:     # V0690 90-RM: and their contact rule (migration 0160, no model)
        with engine.begin() as conn:
            for ddl in ("contact_policy VARCHAR(16) NOT NULL DEFAULT 'open'", "contact_price NUMERIC(24,8)",
                        "contact_currency VARCHAR(12)", "contact_purse_did VARCHAR(255)", "genesis JSON"):
                conn.exec_driver_sql(f"ALTER TABLE developers ADD COLUMN {ddl}")
    return AsyncSessionShim(Session(engine, expire_on_commit=False))
