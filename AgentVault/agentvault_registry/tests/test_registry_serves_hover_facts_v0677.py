"""V0677 77-KH: the registry serves what the hover card and the regulator plate need.

1. Each topology row carries the registry's display name, unit and regulated-by, read from its OWN card when the card's
   signature verified (services/topology_facts.py); an unverified or missing card yields no facts, never a guess.
2. GET /api/v1/public/frame-documents reads a known frame's licence, withdrawal list or issued-licences list server-side
   (routers/frame_documents.py), so the console's plate never depends on another host's CORS. It is no open proxy: it takes
   no URL, only a trust domain of a verified frame with an https address and one of three fixed documents; one GET, no
   redirects, a size cap; the copy keeps its source and time; a document it could not read says why.
"""
from __future__ import annotations

import ast
import base64
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentvault_registry.routers import frame_documents as fd
from agentvault_registry.services import topology_facts as tf

NOW = datetime(2026, 11, 25, 12, 0, tzinfo=timezone.utc)


def _b64(o) -> str:
    return base64.urlsafe_b64encode(json.dumps(o).encode()).rstrip(b"=").decode()


def cert(**over) -> str:
    p = {"kind": "tp.regulatory.certificate.v1", "subject": {"trust_domain": "asia.theprotocol.cloud"},
         "regulator": {"trust_domain": "sandbox-r.theprotocol.cloud", "licence_hash": "a" * 64, "binding_sha256": "b" * 64},
         "permitted_actions": ["registry.operation"], "jurisdiction": "DE", "domain": "financial",
         "issued_at": "2026-11-20T00:00:00Z", "expires_at": "2027-02-20T00:00:00Z", "demonstration": True}
    p.update(over)
    return f"{_b64({'alg': 'EdDSA', 'typ': 'tp-regulatory-certificate+jws'})}.{_b64(p)}.{_b64('sig')}"


def card(**over) -> dict:
    c = {"identity": {"registry_name": "asia-registry", "display_name": "ASIA", "trust_domain": "asia.theprotocol.cloud",
                      "public_url": "https://asia.theprotocol.cloud", "tier": "sovereign-mainframe"},
         "fees": {"settlement_currency": "acu"},
         "compliance": {"regulatory_certificates": [cert()]}}
    c.update(over)
    return c


REGS = {"sandbox-r.theprotocol.cloud": {"name": "Sandbox Regulator", "passing": True}}


# ------------------------------------------------------------------------------------------------ the topology row facts
def test_a_verified_card_names_its_registry_its_unit_and_who_regulates_it():
    f = tf.card_facts(card(), name="asia-registry", base_url="https://asia.theprotocol.cloud:30673", verified=True, regulators=REGS, now=NOW)
    assert f["display_name"] == "ASIA"
    assert f["unit"] == "ACU"
    assert f["regulated_by"] == [{
        "regulator_trust_domain": "sandbox-r.theprotocol.cloud", "regulator": "Sandbox Regulator", "jurisdiction": "DE",
        "domain": "financial", "expires_at": "2027-02-20T00:00:00+00:00", "demonstration": True,
        "regulator_licence_passing": True, "stated": True}]


def test_an_unverified_or_missing_card_yields_no_facts_at_all():
    none = {"display_name": None, "unit": None, "regulated_by": None, "software_version": None}
    assert tf.card_facts(card(), name="asia-registry", verified=False, regulators=REGS, now=NOW) == none
    assert tf.card_facts(None, name="asia-registry", verified=True, now=NOW) == none
    assert tf.card_facts("not a card", name="x", verified=True, now=NOW) == none


def test_an_ended_unreadable_or_foreign_certificate_is_left_out_and_an_unknown_regulator_is_named_by_its_trust_domain():
    c = card(compliance={"regulatory_certificates": [
        cert(expires_at="2026-11-01T00:00:00Z"), "not.a.jws", cert(kind="something.else"), 42,
        cert(regulator={"trust_domain": "elsewhere.example"})]})
    got = tf.card_facts(c, name="asia-registry", verified=True, regulators=REGS, now=NOW)["regulated_by"]
    assert [(g["regulator"], g["regulator_licence_passing"]) for g in got] == [("elsewhere.example", None)]
    assert tf.card_facts(card(compliance=None), name="a", verified=True, now=NOW)["regulated_by"] == []


