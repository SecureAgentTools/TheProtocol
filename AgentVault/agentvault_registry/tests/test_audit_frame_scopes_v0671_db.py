"""V0671 71-A2 (DESIGN_2026-11-21_REGULATOR_FRAME_AUDITOR_RAIL.md section 3.1, his answer 6): the frame-wide scopes of an audit grant (frame_money,
frame_compliance), issued by one administrator holding admin_platform with a presence proof, on a REAL Postgres through the REAL routes (A1's harness).

  - only an administrator holding admin_platform issues one, and only with a two-factor code that verifies now (no second factor: 412; a wrong
    code: 403, nothing issued); the grant records the proof it was issued with;
  - its grantee reads the frame's reads (the emission policy from the database, the supply verdict from the ledger) and nothing of another scope;
  - every platform administrator sees it and may revoke it; it lapses the moment its issuer no longer holds admin_platform.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import os

import pytest

if not os.environ.get("ORGS_TEST_DB"):
    # skipped HERE, before the harness import: CI's skip allowance counts a skip in the file that raises it
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

from sqlalchemy import select  # noqa: E402

from agentvault_registry import models  # noqa: E402
from tests.test_audit_grants_v0671_db import AUDITOR, MEMBER, OWNER, STRANGER, call, mk, reads  # noqa: E402,F401  (`mk` is the harness's fixture)

GOOD = "246810"


class FakeStore:
    """The shared store's five calls the presence check makes (V0671 71-A2H), in memory; ttl answers what was set."""

    def __init__(self):
        self.d, self.t = {}, {}

    async def get(self, k):
        return self.d.get(k)

    async def set(self, k, v, nx=False, ex=None):
        if nx and k in self.d:
            return None
        self.d[k] = v
        if ex:
            self.t[k] = ex
        return True

    async def incr(self, k):
        self.d[k] = int(self.d.get(k) or 0) + 1
        return self.d[k]

    async def expire(self, k, s):
        self.t[k] = s
        return True

    async def ttl(self, k):
        return self.t.get(k, -1)

    async def delete(self, k):
        self.d.pop(k, None)
        self.t.pop(k, None)
        return 1


@pytest.fixture
def admins(mk, monkeypatch):
    """OWNER holds admin_platform with two-factor on; STRANGER is a second platform administrator; the code GOOD verifies for OWNER only.
    The shared store is an in-memory stand-in (`store`), so the used codes and the wrong-code counts are read back."""
    from agentvault_registry.services import audit_grants as ag
    from agentvault_registry.services import liability
    store = FakeStore()

    async def _store():
        return store
    monkeypatch.setattr(ag, "_presence_store", _store)

    async def _setup():
        async with mk() as s:
            for i, platform, totp in ((OWNER, True, True), (STRANGER, True, False)):
                d = await s.get(models.Developer, i)
                d.admin_platform, d.two_fa_enabled, d.totp_secret = platform, totp, ("enc" if totp else None)
            await s.commit()
    monkeypatch.setattr(liability, "verify_totp_for_dev", lambda dev, code: getattr(dev, "id", None) == OWNER and code == GOOD)
    _setup.store = store
    return _setup


def _body(scope="frame_money", code=GOOD, to=AUDITOR):
    return {"scope_kind": scope, "grantee_developer_id": to, "purpose": "the supervisory review", "expires_in_days": 5, "totp_code": code}


async def test_only_a_platform_administrator_with_a_verifying_code_issues_a_frame_grant(mk, admins):
    await admins()
    r = await call(mk, MEMBER, "POST", "/api/v1/audit-grants", json=_body())
    assert r.status_code == 403 and r.json()["code"] == "not_platform_admin", r.text
    r = await call(mk, STRANGER, "POST", "/api/v1/audit-grants", json=_body())          # an administrator without a second factor
    assert r.status_code == 412 and r.json()["code"] == "two_factor_required", r.text
    r = await call(mk, OWNER, "POST", "/api/v1/audit-grants", json=_body(code="000000"))
    assert r.status_code == 403 and r.json()["code"] == "presence_failed", r.text
    async with mk() as s:
        assert (await s.execute(select(models.AuditGrant))).scalars().all() == []    # no refused attempt issued anything
    r = await call(mk, OWNER, "POST", "/api/v1/audit-grants", json=_body())
    assert r.status_code == 201, r.text
    g = r.json()
    assert (g["scope_kind"], g["scope_ref"], g["presence_method"]) == ("frame_money", "frame", "totp")


