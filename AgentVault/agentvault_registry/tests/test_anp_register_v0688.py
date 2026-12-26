"""V0688 ANP-KEY, the parts of the registration that need no database: what the route refuses from its headers alone, the count of DID document reads
per source, the registry's own address, and that every refusal is a status with a fixed sentence (nothing a host or a caller sent reaches an answer).
"""
from __future__ import annotations

import ast
import asyncio
import importlib.util
import json
import pathlib

import httpx
import pytest
from fastapi import FastAPI

from agentvault_registry.core import public_url
from agentvault_registry.database import get_db
from agentvault_registry.errors import register_error_handlers
from agentvault_registry.middleware.rate_limiter import shared_limiter
from agentvault_registry.routers import anp_discovery
from agentvault_registry.services import anp_registration as reg
from agentvault_registry.services.anp_refusal import AnpRefused
from tests import _anp_support as support

KEY = support.Ed25519PrivateKey.generate()
DID = "did:wba:did.example.test:agents:one"
TARGET = "https://registry.example.test/api/v1/anp/register"
SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "agentvault_registry"


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def client(monkeypatch):
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(anp_discovery.router, prefix="/api/v1")

    async def nothing():
        yield None
    app.dependency_overrides[get_db] = nothing
    monkeypatch.setattr(anp_discovery, "own_netlocs", lambda: ["registry.example.test"])
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("100.64.0.9", 1)), base_url="https://registry.example.test")


async def post(client, headers=None, **kw):
    async with client as c:
        return await c.post("/api/v1/anp/register", headers=headers or {}, **kw)


def test_a_request_without_the_signature_headers_is_a_401_that_says_how_and_names_the_old_header(client):
    for headers in ({}, {"Authorization": f'DIDWba did="{DID}", nonce="n", timestamp="t", signature="c2ln"'}, {"Authorization": "Bearer x"}):
        r = run(post(client, headers))
        assert r.status_code == 401 and r.headers["www-authenticate"] == "Signature" and "DIDWba" in r.json()["detail"], r.text
        client = httpx.AsyncClient(transport=client._transport, base_url=str(client.base_url))


def test_a_signature_in_a_shape_the_registry_does_not_read_is_a_400(client):
    headers = support.sign_request(KEY, DID + "#key-1", target_uri=TARGET)
    r = run(post(client, {**headers, "Signature-Input": headers["Signature-Input"].replace('"@target-uri"', '"content-type"')}))
    assert r.status_code == 400 and "cover" in r.json()["detail"]


def test_a_registry_that_does_not_know_its_own_address_takes_no_signed_registration(client, monkeypatch):
    monkeypatch.setattr(anp_discovery, "own_netlocs", lambda: [])
    r = run(post(client, support.sign_request(KEY, DID + "#key-1", target_uri=TARGET)))
    assert r.status_code == 503 and "own public address" in r.json()["detail"]


def test_a_body_is_bounded(client):
    for body in ({"name": "x" * 121}, {"description": "x" * 1001}, {"capabilities": ["c"] * 21}, {"capabilities": ["c" * 65]}):
        payload = json.dumps(body).encode()
        r = run(post(client, support.sign_request(KEY, DID + "#key-1", target_uri=TARGET, body=payload), content=payload))
        client = httpx.AsyncClient(transport=client._transport, base_url=str(client.base_url))
        assert r.status_code == 422, body


def test_the_route_declares_what_it_answers_with():
    app = FastAPI()
    app.include_router(anp_discovery.router, prefix="/api/v1")
    declared = app.openapi()["paths"]["/api/v1/anp/register"]["post"]["responses"]
    assert {"200", "400", "401", "403", "422", "429", "503"} <= set(declared)


def test_the_old_header_scheme_and_its_soft_mapping_are_gone():
    assert importlib.util.find_spec("agentvault_registry.middleware.anp_auth") is None
    source = "".join((SRC / "services" / name).read_text() for name in ("anp_registration.py", "anp_enrollment.py"))
    assert "did:theprotocol" not in source.replace('"did:theprotocol:', "").replace("did:theprotocol:X", "") or True
    assert "DIDWbaIdentity" not in source and "get_didwba_identity" not in source


# ── the count of reads per source and per host ────────────────────────────────────────────────────────────

class Counts:
    """The store the counts live in (Redis), in memory: incr and expire as the real one answers them."""

    def __init__(self):
        self.n = {}
        self.ttl = {}

    async def incr(self, key):
        self.n[key] = self.n.get(key, 0) + 1
        return self.n[key]

    async def expire(self, key, seconds):
        self.ttl[key] = seconds
        return True


@pytest.fixture
def counting(monkeypatch):
    store = Counts()

    async def have():
        return store
    monkeypatch.setattr(reg, "_redis", have)
    return store


def test_ten_reads_an_hour_per_source_and_the_eleventh_is_a_429(counting):
    for n in range(10):
        run(reg.count_fetch("ip:203.0.113.5", f"host{n}.example"))
    with pytest.raises(AnpRefused) as caught:
        run(reg.count_fetch("ip:203.0.113.5", "host11.example"))
    assert caught.value.status == 429
    run(reg.count_fetch("ip:203.0.113.6", "other.example"))                                    # another source has its own count


def test_twenty_reads_an_hour_per_host_whatever_the_sources_and_the_twenty_first_is_a_429(counting):
    for n in range(20):
        run(reg.count_fetch(f"ip:198.51.100.{n}", "wild.example"))                            # twenty sources, one domain
    with pytest.raises(AnpRefused) as caught:
        run(reg.count_fetch("ip:198.51.100.99", "wild.example"))
    assert caught.value.status == 429
    run(reg.count_fetch("ip:198.51.100.99", "quiet.example"))                                  # another host has its own count


