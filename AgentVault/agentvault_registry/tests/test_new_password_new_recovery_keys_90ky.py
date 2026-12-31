"""V0691 90-KY, DESIGN_90KY point 1: three new recovery keys come with every new password, once.

Driven through the route functions of the three doors (settings, the mailed link, after a recovery key) with the account as a
plain object; the hashing and matching are the product's own.
"""
import asyncio
import datetime as dt
import json
import logging
import types

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from agentvault_registry import schemas, security
from agentvault_registry.api_tests.contracts import credential_exposure
from agentvault_registry.mcp import audit_sanitizer, tools_developer
from agentvault_registry.routers import auth_secure as A

OLD_PASSWORD, NEW_PASSWORD = "Tw!a83f19c0d27e4b56Z9a", "Qm#5d0e71b4c9a2f8136Yx"


class _Db:
    async def execute(self, *_a, **_k):
        return types.SimpleNamespace(rowcount=1)

    def add(self, x):
        return None

    async def commit(self):
        return None

    async def rollback(self):
        return None


def _account(monkeypatch):
    keys = security.generate_recovery_keys()
    dev = types.SimpleNamespace(
        id=7, token_version=3, is_verified=True, must_change_password=True, updated_at=None, email="t@example.com",
        hashed_password=security.hash_password(OLD_PASSWORD), hashed_recovery_key=security.hash_recovery_keys(keys),
        password_reset_token="t", password_reset_token_expires=dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1))

    async def _found(*a, **k):
        return dev
    monkeypatch.setattr(A.developer_crud, "get_developer_by_id", _found)
    monkeypatch.setattr(A.developer_crud, "get_developer_by_email", _found)
    monkeypatch.setattr(A, "get_developer_by_reset_token", _found)
    monkeypatch.setattr(A.limiter, "enabled", False)

    # the statement the door writes is held on a real database (test_new_password_ends_sessions_90ky_db)
    async def _written(_db, developer_id, _proof, *, hashed_password, hashed_recovery_key):
        assert developer_id == dev.id
        dev.hashed_password, dev.hashed_recovery_key, dev.must_change_password = hashed_password, hashed_recovery_key, False
        dev.password_reset_token = dev.password_reset_token_expires = None
        dev.token_version += 1
        return True
    monkeypatch.setattr(A.developer_crud, "set_new_password", _written)
    return dev, keys


async def _by_settings(dev, **more):
    return await A.change_password(current_password=OLD_PASSWORD, new_password=NEW_PASSWORD, current_developer=dev, db=_Db(),
                                   **{"recovery_keys": True, **more})


async def _by_link(dev):
    request = Request({"type": "http", "method": "POST", "path": "/", "headers": [], "query_string": b"", "client": ("127.0.0.1", 1)})
    return await A.reset_password_via_email(request=request, token="t", new_password=NEW_PASSWORD, db=_Db())


async def _after_a_key(dev):
    body = schemas.PasswordSetNew(new_password=NEW_PASSWORD)
    return await A.set_new_password_after_recovery(set_in=body, db=_Db(), claims=(dev.id, dev.token_version))


DOORS = {"settings": _by_settings, "link": _by_link, "recovery": _after_a_key}


def _recover(key):
    """What the recovery door answers this key: its status and words, or "a token"."""
    body = schemas.PasswordResetRecover(email="t@example.com", recovery_key=key)
    try:
        asyncio.run(A.recover_account_with_key(body, db=_Db()))
    except HTTPException as e:
        return e.status_code, e.detail
    return "a token"


@pytest.mark.parametrize("door", DOORS)
def test_the_keys_that_come_with_a_new_password(monkeypatch, caplog, door):
    dev, old = _account(monkeypatch)
    with caplog.at_level(logging.DEBUG):
        out = asyncio.run(DOORS[door](dev))
    new = out["recovery_keys"]
    assert len(new) == 3 and not set(new) & set(old)
    assert len(security.recovery_key_hashes(dev.hashed_recovery_key)) == 3
    assert not [r for r in caplog.records if any(k in r.getMessage() for k in new)]
    wrong = _recover("avrec-00000000-00000000-00000000")
    assert wrong != "a token"
    assert [_recover(k) for k in old] == [wrong] * 3
    assert _recover(new[1]) == "a token"


def test_a_program_may_ask_for_no_keys(monkeypatch):
    dev, old = _account(monkeypatch)
    out = asyncio.run(_by_settings(dev, recovery_keys=False))
    assert out == {"status": "password_changed", "recovery_keys": []} and dev.hashed_recovery_key is None
    assert _recover(old[0]) != "a token"


def test_a_refused_change_leaves_the_keys(monkeypatch):
    dev, old = _account(monkeypatch)
    stored = dev.hashed_recovery_key
    with pytest.raises(HTTPException):
        asyncio.run(A.change_password(current_password="not it", new_password=NEW_PASSWORD, recovery_keys=True,
                                      current_developer=dev, db=_Db()))
    assert dev.hashed_recovery_key == stored


def test_the_tool_passes_the_wish_for_no_keys(monkeypatch):
    sent = []

    async def _dev_request(auth, method, path, json_body=None, **k):
        sent.append(json_body)
        return {}
    monkeypatch.setattr(tools_developer, "_dev_request", _dev_request)
    asyncio.run(tools_developer.change_password(None, OLD_PASSWORD, NEW_PASSWORD))
    asyncio.run(tools_developer.change_password(None, OLD_PASSWORD, NEW_PASSWORD, recovery_keys=False))
    assert [b["recovery_keys"] for b in sent] == [True, False]


def test_the_new_keys_are_hidden_wherever_an_answer_is_kept():
    key = security.generate_recovery_keys(1)[0]
    answer = {"content": [{"type": "text", "text": json.dumps({"status": "password_changed", "recovery_keys": [key]})}]}
    assert key not in json.dumps(audit_sanitizer.sanitize_result(answer))
    assert key not in audit_sanitizer.redact_text_shapes(f"the key is {key}.")
    assert credential_exposure._shape_kind(key) == "token:avrec"
    assert credential_exposure._shape_kind("roomlink=abc_defghijklmnopqrstuvw") == "token:roomlink"
    for tool in ("authRegister", "authSetNewPassword", "authResetPassword", "changePassword", "authRecoverAccount"):
        assert {"field:recovery_keys", "token:avrec"} <= credential_exposure.ISSUERS[f"theprotocol_{tool}"]
