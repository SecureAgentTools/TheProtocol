"""V0677 77-XP (order gwo_f5cffb10ec1f3bb98d251a00) on a REAL PostgreSQL: a frame licence's identity, minted from a real
licence row, resolves to its frame's peer row by trust domain in either spelling, and the contract mirror's bootstrap pull
answers it its own contracts and no others.

test_licence_peer_identity_v0677.py runs the same statements on SQLite. This file runs them on the schema the models build
(the real column types and collations), and counts xframe_peer_unresolved_total, the series XFramePeerUnresolved sums,
around every call. Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
Red before: the minted identity was the nested spelling and resolved to no peer (counted unmatched). The review's fixes
are pinned here too: a licence row beside the frame's whose DID is one byte off, and an operator-typed row holding the
frame's DID, bind as nobody through the real licence path and the bootstrap pull.
"""
from __future__ import annotations

import contextlib
import hashlib
import os

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402

TD = "sandbox-r.theprotocol.cloud"
NESTED = f"spiffe://theprotocol.cloud/service/registry-spiffe://{TD}"
NEW = f"spiffe://theprotocol.cloud/service/frame-registry/{TD}"
KEY = "tp_fed_77xp_test_key"
NEAR_KEY = "tp_fed_77xp_near_key"


def _peer(name, td, *, kind="frame", status="ACTIVE", url):
    return models.PeerRegistry(owner_developer_id=1, name=name, base_url=url, admin_contact_email="admin@example.org",
                               discovery_auth_info={}, status=status, peer_type=kind, trust_domain=td)


@pytest.fixture
async def mk():
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as s:
        s.add(models.Developer(id=1, name="d1", email="d1@example.org", hashed_password="x", handle="d1", is_verified=True))
        await s.flush()
        s.add_all([
            _peer("Sandbox Regulator", TD, url=f"https://{TD}"),
            _peer("SANDBOX REGULATOR", TD, status="INACTIVE", url=f"https://{TD}:8443"),     # a deactivated ghost
            _peer("Sandbox Beta", "sandbox-b.theprotocol.cloud", url="https://sandbox-b.theprotocol.cloud"),
            _peer("sbxr-op", TD, kind="cloud_operator", url="https://sbxr-op.example"),       # the frame's operator
        ])
        s.add(models.FederationLicense(id="lic-77xp", operator_name="Sandbox Regulator", operator_did=f"spiffe://{TD}",
                                       licensee_type="frame", license_key_hash=hashlib.sha256(KEY.encode()).hexdigest(),
                                       license_key_prefix=KEY[:12], status="active"))
        s.add_all([
            models.Contract(id="ctr_r", client_did="did:a:client", provider_did="did:r:provider", title="mirror me",
                            currency="SBXA", total_amount=5, status="agreed", counterparty_home_registry="Sandbox Regulator"),
            models.Contract(id="ctr_b", client_did="did:a:client", provider_did="did:b:provider", title="not yours",
                            currency="SBXA", total_amount=7, status="agreed", counterparty_home_registry="Sandbox Beta"),
        ])
        await s.commit()
    try:
        yield maker
    finally:
        await engine.dispose()


@contextlib.contextmanager
def _lane(ident):
    """A request the licence lane authenticated (get_federation_identity's Mode 3 sets this to the minted identity)."""
    from agentvault_registry.core import federation_auth as fa
    token = fa._LICENSE_IDENTITY.set(ident)
    try:
        yield
    finally:
        fa._LICENSE_IDENTITY.reset(token)


@pytest.fixture
def unresolved(monkeypatch):
    from agentvault_registry.services import contract_xframe as xf
    seen = []

    class _Counter:
        def labels(self, **kw):
            seen.append(kw.get("reason"))
            return self

        def inc(self):
            pass

    monkeypatch.setattr(xf, "XFRAME_PEER_UNRESOLVED", _Counter())
    return seen


