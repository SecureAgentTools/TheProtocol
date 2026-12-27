"""V0688 87-FU2 Part A: one bounded reader for every answer another root gives this registry.

core/peer_reader.py bounds an answer where its bytes arrive (the connection layer), so a call site keeps `.get` and
`.post` and cannot read more than its class allows:

  * the size: a Content-Length over the cap refuses before the first byte; an answer with none (chunked) is counted
    as it arrives; a gzip or deflate answer is counted AFTER inflating, so a small compressed body cannot become a
    large one; any other content coding is refused;
  * ONE time limit over the whole call, not httpx's per-phase timeout: a peer that sends a byte every 200 ms never
    trips a 0.5 s read timeout and is still refused at the total;
  * a redirect is never followed: the 3xx comes back, the second address is never asked;
  * the mTLS settings reach the connection unchanged: verify as a CA path, as an SSLContext, and the client
    certificate pair (against a throwaway CA and a server that REQUIRES a client certificate);
  * a refusal is an httpx.RequestError whose text names nothing the peer wrote, counted in
    peer_answer_refused_total{site, reason};
  * "guarded" mode keeps the outbound guard's address decision, "operator" mode does not (a same-host peer is
    dialled on an internal address);
  * every class has a cap and a total time, each takes an env override (PEER_READER_<CLASS>_MAX_BYTES and
    _TOTAL_SECONDS), and a D2 page derives its cap from its own item limit.

The tests talk to a real server on a loopback port: the bound lives in the transport, and a MockTransport would skip
it. RED before the change: agentvault_registry.core.peer_reader does not exist; every case fails at the import.
"""
from __future__ import annotations

import asyncio
import datetime
import gzip
import ipaddress
import json
import socket
import ssl
import time
import zlib

import httpx
import pytest

from agentvault_registry.core import outbound_guard, peer_reader

SITE = "peer_reader_test"


# --- a real server -----------------------------------------------------------------------------------------------

class Server:
    """A loopback HTTP/1.1 server; `handler(path, writer)` writes the raw answer. `paths` lists what was asked."""

    def __init__(self, handler, ssl_context=None):
        self.handler = handler
        self.ssl_context = ssl_context
        self.paths = []
        self.sent = 0

    async def __aenter__(self):
        self._server = await asyncio.start_server(self._on, "127.0.0.1", 0, ssl=self.ssl_context)
        self.port = self._server.sockets[0].getsockname()[1]
        scheme = "https" if self.ssl_context else "http"
        self.url = f"{scheme}://127.0.0.1:{self.port}"
        return self

    async def __aexit__(self, *exc):
        self._server.close()
        await self._server.wait_closed()

    async def _on(self, reader, writer):
        try:
            head = await reader.readuntil(b"\r\n\r\n")
            self.paths.append(head.split(b" ", 2)[1].decode())
            await self.handler(self.paths[-1], writer, self)
        except (asyncio.IncompleteReadError, ConnectionError, ssl.SSLError):
            pass
        finally:
            try:
                writer.close()
            except Exception:
                pass


def raw(status: str, headers: dict, body: bytes = b"") -> bytes:
    lines = [f"HTTP/1.1 {status}"] + [f"{k}: {v}" for k, v in headers.items()] + ["Connection: close", "", ""]
    return "\r\n".join(lines).encode() + body


def ok_json(obj) -> bytes:
    body = json.dumps(obj).encode()
    return raw("200 OK", {"Content-Type": "application/json", "Content-Length": len(body)}, body)


class Counting(httpx.AsyncBaseTransport):
    """The connection layer under test: a real transport whose answer's raw bytes are counted as they are read."""

    def __init__(self):
        self.inner = httpx.AsyncHTTPTransport()
        self.read = 0

    async def handle_async_request(self, request):
        response = await self.inner.handle_async_request(request)
        outer = self
        stream = response.stream

        class _S(httpx.AsyncByteStream):
            async def __aiter__(self_inner):
                async for chunk in stream:
                    outer.read += len(chunk)
                    yield chunk

            async def aclose(self_inner):
                await stream.aclose()

        return httpx.Response(response.status_code, headers=response.headers, stream=_S(),
                              extensions=response.extensions)

    async def aclose(self):
        await self.inner.aclose()


