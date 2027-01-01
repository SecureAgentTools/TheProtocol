"""Row locks that read again, after writing what the session holds (V0688 88-OS). Every locking read of the ledger is here, and every read that reads a row again.

A session keeps the object of a row it has read, and SELECT FOR UPDATE leaves that object's values alone unless it is told
to read them again (populate_existing): a balance computed from it was the one of before the lock. Reading again in turn
drops, without a word, what the session has changed and not yet written (the service's sessions do not autoflush). So each
of these flushes first, then locks, then reads again. A flush does not make a value right that was computed from an
unlocked read: a caller locks BEFORE it reads what it computes from.
"""
import functools
import inspect

from sqlalchemy import select

from .models import AgentTEGProfile


def for_update(db, statement, **lock):
    """The result of `statement` (a select) with its rows locked and read again. `lock` goes to with_for_update."""
    db.flush()
    return db.execute(statement.with_for_update(**lock).execution_options(populate_existing=True))


async def for_update_async(session, statement):
    await session.flush()
    return await session.execute(statement.with_for_update().execution_options(populate_existing=True))


def locking(db, query):
    """`query` (the Query API) with its rows locked and read again."""
    db.flush()
    return query.with_for_update().populate_existing()


def read_again(db, query):
    """`query` (the Query API) read again as the database has it now, without a lock; what the session holds is written first."""
    db.flush()
    return query.populate_existing()


def row_again(db, model, ident):
    """The row `ident` of `model` as the database has it now, without a lock; what the session holds is written first."""
    db.flush()
    return db.get(model, ident, populate_existing=True)


def _profiles(agent_ids):
    """One order for everybody who locks several profiles (by agent_id), so two of them cannot wait for each other."""
    return (select(AgentTEGProfile).where(AgentTEGProfile.agent_id.in_(sorted(set(agent_ids))))
            .order_by(AgentTEGProfile.agent_id))


def lock_profiles(db, agent_ids) -> dict:
    """The profiles of `agent_ids` under their row locks, by agent_id; one that does not exist is not in the answer."""
    return {p.agent_id: p for p in for_update(db, _profiles(agent_ids)).scalars().all()}


def lock_profile(db, agent_id: str):
    return lock_profiles(db, [agent_id]).get(agent_id)


async def lock_profiles_async(session, agent_ids) -> dict:
    return {p.agent_id: p for p in (await for_update_async(session, _profiles(agent_ids))).scalars().all()}


async def lock_profile_async(session, agent_id: str):
    return (await lock_profiles_async(session, [agent_id])).get(agent_id)


def releases_locks(route):
    """For an `async def` route that locks rows in its sync session `db`: nothing stays locked when it ends. Left to the
    session's closing, a refusal after the lock would keep the row locked while the answer is sent, and the next request
    for that row would wait for it inside the event loop, which then cannot close the session."""
    signature = inspect.signature(route)

    @functools.wraps(route)
    async def released(*args, **kwargs):
        try:
            return await route(*args, **kwargs)
        finally:
            # FastAPI passes `db` by name; a route that another function calls may get it by position
            signature.bind(*args, **kwargs).arguments["db"].rollback()
    return released
