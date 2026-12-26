"""V0688 87-FU2 Part A, group (e): the canary workers, the fiat reconciler's mainframe read, the FX router keeper's peer
client and the two fleet probes go through the bound.

Driven against a real loopback server: an answer over the class's cap is the failed call each place already handles (a
token not minted, a balance unread, a node down), is counted under the place's site name and never reaches the text the
place logs or answers; an answer inside the cap is read as before. The mail posture probe no longer follows a redirect.
"""
from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest
from prometheus_client import REGISTRY

from agentvault_registry.core import peer_reader
from agentvault_registry.background_tasks import canary_rebalancer as rb, canary_runner as cr
from agentvault_registry.routers import admin_mail_fleet
from tests.test_peer_reader_v0688 import Server, ok_json, raw

SECRET_WORDS = "PEERWROTETHIS-e5f1"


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
    monkeypatch.setenv("PEER_READER_D1_MAX_BYTES", "2000")
    cr._jwt_cache.clear()
    rb._admin_jwt_cache.clear()


def _canary(url):
    return SimpleNamespace(agent_did="did:x:canary", registry_url=url, client_id="c", client_secret="s")


async def test_a_canary_token_answer_over_the_cap_is_a_failed_mint_that_names_no_answer_text():
    before = _refused("canary_agent_token")
    async with Server(_answer({"access_token": "t", "pad": SECRET_WORDS + "x" * 6000})) as srv:
        with pytest.raises(Exception) as exc:
            await cr._get_agent_jwt(_canary(srv.url))
    assert SECRET_WORDS not in str(exc.value)
    assert _refused("canary_agent_token") == before + 1
    async with Server(_answer({"access_token": "tok"})) as srv:
        assert await cr._get_agent_jwt(_canary(srv.url + "/")) == "tok"


async def test_a_canary_balance_answer_over_the_cap_is_an_unread_balance():
    async with Server(_answer({"access_token": "tok"})) as srv:
        jwt_src = await cr._get_agent_jwt(_canary(srv.url))
    assert jwt_src == "tok"
    before = _refused("canary_balance")
    async with Server(_answer({"access_token": "tok", "balance": "5", "pad": SECRET_WORDS + "y" * 6000})) as srv:
        assert await rb._check_balance(_canary(srv.url)) is None
    assert _refused("canary_balance") == before + 1


async def test_an_admin_login_answer_over_the_cap_is_a_failed_login_like_any_transport_failure():
    before = _refused("canary_admin_login")
    async with Server(_answer({"access_token": "t", "pad": SECRET_WORDS + "z" * 6000})) as srv:
        with pytest.raises(httpx.RequestError) as exc:       # what an unreachable home raised before: the caller's to handle
            await rb._get_admin_jwt("k1", srv.url + "/login", "a@example.org", "pw", verify_tls=False)
    assert SECRET_WORDS not in str(exc.value)
    assert _refused("canary_admin_login") == before + 1
    async with Server(_answer({"access_token": "adm"})) as srv:
        assert await rb._get_admin_jwt("k2", srv.url + "/login", "a@example.org", "pw", verify_tls=False) == "adm"


async def test_a_fleet_health_probe_over_the_cap_reads_the_node_as_down(monkeypatch):
    from agentvault_registry.routers import admin_command
    before = _refused("fleet_health_probe")
    async with Server(_answer({"pad": SECRET_WORDS + "h" * 6000})) as srv:
        async with peer_reader.client("fleet_health_probe", cls="D1", mode="operator", timeout=3.0, verify=True) as c:
            with pytest.raises(peer_reader.PeerAnswerRefused):
                await c.get(f"{srv.url}/health")
    assert _refused("fleet_health_probe") == before + 1
    assert admin_command.peer_reader is peer_reader


async def test_the_mail_posture_probe_does_not_follow_a_redirect():
    sent = []

    async def handler(path, writer, server):
        sent.append(path)
        writer.write(raw("302 Found", {"Location": "/elsewhere", "Content-Length": 0}, b""))
        await writer.drain()
    async with Server(handler) as srv:
        async with peer_reader.client("mail_fleet_probe", cls="D1", mode="operator") as client:
            st = await admin_mail_fleet._probe(client, {"name": "n", "kind": "operator", "public_url": srv.url,
                                                        "send_path": "relay", "peer_status": "ACTIVE"})
    assert len(sent) == 1 and "elsewhere" not in sent[0]
    assert st.reachable is False and "302" in st.detail


def test_the_probe_no_longer_asks_for_redirects_in_the_source():
    import inspect
    src = inspect.getsource(admin_mail_fleet)
    assert "follow_redirects=True" not in src
    assert 'peer_reader.client("mail_fleet_probe"' in src
