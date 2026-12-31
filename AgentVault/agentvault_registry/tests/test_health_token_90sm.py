"""V0691 90-SM: the token the health checks are given belongs to a sign-in. It carries the account's token_version, so a new
password ends it, and a call that came by an API key is given none."""
from __future__ import annotations

import asyncio
import contextvars
import types

import pytest

from agentvault_registry import security
from agentvault_registry.routers import admin_health as ah


def _developer(version=3):
    return types.SimpleNamespace(id=7, email="admin@example.org", token_version=version)


def _ask(prepare=None, sample=True):
    """One call of the route in its own context, so a mark set for it stays there."""
    def run():
        if prepare:
            prepare()
        return asyncio.run(ah.generate_test_tokens(current_developer=_developer(), include_sample_agent=sample))
    return contextvars.copy_context().run(run)


class _Db:
    def __init__(self, version):
        self.version = version

    async def execute(self, stmt):
        return types.SimpleNamespace(scalar_one_or_none=lambda: self.version)


def _claims(token):
    return security.jwt.decode(token, security.SECRET_KEY, algorithms=[security.ALGORITHM])


@pytest.mark.parametrize("sample", [True, False])
def test_a_token_handed_out_to_a_sign_in_ends_with_a_new_password(sample):
    out = _ask(sample=sample)
    claims = _claims(out["developer_token"])
    assert claims["sub"] == "7" and claims["tv"] == 3 and "via" not in claims
    assert asyncio.run(security.token_version_current(_Db(3), 7, claims["tv"])) is True
    assert asyncio.run(security.token_version_current(_Db(4), 7, claims["tv"])) is False


@pytest.mark.parametrize("prepare", [lambda: security._PRESENTED_KEY_ID.set(5), lambda: security._PRESENTED_KEY_SCOPES.set(["*"]),
                                     lambda: security._SESSION_FROM_KEY.set(True)],
                         ids=["a-key-id", "a-key-scope", "a-session-made-from-a-key"])
@pytest.mark.parametrize("sample", [True, False])
def test_a_call_that_came_by_a_key_is_given_no_token_and_is_told(prepare, sample):
    out = _ask(prepare, sample=sample)
    assert out["developer_token"] is None and out["note"] == ah.KEY_CALL_NOTE
    assert out["developer_id"] == 7 and out["developer_email"] == "admin@example.org" and "usage" in out
