"""V0679 79-OPC (order gwo_158ec65542e974ff77e76de1; DESIGN_2026-11-29_OPERATOR_CERTIFICATES.md section 2, the must-close), on REAL PostgreSQL
databases through the REAL rail (services/regulatory_certificates: issue, deliver, receive; services/regulatory_auth.certificate_cover; the
card's list): a registry holds and counts only the certificates that name it.

Read from source on V0678, nothing issued: a regulator holding a frame's operator only as a `discovered` row found no eligible row by the
operator's name and fell back to the trust domain's frame row; the frame's receive() checked the subject's trust domain and never its name, so
it held the operator's certificate as its own, published it on its card, and under enforce REGAUTH took it as cover for the frame's own acts
(certificate_cover matched issuer and permitted actions only). EU and ASIA both run REGULATORY_CERTIFICATES_MODE=shadow.

Pinned: on a frame with an operator under its trust domain (known by its cloud_operator row or by the operator licence the frame issued), a
certificate naming the operator is refused (403 not_this_registry) and held nowhere, whether it says kind `operator` or nothing (an older
issuer); a held row naming the operator (as an older image held it) is no cover under enforce and is not on the card, while a row naming the
frame beside it is both; the regulator refuses a subject its row's signed card calls an operator (409 subject_is_an_operator) and sends
nothing; every certificate held today still names its holder (EU, ASIA, Sandbox Alpha, and Sandbox Beta by REGISTRY_NAME, its licence naming
it "Sandbox Beta (DEMO regulator)"); a cloud operator holds only a certificate naming it as an operator.

RED before: receive() and certificate_cover read no name. Skipped unless the three throwaway databases are named (CODE_PASSPORT_TEST_DB,
CODE_PASSPORT_HOME_TEST_DB, ORGS_TEST_DB); each is WIPED.
"""
from __future__ import annotations

import datetime as dt
import os
import uuid

import pytest

