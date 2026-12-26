"""V0688 ANP-KEY: how the registry reads the DID document of a did:wba name (services/did_document_fetch).

The names a read may start from, the addresses it may connect to, and what it takes back: over a real TLS connection to a local server (a test CA
signs the server's certificate, the resolver is a stub that points the name at the server). Every guard has a test that fails without it.
"""
from __future__ import annotations

import asyncio
import hashlib
import socket
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from agentvault_registry.services import did_document_fetch as fetch
from agentvault_registry.services.anp_refusal import AnpRefused
from tests import _anp_support as support

HOST = "did.example.test"
PUBLIC = "93.184.216.34"
KEY = support.Ed25519PrivateKey.generate()
E1 = support.e1_did(HOST, ["user", "alice"], KEY)


def run(coro):
    return asyncio.run(coro)


def refused(coro, status=None):
    with pytest.raises(AnpRefused) as caught:
        run(coro)
    if status is not None:
        assert caught.value.status == status, (caught.value.status, caught.value.sentence)
    return caught.value.sentence


# ── the name ──────────────────────────────────────────────────────────────────────────────────────────────

def test_the_three_kinds_of_name_are_read_and_each_has_its_documents_path():
    naked = fetch.parse_wba_name("did:wba:example.com")
    older = fetch.parse_wba_name("did:wba:agents.example.com:team:one")
    bound = fetch.parse_wba_name(E1)
    assert (naked.kind, naked.path) == ("naked", "/.well-known/did.json")
    assert (older.kind, older.path) == ("path", "/team/one/did.json")
    assert (bound.kind, bound.path, bound.fingerprint) == ("e1", "/user/alice/e1_" + support.thumbprint(KEY) + "/did.json", support.thumbprint(KEY))


@pytest.mark.parametrize("did", [
    "did:wba:Example.com",                                   # a host is lower case
    "did:wba:127.0.0.1",                                     # an IP literal
    "did:wba:[::1]:x",
    "did:wba:localhost",                                     # one label
    "did:wba:example.com%3A8443:x",                          # a port
    "did:wba:example.com:..:x", "did:wba:example.com:.:x",   # a segment that climbs
    "did:wba:example.com::x",                                # an empty segment
    "did:wba:example.com:a b",                               # a character no segment has
    "did:wba:example.com:a/b",
    "did:wba:example.com:" + ":".join("s%d" % i for i in range(7)),     # more than six segments
    "did:wba:example.com:" + "a" * 260,                                  # longer than 255 characters
    "did:wba:example.com:user:e1_short",                     # an e1_ segment that is not 43 characters
    "did:wba:example.com:e1_" + "A" * 43,                    # an e1_ name needs a path before its fingerprint
    "did:wba:example.com:user:k1_" + "A" * 43, "did:wba:example.com:k1_" + "B" * 43,     # the secp256k1 form: no binding is checked for it yet
    "did:wba:example.com:user:k1_short",
    "did:wba:-bad.example.com", "did:wba:example.", "did:wba:exa_mple.com",
    "did:wba:example.123",                                   # a host whose last label is all digits
    "did:theprotocol:example.com", "", None, 7,
])
def test_a_name_the_registry_does_not_read_is_refused_before_any_network(did):
    refused(_nothing(did), 400)


async def _nothing(did):
    return fetch.parse_wba_name(did)


def test_a_name_on_the_registrys_own_domain_is_refused():
    name = fetch.parse_wba_name("did:wba:eu.theprotocol.cloud:agents:x")
    sub = fetch.parse_wba_name("did:wba:docs.eu.theprotocol.cloud")
    for one in (name, sub):
        with pytest.raises(AnpRefused) as caught:
            fetch.refuse_own_domain(one, "eu.theprotocol.cloud")
        assert caught.value.status == 403
    fetch.refuse_own_domain(fetch.parse_wba_name("did:wba:eu.theprotocol.cloud.example.org"), "eu.theprotocol.cloud")
    fetch.refuse_own_domain(fetch.parse_wba_name("did:wba:noteu.theprotocol.cloud"), "eu.theprotocol.cloud")