def counter(site: str, reason: str) -> float:
    return peer_reader.PEER_ANSWER_REFUSED_TOTAL.labels(site=site, reason=reason)._value.get()


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for cls in peer_reader.CLASSES:
        monkeypatch.delenv(f"PEER_READER_{cls}_MAX_BYTES", raising=False)
        monkeypatch.delenv(f"PEER_READER_{cls}_TOTAL_SECONDS", raising=False)


def reader(**kw):
    kw.setdefault("cls", "D1")
    kw.setdefault("mode", "operator")
    return peer_reader.client(SITE, **kw)


# --- the size ----------------------------------------------------------------------------------------------------

async def test_an_answer_inside_the_cap_is_read_as_before():
    async def h(path, w, srv):
        w.write(ok_json({"a": 1}))
        await w.drain()
    async with Server(h) as srv:
        async with reader(max_bytes=1000) as c:
            r = await c.get(srv.url + "/x")
    assert r.status_code == 200 and r.json() == {"a": 1}


async def test_a_content_length_over_the_cap_is_refused_before_the_first_byte_of_the_body():
    async def h(path, w, srv):
        w.write(raw("200 OK", {"Content-Length": 50_000_000}))     # the headers, then nothing: no body is ever sent
        await w.drain()
        await asyncio.sleep(3)
    before = counter(SITE, "too_large")
    async with Server(h) as srv:
        t0 = time.monotonic()
        async with reader(max_bytes=1000, total_seconds=5.0) as c:
            with pytest.raises(peer_reader.PeerAnswerRefused) as e:
                await c.get(srv.url + "/x")
        elapsed = time.monotonic() - t0
    assert e.value.reason == "too_large" and elapsed < 1.5          # at the headers, not at the total limit
    assert counter(SITE, "too_large") == before + 1


async def test_a_chunked_answer_is_counted_as_it_arrives_and_reading_stops_at_the_cap():
    async def h(path, w, srv):
        w.write(raw("200 OK", {"Transfer-Encoding": "chunked"}))
        chunk = b"x" * 16384
        try:
            for _ in range(4000):                                     # 64 MB if it were all read
                w.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
                await w.drain()
        except ConnectionError:
            pass
    inner = Counting()
    async with Server(h) as srv:
        async with reader(max_bytes=65536, inner=inner) as c:
            with pytest.raises(peer_reader.PeerAnswerRefused) as e:
                await c.get(srv.url + "/x")
    assert e.value.reason == "too_large"
    assert inner.read <= 65536 + 3 * 16400, inner.read             # the cap plus the chunk in flight, not 64 MB


async def test_a_gzip_answer_is_counted_after_inflating_so_a_small_body_cannot_become_a_large_one():
    bomb = gzip.compress(b"\0" * (100 * 1024 * 1024), 9)             # about 100 KB on the wire, 100 MB inflated

    async def h(path, w, srv):
        w.write(raw("200 OK", {"Content-Encoding": "gzip", "Content-Length": len(bomb)}, bomb))
        await w.drain()
    seen = 0
    async with Server(h) as srv:
        async with reader(max_bytes=1024 * 1024) as c:
            with pytest.raises(peer_reader.PeerAnswerRefused) as e:
                async with c.stream("GET", srv.url + "/x") as r:
                    async for chunk in r.aiter_bytes():
                        seen += len(chunk)                            # what the caller is ever handed
    assert e.value.reason == "too_large" and len(bomb) < 1024 * 1024
    assert seen <= 1024 * 1024, seen                                  # the cap, not 100 MB


