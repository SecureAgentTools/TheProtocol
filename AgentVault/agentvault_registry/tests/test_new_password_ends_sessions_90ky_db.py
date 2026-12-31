"""V0691 90-KY: a new password ends every session (DESIGN_90KY, the tests of the last section), on a REAL database.

`_meanwhile` runs another request inside the first one, at the call of `security.new_recovery_keys`."""
from __future__ import annotations

import asyncio
import datetime as dt
import os
from types import SimpleNamespace

import pytest

if not os.getenv("FIRMS_TEST_DB"):
    pytest.skip("needs a REAL Postgres it may wipe: set FIRMS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import select, text, update  # noqa: E402
from starlette.requests import Request  # noqa: E402

from tests.test_chat_erase_90er_db import maker  # noqa: E402,F401
from agentvault_registry import models, schemas, security  # noqa: E402
from agentvault_registry.routers import admin_developers, auth_2fa, auth_secure as A, push_login  # noqa: E402
from agentvault_registry.services.two_factor_auth import TwoFactorAuthService  # noqa: E402

pytestmark = pytest.mark.asyncio

OLD, NEW, THEIRS = "Tw!a83f19c0d27e4b56Z9a", "Qm#5d0e71b4c9a2f8136Yx", "Zr$7b2c90ae14f6d38B1k"
EMAIL, LINK, BO = "bo@example.org", "link-of-bo", 2
D = models.Developer
DOORS = ("settings", "link", "recovery")


@pytest.fixture
async def account(maker, monkeypatch):   # noqa: F811
    """Bo, with three recovery keys, a mailed link that still holds and the number 0."""
    keys = security.generate_recovery_keys()
    async with maker() as db:
        await db.execute(update(D).where(D.id == BO).values(
            email=EMAIL, hashed_password=security.hash_password(OLD), hashed_recovery_key=security.hash_recovery_keys(keys),
            password_reset_token=LINK, password_reset_token_expires=dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1)))
        await db.commit()
    monkeypatch.setattr(A.limiter, "enabled", False)

    async def quiet(*_a, **_k):
        return None
    monkeypatch.setattr(push_login, "forget_pushes", quiet)
    from agentvault_registry.services import security_notices
    monkeypatch.setattr(security_notices, "tell_password_changed", lambda *_a, **_k: None)
    monkeypatch.setattr(security_notices, "note_login", quiet)
    return SimpleNamespace(maker=maker, keys=keys)


async def _row(w):
    async with w.maker() as db:
        return (await db.execute(select(D).where(D.id == BO))).scalar_one()


async def _change(w, door, new=NEW, number=None):
    """A new password through one of the three doors, in a session of its own. `number`: what the short token was issued at."""
    async with w.maker() as db:
        if door == "settings":
            mine = (await db.execute(select(D).where(D.id == BO))).scalar_one()
            return await A.change_password(current_password=OLD, new_password=new, recovery_keys=True, current_developer=mine, db=db)
        if door == "link":
            request = Request({"type": "http", "method": "POST", "path": "/", "headers": [], "query_string": b"",
                               "client": ("127.0.0.1", 1)})
            return await A.reset_password_via_email(request=request, token=LINK, new_password=new, db=db)
        number = (await _row(w)).token_version if number is None else number
        return await A.set_new_password_after_recovery(set_in=schemas.PasswordSetNew(new_password=new), db=db, claims=(BO, number))


def _meanwhile(monkeypatch, act):
    """Run `act` once, while the door that is called next makes its keys."""
    loop, real, begun, got = asyncio.get_running_loop(), security.new_recovery_keys, [], []

    def keys():
        if not begun:
            begun.append(True)
            got.append(asyncio.run_coroutine_threadsafe(act(), loop).result(120))
        return real()
    monkeypatch.setattr(security, "new_recovery_keys", keys)
    return got


