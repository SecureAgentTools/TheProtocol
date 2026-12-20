"""V0687 87-FP part B: the profile names each open document with its version and its day, and the two reads a console makes
when it starts are never stored by a browser.

BASE (6b7221f3d): GET /developers/me named the open documents only; the console took each document's version and day from a
legal config it had read when it started (which a page kept for weeks). Neither GET /api/v1/legal/config nor
GET /api/v1/public/registry-config carried a Cache-Control header, so a browser could keep a copy. Each test marked BASE fails there.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from agentvault_registry import schemas
from agentvault_registry.core import legal_versions as lv
from agentvault_registry.routers import legal as legal_router


def _state(monkeypatch, docs, accepted="2.5"):
    async def _docs(db, developer, *, tos_version, documents_version):
        return list(docs)
    monkeypatch.setattr(legal_router, "reconsent_documents", _docs)
    dev = SimpleNamespace(tos_accepted_version=accepted)
    return asyncio.run(legal_router.reconsent_state(dev, None))


def test_both_documents_open_each_with_its_own_version_and_day(monkeypatch):   # BASE: no such keys
    s = _state(monkeypatch, ["terms", "operators"])
    assert s["reconsent_documents"] == ["terms", "operators"]
    assert s["reconsent_versions"] == {"terms": lv.TOS_VERSION, "operators": lv.OPERATOR_TERMS_SET_VERSION}
    assert s["reconsent_effective"] == {"terms": lv.TERMS_EFFECTIVE, "operators": lv.OPERATOR_TERMS_EFFECTIVE}
    assert s["reconsent_effective_label"] == {"terms": lv.TERMS_EFFECTIVE_LABEL, "operators": lv.OPERATOR_TERMS_EFFECTIVE_LABEL}
    assert s["tos_reconsent_required"] is True and s["tos_current_version"] == lv.TOS_VERSION


def test_only_the_open_document_is_named(monkeypatch):   # BASE: no such keys
    s = _state(monkeypatch, ["operators"], accepted=lv.TOS_VERSION)
    assert list(s["reconsent_versions"]) == ["operators"]
    assert list(s["reconsent_effective"]) == ["operators"] and list(s["reconsent_effective_label"]) == ["operators"]


def test_nothing_open_names_nothing(monkeypatch):
    s = _state(monkeypatch, [], accepted=lv.TOS_VERSION)
    assert s["tos_reconsent_required"] is False
    assert s["reconsent_versions"] == {} and s["reconsent_effective"] == {} and s["reconsent_effective_label"] == {}


def test_the_versions_are_the_ones_the_accept_route_checks(monkeypatch):
    s = _state(monkeypatch, ["terms", "operators"])
    for doc, ver in s["reconsent_versions"].items():
        assert lv.current_version(doc) == ver, "the accept route refuses (409) any other version"


@pytest.mark.parametrize("model", ["DeveloperRead", "DeveloperProfile"])
def test_both_profile_schemas_carry_the_three_fields(model):   # BASE: a field the model does not declare is dropped
    fields = getattr(schemas, model).model_fields
    for f in ("reconsent_versions", "reconsent_effective", "reconsent_effective_label"):
        assert f in fields, f
        assert fields[f].default == {}, "an older registry's answer (no field) reads as empty"


def test_the_route_sets_what_the_schema_declares(monkeypatch):   # BASE: setattr on an undeclared field raises or is dropped
    s = _state(monkeypatch, ["terms", "operators"])
    out = schemas.DeveloperProfile.model_construct(**{"id": 1})
    for k, v in s.items():
        setattr(out, k, v)
    dumped = out.model_dump()
    assert dumped["reconsent_versions"] == s["reconsent_versions"]
    assert dumped["reconsent_effective_label"] == s["reconsent_effective_label"]


@pytest.fixture(scope="module")
def client():
    from agentvault_registry.main import app
    return TestClient(app, raise_server_exceptions=False)


@pytest.mark.parametrize("path", ["/api/v1/legal/config", "/api/v1/public/registry-config"])
def test_the_start_reads_are_never_stored(client, path):   # BASE: no Cache-Control header
    r = client.get(path)
    assert r.status_code == 200, (path, r.status_code, r.text[:200])
    assert r.headers.get("cache-control") == "no-store", dict(r.headers)


def test_the_profile_read_is_never_stored_either(client):   # BASE: no Cache-Control header (the answer names the documents asked)
    r = client.get("/api/v1/developers/me")                # signed out: the refusal is not stored either
    assert r.headers.get("cache-control") == "no-store", (r.status_code, dict(r.headers))


def test_other_reads_keep_their_own_headers(client):   # the control: only the two start reads change
    r = client.get("/api/v1/legal/acceptances")
    assert r.headers.get("cache-control") != "no-store"