@pytest.mark.parametrize("coding,compress", [("gzip", gzip.compress), ("deflate", zlib.compress)])
async def test_a_small_compressed_answer_is_inflated_for_the_caller(coding, compress):
    body = json.dumps({"cards": ["a" * 100] * 20}).encode()
    packed = compress(body)

    async def h(path, w, srv):
        w.write(raw("200 OK", {"Content-Encoding": coding, "Content-Length": len(packed)}, packed))
        await w.drain()
    async with Server(h) as srv:
        async with reader(max_bytes=100_000) as c:
            r = await c.get(srv.url + "/x")
            sent_accept = r.request.headers["accept-encoding"]
    assert r.json() == json.loads(body) and "content-encoding" not in r.headers
    assert sent_accept == "gzip, deflate"                              # only the codings this reader inflates


async def test_a_content_coding_this_reader_does_not_inflate_is_refused():
    async def h(path, w, srv):
        w.write(raw("200 OK", {"Content-Encoding": "br", "Content-Length": 3}, b"abc"))
        await w.drain()
    async with Server(h) as srv:
        async with reader(max_bytes=1000) as c:
            with pytest.raises(peer_reader.PeerAnswerRefused) as e:
                await c.get(srv.url + "/x")
    assert e.value.reason == "encoded"


# --- the time ----------------------------------------------------------------------------------------------------

async def test_a_slow_answer_is_refused_at_the_total_limit_though_no_phase_timeout_trips():
    async def h(path, w, srv):
        w.write(raw("200 OK", {"Content-Length": 1000}))
        await w.drain()
        try:
            for _ in range(1000):                                     # a byte every 0.2 s: never idle for the 0.5 s read timeout
                w.write(b"x")
                await w.drain()
                await asyncio.sleep(0.2)
        except ConnectionError:
            pass
    before = counter(SITE, "too_slow")
    async with Server(h) as srv:
        t0 = time.monotonic()
        async with reader(max_bytes=10_000, total_seconds=1.0, timeout=0.5) as c:
            with pytest.raises(peer_reader.PeerAnswerRefused) as e:
                await c.get(srv.url + "/x")
        elapsed = time.monotonic() - t0
    assert e.value.reason == "too_slow" and 0.8 < elapsed < 2.5
    assert counter(SITE, "too_slow") == before + 1


async def test_a_peer_that_never_answers_is_refused_at_the_total_limit(monkeypatch):
    monkeypatch.setenv("PEER_READER_D1_TOTAL_SECONDS", "1")        # the way a node tightens it: its env file
    async def h(path, w, srv):
        await asyncio.sleep(3)
    async with Server(h) as srv:
        t0 = time.monotonic()
        async with reader(max_bytes=1000, timeout=httpx.Timeout(5.0)) as c:
            with pytest.raises(peer_reader.PeerAnswerRefused) as e:
                await c.get(srv.url + "/x")
        elapsed = time.monotonic() - t0
    assert e.value.reason == "too_slow" and 0.8 < elapsed < 2.0


# --- redirects, refusals, JSON -----------------------------------------------------------------------------------

async def test_a_redirect_is_not_followed_and_the_second_address_is_never_asked():
    async def h(path, w, srv):
        if path == "/start":
            w.write(raw("302 Found", {"Location": "/elsewhere", "Content-Length": 0}))
        else:
            w.write(ok_json({"hit": True}))
        await w.drain()
    async with Server(h) as srv:
        async with reader(max_bytes=1000) as c:
            r = await c.get(srv.url + "/start")
    assert r.status_code == 302 and srv.paths == ["/start"]


def test_a_peer_client_cannot_be_built_to_follow_redirects_or_to_skip_the_bound():
    for bad in ({"follow_redirects": True}, {"max_redirects": 3}, {"transport": httpx.MockTransport(lambda r: None)},
                {"mounts": {}}, {"proxy": "http://x"}, {"http2": True}):
        with pytest.raises((ValueError, TypeError)):
            reader(**bad)


