"""V0685 85-SR: the attestation reduction of a slash, wired where a slash is decided, on a REAL Postgres.

A dispute may cite the defendant's attestations; each one the deciding registry holds for the defendant (verified,
neither revoked nor expired) takes 0.1 off the slash, at most 0.5 together (crud/attestation). SLASH_ATTESTATION_MODE:
off reads none and records none; shadow (the default) computes and records the reduction beside the slash and moves
nothing differently; enforce takes it off before the slash moves.

  * the defendant's home, on a cross-registry slash request that cites attestations: the reduction is recorded on its
    settlement, the drain takes the reduced amount under enforce and the whole amount otherwise, and the confirmation
    carries the record back; an approval computes it again from the ids cited (one revoked since counts nothing);
  * the origin keeps the home's record on its own settlement, rebuilt from the fields a record has;
  * a local ruling: the real enforcement plan (the default policy) plans from enforcement_amount as filed (its level,
    volume tier and correlation), and the same factor comes off the slash it planned, recorded in the dispute's outcome
    with the slash before and after; the ruling preview shows the same;
  * the origin checks the home's record against its own request before it claims the settlement, drops one that is not
    such a record (logged) and pays as before; an approval's own record replaces the receipt's; the resend's read of the
    dispute runs in a savepoint;
  * an attestation the home does not hold, or one that belongs to another agent, counts nothing; a request without the
    field (an origin that predates it) is decided as before, in every mode.

Through the real receive, approve and confirmation routes and the real ruling; the slash order's drain, the origin's
callback and the payout are recorded. RED on 94ea0b5d6: no reduction is computed, recorded or applied anywhere. RED on
2da541d15: a local ruling takes the reduction off the claim before the plan, so the volume tier moves with it (a claim
of 110 at level 1 slashes 4.95, not 10); a home's record the decimal context overflows on stops the origin after its
claim; a record out of bounds is kept; an approval under off keeps the receipt's record; a failed read of the dispute
leaves the resend's transaction aborted.

Skipped unless DISPUTES_TEST_DB names a throwaway database it may WIPE (postgresql+asyncpg://...).
"""
from __future__ import annotations

import httpx
import os
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

DB = os.environ.get("DISPUTES_TEST_DB")
if not DB:
    pytest.skip("needs a REAL Postgres it may wipe: set DISPUTES_TEST_DB. Skipped, never silently passed.",
                allow_module_level=True)

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

PEER = "https://peer-a.reduce.test"
PRESENTER = "spiffe://peer-a.reduce.test/service/registry"
COMPLAINANT = "did:theprotocol:peer-a.reduce.test:complainant-0000"
CALLBACK = f"{PEER}/api/v1/federation/disputes/slash-confirmation"


@pytest.fixture
async def world(monkeypatch):
    from agentvault_registry.models import Agent, Attestation, Base, Developer
    from agentvault_registry.routers import federation_disputes as fd
    from agentvault_registry.services import escrow, slash_order
    from tests._doubles import StrictEmitter, no_teg_holds
    monkeypatch.delenv("ZKP_DISPUTE_SLASH_REDUCTION", raising=False)
    engine = create_async_engine(DB, pool_size=6)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
        await conn.run_sync(Base.metadata.create_all)
    emitter = StrictEmitter()
    monkeypatch.setattr("agentvault_registry.event_emitter.get_event_emitter", lambda: emitter)
    monkeypatch.setattr(fd, "get_event_emitter", lambda: emitter)
    drained, posted, told = [], [], []

    async def drain(db, defendant, amount, **kw):
        drained.append((defendant.did, Decimal(str(amount))))
        return SimpleNamespace(moved=int(amount), failed=False, teg_error="", unconfirmed=0, shortfall=0,
                               cascade_on=False, cascade_refused="", plan=lambda: "liquid", sources=lambda: "liquid",
                               waited=None, stopped=None)
    monkeypatch.setattr(slash_order, "drain", drain)
    no_teg_holds(monkeypatch)

    async def no_rows(db, refs):        # V0692 92-CN: the payment asks the ledger's rows first; it holds none here
        return {}
    monkeypatch.setattr(escrow, "rows_under", no_rows)

    class _Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, headers=None):
            posted.append((url, json))
            return SimpleNamespace(status_code=200, text="ok")
    monkeypatch.setattr(httpx, "AsyncClient", _Client)     # the TEG moves (services/slash_order) dial through httpx itself
    monkeypatch.setattr(fd.peer_reader, "client", lambda site, *, cls, mode, **kw: _Client(**kw))

    async def tell_origin(settlement, confirmation, how, db=None):
        told.append(confirmation)
        return True, "test"
    monkeypatch.setattr(fd, "_tell_origin", tell_origin)

    maker = async_sessionmaker(engine, expire_on_commit=False)
    now = datetime.now(timezone.utc)
    async with maker() as s:
        owner = Developer(name="owner", email=f"o{uuid.uuid4().hex[:6]}@test.local", hashed_password="x",
                          is_verified=True)
        admin = Developer(name="admin", email=f"a{uuid.uuid4().hex[:6]}@test.local", hashed_password="x",
                          is_verified=True, is_admin=True)
        s.add_all([owner, admin])
        await s.flush()
        did = f"did:theprotocol:home.reduce.test:agent-{uuid.uuid4().hex[:8]}"
        other = f"did:theprotocol:home.reduce.test:other-{uuid.uuid4().hex[:8]}"
        for d in (did, other):
            s.add(Agent(did=d, client_id=f"c-{uuid.uuid4().hex[:10]}", hashed_client_secret="x",
                        creator_developer_id=owner.id, status="active", enforcement_status="active",
                        liquid_balance=Decimal("100000")))

        def att(agent, *, verified=True, revoked=False, expires=None):
            a = Attestation(id=uuid.uuid4(), agent_did=agent, circuit_id="uptime_v2", circuit_version="2",
                            public_inputs={}, proof_hash=uuid.uuid4().hex, verified=verified, submitted_at=now,
                            expires_at=expires, revoked_at=now if revoked else None)
            s.add(a)
            return str(a.id)
        a = SimpleNamespace(
            valid=[att(did) for _ in range(6)],
            future=att(did, expires=now + timedelta(days=30)),
            revoked=att(did, revoked=True),
            unverified=att(did, verified=False),
            expired=att(did, expires=now - timedelta(days=1)),
            others=att(other),
            unknown=str(uuid.uuid4()),
        )
        await s.commit()
        ids = SimpleNamespace(owner=owner.id, admin=admin.id, defendant=did, other=other)
    yield SimpleNamespace(maker=maker, drained=drained, posted=posted, told=told, ids=ids, att=a, emitter=emitter)
    await engine.dispose()


