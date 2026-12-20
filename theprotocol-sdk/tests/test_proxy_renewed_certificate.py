"""The proxy's certificate over real TLS: what the registry sees after a renewal."""
from __future__ import annotations

import asyncio

import pytest

from registry_tls import Registry
from theprotocol.proxy.identity import Identity
from theprotocol.proxy.plugins import Retry
from theprotocol.proxy.registry import RegistryClient


@pytest.fixture
def registry(tmp_path, monkeypatch):
    r = Registry(tmp_path / "registry")
    monkeypatch.setenv("SSL_CERT_FILE", r.root_file)
    yield r
    r.hold.set()
    r.close()


def identity(registry, tmp_path):
    return Identity(registry.url, "did:x", "client", "secret", mtls_dir=str(tmp_path / "certs"))


async def test_after_a_renewal_the_calls_come_with_the_new_certificate(registry, tmp_path):
    who = identity(registry, tmp_path)
    client = RegistryClient(who)
    for n in range(3):
        await who.iron.enroll(await who.token())
        assert (await client.call("GET", f"/call/{n}")).status_code == 200
        assert (await client.call("GET", f"/call/{n}")).status_code == 200
        assert [c.serial_number for c in registry.calls(f"/call/{n}")] == [registry.issued[n].serial_number] * 2
    await client.aclose()


async def test_a_renewal_waits_for_the_calls_under_way_unless_the_certificate_is_about_to_end(registry, tmp_path):
    who = identity(registry, tmp_path)
    client = RegistryClient(who)
    await who.ensure_svid()
    await client.call("GET", "/first")
    slow = asyncio.ensure_future(client.call("GET", "/slow"))
    while not registry.calls("/slow"):
        await asyncio.sleep(0.01)
    await who.iron.enroll(await who.token())
    await client.call("GET", "/beside")                 # the old certificate is good for many minutes: the slow call goes on
    assert registry.calls("/beside")[0].serial_number == registry.issued[0].serial_number
    registry.hold.set()
    assert (await slow).status_code == 200
    await client.call("GET", "/after")
    assert registry.calls("/after")[0].serial_number == registry.issued[1].serial_number

    registry.hold.clear()
    cut = asyncio.ensure_future(client.call("GET", "/slow"))
    while len(registry.calls("/slow")) < 2:
        await asyncio.sleep(0.01)
    registry.ttl = client._svid.ttl_seconds = 30        # the one in use ends in half a minute
    client._svid.expires_at = client._svid.expires_at.now(client._svid.expires_at.tzinfo)
    await who.iron.enroll(await who.token())
    await client.call("GET", "/ending")
    assert registry.calls("/ending")[0].serial_number == registry.issued[2].serial_number
    with pytest.raises(Retry):                          # the call that hung on the old one is asked again, under its own key
        await cut
    await client.aclose()


NGINX = ("<html>\r\n<head><title>400 {0}</title></head>\r\n<body>\r\n<center><h1>400 Bad Request</h1></center>\r\n"
         "<center>{0}</center>\r\n<hr><center>nginx/1.30.5</center>\r\n</body>\r\n</html>\r\n")


@pytest.mark.parametrize("said", ["The SSL certificate error", "No required SSL certificate was sent"])
async def test_a_gateway_that_does_not_take_the_certificate_refuses_no_record(registry, tmp_path, said):
    """nginx answers such a call itself, with a page and a 400. That says nothing about the record: it waits, and goes out
    with the next certificate. (The ended certificate of a real nginx reads like this.)"""
    client = RegistryClient(identity(registry, tmp_path))
    await client.identity.ensure_svid()
    registry.page = 400, NGINX.format(said)
    for call in (client.call("POST", "/record", json={}, idempotency_key="k-1"), client.anonymous("POST", "/anchor", json={})):
        with pytest.raises(Retry, match="does not take the proxy's certificate") as no:
            await call
        assert said in no.value.detail and no.value.status is None      # the registry itself said nothing
    registry.page = None
    assert (await client.call("POST", "/record", json={}, idempotency_key="k-1")).status_code == 200
    await client.aclose()


async def test_every_other_answer_is_the_plugins(registry, tmp_path):
    client = RegistryClient(identity(registry, tmp_path))
    await client.identity.ensure_svid()
    for status, said in ((400, NGINX.format("Request Header Or Cookie Too Large")), (200, NGINX.format("The SSL certificate error")),
                         (400, '{"detail": "The SSL certificate error"}')):            # the last is the registry's own
        registry.page = status, said
        r = await client.call("POST", "/record", json={}, idempotency_key="k-1")
        assert (r.status_code, r.text) == (status, said)
    await client.aclose()
