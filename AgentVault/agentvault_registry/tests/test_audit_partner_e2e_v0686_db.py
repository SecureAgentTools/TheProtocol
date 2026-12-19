"""V0686 86-AG: an audit read across a treaty, end to end. TWO registries in one test on REAL Postgres (the harness of tests/test_audit_remote_read_v0671_db.py):
EU holds the grant and is the host, ASIA is the auditor's home, and each reads the other as a frame of a PARTNER root (peer_type `partner`, verdict
`partner`), with the audit switch of the treaty on. The real route functions run on both sides; only the wire is replaced.

Pinned (86-AG's list):
  - a grant to an auditor of the partner root is issued only while the switch is on, carries the stamp {home_root, host_root, treaty, governing_policy},
    and a read under it is served, logged with the reader and the SAME stamp, disclosed at the home, and named in the signed manifest (the grant block
    and the read's leaf); an older read without a stamp is listed exactly as before;
  - the card's own home name may differ from this registry's row for it (a partner row stands in by trust domain), and the card is checked against that
    row's published keys: the same card checked against another key is refused, and so is a card presented by an OPERATOR of the partner's frame;
  - the switch not on, with the grant live: the relay is refused at the home's own edge BEFORE any disclosure row is written or card signed, a card
    sent anyway is refused at the host's edge, nothing is read or logged, and nothing is revoked (the grant says it is paused and why);
  - the switch `closing` or a draining treaty: the grant that is open is still served, a new one is refused (the sentence says why);
  - a code passport still refuses the same partner row (the lane is the audit lane's alone);
  - the independent read's findings: a grant with no stamp, or a frame-wide one, is never read by a presenter from a partner root; the treaty's own
    state (EU's opt-in row, before the licence cycle copies it to the peer rows) decides what an open grant reads: active and draining before the
    sunset serve, past the sunset and severed refuse (a new grant is refused while draining: the act DB tests, which run the real stamp); the home refuses, writing and signing nothing, once the
    sever deactivated the partner's rows.

Skipped unless CODE_PASSPORT_TEST_DB (EU) and CODE_PASSPORT_HOME_TEST_DB (the home) name throwaway databases it may WIPE.
"""
from __future__ import annotations

import base64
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