async def _peer(world, *, auto=True, ceiling=1000):
    from agentvault_registry.models import PeerRegistry
    async with world.maker() as s:
        s.add(PeerRegistry(name="peer-a", base_url=PEER, admin_contact_email="p@reduce.test", discovery_auth_info={},
                           status="ACTIVE", peer_type="frame", trust_domain="peer-a.reduce.test", spiffe_id=PRESENTER,
                           owner_developer_id=world.ids.owner, auto_slash_enabled=auto,
                           auto_slash_max_avt=Decimal(ceiling), auto_slash_daily_cap=Decimal(100000)))
        await s.commit()


async def _request(world, amount=100, cited=None):
    from agentvault_registry.routers import federation_disputes as fd
    extra = {} if cited is None else {"referenced_attestations": cited}
    sid = f"set-{uuid.uuid4().hex[:10]}"
    req = fd.SlashRequest(settlement_id=sid, dispute_id=7, ruling="IN_FAVOR_OF_COMPLAINANT", amount=amount,
                          complainant_did=COMPLAINANT, defendant_did=world.ids.defendant, origin_registry_url=PEER,
                          callback_url=CALLBACK, **extra)
    async with world.maker() as s:
        out = await fd.receive_slash_request(req, federation_identity=PRESENTER, db=s)
    return sid, out


async def _settlement(world, sid):
    from agentvault_registry.models import CrossRegistrySettlement
    async with world.maker() as s:
        return await s.get(CrossRegistrySettlement, sid)


def _confirmation(world):
    """The confirmation the home posted to the origin's callback (the automatic path)."""
    (url, body), = [p for p in world.posted if p[0] == CALLBACK]
    return body


# ─── the arithmetic against this registry's own records ────────────────────────────────────────────────────────────────

async def test_only_the_defendants_verified_live_attestations_held_here_count(world):
    from agentvault_registry.crud import attestation as ca
    a = world.att
    cited = [a.valid[0], a.future, a.revoked, a.unverified, a.expired, a.others, a.unknown, "not-a-uuid", a.valid[0]]
    async with world.maker() as s:
        r = await ca.dispute_slash_reduction(s, defendant_did=world.ids.defendant, cited=cited)
    assert r.counted == (a.valid[0], a.future), r
    assert len(r.cited) == 7 and r.factor == Decimal("0.8") and r.reduction == Decimal("0.2")


async def test_the_reduction_stops_at_the_cap(world):
    from agentvault_registry.crud import attestation as ca
    async with world.maker() as s:
        r = await ca.dispute_slash_reduction(s, defendant_did=world.ids.defendant,
                                             cited=world.att.valid + [world.att.future])
    assert len(r.counted) == 7 and r.raw == Decimal("0.7") and r.reduction == Decimal("0.5") and r.factor == Decimal("0.5")
    assert r.amount(100) == 50


async def test_another_agents_attestation_or_one_not_held_here_counts_nothing(world, monkeypatch):
    monkeypatch.setenv("SLASH_ATTESTATION_MODE", "enforce")
    await _peer(world)
    sid, out = await _request(world, cited=[world.att.others, world.att.unknown])
    assert world.drained == [(world.ids.defendant, Decimal(100))]
    rec = (await _settlement(world, sid)).attestation_reduction
    assert rec["counted"] == [] and rec["factor"] == "1" and rec["amount_after"] == "100" and rec["applied"] is True
    assert out["slashed_amount"] == 100 and out["shortfall"] == 0


