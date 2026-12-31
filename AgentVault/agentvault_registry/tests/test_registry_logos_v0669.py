"""Batch B P5 O1 (order gwo_f2a49921, session-volume, 2026-11-20): a registry's logo served to its peers, and a peer's logo served BY NAME.

Cause (measured on EU, sessionlogs2026/DESIGN_2026-11-20_B_LOGOS.md): the console draws a peer's logo through GET /public/images?src=<the peer's address>, whose fetch goes
through the outbound guard; EU's four operators run on EU's own host, so their public names resolve to private addresses inside EU's container and the guard answers
`refused_private`. The fix fetches no address a request names: the peer is a row this registry holds, its icon is what the card stored for it names, and the bytes come over
the federation channel from the peer's own icon route.

Here, with a fake peer: a relative icon is served 200 image/png; a peer that answers 404 or is unreachable, a name not held and a card with no icon are 404 with their reason;
the request can name no address (a URL, a path, a DID are refused before any lookup and no dial); the cache holds the answer (one dial) and a changed card etag reads it
again; an SVG is served rebuilt; the control: an absolute address still goes through the outbound guard on /public/images and the by-name route never touches that guard.
The peer's side: the federation route needs a federation identity and serves the durable copy of the registry's own icon with an ETag.
Red on 71e6a5f28: the module and both routes do not exist.
"""
from __future__ import annotations

import asyncio
import io

import httpx
import pytest
from fastapi import FastAPI
from PIL import Image

from agentvault_registry import database
from agentvault_registry.services import card_icons as ci
from tests import _peer_reader_fakes as fakes

try:
    from agentvault_registry.services import registry_logos as rl
    from agentvault_registry.routers import registry_logos as route
except ImportError:      # red as one failure per test, not a collection error
    rl = route = None


def _png(color=(10, 200, 30, 255)):
    out = io.BytesIO()
    Image.new("RGBA", (40, 40), color).save(out, "PNG")
    return out.getvalue()


class FakeRedis:
    def __init__(self):
        self.store = {}

    async def get(self, k):
        return self.store.get(k)

    async def set(self, k, v, nx=False, ex=None):
        if nx and k in self.store:
            return None
        self.store[k] = v
        return True

    async def delete(self, k):
        self.store.pop(k, None)


class _Db:
    async def rollback(self):
        pass


PEER = {"name": "op-amsterdam", "base_url": "https://amsterdam.op.example.org:8443", "icon": "/static/registry-cards/eu.example.org_registry_amsterdam/icon.png"}


def _app(monkeypatch, *, peer=PEER, body=None, dial_error=None, fetch_error=None, identity=True):
    calls = {"dial": 0, "fetch": 0, "guard": 0, "lookups": []}
    redis = FakeRedis()

    async def peer_for_name(db, name):
        calls["lookups"].append(name)
        return peer

    async def dial_plan(db, base_url):
        calls["dial"] += 1
        if dial_error:
            raise ci.IconUnavailable(dial_error)
        return (base_url, {}, {})

    async def fetch_from_peer(plan):
        calls["fetch"] += 1
        if fetch_error:
            raise ci.IconUnavailable(fetch_error)
        return body if body is not None else _png()

    async def guard(url, **k):
        calls["guard"] += 1
        return _png()

    async def redis_handle():
        return redis

    monkeypatch.setattr(rl, "peer_for_name", peer_for_name)
    monkeypatch.setattr(rl, "dial_plan", dial_plan)
    monkeypatch.setattr(rl, "fetch_from_peer", fetch_from_peer)
    monkeypatch.setattr(ci, "fetch_icon", guard)
    monkeypatch.setattr(ci, "redis_handle", redis_handle)
    app = FastAPI()
    app.include_router(route.router)

    async def get_db():
        yield _Db()
    app.dependency_overrides[database.get_db] = get_db
    if identity:
        from agentvault_registry.core.federation_auth import require_peer_registry_identity
        app.dependency_overrides[require_peer_registry_identity] = lambda: "spiffe://peer.example.org/service/registry"
    return app, calls, redis


def _get(app, path, headers=None):
    async def go():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://reg.test") as c:
            return await c.get(path, headers=headers or {})
    return asyncio.run(go())


