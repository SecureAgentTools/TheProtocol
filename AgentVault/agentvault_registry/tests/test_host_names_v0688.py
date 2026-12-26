"""V0688 87-CR: core/host_names, the one host form and the dial's name rules without the resolver.

`canonical_host` is the form the crawl-row set, the reach check and the reader's decision compare in (urlsplit gives a host as written, httpx's
`URL.host` gives it decoded to unicode, a row may carry a trailing dot). `internal_host_name` is the name part of
routers/teg_integration._to_internal_mtls_url, which the set needs without that function's resolver call. The function stays self-contained (the
operator distribution compiles it alone), so the rules exist in both places and the parity tests below hold them together: the first against a verbatim copy
of the function's body (so a change to the function is seen here), the second against the host of the address it returns, with the resolver answering
private, public and nothing.
"""
import socket

import httpx
import pytest

from agentvault_registry.core import host_names
from agentvault_registry.routers import teg_integration

HOSTS = ["registry.theprotocol.cloud", "REGISTRY.theprotocol.cloud", "agentvault-nginx-a", "nginx-a", "api.theprotocol.cloud", "frame-b.theprotocol.cloud",
         "op-seoul.frame-b.theprotocol.cloud", "op-seoul.op.theprotocol.cloud", "op-seoul.example.com", "sbxalphaop.op-sandbox.internal",
         "x.internal", "internal", ".internal", "node.example.com", "10.1.2.3", "node.example.com.", "bücher.example.com", "xn--bcher-kva.example.com",
         "pending.example.org", "op-.frame-b.theprotocol.cloud", "frame-b.theprotocol.cloud."]


def _old_to_internal_mtls_url(public_url: str) -> str:
    """The body of `_to_internal_mtls_url` as it stands (V0687 cut, 82991126c), comments left out: a change to the function fails the test below and says
    that core/host_names.internal_host_name is to follow."""
    if not public_url:
        return public_url
    from urllib.parse import urlparse
    parsed = urlparse(public_url)
    if not parsed.hostname:
        return public_url
    h = parsed.hostname.lower()
    if h in (
        "registry.theprotocol.cloud",
        "agentvault-nginx-a",
        "nginx-a",
    ):
        h = "api.theprotocol.cloud"
    if h.startswith("op-") and h.endswith(".frame-b.theprotocol.cloud"):
        h = h.replace(".frame-b.theprotocol.cloud", ".op.theprotocol.cloud")
    if h.endswith(".internal") and "." in h:
        return f"https://{h.split('.', 1)[0]}.op.theprotocol.cloud:8443"
    is_cluster_host = (
        h == "api.theprotocol.cloud"
        or h == "frame-b.theprotocol.cloud"
        or (h.startswith("op-") and h.endswith(".op.theprotocol.cloud"))
    )
    if is_cluster_host:
        return f"https://{h}:8443"
    import socket as _socket
    try:
        resolved = _socket.gethostbyname(h)
        if teg_integration._is_rfc1918(resolved):
            return f"https://{h}:8443"
    except _socket.gaierror:
        pass
    return public_url


@pytest.mark.parametrize("resolves_to", ["10.9.8.7", "93.184.216.34", None])
@pytest.mark.parametrize("scheme_port", ["https://{h}", "https://{h}:8443", "http://{h}:8100/x", "https://{h}:443/api"])
def test_the_dial_remap_is_the_function_this_module_copies_the_name_rules_from(monkeypatch, resolves_to, scheme_port):
    def fake(name):
        if resolves_to is None:
            raise socket.gaierror("no such host")
        return resolves_to
    monkeypatch.setattr(socket, "gethostbyname", fake)
    for h in HOSTS:
        url = scheme_port.format(h=h)
        assert teg_integration._to_internal_mtls_url(url) == _old_to_internal_mtls_url(url), url


def test_the_remapped_host_is_the_name_rules_host_whatever_the_resolver_says(monkeypatch):
    """The resolver step changes the port and never the host: the host of the address the function returns is `internal_host_name` of the
    host it was given, for a host that resolves to a private address, a public one and none."""
    for resolves_to in ("10.9.8.7", "93.184.216.34", None):
        def fake(name, resolves_to=resolves_to):
            if resolves_to is None:
                raise socket.gaierror("no such host")
            return resolves_to
        monkeypatch.setattr(socket, "gethostbyname", fake)
        for h in HOSTS:
            if not h.isascii():
                continue
            out = teg_integration._to_internal_mtls_url(f"https://{h}")
            assert host_names.canonical_host(httpx.URL(out).host) == host_names.canonical_host(host_names.internal_host_name(h.lower())), (h, out)


@pytest.mark.parametrize("written, form", [
    ("evil.example.com.", "evil.example.com"), ("EVIL.Example.COM", "evil.example.com"), ("  node.example.com  ", "node.example.com"),
    ("xn--bcher-kva.example.com", "xn--bcher-kva.example.com"), ("XN--BCHER-KVA.example.com.", "xn--bcher-kva.example.com"),
    ("bücher.example.com", "xn--bcher-kva.example.com"), ("Bücher.Example.com.", "xn--bcher-kva.example.com"),
    ("::1", "::1"), ("192.0.2.7", "192.0.2.7"), ("", ""), (None, ""), (".", ""),
])
def test_one_host_has_one_form(written, form):
    assert host_names.canonical_host(written) == form


def test_the_three_places_a_host_is_read_from_agree_on_its_form():
    """urlsplit gives it as written, httpx's URL.host gives it decoded (an xn-- name comes back as unicode), and the row may add a trailing dot."""
    from urllib.parse import urlsplit
    for written in ("https://bücher.example.com/x", "https://xn--bcher-kva.example.com/x", "https://XN--BCHER-KVA.EXAMPLE.COM./x",
                    "https://Bücher.Example.com./x"):
        forms = {host_names.canonical_host(urlsplit(written).hostname), host_names.canonical_host(httpx.URL(written).host),
                 host_names.canonical_host(httpx.URL(written).raw_host.decode("ascii"))}
        assert forms == {"xn--bcher-kva.example.com"}, (written, forms)


def test_a_name_the_codec_refuses_stays_as_written_and_never_raises():
    assert host_names.canonical_host("a..b\u202e.example.com") == "a..b\u202e.example.com"
    assert host_names.canonical_host("\u0627\u0644.example.com\u05d0") != ""


def test_the_name_rules_match_each_rewrite_the_function_makes():
    assert host_names.internal_host_name("Registry.theprotocol.cloud") == "api.theprotocol.cloud"
    assert host_names.internal_host_name("op-x.frame-b.theprotocol.cloud") == "op-x.op.theprotocol.cloud"
    assert host_names.internal_host_name("sbxalphaop.op-sandbox.internal") == "sbxalphaop.op.theprotocol.cloud"
    assert host_names.internal_host_name("node.example.com") == "node.example.com" and host_names.internal_host_name(None) == ""