# ── the addresses ─────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("address", [
    "127.0.0.1", "127.255.255.254", "10.0.0.1", "172.16.0.1", "172.31.255.255", "192.168.1.1", "169.254.169.254", "100.64.0.1", "0.0.0.0",
    "224.0.0.1", "239.255.255.250", "255.255.255.255", "240.0.0.1", "198.18.0.1", "192.88.99.1", "198.51.100.7", "203.0.113.9",
    "::1", "::", "fe80::1", "fc00::1", "fd12:3456::1", "ff02::1", "ff0e::1", "2001:db8::1", "100::1",
    "fec0::1", "feff::1", "fec0::", "fef0:1234::5", "febf::1",                      # the old site-local range (fec0::/10) and the link-local edge below it
    "::ffff:127.0.0.1", "::ffff:10.0.0.1", "::ffff:169.254.169.254",
    "64:ff9b::7f00:1", "64:ff9b::a00:1", "64:ff9b:1::1",                   # NAT64 around a loopback, a private, and the local-use prefix
    "64:ff9b::5db8:d822",                                                  # NAT64 around a public address: this host has IPv4, it reads none
    "2002:7f00:1::1", "2002:a00:1::1", "2002:c0a8:101::1",                 # 6to4 around loopback and private addresses
    "2001:0:4136:e378:8000:ffff:80ff:fffe",                                # Teredo with the client 127.0.0.1
    "2001:0:4136:e378:8000:63bf:3fff:fdd2",                                # Teredo with a public client
    "fe80::1%eth0", "93.184.216.34%eth0", " ", "", "not an address", "93.184.216", "93.184.216.34.5", "0x7f000001", "2130706433",
])
def test_an_address_the_registry_does_not_connect_to_is_refused(address):
    assert fetch.address_refused(address) is True, address


@pytest.mark.parametrize("address", [PUBLIC, "8.8.8.8", "1.1.1.1", "2606:4700:4700::1111", "2001:4860:4860::8888"])
def test_a_public_address_is_taken(address):
    assert fetch.address_refused(address) is False, address


def test_an_address_of_the_registry_itself_is_refused_in_every_form_it_can_wear():
    own = {"8.8.4.4", "2606:4700:4700::1001"}
    for address in ("8.8.4.4", "::ffff:8.8.4.4", "64:ff9b::808:404", "2606:4700:4700::1001"):
        assert fetch.address_refused(address, own) is True, address
    assert fetch.address_refused("8.8.8.8", own) is False
    assert fetch.address_refused("8.8.4.4") is False                          # a public address is refused for being ours, not for being public


def test_one_bad_address_among_good_ones_refuses_the_name_and_the_resolver_is_asked_once():
    asked = []

    async def resolver(host):
        asked.append(host)
        return [PUBLIC, "10.0.0.1"]
    sentence = refused(fetch.fetch_did_document(fetch.parse_wba_name("did:wba:" + HOST), resolver=resolver), 422)
    assert asked == [HOST] and "address" in sentence


def test_a_host_that_resolves_to_nothing_or_fails_is_refused():
    async def none(host):
        return []

    async def broken(host):
        raise AnpRefused(422, "The host of this name did not resolve to an address.")
    for resolver in (none, broken):
        refused(fetch.fetch_did_document(fetch.parse_wba_name("did:wba:" + HOST), resolver=resolver), 422)


def test_the_default_check_refuses_a_loopback_server_before_any_request(tmp_path):
    authority = support.Authority()
    with support.Server(authority, HOST, tmp_path) as server:
        server.routes["/.well-known/did.json"] = support.Route(body=b"{}", headers={"Content-Type": "application/json"})

        async def resolver(host):
            return ["127.0.0.1"]
        refused(fetch.fetch_did_document(fetch.parse_wba_name("did:wba:" + HOST), resolver=resolver, verify=authority.client_context(),
                                         port=server.port), 422)
        assert server.seen == []


# ── the read ──────────────────────────────────────────────────────────────────────────────────────────────

class Setup:
    def __init__(self, tmp_path, dns_name=HOST):
        self.authority = support.Authority()
        self.server = support.Server(self.authority, dns_name, tmp_path)
        self.asked = []

    def __enter__(self):
        self.server.__enter__()
        return self

    def __exit__(self, *exc):
        return self.server.__exit__(*exc)

    async def resolver(self, host):
        self.asked.append(host)
        return ["127.0.0.1"]

    def read(self, did="did:wba:" + HOST):
        return fetch.fetch_did_document(fetch.parse_wba_name(did), resolver=self.resolver, verify=self.authority.client_context(),
                                        port=self.server.port, check=lambda address, own: False)