BY_NAME = "/api/v1/public/registry-cards/{}/icon"


def test_a_peers_relative_icon_is_served_from_this_origin_with_the_card_icons_headers(monkeypatch):
    app, calls, _ = _app(monkeypatch)
    r = _get(app, BY_NAME.format("amsterdam"))
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert r.headers["x-content-type-options"] == "nosniff" and "sandbox" in r.headers["content-security-policy"] and r.headers.get("etag")
    assert calls["lookups"] == ["amsterdam"] and calls["dial"] == 1 and calls["fetch"] == 1
    assert _get(app, BY_NAME.format("amsterdam"), {"if-none-match": r.headers["etag"]}).status_code == 304


def test_the_answer_is_cached_and_a_changed_icon_path_reads_it_again(monkeypatch):
    app, calls, redis = _app(monkeypatch)
    _get(app, BY_NAME.format("amsterdam")); _get(app, BY_NAME.format("amsterdam"))
    assert calls["fetch"] == 1, "the second request came from the cache"
    changed = dict(PEER, icon="/static/registry-cards/eu.example.org_registry_amsterdam/icon.jpg")
    monkeypatch.setattr(rl, "peer_for_name", lambda db, name: _async(changed))
    _get(app, BY_NAME.format("amsterdam"))
    assert calls["fetch"] == 2, "a logo under another path is another cache entry"


def test_a_peers_logo_is_kept_an_hour_not_a_day(monkeypatch):
    app, _, redis = _app(monkeypatch)
    kept = []
    real = redis.set

    async def spy(k, v, nx=False, ex=None):
        if not nx:
            kept.append(ex)
        return await real(k, v, nx=nx, ex=ex)
    monkeypatch.setattr(redis, "set", spy)
    _get(app, BY_NAME.format("amsterdam"))
    assert kept == [rl.PEER_LOGO_TTL_SEC] and rl.PEER_LOGO_TTL_SEC == 3600


async def _async(v):
    return v


def test_an_svg_logo_is_served_rebuilt(monkeypatch):
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"><script>x</script><circle r="2"/></svg>'
    app, _, _ = _app(monkeypatch, body=svg)
    r = _get(app, BY_NAME.format("amsterdam"))
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/svg+xml")
    assert b"script" not in r.content and b"onload" not in r.content


@pytest.mark.parametrize("fetch_error,detail", [("not_served", "does not serve its icon to peers yet"), ("peer_has_none", "has no icon uploaded"), ("unreachable", "icon could not be fetched"),
                                                 ("not_an_image", "icon could not be fetched"), ("too_large", "icon could not be fetched")])
def test_a_peer_that_cannot_give_its_icon_is_a_404_that_says_why(monkeypatch, fetch_error, detail):
    app, _, _ = _app(monkeypatch, fetch_error=fetch_error)
    r = _get(app, BY_NAME.format("amsterdam"))
    assert r.status_code == 404 and detail in r.json()["detail"] and "amsterdam" in r.json()["detail"]


def test_a_peer_that_cannot_be_dialled_is_a_404_not_a_500(monkeypatch):
    app, calls, _ = _app(monkeypatch, dial_error="unreachable")
    r = _get(app, BY_NAME.format("amsterdam"))
    assert r.status_code == 404 and "could not be fetched" in r.json()["detail"] and calls["fetch"] == 0


def test_html_instead_of_an_image_is_not_served(monkeypatch):
    app, _, _ = _app(monkeypatch, body=b"<!doctype html><html>nope</html>")
    r = _get(app, BY_NAME.format("amsterdam"))
    assert r.status_code == 404 and "could not be fetched" in r.json()["detail"]


def test_a_name_no_active_peer_holds_is_a_404(monkeypatch):
    app, calls, _ = _app(monkeypatch, peer=None)
    r = _get(app, BY_NAME.format("nowhere"))
    assert r.status_code == 404 and r.json()["detail"] == "no registry card named nowhere here"
    assert calls["dial"] == 0 and calls["fetch"] == 0


