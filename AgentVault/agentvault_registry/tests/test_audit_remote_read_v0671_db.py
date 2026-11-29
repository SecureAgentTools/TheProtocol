"""V0671 71-A3 (order gwo_2d2247debd0f0b91cb304f2d; DESIGN_2026-11-21_REGULATOR_FRAME_AUDITOR_RAIL.md section 3.1, "a remote auditor"): an auditor
whose account is on another registry reads under an audit grant through their home, on the code passport lane with the purpose audit_read. TWO
registries in one test on REAL Postgres (V0667's passport harness, tests/test_code_passport_pg_v0667.py): EU holds the grant, ASIA is the auditor's
home. The real route functions run on both sides; only the wire is replaced, by a call into the other registry's own route function.

Pinned (the order's list):
  - a relayed read is served under a grant that names ASIA and the auditor's id there; EU's read log names the remote reader; ASIA's disclosure row
    (purpose audit_read, to EU) is written;
  - a card older than 300 s, a card for another purpose, a forged card, and a card presented by a registry that is not its home are refused, and
    none of them is logged as a read;
  - a grantee mismatch (a grant for another developer of ASIA) reads nothing.

Skipped unless CODE_PASSPORT_TEST_DB (EU) and CODE_PASSPORT_HOME_TEST_DB (the home) name throwaway databases it may WIPE.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
import uuid

import pytest

EU_DB = os.environ.get("CODE_PASSPORT_TEST_DB")
HOME_DB = os.environ.get("CODE_PASSPORT_HOME_TEST_DB")
if not (EU_DB and HOME_DB):
    pytest.skip("needs two REAL Postgres databases it may wipe: set CODE_PASSPORT_TEST_DB and CODE_PASSPORT_HOME_TEST_DB. Skipped, "
                "never silently passed.", allow_module_level=True)

from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

HOME_TD, OTHER_TD, EU_TD = "asia.audit.test", "elsewhere.audit.test", "eu.audit.test"
HOME_PEER, OTHER_PEER = f"spiffe://{HOME_TD}/service/registry", f"spiffe://{OTHER_TD}/service/registry"


async def _fresh(url):
    from agentvault_registry.models import Base
    engine = create_async_engine(url)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
    return engine


def _read(resp):
    if isinstance(resp, dict):
        return 200, resp
    return resp.status_code, json.loads(resp.body or b"{}")


@pytest.fixture
async def world(monkeypatch):
    from types import SimpleNamespace
    from agentvault_registry.models import Agent, Developer, PeerRegistry
    from agentvault_registry.routers import audit_grants as R
    from agentvault_registry.routers import registry_card as RC
    from agentvault_registry.services import audit_grants as ag
    from agentvault_registry.services import audit_passport as ap
    from agentvault_registry.services import exchange_passport as xp

    monkeypatch.setenv("AUDIT_GRANTS_MODE", "on")
    monkeypatch.setenv("FEDERATION_LICENCE_MODE", "enforce")
    monkeypatch.setattr(ag, "_notice", lambda *a, **k: None)
    engines = {"EU": await _fresh(EU_DB), "ASIA": await _fresh(HOME_DB)}
    makers = {k: async_sessionmaker(e, expire_on_commit=False) for k, e in engines.items()}
    names = []

    @contextlib.asynccontextmanager
    async def on(name):
        names.append(os.environ.get("REGISTRY_FEDERATION_NAME"))
        os.environ["REGISTRY_FEDERATION_NAME"] = name
        try:
            async with makers[name]() as s:
                yield s
        finally:
            prev = names.pop()
            if prev is None:
                os.environ.pop("REGISTRY_FEDERATION_NAME", None)
            else:
                os.environ["REGISTRY_FEDERATION_NAME"] = prev

    peer = {"spiffe": HOME_PEER}

    async def send(db, registry, body):                                  # ASIA -> EU, as the federation lane carries it
        assert registry == "EU", registry
        async with on("EU") as eu:
            return _read(await R.federation_audit_read(json.loads(json.dumps(body)), peer["spiffe"], eu))

    async def fetch_home_jwks(db, home, *, force=False):                 # EU -> ASIA: the home's own public keys
        assert home == "ASIA", home
        async with on("ASIA") as h:
            return json.loads((await RC.get_well_known_registry_jwks(db=h)).body)["keys"]

    monkeypatch.setattr(ap, "send", send)
    monkeypatch.setattr(xp, "fetch_home_jwks", fetch_home_jwks)
    monkeypatch.setattr(xp, "_JWKS_CACHE", {})

    async with on("EU") as eu:
        owner = Developer(name="eu-owner", email="owner@eu.test", hashed_password="x", is_verified=True)
        eu.add(owner)
        await eu.flush()
        eu.add(PeerRegistry(name="ASIA", base_url="https://asia.audit.test", admin_contact_email="ops@asia.test", status="ACTIVE",
                            discovery_auth_info={}, peer_type="frame", trust_domain=HOME_TD, licence_state="licensed",
                            owner_developer_id=owner.id))
        eu.add(Agent(did=f"did:theprotocol:eu:{uuid.uuid4().hex}", client_id=f"c-{uuid.uuid4().hex[:12]}", hashed_client_secret="x",
                     creator_developer_id=owner.id, status="active"))
        await eu.commit()
        owner_id = owner.id
    async with on("ASIA") as h:
        ada = Developer(name="ada-account", display_name="Ada", email="ada@asia.test", hashed_password="x", is_verified=True)
        bo = Developer(name="bo-account", display_name="Bo", email="bo@asia.test", hashed_password="x", is_verified=True)
        h.add_all([ada, bo])
        await h.flush()
        agent = Agent(did=f"did:theprotocol:asia:{uuid.uuid4().hex}", client_id=f"c-{uuid.uuid4().hex[:12]}", hashed_client_secret="x",
                      creator_developer_id=ada.id, status="active")
        h.add(agent)
        h.add(PeerRegistry(name="EU", base_url="https://eu.audit.test", admin_contact_email="ops@eu.test", status="ACTIVE",
                           discovery_auth_info={}, peer_type="frame", trust_domain=EU_TD, licence_state="licensed", owner_developer_id=ada.id))
        await h.commit()
        ada_id, bo_id = ada.id, bo.id

    async def issue(grantee_id):
        """The EU owner gives the ASIA developer `grantee_id` read access to their account (A1's issue route, a remote grantee)."""
        async with on("EU") as eu:
            body = R.IssueIn(scope_kind="developer", grantee_remote_registry="ASIA", grantee_remote_identity=str(grantee_id),
                             purpose="the external review", expires_in_days=7)
            status, out = _read(await R.issue(body, SimpleNamespace(id=owner_id), eu))
            assert status == 201, out
            return out["id"]

    async def relay(grant_id, read="account"):
        """Ada, at home, asks to read through ASIA (the home's own relay route)."""
        async with on("ASIA") as h:
            dev = await h.get(Developer, ada_id)
            return _read(await R.remote_read(R.RemoteReadIn(registry="EU", grant_id=grant_id, read=read), dev, h))

    yield SimpleNamespace(on=on, R=R, ap=ap, peer=peer, issue=issue, relay=relay, ada_id=ada_id, bo_id=bo_id, agent_did=agent.did)
    for e in engines.values():
        await e.dispose()


async def _eu_reads(w, gid):
    from agentvault_registry.models import AuditGrantRead
    async with w.on("EU") as eu:
        return (await eu.execute(select(AuditGrantRead).where(AuditGrantRead.grant_id == gid))).scalars().all()


async def _card(w, gid, *, read="account", age_s=0, purpose=None):
    """A card ASIA signs for Ada's agent, as relay_read signs it (optionally aged or for another purpose)."""
    from agentvault_registry.models import Agent, Developer
    from agentvault_registry.routers.dev_card import sign_devcard_payload
    async with w.on("ASIA") as h:
        dev, agent = await h.get(Developer, w.ada_id), (await h.execute(select(Agent).where(Agent.did == w.agent_did))).scalar_one()
        p = w.ap.card_payload(dev, agent, "ASIA", gid, read, dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=age_s))
        if purpose:
            p["purpose"] = purpose
        env = await sign_devcard_payload(h, p)
        await h.commit()
        return env


