"""V0688 87-FU2: an address another party supplied is bound to an ACTIVE peer's row by parsed scheme, host and port.

Where an address comes from a request body, a typed field, a card or a peer's answer, the place that dials it may judge it
only by binding it to the row of an ACTIVE peer: the same scheme, the same host and the same port (and the row's path,
segment by segment), never by a prefix of the string. This file pins the binder (`peer_reader.under_peer_base`) with the
forms that two parsers read two ways, and each place that relies on it:

  * a slash request's callback, at intake (the real route over FastAPI) and again when the stored callback is dialled to
    tell the origin of an administrator's decision (`_tell_origin`);
  * the room join's typed address: it only selects a peer's row (the dial goes to the row's address);
  * a peer's logo: the row's own origin plus a fixed path (nothing a card or a request names is dialled);
  * the self-heal probe: the host of the peer row, only the port varies.

The forms: a host that only begins with the peer's, a user part (before or after the host), another port, a host in
capitals, a host with a dot after it, a backslash, an escaped slash, a dot segment.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from agentvault_registry.background_tasks import reactor_peer_url_self_heal as heal
from agentvault_registry.core import peer_reader
from agentvault_registry.routers import federation_disputes as fd
from agentvault_registry.services import chat_federation as fed, chat_rooms, chat_service as cs, registry_logos as rl
from tests import _peer_reader_fakes as fakes
from tests.test_peer_reader_v0688 import Server, ok_json
from tests.test_slash_routes_bind_addresses_to_caller import (  # noqa: F401  (the route's own doubles and fixtures)
    ASIA_ID, ASIA_URL, _Db, _no_funds_holds, _request, wires)

BASE = "https://peer.example:8443"


@pytest.mark.parametrize("url, base", [
    (BASE, BASE),
    (BASE + "/", BASE),
    (BASE, BASE + "/"),
    (BASE + "/api/v1/federation/disputes/slash-confirmation", BASE),
    ("HTTPS://PEER.EXAMPLE:8443/x", BASE),
    ("https://peer.example:8443/x?a=b", BASE),
    ("https://peer.example:443/x", "https://peer.example"),          # a port left out is the scheme's own
    ("https://peer.example/x", "https://peer.example:443"),
    ("http://peer.example:80/x", "http://peer.example"),
    ("https://peer.example/api", "https://peer.example/api"),
    ("https://peer.example/api/v1/x", "https://peer.example/api"),
    ("https://peer.example:8443/x", "  https://Peer.Example:8443/  "),   # a row's own value is trimmed
])
def test_an_address_of_the_peer_is_bound_to_it(url, base):
    assert peer_reader.under_peer_base(url, base) is True


@pytest.mark.parametrize("url", [
    "https://peer.example.attacker.test:8443/x",              # a host that only begins with the peer's
    "https://peer.example:8443.attacker.test/x",
    "https://peer.example:8443@attacker.test/x",              # a user part after the host
    "https://attacker.test@peer.example:8443/x",              # a user part before it: refused whole
    "https://peer.example:8444/x",                            # another port
    "https://peer.example:443/x",
    "https://peer.example/x",                                 # no port is 443, not 8443
    "https://peer.example.:8443/x",                           # a dot after the host
    "http://peer.example:8443/x",                             # another scheme
    "ftp://peer.example:8443/x",
    "//peer.example:8443/x",
    "peer.example:8443/x",
    "https://peer.example:8443\\@attacker.test/x",            # a backslash: some parsers end the host at it
    "https://peer.example:8443/\\@attacker.test",
    "https://peer.example:8443%2f@attacker.test/x",
    "https://peer.example:8443/a/%2e%2e/x",                   # an escaped dot segment
    "https://peer.example:8443/a%2Fb",
    "https://peer.example:8443/a%5cb",
    "https://peer.example:8443/../x",                         # a dot segment
    "https://peer.example:8443/a/../x",
    "https://peer.example:8443/./x",
    "https://peer.example:8443//x",                           # an empty segment
    "https://peer.example:8443/x y",                          # a space
    "https://peer.example:8443/x\ty",
    "https://peer.example:8443/x\ny",
    " https://peer.example:8443/x",
    "https://peer.example:8443/x ",
    "https://peer.exämple:8443/x",                            # beyond ASCII
    "https://peer%2eexample:8443/x",                          # an escape in the host
    "https://peer.example:notaport/x",
    "https://peer.example:99999/x",
    "https://:8443/x",
    "",
    None,
    8443,
    b"https://peer.example:8443/x",
])
def test_an_address_that_is_not_plainly_the_peers_is_not_bound_to_it(url):
    assert peer_reader.under_peer_base(url, BASE) is False


@pytest.mark.parametrize("base", ["", None, "peer.example", "https://", "https://peer.example:99999", 5])
def test_a_base_that_is_not_an_address_binds_nothing(base):
    assert peer_reader.under_peer_base(BASE + "/x", base) is False
    assert peer_reader.bound_to_any(BASE + "/x", [base]) is False


def test_a_path_is_bound_by_whole_segments_and_not_by_prefix():
    assert peer_reader.under_peer_base("https://peer.example/apix", "https://peer.example/api") is False
    assert peer_reader.under_peer_base("https://peer.example/ap", "https://peer.example/api") is False
    assert peer_reader.under_peer_base("https://peer.example/API/x", "https://peer.example/api") is False
    assert peer_reader.under_peer_base("https://peer.example/api/x", "https://peer.example/api") is True


def test_bound_to_any_is_the_peers_rows_and_nothing_beside_them():
    rows = ["https://a.example:8443", "https://b.example:8443/"]
    assert peer_reader.bound_to_any("https://b.example:8443/cb", rows) is True
    assert peer_reader.bound_to_any("https://c.example:8443/cb", rows) is False
    assert peer_reader.bound_to_any("https://b.example:8443/cb", []) is False
    assert peer_reader.bound_to_any("https://b.example:8443/cb", None) is False


# --- a slash request's callback, at intake -------------------------------------------------------------------------------

CALLBACK_FORMS = [
    "https://asia.example.invalid.attacker.test:8443/api/v1/federation/disputes/slash-confirmation",
    "https://asia.example.invalid:8443@attacker.test/api/v1/federation/disputes/slash-confirmation",
    "https://attacker.test@asia.example.invalid:8443/api/v1/federation/disputes/slash-confirmation",
    "https://asia.example.invalid:8444/api/v1/federation/disputes/slash-confirmation",
    "https://asia.example.invalid./api/v1/federation/disputes/slash-confirmation",
    "https://asia.example.invalid.:8443/api/v1/federation/disputes/slash-confirmation",
    "https://asia.example.invalid:8443\\@attacker.test/api/v1/federation/disputes/slash-confirmation",
    "http://asia.example.invalid:8443/api/v1/federation/disputes/slash-confirmation",
    "https://asia.example.invalid:8443/../../attacker/slash-confirmation",
]


@pytest.mark.parametrize("callback", CALLBACK_FORMS)
def test_a_slash_requests_callback_in_a_bypass_form_is_refused_and_nothing_is_stored_or_dialled(wires, callback):
    db = _Db()
    r = _request(db, ASIA_ID, origin=ASIA_URL, callback=callback)
    assert r.status_code in (400, 403), (callback, r.status_code, r.text[:200])
    assert db.added == [] and wires["teg"] == [] and wires["callback"] == [], callback


def test_control_a_callback_in_capitals_is_the_peers_and_is_dialled_as_written(wires):
    callback = "HTTPS://ASIA.EXAMPLE.INVALID:8443/api/v1/federation/disputes/slash-confirmation"
    r = _request(_Db(), ASIA_ID, origin=ASIA_URL, callback=callback)
    assert r.status_code == 200, (r.status_code, r.text[:200])
    assert [url for url, _ in wires["callback"]] == [callback]


# --- the stored callback, when an administrator's decision is told to the origin ----------------------------------------

class _Bases:
    """The ACTIVE peers' base addresses the way the query answers them."""

    def __init__(self, *bases):
        self.bases = bases

    async def execute(self, query):
        return SimpleNamespace(all=lambda: [(b,) for b in self.bases])


