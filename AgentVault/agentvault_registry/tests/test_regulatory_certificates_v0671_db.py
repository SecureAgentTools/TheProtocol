"""V0671 71-RG2 (order gwo_ac1ba35317820342333b06a5; DESIGN_2026-11-21_REGULATOR_FRAME_AUDITOR_RAIL.md section 3.2, revision 2 points 2 to 5 and 10):
regulatory certificates between TWO registries on REAL Postgres. EU is the regulator frame (its frame licence carries the role claim, signed by a
test genesis), ASIA the certified frame (it holds a passing verdict about EU's licence on EU's peer row, as the licence sync writes it). The real
service functions and route functions run on both sides; only the wire between them is replaced, by a call into the other registry's own route.

Pinned (the design's row R2: "a certificate outside the claim is invalid; a withdrawn one leaves the card", two registries):
  - an approval the official decided WITH presence, naming the facts' sha256, becomes a certificate: signed with EU's licence key (a compact JWS
    with its own typ, under the card's string cap), delivered, verified and held by ASIA, and on ASIA's card; the approval is consumed once;
  - a certificate outside the claim, an approval without presence, and an approval for other facts issue nothing and consume nothing;
  - ASIA refuses a certificate presented by a registry that is not its regulator, one forged after signing, and one from a regulator whose
    licence it holds no passing verdict about;
  - a withdrawal goes on EU's signed list, is pushed to ASIA, and the certificate leaves ASIA's card.

Skipped unless CODE_PASSPORT_TEST_DB (EU) and CODE_PASSPORT_HOME_TEST_DB (ASIA) name throwaway databases it may WIPE.
"""
from __future__ import annotations

import contextlib
import copy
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

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402
from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

