"""V0685 85-B1 on a REAL PostgreSQL: the partner roots' licence layer as every worker reads it, and the invitation rail.

The genesis signs a partner certificate for another network's genesis under terms naming its own genesis certificate,
key and unit; the certificate rides its list with the terms, a newer one for the same root supersedes the older, and a
revocation reads on the list and in the verdict. A frame holds one live opt-in per partner root (a withdrawal stamps the
row, never deletes it). A frame keeps a list only when it is not older, by its signed time, than the copy held, and serves
and hands on that copy; a list another frame carries (on an invitation, or at the finalize) is kept or read only when a
partner root this network's list names signed it. The verdict on the invitation rail reads `partner` for a frame of a
partner root only with the opt-in and that root's list. The licence cycle fetches an opted-in partner root's list from a
frame of that root, types that frame's row `partner` and judges it. The approve types the row `partner` (a new row or the
one held), records the verdict and issues it nothing (no network licence, no admission key, no store registration); with
a network licence plan it is refused, and in enforce without the opt-in it is refused before any bundle or row moves. The
finalize records an approver of a partner root the same way, and a finalize-retry rotates it no key. A genesis's own
invitation presents its certificate and its list. The registry-card fan-out relays no partner row and ingests no card of
another network. Migration 0316 adds what the models name, and runs twice without harm. A held swap into a frame of a
partner root keeps its cross-root stamp on its dead letter (migration 0317, twice without harm), and its close is decided
by that row, whatever the peer rows say by then.

RED on the base: the tables, the columns, the functions and the routes do not exist there (the held swap's stamp: RED on
0d919f283, where the column does not exist and the close decides by the peer rows). Skipped unless ORGS_TEST_DB names
a throwaway database it may WIPE. The bundle import, the SPIRE entries, the callback and the store registrations are
stubbed and recorded.
"""
from __future__ import annotations

import os
import secrets
import time
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

import httpx  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402
from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.exc import IntegrityError  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import federation_licence as fl  # noqa: E402
from tests import _audit_log_table  # noqa: E402

GTD = "genesis.example.org"      # this network's genesis
FTD = "frame-o.example.org"      # a frame of this network
BTD = "partner.example.net"      # the partner root's genesis
BFTD = "pframe.example.net"      # a frame of the partner root
CTD = "third.example.com"        # a root this network holds no partner certificate for
STUB_PEM = "-----BEGIN CERTIFICATE-----\nstub\n-----END CERTIFICATE-----\n"


def _now() -> int:
    return int(time.time())


def _key():
    priv = Ed25519PrivateKey.generate()
    jwk = fl.public_jwk_of(priv)
    return SimpleNamespace(priv=priv, jwk=jwk, kid=fl.jwk_thumbprint(jwk))


def _genesis(k, td):
    name = td.split(".")[0]
    p = fl.build_payload(type_="genesis", sub={"trust_domain": td, "name": name, "url": f"https://{td}"},
                         iss={"trust_domain": td, "name": name, "kid": k.kid, "licence": None}, plan="genesis",
                         network=td, key=k.jwk)
    return fl.sign_jws(p, k.priv, kid=k.kid)


def _frame(k, itd, root_jws, td):
    p = fl.build_payload(type_="frame", sub={"trust_domain": td, "name": td.split(".")[0], "url": f"https://{td}"},
                         iss={"trust_domain": itd, "name": itd, "kid": k.kid, "licence": fl.licence_hash(root_jws)},
                         plan="research", network=itd, key=_key().jwk)
    return fl.sign_jws(p, k.priv, kid=k.kid)


def _terms(a_root, b_root, *, a_unit="ECU", b_unit="BCU"):
    a, b = fl.load_cert(a_root), fl.load_cert(b_root)
    return {"roots": [{"trust_domain": a.sub_td, "genesis_hash": a.hash, "unit": a_unit, "fx_cap_per_24h": 1000},
                      {"trust_domain": b.sub_td, "genesis_hash": b.hash, "unit": b_unit, "fx_cap_per_24h": 500}],
            "valid_from": _now() - 3600, "valid_until": _now() + 365 * 86400}


def _partner_cert(k, a_root, b_root, terms):
    """A partner certificate the genesis `a_root` (key `k`) signs for the root `b_root`, as issue_partner builds it."""
    a, b = fl.load_cert(a_root), fl.load_cert(b_root)
    p = fl.build_partner_payload(partner_genesis=b, terms=terms,
                                 iss={"trust_domain": a.sub_td, "name": a.sub_name, "kid": k.kid, "licence": a.hash},
                                 network=a.sub_td)
    return fl.sign_jws(p, k.priv, kid=k.kid)


def _list(k, td, items, *, at=None):
    payload = {"kind": fl.LIST_KIND, "issuer": {"trust_domain": td, "name": td, "kid": k.kid},
               "generated_at": int(at if at is not None else _now()), "licences": items}
    return fl.sign_jws(payload, k.priv, kid=k.kid, typ=fl.LIST_TYP), payload


def _item(jws, state="active", **extra):
    c = fl.load_cert(jws)
    return {"hash": c.hash, "type": c.type, "sub_trust_domain": c.sub_td, "state": state, "iat": c.iat, **extra}


def _partner_item(jws, terms, state="active"):
    return _item(jws, state, certificate=jws, terms=fl.treaty_terms(terms))