@pytest.mark.parametrize("door", DOORS)
async def test_every_door_ends_the_sessions(account, monkeypatch, door):
    async def out_and_in():
        async with account.maker() as other:        # the sign-out's own statement, then the number a sign-in carries
            await other.execute(update(D).where(D.id == BO).values(token_version=D.token_version + 1))
            await other.commit()
        return (await _row(account)).token_version
    got = _meanwhile(monkeypatch, out_and_in)
    if door == "recovery":          # its proof is the number in the short token, which the sign-out moved: nothing is changed
        with pytest.raises(HTTPException) as refused:
            await _change(account, door)
        assert refused.value.status_code == 401
        assert security.verify_password(OLD, (await _row(account)).hashed_password)
        return
    await _change(account, door)
    now = await _row(account)
    assert security.verify_password(NEW, now.hashed_password), "the door did its work (precondition)"
    assert now.token_version > got[0], "the number moved"


@pytest.mark.parametrize("door", DOORS)
async def test_one_of_two_writes_stands(account, monkeypatch, door):
    got = _meanwhile(monkeypatch, lambda: _change(account, door, new=THEIRS, number=0))
    with pytest.raises(HTTPException) as refused:
        await _change(account, door, number=0)
    assert refused.value.status_code == (401 if door == "recovery" else 400), refused.value.detail
    now = await _row(account)
    assert security.verify_password(THEIRS, now.hashed_password), "the first write"
    assert all(security.match_recovery_key(k, now.hashed_recovery_key) is not None for k in got[0]["recovery_keys"])
    assert now.token_version == 1


async def test_the_stored_keys_are_the_newest(account, monkeypatch):
    real, shown = A.developer_crud.get_developer_by_email, []

    async def read_then_changed(db, email):
        found = await real(db, email=email)
        shown.extend((await _change(account, "settings"))["recovery_keys"])
        return found
    monkeypatch.setattr(A.developer_crud, "get_developer_by_email", read_then_changed)
    async with account.maker() as db:
        with pytest.raises(HTTPException) as refused:
            await A.recover_account_with_key(schemas.PasswordResetRecover(email=EMAIL, recovery_key=account.keys[0]), db=db)
    assert refused.value.status_code == 400
    stored = (await _row(account)).hashed_recovery_key
    assert [security.match_recovery_key(k, stored) is not None for k in account.keys] == [False] * 3, "the earlier keys"
    assert len(shown) == 3 and all(security.match_recovery_key(k, stored) is not None for k in shown), "the newest keys"


async def test_the_mailed_link_after_a_change_in_the_settings(account):
    await _change(account, "settings")
    with pytest.raises(HTTPException) as refused:
        await _change(account, "link", new=THEIRS)
    assert refused.value.status_code == 400 and security.verify_password(NEW, (await _row(account)).hashed_password)
    now = await _row(account)
    assert now.password_reset_token is None and now.password_reset_token_expires is None


@pytest.mark.parametrize("route", ["validate", "recover"])
async def test_a_half_finished_sign_in_after_a_change(account, monkeypatch, route):
    async with account.maker() as db:
        await db.execute(update(D).where(D.id == BO).values(two_fa_enabled=True, backup_codes={"codes": ["h1"]}))
        await db.commit()
    for name, value in (("decrypt_secret", "s"), ("verify_token", True), ("verify_backup_code", (True, "h1"))):
        monkeypatch.setattr(TwoFactorAuthService, name, staticmethod(lambda *_a, _v=value: _v))
    monkeypatch.setattr(auth_2fa, "_two_factor_key", lambda: b"k")

    async def finish(half):
        async with account.maker() as db:
            if route == "validate":
                return await auth_2fa.validate_two_factor(auth_2fa.TwoFactorLoginRequest(partial_token=half, code="123456"), db=db)
            return await auth_2fa.recover_with_backup_code(
                auth_2fa.TwoFactorRecoveryRequest(partial_token=half, backup_code="AAAA-BBBB"), db=db)

    half = TwoFactorAuthService.generate_partial_token(BO, token_version=0)
    assert (await finish(half))["access_token"], "before the change the sign-in finishes (precondition)"
    await _change(account, "settings")
    for spent in (half, TwoFactorAuthService.generate_partial_token(BO)):       # the old number, and none at all
        with pytest.raises(HTTPException) as refused:
            await finish(spent)
        assert (refused.value.status_code, refused.value.detail) == (401, "Invalid or expired partial token")


