"""V0671 71-RG1 (order gwo_7f68e3015226fb007184d92c; DESIGN_2026-11-21_REGULATOR_FRAME_AUDITOR_RAIL.md section 3.2, his answers 1, 2 and 7,
revision 2 point 11): the regulator role in a frame licence, on a REAL Postgres (the genesis registry's own licence store) through the real issue path.

  - the genesis signs `roles.regulator` into a frame licence only when the authority's own binding verifies: no binding answers 409; a binding for
    another trust domain, or for another licence key, is refused; an expired or forged one is not a binding;
  - only a frame licence carries the role; with REGULATOR_ROLE_ENABLED off none is signed and none is read;
  - the `government` plan is a price class and confers nothing; the role covers its jurisdictions and, in v1, the financial domain only.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import base64
import datetime as dt
import os

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import federation_licence as fl  # noqa: E402
from agentvault_registry.services import regulator_role as rr  # noqa: E402

GTD, FTD = "genesis.regulator.test", "bafin-frame.regulator.test"
AUTHORITY = "regulator.example.org"
CLAIM = {"jurisdictions": ["de"], "domains": ["financial", "data_protection"], "authority": "Bundesanstalt (test)", "binding_domain": AUTHORITY}


def _b64(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _jwk(priv):
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    return {"kty": "OKP", "crv": "Ed25519", "x": _b64(priv.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw))}


FRAME_KEY = _jwk(Ed25519PrivateKey.generate())
AUTHORITY_PRIV = Ed25519PrivateKey.generate()


def binding(**over):
    """The authority's document for the frame, signed as the card signer's canonical form."""
    payload = {"kind": rr.BINDING_KIND, "trust_domain": FTD, "licence_key": fl.jwk_thumbprint(FRAME_KEY),
               "valid_until": (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=90)).isoformat()}
    payload.update(over)
    key = _jwk(AUTHORITY_PRIV)
    return {"payload": payload, "key": key, "signature": {"alg": "EdDSA", "kid": fl.jwk_thumbprint(key),
                                                          "value": _b64(AUTHORITY_PRIV.sign(rr.canonical(payload)))}}


@pytest.fixture
async def genesis(monkeypatch):
    monkeypatch.setenv("FEDERATION_GENESIS_TRUST_DOMAIN", GTD)
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", GTD)
    monkeypatch.delenv("FEDERATION_GENESIS_CERT_HASH", raising=False)
    monkeypatch.setenv("REGULATOR_ROLE_ENABLED", "true")
    monkeypatch.setenv("REGULATOR_CLAIM_SIGNING_ENABLED", "true")       # V0675 75-RS: the genesis signs with its own switch
    served = {"doc": binding()}

    async def fetch_binding(domain):
        assert domain == AUTHORITY, domain
        return served["doc"]
    monkeypatch.setattr(rr, "fetch_binding", fetch_binding)
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    async with mk() as db:
        await fl.issue(db, type_="genesis", sub={"url": "https://genesis.regulator.test"}, plan="genesis", days=None, public_name="Genesis")
        await db.commit()
    yield mk, served
    await engine.dispose()


async def _frame(mk, *, regulator=CLAIM, plan="government", type_="frame"):
    async with mk() as db:
        sub = {"trust_domain": FTD, "name": "BaFin test frame", "key": FRAME_KEY} if type_ == "frame" else {"trust_domain": GTD, "name": "op"}
        row, cert = await fl.issue(db, type_=type_, sub=sub, plan=plan, days=None, public_name="Genesis", regulator=regulator)
        await db.commit()
        return cert


async def test_a_verified_binding_puts_the_role_into_the_frame_licence_under_its_size_cap(genesis):
    mk, served = genesis
    cert = await _frame(mk)
    role = rr.role_of(cert.payload)
    assert role["jurisdictions"] == ["DE"] and role["domains"] == ["data_protection", "financial"] and role["kind"] == "public_authority"
    assert role["binding"] == {"domain": AUTHORITY, "sha256": rr.binding_hash(served["doc"])}
    assert len(cert.jws) < fl.MAX_JWS_LEN
    assert rr.covers(role, "de", "financial") and not rr.covers(role, "DE", "data_protection") and not rr.covers(role, "FR", "financial")


async def test_a_claim_without_a_binding_is_409_and_a_binding_for_another_domain_or_key_is_refused(genesis):
    mk, served = genesis
    served["doc"] = None
    with pytest.raises(rr.RoleRefusal) as e:
        await _frame(mk)
    assert e.value.status == 409
    for over, status in (({"trust_domain": "another.regulator.test"}, 403), ({"licence_key": "not-this-key"}, 403),
                         ({"valid_until": (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=1)).isoformat()}, 409)):
        served["doc"] = binding(**over)
        with pytest.raises(rr.RoleRefusal) as e:
            await _frame(mk)
        assert e.value.status == status, (over, str(e.value))
    forged = binding()
    forged["payload"]["valid_until"] = "2099-01-01T00:00:00+00:00"             # changed after the authority signed it
    served["doc"] = forged
    with pytest.raises(rr.RoleRefusal) as e:
        await _frame(mk)
    assert e.value.status == 409 and "signature" in str(e.value)
    async with mk() as db:                                                     # none of the refused attempts issued a licence
        assert [c.type for c in await fl.get_certs(db, "issued")] == ["genesis"]


async def test_only_a_frame_licence_carries_the_role_and_the_switch_off_signs_and_reads_none(genesis, monkeypatch):
    mk, _ = genesis
    with pytest.raises(ValueError) as e:
        await _frame(mk, type_="operator", plan="")
    assert "only a frame licence" in str(e.value)
    cert = await _frame(mk)
    monkeypatch.setenv("REGULATOR_ROLE_ENABLED", "false")
    assert rr.role_of(cert.payload) is None                                    # read only while the switch is on
    monkeypatch.setenv("REGULATOR_CLAIM_SIGNING_ENABLED", "false")            # V0675 75-RS: signing has its own switch
    with pytest.raises(rr.RoleRefusal) as e:
        await _frame(mk)
    assert e.value.status == 403


async def test_the_government_plan_is_a_price_class_and_confers_no_role(genesis):
    mk, _ = genesis
    cert = await _frame(mk, regulator=None, plan="government")
    assert cert.payload.get("plan") == "government" and "roles" not in cert.payload and rr.role_of(cert.payload) is None


async def test_the_issue_route_answers_a_refusals_own_status(genesis):
    from types import SimpleNamespace
    from fastapi import HTTPException
    from agentvault_registry.routers import federation_licence as route
    mk, served = genesis
    served["doc"] = None
    body = route.IssueBody(type="frame", trust_domain=FTD, name="BaFin test frame", key=FRAME_KEY, plan="government", regulator=CLAIM)
    async with mk() as db:
        with pytest.raises(HTTPException) as e:
            await route.issue_licence(body, db, SimpleNamespace(id=1))
    assert e.value.status_code == 409


def test_a_claim_is_well_formed_or_refused():
    assert rr.normalize_claim(CLAIM)["jurisdictions"] == ["DE"]
    for bad in ({**CLAIM, "jurisdictions": []}, {**CLAIM, "jurisdictions": ["Germany"]}, {**CLAIM, "domains": ["tax"]},
                {**CLAIM, "authority": " "}, {**CLAIM, "binding_domain": "https://regulator.example.org"}):
        with pytest.raises(rr.RoleRefusal) as e:
            rr.normalize_claim(bad)
        assert e.value.status == 422


# V0675 75-RS (order gwo_f26b60147f9a607cea8ed1ed, backlog row 19): REGULATOR_ROLE_ENABLED meant two things, this frame HOLDS the regulator role and
# this genesis may SIGN regulator claims. Rosa's standup signs on EU, which holds no role: with one switch, signing turned EU into a frame that answers
# 409 no_role and whose console asks for what it cannot serve. Two switches, each read by its own predicate, both off when unset.
async def test_v0675_a_genesis_signs_a_claim_with_the_signing_switch_alone(genesis, monkeypatch):
    mk, _ = genesis
    monkeypatch.delenv("REGULATOR_ROLE_ENABLED", raising=False)
    monkeypatch.setenv("REGULATOR_CLAIM_SIGNING_ENABLED", "true")
    cert = await _frame(mk)
    assert rr.claim_in(cert.payload)["jurisdictions"] == ["DE"]                 # red before: 403, the role switch was the signing switch


async def test_v0675_the_role_switch_alone_signs_no_claim(genesis, monkeypatch):
    mk, _ = genesis
    monkeypatch.setenv("REGULATOR_ROLE_ENABLED", "true")
    monkeypatch.delenv("REGULATOR_CLAIM_SIGNING_ENABLED", raising=False)
    with pytest.raises(rr.RoleRefusal) as e:
        await _frame(mk)
    assert e.value.status == 403 and "REGULATOR_CLAIM_SIGNING_ENABLED" in str(e.value)     # red before: it signed


async def test_v0675_a_frame_holds_the_role_with_the_switch_on_and_a_held_licence_carrying_the_claim(genesis, monkeypatch):
    mk, _ = genesis
    cert = await _frame(mk)                                                     # a frame licence carrying the claim
    monkeypatch.setenv("REGULATOR_ROLE_ENABLED", "true")
    async with mk() as db:
        assert await rr.holds_role(db) is False                                 # the switch on and no such licence held: no role (red before: no predicate)
        await fl.store_cert(db, cert, role="held")
        await db.commit()
        assert await rr.holds_role(db) is True
    monkeypatch.setenv("REGULATOR_ROLE_ENABLED", "false")
    async with mk() as db:
        assert await rr.holds_role(db) is False                                 # the switch off: no role, whatever is held
