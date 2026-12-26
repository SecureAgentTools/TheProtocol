"""V0688 G1 on a REAL PostgreSQL: what the treaty-networks read takes from the opt-ins, the partner certificate and the peer rows.

This frame (FTD) holds this network's genesis (GTD) certificate and its list, which carries a partner certificate for the root BTD, and one
partner row of BTD's frame with a card that names a position. The network is drawn with the name the partner certificate carries while the treaty
is active, and is gone the moment the treaty is not: no opt-in, a withdrawal (draining), a sever. This registry's own directory is never read: a
frame row of this network's own is not drawn. Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
"""
from __future__ import annotations

import os
import time
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import federation_licence as fl  # noqa: E402
from agentvault_registry.services import partner_treaty as pt  # noqa: E402
from agentvault_registry.services import treaty_networks as tn  # noqa: E402
from tests import _audit_log_table  # noqa: E402

GTD, FTD, BTD, BFTD = "genesis.example.org", "frame-o.example.org", "partner.example.net", "pframe.example.net"


def _now() -> int:
    return int(time.time())


def _key():
    priv = Ed25519PrivateKey.generate()
    jwk = fl.public_jwk_of(priv)
    return SimpleNamespace(priv=priv, jwk=jwk, kid=fl.jwk_thumbprint(jwk))


def _genesis(k, td, name=None):
    name = name or td.split(".")[0]
    p = fl.build_payload(type_="genesis", sub={"trust_domain": td, "name": name, "url": f"https://{td}"},
                         iss={"trust_domain": td, "name": name, "kid": k.kid, "licence": None}, plan="genesis", network=td, key=k.jwk)
    return fl.sign_jws(p, k.priv, kid=k.kid)


def _terms(a_root, b_root):
    a, b = fl.load_cert(a_root), fl.load_cert(b_root)
    return {"roots": [{"trust_domain": a.sub_td, "genesis_hash": a.hash, "unit": "ECU", "fx_cap_per_24h": 1000},
                      {"trust_domain": b.sub_td, "genesis_hash": b.hash, "unit": "BCU", "fx_cap_per_24h": 500}],
            "valid_from": _now() - 3600, "valid_until": _now() + 365 * 86400}


def _card(lat=38.9, lng=-77.0):
    return {"identity": {"registry_name": "pframe", "display_name": "Partner Frame", "trust_domain": BFTD, "public_url": f"https://{BFTD}",
                         "federation_base_url": f"https://{BFTD}:8443"},
            "operator": {"latitude": lat, "longitude": lng}, "lifecycle": {"status": "active"},
            "visual": {"orb_color": "#ff8800", "flare_encirclement_variant": "inferno"}}


