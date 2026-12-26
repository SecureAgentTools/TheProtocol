"""V0688 87-FU2: the lane that admitted an invitation's bundle host is recorded at intake and is the only thing the approve and
both finalize legs dial by.

Before: the approve asked the name's address at the moment of the click (a name that was public at intake and private at the click
was dialled unguarded as named), and the finalize callback and the outbound create went through the outbound guard under every
invitation, which refuses a sandbox peer whose public name resolves to a private address inside the container.

  admin      a federation administrator sent it: internal addresses allowed, dialled as named (the answer bounded)
  same_host  the sandbox's same-host lane: private ranges only (RFC1918/ULA), through the outbound guard, never loopback
  outside    everyone else, and a row with no lane recorded: public addresses only, through the outbound guard

DNS is faked (CI runs with no network); `seen` is what reached the connection layer, so a refused hop leaves it empty.
"""
from __future__ import annotations

import datetime
import socket
import types

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agentvault_registry import security
from agentvault_registry.database import get_db
from agentvault_registry.middleware.rate_limiter import shared_limiter
from agentvault_registry.routers import frame_invitations as fi
from agentvault_registry.services import frame_trust_manager as ftm
from tests import _peer_reader_fakes as fakes

NOW = datetime.datetime(2026, 12, 24, 16, 0, tzinfo=datetime.timezone.utc)
NAME = "sbx-a.example.example.org"
BUNDLE = f"https://{NAME}:8444/"
PRIVATE = "172.18.0.1"
PUBLIC = "1.1.1.1"
LOOPBACK = "127.0.0.1"
PRIVATE_CALLER = {"X-Forwarded-For": "172.18.0.5"}
BODY = '{"keys": [{"kty": "EC", "use": "x509-svid"}]}'
ENVS = ("REGISTRY_ENVIRONMENT", "FRAME_POSTURE", "FRAME_INVITATIONS_SAME_HOST_PEERS", "FRAME_INVITATIONS_PEER_CA_FILE")


@pytest.fixture
def dns(monkeypatch):
    """The name table. A test sets what the name answers at each moment (public at intake, private at the click)."""
    for k in ENVS:
        monkeypatch.delenv(k, raising=False)
    table = {NAME: [PUBLIC]}

    def getaddrinfo(host, port, *a, **k):
        if host not in table:
            raise socket.gaierror(socket.EAI_NONAME, "no such host")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (x, port)) for x in table[host]]
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)

    async def no_second_lookup(host, port):      # nothing here may ask a name's address to decide a lane
        raise AssertionError(f"a lookup of {host} to decide the lane")
    monkeypatch.setattr(ftm, "_resolve", no_second_lookup)
    return table


def _bundle_wire(monkeypatch, handler=None):
    seen = []

    def wrapped(request):
        seen.append(str(request.url))
        return handler(request) if handler else httpx.Response(200, text=BODY)
    monkeypatch.setattr(ftm, "_bundle_client", lambda timeout: httpx.AsyncClient(
        transport=httpx.MockTransport(wrapped), timeout=timeout, follow_redirects=False))
    return seen


def _honored(monkeypatch):
    monkeypatch.setenv("FRAME_POSTURE", "sandbox")
    monkeypatch.setenv("FRAME_INVITATIONS_SAME_HOST_PEERS", "true")


# --- the lane is written at intake ---------------------------------------------------------------------------------------

class _Session:
    def __init__(self):
        self.added = []

    async def execute(self, *a, **k):
        return types.SimpleNamespace(scalar_one_or_none=lambda: None, scalars=lambda: types.SimpleNamespace(all=lambda: []))

    def add(self, obj):
        self.added.append(obj)

    async def commit(self):
        return None

    async def flush(self):
        return None

    async def refresh(self, obj):
        if getattr(obj, "created_at", None) is None:
            obj.created_at = NOW


def _route(monkeypatch, caller=None):
    monkeypatch.setattr(shared_limiter, "enabled", False)
    session = _Session()
    app = FastAPI()
    app.state.limiter = shared_limiter
    app.include_router(fi.router)
    app.dependency_overrides[get_db] = lambda: session
    app.dependency_overrides[security.get_current_developer_optional] = lambda: caller

    async def _no_event(*a, **kw):
        return None
    monkeypatch.setattr(fi, "_emit_event", _no_event)
    monkeypatch.setattr(fi, "_admin_notification_email", lambda: None)
    return TestClient(app, raise_server_exceptions=False), session