class _Broken:
    async def execute(self, query):
        raise RuntimeError("database is down")


def _answer(body):
    async def handler(path, writer, server):
        writer.write(ok_json(body))
        await writer.drain()
    return handler


async def test_the_stored_callback_is_told_only_while_it_is_under_an_active_peer():
    async with Server(_answer({"ok": True})) as srv:
        settlement = SimpleNamespace(callback_url=srv.url + "/cb")
        assert await fd._tell_origin(settlement, {"settlement_id": "s"}, "Approval", _Bases(srv.url)) == (True, "HTTP 200")
        assert srv.paths == ["/cb"]
        # the peer was deactivated, or its address changed, since the request came in: nothing is dialled
        for bases in ((), ("http://127.0.0.1:1",), ("https://" + srv.url.split("//")[1],)):
            assert await fd._tell_origin(settlement, {"settlement_id": "s"}, "Approval", _Bases(*bases)) == (
                False, "its address is under no active peer's base URL"), bases
        assert srv.paths == ["/cb"]
        # a database that cannot be read dials nothing either
        assert await fd._tell_origin(settlement, {"settlement_id": "s"}, "Approval", _Broken()) == (
            False, "the active peers could not be read")
        assert srv.paths == ["/cb"]


async def test_the_stored_callback_in_a_bypass_form_is_not_told():
    async with Server(_answer({"ok": True})) as srv:
        port = srv.port
        for form in (f"http://127.0.0.1:{port}@attacker.test/cb", f"http://attacker.test@127.0.0.1:{port}/cb",
                     f"http://127.0.0.1.:{port}/cb", f"http://127.0.0.1:{port + 1}/cb", f"http://127.0.0.1:{port}\\@attacker.test/cb",
                     f"https://127.0.0.1:{port}/cb"):
            told, how = await fd._tell_origin(SimpleNamespace(callback_url=form), {"settlement_id": "s"}, "Approval", _Bases(srv.url))
            assert (told, how) == (False, "its address is under no active peer's base URL"), form
        assert srv.paths == []