@pytest.fixture
async def mk(monkeypatch):
    for k in ("FEDERATION_GENESIS_CERT_HASH", "FEDERATION_LICENCE_MODE", "OPERATOR_DID", "REGISTRY_CARD_FANOUT_MODE",
              "REGISTRY_SIGNING_KEY_REQUIRE_ENCRYPTION"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("FRAME_CURRENCY", "ECU")
    monkeypatch.setenv("FEDERATION_GENESIS_TRUST_DOMAIN", GTD)
    monkeypatch.setattr(fl, "_LISTS", {})
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
        await _audit_log_table.make(conn)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as db:
        db.add(models.Developer(id=1, name="admin", email="admin@example.org", hashed_password="x", handle="admin",
                                is_verified=True, is_admin=True))
        await db.commit()
    yield maker
    await engine.dispose()


@pytest.fixture
async def genesis(mk, monkeypatch):
    """This registry is the genesis of GTD (self-issued, its key in the database); B is another root with one frame."""
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", GTD)
    async with mk() as db:
        _row, root = await fl.issue(db, type_="genesis", sub={"url": f"https://{GTD}"}, plan="genesis", days=None,
                                    public_name="Genesis")
        await db.commit()
    b = _key()
    broot = _genesis(b, BTD)
    return SimpleNamespace(mk=mk, root=root, b=b, broot=broot, bframe=_frame(b, BTD, broot, BFTD),
                           terms=_terms(root.jws, broot))


@pytest.fixture
async def frame(mk, monkeypatch):
    """This registry is a frame (FTD) of the network GTD, holding its pinned root; GTD's genesis signed a partner
    certificate for B (built here with GTD's key, as the genesis's list would carry it)."""
    a = _key()
    aroot = _genesis(a, GTD)
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", FTD)
    monkeypatch.setenv("FEDERATION_GENESIS_CERT_HASH", fl.licence_hash(aroot))
    async with mk() as db:
        await fl.store_cert(db, fl.load_cert(aroot), role="root")
        await db.commit()
    b = _key()
    broot = _genesis(b, BTD)
    terms = _terms(aroot, broot)
    return SimpleNamespace(mk=mk, a=a, aroot=aroot, root=fl.load_cert(aroot), b=b, broot=broot,
                           bframe=_frame(b, BTD, broot, BFTD), terms=terms, pcert=_partner_cert(a, aroot, broot, terms))


def _app(mk, *routers):
    from fastapi import FastAPI
    from agentvault_registry import security
    from agentvault_registry.database import get_db
    from agentvault_registry.errors import register_error_handlers
    app = FastAPI()
    register_error_handlers(app)
    for r in routers:
        app.include_router(r.router)

    async def _db():
        async with mk() as s:
            yield s
    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[security.get_current_developer] = lambda: SimpleNamespace(id=1, email="admin@example.org")
    for r in routers:
        for route in r.router.routes:
            for d in getattr(route, "dependencies", None) or []:
                app.dependency_overrides[d.dependency] = lambda: None
    return app


# the client the tests call the app through, kept before any test stubs httpx.AsyncClient for the route's own dial
_ASGI_CLIENT = httpx.AsyncClient


async def _call(app, method, path, json=None):
    async with _ASGI_CLIENT(transport=httpx.ASGITransport(app=app), base_url="https://r.example") as c:
        return await c.request(method, path, json=json)


# --- the genesis: the partner certificate --------------------------------------------------------------------------------


async def test_the_genesis_signs_a_partner_certificate_its_list_carries_with_the_terms(genesis):
    g = genesis
    async with g.mk() as db:
        row, cert = await fl.issue_partner(db, partner_genesis=g.broot, terms=g.terms, public_name="Genesis", created_by=1)
        await db.commit()
    assert (row.role, row.type, row.sub_trust_domain, row.state) == ("issued", fl.PARTNER, BTD, "active")
    assert row.terms == fl.treaty_terms(g.terms)
    pc, why = fl.verify_partner_cert(cert.jws, root=g.root, partner_td=BTD)
    assert pc is not None, why
    async with g.mk() as db:
        jws, payload = await fl.issued_list_jws(db, public_name="Genesis")
    assert fl.verify_list(jws, g.root.key, issuer_td=GTD)[0] is not None
    e = fl.partner_entries(payload)[BTD]
    assert (e["certificate"], e["state"], e["terms"]) == (cert.jws, "active", row.terms)

    later = dict(g.terms, valid_until=g.terms["valid_until"] + 86400)
    async with g.mk() as db:
        _row2, cert2 = await fl.issue_partner(db, partner_genesis=g.broot, terms=later, public_name="Genesis")
        await db.commit()
    async with g.mk() as db:
        rows = {r.hash: r for r in await fl.get_certs(db, "issued") if r.type == fl.PARTNER}
        _jws, payload = await fl.issued_list_jws(db, public_name="Genesis")
    assert (rows[cert.hash].state, rows[cert2.hash].state) == ("superseded", "active")
    assert fl.partner_entries(payload)[BTD]["certificate"] == cert2.jws
    croot = _genesis(_key(), CTD)
    async with g.mk() as db:                      # another partner root's certificate supersedes nothing of this one
        _row3, cert3 = await fl.issue_partner(db, partner_genesis=croot, terms=_terms(g.root.jws, croot),
                                              public_name="Genesis")
        await db.commit()
    async with g.mk() as db:
        rows = {r.hash: r for r in await fl.get_certs(db, "issued") if r.type == fl.PARTNER}
    assert (rows[cert2.hash].state, rows[cert3.hash].state) == ("active", "active")


@pytest.mark.parametrize("change,words", [
    (lambda g: _terms(g.root.jws, g.broot, a_unit="XCU"), "this registry settles in ECU"),
    (lambda g: {**g.terms, "roots": [dict(g.terms["roots"][0], genesis_hash="ab" * 32), g.terms["roots"][1]]},
     "another genesis certificate for this network"),
    (lambda g: {**g.terms, "roots": [g.terms["roots"][0], dict(g.terms["roots"][1], genesis_hash="cd" * 32)]},
     "the partner's genesis certificate does not verify"),
    (lambda g: _terms(_genesis(_key(), CTD), g.broot), "do not name this network's root"),
])
async def test_the_genesis_signs_nothing_under_terms_that_misname_either_root(genesis, change, words):
    with pytest.raises(ValueError) as exc:
        async with genesis.mk() as db:
            await fl.issue_partner(db, partner_genesis=genesis.broot, terms=change(genesis), public_name="Genesis")
    assert words in str(exc.value)
    async with genesis.mk() as db:
        assert [r for r in await fl.get_certs(db, "issued") if r.type == fl.PARTNER] == []


async def test_the_genesis_signs_nothing_with_a_key_its_genesis_certificate_does_not_name(genesis):
    async with genesis.mk() as db:
        for k in (await db.execute(select(models.FederationLicenceKey))).scalars().all():
            k.retired_at = fl._now()
        await db.commit()
    with pytest.raises(ValueError, match="is not the key its genesis certificate names"):
        async with genesis.mk() as db:
            await fl.issue_partner(db, partner_genesis=genesis.broot, terms=genesis.terms, public_name="Genesis")


async def test_a_frame_signs_no_partner_certificate(frame):
    with pytest.raises(ValueError, match="only the network's genesis signs a partner certificate"):
        async with frame.mk() as db:
            await fl.issue_partner(db, partner_genesis=frame.broot, terms=frame.terms, public_name="Frame O")


async def test_a_revoked_partner_certificate_reads_revoked_on_the_genesiss_list_and_drains_then_severs_the_treaty(
        genesis, monkeypatch):
    """V0685 85-B3: while the treaty stands, the revocation is a signed act that drains it (the verdict reads
    `draining`, which no approve takes); once it is severed the verdict reads `revoked`."""
    from agentvault_registry.services import partner_treaty as pt
    g = genesis
    async with g.mk() as db:
        _row, cert = await fl.issue_partner(db, partner_genesis=g.broot, terms=g.terms, public_name="Genesis")
        await fl.opt_in_partner(db, trust_domain=BTD, genesis_hash=fl.licence_hash(g.broot), by=1)
        await db.commit()
    b_list = _list(g.b, BTD, [_item(g.bframe)])[0]

    async def verdict():
        async with g.mk() as db:
            return await fl.presented_verdict_db(db, g.bframe, [g.broot], expect_trust_domain=BFTD,
                                                 carried_root_list=b_list)
    assert (await verdict()).state == fl.PARTNER
    async with g.mk() as db:
        await fl.set_issued_state(db, cert.hash, "revoked", "the treaty ends")
        await db.commit()
    v = await verdict()
    assert (v.state, fl.took_partner_path(v), "says revoked" in v.reason) == (fl.DRAINING, BTD, True), v.reason
    async with g.mk() as db:
        _jws, payload = await fl.issued_list_jws(db, public_name="Genesis")
    assert fl.partner_entries(payload)[BTD]["state"] == "revoked"
    _no_spire_no_events(monkeypatch)
    async with g.mk() as db:
        await fl.withdraw_partner(db, trust_domain=BTD, by=1, reason="the treaty ends", emergency=True)
        assert (await pt.treaty_step(db, partners={}))[BTD]["to"] == fl.TREATY_SEVERED
        await db.commit()
    v = await verdict()
    assert (v.state, fl.took_partner_path(v), "is severed" in v.reason) == ("revoked", BTD, True), v.reason


# --- a frame: the opt-in and the lists -------------------------------------------------------------------------------------


async def test_one_live_opt_in_per_partner_root_and_a_withdrawal_drains_then_the_sever_keeps_the_row(frame, monkeypatch):
    h1, h2 = fl.licence_hash(frame.broot), "ef" * 32
    async with frame.mk() as db:
        r1 = await fl.opt_in_partner(db, trust_domain=BTD.upper(), genesis_hash=h1, by=1)
        assert (await fl.opt_in_partner(db, trust_domain=BTD, genesis_hash=h1, by=1)).id == r1.id     # the same again
        with pytest.raises(ValueError, match="withdraw that first"):
            await fl.opt_in_partner(db, trust_domain=BTD, genesis_hash=h2, by=1)
        for own in (FTD, GTD):
            with pytest.raises(ValueError, match="this network's own"):
                await fl.opt_in_partner(db, trust_domain=own, genesis_hash=h1, by=1)
        with pytest.raises(ValueError, match="64 hex"):
            await fl.opt_in_partner(db, trust_domain=CTD, genesis_hash="not-a-hash", by=1)
        with pytest.raises(ValueError, match="bad partner root trust domain"):
            await fl.opt_in_partner(db, trust_domain="not a domain", genesis_hash=h1, by=1)
        await db.commit()
    # V0685 85-B3: a withdrawal starts the treaty's drain (the row stays live); a new opt-in waits for the sever, which
    # withdraws the row; a second withdrawal of a severed treaty finds nothing
    from agentvault_registry.services import partner_treaty as pt
    _no_spire_no_events(monkeypatch)
    async with frame.mk() as db:
        w = await fl.withdraw_partner(db, trust_domain=BTD, by=1, reason="the treaty ends")
        assert (fl.treaty_state_of(w), w.withdrawn_at, w.drain_reason, w.drain_note) == (
            fl.TREATY_DRAINING, None, "withdrawn", "the treaty ends")
        assert (await fl.withdraw_partner(db, trust_domain=BTD, by=1)).id == w.id      # draining: unchanged
        assert w.drain_reason == "withdrawn"
        with pytest.raises(ValueError, match="draining"):
            await fl.opt_in_partner(db, trust_domain=BTD, genesis_hash=h2, by=1)
        with pytest.raises(ValueError, match="draining"):
            await fl.opt_in_partner(db, trust_domain=BTD, genesis_hash=h1, by=1)
        await pt.sever(db, w, BTD, why="test", roots=frozenset({BTD}))
        assert fl.treaty_state_of(w) == fl.TREATY_SEVERED and w.withdrawn_reason == "the treaty ends"
        with pytest.raises(LookupError):
            await fl.withdraw_partner(db, trust_domain=BTD, by=1)
        r2 = await fl.opt_in_partner(db, trust_domain=BTD, genesis_hash=h2, by=1)
        await db.commit()
    async with frame.mk() as db:
        rows = (await db.execute(select(models.FederationPartnerOptIn))).scalars().all()
        got = sorted((r.partner_trust_domain, r.partner_genesis_hash, r.withdrawn_at is None) for r in rows)
        assert got == sorted([(BTD, h1, False), (BTD, h2, True)])     # h1 is a random root's hash: both sides sorted
        assert (await fl.live_opt_ins(db))[BTD].id == r2.id
    async with frame.mk() as db:                  # the database itself holds one live opt-in per root
        db.add(models.FederationPartnerOptIn(partner_trust_domain=BTD, partner_genesis_hash=h1, opted_in_by=1))
        with pytest.raises(IntegrityError):
            await db.commit()


async def test_a_list_older_than_the_copy_held_is_never_put_back(frame):
    t = _now()
    items = [_partner_item(frame.pcert, frame.terms)]
    l1, p1 = _list(frame.a, GTD, items, at=t - 60)
    l0, p0 = _list(frame.a, GTD, items, at=t - 120)
    l2, p2 = _list(frame.a, GTD, items, at=t - 10)
    async with frame.mk() as db:
        assert await fl.store_verified_list(db, issuer_td=GTD, jws=l1, payload=p1, source="test") == (True, "")
        ok, why = await fl.store_verified_list(db, issuer_td=GTD, jws=l0, payload=p0)
        assert not ok and "older than the copy held" in why
        assert (await fl.stored_list(db, GTD)).jws == l1
        assert await fl.store_verified_list(db, issuer_td=GTD.upper(), jws=l2, payload=p2) == (True, "")
        before = (await fl.stored_list(db, GTD)).verified_at
        assert await fl.store_verified_list(db, issuer_td=GTD, jws=l2, payload=p2) == (True, "")    # the same copy again
        assert (await fl.stored_list(db, GTD)).verified_at > before
        assert await fl.store_verified_list(db, issuer_td=GTD, jws=l1, payload={**p1, "generated_at": None}) == (
            False, "the list carries no signed time")
        await db.commit()
    async with frame.mk() as db:
        rows = (await db.execute(select(models.FederationLicenceList))).scalars().all()
    assert [(r.issuer_trust_domain, r.jws, int(r.generated_at.timestamp())) for r in rows] == [(GTD, l2, t - 10)]


async def test_a_frame_reads_serves_and_hands_on_the_copy_of_its_genesiss_list_it_holds(frame, monkeypatch):
    from agentvault_registry.routers import federation_licence as route
    app = _app(frame.mk, route)
    async with frame.mk() as db:
        assert await fl.own_root_list_jws(db, public_name="Frame O") is None
    assert (await _call(app, "GET", "/api/v1/federation/licence/root-list")).status_code == 404
    t = _now()
    l1, p1 = _list(frame.a, GTD, [_partner_item(frame.pcert, frame.terms)], at=t - 30)
    async with frame.mk() as db:
        await fl.store_verified_list(db, issuer_td=GTD, jws=l1, payload=p1)
        await db.commit()
    async with frame.mk() as db:
        lists = await fl.lists_for_verdicts(db, now_ts=t)
        ctx = (await fl.partner_roots(db, root=frame.root, now_ts=t))[BTD]
        handed = await fl.own_root_list_jws(db, public_name="Frame O")
    assert lists[GTD]["states"][fl.licence_hash(frame.pcert)] == "active"
    assert (ctx.certificate, ctx.state, ctx.opted_in_hash, ctx.list_states) == (frame.pcert, "active", None, None)
    assert ctx.listed_at and abs(ctx.listed_at - t) < 120
    assert handed == l1
    r = await _call(app, "GET", "/api/v1/federation/licence/root-list")
    assert r.status_code == 200, r.text
    assert (r.json()["jws"], r.json()["issuer"], r.json()["source"]) == (l1, GTD, "mirror")
    monkeypatch.setenv("OPERATOR_DID", "did:theprotocol:operator-o")
    assert (await _call(app, "GET", "/api/v1/federation/licence/root-list")).status_code == 404   # its frame serves it
    monkeypatch.delenv("OPERATOR_DID")
    async with frame.mk() as db:                  # this network's list is as fresh as the copy's last verification
        row = await fl.stored_list(db, GTD)
        row.verified_at = fl._dt.datetime.fromtimestamp(t - 3 * 86400, fl._dt.timezone.utc)
        await db.commit()
    async with frame.mk() as db:
        assert (await fl.partner_roots(db, root=frame.root, now_ts=t))[BTD].listed_at == t - 3 * 86400
    async with frame.mk() as db:                  # a copy over the carry limit rides no invitation
        row = await fl.stored_list(db, GTD)
        row.jws = "x" * (fl.ROOT_LIST_CARRY_MAX + 1)
        await db.commit()
    async with frame.mk() as db:
        assert await fl.own_root_list_jws(db, public_name="Frame O") is None
    async with frame.mk() as db:                  # a stored copy the root's key did not sign is not read
        row = await fl.stored_list(db, GTD)
        row.jws = _list(_key(), GTD, [_partner_item(frame.pcert, frame.terms)], at=t - 5)[0]
        await db.commit()
    async with frame.mk() as db:
        assert await fl.partner_roots(db, root=frame.root, now_ts=t) == {}
        assert GTD not in await fl.lists_for_verdicts(db, now_ts=t)


async def test_a_carried_list_is_kept_only_when_a_partner_root_on_this_networks_list_signed_it(frame):
    t = _now()
    a_list, a_p = _list(frame.a, GTD, [_partner_item(frame.pcert, frame.terms)], at=t - 30)
    b_list, _ = _list(frame.b, BTD, [_item(frame.bframe)], at=t - 20)
    c = _key()
    c_list, _ = _list(c, CTD, [], at=t - 20)
    forged, _ = _list(c, BTD, [_item(frame.bframe)], at=t - 20)
    async with frame.mk() as db:
        itd, why = await fl.verify_carried_list(db, b_list)      # before this frame holds its genesis's list
        assert itd is None and why == f"{BTD} is not a partner root on this network's list"
        await fl.store_verified_list(db, issuer_td=GTD, jws=a_list, payload=a_p)
        await db.commit()
    async with frame.mk() as db:
        assert await fl.verify_carried_list(db, b_list) == (BTD, "")
        assert await fl.verify_carried_list(db, a_list) == (None, "it is not a partner root's list")
        assert await fl.verify_carried_list(db, c_list) == (None, f"{CTD} is not a partner root on this network's list")
        assert await fl.verify_carried_list(db, forged) == (None, "the list's signature does not verify")
        assert await fl.verify_carried_list(db, "not.a.list") == (None, "it is not a licence list")
        assert await fl.verify_carried_list(db, None) == (None, "it is not a licence list")


async def test_the_partner_roots_list_is_read_from_the_newer_of_the_copy_held_and_a_carried_one(frame):
    t = _now()
    a_list, a_p = _list(frame.a, GTD, [_partner_item(frame.pcert, frame.terms)], at=t - 30)
    back = {"hash": "ab" * 32, "type": fl.PARTNER, "sub_trust_domain": GTD, "state": "active", "iat": t - 500,
            "certificate": "h.p.s"}
    held, held_p = _list(frame.b, BTD, [_item(frame.bframe, "suspended"), back], at=t - 100)
    newer, _ = _list(frame.b, BTD, [_item(frame.bframe), back], at=t - 50)
    older, _ = _list(frame.b, BTD, [_item(frame.bframe)], at=t - 200)
    async with frame.mk() as db:
        await fl.store_verified_list(db, issuer_td=GTD, jws=a_list, payload=a_p)
        await fl.store_verified_list(db, issuer_td=BTD, jws=held, payload=held_p)
        await db.commit()
    hb = fl.licence_hash(frame.bframe)
    async with frame.mk() as db:
        alone = (await fl.partner_roots(db, root=frame.root, now_ts=t))[BTD]
        carried = (await fl.partner_roots(db, root=frame.root, now_ts=t, carried={BTD: newer}))[BTD]
        stale = (await fl.partner_roots(db, root=frame.root, now_ts=t, carried={BTD: older}))[BTD]
        assert (await fl.stored_list(db, BTD)).jws == held                # a carried copy is read, never stored
    assert (alone.list_generated_at, alone.list_states[hb], alone.reciprocal) == (t - 100, "suspended", "active")
    assert (carried.list_generated_at, carried.list_states[hb]) == (t - 50, "active")
    assert (stale.list_generated_at, stale.list_states[hb]) == (t - 100, "suspended")


async def test_the_invitation_verdict_reads_partner_only_with_the_opt_in_and_the_partner_roots_list(frame):
    t = _now()
    a_list, a_p = _list(frame.a, GTD, [_partner_item(frame.pcert, frame.terms)], at=t - 30)
    b_list, _ = _list(frame.b, BTD, [_item(frame.bframe)], at=t - 20)

    async def verdict(carried=None):
        async with frame.mk() as db:
            return await fl.presented_verdict_db(db, frame.bframe, [frame.broot], expect_trust_domain=BFTD,
                                                 carried_root_list=carried)
    v = await verdict(b_list)                     # this network's list names no partner certificate here yet
    assert (v.state, fl.took_partner_path(v)) == ("invalid", None) and "not by the network's genesis" in v.reason
    async with frame.mk() as db:
        await fl.store_verified_list(db, issuer_td=GTD, jws=a_list, payload=a_p)
        await db.commit()
    v = await verdict(b_list)
    assert (v.state, fl.took_partner_path(v)) == ("invalid", BTD) and "has not opted in" in v.reason
    async with frame.mk() as db:
        await fl.opt_in_partner(db, trust_domain=BTD, genesis_hash=fl.licence_hash(frame.broot), by=1)
        await db.commit()
    v = await verdict()
    assert v.state != fl.PARTNER and "no verified licence list" in v.reason    # no list from the partner root anywhere
    v = await verdict(_list(_key(), BTD, [_item(frame.bframe)], at=t - 20)[0])  # one the partner root's key did not sign
    assert v.state != fl.PARTNER and "no verified licence list" in v.reason
    v = await verdict(b_list)
    assert (v.state, v.hash, fl.took_partner_path(v)) == (fl.PARTNER, fl.licence_hash(frame.bframe), BTD)
    v = await verdict(_list(frame.b, BTD, [_item(frame.bframe, "revoked")], at=t - 10)[0])
    assert v.state == "revoked"


async def test_the_cycle_reads_the_partner_roots_list_from_its_frame_and_judges_that_frames_row(frame, monkeypatch):
    monkeypatch.setenv("FEDERATION_LICENCE_MODE", "enforce")
    t = _now()
    answers = {fl.FED_LIST_PATH: _list(frame.a, GTD, [_partner_item(frame.pcert, frame.terms)], at=t - 30)[0],
               fl.ROOT_LIST_PATH: _list(frame.b, BTD, [_item(frame.bframe)], at=t - 20)[0]}
    asked = []

    async def fetch_json(peer, path):
        asked.append((peer.name, path))
        if path == fl.FED_LIST_PATH and peer.name == "Genesis" or path == fl.ROOT_LIST_PATH:
            return 200, {"jws": answers[path]}
        return 404, {}
    lic = {"certificate": frame.bframe, "chain": [frame.broot], "hash": fl.licence_hash(frame.bframe)}
    await _peer_row(frame.mk, "Genesis", GTD, f"https://{GTD}:8443", peer_type="frame")
    ck = _key()                                   # a partner row of another root, read before the partner frame
    croot = _genesis(ck, CTD)
    await _peer_row(frame.mk, "Other Partner", "cframe.example.com", "https://cframe.example.com:8443",
                    peer_type=fl.PARTNER, cached={"federation": {"licence": {
                        "certificate": _frame(ck, CTD, croot, "cframe.example.com"), "chain": [croot]}}})
    await _peer_row(frame.mk, "Partner Frame", BFTD, f"https://{BFTD}:8443", peer_type="frame",
                    cached={"federation": {"licence": lic}})

    async def cycle():
        async with frame.mk() as db:
            peers = (await db.execute(select(models.PeerRegistry).order_by(models.PeerRegistry.id))).scalars().all()
            summary = await fl.refresh_frame_cycle(db, peers=peers, fetch_json=fetch_json)
            await db.commit()
        async with frame.mk() as db:
            row = (await db.execute(select(models.PeerRegistry).where(
                models.PeerRegistry.name == "Partner Frame"))).scalar_one()
        return summary, row

    summary, row = await cycle()                  # no opt-in: its root's list is not fetched and it reads invalid
    assert (row.peer_type, row.licence_state) == (fl.PARTNER, "invalid") and "has not opted in" in row.licence_reason
    assert ("Partner Frame", fl.ROOT_LIST_PATH) not in asked and summary["partners"][BTD]["opted_in"] is False
    assert "Partner Frame" in summary["refused"]
    async with frame.mk() as db:
        await fl.opt_in_partner(db, trust_domain=BTD, genesis_hash=fl.licence_hash(frame.broot), by=1)
        await db.commit()
    summary, row = await cycle()
    assert ("Partner Frame", fl.ROOT_LIST_PATH) in asked and ("Other Partner", fl.ROOT_LIST_PATH) not in asked
    assert (row.peer_type, row.licence_state, row.licence_hash) == (fl.PARTNER, fl.PARTNER, fl.licence_hash(frame.bframe))
    assert summary["partners"][BTD]["list_signed_at"] == t - 20 and "Partner Frame" not in summary["refused"]
    answers[fl.ROOT_LIST_PATH] = _list(frame.b, BTD, [_item(frame.bframe, "revoked")], at=t - 5)[0]
    summary, row = await cycle()
    assert row.licence_state == "revoked" and "Partner Frame" in summary["refused"]
    answers[fl.ROOT_LIST_PATH] = _list(_key(), BTD, [_item(frame.bframe)], at=t - 1)[0]   # newer, another key's
    summary, row = await cycle()
    assert row.licence_state == "revoked" and any("was refused" in n for n in summary["notes"])


# --- the invitation rail (this registry is the genesis) -------------------------------------------------------------------


@pytest.fixture
async def rail(genesis, monkeypatch):
    from agentvault_registry.routers import frame_invitations as route
    calls = SimpleNamespace(imported=[], licences=[], stores=[], callbacks=[], order=[])

    class _Mgr:
        async def fetch_remote_bundle(self, url, td, **kw):
            return STUB_PEM, "application/x-pem-file", None

        async def add_peer_bundle(self, td, body, format_hint=None):
            calls.imported.append(td)
            calls.order.append(("import", td))
            return SimpleNamespace(ok=True, message="ok")

        async def read_own_bundle(self, fmt):
            return '{"keys": []}', ""
    mgr = _Mgr()
    monkeypatch.setattr(route, "get_frame_trust_manager", lambda: mgr)

    async def _done(*a, **kw):
        return {"ok": True}
    monkeypatch.setattr(route, "_federate_entries_after_bundle", _done)
    monkeypatch.setattr(route, "_federation_relationship_after_bundle", _done)

    async def _licence(*a, **kw):
        calls.licences.append(a)
        return None, None, None
    monkeypatch.setattr(route, "_issue_frame_license", _licence)

    async def _nothing(*a, **kw):
        return None
    monkeypatch.setattr(route, "_emit_event", _nothing)
    monkeypatch.setattr(route, "_clear_card_pull_parking", _nothing)
    monkeypatch.setattr(route, "_schedule_compliance_baseline", lambda *a, **kw: None)
    monkeypatch.setattr(route, "_send_themed_email_fnf", lambda *a, **kw: None)
    monkeypatch.setattr(route, "_admin_notification_email", lambda: None)

    async def _callback(*a, **kw):
        calls.callbacks.append(kw)
        return True, None, {}
    monkeypatch.setattr(route, "_post_bilateral_finalize", _callback)

    async def _registered(*a, **kw):
        calls.stores.append(kw)
        return SimpleNamespace(ok=True, detail=None)
    monkeypatch.setattr(route.frame_data_plane_sync, "register_cross_frame_peer", _registered)
    monkeypatch.setattr(route.frame_data_plane_sync, "register_federation_operator", _registered)
    # V0685 85-B3X: the issuer binding's holds (here and on this frame's TEG) are recorded, not kept: no TEG answers here
    try:
        from agentvault_registry.services import partner_binding as _pb

        async def _binding(targets, *, site, by=None, wait_max=15.0, **_kw):
            calls.order.append(("binding", sorted(targets), site))
            return {"held": sorted({td for td, _root in targets}), "waited": 0.0}
        monkeypatch.setattr(_pb, "ensure", _binding)
    except ImportError:   # an image before the binding holds
        pass
    monkeypatch.setattr(route, "_refresh_trust_view", _trust_view, raising=False)
    monkeypatch.setenv("FEDERATION_LICENCE_MODE", "enforce")
    return SimpleNamespace(**vars(genesis), app=_app(genesis.mk, route), calls=calls)


async def _trust_view(site, trust_domain, *, present, **_kw):
    return {"ok": True, "listed": present, "message": "stubbed", "every_worker_within_seconds": 60}


async def _treaty(r, *, opt_in=True):
    async with r.mk() as db:
        await fl.issue_partner(db, partner_genesis=r.broot, terms=r.terms, public_name="Genesis")
        if opt_in:
            await fl.opt_in_partner(db, trust_domain=BTD, genesis_hash=fl.licence_hash(r.broot), by=1)
        await db.commit()


async def _invitation(r, *, certificate=None, root_list=None, sent=False):
    """An invitation from the partner root's frame (the approve side), or, with `sent`, one this registry sent it (the
    finalize side: the row the outbound route writes, naming this registry's own trust domain)."""
    inv_id, nonce = "inv-" + secrets.token_hex(6), secrets.token_hex(16)
    td = os.environ["SPIRE_TRUST_DOMAIN"] if sent else BFTD
    async with r.mk() as db:
        db.add(models.FrameInvitation(
            id=inv_id, initiator_trust_domain=td, initiator_bundle_endpoint_url=f"https://{td}:8443/.well-known/spiffe/bundle",
            initiator_federation_endpoint_url=f"https://{td}:8443", initiator_event_store_url=f"https://{td}:8445",
            initiator_name="Partner Frame",
            initiator_contact_email="ops@example.net", initiator_nonce=nonce, status="pending",
            initiator_licence_certificate=certificate, initiator_licence_chain=([r.broot] if certificate else None),
            initiator_licence_root_list=root_list))
        await db.commit()
    return inv_id, nonce


async def _rows(r):
    async with r.mk() as db:
        return (await db.execute(select(models.PeerRegistry))).scalars().all()


async def _approve(r, inv_id, **body):
    return await _call(r.app, "POST", f"/api/v1/admin/federation/frame-invitations/{inv_id}/approve", json=body)


async def _finalize(r, inv_id, nonce, *, root_list):
    return await _call(r.app, "POST", f"/api/v1/federation/frame-invitations/{inv_id}/finalize", json={
        "approver_trust_domain": BFTD, "approver_bundle_endpoint_url": f"https://{BFTD}:8443/.well-known/spiffe/bundle",
        "approver_federation_endpoint_url": f"https://{BFTD}:8443", "approver_name": "Partner Frame",
        "approver_bundle_pem": STUB_PEM, "nonce_echo": nonce, "approver_licence_certificate": r.bframe,
        "approver_licence_chain": [r.broot], "approver_licence_root_list": root_list})


async def test_the_approve_types_a_frame_of_the_partner_root_partner_and_issues_it_nothing(rail):
    await _treaty(rail)
    inv_id, _ = await _invitation(rail, certificate=rail.bframe, root_list=_list(rail.b, BTD, [_item(rail.bframe)])[0])
    r = await _approve(rail, inv_id)
    assert r.status_code == 200, r.text
    assert r.json()["partner_root"] == BTD and r.json()["presented_licence"]["state"] == fl.PARTNER
    (row,) = await _rows(rail)
    assert (row.peer_type, row.trust_domain, row.status, row.hop_distance) == (fl.PARTNER, BFTD, "ACTIVE", 1)
    assert (row.licence_state, row.licence_hash) == (fl.PARTNER, fl.licence_hash(rail.bframe))
    assert rail.calls.imported == [BFTD]                              # federated: its bundle is imported
    assert rail.calls.licences == [] and rail.calls.stores == []      # no admission key, no store registration
    (cb,) = rail.calls.callbacks
    assert "licence_certificate" not in cb                            # no network licence of this network
    assert cb["approver_licence_certificate"] == rail.root.jws        # this registry's own, for the partner's verdict
    assert fl.verify_list(cb["approver_licence_root_list"], rail.root.key, issuer_td=GTD)[0] is not None


async def test_the_approve_adopts_the_row_held_for_a_frame_of_the_partner_root_as_a_partner_row(rail):
    await _treaty(rail)
    await _peer_row(rail.mk, "Partner Frame", BFTD, f"https://{BFTD}:8443", peer_type="discovered")
    inv_id, _ = await _invitation(rail, certificate=rail.bframe, root_list=_list(rail.b, BTD, [_item(rail.bframe)])[0])
    r = await _approve(rail, inv_id)
    assert r.status_code == 200, r.text
    (row,) = await _rows(rail)
    assert (row.peer_type, row.hop_distance, row.status, row.licence_state, row.licence_hash) == (
        fl.PARTNER, 1, "ACTIVE", fl.PARTNER, fl.licence_hash(rail.bframe))


async def test_the_finalize_retry_for_a_frame_of_the_partner_root_rotates_no_licence(rail, monkeypatch):
    from agentvault_registry.routers import frame_invitations as route
    await _treaty(rail)
    inv_id, _ = await _invitation(rail, certificate=rail.bframe, root_list=_list(rail.b, BTD, [_item(rail.bframe)])[0])
    answers = [(False, "the peer did not answer", None), (True, None, {})]

    async def _callback(*a, **kw):
        rail.calls.callbacks.append(kw)
        return answers.pop(0)
    monkeypatch.setattr(route, "_post_bilateral_finalize", _callback)
    r = await _approve(rail, inv_id)
    assert r.status_code == 200 and r.json()["completed"] is False, r.text
    r = await _call(rail.app, "POST", f"/api/v1/admin/federation/frame-invitations/{inv_id}/finalize-retry", json=None)
    assert r.status_code == 200, r.text
    assert (r.json()["completed"], r.json()["federation_license_id"], r.json()["federation_license_rotated"]) == \
        (True, None, False)
    assert rail.calls.licences == [] and answers == []
    for kw in rail.calls.callbacks:
        assert kw["approver_licence_certificate"] == rail.root.jws and not kw.get("licence_certificate")
        assert fl.verify_list(kw["approver_licence_root_list"], rail.root.key, issuer_td=GTD)[0] is not None


async def test_the_approve_refuses_a_network_licence_for_a_frame_of_the_partner_root(rail):
    await _treaty(rail)
    inv_id, _ = await _invitation(rail, certificate=rail.bframe, root_list=_list(rail.b, BTD, [_item(rail.bframe)])[0])
    r = await _approve(rail, inv_id, network_licence_plan="research")
    assert r.status_code == 409 and f"a frame of the partner root {BTD}" in r.text
    assert await _rows(rail) == [] and rail.calls.imported == [] and rail.calls.licences == []


async def test_in_enforce_the_approve_refuses_a_frame_of_the_partner_root_without_the_opt_in(rail):
    await _treaty(rail, opt_in=False)
    inv_id, _ = await _invitation(rail, certificate=rail.bframe, root_list=_list(rail.b, BTD, [_item(rail.bframe)])[0])
    r = await _approve(rail, inv_id)
    assert r.status_code == 403 and "partner verdict required" in r.text and "has not opted in" in r.text
    assert await _rows(rail) == [] and rail.calls.imported == []
    async with rail.mk() as db:
        assert (await db.get(models.FrameInvitation, inv_id)).status == "pending"


async def test_in_observe_the_approve_goes_on_and_records_the_verdict_it_read(rail, monkeypatch):
    monkeypatch.setenv("FEDERATION_LICENCE_MODE", "observe")
    await _treaty(rail, opt_in=False)
    inv_id, _ = await _invitation(rail, certificate=rail.bframe, root_list=_list(rail.b, BTD, [_item(rail.bframe)])[0])
    r = await _approve(rail, inv_id)
    assert r.status_code == 200, r.text
    (row,) = await _rows(rail)
    assert (row.peer_type, row.licence_state) == (fl.PARTNER, "invalid") and "has not opted in" in row.licence_reason
    assert rail.calls.licences == [] and rail.calls.stores == []


async def test_the_finalize_records_an_approver_of_the_partner_root_as_a_partner_row(rail):
    await _treaty(rail)
    inv_id, nonce = await _invitation(rail, sent=True)
    r = await _finalize(rail, inv_id, nonce, root_list=_list(rail.b, BTD, [_item(rail.bframe)])[0])
    assert r.status_code == 200, r.text
    assert r.json()["partner_root"] == BTD and r.json()["approver_licence"]["state"] == fl.PARTNER
    (row,) = await _rows(rail)
    assert (row.peer_type, row.trust_domain, row.licence_state) == (fl.PARTNER, BFTD, fl.PARTNER)
    assert rail.calls.imported == [BFTD]


async def test_in_enforce_the_finalize_refuses_an_approver_of_the_partner_root_before_any_bundle(rail):
    await _treaty(rail, opt_in=False)
    inv_id, nonce = await _invitation(rail, sent=True)
    r = await _finalize(rail, inv_id, nonce, root_list=_list(rail.b, BTD, [_item(rail.bframe)])[0])
    assert r.status_code == 403 and "partner verdict required" in r.text
    assert await _rows(rail) == [] and rail.calls.imported == []


# --- lists dated ahead, the trust domains this network holds, a finalize without a certificate, ---------------------------
# --- revoke and resync of a partner row, a withdrawal through the cycle, a concurrent opt-in ------------------------------


async def test_a_list_signed_ahead_of_the_clock_is_never_kept_and_never_displaces_the_copy_held(frame):
    t = _now()
    ahead, ahead_p = _list(frame.a, GTD, [_partner_item(frame.pcert, frame.terms)], at=t + 3600)
    async with frame.mk() as db:
        kept, why = await fl.store_verified_list(db, issuer_td=GTD, jws=ahead, payload=ahead_p)
        assert (kept, "ahead of this registry's clock" in why) == (False, True), why
        assert await fl.stored_list(db, GTD) is None
        honest, honest_p = _list(frame.a, GTD, [_partner_item(frame.pcert, frame.terms)], at=t - 5)
        assert (await fl.store_verified_list(db, issuer_td=GTD, jws=honest, payload=honest_p))[0] is True
        skew, skew_p = _list(frame.a, GTD, [_partner_item(frame.pcert, frame.terms)], at=t + 120)   # clock skew is kept
        assert (await fl.store_verified_list(db, issuer_td=GTD, jws=skew, payload=skew_p))[0] is True
        held, held_p = _list(frame.b, BTD, [_item(frame.bframe)], at=t - 20)
        assert (await fl.store_verified_list(db, issuer_td=BTD, jws=held, payload=held_p))[0] is True
        await db.commit()
    carried = _list(frame.b, BTD, [_item(frame.bframe, "revoked")], at=t + 3600)[0]
    async with frame.mk() as db:
        ctx = (await fl.partner_roots(db, root=frame.root, now_ts=t, carried={BTD: carried}))[BTD]
    assert (ctx.list_generated_at, ctx.list_states) == (t - 20, {fl.licence_hash(frame.bframe): "active"})


async def test_the_partner_roots_carry_the_trust_domains_this_network_holds(frame):
    t = _now()
    member = _frame(frame.a, GTD, frame.aroot, "member.example.org")
    gone = _frame(frame.a, GTD, frame.aroot, "gone.example.org")
    lst, lst_p = _list(frame.a, GTD, [_partner_item(frame.pcert, frame.terms), _item(member), _item(gone, "revoked")],
                       at=t - 10)
    async with frame.mk() as db:
        assert (await fl.store_verified_list(db, issuer_td=GTD, jws=lst, payload=lst_p))[0] is True
        await db.commit()
    await _peer_row(frame.mk, "Row Member", "rowmember.example.org", "https://rowmember.example.org:8443", peer_type="frame")
    await _peer_row(frame.mk, "Partner Frame", BFTD, f"https://{BFTD}:8443", peer_type=fl.PARTNER)
    await _peer_row(frame.mk, "Learned", "learned.example.org", "https://learned.example.org:8443")
    await _peer_row(frame.mk, "Retired", "retired.example.org", "https://retired.example.org:8443", peer_type="frame")
    async with frame.mk() as db:
        (await db.execute(select(models.PeerRegistry).where(models.PeerRegistry.name == "Retired"))).scalar_one().status = \
            "INACTIVE"
        await db.commit()
    async with frame.mk() as db:
        ctx = (await fl.partner_roots(db, root=frame.root, now_ts=t))[BTD]
        assert await fl.partner_root_domains(db) == {BTD}
    assert ctx.held_trust_domains == {FTD, "member.example.org", "gone.example.org", "rowmember.example.org"}


@pytest.mark.parametrize("mode", ["enforce", "off"])
async def test_the_approve_refuses_a_partner_roots_certificate_for_a_frame_this_network_holds(rail, monkeypatch, mode):
    monkeypatch.setenv("FEDERATION_LICENCE_MODE", mode)
    await _treaty(rail)
    await _peer_row(rail.mk, "Member Frame", BFTD, "https://member-frame.example.org:8443", peer_type="frame")
    inv_id, _ = await _invitation(rail, certificate=rail.bframe, root_list=_list(rail.b, BTD, [_item(rail.bframe)])[0])
    r = await _approve(rail, inv_id)
    assert r.status_code == 409 and "a trust domain this network holds" in r.text, r.text
    (row,) = await _rows(rail)
    assert (row.peer_type, row.base_url, row.licence_state) == ("frame", "https://member-frame.example.org:8443", None)
    assert rail.calls.imported == [] and rail.calls.callbacks == []
    async with rail.mk() as db:
        assert (await db.get(models.FrameInvitation, inv_id)).status == "pending"


async def test_the_approve_refuses_a_partner_roots_certificate_for_a_domain_this_networks_list_names(rail):
    await _treaty(rail)
    async with rail.mk() as db:   # this network licensed that trust domain once (any state counts)
        await fl.store_cert(db, fl.load_cert(_frame(_key(), GTD, rail.root.jws, BFTD)), role="issued")
        await db.commit()
    inv_id, _ = await _invitation(rail, certificate=rail.bframe, root_list=_list(rail.b, BTD, [_item(rail.bframe)])[0])
    r = await _approve(rail, inv_id)
    assert r.status_code == 409 and "a trust domain this network holds" in r.text, r.text
    assert await _rows(rail) == [] and rail.calls.imported == []


async def test_the_finalize_refuses_an_approver_of_the_partner_root_for_a_frame_this_network_holds(rail):
    await _treaty(rail)
    await _peer_row(rail.mk, "Member Frame", BFTD, "https://member-frame.example.org:8443", peer_type="frame")
    inv_id, nonce = await _invitation(rail, sent=True)
    r = await _finalize(rail, inv_id, nonce, root_list=_list(rail.b, BTD, [_item(rail.bframe)])[0])
    assert r.status_code == 409 and "a trust domain this network holds" in r.text, r.text
    (row,) = await _rows(rail)
    assert (row.peer_type, row.base_url) == ("frame", "https://member-frame.example.org:8443")
    assert rail.calls.imported == []


async def _finalize_bare(r, inv_id, nonce):
    """A finalize whose approver hands over no licence certificate of its own."""
    return await _call(r.app, "POST", f"/api/v1/federation/frame-invitations/{inv_id}/finalize", json={
        "approver_trust_domain": BFTD, "approver_bundle_endpoint_url": f"https://{BFTD}:8443/.well-known/spiffe/bundle",
        "approver_federation_endpoint_url": f"https://{BFTD}:8443", "approver_name": "Partner Frame",
        "approver_bundle_pem": STUB_PEM, "nonce_echo": nonce})


async def test_in_enforce_a_finalize_without_the_approvers_certificate_is_refused_while_a_treaty_is_held(rail):
    await _treaty(rail, opt_in=False)
    inv_id, nonce = await _invitation(rail, sent=True)
    r = await _finalize_bare(rail, inv_id, nonce)
    assert r.status_code == 403 and "hands over no licence certificate of its own" in r.text, r.text
    assert await _rows(rail) == [] and rail.calls.imported == []


async def test_in_observe_a_finalize_without_the_approvers_certificate_goes_on(rail, monkeypatch):
    monkeypatch.setenv("FEDERATION_LICENCE_MODE", "observe")
    await _treaty(rail, opt_in=False)
    inv_id, nonce = await _invitation(rail, sent=True)
    r = await _finalize_bare(rail, inv_id, nonce)
    assert r.status_code == 200, r.text
    (row,) = await _rows(rail)
    assert (row.peer_type, row.trust_domain) == ("frame", BFTD) and rail.calls.imported == [BFTD]


async def test_without_a_treaty_a_finalize_without_the_approvers_certificate_goes_on_as_before(rail):
    inv_id, nonce = await _invitation(rail, sent=True)
    r = await _finalize_bare(rail, inv_id, nonce)
    assert r.status_code == 200, r.text
    (row,) = await _rows(rail)
    assert row.peer_type == "frame" and rail.calls.imported == [BFTD]


async def test_the_approver_hands_its_own_licence_to_an_initiator_of_this_network_too(rail, monkeypatch):
    from agentvault_registry.routers import frame_invitations as route
    monkeypatch.setenv("FEDERATION_LICENCE_MODE", "off")
    answers = [(False, "the peer did not answer", None), (True, None, {})]

    async def _callback(*a, **kw):
        rail.calls.callbacks.append(kw)
        return answers.pop(0)
    monkeypatch.setattr(route, "_post_bilateral_finalize", _callback)
    inv_id, _ = await _invitation(rail)            # presents no certificate: no partner root's frame
    r = await _approve(rail, inv_id)
    assert r.status_code == 200 and r.json()["completed"] is False, r.text
    r = await _call(rail.app, "POST", f"/api/v1/admin/federation/frame-invitations/{inv_id}/finalize-retry", json=None)
    assert r.status_code == 200 and r.json()["completed"] is True, r.text
    assert len(rail.calls.callbacks) == 2 and answers == []       # the approve's callback, then the retry's
    for cb in rail.calls.callbacks:
        assert cb["approver_licence_certificate"] == rail.root.jws
        assert fl.verify_list(cb["approver_licence_root_list"], rail.root.key, issuer_td=GTD)[0] is not None


async def test_revoke_and_resync_take_a_partner_row(rail, monkeypatch):
    from agentvault_registry.routers import frame_invitations as route
    await _treaty(rail)
    inv_id, _ = await _invitation(rail, certificate=rail.bframe, root_list=_list(rail.b, BTD, [_item(rail.bframe)])[0])
    assert (await _approve(rail, inv_id)).status_code == 200
    (row,) = await _rows(rail)
    assert row.peer_type == fl.PARTNER
    torn = SimpleNamespace(spire=[], sf4=[], sf5=[])

    async def _spire(mgr, td):
        torn.spire.append(td)
        return SimpleNamespace(ok=True, message="ok"), SimpleNamespace(ok=True, message="ok")
    monkeypatch.setattr(route, "revoke_spire_federation", _spire)

    async def _sf4(td):
        torn.sf4.append(td)
        return SimpleNamespace(ok=True, detail=None)

    async def _sf5(spiffe):
        torn.sf5.append(spiffe)
        return SimpleNamespace(ok=True, detail=None)
    monkeypatch.setattr(route.frame_data_plane_sync, "suspend_cross_frame_peer", _sf4)
    monkeypatch.setattr(route.frame_data_plane_sync, "suspend_federation_operator_by_spiffe", _sf5)

    class _Emitter:
        async def emit(self, **kw):
            return None
    monkeypatch.setattr(route, "get_event_emitter", lambda: _Emitter())
    r = await _call(rail.app, "POST", f"/api/v1/admin/federation/frames/{row.id}/resync-eventstore")
    assert r.status_code == 200, r.text
    assert (r.json()["partner"], r.json()["sf4_registered"], r.json()["sf5_registered"]) == (True, False, False)
    assert rail.calls.stores == []                                    # a partner frame is never registered with the store
    assert (torn.sf4, torn.sf5) == ([BFTD], [f"spiffe://{BFTD}"])
    r = await _call(rail.app, "POST", f"/api/v1/admin/federation/frames/{row.id}/revoke", json={"reason": "treaty ended"})
    assert r.status_code == 200 and r.json()["status"] == "revoked", r.text
    assert torn.spire == [BFTD] and torn.sf4 == [BFTD, BFTD]
    (row,) = await _rows(rail)
    assert (row.status, row.deactivated_reason) == ("INACTIVE", "frame_revoked")
    await _peer_row(rail.mk, "Learned", "learned.example.org", "https://learned.example.org:8443")
    learned = next(x for x in await _rows(rail) if x.name == "Learned")
    for path in (f"/api/v1/admin/federation/frames/{learned.id}/resync-eventstore",
                 f"/api/v1/admin/federation/frames/{learned.id}/revoke"):
        assert (await _call(rail.app, "POST", path, json={"reason": "x"})).status_code == 422


async def test_a_withdrawal_drains_then_reads_revoked_through_the_cycle_however_old_the_lists_grow(frame, monkeypatch):
    monkeypatch.setenv("FEDERATION_LICENCE_MODE", "enforce")
    from tests._doubles import no_partner_reservations
    no_partner_reservations(monkeypatch)   # V0686 86-TX
    _no_spire_no_events(monkeypatch)
    t = _now()
    answers = {fl.FED_LIST_PATH: _list(frame.a, GTD, [_partner_item(frame.pcert, frame.terms)], at=t - 30)[0],
               fl.ROOT_LIST_PATH: _list(frame.b, BTD, [_item(frame.bframe)], at=t - 20)[0]}

    async def fetch_json(peer, path):
        if answers.get(path) and (path == fl.ROOT_LIST_PATH or peer.name == "Genesis"):
            return 200, {"jws": answers[path]}
        return 404, {}
    lic = {"certificate": frame.bframe, "chain": [frame.broot], "hash": fl.licence_hash(frame.bframe)}
    await _peer_row(frame.mk, "Genesis", GTD, f"https://{GTD}:8443", peer_type="frame")
    await _peer_row(frame.mk, "Partner Frame", BFTD, f"https://{BFTD}:8443", peer_type=fl.PARTNER,
                    cached={"federation": {"licence": lic}})
    async with frame.mk() as db:
        await fl.opt_in_partner(db, trust_domain=BTD, genesis_hash=fl.licence_hash(frame.broot), by=1)
        await db.commit()

    async def cycle():
        async with frame.mk() as db:
            peers = (await db.execute(select(models.PeerRegistry).order_by(models.PeerRegistry.id))).scalars().all()
            summary = await fl.refresh_frame_cycle(db, peers=peers, fetch_json=fetch_json)
            await db.commit()
        async with frame.mk() as db:
            row = (await db.execute(select(models.PeerRegistry).where(
                models.PeerRegistry.name == "Partner Frame"))).scalar_one()
        return summary, row

    summary, row = await cycle()
    assert row.licence_state == fl.PARTNER and "Partner Frame" not in summary["refused"]
    async with frame.mk() as db:
        await fl.withdraw_partner(db, trust_domain=BTD, by=1, reason="ended")
        await db.commit()
    # V0685 85-B3: the treaty drains first (no dead letter, but it has not lasted PARTNER_TREATY_SETTLE_SECONDS yet)
    summary, row = await cycle()
    assert (row.licence_state, "is draining" in row.licence_reason, row.status) == ("draining", True, "ACTIVE"), \
        row.licence_reason
    assert summary["treaties"][BTD]["state"] == fl.TREATY_DRAINING
    # once it has lasted that long with no open dead letter naming the root, the cycle severs it
    monkeypatch.setenv("PARTNER_TREATY_SETTLE_SECONDS", "0")
    summary, row = await cycle()
    assert summary["treaties"][BTD]["to"] == fl.TREATY_SEVERED
    assert (row.licence_state, "is severed" in row.licence_reason) == ("revoked", True), row.licence_reason
    # INACTIVE, it is no peer any more; its type stays, so the registry keeps naming its trust domain to the TEG as a
    # partner root's frame (the binding list, in any row status)
    assert (row.status, row.deactivated_reason, row.peer_type) == ("INACTIVE", "partner_severed", fl.PARTNER)
    # this network's list stops arriving and its copy grows old: a frame whose treaty is severed still refuses
    answers[fl.FED_LIST_PATH] = None
    async with frame.mk() as db:
        await db.execute(text("UPDATE federation_licence_lists SET verified_at = now() - make_interval(secs => :s) "
                              "WHERE issuer_trust_domain = :td"), {"s": float(fl.list_max_age_seconds() + 600), "td": GTD})
        await db.commit()
    monkeypatch.setattr(fl, "_LISTS", {})
    summary, row = await cycle()
    assert (row.licence_state, "is severed" in row.licence_reason) == ("revoked", True), row.licence_reason


@pytest.mark.parametrize("treaty", [True, False])
async def test_the_served_trusted_list_withholds_a_partner_roots_frame_by_its_host_and_nothing_without_a_treaty(
        genesis, treaty):
    from agentvault_registry.routers import agent_locations as al
    if treaty:
        await _treaty(genesis)
    await _peer_row(genesis.mk, "Member", "member.example.org", "https://member.example.org:8443", peer_type="frame",
                    cached=_card("Member", "member.example.org", GTD))
    await _peer_row(genesis.mk, "Atlas", BFTD, f"https://{BFTD}:8443", peer_type="frame", cached=_card("Atlas", BFTD, BTD))
    await _peer_row(genesis.mk, "Learned", "learned.example.com", "https://learned.example.com",
                    cached=_card("Learned", "learned.example.com", "other.example.com"))
    async with genesis.mk() as db:
        for r in (await db.execute(select(models.PeerRegistry))).scalars().all():
            r.licence_state = None if r.name == "Learned" else "licensed"
        await db.commit()
    regs = [{"name": n, "url": u, "public_url": al._get_public_url(u)} for n, u in (
        ("Member", "https://member.example.org:8443"), ("Atlas", f"https://{BFTD}:8443"),
        ("Learned", "https://learned.example.com"),
        ("Atlas", "https://atlas.member.example.org"),        # another registry a walk learned under the same name
        ("Atlas", f"https://{BFTD}:9443"))]                    # the partner root's frame under another port
    async with genesis.mk() as db:
        kept = [r["url"] for r in await al._filter_locally_inactive_peers(db, regs)]
    if treaty:
        assert kept == ["https://member.example.org:8443", "https://learned.example.com", "https://atlas.member.example.org"]
    else:
        assert kept == [r["url"] for r in regs]


async def test_one_drift_cycle_reads_a_partner_rows_bundle_as_a_frames_and_never_its_url_as_an_operators(mk, monkeypatch):
    import contextlib
    import datetime as dt
    import uuid
    from agentvault_registry.background_tasks import license_drift_monitor as ldm
    from agentvault_registry.services import frame_trust_manager as ftm
    from tests._doubles import StrictEmitter
    await _peer_row(mk, "Member Frame", "member.example.org", "https://member.example.org:8443", peer_type="frame")
    await _peer_row(mk, "Partner Frame", BFTD, f"https://{BFTD}:8443", peer_type=fl.PARTNER)
    old = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=2)
    async with mk() as db:
        for r in (await db.execute(select(models.PeerRegistry))).scalars().all():
            r.registered_at = old                 # past the grace period, never synced
        db.add(models.FederationLicense(id=str(uuid.uuid4()), operator_name="member", operator_did="spiffe://member.example.org",
                                        license_key_hash="h" * 64, license_key_prefix="fl_test", status="active",
                                        issued_at=old))
        await db.commit()
    ids = {r.name: r.id for r in await _rows(SimpleNamespace(mk=mk))}

    @contextlib.asynccontextmanager
    async def _ctx():
        async with mk() as s:
            yield s

    class _Spire:                                 # the member's federation and bundle are in SPIRE, the partner's are not
        async def list_federation_relationships(self):
            return ["member.example.org"], None

        async def list_federated_trust_domains(self):
            return ["member.example.org"], None

        async def get_bundle_freshness(self, td):
            return SimpleNamespace(expires_in_seconds=30 * 86400.0, error=None, not_after=None)

    async def _no_topology():
        return []
    emitter = StrictEmitter()
    monkeypatch.setattr(ldm, "get_db_context", _ctx)
    monkeypatch.setattr(ldm, "get_event_emitter", lambda: emitter)
    monkeypatch.setattr(ldm, "_check_operator_network_topology", _no_topology)
    monkeypatch.setattr(ftm, "get_frame_trust_manager", lambda: _Spire())
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", GTD)
    await ldm.run_once()
    drifts = {}
    for kw in emitter.received:
        d = kw.get("data") or {}
        if isinstance(d, dict) and d.get("drift_type"):
            drifts.setdefault(d["drift_type"], set()).add(d.get("peer_id"))
    assert drifts.get(ldm.DRIFT_TYPE_FRAME_BUNDLE_STALE) == {ids["Partner Frame"]}, drifts
    assert not drifts.get(ldm.DRIFT_TYPE_PEER_URL_MISCONFIGURED), drifts