# ─── the defendant's home, on a slash request ─────────────────────────────────────────────────────────────────────────

async def test_shadow_records_the_reduction_and_drains_the_whole_amount(world, monkeypatch):
    monkeypatch.delenv("SLASH_ATTESTATION_MODE", raising=False)        # the default is shadow
    await _peer(world)
    cited = [world.att.valid[0], world.att.valid[1], world.att.revoked]
    sid, out = await _request(world, cited=cited)
    assert world.drained == [(world.ids.defendant, Decimal(100))], "shadow moves nothing differently"
    s = await _settlement(world, sid)
    assert s.slashed_amount == Decimal(100) and s.status == "SLASHED"
    rec = s.attestation_reduction
    assert rec["mode"] == "shadow" and rec["applied"] is False
    assert rec["cited"] == cited and rec["counted"] == cited[:2]
    assert (rec["factor"], rec["amount_before"], rec["amount_after"]) == ("0.8", "100", "80")
    conf = _confirmation(world)
    assert conf["amount"] == 100 and conf["attestation_reduction"] == rec and conf["error_message"] == ""
    assert out["attestation_reduction"] == rec and out["shortfall"] == 0 and out["slash_type"] == "full"


async def test_enforce_drains_the_reduced_amount_and_says_so_to_the_origin(world, monkeypatch):
    monkeypatch.setenv("SLASH_ATTESTATION_MODE", "enforce")
    await _peer(world)
    cited = [world.att.valid[0], world.att.valid[1]]
    sid, out = await _request(world, cited=cited)
    assert world.drained == [(world.ids.defendant, Decimal(80))]
    s = await _settlement(world, sid)
    assert s.slashed_amount == Decimal(80) and s.requested_amount == Decimal(100) and s.status == "SLASHED"
    assert s.attestation_reduction["applied"] is True and s.attestation_reduction["amount_after"] == "80"
    conf = _confirmation(world)
    assert conf["status"] == "slashed" and conf["amount"] == 80 and conf["error_message"] == ""
    assert conf["attestation_reduction"]["applied"] is True
    assert out["slash_type"] == "full" and out["shortfall"] == 0 and out["slashed_amount"] == 80
    from agentvault_registry.routers import federation_disputes as fd
    view = fd._serialize_settlement(s)
    assert view["is_partial"] is False and view["shortfall"] == 0, "a reduced slash reads as reduced, not short"


async def test_off_reads_no_attestation_and_records_nothing(world, monkeypatch):
    monkeypatch.setenv("SLASH_ATTESTATION_MODE", "off")
    await _peer(world)
    sid, out = await _request(world, cited=[world.att.valid[0], world.att.valid[1]])
    assert world.drained == [(world.ids.defendant, Decimal(100))]
    assert (await _settlement(world, sid)).attestation_reduction is None
    assert "attestation_reduction" not in _confirmation(world) and out["attestation_reduction"] is None


@pytest.mark.parametrize("mode", ["off", "shadow", "enforce"])
async def test_a_request_without_the_field_is_decided_as_before(world, monkeypatch, mode):
    monkeypatch.setenv("SLASH_ATTESTATION_MODE", mode)
    await _peer(world)
    sid, out = await _request(world)
    assert world.drained == [(world.ids.defendant, Decimal(100))]
    assert (await _settlement(world, sid)).attestation_reduction is None
    assert "attestation_reduction" not in _confirmation(world)


async def test_an_approval_computes_it_again_from_the_ids_cited(world, monkeypatch):
    from agentvault_registry.models import Attestation, Developer
    from agentvault_registry.routers import federation_disputes as fd
    import agentvault_registry.services.federation_license_gate as flg

    async def nothing(*a, **k):
        return None
    monkeypatch.setattr(flg, "resolve_peer_operator_did", nothing)
    monkeypatch.setattr(flg, "assert_federation_peer_not_quarantined", nothing)
    monkeypatch.delenv("SLASH_ATTESTATION_MODE", raising=False)
    await _peer(world, auto=False)
    cited = [world.att.valid[0], world.att.valid[1], world.att.valid[2]]
    sid, out = await _request(world, cited=cited)
    assert out["status"] == "pending_admin_approval" and world.drained == []
    parked = (await _settlement(world, sid)).attestation_reduction
    assert parked["mode"] == "shadow" and parked["counted"] == cited and parked["factor"] == "0.7"
    # one attestation is revoked before the administrator approves, under enforce
    async with world.maker() as s:
        row = await s.get(Attestation, uuid.UUID(world.att.valid[1]))
        row.revoked_at = datetime.now(timezone.utc)
        await s.commit()
    monkeypatch.setenv("SLASH_ATTESTATION_MODE", "enforce")
    async with world.maker() as s:
        done = await fd.approve_settlement(sid, None, await s.get(Developer, world.ids.admin), s)
    assert done["status"] == "SLASHED" and done["slash_type"] == "full", done
    assert world.drained == [(world.ids.defendant, Decimal(80))]
    s = await _settlement(world, sid)
    rec = s.attestation_reduction
    assert rec["mode"] == "enforce" and rec["applied"] is True and rec["cited"] == cited
    assert rec["counted"] == [cited[0], cited[2]] and rec["amount_after"] == "80"
    assert s.slashed_amount == Decimal(80) and "Attestation reduction (enforce): factor 0.8" in s.error_message
    (conf,) = world.told
    assert conf["amount"] == 80 and conf["error_message"] == "" and conf["attestation_reduction"] == rec


