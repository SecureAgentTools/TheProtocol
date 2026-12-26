"""V0687 87-IM: the federation lane is for registries, and an identity is read from the first step of its path.

core/federation_auth.get_federation_identity answers an agent's identity 403 on each lane it can be presented on, whatever the route behind it
asks; _is_peer_registry_identity, the S3 canonical form and the operator's licence check take an id for an operator's when its path begins with
/operator/<op>. Pure: real certificates, the routers' own apps, no database.
"""
from __future__ import annotations

import asyncio
import datetime as dt
from types import SimpleNamespace

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from agentvault_registry import database
from agentvault_registry.core import federation_auth as fa
from agentvault_registry.core import mtls_auth
from agentvault_registry.core.licence_identity import licence_identity
from agentvault_registry.database import get_db
from agentvault_registry.routers import federation_blocklist, federation_operator_rename

TD = "eu.example.invalid"
SECRET = "this cluster's own secret"
# what each identity in use is to the S3 binding; None: it names no registry
REGISTRIES = {
    f"spiffe://{TD}/service/registry": (TD, "frame", ""),
    f"spiffe://{TD}/service/sbx-alpha-registry": (TD, "frame", ""),
    f"spiffe://{TD}/service/registry-a": (TD, "frame", ""),
    f"spiffe://{TD}/ns/theprotocol/sa/registry-b": (TD, "frame", ""),
    f"spiffe://{TD}/operator/amsterdam/registry": (TD, "operator", "amsterdam"),
    f"spiffe://{TD}/operator/amsterdam/svid-writer": (TD, "operator", "amsterdam"),
    f"spiffe://{TD}/operator/amsterdam/teg": (TD, "operator", "amsterdam"),
}
LICENCES = {
    licence_identity(f"did:theprotocol:{TD}:4c783710-64d5-48c3-8f6c-0123456789ab", "operator"),
    licence_identity("spiffe://asia.example.invalid", "frame"),
    licence_identity("did:theprotocol:cloud/operator/amsterdam", "operator"),
}
OTHERS = {f"spiffe://{TD}/service/teg-layer", f"spiffe://{TD}/service/event-store", f"spiffe://{TD}/spire/agent/x509pop/ab12",
          f"spiffe://{TD}/operator", f"spiffe://{TD}/service/teg/operator/amsterdam"}
AGENTS = {f"spiffe://{TD}/agent/{name}" for name in (
    "did-theprotocol-eu.example.invalid-4c783710-64d5-48c3-8f6c-0123456789ab", "did-wba-x.example-agent-1", "registry", "x/operator/amsterdam",
    "x/operator/amsterdam/registry", "operator/amsterdam/registry", "service/registry", "x/service/registry")}


def test_what_an_identity_names_is_read_from_the_first_step_of_its_path():
    for spiffe_id, canonical in REGISTRIES.items():
        assert fa._is_peer_registry_identity(spiffe_id) and fa._s3_canonical(spiffe_id) == canonical, spiffe_id
    for spiffe_id in LICENCES:
        assert fa._is_peer_registry_identity(spiffe_id) and fa._s3_canonical(spiffe_id)[1] == "frame", spiffe_id
    for spiffe_id in (*OTHERS, *AGENTS, "", None, "spiffe://[", "spiffe://", "not an id"):
        assert not fa._is_peer_registry_identity(spiffe_id) and fa._s3_canonical(spiffe_id) is None, spiffe_id


def test_this_frames_own_registry_is_no_agent_and_no_operator(monkeypatch):
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", TD)
    own = {i for i in (*REGISTRIES, *LICENCES, *OTHERS, *AGENTS) if fa.is_own_frame_identity(i)}
    assert own == {i for i, (_, kind, _) in REGISTRIES.items() if kind == "frame"}


def test_the_operators_licence_is_asked_for_an_operator_alone(monkeypatch):
    asked = []

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def execute(self, _):
            asked.append(1)
            gone = SimpleNamespace(operator_name="Amsterdam", status="revoked")
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [gone]))
    monkeypatch.setattr(database, "AsyncSessionLocal", Session)
    monkeypatch.setattr(fa, "_LICENSE_BITE_CACHE", {})
    for spiffe_id in (f"spiffe://{TD}/service/registry", f"spiffe://{TD}/service/registry/operator/amsterdam", *LICENCES, *AGENTS, *OTHERS):
        asyncio.run(fa._assert_operator_license_not_revoked(spiffe_id))
    assert asked == []
    for rest in ("registry", "teg", ""):
        with pytest.raises(HTTPException) as e:
            asyncio.run(fa._assert_operator_license_not_revoked(f"spiffe://{TD}/operator/amsterdam/{rest}"))
        assert e.value.status_code == 403 and "licence is not active" in e.value.detail.replace("license", "licence")


# ── through the routes ───────────────────────────────────────────────────────────────────────────────────────────

def certificate(spiffe_id) -> bytes:
    key, now = ec.generate_private_key(ec.SECP256R1()), dt.datetime.now(dt.timezone.utc)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "it")])
    return (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(7)
            .not_valid_before(now - dt.timedelta(minutes=1)).not_valid_after(now + dt.timedelta(minutes=10))
            .add_extension(x509.SubjectAlternativeName([x509.UniformResourceIdentifier(spiffe_id)]), False)
            .sign(key, hashes.SHA256()).public_bytes(serialization.Encoding.DER))