async def test_a_concurrent_opt_in_is_the_same_row_or_a_409_never_a_500(genesis, monkeypatch):
    from agentvault_registry.routers import federation_licence as route
    hb = fl.licence_hash(genesis.broot)
    async with genesis.mk() as db:   # the other opt-in, committed after this call read the live ones
        db.add(models.FederationPartnerOptIn(partner_trust_domain=BTD, partner_genesis_hash=hb, opted_in_by=1))
        await db.commit()
    real, reads = fl.live_opt_ins, []

    async def first_read_misses_it(db):
        reads.append(1)
        return {} if len(reads) == 1 else await real(db)
    monkeypatch.setattr(fl, "live_opt_ins", first_read_misses_it)
    async with genesis.mk() as db:
        row = await fl.opt_in_partner(db, trust_domain=BTD, genesis_hash=hb, by=1)
        await db.commit()
    assert row.partner_genesis_hash == hb and len(reads) == 2
    reads.clear()
    r = await _call(_app(genesis.mk, route), "POST", "/api/v1/admin/federation/partners/opt-in",
                    json={"trust_domain": BTD, "genesis_hash": "ef" * 32})
    assert r.status_code == 409 and "at the same moment" in r.text and "withdraw that first" in r.text, r.text
    async with genesis.mk() as db:
        live = (await db.execute(select(models.FederationPartnerOptIn))).scalars().all()
    assert [(x.partner_genesis_hash, x.withdrawn_at) for x in live] == [(hb, None)]