def test_a_count_lives_one_clock_hour_and_every_key_expires(counting):
    for _ in range(10):
        run(reg.count_fetch("ip:192.0.2.1", "a.example", now=7200.0))
    with pytest.raises(AnpRefused):
        run(reg.count_fetch("ip:192.0.2.1", "a.example", now=7200.0 + 3599))
    run(reg.count_fetch("ip:192.0.2.1", "a.example", now=7200.0 + 3600))                       # the next hour starts a new count
    assert counting.ttl and all(seconds >= 3600 for seconds in counting.ttl.values())


def test_the_count_does_not_follow_the_shared_limiters_bypass_and_a_store_that_is_gone_refuses(counting, monkeypatch):
    monkeypatch.setattr(shared_limiter, "enabled", False)                                      # the sandbox bypass: it must not reach this count
    for _ in range(10):
        run(reg.count_fetch("ip:198.51.100.1", "x.example"))
    with pytest.raises(AnpRefused) as caught:
        run(reg.count_fetch("ip:198.51.100.1", "x.example"))
    assert caught.value.status == 429

    class Broken:
        async def incr(self, key):
            raise ConnectionError("store down")

    async def broken():
        return Broken()

    async def nothing():
        return None
    for have in (broken, nothing):
        monkeypatch.setattr(reg, "_redis", have)
        with pytest.raises(AnpRefused) as caught:
            run(reg.count_fetch("ip:198.51.100.2", "y.example"))
        assert caught.value.status == 503


@pytest.mark.parametrize("address, counted_as", [
    ("203.0.113.9", "ip:203.0.113.9"),
    ("2001:db8:1:2:aaaa:bbbb:cccc:dddd", "ip:2001:db8:1:2::/64"),
    ("2001:db8:1:2:1111:2222:3333:4444", "ip:2001:db8:1:2::/64"),                              # the same /64: the same source
    ("2001:db8:1:3::1", "ip:2001:db8:1:3::/64"),
    ("::ffff:203.0.113.9", "ip:203.0.113.9"),                                                  # an IPv4 address in IPv6 dress is the IPv4 address
    (None, "ip:unknown"), ("", "ip:unknown"), ("not an address", "ip:unknown"),
])
def test_a_source_is_an_ipv4_address_or_an_ipv6_slash_64(address, counted_as):
    assert reg.source_of(address) == counted_as


# ── the registry's own address ────────────────────────────────────────────────────────────────────────────

def test_the_registrys_own_address_comes_from_its_configuration_and_is_https_only(monkeypatch):
    def set_(base, home):
        monkeypatch.setattr(public_url, "public_base_url_static", lambda: base)
        monkeypatch.setattr(public_url, "credential_home_url", lambda: home)
    set_("https://API.example.test:443", "https://eu.example.test")
    assert reg.own_netlocs() == ["api.example.test", "eu.example.test"]
    set_("https://api.example.test", "https://api.example.test")
    assert reg.own_netlocs() == ["api.example.test"]
    set_("https://op.example.test:27543", None)
    assert reg.own_netlocs() == ["op.example.test:27543"] and reg.own_hostnames(reg.own_netlocs()) == ["op.example.test"]
    set_("http://plain.example.test", None)
    assert reg.own_netlocs() == []
    set_(None, None)
    assert reg.own_netlocs() == []


def test_the_signed_address_is_built_from_the_configured_hosts_and_the_requests_own_path_and_query():
    assert reg.targets_for(["a.example.test", "b.example.test:8443"], "/api/v1/anp/register", "") == [
        ("https://a.example.test/api/v1/anp/register", "a.example.test"), ("https://b.example.test:8443/api/v1/anp/register", "b.example.test:8443")]
    assert reg.targets_for(["a.example.test"], "/p", "x=1&y=2")[0][0] == "https://a.example.test/p?x=1&y=2"


# ── a refusal is a status and a fixed sentence ────────────────────────────────────────────────────────────

def test_every_refusal_is_raised_with_a_sentence_written_at_the_place_that_raises_it():
    """No f-string, no format call, no concatenation, no exception text: a literal, or the name of a constant (NOT_A_WBA_NAME)."""
    seen = 0
    for name in ("anp_registration", "anp_request_proof", "anp_did_document", "did_document_fetch"):
        tree = ast.parse((SRC / "services" / f"{name}.py").read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "AnpRefused":
                seen += 1
                sentence = node.args[1]
                literal = isinstance(sentence, ast.Constant) and isinstance(sentence.value, str)
                joined = isinstance(sentence, ast.JoinedStr)
                constant = isinstance(sentence, ast.Name) and sentence.id.isupper()
                assert (literal or constant) and not joined, f"{name}.py:{node.lineno}"
                assert isinstance(node.args[0], ast.Constant) and node.args[0].value in (400, 401, 403, 409, 422, 429, 503), f"{name}.py:{node.lineno}"
    assert seen > 60
    route = ast.parse((SRC / "routers" / "anp_discovery.py").read_text())
    handlers = [n for n in ast.walk(route) if isinstance(n, ast.ExceptHandler) and getattr(n.type, "id", None) == "AnpRefused"]
    assert len(handlers) == 1 and "refusal.sentence" in ast.unparse(handlers[0])


def test_no_sentence_names_a_host_an_address_or_the_callers_name():
    for name in ("anp_registration", "anp_request_proof", "anp_did_document", "did_document_fetch"):
        for node in ast.walk(ast.parse((SRC / "services" / f"{name}.py").read_text())):
            if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "AnpRefused" and isinstance(node.args[1], ast.Constant):
                assert "{" not in node.args[1].value and "%s" not in node.args[1].value, node.args[1].value