async def test_fetch_json_refuses_a_body_that_is_not_json_and_says_nothing_of_it():
    secret = "SECRET-BODY-TEXT"

    async def h(path, w, srv):
        body = f"<html>{secret}</html>".encode()
        w.write(raw("200 OK", {"Content-Length": len(body)}, body))
        await w.drain()
    before = counter(SITE, "not_json")
    async with Server(h) as srv:
        async with reader(max_bytes=1000) as c:
            with pytest.raises(peer_reader.PeerAnswerRefused) as e:
                await peer_reader.fetch_json(c, "GET", srv.url + "/x")
    assert e.value.reason == "not_json" and secret not in str(e.value) and "127.0.0.1" not in str(e.value)
    assert counter(SITE, "not_json") == before + 1


async def test_fetch_json_refuses_another_status_and_says_only_the_number():
    async def h(path, w, srv):
        body = b'{"detail": "PEER-WORDS"}'
        w.write(raw("404 Not Found", {"Content-Length": len(body)}, body))
        await w.drain()
    async with Server(h) as srv:
        async with reader(max_bytes=1000) as c:
            with pytest.raises(peer_reader.PeerAnswerRefused) as e:
                await peer_reader.fetch_json(c, "GET", srv.url + "/x")
            ok = await peer_reader.fetch_json(c, "GET", srv.url + "/x", ok=(404,))
    assert e.value.reason == "status" and "HTTP 404" in str(e.value) and "PEER-WORDS" not in str(e.value)
    assert ok == {"detail": "PEER-WORDS"}


async def test_a_refusal_is_an_httpx_request_error_so_a_failed_dial_handler_handles_it():
    async def h(path, w, srv):
        w.write(raw("200 OK", {"Content-Length": 5000}, b"x" * 5000))
        await w.drain()
    async with Server(h) as srv:
        async with reader(max_bytes=100) as c:
            try:
                await c.get(srv.url + "/x")
            except httpx.RequestError as e:               # what every call site's `except` already is
                assert isinstance(e, peer_reader.PeerAnswerRefused)
            else:
                raise AssertionError("not refused")


# --- the TLS settings pass through -------------------------------------------------------------------------------

def _certs(tmp_path):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    def key():
        return ec.generate_private_key(ec.SECP256R1())

    def name(cn):
        return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])

    now = datetime.datetime.now(datetime.timezone.utc)

    def issue(subject_key, subject, issuer_key, issuer, *, ca=False, eku=None, san=None):
        b = (x509.CertificateBuilder().subject_name(subject).issuer_name(issuer).public_key(subject_key.public_key())
             .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(minutes=5))
             .not_valid_after(now + datetime.timedelta(hours=1))
             .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True))
        b = b.add_extension(x509.SubjectKeyIdentifier.from_public_key(subject_key.public_key()), critical=False)
        b = b.add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(issuer_key.public_key()), critical=False)
        if ca:
            b = b.add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=False,
                                              data_encipherment=False, key_agreement=False, key_cert_sign=True,
                                              crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
        if eku:
            b = b.add_extension(x509.ExtendedKeyUsage([eku]), critical=False)
        if san:
            b = b.add_extension(x509.SubjectAlternativeName(san), critical=False)
        return b.sign(issuer_key, hashes.SHA256())

    def pem(path, obj, private=False):
        data = (obj.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                  serialization.NoEncryption()) if private else obj.public_bytes(serialization.Encoding.PEM))
        path.write_bytes(data)
        return str(path)

    ca_key, srv_key, cli_key = key(), key(), key()
    ca = issue(ca_key, name("peer-reader-test-ca"), ca_key, name("peer-reader-test-ca"), ca=True)
    srv = issue(srv_key, name("peer"), ca_key, name("peer-reader-test-ca"), eku=ExtendedKeyUsageOID.SERVER_AUTH,
                san=[x509.IPAddress(ipaddress.ip_address("127.0.0.1"))])
    cli = issue(cli_key, name("client"), ca_key, name("peer-reader-test-ca"), eku=ExtendedKeyUsageOID.CLIENT_AUTH)
    return {
        "ca": pem(tmp_path / "ca.pem", ca), "srv_cert": pem(tmp_path / "srv.pem", srv),
        "srv_key": pem(tmp_path / "srv.key", srv_key, True), "cli_cert": pem(tmp_path / "cli.pem", cli),
        "cli_key": pem(tmp_path / "cli.key", cli_key, True),
    }


