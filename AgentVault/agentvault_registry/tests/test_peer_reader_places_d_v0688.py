"""V0688 87-FU2 Part A, group (d): the chat legs and files, the IRONHAND and delegation calls, the issuer and revoke
legs, the crawl, the exchange passport and the frame documents go through the bound.

Each place whose inputs are small is driven against a real loopback server that answers more than its class allows: the
place treats it as the failed call it already handles (a revoke not delivered, an issuer home not confirmed, a policy
unreadable, a document too large, a file over the cap answered 413), the refusal is counted under the place's site name,
and nothing the peer wrote reaches the text the place records. An answer inside the cap is read as before. The sync
IRONHAND proxy call runs the same bound on a thread of its own.
"""
from __future__ import annotations


import httpx
import pytest
from prometheus_client import REGISTRY

from agentvault_registry.core import peer_reader
from agentvault_registry.routers import agent_locations, consul_admin, frame_documents, guild
from agentvault_registry.services import agent_spire, chat_federation as fed, chat_media, chat_service as cs
from agentvault_registry.services import xreg_issuer_authority as xia, xreg_revoke_delivery as xrd
from tests.test_peer_reader_v0688 import Server, ok_json, raw

SECRET_WORDS = "PEERWROTETHIS-d4e2"


def _refused(site, reason="too_large"):
    return REGISTRY.get_sample_value("peer_answer_refused_total", {"site": site, "reason": reason}) or 0.0


def _answer(body):
    async def handler(path, writer, server):
        writer.write(ok_json(body))
        await writer.drain()
    return handler


def _bytes(n):
    async def handler(path, writer, server):
        writer.write(raw("200 OK", {"Content-Type": "application/octet-stream", "Content-Length": n}, b"z" * n))
        await writer.drain()
    return handler


@pytest.fixture(autouse=True)
def rig(monkeypatch):
    for cls in peer_reader.CLASSES:
        monkeypatch.delenv(f"PEER_READER_{cls}_MAX_BYTES", raising=False)
        monkeypatch.delenv(f"PEER_READER_{cls}_TOTAL_SECONDS", raising=False)
    monkeypatch.setenv("PEER_READER_A1_MAX_BYTES", "2000")
    monkeypatch.setenv("PEER_READER_D1_MAX_BYTES", "2000")
    monkeypatch.setenv("PEER_READER_D2_MAX_BYTES", "2000")

    async def resolve(db, host, route=None):
        return host
    monkeypatch.setattr(guild, "_resolve_peer_url", resolve)
    monkeypatch.setattr(guild, "_fed_client_config", lambda target: ({"timeout": 5.0}, {}))
    monkeypatch.setattr(guild, "_self_public_url", lambda: "https://here.example")
    fed._POOL.clear()
    yield
    fed._POOL.clear()


# --- the issuer home and the revoke ------------------------------------------------------------------------------------


async def test_an_issuer_home_that_answers_over_the_cap_is_not_a_confirmation():
    before = _refused("xreg_issuer_confirm")
    async with Server(_answer({"pad": SECRET_WORDS + "x" * 6000})) as srv:
        assert await xia._ask_issuer_home(None, srv.url, "did:x:issuer", "cred-1") == (None, "issuer_home_unreachable")
    assert _refused("xreg_issuer_confirm") == before + 1


async def test_an_issuer_home_that_answers_inside_the_cap_is_read_as_before():
    async with Server(_answer({"confirmed": True})) as srv:
        body, how = await xia._ask_issuer_home(None, srv.url, "did:x:issuer", "cred-1")
    assert how == "answered" and body == {"confirmed": True}


async def test_a_revoke_answered_over_the_cap_is_not_delivered_and_names_no_word_of_the_answer():
    before = _refused("xreg_revoke_send")
    async with Server(_answer({"pad": SECRET_WORDS + "y" * 6000})) as srv:
        out = await xrd.send_revoke(None, "cred-1", srv.url)
    assert out["delivered"] is False and out["error_class"] == "PeerAnswerRefused" and SECRET_WORDS not in str(out)
    assert out["final"] is False, "a refusal is a transport failure: the revoke is sent again"
    assert _refused("xreg_revoke_send") == before + 1


async def test_a_revoke_answered_inside_the_cap_is_delivered_as_before():
    async with Server(_answer({"ok": True, "revoked": True})) as srv:
        out = await xrd.send_revoke(None, "cred-1", srv.url)
    assert out["delivered"] is True


# --- the policy read, the documents, the crawl -----------------------------------------------------------------------


async def test_a_policy_answer_over_the_cap_is_an_unreadable_policy_that_says_what_the_reader_says():
    before = _refused("consul_policy_compliance")
    async with Server(_answer({"policy_hash": "h", "pad": SECRET_WORDS + "z" * 6000})) as srv:
        out = await consul_admin._fetch_live_policy(srv.url)
    assert out[0] is None and out[2] and "PeerAnswerRefused" in out[2] and SECRET_WORDS not in out[2]
    assert _refused("consul_policy_compliance") == before + 1


