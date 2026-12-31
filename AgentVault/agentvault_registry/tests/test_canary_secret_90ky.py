"""90-KY point 3: a test agent's secret is read in both forms, a new one is written wrapped, and the runner sends the secret itself."""
import contextlib
from types import SimpleNamespace

import pytest

from agentvault_registry.background_tasks import canary_runner
from agentvault_registry.services import canary_secret

SECRET = "s-" + "a" * 41


@pytest.fixture()
def passphrase(monkeypatch):
    monkeypatch.setenv("REGISTRY_SIGNING_KEY_PASSPHRASE", "a-passphrase-for-this-test-only")


def test_a_new_secret_is_written_wrapped_and_opens_to_itself(passphrase):
    stored = canary_secret.wrapped(SECRET)
    assert stored.startswith("aesgcm:") and SECRET not in stored
    assert canary_secret.opened(stored) == SECRET


def test_the_plain_forms_are_read_too(passphrase):
    assert canary_secret.opened(SECRET) == SECRET
    assert canary_secret.opened("plain:" + SECRET) == SECRET


def test_without_a_passphrase_it_is_written_as_it_is(monkeypatch):
    monkeypatch.delenv("REGISTRY_SIGNING_KEY_PASSPHRASE", raising=False)
    monkeypatch.setenv("REGISTRY_SIGNING_KEY_REQUIRE_ENCRYPTION", "true")   # that switch is about the signing key
    assert canary_secret.wrapped(SECRET) == SECRET


async def test_the_runner_sends_the_secret_and_a_new_one_ends_the_cached_token(passphrase, monkeypatch):
    sent = []

    class _Client:
        async def post(self, url, headers=None, content=None):
            sent.append(content)
            return SimpleNamespace(status_code=200, json=lambda: {"access_token": f"token-{len(sent)}"}, text="")

    @contextlib.asynccontextmanager
    async def client(*_a, **_k):
        yield _Client()

    monkeypatch.setattr(canary_runner.peer_reader, "client", client)
    monkeypatch.setattr(canary_runner, "_jwt_cache", {})
    row = SimpleNamespace(agent_did="did:theprotocol:test:1", client_id="c-1", client_secret=canary_secret.wrapped(SECRET),
                          registry_url="https://home.test")
    assert await canary_runner._get_agent_jwt(row) == "token-1"
    assert await canary_runner._get_agent_jwt(row) == "token-1"                  # the same row: the cached one
    assert sent == [f"username=c-1&password={SECRET}"]
    row.client_secret = canary_secret.wrapped("the-new-one")
    assert await canary_runner._get_agent_jwt(row) == "token-2"                  # a new secret: at once, not in half an hour
    assert sent[-1] == "username=c-1&password=the-new-one"
