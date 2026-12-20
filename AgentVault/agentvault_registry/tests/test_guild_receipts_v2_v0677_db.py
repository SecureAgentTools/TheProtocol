"""V0677 77-A5 (order gwo_78d08b79dcef09af95d6a1cf; DESIGN_2026-11-25_AGREED_TESTS.md part A5 with DESIGN_2026-11-25_INHOUSE_WORK.md part
R4): the Guild's receipt and work credential at version 2 on a REAL PostgreSQL, through the poster's real verify.

  - an order of before (settled, its related-party answer computed afterwards by migration 0262's backfill): the receipt endpoint and the
    listing serve version 1 exactly as the code before served it (its statement and its builder), with a version 1 credential;
  - an order whose relation the award recorded, which named an attested test that passed on its delivery: the real verify settles it and
    returns a version 2 credential; the receipt endpoint serves version 2 with the test and the relation and the same credential issued again
    byte for byte; the listing names the same digest; both verify and fail with one byte changed;
  - an order whose test had no verdict by its time settles not measured, and a verdict recorded after the settlement changes neither its
    receipt nor its credential; an order that named no test reads version 2 with nothing for the test;
  - (FIRMS_TEST_DB, V0671's two registries) the credential that travels to a remote worker's home states the relation, and the home stores it
    verified and serves it as its receipt.
The money legs of the verify are recorded, not run: this reads the books. Skipped unless ORGS_TEST_DB names a throwaway database it may WIPE.
Red before: no module guild_receipt_v2.
"""
from __future__ import annotations

import datetime as dt
import importlib.util
import json
import os
import pathlib
from contextlib import asynccontextmanager
from decimal import Decimal
from types import SimpleNamespace

import pytest