async def test_an_invitation_keeps_a_carried_list_only_when_a_partner_root_on_this_networks_list_signed_it(genesis,
                                                                                                         monkeypatch):
    from agentvault_registry import security
    from agentvault_registry.middleware.rate_limiter import shared_limiter
    from agentvault_registry.routers import frame_invitations as route

    class _Probe:
        async def probe_bundle_endpoint(self, url, **kw):
            return True, None
    monkeypatch.setattr(shared_limiter, "enabled", False)
    monkeypatch.setattr(route, "get_frame_trust_manager", lambda: _Probe())

    async def _nothing(*a, **kw):
        return None
    monkeypatch.setattr(route, "_emit_event", _nothing)
    monkeypatch.setattr(route, "_admin_notification_email", lambda: None)
    monkeypatch.setattr(route, "_send_themed_email_fnf", lambda *a, **kw: None)
    from agentvault_registry.background_tasks import push_notify
    monkeypatch.setattr(push_notify, "notify_audience", lambda *a, **kw: None)
    monkeypatch.setattr(push_notify, "spawn_notice", lambda *a, **kw: None)
    app = _app(genesis.mk, route)
    app.state.limiter = shared_limiter
    app.dependency_overrides[security.get_current_developer_optional] = lambda: None
    async with genesis.mk() as db:
        await fl.issue_partner(db, partner_genesis=genesis.broot, terms=genesis.terms, public_name="Genesis")
        await db.commit()

    async def invite(td, root_list):
        return await _call(app, "POST", "/api/v1/federation/frame-invitations", json={
            "trust_domain": td, "bundle_endpoint_url": f"https://{td}:8443/.well-known/spiffe/bundle",
            "federation_endpoint_url": f"https://{td}:8443", "name": td.split(".")[0], "contact_email": "ops@example.net",
            "initiator_nonce": secrets.token_hex(16), "licence_certificate": genesis.bframe,
            "licence_chain": [genesis.broot], "licence_root_list": root_list})
    b_list = _list(genesis.b, BTD, [_item(genesis.bframe)])[0]
    for td, carried in ((BFTD, b_list), ("cframe.example.com", _list(_key(), CTD, [])[0]),
                        ("dframe.example.com", _list(_key(), BTD, [_item(genesis.bframe)])[0])):
        r = await invite(td, carried)
        assert r.status_code == 201, r.text
    async with genesis.mk() as db:
        kept = {i.initiator_trust_domain: i.initiator_licence_root_list
                for i in (await db.execute(select(models.FrameInvitation))).scalars().all()}
    assert kept == {BFTD: b_list, "cframe.example.com": None, "dframe.example.com": None}