# --- the room join's typed address: a selector of a peer's row ---------------------------------------------------------

PEER_ROW = SimpleNamespace(name="peer", base_url="https://peer.example:8443", peer_type="frame", licence_state=None)


class _Rows:
    async def execute(self, query, *a, **k):
        return SimpleNamespace(all=lambda: [PEER_ROW])


@pytest.mark.parametrize("typed, allowed", [
    ("https://peer.example", True),
    ("https://PEER.EXAMPLE", True),
    ("https://peer.example/", True),
    ("https://peer.example.attacker.test", False),
    ("https://peer.example@attacker.test", False),
    ("https://attacker.test@peer.example", False),
    ("https://peer.example:9999", False),
    ("https://peer.example:8443", False),
    ("https://peer.example.", False),
    ("http://peer.example", False),
    ("https://peer.example/x", False),
    ("https://peer.example\\@attacker.test", False),
])
async def test_a_typed_room_address_reaches_only_the_registry_that_is_an_active_peer(typed, allowed):
    parsed = chat_rooms.parse_room_address(f"room:abc@{typed}")
    if parsed is None:          # a user part leaves no scheme after the last "@": the address does not parse, so nothing is dialled
        assert not allowed
        return
    _, origin = parsed
    if allowed:
        assert await fed.assert_peer_allowed(_Rows(), origin) == "peer"
    else:
        with pytest.raises(cs.ChatError) as e:
            await fed.assert_peer_allowed(_Rows(), origin)
        assert e.value.status_code == 403