@pytest.fixture
async def frame(monkeypatch):
    for k in ("FEDERATION_GENESIS_CERT_HASH", "FEDERATION_LICENCE_MODE", "OPERATOR_DID", "REGISTRY_CARD_FANOUT_MODE"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("FRAME_CURRENCY", "ECU")
    monkeypatch.setenv("FEDERATION_GENESIS_TRUST_DOMAIN", GTD)
    monkeypatch.setattr(fl, "_LISTS", {})
    tn.forget()
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
        await _audit_log_table.make(conn)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    async with mk() as db:
        db.add(models.Developer(id=1, name="admin", email="admin@example.org", hashed_password="x", handle="admin", is_verified=True, is_admin=True))
        await db.commit()
    a, b = _key(), _key()
    aroot, broot = _genesis(a, GTD, "Genesis"), _genesis(b, BTD, "Washington Network")
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", FTD)
    monkeypatch.setenv("FEDERATION_GENESIS_CERT_HASH", fl.licence_hash(aroot))
    terms = _terms(aroot, broot)
    ac, bc = fl.load_cert(aroot), fl.load_cert(broot)
    pp = fl.build_partner_payload(partner_genesis=bc, terms=terms, iss={"trust_domain": GTD, "name": ac.sub_name, "kid": a.kid, "licence": ac.hash},
                                  network=GTD)
    pcert = fl.sign_jws(pp, a.priv, kid=a.kid)
    pc = fl.load_cert(pcert)
    item = {"hash": pc.hash, "type": pc.type, "sub_trust_domain": pc.sub_td, "state": "active", "iat": pc.iat, "certificate": pcert,
            "terms": fl.treaty_terms(terms)}
    payload = {"kind": fl.LIST_KIND, "issuer": {"trust_domain": GTD, "name": GTD, "kid": a.kid}, "generated_at": _now() - 30, "licences": [item]}
    lst = fl.sign_jws(payload, a.priv, kid=a.kid, typ=fl.LIST_TYP)
    async with mk() as db:
        await fl.store_cert(db, ac, role="root")
        await fl.store_verified_list(db, issuer_td=GTD, jws=lst, payload=payload)
        db.add(models.PeerRegistry(owner_developer_id=1, name="pframe", base_url=f"https://{BFTD}:8443", admin_contact_email="ops@example.org",
                                   status="ACTIVE", discovery_auth_info={}, peer_type="partner", trust_domain=BFTD, partner_root=BTD,
                                   licence_state="partner", cached_registry_card=_card()))
        # a frame of this network's own, typed frame: never drawn here
        db.add(models.PeerRegistry(owner_developer_id=1, name="ours", base_url="https://ours.example.org:8443", admin_contact_email="ops@example.org",
                                   status="ACTIVE", discovery_auth_info={}, peer_type="frame", trust_domain="ours.example.org",
                                   cached_registry_card=_card(10.0, 10.0)))
        await db.commit()
    yield SimpleNamespace(mk=mk, broot=broot)
    tn.forget()
    await engine.dispose()


async def _drawn(frame):
    tn.forget()
    async with frame.mk() as db:
        return await tn.treaty_networks(db)


async def _opt_in(frame):
    async with frame.mk() as db:
        row = await fl.opt_in_partner(db, trust_domain=BTD, genesis_hash=fl.licence_hash(frame.broot), by=1)
        await db.commit()
        return row


def _quiet_sever(monkeypatch):
    from agentvault_registry.routers import frame_invitations as fi

    async def revoke(manager, td):
        ok = SimpleNamespace(ok=True, message="ok")
        return ok, ok

    async def emitted(rows, ptd, sentence, spire, now):
        return None
    monkeypatch.setattr(fi, "revoke_spire_federation", revoke)
    monkeypatch.setattr(pt, "_emit_severed", emitted)


async def test_no_opt_in_draws_nothing_and_an_active_treaty_draws_the_partner_root_by_the_name_its_certificate_carries(frame):
    assert await _drawn(frame) == []                                                      # the partner root is on the list, this frame has not opted in
    await _opt_in(frame)
    out = await _drawn(frame)
    assert len(out) == 1
    net = out[0]
    assert (net["name"], net["trust_domain"], net["treaty"]) == ("Washington Network", BTD, "active")
    assert [(r["name"], r["lat"], r["lng"], r["status"]) for r in net["registries"]] == [("pframe", 38.9, -77.0, "active")]
    assert net["registries"][0]["visual"]["orb_color"] == "#ff8800"
    assert net["registries"][0]["card_url"] == f"https://{BFTD}/.well-known/registry-card.json"
    assert "ours" not in str(out) and "8443" not in str(out)                              # the own frame row is never drawn, no federation address


async def test_a_withdrawal_and_the_sever_take_the_network_off_the_globe(frame, monkeypatch):
    _quiet_sever(monkeypatch)
    await _opt_in(frame)
    assert len(await _drawn(frame)) == 1
    async with frame.mk() as db:
        w = await fl.withdraw_partner(db, trust_domain=BTD, by=1, reason="the treaty ends")
        await db.commit()
        assert fl.treaty_state_of(w) == fl.TREATY_DRAINING
    assert await _drawn(frame) == []                                                      # draining: gone at once (after the copy kept is forgotten)
    async with frame.mk() as db:
        w = (await fl.newest_opt_ins(db))[BTD]
        await pt.sever(db, w, BTD, why="test", roots=frozenset({BTD}))
        await db.commit()
    assert await _drawn(frame) == []


async def test_a_partner_row_that_is_not_active_or_whose_card_names_no_position_is_not_drawn(frame):
    await _opt_in(frame)
    async with frame.mk() as db:
        row = (await db.execute(text("select id from peer_registries where name='pframe'"))).scalar_one()
        await db.execute(text("update peer_registries set cached_registry_card = cast(:c as jsonb) where id=:i"),
                         {"c": '{"identity": {"registry_name": "pframe"}, "operator": {}}', "i": row})
        await db.commit()
    assert await _drawn(frame) == []
    async with frame.mk() as db:
        await db.execute(text("update peer_registries set status='INACTIVE' where name='pframe'"))
        await db.commit()
    assert await _drawn(frame) == []
