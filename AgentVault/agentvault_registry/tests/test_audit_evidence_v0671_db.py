"""V0671 71-A6 (order gwo_2ac6c541618daff094397732; DESIGN_2026-11-21_REGULATOR_FRAME_AUDITOR_RAIL.md section 3.1, "the evidence bundle"):
the signed manifest of an audit grant's reads, on a REAL Postgres through the REAL routes (routers/audit_grants.py), A1's own harness.

The design's acceptance (section 7, row A6): a tampered bundle fails offline. Pinned here, on the registry's side:
  - each read served records the digest of the exact answer the reader received (the body it parsed, canonicalized);
  - the manifest lists every read in the order served with that digest, a Merkle root over them, and verifies with the key the registry
    publishes for attestation bundles (the attestation bundle's own format: no fourth signing format);
  - a changed digest, a dropped read or an edited root no longer verifies;
  - only the grant's grantee and its audited side get it; with the switch off it answers 404;
  - the Merkle rule's golden vector, shared with theprotocol-sdk's own copy of the rule.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

import httpx  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import attestation_signer, audit_evidence  # noqa: E402
from agentvault_registry.services import audit_grants as ag  # noqa: E402

OWNER, AUDITOR, STRANGER = 1, 2, 3
# The golden vector theprotocol-sdk's tests/test_audit_evidence.py pins too: three leaves, an odd node carried up.
GOLDEN_LEAVES = [{"i": 0, "read": "account", "answer_sha256": "a" * 64}, {"i": 1, "read": "account", "answer_sha256": "b" * 64},
                 {"i": 2, "read": "transactions", "answer_sha256": None}]
GOLDEN_ROOT = "27e58dd4b5ef46a35101856436226ebd0d901c82e735b60023265144b3028e6b"   # computed by hand, step by step


@pytest.fixture
async def mk(monkeypatch, tmp_path):
    monkeypatch.setenv("AUDIT_GRANTS_MODE", "on")
    monkeypatch.setenv("BUNDLE_SIGNING_KEY_PATH", str(tmp_path / "bundle.key"))
    attestation_signer._KEY_CACHE.clear()
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as s:
        for i in (OWNER, AUDITOR, STRANGER):
            s.add(models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.org", hashed_password="x", handle=f"d{i}", is_verified=True))
        await s.commit()
    monkeypatch.setattr(ag, "_notice", lambda *a, **k: None)
    yield maker
    attestation_signer._KEY_CACHE.clear()
    await engine.dispose()


def _app(maker, dev_id):
    from fastapi import FastAPI
    from agentvault_registry import database
    from agentvault_registry.errors import register_error_handlers
    from agentvault_registry.routers import audit_grants as routes
    from agentvault_registry.security import get_current_actor_for_read_or_key, get_current_developer
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(routes.router)

    async def get_db():
        async with maker() as s:
            yield s
    me = SimpleNamespace(id=dev_id, name=f"d{dev_id}", is_admin=False)
    app.dependency_overrides[database.get_db] = get_db
    app.dependency_overrides[get_current_developer] = lambda: me
    app.dependency_overrides[get_current_actor_for_read_or_key] = lambda: {"kind": "developer", "developer": me}
    return app


async def call(maker, dev_id, method, path, json_body=None):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=_app(maker, dev_id)), base_url="http://reg.test") as c:
        return await c.request(method, path, json=json_body)


async def _grant_with_two_reads(maker):
    r = await call(maker, OWNER, "POST", "/api/v1/audit-grants",
                   {"scope_kind": "developer", "grantee_developer_id": AUDITOR, "purpose": "the annual review", "expires_in_days": 7})
    assert r.status_code == 201, r.text
    gid = r.json()["id"]
    answers = []
    for _ in range(2):
        a = await call(maker, AUDITOR, "GET", f"/api/v1/audit/{gid}/account")
        assert a.status_code == 200, a.text
        answers.append(a.json())                    # the body the reader parsed
    return gid, answers


def _digest(answer) -> str:
    return hashlib.sha256(json.dumps(answer, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


async def test_the_manifest_lists_each_read_with_the_digest_of_the_answer_its_reader_received(mk):
    gid, answers = await _grant_with_two_reads(mk)
    r = await call(mk, AUDITOR, "GET", f"/api/v1/audit-grants/{gid}/evidence")
    assert r.status_code == 200, r.text
    m = r.json()
    assert m["kind"] == audit_evidence.KIND and m["read_count"] == 2 and m["grant"]["id"] == gid
    assert [x["answer_sha256"] for x in m["reads"]] == [_digest(a) for a in answers]
    assert [x["i"] for x in m["reads"]] == [0, 1] and all(x["read"] == "account" for x in m["reads"])
    assert m["merkle_root"] == audit_evidence.merkle_root(m["reads"])
    assert m["signature_alg"] == "Ed25519" and m["issuer"]["signing_pubkey_b64"] == attestation_signer.get_pubkey_b64()
    ok, why = attestation_signer.verify_bundle_signature(m, issuer_pubkey_b64=attestation_signer.get_pubkey_b64())
    assert ok, why
    r2 = await call(mk, OWNER, "GET", f"/api/v1/audit-grants/{gid}/evidence")      # the audited side gets it too
    assert r2.status_code == 200 and r2.json()["merkle_root"] == m["merkle_root"]


async def test_a_tampered_manifest_no_longer_verifies(mk):
    gid, _answers = await _grant_with_two_reads(mk)
    m = (await call(mk, AUDITOR, "GET", f"/api/v1/audit-grants/{gid}/evidence")).json()
    key = attestation_signer.get_pubkey_b64()
    changed = copy.deepcopy(m)
    changed["reads"][1]["answer_sha256"] = "0" * 64
    dropped = copy.deepcopy(m)
    dropped["reads"] = dropped["reads"][:1]
    dropped["read_count"] = 1
    rooted = copy.deepcopy(m)
    rooted["merkle_root"] = audit_evidence.merkle_root(rooted["reads"][:1])
    for bad in (changed, dropped, rooted):
        ok, _why = attestation_signer.verify_bundle_signature(bad, issuer_pubkey_b64=key)
        assert not ok


async def test_only_the_grantee_and_the_audited_side_get_it_and_off_answers_404(mk, monkeypatch):
    gid, _answers = await _grant_with_two_reads(mk)
    r = await call(mk, STRANGER, "GET", f"/api/v1/audit-grants/{gid}/evidence")
    assert r.status_code == 404, r.text
    monkeypatch.setenv("AUDIT_GRANTS_MODE", "off")
    r = await call(mk, AUDITOR, "GET", f"/api/v1/audit-grants/{gid}/evidence")
    assert r.status_code == 404, r.text


def test_the_merkle_rule_golden_vector():
    assert audit_evidence.merkle_root(GOLDEN_LEAVES) == GOLDEN_ROOT
    assert audit_evidence.merkle_root([]) == hashlib.sha256(b"").hexdigest()