def _invite(bundle=BUNDLE):
    return {"trust_domain": NAME, "bundle_endpoint_url": bundle, "federation_endpoint_url": f"https://{NAME}:8443/",
            "name": "sandbox a", "contact_email": "nobody@example.example.org", "initiator_nonce": "ab" * 16}


def _admin(monkeypatch):
    monkeypatch.setattr(security, "api_key_grants_admin", lambda: True)
    monkeypatch.setattr(security, "admin_second_factor_ok", lambda dev: True)
    return types.SimpleNamespace(id=1, is_admin=True, admin_federation=True, must_change_password=False)


def test_an_anonymous_invitation_from_outside_is_recorded_as_an_outside_one(monkeypatch, dns):
    _bundle_wire(monkeypatch)
    http, session = _route(monkeypatch)
    r = http.post("/api/v1/federation/frame-invitations", json=_invite())
    assert r.status_code == 201, r.text[:300]
    assert [row.bundle_lane for row in session.added] == ["outside"]


def test_an_anonymous_invitation_from_the_private_network_under_the_same_host_lane_is_recorded_as_same_host(monkeypatch, dns):
    dns[NAME] = [PRIVATE]
    _honored(monkeypatch)
    _bundle_wire(monkeypatch)
    http, session = _route(monkeypatch)
    r = http.post("/api/v1/federation/frame-invitations", json=_invite(), headers=PRIVATE_CALLER)
    assert r.status_code == 201, r.text[:300]
    assert [row.bundle_lane for row in session.added] == ["same_host"]


def test_a_federation_administrators_invitation_is_recorded_as_an_admin_one_also_on_a_public_host(monkeypatch, dns):
    _bundle_wire(monkeypatch)
    http, session = _route(monkeypatch, _admin(monkeypatch))
    dns[NAME] = [LOOPBACK]
    assert http.post("/api/v1/federation/frame-invitations", json=_invite()).status_code == 201
    dns[NAME] = [PUBLIC]
    assert http.post("/api/v1/federation/frame-invitations", json=_invite()).status_code == 201
    assert [row.bundle_lane for row in session.added] == ["admin", "admin"]


def test_the_lane_is_not_taken_from_a_public_host_that_only_names_a_private_one(monkeypatch, dns):
    """A caller off the private network gets no same-host lane even with the opt-in on, and its private name is refused."""
    dns[NAME] = [PRIVATE]
    _honored(monkeypatch)
    seen = _bundle_wire(monkeypatch)
    http, session = _route(monkeypatch)
    r = http.post("/api/v1/federation/frame-invitations", json=_invite(), headers={"X-Forwarded-For": "203.0.113.9"})
    assert r.status_code == 422 and session.added == [] and seen == []


@pytest.mark.parametrize("recorded, lane", [("admin", "admin"), ("same_host", "same_host"), ("outside", "outside"),
                                            (None, "outside"), ("", "outside"), ("Admin", "outside"), ("everything", "outside")])
def test_a_row_with_no_lane_or_an_unknown_one_counts_as_outside(recorded, lane):
    assert ftm.normalize_lane(recorded) == lane


# --- the approve's bundle read dials by the lane -------------------------------------------------------------------------

def _fetch(lane, url=BUNDLE):
    mgr = ftm.FrameTrustManager.__new__(ftm.FrameTrustManager)
    import asyncio
    return asyncio.run(mgr.fetch_remote_bundle(url, "td.example.org", lane=lane))


def test_a_same_host_invitation_reads_its_private_bundle_through_the_guard_at_a_checked_address(monkeypatch, dns):
    dns[NAME] = [PRIVATE]
    seen = _bundle_wire(monkeypatch)
    body, _ct, err = _fetch("same_host")
    assert err is None and body == BODY
    assert seen and all(u.startswith(f"https://{PRIVATE}:8444/") for u in seen)      # the checked address, not a second lookup


def test_an_admin_invitation_reads_an_internal_and_a_loopback_bundle_as_named(monkeypatch, dns):
    seen = _bundle_wire(monkeypatch)
    for addr in (PRIVATE, LOOPBACK):
        seen.clear()
        dns[NAME] = [addr]
        body, _ct, err = _fetch("admin")
        assert err is None and body == BODY and seen and all(NAME in u for u in seen)


@pytest.mark.parametrize("lane", ["same_host", "outside", None])
def test_a_loopback_bundle_is_refused_on_every_lane_but_the_admin_one_and_nothing_is_reached(monkeypatch, dns, lane):
    dns[NAME] = [LOOPBACK]
    seen = _bundle_wire(monkeypatch)
    body, _ct, err = _fetch(lane)
    assert body is None and "internal address" in err and seen == []