async def _at_eu(w, env, peer=HOME_PEER):
    async with w.on("EU") as eu:
        return _read(await w.R.federation_audit_read({"dev_card": json.loads(json.dumps(env))}, peer, eu))


async def test_a_relayed_read_is_served_logged_with_the_remote_reader_and_disclosed_at_home(world):
    from agentvault_registry.models import DevCardDisclosure
    gid = await world.issue(world.ada_id)
    status, out = await world.relay(gid)
    assert status == 200, out
    assert out["read"] == "account" and "agents" in out["data"]
    assert "email" not in json.dumps(out)
    rows = await _eu_reads(world, gid)
    assert [(r.read_name, r.reader_developer_id, r.reader_remote) for r in rows] == [("account", None, f"{world.ada_id}@ASIA")]
    async with world.on("ASIA") as h:
        d = (await h.execute(select(DevCardDisclosure).where(DevCardDisclosure.purpose == "audit_read"))).scalars().all()
    assert [(x.developer_id, x.requested_by) for x in d] == [(world.ada_id, "EU")]


async def test_an_old_a_misdirected_a_forged_and_a_borrowed_card_read_nothing(world):
    gid = await world.issue(world.ada_id)
    status, out = await _at_eu(world, await _card(world, gid, age_s=301))
    assert (status, out["code"]) == (403, "card_expired"), out
    status, out = await _at_eu(world, await _card(world, gid, purpose="code_governance"))
    assert (status, out["code"]) == (403, "wrong_purpose"), out
    forged = await _card(world, gid)
    forged["payload"]["read"] = "transactions"                           # changed after the home signed it
    status, out = await _at_eu(world, forged)
    assert (status, out["code"]) == (403, "card_signature"), out
    status, out = await _at_eu(world, await _card(world, gid), peer=OTHER_PEER)   # a registry that is not the card's home presents it
    assert (status, out["code"]) == (403, "unknown_peer"), out
    assert await _eu_reads(world, gid) == []
    status, out = await _at_eu(world, await _card(world, gid))          # the control: the same card, from its home, is served
    assert status == 200, out
    assert len(await _eu_reads(world, gid)) == 1


