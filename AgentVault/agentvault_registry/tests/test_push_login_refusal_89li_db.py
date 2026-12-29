"""V0689 89-LI, on a REAL Postgres: a sign-in can be refused without a session with the same proof that approves it.

The proof is a real one (a P-256 key signs the authenticator data and the client data as a phone does), so what the route
accepts and refuses is measured, not stubbed.

Skipped unless DISPUTES_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import importlib.util
import json
import os
import pathlib
import uuid
from types import SimpleNamespace

import pytest

DB = os.environ.get("DISPUTES_TEST_DB")
if not DB:
    pytest.skip("needs a REAL Postgres it may wipe: set DISPUTES_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from cryptography.hazmat.primitives import hashes  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

VERSIONS = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions"


def b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

CRED = "credential-of-the-phone"


async def _migrate(conn, name):
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext
    spec = importlib.util.spec_from_file_location(name, VERSIONS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    def go(sync_conn):
        with Operations.context(MigrationContext.configure(sync_conn)):
            mod.upgrade()
    await conn.run_sync(go)


def _cose(key) -> bytes:
    pub = key.public_key().public_numbers()
    return (bytes([0xA5, 0x01, 0x02, 0x03, 0x26, 0x20, 0x01, 0x21, 0x58, 0x20]) + pub.x.to_bytes(32, "big")
            + bytes([0x22, 0x58, 0x20]) + pub.y.to_bytes(32, "big"))


@pytest.fixture
async def world():
    from agentvault_registry.models import Base, Developer
    engine = create_async_engine(DB, pool_size=3)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
        await _migrate(conn, "0135_push_login_approvals")
    maker = async_sessionmaker(engine, expire_on_commit=False)
    key = ec.generate_private_key(ec.SECP256R1())
    async with maker() as db:
        person = Developer(name="Person", email="p@example.test", hashed_password="x", is_verified=True)
        db.add(person)
        await db.flush()
        dev = person.id
        device = (await db.execute(text(
            "INSERT INTO device_push_registrations (developer_id, platform, rail, target, enabled, webauthn_credential_id, "
            "webauthn_public_key, webauthn_sign_count) VALUES (:d, 'android', 'webpush', 'https://push.example.test/1', true, "
            ":c, :k, 0) RETURNING id"), {"d": dev, "c": CRED, "k": b64u(_cose(key))})).scalar()
        await db.commit()
    yield SimpleNamespace(maker=maker, dev=dev, device=device, key=key)
    await engine.dispose()


async def _ask(world, *, seconds: int = 90) -> tuple[str, str]:
    aid, challenge = f"lgn_{uuid.uuid4().hex}", hashlib.sha256(uuid.uuid4().bytes).hexdigest()
    async with world.maker() as db:
        await db.execute(text(
            "INSERT INTO login_approvals (id, developer_id, challenge_hash, nonce, expires_at) VALUES (:i, :d, :h, 'n', :x)"),
            {"i": aid, "d": world.dev, "h": challenge,
             "x": dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=seconds)})
        await db.commit()
    return aid, challenge


def _proof(world, challenge: str, *, key=None, flags: int = 0x05, count: int = 7, credential: str = CRED):
    from agentvault_registry.routers.push_login import DirectApproveIn
    client = json.dumps({"type": "webauthn.get", "challenge": b64u(bytes.fromhex(challenge)), "origin": "http://localhost"}).encode()
    auth = hashlib.sha256(b"localhost").digest() + bytes([flags]) + count.to_bytes(4, "big")
    signature = (key or world.key).sign(auth + hashlib.sha256(client).digest(), ec.ECDSA(hashes.SHA256()))
    return DirectApproveIn(credential_id=credential, authenticator_data=b64u(auth), client_data_json=b64u(client),
                           signature=b64u(signature))


def _request():
    return SimpleNamespace(url=SimpleNamespace(hostname="localhost"))


async def _answer(world, which: str, aid: str, proof):
    from agentvault_registry.routers import push_login
    route = {"deny": push_login.deny_login_direct, "approve": push_login.approve_login_direct}[which]
    async with world.maker() as db:
        return await route(aid, proof, _request(), db=db)


async def _row(world, aid: str):
    async with world.maker() as db:
        return (await db.execute(text("SELECT status, method, device_id, resolved_at FROM login_approvals WHERE id = :i"),
                                 {"i": aid})).first()


async def _count(world) -> int:
    async with world.maker() as db:
        return (await db.execute(text("SELECT webauthn_sign_count FROM device_push_registrations WHERE id = :i"),
                                 {"i": world.device})).scalar()


async def test_a_signed_out_phone_refuses_with_its_fingerprint(world):
    aid, challenge = await _ask(world)
    out = await _answer(world, "deny", aid, _proof(world, challenge))
    assert out == {"ok": True, "status": "denied", "method": "webauthn_uv"}
    status, method, device_id, resolved_at = await _row(world, aid)
    assert (status, method, device_id) == ("denied", "webauthn_uv", world.device) and resolved_at is not None
    assert await _count(world) == 7


async def test_approving_without_a_session_is_as_it_was(world):
    aid, challenge = await _ask(world)
    out = await _answer(world, "approve", aid, _proof(world, challenge))
    assert out["status"] == "approved" and (await _row(world, aid))[0] == "approved"


@pytest.mark.parametrize("wrong", ["not_verified", "another_key", "another_sign_in", "unknown_credential"])
async def test_without_the_proof_nothing_is_refused(world, wrong):
    aid, challenge = await _ask(world)
    other_id, other_challenge = await _ask(world)
    proof = {
        "not_verified": lambda: _proof(world, challenge, flags=0x01),          # present, but no fingerprint or PIN
        "another_key": lambda: _proof(world, challenge, key=ec.generate_private_key(ec.SECP256R1())),
        "another_sign_in": lambda: _proof(world, other_challenge),
        "unknown_credential": lambda: _proof(world, challenge, credential="somebody-else"),
    }[wrong]()
    with pytest.raises(HTTPException) as e:
        await _answer(world, "deny", aid, proof)
    assert e.value.status_code == 401
    assert (await _row(world, aid))[0] == "pending" and (await _row(world, other_id))[0] == "pending"


@pytest.mark.parametrize("column", ["enabled = false", "key_revoked_at = now()"])
async def test_a_phone_that_was_removed_refuses_nothing(world, column):
    aid, challenge = await _ask(world)
    async with world.maker() as db:
        await db.execute(text(f"UPDATE device_push_registrations SET {column} WHERE id = :i"), {"i": world.device})
        await db.commit()
    with pytest.raises(HTTPException) as e:
        await _answer(world, "deny", aid, _proof(world, challenge))
    assert e.value.status_code == 401 and (await _row(world, aid))[0] == "pending"


async def test_an_answer_stands(world):
    aid, challenge = await _ask(world)
    await _answer(world, "deny", aid, _proof(world, challenge))
    for which in ("approve", "deny"):
        with pytest.raises(HTTPException) as e:
            await _answer(world, which, aid, _proof(world, challenge))
        assert e.value.status_code == 409 and "denied" in e.value.detail
    assert (await _row(world, aid))[0] == "denied"


async def test_a_sign_in_that_ran_out_is_not_refused_it_is_expired(world):
    aid, challenge = await _ask(world, seconds=-1)
    with pytest.raises(HTTPException) as e:
        await _answer(world, "deny", aid, _proof(world, challenge))
    assert e.value.status_code == 410 and (await _row(world, aid))[0] == "expired"


async def test_a_signed_in_refusal_of_another_accounts_sign_in_is_not_said_to_have_happened(world):
    from agentvault_registry.routers import push_login
    aid, _ = await _ask(world)
    for wrong_person, approval in ((world.dev + 1000, aid), (world.dev, "lgn_nothing")):
        async with world.maker() as db:
            with pytest.raises(HTTPException) as e:
                await push_login.deny_login(approval, dev=SimpleNamespace(id=wrong_person), db=db)
        assert e.value.status_code == 404
    assert (await _row(world, aid))[0] == "pending"
    async with world.maker() as db:
        assert (await push_login.deny_login(aid, dev=SimpleNamespace(id=world.dev), db=db))["status"] == "denied"
    assert (await _row(world, aid))[0] == "denied"


async def test_an_unknown_sign_in_is_404(world):
    with pytest.raises(HTTPException) as e:
        await _answer(world, "deny", "lgn_nothing", _proof(world, "ab" * 32))
    assert e.value.status_code == 404