@pytest.mark.parametrize("lane", ["outside", None, "unheard-of"])
def test_an_outside_invitation_never_reaches_a_private_bundle(monkeypatch, dns, lane):
    dns[NAME] = [PRIVATE]
    seen = _bundle_wire(monkeypatch)
    body, _ct, err = _fetch(lane)
    assert body is None and "internal address" in err and seen == []


def test_an_outside_invitation_whose_name_turned_private_after_the_intake_reaches_nothing(monkeypatch, dns):
    """Public when the invitation came in, private at the click: the lane says public only, nothing asks the name again to
    decide it, and the guard refuses the private answer at the dial (before: the click's own lookup read private, took the name
    for an internal original an administrator had named, and dialled it unguarded as named)."""
    seen = _bundle_wire(monkeypatch)
    http, session = _route(monkeypatch)
    assert http.post("/api/v1/federation/frame-invitations", json=_invite()).status_code == 201
    assert session.added[0].bundle_lane == "outside" and seen            # the intake's probe reached the public name
    seen.clear()
    dns[NAME] = [PRIVATE]
    body, _ct, err = _fetch(session.added[0].bundle_lane)
    assert body is None and "internal address" in err and seen == []


def test_a_redirect_from_a_same_host_bundle_to_loopback_is_refused_at_the_hop(monkeypatch, dns):
    dns.update({NAME: [PRIVATE], "loop.example.example.org": [LOOPBACK]})
    seen = _bundle_wire(monkeypatch, lambda request: httpx.Response(302, headers={"location": "https://loop.example.example.org/"}))
    body, _ct, err = _fetch("same_host")
    assert body is None and "internal address" in err
    assert not any("loop.example.example.org" in u or LOOPBACK in u for u in seen)


def _hosts_asked(monkeypatch, answer):
    """(what reached the connection layer, the names asked for): a checked hop is dialled at the address with the name in Host."""
    hosts = []

    def handler(request):
        host = (request.headers.get("host") or request.url.host).rsplit(":", 1)[0]
        hosts.append(host)
        return answer(host, request)
    return _bundle_wire(monkeypatch, handler), hosts


@pytest.mark.parametrize("lane", ["admin", "same_host", "outside"])
@pytest.mark.parametrize("target", ["loop.example.example.org", "inside.example.example.org"])
def test_a_redirect_hop_is_public_only_on_every_lane_the_administrators_included(monkeypatch, dns, lane, target):
    """Whoever chose the first address did not choose where the remote sends the caller next: after the first answer a hop is
    judged as an outside address (public only, pinned), never by the lane of the first address."""
    first = {"admin": LOOPBACK, "same_host": PRIVATE, "outside": PUBLIC}[lane]
    dns.update({NAME: [first], "loop.example.example.org": [LOOPBACK], "inside.example.example.org": [PRIVATE]})
    seen, hosts = _hosts_asked(monkeypatch, lambda host, request: httpx.Response(
        302, headers={"location": f"https://{target}/bundle"}) if host == NAME else httpx.Response(200, text=BODY))
    body, _ct, err = _fetch(lane)
    assert body is None and "internal address" in err
    assert set(hosts) == {NAME}      # the first address is asked once per candidate path; the hop's address is refused before anything is sent


@pytest.mark.parametrize("lane", ["admin", "same_host", "outside"])
def test_one_redirect_to_a_public_address_is_followed_and_a_second_is_not(monkeypatch, dns, lane):
    first = {"admin": PRIVATE, "same_host": PRIVATE, "outside": PUBLIC}[lane]
    dns.update({NAME: [first], "other.example.example.org": [PUBLIC], "third.example.example.org": [PUBLIC]})

    def answer(host, request):
        if host == NAME:
            return httpx.Response(302, headers={"location": "https://other.example.example.org/bundle"})
        return httpx.Response(200, text=BODY)
    seen, hosts = _hosts_asked(monkeypatch, answer)
    body, _ct, err = _fetch(lane)
    assert err is None and body and hosts == [NAME, "other.example.example.org"]
    assert any(u.startswith(f"https://{PUBLIC}") for u in seen)                    # the hop was dialled at its checked address

    def twice(host, request):
        nxt = {NAME: "other", "other.example.example.org": "third"}.get(host)
        return httpx.Response(302, headers={"location": f"https://{nxt}.example.example.org/bundle"}) if nxt else httpx.Response(200, text=BODY)
    seen, hosts = _hosts_asked(monkeypatch, twice)
    body, _ct, err = _fetch(lane)
    assert body is None and "redirect" in err and "third.example.example.org" not in hosts


# --- both finalize legs dial by the lane ---------------------------------------------------------------------------------