async def test_an_approval_under_shadow_drains_the_whole_amount_and_records_it_again(world, monkeypatch):
    from agentvault_registry.models import Developer
    from agentvault_registry.routers import federation_disputes as fd
    import agentvault_registry.services.federation_license_gate as flg

    async def nothing(*a, **k):
        return None
    monkeypatch.setattr(flg, "resolve_peer_operator_did", nothing)
    monkeypatch.setattr(flg, "assert_federation_peer_not_quarantined", nothing)
    monkeypatch.setenv("SLASH_ATTESTATION_MODE", "enforce")
    await _peer(world, auto=False)
    sid, _ = await _request(world, cited=[world.att.valid[0]])
    assert (await _settlement(world, sid)).attestation_reduction["applied"] is True
    monkeypatch.setenv("SLASH_ATTESTATION_MODE", "shadow")
    async with world.maker() as s:
        await fd.approve_settlement(sid, None, await s.get(Developer, world.ids.admin), s)
    assert world.drained == [(world.ids.defendant, Decimal(100))]
    rec = (await _settlement(world, sid)).attestation_reduction
    assert rec["mode"] == "shadow" and rec["applied"] is False and rec["amount_after"] == "90"


async def test_an_attestation_read_that_fails_leaves_the_slash_whole_and_its_transaction_working(world, monkeypatch):
    """A real Postgres error inside the read (a column that does not exist) aborts only its savepoint: the slash
    drains the amount asked, the settlement is written, and its record says it is not reduced."""
    from agentvault_registry.crud import attestation as ca

    async def broken(db, *, defendant_did, attestation_ids):
        await db.execute(text("SELECT no_such_column FROM attestations"))
    monkeypatch.setattr(ca, "list_attestations_for_dispute_reduction", broken)
    monkeypatch.setenv("SLASH_ATTESTATION_MODE", "enforce")
    await _peer(world)
    sid, out = await _request(world, cited=[world.att.valid[0]])
    assert world.drained == [(world.ids.defendant, Decimal(100))]
    s = await _settlement(world, sid)
    assert s.status == "SLASHED" and s.slashed_amount == Decimal(100)
    assert s.attestation_reduction["applied"] is False and "not reduced" in s.attestation_reduction["error"]
    assert out["slashed_amount"] == 100 and out["shortfall"] == 0


async def test_an_approval_under_off_replaces_the_receipts_record(world, monkeypatch):
    """The receipt computed its record under enforce (90 of 100); the administrator approves under off, which drains the
    amount requested: the approval's own record (none) replaces the receipt's, so the slash reads as whole, and the
    origin is told no reduction."""
    from agentvault_registry.models import Developer
    from agentvault_registry.routers import federation_disputes as fd
    import agentvault_registry.services.federation_license_gate as flg

    async def nothing(*a, **k):
        return None
    monkeypatch.setattr(flg, "resolve_peer_operator_did", nothing)
    monkeypatch.setattr(flg, "assert_federation_peer_not_quarantined", nothing)
    monkeypatch.setenv("SLASH_ATTESTATION_MODE", "enforce")
    await _peer(world, auto=False)
    sid, _ = await _request(world, cited=[world.att.valid[0]])
    parked = (await _settlement(world, sid)).attestation_reduction
    assert parked["applied"] is True and parked["amount_after"] == "90"
    monkeypatch.setenv("SLASH_ATTESTATION_MODE", "off")
    async with world.maker() as s:
        done = await fd.approve_settlement(sid, None, await s.get(Developer, world.ids.admin), s)
    assert done["status"] == "SLASHED" and world.drained == [(world.ids.defendant, Decimal(100))]
    s = await _settlement(world, sid)
    assert s.attestation_reduction is None, "the receipt's record stayed"
    view = fd._serialize_settlement(s)
    assert view["is_partial"] is False and view["shortfall"] == 0
    (conf,) = world.told
    assert conf["amount"] == 100 and "attestation_reduction" not in conf


# ─── the origin keeps the home's record ────────────────────────────────────────────────────────────────────────────────

async def _origin_settlement(world, sid):
    from agentvault_registry.models import CrossRegistrySettlement
    async with world.maker() as s:
        s.add(CrossRegistrySettlement(
            id=sid, dispute_id=11, origin_registry_url="https://origin.reduce.test", defendant_registry_url=PEER,
            complainant_did=COMPLAINANT, defendant_did=world.ids.defendant, requested_amount=Decimal(100),
            slashed_amount=0, minted_amount=0, status="PENDING_SLASH", ruling="IN_FAVOR_OF_COMPLAINANT",
            callback_url="https://origin.reduce.test/api/v1/federation/disputes/slash-confirmation",
            requested_at=datetime.now(timezone.utc)))
        await s.commit()