async def test_the_outbound_invitation_of_a_genesis_presents_its_own_certificate_and_list(genesis, monkeypatch):
    from agentvault_registry import database
    from agentvault_registry.routers import frame_invitations as route
    monkeypatch.setattr(database, "AsyncSessionLocal", genesis.mk)
    monkeypatch.setenv("FRAME_LOCAL_BUNDLE_ENDPOINT_URL", f"https://{GTD}:8444/")
    monkeypatch.setenv("FRAME_LOCAL_FEDERATION_ENDPOINT_URL", f"https://{GTD}:8443")
    sent = []

    class _Resp:
        status_code = 201
        text = '{"id": "inv-remote-1"}'

        def json(self):
            return {"id": "inv-remote-1"}

    class _Client:
        def __init__(self, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, **kw):
            sent.append(json)
            return _Resp()
    monkeypatch.setattr(route.peer_reader, "client", lambda site, *, cls, mode, **kw: _Client(**kw))
    r = await _call(_app(genesis.mk, route), "POST", "/api/v1/admin/federation/frame-invitations/outbound",
                    json={"target_registry_url": f"https://{BFTD}", "contact_email": "ops@example.org"})
    assert r.status_code == 201, r.text
    (body,) = sent
    assert body["licence_certificate"] == genesis.root.jws and body["licence_chain"] == []
    assert fl.verify_list(body["licence_root_list"], genesis.root.key, issuer_td=GTD)[0] is not None


