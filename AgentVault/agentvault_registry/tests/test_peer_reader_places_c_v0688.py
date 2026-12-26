"""V0688 87-FU2 Part A, group (c): the Guild's calls to another registry and the exchange's venue fan-out go through the bound.

The Guild reads and notifies a work order's home registry (a notice, the stake release, the credential travelling home, the
home's credential key, an order read before a staked bid, the bid or submit relayed to the host, each peer's board) and the
exchange asks every venue for its listings. Here the places whose inputs are small are driven against a real loopback
server that answers more than the class allows: the place treats it as a failed call (the notify says False, the key is not
fetched and not cached), the refusal is counted under the place's site name, and an answer inside the cap is read as before.
The others are held by the sites table and the ratchet (test_peer_reader_ratchet_v0688).
"""
from __future__ import annotations

import pytest
from prometheus_client import REGISTRY

from agentvault_registry.routers import guild
from tests.test_peer_reader_v0688 import Server, ok_json

SECRET_WORDS = "PEERWROTETHIS-c3d1"


@pytest.fixture(autouse=True)
def rig(monkeypatch):
    for name in ("PEER_READER_A1_MAX_BYTES", "PEER_READER_D1_MAX_BYTES"):
        monkeypatch.setenv(name, "2000")
    guild._peer_pubkey_cache.clear()

    async def resolve(db, host, route=None):
        return host
    monkeypatch.setattr(guild, "_resolve_peer_url", resolve)
    monkeypatch.setattr(guild, "_fed_client_config", lambda target: ({"timeout": 5.0}, {}))
    monkeypatch.setattr(guild, "_self_public_url", lambda: "https://here.example")
    yield
    guild._peer_pubkey_cache.clear()


def _answer(body):
    async def handler(path, writer, server):
        writer.write(ok_json(body))
        await writer.drain()
    return handler


def _refused(site, reason="too_large"):
    return REGISTRY.get_sample_value("peer_answer_refused_total", {"site": site, "reason": reason}) or 0.0


async def test_a_stake_release_answered_over_the_cap_is_a_failed_notice():
    before = _refused("guild_stake_notice")
    async with Server(_answer({"pad": SECRET_WORDS + "x" * 6000})) as srv:
        assert await guild._notify_home_stake(None, srv.url, "gwo_1", "did:x:bidder-0123456789ab", "release") is False
    assert _refused("guild_stake_notice") == before + 1


async def test_a_stake_release_answered_inside_the_cap_is_a_delivered_notice():
    async with Server(_answer({"ok": True})) as srv:
        assert await guild._notify_home_stake(None, srv.url, "gwo_1", "did:x:bidder-0123456789ab", "release") is True
        assert srv.paths == ["/api/v1/federation/guild/stake"]


async def test_a_credential_key_over_the_cap_is_not_fetched_and_not_cached():
    before = _refused("guild_peer_pubkey")
    async with Server(_answer({"pubkey_b64": "AAAA", "pubkey_id": "k1", "pad": "y" * 6000})) as srv:
        assert await guild._fetch_peer_pubkey(None, srv.url) is None
    assert guild._peer_pubkey_cache == {}
    assert _refused("guild_peer_pubkey") == before + 1


async def test_a_credential_key_inside_the_cap_is_fetched_and_cached_as_before():
    async with Server(_answer({"pubkey_b64": "AAAA", "pubkey_id": "k1"})) as srv:
        pk = await guild._fetch_peer_pubkey(None, srv.url)
    assert pk and pk["pubkey_id"] == "k1" and guild._peer_pubkey_cache