def _wire_origin(monkeypatch, payouts=None):
    from agentvault_registry.routers import federation_disputes as fd
    import agentvault_registry.services.federation_license_gate as flg
    from agentvault_registry.services import reward_funding

    async def nothing(*a, **k):
        return None

    async def paid(db, **kw):
        if payouts is not None:
            payouts.append((kw["target_agent_did"], kw["amount"]))
        return {"status": "completed", "raw": {}, "first_transaction_id": "tx-1", "funded_amount": kw["amount"],
                "shortfall": "0"}
    monkeypatch.setattr(flg, "assert_federation_peer_not_quarantined", nothing)
    monkeypatch.setattr(flg, "resolve_peer_operator_did", nothing)
    monkeypatch.setattr(fd, "_bind_confirmation_to_caller", lambda *a, **k: None)
    monkeypatch.setattr(fd, "_update_peer_trust_metrics", nothing)
    monkeypatch.setattr(reward_funding, "fund_reward_via_waterfall", paid)
    return fd


async def test_the_origin_keeps_the_homes_record_and_reads_the_slash_as_reduced(world, monkeypatch):
    from agentvault_registry.crud import attestation as ca
    fd = _wire_origin(monkeypatch)
    sid = f"org-{uuid.uuid4().hex[:8]}"
    await _origin_settlement(world, sid)
    r = ca.SlashReduction(cited=(world.att.valid[0], world.att.valid[1]), counted=(world.att.valid[0], world.att.valid[1]),
                          per_attestation=Decimal("0.1"), raw=Decimal("0.2"), reduction=Decimal("0.2"),
                          factor=Decimal("0.8"))
    sent = {**r.record("enforce", 100, 80), "note": "kept nowhere"}
    conf = fd.SlashConfirmation(settlement_id=sid, status="slashed", amount=80, slash_tx_id="slash-1",
                                attestation_reduction=sent)
    async with world.maker() as s:
        out = await fd.receive_slash_confirmation(conf, PRESENTER, s)
    assert out["status"] == "settled", out
    s = await _settlement(world, sid)
    assert s.slashed_amount == Decimal(80) and s.attestation_reduction is not None
    assert "note" not in s.attestation_reduction and s.attestation_reduction["amount_after"] == "80"
    view = fd._serialize_settlement(s)
    assert view["is_partial"] is False and view["shortfall"] == 0


async def test_the_origin_keeps_nothing_that_is_not_a_record(world, monkeypatch):
    fd = _wire_origin(monkeypatch)
    sid = f"org-{uuid.uuid4().hex[:8]}"
    await _origin_settlement(world, sid)
    conf = fd.SlashConfirmation(settlement_id=sid, status="slashed", amount=80, slash_tx_id="slash-1",
                                attestation_reduction={"mode": "enforce", "applied": True, "blob": "x" * 1000})
    async with world.maker() as s:
        await fd.receive_slash_confirmation(conf, PRESENTER, s)
    s = await _settlement(world, sid)
    assert s.attestation_reduction is None and s.status == "SETTLED"
    assert fd._serialize_settlement(s)["is_partial"] is True, "without the home's record a short slash reads short"


@pytest.mark.parametrize("key, value", [
    ("amount_after", "1E+1000000"),         # a number the decimal context overflows on
    ("factor", "1E+1000000"),
    ("amount_after", "80." + "0" * 40),     # 80, written longer than a record's number may be: refused, never cut
    ("amount_after", "0"),                  # below the least the 0.5 cap leaves of the request (50)
    ("amount_after", "101"),                # above the request
    ("amount_before", "90"),                # not the amount this settlement asked for
])
async def test_a_record_this_request_cannot_have_is_dropped_and_the_payment_completes(world, monkeypatch, key, value):
    from agentvault_registry.crud import attestation as ca
    payouts = []
    fd = _wire_origin(monkeypatch, payouts)
    sid = f"org-{uuid.uuid4().hex[:8]}"
    await _origin_settlement(world, sid)
    r = ca.SlashReduction(cited=(world.att.valid[0], world.att.valid[1]), counted=(world.att.valid[0], world.att.valid[1]),
                          per_attestation=Decimal("0.1"), raw=Decimal("0.2"), reduction=Decimal("0.2"),
                          factor=Decimal("0.8"))
    conf = fd.SlashConfirmation(settlement_id=sid, status="slashed", amount=80, slash_tx_id="slash-1",
                                attestation_reduction={**r.record("enforce", 100, 80), key: value})
    async with world.maker() as s:
        out = await fd.receive_slash_confirmation(conf, PRESENTER, s)
    assert out["status"] == "settled", out
    assert payouts == [(COMPLAINANT, "80.0")], "the complainant is paid as before"
    s = await _settlement(world, sid)
    assert s.status == "SETTLED" and s.attestation_reduction is None
    assert fd._serialize_settlement(s)["is_partial"] is True, "the slash reads as it would without a record"