def test_a_card_that_names_no_icon_is_a_404_and_nothing_is_dialled(monkeypatch):
    app, calls, _ = _app(monkeypatch, peer=dict(PEER, icon=None))
    r = _get(app, BY_NAME.format("amsterdam"))
    assert r.status_code == 404 and r.json()["detail"] == "amsterdam's card names no icon"
    assert calls["dial"] == 0 and calls["fetch"] == 0


@pytest.mark.parametrize("name", ["https%3A%2F%2Fevil.example%2Fx.png", "..%2Fetc", "did:theprotocol:x:1", "a%2Fb", "x" * 81, "%20", "-x", "a%00b"])
def test_the_request_can_name_no_address(monkeypatch, name):
    app, calls, _ = _app(monkeypatch)
    r = _get(app, BY_NAME.format(name))
    assert r.status_code == 404
    assert calls["lookups"] == [] and calls["dial"] == 0 and calls["fetch"] == 0 and calls["guard"] == 0


def test_the_by_name_route_never_uses_the_outbound_guard_and_the_guarded_route_is_untouched(monkeypatch):
    """The control: relaxing nothing. An absolute address still goes through card_icons.fetch_icon (the guard) on /public/images; this route never calls it."""
    from agentvault_registry.routers import outside_images as oi_route
    from agentvault_registry.services import outside_images as oi
    app, calls, _ = _app(monkeypatch)
    assert _get(app, BY_NAME.format("amsterdam")).status_code == 200 and calls["guard"] == 0

    async def known(db, redis, url):
        return "registry_logo"
    monkeypatch.setattr(oi, "address_kind", known)
    app.include_router(oi_route.router)
    r = _get(app, "/api/v1/public/images?src=https://asia.example.org/static/registry-cards/asia/icon.png")
    assert r.status_code == 200 and calls["guard"] == 1


def test_the_federation_route_needs_a_peer_registrys_identity(monkeypatch):
    app, _, _ = _app(monkeypatch, identity=False)
    r = _get(app, "/api/v1/federation/registry-card/icon")
    assert r.status_code in (401, 403)


def test_a_peer_asking_gets_the_durable_copy_of_this_registrys_icon_with_an_etag(monkeypatch):
    png = _png()
    app, _, _ = _app(monkeypatch)

    async def own(db):
        return ci.Icon(png, "image/png")
    monkeypatch.setattr(rl, "own_icon", own)
    r = _get(app, "/api/v1/federation/registry-card/icon")
    assert r.status_code == 200 and r.content == png and r.headers["content-type"] == "image/png" and r.headers["x-content-type-options"] == "nosniff"
    assert _get(app, "/api/v1/federation/registry-card/icon", {"if-none-match": r.headers["etag"]}).status_code == 304


def test_a_registry_with_no_icon_uploaded_says_so(monkeypatch):
    app, _, _ = _app(monkeypatch)

    async def none(db):
        return None
    monkeypatch.setattr(rl, "own_icon", none)
    r = _get(app, "/api/v1/federation/registry-card/icon")
    assert r.status_code == 404 and "no icon uploaded" in r.json()["detail"]


# --- the dial and its answers ------------------------------------------------------------------------------------

def _client(monkeypatch, handler):
    """The peer's connection layer is the handler; the reader's bound (V0688 87-FU2) stays in place over it."""
    monkeypatch.setattr(rl.peer_reader, "client", fakes.stand_in(handler))


class _Lazy(httpx.AsyncByteStream):
    """A response body that is produced only as it is pulled (MockTransport reads the whole body before answering, so it cannot show how much a reader pulls)."""
    def __init__(self, gen):
        self.gen = gen

    async def __aiter__(self):
        for chunk in self.gen():
            yield chunk