HOME_TD, EU_TD, ROOT = "asia.partner.test", "eu.host.test", "partner-root.test"
HOME_PEER = f"spiffe://{HOME_TD}/service/registry"
ROW = "asia-registry"           # EU's own name for the partner's frame; the card says "ASIA"
SWITCH = "TREATY_AUDIT_GRANTS_MODE"
STAMP = {"home_root": ROOT, "host_root": "genesis.host.test", "treaty": "ab" * 32, "governing_policy": "host_frame"}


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
    from agentvault_registry.models import Agent, Developer, FederationPartnerOptIn, PeerRegistry
    from agentvault_registry.routers import audit_grants as R
    from agentvault_registry.routers import registry_card as RC
    from agentvault_registry.services import audit_grants as ag
    from agentvault_registry.services import audit_passport as ap
    from agentvault_registry.services import exchange_passport as xp
    from agentvault_registry.services import treaty_stamp

    monkeypatch.setenv("AUDIT_GRANTS_MODE", "on")
    monkeypatch.setenv("FEDERATION_LICENCE_MODE", "enforce")
    monkeypatch.setenv(SWITCH, "on")
    monkeypatch.setattr(ag, "_notice", lambda *a, **k: None)

    async def stamp(db, peer):
        return dict(STAMP)
    monkeypatch.setattr(treaty_stamp, "for_partner_frame", stamp)       # the certificates are held by test_audit_partner_act_v0686_db.py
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

    peer = {"spiffe": HOME_PEER, "jwks": None}
    sent = []

    async def send(db, registry, body):                                  # ASIA -> EU, as the federation lane carries it
        assert registry == "EU", registry
        sent.append(body)
        async with on("EU") as eu:
            return _read(await R.federation_audit_read(json.loads(json.dumps(body)), peer["spiffe"], eu))

    async def fetch_home_jwks(db, home, *, force=False):                 # EU -> ASIA: the keys EU holds for the home it bound the card to
        assert home in ("ASIA", ROW), home
        if peer["jwks"] is not None:
            return peer["jwks"]
        async with on("ASIA") as h:
            return json.loads((await RC.get_well_known_registry_jwks(db=h)).body)["keys"]

    monkeypatch.setattr(ap, "send", send)
    monkeypatch.setattr(xp, "fetch_home_jwks", fetch_home_jwks)
    monkeypatch.setattr(xp, "_JWKS_CACHE", {})

    async with on("EU") as eu:
        owner = Developer(name="eu-owner", email="owner@eu.test", hashed_password="x", is_verified=True)
        eu.add(owner)
        await eu.flush()
        eu.add(PeerRegistry(name=ROW, base_url="https://asia.partner.test", admin_contact_email="ops@asia.test", status="ACTIVE",
                            discovery_auth_info={}, peer_type="partner", trust_domain=HOME_TD, licence_state="partner", partner_root=ROOT,
                            owner_developer_id=owner.id))
        eu.add(Agent(did=f"did:theprotocol:eu:{uuid.uuid4().hex}", client_id=f"c-{uuid.uuid4().hex[:12]}", hashed_client_secret="x",
                     creator_developer_id=owner.id, status="active"))
        eu.add(FederationPartnerOptIn(partner_trust_domain=ROOT, partner_genesis_hash="cd" * 32, opted_in_by=owner.id))   # EU's own opt-in: the treaty
        await eu.commit()
        owner_id = owner.id
    async with on("ASIA") as h:
        ada = Developer(name="ada-account", display_name="Ada", email="ada@asia.test", hashed_password="x", is_verified=True)
        h.add(ada)
        await h.flush()
        agent = Agent(did=f"did:theprotocol:asia:{uuid.uuid4().hex}", client_id=f"c-{uuid.uuid4().hex[:12]}", hashed_client_secret="x",
                      creator_developer_id=ada.id, status="active")
        h.add(agent)
        h.add(PeerRegistry(name="EU", base_url="https://eu.host.test", admin_contact_email="ops@eu.test", status="ACTIVE",
                           discovery_auth_info={}, peer_type="partner", trust_domain=EU_TD, licence_state="partner", partner_root="host-root.test",
                           owner_developer_id=ada.id))
        await h.commit()
        ada_id = ada.id

    async def issue(**over):
        async with on("EU") as eu:
            body = R.IssueIn(**{"scope_kind": "developer", "grantee_remote_registry": ROW, "grantee_remote_identity": str(ada_id),
                                "purpose": "the external review", "expires_in_days": 7, **over})
            return _read(await R.issue(body, SimpleNamespace(id=owner_id), eu))

    async def relay(grant_id, read="account"):
        async with on("ASIA") as h:
            dev = await h.get(Developer, ada_id)
            return _read(await R.remote_read(R.RemoteReadIn(registry="EU", grant_id=grant_id, read=read), dev, h))

    async def set_eu_row(**cols):
        async with on("EU") as eu:
            row = (await eu.execute(select(PeerRegistry).where(PeerRegistry.name == ROW))).scalar_one()
            for k, v in cols.items():
                setattr(row, k, v)
            await eu.commit()

    async def set_optin(**cols):                                         # the treaty's own state on EU: draining, severed
        async with on("EU") as eu:
            row = (await eu.execute(select(FederationPartnerOptIn).order_by(FederationPartnerOptIn.id.desc()))).scalars().first()
            for k, v in cols.items():
                setattr(row, k, v)
            await eu.commit()

    yield SimpleNamespace(on=on, R=R, ap=ap, peer=peer, issue=issue, relay=relay, set_eu_row=set_eu_row, set_optin=set_optin, sent=sent, ada_id=ada_id,
                          owner_id=owner_id, agent_did=agent.did)
    for e in engines.values():
        await e.dispose()


async def _eu_reads(w, gid):
    from agentvault_registry.models import AuditGrantRead
    async with w.on("EU") as eu:
        return (await eu.execute(select(AuditGrantRead).where(AuditGrantRead.grant_id == gid))).scalars().all()


async def _disclosures(w):
    from agentvault_registry.models import DevCardDisclosure
    async with w.on("ASIA") as h:
        return (await h.execute(select(DevCardDisclosure).where(DevCardDisclosure.purpose == "audit_read"))).scalars().all()


async def _grant(w, gid):
    from agentvault_registry.models import AuditGrant
    async with w.on("EU") as eu:
        return await eu.get(AuditGrant, gid)


async def _card(w, gid, *, read="account"):
    from agentvault_registry.models import Agent, Developer
    from agentvault_registry.routers.dev_card import sign_devcard_payload
    async with w.on("ASIA") as h:
        dev, agent = await h.get(Developer, w.ada_id), (await h.execute(select(Agent).where(Agent.did == w.agent_did))).scalar_one()
        p = w.ap.card_payload(dev, agent, "ASIA", gid, read, dt.datetime.now(dt.timezone.utc))
        env = await sign_devcard_payload(h, p)
        await h.commit()
        return env