# ─── a local ruling, and its preview: the real enforcement plan, the default policy ───────────────────────────────────

async def _dispute(world, *, defendant=None, cited=None, claimed=Decimal(100), **extra):
    from agentvault_registry.models import Dispute
    async with world.maker() as s:
        d = Dispute(complainant_did=COMPLAINANT, defendant_did=defendant or world.ids.defendant, status="OPEN",
                    reason="non_delivery", amount_claimed=claimed, referenced_attestations=cited,
                    **extra)
        s.add(d)
        await s.commit()
        return d.id


def _real_engine(world, monkeypatch):
    """The real enforcement engine on this database (its plan, its action, its cache-mode slash). The plan is observed,
    never replaced: each call is kept as (the defendant, the amount it was asked to plan from, the slash it planned)."""
    from agentvault_registry.core import reputation_manager
    from agentvault_registry.services import enforcement_engine as ee
    from agentvault_registry.services import reputation_bond
    seen = []
    real = ee.EnforcementEngine.plan_dispute_outcome

    async def plan(self, db, defendant_did, disputed_amount=0, **kw):
        out = await real(self, db, defendant_did, disputed_amount, **kw)
        seen.append((defendant_did, disputed_amount, out["slash_amount"]))
        return out

    async def no_reputation(db, dispute):
        return {}
    monkeypatch.setattr(ee.EnforcementEngine, "plan_dispute_outcome", plan)
    monkeypatch.setattr(ee, "get_event_emitter", lambda: world.emitter)
    monkeypatch.setattr(reputation_bond, "slash_mode", lambda: "cache")
    monkeypatch.setattr(reputation_manager, "record_dispute_outcome", no_reputation)
    return seen


async def _preview(world, dispute_id):
    from agentvault_registry.models import Dispute
    from agentvault_registry.services import dispute_settlement
    async with world.maker() as s:
        planned = await dispute_settlement.preview(s, await s.get(Dispute, dispute_id), "IN_FAVOR_OF_COMPLAINANT")
    return planned["enforcement"]


async def _rule(world, dispute_id):
    from agentvault_registry.crud import crud_disputes
    from agentvault_registry.models import Dispute
    async with world.maker() as s:
        await crud_disputes.update_dispute_ruling(s, dispute_id, "IN_FAVOR_OF_COMPLAINANT")
    async with world.maker() as s:
        return (await s.get(Dispute, dispute_id)).outcome["enforcement"]


async def _offenses(world, n):
    """n earlier rulings against the defendant inside the offense window: the next one plans at level n + 1."""
    from agentvault_registry.crud.crud_enforcement import create_enforcement_action
    async with world.maker() as s:
        for i in range(n):
            await create_enforcement_action(s, agent_did=world.ids.defendant, action_type="slash_liquid",
                                            trigger="dispute_ruling", trigger_reference=f"earlier-{i}", amount=1,
                                            escalation_level=i + 1, policy_version=0, status="executed")


def _same(a, b):
    return {k: v for k, v in a.items() if k != "computed_at"} == {k: v for k, v in b.items() if k != "computed_at"}


async def test_a_local_ruling_plans_from_the_amount_filed_and_takes_the_reduction_off_its_slash(world, monkeypatch):
    """Level 1, a claim of 110 (above the minor tier, so 10 %), one attestation, under enforce: the plan is 11, and a
    credit of floor(1.1) = 1 comes off it: 10. The preview shows what the ruling does; the slash taken is 10."""
    from sqlalchemy import select
    from agentvault_registry.models import Agent
    monkeypatch.setenv("SLASH_ATTESTATION_MODE", "enforce")
    seen = _real_engine(world, monkeypatch)
    did = world.ids.defendant
    dispute_id = await _dispute(world, claimed=Decimal(110), cited=[world.att.valid[0], world.att.others])
    planned = await _preview(world, dispute_id)
    done = await _rule(world, dispute_id)
    assert [(d, a) for d, a, _ in seen] == [(did, 110), (did, 110)], "the plan is asked for the amount as filed"
    assert Decimal(planned["slash_amount"]) == Decimal(done["amount"]) == 10, (planned, done)
    assert done["escalation_level"] == 1
    rec = done["attestation_reduction"]
    assert rec["applied"] is True and rec["counted"] == [world.att.valid[0]] and rec["factor"] == "0.9"
    assert (rec["amount_before"], rec["amount_after"]) == ("11", "10"), "the record names the slash before and after"
    assert _same(planned["attestation_reduction"], rec) and Decimal(planned["slash_amount_unreduced"]) == 11
    async with world.maker() as s:
        agent = (await s.execute(select(Agent).where(Agent.did == did))).scalar_one()
    assert agent.liquid_balance == Decimal(99990), "the slash the ruling took is 10"