async def test_a_policy_answer_inside_the_cap_is_read_as_before():
    async with Server(_answer({"policy_hash": "abc123"})) as srv:
        assert (await consul_admin._fetch_live_policy(srv.url))[0] == "abc123"


async def test_a_frame_document_far_over_its_cap_says_it_is_too_large(monkeypatch):
    monkeypatch.delenv("PEER_READER_D1_MAX_BYTES")
    before = _refused("frame_document")
    async with Server(_answer({"pad": "q" * (frame_documents.MAX_BYTES + 200 * 1024)})) as srv:
        out = await frame_documents.fetch_document(srv.url + "/.well-known/federation-licence.json")
    assert out == {"status": 200, "body": None, "error": f"the document is larger than {frame_documents.MAX_BYTES} bytes"}
    assert _refused("frame_document") == before + 1


async def test_a_frame_document_inside_its_cap_is_read_as_before(monkeypatch):
    monkeypatch.delenv("PEER_READER_D1_MAX_BYTES")
    async with Server(_answer({"licence": "ok"})) as srv:
        out = await frame_documents.fetch_document(srv.url + "/.well-known/federation-licence.json")
    assert out == {"status": 200, "body": {"licence": "ok"}, "error": None}


async def test_the_crawl_client_refuses_a_listing_over_its_page_cap():
    before = _refused("federation_crawl")
    async with Server(_answer({"items": [SECRET_WORDS * 200]})) as srv:
        async with agent_locations._crawl_client(5) as c:
            with pytest.raises(peer_reader.PeerAnswerRefused):
                await c.get(srv.url + "/api/v1/federation/peers/")
    assert _refused("federation_crawl") == before + 1


# --- the chat file ---------------------------------------------------------------------------------------------------


@pytest.fixture
def chat_peer(monkeypatch):
    holder = {}

    async def target(db, base):
        return holder["url"], {"timeout": 5.0}, {}
    monkeypatch.setattr(fed, "federation_target", target)
    return holder


async def test_a_chat_file_far_over_the_cap_is_a_413_and_one_inside_it_is_read(chat_peer):
    cap = int(chat_media.MAX_BYTES)
    before = _refused("chat_federation_file")
    async with Server(_bytes(cap + 200 * 1024)) as srv:
        chat_peer["url"] = srv.url
        with pytest.raises(cs.ChatError) as e:
            await fed.fetch_relayed_attachment(None, "https://home.example", "att-1", cap)
    assert e.value.status_code == 413 or getattr(e.value, "code", None) == 413 or "limited to" in str(e.value.detail)
    assert _refused("chat_federation_file") == before + 1
    async with Server(_bytes(1000)) as srv:
        chat_peer["url"] = srv.url
        assert len(await fed.fetch_relayed_attachment(None, "https://home.example", "att-1", cap)) == 1000


async def test_a_chat_file_just_over_the_callers_own_cap_is_still_the_callers_413(chat_peer):
    async with Server(_bytes(3000)) as srv:
        chat_peer["url"] = srv.url
        with pytest.raises(cs.ChatError):
            await fed.fetch_relayed_attachment(None, "https://home.example", "att-1", 1000)


async def test_the_files_pool_and_the_legs_pool_are_two_clients_with_two_caps():
    kw = {"timeout": 5.0}
    leg, files = fed.peer_client("https://p.example", kw), fed.peer_file_client("https://p.example", kw)
    assert leg is not files and leg.cls == "A1" and files.cls == "F1"
    assert files.max_bytes == int(chat_media.MAX_BYTES) + 64 * 1024
    assert fed.peer_client("https://p.example", kw) is leg and fed.peer_file_client("https://p.example", kw) is files


# --- the sync IRONHAND proxy call --------------------------------------------------------------------------------------


def test_the_ironhand_proxy_call_over_the_cap_is_a_request_error_the_callers_catch(monkeypatch):
    import asyncio
    from agentvault_registry.core import parent_lane
    monkeypatch.setattr(parent_lane, "cached_origin", lambda: None)

    async def run():
        async with Server(_answer({"pad": SECRET_WORDS + "w" * 6000})) as srv:
            monkeypatch.setenv("CENTRAL_REGISTRY_URL", srv.url)
            loop = asyncio.get_running_loop()
            # the server lives on this loop: the blocking call goes to another thread, as it does in production
            return await loop.run_in_executor(None, lambda: _call_proxy())

    def _call_proxy():
        try:
            agent_spire._proxy_post("register-agent-proxy", {"agent_did": "did:theprotocol:x"})
        except httpx.RequestError as e:
            return e
        return None
    before = _refused("ironhand_proxy_console")
    err = asyncio.run(run())
    assert isinstance(err, peer_reader.PeerAnswerRefused) and SECRET_WORDS not in str(err)
    assert _refused("ironhand_proxy_console") == before + 1


