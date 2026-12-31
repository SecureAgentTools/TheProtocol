"""91-PA: an operator that was off for long downloads its parent's identity of today (trust-bundle.crt), and nothing else.

The route as the app serves it, with the signed-in developer and the database stood in for. The same checks stand before
the whole kit, which keeps its limit of three and its end; this one file has neither.
"""
from types import SimpleNamespace

import httpx
from cryptography.hazmat.primitives import serialization
from fastapi import FastAPI

from agentvault_registry import security
from agentvault_registry.core.mainframe_gate import require_mainframe_only
from agentvault_registry.database import get_db
from agentvault_registry.middleware.rate_limiter import shared_limiter
from agentvault_registry.routers import operator_applications
from agentvault_registry.services import frame_trust_manager as ftm
from agentvault_registry.services import partner_identity as pi
from tests.test_partner_identity_v0691pa import Authority, document, jwt_entry

PARENT, NEXT = Authority("parent"), Authority("next")


def _pem(*authorities):
    return "".join(a.cert.public_bytes(serialization.Encoding.PEM).decode() for a in authorities)


PEM = _pem(PARENT)
OURS = document(PARENT.entry(), jwt_entry())


class Manager:
    """Answers each format from its list in order, the last one again and again."""

    def __init__(self, pem=PEM, doc=OURS):
        self.answers = {"pem": pem if isinstance(pem, list) else [pem], "spiffe": doc if isinstance(doc, list) else [doc]}
        self.asked = {"pem": 0, "spiffe": 0}

    async def read_own_bundle(self, fmt="spiffe"):
        values = self.answers[fmt]
        value = values[min(self.asked[fmt], len(values) - 1)]
        self.asked[fmt] += 1
        return (value, "") if value is not None else (None, "rc=1")


def _database(record):
    class Result:
        def scalars(self):
            return SimpleNamespace(first=lambda: record)

    class Session:
        async def execute(self, _statement):
            return Result()

    async def give():
        yield Session()

    return give


async def _get(monkeypatch, *, operator=True, record="provisioned", manager=None, path="/api/v1/operators/my-trust-bundle"):
    if record == "provisioned":
        record = SimpleNamespace(id="app-1", bundle_path="/data/bundles/op.tar.gz", bundle_expires_at=None, bundle_download_count=3)
    app = FastAPI()
    app.state.limiter = shared_limiter
    app.include_router(operator_applications.router)   # its own prefix is /api/v1
    app.dependency_overrides[require_mainframe_only] = lambda: None   # the parent is a mainframe
    app.dependency_overrides[get_db] = _database(record)
    app.dependency_overrides[security.get_current_developer] = lambda: SimpleNamespace(id=7, is_federation_operator=operator)
    monkeypatch.setattr(ftm, "get_frame_trust_manager", lambda: manager or Manager())
    monkeypatch.setattr(shared_limiter, "enabled", False)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://here.test") as client:
        return await client.get(path)


async def test_an_operator_downloads_its_parents_certificates_with_their_check_code(monkeypatch):
    # three downloads of the whole kit are used up: this file is not counted
    r = await _get(monkeypatch)
    assert r.status_code == 200, r.text
    assert r.text == PEM
    assert r.headers["content-disposition"] == 'attachment; filename="trust-bundle.crt"'
    assert r.headers["x-trust-check-code"] == pi.trust_check_code(OURS)
    assert r.headers["x-trust-ends-at"] == pi.ends_at(OURS).isoformat()
    assert "PRIVATE KEY" not in r.text


async def test_only_a_provisioned_operator_gets_it(monkeypatch):
    assert (await _get(monkeypatch, operator=False)).status_code == 403
    assert (await _get(monkeypatch, record=None)).status_code == 404
    assert (await _get(monkeypatch, record=SimpleNamespace(id="app-2", bundle_path=None))).status_code == 404


async def test_the_whole_kit_keeps_the_same_checks(monkeypatch):
    path = "/api/v1/operators/my-bundle"
    assert (await _get(monkeypatch, operator=False, path=path)).status_code == 403
    assert (await _get(monkeypatch, record=None, path=path)).status_code == 404


async def test_the_file_and_its_code_are_of_one_identity(monkeypatch):
    both = document(PARENT.entry(), NEXT.entry(), jwt_entry())
    # the identity gained its next authority between the two readings: read again, and both belong together
    manager = Manager(pem=[PEM, _pem(PARENT, NEXT)], doc=both)
    r = await _get(monkeypatch, manager=manager)
    assert r.status_code == 200, r.text
    assert r.text == _pem(PARENT, NEXT) and r.headers["x-trust-check-code"] == pi.trust_check_code(both)
    assert manager.asked == {"pem": 2, "spiffe": 2}
    # still two different identities the second time: nothing is handed out with a code that is not its own
    r = await _get(monkeypatch, manager=Manager(pem=PEM, doc=both))
    assert r.status_code == 503, r.text


async def test_it_says_so_when_our_own_identity_cannot_be_read(monkeypatch):
    for manager in (Manager(pem=None), Manager(doc=None), Manager(doc="not a document"), Manager(pem="not certificates")):
        r = await _get(monkeypatch, manager=manager)
        assert r.status_code == 503, r.text
        assert "x-trust-check-code" not in r.headers
