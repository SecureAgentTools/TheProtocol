"""V0692 92-CN point 14: a key makes no key that lives longer than itself.

  1. A key with an end makes a key that ends no later, on both doors and whatever life is asked for. A key without an end, and a
     signed-in person, make what they did before.
  2. The answer and both lists say which key made a key.
  3. Revoking a key with also_made takes the keys it made and theirs, and nobody else's.

The routes, the key sign-in and the store are real.

REAL Postgres (FIRMS_TEST_DB) it may wipe; skipped without it."""
import asyncio
import os
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

URL = os.environ.get("FIRMS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres database it may wipe: set FIRMS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from agentvault_registry import models, security  # noqa: E402
from agentvault_registry.database import get_db  # noqa: E402
from agentvault_registry.errors import register_error_handlers  # noqa: E402
from agentvault_registry.routers import auth_secure, developers  # noqa: E402

AUTH, MINE = "/api/v1/auth/api-keys", "/api/v1/developers/me/apikeys"
def _now():
    return datetime.now(timezone.utc)


@pytest.fixture
async def reg(monkeypatch):
    monkeypatch.delenv("REDIS_URL", raising=False)
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as db:
        for i in (1, 2):
            db.add(models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.invalid", hashed_password="x", handle=f"d{i}",
                                    is_verified=True, is_admin=False))
        await db.commit()

    async def _db():
        async with maker() as db:
            yield db
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(auth_secure.router, prefix="/api/v1")
    app.include_router(developers.router, prefix="/api/v1")
    app.dependency_overrides[get_db] = _db
    http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://reg")

    class Reg:
        async def key(self, *, days=None, developer=1, made_by=None, scopes=("*",)):
            """A key already held: (plain, row id, its end)."""
            plain = security.generate_secure_api_key()
            end = None if days is None else _now() + timedelta(days=days)
            async with maker() as db:
                row = models.DeveloperApiKey(developer_id=developer, key_prefix="avreg_", hashed_key=security.hash_api_key(plain),
                                             key_sha256=security.api_key_lookup_hash(plain), description="held", is_active=True,
                                             scopes=list(scopes), expires_at=end, created_at=_now())
                if made_by is not None:
                    row.made_by_key_id = made_by
                db.add(row)
                await db.commit()
                return plain, row.id, end

        async def call(self, method, path, *, key=None, developer=1, **kw):
            token = key or security.create_access_token({"sub": str(developer)}, token_version=0)
            # its own task: what one request notes about its key stays with that request, as on a server
            return await asyncio.create_task(http.request(method, path, headers={"Authorization": f"Bearer {token}"}, **kw))

        async def row(self, key_id):
            async with maker() as db:
                return (await db.execute(select(models.DeveloperApiKey).where(models.DeveloperApiKey.id == key_id))).scalar_one()

        async def active(self, *ids):
            return [(await self.row(i)).is_active for i in ids]

    yield Reg()
    await http.aclose()
    await engine.dispose()


def _end(info):
    value = info["expires_at"]
    return None if value is None else datetime.fromisoformat(value.replace("Z", "+00:00"))


@pytest.mark.parametrize("body", [{"key_name": "k", "expires_in_days": 0}, {"key_name": "k", "expires_in_days": 400}, "a bare name"])
async def test_a_key_with_an_end_makes_none_that_lives_longer(reg, body):
    plain, kid, end = await reg.key(days=10)
    r = await reg.call("POST", AUTH, key=plain, json=body)
    assert r.status_code == 200, r.status_code
    said = r.json()["api_key_info"]
    assert _end(said) == end and said["made_by_key_id"] == kid, said
    row = await reg.row(said["id"])
    assert row.expires_at == end and row.made_by_key_id == kid


async def test_a_shorter_life_than_the_makers_is_kept(reg):
    plain, kid, end = await reg.key(days=10)
    said = (await reg.call("POST", AUTH, key=plain, json={"key_name": "k", "expires_in_days": 1})).json()["api_key_info"]
    assert _now() < _end(said) < end and said["made_by_key_id"] == kid, said


async def test_the_other_door_holds_the_same(reg):
    plain, kid, end = await reg.key(days=10)
    r = await reg.call("POST", MINE, key=plain, json={"description": "k"})
    assert r.status_code in (200, 201), r.status_code
    said = r.json()["api_key_info"]
    assert _end(said) == end and said["made_by_key_id"] == kid, said


async def test_a_key_without_an_end_and_a_person_make_what_they_did(reg):
    plain, kid, _ = await reg.key()
    by_key = (await reg.call("POST", AUTH, key=plain, json={"key_name": "k", "expires_in_days": 0})).json()["api_key_info"]
    assert _end(by_key) is None and by_key["made_by_key_id"] == kid, by_key
    signed_in = (await reg.call("POST", AUTH, json={"key_name": "k", "expires_in_days": 0})).json()["api_key_info"]
    assert _end(signed_in) is None and signed_in["made_by_key_id"] is None, signed_in


async def test_both_lists_say_which_key_made_a_key(reg):
    _, maker_id, _ = await reg.key()
    _, child, _ = await reg.key(made_by=maker_id)
    for path in (AUTH, MINE):
        r = await reg.call("GET", path)
        assert r.status_code == 200, r.text
        assert {k["id"]: k["made_by_key_id"] for k in r.json()} == {maker_id: None, child: maker_id}, path


async def _chain(reg):
    """A made B, B made C; D is another key of the same person; E is another person's and names A."""
    _, a, _ = await reg.key()
    _, b, _ = await reg.key(made_by=a)
    _, c, _ = await reg.key(made_by=b)
    _, d, _ = await reg.key()
    _, e, _ = await reg.key(developer=2, made_by=a)
    return a, b, c, d, e


async def test_revoking_a_key_alone_leaves_what_it_made(reg):
    a, b, c, d, e = await _chain(reg)
    r = await reg.call("DELETE", f"{AUTH}/{a}")
    assert r.status_code == 200 and r.json()["also_revoked"] == 0, r.text
    assert await reg.active(a, b, c, d, e) == [False, True, True, True, True]


@pytest.mark.parametrize("path", [AUTH, MINE])
async def test_revoking_with_also_made_takes_the_chain_and_nothing_else(reg, path):
    a, b, c, d, e = await _chain(reg)
    await reg.call("DELETE", f"{AUTH}/{b}")             # the one in the middle is gone already: what it made still goes
    r = await reg.call("DELETE", f"{path}/{a}", params={"also_made": "true"})
    assert r.status_code in (200, 204), r.text
    if path == AUTH:
        assert r.json()["also_revoked"] == 1, r.json()
    assert await reg.active(a, b, c, d, e) == [False, False, False, True, True]


async def test_another_persons_key_is_neither_revoked_nor_walked_from(reg):
    a, b, c, d, e = await _chain(reg)
    r = await reg.call("DELETE", f"{AUTH}/{a}", developer=2, params={"also_made": "true"})
    assert r.status_code == 404 and await reg.active(a, b, c, d, e) == [True] * 5, r.text
