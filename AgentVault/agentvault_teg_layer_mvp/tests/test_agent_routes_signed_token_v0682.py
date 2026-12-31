"""V0682 82-S1 (F15): every TEG route that acts as an agent takes only a token this TEG signed.

core/security.verify_agent_token answers for 27 routes (the agent's profile and onboarding reads, metadata,
capabilities, services, deactivate, disputes, attestations, governance staking and policies). After the
development-only admin override it tried this TEG's signed token, then accepted a bare string that starts like an
agent's or a system account's id (did:theprotocol:, did:cos:, did:agentvault:, teg:system:, teg_system_, agent-) as
proof of being that account: whoever reached the TEG could act there as any agent or system account. It now takes only
the token this TEG signed (POST /api/v1/auth/token mints it; the registry's proxy already sends it on every call it
makes to these routes), the check the money routes use (api/auth.verify_teg_access_token). The second agent check in
core/enhanced_security, which no route uses, takes the same token, so a later route cannot pick up the bare form.
Initialize reports the account's real status (it said "active" for a suspended account).

Through FastAPI on the real routers; the database is a double that records any use, so a refusal is proven to come
before any read or write. RED on v0681/cut3 (3ccdaaf61): a bare id passes the check on the 27 routes, the optional
check returns it, the unused check takes "agent_<x>", and initialize reports a suspended account as active.
"""
from __future__ import annotations

import os
import re
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

for _k, _v in (("AVTP_SYSTEM_API_KEY", "x" * 40), ("TEG_TOKEN_SIGNING_KEY", "y" * 64)):
    os.environ.setdefault(_k, _v)  # the two secrets Settings refuses to start without (dummies, as CI's)

import jwt  # noqa: E402
from fastapi import FastAPI, HTTPException  # noqa: E402
from fastapi.security import HTTPAuthorizationCredentials  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from teg_core_service.api.v1.api import api_router  # noqa: E402
from teg_core_service.api.cross_teg_router import router as cross_teg_router  # noqa: E402
from teg_core_service.api.v1 import endpoints_agent as ag  # noqa: E402
from teg_core_service.api.v1 import endpoints_onboarding  # noqa: E402
from teg_core_service.core import enhanced_security as es  # noqa: E402
from teg_core_service.core import security as cs  # noqa: E402
from teg_core_service.core.jwt_auth import jwt_service  # noqa: E402

HOLDER = "did:theprotocol:eu.test:token-holder"
BARE = ("did:theprotocol:eu.test:victim", "did:cos:victim", "did:agentvault:victim", "teg:system:fee_collector",
        "teg_system_treasury", "agent-victim")
AGENT_CHECKS = {"verify_agent_token", "get_current_agent", "verify_teg_access_token", "verify_teg_access_token_async",
                "get_optional_agent_token"}
REFUSED = {401, 403, 404, 410, 501}   # the identity refusal, or a route refusing before it (retired, switched off)


class TouchedDatabase(Exception):
    pass


class RecordingDB:
    """Any use of the session is a step towards a read or a write: record it and stop."""

    def __init__(self):
        self.used = []

    def rollback(self):
        """Releasing the session's locks reads and writes nothing (V0688 88-OS)."""

    def __getattr__(self, name):
        self.used.append(name)
        raise TouchedDatabase(name)


def _walk(routes, prefix=""):
    for r in routes:
        orig = getattr(r, "original_router", None)
        if orig is not None:
            ctx = getattr(r, "include_context", None)
            yield from _walk(orig.routes, prefix + (getattr(ctx, "prefix", "") or ""))
            continue
        if getattr(r, "methods", None) and getattr(r, "dependant", None) is not None:
            yield r, prefix


def _calls(dependant):
    for sub in dependant.dependencies:
        yield sub.call
        yield from _calls(sub)


def _app():
    app = FastAPI()
    app.include_router(api_router, prefix="/api/v1")
    app.include_router(cross_teg_router)
    app.include_router(endpoints_onboarding.router, prefix="/api/v1/onboarding")
    return app


@pytest.fixture
def world():
    app = _app()
    db = RecordingDB()

    def _db():
        yield db

    routes = []
    for route, prefix in _walk(app.routes):
        calls = list(_calls(route.dependant))
        for c in calls:
            if getattr(c, "__name__", "") in ("get_db", "get_async_db", "get_async_session", "get_session"):
                app.dependency_overrides[c] = _db
        names = {getattr(c, "__name__", "") for c in calls}
        if names & AGENT_CHECKS:
            for m in sorted(route.methods - {"HEAD", "OPTIONS"}):
                routes.append((m, prefix + route.path, cs.verify_agent_token in calls))
    return SimpleNamespace(client=TestClient(app, raise_server_exceptions=False), db=db, routes=routes)


