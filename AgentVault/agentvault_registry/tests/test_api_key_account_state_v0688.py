"""V0688: the account's state is asked for a developer API key as it is for a session.

get_current_developer refuses a deleted, suspended or anonymized account. get_current_developer_unified (a key in X-Api-Key, a key as
Bearer, or a session token) and verify_programmatic_api_key answer the same 401 in the same words, through one helper
(security.refuse_closed_account). Only the key lookup, the publishing of the presented key and the database reads are stood in for.
"""
import types

import pytest
from fastapi import HTTPException

from agentvault_registry import security
from agentvault_registry.crud import developer as developer_crud
from agentvault_registry.routers import fiat_onramp

DEV_ID = 42
TV = 3
KEY = "avreg_" + "k" * 40

CLOSED = {
    "Account deleted": {"deleted_at": "2026-01-01"},
    "Account suspended": {"is_suspended": True},
    "Account anonymized": {"deletion_status": "anonymized"},
}


def _developer(**over):
    d = dict(id=DEV_ID, name="Dev", email="dev@example.test", is_suspended=False, deleted_at=None, deletion_status=None,
             anonymized_at=None, token_version=TV, is_admin=False)
    d.update(over)
    return types.SimpleNamespace(**d)


@pytest.fixture
def world(monkeypatch):
    """`set(developer)` puts the account behind the key and the session; `published` records the keys the request published."""
    state = types.SimpleNamespace(developer=_developer(), published=[])

    async def by_key(_db, plain_key):
        return state.developer if plain_key == KEY else None

    async def by_id(*_a, **_k):
        return state.developer

    async def publish(_db, plain_key, _request):
        state.published.append(plain_key)

    async def current(*_a, **_k):
        return True

    monkeypatch.setattr(security, "_developer_for_api_key", by_key)
    monkeypatch.setattr(security, "_publish_presented_key", publish)
    monkeypatch.setattr(security, "token_version_current", current)
    monkeypatch.setattr(developer_crud, "get_developer_by_id_lean", by_id)
    monkeypatch.setattr(developer_crud, "get_developer_by_id_strict", by_id)
    return state


def _session_token():
    return security.create_access_token({"sub": str(DEV_ID)}, token_version=TV)


async def _x_api_key():
    return await security.get_current_developer_unified(authorization=None, x_api_key=KEY, db=None, request=None)


async def _bearer_key():
    return await security.get_current_developer_unified(authorization=f"Bearer {KEY}", x_api_key=None, db=None, request=None)


async def _bearer_session():
    return await security.get_current_developer_unified(authorization=f"Bearer {_session_token()}", x_api_key=None, db=None,
                                                        request=None)


async def _programmatic():
    return await security.verify_programmatic_api_key(api_key=KEY, db=None)


PATHS = {"x_api_key": _x_api_key, "bearer_key": _bearer_key, "bearer_session": _bearer_session, "programmatic": _programmatic}


async def _refusal(call):
    with pytest.raises(HTTPException) as e:
        await call()
    return e.value


@pytest.mark.parametrize("path", sorted(PATHS))
@pytest.mark.parametrize("words", sorted(CLOSED))
async def test_a_closed_account_is_refused_on_every_path(world, path, words):
    world.developer = _developer(**CLOSED[words])
    refused = await _refusal(PATHS[path])
    assert (refused.status_code, refused.detail) == (401, words)
    assert refused.headers == {"WWW-Authenticate": "Bearer"}
    assert world.published == []          # nothing is said about a key whose account is closed


@pytest.mark.parametrize("path", sorted(PATHS))
async def test_an_open_account_passes_on_every_path(world, path):
    assert await PATHS[path]() is world.developer


@pytest.mark.parametrize("words", sorted(CLOSED))
async def test_the_words_are_get_current_developers(world, words):
    world.developer = _developer(**CLOSED[words])

    async def through_the_session_dependency():
        class _Db:
            async def rollback(self):
                pass

        return await security.get_current_developer(db=_Db(), developer_id=DEV_ID)

    refused = await _refusal(through_the_session_dependency)
    assert (refused.status_code, refused.detail) == (401, words)


@pytest.mark.parametrize("words", sorted(CLOSED))
async def test_a_refused_key_is_never_the_anonymous_checkout(world, words):
    """The checkout reads a Bearer: none is the anonymous flow (None), one that does not authenticate is a 401."""
    request = types.SimpleNamespace(headers={"Authorization": f"Bearer {KEY}"})
    world.developer = _developer()
    assert await fiat_onramp._checkout_bearer_developer(request, None) is world.developer
    world.developer = _developer(**CLOSED[words])

    async def checkout():
        return await fiat_onramp._checkout_bearer_developer(request, None)

    refused = await _refusal(checkout)
    assert (refused.status_code, refused.detail) == (401, words)


@pytest.mark.parametrize("path", sorted(PATHS))
async def test_mutation_without_the_helper_every_path_lets_the_closed_account_through(world, path, monkeypatch):
    world.developer = _developer(is_suspended=True)
    monkeypatch.setattr(security, "refuse_closed_account", lambda _developer: None)
    assert await PATHS[path]() is world.developer     # so the refusals above come from the helper and from nothing else
