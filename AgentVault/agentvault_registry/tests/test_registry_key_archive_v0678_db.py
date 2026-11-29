"""V0678 78-JA (Guild gwo_a0ddc184e7eacd6d5624fd64) on a REAL Postgres: a retired signing key stays available to verify
what it signed, at /.well-known/registry-jwks-archive.json, and only what it signed inside its window.

Through the keystore's own rotation, the real routes (the JWKS, the archive, the admin revoke) and the host's real ballot
receipt (receive_ballot, the network replaced by recorders as test_federation_ballot_db.py does: the caller's JWKS and
archive are what this registry's own routes serve for the caller's key rows). Then the migration's backfill on rows in the
state every registry is in today. Skipped unless MEMBERSHIP_TEST_DB names a throwaway database it may WIPE.
RED before: no archive route, no retired_at or revoked state, a rotation keeps the private half, and a ballot whose key left
the JWKS is refused for good.
"""
from __future__ import annotations

import base64
import datetime as dt
import importlib.util
import json
import os
import pathlib

import pytest

DB = os.environ.get("MEMBERSHIP_TEST_DB")
if not DB:
    pytest.skip("needs a REAL Postgres it may wipe: set MEMBERSHIP_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

import httpx  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models, security  # noqa: E402
from agentvault_registry.database import get_db  # noqa: E402
from agentvault_registry.services import federation_ballot as fb  # noqa: E402
from agentvault_registry.services import registry_card_keystore as ks  # noqa: E402
from agentvault_registry.services.registry_card_signer_impl import _canonical_bytes  # noqa: E402

UTC = dt.timezone.utc
PID = "5f1c0b9e-0000-4000-8000-0000000000d2"
BETA = "spiffe://b.test/registry/Beta"


def _b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


@pytest.fixture(autouse=True)
def _knobs(monkeypatch):
    from agentvault_registry.core import network_profile as np_
    for k in ("FEDERATION_BALLOT_MODE", "FEDERATION_BALLOT_TRACK_RECORD", "GOVERNANCE_WEIGHT_MODE", "NETWORK_PROFILE",
              "REGISTRY_SIGNING_KEY_REQUIRE_ENCRYPTION"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", "a.test")
    monkeypatch.setenv("PUBLIC_URL", "https://alpha.example")
    np_.reset_cache()
    yield
    np_.reset_cache()


@pytest.fixture
async def w():
    from agentvault_registry.routers import admin_registry_card, registry_card
    engine = create_async_engine(DB)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
        from agentvault_registry.security_oauth import audit_logger as al
        values = ", ".join(f"'{e.value}'" for e in al.SecurityEventType)
        await conn.execute(text(f"CREATE TYPE security_event_type AS ENUM ({values})"))
        await conn.run_sync(al.Base.metadata.create_all)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    async with mk() as s:
        s.add(models.Developer(id=1, name="admin", email="admin@test.local", hashed_password="x", is_verified=True, is_admin=True))
        await s.commit()
    app = FastAPI()
    app.include_router(registry_card.router)
    app.include_router(admin_registry_card.router, prefix="/api/v1")

    async def db():
        async with mk() as s:
            yield s
    app.dependency_overrides[get_db] = db
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://registry.test")

    class W:
        pass
    x = W()
    x.mk, x.c = mk, client
    yield x
    await client.aclose()
    await engine.dispose()


async def _rows(w, spiffe=BETA):
    async with w.mk() as s:
        return list((await s.execute(select(models.RegistrySigningKey).where(models.RegistrySigningKey.registry_spiffe_id == spiffe)
                                     .order_by(models.RegistrySigningKey.rotation_seq).execution_options(populate_existing=True))).scalars())


async def _mint(w):
    async with w.mk() as s:
        row = await ks.get_or_mint_signing_key(s, BETA)
        return row, ks.load_private_key(row)


async def _rotate(w):
    async with w.mk() as s:
        new = await ks.rotate_signing_key(s, BETA, grace_days=7)
        await s.commit()
        return new


async def _past_grace(w, seq):
    async with w.mk() as s:
        await s.execute(text("UPDATE registry_signing_keys SET expires_at = now() - interval '1 minute' "
                             "WHERE registry_spiffe_id = :s AND rotation_seq = :n"), {"s": BETA, "n": seq})
        await s.commit()


async def _served(w):
    jw = await w.c.get("/.well-known/registry-jwks.json")
    ar = await w.c.get("/.well-known/registry-jwks-archive.json")
    assert jw.status_code == 200 and ar.status_code == 200, (jw.text, ar.text)
    return jw.json(), ar.json(), ar.text


def _kids(doc):
    return [k["kid"] for k in doc["keys"]]


async def test_a_rotation_retires_the_key_with_its_window_and_without_its_private_half(w):
    first, _priv = await _mint(w)
    second = await _rotate(w)
    one, two = await _rows(w)
    assert one.retired_at is not None and one.retired_at == two.created_at, "the two windows meet at the rotation"
    assert one.private_pem_encrypted is None and two.private_pem_encrypted, "the retired key's private half is gone"
    with pytest.raises(ks.RetiredKeyError):
        ks.load_private_key(one)
    assert ks.load_private_key(two) is not None and second.rotation_seq == 2
    jwks, archive, raw = await _served(w)
    assert _kids(jwks) == [f"{BETA}#2", f"{BETA}#1"], "the JWKS keeps its meaning: the key that signs and the one in its grace"
    assert _kids(archive) == [f"{BETA}#1"]
    entry = archive["keys"][0]
    assert entry["state"] == "retired" and entry["window"]["from"] == one.created_at.isoformat() \
        and entry["window"]["until"] == one.retired_at.isoformat()
    assert "private" not in raw and "plain:" not in raw and "aesgcm:" not in raw
    await _past_grace(w, 1)
    jwks, archive, _ = await _served(w)
    assert _kids(jwks) == [f"{BETA}#2"] and _kids(archive) == [f"{BETA}#1"], "past its grace: archived only"
    async with w.mk() as s:          # another keystore's retired row (OAuth's rotate_key dates no retirement): not a card key
        s.add(models.RegistrySigningKey(registry_spiffe_id="oauth-federation:https://b.test", rotation_seq=1, public_jwk={"kty": "RSA"},
                                        private_pem_encrypted="plain:x", algorithm="RS256",
                                        expires_at=dt.datetime.now(UTC) + dt.timedelta(days=7)))
        await s.commit()
    _j, archive, _ = await _served(w)
    assert _kids(archive) == [f"{BETA}#1"], "the archive lists card keys only, never another keystore's undated row"


async def _peers(w):
    async with w.mk() as s:
        s.add(models.PeerRegistry(owner_developer_id=1, name="Beta", base_url="https://beta.example:8443",
                                  admin_contact_email="ops@test.local", status="ACTIVE", discovery_auth_info={},
                                  peer_type="frame", trust_domain="b.test", licence_state="licensed",
                                  cached_registry_card={"identity": {"public_url": "https://beta.example", "trust_domain": "b.test"}}))
        await s.commit()


def _ballot(key, kid, cast_at):
    b = fb.build_ballot(proposal_id=PID, host={"trust_domain": "a.test", "name": "Alpha"},
                        voter={"trust_domain": "b.test", "name": "Beta"}, choice="for", basis={"mode": "operator"},
                        cast_at=cast_at)
    return {"ballot": b, "alg": "EdDSA", "kid": kid, "signature": _b64u(key.sign(_canonical_bytes(b)))}


async def test_a_stored_ballot_re_verifies_from_the_archive_inside_its_window_and_never_after_it_or_once_revoked(w, monkeypatch):
    """The ballot received while key #1 signed is stored; after the rotation and the grace its key has left the JWKS, and only the
    archive re-verifies it. A ballot signed with the copied key after its retirement is refused at its receipt AND at any
    re-verification; once the key is revoked through the admin route, even the stored ballot re-verifies no more."""
    from agentvault_registry.config import settings
    monkeypatch.setattr(settings, "REGISTRY_NAME", "Alpha")
    await _peers(w)
    _first, old_key = await _mint(w)                       # the copy of key #1 a thief would keep
    before = _ballot(old_key, f"{BETA}#1", dt.datetime.now(UTC))   # signed inside key #1's window

    async def jwks_of(row):
        assert row.name == "Beta", "the key set comes from the CALLER's own row"
        return (await w.c.get("/.well-known/registry-jwks.json")).json()

    async def proposal(pid):
        return {"id": pid, "ballot_mode": True, "status": "VOTING",
                "end_timestamp": (dt.datetime.now(UTC) + dt.timedelta(days=1)).isoformat()}
    recorded = []

    async def record(pid, env, voter):
        recorded.append(env)
        return {"registry_id": voter["id"]}

    async def tracks(force=False):
        return {"beta.example": {"score": 90.0, "provisional": False}}
    monkeypatch.setattr(fb, "fetch_peer_jwks", jwks_of)
    monkeypatch.setattr(fb, "host_proposal", proposal)
    monkeypatch.setattr(fb, "record_ballot", record)
    monkeypatch.setattr(fb, "track_records_by_host", tracks)
    caller = "spiffe://b.test/service/beta-registry"
    async with w.mk() as s:
        assert (await fb.receive_ballot(s, caller, before))["recorded"], "received while its key signs: the JWKS verifies it"
    await _rotate(w)
    await _past_grace(w, 1)                                 # key #1 has left the JWKS
    later = _ballot(old_key, f"{BETA}#1", dt.datetime.now(UTC))    # signed with key #1 AFTER its retirement
    async with w.mk() as s:
        new_key = ks.load_private_key((await ks.get_or_mint_signing_key(s, BETA)))
    current = _ballot(new_key, f"{BETA}#2", dt.datetime.now(UTC))
    async with w.mk() as s:
        assert (await fb.receive_ballot(s, caller, current))["recorded"], "the key that signs now: as before"
        with pytest.raises(fb.BallotRefusal) as e:
            await fb.receive_ballot(s, caller, later)
    assert e.value.error == "bad_signature" and len(recorded) == 2
    stored = recorded[0]
    jwks, archive, _raw = await _served(w)
    assert fb.verify_envelope(stored, jwks, caller_td="b.test") == (False, fb.NO_KID), "its key has left the JWKS"
    assert fb.verify_envelope(stored, jwks, caller_td="b.test", archive=archive) == (True, "verified"), "the archive re-verifies it"
    ok, why = fb.verify_envelope(later, jwks, caller_td="b.test", archive=archive)
    assert not ok and "outside its key's window" in why, why
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", "b.test")      # the revoke is Beta's own act, on its own key
    monkeypatch.setattr(settings, "REGISTRY_NAME", "Beta")
    rv = await w.c.post("/api/v1/admin/registry-signing-key/revoke", headers={"Authorization": "Bearer " + security.create_access_token(data={"sub": "1"})},
                        json={"rotation_seq": 1, "reason": "the key was copied off the box"})
    assert rv.status_code == 200 and rv.json()["state"] == "revoked", rv.text
    jwks, archive, _raw = await _served(w)
    assert fb.verify_envelope(stored, jwks, caller_td="b.test", archive=archive) == \
        (False, "the ballot's key is revoked: it verifies nothing")


async def test_a_ballot_arriving_now_verifies_against_the_jwks_only_and_a_stored_one_re_verifies_through_the_archive(w, monkeypatch):
    """session-code's review (seq 2911): a ballot ARRIVING now is checked against the keys that sign now and the grace, never the
    archive, or a leaked retired key could cast a backdated ballot today (receipt refuses a future cast_at, not a past one). The archive
    serves the re-verification of a ballot already received and stored."""
    from agentvault_registry.config import settings
    monkeypatch.setattr(settings, "REGISTRY_NAME", "Alpha")
    await _peers(w)
    _first, old_key = await _mint(w)
    stored = _ballot(old_key, f"{BETA}#1", dt.datetime.now(UTC))     # received while key #1 signs
    async def jwks_of(row):
        return (await w.c.get("/.well-known/registry-jwks.json")).json()

    async def proposal(pid):
        return {"id": pid, "ballot_mode": True, "status": "VOTING",
                "end_timestamp": (dt.datetime.now(UTC) + dt.timedelta(days=1)).isoformat()}
    recorded = []

    async def record(pid, env, voter):
        recorded.append(env)
        return {"registry_id": voter["id"]}

    async def tracks(force=False):
        return {"beta.example": {"score": 90.0, "provisional": False}}
    async def archive_of(row):                                          # the caller's real archive, were anything to ask it
        return (await w.c.get("/.well-known/registry-jwks-archive.json")).json()
    monkeypatch.setattr(fb, "fetch_peer_jwks", jwks_of)
    if hasattr(fb, "fetch_peer_archive"):
        monkeypatch.setattr(fb, "fetch_peer_archive", archive_of)
    monkeypatch.setattr(fb, "host_proposal", proposal)
    monkeypatch.setattr(fb, "record_ballot", record)
    monkeypatch.setattr(fb, "track_records_by_host", tracks)
    caller = "spiffe://b.test/service/beta-registry"
    async with w.mk() as s:
        assert (await fb.receive_ballot(s, caller, stored))["recorded"]
    window_time = dt.datetime.now(UTC)                                 # an instant inside key #1's window
    await _rotate(w)
    await _past_grace(w, 1)
    backdated = _ballot(old_key, f"{BETA}#1", window_time)             # signed NOW with the copy, dated inside the window
    async with w.mk() as s:
        with pytest.raises(fb.BallotRefusal) as e:
            await fb.receive_ballot(s, caller, backdated)
    assert e.value.error == "bad_signature" and fb.NO_KID in str(getattr(e.value, "detail", e.value)), \
        "a ballot arriving now never verifies through the archive"
    assert len(recorded) == 1, "the backdated ballot was not written"
    jwks, archive, _raw = await _served(w)
    assert fb.verify_envelope(recorded[0], jwks, caller_td="b.test") == (False, fb.NO_KID)
    assert fb.verify_envelope(recorded[0], jwks, caller_td="b.test", archive=archive) == (True, "verified"), \
        "the ballot already received re-verifies through the archive"


async def test_the_revoke_route_refuses_the_current_key_and_takes_a_retired_one_out_of_the_jwks_at_once(w, monkeypatch):
    from agentvault_registry.config import settings
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", "b.test")
    monkeypatch.setattr(settings, "REGISTRY_NAME", "Beta")
    await _mint(w)
    await _rotate(w)                                       # key #1 is retired but still inside its grace
    jwks, _a, _r = await _served(w)
    assert f"{BETA}#1" in _kids(jwks)
    hdr = {"Authorization": "Bearer " + security.create_access_token(data={"sub": "1"})}
    url = "/api/v1/admin/registry-signing-key/revoke"
    cur = await w.c.post(url, headers=hdr, json={"rotation_seq": 2, "reason": "testing the current key"})
    assert cur.status_code == 409 and "rotate it first" in cur.text, cur.text
    nope = await w.c.post(url, headers=hdr, json={"rotation_seq": 9, "reason": "no such key"})
    assert nope.status_code == 404
    ok = await w.c.post(url, headers=hdr, json={"rotation_seq": 1, "reason": "compromised"})
    assert ok.status_code == 200 and ok.json()["already"] is False and ok.json()["kid"] == f"{BETA}#1", ok.text
    again = await w.c.post(url, headers=hdr, json={"rotation_seq": 1, "reason": "compromised"})
    assert again.status_code == 200 and again.json()["already"] is True
    jwks, archive, raw = await _served(w)
    assert _kids(jwks) == [f"{BETA}#2"], "a revoked key leaves the JWKS at once, inside its grace or not"
    assert archive["keys"][0]["state"] == "revoked" and archive["keys"][0]["revoked_reason"] == "compromised"
    one = (await _rows(w))[0]
    assert one.private_pem_encrypted is None and one.revoked_at is not None
    async with w.mk() as s:
        audit = (await s.execute(text("SELECT count(*) FROM security_audit_logs WHERE action LIKE '%registry_signing_key.revoke'"))).scalar_one()
    assert audit == 1, "one audit row, for the revoke that changed something"
    member = await w.c.post(url, json={"rotation_seq": 1, "reason": "anyone"})
    assert member.status_code in (401, 403)


def _migration():
    path = pathlib.Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0297_registry_key_archive.py"
    spec = importlib.util.spec_from_file_location("mig_0297", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


async def test_the_migrations_backfill_dates_every_retired_key_and_removes_its_private_half_only_for_card_keys(w):
    mig = _migration()
    assert mig.revision == "0297_registry_key_archive" and len(mig.revision) <= 32
    t = dt.datetime(2026, 11, 1, tzinfo=UTC)
    async with w.mk() as s:
        def key(spiffe, seq, created, expires):
            return models.RegistrySigningKey(registry_spiffe_id=spiffe, rotation_seq=seq, public_jwk={"x": "y"},
                                             private_pem_encrypted="plain:kept-until-the-migration", algorithm="EdDSA",
                                             created_at=created, expires_at=expires)
        s.add_all([key(BETA, 1, t, t + dt.timedelta(days=8)), key(BETA, 2, t + dt.timedelta(days=1), t + dt.timedelta(days=12)),
                   key(BETA, 3, t + dt.timedelta(days=5), None),
                   key("spiffe://b.test/registry/OldName", 4, t, t + dt.timedelta(days=9)),     # no next key: the grace's start
                   key("oauth-federation:https://b.test", 2, t, t + dt.timedelta(days=7))])     # another keystore's row
        await s.commit()
        await s.execute(text(mig.BACKFILL_RETIRED_AT))
        await s.execute(text(mig.REMOVE_RETIRED_PRIVATE_HALVES))
        await s.commit()
        got = {(r.registry_spiffe_id, r.rotation_seq): r for r in (await s.execute(select(models.RegistrySigningKey)
                                                                                   .execution_options(populate_existing=True))).scalars()}
    assert got[(BETA, 1)].retired_at == t + dt.timedelta(days=1), "retired when the next key was minted"
    assert got[(BETA, 2)].retired_at == t + dt.timedelta(days=5)
    assert got[(BETA, 3)].retired_at is None and got[(BETA, 3)].private_pem_encrypted, "the key that signs keeps its private half"
    assert got[("spiffe://b.test/registry/OldName", 4)].retired_at == t + dt.timedelta(days=2), "no next key: expires_at minus the grace"
    assert got[(BETA, 1)].private_pem_encrypted is None and got[(BETA, 2)].private_pem_encrypted is None
    oauth = got[("oauth-federation:https://b.test", 2)]
    assert oauth.private_pem_encrypted == "plain:kept-until-the-migration", "another keystore's row keeps its private half"
    async with w.mk() as s:                              # idempotent: a second run changes nothing
        await s.execute(text(mig.BACKFILL_RETIRED_AT))
        await s.execute(text(mig.REMOVE_RETIRED_PRIVATE_HALVES))
        await s.commit()
    again = {(r.registry_spiffe_id, r.rotation_seq): r.retired_at for r in await _rows(w)}
    assert again == {(BETA, 1): t + dt.timedelta(days=1), (BETA, 2): t + dt.timedelta(days=5), (BETA, 3): None}
    assert json.dumps({"ok": True})