async def test_the_admin_routes_sign_list_opt_in_and_withdraw(genesis, monkeypatch):
    from agentvault_registry.routers import federation_licence as route

    from agentvault_registry.services import partner_treaty as pt

    async def _cycle():
        return {"ran": True}

    async def _stop(tds, **kw):     # V0685 85-B3: this frame's TEG, asked to stop the root's frames
        return {"asked": True, "ok": True, "trust_domains": sorted(tds)}

    async def _fx_peers():
        return {"window_hours": 24, "peers": []}
    monkeypatch.setattr(route, "_cycle_now", _cycle)
    monkeypatch.setattr(pt, "stop_on_teg", _stop)
    monkeypatch.setattr(route, "_teg_fx_peers", _fx_peers)
    app = _app(genesis.mk, route)
    bad = await _call(app, "POST", "/api/v1/admin/federation/licence/partner",
                      json={"partner_genesis": genesis.broot, "terms": _terms(genesis.root.jws, genesis.broot, a_unit="XCU")})
    assert bad.status_code == 409 and "settles in ECU" in bad.text
    r = await _call(app, "POST", "/api/v1/admin/federation/licence/partner",
                    json={"partner_genesis": genesis.broot, "terms": genesis.terms})
    assert r.status_code == 200, r.text
    assert (r.json()["type"], r.json()["terms_hash"]) == (fl.PARTNER, fl.terms_hash(fl.treaty_terms(genesis.terms)))
    st = (await _call(app, "GET", "/api/v1/admin/federation/partners")).json()
    assert [(x["trust_domain"], x["state"], x["opted_in"]) for x in st["roots"]] == [(BTD, "active", None)]
    hb = fl.licence_hash(genesis.broot)
    o = await _call(app, "POST", "/api/v1/admin/federation/partners/opt-in", json={"trust_domain": BTD, "genesis_hash": hb})
    assert o.status_code == 200 and o.json()["genesis_hash"] == hb
    other = await _call(app, "POST", "/api/v1/admin/federation/partners/opt-in",
                        json={"trust_domain": BTD, "genesis_hash": "ef" * 32})
    assert other.status_code == 409 and "withdraw that first" in other.text
    st = (await _call(app, "GET", "/api/v1/admin/federation/partners")).json()
    assert st["roots"][0]["opted_in"] == hb and [x["trust_domain"] for x in st["opt_ins"]] == [BTD]
    w = await _call(app, "POST", "/api/v1/admin/federation/partners/withdraw", json={"trust_domain": BTD, "reason": "ended"})
    assert w.status_code == 200 and w.json()["cycle"] == {"ran": True} and w.json()["treaty"] == fl.TREATY_DRAINING
    again = await _call(app, "POST", "/api/v1/admin/federation/partners/withdraw", json={"trust_domain": BTD})
    assert again.status_code == 200 and (again.json()["treaty"], again.json()["drain_note"]) == (fl.TREATY_DRAINING,
                                                                                                "ended")
    rl = await _call(app, "GET", "/api/v1/federation/licence/root-list")
    assert rl.status_code == 200 and rl.json()["source"] == "genesis"
    payload, why = fl.verify_list(rl.json()["jws"], genesis.root.key, issuer_td=GTD)
    assert payload is not None, why
    assert list(fl.partner_entries(payload)) == [BTD]