async def _at_eu(w, env, peer=HOME_PEER):
    async with w.on("EU") as eu:
        return _read(await w.R.federation_audit_read({"dev_card": json.loads(json.dumps(env))}, peer, eu))


# ---------------------------------------------------------------------------------------------------------------------

async def test_a_read_across_the_treaty_is_served_stamped_logged_disclosed_and_named_in_the_manifest(world, monkeypatch, tmp_path):
    from agentvault_registry.services import attestation_signer
    monkeypatch.setenv("BUNDLE_SIGNING_KEY_PATH", str(tmp_path / "bundle.key"))
    attestation_signer._KEY_CACHE.clear()
    status, out = await world.issue()
    assert status == 201, out
    gid = out["id"]
    assert out["cross_root"] == STAMP and out["other_network"] == ROOT and out["paused"] is False
    status, got = await world.relay(gid)
    assert status == 200 and got["read"] == "account" and "email" not in json.dumps(got), got
    rows = await _eu_reads(world, gid)
    assert [(r.read_name, r.reader_remote, r.cross_root) for r in rows] == [("account", f"{world.ada_id}@{ROW}", STAMP)]
    assert [(d.developer_id, d.requested_by) for d in await _disclosures(world)] == [(world.ada_id, "EU")]
    # the manifest names the treaty on the grant and on the read, and still verifies
    from types import SimpleNamespace
    async with world.on("EU") as eu:
        g = await eu.get(__import__("agentvault_registry.models", fromlist=["AuditGrant"]).AuditGrant, gid)
        status, m = _read(await world.R.evidence(gid, SimpleNamespace(id=g.granted_by_developer_id), eu))
    assert status == 200, m
    assert m["grant"]["cross_root"] == STAMP and m["reads"][0]["cross_root"] == STAMP
    ok, why = attestation_signer.verify_bundle_signature(m, issuer_pubkey_b64=m["issuer"]["signing_pubkey_b64"])
    assert ok, why
    attestation_signer._KEY_CACHE.clear()


async def test_a_grant_to_an_auditor_of_this_network_has_no_stamp_in_its_manifest(world, monkeypatch, tmp_path):
    """The old shape, byte for byte: a manifest of a grant without a stamp has no cross_root key, on the grant or on a read."""
    from types import SimpleNamespace
    from agentvault_registry.models import AuditGrant, AuditGrantRead, PeerRegistry
    from agentvault_registry.services import attestation_signer
    monkeypatch.setenv("BUNDLE_SIGNING_KEY_PATH", str(tmp_path / "bundle.key"))
    attestation_signer._KEY_CACHE.clear()
    await world.set_eu_row(peer_type="frame", licence_state="licensed")        # the same peer, now a frame of this network
    status, out = await world.issue()
    assert status == 201 and "cross_root" not in out, out
    async with world.on("EU") as eu:
        g = await eu.get(AuditGrant, out["id"])
        eu.add(AuditGrantRead(grant_id=g.id, read_name="account", endpoint="e", params_sha256="0" * 64, rows_returned=1, reader_remote="x@y",
                              answer_sha256="1" * 64))
        await eu.commit()
        status, m = _read(await world.R.evidence(g.id, SimpleNamespace(id=g.granted_by_developer_id), eu))
    assert status == 200 and "cross_root" not in m["grant"] and all("cross_root" not in r for r in m["reads"]), m
    attestation_signer._KEY_CACHE.clear()


async def test_the_card_may_name_its_home_unlike_this_registrys_row_but_is_checked_against_that_rows_keys(world):
    status, out = await world.issue()
    gid = out["id"]
    env = await _card(world, gid)
    assert env["payload"]["home_registry"] == "ASIA" and ROW != "ASIA"
    status, got = await _at_eu(world, env)
    assert status == 200, got
    # the same card, the keys that row publishes being another's: refused, nothing more is logged
    from cryptography.hazmat.primitives.asymmetric import ed25519
    other = ed25519.Ed25519PrivateKey.generate().public_key().public_bytes_raw()
    async with world.on("ASIA") as h:
        from agentvault_registry.routers import registry_card as RC
        keys = json.loads((await RC.get_well_known_registry_jwks(db=h)).body)["keys"]
    world.peer["jwks"] = [{**k, "x": base64.urlsafe_b64encode(other).rstrip(b"=").decode()} for k in keys]
    status, got = await _at_eu(world, await _card(world, gid))
    assert (status, got["code"]) == (403, "card_signature"), got
    assert len(await _eu_reads(world, gid)) == 1