def _server_context(files):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(files["srv_cert"], files["srv_key"])
    ctx.load_verify_locations(files["ca"])
    ctx.verify_mode = ssl.CERT_REQUIRED                    # a peer that REQUIRES the client's certificate
    return ctx


async def _tls_handler(path, w, srv):
    w.write(ok_json({"mtls": "ok"}))
    await w.drain()


async def test_the_ca_path_and_the_client_certificate_pair_reach_the_connection_unchanged(tmp_path):
    files = _certs(tmp_path)
    async with Server(_tls_handler, _server_context(files)) as srv:
        async with reader(max_bytes=1000, verify=files["ca"], cert=(files["cli_cert"], files["cli_key"])) as c:
            r = await c.get(srv.url + "/x")
        assert r.json() == {"mtls": "ok"}
        # without the pair the same server refuses the handshake: the settings are what made the first call work
        async with reader(max_bytes=1000, verify=files["ca"]) as c:
            with pytest.raises(httpx.RequestError):
                await c.get(srv.url + "/x")
        # and a CA this peer's certificate does not chain to is not trusted
        async with reader(max_bytes=1000, verify=True, cert=(files["cli_cert"], files["cli_key"])) as c:
            with pytest.raises(httpx.RequestError):
                await c.get(srv.url + "/x")


async def test_an_ssl_context_as_verify_reaches_the_connection_unchanged(tmp_path):
    files = _certs(tmp_path)
    ctx = ssl.create_default_context(cafile=files["ca"])
    ctx.load_cert_chain(files["cli_cert"], files["cli_key"])
    async with Server(_tls_handler, _server_context(files)) as srv:
        async with reader(max_bytes=1000, verify=ctx) as c:
            r = await c.get(srv.url + "/x")
    assert r.json() == {"mtls": "ok"}


# --- the two modes -----------------------------------------------------------------------------------------------

async def test_guarded_mode_refuses_an_internal_address_and_operator_mode_dials_it():
    async def h(path, w, srv):
        w.write(ok_json({"here": True}))
        await w.drain()
    async with Server(h) as srv:
        async with reader(mode="operator", max_bytes=1000) as c:
            assert (await c.get(srv.url + "/x")).json() == {"here": True}
        async with reader(mode="guarded", max_bytes=1000) as c:
            with pytest.raises(outbound_guard.OutboundRefused) as e:
                await c.get(srv.url + "/x")
    assert e.value.reason == "loopback" and srv.paths == ["/x"]      # only the operator-mode call reached the server