# --- the registry-card fan-out ---------------------------------------------------------------------------------------------


def _card(name, td, network=None):
    c = {"identity": {"registry_name": name, "trust_domain": td,
                      "spiffe_id": f"spiffe://{td}/registry/{name.lower().replace(' ', '-')}"},
         "lifecycle": {"card_etag": "e1"}}
    if network:
        c["federation"] = {"licence": {"network": network}}
    return c


def _entry(name, td, url, network=None):
    return {"peer_name": name, "base_url": url, "trust_domain": td, "card": _card(name, td, network), "card_etag": "e1",
            "card_signature_verified": True}


def _migration_runner(name, fn):
    """run_sync's callable for one migration file's upgrade or downgrade."""
    import importlib.util
    import pathlib
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    path = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(path.stem, path)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)

    def go(sync_conn):
        with Operations.context(MigrationContext.configure(sync_conn)):
            getattr(mig, fn)()
    return go


def _no_spire_no_events(monkeypatch):
    """V0685 85-B3: a sever deletes no SPIRE federation here and emits no event; each step is recorded."""
    from agentvault_registry.routers import frame_invitations as fi
    from agentvault_registry.services import partner_treaty as pt
    calls = []

    async def revoke(manager, td):
        calls.append(("spire", td))
        ok = SimpleNamespace(ok=True, message="ok")
        return ok, ok

    async def emitted(rows, ptd, sentence, spire, now):
        calls.append(("event", ptd, sorted(r.id for r in rows)))
    monkeypatch.setattr(fi, "revoke_spire_federation", revoke)
    monkeypatch.setattr(pt, "_emit_severed", emitted)
    monkeypatch.setattr("agentvault_registry.services.frame_trust_manager.get_frame_trust_manager", lambda: object())
    return calls


async def _peer_row(mk, name, td, url, *, peer_type="discovered", cached=None):
    async with mk() as db:
        db.add(models.PeerRegistry(owner_developer_id=1, name=name, base_url=url, admin_contact_email="ops@example.org",
                                   status="ACTIVE", discovery_auth_info={}, peer_type=peer_type, trust_domain=td,
                                   cached_registry_card=cached))
        await db.commit()


async def test_the_card_fan_out_relays_no_partner_row(mk, monkeypatch):
    from agentvault_registry.routers import federation_sync as route
    from agentvault_registry.services import registry_card_builder as rcb
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", FTD)

    async def own_card(db=None, **kw):
        return _card("Frame O", FTD, GTD)
    monkeypatch.setattr(rcb, "build_registry_card", own_card)
    await _peer_row(mk, "Frame Two", "frame-two.example.org", "https://two.example.org", peer_type="frame",
                    cached=_card("Frame Two", "frame-two.example.org", GTD))
    await _peer_row(mk, "Partner Frame", BFTD, f"https://{BFTD}:8443", peer_type=fl.PARTNER,
                    cached=_card("Partner Frame", BFTD, BTD))
    async with mk() as db:
        out = await route.get_registry_cards_for_sync(db=db, spiffe_id="spiffe://frame-three.example.org/registry/x")
    assert sorted(e.peer_name for e in out) == ["Frame O", "Frame Two"]