GTD, EU_TD, ASIA_TD, OTHER_TD = "genesis.cert.test", "eu.cert.test", "asia.cert.test", "elsewhere.cert.test"
EU_PEER, OTHER_PEER = f"spiffe://{EU_TD}/service/registry", f"spiffe://{OTHER_TD}/service/registry"
BINDING_SHA = "b" * 64
ORG = "org-regulator"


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
async def world(monkeypatch, request):
    from types import SimpleNamespace
    from agentvault_registry import models
    from agentvault_registry.routers import regulatory_certificates as R
    from agentvault_registry.services import federation_licence as fl
    from agentvault_registry.services import regulatory_certificates as rc

    monkeypatch.setenv("REGULATOR_ROLE_ENABLED", "true")
    monkeypatch.setenv("REGULATORY_CERTIFICATES_MODE", "shadow")
    monkeypatch.setenv("REGULATOR_ORGANIZATION_ID", ORG)
    monkeypatch.setenv("FEDERATION_GENESIS_TRUST_DOMAIN", GTD)
    engines = {"EU": await _fresh(EU_DB), "ASIA": await _fresh(HOME_DB)}
    makers = {k: async_sessionmaker(e, expire_on_commit=False) for k, e in engines.items()}
    tds = {"EU": EU_TD, "ASIA": ASIA_TD}
    stack = []

    @contextlib.asynccontextmanager
    async def on(name):
        # V0679 79-OPC: each frame also answers to its own name (REGISTRY_NAME, as on production), the name its certificate's subject carries
        stack.append((os.environ.get("SPIRE_TRUST_DOMAIN"), os.environ.get("REGISTRY_NAME")))
        os.environ["SPIRE_TRUST_DOMAIN"] = tds[name]
        os.environ["REGISTRY_NAME"] = name
        try:
            async with makers[name]() as s:
                yield s
        finally:
            for key, prev in zip(("SPIRE_TRUST_DOMAIN", "REGISTRY_NAME"), stack.pop()):
                if prev is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = prev

    peer = {"spiffe": EU_PEER}

    async def send(db, peer_name, path, body):                       # EU -> ASIA, as the federation lane carries it
        assert peer_name == "ASIA", peer_name
        async with on("ASIA") as a:
            fn = R.receive_withdrawals if path.endswith("/withdrawals") else R.receive
            return _read(await fn(json.loads(json.dumps(body)), peer["spiffe"], a))
    monkeypatch.setattr(rc, "send", send)

    # the network: a genesis signs EU's frame licence with the regulator role
    gpriv = Ed25519PrivateKey.generate()
    gjwk = fl.public_jwk_of(gpriv)
    root_payload = fl.build_payload(type_="genesis", sub={"trust_domain": GTD, "name": "Genesis"},
                                    iss={"trust_domain": GTD, "name": "Genesis", "kid": fl.jwk_thumbprint(gjwk), "licence": None},
                                    plan="genesis", network=GTD, key=gjwk)
    root_jws = fl.sign_jws(root_payload, gpriv, kid=fl.jwk_thumbprint(gjwk))
    async with on("EU") as eu:
        key_row, _priv = await fl.get_or_create_key(eu)
        lic = fl.build_payload(type_="frame", sub={"trust_domain": EU_TD, "name": "EU regulator", "key": key_row.public_jwk},
                               iss={"trust_domain": GTD, "name": "Genesis", "kid": fl.jwk_thumbprint(gjwk), "licence": fl.licence_hash(root_jws)},
                               plan="government", network=GTD, key=key_row.public_jwk)
        lic["roles"] = {"regulator": {"kind": "public_authority", "jurisdictions": ["DE"], "domains": ["financial"], "authority": "A (test)",
                                      "binding": {"domain": "regulator.example.org", "sha256": BINDING_SHA}}}
        if getattr(request, "param", None) == "demonstration":       # V0674 74-DM: the genesis marks this regulator a demonstration
            lic["roles"]["regulator"]["demonstration"] = True
        eu_licence = fl.sign_jws(lic, gpriv, kid=fl.jwk_thumbprint(gjwk))
        await fl.store_cert(eu, fl.load_cert(eu_licence), role="held")
        official = models.Developer(name="official", email="official@eu.test", hashed_password="x", is_verified=True)
        eu.add(official)
        await eu.flush()
        eu.add(models.Organization(id=ORG, name="The Authority", slug="authority", owner_id=official.id, is_active=True, settings={}))
        await eu.flush()
        eu.add(models.OrganizationMember(id="om-official", organization_id=ORG, developer_id=official.id, role="owner", is_active=True))
        agent = models.Agent(did=f"did:theprotocol:eu:{uuid.uuid4().hex}", client_id=f"c-{uuid.uuid4().hex[:10]}", hashed_client_secret="x",
                             creator_developer_id=official.id, status="active")
        eu.add(agent)
        eu.add(models.PeerRegistry(name="ASIA", base_url="https://asia.cert.test", admin_contact_email="ops@asia.test", status="ACTIVE",
                                   discovery_auth_info={}, peer_type="frame", trust_domain=ASIA_TD, licence_state="licensed",
                                   owner_developer_id=official.id))
        conv = models.Conversation(id=str(uuid.uuid4()), kind="room", created_by_ptype="developer", created_by_id=str(official.id))
        eu.add(conv)
        await eu.commit()
        official_id, agent_did, conv_id = official.id, agent.did, conv.id
    async with on("ASIA") as a:
        owner = models.Developer(name="asia-admin", email="admin@asia.test", hashed_password="x", is_verified=True)
        a.add(owner)
        await a.flush()
        a.add(models.PeerRegistry(name="EU", base_url="https://eu.cert.test", admin_contact_email="ops@eu.test", status="ACTIVE",
                                  discovery_auth_info={}, peer_type="frame", trust_domain=EU_TD, licence_state="licensed",
                                  licence_hash=fl.licence_hash(eu_licence), owner_developer_id=owner.id))
        await a.commit()

    def facts(**over):
        now = dt.datetime.now(dt.timezone.utc)
        f = {"kind": rc.KIND, "subject": {"trust_domain": ASIA_TD, "name": "ASIA"},
             "regulator": {"trust_domain": EU_TD, "licence_hash": fl.licence_hash(eu_licence), "binding_sha256": BINDING_SHA},
             "permitted_actions": ["fiat.lane"], "jurisdiction": "DE", "domain": "financial",
             "issued_at": now.isoformat(), "expires_at": (now + dt.timedelta(days=90)).isoformat(), "co_hosted": True}
        f.update(over)
        return f

    async def approval(f, *, presence="totp", artifact=None):
        """The official decided an approval card naming these facts' sha256 (as the approval rail records a decision)."""
        now = dt.datetime.now(dt.timezone.utc)
        aid = "apr_" + uuid.uuid4().hex
        async with on("EU") as eu:
            eu.add(models.ChatApproval(id=aid, conversation_id=conv_id, org_id=ORG, requester_agent_did=agent_did, client_ref=aid[-12:],
                                       title="Certify ASIA", artifact_sha256=artifact or rc.facts_digest(f), production_impact=True,
                                       facts={"title": "Certify ASIA"}, facts_digest="0" * 64, status="approved",
                                       expires_at=now + dt.timedelta(hours=1), decided_at=now, decided_by_developer_id=official_id,
                                       decided_by_role="owner", presence_method=presence))
            await eu.commit()
        return aid

    async def issue(f, aid):
        async with on("EU") as eu:
            return _read(await R.issue(R.IssueIn(approval_id=aid, facts=f), SimpleNamespace(did=agent_did), eu))

    yield SimpleNamespace(on=on, R=R, rc=rc, fl=fl, models=models, peer=peer, facts=facts, approval=approval, issue=issue,
                          eu_licence=eu_licence)
    for e in engines.values():
        await e.dispose()