if not (os.environ.get("CODE_PASSPORT_TEST_DB") and os.environ.get("CODE_PASSPORT_HOME_TEST_DB") and os.environ.get("ORGS_TEST_DB")):
    pytest.skip("needs three REAL Postgres databases it may wipe: set CODE_PASSPORT_TEST_DB, CODE_PASSPORT_HOME_TEST_DB and ORGS_TEST_DB. "
                "Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import select  # noqa: E402

from tests.test_regauth_certificate_cover_v0671_db import declare, hold, mk, parked, profile  # noqa: F401,E402  (71-RG3's harness)
from tests.test_regulatory_certificates_v0671_db import ASIA_TD, EU_TD, _held, world  # noqa: F401,E402  (71-RG2's two-registry world)

pytestmark = pytest.mark.asyncio


def licence_row(models, *, role, type_, td, name):
    """A licence certificate row as the licence sync stores it (only what own_identity reads matters)."""
    now = dt.datetime.now(dt.timezone.utc)
    return models.FederationLicenceCert(hash=uuid.uuid4().hex + uuid.uuid4().hex, role=role, lid=str(uuid.uuid4()), type=type_,
                                        sub_trust_domain=td, sub_name=name, iss_trust_domain=td, plan="free", issued_at=now, state="active",
                                        jws="a.b.c")


async def asia_knows_its_operator(w, how):
    async with w.on("ASIA") as a:
        if how == "row":
            owner = (await a.execute(select(w.models.Developer))).scalars().first()
            a.add(w.models.PeerRegistry(name="hochiminh", base_url="https://hochiminh.op.cert.test:8443", admin_contact_email="ops@hcm.test",
                                        status="ACTIVE", discovery_auth_info={}, peer_type="cloud_operator", trust_domain=ASIA_TD,
                                        owner_developer_id=owner.id))
        else:
            a.add(licence_row(w.models, role="issued", type_="operator", td=ASIA_TD, name="hochiminh"))
        await a.commit()


# ---- the frame refuses a certificate naming one of its operators (the production path, end to end) ---------------------------------------

@pytest.mark.parametrize("how", ["row", "licence"])
@pytest.mark.parametrize("subject", [{"trust_domain": ASIA_TD, "name": "hochiminh"},                       # an older issuer: no kind
                                     {"trust_domain": ASIA_TD, "name": "HOCHIMINH"},                       # case aside
                                     {"trust_domain": ASIA_TD, "name": "hochiminh", "kind": "operator"}])
async def test_a_certificate_naming_one_of_the_frames_operators_is_refused_by_the_frame_and_held_nowhere(world, how, subject):
    await asia_knows_its_operator(world, how)
    f = world.facts(subject=subject)
    status, out = await world.issue(f, await world.approval(f))
    assert status == 201, out                                          # issued and recorded on the regulator; the delivery is what fails
    assert out["delivered_at"] is None and "not_this_registry" in (out["delivery_error"] or ""), out
    if subject.get("kind") is None:                # the reason is the frame's operator, not merely another name (a frame's names could include it)
        assert "one of this frame's operators" in out["delivery_error"], out["delivery_error"]
    held, card = await _held(world)
    assert held == [] and card == []


async def test_a_certificate_of_kind_operator_is_never_held_by_a_frame_even_naming_no_known_operator(world):
    f = world.facts(subject={"trust_domain": ASIA_TD, "name": "ASIA", "kind": "operator"})
    status, out = await world.issue(f, await world.approval(f))
    assert out["delivered_at"] is None and "not_this_registry" in (out["delivery_error"] or "") and "kind 'operator'" in out["delivery_error"]
    assert (await _held(world)) == ([], [])


async def test_a_certificate_naming_another_registry_is_refused_and_the_frames_own_name_any_case_is_held(world):
    f = world.facts(subject={"trust_domain": ASIA_TD, "name": "someone else"})
    status, out = await world.issue(f, await world.approval(f))
    assert out["delivered_at"] is None and "not_this_registry" in (out["delivery_error"] or "")
    assert (await _held(world)) == ([], [])
    f = world.facts(subject={"trust_domain": ASIA_TD, "name": "asia"})                       # the control: the frame's own name, case aside
    status, out = await world.issue(f, await world.approval(f))
    assert out["delivered_at"] and out["delivery_error"] is None, out
    held, card = await _held(world)
    assert [h.hash for h in held] == [out["hash"]] and card == [out["certificate"]]


# ---- the regulator refuses a subject its row's signed card calls an operator ----------------------------------------------------------------

async def test_the_regulator_refuses_a_subject_whose_card_says_operator_and_sends_nothing(world):
    async with world.on("EU") as eu:
        owner = (await eu.execute(select(world.models.Developer))).scalars().first()
        eu.add(world.models.PeerRegistry(name="hochiminh", base_url="https://hochiminh.op.cert.test:8443", admin_contact_email="ops@hcm.test",
                                         status="ACTIVE", discovery_auth_info={}, peer_type="discovered", trust_domain=ASIA_TD,
                                         owner_developer_id=owner.id,
                                         cached_registry_card={"posture": {"is_federated_operator": True}, "identity": {"registry_name": "hochiminh"}}))
        await eu.commit()
    f = world.facts(subject={"trust_domain": ASIA_TD, "name": "hochiminh"})
    status, out = await world.issue(f, await world.approval(f))
    assert out["delivered_at"] is None and "cloud operator" in (out["delivery_error"] or "") and "nothing is sent" in out["delivery_error"]
    assert (await _held(world)) == ([], [])


# ---- a held row naming an operator (as an older image held it) is neither cover nor on the card ----------------------------------------------

async def test_a_held_row_naming_one_of_the_frames_operators_is_no_cover_and_not_on_the_card(mk):
    from agentvault_registry import models
    from agentvault_registry.services import federation_licence as fl
    from agentvault_registry.services import regulatory_certificates as rc
    async with mk() as db:
        db.add(models.Developer(id=1, name="admin", email="admin@frame.test", hashed_password="x", is_verified=True))
        await db.flush()
        db.add(models.PeerRegistry(name="hochiminh", base_url="https://hochiminh.op.test:8443", admin_contact_email="ops@hcm.test", status="ACTIVE",
                                   discovery_auth_info={}, peer_type="cloud_operator", trust_domain=fl.local_trust_domain(), owner_developer_id=1))
        await db.commit()
    await declare(mk, profile())
    await hold(mk, subject={"trust_domain": fl.local_trust_domain(), "name": "hochiminh"}, h="a" * 64)
    assert await parked(mk), "an operator's certificate is no cover for its frame's own act"     # red before: it covered
    async with mk() as db:
        assert await rc.card_certificates(db) == []
    await hold(mk, h="b" * 64)                                       # the control: a certificate naming the frame, beside it
    assert not await parked(mk)
    async with mk() as db:
        assert await rc.card_certificates(db) == ["a.b.c"] and [r.hash for r in await rc.live_held_naming_this(db)] == ["b" * 64]


# ---- every certificate held today still names its holder; a cloud operator holds only its own ------------------------------------------------

@pytest.mark.parametrize("td, licence_name, registry_name, subject_name", [
    ("eu.theprotocol.cloud", "EU", "EU", "EU"),
    ("asia.theprotocol.cloud", "ASIA", "ASIA", "ASIA"),
    ("sandbox-a.theprotocol.cloud", "Sandbox Alpha", None, "Sandbox Alpha"),
    ("sandbox-b.theprotocol.cloud", "Sandbox Beta (DEMO regulator)", "Sandbox Beta", "Sandbox Beta"),   # by REGISTRY_NAME, as measured
])
async def test_every_certificate_held_today_still_names_its_holder(mk, monkeypatch, td, licence_name, registry_name, subject_name):
    from agentvault_registry import models
    from agentvault_registry.services import regulatory_certificates as rc
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", td)
    monkeypatch.delenv("OPERATOR_DID", raising=False)
    if registry_name is None:
        monkeypatch.delenv("REGISTRY_NAME", raising=False)
    else:
        monkeypatch.setenv("REGISTRY_NAME", registry_name)
    async with mk() as db:
        db.add(licence_row(models, role="held", type_="frame", td=td, name=licence_name))
        await db.commit()
        ident = await rc.own_identity(db)
    assert rc.subject_names_this({"trust_domain": td, "name": subject_name}, ident) == (True, "")
    assert rc.subject_names_this({"trust_domain": td}, ident) == (True, "")                     # a certificate naming no name: the frame's
    assert rc.subject_names_this({"trust_domain": "elsewhere.test", "name": subject_name}, ident)[0] is False


async def test_sandbox_beta_without_its_registry_name_would_refuse_its_own_certificate(mk, monkeypatch):
    """Why REGISTRY_NAME is one of a frame's names: Sandbox Beta's licence names it 'Sandbox Beta (DEMO regulator)', its certificates
    'Sandbox Beta' (measured 2026-11-28)."""
    from agentvault_registry import models
    from agentvault_registry.services import regulatory_certificates as rc
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", "sandbox-b.theprotocol.cloud")
    monkeypatch.delenv("REGISTRY_NAME", raising=False)
    monkeypatch.delenv("OPERATOR_DID", raising=False)
    async with mk() as db:
        db.add(licence_row(models, role="held", type_="frame", td="sandbox-b.theprotocol.cloud", name="Sandbox Beta (DEMO regulator)"))
        await db.commit()
        ident = await rc.own_identity(db)
    assert rc.subject_names_this({"trust_domain": "sandbox-b.theprotocol.cloud", "name": "Sandbox Beta"}, ident)[0] is False


async def test_a_cloud_operator_holds_only_a_certificate_naming_it_as_an_operator(mk, monkeypatch):
    from agentvault_registry import models
    from agentvault_registry.services import regulatory_certificates as rc
    td = "eu.theprotocol.cloud"
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", td)
    monkeypatch.setenv("OPERATOR_DID", "did:theprotocol:op:amsterdam")
    monkeypatch.setenv("REGISTRY_NAME", "EU")                        # never one of an operator's names
    async with mk() as db:
        db.add(licence_row(models, role="held", type_="genesis", td=td, name="EU"))              # an operator holds its frame's network licence
        db.add(licence_row(models, role="held_operator", type_="operator", td=td, name="amsterdam"))
        await db.commit()
        ident = await rc.own_identity(db)
    assert rc.subject_names_this({"trust_domain": td, "name": "amsterdam", "kind": "operator"}, ident) == (True, "")
    assert rc.subject_names_this({"trust_domain": td, "name": "AMSTERDAM", "kind": "operator"}, ident)[0] is True
    for refused in ({"trust_domain": td, "name": "lisbon", "kind": "operator"},             # a sibling operator
                    {"trust_domain": td, "name": "EU"},                                     # its frame's certificate
                    {"trust_domain": td, "name": "amsterdam"},                              # no kind: a frame's certificate
                    {"trust_domain": td, "kind": "operator"}):                              # an operator certificate naming nobody
        assert rc.subject_names_this(refused, ident)[0] is False, refused