async def _mint(monkeypatch, maker, key=KEY):
    """The licence path itself, on this database: the key's hash finds the row and the network licence check runs (off).
    The trust refresh reads the process's own database, so it is held to the set it has."""
    from agentvault_registry import database
    from agentvault_registry.core import federation_auth, mtls_auth

    async def _no_refresh(**_kw):
        return frozenset()

    monkeypatch.setattr(mtls_auth, "refresh_peer_trust_domains", _no_refresh)
    monkeypatch.setattr(database, "AsyncSessionLocal", maker)
    monkeypatch.delenv("FEDERATION_LICENCE_MODE", raising=False)
    return await federation_auth._verify_license_key(key, None)


def _mirror(monkeypatch):
    from agentvault_registry.services import contract_xframe as xf

    async def _envelope(_db, row, seq, *, agreed=False):
        return {"cid": row["id"], "seq": seq, "digest": "digest-of-" + row["id"], "payload": {}}

    monkeypatch.setattr(xf, "enabled", lambda: True)
    monkeypatch.setattr(xf, "signed_envelope_for", _envelope)


async def test_a_real_frame_licence_mints_an_identity_that_resolves_to_its_frame(mk, monkeypatch, unresolved):
    from agentvault_registry.services import contract_xframe as xf
    ident = await _mint(monkeypatch, mk)
    assert ident == NEW and ident.count("://") == 1, ident
    async with mk() as s:
        assert await xf.resolve_peer_name(s, ident, licence_ok=True) == "Sandbox Regulator"
        assert await xf.resolve_peer_name(s, NESTED, licence_ok=True) == "Sandbox Regulator"     # an identity still in flight
        seen = (await s.execute(text("SELECT event_count FROM federation_licenses WHERE id = 'lic-77xp'"))).scalar()
    assert unresolved == [], unresolved
    assert seen == 1   # the licence path still counts its use


async def test_the_bootstrap_pull_answers_the_licence_peer_its_own_contracts_only(mk, monkeypatch, unresolved):
    from agentvault_registry.routers import contract_federation as cf
    _mirror(monkeypatch)
    ident = await _mint(monkeypatch, mk)
    async with mk() as s:
        with _lane(ident):
            out = await cf.contracts_for_peer(since_seq=0, limit=50, peer_spiffe=ident, db=s)
    assert out["caller"] == "Sandbox Regulator", out
    assert [e["cid"] for e in out["contracts"]] == ["ctr_r"], out
    assert unresolved == [], unresolved


async def test_a_second_active_frame_row_is_told_apart_by_the_licence_name_or_refused(mk, unresolved):
    from agentvault_registry.services import contract_xframe as xf
    async with mk() as s:
        s.add(_peer("SBXR", TD, kind="direct_peer", url="https://sbxr.example"))
        await s.commit()
        assert await xf.resolve_peer_name(s, NEW, licence_ok=True) == "Sandbox Regulator"
        assert unresolved == []
        await s.execute(text("UPDATE federation_licenses SET status = 'revoked' WHERE id = 'lic-77xp'"))
        await s.commit()
        assert await xf.resolve_peer_name(s, NEW, licence_ok=True) is None
    assert unresolved == ["ambiguous_trust_domain"], unresolved


