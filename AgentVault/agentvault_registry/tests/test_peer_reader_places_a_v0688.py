"""V0688 87-FU2 Part A, group (a): the federation sync and its background neighbours read another registry's answers through the bound.

Every place here dials a real loopback server that answers more than the class allows, and the place is driven for real:

  - federation_sync._peer_get_json (a peer's document), the agent-cards page walk, compliance_poller._fetch_policy_compliance,
    federation_helper.query_peer_registry (agent cards by query) and federation_manifest_sync.run_cycle;
  - an answer over the cap is a refusal the place handles as any failed read (the peer's row, the cursor and the stored
    manifest keep their last good state), it is counted in peer_answer_refused_total under the place's own site name, and
    nothing the peer wrote is in the text the place records;
  - an answer inside the cap reads as before (the controls).

The caps are set small through the environment (PEER_READER_<CLASS>_MAX_BYTES), which is also how an operator raises one.
"""
from __future__ import annotations

import json
import types

import pytest
from prometheus_client import REGISTRY

from agentvault_registry.background_tasks import compliance_poller as cp
from agentvault_registry.background_tasks import federation_manifest_sync as fms
from agentvault_registry.background_tasks import federation_sync as fs
from agentvault_registry.core import federation_view as fv
from agentvault_registry import federation_helper as fh
from agentvault_registry.routers import teg_integration as ti

from tests import test_federation_hang_v0685 as hang
from tests.test_peer_reader_v0688 import Server, ok_json, raw

hung = hang.hung            # the sync's scripted rig (its fixture), reused for the page walk
_row = hang._row
_REAL_PEER_CLIENT = hang._REAL_PEER_CLIENT

SECRET_WORDS = "PEERWROTETHIS-4f9c"
BIG = {"filler": SECRET_WORDS + "x" * 6000}
SMALL = {"policy_hash": "abc", "ok": True}


@pytest.fixture(autouse=True)
def caps(monkeypatch):
    for name in ("PEER_READER_D1_MAX_BYTES", "PEER_READER_D2_MAX_BYTES", "PEER_READER_D1_TOTAL_SECONDS", "PEER_READER_D2_TOTAL_SECONDS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PEER_READER_D1_MAX_BYTES", "2000")
    monkeypatch.setenv("PEER_READER_D2_MAX_BYTES", "2000")
    monkeypatch.setenv("FEDERATION_INTERNAL_SECRET", "secret")
    monkeypatch.setenv("FEDERATION_LICENSE_KEY", "key")


def _answer(body):
    async def handler(path, writer, server):
        writer.write(ok_json(body))
        await writer.drain()
    return handler


def _refused(site, reason="too_large"):
    return REGISTRY.get_sample_value("peer_answer_refused_total", {"site": site, "reason": reason}) or 0.0


def _peer(url, name="sister-x"):
    return types.SimpleNamespace(id=5, name=name, base_url=url, status="ACTIVE", peer_type="frame", licence_state="licensed",
                                 trust_domain=None)


# --- a peer's document -------------------------------------------------------------------------------------------------


async def test_a_peers_document_over_the_cap_is_a_failed_read_that_says_nothing_of_the_answer():
    before = _refused("federation_peer_document")
    async with Server(_answer(BIG)) as srv:
        status, body = await fs._peer_get_json(srv.url + "/doc")
    assert status == 0 and "error" in body and SECRET_WORDS not in json.dumps(body)
    assert _refused("federation_peer_document") == before + 1


async def test_a_peers_document_inside_the_cap_reads_as_before():
    async with Server(_answer(SMALL)) as srv:
        assert await fs._peer_get_json(srv.url + "/doc") == (200, SMALL)


# --- the compliance poller -----------------------------------------------------------------------------------------------


async def test_a_policy_answer_over_the_cap_raises_the_refusal_the_poller_already_handles():
    import httpx
    before = _refused("compliance_poller")
    async with Server(_answer(BIG)) as srv:
        with pytest.raises(httpx.RequestError) as e:
            await cp.CompliancePoller()._fetch_policy_compliance(_peer(srv.url))
    assert SECRET_WORDS not in str(e.value)
    assert _refused("compliance_poller") == before + 1


async def test_a_policy_answer_inside_the_cap_reads_as_before():
    async with Server(_answer(SMALL)) as srv:
        data, err = await cp.CompliancePoller()._fetch_policy_compliance(_peer(srv.url))
    assert err is None and data == SMALL


# --- agent cards by query -------------------------------------------------------------------------------------------------