def test_the_ironhand_proxy_call_inside_the_cap_answers_as_before(monkeypatch):
    import asyncio
    from agentvault_registry.core import parent_lane
    monkeypatch.setattr(parent_lane, "cached_origin", lambda: None)

    async def run():
        async with Server(_answer({"spiffe_id": "spiffe://x/agent/y"})) as srv:
            monkeypatch.setenv("CENTRAL_REGISTRY_URL", srv.url)
            return await asyncio.get_running_loop().run_in_executor(
                None, lambda: agent_spire._proxy_post("register-agent-proxy", {"agent_did": "did:theprotocol:x"}))
    resp = asyncio.run(run())
    assert resp.status_code == 200 and resp.json()["spiffe_id"] == "spiffe://x/agent/y"




# --- the Directory's calls and the mail relay --------------------------------------------------------------------------


async def test_a_directory_ping_answered_over_the_cap_is_a_ping_not_delivered_and_in_cap_is_read(monkeypatch):
    from agentvault_registry.routers import public_directory
    from agentvault_registry.services import directory_ping
    monkeypatch.setattr(public_directory, "_client_kwargs", lambda url: {"timeout": 5.0})
    before = _refused("directory_ping")
    async with Server(_answer({"detail": SECRET_WORDS + "p" * 6000})) as srv:
        status, why = await directory_ping.post_ping(srv.url, {"registry": "x"})
    assert status is None and why == "unreachable: PeerAnswerRefused" and SECRET_WORDS not in str(why)
    assert _refused("directory_ping") == before + 1
    async with Server(_answer({"detail": "ok"})) as srv:
        assert await directory_ping.post_ping(srv.url, {"registry": "x"}) == (200, "ok")


async def test_the_index_read_for_registries_over_the_cap_is_an_unavailable_index_and_in_cap_a_body(monkeypatch):
    from agentvault_registry.routers import public_directory
    from agentvault_registry.services import directory_registries as dr
    monkeypatch.setattr(public_directory, "_client_kwargs", lambda url: {"timeout": 5.0})
    monkeypatch.setenv("PEER_READER_D2_MAX_BYTES", "2000")
    before = _refused("directory_index_registries")
    async with Server(_answer({"data": {"registries": [SECRET_WORDS * 400]}})) as srv:
        with pytest.raises(dr.IndexUnavailable):
            await dr._ask_index("{ registries { name } }", srv.url)
    assert _refused("directory_index_registries") == before + 1
    async with Server(_answer({"data": {"registries": []}})) as srv:
        assert await dr._ask_index("{ registries { name } }", srv.url) == {"data": {"registries": []}}


async def test_a_directory_push_answered_over_the_cap_is_a_failed_push(monkeypatch):
    from agentvault_registry.background_tasks import directory_push as dp
    from agentvault_registry.routers import public_directory
    monkeypatch.setattr(public_directory, "_client_kwargs", lambda url: {"timeout": 5.0})

    class _Memo:
        async def get(self):
            return None

        async def set(self, value):
            self.value = value

    async def epoch():
        return "frame-x", "etag-1"
    before = _refused("directory_push")
    async with Server(_answer({"pad": SECRET_WORDS + "m" * 6000})) as srv:
        monkeypatch.setenv("DIRECTORY_MTLS_URL", srv.url)
        assert await dp.push_once(read_epoch=epoch, memo=_Memo()) == "failed"
    assert _refused("directory_push") == before + 1


async def test_a_mail_relay_answered_over_the_cap_is_a_failed_send_and_in_cap_a_sent_one(monkeypatch):
    from agentvault_registry import email_utils
    monkeypatch.setattr(email_utils.settings, "MAIL_RELAY_LICENSE", "lic", raising=False)
    before = _refused("mail_relay_parent")
    async with Server(_answer({"detail": SECRET_WORDS + "r" * 6000})) as srv:
        monkeypatch.setattr(email_utils.settings, "MAIL_RELAY_PARENT_URL", srv.url, raising=False)
        assert await email_utils.relay_send(template="t", recipient="a@example.org", username="u", token="k") is False
    assert _refused("mail_relay_parent") == before + 1
    async with Server(_answer({"sent": True})) as srv:
        monkeypatch.setattr(email_utils.settings, "MAIL_RELAY_PARENT_URL", srv.url, raising=False)
        assert await email_utils.relay_send(template="t", recipient="a@example.org", username="u", token="k") is True


async def test_the_fresh_network_names_a_frame_whose_documents_come_over_the_cap_as_unreachable(monkeypatch):
    from agentvault_registry.routers import public_fresh_network as pfn
    before = _refused("fresh_network_frame")
    async with Server(_answer({"pad": SECRET_WORDS + "n" * 6000})) as srv:
        monkeypatch.setenv("FRESH_NETWORK_JSON", '[{"name": "x", "key": "x", "registry_url": "%s", "es_url": "%s"}]' % (srv.url, srv.url))
        monkeypatch.setattr(pfn, "_CACHE", {"ts": 0.0, "body": None})
        body = await pfn.fresh_network()
    assert SECRET_WORDS not in str(body)
    assert _refused("fresh_network_frame") >= before + 1