@pytest.fixture
def lane(monkeypatch):
    """The rename and the blocklist routes as they are, from inside the host, with what they would do recorded. `lane.post(path, body,
    certificate=, **headers)` presents a client certificate as a server that ended the TLS connection hands it over."""
    done, observed = [], []
    presented = {}

    async def nothing(*a, **k):
        return None

    async def renamed(db, **k):
        done.append(("rename", k["old_slug"]))
        return {}

    async def ledger(action, did, body, identity):
        done.append((action, did))
        return {"status": action}

    async def observe(request, spiffe_id):
        observed.append(spiffe_id)
    monkeypatch.setattr(mtls_auth, "refresh_peer_trust_domains", nothing)
    monkeypatch.setattr(mtls_auth, "refresh_binding_holds", nothing)
    monkeypatch.setattr(mtls_auth, "TRUSTED_SPIFFE_DOMAINS", [TD])
    monkeypatch.setattr(fa, "FEDERATION_INTERNAL_SECRET", SECRET)
    monkeypatch.setattr(fa, "_regulator_write", observe)
    monkeypatch.setattr(federation_operator_rename, "apply_operator_rename_local", renamed)
    monkeypatch.setattr(federation_blocklist, "_proxy_to_local_teg", ledger)
    app = FastAPI()
    app.include_router(federation_operator_rename.router)
    app.include_router(federation_blocklist.router)

    class _NoRows:       # V0688 88-WA: the rename looks its row up before it applies anything; this lane test has no table behind it
        def scalar_one_or_none(self):
            return None

        def scalars(self):
            return self

        def all(self):
            return []

    class _Db:
        async def execute(self, *a, **k):
            return _NoRows()
    app.dependency_overrides[get_db] = lambda: _Db()

    async def served(scope, receive, send):
        if scope["type"] == "http" and presented.get("der"):
            scope = {**scope, "extensions": {"tls": {"client_cert_chain": [presented["der"]]}}}
        await app(scope, receive, send)
    client = TestClient(served, client=("172.16.0.9", 1))

    def post(path, spiffe_id=None, **headers):
        presented["der"] = certificate(spiffe_id) if spiffe_id else None
        return client.post(f"/api/v1/federation/admin/{path}", json={"old_slug": "a", "new_slug": "b"} if "rename" in path else {}, headers=headers)
    return SimpleNamespace(post=post, done=done, observed=observed)


ROUTES = {"operators/rename": ("rename", "a"), "agents/did:theprotocol:x/block": ("block", "did:theprotocol:x"),
          "agents/did:theprotocol:x/unblock": ("unblock", "did:theprotocol:x")}


def test_a_registrys_certificate_is_served_and_an_agents_is_not(lane):
    for spiffe_id in REGISTRIES:
        for path, act in ROUTES.items():
            assert lane.post(path, spiffe_id).status_code == 200 and lane.done.pop() == act and lane.observed.pop() == spiffe_id, (spiffe_id, path)
    for spiffe_id in AGENTS:
        for path in ROUTES:
            r = lane.post(path, spiffe_id)
            assert r.status_code == 403 and "for registries" in r.json()["detail"], (spiffe_id, path)
    assert lane.done == lane.observed == []


def test_the_internal_lane_takes_no_agents_name_either(lane):
    inside = {"X-Federation-Secret": SECRET}
    for spiffe_id in REGISTRIES:
        assert lane.post("operators/rename", **inside, **{"X-Federation-SPIFFE-ID": spiffe_id}).status_code == 200 and lane.observed.pop() == spiffe_id
    lane.done.clear()
    for spiffe_id in AGENTS:
        r = lane.post("operators/rename", **inside, **{"X-Federation-SPIFFE-ID": spiffe_id})
        assert r.status_code == 403 and "for registries" in r.json()["detail"], spiffe_id
    assert lane.done == lane.observed == []


def test_an_agent_refused_on_its_certificate_is_tried_on_no_other_lane(lane, monkeypatch):
    for identity in LICENCES:
        async def verified(key, request):
            return identity
        monkeypatch.setattr(fa, "_verify_license_key", verified)
        assert lane.post("operators/rename", **{"X-Federation-License": "k"}).status_code == 200 and lane.done.pop() == ("rename", "a")
        r = lane.post("operators/rename", next(iter(AGENTS)), **{"X-Federation-License": "k", "X-Federation-Secret": SECRET,
                                                                  "X-Federation-SPIFFE-ID": f"spiffe://{TD}/service/registry"})
        assert r.status_code == 403 and "for registries" in r.json()["detail"] and lane.done == []


# V0688 88-WA: this test drives a door with an identity no peer row stands for (or with a stand-in database); the home rule has its own tests
# (test_agent_home_88wa.py, test_agent_home_88wa_db.py, test_agent_home_routes_88wa.py), so here it only counts.
import pytest as _pytest_88wa  # noqa: E402


@_pytest_88wa.fixture(autouse=True)
def _home_rule_in_shadow_88wa(monkeypatch):
    monkeypatch.setenv("AGENT_HOME_MODE", "shadow")