@pytest.mark.parametrize("treaty", [True, False])
async def test_the_card_fan_out_ingests_no_card_of_a_partner_root_and_every_other_as_before(mk, monkeypatch, treaty):
    from agentvault_registry.background_tasks import federation_sync as fs
    from agentvault_registry.config import settings
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", FTD)

    async def _roots(db):
        return frozenset({BTD} if treaty else ())
    monkeypatch.setattr(fl, "partner_root_domains", _roots, raising=False)
    monkeypatch.setattr(settings, "REGISTRY_NAME", "frame-o")
    await _peer_row(mk, "Frame Two", None, "https://two.example.org", peer_type="frame")
    answer = [_entry("Frame Two", "frame-two.example.org", "https://two.example.org", GTD),
              _entry("Far Frame", "far.example.org", "https://far.example.org", GTD),
              _entry("Partner Frame", BFTD, f"https://{BFTD}:8443", BTD),
              _entry("Other Network", "frame.other.example.com", "https://frame.other.example.com", "other.example.com"),
              _entry("Old Shape", "old.example.org", "https://old.example.org")]

    class _Resp:
        status_code = 200

        def json(self):
            return answer

    class _Client:
        def __init__(self, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, **kw):
            return _Resp()
    monkeypatch.setattr(fs, "AsyncSessionLocal", mk)
    monkeypatch.setattr(fs.peer_reader, "client", lambda site, *, cls, mode, page=None, items=None, **cfg: _Client(**cfg))
    monkeypatch.setattr(fs.svid_client, "get_client_cert_config", lambda **kw: {"verify": False})
    async with mk() as db:
        parent = (await db.execute(select(models.PeerRegistry).where(models.PeerRegistry.name == "Frame Two"))).scalar_one()
    await fs.FederationSyncWorker()._pull_registry_cards_via_fanout([parent], f"spiffe://{FTD}/registry/frame-o")
    got = {r.name: r for r in await _rows(SimpleNamespace(mk=mk))}
    assert got["Far Frame"].peer_type == "discovered" and got["Far Frame"].trust_domain == "far.example.org"
    assert "Old Shape" in got                     # a card naming no network and carrying no certificate is not judged
    assert got["Other Network"].peer_type == "discovered"   # a network this one holds no treaty with: as before
    assert ("Partner Frame" in got) is (not treaty)


# --- the migration ---------------------------------------------------------------------------------------------------------


async def test_migration_0316_adds_the_tables_and_columns_the_models_name_and_runs_twice(mk, monkeypatch):
    import importlib.util
    import pathlib
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    path = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0316_federation_partner_roots.py"
    spec = importlib.util.spec_from_file_location(path.stem, path)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)
    assert (mig.revision, mig.down_revision) == ("0316_federation_partner_roots", "0315_gate_pass_once")

    def run(fn):
        def go(sync_conn):
            with Operations.context(MigrationContext.configure(sync_conn)):
                getattr(mig, fn)()
        return go
    tables = ("federation_partner_opt_ins", "federation_licence_lists")
    engine = create_async_engine(URL)
    try:
        async with engine.begin() as c:            # the schema of the image before this one
            await c.execute(text("DROP TABLE federation_partner_opt_ins, federation_licence_lists"))
            await c.execute(text("ALTER TABLE federation_licence_certs DROP COLUMN terms"))
            await c.execute(text("ALTER TABLE frame_invitations DROP COLUMN initiator_licence_root_list"))
        for _ in range(2):
            async with engine.begin() as c:
                await c.run_sync(run("upgrade"))
        async with engine.begin() as c:
            await c.run_sync(run("downgrade"))     # keeps every table and column
        async with engine.begin() as c:            # V0685 85-B3: 0318 adds the treaty's columns to the opt-in table
            await c.run_sync(_migration_runner("0318_partner_treaty_states", "upgrade"))
        async with engine.connect() as c:
            cols = {(r[0], r[1]) for r in (await c.execute(text(
                "SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = 'public' "
                "AND table_name IN ('federation_partner_opt_ins', 'federation_licence_lists', "
                "'federation_licence_certs', 'frame_invitations')"))).all()}
            idx = (await c.execute(text(
                "SELECT indexdef FROM pg_indexes WHERE indexname = 'uq_federation_partner_opt_ins_live'"))).scalar()
    finally:
        await engine.dispose()
    assert {("federation_licence_certs", "terms"), ("frame_invitations", "initiator_licence_root_list")} <= cols
    for t in tables:
        assert {c for tb, c in cols if tb == t} == set(models.Base.metadata.tables[t].columns.keys())
    assert idx and "UNIQUE" in idx and "withdrawn_at IS NULL" in idx
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", FTD)
    async with mk() as db:                         # the rows the code writes fit the migrated tables
        await fl.opt_in_partner(db, trust_domain=BTD, genesis_hash="ab" * 32, by=1)
        payload = {"kind": fl.LIST_KIND, "issuer": {"trust_domain": GTD}, "generated_at": _now(), "licences": []}
        assert await fl.store_verified_list(db, issuer_td=GTD, jws="h.p.s", payload=payload) == (True, "")
        await db.commit()


# --- a held swap into a frame of a partner root ------------------------------------------------------------------------


async def test_a_held_partner_swap_keeps_its_stamp_and_its_close_is_decided_by_the_row(mk, monkeypatch):
    """Migration 0317 adds fx_route_dead_letters.cross_root twice without harm and its downgrade keeps it; the swap's park
    write carries the stamp on that column; the close decides by the row: a held swap into a partner frame is never read
    at its destination, whatever the peer rows say by then, and a same-root one is, beside a partner row of its name."""
    import datetime as dt
    import importlib.util
    import pathlib
    import uuid
    from decimal import Decimal

    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    from agentvault_registry.routers import teg_integration as ti
    from agentvault_registry.services import fx_held_close as fhc

    path = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0317_fx_dead_letter_cross_root.py"
    spec = importlib.util.spec_from_file_location("mig0317", path)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)
    assert (mig.revision, mig.down_revision) == ("0317_fx_dead_letter_cross_root", "0316_federation_partner_roots")

    def run(fn):
        def go(sync_conn):
            with Operations.context(MigrationContext.configure(sync_conn)):
                getattr(mig, fn)()
        return go
    engine = create_async_engine(URL)
    try:
        async with engine.begin() as c:            # the schema of the image before this one
            await c.execute(text("ALTER TABLE fx_route_dead_letters DROP COLUMN cross_root"))
            # migration 0085's index, which the park write's ON CONFLICT (route_id) names (the models do not declare it)
            await c.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ux_fx_route_dead_letters_route_id "
                                 "ON fx_route_dead_letters (route_id)"))
        for _ in range(2):
            async with engine.begin() as c:
                await c.run_sync(run("upgrade"))
        async with engine.begin() as c:
            await c.run_sync(run("downgrade"))     # keeps the column
        async with engine.connect() as c:
            kind = (await c.execute(text(
                "SELECT data_type FROM information_schema.columns WHERE table_schema = 'public' "
                "AND table_name = 'fx_route_dead_letters' AND column_name = 'cross_root'"))).scalar()
    finally:
        await engine.dispose()
    assert kind == "jsonb"

    stamp = {"home_root": GTD, "host_root": BTD, "treaty": "ab" * 32, "governing_policy": "host_frame"}
    swaps = {"partner": str(uuid.uuid4()), "same_root": str(uuid.uuid4())}
    async with mk() as db:
        for which, sid in swaps.items():
            await ti._record_fx_dead_letter(
                db, route_id=sid, origin_did=f"did:theprotocol:{FTD}:sender", amount=Decimal("4"), currency="ECU",
                parked_at_did="@fx_reserve", phase="swap_unknown", receiver_did=f"did:theprotocol:{BFTD}:receiver",
                note="the credit's outcome is not known", swap_stage="credit", dest_teg_id="teg-layer-pframe",
                dest_registry_id="registry-pframe", cross_root=(stamp if which == "partner" else None))
        db.add(models.PeerRegistry(owner_developer_id=1, name="pframe", base_url=f"https://{BFTD}",
                                   admin_contact_email="ops@example.org", status="ACTIVE", discovery_auth_info={},
                                   peer_type="partner", trust_domain=BFTD, cached_registry_card={}))
        await db.commit()
        rows = {r.route_id: r for r in (await db.execute(select(models.FxRouteDeadLetter))).scalars().all()}
    assert rows[swaps["partner"]].cross_root == stamp and rows[swaps["same_root"]].cross_root is None

    asked = []

    async def _base(teg_id, registry_id):
        asked.append(("dest", teg_id))
        return "https://dest-teg.example.org:8443"

    async def _teg(base, key):
        asked.append(("teg", base))
        return {"answer": "not_run", "executions": []}

    async def _store(key, around):
        return {"answer": "not_recorded", "events": []}
    monkeypatch.setenv("TEG_API_BASE_URL", "http://local-teg:8080")
    monkeypatch.setattr(ti, "_resolve_dest_teg_mtls_base", _base)
    monkeypatch.setattr(fhc, "read_teg_leg", _teg)
    monkeypatch.setattr(fhc, "read_store_leg", _store)

    # a same-root swap whose destination shares its name with a partner row: read at its destination, and closed
    async with mk() as db:
        got = await fhc.close_held(db, rows[swaps["same_root"]].id, actor="developer:1", reason="closing a held swap")
    assert got["outcome"] == "nothing_owed", got
    assert ("dest", "teg-layer-pframe") in asked and ("teg", "https://dest-teg.example.org:8443") in asked

    # the partner swap, after its row took another frame's name: the stamp decides, nothing is read at the destination
    asked.clear()
    async with mk() as db:
        await db.execute(text("UPDATE peer_registries SET name = 'elsewhere' WHERE trust_domain = :td"), {"td": BFTD})
        await db.commit()
    async with mk() as db:
        with pytest.raises(fhc.CloseRefused) as e:
            await fhc.close_held(db, rows[swaps["partner"]].id, actor="developer:1", reason="closing a held swap")
    assert e.value.code == "unknown" and e.value.status == 503 and "partner root" in e.value.sentence, e.value.sentence
    assert asked and all(a == ("teg", "http://local-teg:8080") for a in asked), asked
    # and after its row is deleted: the same
    asked.clear()
    async with mk() as db:
        await db.execute(text("DELETE FROM peer_registries WHERE trust_domain = :td"), {"td": BFTD})
        await db.commit()
    async with mk() as db:
        with pytest.raises(fhc.CloseRefused) as e:
            await fhc.close_held(db, rows[swaps["partner"]].id, actor="developer:1", reason="closing a held swap")
    assert e.value.code == "unknown" and e.value.status == 503 and "partner root" in e.value.sentence, e.value.sentence
    assert asked and all(a == ("teg", "http://local-teg:8080") for a in asked), asked
    async with mk() as db:
        left = (await db.execute(select(models.FxRouteDeadLetter).where(
            models.FxRouteDeadLetter.route_id == swaps["partner"]))).scalar_one()
    assert left.status == "pending" and left.closed_at is None and left.cross_root == stamp
    assert dt.datetime.now(dt.timezone.utc) > left.created_at