JSON = {"Content-Type": "application/json"}


def test_a_document_is_read_from_the_checked_address_with_the_names_host_and_nothing_of_the_registry(tmp_path):
    body = b'{"id":"did:wba:did.example.test"}'
    with Setup(tmp_path) as s:
        s.server.routes["/.well-known/did.json"] = support.Route(body=body, headers={**JSON, "Set-Cookie": "k=v"})
        got = run(s.read())
        again = run(s.read())
        seen = s.server.seen
    assert (got.body, got.sha256, got.content_type) == (body, hashlib.sha256(body).hexdigest(), "application/json")
    assert s.asked == [HOST, HOST]                                           # one resolution a read; the connection used its answer
    assert [r["path"] for r in seen] == ["/.well-known/did.json"] * 2
    for request in seen:                                                     # nothing of the registry's travels, and no cookie is kept
        headers = request["headers"]
        assert headers["host"] == f"{HOST}:{s.server.port}" and "authorization" not in headers and "cookie" not in headers
        assert headers["accept-encoding"] == "identity" and "x-api-key" not in headers
    assert again.body == body


def test_a_path_name_is_read_from_its_own_path_and_a_did_json_content_type_is_taken(tmp_path):
    with Setup(tmp_path) as s:
        s.server.routes["/user/alice/did.json"] = support.Route(body=b"{}", headers={"Content-Type": "application/did+json; charset=utf-8"})
        assert run(s.read("did:wba:" + HOST + ":user:alice")).content_type == "application/did+json"


def test_a_certificate_for_another_name_is_refused(tmp_path):
    with Setup(tmp_path, dns_name="other.example.test") as s:
        s.server.routes["/.well-known/did.json"] = support.Route(body=b"{}", headers=JSON)
        refused(s.read(), 422)
        assert s.server.seen == []


def test_a_redirect_is_not_followed(tmp_path):
    with Setup(tmp_path) as s:
        s.server.routes["/.well-known/did.json"] = support.Route(status=302, headers={"Location": "/elsewhere"})
        s.server.routes["/elsewhere"] = support.Route(body=b"{}", headers=JSON)
        sentence = refused(s.read(), 422)
        assert "redirect" in sentence and [r["path"] for r in s.server.seen] == ["/.well-known/did.json"]


@pytest.mark.parametrize("route", [
    support.Route(status=404, body=b"{}", headers=JSON),
    support.Route(status=500, body=b"{}", headers=JSON),
    support.Route(status=204, headers=JSON),
    support.Route(body=b"<html>", headers={"Content-Type": "text/html"}),
    support.Route(body=b"{}", headers={"Content-Type": "application/octet-stream"}),
    support.Route(body=b"{}"),
    support.Route(body=b"{}", headers={**JSON, "Content-Encoding": "gzip"}),
])
def test_an_answer_that_is_not_a_json_document_sent_plain_is_refused(tmp_path, route):
    with Setup(tmp_path) as s:
        s.server.routes["/.well-known/did.json"] = route
        refused(s.read(), 422)


def test_the_size_limit_holds_at_the_byte_and_while_reading(tmp_path):
    limit = fetch.MAX_BODY_BYTES
    with Setup(tmp_path) as s:
        s.server.routes["/.well-known/did.json"] = support.Route(body=b"x" * limit, headers=JSON)
        assert len(run(s.read()).body) == limit                                              # exactly the limit is read
        s.server.routes["/.well-known/did.json"] = support.Route(body=b"x" * (limit + 1), headers=JSON)
        refused(s.read(), 422)                                                              # one byte more is not (declared length)
        s.server.routes["/.well-known/did.json"] = support.Route(chunks=[b"x" * 1000] * 80, headers=JSON)
        refused(s.read(), 422)                                                              # no declared length: counted while reading
        s.server.routes["/.well-known/did.json"] = support.Route(chunks=[b"x" * limit], headers=JSON)
        assert len(run(s.read()).body) == limit


def test_a_declared_length_over_the_limit_is_refused_before_a_byte_of_the_body_is_read(tmp_path):
    with Setup(tmp_path) as s:
        s.server.routes["/.well-known/did.json"] = support.Route(body=b"{}", headers=JSON, declared=50_000_000)
        assert "larger than" in refused(s.read(), 422)