async def test_an_operator_of_the_partners_frame_and_a_row_typed_frame_with_a_partner_verdict_read_nothing(world):
    status, out = await world.issue()
    gid = out["id"]
    for kind in ("cloud_operator", "frame", "discovered"):
        await world.set_eu_row(peer_type=kind)
        status, got = await _at_eu(world, await _card(world, gid))
        assert status == 403, (kind, got)
    assert await _eu_reads(world, gid) == []
    await world.set_eu_row(peer_type="partner")
    status, got = await _at_eu(world, await _card(world, gid))      # the control: the partner's own row, served
    assert status == 200, got


@pytest.mark.parametrize("mode", [None, "off", "weird"])
async def test_with_the_switch_not_on_a_live_grant_reads_nothing_and_is_not_revoked(world, monkeypatch, mode):
    status, out = await world.issue()
    gid = out["id"]
    assert (await world.relay(gid))[0] == 200
    before = len(await _disclosures(world))
    card = await _card(world, gid)                                      # signed while the switch was on
    if mode is None:
        monkeypatch.delenv(SWITCH)
    else:
        monkeypatch.setenv(SWITCH, mode)
    world.sent.clear()
    status, got = await world.relay(gid)                                 # at the home's own edge: no card signed, no disclosure, nothing sent
    assert (status, got["code"]) == (403, "partner_root"), got
    assert len(await _disclosures(world)) == before and world.sent == []
    status, got = await _at_eu(world, card)                              # and at the host's edge, whoever sends a card
    assert (status, got["code"]) == (403, "partner_root"), got
    assert len(await _eu_reads(world, gid)) == 1
    g = await _grant(world, gid)
    assert g.revoked_at is None, "a switch that is not on revoked a grant"
    from agentvault_registry.services import audit_grants as ag
    view = ag.public(g)
    assert view["paused"] is True and "nothing was revoked" in view["paused_why"] and view["state"] == "live"
    monkeypatch.setenv(SWITCH, "on")                                     # switched on again: the same grant reads on
    assert (await world.relay(gid))[0] == 200


@pytest.mark.parametrize("how", ["closing", "draining", "both"])
async def test_a_grant_that_is_open_reads_on_while_the_switch_closes_or_the_treaty_drains_and_no_new_one_opens(world, monkeypatch, how):
    status, out = await world.issue()
    gid = out["id"]
    async with world.on("EU") as eu:                                     # the grant is older than ten minutes
        from agentvault_registry.models import AuditGrant
        g = await eu.get(AuditGrant, gid)
        g.created_at = dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=11)
        await eu.commit()
    if how in ("closing", "both"):
        monkeypatch.setenv(SWITCH, "closing")
    if how in ("draining", "both"):
        await world.set_eu_row(licence_state="draining")
    status, got = await world.relay(gid)
    assert status == 200, got
    status, got = await world.issue(grantee_remote_identity="someone-else")
    assert status == 403 and got["code"] in ("partner_root", "treaty_draining"), got
    assert "read on until they end" in got["detail"] or "read on until they end" in json.dumps(got), got


async def test_a_code_passport_still_refuses_the_partner_row_whatever_the_audit_switch_says(world):
    from agentvault_registry.services import code_passport as cp
    async with world.on("EU") as eu:
        rows = await cp._peer_rows(eu)
        bound, refusal = cp.bind_home(rows, HOME_PEER, ROW, "enforce")
        assert bound is None and refusal[:2] == (403, "partner_root"), refusal       # the card names the row: the partner refusal, as before
        bound, refusal = cp.bind_home(rows, HOME_PEER, "ASIA", "enforce")
        assert bound is None and refusal[0] == 403, refusal                           # the card names its own home: the frame stand-in does not cover a partner
        bound, refusal = cp.bind_home(rows, HOME_PEER, "ASIA", "enforce", lane="audit-passport", partner_audit=True)
        assert refusal is None and bound["name"] == ROW


async def test_a_frame_wide_grant_never_goes_to_the_partners_auditor_even_with_the_second_factor(world, monkeypatch):
    from agentvault_registry.services import audit_grants as ag

    async def presence(db, actor, body):
        return "totp"
    monkeypatch.setattr(ag, "_frame_presence", presence)
    for scope in ("frame_money", "frame_compliance"):
        status, got = await world.issue(scope_kind=scope)
        assert status == 403 and got["code"] == "partner_frame_scope", (scope, got)
    async with world.on("EU") as eu:
        assert (await eu.execute(text("SELECT count(*) FROM audit_grants"))).scalar() == 0


# ---------------------------------------------------------------------------------------------------------------------
# what the independent read found
# ---------------------------------------------------------------------------------------------------------------------

