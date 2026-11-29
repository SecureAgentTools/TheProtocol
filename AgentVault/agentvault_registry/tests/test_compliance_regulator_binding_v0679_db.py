"""V0679 79-CDB: the compliance check `regulator_binding` on a REAL Postgres (services/compliance_check_regulator_binding; notify only, Q3a).

As DESIGN_2026-11-28_COMPLIANCE_POLL.md sections 3.1 and 6 ask:
  - one test per state against the check's own source: the regulator claim in a frame licence (a peer's on its cached card on the genesis,
    this frame's held one on a regulator frame), the authority's document as regulator_role.fetch_binding_reading reads it, verify_binding,
    binding_hash against the claim, and on the regulator frame the stored copy it serves;
  - the act (one notice per transition to this frame's admins; never a suspension or a reissue) only in enforcing;
  - an unreadable source never acts;
  - a control: the check's mode off reads nothing, and neither regulator switch does not run it;
  - fetch_binding_reading itself: how it read, through the outbound guard's client (a mock transport), and fetch_binding unchanged.

Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import datetime as dt
import json
import os
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

import httpx  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry.services import federation_licence as fl  # noqa: E402
from agentvault_registry.services import regulator_role as rr  # noqa: E402
from tests.test_regulator_role_v0671_db import AUTHORITY_PRIV, _b64, _jwk  # noqa: E402

PEER_TD = "regulator.example"
AUTH = "authority.example"
PEER_PRIV = Ed25519PrivateKey.generate()
PEER_KEY = _jwk(PEER_PRIV)


def binding(**over):
    payload = {"kind": rr.BINDING_KIND, "trust_domain": PEER_TD, "licence_key": fl.jwk_thumbprint(PEER_KEY),
               "valid_until": (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=90)).isoformat()}
    payload.update(over)
    key = _jwk(AUTHORITY_PRIV)
    return {"payload": payload, "key": key, "signature": {"alg": "EdDSA", "kid": fl.jwk_thumbprint(key),
                                                          "value": _b64(AUTHORITY_PRIV.sign(rr.canonical(payload)))}}


DOC = binding()


def _licence(claim):
    p = fl.build_payload(type_="frame", sub={"trust_domain": PEER_TD, "name": "Sandbox Regulator"}, iss={"trust_domain": "genesis.example", "kid": "g"},
                         plan="community", network="genesis.example", days=365, key=PEER_KEY)
    if claim is not None:
        p["roles"] = {"regulator": claim}
    return fl.sign_jws(p, Ed25519PrivateKey.generate(), kid="g")


CLAIM = {"jurisdiction": "DE", "domain": "financial", "binding": {"domain": AUTH, "sha256": rr.binding_hash(DOC)}}


class _Emitter:
    def __init__(self):
        self.received = []

    async def emit(self, **kw):
        self.received.append(kw)


@pytest.fixture
async def w(monkeypatch):
    from agentvault_registry import event_emitter
    from agentvault_registry.background_tasks import push_notify
    from agentvault_registry.models import Base, Developer, PeerRegistry, REGISTRY_STATE_SINGLETON_ID, RegistryOperatingState
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
    mk = async_sessionmaker(engine, expire_on_commit=False)
    async with mk() as s:
        s.add(RegistryOperatingState(id=REGISTRY_STATE_SINGLETON_ID, compliance_enforcement_mode="dry_run",
                                     compliance_check_modes={"regulator_binding": "dry_run"}))
        dev = Developer(name="admin", email="admin@genesis.example", hashed_password="x", is_verified=True)
        s.add(dev)
        await s.flush()
        p = PeerRegistry(owner_developer_id=dev.id, name="Sandbox Regulator", base_url="https://reg.test:8443", status="ACTIVE", peer_type="frame",
                         admin_contact_email="admin@reg.example", discovery_auth_info={}, trust_domain=PEER_TD, licence_state="licensed",
                         card_signature_verified=True, cached_registry_card={"federation": {"licence": {"certificate": _licence(CLAIM)}}})
        s.add(p)
        await s.commit()
        pid = p.id
    em = _Emitter()
    monkeypatch.setattr(event_emitter, "get_event_emitter", lambda: em)
    notices, spawned = [], []

    async def _audience(type_key, **kw):
        notices.append((type_key, kw))
        return 1
    monkeypatch.setattr(push_notify, "notify_audience", _audience)
    monkeypatch.setattr(push_notify, "spawn_notice", spawned.append)
    monkeypatch.setenv("REGULATOR_CLAIM_SIGNING_ENABLED", "true")
    monkeypatch.delenv("REGULATOR_ROLE_ENABLED", raising=False)
    answer = {"v": ("200", DOC, json.dumps(DOC).encode())}
    fetched = []

    async def _fetch(domain):
        fetched.append(domain)
        return answer["v"]
    monkeypatch.setattr(rr, "fetch_binding_reading", _fetch)
    yield SimpleNamespace(mk=mk, em=em, notices=notices, spawned=spawned, pid=pid, answer=answer, fetched=fetched)
    await engine.dispose()


async def _mode(w, master="dry_run", check="dry_run"):
    async with w.mk() as s:
        await s.execute(text("UPDATE registry_operating_state SET compliance_enforcement_mode = :m, compliance_check_modes = "
                             "CAST(:c AS JSONB)"), {"m": master, "c": '{"regulator_binding": "%s"}' % check})
        await s.commit()


async def _peer(w, **cols):
    from agentvault_registry.models import PeerRegistry
    async with w.mk() as s:
        p = await s.get(PeerRegistry, w.pid)
        for k, v in cols.items():
            setattr(p, k, v)
        await s.commit()


async def _cycle(w):
    from agentvault_registry.services import compliance_checks as cc
    async with w.mk() as s:
        master = (await s.execute(text("SELECT compliance_enforcement_mode FROM registry_operating_state"))).scalar_one()
        await s.execute(text("UPDATE registry_operating_state SET compliance_check_last_cycles = '{}'::jsonb"))
        await s.commit()
        out = (await cc.run_checks(s, master)).get("regulator_binding")
    while w.spawned:
        await w.spawned.pop(0)
    return out


async def _readings(w):
    async with w.mk() as s:
        rows = (await s.execute(text("SELECT * FROM compliance_check_readings WHERE check_name = 'regulator_binding'"))).mappings().all()
    return {(r["subject_kind"], r["subject_id"]): dict(r) for r in rows}


async def _r(w):
    return (await _readings(w)).get(("peer", str(w.pid)))


# ── on the genesis: each regulator frame's binding ───────────────────────────────────────────────────────────────────────────


async def test_ok_the_binding_is_served_verifies_and_is_the_claim_s(w):
    out = await _cycle(w)
    r = await _r(w)
    assert r["state"] == "ok" and r["saw"]["domain"] == AUTH and r["saw"]["served_sha256"] == rr.binding_hash(DOC)[:16]
    assert w.fetched == [AUTH] and out["counts"]["ok"] == 1
    assert [e["event_type"] for e in w.em.received if str(e.get("event_type", "")).startswith("ComplianceCheck")] == [], "a first ok emits nothing"


async def test_drift_a_404_another_document_or_one_that_no_longer_verifies(w):
    await _cycle(w)
    cases = ((("404", None, None), "the authority's server answered 404: the binding is not there"),
             (("200", binding(note="changed"), b"{}"), "the authority serves another document than the one the claim names"),
             (("200", binding(trust_domain="elsewhere.example"), b"{}"),
              "the authority's binding names 'elsewhere.example', not this frame (regulator.example): refused"),
             (("200", binding(valid_until=(dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1)).isoformat()), b"{}"),
              "the authority's binding has expired (or names no valid_until)"))
    for answer, change in cases:
        w.answer["v"] = answer
        out = await _cycle(w)
        r = await _r(w)
        assert r["state"] == "drift" and r["saw"]["change"] == change, (answer[0], r["saw"])
        assert out["counts"]["would_act"] == 1
    assert w.notices == [], "dry_run says nothing"


async def test_soon_a_binding_valid_for_less_than_thirty_days(w):
    doc = binding(valid_until=(dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=10)).isoformat())
    async with w.mk() as s:
        claim = {**CLAIM, "binding": {"domain": AUTH, "sha256": rr.binding_hash(doc)}}
        await s.execute(text("UPDATE peer_registries SET cached_registry_card = CAST(:c AS JSONB)"),
                        {"c": json.dumps({"federation": {"licence": {"certificate": _licence(claim)}}})})
        await s.commit()
    w.answer["v"] = ("200", doc, b"{}")
    await _cycle(w)
    r = await _r(w)
    assert r["state"] == "soon" and r["saw"]["warn_days"] == 30


async def test_unreadable_never_acts_even_in_enforcing(w):
    await _mode(w, "enforcing", "enforcing")
    cases = ((("ConnectError", None, None), "ConnectError"), (("503", None, None), "answered HTTP 503"),
             (("too_large", None, None), "a body over 16384 bytes"), (("refused", None, None), "refused by the outbound guard"),
             (("not_json", None, None), "a body that is not a JSON document"))
    for answer, how in cases:
        w.answer["v"] = answer
        out = await _cycle(w)
        r = await _r(w)
        assert r["state"] == "unreadable" and r["could_not_read"] == f"the authority's binding (https://{AUTH}{rr.BINDING_PATH}): {how}"
        assert out["counts"]["acted"] == 0
    await _peer(w, licence_state="suspended")
    w.fetched.clear()
    await _cycle(w)
    r = await _r(w)
    assert r["could_not_read"] == "the peer's licence verdict: suspended: its claim is not read while its licence does not hold"
    assert w.fetched == [], "its claim is not read, the authority not dialled"
    assert w.notices == []


async def test_not_applicable_a_licence_with_no_claim_or_a_peer_no_longer_active(w):
    await _cycle(w)
    await _peer(w, cached_registry_card={"federation": {"licence": {"certificate": _licence(None)}}})
    await _cycle(w)
    assert (await _r(w))["saw"]["why"] == "its frame licence carries no regulator claim"
    await _peer(w, cached_registry_card={"federation": {"licence": {"certificate": _licence(CLAIM)}}})
    await _cycle(w)
    await _peer(w, status="INACTIVE")
    await _cycle(w)
    r = await _r(w)
    assert r["state"] == "not_applicable" and r["saw"]["why"] == "no longer an ACTIVE frame peer"


# ── on a regulator frame: its own claim, and the copy it serves ──────────────────────────────────────────────────────────────


async def test_a_regulator_frame_reads_its_own_claim_and_the_copy_it_serves(w, monkeypatch):
    monkeypatch.delenv("REGULATOR_CLAIM_SIGNING_ENABLED")
    monkeypatch.setenv("REGULATOR_ROLE_ENABLED", "true")
    monkeypatch.setenv("SPIRE_TRUST_DOMAIN", PEER_TD)
    raw = json.dumps(DOC).encode()
    w.answer["v"] = ("200", DOC, raw)
    stored = {"v": SimpleNamespace(content=raw)}

    async def _held(db):
        return SimpleNamespace(jws="x"), CLAIM

    async def _thumb(db):
        return fl.jwk_thumbprint(PEER_KEY)

    async def _stored(db):
        return stored["v"]
    monkeypatch.setattr(rr, "held_claim", _held)
    monkeypatch.setattr(rr, "own_licence_key_thumbprint", _thumb)
    monkeypatch.setattr(rr, "stored_binding", _stored)
    await _cycle(w)
    r = await _readings(w)
    assert set(r) == {("held", "own")}, "a regulator frame reads its own claim, not its peers'"
    assert r[("held", "own")]["state"] == "ok" and r[("held", "own")]["saw"]["stored_copy"] == "the same bytes"
    assert "_raw" not in r[("held", "own")]["saw"]
    stored["v"] = SimpleNamespace(content=b'{"another": "copy"}')
    await _cycle(w)
    r = (await _readings(w))[("held", "own")]
    assert r["state"] == "drift" and r["saw"]["change"] == "the copy this frame serves differs from the one the authority serves"
    stored["v"] = None
    await _cycle(w)
    assert (await _readings(w))[("held", "own")]["saw"]["stored_copy"] == "none stored here"


# ── the act: notify only ─────────────────────────────────────────────────────────────────────────────────────────────────────


async def test_enforcing_one_notice_per_transition_and_never_anything_on_a_licence(w):
    await _mode(w, "enforcing", "enforcing")
    await _cycle(w)
    w.answer["v"] = ("404", None, None)
    out = await _cycle(w)
    assert out["counts"]["acted"] == 1
    ((key, kw),) = w.notices
    assert key == "compliance.regulator_binding_changed" and "Sandbox Regulator" in kw["title"]
    assert "answered 404" in kw["message"] and "Nothing was suspended or reissued" in kw["message"]
    await _cycle(w)
    assert len(w.notices) == 1, "the same drift again: no second notice"
    w.answer["v"] = ("200", DOC, b"{}")
    await _cycle(w)
    assert len(w.notices) == 2 and "holds again" in w.notices[1][1]["title"]
    async with w.mk() as s:
        st = (await s.execute(text("SELECT status, licence_state FROM peer_registries"))).one()
    assert tuple(st) == ("ACTIVE", "licensed")


# ── the control, where it runs, and the reader ───────────────────────────────────────────────────────────────────────────────


async def test_mode_off_and_neither_switch_read_nothing(w, monkeypatch):
    await _mode(w, "enforcing", "off")
    out = await _cycle(w)
    assert out["skipped"] == "its mode is off" and await _readings(w) == {} and w.fetched == []
    await _mode(w, "enforcing", "enforcing")
    monkeypatch.delenv("REGULATOR_CLAIM_SIGNING_ENABLED")
    out = await _cycle(w)
    assert out["skipped"].startswith("neither REGULATOR_CLAIM_SIGNING_ENABLED nor REGULATOR_ROLE_ENABLED is on") and w.fetched == []


async def test_fetch_binding_reading_says_how_it_read_and_fetch_binding_is_unchanged(monkeypatch):
    from agentvault_registry.core import outbound_guard
    routes = {}

    def handler(request):
        kind = routes["v"]
        if kind == "boom":
            raise httpx.ConnectError("no route", request=request)
        status, body = kind
        return httpx.Response(status, content=body)
    monkeypatch.setattr(outbound_guard, "guarded_client", lambda site, **kw: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    cases = [((200, json.dumps(DOC).encode()), "200"), ((404, b""), "404"), ((503, b""), "503"), ((301, b""), "301"),
             ((200, b"x" * (rr.BINDING_MAX_BYTES + 1)), "too_large"), ((200, b"not json"), "not_json"), ((200, b"[1]"), "not_json"),
             ("boom", "ConnectError")]
    for kind, want in cases:
        routes["v"] = kind
        how, doc, raw = await rr.fetch_binding_reading(AUTH)
        assert how == want, (kind, how)
        assert (doc is not None) == (want == "200") and (raw is not None) == (want == "200")
    routes["v"] = (200, json.dumps(DOC).encode())
    assert await rr.fetch_binding(AUTH) == DOC
    routes["v"] = (404, b"")
    assert await rr.fetch_binding(AUTH) is None