@pytest.mark.parametrize("claimed, cited, unreduced, reduced", [
    (100, 5, Decimal(5), Decimal(3)),               # the minor tier's top (5 %): 5, a credit of floor(2.5) = 2
    (101, 1, Decimal("10.1"), Decimal("9.1")),      # just above it (10 %): a credit of floor(1.01) = 1
    (9999, 1, Decimal("999.9"), Decimal("900.9")),  # just below the major tier (10 %): a credit of floor(99.99) = 99
    (10000, 1, Decimal(1500), Decimal(1350)),       # the major tier's floor (10 % x 1.5): a credit of 150
])
async def test_the_volume_tier_is_the_amount_filed_at_each_boundary(world, monkeypatch, claimed, cited, unreduced,
                                                                    reduced):
    monkeypatch.setenv("SLASH_ATTESTATION_MODE", "enforce")
    _real_engine(world, monkeypatch)
    planned = await _preview(world, await _dispute(world, claimed=Decimal(claimed), cited=world.att.valid[:cited]))
    plain = await _preview(world, await _dispute(world, claimed=Decimal(claimed), cited=None))
    assert Decimal(plain["slash_amount"]) == unreduced and plain["attestation_reduction"] is None
    assert Decimal(planned["slash_amount"]) == reduced
    rec = planned["attestation_reduction"]
    assert (Decimal(rec["amount_before"]), Decimal(rec["amount_after"])) == (unreduced, reduced)


async def test_at_level_four_five_attestations_take_the_cap_off_the_levels_slash(world, monkeypatch):
    """Three earlier rulings: level 4 (50 %). A claim of 150 (above the minor tier) plans 75; five attestations take the
    0.5 cap, a credit of floor(37.5) = 37: 38. A sixth takes nothing more."""
    monkeypatch.setenv("SLASH_ATTESTATION_MODE", "enforce")
    _real_engine(world, monkeypatch)
    await _offenses(world, 3)
    five = await _preview(world, await _dispute(world, claimed=Decimal(150), cited=world.att.valid[:5]))
    six = await _preview(world, await _dispute(world, claimed=Decimal(150), cited=world.att.valid[:6]))
    plain = await _preview(world, await _dispute(world, claimed=Decimal(150), cited=None))
    assert five["escalation_level"] == plain["escalation_level"] == 4 and Decimal(plain["slash_amount"]) == 75
    assert Decimal(five["slash_amount"]) == Decimal(six["slash_amount"]) == 38
    assert five["attestation_reduction"]["reduction"] == six["attestation_reduction"]["reduction"] == "0.5"
    assert len(five["attestation_reduction"]["counted"]) == 5 and len(six["attestation_reduction"]["counted"]) == 6


async def test_a_reduced_slash_is_never_larger_than_the_unreduced_one_under_any_tier(world, monkeypatch):
    """A policy whose minor tier (up to 100) carries 50 %, above level 1's 10 %: a claim of 110 plans 11, and one
    attestation takes it to 10. The reduction never moves the claim into the dearer tier."""
    import copy
    from agentvault_registry.crud.crud_enforcement import DEFAULT_POLICY_JSON
    from agentvault_registry.services import enforcement_engine as ee
    policy = copy.deepcopy(DEFAULT_POLICY_JSON)
    policy["dispute_escalation"]["avt_volume_tiers"]["minor"]["slash_percent_override"] = 50

    async def _policy(self, db):
        return policy
    monkeypatch.setattr(ee.EnforcementEngine, "_load_policy", _policy)
    monkeypatch.setenv("SLASH_ATTESTATION_MODE", "enforce")
    _real_engine(world, monkeypatch)
    reduced = await _preview(world, await _dispute(world, claimed=Decimal(110), cited=[world.att.valid[0]]))
    plain = await _preview(world, await _dispute(world, claimed=Decimal(110), cited=None))
    assert Decimal(reduced["slash_amount"]) <= Decimal(plain["slash_amount"]) == 11, (reduced, plain)
    assert Decimal(reduced["slash_amount"]) == 10


async def test_under_shadow_the_ruling_slashes_the_planned_amount_and_records_the_reduction(world, monkeypatch):
    monkeypatch.setenv("SLASH_ATTESTATION_MODE", "shadow")
    _real_engine(world, monkeypatch)
    dispute_id = await _dispute(world, claimed=Decimal(110), cited=[world.att.valid[0]])
    planned = await _preview(world, dispute_id)
    done = await _rule(world, dispute_id)
    assert Decimal(planned["slash_amount"]) == Decimal(done["amount"]) == 11
    rec = done["attestation_reduction"]
    assert rec["applied"] is False and (rec["amount_before"], rec["amount_after"]) == ("11", "10")
    assert _same(planned["attestation_reduction"], rec)


@pytest.mark.parametrize("mode, cited", [("off", True), ("enforce", False)])
async def test_a_local_ruling_under_off_or_citing_nothing_is_as_before(world, monkeypatch, mode, cited):
    monkeypatch.setenv("SLASH_ATTESTATION_MODE", mode)
    seen = _real_engine(world, monkeypatch)
    done = await _rule(world, await _dispute(world, claimed=Decimal(110),
                                             cited=[world.att.valid[0]] if cited else None))
    assert [a for _, a, _ in seen] == [110]
    assert Decimal(done["amount"]) == 11 and "attestation_reduction" not in done