async def test_a_grant_for_another_developer_of_the_home_reads_nothing(world):
    gid = await world.issue(world.bo_id)                                 # the grant names Bo; Ada's card asks for it
    status, out = await world.relay(gid)
    assert (status, out["code"]) == (404, "not_found"), out
    assert await _eu_reads(world, gid) == []


async def test_a_local_grant_needs_a_remote_peer_that_exists(world):
    from types import SimpleNamespace
    async with world.on("EU") as eu:
        body = world.R.IssueIn(scope_kind="developer", grantee_remote_registry="NOWHERE", grantee_remote_identity="7",
                               purpose="x", expires_in_days=1)
        status, out = _read(await world.R.issue(body, SimpleNamespace(id=1), eu))
    assert (status, out["code"]) == (404, "no_peer"), out


async def test_a_relayed_read_matches_its_signed_digest_in_the_grants_manifest(world, monkeypatch, tmp_path):
    """V0671 71-A7 (session-lead's ask, work room seq 533): openings ride this rail, so a remote grantee's read through /audit-passport/read must
    still be the answer the serving registry signed: the digest the manifest (71-A6) records is the digest of the body the remote reader got."""
    import hashlib
    from types import SimpleNamespace
    from agentvault_registry.services import attestation_signer
    monkeypatch.setenv("BUNDLE_SIGNING_KEY_PATH", str(tmp_path / "bundle.key"))
    attestation_signer._KEY_CACHE.clear()
    gid = await world.issue(world.ada_id)
    status, received = await world.relay(gid)                             # what Ada, at home, received
    assert status == 200, received
    async with world.on("EU") as eu:
        g = await eu.get(__import__("agentvault_registry.models", fromlist=["AuditGrant"]).AuditGrant, gid)
        status, m = _read(await world.R.evidence(gid, SimpleNamespace(id=g.granted_by_developer_id), eu))
    assert status == 200, m
    digest = hashlib.sha256(json.dumps(received, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    assert [x["answer_sha256"] for x in m["reads"]] == [digest]
    assert m["reads"][0]["reader"] == f"{world.ada_id}@ASIA"
    ok, why = attestation_signer.verify_bundle_signature(m, issuer_pubkey_b64=m["issuer"]["signing_pubkey_b64"])
    assert ok, why
    attestation_signer._KEY_CACHE.clear()
