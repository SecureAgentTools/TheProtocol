"""V0679 79-OPD (order gwo_7ed3233c51014be7e22f9b26; DESIGN_2026-11-29_OPERATOR_CERTIFICATES.md option A, section 5 steps 2 to 6, the lead's
rulings: no separate relay switch, no issue-side existence check): a cloud operator receives a regulator's certificate THROUGH ITS PARENT, on
THREE REAL PostgreSQL databases. ROSA is the regulator frame (a test genesis signs its frame licence with the role claim), EU the parent frame
(it holds a passing verdict about Rosa's licence on Rosa's peer row, and issued amsterdam's operator licence), AMSTERDAM the cloud operator
(it holds the genesis root and its own operator licence, and holds Rosa only as a discovered row, as on production). The real service and
route functions run on all three; only the wire is replaced, by a call into the other registry's own route as the caller's SVID.

Pinned:
  - a certificate of kind `operator` goes to the parent on the relay path, the parent checks its regulator as a frame checks its own and that
    the subject is its active operator, forwards it with the genesis's signed list, and the operator verifies it from signed documents and
    holds it; the parent holds nothing; a redelivery holds nothing twice; the operator's card carries it, the parent's does not;
  - the parent refuses an operator it did not license, a suspended licence, an inactive row, a certificate not for an operator, and a
    presenter that is not the regulator; with its own mode off it answers 404 (no separate relay switch);
  - the operator refuses a sibling operator presenting, a list not signed by the root, a stale list, the regulator's licence suspended on the
    list, an expired certificate, and a certificate for another operator; each holds nothing;
  - a withdrawal reaches the operator through the parent, and 79-CDW's poll on the operator pulls the list through the parent;
  - inert: with the operator's mode unset the relay reaches it, it answers 404, Rosa records the error, and nothing is held anywhere;
  - the facts' subject kind is frame or operator, and an operator is named.

RED before: there is no relay path, no from-parent path, and no subject kind. Skipped unless CODE_PASSPORT_TEST_DB (Rosa),
CODE_PASSPORT_HOME_TEST_DB (EU) and ORGS_TEST_DB (amsterdam) name throwaway databases it may WIPE.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
import uuid
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

DBS = {"ROSA": os.environ.get("CODE_PASSPORT_TEST_DB"), "EU": os.environ.get("CODE_PASSPORT_HOME_TEST_DB"), "AMS": os.environ.get("ORGS_TEST_DB")}
if not all(DBS.values()):
    pytest.skip("needs three REAL Postgres databases it may wipe: set CODE_PASSPORT_TEST_DB, CODE_PASSPORT_HOME_TEST_DB and ORGS_TEST_DB. "
                "Skipped, never silently passed.", allow_module_level=True)

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker  # noqa: E402

from tests.test_regulatory_certificates_v0671_db import _fresh, _read  # noqa: E402  (71-RG2's helpers)

pytestmark = pytest.mark.asyncio

GTD, ROSA_TD, EU_TD = "genesis.opr.test", "rosa.opr.test", "eu.opr.test"
SVID = {"ROSA": f"spiffe://{ROSA_TD}/service/registry", "EU": f"spiffe://{EU_TD}/service/registry",
        "AMS": f"spiffe://{EU_TD}/operator/amsterdam/registry"}
NAMES = {"ROSA": "Rosa Regulator", "EU": "EU", "AMS": "amsterdam"}
BINDING_SHA = "b" * 64
ORG = "org-rosa"


def licence_row(models, *, role, type_, td, name, state="active"):
    now = dt.datetime.now(dt.timezone.utc)
    return models.FederationLicenceCert(hash=uuid.uuid4().hex + uuid.uuid4().hex, role=role, lid=str(uuid.uuid4()), type=type_,
                                        sub_trust_domain=td, sub_name=name, iss_trust_domain=td, plan="free", issued_at=now, state=state,
                                        jws="a.b.c")


@pytest.fixture
async def opr(monkeypatch):
    from agentvault_registry import models
    from agentvault_registry.routers import regulatory_certificates as R
    from agentvault_registry.services import federation_licence as fl
    from agentvault_registry.services import regulatory_certificates as rc

    monkeypatch.setenv("REGULATOR_ORGANIZATION_ID", ORG)
    monkeypatch.setenv("FEDERATION_GENESIS_TRUST_DOMAIN", GTD)
    engines = {k: await _fresh(u) for k, u in DBS.items()}
    makers = {k: async_sessionmaker(e, expire_on_commit=False) for k, e in engines.items()}
    modes = {"ROSA": "off", "EU": "shadow", "AMS": "shadow"}
    env = {"ROSA": {"SPIRE_TRUST_DOMAIN": ROSA_TD, "REGISTRY_NAME": NAMES["ROSA"], "REGULATOR_ROLE_ENABLED": "true", "OPERATOR_DID": None},
           "EU": {"SPIRE_TRUST_DOMAIN": EU_TD, "REGISTRY_NAME": "EU", "REGULATOR_ROLE_ENABLED": None, "OPERATOR_DID": None},
           "AMS": {"SPIRE_TRUST_DOMAIN": EU_TD, "REGISTRY_NAME": None, "REGULATOR_ROLE_ENABLED": None,
                   "OPERATOR_DID": "did:theprotocol:op:amsterdam"}}
    stack = []

    @contextlib.asynccontextmanager
    async def on(name):
        keys = ("SPIRE_TRUST_DOMAIN", "REGISTRY_NAME", "REGULATOR_ROLE_ENABLED", "OPERATOR_DID", "REGULATORY_CERTIFICATES_MODE")
        stack.append((name, {k: os.environ.get(k) for k in keys}))
        for k, v in {**env[name], "REGULATORY_CERTIFICATES_MODE": modes[name]}.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        try:
            async with makers[name]() as s:
                yield s
        finally:
            _n, prev = stack.pop()
            for k, v in prev.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def caller():
        return stack[-1][0]

    target = {"Rosa Regulator": "ROSA", "rosa": "ROSA", "EU": "EU", "amsterdam": "AMS"}
    calls = []

    async def send(db, peer_name, path, body):                         # the federation lane: the target's own route, as the caller's SVID
        who, to = caller(), target[peer_name]
        calls.append((who, to, path))
        u = urlsplit(path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        async with on(to) as t:
            body = json.loads(json.dumps(body))
            if u.path == rc.RELAY_PATH:
                return _read(await R.relay(body, SVID[who], t))
            if u.path == rc.RELAY_WITHDRAWALS_PATH:
                return _read(await R.relay_withdrawals(body, q.get("operator", ""), SVID[who], t))
            if u.path == rc.FROM_PARENT_PATH:
                return _read(await R.from_parent(body, SVID[who], t))
            if u.path == rc.FROM_PARENT_WITHDRAWALS_PATH:
                return _read(await R.from_parent_withdrawals(body, SVID[who], t))
            if u.path == rc.FEDERATION_PATH:
                return _read(await R.receive(body, SVID[who], t))
            if u.path == rc.WITHDRAWALS_PATH:
                return _read(await R.receive_withdrawals(body, SVID[who], t))
        raise AssertionError(path)
    monkeypatch.setattr(rc, "send", send)

    gpriv = Ed25519PrivateKey.generate()
    gjwk = fl.public_jwk_of(gpriv)
    gkid = fl.jwk_thumbprint(gjwk)
    root_payload = fl.build_payload(type_="genesis", sub={"trust_domain": GTD, "name": "Genesis"},
                                    iss={"trust_domain": GTD, "name": "Genesis", "kid": gkid, "licence": None},
                                    plan="genesis", network=GTD, key=gjwk)
    root_jws = fl.sign_jws(root_payload, gpriv, kid=gkid)
    list_state = {"rosa": "active", "generated_at_offset": 0, "signer": gpriv}

    def genesis_list():
        now = int(dt.datetime.now(dt.timezone.utc).timestamp()) + int(list_state["generated_at_offset"])
        doc = {"kind": fl.LIST_KIND, "issuer": {"trust_domain": GTD, "name": "Genesis", "kid": gkid}, "generated_at": now,
               "licences": [{"hash": world.rosa_licence_hash, "state": list_state["rosa"], "type": "frame", "sub_trust_domain": ROSA_TD}]}
        return fl.sign_jws(doc, list_state["signer"], kid=gkid)

    async def peer_get(db, peer_name, path):                             # GETs over the lane
        who = caller()
        if path == fl.FED_LIST_PATH:
            return 200, {"jws": genesis_list()}
        u = urlsplit(path)
        if u.path == rc.RELAY_WITHDRAWALS_PATH:
            async with on(target[peer_name]) as t:
                return _read(await R.relay_withdrawals_pull(parse_qs(u.query)["issuer"][0], SVID[who], t))
        raise AssertionError(path)
    monkeypatch.setattr(rc, "peer_get", peer_get)

    async def fetch_withdrawal_list(db, peer_name):                      # the parent dials the regulator for its list
        async with on(target[peer_name]) as r:
            return 200, {"list": await rc.withdrawal_list(r)}
    monkeypatch.setattr(rc, "fetch_withdrawal_list", fetch_withdrawal_list)

    world = SimpleNamespace(on=on, R=R, rc=rc, fl=fl, models=models, modes=modes, calls=calls, list_state=list_state, root_jws=root_jws)

    # ROSA: the regulator frame
    async with on("ROSA") as r:
        key_row, _priv = await fl.get_or_create_key(r)
        lic = fl.build_payload(type_="frame", sub={"trust_domain": ROSA_TD, "name": NAMES["ROSA"], "key": key_row.public_jwk},
                               iss={"trust_domain": GTD, "name": "Genesis", "kid": gkid, "licence": fl.licence_hash(root_jws)},
                               plan="government", network=GTD, key=key_row.public_jwk)
        lic["roles"] = {"regulator": {"kind": "public_authority", "jurisdictions": ["DE"], "domains": ["financial"], "authority": "A (test)",
                                      "binding": {"domain": "regulator.example.org", "sha256": BINDING_SHA}}}
        rosa_licence = fl.sign_jws(lic, gpriv, kid=gkid)
        world.rosa_licence, world.rosa_licence_hash = rosa_licence, fl.licence_hash(rosa_licence)
        await fl.store_cert(r, fl.load_cert(rosa_licence), role="held")
        official = models.Developer(name="official", email="official@rosa.test", hashed_password="x", is_verified=True)
        r.add(official)
        await r.flush()
        r.add(models.Organization(id=ORG, name="The Authority", slug="authority", owner_id=official.id, is_active=True, settings={}))
        await r.flush()
        r.add(models.OrganizationMember(id="om-official", organization_id=ORG, developer_id=official.id, role="owner", is_active=True))
        agent = models.Agent(did=f"did:theprotocol:rosa:{uuid.uuid4().hex}", client_id=f"c-{uuid.uuid4().hex[:10]}", hashed_client_secret="x",
                             creator_developer_id=official.id, status="active")
        r.add(agent)
        r.add(models.PeerRegistry(name="EU", base_url="https://eu.opr.test:8443", admin_contact_email="ops@eu.test", status="ACTIVE",
                                  discovery_auth_info={}, peer_type="frame", trust_domain=EU_TD, licence_state="genesis",
                                  owner_developer_id=official.id))
        conv = models.Conversation(id=str(uuid.uuid4()), kind="room", created_by_ptype="developer", created_by_id=str(official.id))
        r.add(conv)
        await r.commit()
        official_id, agent_did, conv_id = official.id, agent.did, conv.id
    # EU: the parent frame
    async with on("EU") as e:
        owner = models.Developer(name="eu-admin", email="admin@eu.test", hashed_password="x", is_verified=True)
        e.add(owner)
        await e.flush()
        e.add(models.PeerRegistry(name="rosa", base_url="https://rosa.opr.test:8443", admin_contact_email="ops@rosa.test", status="ACTIVE",
                                  discovery_auth_info={}, peer_type="frame", trust_domain=ROSA_TD, licence_state="licensed",
                                  licence_hash=world.rosa_licence_hash, owner_developer_id=owner.id))
        e.add(models.PeerRegistry(name="genesis", base_url="https://genesis.opr.test:8443", admin_contact_email="ops@g.test", status="ACTIVE",
                                  discovery_auth_info={}, peer_type="frame", trust_domain=GTD, licence_state="genesis",
                                  owner_developer_id=owner.id))
        e.add(models.PeerRegistry(name="amsterdam", base_url="https://amsterdam.op.opr.test:8443", admin_contact_email="ops@ams.test",
                                  status="ACTIVE", discovery_auth_info={}, peer_type="cloud_operator", trust_domain=EU_TD,
                                  spiffe_id=SVID["AMS"], owner_developer_id=owner.id))
        e.add(licence_row(models, role="issued", type_="operator", td=EU_TD, name="amsterdam"))
        await e.commit()
    # AMSTERDAM: the cloud operator
    async with on("AMS") as a:
        owner = models.Developer(name="ams-admin", email="admin@ams.test", hashed_password="x", is_verified=True)
        a.add(owner)
        await a.flush()
        await fl.store_cert(a, fl.load_cert(root_jws), role="root")
        a.add(licence_row(models, role="held_operator", type_="operator", td=EU_TD, name="amsterdam"))
        a.add(models.PeerRegistry(name="EU", base_url="https://eu.opr.test:8443", admin_contact_email="ops@eu.test", status="ACTIVE",
                                  discovery_auth_info={}, peer_type="frame", trust_domain=EU_TD, owner_developer_id=owner.id))
        a.add(models.PeerRegistry(name="Rosa Regulator", base_url="https://rosa.opr.test", admin_contact_email="ops@rosa.test", status="ACTIVE",
                                  discovery_auth_info={}, peer_type="discovered", trust_domain=ROSA_TD, owner_developer_id=owner.id))
        await a.commit()

    def facts(**over):
        now = dt.datetime.now(dt.timezone.utc)
        f = {"kind": rc.KIND, "subject": {"trust_domain": EU_TD, "name": "amsterdam", "kind": "operator"},
             "regulator": {"trust_domain": ROSA_TD, "licence_hash": world.rosa_licence_hash, "binding_sha256": BINDING_SHA},
             "permitted_actions": ["fiat.lane"], "jurisdiction": "DE", "domain": "financial",
             "issued_at": now.isoformat(), "expires_at": (now + dt.timedelta(days=90)).isoformat(), "co_hosted": True}
        f.update(over)
        return f

    async def issue(f):
        now = dt.datetime.now(dt.timezone.utc)
        aid = "apr_" + uuid.uuid4().hex
        async with on("ROSA") as r:
            r.add(models.ChatApproval(id=aid, conversation_id=conv_id, org_id=ORG, requester_agent_did=agent_did, client_ref=aid[-12:],
                                      title="Certify amsterdam", artifact_sha256=rc.facts_digest(f), production_impact=True,
                                      facts={"title": "Certify amsterdam"}, facts_digest="0" * 64, status="approved",
                                      expires_at=now + dt.timedelta(hours=1), decided_at=now, decided_by_developer_id=official_id,
                                      decided_by_role="owner", presence_method="totp"))
            await r.commit()
            return _read(await R.issue(R.IssueIn(approval_id=aid, facts=f), SimpleNamespace(did=agent_did), r))

    async def held(name):
        async with on(name) as s:
            return (await s.execute(select(models.HeldCertificate))).scalars().all(), await rc.card_certificates(s)

    world.facts, world.issue, world.held, world.genesis_list, world.gpriv = facts, issue, held, genesis_list, gpriv
    yield world
    for e in engines.values():
        await e.dispose()


async def _relayed_body(w):
    """A genuine relay's forward (what the parent sends the operator), captured once, for the operator's own refusals."""
    captured = {}
    orig = w.rc.send

    async def spy(db, peer_name, path, body):
        if path == w.rc.FROM_PARENT_PATH:
            captured.update(json.loads(json.dumps(body)))
        return await orig(db, peer_name, path, body)
    w.rc.send = spy
    try:
        status, out = await w.issue(w.facts())
    finally:
        w.rc.send = orig
    assert out["delivered_at"], out
    async with w.on("AMS") as a:                                   # start the refusals from nothing held
        for h in (await a.execute(select(w.models.HeldCertificate))).scalars().all():
            await a.delete(h)
        await a.commit()
    return captured


async def _from_parent(w, body, svid=None):
    async with w.on("AMS") as a:
        return _read(await w.R.from_parent(json.loads(json.dumps(body)), svid or SVID["EU"], a))


# ---- the road ------------------------------------------------------------------------------------------------------------------------

async def test_an_operator_certificate_reaches_the_operator_through_its_parent_and_is_held_there_only(opr):
    status, out = await opr.issue(opr.facts())
    assert status == 201 and out["delivered_at"] and out["delivery_error"] is None, out
    assert ("ROSA", "EU", opr.rc.RELAY_PATH) in opr.calls and ("EU", "AMS", opr.rc.FROM_PARENT_PATH) in opr.calls
    assert not any(to == "AMS" and who == "ROSA" for who, to, _p in opr.calls), "Rosa never dials the operator"
    ams, ams_card = await opr.held("AMS")
    assert [h.hash for h in ams] == [out["hash"]] and ams_card == [out["certificate"]]
    assert ams[0].issuer_trust_domain == ROSA_TD and ams[0].issuer_name == NAMES["ROSA"]
    assert (await opr.held("EU")) == ([], []), "the parent is a courier: it holds nothing"
    async with opr.on("ROSA") as r:                                 # a redelivery holds nothing twice
        status, again = _read(await opr.R.deliver_again(out["hash"], None, r))
    assert status == 200 and again["delivered_at"]
    assert len((await opr.held("AMS"))[0]) == 1


async def test_the_operator_takes_it_as_cover_under_enforce(opr, monkeypatch):
    from agentvault_registry.services import regulatory_auth as ra
    status, out = await opr.issue(opr.facts())
    opr.modes["AMS"] = "enforce"
    async with opr.on("AMS") as a:
        cover, cmode = await ra.certificate_cover(a, "fiat.lane", {"authority_frame": ROSA_TD})
    assert cmode == "enforce" and cover is not None and cover.hash == out["hash"]


# ---- the parent's refusals -------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("case", ["unknown", "suspended_licence", "inactive_row"])
async def test_the_parent_relays_only_to_its_active_licensed_operator(opr, case):
    name = "amsterdam"
    async with opr.on("EU") as e:
        if case == "unknown":
            name = "nobody"
        elif case == "suspended_licence":
            for r in (await e.execute(select(opr.models.FederationLicenceCert))).scalars().all():
                r.state = "suspended"
        else:
            for r in (await e.execute(select(opr.models.PeerRegistry).where(opr.models.PeerRegistry.name == "amsterdam"))).scalars().all():
                r.status = "INACTIVE"
        await e.commit()
    status, out = await opr.issue(opr.facts(subject={"trust_domain": EU_TD, "name": name, "kind": "operator"}))
    assert out["delivered_at"] is None and "not_our_operator" in (out["delivery_error"] or ""), out
    assert (await opr.held("AMS")) == ([], []) and (await opr.held("EU")) == ([], [])


async def test_with_its_own_mode_off_the_parent_relays_nothing(opr):
    opr.modes["EU"] = "off"
    status, out = await opr.issue(opr.facts())
    assert out["delivered_at"] is None and (out["delivery_error"] or "").startswith("404"), out
    assert (await opr.held("AMS")) == ([], [])


async def test_the_relay_takes_only_an_operator_certificate_and_only_from_its_regulator(opr):
    body = await _relayed_body(opr)
    async with opr.on("EU") as e:
        st, out = _read(await opr.R.relay({"certificate": body["certificate"], "licence": body["licence"]}, SVID["AMS"], e))
    assert st == 403 and out["code"] == "not_its_regulator"
    status, frame_cert = await opr.issue(opr.facts(subject={"trust_domain": EU_TD, "name": "EU"}))     # a frame's certificate, delivered as such
    async with opr.on("EU") as e:
        st, out = _read(await opr.R.relay({"certificate": frame_cert["certificate"], "licence": body["licence"]}, SVID["ROSA"], e))
    assert st == 403 and out["code"] == "not_for_our_operator"


# ---- the operator's own verification -------------------------------------------------------------------------------------------------

async def test_the_operator_takes_a_relay_from_its_parent_only(opr):
    body = await _relayed_body(opr)
    st, out = await _from_parent(opr, body, svid=f"spiffe://{EU_TD}/operator/lisbon/registry")          # a sibling operator
    assert st == 403 and out["code"] == "not_our_parent"
    st, out = await _from_parent(opr, body, svid=SVID["ROSA"])                                         # the regulator itself
    assert st == 403 and out["code"] == "not_our_parent"
    assert (await opr.held("AMS")) == ([], [])
    st, out = await _from_parent(opr, body)                                                            # the control: its parent
    assert st == 200 and out["state"] == "live"


async def test_the_operator_judges_the_regulators_licence_from_the_genesis_list_itself(opr):
    body = await _relayed_body(opr)
    opr.list_state["signer"] = Ed25519PrivateKey.generate()                                            # not the root's key
    st, out = await _from_parent(opr, {**body, "genesis_list": opr.genesis_list()})
    assert st == 403 and out["code"] == "licence" and "refused" in out["detail"]
    opr.list_state["signer"] = opr.gpriv
    opr.list_state["generated_at_offset"] = -(opr.fl.list_max_age_seconds() + 60)                      # stale
    st, out = await _from_parent(opr, {**body, "genesis_list": opr.genesis_list()})
    assert st == 403 and out["code"] == "licence" and "not fresh" in out["detail"]
    opr.list_state["generated_at_offset"] = 600                                                        # dated ten minutes ahead
    st, out = await _from_parent(opr, {**body, "genesis_list": opr.genesis_list()})
    assert st == 403 and out["code"] == "licence" and "not fresh" in out["detail"], "a list from the future would stretch a replay"
    opr.list_state["generated_at_offset"] = 50                                                         # within the minute's skew: taken
    st, out = await _from_parent(opr, {**body, "genesis_list": opr.genesis_list()})
    assert st == 200, out
    async with opr.on("AMS") as a:
        for h in (await a.execute(select(opr.models.HeldCertificate))).scalars().all():
            await a.delete(h)
        await a.commit()
    opr.list_state["generated_at_offset"] = 0
    opr.list_state["rosa"] = "suspended"                                                               # the genesis suspended Rosa
    st, out = await _from_parent(opr, {**body, "genesis_list": opr.genesis_list()})
    assert st == 403 and out["code"] == "licence" and "suspended" in out["detail"]
    st, out = await _from_parent(opr, {k: v for k, v in body.items() if k != "genesis_list"})          # no list at all
    assert st == 403 and out["code"] == "licence"
    assert (await opr.held("AMS")) == ([], [])


async def test_the_operator_refuses_an_expired_certificate_and_one_for_another_operator(opr):
    body = await _relayed_body(opr)
    async with opr.on("ROSA") as r:
        key_row, priv = await opr.fl.get_or_create_key(r)
    now = dt.datetime.now(dt.timezone.utc)

    def signed(**over):
        p = {**opr.facts(), "decided_by_role": "owner", **over}
        return opr.fl.sign_jws(p, priv, kid=key_row.kid, typ=opr.rc.TYP)
    st, out = await _from_parent(opr, {**body, "certificate": signed(issued_at=(now - dt.timedelta(days=10)).isoformat(),
                                                                    expires_at=(now - dt.timedelta(days=1)).isoformat())})
    assert st == 403 and out["code"] == "expired"
    st, out = await _from_parent(opr, {**body, "certificate": signed(subject={"trust_domain": EU_TD, "name": "lisbon", "kind": "operator"})})
    assert st == 403 and out["code"] == "not_this_registry"
    st, out = await _from_parent(opr, {**body, "certificate": body["certificate"][:-4] + "AAAA"})        # forged after signing
    assert st == 403 and out["code"] in ("signature", "malformed")
    assert (await opr.held("AMS")) == ([], [])


# ---- withdrawals, both roads ---------------------------------------------------------------------------------------------------------

async def test_a_withdrawal_reaches_the_operator_through_its_parent(opr):
    status, out = await opr.issue(opr.facts())
    async with opr.on("ROSA") as r:
        st, w = _read(await opr.R.withdraw(out["hash"], opr.R.WithdrawIn(reason="test"), None, r))
    assert st == 200 and w["withdrawn_at"]
    assert any(p.startswith(opr.rc.RELAY_WITHDRAWALS_PATH + "?operator=amsterdam") for who, to, p in opr.calls if (who, to) == ("ROSA", "EU"))
    rows, card = await opr.held("AMS")
    assert [r.withdrawn_at is not None for r in rows] == [True] and card == []


async def test_the_withdrawals_poll_on_an_operator_pulls_through_its_parent(opr):
    from agentvault_registry.services import compliance_check_regulator_withdrawals as cw
    status, out = await opr.issue(opr.facts())
    async with opr.on("ROSA") as r:                                 # withdrawn at the regulator, never pushed (as a lost push leaves it)
        cert = await r.get(opr.models.IssuedCertificate, out["hash"])
        cert.withdrawn_at = dt.datetime.now(dt.timezone.utc)
        await r.commit()
    check = cw.RegulatorWithdrawalsCheck()
    async with opr.on("AMS") as a:
        kind, got = await check._pull(a, ROSA_TD)
    assert kind == "read", got
    parent, gone, _iat = got
    assert parent == "EU" and out["hash"] in gone


# ---- inert, and the facts ------------------------------------------------------------------------------------------------------------

async def test_inert_with_the_operators_mode_unset_nothing_is_held_anywhere(opr):
    opr.modes["AMS"] = "off"
    status, out = await opr.issue(opr.facts())
    assert ("EU", "AMS", opr.rc.FROM_PARENT_PATH) in opr.calls, "the relay reaches the operator"
    assert out["delivered_at"] is None and (out["delivery_error"] or "").startswith("404"), out
    assert (await opr.held("AMS")) == ([], []) and (await opr.held("EU")) == ([], [])


@pytest.mark.parametrize("subject, why", [({"trust_domain": EU_TD, "name": "amsterdam", "kind": "branch"}, "kind"),
                                          ({"trust_domain": EU_TD, "kind": "operator"}, "named")])
async def test_the_subject_kind_is_frame_or_operator_and_an_operator_is_named(opr, subject, why):
    status, out = await opr.issue(opr.facts(subject=subject))
    assert status == 422 and out["code"] == "subject" and why in out["detail"]