async def test_a_foreign_defendants_ruling_leaves_the_reduction_to_its_home(world, monkeypatch):
    monkeypatch.setenv("SLASH_ATTESTATION_MODE", "enforce")
    seen = _real_engine(world, monkeypatch)
    foreign = "did:theprotocol:elsewhere.reduce.test:agent-0001"
    done = await _rule(world, await _dispute(world, defendant=foreign, claimed=Decimal(110),
                                             cited=[world.att.valid[0]]))
    assert seen == [(foreign, 110, Decimal(11))]
    assert "attestation_reduction" not in done


# ─── the origin's two senders carry the ids the dispute cites ─────────────────────────────────────────────────────────

async def test_the_resend_carries_the_ids_of_the_dispute_whose_parties_are_the_settlements(world, monkeypatch):
    from agentvault_registry.models import CrossRegistrySettlement
    from agentvault_registry.tasks import settlement_reconciliation as rec
    cited = [world.att.valid[0], world.att.valid[1]]
    mine = await _dispute(world, cited=cited)
    theirs = await _dispute(world, defendant=world.ids.other, cited=[world.att.others])
    sent = []

    class _Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, headers=None):
            sent.append(json)
            return SimpleNamespace(status_code=200, text="ok")
    monkeypatch.setattr(rec.httpx, "AsyncClient", _Client)
    monkeypatch.setattr(rec.peer_reader, "client", lambda site, *, cls, mode, page=None, items=None, **kw: _Client(**kw))
    monkeypatch.setattr(rec.svid_client, "get_client_cert_config", lambda *a, **k: {"cert": ("c", "k"), "verify": "b"})
    monkeypatch.setenv("CROSS_REGISTRY_SETTLEMENT_DELIVERY", "on")
    monkeypatch.setenv("BILATERAL_PEER_URL", "https://origin.reduce.test")
    await _peer(world)
    for sid, dispute_id in (("own-1", mine), ("own-2", theirs)):
        async with world.maker() as s:
            s.add(CrossRegistrySettlement(
                id=sid, dispute_id=dispute_id, origin_registry_url="https://origin.reduce.test",
                defendant_registry_url="", complainant_did=COMPLAINANT, defendant_did=world.ids.defendant,
                requested_amount=Decimal(100), slashed_amount=0, minted_amount=0, status="PENDING_SLASH",
                ruling="IN_FAVOR_OF_COMPLAINANT", callback_url="https://origin.reduce.test/cb",
                requested_at=datetime.now(timezone.utc)))
            await s.commit()
        async with world.maker() as s:
            await rec._retry_slash_request(s, await s.get(CrossRegistrySettlement, sid), 0)
    assert sent[0]["referenced_attestations"] == cited
    assert "referenced_attestations" not in sent[1], "a dispute of other parties under the same number sends nothing"


async def test_a_dispute_read_that_fails_leaves_the_resends_transaction_working(world, monkeypatch):
    """A real Postgres error inside the resend's read of the dispute (a column that does not exist) aborts only its
    savepoint: the request goes out without the field, and the registry asked is written after it."""
    from agentvault_registry.models import CrossRegistrySettlement
    from agentvault_registry.tasks import settlement_reconciliation as rec
    dispute_id = await _dispute(world, cited=[world.att.valid[0]])
    sent = []

    class _Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, headers=None):
            sent.append(json)
            return SimpleNamespace(status_code=200, text="ok")
    monkeypatch.setattr(rec.httpx, "AsyncClient", _Client)
    monkeypatch.setattr(rec.peer_reader, "client", lambda site, *, cls, mode, page=None, items=None, **kw: _Client(**kw))
    monkeypatch.setattr(rec.svid_client, "get_client_cert_config", lambda *a, **k: {"cert": ("c", "k"), "verify": "b"})
    monkeypatch.setenv("CROSS_REGISTRY_SETTLEMENT_DELIVERY", "on")
    monkeypatch.setenv("BILATERAL_PEER_URL", "https://origin.reduce.test")
    await _peer(world)
    async with world.maker() as s:
        s.add(CrossRegistrySettlement(
            id="own-1", dispute_id=dispute_id, origin_registry_url="https://origin.reduce.test",
            defendant_registry_url="", complainant_did=COMPLAINANT, defendant_did=world.ids.defendant,
            requested_amount=Decimal(100), slashed_amount=0, minted_amount=0, status="PENDING_SLASH",
            ruling="IN_FAVOR_OF_COMPLAINANT", callback_url="https://origin.reduce.test/cb",
            requested_at=datetime.now(timezone.utc)))
        await s.commit()
    async with world.maker() as s:
        await s.execute(text("ALTER TABLE disputes RENAME COLUMN referenced_attestations TO referenced_attestations_moved"))
        await s.commit()
    async with world.maker() as s:
        await rec._retry_slash_request(s, await s.get(CrossRegistrySettlement, "own-1"), 0)
    (body,) = sent
    assert body["settlement_id"] == "own-1" and "referenced_attestations" not in body
    s = await _settlement(world, "own-1")
    assert s.defendant_registry_url == PEER and "slash_sent=" in s.error_message
