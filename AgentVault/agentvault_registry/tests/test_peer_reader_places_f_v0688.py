"""V0688 87-FU2 Part A, group (f): the two reactors that read a peer through aiohttp now read it through the bounded reader.

The cross-frame block/unblock/rename posts (shared-secret lane and mTLS lane) and the policy hash read of a newly federated
registry are driven against a real loopback server: an answer over the class's cap is the failed call each already
handles (None, or the error text with no word the peer wrote), counted under the place's site name; an answer inside the
cap is read as before. The shared-secret lane builds its client per call with the SVID context of that moment.
"""
from __future__ import annotations

import pytest
from prometheus_client import REGISTRY

from agentvault_registry.core import peer_reader
from agentvault_registry.background_tasks import reactor_helpers as rh, reactor_registry_federated as rr
from tests.test_peer_reader_v0688 import Server, ok_json

SECRET_WORDS = "PEERWROTETHIS-f6a2"


def _refused(site, reason="too_large"):
    return REGISTRY.get_sample_value("peer_answer_refused_total", {"site": site, "reason": reason}) or 0.0


def _answer(body):
    async def handler(path, writer, server):
        writer.write(ok_json(body))
        await writer.drain()
    return handler


@pytest.fixture(autouse=True)
def rig(monkeypatch):
    for cls in peer_reader.CLASSES:
        monkeypatch.delenv(f"PEER_READER_{cls}_MAX_BYTES", raising=False)
        monkeypatch.delenv(f"PEER_READER_{cls}_TOTAL_SECONDS", raising=False)
    monkeypatch.setenv("PEER_READER_A1_MAX_BYTES", "2000")
    monkeypatch.setenv("FEDERATION_INTERNAL_SECRET", "s3cret")
    monkeypatch.setenv("FEDERATION_INTERNAL_SPIFFE_ID", "spiffe://x/service/registry")
    monkeypatch.setenv("REGISTRY_NAME", "cloud-op-test")      # the mTLS lane dials the address as given


async def test_a_block_told_over_the_secret_lane_is_read_inside_the_cap_and_refused_over_it():
    before = _refused("reactor_federation_admin")
    async with Server(_answer({"pad": SECRET_WORDS + "a" * 6000})) as srv:
        assert await rh._post_federation_admin(srv.url, "/x", {}, source_label="t", op_name="block") is None
    assert _refused("reactor_federation_admin") == before + 1
    async with Server(_answer({"status": "ok"})) as srv:
        assert await rh._post_federation_admin(srv.url, "/x", {}, source_label="t", op_name="block") == {"status": "ok"}


async def test_a_block_told_over_the_mtls_lane_is_read_inside_the_cap_and_refused_over_it():
    before = _refused("reactor_federation_admin_mtls")
    async with Server(_answer({"pad": SECRET_WORDS + "b" * 6000})) as srv:
        assert await rh._post_federation_admin_mtls(srv.url, "/x", {}, source_label="t", op_name="block") is None
    assert _refused("reactor_federation_admin_mtls") == before + 1
    async with Server(_answer({"status": "ok"})) as srv:
        assert await rh._post_federation_admin_mtls(srv.url, "/x", {}, source_label="t", op_name="block") == {"status": "ok"}


async def test_a_policy_hash_over_the_cap_is_an_error_naming_no_word_of_the_answer():
    before = _refused("registry_policy_hash")
    async with Server(_answer({"policy_hash": "a" * 64, "pad": SECRET_WORDS + "c" * 6000})) as srv:
        ph, err = await rr._fetch_peer_policy_hash(srv.url)
    assert ph is None and err and SECRET_WORDS not in err
    assert _refused("registry_policy_hash") == before + 1
    async with Server(_answer({"policy_hash": "b" * 64})) as srv:
        assert await rr._fetch_peer_policy_hash(srv.url) == ("b" * 64, None)


def test_no_reactor_module_builds_an_aiohttp_session_for_a_peer_any_more():
    import inspect
    for mod in (rh, rr):
        src = inspect.getsource(mod)
        assert "aiohttp" not in src.replace("bare-aiohttp", ""), mod.__name__