URL = os.environ.get("ORGS_TEST_DB")
if not URL:
    pytest.skip("needs a REAL Postgres it may wipe: set ORGS_TEST_DB. Skipped, never silently passed.", allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from agentvault_registry import models  # noqa: E402
from agentvault_registry.services import acceptance as acc  # noqa: E402
from agentvault_registry.services import quantum_receipts as qr  # noqa: E402
from agentvault_registry.services import track_record as tr  # noqa: E402

if os.environ.get("FIRMS_TEST_DB"):   # V0671's two-registry harness: its fixture `two` (its module skips without FIRMS_TEST_DB)
    from tests.test_firm_remote_delivered_v0671_db import HOME, HOST, two  # noqa: E402,F401
from agentvault_registry.routers import guild as _guild  # noqa: E402

# the home's real peer resolution, taken before any fixture stands it in (V0671's harness replaces it with the request's own spelling)
REAL_RESOLVE_PEER_URL = _guild._resolve_peer_url

POSTER, WORKER, ATTESTOR = "did:a:poster", "did:a:worker", "did:a:attestor"
THEN = dt.datetime(2026, 11, 1, tzinfo=dt.timezone.utc)
ALEMBIC = pathlib.Path(__file__).resolve().parents[1] / "alembic"
TRAVEL_DDL = """
    CREATE TABLE IF NOT EXISTS guild_travel_credentials (
        id VARCHAR(40) PRIMARY KEY, order_id VARCHAR(40) NOT NULL, host_registry VARCHAR(300) NOT NULL, worker_did VARCHAR(120) NOT NULL,
        poster_did VARCHAR(120) NOT NULL, stars INTEGER, bounty NUMERIC(30, 10), currency VARCHAR(12), bundle JSONB NOT NULL,
        pubkey_id VARCHAR(32), verified BOOLEAN NOT NULL DEFAULT FALSE, received_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        CONSTRAINT uix_gtc_host_order UNIQUE (host_registry, order_id))
"""
SIGNATURE_MEMBERS = {"signature", "signature_alg", "signature_pubkey_id"}
V1_CLAIM_MEMBERS ={"kind", "order_id", "worker_did", "poster_did", "title", "bounty", "currency", "settled_at", "stars", "payee_did",
                    "payee_org_id"}
# the receipt endpoint's statement as it was before version 2 (services/track_record.build_local_receipt at V0676): an order of before must
# read through the new code exactly as through this one
BEFORE_SELECT = tr._VSTARS_CTE + """
        SELECT o.id, o.title, o.poster_did, o.worker_did, o.payee_did, o.payee_org_id,
               o.bounty::text AS bounty_text, o.bounty, o.currency,
               o.fee_charged::text AS fee_text, o.contract_id, o.worker_home_registry,
               o.awarded_at, o.submitted_at, o.settled_at, v.stars
        FROM guild_work_orders o
        LEFT JOIN vstars v ON v.order_id = o.id
        WHERE o.id = :o AND o.worker_did = :d AND o.status = 'settled'
    """


def _v2():
    from agentvault_registry.services import guild_receipt_v2
    return guild_receipt_v2


def _migration():
    spec = importlib.util.spec_from_file_location("m0262", ALEMBIC / "versions" / "0262_party_relation.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _key():
    ed25519, _s, _i = qr._crypto()
    return ed25519.Ed25519PrivateKey.generate()


def _changed(doc):
    """The document with one byte of each string of it changed, one copy per string (the nested test's too)."""
    for k, v in doc.items():
        if isinstance(v, str) and v:
            yield k, {**doc, k: v[:-1] + ("0" if v[-1] != "0" else "1")}
        elif isinstance(v, dict):
            for kk, inner in _changed(v):
                yield f"{k}.{kk}", {**doc, k: inner}


@pytest.fixture
async def w(monkeypatch, tmp_path):
    monkeypatch.setenv("GUILD_ENABLED", "true")
    monkeypatch.setenv("GUILD_ACCEPTANCE_MODE", "on")
    monkeypatch.setenv("GUILD_ZK_CREDENTIAL_ENABLED", "true")
    monkeypatch.setenv("BUNDLE_SIGNING_KEY_PATH", str(tmp_path / "signing.key"))
    from agentvault_registry import database
    from agentvault_registry.background_tasks import push_notify
    from agentvault_registry.routers import guild as G
    from agentvault_registry.services import attestation_signer
    from agentvault_registry.services import code_changes as cc
    from agentvault_registry.services import quantum_acceptance as qa
    attestation_signer._KEY_CACHE.clear()
    paid = []

    async def nothing(*a, **k):
        return None

    async def payout(db, payee, amount, oid, *, ask_first=False):
        paid.append((oid, payee, str(amount)))
    monkeypatch.setattr(qa, "settlement_gate", nothing)          # their own gates run before the agreed test, untouched (A1 pins that)
    monkeypatch.setattr(cc, "settlement_gate", nothing)
    for name in ("_resolve_worker_stake", "_tr_touch"):          # the verify's legs and side effects are recorded or skipped, never run
        monkeypatch.setattr(G, name, nothing)
    monkeypatch.setattr(G, "_payout_with_royalty", payout)
    monkeypatch.setattr(G.guild_reputation, "fold_work_reputation", nothing)
    monkeypatch.setattr(G.guild_contract_mirror, "sync_from_order", nothing)
    monkeypatch.setattr(G, "_emit", lambda *a, **k: None)
    monkeypatch.setattr(G, "_guild_webhook", lambda *a, **k: None)
    monkeypatch.setattr(push_notify, "notify_agent_owners", nothing)
    engine = create_async_engine(URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(models.Base.metadata.create_all)
        # what only migrations create and the track record reads: an order's contract (0130_guild_contract_link) and the home's travel
        # credentials (0118_guild_travel_credentials, no ORM model), as V0671's harness creates them
        await conn.execute(text("ALTER TABLE guild_work_orders ADD COLUMN IF NOT EXISTS contract_id VARCHAR(40)"))
        await conn.execute(text(TRAVEL_DDL))
    mk = async_sessionmaker(engine, expire_on_commit=False)

    @asynccontextmanager
    async def own_session():                                     # the settle path's credential reads on a session of its own
        async with mk() as s:
            yield s
    monkeypatch.setattr(database, "get_db_context", own_session)
    k = _key()
    async with mk() as s:
        for i in (1, 2, 3):
            s.add(models.Developer(id=i, name=f"d{i}", email=f"d{i}@example.org", hashed_password="x", handle=f"d{i}", is_verified=True))
        await s.flush()
        for did, dev, key in ((POSTER, 1, None), (WORKER, 2, None), (ATTESTOR, 3, k)):
            s.add(models.Agent(did=did, client_id=f"c-{did.split(':')[-1]}", hashed_client_secret="x", creator_developer_id=dev, status="active",
                               created_at=THEN, public_key_jwk=qr.public_jwk(key) if key else None))
        await s.flush()
        # 77-A4: an attested test's checker holds the attestor role, granted by an admin of this registry (developer 90)
        s.add(models.Developer(id=90, name="admin", email="admin@example.org", hashed_password="x", handle="admin", is_verified=True,
                               is_admin=True))
        await s.flush()
        s.add(models.AgentRoleGrant(agent_did=ATTESTOR, grant_type="role", value="attestor", granted_by_dev_id=90))
        await s.flush()
        # an order settled before version 2: awarded, delivered, verified at four stars, settled
        s.add(models.GuildWorkOrder(id="gwo_before", poster_did=POSTER, worker_did=WORKER, title="a report, übersetzt", spec="deliver it",
                                    bounty=Decimal("5"), currency="ECU", status="settled", fee_charged=Decimal("0.05"), created_at=THEN,
                                    awarded_at=THEN + dt.timedelta(hours=1), submitted_at=THEN + dt.timedelta(hours=2),
                                    settled_at=THEN + dt.timedelta(hours=3), deliverable={"report": "old"}))
        for oid in ("gwo_test", "gwo_late", "gwo_plain"):
            s.add(models.GuildWorkOrder(id=oid, poster_did=POSTER, title=f"order {oid}", spec="deliver a report", bounty=Decimal("5"),
                                        currency="ECU", status="open", created_at=THEN))
        await s.commit()
    async with mk() as s:
        await G._audit(s, "gwo_before", 1, "verified", POSTER, {"stars": 4})
        await G._audit(s, "gwo_before", 2, "settled", POSTER, {"payout": "4.95", "fee": "0.05"})
        m = _migration()   # its relation, as migration 0262 computed it for every order awarded before it
        await s.execute(text(m.backfill_sql("guild_work_orders", m.ORDER_FACTS)))
        await s.commit()
    yield SimpleNamespace(mk=mk, key=k, paid=paid, signer=attestation_signer)
    await engine.dispose()
    attestation_signer._KEY_CACHE.clear()


async def _agree(w, oid, hours=24):
    async with w.mk() as s:
        await acc.agree(s, rail="guild_work_order", ref=oid, seq=None, actor_did=POSTER,
                        doc={"kind": "attested", "checker": {"kind": "agent", "did": ATTESTOR}, "verdict_within_hours": hours})
        await s.commit()


async def _award(w, oid):
    """The award's two writes that matter here: the worker, and the related-party answer recorded in the same transaction."""
    from agentvault_registry.services import related_party as rp
    async with w.mk() as s:
        await s.execute(text("UPDATE guild_work_orders SET status='awarded', worker_did=:w, awarded_at=now() - interval '3 hours' WHERE id=:o"),
                        {"w": WORKER, "o": oid})
        await rp.record_on_order(s, oid)
        await s.commit()


async def _deliver(w, oid, deliverable, *, hours_ago=0):
    async with w.mk() as s:
        await s.execute(text("UPDATE guild_work_orders SET status='submitted', deliverable=CAST(:d AS JSONB), "
                             "submitted_at=now() - make_interval(hours => :h) WHERE id=:o"),
                        {"d": json.dumps(deliverable), "h": hours_ago, "o": oid})
        await s.commit()


async def _signed_verdict(s, w, oid, outcome):
    row = await acc.work_row(s, "guild_work_order", oid, None)
    agreed, _v = await acc.recorded(s, "guild_work_order", oid, None)
    v = {"type": acc.VERDICT_TYPE, "agreement_digest": agreed["agreement_digest"], "delivery_digest": acc.delivery_digest("guild_work_order", row),
         "outcome": outcome, "evidence_digest": "sha256:" + "e" * 64, "checker": {"kind": "agent", "did": ATTESTOR},
         "signed_at": "2026-11-25T18:00:00+00:00"}
    return acc.sign_verdict(v, w.key)


async def _file(w, oid, outcome):
    async with w.mk() as s:
        out = await acc.file_verdict(s, rail="guild_work_order", ref=oid, seq=None, verdict=await _signed_verdict(s, w, oid, outcome),
                                     actor_did=ATTESTOR)
        await s.commit()
        return out


async def _verify(w, oid, stars=5):
    """The poster's real verify (routers/guild._verify): the one gate, the claim, the settle and the credential it returns."""
    from agentvault_registry.routers import guild as G
    async with w.mk() as s:
        return await G._verify(oid, G.VerifyIn(accept=True, stars=stars), None, SimpleNamespace(did=POSTER), s)


async def _receipt(w, oid):
    async with w.mk() as s:
        return await tr.build_local_receipt(s, WORKER, oid)


async def _listed(w, oid):
    async with w.mk() as s:
        return next(r for r in await tr.track_record_detail(s, WORKER, limit=25) if r["order_id"] == oid)


async def test_an_order_of_before_reads_version_1_as_the_code_before_served_it(w):
    async with w.mk() as s:
        row = (await s.execute(text(BEFORE_SELECT), {"o": "gwo_before", "d": WORKER})).mappings().one()
        basis = (await s.execute(text("SELECT party_relation_basis FROM guild_work_orders WHERE id='gwo_before'"))).scalar()
    assert basis["computed"] == "backfill_0262", "the setup: an answer computed afterwards, as for every order awarded before"
    before = tr.build_receipt_subset(dict(row), row["stars"])
    receipt = await _receipt(w, "gwo_before")
    assert receipt["subset"] == before and receipt["subset"]["kind"] == "guild.receipt.v1"
    assert receipt["digest"] == tr.receipt_digest(before)
    assert set(receipt["credential"]) - SIGNATURE_MEMBERS == V1_CLAIM_MEMBERS and receipt["credential"]["kind"] == "guild.work_credential.v1"
    listed = await _listed(w, "gwo_before")
    assert (listed["receipt_digest"], listed.get("receipt_kind")) == (receipt["digest"], "guild.receipt.v1")
    assert _v2().local_receipt_problem(receipt) is None


async def _commitment(w, oid, relation, because):
    """78-CF: the commitment the order's documents carry, from the salt the registry made for it (one row, made once)."""
    async with w.mk() as s:
        salts = (await s.execute(text("SELECT salt FROM guild_receipt_salts WHERE order_id = :o"), {"o": oid})).scalars().all()
    assert len(salts) == 1 and len(salts[0]) == 64, salts
    return qr.digest_of({"party_relation": relation, "party_relation_because": because, "salt": salts[0]}), salts[0]


def _states_no_relation(doc, salt):
    flat = json.dumps(doc, sort_keys=True, default=str)
    assert salt not in flat and not any(w in flat for w in ("same_developer", "same_organization", "unrelated", "not_stated")), flat[:300]


async def test_a_passed_test_and_the_relation_read_version_2_through_the_real_verify(w):
    await _agree(w, "gwo_test")
    await _award(w, "gwo_test")
    await _deliver(w, "gwo_test", {"report": "final"})
    filed = await _file(w, "gwo_test", "passed")
    verified = await _verify(w, "gwo_test")
    assert verified["status"] == "settled" and w.paid == [("gwo_test", WORKER, "5.0000000000")]
    cred = verified["credential"]
    commitment, salt = await _commitment(w, "gwo_test", "unrelated", "unrelated:owners_differ")
    want = {"acceptance": {"kind": "attested", "rung": 2, "outcome": "passed", "verdict_digest": filed["verdict_digest"]},
            "party_relation_commitment": commitment}
    assert cred["kind"] == "guild.work_credential.v2" and {k: cred[k] for k in want} == want
    receipt = await _receipt(w, "gwo_test")
    subset = receipt["subset"]
    assert subset["kind"] == "guild.receipt.v2" and {k: subset[k] for k in want} == want
    _states_no_relation(receipt, salt)     # the public receipt and its credential state the commitment only (78-CF)
    assert receipt["credential"] == cred, "the receipt endpoint issues the settlement's credential again, byte for byte"
    listed = await _listed(w, "gwo_test")
    assert (listed["receipt_digest"], listed.get("receipt_kind")) == (receipt["digest"], "guild.receipt.v2")
    v2 = _v2()
    assert v2.local_receipt_problem(receipt) is None
    pubkey = receipt["credential_pubkey"]["pubkey_b64"]
    for name, c in _changed(subset):
        assert v2.receipt_problem(c, receipt["digest"]), name
    for name, c in _changed({k: v for k, v in cred.items() if k not in SIGNATURE_MEMBERS}):
        assert v2.credential_problem({**cred, **c}, pubkey), name


async def test_a_verdict_recorded_after_the_settlement_changes_neither_the_receipt_nor_the_credential(w):
    from agentvault_registry.routers import guild as G
    await _agree(w, "gwo_late", hours=1)
    await _award(w, "gwo_late")
    await _deliver(w, "gwo_late", {"report": "late"}, hours_ago=2)
    verified = await _verify(w, "gwo_late")       # no verdict by its time: the poster's own check decides, and the record says not measured
    assert verified["status"] == "settled"
    first = await _receipt(w, "gwo_late")
    assert first["subset"].get("acceptance") == {"kind": "attested", "rung": 2, "outcome": "not_measured", "verdict_digest": None}
    assert first["credential"] == verified["credential"]
    async with w.mk() as s:
        late = await _signed_verdict(s, w, "gwo_late", "passed")
        await G._audit(s, "gwo_late", await G._next_seq(s, "gwo_late"), acc.VERDICT_EVENT, ATTESTOR,
                       {"verdict": late, "verdict_digest": qr.digest_of(late)})
        await s.execute(text("UPDATE guild_work_orders SET acceptance_state='passed' WHERE id='gwo_late'"))
        await s.commit()
    again = await _receipt(w, "gwo_late")
    assert (again["subset"], again["digest"], again["credential"]) == (first["subset"], first["digest"], first["credential"])
    assert (await _listed(w, "gwo_late"))["receipt_digest"] == first["digest"]
    assert _v2().local_receipt_problem(again) is None


async def test_an_order_that_named_no_test_reads_version_2_with_nothing_for_the_test(w):
    await _award(w, "gwo_plain")
    await _deliver(w, "gwo_plain", {"report": "plain"})
    verified = await _verify(w, "gwo_plain", stars=3)
    receipt = await _receipt(w, "gwo_plain")
    assert receipt["subset"]["kind"] == "guild.receipt.v2" and receipt["subset"].get("acceptance", "absent") is None
    commitment, salt = await _commitment(w, "gwo_plain", "unrelated", "unrelated:owners_differ")
    assert receipt["subset"]["party_relation_commitment"] == commitment
    _states_no_relation(receipt, salt)
    assert receipt["subset"]["stars"] == 3 and receipt["credential"] == verified["credential"]
    assert _v2().local_receipt_problem(receipt) is None


async def test_the_track_record_names_both_receipt_kinds(w):
    """The track record's route advertises every receipt kind beside the one it always named (a reader that trusted that alone would refuse
    a version 2 receipt), and each local row names its own."""
    from agentvault_registry.routers import track_record as route
    await _award(w, "gwo_plain")
    await _deliver(w, "gwo_plain", {"report": "plain"})
    await _verify(w, "gwo_plain", stars=3)
    async with w.mk() as s:
        body = json.loads((await route.get_track_record(did=WORKER, recent=25, db=s)).body)
    assert (body["receipt_kind"], body["receipt_kinds"]) == ("guild.receipt.v1", ["guild.receipt.v1", "guild.receipt.v2", "guild.receipt.v3"])
    local = {r["order_id"]: r["receipt_kind"] for r in body["recent"] if r["kind"] == "local"}
    assert local == {"gwo_before": "guild.receipt.v1", "gwo_plain": "guild.receipt.v2"}, local


@pytest.mark.skipif(not os.environ.get("FIRMS_TEST_DB"), reason="the two registries run on FIRMS_TEST_DB (V0671's harness)")
async def test_the_credential_that_travels_home_commits_to_the_relation_and_its_opening_is_kept_at_the_home(two):
    from agentvault_registry.routers import guild
    from agentvault_registry.services import attestation_signer, guild_reputation
    ns = two
    basis = {"rule": "related_party/1", "because": "not_stated:worker_homed_elsewhere", "poster_did": "did:theprotocol:a.example:poster-9",
             "poster_owner_known": True, "worker_did": ns.worker, "worker_owner_known": False, "worker_home": HOME, "worker_owner_stated": False}
    order = {"id": "gwo_travel_v2", "worker_did": ns.worker, "poster_did": "did:theprotocol:a.example:poster-9", "title": "a translation",
             "bounty": Decimal("50"), "currency": "ACU", "settled_at": dt.datetime.now(dt.timezone.utc), "payee_did": None, "payee_org_id": None,
             "worker_home_registry": HOME, "party_relation": "not_stated", "party_relation_basis": basis, "acceptance_kind": None}
    async with ns.host_mk() as db:      # the host's own database holds the order's salt: the claim and the opening use the same one
        cred = await guild_reputation.issue_work_credential(order, stars=5, db=db)
        assert cred["kind"] == "guild.work_credential.v2" and cred["party_relation_commitment"]
        assert "party_relation" not in cred and "party_relation_because" not in cred
        assert await guild._ship_work_credential(db, order, cred, 5) is True
    async with ns.home_mk() as db:
        bundle, verified = (await db.execute(text(
            "SELECT bundle, verified FROM guild_travel_credentials WHERE order_id = 'gwo_travel_v2'"))).one()
        opening = (await db.execute(text("SELECT opening FROM guild_travel_openings WHERE order_id = 'gwo_travel_v2'"))).scalar()
        traveled = await tr.build_traveled_receipt(db, ns.worker, "gwo_travel_v2")
    bundle = bundle if isinstance(bundle, dict) else json.loads(bundle)
    opening = opening if isinstance(opening, dict) else json.loads(opening)
    assert verified is True and bundle == cred and traveled["bundle"] == cred
    assert bundle["acceptance"] is None and "salt" not in json.dumps(traveled), "the home's public receipt carries no opening"
    v2 = _v2()
    assert v2.opening_problem(bundle, opening) is None and v2.opened_relation(bundle, opening) == "not_stated"
    assert opening["party_relation_because"] == "not_stated:worker_homed_elsewhere"
    assert v2.credential_problem(bundle, attestation_signer.get_pubkey_b64()) is None


@pytest.mark.skipif(not os.environ.get("FIRMS_TEST_DB"), reason="the two registries run on FIRMS_TEST_DB (V0671's harness)")
async def test_the_home_holds_a_travelling_credential_to_the_delivery_it_names(two):
    """The home reads the delivery from the signed claim: the host's credential in a request naming another order, other stars, another
    poster, another bounty or a payee, and another document of the host's key (a threshold attestation), are each refused, nothing stored
    and no trust edge added; then the host's own delivery lands, once."""
    import httpx
    from agentvault_registry.routers import guild
    from agentvault_registry.services import attestation_signer, guild_reputation
    ns = two
    poster = "did:theprotocol:a.example:poster-9"
    order = {"id": "gwo_bound", "worker_did": ns.worker, "poster_did": poster, "title": "a translation", "bounty": Decimal("50"),
             "currency": "ACU", "settled_at": dt.datetime.now(dt.timezone.utc), "payee_did": None, "payee_org_id": None,
             "worker_home_registry": HOME}
    genuine = await guild_reputation.issue_work_credential(order, stars=3)
    threshold = attestation_signer.sign_bundle({"kind": "guild.threshold.v1", "worker_did": ns.worker, "min_jobs": 1, "meets": True})

    async def deliver(credential=genuine, **over):
        payload = {"order_id": "gwo_bound", "host_registry": HOST, "worker_did": ns.worker, "poster_did": poster, "stars": 3,
                   "bounty": "50", "currency": "ACU", "payee_did": None, "credential": credential, **over}
        cfg, headers = guild._fed_client_config(HOME)
        async with httpx.AsyncClient(**cfg) as c:
            return await c.post(f"{HOME}/api/v1/federation/guild/work-credential", json=payload, headers=headers)
    forged = {"another order": {"order_id": "gwo_forged"}, "other stars": {"stars": 5},
              "another poster": {"poster_did": "did:theprotocol:a.example:trusted"}, "another bounty": {"bounty": "50000"},
              "a payee": {"payee_did": ns.t_f}, "another document the host signed": {"order_id": "gwo_threshold", "credential": threshold}}
    for name, over in forged.items():
        r = await deliver(**over)
        assert r.status_code == 422 and "does not name this delivery" in r.text, (name, r.status_code, r.text[:300])
    async with ns.home_mk() as db:
        assert (await db.execute(text("SELECT count(*) FROM guild_travel_credentials"))).scalar() == 0
        assert (await db.execute(text("SELECT count(*) FROM local_trust_scores"))).scalar() == 0
    r = await deliver()
    assert r.status_code == 200 and r.json()["folded"] is True, r.text[:300]
    async with ns.home_mk() as db:
        assert (await db.execute(text("SELECT count(*) FROM guild_travel_credentials WHERE order_id = 'gwo_bound' AND verified"))).scalar() == 1


async def _peer_row(ns, name, base_url):
    async with ns.home_mk() as db:
        db.add(models.PeerRegistry(owner_developer_id=1, name=name, base_url=base_url, admin_contact_email=f"admin@{name}.example.org",
                                   status="ACTIVE", discovery_auth_info={}))
        await db.commit()


async def _carry(ns, order, credential, host, stars):
    """The request a host sends its remote worker's home (routers/guild._ship_work_credential's payload), naming the host as `host`."""
    import httpx
    payload = {"order_id": order["id"], "host_registry": host, "worker_did": order["worker_did"], "poster_did": order["poster_did"],
               "stars": stars, "bounty": str(order["bounty"]), "currency": order["currency"], "payee_did": order["payee_did"],
               "credential": credential}
    cfg, headers = _guild._fed_client_config(HOME)
    async with httpx.AsyncClient(**cfg) as c:
        return await c.post(f"{HOME}/api/v1/federation/guild/work-credential", json=payload, headers=headers)


async def _held_and_edge(ns, order):
    async with ns.home_mk() as db:
        rows = (await db.execute(text("SELECT count(*) FROM guild_travel_credentials WHERE order_id = :o"), {"o": order["id"]})).scalar()
        edge = (await db.execute(text("SELECT satisfactory, tx_volume FROM local_trust_scores WHERE from_did = :p AND to_did = :w"),
                                 {"p": order["poster_did"], "w": order["worker_did"]})).first()
    return rows, (tuple(edge) if edge else None)


@pytest.mark.skipif(not os.environ.get("FIRMS_TEST_DB"), reason="the two registries run on FIRMS_TEST_DB (V0671's harness)")
async def test_one_delivery_lands_once_however_the_request_names_its_host(two, monkeypatch, tmp_path):
    """The home holds one row, and one trust edge, per delivery a host signed: the same credential under another spelling of the same peer
    (its case, a path, a port, the peer row's name) is the same delivery, and so is the credential the host issues again after its key
    rotated; a row kept under an address of the host's that is no peer any more is the same delivery when its key is the request's. The
    home's real peer resolution runs, over its ACTIVE row for the host."""
    from agentvault_registry.services import attestation_signer, guild_reputation
    ns = two
    monkeypatch.setattr(_guild, "_resolve_peer_url", REAL_RESOLVE_PEER_URL)
    await _peer_row(ns, "peer-a", HOST)
    order = {"id": "gwo_spelled", "worker_did": ns.worker, "poster_did": "did:theprotocol:a.example:poster-7", "title": "a translation",
             "bounty": Decimal("50"), "currency": "ACU", "settled_at": dt.datetime.now(dt.timezone.utc), "payee_did": None, "payee_org_id": None,
             "worker_home_registry": HOME}
    genuine = await guild_reputation.issue_work_credential(order, stars=4)
    # an order whose delivery landed while the host had another address (that peer row is gone): the same key, the same delivery
    moved = {**order, "id": "gwo_moved", "poster_did": "did:theprotocol:a.example:poster-6"}
    moved_cred = await guild_reputation.issue_work_credential(moved, stars=4)
    async with ns.home_mk() as db:
        await db.execute(text(
            "INSERT INTO guild_travel_credentials (id, order_id, host_registry, worker_did, poster_did, stars, bounty, currency, bundle, pubkey_id, "
            "verified) VALUES ('gtc_moved', 'gwo_moved', 'https://old-a.example', :w, :p, 4, 50, 'ACU', CAST(:b AS JSONB), :k, TRUE)"),
            {"w": ns.worker, "p": moved["poster_did"], "b": json.dumps(moved_cred), "k": moved_cred["signature_pubkey_id"]})
        await db.commit()
    r = await _carry(ns, moved, moved_cred, HOST, 4)
    assert r.status_code == 200 and r.json()["folded"] is False, r.text[:300]
    assert await _held_and_edge(ns, moved) == (1, None)
    first = await _carry(ns, order, genuine, HOST, 4)
    assert first.status_code == 200 and first.json()["folded"] is True, first.text[:300]
    for host in ("https://A.example", "https://a.example/x", "https://a.example:443", "peer-a", HOST + "/"):
        r = await _carry(ns, order, genuine, host, 4)
        assert r.status_code == 200 and r.json() == {"ok": True, "order_id": "gwo_spelled", "verified": True, "folded": False}, (host, r.text[:300])
    monkeypatch.setenv("BUNDLE_SIGNING_KEY_PATH", str(tmp_path / "rotated.key"))     # the host's signer rotated: one process holds both
    attestation_signer._KEY_CACHE.clear()
    again = await guild_reputation.issue_work_credential(order, stars=4)
    assert again["signature_pubkey_id"] != genuine["signature_pubkey_id"], "the setup: the key rotated"
    r = await _carry(ns, order, again, "https://a.example:443", 4)
    assert r.status_code == 200 and r.json()["folded"] is False, r.text[:300]
    assert await _held_and_edge(ns, order) == (1, (1, Decimal("50.0000000000")))


@pytest.mark.skipif(not os.environ.get("FIRMS_TEST_DB"), reason="the two registries run on FIRMS_TEST_DB (V0671's harness)")
async def test_two_requests_for_one_delivery_land_one_after_the_other(two, monkeypatch):
    """The home looks for the delivery and stores it under one lock per order, so a second request for it waits for the first and then finds
    it held. Held here by a session of the test's own: the request waits on the lock (read from pg_locks), the session stores the delivery
    under another spelling of the host and lets go, and the request then stores nothing and folds nothing."""
    import asyncio
    from agentvault_registry.services import guild_reputation
    ns = two
    monkeypatch.setattr(_guild, "_resolve_peer_url", REAL_RESOLVE_PEER_URL)
    await _peer_row(ns, "peer-a", HOST)
    order = {"id": "gwo_raced", "worker_did": ns.worker, "poster_did": "did:theprotocol:a.example:poster-8", "title": "a translation",
             "bounty": Decimal("50"), "currency": "ACU", "settled_at": dt.datetime.now(dt.timezone.utc), "payee_did": None, "payee_org_id": None,
             "worker_home_registry": HOME}
    cred = await guild_reputation.issue_work_credential(order, stars=5)
    waiting = text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted "
                   "AND database = (SELECT oid FROM pg_database WHERE datname = current_database())")
    async with ns.home_mk() as holder:
        await holder.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": "guild-travel:gwo_raced"})
        request = asyncio.ensure_future(_carry(ns, order, cred, "https://A.example", 5))
        async with ns.home_mk() as watch:
            for _ in range(200):
                if request.done() or (await watch.execute(waiting)).scalar():
                    break
                await asyncio.sleep(0.05)
            blocked = (await watch.execute(waiting)).scalar()
        assert not request.done() and blocked == 1, ("the request did not wait for the order's lock", request.done() and request.result().text[:300])
        await holder.execute(text(
            "INSERT INTO guild_travel_credentials (id, order_id, host_registry, worker_did, poster_did, stars, bounty, currency, bundle, pubkey_id, "
            "verified) VALUES ('gtc_raced', 'gwo_raced', :h, :w, :p, 5, 50, 'ACU', CAST(:b AS JSONB), :k, TRUE)"),
            {"h": "https://a.example:443", "w": ns.worker, "p": order["poster_did"], "b": json.dumps(cred), "k": cred["signature_pubkey_id"]})
        await holder.commit()
    r = await asyncio.wait_for(request, 30)
    assert r.status_code == 200 and r.json()["folded"] is False, r.text[:300]
    assert await _held_and_edge(ns, order) == (1, None)


# ── 78-CF (session-lead's review, work room 2821): the salt is random, and no public member makes it ────────────────────

RELATIONS = ("same_developer", "same_organization", "unrelated", "not_stated")
BECAUSES = (None, "unrelated:owners_differ", "same_organization:org_at_award", "same_organization:poster_treasury_org",
            "same_developer:poster_dev", "not_stated:worker_homed_elsewhere", "not_stated:poster_owner_unknown")


def _public_salts(oid, public, row_digest):
    """Every salt a reader could make from what the public receipt and its row show: each public member's value, the order id, the row's
    digest, the receipt's canonical JSON, and each of those hashed (sha256, its hex, a uuid5 of it)."""
    import hashlib
    import uuid as _uuid
    vals = [oid, row_digest, row_digest.split(":", 1)[-1], json.dumps(public, sort_keys=True), qr.digest_of(public)]
    vals += [str(v) for v in public.values() if v is not None]
    out = {None, "", "0" * 64}
    for v in vals:
        h = hashlib.sha256(v.encode()).hexdigest()
        out |= {v, h, "sha256:" + h, _uuid.uuid5(_uuid.NAMESPACE_URL, v).hex, hashlib.sha256((v + oid).encode()).hexdigest()}
    return out


async def test_a_reader_of_the_public_receipt_and_its_row_opens_no_commitment_with_any_salt_they_give(w):
    """Through the real salt (services/guild_receipt_v2.salts_for), the real verify, the receipt endpoint's receipt and the listed row:
    every relation and reason, with every salt the receipt's public members could give, opens no commitment; the registry's own salt,
    which is none of them, does."""
    await _award(w, "gwo_plain")
    await _deliver(w, "gwo_plain", {"report": "plain"})
    await _verify(w, "gwo_plain", stars=3)
    receipt, listed = await _receipt(w, "gwo_plain"), await _listed(w, "gwo_plain")
    subset = receipt["subset"]
    c = subset["party_relation_commitment"]
    public = {k: v for k, v in subset.items() if k != "party_relation_commitment"}
    salts = _public_salts("gwo_plain", public, listed["receipt_digest"])
    tries = 0
    for rel in RELATIONS:
        for because in BECAUSES:
            for salt in salts:
                tries += 1
                assert qr.digest_of({"party_relation": rel, "party_relation_because": because, "salt": salt}) != c, (rel, because, salt)
    assert tries == len(RELATIONS) * len(BECAUSES) * len(salts) and len(salts) > 50
    commitment, salt = await _commitment(w, "gwo_plain", "unrelated", "unrelated:owners_differ")
    assert commitment == c and salt not in salts


async def test_the_salt_is_random_made_once_and_no_digest_of_the_public_members(w):
    """The same order id gets two different salts in two fresh databases (the salt table emptied in between), a second read of either
    reads the same one, and neither is a value or a digest of what a receipt shows."""
    v2 = _v2()
    order = {"id": "gwo_salted", "acceptance_kind": None, "party_relation": "unrelated",
             "party_relation_basis": {"rule": "related_party/1", "because": "unrelated:owners_differ"}}
    async with w.mk() as s:
        first = (await v2.salts_for(s, [order]))["gwo_salted"]
    async with w.mk() as s:
        assert (await v2.salts_for(s, [order]))["gwo_salted"] == first, "made once: a second read reads the same salt"
    async with w.mk() as s:                       # the same order id, in a fresh database
        await s.execute(text("DELETE FROM guild_receipt_salts"))
        await s.commit()
    async with w.mk() as s:
        second = (await v2.salts_for(s, [order]))["gwo_salted"]
    hexchars = set("0123456789abcdef")
    assert first != second and all(len(x) == 64 and set(x) <= hexchars for x in (first, second)), (first, second)
    public = {"kind": "guild.receipt.v2", "order_id": "gwo_salted", "poster_did": POSTER, "worker_did": WORKER, "acceptance": None}
    assert not {first, second} & _public_salts("gwo_salted", public, "sha256:" + "0" * 64)