async def test_an_agent_cards_query_answer_over_the_page_cap_is_a_failed_query_with_no_word_of_the_answer(monkeypatch):
    monkeypatch.setattr(ti, "_to_internal_mtls_url", lambda u: u)
    before = _refused("federation_agent_cards_query")
    outcomes = {}
    async with Server(_answer([{"id": "x", "pad": SECRET_WORDS + "y" * 6000}])) as srv:
        got = await fh.query_peer_registry(peer=_peer(srv.url), limit=1, outcomes=outcomes)
    assert got == []
    ok, why = outcomes[5]
    assert ok is False and SECRET_WORDS not in why
    assert _refused("federation_agent_cards_query") == before + 1


async def test_an_agent_cards_query_page_cap_follows_the_limit_asked_for(monkeypatch):
    # D2: the cap is the limit times the per-card cap plus the envelope, not the small number the other tests set
    monkeypatch.delenv("PEER_READER_D2_MAX_BYTES")
    monkeypatch.setattr(ti, "_to_internal_mtls_url", lambda u: u)
    before = _refused("federation_agent_cards_query")
    async with Server(_answer([{"id": "not-a-uuid", "pad": "z" * 6000}])) as srv:
        await fh.query_peer_registry(peer=_peer(srv.url), limit=5, outcomes={})
        assert len(srv.paths) == 1
    assert _refused("federation_agent_cards_query") == before        # 6 KB is far inside 5 x 32 KB + 1 MB


# --- the manifest sync ----------------------------------------------------------------------------------------------------


class _Redis:
    def __init__(self):
        self.kept = {}

    async def get(self, key):
        return None

    async def set(self, key, value, ex=None):
        self.kept[key] = json.loads(value)


async def _cycle(monkeypatch, url):
    import contextlib
    redis = _Redis()

    async def get_redis():
        return redis

    @contextlib.asynccontextmanager
    async def db_context():
        yield object()

    async def entries(db, redis_):
        return [{"key": "peer-1", "public_url": url}]

    from agentvault_registry import database
    monkeypatch.setattr(fms, "get_redis", get_redis)
    monkeypatch.setattr(database, "get_db_context", db_context)
    monkeypatch.setattr(fv, "active_peer_entries", entries)
    monkeypatch.setattr(fv, "host_of", lambda u: "peer.test")
    counts = await fms.run_cycle()
    return counts, redis.kept.get(fv.PEER_FIELDS_KEY.format("peer-1"))


async def test_a_manifest_over_the_cap_is_unreachable_and_stores_no_word_of_it(monkeypatch):
    before = _refused("federation_manifest")
    async with Server(_answer(BIG)) as srv:
        counts, kept = await _cycle(monkeypatch, srv.url)
    assert counts["ok"] == 0 and counts["empty"] == 1
    assert kept["status"].startswith("unreachable:") and SECRET_WORDS not in json.dumps(kept)
    assert _refused("federation_manifest") == before + 1


async def test_a_manifest_inside_the_cap_is_read_as_before(monkeypatch):
    async with Server(_answer({"self": {}, "peers": []})) as srv:
        counts, kept = await _cycle(monkeypatch, srv.url)
        assert srv.paths == ["/api/v1/public/registry-config"]
    assert kept["status"] in ("not_about_this_host", "ok", "no_manifest")


# --- the agent-cards page walk (D2, the page's own cap) ----------------------------------------------------------------


async def test_an_agent_cards_page_over_the_cap_leaves_the_peer_unsynced_and_says_nothing_of_it(hung, monkeypatch):
    monkeypatch.setattr(fs.peer_reader, "client", _REAL_PEER_CLIENT)

    async def handler(path, writer, server):
        if "sync-watermark" in path:
            writer.write(raw("404 Not Found", {"Content-Length": 0}))
        else:
            writer.write(ok_json([{"id": "x", "pad": SECRET_WORDS + "q" * 6000}]))
        await writer.drain()

    before = _refused("federation_agent_cards_page")
    async with Server(handler) as srv:
        peer = _row(name="pg-big", synced_ago_s=10.0)
        peer.base_url = srv.url
        assert await hung.worker._sync_with_peer(peer, "spiffe://me") is False
        assert [p.split("?")[0].rsplit("/", 1)[1] for p in srv.paths] == ["sync-watermark", "agent-cards"]
    assert _refused("federation_agent_cards_page") == before + 1
    assert all(SECRET_WORDS not in str(r) for r in hung.recorded) and not any(r["ok"] for r in hung.recorded)