def test_a_slow_body_is_cut_off_at_the_time_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(fetch, "FETCH_SECONDS", 0.6)
    with Setup(tmp_path) as s:
        s.server.routes["/.well-known/did.json"] = support.Route(chunks=[b"{"] * 30, headers=JSON, chunk_delay=0.2)
        assert "in time" in refused(s.read(), 422)


def test_no_more_than_the_allowed_reads_run_at_once_in_a_worker(tmp_path, monkeypatch):
    monkeypatch.setattr(fetch, "MAX_CONCURRENT", 1)
    monkeypatch.setattr(fetch, "SLOT_WAIT_SECONDS", 0.3)
    fetch._SEMAPHORES.clear()
    hold = threading.Event()
    with Setup(tmp_path) as s:
        s.server.routes["/.well-known/did.json"] = support.Route(body=b"{}", headers=JSON, hold=hold)

        async def two():
            first = asyncio.ensure_future(s.read())
            await asyncio.sleep(0.3)
            try:
                await s.read()
            except AnpRefused as caught:
                answer = caught.status
            hold.set()
            await first
            return answer
        assert run(two()) == 429
    hold.set()
    fetch._SEMAPHORES.clear()


# ── the slot comes first, and a lookup has a pool of its own ─────────────────────────────────────────────

def test_a_read_takes_its_slot_before_anything_is_resolved(monkeypatch):
    monkeypatch.setattr(fetch, "SLOT_WAIT_SECONDS", 0.05)
    asked = []

    async def resolver(host):
        asked.append(host)
        return [PUBLIC]

    async def main():
        sem = fetch._semaphore()
        for _ in range(fetch.MAX_CONCURRENT):
            await sem.acquire()                                                                  # every slot of this worker is in use
        try:
            return await fetch.fetch_did_document(fetch.parse_wba_name("did:wba:example.com"), resolver=resolver)
        finally:
            for _ in range(fetch.MAX_CONCURRENT):
                sem.release()
    refused(main(), 429)
    assert asked == []                                                                           # nothing was looked up while no slot was free


def test_the_registrys_own_host_is_looked_up_inside_the_slot_and_its_address_is_refused(monkeypatch):
    monkeypatch.setattr(fetch, "SLOT_WAIT_SECONDS", 0.05)
    asked = []

    async def resolver(host):
        asked.append(host)
        return {"registry.example.test": [PUBLIC], "example.com": [PUBLIC]}[host]

    async def full():
        sem = fetch._semaphore()
        for _ in range(fetch.MAX_CONCURRENT):
            await sem.acquire()
        try:
            return await fetch.fetch_did_document(fetch.parse_wba_name("did:wba:example.com"), resolver=resolver, own_hosts=["registry.example.test"])
        finally:
            for _ in range(fetch.MAX_CONCURRENT):
                sem.release()
    refused(full(), 429)
    assert asked == []
    refused(fetch.fetch_did_document(fetch.parse_wba_name("did:wba:example.com"), resolver=resolver, own_hosts=["registry.example.test"]), 422)
    assert asked == ["registry.example.test", "example.com"]                                     # the name resolved to the registry's own address


def test_a_slow_lookup_holds_a_thread_of_its_own_pool_and_never_one_the_rest_of_the_process_uses(monkeypatch):
    release, started = threading.Event(), []

    def stuck(host, *args, **kwargs):
        started.append(host)
        release.wait(10)
        return []
    monkeypatch.setattr(socket, "getaddrinfo", stuck)
    monkeypatch.setattr(fetch, "RESOLVE_SECONDS", 0.2)

    async def main():
        loop = asyncio.get_running_loop()
        loop.set_default_executor(ThreadPoolExecutor(max_workers=2))                             # what everything else in the process waits on
        lookups = [asyncio.ensure_future(fetch.system_resolver(f"h{n}.example.test")) for n in range(6)]
        await asyncio.sleep(0.5)                                                                 # each has given up waiting; its thread is still stuck
        free = await asyncio.wait_for(loop.run_in_executor(None, lambda: "free"), 1.0)
        return free, await asyncio.gather(*lookups, return_exceptions=True)
    try:
        free, outcomes = run(main())
    finally:
        release.set()
    assert free == "free"
    assert all(isinstance(o, AnpRefused) and o.status == 422 for o in outcomes)
    assert len(started) == fetch.MAX_CONCURRENT                                                  # no more stuck lookups than there are slots
    assert fetch._resolver_pool()._max_workers == fetch.MAX_CONCURRENT