def test_the_regulator_index_takes_a_verified_cards_name_and_this_registrys_licence_verdict():
    rows = [
        SimpleNamespace(name="sandbox-r", trust_domain=None, licence_state="licensed", card_signature_verified=True,
                        cached_registry_card={"identity": {"trust_domain": "Sandbox-R.theprotocol.cloud", "display_name": "Sandbox Regulator"}}),
        SimpleNamespace(name="op-under-r", trust_domain="sandbox-r.theprotocol.cloud", licence_state=None, card_signature_verified=False,
                        cached_registry_card=None),
        SimpleNamespace(name="forged", trust_domain="forged.example", licence_state="revoked", card_signature_verified=False,
                        cached_registry_card={"identity": {"trust_domain": "forged.example", "display_name": "Official Authority"}}),
    ]
    idx = tf.regulator_index(rows)
    assert idx["sandbox-r.theprotocol.cloud"] == {"name": "Sandbox Regulator", "passing": True}
    assert idx["forged.example"] == {"name": "forged", "passing": False}      # an unverified card's name is not taken


def test_every_topology_row_carries_the_three_facts():
    """main.py's tier rows (`_peer_base`) spread services/topology_facts.card_facts, fed the regulator index of the peer rows."""
    src = (Path(__file__).resolve().parents[1] / "src" / "agentvault_registry" / "main.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "_peer_base")
    calls = [n for n in ast.walk(fn) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "_topology_card_facts"]
    assert len(calls) == 1 and {k.arg for k in calls[0].keywords} >= {"name", "base_url", "verified", "regulators"}
    assert "_reg_index.update(_topology_regulator_index(peer_rows))" in src


# ------------------------------------------------------------------------------------------------ the documents route
MANIFEST = {
    "self": {"key": "eu-registry", "trust_domain": "eu.theprotocol.cloud", "public_url": "https://eu.theprotocol.cloud", "role": "frame"},
    "peers": [
        {"key": "sandbox-r", "trust_domain": "sandbox-r.theprotocol.cloud", "public_url": "https://sandbox-r.theprotocol.cloud", "role": "frame", "verified": True},
        {"key": "unverified", "trust_domain": "unverified.example", "public_url": "https://unverified.example", "role": "frame", "verified": False},
        {"key": "plain", "trust_domain": "plain.example", "public_url": "http://plain.example", "role": "frame", "verified": True},
        {"key": "op", "trust_domain": "sandbox-r.theprotocol.cloud", "public_url": "https://op.sandbox-r.example", "role": "operator", "verified": True},
    ],
}


@pytest.fixture
def route(monkeypatch):
    fd._cache.clear()
    calls = []

    async def manifest_now():
        return MANIFEST

    async def fetch(url):
        calls.append(url)
        return fetch.answer

    fetch.answer = {"status": 200, "body": {"licence": "x"}, "error": None}
    monkeypatch.setattr("agentvault_registry.core.federation_view.manifest_now", manifest_now)
    monkeypatch.setattr(fd, "fetch_document", fetch)
    return SimpleNamespace(calls=calls, fetch=fetch)


async def test_a_verified_frames_document_is_read_server_side_with_its_source_and_time_and_kept_briefly(route):
    a = await fd.frame_documents(trust_domain="SANDBOX-R.theprotocol.cloud", doc="licence")
    assert route.calls == ["https://sandbox-r.theprotocol.cloud/.well-known/federation-licence.json"]   # the frame, not its operator
    assert a["source"] == route.calls[0] and a["body"] == {"licence": "x"} and a["error"] is None and a["cached"] is False
    assert datetime.fromisoformat(a["fetched_at"]).tzinfo is not None
    b = await fd.frame_documents(trust_domain="sandbox-r.theprotocol.cloud", doc="licence")
    assert b["cached"] is True and len(route.calls) == 1
    await fd.frame_documents(trust_domain="sandbox-r.theprotocol.cloud", doc="regulatory_certificates")
    await fd.frame_documents(trust_domain="eu.theprotocol.cloud", doc="licences")
    assert route.calls[1:] == ["https://sandbox-r.theprotocol.cloud/.well-known/regulatory-certificates.json",
                               "https://eu.theprotocol.cloud/.well-known/federation-licences.json"]


@pytest.mark.parametrize("td", ["unverified.example", "plain.example", "nowhere.example", ""])
async def test_no_document_is_read_for_a_frame_that_is_unknown_unverified_or_not_https(route, td):
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as e:
        await fd.frame_documents(trust_domain=td, doc="licence")
    assert e.value.status_code == 404 and route.calls == []


async def test_only_the_three_documents_are_read(route):
    from fastapi import HTTPException
    for doc in ("../../etc/passwd", "registry-card", "LICENCE"):
        with pytest.raises(HTTPException) as e:
            await fd.frame_documents(trust_domain="sandbox-r.theprotocol.cloud", doc=doc)
        assert e.value.status_code == 422
    assert route.calls == []


async def test_a_document_that_could_not_be_read_says_why_and_is_asked_again_sooner(route):
    route.fetch.answer = {"status": 404, "body": None, "error": "the frame answered 404"}
    a = await fd.frame_documents(trust_domain="sandbox-r.theprotocol.cloud", doc="regulatory_certificates")
    assert a["status"] == 404 and a["body"] is None and a["error"] == "the frame answered 404"
    assert fd._cache[("sandbox-r.theprotocol.cloud", "regulatory_certificates")][1] == fd.ERROR_TTL_S < fd.TTL_S


class _Resp:
    def __init__(self, status, chunks):
        self.status_code, self._chunks = status, chunks

    async def aiter_bytes(self):
        for c in self._chunks:
            yield c


class _Client:
    seen = {}

    def __init__(self, resp):
        self.resp = resp

    def __call__(self, **kw):
        _Client.seen = kw
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    def stream(self, method, url, headers=None):
        client = self

        class _Ctx:
            async def __aenter__(self_inner):
                return client.resp

            async def __aexit__(self_inner, *a):
                return False
        return _Ctx()


@pytest.mark.parametrize("status,chunks,want", [
    (200, [b'{"a": 1}'], {"status": 200, "body": {"a": 1}, "error": None}),
    (200, [b"x" * 1000] * 300, {"status": 200, "body": None, "error": f"the document is larger than {fd.MAX_BYTES} bytes"}),
    (200, [b"<html>"], {"status": 200, "body": None, "error": "the document is not JSON"}),
    (200, [b"[1, 2]"], {"status": 200, "body": None, "error": "the document is not a JSON object"}),
    (302, [], {"status": 302, "body": None, "error": "the frame answered 302"}),
])
async def test_one_get_with_no_redirects_and_a_size_cap(monkeypatch, status, chunks, want):
    fake = _Client(_Resp(status, chunks))
    monkeypatch.setattr(fd.peer_reader, "client", lambda site, *, cls, mode, **kw: fake(**kw))
    assert await fd.fetch_document("https://sandbox-r.theprotocol.cloud/.well-known/federation-licence.json") == want
    # the reader never follows a redirect: it takes no follow_redirects at all
    assert not _Client.seen.get("follow_redirects") and _Client.seen.get("timeout") == fd.TIMEOUT_S


def test_the_route_is_mounted_public():
    src = (Path(__file__).resolve().parents[1] / "src" / "agentvault_registry" / "main.py").read_text(encoding="utf-8")
    assert "app.include_router(frame_documents.router, prefix=settings.API_V1_STR)" in src
    assert any(getattr(r, "path", "") == "/public/frame-documents" for r in fd.router.routes)