LEGS = [("mtls", f"https://{NAME}:8443/finalize", {}), ("public", f"https://{NAME}:8444/finalize", {})]


def _inv(lane):
    inv = types.SimpleNamespace(id="inv-1", initiator_nonce="n" * 32, initiator_federation_endpoint_url=f"https://{NAME}:8443")
    if lane != "unset":
        inv.bundle_lane = lane
    return inv


def _finalize(monkeypatch, lane, *, refuse_first=False):
    """(result, what reached the connection layer, how the reader was asked)."""
    seen, made = [], []

    def handler(request):
        seen.append((str(request.url), request.headers.get("host")))
        return httpx.Response(500, text="no") if (refuse_first and len(seen) == 1) else httpx.Response(200, json={"status": "completed"})
    monkeypatch.setattr(fi.peer_reader, "client", fakes.stand_in(handler, made))
    monkeypatch.setattr(fi, "_finalize_targets", lambda *a, **k: list(LEGS))
    import asyncio
    result = asyncio.run(fi._post_bilateral_finalize(_inv(lane), "PEM", None))
    return result, seen, made


def test_a_same_host_invitation_completes_on_the_mtls_leg_at_a_checked_private_address(monkeypatch, dns):
    dns[NAME] = [PRIVATE]
    (ok, err, data), seen, made = _finalize(monkeypatch, "same_host")
    assert (ok, err, data) == (True, "", {"status": "completed"})
    assert seen == [(f"https://{PRIVATE}:8443/finalize", f"{NAME}:8443")]
    assert [(m["site"], m["mode"]) for m in made] == [("frame_finalize_callback", "guarded")]


def test_a_same_host_invitation_tries_the_public_leg_at_a_checked_private_address_too(monkeypatch, dns):
    dns[NAME] = [PRIVATE]
    (ok, err, data), seen, _made = _finalize(monkeypatch, "same_host", refuse_first=True)
    assert ok is True and [u for u, _h in seen] == [f"https://{PRIVATE}:8443/finalize", f"https://{PRIVATE}:8444/finalize"]


@pytest.mark.parametrize("lane", ["outside", "unset", None, "same_host"])
def test_a_loopback_finalize_address_is_never_reached_on_a_guarded_lane(monkeypatch, dns, lane):
    dns[NAME] = [LOOPBACK]
    (ok, err, data), seen, _made = _finalize(monkeypatch, lane)
    assert ok is False and data is None and err.startswith("public leg error:") and seen == []


@pytest.mark.parametrize("lane", ["outside", "unset", None])
def test_an_outside_invitation_never_reaches_a_private_finalize_address_on_either_leg(monkeypatch, dns, lane):
    dns[NAME] = [PRIVATE]
    (ok, err, data), seen, _made = _finalize(monkeypatch, lane)
    assert ok is False and data is None and seen == [] and err.startswith("public leg error:")


def test_an_outside_invitation_whose_name_turned_private_after_the_intake_reaches_neither_finalize_leg(monkeypatch, dns):
    (ok, _e, _d), seen, _m = _finalize(monkeypatch, "outside")                 # public now: the guard lets it through
    assert ok is True and seen
    dns[NAME] = [PRIVATE]                                                       # private at the click
    (ok, err, data), seen, _m = _finalize(monkeypatch, "outside")
    assert ok is False and data is None and seen == []


@pytest.mark.parametrize("addr", [PRIVATE, LOOPBACK])
def test_an_admin_invitation_dials_an_internal_finalize_address_as_named(monkeypatch, dns, addr):
    dns[NAME] = [addr]
    (ok, err, data), seen, made = _finalize(monkeypatch, "admin")
    assert (ok, err, data) == (True, "", {"status": "completed"})
    assert seen == [(f"https://{NAME}:8443/finalize", f"{NAME}:8443")]       # as named: the guard pins nothing here
    assert [(m["site"], m["mode"]) for m in made] == [("frame_finalize_callback_admin", "operator")]


def test_the_reader_still_bounds_the_answer_on_the_admin_lane(monkeypatch, dns):
    dns[NAME] = [LOOPBACK]
    big = "x" * 300_000
    monkeypatch.setattr(fi.peer_reader, "client", fakes.stand_in(lambda request: httpx.Response(200, text=big)))
    monkeypatch.setattr(fi, "_finalize_targets", lambda *a, **k: [LEGS[1]])
    import asyncio
    ok, err, data = asyncio.run(fi._post_bilateral_finalize(_inv("admin"), "PEM", None))
    assert ok is False and data is None and "public leg error:" in err and big[:50] not in err