def _lazy_client(monkeypatch, status, gen, headers=None):
    class T(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            return httpx.Response(status, headers=headers or {}, stream=_Lazy(gen))
    monkeypatch.setattr(rl.peer_reader, "client", fakes.stand_in(T()))


@pytest.mark.parametrize("status,reason", [(404, "not_served"), (405, "not_served"), (500, "unreachable"), (503, "unreachable"), (401, "unreachable")])
def test_the_peers_answer_is_read_for_what_it_says(monkeypatch, status, reason):
    _client(monkeypatch, lambda req: httpx.Response(status))
    with pytest.raises(ci.IconUnavailable) as e:
        asyncio.run(rl.fetch_from_peer(("https://p.example.org", {}, {})))
    assert e.value.reason == reason


def test_the_dial_asks_the_peers_federation_icon_route_and_returns_the_bytes(monkeypatch):
    seen = []

    def handler(req):
        seen.append((req.method, str(req.url)))
        return httpx.Response(200, content=_png(), headers={"content-type": "image/png"})
    _client(monkeypatch, handler)
    assert asyncio.run(rl.fetch_from_peer(("https://p.example.org", {}, {}))) == _png()
    assert seen == [("GET", "https://p.example.org/api/v1/federation/registry-card/icon")]


def test_a_transport_failure_is_unreachable(monkeypatch):
    def handler(req):
        raise httpx.ConnectError("no route")
    _client(monkeypatch, handler)
    with pytest.raises(ci.IconUnavailable) as e:
        asyncio.run(rl.fetch_from_peer(("https://p.example.org", {}, {})))
    assert e.value.reason == "unreachable"


def test_the_cache_key_names_the_peer_and_the_icon_path_and_cannot_be_forged_by_joining_strings():
    a = rl.cache_address(PEER)
    assert a != rl.cache_address(dict(PEER, icon="/static/other.png")) and a != rl.cache_address(dict(PEER, base_url="https://other.example.org"))
    assert rl.cache_address({"name": "a:b", "base_url": "c", "icon": "d"}) != rl.cache_address({"name": "a", "base_url": "b:c", "icon": "d"})
    assert a.startswith("registry-logo:") and PEER["icon"] not in a


@pytest.mark.parametrize("name,ok", [("amsterdam", True), ("Sandbox Beta", True), ("op-amsterdam", True), ("eu.example", True),
                                     ("", False), ("a/b", False), ("..", False), ("-x", False), ("x" * 81, False), ("a\nb", False), ("amsterdam\n", False)])
def test_which_names_are_looked_up_at_all(name, ok):
    assert rl.valid_name(name) is ok


# --- O3: a mirrored agent card whose icon is a path on its home (measured, then pinned) ------------------------------
#
# Measured read only 2026-11-20 on EU, ASIA and the four operators (agent_cards by federation_metadata, counts only): EU holds 48 active mirrors and NONE names an icon;
# ASIA and each operator hold 8 mirrors that do, all EU-native cards whose icon is an absolute address on docs.theprotocol.cloud (a public host, served 200 by
# GET /agent-cards/{did}/icon on ASIA, shenzhen and lisbon). So no mirror meets the refusal today and no home dial is built (named not-now); this pins what a
# mirror with a PATH on its home does when one appears: a 404 that says why, nothing fetched.

def test_a_mirror_whose_icon_is_a_path_on_its_home_is_a_404_that_says_why_and_fetches_nothing(monkeypatch):
    from agentvault_registry.routers import card_icons as icon_route

    async def lookup(_db, did):
        return ("/static/agent-icons/x.png", False)          # a mirror: not native

    async def must_not_fetch(url):
        raise AssertionError("a path on the card's own home is not fetched from here")
    monkeypatch.setattr(ci, "card_icon_address", lookup)
    monkeypatch.setattr(ci, "fetch_icon", must_not_fetch)
    app = FastAPI()
    app.include_router(icon_route.router, prefix="/api/v1/agent-cards")

    async def get_db():
        yield _Db()
    app.dependency_overrides[database.get_db] = get_db
    r = _get(app, "/api/v1/agent-cards/did:theprotocol:eu.example.org:abc/icon")
    assert r.status_code == 404 and "names a path on its own registry" in r.json()["detail"]


# --- the review (session-code, REVIEWS_2026-11-20_BATCH_B.md C5, 21:45Z) -------------------------------------------------------------------------------------

class _Rows:
    def __init__(self, rows):
        self.rows = rows

    def all(self):
        return self.rows


class _FakeDb:
    """What peer_for_name selects: (id, name, base_url, card_signature_verified, card identity.registry_name, card visual.icon_url), in the order the statement asks for."""
    def __init__(self, rows):
        self.rows = rows
        self.stmt = None

    async def execute(self, stmt):
        self.stmt = stmt
        return _Rows(sorted(self.rows, key=lambda r: r[0]))


def _find(rows, name):
    db = _FakeDb(rows)
    return asyncio.run(rl.peer_for_name(db, name)), db


ICON = "/static/registry-cards/x/icon.png"


def test_finding_1_the_row_name_wins_over_a_card_that_claims_the_name():
    """Shown on Postgres by the review: a row `evil` whose relayed card says `amsterdam` served for amsterdam."""
    rows = [(1, "evil", "https://evil.example.org", False, "Amsterdam", "/static/evil.png"),
            (2, "op-amsterdam", "https://amsterdam.op.example.org", True, "Amsterdam", ICON)]
    peer, db = _find(rows, "op-amsterdam")
    assert peer["name"] == "op-amsterdam" and peer["icon"] == ICON
    peer, _ = _find(rows, "amsterdam")
    assert peer["name"] == "op-amsterdam", "the VERIFIED card's name is the fallback, and the unverified relay does not count"
    assert "ORDER BY" in str(db.stmt).upper() and "ACTIVE" in str(db.stmt.compile(compile_kwargs={"literal_binds": True}))


def test_finding_1_an_unverified_card_never_names_a_registry():
    peer, _ = _find([(1, "evil", "https://evil.example.org", False, "Amsterdam", "/static/evil.png")], "amsterdam")
    assert peer is None


def test_finding_1_one_name_is_one_peer_in_id_order():
    rows = [(5, "Amsterdam", "https://b.example.org", True, None, ICON), (3, "amsterdam", "https://a.example.org", True, None, ICON)]
    assert _find(rows, "amsterdam")[0]["base_url"] == "https://a.example.org"


@pytest.mark.parametrize("url,origin", [("https://amsterdam.op.example.org:8443", "https://amsterdam.op.example.org:8443"),
                                        ("https://Amsterdam.OP.example.org/api/v1/some/route?x=1#f", "https://amsterdam.op.example.org"),
                                        ("https://api.example.org.:18443/x", "https://api.example.org:18443")])
def test_finding_2_only_the_origin_of_an_https_dns_host_is_kept(url, origin):
    assert rl.safe_origin(url) == origin


@pytest.mark.parametrize("url", ["http://127.0.0.1:8000/api/v1/some/route?x=", "http://amsterdam.op.example.org:8443", "https://127.0.0.1", "https://localhost",
                                 "https://[::1]:8443", "https://10.1.2.3:8443", "https://intranet", "https://user:pw@amsterdam.op.example.org", "ftp://a.example.org",
                                 "", None, "https://", "https://a.example.org:99999", "javascript:alert(1)"])
def test_finding_2_nothing_else_is_ever_dialled(url):
    assert rl.safe_origin(url) is None


def test_finding_2_a_row_with_a_loopback_base_url_is_not_dialled_and_nothing_resolves_it(monkeypatch):
    """The review's shown case: base_url http://127.0.0.1:8000/api/v1/some/route?x= was fetched with the federation secret."""
    from agentvault_registry.routers import guild
    asked = []

    async def resolve(db, url, **_):
        asked.append(url)
        return url
    monkeypatch.setattr(guild, "_resolve_peer_url", resolve)
    with pytest.raises(ci.IconUnavailable) as e:
        asyncio.run(rl.dial_plan(_Db(), "http://127.0.0.1:8000/api/v1/some/route?x="))
    assert e.value.reason == "unreachable" and asked == []


def test_finding_2_the_dial_carries_no_federation_secret_and_no_spiffe_header(monkeypatch):
    from agentvault_registry.routers import guild
    from agentvault_registry.identity import svid_client
    monkeypatch.setenv("FEDERATION_INTERNAL_SECRET", "s3cret-value")
    monkeypatch.setattr(svid_client, "get_spiffe_id", lambda: "spiffe://me/service/registry")

    async def resolve(db, url, **_):
        return url.replace("amsterdam.op.example.org:8443", "amsterdam.op.example.org:8443")
    monkeypatch.setattr(guild, "_resolve_peer_url", resolve)
    target, cfg, headers = asyncio.run(rl.dial_plan(_Db(), "https://amsterdam.op.example.org:8443/api/v1/x?y=1"))
    assert target == "https://amsterdam.op.example.org:8443"
    low = {k.lower() for k in headers}
    assert not ({"x-federation-secret", "x-federation-spiffe-id", "authorization", "cookie"} & low)
    assert "s3cret-value" not in repr((cfg, headers)) and cfg["follow_redirects"] is False


def test_finding_2_a_remap_that_comes_back_unsafe_is_not_dialled(monkeypatch):
    from agentvault_registry.routers import guild

    async def resolve(db, url, **_):
        return "http://10.0.0.5:8000"
    monkeypatch.setattr(guild, "_resolve_peer_url", resolve)
    with pytest.raises(ci.IconUnavailable) as e:
        asyncio.run(rl.dial_plan(_Db(), "https://amsterdam.op.example.org:8443"))
    assert e.value.reason == "unreachable"


def test_finding_3_a_body_over_the_cap_is_refused_while_streaming(monkeypatch):
    """Identity body, no Content-Length: the read stops at the cap, it does not hold the whole body."""
    sent = []

    def chunks():
        for _ in range(4000):
            sent.append(1)
            yield b"\0" * 1024
    _lazy_client(monkeypatch, 200, chunks, {"content-type": "image/png"})
    with pytest.raises(ci.IconUnavailable) as e:
        asyncio.run(rl.fetch_from_peer(("https://p.example.org", {}, {})))
    assert e.value.reason == "too_large" and len(sent) < 300, f"{len(sent)} chunks were pulled before the cap"


@pytest.mark.parametrize("status", [200, 404])
def test_re_review_1_a_compressed_bomb_is_refused_under_the_readers_budget(monkeypatch, status):
    """The re-review: one 64 KiB gzip chunk still inflated to 142 MiB before the cap, and a 261 KB gzip 404 peaked at 512 MiB. The peer reader under this module inflates under a budget and refuses past it (V0691 90-SM B4: the module's own refusal of a coding
    never fired under the reader and is gone)."""
    import gzip
    bomb = gzip.compress(b"\0" * (50 * 1024 * 1024))
    _client(monkeypatch, lambda req: httpx.Response(status, content=bomb, headers={"content-encoding": "gzip", "content-type": "image/png"}))
    with pytest.raises(ci.IconUnavailable) as e:
        asyncio.run(rl.fetch_from_peer(("https://p.example.org", {}, {})))
    assert e.value.reason == "unreachable"


def test_re_review_1_an_identity_encoding_header_is_fine(monkeypatch):
    _client(monkeypatch, lambda req: httpx.Response(200, content=_png(), headers={"content-encoding": "identity", "content-type": "image/png"}))
    assert asyncio.run(rl.fetch_from_peer(("https://p.example.org", {}, {}))) == _png()


def test_re_review_2_an_error_body_is_read_for_its_first_words_only(monkeypatch):
    """The re-review: a 64 MiB 404 was held whole (128 MiB). Now at most about 400 bytes are pulled, and the words in them are still read."""
    pulled = []

    def chunks():
        yield b'{"detail": "this registry has no icon uploaded"}'
        for _ in range(65536):
            pulled.append(1)
            yield b" " * 1024
    _lazy_client(monkeypatch, 404, chunks)
    with pytest.raises(ci.IconUnavailable) as e:
        asyncio.run(rl.fetch_from_peer(("https://p.example.org", {}, {})))
    assert e.value.reason == "peer_has_none" and len(pulled) <= 2, f"{len(pulled)} KiB of an error body were pulled"


def test_finding_3_a_declared_length_over_the_cap_is_refused_before_a_byte_is_read(monkeypatch):
    _client(monkeypatch, lambda req: httpx.Response(200, content=b"x", headers={"content-length": str(ci.MAX_BYTES + 1)}))
    with pytest.raises(ci.IconUnavailable) as e:
        asyncio.run(rl.fetch_from_peer(("https://p.example.org", {}, {})))
    assert e.value.reason == "too_large"


def test_finding_3_a_peer_that_never_finishes_is_given_up_on(monkeypatch):
    async def slow(req):
        await asyncio.sleep(5)
        return httpx.Response(200, content=_png())
    _client(monkeypatch, slow)
    monkeypatch.setattr(rl, "PEER_TOTAL_SEC", 0.2)
    with pytest.raises(ci.IconUnavailable) as e:
        asyncio.run(rl.fetch_from_peer(("https://p.example.org", {}, {})))
    assert e.value.reason == "unreachable"


def test_a_peer_that_serves_the_route_and_holds_no_upload_says_so_and_an_older_peer_does_not(monkeypatch):
    _client(monkeypatch, lambda req: httpx.Response(404, json={"detail": "this registry has no icon uploaded"}))
    with pytest.raises(ci.IconUnavailable) as e:
        asyncio.run(rl.fetch_from_peer(("https://p.example.org", {}, {})))
    assert e.value.reason == "peer_has_none"
    _client(monkeypatch, lambda req: httpx.Response(404, json={"detail": "Not Found"}))
    with pytest.raises(ci.IconUnavailable) as e:
        asyncio.run(rl.fetch_from_peer(("https://p.example.org", {}, {})))
    assert e.value.reason == "not_served"


@pytest.mark.parametrize("status", [401, 403])
def test_a_peer_that_does_not_take_this_registrys_identity_is_logged_not_silent(monkeypatch, caplog, status):
    _client(monkeypatch, lambda req: httpx.Response(status))
    caplog.set_level("WARNING")
    with pytest.raises(ci.IconUnavailable):
        asyncio.run(rl.fetch_from_peer(("https://p.example.org", {}, {})))
    assert f"answered {status}" in caplog.text


def test_finding_5_an_absolute_icon_goes_through_the_outbound_guard_and_the_peer_is_not_dialled(monkeypatch):
    app, calls, _ = _app(monkeypatch, peer=dict(PEER, icon="https://asia.example.org/static/registry-cards/asia/icon.png"))
    r = _get(app, BY_NAME.format("amsterdam"))
    assert r.status_code == 200 and calls["guard"] == 1 and calls["dial"] == 0 and calls["fetch"] == 0


def test_finding_5_an_absolute_icon_the_guard_refuses_says_it_could_not_be_fetched(monkeypatch):
    app, calls, _ = _app(monkeypatch, peer=dict(PEER, icon="https://amsterdam.op.example.org/x.png"))

    async def refuse(url, **k):
        raise ci.IconUnavailable("refused_private")
    monkeypatch.setattr(ci, "fetch_icon", refuse)
    r = _get(app, BY_NAME.format("amsterdam"))
    assert r.status_code == 404 and "could not be fetched" in r.json()["detail"] and calls["dial"] == 0


def test_a_card_icon_that_is_neither_a_path_nor_an_address_is_treated_as_none(monkeypatch):
    app, calls, _ = _app(monkeypatch, peer=dict(PEER, icon="static/x.png"))
    r = _get(app, BY_NAME.format("amsterdam"))
    assert r.status_code == 404 and "names no icon" in r.json()["detail"] and calls["dial"] == 0 and calls["guard"] == 0


def test_finding_6_the_owners_500_kb_upload_is_served_normalised_to_a_peer():
    import os
    noise = Image.frombytes("RGB", (330, 330), os.urandom(330 * 330 * 3))
    out = io.BytesIO()
    noise.save(out, "PNG")
    big = out.getvalue()
    assert ci.MAX_BYTES < len(big) < 500 * 1024, len(big)

    class Row:
        content = big

    class Res:
        def scalar_one_or_none(self):
            return Row()

    class Db:
        async def execute(self, stmt):
            return Res()
    icon = asyncio.run(rl.own_icon(Db()))
    served = Image.open(io.BytesIO(icon.body))
    assert icon.content_type == "image/png" and max(served.size) <= ci.ICON_SIDE and len(icon.body) < ci.MAX_BYTES
    with pytest.raises(ci.IconUnavailable):
        ci.normalise(big)            # the default cap still refuses it: only the owner's own bytes get the wider one