async def test_a_licence_row_one_byte_off_the_frames_did_binds_as_nobody(mk, monkeypatch, unresolved):
    """The review's P2 on Postgres: a second licence row whose DID is the frame's plus a trailing slash (operator_did is
    unique byte for byte, so the row exists beside the frame's). Its identity, cut by the routes' rstrip("/"), spells
    the frame's nested identity; the request's licence lane refuses it, so the pull answers nobody."""
    from agentvault_registry.routers import contract_federation as cf
    from agentvault_registry.routers import guild
    _mirror(monkeypatch)
    async with mk() as s:
        s.add(models.FederationLicense(id="lic-77xp-near", operator_name="Mallory", operator_did=f"spiffe://{TD}/",
                                       licensee_type="operator", status="active",
                                       license_key_hash=hashlib.sha256(NEAR_KEY.encode()).hexdigest(),
                                       license_key_prefix=NEAR_KEY[:12]))
        await s.commit()
    ident = await _mint(monkeypatch, mk, key=NEAR_KEY)
    assert ident == f"spiffe://theprotocol.cloud/service/registry-spiffe://{TD}/", ident
    async with mk() as s:
        with _lane(ident):
            assert await guild._caller_peer_name(s, ident) is None
            out = await cf.contracts_for_peer(since_seq=0, limit=50, peer_spiffe=ident, db=s)
    assert out == {"caller": None, "contracts": [], "count": 0}, out


async def test_an_operator_typed_licence_holding_the_frames_did_binds_as_nobody(mk, monkeypatch, unresolved):
    """The review's P3 on Postgres: the one licence row of the frame's DID is operator-typed (the generate route's
    default type). It wears what an operator licence always wore, the nested spelling, and binds as nobody: in its own
    request (the lane) and as a stored value (the licence row says operator)."""
    from agentvault_registry.routers import contract_federation as cf
    from agentvault_registry.services import contract_xframe as xf
    _mirror(monkeypatch)
    async with mk() as s:
        await s.execute(text("UPDATE federation_licenses SET licensee_type = 'operator' WHERE id = 'lic-77xp'"))
        await s.commit()
    ident = await _mint(monkeypatch, mk)
    assert ident == NESTED, ident
    async with mk() as s:
        with _lane(ident):
            out = await cf.contracts_for_peer(since_seq=0, limit=50, peer_spiffe=ident, db=s)
        assert await xf.resolve_peer_name(s, NESTED, licence_ok=True) is None
        assert await xf.resolve_peer_name(s, NEW, licence_ok=True) is None
    assert out == {"caller": None, "contracts": [], "count": 0}, out


async def test_a_name_never_binds_a_row_outside_the_licences_trust_domain(mk, unresolved):
    """The first review's finding 2 (never-do 3, its no-fallback half): the frame's own row is gone (deactivated, renamed), and an ACTIVE
    row in ANOTHER trust domain carries exactly the licence's name. The licence binds as nobody, counted once as unmatched: its name
    tells apart rows its trust domain already names, and never adds one."""
    from agentvault_registry.services import contract_xframe as xf
    async with mk() as s:
        await s.execute(text("UPDATE peer_registries SET status = 'INACTIVE', name = 'Old Regulator' WHERE name = 'Sandbox Regulator'"))
        s.add(_peer("Sandbox Regulator", "sandbox-x.theprotocol.cloud", url="https://sandbox-x.theprotocol.cloud"))
        await s.commit()
        assert await xf.resolve_peer_name(s, NEW, licence_ok=True) is None
    assert unresolved == ["unmatched"], unresolved


async def test_the_tie_break_reads_the_name_of_the_callers_own_licence_row_only(mk, unresolved):
    """The reviews' tie-break finding: two ACTIVE frame rows in the trust domain ("Sandbox Regulator", "SBXR"), and two frame-typed
    licence rows whose DIDs differ only in case (operator_did is unique byte for byte): the caller's own, spiffe://<td>, names "SBXR";
    the other, spiffe://<TD upper case>, names "Sandbox Regulator". The caller binds as "SBXR", the row its own licence names. The
    caller's row is written LAST, so a lookup that took any licence of the trust domain in any case (the reviewer's mutation) would
    read the other row first and bind as "Sandbox Regulator"."""
    from agentvault_registry.services import contract_xframe as xf
    async with mk() as s:
        s.add(_peer("SBXR", TD, kind="direct_peer", url="https://sbxr.example"))
        s.add(models.FederationLicense(id="lic-77xp-upper", operator_name="Sandbox Regulator", operator_did=f"spiffe://{TD.upper()}",
                                       licensee_type="frame", status="active",
                                       license_key_hash=hashlib.sha256(b"tp_fed_77xp_upper").hexdigest(),
                                       license_key_prefix="tp_fed_77xp_"))
        await s.commit()
        await s.execute(text("UPDATE federation_licenses SET operator_name = 'SBXR' WHERE id = 'lic-77xp'"))   # the caller's row, last
        await s.commit()
        assert await xf.resolve_peer_name(s, NEW, licence_ok=True) == "SBXR"
    assert unresolved == [], unresolved