@pytest.mark.parametrize("door", DOORS)
async def test_the_open_phone_requests_after_a_change(account, door):
    async with account.maker() as db:
        for name, state in (("lgn_used", "approved"), ("lgn_approved", "approved"), ("lgn_pending", "pending"),
                            ("lgn_denied", "denied")):
            await db.execute(text("INSERT INTO login_approvals (id, developer_id, challenge_hash, nonce, status, expires_at) "
                                  "VALUES (:i, :d, 'h', 'n', :s, now() + interval '5 minutes')"), {"i": name, "d": BO, "s": state})
        await db.commit()
    async with account.maker() as db:
        assert (await push_login.redeem_token("lgn_used", db=db))["access_token"], "an approved request signs in (precondition)"
    await _change(account, door)
    async with account.maker() as db:
        states = dict((await db.execute(text("SELECT id, status FROM login_approvals"))).all())
    assert states == {"lgn_used": "consumed", "lgn_approved": "expired", "lgn_pending": "expired", "lgn_denied": "denied"}
    async with account.maker() as db:
        with pytest.raises(HTTPException) as refused:
            await push_login.redeem_token("lgn_approved", db=db)
    assert refused.value.status_code == 409


async def test_a_refused_request_changes_nothing(account):
    before = (await _row(account)).hashed_recovery_key
    async with account.maker() as db:
        request = Request({"type": "http", "method": "POST", "path": "/", "headers": [], "query_string": b"",
                           "client": ("127.0.0.1", 1)})
        with pytest.raises(HTTPException):
            await A.reset_password_via_email(request=request, token="not-the-link", new_password=NEW, db=db)
    with pytest.raises(HTTPException):
        await _change(account, "recovery", number=7)
    now = await _row(account)
    assert now.hashed_recovery_key == before and now.token_version == 0 and security.verify_password(OLD, now.hashed_password)


async def test_a_suspension_ends_the_sessions(account, monkeypatch):
    from agentvault_registry.services import coordinated_suspension
    seen: list = []

    async def none(*_a, **_k):
        return []
    monkeypatch.setattr(coordinated_suspension, "cascade_suspend_developer_agents", none)
    async with account.maker() as db:
        real = db.execute

        async def execute(stmt, *a, **k):
            found = await real(stmt, *a, **k)
            if not seen and "FROM developers" in str(stmt):
                async with account.maker() as other:
                    await other.execute(update(D).where(D.id == BO).values(token_version=D.token_version + 1))
                    await other.commit()
                seen.append((await _row(account)).token_version)
            return found
        admin = (await real(select(D).where(D.id == 3))).scalar_one()
        monkeypatch.setattr(db, "execute", execute)
        await admin_developers.suspend_developer(BO, schemas.DeveloperSuspendRequest(reason="said for the test, at length"), db=db, admin=admin)
    assert (await _row(account)).token_version > seen[0]


async def test_the_fields_of_a_deleted_account(account, monkeypatch):
    from agentvault_registry.services import coordinated_suspension

    async def none(*_a, **_k):
        return []
    monkeypatch.setattr(coordinated_suspension, "cascade_suspend_developer_agents", none)
    async with account.maker() as db:
        admin = (await db.execute(select(D).where(D.id == 3))).scalar_one()
        await admin_developers.delete_developer(BO, schemas.DeveloperDeleteRequest(reason="said for the test, at length", confirm_email=EMAIL),
                                                db=db, admin=admin)
    now = await _row(account)
    assert (now.hashed_recovery_key, now.password_reset_token, now.password_reset_token_expires) == (None, None, None)