async def _insert_grant(w, scope="developer", stamp=None):
    """A grant written straight into EU's table, to the partner's frame, as one that predates the treaty or was written by hand would be."""
    from agentvault_registry.models import AuditGrant
    from agentvault_registry.services import audit_grants as ag
    gid = ag.new_id()
    async with w.on("EU") as eu:
        eu.add(AuditGrant(id=gid, scope_kind=scope, scope_ref=str(w.owner_id), grantee_remote_registry=ROW, grantee_remote_trust_domain=HOME_TD,
                          grantee_remote_identity=str(w.ada_id), purpose="the review", granted_by_developer_id=w.owner_id,
                          expires_at=dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=3), cross_root=stamp))
        await eu.commit()
    return gid


@pytest.mark.parametrize("scope", ["developer", "organization", "frame_money", "frame_compliance"])
async def test_a_grant_with_no_stamp_is_never_read_by_a_presenter_from_a_partner_root(world, scope):
    gid = await _insert_grant(world, scope)
    status, got = await _at_eu(world, await _card(world, gid))
    assert (status, got["code"]) == (403, "partner_root"), got
    assert await _eu_reads(world, gid) == []


async def test_a_grant_whose_stamp_is_an_empty_object_is_no_stamped_grant(world):
    gid = await _insert_grant(world, "developer", stamp={})
    status, got = await _at_eu(world, await _card(world, gid))
    assert (status, got["code"]) == (403, "partner_root"), got
    assert await _eu_reads(world, gid) == []


@pytest.mark.parametrize("scope", ["frame_money", "frame_compliance"])
async def test_a_frame_wide_grant_is_never_read_by_a_presenter_from_a_partner_root_even_when_it_carries_a_stamp(world, scope):
    gid = await _insert_grant(world, scope, stamp=dict(STAMP))
    status, got = await _at_eu(world, await _card(world, gid))
    assert (status, got["code"]) == (403, "partner_root"), got
    assert await _eu_reads(world, gid) == []


async def test_a_revoked_grant_still_reads_as_revoked_to_a_presenter_from_a_partner_root(world):
    status, out = await world.issue()
    gid = out["id"]
    async with world.on("EU") as eu:
        from agentvault_registry.models import AuditGrant
        (await eu.get(AuditGrant, gid)).revoked_at = dt.datetime.now(dt.timezone.utc)
        await eu.commit()
    status, got = await _at_eu(world, await _card(world, gid))
    assert (status, got["code"]) == (403, "revoked"), got


async def test_the_treaty_decides_what_an_open_grant_reads_by_its_own_state_before_the_licence_cycle_copies_it(world):
    """The peer row's verdict says `partner` throughout: only EU's opt-in row (the treaty's own state) moves."""
    status, out = await world.issue()
    gid = out["id"]
    assert (await world.relay(gid))[0] == 200                              # active
    now = dt.datetime.now(dt.timezone.utc)
    await world.set_optin(drain_started_at=now - dt.timedelta(seconds=30), drain_reason="withdrawn", drain_sunset_seconds=7200)
    assert (await world.relay(gid))[0] == 200                              # draining, the sunset not yet reached: an open grant reads on
    await world.set_optin(drain_started_at=now - dt.timedelta(hours=3))     # the sunset (two hours) has passed, the cycle has not run
    status, got = await world.relay(gid)
    assert (status, got["code"]) == (403, "treaty_ended"), got
    reads = len(await _eu_reads(world, gid))
    await world.set_optin(drain_started_at=None, drain_reason=None, drain_sunset_seconds=None, withdrawn_at=now, severed_at=now)
    status, got = await world.relay(gid)
    assert (status, got["code"]) == (403, "treaty_ended"), got              # severed
    assert len(await _eu_reads(world, gid)) == reads


async def test_after_the_sever_deactivated_the_partners_rows_the_home_still_refuses_before_it_writes_or_signs_anything(world):
    status, out = await world.issue()
    gid = out["id"]
    before = len(await _disclosures(world))
    async with world.on("ASIA") as h:                                      # ASIA's view of EU, after a sever: the row is INACTIVE
        from agentvault_registry.models import PeerRegistry
        (await h.execute(select(PeerRegistry).where(PeerRegistry.name == "EU"))).scalar_one().status = "INACTIVE"
        await h.commit()
    world.sent.clear()
    status, got = await world.relay(gid)
    assert (status, got["code"]) == (403, "partner_root"), got
    assert len(await _disclosures(world)) == before and world.sent == [], "a card was signed, disclosed or sent for a treaty that has ended"