async def test_guarded_mode_bounds_the_answer_too(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port, *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.215.14", port))])

    async def chunks():
        for _ in range(100):
            yield b"x" * 1000

    seen = []

    def serve(request):
        seen.append(str(request.url))
        if request.url.path == "/declared":
            return httpx.Response(200, content=b"x" * 5000)
        return httpx.Response(200, stream=_Stream(chunks()))
    async with reader(mode="guarded", max_bytes=3000, inner=httpx.MockTransport(serve)) as c:
        with pytest.raises(peer_reader.PeerAnswerRefused) as declared:
            await c.get("https://agent.example.com/declared")
        with pytest.raises(peer_reader.PeerAnswerRefused) as counted:
            await c.get("https://agent.example.com/counted")
    assert declared.value.reason == counted.value.reason == "too_large" and len(seen) == 2


class _Stream(httpx.AsyncByteStream):
    def __init__(self, gen):
        self._gen = gen

    async def __aiter__(self):
        async for chunk in self._gen:
            yield chunk


# --- the classes and their overrides -----------------------------------------------------------------------------

def test_every_class_has_a_cap_or_a_page_and_a_total_time_and_says_where_they_come_from():
    for name, spec in peer_reader.CLASSES.items():
        assert spec.total_seconds > 0 and spec.reads and spec.derivation, name
        assert spec.max_bytes is None or spec.max_bytes > 0, name
    assert [n for n, s in peer_reader.CLASSES.items() if s.max_bytes is None] == ["D2", "R1"]     # derived per page
    for name, page in peer_reader.PAGES.items():
        assert page.per_item > 0 and (page.items is None or page.items > 0) and page.derivation, name


def test_a_d2_cap_is_the_pages_item_limit_times_its_per_item_cap_plus_the_envelope():
    one_mb = 1024 * 1024
    assert peer_reader.limits_for("D2", page="agent_cards_page", items=2000)[0] == 2000 * 32 * 1024 + one_mb
    assert peer_reader.limits_for("D2", page="registry_cards")[0] == 1000 * 32 * 1024 + one_mb
    with pytest.raises(ValueError):                                   # a page whose limit is the caller's names it
        peer_reader.limits_for("D2", page="agent_cards_page")
    with pytest.raises(ValueError):                                   # a D2 place names its page
        peer_reader.limits_for("D2")
    with pytest.raises(ValueError):
        peer_reader.limits_for("D9")


def test_each_class_takes_an_env_override_for_its_cap_and_its_total_time(monkeypatch):
    assert peer_reader.limits_for("D1") == (1024 * 1024, 12.0)
    assert peer_reader.limits_for("A1") == (256 * 1024, 20.0)
    monkeypatch.setenv("PEER_READER_D1_MAX_BYTES", "4096")
    monkeypatch.setenv("PEER_READER_D1_TOTAL_SECONDS", "3.5")
    monkeypatch.setenv("PEER_READER_D2_MAX_BYTES", "999999")
    assert peer_reader.limits_for("D1") == (4096, 3.5)
    assert peer_reader.limits_for("D2", page="registry_cards")[0] == 999999
    assert peer_reader.limits_for("A1") == (256 * 1024, 20.0)         # another class is untouched


@pytest.mark.parametrize("bad", ["", "0", "-5", "abc", "nan", "inf", "1e999"])
def test_an_env_override_that_is_not_a_number_above_zero_is_ignored(monkeypatch, bad):
    monkeypatch.setenv("PEER_READER_D1_MAX_BYTES", bad)
    monkeypatch.setenv("PEER_READER_D1_TOTAL_SECONDS", bad)
    assert peer_reader.limits_for("D1") == (1024 * 1024, 12.0)


def test_the_total_is_never_below_the_per_phase_timeout_a_site_already_sets():
    assert peer_reader.limits_for("A1", timeout=60.0)[1] == 60.0
    assert peer_reader.limits_for("A1", timeout=httpx.Timeout(connect=5, read=45, write=5, pool=5))[1] == 45.0
    assert peer_reader.limits_for("A1", timeout=3.0)[1] == 20.0


def test_a_site_name_is_a_snake_case_label_as_the_guards_is():
    with pytest.raises(ValueError):
        peer_reader.client("Not A Label", cls="D1", mode="operator")
    with pytest.raises(ValueError):
        peer_reader.client(SITE, cls="D1", mode="elsewhere")


def test_a_function_standing_in_for_httpx_async_client_at_first_import_is_not_the_base_class(monkeypatch):
    """Many tests replace httpx.AsyncClient with a function. A module imported for the first time under that stand-in
    must still derive its client from the real class (it failed with "function() argument 'code' must be code")."""
    import importlib.util
    import sys
    import httpx
    from agentvault_registry.core import outbound_guard
    name = "agentvault_registry.core._outbound_guard_born_under_a_stand_in"
    spec = importlib.util.spec_from_file_location(name, outbound_guard.__file__)
    mod = importlib.util.module_from_spec(spec)
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **kw: None)
    sys.modules[name] = mod
    try:
        spec.loader.exec_module(mod)
    finally:
        monkeypatch.undo()
        sys.modules.pop(name, None)
    assert isinstance(mod.GuardedClient, type) and issubclass(mod.GuardedClient, real)
    assert issubclass(peer_reader.PeerClient, real)