async def test_the_grantee_reads_the_frame_and_nothing_of_another_scope(mk, admins, monkeypatch):
    from agentvault_registry.routers import teg_transactions as tt
    await admins()
    async with mk() as s:
        s.add(models.EventEmissionPolicy(event_type="TokensTransferred", emit_from_teg=False, emit_from_registry=True, skip_in_projection=False))
        await s.commit()

    async def es_get(path, params=None):
        assert path == "/api/v1/projections/supply-audit"
        return {"delta": "0", "status": "OK"}
    monkeypatch.setattr(tt, "_es_get", es_get)
    gid = (await call(mk, OWNER, "POST", "/api/v1/audit-grants", json=_body())).json()["id"]
    r = await call(mk, AUDITOR, "GET", f"/api/v1/audit/{gid}/supply")
    assert r.status_code == 200 and r.json()["data"]["status"] == "OK", r.text
    r = await call(mk, AUDITOR, "GET", f"/api/v1/audit/{gid}/emission_policy")
    assert r.status_code == 200 and "TokensTransferred" in r.text, r.text
    for other in ("account", "members", "jurisdiction"):                              # jurisdiction is frame_compliance's, not frame_money's
        r = await call(mk, AUDITOR, "GET", f"/api/v1/audit/{gid}/{other}")
        assert r.status_code == 403 and r.json()["code"] == "out_of_scope", (other, r.text)
    assert [x.read_name for x in await reads(mk, gid)] == ["supply", "emission_policy"] or \
        sorted(x.read_name for x in await reads(mk, gid)) == ["emission_policy", "supply"]


async def test_every_platform_administrator_sees_and_may_revoke_and_it_lapses_with_its_issuer(mk, admins):
    await admins()
    gid = (await call(mk, OWNER, "POST", "/api/v1/audit-grants", json=_body(scope="frame_compliance"))).json()["id"]
    seen = (await call(mk, STRANGER, "GET", "/api/v1/audit-grants")).json()
    assert gid in [g["id"] for g in seen["about_me"]]
    assert (await call(mk, MEMBER, "GET", f"/api/v1/audit-grants/{gid}")).status_code == 404
    async with mk() as s:
        (await s.get(models.Developer, OWNER)).admin_platform = False
        await s.commit()
    r = await call(mk, AUDITOR, "GET", f"/api/v1/audit/{gid}/emission_policy")
    assert r.status_code == 403 and r.json()["code"] == "issuer_lapsed", r.text
    r = await call(mk, STRANGER, "POST", f"/api/v1/audit-grants/{gid}/revoke", json={"reason": "a second administrator ends it"})
    assert r.status_code == 200 and r.json()["state"] == "revoked", r.text


# --- V0671 71-A2H: a code proves presence once, and wrong codes are counted ------------------------------------------------------

async def test_a_code_proves_presence_once(mk, admins):
    await admins()
    r = await call(mk, OWNER, "POST", "/api/v1/audit-grants", json=_body())
    assert r.status_code == 201, r.text
    r = await call(mk, OWNER, "POST", "/api/v1/audit-grants", json=_body(scope="frame_compliance"))   # the same code, again, inside its window
    assert r.status_code == 403 and r.json()["code"] == "presence_replayed", r.text
    async with mk() as s:
        assert len((await s.execute(select(models.AuditGrant))).scalars().all()) == 1


async def test_wrong_codes_lock_issuing_and_a_right_code_then_is_refused_too(mk, admins, monkeypatch):
    from agentvault_registry.services import audit_grants as ag
    await admins()
    for _ in range(ag.presence_max_fails()):
        r = await call(mk, OWNER, "POST", "/api/v1/audit-grants", json=_body(code="111111"))
        assert r.status_code == 403 and r.json()["code"] == "presence_failed", r.text
    r = await call(mk, OWNER, "POST", "/api/v1/audit-grants", json=_body())                        # the right code, after five wrong
    assert r.status_code == 429 and r.json()["code"] == "presence_locked" and int(r.headers["retry-after"]) > 0, r.text
    async with mk() as s:
        assert (await s.execute(select(models.AuditGrant))).scalars().all() == []


async def test_a_right_code_clears_the_count_of_wrong_ones(mk, admins):
    await admins()
    for _ in range(3):
        assert (await call(mk, OWNER, "POST", "/api/v1/audit-grants", json=_body(code="111111"))).status_code == 403
    assert (await call(mk, OWNER, "POST", "/api/v1/audit-grants", json=_body())).status_code == 201
    assert not [k for k in admins.store.d if ":fail:" in k]


async def test_without_the_shared_store_no_frame_grant_is_issued(mk, admins, monkeypatch):
    from agentvault_registry.services import audit_grants as ag
    await admins()

    async def _none():
        return None
    monkeypatch.setattr(ag, "_presence_store", _none)
    r = await call(mk, OWNER, "POST", "/api/v1/audit-grants", json=_body())
    assert r.status_code == 503 and r.json()["code"] == "presence_unchecked", r.text