async def test_contract_command_refuses_a_frame_licence_and_takes_its_frames_svid(mk, monkeypatch, unresolved):
    """The reviews' contract-command finding, under session-lead's ruling: the escrow-relaying route is a caller check, so a frame
    licence relaying the provider's action is refused (403, nothing recorded), as on V0676. The frame's own SVID passes the same
    check and, in shadow, is recorded and not applied."""
    from fastapi import HTTPException
    from agentvault_registry.routers import contract_federation as cf
    from agentvault_registry.services import contract_xframe as xf
    _mirror(monkeypatch)
    monkeypatch.setattr(xf, "mode", lambda: "shadow")
    ident = await _mint(monkeypatch, mk)
    body = cf.ContractCommand(cid="ctr_r", action="milestone.submit", actor_did="did:r:provider", seq=1)
    async with mk() as s:
        with _lane(ident):
            with pytest.raises(HTTPException) as e:
                await cf.contract_command(body, peer_spiffe=ident, db=s)
    assert e.value.status_code == 403 and "provider's own registry" in str(e.value.detail), e.value.detail
    async with mk() as s:
        assert (await s.execute(text("SELECT count(*) FROM contract_events WHERE contract_id = 'ctr_r'"))).scalar() == 0
        out = await cf.contract_command(body, peer_spiffe="spiffe://sandbox-r.theprotocol.cloud/service/registry", db=s)
    assert out["applied"] is False and out["reason"] == "shadow_mode", out
    assert unresolved == [], unresolved


async def test_an_address_is_looked_up_as_an_address_whatever_a_peer_calls_itself(mk, monkeypatch, unresolved):
    """V0689 89-CX: peer C's card says its registry name is another registry's address. A contract homed at that address stays
    that registry's, and C's pull gets nothing of it."""
    from agentvault_registry.routers import contract_federation as cf
    from agentvault_registry.services import contract_xframe as xf
    _mirror(monkeypatch)
    home = "https://op-b.example"
    op_b, peer_c = "spiffe://b.example/service/registry-op-b", "spiffe://c.example/service/registry-peer-c"
    async with mk() as s:
        b = _peer("op-b", "b.example", kind="cloud_operator", url=home)
        c = _peer("peer-c", "c.example", kind="cloud_operator", url="https://peer-c.example")
        b.spiffe_id, c.spiffe_id = op_b, peer_c
        c.cached_registry_card = {"identity": {"registry_name": home, "trust_domain": "c.example"}}
        s.add_all([b, c])
        s.add(models.Contract(id="ctr_addr", client_did="did:a:client", provider_did="did:b:provider", title="op-b's",
                              currency="SBXA", total_amount=3, status="agreed", counterparty_home_registry=home))
        await s.commit()
        assert await xf.resolve_peer_name(s, home, licence_ok=True) == "op-b"
        theirs = await cf.contracts_for_peer(since_seq=0, limit=50, peer_spiffe=peer_c, db=s)
        own = await cf.contracts_for_peer(since_seq=0, limit=50, peer_spiffe=op_b, db=s)
    assert theirs["caller"] == "peer-c" and theirs["contracts"] == [], theirs
    assert own["caller"] == "op-b" and [e["cid"] for e in own["contracts"]] == ["ctr_addr"], own