async def _held(w):
    async with w.on("ASIA") as a:
        return (await a.execute(select(w.models.HeldCertificate))).scalars().all(), await w.rc.card_certificates(a)


async def _approval(w, aid):
    async with w.on("EU") as eu:
        return await eu.get(w.models.ChatApproval, aid)


async def test_a_presence_approved_certificate_is_signed_delivered_held_and_on_the_card(world):
    f = world.facts()
    aid = await world.approval(f)
    status, out = await world.issue(f, aid)
    assert status == 201, out
    assert out["delivered_at"] and out["delivery_error"] is None
    header, payload, _si, _sig = world.fl.parse_jws(out["certificate"])
    assert header["typ"] == world.rc.TYP and payload["decided_by_role"] == "owner" and "official" not in json.dumps(payload)
    assert len(out["certificate"]) < world.fl.MAX_JWS_LEN
    held, card = await _held(world)
    assert [h.hash for h in held] == [out["hash"]] and card == [out["certificate"]]
    assert (await _approval(world, aid)).consumed_act == world.rc.ACT_LABEL


async def test_outside_the_claim_without_presence_or_for_other_facts_nothing_is_issued_or_consumed(world):
    f = world.facts(jurisdiction="FR")
    aid = await world.approval(f)
    status, out = await world.issue(f, aid)
    assert (status, out["code"]) == (403, "outside_the_claim"), out
    f = world.facts()
    aid2 = await world.approval(f, presence=None)
    status, out = await world.issue(f, aid2)
    assert (status, out["code"]) == (409, "no_presence"), out
    aid3 = await world.approval(f, artifact="c" * 64)
    status, out = await world.issue(f, aid3)
    assert (status, out["code"]) == (409, "approval"), out
    for a in (aid, aid2, aid3):
        assert (await _approval(world, a)).consumed_at is None
    async with world.on("EU") as eu:
        assert (await eu.execute(select(world.models.IssuedCertificate))).scalars().all() == []
    assert (await _held(world))[0] == []


async def test_the_certified_frame_refuses_a_stranger_a_forgery_and_a_regulator_it_holds_no_passing_verdict_about(world):
    f = world.facts()
    status, out = await world.issue(f, await world.approval(f))
    assert status == 201, out
    async with world.on("EU") as eu:
        held_licence = (await world.fl.get_cert(eu, "held")).jws
    body = {"certificate": out["certificate"], "licence": held_licence}
    async with world.on("ASIA") as a:
        await a.execute(text("DELETE FROM held_certificates"))
        await a.commit()
        st, o = _read(await world.R.receive(copy.deepcopy(body), OTHER_PEER, a))
        assert (st, o["code"]) == (403, "not_its_regulator"), o
        h, p, s = out["certificate"].split(".")
        payload = json.loads(world.fl._b64u_dec(p))
        payload["permitted_actions"] = ["fiat.lane", "staking.rewards"]          # changed after EU signed it
        forged = ".".join([h, world.fl._b64u(world.rc.canonical(payload)), s])
        st, o = _read(await world.R.receive({"certificate": forged, "licence": held_licence}, EU_PEER, a))
        assert st == 403 and o["code"] in ("signature", "malformed"), o
        peer = (await a.execute(select(world.models.PeerRegistry).where(world.models.PeerRegistry.name == "EU"))).scalar_one()
        peer.licence_state = "revoked"
        await a.commit()
        st, o = _read(await world.R.receive(copy.deepcopy(body), EU_PEER, a))
        assert (st, o["code"]) == (403, "licence"), o
    assert (await _held(world))[0] == []


async def test_a_withdrawn_certificate_goes_on_the_signed_list_and_leaves_the_card(world):
    f = world.facts()
    status, out = await world.issue(f, await world.approval(f))
    assert status == 201, out
    async with world.on("EU") as eu:
        st, o = _read(await world.R.withdraw(out["hash"], world.R.WithdrawIn(reason="drift at a cut"), None, eu))
        assert st == 200 and o["withdrawn_at"], o
        st, lst = _read(await world.R.withdrawals(eu))
    _h, doc, _si, _sig = world.fl.parse_jws(lst["list"])
    assert [w["hash"] for w in doc["withdrawn"]] == [out["hash"]]
    held, card = await _held(world)
    assert held[0].withdrawn_at is not None and card == []


def test_the_card_schema_knows_the_field_in_both_copies():
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[1] / "src" / "agentvault_registry"
    for p in (root / "static_schemas" / "registry_card_v0.6.schema.json",
              root / "static" / "new_registry_frontend" / "src" / "assets" / "docs" / "specs" / "registry-card-v0.6.schema.json"):
        field = json.loads(p.read_text())["properties"]["compliance"]["properties"]["regulatory_certificates"]
        assert field["maxItems"] == 10 and field["items"]["maxLength"] == 2047