async def test_the_join_dials_the_rows_address_whatever_form_the_typed_one_takes(monkeypatch):
    """Beyond the allow check: the target is resolved from the ACTIVE row and is that row's address, never the typed text."""
    from agentvault_registry.routers import guild

    async def rows(db):
        return [{"name": "peer", "base_url": PEER_ROW.base_url, "peer_type": "frame", "licence_state": None,
                 "trust_domain": "peer.example", "partner_root": None}]
    monkeypatch.setattr(guild, "_active_rows", rows)
    monkeypatch.setattr(guild.svid_client, "get_client_cert_config", lambda *a, **k: None)
    for typed in ("https://peer.example", "https://PEER.EXAMPLE/", "https://peer.example:9999", "https://attacker.test@peer.example"):
        target, kwargs, headers = await fed.federation_target(_Rows(), typed)
        assert str(target).startswith("https://") and "attacker" not in str(target) and ":9999" not in str(target), typed
        assert "peer.example" in str(target), typed
    for typed in ("https://peer.example.attacker.test", "https://peer.example@attacker.test", "https://attacker.test"):
        with pytest.raises(cs.ChatError):
            await fed.federation_target(_Rows(), typed)


# --- a peer's logo: the row's origin and a fixed path ----------------------------------------------------------------

@pytest.mark.parametrize("base_url, origin", [
    ("https://peer.example:8443", "https://peer.example:8443"),
    ("https://PEER.Example:8443/some/path?x=1#frag", "https://peer.example:8443"),
    ("https://peer.example./x", "https://peer.example"),
    ("https://peer.example", "https://peer.example"),
])
def test_a_rows_address_is_reduced_to_its_own_origin(base_url, origin):
    assert rl.safe_origin(base_url) == origin


@pytest.mark.parametrize("base_url", [
    "https://peer.example@attacker.test:8443",                # a user part: never dialled
    "https://user:pass@peer.example:8443",
    "http://peer.example:8443",
    "https://127.0.0.1:8443",
    "https://10.1.2.3:8443",
    "https://localhost:8443",
    "https://peer:8443",                                      # no dot: not a DNS name
    "https://peer.example:notaport",
    "",
    None,
])
def test_a_rows_address_that_is_not_a_dns_origin_is_not_dialled(base_url):
    assert rl.safe_origin(base_url) is None


async def test_the_logo_is_asked_of_the_rows_origin_at_the_fixed_path_and_nothing_else(monkeypatch):
    from agentvault_registry.routers import guild
    asked = []

    async def resolve(db, origin, route=None):
        return origin
    monkeypatch.setattr(guild, "_resolve_peer_url", resolve)
    monkeypatch.setattr("agentvault_registry.identity.svid_client.get_client_cert_config", lambda *a, **k: None)
    import httpx

    def handler(request):
        asked.append(str(request.url))
        return httpx.Response(200, content=b"\x89PNG....", headers={"content-type": "image/png"})
    monkeypatch.setattr(rl.peer_reader, "client", fakes.stand_in(handler))
    plan = await rl.dial_plan(None, "https://PEER.Example:8443/ignored/path?x=https://attacker.test/icon.png")
    assert await rl.fetch_from_peer(plan) == b"\x89PNG...."
    assert asked == ["https://peer.example:8443" + rl.FEDERATION_ICON_PATH]


# --- the self-heal probe: the row's own host, a fixed set of ports --------------------------------------------------------

@pytest.mark.parametrize("name, base_url", [
    ("op-london", "https://london.op.example:27343"),
    ("op-london", "https://LONDON.op.example:1"),
    ("somebody", "https://somebody.example:8443"),
    ("somebody", "https://user@somebody.example:8443"),
    ("somebody", "https://somebody.example.attacker.test"),
])
def test_the_self_heal_candidates_are_the_rows_own_host_on_a_known_port(name, base_url):
    from urllib.parse import urlparse
    peer = SimpleNamespace(name=name, base_url=base_url)
    host = urlparse(base_url).hostname
    ports = {str(p) for p in heal.FALLBACK_PORTS}
    found = heal._candidate_urls_for_peer(peer)
    assert found, base_url
    for candidate in found:
        parts = urlparse(candidate)
        assert parts.scheme == "https" and parts.hostname == host and "@" not in candidate and parts.path == ""
        assert str(parts.port) in ports or candidate == base_url.rstrip("/"), candidate


@pytest.mark.parametrize("base_url", ["http://somebody.example:8443", "", None, "somebody.example", "https://"])
def test_the_self_heal_probes_nothing_for_a_row_that_is_not_an_https_address(base_url):
    assert heal._candidate_urls_for_peer(SimpleNamespace(name="somebody", base_url=base_url)) == []
