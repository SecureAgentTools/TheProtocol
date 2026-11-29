"""V0674 74-JC (order gwo_1f1e06f0fe4998193e83322a; V0674 row 24, 73-R3's live finding, work room seq 1055): a declared jurisdiction profile
takes effect on every worker at once, on a REAL PostgreSQL through the REAL admin routes (routers/admin_jurisdiction PUT and DELETE).

Measured on V0673: each registry worker caches the profile (services/jurisdiction._CACHE); a PUT cleared only the worker that served it, so a
newly declared regulated act was not enforced on the other workers until their cache expired (the regulator gate needed a second look).

Pinned: the profile's cache carries ONE version for every worker, a stamp in Redis bumped after the write commits (PUT and DELETE); every
check reads the stamp, and a worker whose cached stamp differs reads the database. So the next request on ANY worker reads the new profile,
however long its cache would otherwise live. A Redis that cannot be read (absent, or raising) reads the database on every check rather than a
possibly stale cache: never fail open. And the cache still saves the database read while the stamp is unchanged (the hot path's reason to cache).

Two workers are two cache dicts swapped in turn; Redis is one shared stand-in. RED before: the second worker kept the old profile.
Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.background_tasks import leader  # noqa: E402
from agentvault_registry.routers import admin_jurisdiction as route  # noqa: E402
from agentvault_registry.services import jurisdiction as jur  # noqa: E402

OPEN = {"name": "Open", "version": 1, "features": {}}
STRICT = {"name": "Strict", "version": 2, "features": {"exchange": False}}


class FakeRedis:
    def __init__(self):
        self.kv, self.down = {}, False

    async def get(self, k):
        if self.down:
            raise ConnectionError("redis is down")
        v = self.kv.get(k)
        return None if v is None else str(v).encode()

    async def incr(self, k):
        if self.down:
            raise ConnectionError("redis is down")
        self.kv[k] = int(self.kv.get(k, 0)) + 1
        return self.kv[k]


@pytest.fixture
async def world(monkeypatch):
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    redis = FakeRedis()
    state = {"redis": redis}

    async def get_redis():
        return state["redis"]
    monkeypatch.setattr(leader, "get_redis", get_redis)
    monkeypatch.setattr(jur, "_CACHE_TTL_S", 3600.0)             # a cache that would live an hour: only the version can end it
    workers = [{"value": None, "loaded_at": 0.0, "stamp": None}, {"value": None, "loaded_at": 0.0, "stamp": None}]
    reads = []
    from agentvault_registry.services import exchange_service
    real_get_flag = exchange_service.get_flag

    async def counted(db, key):
        reads.append(key)
        return await real_get_flag(db, key)
    monkeypatch.setattr(exchange_service, "get_flag", counted)

    async def on(i, fn):
        monkeypatch.setattr(jur, "_CACHE", workers[i])
        async with mk() as db:
            return await fn(db)

    async def profile(i):
        return await on(i, lambda db: jur.get_profile(db))

    admin = SimpleNamespace(id=1)
    request = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"))

    async def put(i, doc):
        return await on(i, lambda db: route.put_jurisdiction_profile(request=request, profile=dict(doc), db=db, admin=admin))

    async def delete(i):
        return await on(i, lambda db: route.clear_jurisdiction_profile(request=request, db=db, admin=admin))
    yield SimpleNamespace(profile=profile, put=put, delete=delete, redis=redis, state=state, reads=reads, mk=mk)
    await engine.dispose()


def _name(p):
    return None if p is None else p["name"]


async def test_a_put_on_one_worker_is_enforced_by_the_other_on_its_next_request(world):
    await world.put(0, OPEN)
    assert _name(await world.profile(0)) == "Open" and _name(await world.profile(1)) == "Open"    # both workers cache it
    await world.put(0, STRICT)                                                                  # worker 0 serves the PUT
    assert _name(await world.profile(1)) == "Strict"                                            # worker 1's next request
    assert _name(await world.profile(0)) == "Strict"
    p = await world.profile(1)
    assert jur.evaluate(p, "exchange") == (False, "feature_denied:exchange")


async def test_a_delete_on_one_worker_is_seen_by_the_other_at_once(world):
    await world.put(0, STRICT)
    assert _name(await world.profile(1)) == "Strict"
    await world.delete(0)
    assert await world.profile(1) is None


async def test_the_cache_still_saves_the_database_read_while_the_version_is_unchanged(world):
    await world.put(0, STRICT)
    await world.profile(1)
    n = len(world.reads)
    for _ in range(5):
        assert _name(await world.profile(1)) == "Strict"
    assert len(world.reads) == n                                                                # no database read: same version


async def test_a_redis_that_cannot_be_read_reads_the_database_never_a_stale_cache(world):
    await world.put(0, OPEN)
    assert _name(await world.profile(1)) == "Open"
    world.redis.down = True                                                                     # Redis raising
    async with world.mk() as db:                                                                # a write that could bump nothing
        from agentvault_registry.services.exchange_service import set_flag
        import json
        await set_flag(db, jur.FLAG_KEY, json.dumps(dict(STRICT, declared_at="x"), sort_keys=True))
        await db.commit()
    assert _name(await world.profile(1)) == "Strict"
    world.state["redis"] = None                                                                 # Redis absent
    async with world.mk() as db:
        from agentvault_registry.services.exchange_service import set_flag
        await set_flag(db, jur.FLAG_KEY, "")
        await db.commit()
    assert await world.profile(1) is None


async def test_the_version_is_bumped_after_the_write_commits(world, monkeypatch):
    """A worker that reads the new version must find the new profile in the database: the bump follows the commit."""
    seen = []
    real_incr = world.redis.incr

    async def incr(k):
        async with world.mk() as db:                                                            # what a worker reading now would find
            from agentvault_registry.services.exchange_service import get_flag
            seen.append(await get_flag(db, jur.FLAG_KEY))
        return await real_incr(k)
    monkeypatch.setattr(world.redis, "incr", incr)
    await world.put(0, STRICT)
    assert seen and '"Strict"' in (seen[0] or "")