def _call(w, method, path, token):
    url = re.sub(r"\{[^}]+\}", "p1", path)
    body = {} if method in ("POST", "PUT", "PATCH", "DELETE") else None
    return w.client.request(method, url, headers={"Authorization": f"Bearer {token}"}, json=body)


def _creds(token):
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)


def test_the_census_sees_the_agent_routes(world):
    bare_checked = [r for r in world.routes if r[2]]
    assert len(bare_checked) >= 27, f"only {len(bare_checked)} routes answer through core/security's agent check"
    # V0691 90-SM took out the read of a transfer that answered from memory, so there is one route less than 40
    assert len(world.routes) >= 39, f"only {len(world.routes)} agent routes found: the census read is broken"


def test_a_bare_id_is_no_identity_on_any_agent_route(world):
    admitted = []
    for method, path, _ in world.routes:
        for token in BARE:
            world.db.used.clear()
            r = _call(world, method, path, token)
            if r.status_code not in REFUSED or world.db.used:
                admitted.append((method, path, token, r.status_code, list(world.db.used)))
    assert not admitted, f"{len(admitted)} bare-id calls passed the identity check, e.g. {admitted[:6]}"


def test_the_check_itself_takes_only_this_tegs_signed_token():
    for token in BARE:
        with pytest.raises(HTTPException) as e:
            cs.verify_agent_token(_creds(token), None)
        assert e.value.status_code == 401, token
        assert cs.get_optional_agent_token(_creds(token), None) is None, token
    for token in ("agent_victim", "agent-victim", HOLDER):
        with pytest.raises(HTTPException) as e:
            es.verify_agent_token(_creds(token))
        assert e.value.status_code == 401, token
    signed = jwt_service.create_access_token(HOLDER)
    assert cs.verify_agent_token(_creds(signed), None) == HOLDER
    assert cs.get_optional_agent_token(_creds(signed), None) == HOLDER
    assert es.verify_agent_token(_creds(signed)) == HOLDER


def test_control_a_forged_or_expired_token_is_refused_everywhere(world):
    forged = jwt.encode({"agent_id": HOLDER, "token_type": "teg_access",
                         "exp": datetime.now(timezone.utc) + timedelta(minutes=5)}, "z" * 64, algorithm="HS256")
    expired = jwt_service.create_access_token(HOLDER, expires_delta=timedelta(seconds=-5))
    for method, path, _ in world.routes:
        for token in (forged, expired):
            world.db.used.clear()
            r = _call(world, method, path, token)
            assert r.status_code in REFUSED and not world.db.used, (method, path, r.status_code)


def test_control_the_signed_token_passes_the_identity_check(world):
    token = jwt_service.create_access_token(HOLDER)
    passed = 0
    for method, path, bare_checked in world.routes:
        if not bare_checked:
            continue
        world.db.used.clear()
        r = _call(world, method, path, token)
        assert r.status_code != 401, (method, path, r.text[:200])
        passed += 1
    assert passed >= 27


class _Rows:
    def __init__(self, first=None, count=0):
        self._first, self._count = first, count

    def filter(self, *a, **k):
        return self

    def first(self):
        return self._first

    def count(self):
        return self._count


class _InitDB:
    def __init__(self, profile):
        self.profile, self.writes = profile, []

    def query(self, model):
        return _Rows(first=self.profile) if model is ag.AgentTEGProfile else _Rows(count=0)

    def commit(self):
        self.writes.append("commit")

    def add(self, *a):
        self.writes.append("add")

    def rollback(self):
        pass


def test_initialize_reports_the_accounts_real_status_and_changes_nothing():
    for status in ("suspended", "inactive", "active"):
        profile = SimpleNamespace(token_balance=0, reputation_score=50, account_status=status,
                                  created_at=datetime(2026, 12, 1, tzinfo=timezone.utc))
        db = _InitDB(profile)
        import asyncio
        out = asyncio.run(ag.initialize_agent(agent_id=HOLDER, db=db))
        assert out["teg_account"]["account_status"] == status, (status, out)
        assert profile.account_status == status and db.writes == [], (status, db.writes)
