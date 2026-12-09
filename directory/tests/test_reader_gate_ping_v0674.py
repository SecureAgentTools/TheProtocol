"""V0674 74-X4 (design 3, section 3.4): the reader gate's door for the registries' signed ping. A registry the index reads is not necessarily
one of its readers, so /ping takes any client certificate the terminator verified (the proxy's marker, SUCCESS, exactly one SPIFFE ID), for a
POST only; a GET there, and every other path, keeps the readers' rule. The ping's own signature is the route's (test_card_ping_v0674.py).
Needs no registry package: CI's reader-gate job runs it.
"""
from __future__ import annotations

import asyncio

import pytest

from directory import reader_gate as g

from test_reader_gate import SECRET, _cert  # noqa: E402  (pytest puts this directory on the path)

REGISTRY = "spiffe://sandbox-b.example.org/registry/sandbox-beta"          # verified by the terminator, NOT a reader


def _scope(path, method, headers):
    return {"type": "http", "path": path, "method": method,
            "headers": [(k.encode(), v.encode()) for k, v in headers.items()]}


def _through(path, method, headers, readers=frozenset({"spiffe://x/service/reader"})):
    seen = {}

    async def app(scope, receive, send):
        seen["reached"] = True
    sent = []

    async def send(m):
        sent.append(m)
    asyncio.run(g.ReaderGate(app, secret=SECRET, readers=readers)(_scope(path, method, headers), None, send))
    return bool(seen.get("reached")), (sent[0]["status"] if sent else None)


def test_the_ping_door_admits_a_verified_registry_that_is_not_a_reader_for_a_post_only():
    ok = {g.MARKER_HEADER: SECRET, g.VERIFY_HEADER: "SUCCESS", g.CERT_HEADER: _cert(uris=[REGISTRY])}
    assert _through("/ping", "POST", ok) == (True, None)
    assert _through("/ping", "GET", ok) == (False, 403)                    # anything but the POST is the readers' door
    assert _through("/graphql", "POST", ok) == (False, 403)                 # and every other path still is


@pytest.mark.parametrize("change", [{g.MARKER_HEADER: "wrong"}, {g.VERIFY_HEADER: "FAILED:x"}, {g.CERT_HEADER: None}])
def test_the_ping_door_still_needs_the_terminator_and_a_verified_certificate(change):
    h = {g.MARKER_HEADER: SECRET, g.VERIFY_HEADER: "SUCCESS", g.CERT_HEADER: _cert(uris=[REGISTRY])}
    h.update(change)
    assert _through("/ping", "POST", {k: v for k, v in h.items() if v is not None}) == (False, 403)


def test_the_ping_door_refuses_a_websocket_a_repeated_header_and_two_spiffe_ids():
    ok = {g.MARKER_HEADER: SECRET, g.VERIFY_HEADER: "SUCCESS", g.CERT_HEADER: _cert(uris=[REGISTRY])}
    sent, reached = [], []

    async def app(scope, receive, send):
        reached.append(scope["type"])

    async def send(m):
        sent.append(m)
    ws = dict(_scope("/ping", "POST", ok), type="websocket")
    asyncio.run(g.ReaderGate(app, secret=SECRET, readers=frozenset({"spiffe://x/service/reader"}))(ws, None, send))
    assert reached == [] and sent == [{"type": "websocket.close", "code": 1008}]
    twice = _scope("/ping", "POST", ok)
    twice["headers"].append((g.VERIFY_HEADER.encode(), b"SUCCESS"))
    sent.clear()
    asyncio.run(g.ReaderGate(app, secret=SECRET, readers=frozenset({"spiffe://x/service/reader"}))(twice, None, send))
    assert reached == [] and sent[0]["status"] == 403
    two = dict(ok, **{g.CERT_HEADER: _cert(uris=[REGISTRY, "spiffe://sandbox-b.example.org/other"])})
    assert _through("/ping", "POST", two) == (False, 403)
